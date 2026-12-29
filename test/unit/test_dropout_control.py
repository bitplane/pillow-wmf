"""Dropout control as a font's programs ask for it, and what it leaves out at the tips of strokes."""

from fractions import Fraction
from pathlib import Path

import pytest

from pillow_wmf import FontFace
from pillow_wmf.components import WHOLE
from pillow_wmf.instructions import Kind
from pillow_wmf.outline_scan import covered_runs, scan_contours, scan_outline, smoothed_mask
from pillow_wmf.postscript_scan import ScanRules
from pillow_wmf.scan_control import dropout_control
from pillow_wmf.smoothing import GRAY_SAMPLES

FONTS = Path(__file__).resolve().parents[2] / "test/fonts"
PLAIN, SIZED, SMART = ((FONTS / name).read_bytes() for name in ("stubs.ttf", "stubs-sized.ttf", "stubs-smart.ttf"))
# .notdef and a space come first.
A, E, F, G, H = (2 + "ABCDEFGH".index(letter) for letter in "AEFGH")
# The letters of the third font that set the kind of dropout control, and those that say when to have it.
KINDS, TURNS = (range(ord(first) - ord("a") + 10, ord(last) - ord("a") + 11) for first, last in ("ah", "iz"))
TIPS, NO_TIPS, OFF = (
    {"dropout": drop, "stubs": stubs, "smart": False} for drop, stubs in ((True, True), (True, False), (False, True))
)
SMART_TIPS, SMART_NO_TIPS = ({**control, "smart": True} for control in (TIPS, NO_TIPS))

# Two squares that make a glyph wider and higher than its stroke.
SQUARES = [[(at, at), (at + 64, at), (at + 64, at + 64), (at, at + 64)] for at in (0, 256)]
SQUARE_PIXELS = {(0, 0), (4, 4)}
# A point that gives a glyph's bitmap a row and a column of pixels, whatever its strokes miss.
ROOM = [(100, 100)]


def asked(data, glyph, across, down, **turned):
    """The dropout control that a font asks for at pixels per em across and down."""
    kind = Kind(cleartype=False, **turned)
    programs = FontFace(data).instructions
    return dropout_control(programs.asked(glyph, (across << 16, down << 16), kind, (WHOLE, WHOLE)), down, **turned)


def rows(glyph):
    """A glyph's pixels as text, a line for each row."""
    width, height = glyph.size
    return ["".join(".#"[glyph.pixels[y * width + x] > 0] for x in range(width)) for y in range(height)]


@pytest.mark.parametrize("em", [(12, 12), (4, 13), (3, 9), (12, 40)])
def test_a_font_can_leave_out_the_tips_at_every_size(em):
    for glyph in (A, E, F, G):
        assert asked(PLAIN, glyph, *em) == NO_TIPS


@pytest.mark.parametrize(
    ("em", "control"), [((10, 10), TIPS), ((11, 11), NO_TIPS), ((13, 13), NO_TIPS), ((14, 14), OFF), ((40, 40), OFF)]
)
def test_a_font_can_choose_by_size(em, control):
    assert asked(SIZED, A, *em) == control


def test_a_font_is_asked_at_the_pixels_of_each_axis():
    # The program compares the pixels per em across with 11.
    assert asked(SIZED, A, 4, 12) == TIPS
    assert asked(SIZED, A, 12, 12) == NO_TIPS


@pytest.mark.parametrize("em", [(4, 12), (12, 12), (15, 15), (40, 40)])
def test_a_glyphs_own_program_comes_last(em):
    assert asked(SIZED, F, *em) == TIPS
    assert asked(SIZED, G, *em) == NO_TIPS


def test_a_font_can_ask_for_smart_dropout_control():
    assert asked(SMART, A, 10, 10) == SMART_TIPS
    assert asked(SMART, A, 11, 11) == SMART_NO_TIPS


def test_each_kind_of_dropout_control():
    kinds = [asked(SMART, glyph, 12, 12) for glyph in KINDS]
    assert kinds == [TIPS, NO_TIPS, OFF, OFF, SMART_TIPS, SMART_NO_TIPS, OFF, OFF]


