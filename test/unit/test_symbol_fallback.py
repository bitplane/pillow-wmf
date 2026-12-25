"""Legacy Symbol mapping stays in the face, not an approximate Unicode alias."""

import hashlib
import runpy
from dataclasses import replace
from importlib.resources import files
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import (
    Font,
    FontCollection,
    FontFace,
    FontSubstitution,
    Recorder,
    SystemFontCollection,
    render,
)
from pillow_wmf.symbol import WINDOWS_SYMBOL_BYTES

BUILD = runpy.run_path(str(Path(__file__).resolve().parents[2] / "scripts/build-font.py"))
AVERAGE_WIDTH, STRAIGHT_PIECES = BUILD["AVERAGE_WIDTH"], BUILD["STRAIGHT_PIECES"]


@pytest.fixture(scope="module")
def symbol():
    return FontFace.bundled_symbol()


def test_upstream_font_source_and_licence_are_packaged(symbol):
    root = files("pillow_wmf").joinpath("fonts", "symbol")
    upstream = Path(__file__).resolve().parents[2] / "src/fonts/symbol.ttf"
    assert (
        hashlib.sha256(upstream.read_bytes()).hexdigest()
        == "d79da0fbd9a9f3cf806059bb1f2c9d7ce43dd9e3e4c7d4dcc5d9f2759b81196f"
    )
    assert "SplineFontDB:" in root.joinpath("symbol.sfd").read_text()
    assert "Generate" in root.joinpath("genttf.ff").read_text()
    assert "GNU LESSER GENERAL PUBLIC LICENSE" in root.joinpath("COPYING.LIB").read_text()
    assert symbol.family == "Symbol" and symbol.symbol
    with TTFont(BytesIO(symbol.data)) as font:
        assert font["name"].getDebugName(10).startswith("Changed for pillow-wmf")


def test_repertoire_matches_native_defined_slots_not_postscript_extensions(symbol):
    expected = {*range(32, 127), *range(161, 240), *range(241, 255)}
    assert {c - 0xF000 for c in symbol.cmap} == expected
    assert len(symbol.cmap) == 188
    font = symbol.realize(Font(height=-24), (1, 1), missing_glyph="notdef")
    for byte in (0, 127, 128, 160, 240, 255):
        assert font.glyph(chr(0xF000 | byte), 10000).index == 0


@pytest.mark.parametrize("charset", (0, 1, 2, 204, 255))
def test_symbol_byte_positions_identify_greek_and_equation_pieces(symbol, charset):
    fonts = FontCollection([symbol])
    request = Font(face_name=b"Symbol", charset=charset)
    characters = fonts.decode(request, symbol, b"AaWw\xe6\xe7\xe8\xf2")
    with TTFont(BytesIO(symbol.data)) as table:
        names = [table.getGlyphName(symbol.cmap[ord(c)]) for c in characters]
    assert names == ["Alpha", "alpha", "Omega", "omega", "parenlefttp", "parenleftex", "parenleftbt", "integral"]
    assert len(fonts.decode(request, symbol, bytes(range(256)))) == 256


@pytest.fixture(scope="module")
def tables(symbol):
    """The stand-in's tables, the glyph of each byte, and the measures of Windows' Symbol."""
    with TTFont(BytesIO(symbol.data)) as font:
        glyphs = {code & 0xFF: font["glyf"][name] for code, name in font["cmap"].getcmap(3, 0).cmap.items()}
        yield font, glyphs, BUILD["symbol_metrics"](BUILD["SYMBOL_METRICS"].read_text())


def test_every_character_has_the_advance_and_the_box_of_windows_symbol(symbol, tables):
    font, glyphs, measured = tables
    assert font["head"].unitsPerEm == 2048
    assert (font["OS/2"].usWinAscent, font["OS/2"].usWinDescent) == (2059, 450)
    assert measured.keys() == WINDOWS_SYMBOL_BYTES | {0x7F}
    realized = symbol.realize(Font(height=-2048), (1, 1), missing_glyph="notdef")
    for byte, (advance, *box) in measured.items():
        name = font["cmap"].getcmap(3, 0).cmap.get(0xF000 | byte, ".notdef")
        assert font["hmtx"][name] == (advance, box[0]), hex(byte)
        if font["glyf"][name].numberOfContours:
            glyph = font["glyf"][name]
            assert [glyph.xMin, glyph.yMin, glyph.xMax, glyph.yMax] == box, hex(byte)
        if byte != 0x7F:
            assert round(realized.glyph(chr(0xF000 | byte), 10000).advance) == advance, hex(byte)


