"""Where the stems go that the hints of PostScript outlines name. What letters of bars.otf look like is from Windows."""

import pickle
from fractions import Fraction
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.misc.psCharStrings import T2CharString
from fontTools.ttLib import TTFont
from PIL import ImageChops

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.constants import TA_BASELINE
from pillow_wmf.font_tables import OpenedOutlines
from pillow_wmf.objects import UnicodeText
from pillow_wmf.postscript_outline import PlainOutline
from pillow_wmf.stem_hints import FontHints, StemHints, _held, _with_standard
from pillow_wmf.stem_locks import Axis, Locks, UsualWidths, ZoneRules, Zones
from pillow_wmf.wmf.objects import Font

BARS = Path(__file__).resolve().parents[2] / "test/fonts/bars.otf"
UNIT = 0x10000


@pytest.fixture(scope="module")
def bars():
    return FontFace.from_path(BARS)


def darkest(face, letter, *, em, quality, **style):
    """The darkness of each row of a letter, from the baseline up."""
    dc = RasterContext(120, 120, fonts=FontCollection([face]))
    dc.select_object(dc.create_font(Font(height=-em, quality=quality, face_name=face.family.encode(), **style)))
    dc.set_text_alignment(TA_BASELINE)
    dc.text_out(60, 60, letter)
    image = dc.image.convert("L")
    darkness = {59 - y: 255 - min(image.crop((0, y, 120, y + 1)).get_flattened_data()) for y in range(120)}
    return {row: value for row, value in darkness.items() if value}


def furthest(face, letter, *, em, angle):
    """How far from its origin the ink of an unsmoothed letter reaches along either axis."""
    dc = RasterContext(120, 120, fonts=FontCollection([face]))
    name = face.family.encode()
    dc.select_object(dc.create_font(Font(height=-em, quality=3, escapement=angle, orientation=angle, face_name=name)))
    dc.set_text_alignment(TA_BASELINE)
    dc.text_out(60, 60, letter)
    return max(abs(edge - 60) for edge in ImageChops.invert(dc.image.convert("L")).getbbox())


def rows(*spans):
    return {row: 255 for start, stop in spans for row in range(start, stop)}


@pytest.mark.parametrize(
    ("letter", "em", "expected"),
    [
        (b"B", 10, rows((2, 4))),
        (b"B", 12, rows((3, 5))),
        (b"B", 20, rows((5, 9))),
        (b"B", 23, rows((6, 10))),
        (b"G", 10, rows((0, 2), (5, 7))),
        (b"G", 20, rows((0, 4), (10, 14))),
        (b"O", 23, rows((15, 16))),
        (b"Q", 20, rows((0, 1), (7, 8), (13, 14))),
        (b"Q", 29, rows((0, 2), (9, 11), (19, 21))),
        # Their bars reach beyond the stem, or beyond the edge.
        (b"V", 15, rows((3, 7))),
        (b"V", 22, rows((6, 12))),
        (b"V", 32, rows((8, 16))),
        (b"X", 15, rows((2, 8))),
        (b"X", 32, rows((3, 16))),
    ],
)
def test_unsmoothed_stems_have_whole_pixels(bars, letter, em, expected):
    assert darkest(bars, letter, em=em, quality=3) == expected


@pytest.mark.parametrize(
    ("letter", "em", "expected"),
    [
        (b"G", 10, {0: 255, 1: 131, 5: 131, 6: 255}),
        (b"G", 12, {0: 255, 1: 255, 2: 38, 6: 38, 7: 255, 8: 255}),
        (b"G", 17, rows((0, 3), (9, 12))),
        (b"G", 20, {**rows((0, 3), (11, 14)), 3: 77, 10: 77}),
        (b"B", 12, {2: 38, 3: 255, 4: 255}),
        (b"B", 20, {5: 77, 6: 255, 7: 255, 8: 255}),
        (b"P", 12, {4: 131}),
        (b"P", 20, {6: 38, 7: 255}),
    ],
)
def test_smoothed_stems_have_one_sharp_edge(bars, letter, em, expected):
    assert darkest(bars, letter, em=em, quality=4) == expected


