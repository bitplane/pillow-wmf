"""Explicit legacy encoding conversion, separate from glyph appearance."""

from dataclasses import replace
from fractions import Fraction
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import (
    FontCollection,
    FontFace,
    FontSubstitution,
    Metafile,
    RasterContext,
    Recorder,
    UnsupportedOperation,
    play,
)
from pillow_wmf.text_encoding import BLANK_CONTROLS, UNMAPPED
from pillow_wmf.wingdings import FALLBACK_FAMILY, decode_wingdings
from pillow_wmf.wmf.objects import Font

REQUEST = Font(height=-24, weight=400, quality=3, charset=2, face_name=b"Wingdings".ljust(32, b"\0"))


def test_mapping_character_identities_and_byte_boundaries():
    assert decode_wingdings(b" AEFSC\xfc") == " \u270c\u261c\u261e\U0001f322\U0001f44d\u2713"
    assert decode_wingdings(b"\x80\x8b\xfe") == "\U0001f10b\U0001f10c\U0001f5f9"
    assert decode_wingdings(b"") == ""
    for byte in range(256):
        character = decode_wingdings(bytes([byte]))
        assert len(character) == 1
        blank = chr(byte) in BLANK_CONTROLS
        assert (character == UNMAPPED) == (byte in (127, 255) or byte < 32 and not blank)
    assert decode_wingdings(b"A\t\nA\t\x01") == "\u270c\t\n\u270c" + UNMAPPED * 2


def test_unmapped_bytes_draw_the_missing_glyph():
    fonts = FontCollection(wingdings_fallback=True)
    face = fonts.resolve(REQUEST)
    run = fonts.layout_font(REQUEST, face, (1, 1))
    missing = run.glyph_index(0, 10000)
    assert missing.advance and any(missing.pixels)
    glyphs = run.shape(fonts.decode(REQUEST, face, b"A\x7f\xff\x01\t"), 10000)
    assert [glyph.index for glyph in glyphs][1:] == [0, 0, 0, 0]
    assert run.shape("\t", 10000)[0].advance == 0


def test_unicode_codes_reach_the_fallback_as_bytes_do():
    fonts = FontCollection(wingdings_fallback=True)
    face = fonts.resolve(REQUEST)
    expected = fonts.decode(REQUEST, face, b"AEF")
    assert fonts.symbol_text(face, "AEF") == fonts.symbol_text(face, "\uf041\uf045\uf046") == expected
    assert fonts.decode(replace(REQUEST, charset=254), face, b"AEF") == expected
    # A metafile records the code page's characters, not the fallback's identities.
    assert fonts.recorded_text(REQUEST, face, b"\tA\xff") == "\t\uf041\uf0ff"


def test_undefined_charset_keeps_the_fallback_unless_the_hints_name_another_family():
    fonts = FontCollection(wingdings_fallback=True)
    for charset in (3, 77, 160, 253):
        request = replace(REQUEST, charset=charset)
        assert fonts.decode(request, fonts.resolve(request), b"A") == "\u270c"
        assert fonts.resolve(replace(request, pitch_and_family=0x31)).family == "Liberation Sans"
        assert fonts.substitutions[-1].reason == f"charset {charset}; Windows substitutes 'Courier New'"


def test_fallback_is_opt_in_and_retains_physical_identity():
    # Without the option, the fallback stands in for Wingdings, and that is reported.
    reported = FontCollection()
    assert reported.resolve(REQUEST).family == FALLBACK_FAMILY
    assert [s.reason for s in reported.substitutions] == ["bundled font"]
    fonts = FontCollection(wingdings_fallback=True)
    face = fonts.resolve(REQUEST)
    assert face.family == FALLBACK_FAMILY
    assert fonts.resolve(replace(REQUEST, face_name=b"WINGDINGS")) is face
    assert fonts.decode(REQUEST, face, b"A") == "\u270c"
    assert fonts.decode(replace(REQUEST, charset=0), face, b"A") == "\u270c"
    assert not fonts.substitutions
    # Other symbol families take Windows' default symbol face, here Wingdings.
    for family in (b"Wingdings 2", b"Wingdings 3", b"Webdings"):
        assert fonts.resolve(replace(REQUEST, face_name=family)) is face
        assert fonts.substitutions[-1] == FontSubstitution(family.decode(), FALLBACK_FAMILY, "family")
    # Bold simulates from the fallback face.
    assert fonts.resolve(replace(REQUEST, weight=700)) is face


def test_supplied_symbol_face_wins_without_recoding():
    # Original controlled geometry, renamed in memory to test selection only.
    face = FontFace.from_path(Path(__file__).resolve().parents[1] / "fonts/layout.ttf")
    face.family = "Wingdings"
    face.symbol = True
    fonts = FontCollection([face], wingdings_fallback=True)
    assert fonts.resolve(REQUEST) is face
    assert fonts.decode(REQUEST, face, b"AE") == "\uf041\uf045"