def test_a_width_is_measured_against_the_average_of_windows_symbol(symbol):
    # At this height and width Windows' Symbol keeps its own proportions.
    own = symbol.realize(Font(height=-2048), (1, 1)).glyph("\uf061", 10000).advance
    for width, factor in ((AVERAGE_WIDTH, 1), (2 * AVERAGE_WIDTH, 2)):
        asked = symbol.realize(Font(height=-2048, width=width), (1, 1)).glyph("\uf061", 10000).advance
        assert asked == pytest.approx(factor * own, abs=1)


def test_the_pieces_of_tall_brackets_meet(tables):
    _, glyphs, _ = tables

    def stem(byte, edge):
        glyph = glyphs[byte]
        ends = [x for x, y in glyph.coordinates if abs(y - getattr(glyph, edge)) < 2]
        return min(ends), max(ends)

    for straight, (above, below) in STRAIGHT_PIECES.items():
        assert stem(straight, "yMin") == stem(straight, "yMax")
        for byte in above:
            assert stem(byte, "yMin") == pytest.approx(stem(straight, "yMax"), abs=1), hex(byte)
        for byte in below:
            assert stem(byte, "yMax") == pytest.approx(stem(straight, "yMin"), abs=1), hex(byte)


def test_theta_stands_on_the_baseline(tables):
    _, glyphs, _ = tables
    theta, omicron = glyphs[ord("q")], glyphs[ord("o")]
    assert abs(theta.yMin - omicron.yMin) < 40 and theta.yMax > omicron.yMax


def test_fallback_is_opt_in_for_explicit_collection_and_automatic_for_system():
    request = Font(face_name=b"Symbol", charset=2)
    # Without the option, the fallback stands in for Symbol, and that is reported.
    reported = FontCollection()
    assert reported.resolve(request).symbol
    assert [s.reason for s in reported.substitutions] == ["bundled font"]
    explicit = FontCollection(symbol_fallback=True)
    assert explicit.resolve(request).symbol
    assert not explicit.substitutions
    fonts = SystemFontCollection(paths=[])
    for weight, italic in ((400, 0), (700, 0), (400, 1)):
        face = fonts.resolve(replace(request, weight=weight, italic=italic))
        assert face.symbol
    assert fonts.substitutions[0].reason == "bundled symbol font"


def test_supplied_face_precedes_bundled_fallback(symbol):
    assert FontCollection([symbol], symbol_fallback=True).resolve(Font(face_name=b"Symbol")) is symbol


def test_bundled_font_draws_glyph_indices_as_the_realized_face():
    # Glyph numbers address the face actually realized, which the
    # substitution report names.
    fonts = SystemFontCollection(paths=[])
    request = Font(face_name=b"Symbol", charset=2)
    face = fonts.resolve(request)
    assert fonts.layout_font(request, face, (1, 1)) is not None
    assert fonts.substitutions[-1].reason == "bundled symbol font"


def test_explicit_collection_does_not_alias_other_specialist_fonts():
    """Windows' default symbol face stands in for them, and that is reported."""
    fonts = FontCollection(symbol_fallback=True)
    for name in (b"MT Symbol", b"MT Extra", b"ZapfDingbats"):
        assert fonts.resolve(Font(face_name=name, charset=2)).family == "Pillow WMF Wingdings Fallback"
        assert fonts.substitutions[-1] == FontSubstitution(
            name.decode(), "Pillow WMF Wingdings Fallback", "bundled font"
        )


@pytest.mark.parametrize("name", (b"????????", b"Missing Symbol Family", b"", b"MT Extra"))
@pytest.mark.parametrize("pitch,family", ((0, "Pillow WMF Wingdings Fallback"), (18, "Symbol")))
def test_missing_symbol_family_uses_family_hint_and_reports_substitution(name, pitch, family):
    fonts = SystemFontCollection(paths=[])
    request = Font(face_name=name, charset=2, pitch_and_family=pitch)
    face = fonts.resolve(request)
    assert face.family == family
    text = fonts.decode(request, face, b"\xc5")
    assert text == ("\uf0c5" if pitch == 18 else "\u2bb2")
    assert fonts.substitutions[-1].requested == name.decode()
    assert fonts.substitutions[-1].reason == "symbol charset fallback"
    assert fonts.layout_font(request, face, (1, 1)) is not None


