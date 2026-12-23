"""Components lie where GDI puts them, however much FreeType rounds their offsets: that depends on its version."""

from functools import partial
from io import BytesIO
from pathlib import Path

import freetype as ft
import pytest
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables.ttProgram import Program

from pillow_wmf import FontFace
from pillow_wmf.components import INSTRUCTIONS, ROUND_XY, WHOLE, to_grid
from pillow_wmf.emfplus.glyphs import GlyphSource, Smoothing
from pillow_wmf.font_scaler import fix_mul
from pillow_wmf.freetype_face import Face, load_placed

PATH = Path(__file__).resolve().parents[2] / "test/fonts/composite.ttf"
CHARACTERS = "ABDEFHIJbfPSUVWXYZz01234\u00cb"
MOST = 10**6


def altered(change) -> bytes:
    font, stream = TTFont(PATH), BytesIO()
    change(font)
    font.save(stream)
    return stream.getvalue()


def program(*instructions) -> Program:
    result = Program()
    result.fromAssembly(list(instructions))
    return result


def hinted(font) -> None:
    """EMF+ text looks at the grid only for a font with instructions."""
    font["fpgm"] = newTable("fpgm")
    font["fpgm"].program = program("PUSHB[ ]", "0", "POP[ ]")


def moved_origins(font) -> None:
    """The components and the glyphs they make start elsewhere than their left side bearings say."""
    hinted(font)
    for name, (advance, bearing) in font["hmtx"].metrics.items():
        font["hmtx"].metrics[name] = advance, bearing - (7 if font["glyf"][name].isComposite() else 4)


def rounding(monkeypatch, face, across, down) -> None:
    """Have FreeType leave hinted glyphs as if it rounded offsets ``across`` and ``down`` the em, or did not."""
    load = Face.load_glyph

    def loaded(self, index, flags):
        load(self, index, flags)
        if flags & (ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_HINTING):
            return

        def offset(component, *_, across=across, down=down):
            x, y = map(fix_mul, component.offset(), (self.size.x_scale, self.size.y_scale))
            asks = component.flags & ROUND_XY
            return x, y, to_grid(x) if asks and across else x, to_grid(y) if asks and down else y

        if face.composites.contour_shifts(index, partial(offset, across=True, down=True)) is None:
            return
        dropout = self.glyph.outline.flags
        # Without hinting it never rounds.
        load(self, index, flags | ft.FT_LOAD_NO_HINTING)
        self.glyph.outline._FT_Outline.flags = dropout
        shifts, points = face.composites.contour_shifts(index, offset), self.glyph.outline._FT_Outline.points
        start = 0
        for end, (x, y) in zip(self.glyph.outline.contours, shifts or (), strict=False):
            for at in range(start, end + 1):
                points[at].x, points[at].y = points[at].x + x, points[at].y + y
            start = end + 1

    monkeypatch.setattr(Face, "load_glyph", loaded)


def drawn(face) -> dict:
    """The characters through GDI and through EMF+ in every way of smoothing."""
    glyphs = {}
    for quality in (3, 4, 5):
        font = face.at_size(20, quality=quality)
        glyphs |= {(quality, character): font.glyph(character, MOST) for character in CHARACTERS}
    for smoothing in Smoothing:
        for lean in (False, True):
            source = GlyphSource.create(face, (20 << 16, 0, 0, 20 << 16), 20, smoothing=smoothing, oblique=lean)
            glyphs |= {
                (smoothing, lean, character): source.mask(face.cmap[ord(character)], 0, 0, MOST)
                for character in CHARACTERS
            }
    return {key: (glyph.size, glyph.bearing, glyph.pixels) for key, glyph in glyphs.items()}


@pytest.mark.parametrize("change", [hinted, moved_origins])
@pytest.mark.parametrize("across", [False, True])
@pytest.mark.parametrize("down", [False, True])
def test_glyphs_are_the_same_whatever_freetype_rounds(monkeypatch, change, across, down):
    data = altered(change)
    wanted = drawn(FontFace(data))
    face = FontFace(data)
    rounding(monkeypatch, face, across, down)
    found = drawn(face)
    # FreeType is trusted to round down the em in smoothed glyphs, as every version does.
    smoothed = {4, 5, *(way for way in Smoothing if way.target != ft.FT_LOAD_TARGET_MONO)}
    assert [key for key in wanted if found[key] != wanted[key] and (down or key[0] not in smoothed)] == []


def placed_post(*instructions, prep=(), width=20) -> tuple[int, int]:
    """Where a post whose corner is a pixel across goes, placed 10.2 pixels across and 0.1 up by a glyph with these
    instructions, in a font that rounds the ``width`` of its em."""

    def change(font):
        pen = TTGlyphPen(None)
        pen.moveTo((50, 0))
        for corner in ((50, 500), (150, 500), (150, 0)):
            pen.lineTo(corner)
        pen.closePath()
        font["glyf"]["comb"] = pen.glyph()
        placed = TTGlyphPen(font["glyf"].glyphs)
        placed.addComponent("comb", (1, 0, 0, 1, 510, 5))
        glyph = font["glyf"][font.getBestCmap()[ord("F")]] = placed.glyph()
        glyph.components[-1].flags |= ROUND_XY | INSTRUCTIONS
        glyph.program = program(*instructions)
        font["hmtx"].metrics |= {"comb": (1000, 50), font.getBestCmap()[ord("F")]: (1000, 560)}
        font["head"].flags |= 8
        font["maxp"].maxSizeOfInstructions = font["maxp"].maxStackElements = 100
        if prep:
            font["prep"] = newTable("prep")
            font["prep"].program = program(*prep)

    face = FontFace(altered(change))
    font = face.at_size(20, quality=3).font
    font.set_char_size(round(width * 64), 20 * 64)
    flags = ft.FT_LOAD_TARGET_MONO | ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP
    load_placed(font, face.cmap[ord("F")], flags, face.composites, (WHOLE, WHOLE))
    return min(font.glyph.outline.points)


# Round the corner across the em, and take the post along.
ALIGN = "SVTCA[1]", "PUSHB[ ]", "0", "0", "MDAP[1]", "SHC[1]"


def test_a_component_stays_where_the_instructions_of_its_glyph_put_it():
    # Not moved, it goes 10 pixels across.
    assert placed_post("SVTCA[1]") == (11 * 64, 0)
    # On a whole pixel, it is not rounded again.
    assert placed_post(*ALIGN) == (11 * 64, 0)
    # The instructions want it between two.
    assert placed_post("RTHG[ ]", *ALIGN) == (11 * 64 + 32, 0)


def test_offsets_are_rounded_both_ways_where_a_font_turns_its_instructions_off():
    assert placed_post(*ALIGN, prep=("PUSHB[ ]", "1", "1", "INSTCTRL[ ]")) == (11 * 64, 0)


def test_offsets_are_scaled_as_the_font_scales_its_points():
    assert placed_post("SVTCA[1]", width=19.6) == (11 * 64, 0)