@pytest.mark.parametrize(
    ("em", "kind", "letters"),
    [
        ((12, 12), {}, "ivxz"),
        ((13, 13), {}, ""),
        ((13, 12), {"stretched": True}, "ikopvxyz"),
        ((12, 13), {"stretched": True}, "kopy"),
        ((12, 12), {"stretched": True, "rotated": True}, "ijkmnopvwxyz"),
        ((13, 13), {"stretched": True, "rotated": True}, "jkmnopwy"),
    ],
)
def test_a_glyph_says_for_which_sizes_and_turns_it_has_dropout_control(em, kind, letters):
    """See ``TURNS_ON`` and ``TURNS_OFF`` in ``stub_font.py``."""
    names = "ijklmnopqrstuvwxyz"
    has = "".join(name for name, glyph in zip(names, TURNS, strict=True) if asked(SMART, glyph, *em, **kind)["dropout"])
    assert has == letters


def test_simulated_italic_is_rotated_and_stretched():
    """``j`` asks for dropout control in rotated glyphs alone, ``k`` in stretched ones and ``s`` in neither."""
    for italic, filled in ((False, ""), (True, "jk")):
        font = FontFace(SMART).at_size(12, synthetic_italic=italic)
        glyphs = {letter: font.glyph(letter, 1000) for letter in "jks"}
        # The foot is there without it.
        assert "".join(letter for letter, glyph in glyphs.items() if glyph.size[1] > 1) == filled


def test_programs_can_see_the_size_of_the_em_in_font_units():
    """Dropout control still goes up to the size on the device that they name."""
    programs = FontFace(SIZED).instructions
    em = programs.units_per_em << 16
    for glyph, pixels, control in ((A, 9, NO_TIPS), (A, 13, NO_TIPS), (A, 14, OFF), (F, 14, TIPS)):
        numbers = programs.asked(glyph, (em, em), Kind(cleartype=False), (WHOLE, WHOLE))
        assert dropout_control(numbers, pixels) == control


@pytest.fixture
def changed(load_script):
    """A function that gives a font with other programs, and with glyph A made of the other letters named."""
    from io import BytesIO

    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent

    factory = load_script("stub_font.py")

    def change(prep, *components, own=None, font=PLAIN):
        with TTFont(BytesIO(font)) as font:
            if prep is not None:
                font["prep"].program = factory["program"](prep)
            if components:
                font["glyf"]["A"] = glyph = Glyph()
                glyph.numberOfContours, glyph.components = -1, []
                for name in components:
                    part = GlyphComponent()
                    part.glyphName, part.x, part.y, part.flags = name, 300, 0, 0
                    glyph.components.append(part)
            if own is not None:
                font["glyf"]["A"].program = factory["program"](own)
                font["maxp"].maxSizeOfInstructions = 32
            stream = BytesIO()
            font.save(stream)
        return stream.getvalue()

    return change


@pytest.mark.parametrize("components", [(), ("E",), ("E", "F")])
def test_the_program_of_a_glyph_with_and_without_components(changed, components):
    data = changed("PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[]", *components, own="PUSHW[] 524 SCANCTRL[]")
    assert asked(data, A, 12, 12) == OFF
    assert asked(data, A, 12, 12, rotated=True, stretched=True) == NO_TIPS
    assert asked(data, E, 12, 12) == NO_TIPS


def test_the_highest_bit_is_no_sign(changed):
    # 0xC10C, whose two highest bits mean nothing.
    data = changed("PUSHW[] -16116 SCANCTRL[] PUSHB[] 1 SCANTYPE[]")
    assert asked(data, A, 12, 12) == NO_TIPS
    assert asked(data, A, 13, 13) == OFF


def test_a_font_that_does_not_ask_has_it_up_to_32_pixels():
    data = (FONTS / "layout.ttf").read_bytes()
    assert asked(data, 1, 40, 32) == TIPS
    assert asked(data, 1, 12, 33) == OFF


def test_a_font_that_asks_only_at_other_sizes_has_it_up_to_32_pixels(changed):
    data = changed("MPPEM[] PUSHB[] 7 GTEQ[] IF[] PUSHW[] 1 511 SCANCTRL[] SCANTYPE[] EIF[]")
    assert asked(data, A, 5, 12) == TIPS
    assert asked(data, A, 5, 33) == OFF
    assert asked(data, A, 7, 33) == NO_TIPS


def test_the_parts_of_a_glyph_decide_together(changed):
    """One part is enough for dropout control and for tips, and the first says whether it is smart. ``a`` to ``f`` ask
    for the kinds that ``test_each_kind_of_dropout_control`` lists."""
    kinds = {
        "ab": TIPS, "ba": TIPS, "bc": TIPS, "cb": TIPS, "bb": NO_TIPS, "cc": OFF,
        "ea": SMART_TIPS, "ae": TIPS, "ff": SMART_NO_TIPS, "bf": NO_TIPS,
    }  # fmt: skip
    for parts, kind in kinds.items():
        assert asked(changed(None, *parts, font=SMART), A, 12, 12) == kind


