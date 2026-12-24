"""Metafiles as images of a file: each kind, its placement, and the limits on nesting."""

import io
import struct
import sys
from dataclasses import replace
from weakref import WeakSet

import pytest
from PIL import Image as PillowImage

from pillow_wmf import Limits, PlaceableHeader, Recorder, emf, play, surface, wmf
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emf import variable
from pillow_wmf.emfplus import Graphics, Points, Writer, fixed
from pillow_wmf.emfplus import graphics as graphics_module
from pillow_wmf.emfplus.brushes import TextureBrush
from pillow_wmf.emfplus.constants import MetafileType, PixelOffsetMode, UnitType
from pillow_wmf.emfplus.drawing import DrawImage, DrawImagePoints, FillEllipse, FillRects
from pillow_wmf.emfplus.image_geometry import Extent
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.metafile_bitmap import MetafileBitmap, world_pixel
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.player import Player
from pillow_wmf.emfplus.single import Matrix
from pillow_wmf.emfplus.validation import NO_OBJECT
from pillow_wmf.mapping import ReferenceDevice

DEVICE = ReferenceDevice((1280, 1024), (320, 256))
WHITE, RED, BLUE = (255, 255, 255), (255, 0, 0), (0, 0, 255)
SIZE = 32


def frame(extent, origin=0):
    far = origin + extent - 1
    return {"bounds": (origin, origin, far, far), "frame": (origin * 25, origin * 25, far * 25, far * 25)}


def square(*rect, color=0xFF0000):
    return (
        gdi.CreateBrushIndirect(1, 0, color, 0),
        gdi.SelectObject(1),
        gdi.SelectObject(0x80000008),
        gdi.Rectangle(*rect),
    )


def plain(*records, extent=16, origin=0):
    return emf.Metafile.build(records or square(4, 4, 12, 8), **frame(extent, origin), device=DEVICE)


def plus(*records, extent=16, origin=0, get_dc=()):
    writer = Writer()
    writer.add(*records)
    if get_dc:
        writer.get_dc(*get_dc)
    return writer.metafile(**frame(extent, origin), device=DEVICE)


def fill(*rect, color=0xFFFF0000):
    return FillRects(color, (rect,), color_brush=True)


def image_of(metafile, kind=MetafileType.EMF):
    return MetafileImage(kind, metafile.to_bytes())


def drawn(metafile, size=SIZE, **options):
    graphics = Graphics(size, size)
    return graphics.image, play(metafile, graphics, **options)


def holding(image, destination, source=(0.0, 0.0, 16.0, 16.0), *, unit=UnitType.PIXEL, before=()):
    """A file of 32 pixels with one metafile image."""
    writer = Writer()
    writer.define(0, image)
    if len(destination) == 4:
        record = DrawImage(NO_OBJECT, unit, source, destination, image=0)
    else:
        record = DrawImagePoints(NO_OBJECT, unit, source, Points.floats(destination), image=0)
    writer.add(*before, record)
    return writer.metafile(**frame(SIZE), device=DEVICE)


def box(image, color):
    found = [(x, y) for y in range(image.height) for x in range(image.width) if image.getpixel((x, y)) == color]
    if not found:
        return None
    xs, ys = zip(*found, strict=True)
    return min(xs), min(ys), max(xs) + 1, max(ys) + 1


CURVES = FillEllipse(0x80FF0000, (3.0, 2.0, 11.0, 9.0), color_brush=True), fill(1.0, 12.0, 9.0, 3.0)


@pytest.mark.parametrize("rect", [(8, 4, 24, 20), (2, 3, 30, 17), (-6, 10, 20, 40)])
@pytest.mark.parametrize("metafile", [plain(), plus(*CURVES, get_dc=square(8, 8, 15, 15))], ids=("plain", "plus"))
def test_a_whole_metafile_plays_as_on_its_own(metafile, rect):
    left, top, right, bottom = rect
    nested, omissions = drawn(holding(image_of(metafile), tuple(map(float, (left, top, right - left, bottom - top)))))
    alone, _ = drawn(metafile, rect=rect)
    assert not omissions and nested.tobytes() == alone.tobytes()


