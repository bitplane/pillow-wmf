"""Pages, world transforms, containers and saved states, up to the pixels they lead to."""

import random
from fractions import Fraction
from math import copysign, inf, isfinite, isnan, nan, nextafter
from struct import pack, unpack

import pytest

from pillow_wmf import play
from pillow_wmf.emfplus import Graphics, Points, Writer, aliased, fixed
from pillow_wmf.emfplus.areas import Area
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import LineStyle, PixelOffsetMode, SmoothingMode, UnitType
from pillow_wmf.emfplus.coordinates import Coordinates, Device, rectangle_transform
from pillow_wmf.emfplus.drawing import DrawEllipse, DrawLines, DrawRects, FillEllipse, FillPolygon, FillRects
from pillow_wmf.emfplus.inks import SolidInk
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.saves import SavedStates
from pillow_wmf.emfplus.single import GENERAL, IDENTITY, SCALES, TRANSLATES, Matrix, add, divide, f32
from pillow_wmf.mapping import ReferenceDevice

DEVICE = ReferenceDevice((1280, 1024), (320, 256))
RED = (255, 0, 0)
HALF = PixelOffsetMode.HALF
PIXEL, POINT, INCH, MILLIMETER = UnitType.PIXEL, UnitType.POINT, UnitType.INCH, UnitType.MILLIMETER
SMALLER = 1 - 2.0**-24  # The single below 1.


def finish(writer, extent=32):
    far = extent - 1
    return writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, far * 25, far * 25), device=DEVICE)


def drawn(*records, extent=32, **options):
    writer = Writer(**options)
    writer.add(*records)
    graphics = Graphics(extent, extent)
    assert not play(finish(writer, extent), graphics)
    return graphics.image


def box(image, color=RED):
    xs, ys = [], []
    for y in range(image.height):
        for x in range(image.width):
            if image.getpixel((x, y))[:3] == color:
                xs.append(x)
                ys.append(y)
    return (min(xs), min(ys), max(xs) + 1, max(ys) + 1) if xs else None


def square(left=0.0, top=0.0, size=2.0):
    return FillRects(0xFFFF0000, ((left, top, size, size),), color_brush=True)


