"""The oracle and local experiments must use the same controlled font."""

from fractions import Fraction
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.pens.areaPen import AreaPen
from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont
from PIL import ImageFont

from pillow_wmf import FontFace, Metafile, TraceContext, play


def test_committed_font_is_reproducible_and_loadable(load_script):
    factory = load_script("test_font.py")
    data = factory["font_bytes"]()
    assert data == factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    font = ImageFont.truetype(BytesIO(data), 40)
    assert font.getname() == (factory["FAMILY"], "Regular")
    assert font.getlength("A B") == 54


def test_committed_device_metrics_font_is_reproducible(load_script):
    factory = load_script("test_font.py")
    data = factory["device_font_bytes"]()
    assert data == factory["device_font_bytes"]() == factory["DEVICE_FONT_PATH"].read_bytes()
    with TTFont(BytesIO(data)) as font:
        assert font["name"].getDebugName(1) == "Pillow WMF Device Metrics"
        assert font["glyf"]["A"].coordinates == TTFont(factory["FONT_PATH"])["glyf"]["A"].coordinates


def test_committed_hinting_variants_are_reproducible(load_script):
    factory = load_script("test_font.py")
    plain = TTFont(factory["FONT_PATH"])
    for name, (family, flags, instructed) in factory["HINTING_VARIANTS"].items():
        data = factory["hinting_variant_bytes"](name)
        assert data == factory["FONT_PATH"].with_name(name).read_bytes()
        with TTFont(BytesIO(data)) as font:
            assert font["name"].getDebugName(1) == family
            assert font["head"].flags == flags
            for glyph in ("A", "B"):
                assert font["glyf"][glyph].coordinates == plain["glyf"][glyph].coordinates
                assert font["hmtx"][glyph] == plain["hmtx"][glyph]
                assert bool(font["glyf"][glyph].program.getBytecode()) == instructed


def test_committed_stub_fonts_are_reproducible(load_script):
    factory = load_script("stub_font.py")
    for path, family in factory["FAMILIES"].items():
        data = factory["font_bytes"](path)
        assert data == factory["font_bytes"](path) == path.read_bytes()
        with TTFont(BytesIO(data)) as font:
            assert font["name"].getDebugName(1) == family


def test_committed_variable_fonts_are_reproducible(load_script):
    factory = load_script("axis_font.py")
    for path, family in factory["FAMILIES"].items():
        data = factory["font_bytes"](path)
        assert data == factory["font_bytes"](path) == path.read_bytes()
        with TTFont(BytesIO(data)) as font:
            assert font["name"].getDebugName(1) == family
            assert {axis.axisTag for axis in font["fvar"].axes} == {"wght", "wdth"}


def test_committed_reach_font_is_reproducible(load_script):
    factory = load_script("reach_font.py")
    data = factory["font_bytes"]()
    assert data == factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    with TTFont(BytesIO(data)) as font:
        assert font["name"].getDebugName(1) == factory["FAMILY"]
        assert font["head"].unitsPerEm == 1024
        # Each letter's ink ends its reach past the advance of 4 pixels.
        for name, reach in factory["LETTERS"].items():
            assert (font["glyf"][name].xMax, font["hmtx"][name][0]) == (256 + reach, 256)
        assert font["hmtx"]["7"] == (448, 0)


def test_committed_device_width_variants_are_reproducible(load_script):
    factory = load_script("test_font.py")
    plain = TTFont(factory["FONT_PATH"])
    for name, (family, hdmx, ltsh, rounded) in factory["DEVICE_WIDTH_VARIANTS"].items():
        data = factory["device_width_variant_bytes"](name)
        assert data == factory["FONT_PATH"].with_name(name).read_bytes()
        with TTFont(BytesIO(data)) as font:
            assert font["name"].getDebugName(1) == family
            assert ("hdmx" in font, "LTSH" in font) == (hdmx, ltsh)
            assert bool(font["glyf"]["A"].program.getBytecode()) == rounded
            assert font["glyf"]["A"].coordinates == plain["glyf"]["A"].coordinates
            if hdmx:
                # The device advances are the linear ones rounded: A is 0.6 em.
                assert font["hdmx"].hdmx[13]["A"] == 8
                assert font["hdmx"].hdmx[15]["A"] == 9


def test_committed_digit_fonts_are_reproducible(load_script):
    factory = load_script("digits_font.py")
    for hinted, path, family in ((False, "FONT_PATH", "FAMILY"), (True, "HINTED_PATH", "HINTED_FAMILY")):
        data = factory["font_bytes"](hinted)
        assert data == factory["font_bytes"](hinted) == factory[path].read_bytes()
        with TTFont(BytesIO(data)) as font:
            assert font["name"].getDebugName(1) == factory[family]
            assert font["head"].unitsPerEm == 2048
            assert font["hmtx"]["one"] == font["hmtx"]["eight"] == (1024, 362)
            assert ("fpgm" in font) == ("hdmx" in font) == ("gasp" in font) == hinted
    for name, (family, pair) in factory["KERNED"].items():
        data = factory["font_bytes"](kerned=name)
        assert data == factory["FONT_PATH"].with_name(name).read_bytes()
        with TTFont(BytesIO(data)) as font:
            assert font["name"].getDebugName(1) == family
            assert font["kern"].kernTables[0].kernTable == {pair: factory["KERNING"]}
            assert "fpgm" not in font


