"""Strips of fax codes as Windows' decoder reads them, damaged or not.

The strips are those of scripts/emfplus_damaged_image_fixtures.py, whose sheets
emfplus-images-tiff-ccitt-damaged-*, emfplus-images-tiff-fax-kinds and
emfplus-images-tiff-fax-others Windows drew.
"""

import random
import runpy
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf.emfplus import fax_files, tiff_files
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.pixels import UnreadableImage

ROOT = Path(__file__).resolve().parents[3]
WIDTH, HEIGHT = 32, 24
ROW = WIDTH // 8


@pytest.fixture(scope="module")
def sheets():
    return runpy.run_path(str(ROOT / "scripts/emfplus_damaged_image_fixtures.py"))


def pillow(data):
    """The rows of a file as libtiff decodes them, fax black as 1."""
    return Image.open(BytesIO(data)).tobytes()


def windows(data):
    """The rows of a file of fax codes as Windows reads them, fax black as 1."""
    found = tiff_files.directory(data)
    pieces = tiff_files.layout(data, found)
    rows = pieces.joined(tiff_files.strips(found, pieces), 0)
    width, height = tiff_files.picture_size(data, found)
    beside = pieces.row * pieces.columns
    return b"".join(rows[at : at + (width + 7) // 8] for at in range(0, height * beside, beside))


@pytest.mark.parametrize("compression", [2, 3, 4])
def test_whole_strips_decode_as_libtiff_does(sheets, compression):
    data = sheets["ccitt_page"](compression)
    assert windows(data) == pillow(data)


def fax_strip(image, compression, dots=100, options=0):
    """The codes of a picture in one strip."""
    chosen = {"tiffinfo": {292: options}} if compression == fax_files.GROUP_3 else {}
    with BytesIO() as output:
        kind = fax_files.NAMES[compression]
        image.save(output, "TIFF", compression=kind, strip_size=1 << 31, dpi=(dots, dots), **chosen)
        data = output.getvalue()
    (strip,) = tiff_files.layout(data, tiff_files.directory(data)).stored
    return strip


@pytest.fixture
def pillow_only(monkeypatch):
    """Without the decoder that reads runs one by one."""
    monkeypatch.setattr(fax_files, "SHORT", 0)
    monkeypatch.setattr(fax_files, "_Bits", None)


@pytest.fixture
def noise():
    return Image.frombytes("1", (203, 40), random.Random(7).randbytes(26 * 40))  # Of a width in no whole bytes.


@pytest.mark.parametrize(
    ("compression", "dots", "options"),
    [(2, 100, 0), (3, 100, 0), (3, 100, 1), (3, 300, 1), (3, 100, 4), (3, 300, 5), (4, 100, 0)],
)
def test_pillow_reads_sound_strips_of_every_kind_alike(noise, compression, dots, options, monkeypatch, pillow_only):
    strip = fax_strip(noise, compression, dots, options)
    read = fax_files.decoded([strip], [40], 203, compression, options)
    monkeypatch.undo()
    monkeypatch.setattr(fax_files, "_by_pillow", lambda *_: None)
    assert read == fax_files.decoded([strip], [40], 203, compression, options)


def test_pillow_reads_group_4_without_its_end(noise, pillow_only):
    strip = fax_strip(noise, 4)
    assert fax_files.decoded([strip[:-3]], [40], 203, 4) == fax_files.decoded([strip], [40], 203, 4)


@pytest.mark.parametrize("compression", [2, 3, 4])
def test_damaged_strips_are_not_those_of_pillow(noise, compression, monkeypatch):
    strip = bytearray(fax_strip(noise, compression))
    strip[len(strip) // 2 : len(strip) // 2 + 3] = bytes(3)
    damaged = [fax_files.decoded([bytes(strip)], [40], 203, compression)]
    monkeypatch.setattr(fax_files, "_by_pillow", lambda *_: None)
    damaged.append(fax_files.decoded([bytes(strip)], [40], 203, compression))
    assert damaged[0] == damaged[1]
    assert damaged[0].endswith(b"\xff" * 26 * 10)


def test_strips_decode_without_the_codes_in_pillow(noise, monkeypatch):
    strip = fax_strip(noise, 4)
    expected = fax_files.decoded([strip], [40], 203, 4)

    def refused(*_):
        raise OSError("decoder libtiff not available")

    monkeypatch.setattr(Image.Image, "load", refused)
    assert fax_files.decoded([strip], [40], 203, 4) == expected


def test_group_3_in_two_dimensions_and_with_fill_bits(sheets):
    page, strips = sheets["ccitt_page"], sheets["FAX_STRIPS"]
    intact = pillow(page(3))
    assert windows(page(3, strips["2d"], t292=(4, [1]))) == intact
    assert windows(page(3, strips["fill"], t292=(4, [4]))) == intact


def test_each_strip_begins_again(sheets):
    data = sheets["ccitt_page"](4, sheets["FAX_STRIPS"][4], t278=(3, [12]))
    assert windows(data) == pillow(sheets["ccitt_page"](4))


def test_fill_order_2_turns_the_bits_of_each_byte(sheets):
    turned = bytes(int(f"{byte:08b}"[::-1], 2) for byte in range(256))
    data = sheets["ccitt_page"](4, sheets["CCITT_STRIPS"][4].translate(turned), t266=(3, [2]))
    assert windows(data) == pillow(sheets["ccitt_page"](4))


@pytest.mark.parametrize(("compression", "kept"), [(2, 11), (3, 11), (4, 12)])
def test_the_damaged_row_and_those_after_it_are_ones(sheets, compression, kept):
    strip = sheets["CCITT_STRIPS"][compression]
    intact = pillow(sheets["ccitt_page"](compression))
    damaged = windows(sheets["ccitt_page"](compression, strip[: len(strip) // 2]))
    assert damaged[: kept * ROW] == intact[: kept * ROW]
    assert damaged[kept * ROW :] == b"\xff" * ((HEIGHT - kept) * ROW)


def test_damage_ends_only_its_strip(sheets):
    top, bottom = sheets["FAX_STRIPS"][2]
    out = fax_files.decoded([top[: len(top) // 2], bottom], [12, 12], WIDTH, fax_files.MODIFIED_HUFFMAN)
    assert out[6 * ROW : 12 * ROW] == b"\xff" * (6 * ROW)
    assert out[12 * ROW :] == pillow(sheets["ccitt_page"](2))[12 * ROW :]


def test_tiles_decode_each_on_its_own(sheets):
    tiles = sheets["FAX_STRIPS"]["tiles"]
    sixteen = {"t322": (3, [16]), "t323": (3, [16])}
    intact = pillow(sheets["ccitt_page"](4))
    assert windows(sheets["ccitt_page"](4, tiles, **sixteen)) == intact
    damaged = windows(sheets["ccitt_page"](4, [tiles[0][: len(tiles[0]) // 2], *tiles[1:]], **sixteen))
    assert [row[:2] for row in rows_of(damaged)[7:16]] == [b"\xff\xff"] * 9  # The rest of the first tile.
    assert [row[2:] for row in rows_of(damaged)] == [row[2:] for row in rows_of(intact)]


def rows_of(pixels):
    return [pixels[at : at + ROW] for at in range(0, len(pixels), ROW)]


def test_samples_other_than_a_single_bit_draw_nothing(sheets):
    for data in (sheets["ccitt_page"](4, t258=(3, [8])), sheets["ccitt_page"](2, t258=(3, [8]))):
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(data))


def test_an_eol_inside_a_row_is_damage(sheets):
    # Rows wider than the codes reach the EOL of the next row.
    assert fax_files.decoded([sheets["CCITT_STRIPS"][3]], [HEIGHT], 40, fax_files.GROUP_3) == b"\xff" * (5 * HEIGHT)


def test_runs_past_the_width_are_cut_at_whole_bytes():
    # Runs of 4, 7, 4, 7, 4 and 6 in 27 pixels: the decoder stops writing at the byte the last run would end,
    # leaving the last pixels as zeros, which Windows reads as ones.
    assert fax_files._row_bits([4, 7, 4, 7, 4, 6], 27) == bytes((0xF0, 0x1E, 0x03, 0xC0))


def test_codes_that_are_not_compressed_draw_nothing(sheets):
    for compression, tag in ((3, "t292"), (4, "t293")):
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(sheets["ccitt_page"](compression, **{tag: (4, [2])})))


def test_a_vertical_mode_left_of_a0_is_a_run_of_their_distance():
    # Eight pixels. The first row: horizontal, white 4 and black 1, then V0: runs of 4, 1 and 3. The second: V0 to
    # 4, VL3 from 5 to 2, which is a black run of 2, then V0 to 4, 5 and 8; the runs reach 12 and are cut.
    codes = "00110110101" + "10000010111"
    strip = int(codes.ljust(24, "0"), 2).to_bytes(3, "big")
    assert fax_files.decoded([strip], [2], 8, fax_files.GROUP_4) == bytes((0b00001000, 0b00001100))


def test_a_row_without_runs_leaves_those_of_two_rows_before(sheets):
    first, *_ = sheets["fax_pass_files"]()
    lines = rows_of(windows(first))
    assert lines[0] == lines[3] == b"\x0f\0\0\0"  # Four white, four black.
    assert lines[1] == b"\0\x3f\0\0"
    assert lines[2] == b"\xff" * ROW


def test_a_reference_of_no_runs_is_damage_at_once():
    # A pass alone in the first row: the next refers to zeros, of which a row this wide would hold millions.
    width = 1 << 24
    assert fax_files.decoded([b"\x1f"], [2], width, fax_files.GROUP_4) == b"\xff" * (2 * width // 8)
