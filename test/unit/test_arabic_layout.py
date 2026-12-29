"""Arabic calls drawn and recorded by Windows, from the probe's sequence in ``arabic_layout_cases.py``.

Each row of ``arabic_layout.json`` holds a call's fields where they differ
from the defaults of ``Case``, the current position it leaves, the run's
partial extents, its 128x128 surface (0 the page, 1 the opaque cell, 2 ink)
and the records it leaves in a metafile, the last two compressed.
"""

import json
import runpy
import struct
import zlib
from base64 import b64decode
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, SystemFontCollection
from pillow_wmf.character_scripts import ARABIC, COMMON, CONTROL, NEUTRAL, NUMBER, SYRIAC, WESTERN
from pillow_wmf.complex_text import ComplexRun, text_items
from pillow_wmf.emf import Recorder
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.raster import RasterContext
from pillow_wmf.text_layout import TextRun

ROOT = Path(__file__).resolve().parents[2]
FONTS = FontCollection(FontFace.from_path(path) for path in sorted((ROOT / "test/fonts").glob("arabic*.ttf")))
CASES = runpy.run_path(str(ROOT / "scripts/arabic_layout_cases.py"))
Case, SIZE = CASES["Case"], CASES["SIZE"]
NATIVE = json.loads(Path(__file__).with_name("arabic_layout.json").read_text())
BACKGROUND = 0xFFCC99


def prepare(dc, case):
    if case.layout:
        dc.set_layout(case.layout)
    if case.page:
        window, viewport = case.page
        dc.set_map_mode(8)
        dc.set_window_extent(*window)
        dc.set_viewport_extent(*viewport)
    if case.world:
        dc.set_graphics_mode(2)
        dc.set_world_transform(*case.world)
    font = FontRequest(
        height=case.height,
        width=case.width,
        escapement=case.escapement,
        orientation=case.escapement,
        weight=case.weight,
        underline=case.underline,
        charset=1,
        quality=3,
        face_name=case.face,
    )
    dc.select_object(dc.create_font(font))
    dc.set_text_alignment(case.alignment)
    dc.set_background_mode(2 if case.opaque else 1)
    dc.set_background_color(BACKGROUND)
    extra, count = case.justification
    dc.set_text_justification(count, extra)
    dc.set_text_character_extra(case.extra)
    dc.move_to(case.x, case.y)


def draw(dc, case):
    prepare(dc, case)
    dc.ext_text_out(case.x, case.y, UnicodeText(case.text), options=case.options, advances=case.advances)


def surface(image):
    codes = {(255, 255, 255): 0, (0x99, 0xCC, 0xFF): 1}
    data = image.convert("RGB").tobytes()
    return bytes(codes.get(tuple(data[index : index + 3]), 2) for index in range(0, len(data), 3))


def current_position(dc):
    return dc._state.position


def text_records(data):
    """The EMR_EXTTEXTOUTW payloads, without the bytes Windows leaves undefined after an odd string."""
    offset, found = 0, []
    while offset < len(data):
        kind, size = struct.unpack_from("<II", data, offset)
        if kind == 84:
            payload = bytearray(data[offset + 8 : offset + size])
            count, start = struct.unpack_from("<II", payload, 36)
            if count % 2:
                payload[start - 8 + 2 * count : start - 6 + 2 * count] = bytes(2)
            found.append(bytes(payload))
        offset += size
    return found


def label(row):
    fields = {key: value for key, value in row[0].items() if key != "text"}
    return "-".join([f"{ord(c):x}" for c in row[0]["text"]] + [f"{key}={value}" for key, value in fields.items()])


@pytest.mark.parametrize("row", NATIVE, ids=label)
def test_calls_match_windows(row):
    fields, position, extents, pixels, records = row
    case = Case(**{key: tuple(value) if isinstance(value, list) else value for key, value in fields.items()})
    measuring = RasterContext(SIZE, SIZE, fonts=FONTS)
    prepare(measuring, case)
    advances = measuring.measure_text({"x": 0, "y": 0, "text": UnicodeText(case.text)})[1]
    assert [sum(advances[: index + 1]) for index in range(len(advances))] == extents
    dc = RasterContext(SIZE, SIZE, fonts=FONTS)
    draw(dc, case)
    assert surface(dc.image) == zlib.decompress(b64decode(pixels))
    assert current_position(dc) == tuple(position)
    recorder = Recorder(fonts=FONTS)
    draw(recorder, case)
    assert text_records(recorder.to_bytes()) == [zlib.decompress(b64decode(record)) for record in records]