def test_committed_gray_reach_font_is_reproducible(load_script):
    factory = load_script("gray_reach_font.py")
    data = factory["font_bytes"]()
    assert data == factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    reach = TTFont(load_script("reach_font.py")["FONT_PATH"])
    with TTFont(BytesIO(data)) as font:
        assert font["name"].getDebugName(1) == factory["FAMILY"]
        assert font["gasp"].gaspRange == {0xFFFF: 3}
        assert font["glyf"]["B"].coordinates == reach["glyf"]["B"].coordinates
        for name in ("B", "1", "3"):
            assert font["hmtx"][name] == reach["hmtx"][name]


def test_committed_reach_near_font_is_reproducible(load_script):
    factory = load_script("reach_near_font.py")
    data = factory["font_bytes"]()
    assert data == factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    with TTFont(BytesIO(data)) as font:
        assert font["name"].getDebugName(1) == factory["FAMILY"]
        # Each letter's ink starts its distance before the origin, which its left bearing says.
        for name, near in factory["LETTERS"].items():
            assert (font["glyf"][name].xMin, font["glyf"][name].xMax, font["hmtx"][name]) == (-near, 256, (256, -near))


def test_committed_reach_shapes_font_is_reproducible(load_script):
    factory = load_script("reach_shapes_font.py")
    data = factory["font_bytes"]()
    assert data == factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    with TTFont(BytesIO(data)) as font:
        assert font["name"].getDebugName(1) == factory["FAMILY"]
        glyphs = font.getGlyphSet()
        for name, (shape, reach) in factory["LETTERS"].items():
            pen = BoundsPen(glyphs)
            glyphs[name].draw(pen)
            # The ink ends its reach past the advance of 4 pixels, wherever its outline's points lie.
            assert (pen.bounds[2], font["hmtx"][name][0]) == (256 + reach, 256), (shape, reach)
            assert (font["glyf"][name].xMax > pen.bounds[2]) == (shape == "bulge")


def test_committed_accent_fonts_are_reproducible(load_script):
    factory = load_script("accent_font.py")
    for path, family in factory["FONTS"].items():
        data = factory["font_bytes"](family)
        assert data == factory["font_bytes"](family) == path.read_bytes()
        with TTFont(BytesIO(data)) as font:
            assert font["name"].getDebugName(1) == family
            assert bool(font["head"].flags & 8) == (family == factory["WHOLE_FAMILY"])
            glyf, cmap = font["glyf"], font.getBestCmap()
            for letters in factory["LETTERS"].values():
                assert len(letters) == len(factory["SPOTS"])
                assert all(glyf[cmap[ord(letter)]].isComposite() for letter in letters)


def test_committed_scan_font_is_reproducible(load_script):
    factory = load_script("scan_font.py")
    assert factory["font_bytes"]() == factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()


def test_committed_direction_fonts_are_reproducible(load_script):
    factory = load_script("direction_font.py")
    drawn = []
    for path, family in factory["FONTS"].items():
        data = factory["font_bytes"](family)
        assert data == factory["font_bytes"](family) == path.read_bytes()
        with TTFont(BytesIO(data)) as font:
            assert font["name"].getDebugName(1) == family
            glyphs, cmap = font.getGlyphSet(), font.getBestCmap()
            areas = {}
            for letter in factory["CURVED_CHARACTERS" if "Curves" in family else "CHARACTERS"]:
                glyphs[cmap[ord(letter)]].draw(pen := AreaPen(glyphs))
                areas[letter] = pen.value
            drawn.append(areas)
    # Counterclockwise is positive. Each letter has the same shape in both fonts, the other way round,
    # but for curves, whose points lie on whole units.
    assert drawn[0] == {letter: -area for letter, area in drawn[1].items()}
    assert drawn[2] == pytest.approx({letter: -area for letter, area in drawn[3].items()}, rel=0.01)
    assert [drawn[0][letter] < 0 for letter in "abcdefg"] == [True, False, True, False, False, True, False]


@pytest.mark.parametrize("script", ["samples_font.py", "moves_font.py", "across_font.py", "advance_font.py"])
def test_committed_fonts_with_and_without_instructions_are_reproducible(load_script, script):
    factory = load_script(script)
    for name in factory["FACES"]:
        data = factory["font_bytes"](name)
        assert data == factory["font_bytes"](name) == (factory["FONT_DIRECTORY"] / name).read_bytes()


