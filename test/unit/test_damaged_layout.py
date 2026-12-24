"""A font whose tables cannot be read is refused by name, and one whose damage a text does not meet draws."""

import struct
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.misc.psCharStrings import T2CharString
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables import otTables
from fontTools.ttLib.tables.DefaultTable import DefaultTable

from pillow_wmf import Font, FontCollection, FontFace, Recorder, render
from pillow_wmf.emfplus import Points, Writer
from pillow_wmf.emfplus import objects as plus
from pillow_wmf.emfplus.constants import DriverStringOption, StringFormatFlag
from pillow_wmf.emfplus.drawing import DrawDriverString, DrawString
from pillow_wmf.font_tables import NumberedFont
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.opentype import Entry, _Lookup
from pillow_wmf.playback import PlaybackError
from pillow_wmf.substitution import Substitutions

FONTS = Path(__file__).parents[1] / "fonts"
KSSA, HEHS, COMMA = "\u0915\u094d\u0937", "\u0647" * 3, "\u3001"


def damaged(name, tag, change):
    """A test font with other bytes for one of its tables."""
    with TTFont(FONTS / name) as font:
        table = DefaultTable(tag)
        table.data = change(font.reader[tag] if tag in font else b"")
        font[tag] = table
        stream = BytesIO()
        font.save(stream)
    return FontFace(stream.getvalue())


def edited(name, tag, change):
    """A test font with a table that fontTools has changed and can still write."""
    with TTFont(FONTS / name) as font:
        change(font[tag].table)
        stream = BytesIO()
        font.save(stream)
    return FontFace(stream.getvalue())


def numbered(name, tag, change):
    """A test font with a table changed by glyph numbers, which may be others than it has."""
    with NumberedFont(FONTS / name) as font:
        change(font[tag].table)
        data = font[tag].compile(font)
    return damaged(name, tag, lambda _: data)


def _drawn(record, format=None):
    def data(face, text, *, dual=False):
        writer = Writer(dual=dual)
        font = writer.define(0, plus.Font(20.0, 0, 0, face.family))
        writer.add(record(text, font, writer.define(1, format) if format else 0xFFFFFFFF))
        return writer.metafile(bounds=(0, 0, 99, 99), frame=(0, 0, 2475, 2475)).to_bytes()

    return data


def _string(text, font, format):
    return DrawString(0xFF000000, format, (0, 0, 90, 90), text, font=font, color_brush=True)


def _driver_string(text, font, _):
    at = Points.floats([(20, 20 + 20 * index) for index in range(len(text))])
    options = DriverStringOption.CMAP_LOOKUP | DriverStringOption.VERTICAL
    return DrawDriverString(0xFF000000, options, tuple(map(ord, text)), at, font=font, color_brush=True)


gdiplus = _drawn(_string)
upright = _drawn(_string, plus.StringFormat(flags=StringFormatFlag.DIRECTION_VERTICAL))
upright_characters = _drawn(_driver_string)


def gdi(face, text):
    recorder = Recorder()
    recorder.select_object(recorder.create_font(Font(height=-24, charset=178, face_name=face.family.encode())))
    recorder.text_out(5, 5, text.encode("cp1256"))
    return recorder.to_bytes()


def picture(data, face):
    return render(data, (100, 100), fonts=FontCollection([face])).tobytes()


def cut(length):
    return lambda table: table[:length]


def word(at, value):
    return lambda table: table[:at] + struct.pack(">H", value) + table[at + 2 :]


def refusal(data, face):
    with pytest.raises(PlaybackError) as caught:
        picture(data, face)
    return str(caught.value)


@pytest.mark.parametrize(
    ("name", "tag", "change", "draw", "text"),
    [
        ("devanagari.ttf", "GSUB", cut(200), gdiplus, KSSA),
        ("devanagari.ttf", "GDEF", cut(20), gdiplus, KSSA),
        ("devanagari.ttf", "GSUB", word(16, 0), gdiplus, KSSA),  # No tables for the script.
        ("arabic-marks.ttf", "GSUB", cut(200), gdi, HEHS),
        ("arabic-marks.ttf", "GPOS", cut(400), gdi, HEHS),
        ("arabic-marks.ttf", "GPOS", word(148, 0), gdi, HEHS),  # An anchor of an unknown format.
        ("arabic.ttf", "GSUB", word(78, 0x1100), gdi, HEHS),  # A lookup that it does not have.
        ("arabic.ttf", "JSTF", lambda _: b"\0\1", gdi, HEHS),
        ("upright.ttf", "vmtx", cut(9), upright, COMMA),
    ],
)
def test_unreadable_tables_are_named(name, tag, change, draw, text):
    face = damaged(name, tag, change)
    for data in (draw(face, text), *([draw(face, text, dual=True)] if draw is not gdi else ())):
        # A face remembers what it has read, and says the same again.
        found = {refusal(data, again) for again in (face, face, damaged(name, tag, change))}
        assert found == {f"The font {face.family!r} has a damaged {tag} table"}


