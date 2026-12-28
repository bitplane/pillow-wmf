"""How outlines of PostScript fonts are scanned, smoothed and spaced."""

from fractions import Fraction
from io import BytesIO
from math import ceil, floor, inf, nan, radians, tan
from pathlib import Path
from types import SimpleNamespace

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.ttLib import TTFont

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.constants import TA_BASELINE
from pillow_wmf.emfplus.glyphs import GlyphSource, Smoothing
from pillow_wmf.font_scaler import lines_per_em, postscript_slant, stem_scales
from pillow_wmf.font_tables import STANDARD_STEM, StandardStems
from pillow_wmf.freetype_face import Face
from pillow_wmf.outline_scan import covered_runs, scan_outline, touched_runs
from pillow_wmf.postscript_outline import (
    PlainOutline,
    covering_samples,
    postscript_contours,
    stem_darkening,
    stem_width,
    whole_advance,
)
from pillow_wmf.postscript_scan import scan
from pillow_wmf.smoothing import gray_levels, smeared_samples
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[2] / "test/fonts"


def box(left, bottom, right, top):
    return [(left, bottom), (left, top), (right, top), (right, bottom)]


def font(*, letters=None, box_=(0, -200, 700, 800), private=None, advance=500):
    """A font of 1000 units an em whose letters are contours of straight lines."""
    letters = letters or {"A": [box(100, 0, 300, 700)]}
    builder = FontBuilder(1000, isTTF=False)
    names = [".notdef", *letters]
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({ord(name): name for name in letters})
    strings = {}
    for name in names:
        pen = T2CharStringPen(advance, None)
        for first, *others in letters.get(name, ()):
            pen.moveTo(first)
            for point in others:
                pen.lineTo(point)
            pen.closePath()
        strings[name] = pen.getCharString()
    builder.setupCFF("Lines", {}, strings, private or {})
    builder.setupHorizontalMetrics(dict.fromkeys(names, (advance, 0)))
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Lines", "styleName": "Regular"})
    builder.setupOS2(usWinAscent=800, usWinDescent=200, usWeightClass=400, ulCodePageRange1=1)
    builder.setupPost()
    table = builder.font["head"]
    table.xMin, table.yMin, table.xMax, table.yMax = box_
    builder.font.recalcBBoxes = False
    saved = BytesIO()
    builder.save(saved)
    return FontFace(saved.getvalue())


def levels(face, text=b"A", *, em, quality=4, opaque=False, **style):
    """What isn't blank around the origin of a text: the darkness of its pixels."""
    dc = RasterContext(120, 120, fonts=FontCollection([face]))
    style = {"orientation": style.get("escapement", 0)} | style
    dc.select_object(dc.create_font(Font(height=-em, quality=quality, face_name=face.family.encode(), **style)))
    dc.set_text_alignment(TA_BASELINE)
    dc.set_background_mode(2 if opaque else 1)
    dc.set_background_color(0x808080)
    dc.text_out(60, 60, text)
    image = dc.image.convert("L")
    pixels = ((x, y) for y in range(120) for x in range(120))
    return {(x - 60, y - 60): 255 - value for x, y in pixels if (value := image.getpixel((x, y))) != 255}


def columns(pixels):
    return min(x for x, _ in pixels), max(x for x, _ in pixels) + 1


def rows(pixels):
    return min(y for _, y in pixels), max(y for _, y in pixels) + 1


# Hints would round these stems to one or two pixels. The last two hold no pixel's centre; their middles count.
@pytest.mark.parametrize(
    ("left", "right", "expected"), [(40, 160, (0, 2)), (60, 160, (1, 2)), (60, 130, (0, 1)), (70, 140, (1, 2))]
)
def test_unsmoothed_stems_are_scanned_where_they_lie(left, right, expected):
    face = font(letters={"A": [box(left, 0, right, 700)]})
    assert columns(levels(face, em=10, quality=3)) == expected


