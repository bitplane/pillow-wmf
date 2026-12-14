"""Metafiles as images of a file: each kind, its placement, and the limits on nesting."""

from dataclasses import replace

import pytest

from pillow_wmf import PlaceableHeader, Recorder, emf, wmf
from pillow_wmf.binary import Limits, ResourceLimitError
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import Graphics, Points, Writer, fixed, metafile_images, play, play_wmf
from pillow_wmf.emfplus.brushes import TextureBrush
from pillow_wmf.emfplus.constants import BitmapType, MetafileType, PixelFormat, PixelOffsetMode, UnitType
from pillow_wmf.emfplus.drawing import DrawImage, DrawImagePoints, FillEllipse, FillRects
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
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
    play_wmf(data, alone, rect=(8, 4, 24, 20))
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
    play_wmf(data, alone)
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


@pytest.mark.parametrize(
    "points",
    [
        ((20.0, 4.0), (4.0, 4.0), (20.0, 20.0)),
        ((4.0, 4.0), (20.0, 8.0), (2.0, 20.0)),
        ((20.0, 4.0), (20.0, 20.0), (4.0, 4.0)),
    ],
)
def test_turned_and_mirrored_metafiles_are_omissions(points):
    image, omissions = drawn(holding(image_of(plain()), points))
    assert "turned or mirrored" in omissions[0].reason and box(image, BLUE) is None
    upright, omissions = drawn(holding(image_of(plain()), ((4.0, 4.0), (20.0, 4.0), (4.0, 20.0))))
    assert not omissions and box(upright, BLUE)


def test_a_metafile_is_drawn_whole_or_not_at_all():
    writer = Writer()
    unknown = replace(Bitmap.create(1, 1, PixelFormat.ARGB_32BPP, b"????"), bitmap_type=BitmapType.COMPRESSED)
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


def replace_frame(metafile):
    return replace(metafile, header=replace(metafile.header, millimetres=(0, 0)))


def test_a_destination_beside_the_picture_shows_nothing():
    for destination in ((40.0, 0.0, 16.0, 16.0), (0.0, 0.0, 0.0, 16.0), (1e30, 0.0, 16.0, 16.0)):
        image, omissions = drawn(holding(image_of(plain()), destination))
        assert not omissions and set(image.get_flattened_data()) == {WHITE}


def nested(levels):
    metafile = plain(*square(0, 0, 32, 32), extent=32)
    for _ in range(levels):
        metafile = holding(image_of(metafile), (0.0, 0.0, 32.0, 32.0), (0.0, 0.0, 32.0, 32.0))
    return metafile


def test_nesting_is_limited():
    most = metafile_images.MAX_NESTED_METAFILES
    image, omissions = drawn(nested(most))
    assert not omissions and box(image, BLUE) == (0, 0, 32, 32)
    with pytest.raises(ResourceLimitError, match="within each other"):
        drawn(nested(most + 1))


def test_the_work_of_all_metafiles_is_limited():
    """Two images of one object at each level would play the innermost file 2**8 times."""
    metafile = plain(extent=32)
    for _ in range(8):
        writer = Writer()
        writer.define(0, image_of(metafile))
        writer.add(*(DrawImage(NO_OBJECT, UnitType.PIXEL, (0, 0, 32, 32), (0, 0, 32, 32), image=0),) * 2)
        metafile = writer.metafile(**frame(SIZE), device=DEVICE)
    with pytest.raises(ResourceLimitError, match="exceed its limit"):
        drawn(metafile, limits=Limits(max_records=500))
    with pytest.raises(ResourceLimitError, match="exceed its limit"):
        drawn(metafile, limits=Limits(max_bytes=100_000))
    with pytest.raises(ResourceLimitError, match="Painted"):
        play(metafile, Graphics(SIZE, SIZE, max_painted_pixels=32 * 32 * 4))


def test_wmf_objects_hold_the_file_without_its_header():
    dc = Recorder()
    dc.rectangle(0, 0, 4, 4)
    image = MetafileImage.from_placeable(dc.to_bytes(placeable=PlaceableHeader(0, 0, 4, 4)))
    assert isinstance(image.metafile(), wmf.Metafile)