def sixteenths(value):
    """GDI+ rounds to a 256th of a pixel, and then up."""
    return (int((value * 256 + 0.5) // 1) + 15) >> 4


def floor_single(value):
    """The largest single that is not above an exact number, by trying those next to it."""
    nearest = unpack("<i", pack("<f", value))[0]
    order = (0x80000000 - (nearest & 0xFFFFFFFF)) if nearest < 0 else nearest
    for each in (order + 1, order, order - 1):
        single = unpack("<f", pack("<I", each if each >= 0 else 0x80000000 - each))[0]
        if single <= value:
            return single


def test_singles_are_rounded_towards_minus_infinity():
    chance = random.Random(625)
    steps = 0.0, 2.0**-24, -(2.0**-24), 2.0**-25, 3 * 2.0**-25, 2.0**-52, -(2.0**-53), chance.random()
    powers = *range(-150, -120), *range(-3, 25), 100, 126
    for value in (sign * (1 + step) * 2.0**power for sign in (1, -1) for step in steps for power in powers):
        assert f32(value) == floor_single(value), value.hex()
        first, second = f32(value), f32(chance.choice((-value, 1.0, 2.0**-140)) * chance.random())
        assert add(first, second) == floor_single(Fraction(first) + Fraction(second)), (first, second)
    largest = (2 - 2.0**-23) * 2.0**127
    assert f32(largest) == f32(nextafter(largest, inf)) == f32(1e300) == largest
    assert f32(-largest) == -largest and f32(nextafter(-largest, -inf)) == f32(-1e300) == -inf
    assert f32(-inf) == -inf and f32(inf) == inf and isnan(f32(nan))
    assert copysign(1.0, f32(0.0)) == 1 and copysign(1.0, f32(-0.0)) == -1


# What GDI+ itself wrote into the GDI half of a dual file, for the rectangle
# (4, 4, 20, 10) in different states: its corners in sixteenths of a pixel.
TURNED = Coordinates().translate(20.0, 10.0, append=False).rotate(30.0, append=True)
FITTED = Coordinates().contain_rectangle((10.0, 10.0, 100.0, 50.0), (0.0, 0.0, 50.0, 50.0), POINT)
RECORDED = [
    (TURNED, [(221, 386), (498, 546), (418, 685), (141, 525)]),
    (
        TURNED.scale_world(2.0, 1.5, append=False).multiply(Matrix(1.0, f32(0.2), 0.0, 1.0), append=True),
        [(260, 498), (815, 929), (695, 1113), (140, 682)],
    ),
    (FITTED, [(256, 208), (736, 208), (736, 328), (256, 328)]),
    (FITTED.contain().with_world(Matrix(0.5, 0.0, 0.0, 0.5, 40.0, 40.0)), [(1168, 664), (1408, 664), (1408, 724), (1168, 724)]),
    (Coordinates().with_page(MILLIMETER, 0.5), [(121, 121), (726, 121), (726, 424), (121, 424)]),
]  # fmt: skip


@pytest.mark.parametrize("coordinates,corners", RECORDED)
def test_coordinates_that_gdi_plus_recorded(coordinates, corners):
    points = coordinates.matrix.transform([(4.0, 4.0), (24.0, 4.0), (24.0, 14.0), (4.0, 14.0)])
    assert [(sixteenths(x), sixteenths(y)) for x, y in points] == corners


def test_page_units():
    device = Device(120.0, 72.0, display=False)
    assert device.page(PIXEL, 2.5) == (2.5, 2.5)
    assert device.page(POINT, 1.5) == (2.5, 1.5)
    assert device.page(INCH) == (120, 72)
    assert device.page(UnitType.DOCUMENT, 5.0) == (2.0, divide(360.0, 300.0))
    assert device.page(MILLIMETER, 25.4) == pytest.approx((120, 72))
    # What is no unit counts as that of a device other than a display.
    assert device.page(UnitType.DISPLAY, 10.0) == device.page(0, 10.0) == device.page(9, 10.0) == (12, divide(720, 100))
    assert Device().page(UnitType.DISPLAY, 10.0) == (1, 1)
    assert Device().page(0, 100.0) == (96, 96)


def test_page_transform_of_a_file():
    page = fixed.SetPageTransform(0.5, unit=INCH)
    assert box(drawn(page, square(0.125, 0.0625, 0.25), extent=64)) == (6, 3, 18, 15)
    assert box(drawn(page, square(0.125, 0.0625, 0.25), extent=64, dpi=(192, 48))) == (12, 2, 36, 8)
    plotter = {"dpi": (200, 50), "display": False}
    assert box(drawn(square(4.0, 4.0, 4.0), extent=64, **plotter)) == (8, 2, 16, 4)


@pytest.mark.parametrize("scale", [0.0, -1.0, 9e-10, 2e9, inf])
def test_refused_page_scales(scale):
    old = Coordinates().with_page(PIXEL, 3.0)
    assert old.with_page(PIXEL, scale) is old


def test_page_scale_that_is_not_a_number():
    """GDI+ takes it, and then draws nothing until the next page transform."""
    bad = fixed.SetPageTransform(nan, unit=PIXEL)
    assert box(drawn(bad, square())) is None
    assert box(drawn(bad, fixed.SetPageTransform(nan, unit=UnitType.DISPLAY), square())) == (0, 0, 2, 2)


@pytest.mark.parametrize("unit", [0, 7, 255])
def test_refused_page_units(unit):
    old = Coordinates().with_page(PIXEL, 3.0)
    assert old.with_page(unit, 2.0) is old


def test_order_of_world_transforms():
    start = Matrix(2.0, 0.0, 0.0, 3.0, 10.0, 20.0)
    old = Coordinates(world=start)
    assert old.translate(1.0, 1.0, append=False).world == Matrix(2.0, 0.0, 0.0, 3.0, 12.0, 23.0)
    assert old.translate(1.0, 1.0, append=True).world == Matrix(2.0, 0.0, 0.0, 3.0, 11.0, 21.0)
    skewed = Coordinates(world=Matrix(1.0, 2.0, 3.0, 4.0, 5.0, 6.0))
    assert skewed.scale_world(2.0, 10.0, append=False).world == Matrix(2.0, 4.0, 30.0, 40.0, 5.0, 6.0)
    assert skewed.scale_world(2.0, 10.0, append=True).world == Matrix(2.0, 20.0, 6.0, 40.0, 10.0, 60.0)
    other = Matrix(0.0, 1.0, -1.0, 0.0, 7.0, 0.0)
    assert skewed.multiply(other, append=False).world == other @ skewed.world
    assert skewed.multiply(other, append=True).world == skewed.world @ other


@pytest.mark.parametrize("append", [False, True])
def test_rotation_is_a_multiplication(append):
    old = Coordinates(world=Matrix(1.5, 0.25, -0.5, 2.0, 5.0, 6.0))
    turned = old.rotate(90.0, append=append).world
    quarter = Matrix(0.0, 1.0, -1.0, 0.0)
    expected = old.world @ quarter if append else quarter @ old.world
    for name in ("m11", "m12", "m21", "m22", "dx", "dy"):
        assert getattr(turned, name) == pytest.approx(getattr(expected, name), abs=1e-6)


def test_a_quarter_turn_is_not_exact():
    """The sine of the rounded angle is rounded down."""
    world = Coordinates().rotate(90.0, append=False).world
    assert (world.m12, world.m21) == (SMALLER, -SMALLER)
    assert 0 < world.m11 < 1e-6


@pytest.mark.parametrize(
    "matrix",
    [
        Matrix(1.0, 2.0, 2.0, 4.0),
        Matrix(0.0, 0.0, 0.0, 0.0, 5.0, 5.0),
        Matrix(nan, 0.0, 0.0, 1.0),
        Matrix(1.0, nan, 0.0, 1.0),
        Matrix(inf, 0.0, 0.0, 1.0),
        Matrix(1.0, 0.0, 0.0, 1.0, inf, 0.0),
        Matrix(1.0, 0.0, 0.0, 1.0, 0.0, nan),
    ],
)
def test_matrices_without_an_inverse_are_refused(matrix):
    old = Coordinates(world=Matrix(2.0, 0.0, 0.0, 2.0))
    assert old.with_world(matrix) is old
    assert old.multiply(matrix, append=False) is old
    assert old.multiply(matrix, append=True) is old


def test_other_refused_changes():
    old = Coordinates(world=Matrix(2.0, 0.0, 0.0, 2.0))
    for change in (old.scale_world(0.0, 1.0, append=False), old.scale_world(1.0, nan, append=True)):
        assert change is old
    for angle in (nan, inf, -inf):
        assert old.rotate(angle, append=False) is old


def test_huge_determinants_are_accepted():
    """A positive one is rounded down to the largest single, a negative one to infinity, whose inverse is zero."""
    for matrix in (Matrix(1e25, 0.0, 0.0, 1e25), Matrix(1e25, 0.0, 0.0, -1e25), Matrix(1e-18, 0.0, 0.0, 1e-18)):
        assert Coordinates().with_world(matrix).world == matrix


def test_translations_are_not_checked():
    gone = fixed.TranslateWorldTransform(nan, 0.0)
    assert box(drawn(gone, square())) is None
    assert box(drawn(gone, fixed.ScaleWorldTransform(2.0, 2.0), fixed.RotateWorldTransform(5.0), square())) is None
    assert box(drawn(gone, fixed.ResetWorldTransform(), square())) == (0, 0, 2, 2)


def test_kinds_of_matrices():
    assert Matrix(1.0005, 1e-4, 0.0, 0.9995).kind == 0
    assert Matrix(1.0007, 0.0, 0.0, 1.0).kind == SCALES
    assert Matrix(1.0, 0.0, 0.0, 1.0, 0.0, nan).kind == TRANSLATES
    assert Matrix(nan, 0.0, 0.0, 1.0).kind == SCALES
    assert Matrix(1.0, nan, 0.0, 1.0).kind == Matrix(1.0, 0.0, nan, 1.0).kind == SCALES | GENERAL


@pytest.mark.parametrize("mode", [PixelOffsetMode.HALF, PixelOffsetMode.HIGH_QUALITY])
def test_half_pixel_offset(mode):
    change = fixed.SetPixelOffsetMode(mode=mode)
    # The edge at 4.4 moves to 3.9, and so from pixel 5 to 4.
    assert box(drawn(square(4.4, 4.4, 3.0))) == (5, 5, 8, 8)
    assert box(drawn(change, square(4.4, 4.4, 3.0))) == (4, 4, 7, 7)
    # It follows the page and the world transform.
    page = fixed.SetPageTransform(4.0, unit=PIXEL)
    assert box(drawn(page, change, fixed.ScaleWorldTransform(2.0, 2.0), square(0.55, 0.55, 1.0))) == (4, 4, 12, 12)


def test_half_pixel_offset_makes_smooth_shapes_sharp():
    """It cancels the shift of the samples, so whole coordinates are the edges of pixels."""
    smooth = fixed.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X8)
    image = drawn(smooth, fixed.SetPixelOffsetMode(mode=HALF), square(4.0, 4.0))
    assert box(image) == (4, 4, 6, 6) and len(image.getcolors()) == 2
    assert len(drawn(smooth, square(4.0, 4.0)).getcolors()) > 2


def test_a_container_turns_anti_aliasing_off():
    smooth = fixed.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X4)
    begin, end = fixed.BeginContainerNoParams(0), fixed.EndContainer(0)
    ellipse = FillEllipse(0xFFFF0000, (4.0, 4.0, 16.0, 12.0), color_brush=True)
    assert len(drawn(smooth, begin, ellipse).getcolors()) == 2
    assert len(drawn(smooth, begin, end, ellipse).getcolors()) > 2


