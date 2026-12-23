"""TIFF layouts and tags of JPEG that are not on a sheet of scripts/emfplus_tiff_layout_fixtures.py or
scripts/emfplus_jpeg_kind_fixtures.py, because the file is large or a picture beside them is not exact.

Windows drew each of them, or nothing, as these tests say.
"""

import runpy
import struct
from pathlib import Path

import pytest
from image_rows import rows, undrawn

from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.gdi import UnsupportedOperation

ROOT = Path(__file__).resolve().parents[3]
BYTE, SHORT, LONG, SBYTE, UNDEFINED, SSHORT, SLONG, RATIONAL, FLOAT, IFD = 1, 3, 4, 6, 7, 8, 9, 5, 11, 13
FLOATS = 3


@pytest.fixture(scope="module")
def layouts():
    return runpy.run_path(str(ROOT / "scripts/emfplus_tiff_layout_fixtures.py"))


@pytest.fixture(scope="module")
def rules():
    return runpy.run_path(str(ROOT / "scripts/emfplus_image_rule_fixtures.py"))


def unsupported(data):
    with pytest.raises(UnsupportedOperation):
        load_image(Bitmap.from_file(data))
    return True


@pytest.mark.parametrize("colors", [256, 4096, 1 << 16])
def test_indexes_of_16_bits_draw_nothing_with_any_number_of_colours(layouts, colors):
    assert undrawn(layouts["layout"](layouts["PALETTE"], 16, values=layouts["indexes"](colors), colors=colors))


@pytest.mark.parametrize("planes", [False, True])
def test_colours_of_12_bits_are_the_higher_ones_of_16(layouts, planes):
    def cut(x, y, channels, bits):
        return [value & 0xFFF0 for value in layouts["deep_levels"](x, y, channels, bits)]

    deep = layouts["layout"](layouts["RGB"], 16, 3, values=cut)
    assert rows(layouts["layout"](layouts["RGB"], 12, 3, planes=planes)) == rows(deep)


@pytest.mark.parametrize("bits", [3, 5, 6, 7])
def test_colours_of_few_bits_are_spread_over_the_levels(layouts, bits):
    top = (1 << bits) - 1

    def spread(x, y, channels, _):
        return [round(value * 255 / top) for value in layouts["deep_levels"](x, y, channels, bits)]

    def in_order(x, y, channels, _):
        # Windows reads those of odd numbers of bits from the lowest bit of each byte.
        return layouts["deep_levels"](x, y, channels, bits)

    pack = bytes if bits == 6 else layouts["reversed_bits"]
    few = layouts["layout"](layouts["RGB"], bits, 3, values=in_order, pack=pack)
    if bits == 6:
        expected = rows(layouts["layout"](layouts["RGB"], 8, 3, values=spread))
        # Where a row ends inside three bytes, Windows gives its last number other bits.
        assert [row[:-4] for row in rows(few)] == [row[:-4] for row in expected]
    else:
        assert rows(few) == rows(layouts["layout"](layouts["RGB"], 8, 3, values=spread))


@pytest.mark.parametrize("bits", [9, 10, 11, 13, 14, 15, 24, 32])
def test_colours_of_other_numbers_of_bits_draw_nothing(layouts, bits):
    assert undrawn(layouts["layout"](layouts["RGB"], bits, 3))


@pytest.mark.parametrize("planes", [False, True])
def test_colours_in_floating_point_numbers(layouts, planes):
    half = layouts["layout"](layouts["RGB"], 16, 3, values=layouts["floats"]("e"), sample_format=FLOATS, planes=planes)
    image = load_image(Bitmap.from_file(half))
    # Linear light: a level of 29 of 255 is one of 95.
    blue = layouts["levels"](1, 0, 3, 8)[2]
    assert image.row(0)[4] == round(255 * (1.055 * (blue / 255) ** (1 / 2.4) - 0.055))
    single = {"values": layouts["floats"]("f"), "sample_format": FLOATS, "planes": planes}
    assert undrawn(layouts["layout"](layouts["RGB"], 32, 3, **single))


def test_layouts_that_are_not_read_as_windows_reads_them_are_reported(layouts):
    layout, rgb, grey, palette = layouts["layout"], layouts["RGB"], layouts["GREY"], layouts["PALETTE"]
    halves = {"values": layouts["floats"]("e"), "sample_format": FLOATS}
    assert unsupported(layout(rgb, 16, 4, extra=(1,), **halves))
    assert unsupported(layout(rgb, 12, 4, extra=(1,)))
    assert unsupported(layout(grey, 5, 2))
    assert unsupported(layout(palette, 5, 2, values=layouts["indexes"](32)))
    # The floating point predictor of other numbers than those of 32 bits.
    predictor = {layouts["PREDICTOR"]: (SHORT, [3])}
    stored = {"compression": layouts["DEFLATE"], "pack": layouts["stored"], "entries": predictor}
    assert unsupported(layout(grey, 16, sample_format=FLOATS, **stored))
    # A compression that Windows does not know, for which it draws samples of zero.
    assert unsupported(layout(rgb, 8, 4, extra=(2,), compression=layouts["SGI_LOG"]))