def test_a_placeable_wmf_fills_the_destination():
    dc = Recorder()
    dc.select_object(dc.create_brush(0, 0xFF0000, 0))
    dc.rectangle(100, 100, 300, 200)
    data = dc.to_bytes(placeable=PlaceableHeader(0, 0, 400, 400, inch=100))
    nested, omissions = drawn(holding(MetafileImage.from_placeable(data), (8.0, 4.0, 16.0, 16.0), (0, 0, 400, 400)))
    alone = Graphics(SIZE, SIZE)
    play(data, alone, rect=(8, 4, 24, 20))
    assert not omissions and nested.tobytes() == alone.image.tobytes() and box(nested, BLUE)
    inches = holding(MetafileImage.from_placeable(data), (8.0, 4.0, 16.0, 16.0), (0, 0, 4, 4), unit=UnitType.INCH)
    assert drawn(inches)[0].tobytes() == nested.tobytes()


@pytest.mark.parametrize("change", [{"right": 0}, {"bottom": 0}, {"checksum": 1}])
def test_a_wmf_without_valid_bounds_is_no_image(change):
    """A file like this becomes an EMF first."""
    dc = Recorder()
    dc.select_object(dc.create_brush(0, 0xFF0000, 0))
    dc.rectangle(100, 100, 300, 200)
    data = dc.to_bytes(placeable=replace(PlaceableHeader(0, 0, 400, 400), **change))
    nested, omissions = drawn(holding(MetafileImage.from_placeable(data), (8.0, 4.0, 16.0, 16.0), (0, 0, 400, 400)))
    assert not omissions and set(nested.get_flattened_data()) == {WHITE}
    alone = Graphics(SIZE, SIZE)
    play(data, alone)
    assert box(alone.image, BLUE)


def test_part_of_a_metafile_fills_the_destination_and_ends_there():
    source = (4.0, 4.0, 8.0, 8.0)
    image, omissions = drawn(holding(image_of(plain()), (8.0, 8.0, 16.0, 16.0), source))
    whole, _ = drawn(plain(), rect=(0, 0, 32, 32))  # GDI plays all of it, in proportion.
    inside = 8, 8, 24, 24
    assert not omissions and image.crop(inside).tobytes() == whole.crop(inside).tobytes() and box(image, BLUE)
    image, omissions = drawn(holding(image_of(plus(fill(4.0, 4.0, 4.0, 8.0))), (8.0, 8.0, 16.0, 16.0), source))
    assert not omissions and box(image, RED)[:2] == (8, 8)
    everywhere = plain(*square(-50, -50, 50, 50)), plus(fill(-50.0, -50.0, 100.0, 100.0))
    for metafile, color in zip(everywhere, (BLUE, RED), strict=True):
        image, _ = drawn(holding(image_of(metafile), (8.0, 8.0, 16.0, 16.0), source))
        assert box(image, color) == (8, 8, 24, 24)


def test_no_region_of_the_metafile_reaches_beyond_the_destination():
    metafile = plain(gdi.SetMetaRgn(), *square(-50, -50, 50, 50))
    image, _ = drawn(holding(image_of(metafile), (8.0, 8.0, 16.0, 16.0)))
    assert box(image, BLUE) == (8, 8, 24, 24)


CLIPS = {
    "rectangle": (fixed.SetClipRect((6.0, 7.0, 9.0, 8.0), combine=0),),
    "ragged": (
        fixed.SetClipRect((6.0, 7.0, 14.0, 12.0), combine=0),
        fixed.SetClipRect((9.0, 9.0, 4.0, 3.0), combine=4),
    ),
}


@pytest.mark.parametrize("clip", CLIPS)
def test_the_clip_holds_for_all_records_of_a_metafile(clip):
    """No region that the file selects or resets reaches beyond it, and it ends with the file's container."""
    everywhere = square(-50, -50, 50, 50)
    files = (
        (plain(gdi.SetMetaRgn(), *everywhere), BLUE),
        (plus(fixed.ResetClip(), fill(-50.0, -50.0, 100.0, 100.0)), RED),
        (plus(get_dc=everywhere), BLUE),
    )
    shape, _ = drawn(plus(*CLIPS[clip], fill(4.0, 4.0, 16.0, 16.0), extent=32))
    for metafile, color in files:
        image, omissions = drawn(holding(image_of(metafile), (4.0, 4.0, 16.0, 16.0), before=CLIPS[clip]))
        assert not omissions
        assert [pixel == color for pixel in image.get_flattened_data()] == [
            pixel == RED for pixel in shape.get_flattened_data()
        ]