@pytest.mark.parametrize("mode", [0, 1, 3, 5, 200])
def test_other_pixel_offsets(mode):
    assert Coordinates(pixel_offset=mode).matrix == IDENTITY


def test_containers_come_after_the_pixel_offset():
    twice = (0.0, 0.0, 40.0, 40.0), (0.0, 0.0, 20.0, 20.0), PIXEL
    inside = Coordinates(pixel_offset=HALF).contain_rectangle(*twice)
    assert inside.matrix == Matrix(2.0, 0.0, 0.0, 2.0, -0.5, -0.5)  # That of the outer state remains.
    inside = Coordinates().contain_rectangle(*twice)
    assert Coordinates(inside.device, inside.container, pixel_offset=HALF).matrix.dx == -1


def test_a_container_starts_with_a_page_of_pixels_and_defaults():
    outer = Coordinates(world=Matrix(1.0, 0.5, 0.0, 1.0, 3.0, 4.0)).with_page(PIXEL, 4.0)
    inner = outer.contain()
    assert (inner.world, inner.unit, inner.scale) == (IDENTITY, UnitType.DISPLAY, 1.0)
    assert inner.matrix.transform([(8.0, 8.0)]) == outer.matrix.transform([(2.0, 2.0)])
    records = (
        fixed.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X4),
        fixed.BeginContainerNoParams(0),
        square(4.0, 4.0),
    )
    assert box(drawn(*records)) == (4, 4, 6, 6)