@pytest.mark.parametrize(
    ("text", "items"),
    [
        # Spaces and punctuation join the letters or digits before them, else those after.
        ("\u0628 \u0628+", [(ARABIC, "\u0628 \u0628+")]),
        (" +\u0628", [(ARABIC, " +\u0628")]),
        ("+ \u0661", [(NEUTRAL, "+ "), ("arabic-indic", "\u0661")]),
        # Between two scripts they divide after the last space.
        ("\u05d0 +\u0628", [("HEBREW", "\u05d0 "), (ARABIC, "+\u0628")]),
        ("\u05d0 + \u0628", [("HEBREW", "\u05d0 + "), (ARABIC, "\u0628")]),
        ("A + \u0411\u0661", [(WESTERN, "A + "), ("CYRILLIC", "\u0411"), ("arabic-indic", "\u0661")]),
        # Digits keep apart from those of another script, but count with Arabic-Indic ones before them.
        ("\u0628\u06612", [(ARABIC, "\u0628"), (NUMBER, "\u06612")]),
        ("2\u0661", [(NUMBER, "2"), ("arabic-indic", "\u0661")]),
        # Punctuation in a number takes the digits before it, or failing those counts as European.
        ("1\u060c2\u0628", [(NUMBER, "1\u060c2"), (ARABIC, "\u0628")]),
        ("\u0661%1", [("arabic-indic", "\u0661"), (NUMBER, "%1")]),
        ("\u202e1\u060c", [(CONTROL, "\u202e"), (ARABIC, "1\u060c")]),
        # A mark stays with its script; on another's letters the two are common text.
        ("\u0628\u064e", [(ARABIC, "\u0628\u064e")]),
        ("\u0661\u064e", [("arabic-indic", "\u0661\u064e")]),
        ("A\u064e", [(COMMON, "A\u064e")]),
        ("\u05d01\u064e", [("HEBREW", "\u05d0"), (COMMON, "1\u064e")]),
        # A joiner goes with the letters after it at the start of a run or after a space.
        ("\u200d\u0628", [(ARABIC, "\u200d\u0628")]),
        ("\u0628 \u200d\u0628", [(ARABIC, "\u0628 \u200d\u0628")]),
        # Presentation forms are western glyphs.
        ("\u0628\ufe8e", [(ARABIC, "\u0628"), (WESTERN, "\ufe8e")]),
        ("\u0628\n+", [(ARABIC, "\u0628"), (CONTROL, "\n"), (NEUTRAL, "+")]),
        # Letters of two scripts that read from the right are apart, and so are characters that stand for nothing.
        ("\u0781\u07a6\u0712", [("THAANA", "\u0781\u07a6"), (SYRIAC, "\u0712")]),
        ("\u05d0\u0378", [("HEBREW", "\u05d0"), ("unassigned", "\u0378")]),
        # A small digit takes a sign of money along, and a letter the selector of its variation.
        ("\xb2\u20ac", [("raised DIGITS", "\xb2\u20ac")]),
        ("\u0e01\ufe0e", [("THAI", "\u0e01\ufe0e")]),
    ],
)
def test_items_divide_by_script(text, items):
    """The items Uniscribe's itemizer gives a right-to-left paragraph."""
    found = sorted(text_items(text, True), key=lambda item: item[1])
    assert [(script, "".join(text[index] for index in members)) for script, members, _ in found] == items


@pytest.mark.parametrize(
    ("text", "items"),
    [
        ("A\uac00B", ["A", "\uac00", "B"]),
        ("A\u4e00\u3042B", ["A", "\u4e00", "\u3042", "B"]),
        ("\uac00 BA", ["\uac00 ", "BA"]),
        ("\uac00\uac00.", ["\uac00\uac00", "."]),
        ("A\u0301\uac00", ["A\u0301", "\uac00"]),
        # Digits of India are apart from western letters.
        ("\u0967A", ["\u0967", "A"]),
    ],
)
def test_letters_read_left_to_right_divide_by_script(text, items):
    found = [members for _, members, _ in text_items(text)]
    assert ["".join(text[index] for index in members) for members in found] == items


@pytest.mark.parametrize(
    ("text", "glyphs", "advances"),
    [
        # A mark comes before the comma it sits on; a joiner blanks the character as far from the other end.
        ("،َ", ("َ", "،"), (0, 5)),
        ("،،َ", ("،", "َ", "،"), (5, 0, 5)),
        ("،‌", (" ", " "), (0, 0)),
        ("،‌ ", ("،", " ", " "), (5, 0, 6)),
    ],
)
def test_punctuation_read_left_to_right_is_shaped_reversed(text, glyphs, advances):
    dc = RasterContext(1, 1, fonts=FONTS)
    request = FontRequest(height=-20, charset=1, quality=3, face_name=CASES["FACE"])
    face = FONTS.resolve(request)
    run = ComplexRun(dc._text_preparation(), TextRun(request, face, "ب"), False)
    run.characters = text
    item = run._shape(False, ARABIC, False, list(range(len(text))))
    assert item.glyphs == [face.cmap[ord(character)] for character in glyphs]
    assert tuple(item.advances) == advances