def test_the_clip_of_a_metafile_ends_with_it():
    inner = image_of(plus(fixed.SetClipRect((0.0, 0.0, 1.0, 1.0), combine=0)))
    writer = Writer()
    writer.define(0, inner)
    writer.add(
        fixed.SetClipRect((2.0, 2.0, 9.0, 9.0), combine=0),
        DrawImage(NO_OBJECT, UnitType.PIXEL, (0, 0, 16, 16), (0, 0, 16, 16), image=0),
        fill(0.0, 0.0, 32.0, 32.0),
    )
    image, _ = drawn(writer.metafile(**frame(SIZE), device=DEVICE))
    assert box(image, RED) == (2, 2, 11, 11)


def test_metafiles_follow_the_coordinates():
    expected, _ = drawn(holding(image_of(plain()), (4.0, 8.0, 20.0, 16.0)))
    for before in (
        (fixed.SetWorldTransform((2.0, 0.0, 0.0, 2.0, 0.0, 0.0)),),
        (fixed.SetPageTransform(unit=UnitType.PIXEL, scale=2.0),),
        (fixed.BeginContainer((0.0, 0.0, 2.0, 2.0), (0.0, 0.0, 1.0, 1.0), 3, unit=UnitType.PIXEL),),
    ):
        image, omissions = drawn(holding(image_of(plain()), (2.0, 4.0, 10.0, 8.0), before=before))
        assert not omissions and image.tobytes() == expected.tobytes()


def test_a_half_pixel_moves_a_metafile_once():
    half = fixed.SetPixelOffsetMode(mode=PixelOffsetMode.HALF)
    inner = image_of(plus(*CURVES, get_dc=square(8, 8, 15, 15)))
    images = [
        drawn(holding(inner, (4.0, 8.0, 20.0, 16.0), before=before))[0].tobytes()
        for before in (
            (fixed.TranslateWorldTransform(-0.5, -0.5),),
            (half,),
            (half, fixed.BeginContainerNoParams(1)),
            (),
        )
    ]
    assert images[0] == images[1] == images[2] != images[3]


def test_the_last_pixel_is_a_page_unit():
    """The inner file's rectangle reaches its right edge, less a unit of the outer file's page."""
    inner = image_of(plus(fill(0.0, 0.0, 15.0, 15.0)))
    edges = []
    for factor in (1.0, 4.0, 32.0):  # 32, 8 and 1 units. The last one keeps its size.
        page = fixed.SetPageTransform(unit=UnitType.PIXEL, scale=factor)
        image, _ = drawn(holding(inner, (0.0, 0.0, 32.0 / factor, 32.0 / factor), before=(page,)))
        edges.append(box(image, RED)[2])
    assert edges == [31, 28, 30]


def test_state_stays_in_its_own_file():
    inner = plus(fixed.SetClipRect((0.0, 0.0, 1.0, 1.0), combine=0), fixed.SetWorldTransform((2.0, 0, 0, 2.0, 0, 0)))
    writer = Writer()
    writer.define(0, image_of(inner))
    writer.add(DrawImage(NO_OBJECT, UnitType.PIXEL, (0, 0, 16, 16), (0, 0, 16, 16), image=0), fill(4.0, 4.0, 4.0, 4.0))
    image, omissions = drawn(writer.metafile(**frame(SIZE), device=DEVICE))
    assert not omissions and box(image, RED) == (4, 4, 8, 8)


def placeable(*rect):
    dc = Recorder()
    dc.select_object(dc.create_brush(0, 0xFF0000, 0))
    dc.select_object(dc.create_pen(5, 0, 0))
    dc.rectangle(*rect)
    return MetafileImage.from_placeable(dc.to_bytes(placeable=PlaceableHeader(0, 0, 16, 16)))


