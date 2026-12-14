"""EMF+ images: decoding, filters and placement one rule at a time, and whole files against GDI+'s pictures."""

import runpy
from dataclasses import replace
from math import inf, nan
from pathlib import Path
from struct import pack
from time import monotonic

import pytest
from image_driver import render
from PIL import Image

from pillow_wmf.binary import FormatError, ResourceLimitError
from pillow_wmf.emf import Metafile
from pillow_wmf.emfplus import image_drawing, sampling
from pillow_wmf.emfplus.bitmap_target import BitmapTarget, over, unpremultiplied
from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.constants import PixelFormat, PixelOffsetMode, UnitType, WrapMode
from pillow_wmf.emfplus.image_drawing import BoxClip, draw_image, placement
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.image_geometry import Rect
from pillow_wmf.emfplus.images import Bitmap, Palette
from pillow_wmf.emfplus.objects import ImageAttributes
from pillow_wmf.emfplus.pixels import StoredPixels, UnreadableImage, indexed_rows, premultiplied
from pillow_wmf.emfplus.reduction import ReducedRows
from pillow_wmf.emfplus.sampling import SHARP_CUBIC, TENT, Tiles, wrapped
from pillow_wmf.emfplus.single import Matrix, add
from pillow_wmf.gdi import UnsupportedOperation

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "test/compatibility/emf"
SHEETS = sorted(FIXTURES.glob("emfplus-images-*.emf"))
NATIVE = [(source, png) for source in SHEETS if (png := FIXTURES / "128x128" / f"{source.stem}.png").exists()]


@pytest.fixture(scope="module")
def encoders():
    return runpy.run_path(str(ROOT / "scripts/emfplus_image_fixtures.py"))


@pytest.mark.parametrize("source, png", NATIVE, ids=lambda path: path.stem)
def test_native_pictures(source, png):
    with Image.open(png) as native:
        expected = native.convert("RGBA")
    assert render(Metafile.from_bytes(source.read_bytes()), expected.size).tobytes() == expected.tobytes()


@pytest.mark.parametrize("source", SHEETS, ids=lambda path: path.stem)
def test_sheets_do_not_show_unset_memory(source, monkeypatch):
    """GDI+ samples a bitmap that it has not cleared for a source rectangle wholly outside of a tiled image."""

    def refuse():
        raise AssertionError("This picture would depend on what was in memory")

    monkeypatch.setattr(image_drawing, "BlankPixels", refuse)
    render(Metafile.from_bytes(source.read_bytes()), (128, 128))


def bgra(*colors):
    return b"".join(color.to_bytes(4, "little") for color in colors)