# Where a font's stems are 1.4 pixels wide, upright edges take .11 of a pixel, and .07 where they are 1.1 wide. Those of
# 1.6 take nothing, nor do those of a font that states none. What loses all keeps its middle, and what is along the level edges stays.
@pytest.mark.parametrize(
    ("private", "left", "right", "expected"),
    [
        ({"StdVW": 140}, 145, 460, (2, 4)),
        ({"StdVW": 110}, 145, 460, (2, 5)),
        ({"StdVW": 160}, 145, 460, (1, 5)),
        ({}, 145, 460, (1, 5)),
        ({"StdHW": 140}, 100, 455, (1, 4)),
        ({"StdVW": 60, "StdHW": 160}, 145, 460, (1, 5)),
        ({"StdVW": 140}, 145, 155, (1, 2)),
    ],
)
def test_letters_with_thin_stems_lose_what_is_just_inside_their_edges(private, left, right, expected):
    covered = levels(font(letters={"A": [box(left, 0, right, 700)]}, private=private), em=10, quality=3)
    assert columns([(x, y) for x, y in covered if y == -4]) == expected
    assert columns(covered) == (1, floor(right / 100 + 0.5) if right > 200 else 2)


def test_slanted_edges_lose_more():
    # The left edge leans by a quarter of a pixel a row and the right one stands.
    upright, slanted = (
        levels(
            font(letters={"A": [[(100, 0), (top, 700), (600, 700), (600, 0)]]}, private={"StdVW": 50}), em=10, quality=3
        )
        for top in (100, 275)
    )
    assert [min(x for x, y in upright if y == row) for row in range(-7, 0)] == [1] * 7
    assert [min(x for x, y in slanted if y == row) for row in range(-7, 0)] == [3, 3, 2, 2, 2, 2, 1]


def test_an_edge_that_leans_by_just_52_and_a_half_degrees_loses_as_much_as_a_flatter_one():
    def rows(lean):
        left, right = [8995 + lean * row for row in (0, 4)], [140067 + lean * row for row in (0, 4)]
        corners = [(left[0], 0x4000), (right[0], 0x4000), (right[1], 0x44000), (left[1], 0x44000)]
        return scan([corners], shift=0xB800)

    assert rows(85408) == rows(85409) != rows(85407)


def test_what_edges_take_leaves_no_gaps():
    # A roof so flat that its edges take all of the third and the sixth column.
    roof = [(0, 560), (400, 700), (800, 560), (800, 655), (400, 795), (0, 655)][::-1]
    covered = levels(font(letters={"A": [roof]}, private={"StdVW": 90}, box_=(0, 0, 800, 800)), em=10, quality=3)
    assert columns(covered) == (0, 8)
    assert {x for x, _ in covered} == set(range(8))


def test_points_are_not_rounded_to_a_64th_of_a_pixel():
    # Rounded, the edge would lie on the first pixel's centre and cover it.
    outline = PlainOutline([(517, 0), (517, 2048), (2048, 2048), (2048, 0)], [1] * 4, [3])
    (contour,) = postscript_contours(outline, (1 / 1024, 0, 0, -1 / 1024), 1024)
    assert min(x for x, _ in contour) == Fraction(517, 16)
    assert min(x for x, _ in scan_outline([contour], dropout=False)) == 1


def test_the_outlines_of_a_style_lie_between_whole_units():
    """The A's right edge is 40 of the 60 units at 700 further than at 400, or nearly."""
    style = next(face for face in FontFace.from_path(FONTS / "weights.otf").listed() if face.weight == 600).face
    outline = PlainOutline.load(Face.outlines(style.data, index=style.index), 2)
    assert sorted({float(x) for x, _ in outline.points}) == [50, pytest.approx(190, abs=0.01)]
    assert {y for _, y in outline.points} == {0, 700}