MIRRORED = (24.0, 8.0), (8.0, 8.0), (24.0, 24.0)
EXCHANGED = (8.0, 8.0), (8.0, 24.0), (24.0, 8.0)
QUARTER = (24.0, 8.0), (24.0, 24.0), (8.0, 8.0)
HALF_TURN = (24.0, 24.0), (8.0, 24.0), (24.0, 8.0)


def left_open(kind, restore):
    """A metafile that saves the DC, changes it, and may restore it."""
    if kind == "wmf":
        dc = Recorder()
        dc.save_dc()
        dc.select_object(dc.create_brush(0, 0xFF0000, 0))
        dc.rectangle(0, 0, 4, 4)
        dc.intersect_clip_rect(0, 0, 4, 4)
        dc.set_rop2(7)
        if restore:
            dc.restore_dc(-1)
        return MetafileImage.from_placeable(dc.to_bytes(placeable=PlaceableHeader(0, 0, 16, 16)))
    changes = gdi.SaveDC(), *square(0, 0, 4, 4), gdi.IntersectClipRect(0, 0, 4, 4), gdi.SetROP2(7)
    records = (*changes, gdi.RestoreDC(-1)) if restore else changes
    if kind == "emf":
        return image_of(plain(*records))
    writer = Writer(dual=kind == "dual")
    writer.add(fixed.Save(1), fixed.SetClipRect((0.0, 0.0, 4.0, 4.0), combine=0))
    if restore:
        writer.add(fixed.Restore(1))
    writer.get_dc(*records)
    return image_of(writer.metafile(**frame(16), device=DEVICE))


@pytest.mark.parametrize("kind", ["wmf", "emf", "plus", "dual"])
@pytest.mark.parametrize("points", [(0.0, 0.0, 16.0, 16.0), QUARTER], ids=("upright", "turned"))
def test_levels_that_a_metafile_leaves_open_end_with_it(kind, points):
    """The outer file draws on, and restores its own level."""
    pictures = []
    for restore in (True, False):
        writer = Writer()
        writer.define(0, left_open(kind, restore))
        writer.get_dc(gdi.IntersectClipRect(0, 0, 30, 30), gdi.SaveDC(), gdi.IntersectClipRect(0, 0, 20, 20))
        if len(points) == 4:
            writer.add(DrawImage(NO_OBJECT, UnitType.PIXEL, (0, 0, 16, 16), points, image=0))
        else:
            writer.add(DrawImagePoints(NO_OBJECT, UnitType.PIXEL, (0, 0, 16, 16), Points.floats(points), image=0))
        writer.add(fill(0.0, 28.0, 32.0, 4.0))
        writer.get_dc(*square(16, 16, 32, 32, color=0x00FF00), gdi.RestoreDC(-1), gdi.Rectangle(2, 20, 32, 32))
        image, omissions = drawn(writer.metafile(**frame(SIZE), device=DEVICE))
        assert not omissions and box(image, BLUE) and box(image, RED) and box(image, (0, 255, 0))
        pictures.append(image.tobytes())
    assert pictures[0] == pictures[1]


@pytest.mark.parametrize(
    ("points", "quarter"),
    [(MIRRORED, (16, 8)), (EXCHANGED, (8, 8)), (QUARTER, (16, 8)), (HALF_TURN, (16, 16))],
    ids=("mirrored", "exchanged", "quarter", "half"),
)
@pytest.mark.parametrize(
    "image",
    [
        image_of(plain(*square(0, 0, 8, 8))),
        image_of(plus(get_dc=square(0, 0, 8, 8))),
        image_of(plus(fill(0.0, 0.0, 8.0, 8.0, color=0xFF0000FF))),
        placeable(0, 0, 8, 8),
    ],
    ids=("emf", "get-dc", "plus", "wmf"),
)
def test_turned_and_mirrored_metafiles(image, points, quarter):
    """The first quarter of the metafile goes where the points say, give or take the pixel that GDI+ takes off."""
    picture, omissions = drawn(holding(image, points))
    assert not omissions
    left, top, right, bottom = box(picture, BLUE)
    x, y = quarter
    assert all(abs(edge - wanted) <= 2 for edge, wanted in zip((left, top), quarter, strict=True))
    assert abs(right - x - 8) <= 2 and abs(bottom - y - 8) <= 2


