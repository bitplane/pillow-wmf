"""EMF+ images: decoding, filters and placement, one rule at a time."""

import random
import runpy
from contextlib import suppress
from io import BytesIO
from math import inf, nan
from pathlib import Path
from struct import pack
from time import monotonic
from types import SimpleNamespace
from zlib import compress, compressobj, decompress

import pytest
from PIL import Image

from pillow_wmf import play
from pillow_wmf.binary import FormatError, ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emf import Metafile
from pillow_wmf.emfplus import Graphics, dib_scaling, image_drawing, sampling, tiff_old_jpeg
from pillow_wmf.emfplus.areas import Area
from pillow_wmf.emfplus.bmp_files import bmp_run_pixels
from pillow_wmf.emfplus.compositing import SOURCE_OVER, over, unpremultiplied
from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.constants import PixelFormat, UnitType, WrapMode
from pillow_wmf.emfplus.image_drawing import draw_image
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.image_geometry import Extent, source_to_world
from pillow_wmf.emfplus.images import Bitmap, Palette
from pillow_wmf.emfplus.light import color_level, grey_level
from pillow_wmf.emfplus.objects import ImageAttributes
from pillow_wmf.emfplus.pixels import (
    StoredPixels,
    TurnedPixels,
    UnreadableImage,
    indexed_rows,
    premultiplied,
    premultiply,
)
from pillow_wmf.emfplus.png_files import complete_png
from pillow_wmf.emfplus.reduction import ReducedRows
from pillow_wmf.emfplus.sampling import SHARP_CUBIC, TENT, Tiles, wrapped
from pillow_wmf.emfplus.single import Matrix
from pillow_wmf.gdi import UnsupportedOperation

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "test/compatibility/emf"
SHEETS = sorted(FIXTURES.glob("emfplus-images-*.emf"))


@pytest.fixture(scope="module")
def encoders():
    return runpy.run_path(str(ROOT / "scripts/emfplus_image_fixtures.py"))


@pytest.mark.parametrize("source", SHEETS, ids=lambda path: path.stem)
def test_sheets_do_not_show_unset_memory(source, monkeypatch):
    """GDI+ samples a bitmap that it has not cleared for a source rectangle wholly outside of a tiled image."""

    def refuse():
        raise AssertionError("This picture would depend on what was in memory")

    monkeypatch.setattr(image_drawing, "BlankPixels", refuse)
    play(Metafile.from_bytes(source.read_bytes()), Graphics(128, 128))


def bgra(*colors):
    return b"".join(color.to_bytes(4, "little") for color in colors)