def test_upright_letters_lose_the_tips_that_their_font_leaves_out():
    """The arch's own program leaves out its top, the drop above it and the ends of its legs; the bars' keeps all."""
    font = FontFace(SIZED).at_size(12, width=Fraction(15, 4))
    legs = font.glyph("G", 1000)
    assert (rows(legs), legs.bearing[1]) == (["##"] * 4, -5)
    assert rows(font.glyph("F", 1000)) == ["##"] * 8


@pytest.mark.parametrize("quality", [4, 5])
def test_smoothed_letters_have_the_dropout_control_of_their_font(quality):
    """The two fonts' letters are the same, but one has no dropout control at 15 pixels."""
    plain, sized = (FontFace(data).at_size(15, width=3, quality=quality).glyph("E", 1000) for data in (PLAIN, SIZED))
    assert plain.pixels != sized.pixels


def test_a_narrow_font_keeps_the_scale_of_its_width():
    """3.75 pixels to 1000 units are 246 parts in 65536 of a pixel to one, and that is a little more of them."""
    font = FontFace(SIZED).at_size(15, width=Fraction(15, 4)).font
    assert font.size.x_scale == 246 * 64


@pytest.mark.parametrize(
    ("left", "right", "column"),
    # Pixels 1 and 2 have their centres at 96 and 160.
    [(110, 130, 1), (120, 136, 1), (120, 137, 2), (130, 150, 2), (Fraction(1204, 10), Fraction(1364, 10), 1)],
)
def test_smart_dropout_control_takes_the_pixel_nearer_the_middle(left, right, column):
    stem = [(left, 84), (right, 84), (right, 236), (left, 236)]
    assert scan_outline([stem, *SQUARES]) == {(1, row) for row in (1, 2, 3)} | SQUARE_PIXELS
    nearer = scan_outline([stem, *SQUARES], smart=True)
    assert nearer == {(column, row) for row in (1, 2, 3)} | SQUARE_PIXELS
    # Of two pixels above each other it is the lower one that has a tie.
    bar = [(y, 320 - x) for x, y in stem]
    nearer = scan_outline([bar, *SQUARES], smart=True)
    assert nearer == {(row, 4 - column) for row in (1, 2, 3)} | SQUARE_PIXELS


@pytest.mark.parametrize("smoothing", ["gray", "cleartype"])
def test_smart_dropout_control_goes_down_the_columns_too(smoothing):
    """A bar between two rows of samples, nearer to the upper one, beside a stem that makes room for both."""
    samples = 1 if smoothing == "cleartype" else GRAY_SAMPLES
    boxes = (0, 229, 320, 278), (512, 0, 768, 512)

    def corners(left, top, right, bottom):
        return (left, top), (right, top), (right, bottom), (left, bottom)

    shape = [[(x, Fraction(y, samples)) for x, y in corners(*box)] for box in boxes]
    plain, smart = (smoothed_mask(shape, smoothing, dropout=True, smart=smart) for smart in (False, True))
    assert plain != smart


def test_smart_dropout_control_halves_arcs_in_whole_64ths():
    """The middle of the stroke is just right of the border between two pixels, and that of the points found left."""
    left, right = [(100, 84), (112, 173, 0), (122, 236)], [(140, 236), (130, 173, 0), (118, 84)]
    covered = scan_outline([left + right, *SQUARES], smart=True)
    assert covered == {(1, 1), (1, 2), (1, 3)} | SQUARE_PIXELS


def test_smart_dropout_control_stays_in_the_glyph():
    """No centre is within the outline's extent across, and its bitmap is the one column that GDI gives it."""
    stem = [(130, 20), (150, 20), (150, 300), (130, 300)]
    assert scan_outline([stem], smart=True) == {(2, row) for row in range(5)}


def test_the_nearest_pixel_of_a_postscript_stroke_can_be_beside_the_centres_it_reaches():
    """A stem that ends before the centres of the next column, and is nearer to those of the one before."""
    stem = [(225, 20), (286, 20), (286, 300), (225, 300)]
    assert scan_outline([stem], smart=True) == {(4, row) for row in range(5)}
    assert scan_outline([stem], postscript=ScanRules((0.02, 0, 0, -0.02), 1000, (None, None))) == {
        (3, row) for row in range(5)
    }


