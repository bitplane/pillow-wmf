"""What ``wmf.from_emf`` writes for figures and bitmaps that a WMF has no such record for, against the EMF's picture."""

import struct
from dataclasses import replace

import pytest
from PIL import ImageChops, ImageFilter

from pillow_wmf import RasterContext, emf, play, wmf
from pillow_wmf.constants import RGN_COPY
from pillow_wmf.emf.fixed import Pie
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.objects import BitmapData, RegionGeometry

SIZE = 319, 239
COPY, INVERT, XOR_PEN, COPY_PEN = 0xCC0020, 0x660046, 7, 13


def picture(metafile):
    dc = RasterContext(*SIZE)
    play(metafile, dc, rect=(0, 0, *SIZE))
    return dc.image.convert("RGB")


def off(metafile, near=1):
    """How many pixels have no like in the other picture, or no pixel near them."""
    pictures = picture(metafile), picture(wmf.from_emf(metafile, embed=False))
    assert len(pictures[0].getcolors(1 << 17)) > 1
    worst = None
    for one, other in (pictures, pictures[::-1]):
        low, high = (other.filter(kind(near)) for kind in (ImageFilter.MinFilter, ImageFilter.MaxFilter))
        beyond = ImageChops.lighter(ImageChops.subtract(one, high), ImageChops.subtract(low, one))
        worst = beyond if worst is None else ImageChops.lighter(worst, beyond)
    red, green, blue = worst.split()
    return SIZE[0] * SIZE[1] - ImageChops.lighter(ImageChops.lighter(red, green), blue).histogram()[0]


def drawing(draw):
    dc = emf.Recorder()
    draw(dc)
    return dc.metafile(frame=dc.frame((0, 0, *SIZE)))


def outlined(figure, pen, rop2=COPY_PEN, mode=1):
    def draw(dc):
        dc.rectangle(0, 0, 130, 239)
        dc.set_rop2(rop2)
        dc.set_background_mode(mode)
        dc.select_object(dc.ext_create_pen(*pen))
        dc.select_object(dc.create_brush(0, 0xFF80, 0))
        figure(dc)

    return drawing(draw)


FIGURES = {
    "rectangle": lambda dc: dc.rectangle(20, 20, 250, 190),
    "ellipse": lambda dc: dc.ellipse(20, 20, 250, 190),
    "polygon": lambda dc: dc.polygon(((20, 20), (250, 60), (100, 200))),
}


@pytest.mark.parametrize("rop", [COPY, INVERT, 0x330008])
@pytest.mark.parametrize("record", ["stretch_dib", "dib_stretch_blt", "dib_bit_blt"])
def test_a_part_of_a_top_down_bitmap_keeps_its_rows(record, rop):
    pixels = bytes(value * 37 % 251 for value in range(4 * 12 * 12))
    bitmap = BitmapData("dib", struct.pack("<IiiHHIIiiII", 40, 12, 12, 1, 32, 0, len(pixels), 0, 0, 0, 0) + pixels)

    def draw(dc):
        if record == "stretch_dib":
            dc.stretch_dib(40, 60, 36, 15, 0, 0, 12, 12, rop, 0, bitmap)
        elif record == "dib_stretch_blt":
            dc.dib_stretch_blt(40, 60, 36, 15, 0, 0, 12, 12, rop, bitmap)
        else:
            dc.dib_bit_blt(40, 60, 12, 12, 0, 0, rop, bitmap)

    metafile = drawing(draw)
    header = struct.pack("<3i", 40, 12, 12)
    records = []
    for each in metafile.records:
        if hasattr(each, "src_y"):  # The recorder keeps the rows from the bottom up, and all of them.
            assert header in each.data
            rows = "src_height" if hasattr(each, "src_height") else "height"
            each = replace(each, data=each.data.replace(header, struct.pack("<3i", 40, 12, -12)), src_y=7, **{rows: 5})
        records.append(each)
    assert off(replace(metafile, records=tuple(records))) == 0