@pytest.mark.parametrize("bits", [8, 16])
@pytest.mark.parametrize("channels", [1, 3])
def test_the_predictor_begins_anew_in_each_tile(rules, channels, bits):
    kind = rules["RGB"] if channels == 3 else rules["GREY"]
    size, width, height = 16, rules["WIDTH"], rules["HEIGHT"]
    wide = {256: (SHORT, [2 * width]), rules["TILE_WIDTH"]: (SHORT, [size]), rules["TILE_LENGTH"]: (SHORT, [size])}

    def tiled(change, **entries):
        def values(first):
            return lambda x, y, count, bits: rules["levels"]((first + x) % width, y % height, count, bits)

        parts = [rules["rows"](channels, bits, width=size, height=size, values=values(first)) for first in (0, size)]
        fields = wide | {rules[tag]: value for tag, value in entries.items()}
        strips = [rules["stored"](change(part)) for part in parts]
        return rules["tiff"]([rules["page"](channels, bits, kind, compression=8, strips=strips, entries=fields)])

    def differences(part):
        return rules["predicted_rows"](part, channels, bits, channels * size)

    assert rows(tiled(differences, PREDICTOR=(SHORT, [2]))) == rows(tiled(bytes))


@pytest.mark.parametrize("start", [0, 60])
def test_strips_of_the_other_fill_order_that_lie_over_the_tags(rules, start):
    """The tags are read as they are, and the strips turned."""
    width, height = 11, 8
    plain = rules["replaced"](rules["tiff"]([rules["page"](1, 8, rules["GREY"])]), {})
    fields = {
        256: (SHORT, [width]),
        257: (SHORT, [height]),
        258: (SHORT, [8, 8, 8]),
        262: (SHORT, [2]),
        rules["FILL_ORDER"]: (SHORT, [2]),
        273: (LONG, [start]),
        277: (SHORT, [3]),
        279: (LONG, [3 * width * height]),
    }
    data = rules["replaced"](plain, fields)
    assert start + 3 * width * height > struct.unpack_from("<I", data, 4)[0]
    first = [int(f"{level:08b}"[::-1], 2) for level in data[start : start + 3]]
    assert rows(data)[0][:4] == bytes((*first[::-1], 255))


@pytest.fixture(scope="module")
def beside_tables(rules):
    """JPEG of the old kind with its tables in tags, and another picture that JPEGInterchangeFormat may point to."""
    data = rules["old_jpeg"]((3, 3, 3))
    data += bytes(len(data) % 2)
    other = rules["flat_jpeg"]([(0, 255, 30), (255, 128, 200), (90, 10, 128)], (24, 20))
    places = 273, 279, 519, 520, 521
    tags = {tag: (LONG if tag in places else SHORT, values) for tag, values in rules["_entries"](data).items()}

    def file(changes):
        fields = {tag: value for tag, value in (tags | changes).items() if value is not None}
        return rules["replaced"](data + other, fields)

    file.start, file.size = len(data), len(other)
    return file


def test_a_jpeg_file_of_the_old_kind_is_where_a_long_says(beside_tables):
    start, size = (LONG, [beside_tables.start]), (LONG, [beside_tables.size])
    tables, other = rows(beside_tables({})), rows(beside_tables({513: start}))
    assert tables != other
    assert rows(beside_tables({513: start, 514: size})) == other
    for kind in (SHORT, SLONG, SSHORT, IFD):  # A size in another type is no size.
        assert rows(beside_tables({513: start, 514: (kind, [2])})) == other
    for kind in (SHORT, SLONG, SSHORT):
        assert rows(beside_tables({513: (kind, start[1]), 514: size})) == tables
    assert rows(beside_tables({513: (LONG, [beside_tables.start, 8])})) == tables
    assert rows(beside_tables({513: (LONG, [0])})) == rows(beside_tables({513: (SHORT, [0])})) == tables
    assert undrawn(beside_tables({513: (IFD, start[1]), 514: size}))


def test_types_of_subsampling_in_jpeg_of_the_old_kind(beside_tables):
    half, absent = rows(beside_tables({530: (SHORT, [2, 1])})), rows(beside_tables({530: None}))
    assert half != absent == rows(beside_tables({530: (SHORT, [2, 2])}))
    for kind in (BYTE, SBYTE, SSHORT):
        assert rows(beside_tables({530: (kind, [2, 1])})) == half
    assert rows(beside_tables({530: (SHORT, [2, 1, 3])})) == half
    assert rows(beside_tables({530: (SHORT, [2])})) == absent
    for kind in (LONG, UNDEFINED, SLONG, IFD, FLOAT):
        assert rows(beside_tables({530: (kind, [2, 1])})) == absent
    assert rows(beside_tables({530: (RATIONAL, [2, 1, 1, 1])})) == absent
    assert undrawn(beside_tables({530: (SHORT, [2, 0])}))


def test_jpeg_of_the_old_kind_needs_a_colour_space_but_no_process(beside_tables):
    plain = rows(beside_tables({}))
    for process in (None, (SHORT, [14]), (LONG, [1]), (SHORT, [0])):
        assert rows(beside_tables({512: process})) == plain
    assert undrawn(beside_tables({262: None}))
    # RGB is never subsampled.
    assert rows(beside_tables({262: (SHORT, [2]), 530: None})) == rows(beside_tables({262: (SHORT, [2])}))


def test_jpeg_of_the_old_kind_in_many_strips(rules):
    """A strip for each row, which are more than the values that are read of most tags."""
    height = 1200
    jpeg = rules["flat_jpeg"]([(0, 255)], (11, height))
    whole = rules["old_jpeg"]((1, 1, 1), jpeg=jpeg, size=(11, height))
    found = rules["_entries"](whole)
    (start,), (size,) = found[273], found[279]
    cuts = [at * size // height for at in range(height + 1)]
    fields = {tag: (LONG if tag in (519, 520, 521) else SHORT, values) for tag, values in found.items()}
    fields |= {
        273: (LONG, [start + at for at in cuts[:-1]]),
        279: (LONG, [end - at for at, end in zip(cuts, cuts[1:], strict=False)]),
    }
    assert rows(rules["replaced"](whole, fields)) == rows(whole)