@pytest.mark.parametrize(
    ("matrix", "gdi", "plus"),
    [
        ((0.01, 0, 0, -0.01), 10, 10),
        ((0.03, 0, 0, -0.01), 30, 10),
        ((0, 0.03, 0.01, 0), 30, 10),
        # The smaller part of a side counts a third, a little more than the square root gives.
        ((0.01, 0.005, 0, -0.01), 11.68, 10),
        ((0.008, 0.006, 0.006, -0.008), 10.02, 10.02),
    ],
)
def test_an_em_is_measured_along_its_longer_side(matrix, gdi, plus):
    """In GDI. GDI+ takes the shorter one."""
    assert float(lines_per_em(matrix, 1000)) == pytest.approx(gdi, abs=0.02)
    assert float(lines_per_em(matrix, 1000, plus=True)) == pytest.approx(plus, abs=0.02)
    assert float(lines_per_em(matrix, 1000, 4)) == pytest.approx(4 * gdi, abs=0.04)


@pytest.mark.parametrize(
    ("matrix", "fitted", "scales"),
    [
        ((0.03, 0, 0, -0.01), True, (0.03, 0.01)),
        ((0, 0.03, 0.01, 0), True, (0.01, 0.03)),
        ((0.02, 0.01, 0, -0.01), True, (0.02, 0.01)),
        # Letters that turn, that aren't fitted, and that are tiny.
        ((0.008, 0.006, 0.006, -0.02), True, (0.01, 0.01)),
        ((0.03, 0, 0, -0.01), False, (0.03, 0.03)),
        ((0.003, 0, 0, -0.002), True, (0.003, 0.003)),
    ],
)
def test_stems_are_measured_along_their_own_width_in_fitted_letters(matrix, fitted, scales):
    assert tuple(map(float, stem_scales(matrix, 1000, fitted=fitted))) == pytest.approx(scales, abs=3e-5)


def test_small_contours_between_two_rows_of_centres_are_dropped():
    scale = 1 / 1000
    level = PlainOutline([(0, 600), (0, 1400), (5000, 1400), (5000, 600)], [1] * 4, [3])
    slanted = PlainOutline([(0, 600), (0, 1400), (5000, 1600), (5000, 800)], [1] * 4, [3])
    assert postscript_contours(level, (scale, 0, 0, -scale), 100_000) == []
    assert len(postscript_contours(slanted, (scale, 0, 0, -scale), 100_000)) == 1
    assert len(postscript_contours(level, (scale, 0, 0, -scale), 400_000)) == 1


# A quarter of a circle, whose radius is so many samples, in letters of so many samples an em.
@pytest.mark.parametrize(
    ("radius", "size", "lines"),
    [(10, 10, 8), (10, 20, 6), (10, 49, 4), (10, 50, 8), (10, 399, 8), (10, 400, 2), (50, 400, 6), (50, 1000, 4)],
)
def test_the_lines_of_curves_go_by_the_size_of_the_letters(radius, size, lines):
    handle = 552 * radius
    points = [(0, 0), (1000 * radius, 0), (1000 * radius, handle), (handle, 1000 * radius), (0, 1000 * radius)]
    scale = 1 / 1024
    points = [(x * 1.024, y * 1.024) for x, y in points]
    outline = PlainOutline(points, [1, 1, 2, 2, 1], [4])
    (contour,) = postscript_contours(outline, (scale, 0, 0, -scale), size * 1024)
    (smoothed,) = postscript_contours(outline, (scale / 4, 0, 0, -scale / 4), size * 1024, 4)
    assert (len(contour) - 2, len(smoothed) - 2) == (lines, lines)


def square(left, top, right, bottom):
    """A contour with its corners in 64ths, clockwise."""
    return [(left, top), (right, top), (right, bottom), (left, bottom)]