def ways(image, points, **options):
    """Whether the GDI records play on a bitmap of their own, whose edges are smooth when it is drawn."""
    colors = set(drawn(holding(image, points, **options))[0].get_flattened_data())
    return bool(colors - {WHITE, BLUE})


def test_the_way_depends_on_the_kind_and_the_transform():
    emf_image, wmf_image = image_of(plain(*square(3, 3, 12, 9))), placeable(3, 3, 12, 9)
    skewed = (4.3, 4.0), (24.0, 9.0), (2.0, 22.0)
    skewed_mirror = (24.0, 4.0), (4.3, 9.0), (26.0, 22.0)
    upright_mirror = (24.4, 8.3), (8.0, 8.3), (24.4, 24.0)
    assert not ways(emf_image, skewed) and not ways(emf_image, skewed_mirror)
    assert ways(emf_image, upright_mirror) and ways(wmf_image, upright_mirror)
    assert ways(wmf_image, skewed)


@pytest.mark.parametrize("points", [((6.0, 4.0), (26.0, 10.0), (2.0, 24.0)), MIRRORED])
def test_a_part_that_is_turned_ends_at_its_edges(points):
    everything = image_of(plain(*square(-50, -50, 80, 80)))
    picture, omissions = drawn(holding(everything, points, (4.0, 4.0, 8.0, 8.0)))
    last = tuple(second + third - first for first, second, third in zip(*points, strict=True))
    xs, ys = zip(*points, last, strict=True)
    left, top, right, bottom = box(picture, BLUE)
    assert not omissions
    assert left >= min(xs) - 2 and top >= min(ys) - 2 and right <= max(xs) + 2 and bottom <= max(ys) + 2
    assert (right - left) * (bottom - top) >= 0.7 * (max(xs) - min(xs)) * (max(ys) - min(ys))


def test_pixels_that_gdi_leaves_alone_are_transparent_unless_the_bitmap_is_copied():
    image = image_of(plain(*square(4, 4, 12, 12)))
    before = (fill(0.0, 0.0, 32.0, 32.0),)
    over, _ = drawn(holding(image, MIRRORED, before=before))
    assert over.getpixel((9, 9)) == RED and over.getpixel((16, 16)) == BLUE
    writer, graphics = Writer(), Graphics(SIZE, SIZE)
    writer.define(0, image)
    writer.add(*before, fixed.SetCompositingMode(mode=1))
    writer.add(DrawImagePoints(NO_OBJECT, UnitType.PIXEL, (0, 0, 16, 16), Points.floats(MIRRORED), image=0))
    assert not play(writer.metafile(**frame(SIZE), device=DEVICE), graphics)
    assert graphics.alpha.getpixel((9, 9)) == 0 and graphics.alpha.getpixel((16, 16)) == 255
    assert graphics.alpha.getpixel((2, 2)) == 255


def test_an_emf_plus_file_draws_the_bitmap_in_its_own_state():
    """The clip of its EMF+ records cuts the bitmap, but not GDI records that play under a transform."""
    clipped = Writer()
    clipped.add(fixed.SetClipRect((0.0, 0.0, 4.0, 16.0), combine=0))
    clipped.get_dc(*square(0, 0, 16, 16))
    image = image_of(clipped.metafile(**frame(16), device=DEVICE))
    mirrored, turned = (box(drawn(holding(image, points))[0], BLUE) for points in (MIRRORED, QUARTER))
    assert mirrored[2] - mirrored[0] <= 5 and turned[2] - turned[0] >= 14


def test_the_size_of_the_bitmap():
    identity = Matrix()

    def size(width, height, matrix=identity):
        bitmap = MetafileBitmap.of(Extent(3.0, 5.0, width, height), matrix)
        return None if bitmap is None else bitmap.size

    assert size(40.4, 7.5) == (40, 8) and size(0.4, 9.0) is None
    assert size(30.0, 10.0, Matrix(0.0, 2.0, -1.0, 0.0)) == (60, 10)
    # One side of at most 1024 pixels, and then the other one in proportion down to 512.
    assert size(2048.0, 1500.0) == (1024, 750) and size(1500.0, 2048.0) == (750, 1024)
    assert size(4096.0, 600.0) == (1024, 512) and size(4096.0, 300.0) == (1024, 300)