def test_turned_letters_have_their_stems_moved_too(bars):
    upright = darkest(bars, b"G", em=20, quality=4)
    turned = darkest(bars, b"g", em=20, quality=4, escapement=900, orientation=900)
    assert turned == upright


@pytest.mark.parametrize("angle", [0, 900])
def test_moved_stems_are_cut_at_the_box_of_the_font(bars, angle):
    # The last stem goes from 19.68 and 26.34 to 20 and 27, and the box ends at 26.34.
    assert furthest(bars, b"y", em=37, angle=angle) == 26


# What Windows draws of an ideograph at (60, 60): the darkness of its first column, its last column, and its rows.
@pytest.mark.parametrize(
    ("em", "quality", "expected"),
    [
        (16, 3, (0, 255, 10, 54, 62)),
        (16, 4, (0, 115, 10, 54, 62)),
        (20, 3, (1, 255, 13, 53, 63)),
        (20, 4, (0, 38, 13, 53, 63)),
        (22, 4, (1, 77, 15, 52, 63)),
        (28, 3, (1, 255, 18, 50, 64)),
        (28, 4, (0, 77, 18, 50, 64)),
    ],
)
def test_glyphs_on_their_side_have_their_stems_moved(load_script, em, quality, expected):
    probe = load_script("probe-windows-postscript-stems.py")
    face = FontFace(probe["boxes_font"]())
    dc = RasterContext(120, 120, fonts=FontCollection([face]))
    name = face.vertical_face.family.encode()
    dc.select_object(dc.create_font(Font(height=-em, quality=quality, charset=1, face_name=name)))
    dc.set_text_alignment(TA_BASELINE)
    dc.text_out(60, 60, UnicodeText("\u4e00"))
    ink = ImageChops.invert(dc.image.convert("L"))
    left, top, right, bottom = ink.getbbox()
    first = max(ink.crop((left, 0, left + 1, 120)).get_flattened_data())
    assert (left - 60, first, right - 61, top, bottom) == expected


def rules(bottoms=(), tops=(), family_tops=(), **values):
    """Zones in units, the first of them at the bottom."""

    def fixed(pairs, bottom):
        return tuple((low * UNIT, high * UNIT, bottom) for low, high in pairs)

    zones = fixed(bottoms[:1], True) + fixed(tops, False) + fixed(bottoms[1:], True)
    return ZoneRules(zones, fixed(family_tops, False), **values)


def grid(stems, pixels, *, zones=None, widths=(), three=(), smoothed=False, parts=None, **plus):
    """Where a coordinate goes, in pixels, with an em of so many ``pixels``: to the nearest pixel, or with smoothing
    sample, or to so many ``parts`` of a pixel. The first of the ``widths`` is the standard one."""
    samples, parts = 4 if smoothed else 1, parts or (4 if smoothed else 1)
    axis = Axis(round(pixels * samples * UNIT / 1000), samples, smoothed=smoothed, **plus)
    standard = widths[0] if widths else 0
    usual = UsualWidths([width * UNIT for width in widths], standard * UNIT, axis)
    locks = Locks(axis, usual, zones and Zones(zones, axis, axis.place(standard * UNIT)))
    for low, high in stems:
        locks.add(low * UNIT, (high - low) * UNIT)
    if three:
        locks.add_three([(low * UNIT, (high - low) * UNIT) for low, high in three])
    place = locks.lines(axis.scale)
    return lambda *values: [round(place(value * UNIT) / samples / UNIT * parts) / parts for value in values]


def test_without_stems_nothing_moves():
    assert grid((), 20)(50, 500) == [1, 10]


def test_what_lies_between_two_stems_is_stretched():
    place = grid([(0, 100), (500, 600)], 14, smoothed=False)
    assert place(0, 100, 500, 600) == [0, 1, 7, 8]
    assert place(300) == [4]