@pytest.mark.parametrize(
    ("contours", "expected"),
    [
        ([square(64, 64, 128, 128)], [(1, 1, 2)]),
        ([square(63, 64, 129, 128)], [(1, 0, 3)]),
        ([square(64, 63, 128, 129)], [(0, 1, 2), (1, 1, 2), (2, 1, 2)]),
        ([square(70, 70, 71, 71)], [(1, 1, 2)]),
        ([[(0, 0), (192, 64), (0, 64)]], [(0, 0, 3)]),
        ([[(0, 32), (192, 96), (0, 96)]], [(0, 0, 2), (1, 0, 3)]),
        # A hole counts what the ink around it doesn't touch.
        ([square(0, 0, 320, 64), square(60, 0, 200, 64)[::-1]], [(0, 0, 1), (0, 3, 5)]),
        ([square(0, 0, 64, 64), square(64, 0, 128, 64)], [(0, 0, 2)]),
        # The tip of a flat rhombus that sticks out of a square a little way.
        ([square(0, 0, 200, 64), [(0, 32), (96, 0), (288, 32), (96, 64)]], [(0, 0, 5)]),
        ([[(0, 0), (100, 0)]], []),
        ([], []),
    ],
)
def test_touched_pixels(contours, expected):
    assert touched_runs(contours) == covered_runs(contours, touched=True) == expected
    pixels = {(column, row) for row, start, stop in expected for column in range(start, stop)}
    mirrored = [contour[::-1] for contour in contours]
    assert scan_outline(contours, touched=True) == pixels
    assert scan_outline(mirrored, touched=True) == pixels
    finer = {(column // 4, row // 4) for row, *ends in touched_runs(contours, (4, 4)) for column in range(*ends)}
    assert finer == pixels


def test_lines_that_leave_a_row_beside_a_pixel_touch_it():
    # A part of the "e" of Nimbus Roman at 72 pixels: exactly, the line leaves the row at 148.99998 pixels.
    x, y, next_x, next_y = (Fraction(value, 64) for value in (619343, -121559, 595695, -125015))
    contour = [(x, y), (next_x, next_y), (next_x, y)]
    assert touched_runs([contour]) == [(-31, 145, 150), (-30, 145, 152)]


@pytest.mark.parametrize(
    ("quality", "em", "expected"), [(3, 400, (10, 20)), (3, 401, (9, 21)), (4, 99, (10, 20)), (4, 100, (9, 21))]
)
def test_large_letters_cover_all_that_they_touch(quality, em, expected):
    # A stem that reaches into two pixels or samples beside those whose centres it covers.
    finer = 4 if quality == 4 else 1
    first, last = 10 * finer - 0.5, 20 * finer + 0.5
    left, right = floor(first * 1000 / em / finer) + 1, ceil(last * 1000 / em / finer) - 1
    face = font(letters={"A": [box(left, 0, right, 100)]})
    assert columns(levels(face, em=em, quality=quality)) == expected


@pytest.mark.parametrize(("stem", "em", "samples"), [(50, 40, 16), (50, 20, 16), (50, 10, 7), (50, 4, 3), (1, 10, 2)])
def test_a_pixel_is_covered_by_as_many_samples_as_the_standard_stem(stem, em, samples):
    assert covering_samples(stem, em / 1000) == samples


# The parts of a slanted unit are rounded each on its own, which decides about stems of exactly half a pixel.
@pytest.mark.parametrize(
    ("along", "samples"),
    [((536.68, 375.787), 8), ((421.169, 501.931), 7), ((327.593, 567.406), 7), ((655.36, 0), 7)],
)
def test_the_standard_stem_of_slanted_text_follows_the_rounded_matrix(along, samples):
    assert covering_samples(50, *(part / 65536 for part in along)) == samples


# 8 up to two samples' stem and 5 between four and seven, with more in between and fewer beyond.
@pytest.mark.parametrize(
    ("stem", "along", "added"),
    [(50, (0, 0), 8), (50, (0.04, 0), 8), (50, (0.06, 0), 7), (50, (0.08, 0), 5), (50, (0.14, 0), 5)]
    + [(50, (0.158, 0), 3), (50, (0.18, 0), 0), (200, (0.158, 0), 0), (50, (0, -0.06), 7)]
    # Without a standard stem, that of a slanted em is somewhat wider, and any other a little.
    + [(50, (0.066, 0.022), 6), (None, (0.066, 0.022), 5), (50, (0.176, 0), 1), (None, (0.176, 0), 0)],
)
def test_gray_text_of_gdiplus_widens_thin_stems(stem, along, added):
    assert stem_darkening(stem_width(stem, 1000, *along)) == added


def test_gray_levels_of_thin_stems_are_raised():
    runs = [(row, 0, 2) for row in range(4)]
    assert gray_levels(runs)[2] == bytes([7])
    assert gray_levels(runs, covering=16)[2] == bytes([8])
    assert gray_levels(runs, covering=8)[2] == gray_levels(runs, covering=3)[2] == bytes([15])


def test_a_thin_standard_stem_makes_smoothed_text_darker():
    letters = {"A": [box(100, 0, 125, 700)]}
    thin, usual = (levels(font(letters=letters, private={"StdVW": width}), em=20) for width in (20, 100))
    assert thin.keys() == usual.keys()
    assert sum(thin.values()) > 1.5 * sum(usual.values())


@pytest.mark.parametrize(
    ("private", "stem"),
    [
        ({"StdVW": 80, "StdHW": 60}, 80),
        ({"StdHW": 60}, 60),
        ({}, STANDARD_STEM),
        ({"StdVW": 0}, STANDARD_STEM),
        ({"StdVW": -5, "StdHW": 60}, 60),
        ({"StdVW": []}, STANDARD_STEM),
        ({"StdVW": [70, 20]}, 70),
        ({"StdVW": inf}, 0x7FFF),
        ({"StdVW": nan}, STANDARD_STEM),
    ],
)
def test_standard_stem_of_a_private_dictionary(private, stem):
    assert StandardStems._stated([SimpleNamespace(**private)])[0] == stem


def test_standard_stems_by_glyph():
    stems = StandardStems((80, 20), (0, 1, 7))
    assert [stems[glyph] for glyph in range(4)] == [80, 20, STANDARD_STEM, 80]
    # A dictionary without a standard width goes by its least usual one.
    dictionaries = SimpleNamespace(StdVW=80, StdHW=60), SimpleNamespace(StemSnapV=[30, 20], StdHW=[60, 2])
    read = StandardStems._stated(dictionaries, (0, 1))
    assert [read.stated(glyph) for glyph in range(2)] == [(80, 60), (20, 60)]
    assert [read[glyph] for glyph in range(2)] == [80, 60]
    # In GDI+ that comes after the width of the other direction.
    assert [read.stated(glyph, plus=True) for glyph in range(2)] == [(80, 60), (60, 60)]


@pytest.mark.parametrize(
    ("private", "covering", "darkening"),
    [
        ({"StdVW": 83, "StdHW": 38}, 76, 83),
        ({"StdVW": 40, "StdHW": 60}, 60, 40),
        ({"StdHW": 60}, 60, 60),
        ({}, STANDARD_STEM, None),
    ],
)
def test_gdiplus_darkens_by_the_upright_stems_alone(private, covering, darkening):
    stems = StandardStems._stated([SimpleNamespace(**private)])
    assert (stems[0], stems.darkening(0)) == (covering, darkening)


def test_thin_level_stems_do_not_make_gray_text_of_gdiplus_darker():
    """At 24 pixels a letter gets wider by 3 samples of 16 for stems of 83 units, and by 4 for those of 76."""

    def ink(upright, level):
        face = font(private={"StdVW": upright, "StdHW": level})
        source = GlyphSource.create(face, (24 << 16, 0, 0, 24 << 16), 24, smoothing=Smoothing.GRAY, hinted=False)
        return source.mask(face.cmap[ord("A")], 0, 0, 1 << 20).pixels

    assert ink(83, 38) == ink(83, 83) != ink(76, 76)


def test_gdiplus_scans_a_contour_from_the_point_where_the_font_starts_it(monkeypatch):
    """The scan of PostScript outlines depends on it, unlike that of TrueType's; see ``turning_arcs``."""
    face = font()
    source = GlyphSource.create(face, (24 << 16, 0, 0, 24 << 16), 24, smoothing=Smoothing.GRAY)
    index = face.cmap[ord("A")]
    outline = source._sample_contours(index, *source.smoothing.samples, bold=False)
    scanned = []
    monkeypatch.setattr("pillow_wmf.emfplus.glyphs.scan_outline", lambda contours, **_: scanned.extend(contours))
    source._covered(index, outline)
    assert scanned == [[point for point, _ in contour] for contour in outline] != []


def test_gdiplus_darkens_each_glyph_by_its_own_dictionary():
    dictionaries = SimpleNamespace(StdVW=83, StdHW=38), SimpleNamespace(StdVW=20, StdHW=90)
    stems = StandardStems._stated(dictionaries, (0, 1, 7))
    assert [stems.darkening(glyph) for glyph in range(4)] == [83, 20, None, 83]


def test_standard_stems_that_cannot_be_read_are_the_usual_ones():
    source = TTFont(FONTS / "cff.otf")
    source["CFF "].cff.topDictIndex[0].Private.StdVW = 90
    saved = BytesIO()
    source.save(saved)
    assert StandardStems.read(TTFont(BytesIO(saved.getvalue())), "CFF ").widths == (90,)
    broken = TTFont(BytesIO(saved.getvalue()))
    broken["CFF "].cff.topDictIndex[0].Private = SimpleNamespace(StdVW=None)
    assert StandardStems.read(broken, "CFF ").widths == (STANDARD_STEM,)


def test_smoothed_letters_keep_the_columns_nearest_to_the_box_of_the_font():
    letters = {"A": [box(0, 0, 640, 700)]}
    # At 10 pixels the letter ends at 6.4 and the box at 6.4 or 6.6: the column of 6 is kept from 6.5.
    kept, cut = (levels(font(letters=letters, box_=(0, -200, right, 800)), em=10) for right in (660, 640))
    assert (columns(kept), columns(cut)) == ((0, 7), (0, 6))
    turned = levels(font(letters=letters, box_=(0, -200, 640, 800)), em=10, escapement=900)
    assert rows(turned) == (-6, 0)


def test_smoothed_bold_repeats_samples():
    # Both stems cover half of the pixel between them.
    runs = [(row, 2, 6) for row in range(4)]
    assert smeared_samples(runs, 1) == [(row, 2, 10) for row in range(4)]
    assert smeared_samples([(0, 0, 3), (0, 5, 6), (1, 0, 1)], 1) == [(0, 0, 10), (1, 0, 5)]


@pytest.mark.parametrize("quality", [3, 4])
def test_bold_letters_keep_a_stem_that_the_box_of_the_font_ends_before(quality):
    letters = {"A": [box(0, 0, 100, 700), box(600, 0, 700, 700)]}
    face = font(letters=letters, box_=(0, -200, 600, 800))
    plain, bold = (columns(levels(face, em=10, quality=quality, weight=weight)) for weight in (400, 700))
    assert (plain, bold) == ((0, 1), (0, 7))


def second_letter(face, em, **style):
    """Where the second of two letters starts, along the text from the first."""
    one, two = (levels(face, text, em=em, quality=3, **style) for text in (b"A", b"AA"))
    return min(x for x, _ in two.keys() - one.keys()) - min(x for x, _ in one)


def test_advances_take_an_em_of_whole_pixels():
    # The advance is 0.625 em. An average width of 3 pixels makes the em 5.6 pixels wide, or 6.
    face = font(letters={"A": [box(0, 0, 200, 700)]}, advance=625)
    assert face.average_width == 625
    assert second_letter(face, 20) == 13  # 12.5, up
    assert second_letter(face, 12) == 8  # 7.5
    assert second_letter(face, 20, width=3) == 3  # 0.625 of 5 is 3.1, of 4.8 it is 3.


# All of them end in half a pixel, or in one but for the rounding.
@pytest.mark.parametrize(
    ("units", "em", "pixels"),
    [(450, 50, 23), (450, 70, 31), (450, 90, 40), (450, 130, 59), (580, 125, 73), (580, 275, 159)]
    + [(500, 17, 9), (500, 7, 4), (150, 70, 11), (250, 70, 17)],
)
def test_the_units_a_pixel_decide_what_is_halfway(units, em, pixels):
    assert whole_advance(units, em, 1000) == pixels


def test_an_advance_at_any_size_is_a_number():
    assert whole_advance(500, 0, 1000) == 0
    assert whole_advance(500, 1 << 30, 1000) == 1 << 29


@pytest.mark.parametrize(("em", "above", "below"), [(5, 4, 1), (15, 12, 3), (20, 16, 4)])
def test_the_paper_spans_the_cell(em, above, below):
    assert rows(levels(font(), em=em, opaque=True)) == (-above, below)


# The descent is 1.5, 4.5 and 13.5 pixels; single precision leaves the last one above the half.
@pytest.mark.parametrize(("em", "above", "below"), [(5, 5, 1), (15, 14, 4), (45, 40, 14)])
def test_half_a_pixel_of_descent_goes_to_the_ascent(em, above, below):
    paper = levels(FontFace.from_path(FONTS / "cff.otf"), em=em, opaque=True)
    assert rows(paper) == (-above, below)


def test_the_paper_of_turned_italic_text_ends_with_its_slanted_ink():
    face = FontFace.from_path(FONTS / "cff.otf")
    upright, slanted = (levels(face, b"ABC", em=40, opaque=True, escapement=300, italic=italic) for italic in (0, 1))
    assert len(slanted) > len(upright)
    ink = {at for at, value in slanted.items() if value == 255}
    beside = {(x + dx, y + dy) for x, y in ink for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    assert len(beside - slanted.keys()) < 0.02 * len(ink)


@pytest.mark.parametrize(("em", "smoothed"), [(400, True), (404, False)])
def test_smoothing_ends_with_a_cell_of_400_pixels(em, smoothed):
    # The font's box is only 0.7 em high.
    face = font(letters={"A": [box(24, 0, 51, 100)]}, box_=(0, 0, 700, 700))
    assert (set(levels(face, em=em).values()) != {255}) is smoothed


@pytest.mark.parametrize(
    ("angle", "taken"), [(0, 10), (0.04, 10), (-0.05, 10), (-12.34, 12.3), (-12.25, 12.2), (8, -8), (-50, 50), (90, 10)]
)
def test_simulated_italic_leans_by_the_angle_of_the_font_in_tenths_of_a_degree(angle, taken):
    assert postscript_slant(angle) == round(tan(radians(taken)) * 0x10000)


@pytest.mark.parametrize("angle", [0, 300])
@pytest.mark.parametrize("quality", [3, 4])
def test_letters_can_lean_to_the_left(angle, quality):
    """All of a letter shows, whichever way its font's angle leans it."""
    seen = []
    for italic_angle in (-20, 20):
        face = font(box_=(-300, 0, 700, 700))
        face.simulated_slant = postscript_slant(italic_angle)
        seen.append(sum(levels(face, em=40, quality=quality, italic=1, escapement=angle).values()))
    assert seen[1] == pytest.approx(seen[0], rel=0.03)