def test_the_pixel_of_a_turned_transform():
    assert world_pixel(Matrix()) == (1.0, 1.0) and world_pixel(Matrix(2.0, 0.0, 0.0, -4.0)) == (0.5, 0.25)
    assert world_pixel(Matrix(1.0, 1.0, -1.0, 1.0)) == (1.0, 0.0)


def test_the_region_of_a_record_turns_with_the_metafile():
    region = struct.pack("<8I4i", 32, 1, 1, 16, 0, 0, 8, 16, 0, 0, 8, 16)
    records = variable.ExtSelectClipRgn(5, region), *square(0, 0, 16, 16)
    left, top, right, bottom = box(drawn(holding(image_of(plain(*records)), QUARTER))[0], BLUE)
    assert right - left >= 14 and 6 <= bottom - top <= 9 and top <= 10


@pytest.mark.usefixtures("refusing")
def test_a_metafile_is_drawn_whole_or_not_at_all():
    writer = Writer()
    unknown = Bitmap.from_file(b"BM" + bytes(66))
    writer.define(0, TextureBrush(0, unknown))
    writer.add(fill(0.0, 0.0, 8.0, 8.0), FillRects(0, ((1.0, 1.0, 2.0, 2.0),)))
    inner = writer.metafile(**frame(16), device=DEVICE)
    before = fill(0.0, 0.0, 32.0, 2.0, color=0xFF0000FF)
    image, omissions = drawn(holding(image_of(inner), (0.0, 0.0, 16.0, 16.0), before=(before,)))
    assert len(omissions) == 1 and "in its metafile" in omissions[0].reason
    assert "texture brushes" in omissions[0].reason.lower()
    assert box(image, RED) is None and box(image, BLUE) == (0, 0, 32, 2)


def test_a_damaged_metafile_is_an_omission():
    for image in (MetafileImage(MetafileType.EMF, b"no metafile"), image_of(replace_frame(plain()))):
        _, omissions = drawn(holding(image, (0.0, 0.0, 16.0, 16.0)))
        assert "cannot be played" in omissions[0].reason


def test_a_placeable_wmf_of_header_type_0_is_an_omission():
    data = Recorder().to_bytes(placeable=PlaceableHeader(0, 0, 400, 400))
    of_type_0 = data[:22] + bytes(2) + data[24:]
    for file, count in ((data, 0), (of_type_0, 1)):
        _, omissions = drawn(holding(MetafileImage.from_placeable(file), (0.0, 0.0, 16.0, 16.0), (0, 0, 400, 400)))
        assert ["header type 0" in omission.reason for omission in omissions] == [True] * count


def replace_frame(metafile):
    return replace(metafile, header=replace(metafile.header, millimetres=(0, 0)))


def test_a_metafile_without_any_drawing_shows_nothing():
    empty = emf.Metafile.build([gdi.Rectangle(0, 0, 9, 9)], bounds=(0, 0, -1, -1), frame=(0, 0, -26, -26))
    image, omissions = drawn(holding(image_of(empty), (0.0, 0.0, 16.0, 16.0)))
    assert empty.header.empty and not omissions and set(image.get_flattened_data()) == {WHITE}


def test_a_destination_beside_the_picture_shows_nothing():
    for destination in ((40.0, 0.0, 16.0, 16.0), (0.0, 0.0, 0.0, 16.0), (1e30, 0.0, 16.0, 16.0)):
        image, omissions = drawn(holding(image_of(plain()), destination))
        assert not omissions and set(image.get_flattened_data()) == {WHITE}


WHOLE = (0.0, 0.0, 32.0, 32.0)


def nested(levels, metafile=None, *, destination=WHOLE, get_dc=()):
    """Files within each other. Each draws a pixel in its column of the last row after the file within it."""
    metafile = metafile or plain(*square(0, 0, 32, 32), extent=32)
    for level in range(levels):
        writer = Writer()
        writer.define(0, image_of(metafile))
        writer.get_dc(*get_dc)
        writer.add(DrawImage(NO_OBJECT, UnitType.PIXEL, WHOLE, destination, image=0))
        writer.add(fill(float(level % 32), 31.0, 1.0, 1.0))
        metafile = writer.metafile(**frame(SIZE), device=DEVICE)
    return metafile


