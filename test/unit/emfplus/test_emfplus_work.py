"""What a small file may cost: every kind of work counts, and what does not show is not done."""

import gc
import math
import random
import struct
from io import BytesIO
from pathlib import Path
from weakref import ref

import pytest
from PIL import Image

from pillow_wmf import FontCollection, FontFace, Limits, play
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emf import Metafile, bitmaps
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import (
    Graphics,
    Points,
    Writer,
    dib_scaling,
    fixed,
    gdi_records,
    image_records,
    sampling,
    tiff_files,
)
from pillow_wmf.emfplus.brushes import PathGradientBrush, SolidBrush
from pillow_wmf.emfplus.constants import InterpolationMode, MetafileType, PixelFormat, UnitType
from pillow_wmf.emfplus.drawing import DrawImage, DrawImagePoints, DrawLines, DrawString, FillRects
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.player import Player, State
from pillow_wmf.limits import FILTERED_PIXEL_WORK
from pillow_wmf.mapping import ReferenceDevice

DEVICE = ReferenceDevice((1280, 1024), (320, 256))
SIZE = 64
BOX = {"bounds": (0, 0, SIZE - 1, SIZE - 1), "frame": (0, 0, 25 * (SIZE - 1), 25 * (SIZE - 1)), "device": DEVICE}
NO_OBJECT = 0xFFFFFFFF


def picture(*records):
    writer = Writer()
    for record in records:
        if isinstance(record, tuple):
            writer.define(*record)
        else:
            writer.add(record)
    return writer.metafile(**BOX)


def image(source=(0, 0, 4, 4), destination=(0, 0, 60, 60), slot=0):
    return DrawImage(NO_OBJECT, UnitType.PIXEL, source, destination, image=slot)


def png(size):
    with BytesIO() as output:
        Image.new("RGB", (size, size), "red").save(output, "PNG")
        return Bitmap.from_file(output.getvalue())


# A BMP file, which the fixture ``refusing`` makes GDI+ mode refuse.
REFUSED = Bitmap.from_file(b"BM" + bytes(66))


class Measured(Graphics):
    """With the same allowances for a file of any size."""

    def extend_limits(self, size):
        pass


def work(metafile, **options):
    """What a file takes of the allowance for work, less that of an empty one."""
    graphics = Measured(SIZE, SIZE, **options)
    before = graphics.geometry.bitmap_work
    omissions = play(metafile, graphics)
    return before - graphics.geometry.bitmap_work, omissions


NOISE = Bitmap.create(16, 16, PixelFormat.ARGB_32BPP, random.Random(1).randbytes(1024))


@pytest.mark.parametrize("mode", InterpolationMode)
def test_every_filter_counts(mode):
    records = (0, NOISE), fixed.SetInterpolationMode(mode=mode)
    once, _ = work(picture(*records, image()))
    assert once >= 40 * 60 * 60 and work(picture(*records, *[image()] * 3))[0] > 2.5 * once


def test_decoding_counts_each_time():
    metafile = picture((0, png(300)), (1, png(301)), *(image(slot=index % 2) for index in range(8)))
    together, _ = work(metafile)
    apart, _ = work(metafile, limits=Limits(max_bitmap_pixels=301 * 301))  # Room for one of them at a time.
    assert apart - together > 5 * 300 * 300


@pytest.mark.parametrize(
    "file",
    (
        ("PNG", {}),
        ("JPEG", {}),
        ("GIF", {}),
        ("BMP", {}),
        ("TIFF", {}),
        ("TIFF", {"compression": "tiff_lzw"}),
        ("TIFF", {"compression": "tiff_adobe_deflate"}),
        ("TIFF", {"compression": "jpeg"}),
    ),
    ids=str,
)
def test_a_pixel_costs_the_same_in_every_format(file):
    side = 200
    picture = Image.frombytes("RGB", (side, side), random.Random(3).randbytes(3 * side**2))
    with BytesIO() as output:
        picture.save(output, file[0], **file[1])
        bitmap = Bitmap.from_file(output.getvalue())
    budget = GeometryBudget(0, bitmap_work=100 * side**2)
    with budget.activate():
        load_image(bitmap, side**2)
    used = 100 * side**2 - budget.bitmap_work
    assert 1 <= used / (FILTERED_PIXEL_WORK * side**2) < 1.1