def test_missing_roman_symbol_renders_like_an_explicit_symbol_request():
    images = []
    for name in (b"????????", b"Symbol"):
        recorder = Recorder()
        recorder.set_background_mode(1)
        recorder.select_object(
            recorder.create_font(
                Font(
                    face_name=name.ljust(32, b"\0"),
                    charset=2,
                    pitch_and_family=18,
                    height=-48,
                )
            )
        )
        recorder.text_out(8, 8, b"\xc5")
        images.append(render(recorder.to_bytes(), (80, 80), fonts=SystemFontCollection(paths=[])))
    assert images[0].tobytes() == images[1].tobytes()
    assert len(set(images[0].get_flattened_data())) > 1


def _renamed_font(tmp_path, source, family):
    root = Path(__file__).resolve().parents[1] / "fonts"
    with TTFont(root / source) as font:
        names = font["name"]
        names.names = [record for record in names.names if record.nameID not in (1, 4, 16, 21)]
        for name_id in (1, 4):
            names.setName(family, name_id, 3, 1, 0x409)
        path = tmp_path / f"{family}-{source}"
        font.save(path)
    return path


def test_host_face_named_symbol_without_symbol_cmap_uses_bundled_symbol(tmp_path):
    # Some distributions install a Unicode-cmap face named Symbol. It cannot
    # decode SYMBOL_CHARSET bytes and must not satisfy the Symbol request.
    path = _renamed_font(tmp_path, "layout.ttf", "Symbol")
    fonts = SystemFontCollection(paths=[path])
    assert [(entry.family, entry.symbol) for entry in fonts.inventory] == [("Symbol", False)]
    request = Font(height=-20, charset=1, face_name=b"Symbol")
    face = fonts.resolve(request)
    assert face is fonts._symbol_face
    assert fonts.decode(request, face, b"abc") == ""
    assert fonts.substitutions[-1].reason == "bundled symbol font"


def test_host_face_named_symbol_with_symbol_cmap_is_still_selected(tmp_path):
    path = _renamed_font(tmp_path, "symbols.ttf", "Symbol")
    fonts = SystemFontCollection(paths=[path])
    request = Font(height=-20, charset=1, face_name=b"Symbol")
    face = fonts.resolve(request)
    assert face.symbol and face is not fonts._symbol_face
    assert fonts.substitutions == []


def test_supplied_face_named_symbol_without_symbol_cmap_keeps_its_own_charset(tmp_path):
    # The mapper overlooks the charset of a family named Symbol; the text then
    # decodes in the first charset the face lists.
    face = FontFace.from_path(_renamed_font(tmp_path, "layout.ttf", "Symbol"))
    fonts = FontCollection([face])
    for charset in (0, 1, 2, 128, 160):
        request = Font(height=-20, charset=charset, face_name=b"Symbol")
        assert fonts.resolve(request) is face
        assert fonts.decode(request, face, b"a\x80") == "a\u20ac"


@pytest.mark.parametrize("data", (bytes(range(32, 256)) + bytes(range(32)), b"\x7f\xff", b"A\x01B", b"A\tB"))
@pytest.mark.parametrize("family", (b"Symbol", b"Wingdings"))
@pytest.mark.parametrize("advances", (False, True))
def test_every_symbol_byte_draws_through_playback(data, family, advances):
    recorder = Recorder()
    recorder.select_object(recorder.create_font(Font(height=-16, charset=2, face_name=family.ljust(32, b"\0"))))
    recorder.ext_text_out(4, 4, data, advances=(9,) * len(data) if advances else ())
    for fonts in (SystemFontCollection(paths=[]), FontCollection(wingdings_fallback=True, symbol_fallback=True)):
        assert len(set(render(recorder.to_bytes(), (64, 32), fonts=fonts).get_flattened_data())) > 1


def test_control_codes_draw_nothing_on_a_symbol_face():
    face = FontFace.from_path(Path(__file__).resolve().parents[1] / "fonts/symbols.ttf")
    fonts = FontCollection([face])
    request = Font(height=-20, charset=2, face_name=face.family.encode())
    run = fonts.layout_font(request, face, (1, 1))

    def advances(data):
        return [glyph.advance for glyph in run.shape(fonts.decode(request, face, data), 10000)]

    letter, other, missing = advances(b"AB\x7f")
    assert missing == run.glyph_index(0, 10000).advance
    assert advances(b"A\t\nB") == [letter, 0, 0, other]
    # Other control codes without a glyph leave one em blank.
    assert advances(b"A\t\x01B") == [letter, 0, 20, other]
    assert not any(run.shape(fonts.decode(request, face, b"\x01"), 10000)[0].pixels)
