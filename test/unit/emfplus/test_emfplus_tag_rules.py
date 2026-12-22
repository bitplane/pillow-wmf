"""TIFF tags that Windows does not read, and damaged headers, as Windows draws them.

The files are those of scripts/emfplus_damaged_image_fixtures.py, whose sheets
emfplus-images-tiff-tag-counts and emfplus-images-damaged-tags Windows drew.
"""

import runpy
from pathlib import Path

import pytest
from image_rows import rows, undrawn

from pillow_wmf.emfplus import tiff_files
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def sheets():
    return runpy.run_path(str(ROOT / "scripts/emfplus_damaged_image_fixtures.py"))


def without(sheets, tag, **options):
    fields, strips = sheets["page"](3, 8, sheets["RGB"], **options)
    del fields[tag]
    return sheets["tiff"]([(fields, strips)])


def test_tags_of_one_value_with_several_are_missing(sheets):
    files = list(sheets["tag_count_files"]())
    plain = rows(sheets["tiff"]([sheets["page"](3, 8, sheets["RGB"])]))
    # Photometric [grey, RGB] is RGB by default; width and height of two values leave no picture.
    assert rows(files[0]) == plain
    assert undrawn(files[1]) and undrawn(files[2])
    # Planes, fill order and the predictor of two values are ignored.
    assert rows(files[5]) == rows(files[6]) == rows(files[7]) == plain
    found = tiff_files.directory(files[5])
    assert tiff_files.PLANAR in found.ignored and tiff_files.PLANAR not in found.entries


def test_tags_stored_as_text_are_missing(sheets):
    files = list(sheets["tag_count_files"]())
    # Bits per sample so are one bit: RGB of single bits.
    assert rows(files[9]) == rows(without(sheets, sheets["BITS"]))
    plain = rows(sheets["tiff"]([sheets["page"](3, 8, sheets["RGB"])]))
    assert rows(files[10]) == rows(files[11]) == plain


def test_modified_huffman_is_read_with_zero_as_white(sheets):
    files = list(sheets["tag_count_files"]())
    assert rows(files[12]) == rows(files[13])


def test_tile_width_of_two_values_reads_strips_and_of_one_without_length_nothing(sheets):
    files = list(sheets["tag_files"]())
    assert rows(files[2])
    assert undrawn(files[3])


def test_core_header_whose_pixels_would_begin_beyond_the_file(sheets):
    files = list(sheets["tag_files"]())
    assert undrawn(files[-2]) and undrawn(files[-1])


def test_planes_of_grey_without_a_colour_space_are_white_is_zero_and_alpha(sheets):
    image = load_image(Bitmap.from_file(list(sheets["tag_files"]())[6]))
    grey, alpha = sheets["rows"](2, 8, planes=True)
    # A pixel of grey 29 and alpha 255, stored straight in blue, green, red and alpha.
    assert grey[1] == 29 and alpha[1] == 255
    assert image.row(0)[4:8] == bytes((226, 226, 226, 255))


def test_a_single_strip_without_compression_is_read_whole_whatever_its_size(sheets):
    files = list(sheets["tag_files"]())
    plain = rows(sheets["tiff"]([sheets["page"](3, 8, sheets["RGB"])]))
    assert rows(files[7]) == plain
    # Of several strips, one whose size falls short is zeros.
    assert rows(files[8])[:3] == [b"\0\0\0\xff" * 11] * 3 and rows(files[8])[3:] == plain[3:]


@pytest.mark.parametrize("bits", [8, 16])
@pytest.mark.parametrize("samples", [0, 1, 2])
def test_colours_of_fewer_samples_than_three_draw_nothing(sheets, samples, bits):
    short = {sheets["SAMPLES"]: (sheets["SHORT"], [samples]), sheets["BITS"]: (sheets["SHORT"], [bits] * 3)}
    assert undrawn(sheets["tiff"]([sheets["page"](3, 16, sheets["RGB"], entries=short)]))