def test_what_lies_beyond_the_stems_moves_along():
    # Two units are 1.4 pixels.
    for smoothed in (False, True):
        before, low, high, after = grid([(250, 358)], 14, smoothed=smoothed, parts=1000)(150, 250, 358, 458)
        assert [low - before, after - high] == pytest.approx([1.4, 1.4], abs=0.002)


@pytest.mark.parametrize(
    ("stem", "em", "smoothed", "expected"),
    [
        ((0, 100), 20, False, (1 / 16, 2 - 1 / 16)),  # The least that a stem lacks in two pixels is an eighth of one,
        ((0, 80), 20, False, (5 / 32, 2 - 5 / 32)),  # and the most five.
        ((0, 90), 20, False, (0.1, 1.9)),
        ((0, 100), 20, True, (1 / 64, 2 - 1 / 64)),  # In samples it is as much, but in the middle of its own width.
        ((0, 90), 20, True, (0.9 - 1.71875 / 2, 0.9 + 1.71875 / 2)),
        ((0, 85), 20, True, (0, 1.7)),
    ],
)
def test_stems_are_a_little_thinner_than_their_pixels_or_samples(stem, em, smoothed, expected):
    assert grid([stem], em, smoothed=smoothed, parts=10000)(*stem) == pytest.approx(expected, abs=0.002)


def test_stems_are_wider_than_the_usual_width_by_whole_pixels():
    # 120 units are 2.4 pixels, 135 are 2.7.
    assert grid([(0, 135)], 20)(135) == [3]
    assert grid([(0, 135)], 20, widths=(120,))(135) == [2]
    assert grid([(0, 135)], 20, widths=(100,))(135) == [3]  # 0.7 more than usual
    assert grid([(0, 135)], 20, widths=(140,))(135) == [3]
    assert grid([(0, 135)], 20, widths=(120,), smoothed=True)(135) == [2.75]


@pytest.mark.parametrize(
    ("widths", "stem", "expected"),
    [
        ((130,), 115, 3),  # 2.3 pixels, and 2.6 for the usual width.
        ((130,), 110, 2),  # 0.4 less than usual
        ((130, 115), 115, 3),  # The standard width counts, not another near it.
        ((130, 60), 90, 1),
        ((130, 60, 80), 90, 1),
    ],
)
def test_stems_near_a_usual_width_are_as_wide(widths, stem, expected):
    assert grid([(0, stem)], 20, widths=widths)(stem) == [expected]
    assert grid([(0, stem)], 20, widths=widths, smoothed=True)(stem) == [round(stem / 12.5) / 4]


# What P052 and fonts of the Nimbus families list, the standard width first. The widths expected are Windows'.
SANS_LYING = 81, 43, 46, 53, 57, 61, 68, 73, 78, 81, 91, 101, 104
BOLD_LYING = 124, 61, 68, 73, 76, 80, 95, 106, 113, 118, 121, 124, 128
ROMAN_STANDING = 138, 43, 61, 68, 93, 101, 126, 138, 148, 157, 161, 166, 178
ROMAN_LYING = 38, 25, 29, 33, 38, 41, 44, 48, 54, 58, 62, 66, 105
P052_LYING = 44, 31, 34, 38, 41, 44, 48, 51, 54, 58, 61, 64, 68
ITALIC_LYING = 33, 23, 29, 33, 37, 41, 45, 49, 56, 63, 67, 72, 77