def test_a_stroke_that_reaches_the_next_line_has_no_tip_there():
    stem = [(150, 20), (170, 20), (170, 300), (150, 300), (150, 70)]
    filled = {(2, row) for row in range(5)}
    # Two flags that slant down to the left. Neither gets to the next column's centres, but one passes the
    # next row's.
    short, long = [(96, 120), (60, 130), (60, 125), (96, 100)], [(96, 120), (60, 170), (50, 165), (96, 100)]
    assert scan_outline([stem + short], stubs=False) == filled
    assert scan_outline([stem + long], stubs=False) == filled | {(1, 2)}
    for flag in (short, long):
        assert scan_outline([stem + flag]) == filled | {(1, 2)}


def test_an_edge_on_the_next_line_counts_where_the_outline_turns_clockwise():
    # The bar's top edge lies on the centres of row 1.
    bar = [(40, 96), (60, 96), (60, 300), (40, 300)]
    assert scan_outline([bar], stubs=False, points=ROOM) == {(1, 2), (1, 3)}
    assert scan_outline([bar[::-1]], stubs=False, points=ROOM) == {(1, 3)}


def test_a_contour_by_itself_that_turns_the_other_way_is_open():
    """The centres on its edges are left out. A hole turns the other way, too, but is no part by itself."""

    def box(left, top, right, bottom):
        return [(left, top), (right, top), (right, bottom), (left, bottom)]

    outer, hole, other = box(32, 32, 352, 352), box(96, 96, 288, 288)[::-1], box(416, 32, 544, 160)
    square = {(column, row) for column in range(6) for row in range(6)}
    ring = square - {(column, row) for column in (2, 3) for row in (2, 3)}
    closed = {(column, row) for column in (6, 7, 8) for row in range(3)}
    for contours, wanted in (
        ([outer, hole, other], ring | closed),
        ([outer, hole, other[::-1]], ring | {(7, 1)}),
    ):
        found = scan_outline(contours)
        assert found == wanted
        runs = covered_runs(contours)
        assert {(column, row) for row, start, stop in runs for column in range(start, stop)} == wanted


def test_dropout_control_goes_by_the_whole_outline_and_not_by_the_direction_of_a_part():
    stem, spike = [(20, 20), (110, 20), (110, 300), (20, 300)], [(200, 20), (215, 20), (215, 300), (200, 300)]
    wanted = scan_outline([stem, spike])
    assert {(2, row) for row in range(5)} < wanted
    assert scan_outline([stem, spike[::-1]]) == wanted


def test_a_stroke_without_any_width_loses_only_its_tips():
    down, across = [(40, 20), (40, 236)], [(20, 40), (236, 40)]
    assert scan_outline([down], stubs=False, points=ROOM) == {(1, 1), (1, 2)}
    assert scan_outline([across], stubs=False, points=ROOM) == {(1, 1), (2, 1)}


def test_a_glyph_that_misses_the_centres_of_every_column_or_row_keeps_its_tips():
    stem = [(40, 20), (60, 20), (60, 236), (40, 236)]
    dash = [(y, x) for x, y in stem]
    assert scan_outline([stem], stubs=False) == {(1, row) for row in range(4)}
    assert scan_outline([dash], stubs=False) == {(column, 0) for column in range(4)}


def test_control_points_off_an_outline_can_reach_a_column_that_its_curves_miss():
    """A lens between 37 and 55 whose control points are at 28 and 64: it is in the first column and has tips."""
    lens = [((46, 4), 1), ((28, 180), 0), ((46, 358), 1), ((64, 180), 0)]
    contours = scan_contours([lens])
    assert scan_outline(contours, stubs=False) == {(0, row) for row in range(1, 5)}
    assert scan_outline(list(contours), stubs=False) == {(1, row) for row in range(6)}
    moved = scan_outline(contours.moved(64), stubs=False)
    assert moved == {(1, row) for row in range(1, 5)}


def test_postscript_parts_that_overlap_are_filled_where_windows_leaves_holes():
    """Windows does so in GDI and in GDI+, unless the font is variable."""
    bars = [[(0, 64), (192, 64), (192, 128), (0, 128)], [(64, 0), (128, 0), (128, 192), (64, 192)]]
    rules = ScanRules((0.02, 0, 0, -0.02), 1000, (None, None))
    cross = {(1, 0), (0, 1), (1, 1), (2, 1), (1, 2)}
    assert scan_outline(bars, postscript=rules) == cross
    assert scan_outline(bars, postscript=rules._replace(plus=True)) == cross