@pytest.mark.parametrize("mode", [0, 1])
def test_a_sheared_gradient_has_all_corners(mode):
    def draw(dc):
        dc.set_world_transform(1, 0.3, 0, 1, 43, 29)
        dc.gradient_fill(mode, ((32, 79, 0xFF00, 0, 0, 0), (206, 63, 0, 0xFF00, 0, 0)), ((0, 1),))

    assert off(drawing(draw)) == 0


def test_an_arc_goes_on_from_where_the_last_line_ended():
    def draw(dc):
        dc.line_to(200, 100)
        dc.set_window_origin(-60, -40)
        dc.arc_to(100, 20, 200, 80, 100, 50, 200, 50)

    assert off(drawing(draw)) == 0


def test_an_arc_before_any_move_starts_at_the_origin_of_the_new_mapping():
    def draw(dc):
        dc.set_window_origin(-60, -40)
        dc.arc_to(100, 20, 200, 80, 100, 50, 200, 50)

    assert off(drawing(draw)) == 0


@pytest.mark.parametrize("name", ["rectangle", "round_rect", "ellipse"])
def test_a_box_no_wider_than_the_pen_inside_of_it_is_only_filled(name):
    box = 30, 40, 200, 45
    corners = (9, 5) if name == "round_rect" else ()
    metafile = outlined(lambda dc: getattr(dc, name)(*box, *corners), (0x10006, 8, 0x2040FF, 0, 0, ()))
    assert off(metafile, near=3) <= 1  # The outline is placed at whole pixels.


@pytest.mark.parametrize("width", [2, 3, 4, 5, 8, 12, 20])
@pytest.mark.parametrize("name", ["rectangle", "ellipse"])
def test_a_pen_inside_of_a_box_reaches_the_same_pixels(name, width):
    dc = wmf.Recorder()
    dc.set_map_mode(8)
    dc.set_window_origin(0, 0)
    dc.set_window_extent(700, 500)
    dc.select_object(dc.create_pen(6, width, 0x2040FF))
    getattr(dc, name)(21, 33, 660, 450)
    metafile = emf.from_wmf(dc.metafile())
    size = 1024, 731  # Its own: a unit isn't a whole number of pixels.
    pictures = []
    for each in metafile, wmf.from_emf(metafile, embed=False):
        screen = RasterContext(*size)
        play(each, screen, rect=(0, 0, *size))
        pictures.append(screen.image.convert("RGB"))
    assert ImageChops.difference(*pictures).getbbox() is None


@pytest.mark.parametrize("figure", FIGURES)
def test_a_pen_inside_of_figures_is_as_flat_as_a_stretched_page(figure):
    def draw(dc):
        dc.set_map_mode(8)
        dc.set_window_extent(300, 300)
        dc.set_viewport_extent(300, 100)
        dc.select_object(dc.create_pen(6, 20, 0x2040FF))
        FIGURES[figure](dc)

    assert off(drawing(draw), near=3) == 0


@pytest.mark.parametrize("figure", FIGURES)
@pytest.mark.parametrize(
    "pen, rop2",
    [
        ((0x12200, 15, 0x2040FF, 0, 0, ()), XOR_PEN),
        ((0x12200, 15, 0x2040FF, 0, 0, ()), 6),
        ((0x12200, 15, 0x2040FF, 2, 3, ()), COPY_PEN),
    ],
    ids=["xor", "not", "gaps of a hatched pen"],
)
def test_a_figure_is_filled_beside_its_outline(figure, pen, rop2):
    # The outline is placed at whole pixels.
    assert off(outlined(FIGURES[figure], pen, rop2), near=3) < 100


