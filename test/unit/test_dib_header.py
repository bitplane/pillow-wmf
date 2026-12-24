"""The bitmap header that every reader and writer of a DIB shares."""

from struct import pack

import pytest

from pillow_wmf.dib_header import DIBHeader, dib_header, row_bytes, with_fields

CORE = pack("<IHHHH", 12, 5, 0xFFFE, 1, 24)
INFO = pack("<IiiHHIIiiII", 40, 5, -2, 1, 8, 1, 60, 3, 4, 7, 6)


def test_a_core_header_ends_with_the_depth_and_has_no_signs():
    assert DIBHeader.read(CORE + b"\1" * 40) == (12, 5, 0xFFFE, 1, 24, 0, 0, 0, 0, 0, 0)


@pytest.mark.parametrize("size", [40, 64, 124])
def test_longer_headers_start_with_the_same_fields(size):
    data = pack("<I", size) + INFO[4:] + b"\1" * (size - 40)
    assert DIBHeader.read(b"BM" + data, 2) == (size, 5, -2, 1, 8, 1, 60, 3, 4, 7, 6)


def test_what_the_data_ends_before_is_zero():
    assert DIBHeader.read(b"") == (0,) * 11
    assert DIBHeader.read(INFO[:9]) == (40, 5, 0xFE, *(0,) * 8)
    assert DIBHeader.read(CORE[:6]) == (12, 5, *(0,) * 9)


@pytest.mark.parametrize("data", [CORE, INFO])
def test_a_header_packs_as_it_was_read(data):
    assert DIBHeader.read(data).pack() == data


def test_a_new_header_is_of_forty_bytes():
    assert DIBHeader.read(dib_header(5, -2, 8, 1, 60, colors=7)) == (40, 5, -2, 1, 8, 1, 60, 0, 0, 7, 0)


@pytest.mark.parametrize("data", [CORE + b"table", INFO + b"masks", CORE[:7], INFO[:10], b""])
def test_only_the_named_fields_change_and_never_the_length(data):
    changed = with_fields(data, width=9)
    assert (changed[:4], changed[8:], len(changed)) == (data[:4], data[8:], len(data))
    assert DIBHeader.read(changed).width == (9 if data else 0)


def test_a_field_that_a_core_header_lacks_is_left_out():
    assert with_fields(CORE + b"table", colors=2, image_size=8) == CORE + b"table"


@pytest.mark.parametrize("width, depth, size", [(1, 1, 4), (32, 1, 4), (33, 1, 8), (3, 24, 12), (1, 64, 8), (0, 8, 0)])
def test_rows_end_at_four_bytes(width, depth, size):
    assert row_bytes(width, depth) == size