@pytest.mark.parametrize(
    ("world", "height", "escapement", "advances", "width"),
    [
        # The whole advance vector rounds once, the partial extents glyph by glyph.
        ((2.5092592, 0.0, 1.1291666, 2.509891, 0.0, 0.0), -5, 0, [3, 1], 5),
        # Along an escapement apart from the glyphs the width is their ink's.
        ((0.9, 0.4, -0.4, 0.9, 0.0, 0.0), -13, 300, [6, 3], 6),
        ((1.0, 0.0, 0.45, 1.0, 0.0, 0.0), -12, 300, [5, 3], 6),
    ],
)
def test_an_item_gdi_measures_takes_the_whole_extent(world, height, escapement, advances, width):
    dc = RasterContext(1, 1, fonts=FONTS)
    dc.set_graphics_mode(2)
    dc.set_world_transform(*world)
    request = FontRequest(height=height, escapement=escapement, charset=1, quality=3, face_name=CASES["MARKS_FACE"])
    run = ComplexRun(dc._text_preparation(), TextRun(request, FONTS.resolve(request), "A ب"), False)
    assert (run.items[0].advances, run.items[0].width) == (advances, width)


@pytest.mark.parametrize("text", ["بلا", "A ب ١٢", "ب،", "۱۲ب", "éب"])
@pytest.mark.parametrize("advances", [False, True])
def test_a_host_without_arabic_faces_draws_nominal_glyphs(text, advances):
    """A system collection never refuses for want of the face Uniscribe falls back to."""
    fonts = SystemFontCollection(paths=[ROOT / "test/fonts/layout.ttf"])
    dc = RasterContext(96, 48, fonts=fonts)
    dc.select_object(dc.create_font(FontRequest(height=-20, charset=178, face_name="Tahoma")))
    dc.ext_text_out(10, 10, UnicodeText(text), advances=(15,) * len(text) if advances else ())
    assert dc.image.convert("L").getextrema()[0] == 0


def arabic_run(text, *, face=CASES["MARKS_FACE"], advances=(), world=None, reading=True):
    dc = RasterContext(1, 1, fonts=FONTS)
    if world is not None:
        dc.set_graphics_mode(2)
        dc.set_world_transform(*world)
    request = FontRequest(height=-20, charset=178, quality=3, face_name=face)
    return ComplexRun(
        dc._text_preparation(), TextRun(request, FONTS.resolve(request), text, advances=advances), reading
    )


@pytest.mark.parametrize(
    "text", ["\u200d\u0628", "\u0628 \u200d\u0628", "\u0628\u200b\u0628", "\u0628\u200e\u0628", "\u0628\n"]
)
def test_formatting_characters_are_blank(text):
    run = arabic_run(text)
    drawn = [(glyph, width) for item in run.items for glyph, width in zip(item.glyphs, item.advances, strict=True)]
    assert (run.strike.blank, 0) in drawn
    assert 0 not in [glyph for glyph, _ in drawn]


def test_a_leading_joiner_joins_the_letter_after_it():
    plain, joined = (arabic_run(text).items[0].glyphs for text in ("\u0628", "\u200d\u0628"))
    # Right to left, the joiner lies at the far end.
    assert joined[-1] == arabic_run("\u0628").strike.blank
    assert joined[0] != plain[0]


def test_zero_width_spaces_and_generic_marks_break_joining():
    isolated = arabic_run("\u0628").items[0].glyphs[0]
    for character in "\u200b\ufeff\u0301":
        glyphs = arabic_run(f"\u0628{character}\u0628").items[0].glyphs
        assert (glyphs[0], glyphs[-1]) == (isolated, isolated)


def test_a_transform_keeps_explicit_advances():
    for world in (None, (0.8, 0.6, -0.6, 0.8, 0.0, 0.0)):
        run = arabic_run("\u0628\u0644 A", advances=(20, 30, 10, 25), world=world)
        assert [item.width for item in run.items] == [25, 60]


def test_an_unanalysed_face_draws_arabic_as_it_stands():
    """Uniscribe leaves the text of a symbol face in logical order, and looks for no other face."""
    faces = [FontFace.from_path(ROOT / "test/fonts/symbols.ttf")]
    dc = RasterContext(64, 64, fonts=FontCollection(faces))
    dc.select_object(dc.create_font(FontRequest(height=-20, charset=2, quality=3, face_name=faces[0].family)))
    dc.ext_text_out(10, 10, UnicodeText("\u0628"))
