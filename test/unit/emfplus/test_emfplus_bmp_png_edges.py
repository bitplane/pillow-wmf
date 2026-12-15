"""BMP and PNG files at the edges of what GDI+ reads, as Windows' sheets of emfplus_bmp_png_edge_fixtures.py show."""

import runpy
from pathlib import Path

import pytest

from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.pixels import UnreadableImage

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def edges():
    return runpy.run_path(str(ROOT / "scripts/emfplus_bmp_png_edge_fixtures.py"))


def rows(data):
    picture = load_image(Bitmap.from_file(data))
    return [picture.row(y) for y in range(picture.height)]


def test_bit_fields_with_an_empty_colour_are_not_drawn(edges):
    for data in edges["empty_field_files"]():
        with pytest.raises(UnreadableImage):
            rows(data)


def test_bmp_layouts(edges):
    bmp, rle4, rle8 = edges["bmp"], edges["rle4_rows"], edges["rle8_rows"]
    files = list(edges["layout_files"]())
    # With indexes, bit fields are ignored, and masks after the header are the first colours of the palette.
    masks = [bytes((mask, 0, 0, 255)) for mask in (0xE0, 0x1C, 0x03)]
    table = masks + [bytes((i * 151 % 256, i * 91 % 256, i * 37 % 256, 255)) for i in range(13)]  # Of ``COLORS``.
    for data, count in ((files[0], 2), (files[1], 16)):
        assert rows(data) == [b"".join(table[(x + 3 * y) % count] for x in range(11)) for y in range(8)]
    assert rows(files[2]) == rows(bmp(4, size=108))
    # Windows reads no header of 52 bytes, whatever the bits, compression and offset of its pixels.
    for data in files[3:11] + files[14:15]:
        with pytest.raises(UnreadableImage):
            rows(data)
    # Runs in headers of 56 and 124 bytes read as in one of 40.
    for bits, compression, pixels, sizes in ((8, 1, rle8(), files[11:13]), (4, 2, rle4(), files[15:17])):
        assert rows(sizes[0]) == rows(sizes[1]) == rows(bmp(bits, compression=compression, pixels=pixels))
    # A file of bit fields that ends before its first pixels.
    for data in files[17:]:
        with pytest.raises(UnreadableImage):
            rows(data)


def test_16_bit_png_ignores_a_transparent_colour_it_does_not_allow(edges):
    png = edges["png"]
    files = list(edges["key_files"]())
    assert rows(files[1]) == rows(files[2]) == rows(png(4, 16))  # Grey with alpha.
    assert rows(files[4]) == rows(files[5]) == rows(files[6]) == rows(png(6, 16))  # Colours with alpha.
    assert rows(files[7]) == rows(png(4, 8)) and rows(files[8]) == rows(png(6, 8))
    # Keys of other sizes than a grey's or a colour's.
    assert rows(files[9]) == rows(files[10]) == rows(png(0, 16))
    assert rows(files[11]) == rows(png(2, 16))


def clear(data):
    """Where the pixels of a file are transparent."""
    return [[line[4 * x + 3] == 0 for x in range(len(line) // 4)] for line in rows(data)]


def only(*places):
    return [[(x, y) in places for x in range(11)] for y in range(8)]


def test_transparent_colours_of_8_bits(edges):
    png = edges["png"]
    files = list(edges["key_sizes"]())
    grey, colours = files[:8], files[8:]
    # A grey's key is its first two bytes, the second zero where the chunk has one, and the lower 8 bits of them.
    assert clear(grey[0]) == only()
    assert clear(grey[1]) == only((0, 0))
    for data in grey[2:]:
        assert clear(data) == only((1, 1))
    # A colour's key is used only with all six bytes, and the lower 8 bits of each sample.
    for data in colours[:4] + colours[5:7]:
        assert rows(data) == rows(png(2, 8))
    assert clear(colours[4]) == clear(colours[7]) == only((2, 1))


def test_grey_of_fewer_bits_compares_the_bits_of_its_key(edges):
    files = list(edges["low_grey_keys"]())
    for depth, (own, beyond, short, long) in zip((1, 2, 4), (files[:4], files[4:8], files[8:]), strict=True):
        levels = [[(x * 29 + y * 7) % (1 << depth) for x in range(11)] for y in range(8)]
        key = 1 << depth - 1
        assert clear(own) == clear(beyond) == clear(long) == [[level == key for level in line] for line in levels]
        assert clear(short) == [[level == 0 for level in line] for line in levels]  # The key's byte is the higher.


def test_palette_takes_as_many_transparencies_as_colours(edges):
    png = edges["png"]
    own, more, more_1, more_8, empty, before, without = edges["palette_keys"]()
    assert rows(more) == rows(before) == rows(own) != rows(png(3, 2))
    assert clear(more_1) == [[(x + 3 * y) % 2 == 0 for x in range(11)] for y in range(8)]
    assert rows(more_8) == rows(png(3, 8, before=[(b"tRNS", bytes((0, 255, 128, 37, 200) * 52)[:256])]))
    assert rows(empty) == rows(png(3, 2))
    with pytest.raises(UnreadableImage):
        rows(without)