def test_missing_unicode_glyph_is_not_silently_replaced_under_the_strict_policy():
    fonts = FontCollection(wingdings_fallback=True, missing_glyph="error")
    face = fonts.resolve(REQUEST)
    characters = fonts.decode(REQUEST, face, b"J")
    assert characters == "\u263a"
    with pytest.raises(UnsupportedOperation, match="Missing glyph"):
        fonts.realize(REQUEST, face, (1, 1)).shape(characters, 10000)


def test_wmf_playback_preserves_byte_advances_for_supplementary_symbols():
    recorder = Recorder()
    recorder.select_object(recorder.create_font(REQUEST))
    recorder.set_background_mode(1)
    recorder.set_text_alignment(25)
    recorder.move_to(10, 40)
    recorder.ext_text_out(0, 0, b"SAF", advances=(31, 19, 27))
    source = recorder.to_bytes()
    metafile = Metafile.from_bytes(source)
    assert metafile.to_bytes() == source
    dc = RasterContext(128, 80, fonts=FontCollection(wingdings_fallback=True))
    play(metafile, dc, strict=True)
    assert dc._state.position == (87, 40)
    assert any(pixel != (255, 255, 255) for pixel in dc.image.get_flattened_data())


def test_fallback_preserves_source_design_metrics_for_every_available_symbol():
    face = FontCollection(wingdings_fallback=True).resolve(REQUEST)
    assert (face.units_per_em, face.average_width, face.ascent, face.descent) == (2048, 1822, 1841, 432)
    assert face.underline_metrics == (-200, 100)
    assert face.strikeout_metrics == (800, 100)
    with TTFont(BytesIO(face.data)) as font:
        cmap = font.getBestCmap()
        lines = (Path(__file__).resolve().parents[2] / "src/fonts/wingdings-metrics.txt").read_text().splitlines()
        checked = set()
        for line in lines:
            if line.startswith("#"):
                continue
            byte, *values = line.split()
            character = ord(decode_wingdings(bytes([int(byte, 16)])))
            if character not in cmap:
                continue
            advance, left, bottom, right, top = map(int, values)
            name = cmap[character]
            assert font["hmtx"][name] == (advance, left)
            glyph = font["glyf"][name]
            assert tuple(getattr(glyph, key, 0) for key in ("xMin", "yMin", "xMax", "yMax")) == (
                left,
                bottom,
                right,
                top,
            )
            checked.add(character)
        assert checked == set(cmap)
        assert "Open Font License" in font["name"].getDebugName(13)


@pytest.mark.parametrize("size", [(128, 128), (257, 193)])
def test_fallback_victory_hand_uses_design_metrics_not_canvas_fitting(size):
    fonts = FontCollection(wingdings_fallback=True)
    request = replace(REQUEST, height=-490, width=436)
    scale = Fraction(size[0], 247), Fraction(size[1], 390)
    face = fonts.resolve(request)
    font = fonts.realize(request, face, scale)
    glyph = font.glyph("\u270c", 100000)
    # Measured original advance/bounds, independently of Noto or the WMF image.
    xscale = 436 * scale[0] / 1822
    yscale = round(490 * scale[1]) / 2048
    assert abs(glyph.size[0] - (1032 - 173) * xscale) < 3
    assert abs(glyph.size[1] - (1604 + 25) * yscale) < 3
    assert abs(glyph.bearing[0] - 173 * xscale) < 2
    assert abs(glyph.bearing[1] + 1604 * yscale) < 2
    assert abs(glyph.advance - 1203 * xscale) < 1


def test_source_unicode_face_retains_its_original_metrics():
    # Loading the Unicode face directly never applies Wingdings metrics.
    original = FontFace.from_path(Path(__file__).resolve().parents[2] / "src/fonts/NotoSansSymbols2-Regular.ttf")
    assert (original.units_per_em, original.average_width) == (1000, 830)


@pytest.mark.parametrize("angle", [0, 150, 900])
def test_wingdings_decorations_retain_nonzero_thickness_when_rotated(angle):
    fonts = FontCollection(wingdings_fallback=True)
    request = replace(REQUEST, height=-40, quality=2, underline=1, strikeout=1, escapement=angle)
    face = fonts.resolve(request)
    font = fonts.realize(request, face, (1, 1))
    # Native 40-pixel Wingdings: underline four pixels below baseline,
    # strikeout sixteen above it, each two pixels thick.
    assert font.decorations == ((-4, 2), (16, 2))
    dc = RasterContext(160, 160, fonts=fonts)
    dc.set_background_mode(1)
    dc.set_text_alignment(24)
    dc.select_object(dc.create_font(request))
    dc.ext_text_out(30, 110, b" ", advances=(90,))
    assert any(pixel != (255, 255, 255) for pixel in dc.image.get_flattened_data())
    if angle == 0:
        for y in (94, 95, 114, 115):
            assert dc.image.getpixel((60, y)) == (0, 0, 0)
        assert dc.image.getpixel((60, 110)) == (255, 255, 255)