@pytest.mark.parametrize(
    ("widths", "em", "stem", "expected"),
    [
        (SANS_LYING, 23, 68, 1),  # Near 43 and 81, and two thirds of the way.
        (SANS_LYING, 23, 70, 2),
        (BOLD_LYING, 25, 90, 2),  # Compared with 106, not with 95.
        (BOLD_LYING, 25, 93, 3),
        (BOLD_LYING, 23, 118, 2),
        (BOLD_LYING, 23, 119, 3),
        (ROMAN_STANDING, 12, 119, 1),
        (ROMAN_STANDING, 25, 94, 3),  # 101, not 93
        (ROMAN_STANDING, 17, 169, 3),  # 178
        (SANS_LYING, 72, 68, 5),  # The bar of the "e".
        (ROMAN_LYING, 60, 76, 4),  # 66, as 105 is taken first
        (ROMAN_LYING, 72, 50, 3),  # Between 48 and 54.
        (P052_LYING, 60, 77, 4),  # 68, the greatest
        (P052_LYING, 67, 65, 5),
        (ITALIC_LYING, 26, 98, 3),  # The standard width is one pixel.
        (ITALIC_LYING, 22, 64, 1),
    ],
)
def test_stems_are_compared_with_few_of_the_widths_that_a_font_lists(widths, em, stem, expected):
    assert grid([(0, stem)], em, widths=widths)(stem) == [expected]


def test_of_two_stems_that_go_to_one_place_one_is_held():
    # The middles of both go to 1.5 pixels, and the one that is farther stays there.
    assert grid([(50, 150), (92, 98)], 14, parts=1000)(50, 150) == grid([(50, 150)], 14, parts=1000)(50, 150)


@pytest.mark.parametrize("last", [460, 480])
def test_three_stems_that_a_counter_mask_names_are_evenly_spaced(last):
    stems = (0, 100), (230, 330), (last, last + 100)
    assert grid(stems, 14)(0, 230, last) == [0, 3, 7]
    assert grid((), 14, three=stems)(0, 230, last) == [0, 3, 6]


def test_stems_that_a_counter_mask_names_are_moved_alone_in_smoothed_gdi_plus_text():
    stems = (0, 100), (230, 330), (460, 560)
    font = FontHints((), (), ZoneRules())
    group = tuple(tuple(Fraction(edge) for edge in stem) for stem in stems)
    places = []
    for kind in ((1, False), (1, True, False), (1, True, True)):
        axis = Axis(round(14 * UNIT / 1000), kind[0], *kind[1:])
        way = axis, UsualWidths((), 0, axis), Zones(font.zones, axis, 0)
        place = _held(way, group, group, 0, False, axis.scale)
        places.append([round(place(low * UNIT) / UNIT) for low, _ in stems])
    assert places == [[0, 3, 6], [0, 3, 6], [0, 3, 7]]


@pytest.mark.parametrize(
    ("widths", "other", "expected"),
    [(((), 0), 90, ((90,), 90)), (((60, 72), 0), 90, ((60, 72), 90)), (((60, 72), 0), 0, ((60, 72), 60))],
)
def test_gdi_plus_takes_a_missing_standard_width_from_the_other_direction(widths, other, expected):
    assert _with_standard(widths, other) == expected


ZONES = rules(bottoms=((-15, 0), (-220, -200)), tops=((500, 515), (700, 715)))


@pytest.mark.parametrize(
    ("stem", "em", "expected"),
    [
        ((-12, 168), 26, [0, 5]),
        ((-12, 168), 40, [-1, 6]),
        ((535, 715), 26, [14, 19]),
        ((535, 715), 40, [22, 29]),
        ((-215, -120), 26, [-5, -3]),
        ((530, 620), 26, [14, 16]),  # In no zone.
    ],
)
def test_edges_in_zones_go_to_the_line_of_the_zone_in_small_letters(stem, em, expected):
    assert grid([stem], em, zones=ZONES)(*stem) == expected