def test_containers_with_rectangles():
    source, destination = (24.0, 24.0, 72.0, 72.0), (8.0, 8.0, 48.0, 48.0)
    records = [
        fixed.TranslateWorldTransform(4.0, 0.0),
        fixed.BeginContainer(destination, source, 0, unit=POINT),
        square(32.0, 32.0, 96.0),  # All of the source, since 72 points are 96 pixels.
    ]
    assert box(drawn(*records, extent=64)) == (12, 8, 60, 56)
    records += fixed.EndContainer(0), FillRects(0xFF0000FF, ((0.0, 0.0, 2.0, 2.0),), color_brush=True)
    assert box(drawn(*records, extent=64), (0, 0, 255)) == (4, 0, 6, 2)


def test_rectangles_without_an_area():
    """A container needs a source with an area. Its destination may be empty, mirrored or not a number."""
    whole = 0.0, 0.0, 4.0, 4.0
    for source in ((1.0, 1.0, 0.0, 4.0), (1.0, 1.0, 4.0, 0.0), (3e8, 0.0, 1.0, 1.0)):
        assert rectangle_transform(source, whole) is None
    assert rectangle_transform(whole, (4.0, 0.0, -4.0, 8.0)) == Matrix(-1.0, 0.0, 0.0, 2.0, 4.0, 0.0)
    assert not isfinite(rectangle_transform(whole, (0.0, 0.0, nan, 4.0)).m11)
    none = fixed.BeginContainer(whole, (0.0, 0.0, 0.0, 0.0), 1, unit=PIXEL)
    records = fixed.Save(1), fixed.TranslateWorldTransform(8.0, 0.0), none, square()
    assert box(drawn(*records)) == (8, 0, 10, 2)
    # The index no longer stands for the save.
    assert box(drawn(*records[:3], fixed.Restore(1), fixed.EndContainer(1), square())) == (8, 0, 10, 2)