def test_metafiles_nest_deeper_than_calls_in_python_can():
    """Several calls for each of them would be too many. Windows drew 256, the most that were tried."""
    image, omissions = drawn(nested(sys.getrecursionlimit() // 2))
    assert not omissions and sorted(image.getcolors()) == [(32, RED), (32 * 31, BLUE)]


@pytest.mark.parametrize("levels", [1, 2, 9, 40])
def test_metafiles_within_each_other_play_in_the_order_of_their_records(levels):
    """GDI records come before the image in each file, and its own pixel after it."""
    image, omissions = drawn(nested(levels, get_dc=square(0, 0, 32, 32, color=0x00FF00)))
    assert not omissions and sorted(image.getcolors()) == [(min(levels, 32), RED), (1024 - min(levels, 32), BLUE)]
    green = plus(fill(0.0, 0.0, 4.0, 4.0), extent=32, get_dc=square(8, 8, 32, 32, color=0x00FF00))
    image, omissions = drawn(nested(levels, green, get_dc=square(4, 4, 32, 32)))
    assert not omissions and image.getpixel((2, 2)) == RED and image.getpixel((5, 5)) == BLUE
    assert image.getpixel((9, 9)) == (0, 255, 0) and image.getpixel((0, 31)) == RED


def test_metafiles_mirror_each_other_at_any_depth():
    corner = plain(*square(0, 0, 8, 8), extent=32)
    for levels in 11, 12:
        image, omissions = drawn(nested(levels, corner, destination=(32.0, 0.0, -32.0, 32.0)))
        left, _, right, _ = box(image, BLUE)
        assert not omissions and right - left in (7, 8) and (left > 16) == levels % 2


def test_what_is_missing_at_any_depth_undoes_the_outermost_image():
    writer = Writer()
    writer.define(0, replace(image_of(plain()), data=bytes(200)))
    writer.add(fill(0.0, 0.0, 32.0, 32.0), DrawImage(NO_OBJECT, UnitType.PIXEL, WHOLE, WHOLE, image=0))
    metafile = nested(20, writer.metafile(**frame(SIZE), device=DEVICE))
    image, (omission,) = drawn(metafile)
    assert omission.reason.count("in its metafile") == 1 and "cannot be played" in omission.reason
    assert sorted(image.getcolors()) == [(1, RED), (1023, WHITE)]  # What the outermost file draws itself.


def test_the_memory_of_metafiles_within_each_other_is_limited():
    """A few bytes can ask for a table of 65535 handles."""
    metafile = plain(extent=32)
    for _ in range(1100):
        metafile = replace(metafile, header=replace(metafile.header, handle_count=65535))
        metafile = nested(1, metafile)
    with pytest.raises(ResourceLimitError, match="memory"):
        drawn(metafile)


@pytest.mark.parametrize("gdi_clip", [False, True])
def test_the_clips_of_metafiles_within_each_other_are_limited(gdi_clip):
    """As those of the saved states of one file are."""
    points = [(float(31 * (y % 2)), float(y)) for y in range(32)]
    stripes = struct.pack("<8I", 32, 1, 16, 256, 0, 0, 32, 32)
    stripes += b"".join(struct.pack("<4i", 0, y, 32, y + 1) for y in range(0, 32, 2))

    def clipped(levels):
        metafile = plain(extent=32)
        for _ in range(levels):
            writer = Writer()
            writer.define(0, image_of(metafile))
            if gdi_clip:
                writer.get_dc(variable.ExtSelectClipRgn(5, stripes))
            else:
                writer.define(1, Path.create(points, (0, *[1] * 30, 0x81)))
                writer.add(fixed.SetClipPath(path=1, combine=0))
            writer.add(DrawImage(NO_OBJECT, UnitType.PIXEL, WHOLE, WHOLE, image=0))
            metafile = writer.metafile(**frame(SIZE), device=DEVICE)
        return metafile

    limits = Limits(max_geometry_points=400)
    assert not play(clipped(2), Graphics(SIZE, SIZE, limits=limits))
    with pytest.raises(ResourceLimitError, match="clip limit"):
        play(clipped(200), Graphics(SIZE, SIZE, limits=limits))


def test_waiting_metafiles_keep_no_more_pixels_than_one_may(monkeypatch):
    """What they drop is decoded again when they need it."""
    metafile, most, png = plain(extent=32), [], io.BytesIO()
    PillowImage.new("RGB", (32, 32), RED).save(png, "PNG")
    for _ in range(6):
        writer = Writer()
        writer.define(0, image_of(metafile))
        writer.define(1, Bitmap.from_file(png.getvalue()))
        small = DrawImage(NO_OBJECT, UnitType.PIXEL, WHOLE, (0.0, 0.0, 4.0, 4.0), image=1)
        writer.add(small, DrawImage(NO_OBJECT, UnitType.PIXEL, WHOLE, WHOLE, image=0), small)
        metafile = writer.metafile(**frame(SIZE), device=DEVICE)

    def nesting_of(player, image, original=Player.nesting_of):
        nesting = original(player, image)
        most.append(nesting.pixels)
        return nesting

    monkeypatch.setattr(Player, "nesting_of", nesting_of)
    pictures = []
    for limits in Limits(), Limits(max_bitmap_pixels=2048):
        graphics = Graphics(SIZE, SIZE)
        assert not Player(metafile, graphics, strict=False, limits=limits).run()
        pictures.append(graphics.image)
    assert most == [1024 * level for level in range(1, 7)] + [1024, *[2048] * 5]
    assert pictures[0] == pictures[1] and pictures[0].getpixel((1, 1)) == RED


def test_waiting_metafiles_keep_no_canvas(monkeypatch):
    """Each has one for its GDI records, as large as the picture, but none has pixels while one within it plays."""
    most, held = 0, WeakSet()

    class Canvas(surface.Surface):
        def __init__(self, *args, **options):
            super().__init__(*args, **options)
            held.add(self)

        def paste(self, *args, **options):
            nonlocal most
            super().paste(*args, **options)
            most = max(most, sum("_image" in vars(canvas) for canvas in held))

        def fill_span(self, *args):
            nonlocal most
            super().fill_span(*args)
            most = max(most, sum("_image" in vars(canvas) for canvas in held))

    monkeypatch.setattr(graphics_module, "Surface", Canvas)
    image, omissions = drawn(nested(12, get_dc=square(0, 0, 9, 9)))
    assert not omissions and len(held) > 0 and most == 2


def test_the_work_of_all_metafiles_is_limited():
    """Ten images of one object at each level would play the innermost file ten million times."""
    metafile = plain(extent=32)
    for _ in range(7):
        metafile = repeated(metafile, 10)
    assert metafile.byte_count < 10_000
    with pytest.raises(ResourceLimitError, match="work|Work"):
        play(metafile, Graphics(SIZE, SIZE, limits=Limits(max_bitmap_pixels=1)))


def repeated(metafile, count):
    writer = Writer()
    writer.define(0, image_of(metafile))
    writer.add(*(DrawImage(NO_OBJECT, UnitType.PIXEL, (0, 0, 32, 32), (0, 0, 32, 32), image=0),) * count)
    return writer.metafile(**frame(SIZE), device=DEVICE)


def test_a_metafile_costs_its_size_each_time_whatever_it_draws():
    def work(records, count):
        graphics = Graphics(SIZE, SIZE)
        graphics.extend_limits = lambda size: None  # The allowance is then the same for any file.
        before = graphics.geometry.bitmap_work
        assert not play(repeated(plain(*[gdi.SetTextAlign(0)] * records, extent=32), count), graphics)
        return before - graphics.geometry.bitmap_work

    once, long, often = work(0, 1), work(1000, 1), work(1000, 5)
    assert long - once > 1000 * 2000 and often > 4.9 * (long - once)


def test_wmf_objects_hold_the_file_without_its_header():
    dc = Recorder()
    dc.rectangle(0, 0, 4, 4)
    image = MetafileImage.from_placeable(dc.to_bytes(placeable=PlaceableHeader(0, 0, 4, 4)))
    assert isinstance(image.metafile(), wmf.Metafile)