@pytest.mark.parametrize(
    ("em", "smoothed", "place"),
    [
        (11, False, 5),  # 5.59 pixels, and 5.48 by the family's zone.
        (11, True, 5),
        (27, False, 13),
        (27, True, 14),  # The zones are more than a sample apart, 13.72 and 13.45.
    ],
)
def test_styles_of_a_family_are_as_high(em, smoothed, place):
    zones = rules(tops=((496, 508),), scale=UNIT // 16, family_tops=((486, 498), (712, 724)))
    assert grid([(372, 496)], em, zones=zones, widths=(125,), smoothed=smoothed)(496) == pytest.approx(
        [place], abs=0.02
    )


@pytest.mark.parametrize(("ghost", "place"), [((21, 0), 0), ((700, 680), 14), ((715, 695), 14)])
def test_hints_of_a_single_edge_move_it_to_its_zone(ghost, place):
    edge = ghost[0] if place else ghost[1]
    assert grid([ghost], 20, zones=ZONES)(edge) == [place]


@pytest.mark.parametrize("zones", [ZONES, None])
def test_a_single_edge_in_no_zone_goes_to_a_pixel_or_a_sample(zones):
    # At 8.54 and 1.4 pixels.
    assert grid([(121, 100), (610, 590)], 14, zones=zones)(100, 610) == [1, 9]
    assert grid([(121, 100), (610, 590)], 14, zones=zones, smoothed=True)(100, 610) == [1.5, 8.5]


@pytest.mark.parametrize(
    ("stem", "em", "place"),
    [
        ((-15, 105), 63, 0),
        ((-15, 105), 67, -1),
        ((-12, 168), 67, 0),
        ((-12, 168), 71, -1),
        ((332, 512), 67, 34),
        ((332, 512), 71, 36.01),
    ],
)
def test_smoothed_overshoots_show_in_large_letters(stem, em, place):
    edge = stem[0] if stem[0] < 0 else stem[1]
    assert grid([stem], em, zones=ZONES, smoothed=True)(edge) == pytest.approx([place], abs=0.02)


# How many pixels higher Windows draws tops that are so many units above the line of a zone of 40 units.
@pytest.mark.parametrize("blue_scale", [0.03, 0.08])
@pytest.mark.parametrize(
    ("smoothed", "em", "expected"),
    [
        (False, 24, {0: 0, 7: 0, 36: 0}),
        (False, 26, {0: 0, 6: 0, 7: 1, 36: 1}),
        (False, 52, {7: 1, 36: 1}),
        (False, 75, {18: 1, 20: 2}),
        (False, 53, {7: 1, 30: 1, 36: 2}),
        (False, 81, {5: 0, 6: 0, 16: 1, 18: 2, 30: 2, 36: 3}),
        (False, 92, {5: 0, 6: 1, 14: 1, 15: 2, 26: 2, 30: 3}),
        (True, 26, {0: 0, 36: 0}),
        (True, 28, {30: 0, 36: 1}),
        (True, 44, {18: 0, 20: 1, 36: 1}),
        (True, 58, {11: 0, 12: 1, 30: 1, 36: 2}),
        (True, 86, {5: 0, 6: 1, 20: 1, 23: 2, 30: 2, 36: 3}),
    ],
)
def test_overshoots_grow_from_the_size_at_which_their_zone_fills_a_pixel(blue_scale, smoothed, em, expected):
    zones = rules(tops=((700, 740),), scale=round(blue_scale * UNIT))

    def top(beyond):
        return grid([(520, 700 + beyond)], em, zones=zones, smoothed=smoothed)(700 + beyond)[0]

    assert {beyond: round(top(beyond) - top(0)) for beyond in expected} == expected


def test_overshoots_show_at_the_size_at_which_their_zone_fills_a_pixel():
    zones = rules(bottoms=((-40, 0),), scale=round(0.08 * UNIT))
    assert [grid([(-beyond, 180)], 25, zones=zones)(-beyond) for beyond in (0, 5, 7, 36)] == [[0], [0], [-1], [-1]]


@pytest.mark.parametrize("value", [None, [], [1], [float("inf"), 5], ["a", 3], [20, 10]])
def test_values_that_make_no_sense_are_left_out(value):
    names = ("BlueValues", "FamilyBlues", "StdVW", "StemSnapH")
    read = FontHints.read(type("Private", (), {"BlueScale": float("nan"), **dict.fromkeys(names, value)}))
    assert (read.zones.zones, read.zones.family, read.zones.scale) == ((), (), ZoneRules.scale)


def with_letter(program):
    """The font with another charstring for its A."""
    source = TTFont(BARS, recalcBBoxes=False)
    top = source["CFF "].cff.topDictIndex[0]
    old = top.CharStrings["A"]
    top.CharStrings["A"] = T2CharString(program=program, private=old.private, globalSubrs=old.globalSubrs)
    saved = BytesIO()
    source.save(saved)
    return FontFace(saved.getvalue())


BOX = [100, 250, "rmoveto", 400, "hlineto", 180, "vlineto", -400, "hlineto"]


def test_the_mask_says_which_stems_hold():
    # The stem of 250 units, then none; both boxes are 2.5 pixels off the grid.
    apart = [0, 90, "rmoveto", 400, "hlineto", 180, "vlineto", -400, "hlineto"]
    stems = [700, 250, 180, 90, 180, "hstemhm"]
    both = with_letter([*stems, "hintmask", b"\xc0", *BOX, *apart, "endchar"])
    first = with_letter([*stems, "hintmask", b"\x80", *BOX, "hintmask", b"\x00", *apart, "endchar"])
    assert darkest(both, b"A", em=10, quality=4) == {2: 131, 3: 255, 5: 131, 6: 255}
    changed = darkest(first, b"A", em=10, quality=4)
    assert {row: changed[row] for row in (2, 3)} == {2: 131, 3: 255}
    assert {row: value for row, value in changed.items() if row > 3} == darkest(
        with_letter([700, 100, 520, "rmoveto", *BOX[3:], "endchar"]), b"A", em=10, quality=4
    )


def hollow(units, depth=None):
    """A box of 700 units with a foot that is hollow, drawn by two curves that may say how deep they are if straight."""
    curves = [100, 60, units, 40, 40, 60, 100, "hflex"]
    if depth is not None:
        curves = [100, 0, 60, units, 40, 0, 40, 0, 60, -units, 100, 0, depth, "flex"]
    return with_letter([700, 100, 0, "rmoveto", *curves, 700, "vlineto", -400, "hlineto", "endchar"])


@pytest.mark.parametrize(
    ("units", "depth", "shows"), [(45, None, False), (60, None, True), (60, 70, False), (45, 30, True)]
)
def test_shallow_curves_are_straight_unless_they_are_half_a_pixel_deep(units, depth, shows):
    # An em of ten pixels: 45 units are less than half of one, and 60 are more.
    dc = RasterContext(40, 40, fonts=FontCollection([face := hollow(units, depth)]))
    dc.select_object(dc.create_font(Font(height=-10, quality=3, face_name=face.family.encode())))
    dc.set_text_alignment(TA_BASELINE)
    dc.text_out(10, 20, b"A")
    foot = dc.image.convert("L").crop((11, 19, 15, 20))
    assert (255 in foot.get_flattened_data()) == shows


@pytest.mark.parametrize("program", [[1, 2, 3, "flex"], ["flex"], [9, 9, 9, 9, 9, 9, 9, "hflex", "endchar"]])
def test_damaged_shallow_curves_do_not_stop_the_text(program):
    darkest(with_letter(program), b"A", em=10, quality=3)


def test_a_letter_with_an_accent_has_the_stems_of_both():
    # The end of a charstring can add two letters: the B, and the O moved down.
    joined = with_letter([700, 0, -580, 66, 79, "endchar"])
    assert darkest(joined, b"A", em=20, quality=3) == rows((2, 3), (5, 9))


@pytest.mark.parametrize("program", [["callsubr", "endchar"], [1, 2, "rmoveto", 5, 5, "rlineto", "endchar"]])
def test_hints_that_do_not_fit_the_outline_leave_it_as_it_is(program):
    outline = PlainOutline([(0, 0), (0, 100), (100, 100)], [1] * 3, [2])
    hints = StemHints(OpenedOutlines(with_letter(program).data, 0), 1000)
    assert hints.fitted(TTFont(BARS).getGlyphID("A"), outline, 0.02, 0.02, lines=80, smoothed=True) is outline


def test_a_pickled_face_draws_the_same(bars):
    drawn = darkest(bars, b"G", em=20, quality=4)
    assert darkest(pickle.loads(pickle.dumps(bars)), b"G", em=20, quality=4) == drawn