def stored(width, colors):
    return StoredPixels.from_bitmap(Bitmap.create(width, len(colors) // width, PixelFormat.ARGB_32BPP, bgra(*colors)))


class Canvas(BitmapTarget):
    """Remembers the runs it got."""

    def __init__(self, width, height, background=0xFFFFFFFF):
        super().__init__(width, height, background)
        self.runs = []

    def blend(self, x, y, pixels):
        assert x >= 0 and x + len(pixels) // 4 <= self.width and 0 <= y < self.height
        self.runs.append((x, y, len(pixels) // 4))
        super().blend(x, y, pixels)

    def row(self, y):
        return self.image().crop((0, y, self.width, y + 1)).tobytes()


# Pixels

RAW = {
    PixelFormat.INDEXED_1BPP: (b"\x40", (0xFF102030, 0x80FF8040)),
    PixelFormat.INDEXED_4BPP: (b"\x01", (0xFF102030, 0x80804020)),
    PixelFormat.INDEXED_8BPP: (b"\x00\x05", (0xFF102030, 0xFF000000)),  # Beyond the palette.
    PixelFormat.RGB555_16BPP: (pack("<HH", 0x7FFF, 0x0421), (0xFFFFFFFF, 0xFF080808)),
    PixelFormat.RGB565_16BPP: (pack("<HH", 0xF81F, 0x0821), (0xFFFF00FF, 0xFF080408)),
    PixelFormat.ARGB1555_16BPP: (pack("<HH", 0xFC00, 0x7FFF), (0xFFFF0000, 0x00000000)),
    PixelFormat.RGB_24BPP: (bytes((1, 2, 3, 4, 5, 6)), (0xFF030201, 0xFF060504)),
    PixelFormat.RGB_32BPP: (bgra(0x00112233, 0x80445566), (0xFF112233, 0xFF445566)),
    PixelFormat.ARGB_32BPP: (bgra(0x80FF8040, 0x00FFFFFF), (0x80804020, 0x00000000)),
    PixelFormat.PARGB_32BPP: (bgra(0x80FF8040, 0x00FFFFFF), (0x80FF8040, 0x00FFFFFF)),
    # Linear light, with 1.0 at 0x2000. Larger and negative values are cut off.
    PixelFormat.RGB_48BPP: (pack("<3H3H", 0x2000, 0x1000, 0, 0x7000, 0xFFFF, 1), (0xFF00BCFF, 0xFF0000FF)),
    PixelFormat.ARGB_64BPP: (pack("<4H4H", 0x2000, 0x2000, 0, 0x1000, 0, 0, 0, 0x2001), (0x7F007F7F, 0xFF000000)),
    PixelFormat.PARGB_64BPP: (pack("<4H4H", 0x1000, 0x1000, 0, 0x1000, 1, 1, 1, 0), (0x7F007F7F, 0x00000000)),
}


@pytest.mark.parametrize("pixel_format", RAW, ids=lambda value: value.name)
def test_pixel_formats(pixel_format):
    data, expected = RAW[pixel_format]
    palette = Palette((0xFF102030, 0x80FF8040)) if pixel_format & 0x10000 else None
    if pixel_format == PixelFormat.INDEXED_1BPP:
        expected = expected[0], premultiplied(bgra(expected[1]))
        expected = int.from_bytes(bgra(expected[0]), "little"), int.from_bytes(expected[1], "little")
    image = load_image(Bitmap.create(2, 1, pixel_format, data.ljust(8, b"\0"), palette))
    assert image.row(0) == bgra(*expected)


@pytest.mark.parametrize("pixel_format", (PixelFormat.GRAYSCALE_16BPP, PixelFormat.CMYK_32BPP))
def test_formats_that_gdiplus_does_not_convert(pixel_format):
    with pytest.raises(UnreadableImage):
        load_image(Bitmap.create(1, 1, pixel_format, bytes(4)))


def test_sizes_are_checked_before_anything_is_allocated():
    with pytest.raises(ResourceLimitError):
        load_image(Bitmap.create(100, 100, PixelFormat.RGB_24BPP, b""), limit=9999)
    with pytest.raises(FormatError):
        load_image(Bitmap.create(100, 100, PixelFormat.RGB_24BPP, b""))


# Files


def test_files_decode_to_their_samples(encoders):
    sample, width, height = encoders["sample"], encoders["WIDTH"], encoders["HEIGHT"]
    rgba = b"".join(premultiplied(bytes(sample(x, 3, width, height))) for x in range(width))
    rgb = b"".join(bytes(sample(x, 3, width, height)[:3]) + b"\xff" for x in range(width))
    for name, data in encoders["FILES"].items():
        image = load_image(Bitmap.from_file(data))
        assert (image.width, image.height) == (width, height), name
        if name in ("rgba", "interlaced"):
            assert image.row(3) == rgba, name
        elif name in ("rgb", "gamma", "bmp-24", "bmp-32", "bmp-flipped", "tiff-rgb"):
            assert image.row(3) == rgb, name


def test_transparent_colors_and_palettes_of_files(encoders):
    files = {name: load_image(Bitmap.from_file(data)) for name, data in encoders["FILES"].items()}
    assert files["rgb-transparent"].row(0)[:8] == bytes(4) + files["rgb"].row(0)[4:8]
    grey = files["grey-8"].row(1)
    assert files["grey-transparent"].row(1) == grey[:4] + bytes(4) + grey[8:]  # 29 + 7 is the transparent level.
    assert files["gif-transparent"].row(1)[:4] == bytes(4) != files["gif"].row(1)[:4]
    assert files["tiff-inverted"].row(0)[:4] == b"\xff\xff\xff\xff"


def test_files_whose_pixels_are_not_known_are_refused(encoders):
    accepted = {name for name, data in encoders["codecs"]() if _loads(data)}
    assert accepted == {"tiff-grey-4", "tiff-lzw", "tiff-adobe_deflate", "tiff-packbits"}
    with pytest.raises(UnreadableImage):
        load_image(Bitmap.from_file(encoders["png"](6, 8, cut=100)))
    with pytest.raises(UnsupportedOperation):
        load_image(Bitmap.from_file(b"no image"))


def _loads(data):
    try:
        load_image(Bitmap.from_file(data))
    except (UnsupportedOperation, UnreadableImage):
        return False
    return True


def test_file_sizes_are_checked_before_decoding(encoders):
    data = bytearray(encoders["png"](2, 8))
    header = data.index(b"IHDR")
    data[header + 4 : header + 12] = pack(">II", 60000, 60000)
    chunk = encoders["chunk"](b"IHDR", bytes(data[header + 4 : header + 17]))
    data[header - 4 : header + 21] = chunk
    for limit in (1000, 100_000_000):
        with pytest.raises(ResourceLimitError):
            load_image(Bitmap.from_file(bytes(data)), limit=limit)


def test_resolutions(encoders):
    png = encoders["png"](2, 8, before=[encoders["METRES"]])
    assert load_image(Bitmap.from_file(png)).dpi == pytest.approx((127.0, 63.5))
    assert load_image(Bitmap.from_file(encoders["FILES"]["bmp-24"])).dpi == pytest.approx((127.0, 63.5))
    assert load_image(Bitmap.from_file(encoders["FILES"]["rgb"])).dpi == (96.0, 96.0)


# Filters

SMALL = (0xFFFF4000, 0x800000FF, 0xFF00FF00, 0xFF3264C8, 0x001E140A, 0x4DFFFFFF)
UPRIGHT, SHEARED = (0.4, 0.0, 8.25, 5.0), ((1.0, 0.0), (8.0, 2.0), (0.0, 6.0))
# GDI+'s own pixels in the third row, ten RGB colours, where a picture is drawn at 1:1.
ROWS = {
    (Mode.DEFAULT, UPRIGHT): "ffffff797bb5acadd8dedefaddedefd4f7ddcdffcde0ffe0f3fff3ffffff",
    (Mode.BICUBIC, UPRIGHT): "ffffff656fbda9abe1e5e4fdeef9f8dcfde0d4ffd4e2ffe1f5fff5ffffff",
    (Mode.NEAREST_NEIGHBOR, UPRIGHT): "ffffff3264c8ffffffffffffffffffffffffffffffffffffffffffffffff",
    (Mode.HIGH_QUALITY_BILINEAR, UPRIGHT): "ffffff8e86b5a8a3cec8cae7d3e4eacef2daccfad1d7ffd7ebffebffffff",
    (Mode.HIGH_QUALITY_BICUBIC, UPRIGHT): "ffffff6f63a39085c4c0bee8d1e6edc5f2d6c1fcc5cfffcfe7ffe7ffffff",
    (Mode.BILINEAR, SHEARED): "ffffff886790ac91bcb8b5f890cbc45aea6f54ff54a0ffa0ffffffffffff",
    (Mode.HIGH_QUALITY_BICUBIC, SHEARED): "ffffff8150869b69aea09dda7ac8bc4fea6d4efd5095ff95ffffffffffff",
}
PLACEMENT = Matrix(m11=1 - 2.0**-23, m22=1 - 2.0**-23, dx=7.629394076502649e-06, dy=7.629394076502649e-06)


@pytest.mark.parametrize("mode, destination", ROWS)
def test_filters_match_gdiplus(mode, destination):
    target = Canvas(10, 8)
    draw_image(target, stored(3, SMALL), (0, 0, 3, 2), destination, world_to_device=PLACEMENT, interpolation=mode)
    assert target.image().convert("RGB").crop((0, 2, 10, 3)).tobytes().hex() == ROWS[mode, destination]


def test_pixel_offset_moves_the_filters_to_pixel_centres():
    target = Canvas(10, 8)
    half = replace(PLACEMENT, dx=add(PLACEMENT.dx, -0.5), dy=add(PLACEMENT.dy, -0.5))
    draw_image(
        target,
        stored(3, SMALL),
        (0, 0, 3, 2),
        UPRIGHT,
        world_to_device=half,
        interpolation=Mode.HIGH_QUALITY_BICUBIC,
        pixel_offset=PixelOffsetMode.HALF,
    )
    expected = "9d596c9246739c64aba69fdd98ccd27fe79f7bfb819bff9bd2ffd2ffffff"
    assert target.image().convert("RGB").crop((0, 2, 10, 3)).tobytes().hex() == expected


@pytest.mark.parametrize("mode", Mode)
def test_a_whole_translation_copies(mode):
    target = Canvas(6, 4, 0)
    opaque = tuple(color | 0xFF000000 for color in SMALL)
    draw_image(target, stored(3, opaque), (0, 0, 3, 2), (2.001, 0.999, 3, 2), interpolation=mode)
    assert target.row(1)[8:20] == bytes(
        channel for color in opaque[:3] for channel in (color >> 16 & 255, color >> 8 & 255, color & 255, 255)
    )


@pytest.mark.parametrize("wrap", WrapMode)
def test_tiles(wrap):
    border = b"\1\2\3\4"
    tiles = Tiles(stored(3, SMALL), wrap, border)
    columns = [tiles.column(x) for x in range(-4, 8)]
    plain = [2, 0, 1, 2, 0, 1, 2, 0, 1, 2, 0, 1]
    mirrored = [2, 2, 1, 0, 0, 1, 2, 2, 1, 0, 0, 1]
    if wrap == WrapMode.CLAMP:
        assert columns == [None] * 4 + [0, 1, 2] + [None] * 5
        assert tiles.pixel(tiles.row(-1), 0) == border
    else:
        assert columns == (mirrored if wrap in (WrapMode.TILE_FLIP_X, WrapMode.TILE_FLIP_XY) else plain)
        assert tiles.line(2) == (1 if wrap in (WrapMode.TILE_FLIP_Y, WrapMode.TILE_FLIP_XY) else 0)


def test_wrapped_repeats_each_way():
    assert [wrapped(x, 1, True) for x in range(-3, 3)] == [0] * 6


def test_filter_integrals():
    """GDI+'s tables: the weight of a whole step is 65536, and the sharp cubic overshoots by six units."""
    for kernel in (TENT, SHARP_CUBIC):
        assert (kernel.at(-kernel.radius * 65536), kernel.at(kernel.radius * 65536)) == (0, 65536)
    assert (TENT.at(0), TENT.at(512), TENT.at(-512)) == (32768, 33278, 32258)
    assert [SHARP_CUBIC.at(index * 256) for index in (-252, -1, 0, 1, 247)] == [-1, 32512, 33024, 33536, 65542]


def test_clamped_rows_keep_old_pixels_beside_the_run():
    """The border's colour reaches only as far as the run is long, counted from the edge that the clip hides."""
    rows = sampling._BorderRows(3, backwards=False)
    assert rows.lines(-2, 0, 4, 5) == [(4, None), (4, None), (0, 0)]
    assert rows.lines(-1, 1, 2, 5) == [(4, None), (0, 0), (0, 1)]
    assert rows.lines(3, 5, 2, 5) == [(0, 3), (0, 4), (2, 0)]


def test_reduction_weighs_whole_pixels():
    white = ReducedRows(stored(600, (0xFFFFFFFF,) * 600), 3, 1, 0, 1)
    # The sums need all 32 bits, and the factor that divides them is cut off.
    assert white.row(0) == b"\xfe" * 12
    column = stored(1, tuple(0xFF000000 | level for level in (0, 30, 60, 90, 120)))
    whole = ReducedRows(column, 1, 2, 0, 2)
    assert [whole.row(y)[0] for y in (0, 1)] == [24, 96]
    assert ReducedRows(column, 1, 2, 1, 2).row(0)[0] == 96


def test_small_images_are_not_reduced(monkeypatch):
    calls = []
    monkeypatch.setattr(image_drawing, "ReducedRows", lambda *args: calls.append(args) or ReducedRows(*args))
    for width, mode in ((419, Mode.BILINEAR), (420, Mode.NEAREST_NEIGHBOR), (420, Mode.HIGH_QUALITY_BICUBIC)):
        draw_image(
            Canvas(9, 9), stored(width, (0xFF00FF00,) * width), (0, 0, width, 1), (0, 0, 8, 8), interpolation=mode
        )
    assert not calls
    draw_image(Canvas(9, 9), stored(420, (0xFF00FF00,) * 420), (0, 0, 420, 1), (0, 0, 8, 8))
    assert [args[1:3] for args in calls] == [(8, 1)]


# Placement


def test_negative_sizes_mirror():
    assert placement((3, 2, -3, -2), (10, 20, 6, 8)) == (Rect(0, 0, 3, 2), Matrix(-2, 0, 0, -4, 16, 28))
    area, matrix = placement((0, 0, 72, 36), (0, 0, 10, 10), UnitType.POINT, (144.0, 72.0))
    assert area == (0, 0, 144, 36) and matrix.m11 == pytest.approx(10 / 144) and matrix.m22 == pytest.approx(10 / 36)


@pytest.mark.parametrize("unit", (UnitType.WORLD, UnitType.DISPLAY, UnitType.PIXEL))
def test_units_that_are_pixels(unit):
    assert placement((1, 2, 3, 4), (1, 2, 3, 4), unit, (300.0, 300.0)) == (Rect(1, 2, 3, 4), Matrix())


TURNED = {
    (0, 1, -1, 0): (4, 1, 5, 2, 6, 3),
    (-1, 0, 0, -1): (6, 5, 4, 3, 2, 1),
    (0, -1, 1, 0): (3, 6, 2, 5, 1, 4),
    (-1, 0, 0, 1): (3, 2, 1, 6, 5, 4),
    (0, 1, 1, 0): (1, 4, 2, 5, 3, 6),
    (1, 0, 0, -1): (4, 5, 6, 1, 2, 3),
    (0, -1, -1, 0): (6, 3, 5, 2, 4, 1),
}


@pytest.mark.parametrize("linear", TURNED)
def test_exact_turns_turn_the_image(linear):
    turn = image_drawing._turn(Matrix(*linear, 0.3, 5.0))
    image = image_drawing.TurnedPixels(
        stored(3, tuple(0xFF000000 | index for index in range(1, 7))), swap=turn[0], flip_x=turn[1], flip_y=turn[2]
    )
    assert (image.width, image.height) == ((2, 3) if turn[0] else (3, 2))
    assert tuple(value for y in range(image.height) for value in image.row(y)[::4]) == TURNED[linear]
    assert image_drawing._turn(Matrix(*linear[:3], linear[3] + 0.001)) is None


def test_a_clip_splits_rows():
    class Stripes:
        bounds = 0, 0, 12, 2

        def runs(self, y, left, right):
            yield from ((x, x + 2) for x in range(left, right - 1, 4))

    target = Canvas(12, 4)
    draw_image(target, stored(3, SMALL), (0, 0, 3, 2), (0, 0, 12, 4), clip=Stripes())
    assert target.runs == [(x, y, 2) for y in range(2) for x in (0, 4, 8)]


def test_drawing_stays_within_its_clip():
    target = Canvas(20, 20)
    draw_image(target, stored(3, SMALL), (0, 0, 3, 2), (-50, -50, 100, 100), clip=BoxClip((3, 4, 9, 6)))
    assert target.runs == [(3, 4, 6), (3, 5, 6)]


@pytest.mark.parametrize("mode", Mode)
@pytest.mark.parametrize("number", (nan, inf, -inf, 3e38, 1e30, -1e12, 1e-40, 0.0))
def test_extreme_numbers_end_quickly(mode, number):
    started = monotonic()
    image = stored(3, SMALL)
    for index in range(4):
        numbers = [1.0, 2.0, 30.0, 20.0]
        numbers[index] = number
        draw_image(Canvas(16, 16), image, (0, 0, 3, 2), tuple(numbers), interpolation=mode)
        draw_image(Canvas(16, 16), image, tuple(numbers), (0, 0, 9, 9), interpolation=mode)
        points = (numbers[0], numbers[1]), (numbers[2], 3.0), (1.0, numbers[3])
        draw_image(Canvas(16, 16), image, (0, 0, 3, 2), points, interpolation=mode)
        draw_image(Canvas(16, 16), image, (0, 0, 3, 2), (0, 0, 9, 9), world_to_device=Matrix(*numbers, 0.0, number))
    assert monotonic() - started < 10


@pytest.mark.parametrize("mode", (Mode.HIGH_QUALITY_BILINEAR, Mode.HIGH_QUALITY_BICUBIC))
def test_prefiltered_turns_calculate_only_what_shows(mode, monkeypatch):
    """GDI+ scales the whole image into a bitmap first, here of 20000 by 10000 pixels."""
    counted = []
    filtered = sampling.StretchSampler._filtered
    monkeypatch.setattr(
        sampling.StretchSampler, "_filtered", lambda self, *args: counted.append(1) or filtered(self, *args)
    )
    target = Canvas(16, 16)
    draw_image(
        target, stored(3, SMALL), (0, 0, 3, 2), ((-9000, -9000), (5142, 5142), (-16071, -1929)), interpolation=mode
    )
    assert target.runs and len(counted) < 5000


def test_bitmaps_that_gdiplus_cannot_make_are_not_drawn():
    target = Canvas(16, 16)
    far = 100000.0
    points = (-far, -far), (far, far), (-2 * far, 0.0)
    draw_image(target, stored(3, SMALL), (0, 0, 3, 2), points, interpolation=Mode.HIGH_QUALITY_BICUBIC)
    assert not target.runs


# Blending


def test_blending_rounds_each_step():
    assert unpremultiplied(bytes((10, 20, 30, 40))) == bytes((63, 127, 191, 40))
    assert over(bytes((0, 0, 100, 128)), bytes((255, 255, 255, 255))) == bytes((127, 127, 227, 255))
    # A colour above its alpha carries into the next channel.
    assert over(bytes((255, 0, 0, 128)), b"\xff" * 4) == bytes((126, 128, 127, 255))


def test_clamp_colors_count_as_premultiplied():
    target = Canvas(4, 1)
    attributes = ImageAttributes(WrapMode.CLAMP, 0x80402010)
    draw_image(target, stored(1, (0xFF000000,)), (2, 0, 4, 1), (0, 0, 4, 1), attributes=attributes)
    assert target.row(0) == bytes((191, 159, 143, 255)) * 4


def test_palettes_are_not_larger_than_their_bits():
    assert indexed_rows(1, (0xFF000001, 0xFF000002, 0xFF000003))(b"\x40", 2) == bgra(0xFF000001, 0xFF000002)
