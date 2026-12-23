"""TIFF tags that Windows does not read, and damaged headers, as Windows draws them.

The files are those of scripts/emfplus_damaged_image_fixtures.py and
scripts/emfplus_tiff_tag_fixtures.py, whose sheets Windows drew.
"""

import runpy
from pathlib import Path

import pytest
from image_rows import rows, undrawn

from pillow_wmf.emfplus import tiff_files
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.pixels import UnreadableImage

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


@pytest.fixture(scope="module")
def tags():
    return runpy.run_path(str(ROOT / "scripts/emfplus_tiff_tag_fixtures.py"))


READ, MISSING, NOTHING = "read", "missing", "nothing"
# What Windows makes of a tag in each type; those that TIFF gives it are left out.
TYPES = {
    "COMPRESSION": {"LONG": READ, "BYTE": MISSING, "UNDEFINED": MISSING, "FLOAT": MISSING, "IFD": NOTHING},
    "WIDTH_TAG": {"LONG": READ, "BYTE": NOTHING, "SLONG": NOTHING, "FLOAT": NOTHING},
    "HEIGHT_TAG": {"LONG": READ, "UNDEFINED": NOTHING, "SLONG": NOTHING},
    "BITS": {
        **dict.fromkeys(("BYTE", "LONG", "SBYTE", "SSHORT", "SLONG", "RATIONAL", "SRATIONAL"), READ),
        **dict.fromkeys(("UNDEFINED", "FLOAT", "IFD"), MISSING),
        "DOUBLE": NOTHING,
    },
    "SAMPLE_FORMAT": {
        **dict.fromkeys(("BYTE", "LONG", "SBYTE", "SSHORT", "SLONG", "RATIONAL", "SRATIONAL"), READ),
        **dict.fromkeys(("UNDEFINED", "FLOAT", "DOUBLE", "IFD"), MISSING),
    },
    "PHOTOMETRIC": {"LONG": READ, "BYTE": MISSING, "SLONG": MISSING, "RATIONAL": MISSING, "FLOAT": MISSING},
    "SAMPLES": {"BYTE": MISSING, "LONG": MISSING, "UNDEFINED": MISSING, "FLOAT": MISSING},
    "ROWS_PER_STRIP": {"BYTE": MISSING, "UNDEFINED": MISSING, "SLONG": MISSING, "IFD": MISSING},
    "STRIP_OFFSETS": {"SHORT": READ, "SSHORT": NOTHING, "SLONG": NOTHING, "IFD": NOTHING, "FLOAT": NOTHING},
    "STRIP_COUNTS": {
        "SHORT": READ,
        "IFD": MISSING,
        **dict.fromkeys(("BYTE", "ASCII", "SSHORT", "UNDEFINED", "SLONG", "RATIONAL"), NOTHING),
    },
    "PLANAR": {"BYTE": MISSING, "LONG": MISSING, "UNDEFINED": MISSING},
    "PREDICTOR": {"BYTE": MISSING, "LONG": MISSING, "UNDEFINED": MISSING, "FLOAT": MISSING},
    "FILL_ORDER": {"BYTE": MISSING, "LONG": MISSING, "UNDEFINED": MISSING},
    "EXTRA_SAMPLES": {
        "BYTE": READ,
        **dict.fromkeys(("LONG", "SBYTE", "SSHORT", "SLONG", "UNDEFINED", "RATIONAL", "IFD"), MISSING),
    },
}


def tag_case(tags, tag):
    """A page whose picture depends on ``tag``, as the entries and strips of one."""
    page, rows_of, grey, rgb = tags["page"], tags["rows"], tags["GREY"], tags["RGB"]
    short, deflate = tags["SHORT"], tags["DEFLATE"]
    if tag == "COMPRESSION":
        return page(1, 8, grey, compression=deflate, strips=[tags["stored"](rows_of(1, 8))])
    if tag == "BITS":
        return page(1, 4, grey)
    if tag == "SAMPLE_FORMAT":
        return tags["float_page"](short)
    if tag == "SAMPLES":
        return page(4, 8, rgb)
    if tag == "ROWS_PER_STRIP":
        thirds = [rows_of(1, 8, top=top, height=min(3, 8 - top)) for top in range(0, 8, 3)]
        return page(1, 8, grey, strips=thirds, entries={tags[tag]: (short, [3])})
    if tag == "PLANAR":
        return page(3, 8, rgb, strips=rows_of(3, 8, planes=True), entries={tags[tag]: (short, [2])})
    if tag == "PREDICTOR":
        entries = {tags[tag]: (short, [2])}
        return page(3, 8, rgb, compression=deflate, strips=[tags["predicted"](3, 8)], entries=entries)
    if tag == "FILL_ORDER":
        return page(1, 8, grey, entries={tags[tag]: (short, [2])})
    if tag == "EXTRA_SAMPLES":
        return page(4, 8, rgb, extra=(1,))
    return page(1, 8, grey)


def outcome(data):
    try:
        return rows(data)
    except UnreadableImage:
        return NOTHING


@pytest.mark.parametrize("tag, kind", [(tag, kind) for tag, kinds in TYPES.items() for kind in kinds])
def test_tags_are_read_in_the_types_that_windows_reads(tags, tag, kind):
    fields, strips = tag_case(tags, tag)
    places = {"STRIP_OFFSETS": [8], "STRIP_COUNTS": [88]}
    values = places.get(tag) or fields[tags[tag]][1]
    left = {other: entry for other, entry in fields.items() if other != tags[tag]}
    want = TYPES[tag][kind]
    if want == READ:
        expected = rows(tags["tiff"]([(fields, strips)]))
    else:
        expected = NOTHING if want == NOTHING else outcome(tags["tiff"]([(left, strips)]))
    changed = left | {tags[tag]: tags["one"](tags[kind], *values)}
    assert outcome(tags["tiff"]([(changed, strips)])) == expected