def test_a_container_of_almost_no_effect_has_none():
    """GDI+ takes a matrix within its tolerance of the identity for the identity, and leaves out the product."""
    world = Matrix(3.0, 0.0, 0.0, 3.0)
    assert Coordinates(container=Matrix(1.0005, 0.0, 0.0, 1.0), world=world).matrix == world
    assert Coordinates(container=Matrix(1.0005, 0.0, 0.0, 1.0, 1.0, 0.0), world=world).matrix.m11 > 3.001


def states():
    return SavedStates()


def test_an_index_stands_for_its_last_save_once():
    saved = states()
    saved.save(1, "old", container=False)
    saved.save(1, "new", container=False)
    assert saved.restore(1, container=False) == "new"
    assert saved.restore(1, container=False) is None


def test_restoring_discards_later_states():
    saved = states()
    for index in range(4):
        saved.save(index, str(index), container=index % 2 == 1)
    assert saved.restore(1, container=True) == "1"
    assert saved.restore(2, container=False) is None and saved.restore(3, container=True) is None
    assert saved.restore(0, container=False) == "0"


def test_the_wrong_way_to_restore_uses_up_the_index():
    for container in (False, True):
        saved = states()
        saved.save(1, "state", container=container)
        assert saved.restore(1, container=not container) is None
        assert saved.restore(1, container=container) is None


def test_the_table_of_indexes_grows_slowly():
    saved = states()
    for index, found in ((32, False), (2**32 - 1, False), (31, True), (47, True), (64, False), (63, True), (64, True)):
        saved.save(index, "state", container=False)
        assert (saved.restore(index, container=False) is not None) == found


def test_states_of_a_file():
    step = fixed.TranslateWorldTransform(8.0, 0.0)
    records = fixed.Save(0), step, fixed.BeginContainerNoParams(1), step, fixed.Save(2), step
    for end, left in (
        (fixed.Restore(2), 16),
        (fixed.EndContainer(1), 8),
        (fixed.Restore(0), 0),
        (fixed.Restore(1), 24),
        (fixed.Restore(5), 24),
    ):
        assert box(drawn(*records, end, square())) == (left, 0, left + 2, 2)