def _self_calling(lookup, records):
    def change(table):
        for record in getattr(table.LookupList.Lookup[lookup].SubTable[0], records):
            record.LookupListIndex = lookup

    return change


@pytest.mark.parametrize(
    ("tag", "lookup", "records", "text"),
    [("GSUB", 4, "SubstLookupRecord", "\u0628\u0647"), ("GPOS", 2, "PosLookupRecord", "\u0628\u060c\u0628")],
)
def test_lookups_that_never_end_are_refused(tag, lookup, records, text):
    face = edited("arabic-marks.ttf", tag, _self_calling(lookup, records))
    assert refusal(gdi(face, text), face) == f"The font {face.family!r} has a damaged {tag} table"


@pytest.mark.parametrize(
    ("name", "tag", "change", "text", "other"),
    [
        # Of two scripts in one table, one is damaged, and Latin letters need no such table.
        ("indic.ttf", "GSUB", word(144, 0x7000), "\u0b95\u0bcd\u0bb7", "\u0995\u09cd\u09b7"),
        ("indic.ttf", "GSUB", cut(150), "AA", "\u0b95\u0bcd\u0bb7"),
    ],
)
def test_damage_that_a_text_does_not_need_draws(name, tag, change, text, other):
    sound, face = FontFace.from_path(FONTS / name), damaged(name, tag, change)
    expected = picture(gdiplus(sound, text), sound)
    assert picture(gdiplus(face, text), face) == expected
    refusal(gdiplus(face, other), face)
    assert picture(gdiplus(face, text), face) == expected


def _first(table, lookup=0):
    return table.LookupList.Lookup[lookup].SubTable[0]


def _ligatures(glyph):
    """Another glyph, or none, for a font's first ligature."""

    def change(table):
        for ligatures in _first(table).ligatures.values():
            ligatures[0].LigGlyph = glyph
            if glyph is None:
                del ligatures[0]

    return change


def _verticals(glyph):
    def change(table):
        mapping = _first(table).mapping
        mapping.update(dict.fromkeys(mapping, glyph))
        if glyph is None:
            mapping.clear()

    return change


def _more_ligatures(table):
    """Rules that begin with a glyph the font lacks, or need one."""
    ligatures = _first(table).ligatures
    first, (sound,) = next(iter(ligatures.items()))
    lacking = copy(sound)
    lacking.Component = [LACKED]
    ligatures[first] = [lacking, sound]
    ligatures[LACKED] = [sound]


def _more_covered(table):
    context = _first(table, 4)
    for coverage in context.InputCoverage + context.LookAheadCoverage:
        coverage.glyphs.append(LACKED)


def _more_classes(table):
    table.GlyphClassDef.classDefs[LACKED] = 3


def _unchanged(table):
    pass


LACKED = 0x7000


@pytest.mark.parametrize(
    ("name", "tag", "change", "same", "draw", "text"),
    [
        ("devanagari.ttf", "GSUB", _ligatures(LACKED), _ligatures(None), gdiplus, KSSA),
        ("upright.ttf", "GSUB", _verticals(LACKED), _verticals(None), upright, COMMA),
        ("upright.ttf", "GSUB", _verticals(LACKED), _verticals(None), upright_characters, COMMA),
        ("devanagari.ttf", "GSUB", _more_ligatures, _unchanged, gdiplus, KSSA),
        ("arabic-marks.ttf", "GSUB", _more_covered, _unchanged, gdi, "\u0628\u0647"),
        ("arabic-marks.ttf", "GDEF", _more_classes, _unchanged, gdi, "\u0628\u0647"),
    ],
)
def test_glyphs_that_a_font_lacks_have_no_effect(name, tag, change, same, draw, text):
    """As in a font that was cut down without its layout tables."""
    face, expected = numbered(name, tag, change), numbered(name, tag, same)
    assert picture(draw(face, text), face) == picture(draw(expected, text), expected)


def test_substitutions_by_glyphs_that_a_font_lacks_are_left_out():
    with FontFace.from_path(FONTS / "arabic-marks.ttf").tables() as font:
        read = Substitutions(font)._subtable
    multiple, alternate, reverse = (
        otTables.MultipleSubst(),
        otTables.AlternateSubst(),
        otTables.ReverseChainSingleSubst(),
    )
    multiple.mapping = {1: [2, LACKED], 2: [3, 4], 3: []}
    alternate.alternates = {1: [LACKED, 2], 2: [LACKED], 3: []}
    reverse.Coverage = otTables.Coverage()
    reverse.Coverage.glyphs, reverse.Substitute = [1, 2], [LACKED, 3]
    reverse.BacktrackCoverage = reverse.LookAheadCoverage = []
    assert read(2, multiple) == {2: (3, 4), 3: ()}
    assert read(3, alternate) == {1: 2}
    assert read(8, reverse) == ({2: 3}, (), ())


