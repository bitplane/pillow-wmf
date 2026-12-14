"""What a small file may cost: every kind of work counts, and what does not show is not done."""

import math
import random
import struct
from io import BytesIO

import pytest
from PIL import Image

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emf import Metafile, bitmaps
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import Graphics, Points, Writer, dib_scaling, fixed, gdi_records, image_records, play
from pillow_wmf.emfplus.brushes import PathGradientBrush, SolidBrush
from pillow_wmf.emfplus.constants import InterpolationMode, PixelFormat, UnitType
from pillow_wmf.emfplus.drawing import DrawImage, DrawLines, FillRects
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.player import Player, State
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


def png(size, *, damaged=False):
    with BytesIO() as output:
        Image.new("RGB", (size, size), "red").save(output, "PNG")
        data = bytearray(output.getvalue())
    data[-20] ^= damaged  # The checksum of the pixels.
    return Bitmap.from_file(bytes(data))


def work(metafile, **options):
    """What a file takes of the allowance for work, less that of an empty one."""
    graphics = Graphics(SIZE, SIZE, **options)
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
    apart, _ = work(metafile, max_bitmap_pixels=301 * 301)  # Room for one of them at a time.
    assert apart - together > 5 * 300 * 300


def test_images_that_cannot_be_decoded_are_tried_once(monkeypatch):
    tried = []
    load = image_records.load_image
    monkeypatch.setattr(image_records, "load_image", lambda *args: tried.append(args) or load(*args))
    _, omissions = work(picture((0, png(300, damaged=True)), *[image()] * 5))
    assert len(omissions) == 5 and len({omission.reason for omission in omissions}) == 1 and len(tried) == 1


def test_path_gradients_count():
    points = [(32 + 30 * math.cos(index), 32 + 30 * math.sin(index)) for index in range(40)]
    brush = PathGradientBrush(4, 0xFF00FF00, (30.0, 30.0), tuple(range(0xFF000000, 0xFF000028)), Points.floats(points))
    fill = FillRects(0, ((0, 0, 60, 60),))
    once, _ = work(picture((0, brush), fill))
    assert once > 100 * 2000 and work(picture((0, brush), fill, fill))[0] > 1.5 * once


def test_the_allowance_grows_with_the_picture():
    small, large = (Graphics(size, size).geometry.bitmap_work for size in (10, 1000))
    # Enough for a prefiltered image over all of the picture, several times.
    assert large - small > 999_900 * 500 * 4


def test_lines_to_points_that_are_not_numbers_stay_in_the_picture():
    """The bounds of the figure leave out such a point, so it seems to need no clipping."""
    points = Points.floats([(10.0, 10.0), (40.0, 12.0), (math.nan, 14.0), (12.0, math.nan)])
    graphics = Graphics(SIZE, SIZE)
    pen = Pen(1.0, SolidBrush(0xFF000000), 0)
    assert not play(picture((0, pen), DrawLines(points, pen=0)), graphics)
    assert graphics.image.getpixel((20, 11)) == (0, 0, 0)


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
    graphics = Graphics(SIZE, SIZE)
    play(Metafile.build((*records, *line), **BOX), graphics)
    assert graphics._gdi_geometry.remaining < 1_000_000
    with pytest.raises(ResourceLimitError, match="geometry point"):
        play(Metafile.build((*records, *line), **BOX), Graphics(SIZE, SIZE, max_geometry_points=100))