def many_scans(side, count, between=b""):
    """A progressive JPEG file whose last scan is there so many times."""
    with BytesIO() as output:
        Image.new("L", (side, side), 80).save(output, "JPEG", progressive=True)
        data = output.getvalue()
    last = data.rindex(b"\xff\xda")
    return data[:last] + count * (between + data[last:-2]) + data[-2:]


def jpeg_in_tiff(jpeg, side):
    with BytesIO() as output:
        Image.new("L", (side, side)).save(output, "TIFF", compression="jpeg", strip_size=1 << 31)
        data = output.getvalue()
    found = tiff_files.directory(data)
    changes = {
        tiff_files.STRIP_OFFSETS: [len(data)],
        tiff_files.STRIP_COUNTS: [len(jpeg)],
        tiff_files.JPEG_TABLES: None,
    }
    return tiff_files.rewritten(data + jpeg, found, changes)


@pytest.mark.parametrize("between", [b"", b"\xff\1\xff\xd1"], ids=["", "marker without a length"])
@pytest.mark.parametrize("file", [lambda jpeg, side: jpeg, jpeg_in_tiff])
def test_scans_of_a_jpeg_image_beyond_the_usual_ones_count(file, between):
    side = 64  # In a TIFF, libtiff reads up to 100 scans.
    bitmap = Bitmap.from_file(file(many_scans(side, 88, between), side))
    with pytest.raises(ResourceLimitError, match="Bitmap work"), GeometryBudget(0, bitmap_work=64 * side**2).activate():
        load_image(bitmap, side**2)
    with GeometryBudget(0, bitmap_work=100 * side**2).activate():
        load_image(bitmap, side**2)


@pytest.mark.parametrize("mode", ["L", "RGB", "CMYK"])
def test_the_scans_of_an_ordinary_progressive_image_cost_nothing(mode):
    left = []
    for progressive in (False, True):
        with BytesIO() as output:
            Image.new(mode, (64, 64)).save(output, "JPEG", progressive=progressive)
            bitmap = Bitmap.from_file(output.getvalue())
        budget = GeometryBudget(0)
        with budget.activate():
            load_image(bitmap, 64**2)
        left.append(budget.bitmap_work)
    assert left[0] == left[1]


def test_the_pixels_of_a_tile_beyond_the_picture_are_charged():
    side = 160
    with BytesIO() as output:
        Image.new("RGB", (side, side)).save(output, "TIFF", compression="tiff_adobe_deflate")
        data = output.getvalue()
    found = tiff_files.directory(data)
    changes = {tiff_files.WIDTH: [1], tiff_files.HEIGHT: [1], tiff_files.TILE_WIDTH: [side]}
    changes |= {tiff_files.TILE_LENGTH: [side], tiff_files.ROWS_PER_STRIP: None}
    bitmap = Bitmap.from_file(tiff_files.rewritten(data, found, changes))
    with pytest.raises(ResourceLimitError, match="Bitmap work"), GeometryBudget(0, bitmap_work=side**2).activate():
        load_image(bitmap, side**2)


@pytest.mark.usefixtures("refusing")
def test_images_that_cannot_be_decoded_are_tried_once(monkeypatch):
    tried = []
    load = image_records.load_image
    monkeypatch.setattr(image_records, "load_image", lambda *args: tried.append(args) or load(*args))
    _, omissions = work(picture((0, REFUSED), *[image()] * 5))
    assert len(omissions) == 5 and len({omission.reason for omission in omissions}) == 1 and len(tried) == 1


def test_path_gradients_count():
    points = [(32 + 30 * math.cos(index), 32 + 30 * math.sin(index)) for index in range(40)]
    brush = PathGradientBrush(4, 0xFF00FF00, (30.0, 30.0), tuple(range(0xFF000000, 0xFF000028)), Points.floats(points))
    fill = FillRects(0, ((0, 0, 60, 60),))
    once, _ = work(picture((0, brush), fill))
    assert once > 100 * 2000 and work(picture((0, brush), fill, fill))[0] > 1.5 * once


def test_the_allowance_grows_with_the_picture():
    small, large = (Graphics(size, size).geometry.bitmap_work for size in (10, 1000))
    # Enough for a prefiltered image over all of the picture, more than once.
    assert large - small > 999_900 * 1000