def test_threads_get_the_same_answers():
    texts = ["\u0b95\u0bcd\u0bb7", "\u0995\u09cd\u09b7", "AA"] * 4

    def answer(face, text):
        try:
            return picture(gdiplus(face, text), face)
        except PlaybackError as error:
            return str(error)

    change = word(144, 0x7000)
    expected = [answer(damaged("indic.ttf", "GSUB", change), text) for text in texts]
    shared = damaged("indic.ttf", "GSUB", change)
    with ThreadPoolExecutor(2) as pool:
        forward = pool.submit(lambda: [answer(shared, text) for text in texts])
        backward = pool.submit(lambda: [answer(shared, text) for text in reversed(texts)])
        assert forward.result() == backward.result()[::-1] == expected


def test_glyphs_that_a_lookup_took_away_are_passed_over():
    """A ligature may take glyphs that a later record of the same rule was meant for."""
    face = FontFace.from_path(FONTS / "arabic-marks.ttf")
    layout = copy(face.shaper("arab"))
    rule = ((), (frozenset({2}), frozenset({3}), frozenset({4})), (), ((0, 1), (1, 1)))
    layout.lookups = {
        0: _Lookup(6, 0, None, (("coverage", frozenset({1}), None, (rule,)),)),
        1: _Lookup(4, 0, None, ({1: (((2, 3, 4), 5),)},)),
    }
    entries = [Entry(glyph, index, frozenset({"calt"}), 1, (index,)) for index, glyph in enumerate((1, 2, 3, 4))]
    layout.apply(entries, 0, frozenset({"calt"}))
    assert [entry.glyph for entry in entries] == [5]


def test_a_rule_called_in_one_thread_limits_no_ligature_in_another():
    layout = copy(FontFace.from_path(FONTS / "arabic-marks.ttf").shaper("arab"))
    ligature, others = _Lookup(4, 0, None, ({1: (((2, 3), 5),)},)), []

    def shaped(lookup):
        entries = [Entry(glyph, index, frozenset({"calt"}), 1, (index,)) for index, glyph in enumerate((1, 2, 3))]
        layout.apply(entries, lookup, frozenset({"calt"}))
        return [entry.glyph for entry in entries]

    class Lookups(dict):
        def __getitem__(self, index):
            if index == 1:
                others.append(pool.submit(shaped, 2).result(timeout=10))
            return super().__getitem__(index)

    calling = _Lookup(6, 0, None, (("coverage", frozenset({1}), None, (((), (frozenset({2}),), (), ((0, 1),)),)),))
    layout.lookups = Lookups({0: calling, 1: ligature, 2: ligature})
    with ThreadPoolExecutor(1) as pool:
        assert shaped(0) == [1, 2, 3]
    assert others == [[5]]


def overwritten(tag, at, byte):
    """The test font with PostScript outlines, one byte of a table changed."""
    data = bytearray((FONTS / "cff.otf").read_bytes())
    with TTFont(FONTS / "cff.otf") as font:
        data[font.reader.tables[tag].offset + at] = byte
    return FontFace(bytes(data))


# fontTools raises an error of another type for each.
@pytest.mark.parametrize(
    ("at", "byte"), [(0, 0), (6, 0), (33, 255), (34, 0), (34, 255), (52, 0), (80, 255)], ids=lambda value: str(value)
)
@pytest.mark.parametrize("draw", [gdiplus, upright])
def test_unreadable_postscript_outlines_are_named(at, byte, draw):
    face = overwritten("CFF ", at, byte)
    for data in (draw(face, "AB"), draw(face, "AB", dual=True)):
        found = {refusal(data, again) for again in (face, face, copy(face), overwritten("CFF ", at, byte))}
        assert found == {"The font 'Pillow WMF CFF' has a damaged CFF table"}


@pytest.mark.parametrize("draw", [gdiplus, upright])
def test_a_font_that_freetype_refuses_is_not_left_out_in_silence(draw):
    face = FontFace.from_path(FONTS / "kerning.ttf")
    face.data = face.data.replace(b"loca", b"locb", 1)
    with pytest.raises(UnsupportedOperation, match="FreeType cannot read the font"):
        picture(draw(face, "AB"), face)


def test_a_postscript_glyph_that_calls_itself_harms_no_other():
    with TTFont(FONTS / "cff.otf", recalcBBoxes=False) as font:
        top = font["CFF "].cff.topDictIndex[0]
        endless = T2CharString(program=[-107, "callgsubr", "endchar"])  # The first subroutine.
        top.GlobalSubrs.append(endless)
        top.CharStrings["A"].setProgram(endless.program)
        stream = BytesIO()
        font.save(stream)
    sound, face = FontFace.from_path(FONTS / "cff.otf"), FontFace(stream.getvalue())
    assert picture(gdiplus(face, "BD"), face) == picture(gdiplus(sound, "BD"), sound)
    assert refusal(gdiplus(face, "AB"), face) == "The font 'Pillow WMF CFF' has a damaged CFF table"
    assert picture(gdiplus(face, "BD"), face) == picture(gdiplus(sound, "BD"), sound)
