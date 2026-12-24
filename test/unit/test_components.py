"""Where the components of composite glyphs go: ``test/fonts/composite.ttf`` places a comb by known offsets."""

from fractions import Fraction
from pathlib import Path

import pytest

from pillow_wmf import FontFace
from pillow_wmf.components import (
    SIXTEENTHS,
    UNROUNDED,
    WHOLE,
    Component,
    _components,
    offset_grids,
    scaled_offsets,
    sized_offsets,
    to_grid,
)

ROOT = Path(__file__).resolve().parents[2]
# 16.16 pixels per unit at 20 pixels to an em of 1000.
SCALE = 83886
# What FreeType rounds offsets to without instructions, and with them.
PLAIN, HINTED = (UNROUNDED, UNROUNDED), (UNROUNDED, WHOLE)


@pytest.fixture(scope="module")
def face():
    return FontFace.from_path(ROOT / "test/fonts/composite.ttf")


def shifts(face, character, applied=PLAIN):
    return face.composites.contour_shifts(face.cmap[ord(character)], sized_offsets(SCALE, SCALE, applied=applied))


def test_halves_round_up():
    assert [to_grid(value) for value in (-33, -32, 31, 32, 95, 96)] == [-64, 0, 0, 64, 64, 128]


def test_damaged_components_are_none():
    assert _components(b"\xff\xff" + bytes(8) + b"\x00\x23\x00") == ((), 0)


def test_offsets_round_to_whole_pixels_only_where_the_component_asks(face):
    # F places the comb 10.5 pixels across and 0.5 up, f the same without rounding.
    assert shifts(face, "F") == ((32, 32),) * 3
    assert shifts(face, "f") is None
    # P places it 5.5 pixels left and 0.5 down: halves go up.
    assert shifts(face, "P") == ((32, 32),) * 3
    # Hinted, FreeType has already rounded down the em, or both ways.
    assert shifts(face, "F", HINTED) == ((32, 0),) * 3
    assert shifts(face, "F", (WHOLE, WHOLE)) is None
    # ClearType rounds to sixteenths across: 10.5 pixels are some, and 10.1 (646 sixty-fourths) are not.
    offsets = sized_offsets(SCALE, SCALE, applied=HINTED, grids=offset_grids(cleartype=True))
    assert face.composites.contour_shifts(face.cmap[ord("F")], offsets) is None
    assert face.composites.contour_shifts(face.cmap[ord("B")], offsets) == ((2, 0),) * 3
    # Slanted, it does so down the em as well. FreeType rounded 0.5 pixels to one.
    offsets = sized_offsets(SCALE, SCALE, applied=HINTED, grids=offset_grids((1, 0, 0.34, 1), cleartype=True))
    assert face.composites.contour_shifts(face.cmap[ord("F")], offsets) == ((0, -32),) * 3
    assert offset_grids((0, 1, -1, 0), cleartype=True) == (WHOLE, SIXTEENTHS)


def test_each_level_of_a_composite_of_composites_rounds_its_own_offset(face):
    # The inner comb lies 0.4 pixels across and up (25.6 sixty-fourths, scaled as 26), the outer 10.4 further.
    assert shifts(face, "1") == ((-26 - 26, -26 - 26),) * 3
    assert shifts(face, "2") == ((-26, -26),) * 3
    assert shifts(face, "3") == ((-26, -26),) * 3


def test_a_matched_point_moves_its_component_with_the_point(face):
    composites = face.composites
    index = face.cmap[ord("Z")]
    assert composites.size(index) == (4, 16)
    assert composites.contour_shifts(index, sized_offsets(SCALE, SCALE, applied=PLAIN)) is None

    def offset(component: Component):
        return (0, 0, 64, 0) if component.glyph == composites.components(index)[0].glyph else (0, 0, 0, 0)

    # The comb moves a pixel, and the dot on its point with it.
    assert composites.contour_shifts(index, offset) == ((64, 0),) * 4


def test_glyphs_drawn_by_the_scan_rules_take_rounded_offsets(face):
    font = face.at_size(20)
    comb, placed = font.glyph("|", 10**6), font.glyph("F", 10**6)
    assert placed.pixels == comb.pixels
    # 10.5 pixels across and 0.5 up, as whole pixels.
    assert placed.bearing == (comb.bearing[0] + 11, comb.bearing[1] - 1)