def test_committed_composite_font_is_reproducible(load_script):
    factory = load_script("composite_font.py")
    data = factory["font_bytes"]()
    assert data == factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    with TTFont(BytesIO(data)) as font:
        assert font["name"].getDebugName(1) == factory["FAMILY"]
        glyf, cmap = font["glyf"], font.getBestCmap()
        # A places the comb 10 pixels right at 20 to the em, J 10.9 and 0.9 up; a and j the same without rounding.
        for letter, flags in (("A", factory["ROUND"]), ("a", 0)):
            for index in range(10):
                (component,) = glyf[cmap[ord(letter) + index]].components
                assert (component.glyphName, component.x, component.y) == ("comb", 500 + 5 * index, 5 * index)
                assert component.flags & 0x1E04 == flags
        # Every letter's left bearing is its ink's start, so that no phantom point moves it.
        for name in factory["LETTERS"]:
            assert font["hmtx"][name][1] == glyf[name].xMin


def test_committed_curve_font_is_reproducible(load_script):
    factory = load_script("curve_font.py")
    data = factory["font_bytes"]()
    assert data == factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    with TTFont(BytesIO(data)) as font:
        assert font["name"].getDebugName(1) == factory["FAMILY"]
        glyphs = font["glyf"]
        # The ring's outer contour has no on-curve point; the bowl two off-curve points in a row.
        assert list(glyphs["O"].flags[:4]) == [0, 0, 0, 0]
        assert list(glyphs["D"].flags) == [1, 1, 1, 0, 0, 1]
        assert not glyphs["O"].program.getBytecode()


def test_committed_postscript_font_is_reproducible(load_script):
    factory = load_script("cff_font.py")
    assert factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    assert factory["stems_font_bytes"]() == factory["FONT_PATH"].with_name("cff-stems.otf").read_bytes()
    assert factory["halves_font_bytes"]() == factory["FONT_PATH"].with_name("cff-halves.otf").read_bytes()
    factory = load_script("letters_font.py")
    assert factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    factory = load_script("stem_font.py")
    assert factory["font_bytes"]() == factory["FONT_PATH"].read_bytes()
    for font, letters in (("LETTERS", "letters"), ("STROKES", "strokes"), ("FORCED", "letters")):
        family, private, drawn = factory[f"{font}_FAMILY"], factory[font], factory[f"{letters}_programs"]
        assert factory["font_bytes"](family, private, drawn) == factory[f"{font}_PATH"].read_bytes()
    sideways = factory["font_bytes"](factory["SIDEWAYS_FAMILY"], factory["ZONES"], sideways=True)
    assert sideways == factory["SIDEWAYS_PATH"].read_bytes()
    family, private, drawn = factory["COLUMNS_FAMILY"], factory["STROKES"], factory["strokes_programs"]
    assert factory["font_bytes"](family, private, drawn, sideways=True) == factory["COLUMNS_PATH"].read_bytes()


@pytest.mark.parametrize(
    ("matrix", "bold"),
    [
        # The standard stem is 90 units wide, one and a half pixels at an em of 16.67.
        ((Fraction(16, 1000), 0, 0, Fraction(-16, 1000)), True),
        ((Fraction(17, 1000), 0, 0, Fraction(-17, 1000)), False),
        # Level ones are 60 units high.
        ((Fraction(10, 1000), 0, 0, Fraction(-24, 1000)), True),
        ((Fraction(10, 1000), 0, 0, Fraction(-26, 1000)), False),
        ((0, Fraction(16, 1000), Fraction(16, 1000), 0), True),
    ],
)
def test_postscript_fonts_can_force_small_letters_to_be_bold(matrix, bold):
    fonts = Path(__file__).resolve().parents[1] / "fonts"
    assert FontFace.from_path(fonts / "forced.otf").forces_bold(matrix) is bold
    assert not FontFace.from_path(fonts / "hinted.otf").forces_bold(matrix)


def test_font_metrics_distinguish_layout_from_ink_bounds(load_script):
    factory = load_script("test_font.py")
    with TTFont(BytesIO(factory["font_bytes"]())) as font:
        assert font.getBestCmap() == {32: "space", 65: "A", 66: "B"}
        assert font["head"].unitsPerEm == 1000
        assert (font["OS/2"].usWinAscent, font["OS/2"].usWinDescent) == (900, 300)
        assert font["hmtx"]["B"] == (450, -50)
        assert font["glyf"]["B"].yMin == -200
        assert not font["glyf"]["A"].program.getBytecode()


def test_text_probe_uses_roundtrippable_wmfs_and_the_controlled_font(load_script):
    factory = load_script("text_probe_cases.py")
    probes = list(factory["cases"]())
    assert len(probes) == 5
    for _, recorder in probes:
        source = recorder.to_bytes()
        metafile = Metafile.from_bytes(source)
        assert metafile.to_bytes() == source
        context = TraceContext()
        assert play(metafile, context, strict=True) == ()
        font = next(call.kwargs["font"] for call in context.calls if call.name == "create_font")
        assert font.face_name.data.rstrip(b"\0") == b"Pillow WMF Test"
        assert font.quality == 3  # NONANTIALIASED_QUALITY
        assert sum(call.name in {"text_out", "ext_text_out"} for call in context.calls) == 4