def test_lines_to_points_that_are_not_numbers_stay_in_the_picture():
    """The bounds of the figure leave out such a point, so it seems to need no clipping."""
    points = Points.floats([(10.0, 10.0), (40.0, 12.0), (math.nan, 14.0), (12.0, math.nan)])
    graphics = Graphics(SIZE, SIZE)
    pen = Pen(1.0, SolidBrush(0xFF000000), 0)
    assert not play(picture((0, pen), DrawLines(points, pen=0)), graphics)
    assert graphics.image.getpixel((20, 11)) == (0, 0, 0)


# Text

FONT = Path(__file__).resolve().parents[2] / "fonts/layout.ttf"


@pytest.mark.parametrize("hint", (1, 4, 5))
@pytest.mark.parametrize("solid", (True, False))
def test_every_character_counts(hint, solid):
    """Those of a string, and each glyph in the pixels of a brush."""
    points = [(32 + 30 * math.cos(index), 32 + 30 * math.sin(index)) for index in range(8)]
    brush = PathGradientBrush(4, 0xFF00FF00, (30.0, 30.0), tuple(range(0xFF000000, 0xFF000008)), Points.floats(points))
    family = FontFace.from_path(FONT).family

    def text(characters):
        record = DrawString(
            0xFF000000 if solid else 0, NO_OBJECT, (0.0, 0.0, 60.0, 60.0), characters, font=1, color_brush=solid
        )
        records = fixed.SetTextRenderingHint(hint=hint), (0, brush), (1, Font(10.0, 0, 0, family)), record
        used, omissions = work(picture(*records), fonts=FontCollection([FontFace.from_path(FONT)]))
        assert not omissions
        return used

    short = text("ABAB ABAB")
    assert short > 9 * 2000 and text("ABAB " * 40) > 1.5 * short


# Metafiles


def test_bitmaps_of_metafiles_are_freed():
    """They are freed as soon as a metafile has played, and not when Python looks for cycles."""
    inner = Metafile.build((gdi.Rectangle(2, 2, 24, 18),), **BOX)
    mirrored = DrawImagePoints(
        NO_OBJECT,
        UnitType.PIXEL,
        (0.0, 0.0, 64.0, 64.0),
        Points.floats([(60.0, 0.0), (0.0, 0.0), (60.0, 60.0)]),
        image=0,
    )
    contexts, bitmaps = [], []

    class Watched(Graphics):
        def gdi_context(self, *args):
            contexts.append(super().gdi_context(*args))
            return contexts[-1]

        def release(self, context):
            bitmaps.append(ref(context.image))
            super().release(context)

    graphics = Watched(SIZE, SIZE)
    gc.disable()
    try:
        assert not play(picture((0, MetafileImage(MetafileType.EMF, inner.to_bytes())), mirrored), graphics)
        assert len(contexts) == 2 and len(set(graphics.image.get_flattened_data())) > 1
        assert len(bitmaps) == 3 and not any(bitmap() for bitmap in bitmaps)  # Twice for the outer one.
    finally:
        gc.enable()


# Bitmaps of GDI records


def scaled_bitmap(transform, destination, color=None):
    """A file with one bitmap of 9 by 7 pixels that GDI+ scales, under a transform of GDI."""
    header = struct.pack("<IiiHHIIiiII", 40, 9, 7, 1, 24, 0, 0, 0, 0, 0, 0)
    bits = random.Random(3).randbytes(28 * 7) if color is None else (bytes(color) * 9 + b"\0") * 7
    x, y, width, height = destination
    offsets = 80, 40, 120, len(bits)
    record = bitmaps.StretchDIBits(0, 0, 63, 63, x, y, 0, 0, 9, 7, *offsets, 0, 0xCC0020, width, height, header + bits)
    return Metafile.build((gdi.SetWorldTransform(*transform), record), **BOX)


TRANSFORMS = (
    (9.0, 0.0, 0.0, 11.0, -200.0, -300.0),
    (-9.0, 0.0, 0.0, 11.0, 300.0, -300.0),
    (4.0, 7.0, -7.0, 4.0, 0.0, -400.0),
    (0.0, -9.0, 9.0, 0.0, -300.0, 300.0),
)