MATRICES = (
    Matrix(0.8, 0.5, -0.5, 0.8, 20.0, 16.0),
    Matrix(1.0, 0.3, -0.6, 0.8, 20.0, 15.0),
    Matrix(0.0, 1.0, -1.0, 0.0, 16.0, 16.0),
)


@pytest.mark.parametrize("matrix", MATRICES)
@pytest.mark.parametrize("style", [LineStyle.SOLID, LineStyle.DASH])
def test_pens_in_pixels_do_not_depend_on_the_transform(matrix, style):
    """The same points on the device give the same stroke, up to what rounding moves over an edge."""
    pen = Pen(3.0, SolidBrush(0x800000FF), PIXEL, line_style=style)
    points = [(-9.0, -7.0), (8.0, -5.0), (6.0, 8.0)]
    clip = 0, 0, 40, 40

    def stroke(points, matrix):
        record = DrawLines(Points.floats(points), pen=0)
        spans = aliased.stroke(record, pen, aliased.Stage(matrix, Area(clip), SolidInk(0x800000FF)))
        return {(x, y) for y, start, end in spans for x in range(start, end)}

    turned, plain = stroke(points, matrix), stroke(matrix.transform(points), IDENTITY)
    assert len(plain) > 40 and len(turned ^ plain) <= 2


def test_any_numbers_end_without_an_error():
    """GDI+ ignores or accepts whatever a file has, so nothing may raise."""
    source = random.Random(48)
    values = (0.0, 1.0, -1.0, 0.5, 90.0, 1e-10, 1e-30, 1e10, 1e30, 3.4e38, -3.4e38, inf, -inf, nan, 7.3, -2.2)

    def some(count):
        return tuple(source.choice(values) for _ in range(count))

    def change():
        append = source.random() < 0.5
        index = source.randrange(3)
        return source.choice(
            (
                lambda: fixed.SetWorldTransform(some(6)),
                lambda: fixed.MultiplyWorldTransform(some(6), append=append),
                lambda: fixed.TranslateWorldTransform(*some(2), append=append),
                lambda: fixed.ScaleWorldTransform(*some(2), append=append),
                lambda: fixed.RotateWorldTransform(*some(1), append=append),
                lambda: fixed.SetPageTransform(*some(1), unit=source.randrange(8)),
                lambda: fixed.SetPixelOffsetMode(mode=source.randrange(6)),
                lambda: fixed.BeginContainer(some(4), some(4), index, unit=source.randrange(8)),
                lambda: fixed.BeginContainerNoParams(index),
                lambda: fixed.EndContainer(index),
                lambda: fixed.Save(index),
                lambda: fixed.Restore(index),
                fixed.ResetWorldTransform,
            )
        )()

    for _ in range(60):
        writer = Writer(dpi=source.choice(((96, 96), (1, 2**31 - 1))), display=source.random() < 0.5)
        pen = writer.define(0, Pen(source.choice(values), SolidBrush(0xFF000000), source.randrange(7)))
        for _ in range(12):
            writer.add(
                change(),
                FillRects(0xFF000000, ((0, 0, 9, 9), (2, 2, 4, 4)), color_brush=True),
                FillPolygon(0x80FF0000, Points.floats([(0, 0), (9, 3), (4, 9)]), color_brush=True),
                FillEllipse(0xFF000000, (1, 1, 8, 8), color_brush=True),
                DrawRects(((0, 0, 9, 9),), pen=pen),
                DrawEllipse((1, 1, 8, 8), pen=pen),
                DrawLines(Points.floats([(0, 0), (0, 9), (9, 0)]), pen=pen),
            )
        assert not play(finish(writer), Graphics(32, 32))