def stored(width, colors):
    return StoredPixels.from_bitmap(Bitmap.create(width, len(colors) // width, PixelFormat.ARGB_32BPP, bgra(*colors)))


class Canvas:
    """Straight ARGB pixels with the default blending, which remembers the runs it got."""

    def __init__(self, width, height, background=0xFFFFFFFF):
        self.width, self.height = width, height
        self.pixels = bytearray(background.to_bytes(4, "little") * (width * height))
        self.runs = []

    def blend(self, x, y, pixels):
        assert x >= 0 and x + len(pixels) // 4 <= self.width and 0 <= y < self.height
        self.runs.append((x, y, len(pixels) // 4))
        at = 4 * (y * self.width + x)
        under = bytes(self.pixels[at : at + len(pixels)])
        self.pixels[at : at + len(pixels)] = b"".join(
            SOURCE_OVER.combined(pixels[index : index + 4], under[index : index + 4])
            for index in range(0, len(pixels), 4)
        )

    @property
    def image(self):
        return Image.frombytes("RGBA", (self.width, self.height), bytes(self.pixels), "raw", "BGRA")

    def row(self, y):
        return self.image.crop((0, y, self.width, y + 1)).tobytes()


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


def test_every_colour_at_every_alpha_is_premultiplied_as_gdiplus_does():
    """Pillow does it for whole images, so this shows if it ever rounds in another way."""
    pairs = b"".join(bytes((color, 255 - color, color ^ 0x55, alpha)) for alpha in range(256) for color in range(256))
    expected = b"".join(premultiplied(pairs[at : at + 4]) for at in range(0, len(pairs), 4))
    assert premultiply(pairs) == expected
    assert b"".join(premultiply(pairs[at : at + 1024]) for at in range(0, len(pairs), 1024)) == expected
    assert [premultiply(pairs[at : at + 4]) for at in range(0, 1024, 4)] == [bytes(4)] * 256
    assert premultiply(b"") == b""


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


def load(data):
    image = load_image(Bitmap.from_file(data))
    return image, [image.row(y) for y in range(image.height)]


def test_files_whose_pixels_are_not_known_are_refused(encoders):
    refused, unreadable = set(), set()
    for name, data in encoders["codecs"]():
        try:
            load(data)
        except UnsupportedOperation:
            refused.add(name)
        except UnreadableImage:
            unreadable.add(name)
    assert refused == set()
    assert unreadable == {"tiff-ycbcr"}


def test_windows_files_decode_to_their_samples(encoders):
    files, plain = encoders["WINDOWS_FILES"], encoders["FILES"]
    for name, same in {
        "png-rgb-16": "rgb",
        "png-rgba-16": "rgba",
        "bmp-bitfields": "rgb",
        "gif-frames": "gif",
        "gif-frames-transparent": "gif-transparent",
        "tiff-rgba": "rgba",
        "tiff-rgba-unspecified": "rgba",
        "tiff-turned": "rgb",
        "tiff-deflate": "rgb",
    }.items():
        image, rows = load(files[name])
        assert (image.width, image.height, rows) == (11, 8, load(plain[same])[1]), name
    # The samples stay as they are, even those above their alpha.
    row = b"".join(bytes(encoders["sample"](x, 3, 11, 8)) for x in range(11))
    assert load(files["tiff-rgba-premultiplied"])[1][3] == row


def test_bitmaps_of_16_bits_repeat_their_high_bits(encoders):
    red, green = [0, 24, 49, 74, 99, 123, 156, 181, 206, 231, 255], {"bmp-555": 33, "bmp-565": 32}
    for name, level in green.items():
        _, rows = load(encoders["WINDOWS_FILES"][name])
        assert list(rows[0][2::4]) == red and rows[1][1] == level


def test_bitmap_pixels_begin_after_the_headers(encoders):
    moved = encoders["moved_bmp"]
    for bits in (1, 4, 8, 16, 24, 32):
        right = load(encoders["bmp"](bits))[1]
        for offset in (0, 14, 53):
            assert load(moved(bits, offset))[1] == right
    assert load(moved(4, 54 + 63))[1] == load(encoders["bmp"](4))[1]  # Into the palette.
    assert load(moved(4, 54, used=99))[1] == load(encoders["bmp"](4))[1]  # More colors than there can be.
    runs = encoders["bmp_runs"]()
    assert load(runs[:10] + bytes(4) + runs[14:])[1] == load(runs)[1]
    # A palette that a file does not need may be missing, unless the pixels begin before the place for it.
    plain = load(encoders["bmp"](24))[1]
    assert load(moved(24, 54, used=5))[1] == plain == load(moved(24, 0, used=5, colors=5))[1]
    assert load(moved(24, 60, used=5, colors=5))[1] != plain
    # Three colors in a long header count as masks, which the header has room for. The palette is whole then.
    rows = load(moved(4, 14 + 108, size=108, used=3))[1]
    assert len({row[at : at + 4] for row in rows for at in range(0, len(row), 4)}) > 4


@pytest.mark.parametrize("bits", (4, 8))
def test_run_length_encoded_bitmaps_have_black_gaps(bits):
    red, blue = 0xFFFF0000, 0xFF0000FF
    black = 0xFF000000

    def rows(data, width=4):
        pixels = bmp_run_pixels(bytes(data), width, 2, bits, (black, red, blue))
        values = [int.from_bytes(pixels[at : at + 4], "little") for at in range(0, len(pixels), 4)]
        return values[:width], values[width:]

    one, literal = (0x11, (0x12, 0)) if bits == 4 else (1, (1, 2))
    assert rows((2, one, 0, 0, 0, 1, 4, one)) == ([red, red, black, black], [black] * 4)
    assert rows((0, 2, 1, 1, 1, one)) == ([black] * 4, [black, red, black, black])  # Without an end.
    assert rows((9, one, 1, one, 0, 0, 1, one)) == ([red] * 4, [red, black, black, black])  # Too long.
    assert rows((3, one, 0, 3, *(literal if bits == 4 else (1, 2, 1, 0))))[0] == [red, red, red, red]
    assert rows((1, 3 if bits == 8 else 0x33, 0, 1))[0][0] == black  # Beyond the palette.
    # A step without its offsets, and literal pixels that the data cuts short, end the pixels.
    for damage in ((1, one, 0, 2, 1), (1, one, 0, 9, 1)):
        assert rows(damage) == ([red, black, black, black], [black] * 4)


@pytest.mark.parametrize("data", ((3, 9, 9), (4, 9, 9), (5, 9, 9, 9, 0)))
def test_four_bit_pixels_beyond_a_row_take_their_bytes(data):
    """Half a byte each, padded to a word, as in the row."""
    pixels = bmp_run_pixels(bytes((4, 0, 0, *data, 0, 0, 1, 0x11)), 4, 2, 4, (0xFF000000, 0xFFFF0000))
    assert [at // 4 for at in range(0, len(pixels), 4) if pixels[at + 2]] == [4]


def test_incomplete_jpeg_files_end_in_grey(encoders):
    files = encoders["LOSSY_FILES"]
    _, whole = load(files["jpeg-420"])
    _, short = load(files["jpeg-420"][:-60])
    assert short[:8] == whole[:8] and short[-1][-4:] == b"\x80\x80\x80\xff"


def test_jpeg_files_without_conversion(encoders):
    files, adobe = encoders["DECODER_FILES"], b"\xff\xee\x00\x0eAdobe\x00\x64\0\0\0\0"
    assert load(files["jpeg-adobe-rgb"])[1] == load(files["jpeg-named-rgb"])[1]
    # A JFIF marker means YCbCr, whatever Adobe's says.
    data = encoders["LOSSY_FILES"]["jpeg-444"]
    for transform in b"\0\1":
        assert load(data[:2] + adobe + bytes((transform,)) + data[2:])[1] == load(data)[1]


def test_a_tiff_file_can_hold_a_whole_jpeg_file(encoders):
    assert load(encoders["DECODER_FILES"]["tiff-ycbcr-jpeg"])[1] == load(encoders["LOSSY_FILES"]["jpeg-420"])[1]


def test_greys_of_16_bits_go_through_linear_light(encoders):
    assert [grey_level(value) for value in (0, 128, 0x4242, 0x8000, 0xB0F5, 0xFEFF, 0xFFFF)] == [
        0,
        1,
        66,
        128,
        176,
        254,
        255,
    ]
    _, rows = load(encoders["DECODER_FILES"]["png-grey-16-transparent"])
    assert rows[1][:12] == bytes((7, 7, 7, 255, 0, 0, 0, 0, 65, 65, 65, 255))  # The higher bytes.


def png_rows(data):
    """What the only IDAT chunk of a file without loss holds."""
    return decompress(data[data.index(b"IDAT") + 4 : -16])


def test_incomplete_png_files_end_in_zeros(encoders):
    png = encoders["png"]
    whole = png(2, 8)
    header, rows, size = whole[16:29], png_rows(whole), 34
    assert len(rows) == 8 * size and complete_png(whole, header) is whole
    # After the rows come four bytes of checksum, and the last four of the chunk.
    for cut, complete in ((9, 7), (8 + size, 7), (9 + size, 6), (8 + 8 * size, 0)):
        assert png_rows(complete_png(png(2, 8, cut=cut), header)) == rows[: complete * size].ljust(8 * size, b"\0")
    # Where the compressed data ends by itself, the start of a row counts.
    assert png_rows(complete_png(png(2, 8, short=40), header)) == rows[:-40] + bytes(40)
    # An interlaced file is read so where its data reaches the last pass, of the odd rows.
    whole = load(png(2, 8, interlaced=True))[1]
    for options in ({"cut": 50}, {"short": 40}):
        rows = load(png(2, 8, interlaced=True, **options))[1]
        assert rows[:5] + rows[6:7] == whole[:5] + whole[6:7] and rows[7] == b"\0\0\0\xff" * 11 != whole[7]
    # Where the file ends earlier, all pixels are zeros; where only its data does, all but the first pass.
    black = b"\0\0\0\xff"
    assert load(png(2, 8, interlaced=True, cut=160))[1] == [black * 11] * 8
    rows = load(png(2, 8, interlaced=True, short=279 - 142))[1]
    assert rows[1:] == [black * 11] * 7 and rows[0] == whole[0][:4] + black * 7 + whole[0][32:36] + black * 2


def test_missing_png_rows_are_black_or_transparent(encoders):
    files = encoders["DECODER_FILES"]
    for name in ("png-cut-rgb", "png-cut-grey", "png-cut-palette"):
        assert load(files[name])[1][7] == b"\0\0\0\xff" * 11
    assert load(files["png-cut-rgba"])[1][7] == bytes(44)


def test_incomplete_png_rows_count_in_pieces():
    """Only rows of 65024 bytes or more have them."""
    header = pack(">IIBBBBB", 40000, 2, 16, 0, 0, 0, 0)
    start = b"\x89PNG\r\n\x1a\n" + pack(">I", 13) + b"IHDR" + header + bytes(4)
    deflated = compressobj(0)
    stream = deflated.compress(bytes((0,)) + b"\x80" * 80000) + deflated.flush()
    data = complete_png(start + pack(">I", len(stream)) + b"IDAT" + stream[:70100], header)
    idat = data.index(b"IDAT")
    rows = decompress(data[idat + 4 : -16])
    assert rows == b"\0" + b"\x80" * (0xFE00 - 1) + bytes(2 * 80001 - 0xFE00)


def test_gif_files_cut_anywhere_raise_only_known_errors(encoders):
    data = encoders["gif"](frames=2)
    for size in range(13, len(data)):
        with suppress(FormatError, UnsupportedOperation):
            load(data[:size])


def test_gif_frames_smaller_than_the_canvas(encoders):
    files, colors = encoders["DECODER_FILES"], encoders["COLORS"]

    def color(index, alpha=255):
        red, green, blue = colors[index]
        return bytes((blue, green, red, alpha)) if alpha else bytes(4)

    _, rows = load(files["gif-small"])
    assert rows[0] == color(0) * 11 and rows[2][:12] == color(0) * 3
    # An animation keeps its colors. In another image, the search finds another for one of them.
    _, frames = load(files["gif-small-frames"])
    assert frames[0] == color(77) * 11 and frames[2][12:20] == color(0) + color(3)
    assert rows[2][12:20] == color(0) + color(3)
    found = [rows[2 + index // 6][12 + index % 6 * 4 :][:4] for index in range(24)]
    assert {index for index in range(24) if found[index] != color(index * 3)} == {3}
    assert (color(9), found[3]) == (bytes((79, 51, 77, 255)), bytes((57, 53, 75, 255)))
    # Black is nearer to transparent black than a bright color that is transparent.
    assert load(files["gif-small-transparent"])[1][0] == color(0) * 11
    assert load(files["gif-small-black"])[1][0] == bytes(44)
    assert load(files["gif-small-frames-transparent"])[1][0] == bytes(44)


def test_gif_canvases(encoders):
    """An animation grows with its first frame, and another image cuts it off."""
    files = encoders["DECODER_FILES"]
    sizes = {name: load(files[name])[0] for name in ("gif-over", "gif-over-frames")}
    assert [(image.width, image.height) for image in sizes.values()] == [(11, 8), (14, 11)]
    data = bytearray(files["gif-over"])
    data[6:10] = pack("<HH", 30000, 30000)
    with pytest.raises(ResourceLimitError):
        load_image(Bitmap.from_file(bytes(data)), limit=1000)


@pytest.fixture(scope="module")
def refused():
    return runpy.run_path(str(ROOT / "scripts/emfplus_refused_image_fixtures.py"))


def test_gif_frames_that_are_no_animation_are_drawn_over_each_other(encoders, refused):
    data = encoders["gif"](frames=2)
    still = data.replace(b"\x21\xf9\x04\0\x0a", b"\x21\xf9\x04\0\0")
    assert still != data
    red, green, blue = encoders["COLORS"][1]
    assert load(still)[1][0][:4] == bytes((blue, green, red, 255)) != load(data)[1][0][:4]
    gif, frame, pattern = refused["gif"], refused["frame"], refused["pattern"]
    whole, part = refused["WHOLE"], refused["PART"]
    red, green, blue = encoders["COLORS"][77]
    background = bytes((blue, green, red, 255))
    for disposal in (2, 3):  # Restoring the background, or what lay under the first frame.
        rows = load(
            gif([frame(whole, pattern(whole), control=(disposal, 0, None)), frame(part, pattern(part))], background=77)
        )[1]
        assert rows[0] == background * 11 and rows[2][:12] == background * 3
    rows = load(gif([frame(whole, pattern(whole), control=(1, 0, None)), frame(part, pattern(part))], background=77))[1]
    assert rows[0] == load(gif([frame(whole, pattern(whole))]))[1][0]


def test_gif_indexes_beyond_the_table_are_black(refused):
    gif, frame, pattern, part = refused["gif"], refused["frame"], refused["pattern"], refused["PART"]
    rows = load(gif([frame(part, pattern(part))], colors=4, background=9))[1]
    assert rows[0] == b"\0\0\0\xff" * 11 and rows[2][20:24] == b"\0\0\0\xff" != rows[2][16:20]
    assert load(gif([frame(refused["WHOLE"], pattern(refused["WHOLE"]))], colors=0))[1][3] == b"\0\0\0\xff" * 11


def test_damaged_gif_files(refused):
    gif, frame, pattern, lzw, whole = (
        refused["gif"],
        refused["frame"],
        refused["pattern"],
        refused["lzw"],
        refused["WHOLE"],
    )
    data = frame(whole, pattern(whole))
    for undrawn in (
        gif([b"\x99" + data]),
        gif([frame(whole, pattern(whole), size=12)]),
        gif([frame((0, 0, 0, 8), [])]),
    ):
        with pytest.raises(UnreadableImage):
            load(undrawn)
    # A file that ends inside the only sub-block of data has none of its codes: index 0, here black.
    assert load(gif([data[:-30]], end=b""))[1] == [b"\0\0\0\xff" * 11] * 8
    # Where the codes stop without their end, the rest has the index 0, here not black.
    codes = lzw(pattern(whole))
    rows = load(gif([frame(whole, (), data=codes[: len(codes) // 2], own=4)]))[1]
    red, green, blue = refused["COLORS"][255]
    assert rows[7] == bytes((blue, green, red, 255)) * 11


def test_16_bit_colors_are_transparent_only_with_all_their_bits(refused):
    rows = load(refused["png_16_transparent"]())[1]
    alpha = [row[3 + 4 * x] for row in rows for x in range(11)]
    keys = [refused["key_variant"](x, y) == refused["KEY"] for y in range(8) for x in range(11)]
    assert alpha == [0 if key else 255 for key in keys] and 0 in alpha
    for other in ({"key": (0x1234, 0x5678, 0x9A00)}, {"size": 2}, {"size": 8}):
        assert {row[3 + 4 * x] for row in load(refused["png_16_transparent"](**other))[1] for x in range(11)} == {255}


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
    assert load_image(Bitmap.from_file(encoders["LOSSY_FILES"]["tiff-jpeg"])).dpi == (96.0, 96.0)
    jpeg = encoders["LOSSY_FILES"]["jpeg-444"]
    assert load_image(Bitmap.from_file(jpeg)).dpi == (96.0, 96.0)
    density = jpeg.index(b"JFIF") + 7
    inches = jpeg[:density] + pack(">BHH", 1, 72, 144) + jpeg[density + 5 :]
    assert load_image(Bitmap.from_file(inches)).dpi == (72.0, 144.0)

    exif = encoders["exif"]
    assert load_image(Bitmap.from_file(exif(jpeg, dpi=(48, 192)))).dpi == (96.0, 96.0)  # JFIF comes first.
    assert load_image(Bitmap.from_file(exif(jpeg, dpi=(48, 192), jfif=False))).dpi == (48.0, 192.0)
    assert load_image(Bitmap.from_file(exif(jpeg, jfif=False))).dpi == (96.0, 96.0)


def test_icons(encoders):
    icon, dib, png = encoders["icon"], encoders["icon_dib"], encoders["png"]
    masked = load_image(Bitmap.from_file(icon([(5, 3, dib(5, 3, 24, mask=lambda x, y: x == y))])))
    assert (masked.width, masked.height) == (5, 3)
    assert [masked.row(y)[4 * y + 3] for y in range(3)] == [0, 0, 0]
    assert masked.row(0)[7] == 255
    # The last picture, whatever the sizes, and in the size of its entry in the directory.
    last = load_image(Bitmap.from_file(icon([(6, 4, dib(6, 4, 32, mask=lambda x, y: 0)), (3, 2, dib(3, 2, 8))])))
    assert (last.width, last.height) == (3, 2)
    taller = load_image(Bitmap.from_file(icon([(3, 4, dib(3, 2, 8))])))
    assert (taller.width, taller.height) == (3, 4)
    # PNG files of 8-bit samples with alpha.
    assert load(icon([(3, 2, dib(3, 2, 8)), (11, 8, png(6, 8))]))[1] == load(png(6, 8))[1]
    assert load(icon([(11, 8, png(4, 8))]))[1] == load(png(4, 8))[1]


def test_icons_of_32_bits_without_alpha_use_their_mask(encoders):
    icon, dib = encoders["icon"], encoders["icon_dib"]
    data = bytearray(dib(4, 2, 32, mask=lambda x, y: x == 1))
    data[43 : 40 + 32 : 4] = bytes(8)
    _, rows = load(icon([(4, 2, bytes(data))]))
    assert [row[3::4] for row in rows] == [b"\xff\0\xff\xff"] * 2


def test_the_mask_of_an_icon_is_the_end_of_its_picture(encoders):
    icon, dib = encoders["icon"], encoders["icon_dib"]
    picture = dib(5, 3, 24, mask=lambda x, y: 0)
    # Four more bytes are the mask of the top row.
    _, rows = load(icon([(5, 3, picture + b"\xff" * 4)]))
    assert [row[3::4] for row in rows] == [bytes(5), b"\xff" * 5, b"\xff" * 5]
    # Without its mask, the last bytes of the pixels are the mask: 7F, a blue level of the top row, in the middle one.
    _, rows = load(icon([(5, 3, picture[:-12])]))
    assert [row[3::4] for row in rows] == [b"\xff" * 5, b"\xff" + bytes(4), b"\xff" * 5]


def test_icons_that_windows_does_not_draw(encoders):
    icon, dib, png = encoders["icon"], encoders["icon_dib"], encoders["png"]
    picture = dib(4, 4, 24)
    beyond = bytearray(icon([(4, 4, picture)]))
    beyond[14:18] = pack("<I", len(picture) + 8)
    for data in (
        icon([]),
        icon([(11, 8, png(2, 8))]),
        icon([(11, 8, png(6, 16))]),
        icon([(4, 4, pack("<I", 108) + picture[4:])]),
        icon([(4, 4, picture[:14] + pack("<H", 2) + picture[16:])]),
        icon([(4, 4, picture[:-40])]),
        icon([(4, 4, picture[:16] + pack("<I", 4) + picture[20:])]),
        icon(
            [(4, 4, pack("<IiiHHIIiiII", 40, 4, 8, 1, 16, 3, 0, 0, 0, 0, 0) + pack("<3I", 0, 0x3E0, 0x1F) + bytes(48))]
        ),
        bytes(beyond),
    ):
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(data))


def test_icons_of_bit_fields(encoders):
    icon, dib = encoders["icon"], encoders["icon_dib"]
    plain = dib(4, 2, 8, mask=lambda x, y: 0)
    # At 8 bits the masks are ignored, and no bytes are kept for them before the palette.
    fields = plain[:16] + pack("<I", 3) + plain[20:]
    assert load(icon([(4, 2, fields)]))[1] == load(icon([(4, 2, plain)]))[1]
    # At 32 bits, alpha counts only with the usual masks.
    header = pack("<IiiHHIIiiII", 40, 1, 2, 1, 32, 3, 0, 0, 0, 0, 0)
    for masks, alpha in (((0xFF0000, 0xFF00, 0xFF), 0x80), ((0xFF, 0xFF00, 0xFF0000), 0xFF)):
        _, rows = load(icon([(1, 1, header + pack("<3I", *masks) + bytes((1, 2, 3, 0x80)) + bytes(4))]))
        assert rows[0][3] == alpha


def test_icons_are_as_large_as_their_directory_or_their_picture(encoders):
    icon, dib = encoders["icon"], encoders["icon_dib"]
    picture = dib(4, 2, 8)
    narrow = picture[:4] + pack("<i", 2) + picture[8:]
    assert load(icon([(4, 2, narrow)]))[0].width == 4
    assert load(icon([(2, 2, picture)]))[0].width == 4
    assert load(icon([(4, 1, picture)]))[0].height == 2


# Filters

SMALL = (0xFFFF4000, 0x800000FF, 0xFF00FF00, 0xFF3264C8, 0x001E140A, 0x4DFFFFFF)


def test_every_mode_has_a_row():
    """One without would get the filter of an unknown number, silently."""
    assert set(image_drawing.MODES) == set(Mode)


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


def test_flat_channels_are_averaged_like_others():
    """The sums of white need all 32 bits, so a channel of one value is not simply kept."""
    for width, reduced in ((600, 3), (600, 599), (600, 7), (2, 1), (1, 1), (3, 5)):
        for level in (0, 1, 128, 255):
            column = ReducedRows(stored(1, (0x01010101 * level,) * width), 1, reduced, 0, reduced)
            flat = ReducedRows(stored(width, (0x01010101 * level,) * width), reduced, 1, 0, 1)
            assert flat.row(0) == b"".join(map(column.row, range(reduced)))


def test_reduction_weighs_whole_pixels():
    white = ReducedRows(stored(600, (0xFFFFFFFF,) * 600), 3, 1, 0, 1)
    # The sums need all 32 bits, and the factor that divides them is cut off.
    assert white.row(0) == b"\xfe" * 12
    column = stored(1, tuple(0xFF000000 | level for level in (0, 30, 60, 90, 120)))
    whole = ReducedRows(column, 1, 2, 0, 2)
    assert [whole.row(y)[0] for y in (0, 1)] == [24, 96]
    lower = ReducedRows(column, 1, 2, 1, 2)
    assert lower.row(0)[0] == 96


@pytest.mark.parametrize(("width", "height"), [(1, 1), (7, 5), (40, 9), (61, 30), (13, 31), (61, 31)])
def test_reduced_rows_are_averages_by_share(width, height):
    """Each way in turn: the part of each source pixel under the reduced one, in 1/65536, then 16 bits of rounding."""
    size, rows = (61, 31), random.Random(7).randbytes(4 * 61 * 31)
    source = SimpleNamespace(
        width=size[0], height=size[1], dpi=(96, 96), row=lambda y: rows[4 * size[0] * y : 4 * size[0] * (y + 1)]
    )

    def averaged(values, reduced):
        step, scale = len(values) * 65536 // reduced, reduced * 65536 // len(values)
        for begin in range(0, reduced * step, step):
            shares = (
                max(0, min(begin + step, at + 65536) - max(begin, at)) for at in range(0, len(values) * 65536, 65536)
            )
            total = sum(share * value for share, value in zip(shares, values, strict=True))
            yield (total * scale >> 16) + 0x8000 >> 16 & 255

    narrow = [[list(averaged(source.row(y)[channel::4], width)) for channel in range(4)] for y in range(size[1])]
    if width == size[0]:
        narrow = [[list(source.row(y)[channel::4]) for channel in range(4)] for y in range(size[1])]
    columns = [[[line[channel][x] for line in narrow] for channel in range(4)] for x in range(width)]
    expected = [
        [column if height == size[1] else list(averaged(column, height)) for column in channels] for channels in columns
    ]
    reduced = ReducedRows(source, width, height, 0, height)
    for y in range(height):
        assert reduced.row(y) == bytes(expected[x][channel][y] for x in range(width) for channel in range(4))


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
    assert source_to_world((3, 2, -3, -2), (10, 20, 6, 8)) == (Extent(0, 0, 3, 2), Matrix(-2, 0, 0, -4, 16, 28))
    area, matrix = source_to_world((0, 0, 72, 36), (0, 0, 10, 10), UnitType.POINT, (144.0, 72.0))
    assert area == (0, 0, 144, 36) and matrix.m11 == pytest.approx(10 / 144) and matrix.m22 == pytest.approx(10 / 36)


def test_an_empty_source_is_not_scaled():
    assert source_to_world((1, 1, 0, 4), (10, 20, 6, 8)) == (Extent(1, 1, 0, 4), Matrix())


@pytest.mark.parametrize("unit", (UnitType.WORLD, UnitType.DISPLAY, UnitType.PIXEL))
def test_units_that_are_pixels(unit):
    assert source_to_world((1, 2, 3, 4), (1, 2, 3, 4), unit, (300.0, 300.0)) == (Extent(1, 2, 3, 4), Matrix())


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


@pytest.mark.parametrize("swap", (False, True))
@pytest.mark.parametrize("flips", ((False, False), (True, False), (False, True), (True, True)))
@pytest.mark.parametrize(("width", "height"), ((1, 1), (1, 5), (5, 1), (7, 4)))
def test_turned_pixels_stay_whole(width, height, flips, swap):
    colors = random.Random(2).sample(range(1 << 32), width * height)

    class Calculated:
        """A row that can only be sliced, as those of an image that is scaled first."""

        def __init__(self, y):
            self._row = bgra(*colors[width * y : width * (y + 1)])

        def __getitem__(self, pixels):
            assert pixels.step is None and 0 <= pixels.start < pixels.stop <= 4 * width
            return self._row[pixels]

    def color(x, y):
        x, y = image.width - 1 - x if flips[0] else x, image.height - 1 - y if flips[1] else y
        return colors[width * x + y] if swap else colors[width * y + x]

    for row in (lambda y: Calculated(y)[0 : 4 * width]), Calculated:
        source = SimpleNamespace(width=width, height=height, dpi=(96, 72), row=row)
        image = TurnedPixels(source, swap=swap, flip_x=flips[0], flip_y=flips[1])
        for y in range(image.height):
            assert image.row(y) == bgra(*(color(x, y) for x in range(image.width)))


def test_a_clip_splits_rows():
    class Stripes:
        box = 0, 0, 12, 2

        def runs(self, y, left, right):
            yield from ((x, x + 2) for x in range(left, right - 1, 4))

    target = Canvas(12, 4)
    draw_image(target, stored(3, SMALL), (0, 0, 3, 2), (0, 0, 12, 4), clip=Stripes())
    assert target.runs == [(x, y, 2) for y in range(2) for x in (0, 4, 8)]


def test_drawing_stays_within_its_clip():
    target = Canvas(20, 20)
    draw_image(target, stored(3, SMALL), (0, 0, 3, 2), (-50, -50, 100, 100), clip=Area((3, 4, 9, 6)))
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


@pytest.fixture(scope="module")
def bmps():
    return runpy.run_path(str(ROOT / "scripts/emfplus_refused_bmp_fixtures.py"))


def test_bmp_headers_of_other_sizes(bmps):
    bmp = bmps["bmp"]
    for bits in (1, 4, 8, 24):
        assert load(bmp(bits, size=12))[1] == load(bmp(bits))[1]
    rle = bmp(8, compression=1, pixels=bmps["rle8_rows"]())
    assert load(bmp(8, size=108, compression=1, pixels=bmps["rle8_rows"]()))[1] == load(rle)[1]
    for undrawn in (
        bmp(8, size=64),
        bmp(2),
        bmp(64),
        bmp(0, compression=5, pixels=b"\x89PNG", colors=0),
        bmp(32, compression=6, masks=(0xFF0000, 0xFF00, 0xFF, 0xFF000000)),
        bmp(8, compression=2, pixels=bmps["rle8_rows"]()),
        bmp(16, compression=3, masks=(0, 0, 0)),
        bmp(24, cut=40),
    ):
        with pytest.raises(UnreadableImage):
            load(undrawn)


def test_bmp_bit_fields(bmps):
    bmp, sample = bmps["bmp"], bmps["sample"]

    def pixel(data, x, y):
        return load(data)[1][y][4 * x : 4 * x + 4]

    # Six bits repeat their highest two, ten bits keep their highest eight.
    red = sample(9, 0, 11, 8)[2]
    six, ten = red * 63 // 255, red * 1023 // 255
    assert pixel(bmp(16, compression=3, masks=(0xFC00, 0x3E0, 0x1F)), 9, 0)[2] == six << 2 | six >> 4 != red
    assert pixel(bmp(32, compression=3, masks=(0x3FF00000, 0xFFC00, 0x3FF)), 9, 0)[2] == ten >> 2
    # Alpha counts in the headers of 108 and 124 bytes only, as straight alpha.
    masks = (0xFF0000, 0xFF00, 0xFF, 0xFF000000)
    assert pixel(bmp(32, compression=3, size=124, header_masks=masks), 4, 0)[3] == 0
    assert pixel(bmp(32, compression=3, size=56, header_masks=masks), 4, 0)[3] == 255
    # Masks of 24 bits are ignored, and with indexes the palette takes their place.
    assert load(bmp(24, compression=3, masks=masks[:3]))[1] == load(bmp(24))[1]
    first = pixel(bmp(8, compression=3, masks=(0xE0, 0x1C, 0x03)), 0, 0)
    assert first == bytes((0xE0, 0, 0, 255))


def test_bmp_bit_fields_of_any_shape():
    """Narrow, wide, with gaps, overlapping, beyond the pixel, or none for alpha: each as its own bits say."""

    def level(value, mask):
        if not mask:
            return 255
        lowest = (mask & -mask).bit_length() - 1
        field = format((value & mask) >> lowest, f"0{mask.bit_length() - lowest}b")
        return int((field * 8)[:8], 2)

    chance = random.Random(480)
    for _ in range(400):
        bits, width, height = chance.choice((16, 32)), chance.randrange(1, 9), chance.randrange(1, 4)
        masks = []
        for _ in range(4):
            run = (1 << chance.randrange(1, 13)) - 1 << chance.randrange(bits)
            masks.append((run & chance.choice((0xFFFFFFFF, chance.getrandbits(32)))) or 1 << chance.randrange(bits))
        masks[3] *= chance.randrange(2)
        size = bits // 8
        stride = -(-width * size // 4) * 4
        pixels = chance.randbytes(stride * height)
        header = pack("<IiiHHIIiiII", 108, width, -height, 1, bits, 3, 0, 0, 0, 0, 0) + pack("<4I", *masks)
        file = b"BM" + pack("<IHHI", 0, 0, 0, 122) + header.ljust(108, b"\0") + pixels
        image = load_image(Bitmap.from_file(file))
        assert image.without_alpha == (not masks[3])
        red, green, blue, alpha = masks
        for y in range(height):
            starts = range(y * stride, y * stride + width * size, size)
            values = [int.from_bytes(pixels[start : start + size], "little") for start in starts]
            expected = bytes(level(value, mask) for value in values for mask in (blue, green, red, alpha))
            assert image.straight_row(y) == expected and image.row(y) == premultiply(expected)


@pytest.mark.parametrize("masks", ((0xFF0000, 0xFF00, 0xFF, 0xFF000000), (0xFF, 0xFF00, 0xFF0000, 0xFF000000)))
def test_large_bmps_of_bit_fields_are_read_in_bulk(masks):
    size = 2048
    header = pack("<IiiHHIIiiII", 108, size, size, 1, 32, 3, 0, 0, 0, 0, 0) + pack("<4I", *masks)
    file = b"BM" + pack("<IHHI", 0, 0, 0, 122) + header.ljust(108, b"\0") + bytes((10, 20, 30, 255)) * size**2
    budget = GeometryBudget(0)
    allowance = budget.bitmap_work
    with budget.activate():
        image = load_image(Bitmap.from_file(file))
    assert allowance - budget.bitmap_work <= 4 * size**2
    assert image.row(0) == bytes((10, 20, 30, 255) if masks[0] > 255 else (30, 20, 10, 255)) * size


def test_bmp_runs_that_the_file_cuts_short(bmps):
    rle, rows = bmps["rle"], bmps["rle8_rows"]
    whole = load(rle(rows()))[1]
    assert load(rle(rows()[:-2] + b"\1\5\0\2"))[1] == whole  # A step without its offsets.
    cut = load(rle(rows(7)[:-2] + b"\0\0\0\x0a\1\2"))[1]  # Literal pixels cut short are left out.
    assert cut[1:] == whole[1:] and cut[0] == b"\0\0\0\xff" * 11


def test_bmp_runs_end_with_the_size_in_the_header(bmps):
    data, line = bmps["rle"](bmps["rle8_rows"]()), 14

    def sized(size):
        return load(data[:34] + size.to_bytes(4, "little") + data[38:])[1]

    whole, empty = sized(0), b"\0\0\0\xff" * 11
    assert whole == sized(len(data)) == sized(0xFFFFFFFF) == load(data)[1]
    assert sized(1) == [empty] * len(whole)
    assert sized(2 * line) == [empty] * (len(whole) - 2) + whole[-2:]
    # Within the literal pixels of the third line.
    assert sized(3 * line - 4) == [empty] * (len(whole) - 3) + [whole[-3][:16] + empty[16:]] + whole[-2:]


def test_runs_of_gdi_records_that_gdi_plus_scales():
    runs = dib_scaling._unpacked_runs
    # A step and an early end leave index 0; a long row is cut off.
    assert runs(b"\2\5\0\2\1\0\3\7\0\1", 4, 2) == b"\5\5\0\7" + bytes(4)
    assert runs(b"\6\5\0\0\0\1", 4, -2) == b"\5\5\5\5" + bytes(4)
    assert runs(b"", 4, 2) is None and runs(b"\4\1\0\0\4\1\0\0\4\1", 4, 2) is None
    # Runs may end within a step or without padding, but not within a run or literal pixels.
    assert runs(b"\2\5\0\2\1", 4, 1) == b"\5\5\0\0" and runs(b"\0\3\1\2\3", 4, 1) == b"\1\2\3\0"
    assert runs(b"\2\5\1", 4, 1) is None and runs(b"\2\5\0\4\1\2\3", 4, 1) is None


def test_progressive_jpeg_files_that_end_early(encoders):
    data = encoders["LOSSY_FILES"]["jpeg-progressive"]
    scans = [at for at in range(len(data) - 1) if data[at : at + 2] == b"\xff\xda"]
    cut = data[: scans[3]]
    with Image.open(BytesIO(cut + b"\xff\xd9")) as closed:
        expected = closed.convert("RGBA").tobytes("raw", "BGRA")
    assert b"".join(load(cut)[1]) == expected
    with pytest.raises(UnreadableImage):
        load(data[: (scans[2] + scans[3]) // 2])


@pytest.fixture(scope="module")
def tiffs():
    return runpy.run_path(str(ROOT / "scripts/emfplus_refused_tiff_fixtures.py"))


def test_tiff_samples(tiffs):
    tiff, page, levels = tiffs["tiff"], tiffs["page"], tiffs["levels"]
    rgb, grey, palette = tiffs["RGB"], tiffs["GREY"], tiffs["PALETTE"]

    def pixel(data, x, y):
        return load(data)[1][y][4 * x : 4 * x + 4]

    # The fourth sample is alpha whatever follows it, and premultiplied colours stay as they are.
    red, _, _, alpha = levels(2, 0, 5, 8)[:4]
    assert alpha == 128 and pixel(tiff([page(5, 8, rgb, extra=(0, 2))]), 2, 0) == bytes(
        (0, 0, (red * 128 + 127) // 255, 128)
    )
    assert pixel(tiff([page(5, 8, rgb, extra=(1, 0))]), 2, 0) == bytes((0, 0, red, 128))
    # Grey takes its second sample for alpha only where it says so; alpha beside indexes is ignored.
    assert pixel(tiff([page(2, 8, grey, extra=(0,))]), 1, 1)[3] == 255
    assert pixel(tiff([page(2, 8, grey, extra=(2,))]), 1, 1)[3] == 0
    assert pixel(tiff([page(2, 8, palette, extra=(2,))]), 1, 1)[3] == 255
    # 16 bits go through linear light in steps of 1/8192, and 4 bits repeat their bits.
    sixteen = load(tiff([page(3, 16, rgb, order=">")], ">"))[1]
    assert sixteen == load(tiff([page(3, 16, rgb)]))[1]
    values = levels(3, 0, 3, 16)
    assert sixteen[0][12:16] == bytes((*(color_level(value) for value in values[::-1]), 255))
    assert pixel(tiff([page(3, 4, rgb)]), 1, 0)[2] == levels(1, 0, 3, 4)[0] * 17


def test_tiff_samples_in_planes_or_through_the_predictor(tiffs):
    tiff, page, rows, predicted = tiffs["tiff"], tiffs["page"], tiffs["rows"], tiffs["predicted"]
    rgb, grey = tiffs["RGB"], tiffs["GREY"]
    for channels, bits, kind, extra in ((3, 16, rgb, ()), (5, 8, rgb, (2, 0)), (3, 4, rgb, ()), (2, 8, grey, (0,))):
        whole = load(tiff([page(channels, bits, kind, extra=extra)]))[1]
        planes = rows(channels, bits, planes=True)
        assert load(tiff([page(channels, bits, kind, extra=extra, strips=planes, entries={284: (3, [2])})]))[1] == whole
        strip = [predicted(channels, bits)]
        through = tiff([page(channels, bits, kind, extra=extra, compression=8, strips=strip, entries={317: (3, [2])})])
        if bits == 4:  # Windows does not undo the predictor of 4 bits.
            with pytest.raises(UnreadableImage):
                load(through)
        else:
            assert load(through)[1] == whole


def test_tiff_images_in_jpeg_of_the_old_kind(tiffs):
    """Where JPEGInterchangeFormat points, with or without a length, or made of the tables in tags."""
    whole = load(tiffs["LOSSY_FILES"]["jpeg-444"])[1]
    with_start, whole_strip, with_length = (data for data, _ in list(tiffs["layout_files"]())[:3])
    image, rows = load(with_start)
    assert rows == whole and not image.without_alpha and image.approximation is None
    for undrawn in (whole_strip, with_length):
        with pytest.raises(UnreadableImage):
            load(undrawn)
    # Windows draws the tables that this file begins with as pixels; here it has its picture, said to differ.
    image, rows = load(tiffs["old_jpeg_tables"](tiffs["LOSSY_FILES"]["jpeg-444"], (24, 20)))
    assert rows == whole and not image.without_alpha
    assert image.approximation == tiff_old_jpeg.REBUILT_JPEG


@pytest.mark.parametrize("compression, predictor", [(1, 1), (8, 1), (8, 3), (32773, 1)])
def test_floating_point_numbers_are_the_same_in_either_byte_order(tiffs, compression, predictor):
    def picture(order):
        lines = [pack(f"{order}8f", *(at / 63 for at in range(first, first + 8))) for first in range(0, 64, 8)]
        if predictor == 3:  # The bytes of the numbers in planes, the highest first in any file.
            planes = [
                bytes(line[4 * at + (byte if order == ">" else 3 - byte)] for byte in range(4) for at in range(8))
                for line in lines
            ]
            lines = [
                bytes((byte - before) % 256 for byte, before in zip(line, b"\0" + line, strict=False))
                for line in planes
            ]
        strip = b"".join(lines)
        packed = {1: strip, 8: compress(strip), 32773: b"".join(b"\x1f" + line for line in lines)}[compression]
        size = {256: (3, [8]), 257: (3, [8]), 278: (3, [8])}
        entries = size | {317: (3, [predictor]), 339: (3, [3])}
        page = tiffs["page"](1, 32, tiffs["GREY"], compression=compression, strips=[packed], entries=entries)
        return load(tiffs["tiff"]([page], order))[1]

    assert picture(">") == picture("<") and len({bytes(row) for row in picture("<")}) == 8


def test_other_tiff_samples(tiffs):
    tiff, page, rgb, grey = tiffs["tiff"], tiffs["page"], tiffs["RGB"], tiffs["GREY"]
    # A fourth sample of RGB is alpha without being declared, and signed 16-bit greys are read as unsigned.
    assert load(tiff([page(4, 8, rgb)]))[1] == load(tiff([page(4, 8, rgb, extra=(2,))]))[1]
    assert load(tiff([page(1, 16, grey, entries={339: (3, [2])})]))[1] == load(tiff([page(1, 16, grey)]))[1]
    # Not floating point numbers of several samples, nor JPEG of single bits.
    for channels, extra in ((3, ()), (4, (2,))):
        floats = tiff(
            [
                page(
                    channels,
                    32,
                    rgb,
                    extra=extra,
                    strips=[tiffs["floats"](channels)],
                    entries={339: (3, [3] * channels)},
                )
            ]
        )
        with pytest.raises(UnreadableImage):
            load(floats)
    with pytest.raises(UnreadableImage):
        load(tiffs["tiff"]([tiffs["jpeg_page"](1, grey, tiffs["LOSSY_FILES"]["jpeg-grey"], (24, 20), bits=1)]))


def test_unknown_tiff_compressions_leave_samples_at_zero(tiffs):
    tiff, page = tiffs["tiff"], tiffs["page"]
    unknown = tiffs["UNKNOWN"]
    white = load(tiff([page(1, 8, tiffs["WHITE_IS_ZERO"], compression=unknown)]))[1]
    assert white == [b"\xff" * 44] * 8
    colormap = [value * 257 for channel in range(3) for value in [(200, 100, 50)[channel]] + [0] * 255]
    first = load(tiff([page(1, 8, tiffs["PALETTE"], compression=unknown, entries={320: (3, colormap)})]))[1]
    assert first == [bytes((50, 100, 200, 255)) * 11] * 8
    with pytest.raises(UnreadableImage):
        load(tiff([page(3, 8, tiffs["YCBCR"], compression=unknown)]))


def test_tiff_pages_compressions_and_damage(tiffs):
    tiff, page, rows, stored = tiffs["tiff"], tiffs["page"], tiffs["rows"], tiffs["stored"]
    one = page(3, 8, tiffs["RGB"])
    whole = load(tiff([one]))[1]
    assert load(tiff([one, page(1, 8, tiffs["GREY"])]))[1] == whole
    for kind, values in ((4, [6]), (3, [6, 6]), (3, [9])):
        assert load(tiff([page(3, 8, tiffs["RGB"], entries={274: (kind, values)})]))[1] == whole
    assert load(tiff([page(3, 8, tiffs["RGB"], compression=12345)]))[1] == [b"\0\0\0\xff" * 11] * 8
    plain = rows(3, 8)
    cut = load(tiff([page(3, 8, tiffs["RGB"], compression=8, strips=[stored(plain)[:60]])]))[1]
    # 53 bytes of samples: 17 pixels, and the red and green of one more.
    assert cut[0] == whole[0] and cut[1][:24] == whole[1][:24]
    assert cut[1][24:28] == b"\0" + whole[1][25:27] + b"\xff" and cut[1][28:] == b"\0\0\0\xff" * 4
    assert load(tiff([page(3, 8, tiffs["RGB"], strips=[plain[:100]])]))[1] == [b"\0\0\0\xff" * 11] * 8
    for undrawn in (
        tiff([page(3, 8, tiffs["RGB"], entries={273: (4, [100000])})]),
        tiff([page(3, 8, tiffs["RGB"], entries={278: (3, [3])})]),
    ):
        with pytest.raises(UnreadableImage):
            load(undrawn)


def test_tiff_files_have_alpha_for_a_table(tiffs):
    """Windows' decoder of TIFF gives alpha, also to JPEG inside a TIFF file, which a table for opacity changes."""
    tiff, page, rgb = tiffs["tiff"], tiffs["page"], tiffs["RGB"]
    old_jpeg = list(tiffs["compression_files"]())[2]
    for data in (tiff([page(3, 8, rgb)]), tiff([page(3, 16, rgb)]), old_jpeg):
        assert not load_image(Bitmap.from_file(data)).without_alpha