def test_scaled_offsets_are_scaled_by_themselves(face):
    """Outlines in font units keep FreeType's offset there, and are placed by the offset scaled and rounded."""
    offsets = scaled_offsets(lambda x, y: (x * 2, y * 3), grids=(WHOLE, UNROUNDED))
    assert face.composites.contour_offsets(face.cmap[ord("f")], offsets) == ((525, 25, 1050, 75),) * 3
    assert face.composites.contour_offsets(face.cmap[ord("F")], offsets) == ((525, 25, 1024, 75),) * 3
    assert face.composites.contour_offsets(face.cmap[ord("|")], offsets) is None


@pytest.fixture(scope="module")
def parts():
    return FontFace.from_path(ROOT / "test/fonts/parts.ttf")


def test_the_fonts_of_scaled_parts_are_reproducible(load_script):
    script = load_script("parts_font.py")
    assert all(script["font_bytes"](family) == path.read_bytes() for family, path in script["FACES"].items())


@pytest.mark.parametrize(
    ("name", "instructed"), [("parts", ""), ("parts-hinted", "KLOP")], ids=["plain", "with instructions"]
)
def test_a_glyphs_origin_is_its_own_or_that_of_the_part_that_lends_its_metrics(name, instructed):
    """The post begins 192 units past its side bearing. In M and P the origin is at the outline's bearing."""
    face = FontFace.from_path(ROOT / f"test/fonts/{name}.ttf")
    origins = {letter: face.composites.origin(face.cmap[ord(letter)]) for letter in "KLMNOP"}
    assert origins == {"K": 192, "L": 192, "M": 0, "N": 192, "O": 192, "P": 0}
    run = [letter for letter in origins if face.composites.instructed_origin(face.cmap[ord(letter)])]
    assert run == list(instructed)


def test_the_origin_of_each_part_is_rounded_by_itself(parts):
    """At a pixel to 128 units the post's origin is at one and a half, and both it and its letter's go to two."""
    offsets = sized_offsets(0x8000, 0x8000, applied=PLAIN)
    assert parts.composites.contour_offsets(parts.cmap[ord("K")], offsets) == ((-96, 0, -96, 0), (224, 0, 192, 0))
    assert parts.composites.contour_offsets(parts.cmap[ord("K")], offsets, origins=False) == (
        (0, 0, 0, 0),
        (320, 0, 320, 0),
    )


def test_parts_with_a_scale_are_rounded_once(parts):
    """Black and white bars of ``B``, at 0.81 of their size, against the same scale applied by hand."""
    index = parts.cmap[ord("B")]
    found = parts.composites.scaled(index, lambda _: [[(100, 7)]] * 6)
    assert list(found) == [*range(6)]
    part, points = found[0]
    assert points == [(100, 7)]
    assert not part.mirrored
    assert part.exact(100, 7) == (Fraction(100 * round(0.81 * 0x4000), 0x4000), 7)
    assert part.rounded(100, 7) == (81, 7)
    assert parts.composites.scaled(parts.cmap[ord("A")], None) == {}


def test_mirrored_parts_are_rounded_down(parts):
    found = parts.composites.scaled(parts.cmap[ord("G")], lambda _: [[(100, 7)]])
    part, _ = found[0]
    assert part.mirrored
    assert (part.rounded(101, 0)[0], part.mirrored_place(101, 0)) == (-82, -82)
    assert (part.rounded(99, 0)[0], part.mirrored_place(99, 0)) == (-80, -81)


def test_grayscale_masks_leave_out_columns_that_no_sample_covers(face):
    """A post ends 13 pixels and a 25th past its origin: no sample of 4 a pixel reaches the 14th pixel.

    At 6 25ths one does.
    """
    font = face.at_size(20, quality=4)
    short, long = font.glyph("\u00c1", 10**6), font.glyph("\u00c2", 10**6)
    assert short.bearing[0] + short.size[0] == 13
    assert long.bearing[0] + long.size[0] == 14