@pytest.mark.parametrize("destination", ((0, 0, 60, 60), (60, 60, -60, -60)))
@pytest.mark.parametrize("mode", (InterpolationMode.BILINEAR, InterpolationMode.HIGH_QUALITY_BICUBIC))
@pytest.mark.parametrize("transform", TRANSFORMS)
def test_only_what_shows_of_a_scaled_bitmap_is_calculated(transform, mode, destination, monkeypatch):
    metafile = scaled_bitmap(transform, destination)
    monkeypatch.setattr(sampling, "LONG_ROW", 1 << 30)  # Whole rows would take little work for each pixel.

    def played():
        graphics = Graphics(SIZE, SIZE)
        before = graphics._gdi_geometry.bitmap_work
        assert not Player(metafile, graphics, strict=False, limits=None, outer=State(interpolation=mode)).run()
        return graphics.image.tobytes(), before - graphics._gdi_geometry.bitmap_work

    part, less = played()
    monkeypatch.setattr(gdi_records.GdiRecords, "_shown", lambda *args: None)
    whole, more = played()
    assert part == whole and len(set(part)) > 100 and more > 10 * less


def test_a_bitmap_of_few_colors_is_calculated_whole(monkeypatch):
    """GDI copies those in another way, and has to find the same colors as in the whole bitmap."""
    drawn = []
    draw = dib_scaling.draw_image
    monkeypatch.setattr(
        dib_scaling, "draw_image", lambda *args, **options: drawn.append(options) or draw(*args, **options)
    )
    play(scaled_bitmap(TRANSFORMS[0], (0, 0, 60, 60), color=(1, 2, 3)), Graphics(SIZE, SIZE))
    assert [options.get("shown") is None for options in drawn] == [False, True]
    drawn.clear()
    play(scaled_bitmap((1.0, 0.0, 0.0, 1.0, 0.0, 0.0), (0, 0, 60, 60)), Graphics(SIZE, SIZE))
    assert [options.get("shown") for options in drawn] == [None]


def test_round_caps_of_large_pens_count():
    """A dotted line of a thousand dots, each with two half turns around a pen of 400 pixels."""
    records = gdi.CreatePen(1, 2, 400, 0, 0), gdi.SelectObject(1), gdi.SetWorldTransform(1.0, 0.0, 0.0, 3.0, 0.0, 0.0)
    line = gdi.MoveToEx(-200_000, 10), gdi.LineTo(200_000, 12)
    graphics = Measured(SIZE, SIZE)
    before = graphics._gdi_geometry.remaining
    play(Metafile.build((*records, *line), **BOX), graphics)
    assert graphics._gdi_geometry.remaining < before
    with pytest.raises(ResourceLimitError, match="geometry point"):
        play(Metafile.build((*records, *line), **BOX), Graphics(SIZE, SIZE, limits=Limits(max_geometry_points=100)))


def test_every_allowance_takes_its_time_from_one_clock():
    """Fills well within the allowance of painted pixels, but whose time is more than that of the picture."""
    graphics = Measured(SIZE, SIZE, limits=Limits(max_bitmap_pixels=1000))
    assert graphics.geometry.clock is graphics._gdi_geometry.clock
    fill = FillRects(0xFF0000FF, ((0, 0, 60, 60),), color_brush=True)
    allowance = graphics.geometry.clock.left
    count = allowance // (4 * 3600) + 1  # More painted pixels than the clock has time for.
    assert count * 3600 < graphics.geometry.painting
    with pytest.raises(ResourceLimitError, match="Work limit"):
        play(picture(*[fill] * count), graphics)
    # GDI records spend the same time.
    graphics = Measured(SIZE, SIZE, limits=Limits(max_bitmap_pixels=1000))
    writer = Writer()
    writer.add(*[fill] * (count // 2))
    writer.get_dc(
        gdi.CreateBrushIndirect(1, 2, 0xFF0000, 4), gdi.SelectObject(1), *[gdi.Rectangle(0, 0, 60, 60)] * count
    )
    with pytest.raises(ResourceLimitError, match="Work limit"):
        play(writer.metafile(**BOX), graphics)


@pytest.mark.parametrize("size", [64, 2048])
def test_switching_to_gdi_costs_what_gdi_draws(size):
    """Not the whole picture, which a file may switch to and from hundreds of times."""
    metafiles = []
    for switches in (1, 101):
        writer = Writer()
        for x in range(switches):
            writer.get_dc(gdi.SetPixelV(x % SIZE, 9, 255))
            writer.add(fixed.SetTextContrast(contrast=0))
        metafiles.append(writer.metafile(**BOX))
    costs = []
    for metafile in metafiles:
        graphics = Measured(size, size)
        before = graphics.geometry.bitmap_work
        assert not play(metafile, graphics)
        costs.append(before - graphics.geometry.bitmap_work)
    assert costs[1] - costs[0] < 100 * 10_000