@pytest.mark.parametrize("kind", ["BYTE", "LONG", "SSHORT", "UNDEFINED"])
def test_colours_of_indexes_in_another_type_than_short_draw_nothing(tags, kind):
    fields, strips = tags["page"](1, 4, tags["PALETTE"])
    colours = [colour >> 8 for colour in fields[tags["COLORMAP"]][1]]
    assert undrawn(tags["tiff"]([(fields | {tags["COLORMAP"]: (tags[kind], colours)}, strips)]))


def test_places_of_tiles_are_those_of_strips_without_a_tile_width(tags):
    data = tags["rows"](1, 8, width=16, height=16)
    entries = {tags["TILE_WIDTH"]: (tags["BYTE"], [16]), tags["TILE_LENGTH"]: (tags["SHORT"], [16])}
    fields = tags["page"](1, 8, tags["GREY"], strips=[data], entries=entries)
    assert rows(tags["tiff"]([fields])) == rows(tags["tiff"]([tags["page"](1, 8, tags["GREY"], strips=[data])]))


def test_places_of_tiles_count_before_those_of_strips(tags):
    width, length = tags["TILE_WIDTH"], tags["TILE_LENGTH"]
    pixels = tags["rows"](1, 8, width=16, height=16)

    def placed(entries):
        fields, _ = tags["page"](1, 8, tags["GREY"], entries=entries)
        return tags["replaced"](tags["tiff"]([(fields, [pixels])]), fields)

    strips = {tags["STRIP_OFFSETS"]: (tags["LONG"], [8]), tags["STRIP_COUNTS"]: (tags["LONG"], [256])}
    tiles = {tags["TILE_OFFSETS"]: (tags["LONG"], [40]), tags["TILE_COUNTS"]: (tags["LONG"], [216])}
    sixteen = {width: (tags["SHORT"], [16]), length: (tags["SHORT"], [16])}
    assert rows(placed(strips | tiles)) == rows(placed(tiles)) != rows(placed(strips))
    # The places of strips are those of tiles where these have none. A tile that is too short is of zeros.
    assert rows(placed(sixteen | strips)) == rows(tags["tiff"]([tags["page"](1, 8, tags["GREY"])]))
    assert not any(b"".join(rows(placed(sixteen | strips | tiles))[at][:3] for at in range(8)))


def test_more_strips_than_a_count_of_16_bits_are_read(tags):
    data, height = tags["many_strips"]()
    image = load_image(Bitmap.from_file(data))
    # Row 100 takes levels 100, 200, 300 and 400 of a ramp of 9 a step, each beginning again after 256.
    red, green, blue, alpha = (9 * (100 * plane % 256) % 256 for plane in (1, 2, 3, 4))
    assert image.height == height and image.straight_row(100) == bytes((blue, green, red, alpha))


def resolution(tags, entries):
    return load_image(Bitmap.from_file(tags["tiff"]([tags["page"](1, 8, tags["GREY"], entries=entries)]))).dpi


def test_resolutions_of_tiff(tags):
    across, down, unit = tags["ACROSS"], tags["DOWN"], tags["RESOLUTION_UNIT"]
    short, long, rational = tags["SHORT"], tags["LONG"], tags["RATIONAL"]
    both = {across: (rational, [72, 1]), down: (rational, [150, 2])}
    # Every unit but centimetres is an inch, also one that is missing or in a type that Windows does not read.
    for units in ({}, *({unit: (short, [code])} for code in (0, 1, 2, 4)), {unit: (long, [3])}):
        assert resolution(tags, both | units) == (72.0, 75.0)
    assert resolution(tags, both | {unit: (short, [3])}) == (72 * 2.54, 75 * 2.54)
    for pair in ((0, 0), (1, 0), (0, 1)):
        for place in (across, down):
            assert resolution(tags, both | {place: (rational, pair)}) == (96.0, 96.0)
    for kind, values in ((tags["SRATIONAL"], [-72, 1]), (tags["SRATIONAL"], [72, 1]), (rational, [72, 1, 72, 1])):
        assert resolution(tags, both | {across: (kind, values)}) == (96.0, 96.0)
    for kind in ("SHORT", "LONG", "UNDEFINED", "FLOAT", "DOUBLE"):
        assert resolution(tags, both | {down: (tags[kind], [72])}) == (96.0, 96.0)
    assert resolution(tags, {across: (rational, [72, 1])}) == resolution(tags, {}) == (96.0, 96.0)


def test_numbers_that_a_jpeg_header_cannot_hold(tags):
    width, height, subsampling = (tags[name] for name in ("WIDTH_TAG", "HEIGHT_TAG", "SUBSAMPLING"))
    restart = tiff_files.JPEG_RESTART
    long, short = tags["LONG"], tags["SHORT"]
    for changes in (
        {width: (long, [70000])},
        {height: (long, [70000])},
        {subsampling: (short, [300, 1])},
        {subsampling: (short, [0, 0])},
        {subsampling: (tags["SSHORT"], [-1, 1])},
    ):
        assert undrawn(tags["old_jpeg"]((3, 3, 3), changes=changes))
    # Windows draws these two as it does the file without the tag, though not what the tables describe.
    assert rows(tags["old_jpeg"]((3, 3, 3), changes={restart: (long, [70000])})) == rows(tags["old_jpeg"]((3, 3, 3)))
    assert rows(tags["old_jpeg"]((3, 3, 3), changes={subsampling: (short, [2])}))