@pytest.mark.parametrize("rop2", [XOR_PEN, 11, COPY_PEN])
@pytest.mark.parametrize("figure", ["line", "arc"])
def test_what_follows_a_line_goes_on_from_its_end(figure, rop2):
    def draw(dc):
        dc.set_rop2(rop2)
        dc.set_background_mode(1)
        dc.select_object(dc.ext_create_pen(0x12200, 15, 0x2040FF, 2, 3, ()))
        if figure == "line":
            dc.line_to(200, 100)
        else:
            dc.arc_to(100, 20, 200, 80, 100, 50, 200, 50)
        dc.set_rop2(COPY_PEN)
        dc.select_object(dc.create_pen(0, 0, 0))
        dc.line_to(60, 200)

    assert off(drawing(draw), near=3) < 5  # The outline is placed at whole pixels.


@pytest.mark.parametrize("rop2", [XOR_PEN, COPY_PEN])
def test_a_rectangle_is_not_filled_between_its_dashes(rop2):
    assert off(outlined(FIGURES["rectangle"], (7, 1, 0x2040FF, 0, 0, (5, 3)), rop2)) == 0


@pytest.mark.parametrize("width", [2, 40])
@pytest.mark.parametrize("extended", [False, True])
def test_a_pen_becomes_an_outline_only_if_it_is_visibly_oval(width, extended):
    """Where the pixels of the device aren't square. A thin outline would have gaps in a smaller picture."""
    dc = emf.Recorder(device=ReferenceDevice((1024, 768), (380, 310)))
    pen = dc.ext_create_pen(0x10000, width, 0xFF) if extended else dc.create_pen(0, width, 0xFF)
    dc.select_object(pen)
    dc.polyline(((40, 60), (150, 180), (280, 50)))
    converted = wmf.from_emf(dc.metafile(frame=dc.frame((0, 0, *SIZE))), embed=False)
    names = {type(record).__name__ for record in converted.records}
    assert ("PolyPolygon" in names) == (width == 40)
    small = RasterContext(80, 60)
    play(converted, small, rect=(0, 0, 80, 60))
    red = small.image.convert("RGB").split()[1].point(lambda value: 255 * (value < 128))
    left, _, right, _ = red.getbbox()
    assert all(red.crop((x, 0, x + 1, 60)).getbbox() for x in range(left, right))


@pytest.mark.parametrize("path", [False, True])
def test_a_clip_to_nothing_hides_what_follows(path):
    def draw(dc):
        dc.rectangle(10, 10, 60, 60)
        if path:
            dc.begin_path()
            dc.end_path()
            dc.select_clip_path(RGN_COPY)
        else:
            dc.ext_select_clip_region(dc.create_region(RegionGeometry(())), RGN_COPY)
        dc.rectangle(80, 80, 200, 200)

    assert off(drawing(draw)) == 0


@pytest.mark.parametrize("width", [100, 3000, 16382])
def test_a_pie_on_a_large_scale_keeps_its_sweep(width):
    """The EMF has its ends as far out as fits in 32 bits."""
    dc = wmf.Recorder()
    dc.set_map_mode(8)
    dc.set_window_extent(1, 1)
    dc.set_viewport_extent(width, 1)
    dc.pie(0, 0, 8194, 10, 8194, 0, 0, 10)
    metafile = emf.from_wmf(dc.metafile())
    (pie,) = (record for record in metafile.records if isinstance(record, Pie))
    middle = pie.left + pie.right, pie.top + pie.bottom
    # From the corner above on the right to that below on the left.
    assert 2 * pie.start_x > middle[0] and 2 * pie.start_y < middle[1]
    assert 2 * pie.end_x < middle[0] and 2 * pie.end_y > middle[1]


@pytest.mark.parametrize("points", [(), ((150, 150),)])
def test_polygons_of_which_one_has_no_line_are_not_drawn(points):
    def draw(dc):
        dc.rectangle(10, 10, 60, 60)
        dc.poly_polygon((((80, 80), (200, 80), (140, 200)), points))

    assert off(drawing(draw)) == 0
