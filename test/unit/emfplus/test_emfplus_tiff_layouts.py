"""TIFF layouts and tags of JPEG that are not on a sheet of scripts/emfplus_tiff_layout_fixtures.py or
scripts/emfplus_jpeg_kind_fixtures.py, because the file is large or a picture beside them is not exact.

Windows drew each of them, or nothing, as these tests say.
"""

import random
import runpy
import struct
from io import BytesIO
from pathlib import Path

import pytest
from image_rows import rows, undrawn
from PIL import Image, ImageChops

from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.light import light_level

ROOT = Path(__file__).resolve().parents[3]
BYTE, SHORT, LONG, SBYTE, UNDEFINED, SSHORT, SLONG, RATIONAL, FLOAT, IFD = 1, 3, 4, 6, 7, 8, 9, 5, 11, 13
FLOATS = 3


@pytest.fixture(scope="module")
def layouts():
    return runpy.run_path(str(ROOT / "scripts/emfplus_tiff_layout_fixtures.py"))


@pytest.fixture(scope="module")
def rules():
    return runpy.run_path(str(ROOT / "scripts/emfplus_image_rule_fixtures.py"))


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


@pytest.mark.parametrize("planes", [False, True])
@pytest.mark.parametrize("sample_format", [2, 4])
def test_colours_of_12_or_16_bits_are_plain_or_floating_point_numbers(layouts, sample_format, planes):
    for bits in (12, 16):
        for channels, first in ((3, None), (4, 1), (4, 2), (5, 1)):
            assert undrawn(
                layouts["beside"](layouts["RGB"], bits, channels, first, planes=planes, sample_format=sample_format)
            )


@pytest.mark.parametrize("planes", [False, True])
@pytest.mark.parametrize("bits", [8, 16])
def test_blue_that_is_declared_to_mean_nothing(layouts, bits, planes):
    """RGB of three samples that has an extra one: Windows draws it if that is declared to be some alpha."""
    layout, rgb = layouts["layout"], layouts["RGB"]
    assert undrawn(layout(rgb, bits, 3, extra=(0,), planes=planes))
    for alpha in (1, 2):
        assert rows(layout(rgb, bits, 3, extra=(alpha,), planes=planes)) == rows(layout(rgb, bits, 3, planes=planes))


def test_greys_of_32_bits_in_planes(layouts):
    layout, grey = layouts["layout"], layouts["GREY"]

    def lights(x, y, channels, bits):
        return [struct.unpack("<I", struct.pack("<f", (x + 11 * y + sample) / 100))[0] for sample in range(channels)]

    alone = rows(layout(grey, 32, 1, values=lights))
    for channels in range(2, 7):
        extra = (0,) * (channels - 1)
        planes = layout(grey, 32, channels, extra=extra, planes=True, values=lights)
        assert rows(planes) == alone if channels < 4 else undrawn(planes)
        assert undrawn(layout(grey, 32, channels, extra=extra, values=lights))
        assert undrawn(layout(grey, 32, channels, extra=(2, *extra[1:]), planes=True, values=lights))


@pytest.mark.parametrize("planes", [False, True])
def test_cielab_with_extra_samples(layouts, planes):
    """Not on a sheet, because its colours are not exact."""

    def lab(channels, extra):
        def values(x, y, count, bits):
            return [(x * 29 + y * 7 + sample * 50) % 256 for sample in range(count)]

        return layouts["layout"](layouts["CIELAB"], 8, channels, extra=extra, planes=planes, values=values)

    alone = rows(lab(3, ()))
    for channels in range(4, 10):
        declared = lab(channels, (2,) + (0,) * (channels - 4))
        assert rows(declared) == alone if channels < 9 else undrawn(declared)
        assert rows(lab(channels, ())) == alone if channels < 6 else undrawn(lab(channels, ()))


def jpeg(layouts, count, scans):
    """RGB, opaque alpha and extra samples in JPEG of which each scan has some, and the levels of one row."""
    blocks = [(40 * sample, 255 - 30 * sample) if sample != 3 else (255, 255) for sample in range(count)]
    strip = layouts["flat_jpeg"](blocks, scans=scans)
    page = layouts["jpeg_page"](layouts["RGB"], count, layouts["extras"](count - 3, 2), [strip])
    return page, [bytes(blocks[sample][x // 8] for sample in (2, 1, 0, 3)) for x in range(layouts["WIDTH"])]


@pytest.mark.parametrize(
    "scans",
    [
        [[0, 1, 2], [3, 4]],
        [[0, 4], [1], [2, 3]],
        [[1, 2, 3, 4], [0]],
        [[4], [3], [2], [1], [0]],
    ],
)
def test_jpeg_of_five_samples_in_any_scans(layouts, scans):
    data, pixels = jpeg(layouts, 5, scans)
    assert rows(data)[0] == b"".join(pixels)


def test_tiles_as_wide_as_the_picture_need_places_for_the_strips_of_a_plane(layouts):
    """Two tiles of 16 rows in each plane, but strips of 4 rows, of which Windows wants eight in a plane."""
    data = layouts["noise"]("few places", None)

    def tiles(places):
        entries = {
            layouts["ROWS_PER_STRIP"]: (layouts["SHORT"], [4]),
            layouts["TILE_OFFSETS"]: (layouts["LONG"], [8] * places),
            layouts["TILE_COUNTS"]: (layouts["LONG"], [64] * places),
        }
        options = {"values": data, "planes": True, "tiled": True, "size": (16, 32), "entries": entries}
        return layouts["beside"](layouts["GREY"], 8, 2, layouts["UNSPECIFIED"], **options)

    assert undrawn(tiles(4)) and undrawn(tiles(7))
    assert len(rows(tiles(8))) == 32


@pytest.mark.parametrize("missing", [0, 1])
def test_jpeg_without_a_scan_of_a_sample_is_grey_in_it(layouts, missing):
    data, pixels = jpeg(layouts, 5, [[sample for sample in range(5) if sample != missing]])
    row = bytearray(b"".join(pixels))
    row[2 - missing :: 4] = bytes([128]) * layouts["WIDTH"]
    assert rows(data)[0] == row


def refined_jpeg(levels, first, refined, restart=0):
    """A progressive file of 16 blocks whose samples have the same level in all, the last bit in scans of its own."""
    count, size = len(levels), 32
    frame = struct.pack(">BHHB", 8, size, size, count) + b"".join(bytes((name, 0x11, 0)) for name in range(count))
    table = bytes((0, 0, 0, 0, 12)) + bytes(12) + bytes(range(12))
    out = b"\xff\xd8"
    segments = [(0xDB, bytes([0] + [8] * 64)), (0xC2, frame), (0xC4, table), (0xDD, struct.pack(">H", restart))]
    for marker, content in segments:
        out += bytes((0xFF, marker)) + struct.pack(">H", len(content) + 2) + content
    for scans, tail in ((first, b"\0\0\x01"), (refined, b"\0\0\x10")):
        for scan in scans:
            header = bytes([len(scan)]) + b"".join(bytes((name, 0)) for name in scan) + tail
            out += b"\xff\xda" + struct.pack(">H", len(header) + 2) + header
            blocks = restart or 16
            for interval in range(16 // blocks):
                if interval:
                    out += bytes((0xFF, 0xD0 + interval - 1))
                bits = ""
                for block in range(blocks):
                    for name in scan:
                        value = levels[name] - 128
                        if tail[-1] == 0x10:
                            bits += str(value & 1)
                        elif block or not value >> 1:
                            bits += "0000"
                        else:
                            half = value >> 1
                            length = abs(half).bit_length()
                            bits += f"{length:04b}{half if half > 0 else half - 1 + (1 << length):0{length}b}"
                bits += "1" * (-len(bits) % 8)
                out += int(bits, 2).to_bytes(len(bits) // 8).replace(b"\xff", b"\xff\0")
    return out + b"\xff\xd9"


@pytest.mark.parametrize("restart", [0, 8])
@pytest.mark.parametrize(
    "first, refined",
    [
        ([[0, 1, 2, 3], [4]], [[0], [1, 2, 3, 4]]),
        ([[0, 1], [2, 3], [4]], [[1, 2, 3, 4], [0]]),
        ([[1, 2, 4], [0, 3]], [[0, 1, 2, 3], [4]]),
    ],
)
def test_progressive_jpeg_of_five_samples_whose_scans_have_others_together(layouts, first, refined, restart):
    square = {256: (SHORT, [32]), 257: (SHORT, [32]), layouts["ROWS_PER_STRIP"]: (SHORT, [32])}
    for levels in ([61, 200, 121, 255, 171], [60, 201, 120, 255, 170], [255, 255, 255, 255, 255]):
        strip = refined_jpeg(levels, first, refined, restart)
        data = layouts["jpeg_page"](layouts["RGB"], 5, (2, 0), [strip], square)
        assert set(rows(data)) == {bytes((levels[2], levels[1], levels[0], 255)) * 32}


def segments(jpeg):
    """The segments of a JPEG file with one scan by their markers, that of the scan with its pixels."""
    found, at = {}, 2
    while at < len(jpeg) - 2:
        marker = jpeg[at + 1]
        end = len(jpeg) - 2 if marker == 0xDA else at + 2 + int.from_bytes(jpeg[at + 2 : at + 4])
        found[marker] = found.get(marker, b"") + jpeg[at:end]
        at = end
    return found


@pytest.mark.parametrize("restart", [0, 3])
@pytest.mark.parametrize("alone", range(5))
@pytest.mark.parametrize("beside", [False, True])
def test_jpeg_of_four_samples_together_and_one_alone(layouts, alone, restart, beside):
    """As Pillow reads the two files whose scans these are, with codes of their own."""
    source, size = random.Random(alone), (40, 24)
    colors = [Image.frombytes("L", (5, 3), source.randbytes(15)).resize(size, Image.Resampling.BICUBIC) for _ in "rgb"]
    planes = [*colors, Image.new("L", size, 255), Image.new("L", size, 90)]  # Opaque, and one without a meaning.
    # Pillow takes CMYK in JPEG as inverted.
    order = [index for index in range(5) if index != alone]
    pictures = Image.merge("CMYK", [ImageChops.invert(planes[index]) for index in order]), planes[alone]
    files = [BytesIO(), BytesIO()]
    for picture, file in zip(pictures, files, strict=True):
        picture.save(file, "JPEG", optimize=True, restart_marker_blocks=restart)
    four, one = (segments(file.getvalue()) for file in files)
    frame = four[0xC0][:2] + (23).to_bytes(2) + four[0xC0][4:9] + b"\5"
    frame += b"".join(bytes((name, 0x11, 0)) for name in range(5))
    together = four[0xDA][:5] + b"".join(bytes((name, 0)) for name in order) + four[0xDA][13:]
    single = one[0xDA][:5] + bytes((alone, 0)) + one[0xDA][7:]
    tables = four[0xDB] + four[0xC4]
    strip = (b"" if beside else tables) + frame + four.get(0xDD, b"") + together + one[0xC4] + single
    tags = {256: (SHORT, [size[0]]), 257: (SHORT, [size[1]]), layouts["ROWS_PER_STRIP"]: (SHORT, [size[1]])}
    if beside:
        tags[347] = UNDEFINED, b"\xff\xd8" + tables + b"\xff\xd9"
    page = layouts["jpeg_page"](layouts["RGB"], 5, (2, 0), [b"\xff\xd8" + strip + b"\xff\xd9"], tags)
    data = b"".join(rows(page))
    read = [ImageChops.invert(band).tobytes() for band in Image.open(files[0]).split()]
    read.insert(alone, Image.open(files[1]).tobytes())
    assert [data[2::4], data[1::4], data[::4], data[3::4]] == read[:4]


@pytest.mark.parametrize("missing", ["tables", "scans"])
def test_jpeg_of_five_samples_without_tables_or_scans_draws_nothing(layouts, missing):
    strip = layouts["flat_jpeg"]([(255, 255)] * 5, scans=[[0, 1, 2, 3], [4]])
    tables, scan = strip.index(b"\xff\xc4"), strip.index(b"\xff\xda")
    strip = strip[:tables] + strip[scan:] if missing == "tables" else strip[:scan] + b"\xff\xd9"
    assert undrawn(layouts["jpeg_page"](layouts["RGB"], 5, (2, 0), [strip]))


# How many of the last samples of a row are zero: by the number of planes, and of samples after the last four.
LOST_OF_6_BITS = {2: (0, 0, 2, 1), 3: (0, 0, 0, 2), 4: (0, 1, 2, 3), 5: (0, 0, 0, 0), 6: (0, 0, 2, 1)}


@pytest.mark.parametrize(
    "space, channels, first, whole",
    [
        ("GREY", 2, 0, ()),
        ("GREY", 3, 0, ()),
        ("GREY", 2, 2, (3,)),
        ("RGB", 3, None, ()),
        ("RGB", 4, 2, ()),
        ("RGB", 5, 2, ()),
        ("RGB", 6, 2, ()),
    ],
)
def test_the_last_samples_of_rows_of_6_bits_in_planes(layouts, space, channels, first, whole):
    """Windows drew them so in rows of 1 to 12 pixels. ``whole`` are the rests that it reads to the end."""
    layout, kind, deep = layouts["layout"], layouts[space], layouts["deep_levels"]
    extra = () if first is None else (first,) + (0,) * (channels - (4 if space == "RGB" else 2))
    fewer = 1 if space == "GREY" and first == 0 else channels  # Three greys of 8 bits are not opened.
    for width in range(1, 13):
        rest = width % 4
        lost = 0 if rest in whole else LOST_OF_6_BITS[channels][rest]

        def spread(x, y, _, bits, width=width, rest=rest, lost=lost):
            numbers = [0] * channels if x >= width - lost else deep(x, y, channels, 6)
            if channels == 5 and rest == 3 and x == width - 1:
                before = deep(x - 1, y, channels, 6)
                numbers = [0 if low & 3 else number for low, number in zip(before, numbers, strict=True)]
            return [round(number * 255 / 63) for number in numbers[:fewer]]

        size = width, layouts["HEIGHT"]
        few = layout(kind, 6, channels, values=lambda x, y, n, _: deep(x, y, n, 6), extra=extra, planes=True, size=size)
        expected = layout(kind, 8, fewer, values=spread, extra=extra if fewer > 1 else (), planes=fewer > 1, size=size)
        assert rows(few) == rows(expected), width


@pytest.mark.parametrize("bits", [5, 6, 7, 12])
def test_few_bits_in_planes_of_tiles(layouts, bits):
    """Windows draws them whole, also those of 6 bits, whose last ones in a row it changes in strips."""
    layout, space = layouts["layout"], {name: layouts[name] for name in ("GREY", "RGB", "PALETTE")}

    def plain(kind, channels, **options):
        wide = layout(kind, bits, channels, size=(layouts["TILE"], layouts["HEIGHT"]), **options)
        return [row[: 4 * layouts["WIDTH"]] for row in rows(wide)]

    for kind, channels, extra in ((space["GREY"], 2, (0,)), (space["RGB"], 3, ()), (space["RGB"], 4, (2,))):
        options = {"extra": extra, "planes": True}
        assert rows(layout(kind, bits, channels, tiled=True, **options)) == plain(kind, channels, **options)


@pytest.mark.parametrize("bits", [5, 6, 7, 8, 12, 16])
@pytest.mark.parametrize("planes", [False, True])
@pytest.mark.parametrize("channels, first", [(2, None), (2, 1), (2, 2), (3, 2), (4, 1), (4, 2), (5, 0)])
def test_greys_with_alpha_in_tiles(layouts, bits, planes, channels, first):
    """Windows drew them where the picture is as wide as its tiles, and of other widths none."""
    layout, grey, tile = layouts["layout"], layouts["GREY"], layouts["TILE"]
    extra = () if first is None else (first,) + (0,) * (channels - 2)
    if (channels, bits) == (3, 8) or channels > 2 and not planes and bits not in (8, 16):
        return  # Not opened in strips, either.
    options = {"extra": extra, "planes": planes}
    for size in ((11, 8), (20, 18), (32, 16), (5, 18), (33, 5)):
        assert undrawn(layout(grey, bits, channels, tiled=True, size=size, **options))
    for height in (8, tile):
        options["size"] = tile, height
        assert rows(layout(grey, bits, channels, tiled=True, **options)) == rows(
            layout(grey, bits, channels, **options)
        )


@pytest.mark.parametrize("extra", [(), (1,), (2,)])
def test_greys_with_alpha_in_jpeg_tiles_of_another_width(layouts, extra):
    tile = layouts["flat_jpeg"]([[40, 200], [90, 160]], (16, 16))
    size = {layouts["TILE_WIDTH"]: (SHORT, [16]), layouts["TILE_LENGTH"]: (SHORT, [16])}
    assert undrawn(layouts["jpeg_page"](layouts["GREY"], 2, extra, [tile], size))


def tiles_of(layouts, height, in_strip, **options):
    """RGB in tiles of 16x16 as wide as the picture, with so many rows in a strip, and all its rows from strips."""
    entries = {layouts["ROWS_PER_STRIP"]: in_strip and (LONG, [in_strip])}
    options = {"size": (16, height)} | options
    tiled = layouts["layout"](layouts["RGB"], 8, 3, tiled=True, entries=entries, **options)
    return tiled, rows(layouts["layout"](layouts["RGB"], 8, 3, **options))


BLACK_ROW = bytes((0, 0, 0, 255)) * 16


@pytest.mark.parametrize("in_strip", [None, 32, 70000])
def test_tiles_as_wide_as_the_picture_have_the_rows_of_a_strip(layouts, in_strip):
    """Windows drew nothing but black where a tile without compression has fewer rows than that, and those that a
    deflated one has."""
    for height in (8, 16):
        tiled, whole = tiles_of(layouts, height, in_strip)
        assert rows(tiled) == whole
    for height in (20, 32):
        tiled, _ = tiles_of(layouts, height, in_strip)
        assert set(rows(tiled)) == {BLACK_ROW}
        tiled, whole = tiles_of(layouts, height, in_strip, compression=layouts["DEFLATE"], pack=layouts["stored"])
        assert rows(tiled) == whole[:16] + [BLACK_ROW] * (height - 16)


def test_the_last_tile_needs_the_rows_that_are_left(layouts):
    tiled, whole = tiles_of(layouts, 32, 20)
    # The second tile begins with the row 16 of the picture.
    assert rows(tiled) == [BLACK_ROW] * 20 + whole[16:28]


@pytest.mark.parametrize("in_strip", [4, 8])
def test_tiles_as_wide_as_the_picture_are_too_few_for_short_strips(layouts, in_strip):
    assert undrawn(tiles_of(layouts, 16, in_strip)[0])


@pytest.mark.parametrize("bits", [3, 5, 8, 16])
def test_greys_of_few_bits_need_the_places_of_the_first_plane_only(layouts, bits):
    """Two places for two strips in each of two planes. Windows drew those of 3 bits, and none of more."""
    options = {"extra": (2,), "planes": True, "values": layouts["levels"], "size": (16, 16)}
    entries = {layouts["ROWS_PER_STRIP"]: (SHORT, [8])}
    tiled = layouts["layout"](layouts["GREY"], bits, 2, tiled=True, entries=entries, **options)
    if bits > 3:
        assert undrawn(tiled)
        return
    whole = rows(layouts["layout"](layouts["GREY"], bits, 2, **options))
    assert rows(tiled)[:8] == whole[:8]
    # The second place is that of the other plane's tile here.
    other = layouts["layout"](
        layouts["GREY"], bits, 2, **options | {"values": lambda *at: layouts["levels"](*at)[::-1]}
    )
    assert rows(tiled)[8:] == rows(other)[:8]


def test_planes_of_tiles_without_the_rows_of_a_strip_are_all_the_first(layouts):
    """So Windows drew RGB as greys, but not where the tiles are narrower than the picture."""
    for height in (8, 16):
        tiled, whole = tiles_of(layouts, height, None, planes=True)
        assert rows(tiled) == [b"".join(row[at + 2 : at + 3] * 3 + b"\xff" for at in range(0, 64, 4)) for row in whole]
        assert rows(tiles_of(layouts, height, 16, planes=True)[0]) == whole
    tiled, whole = tiles_of(layouts, 18, None, planes=True, size=(20, 18))
    assert rows(tiled) == whole


@pytest.mark.parametrize("bits", [2, 3])
def test_greys_of_2_or_3_bits_beside_others_without_a_meaning_in_tiles(layouts, bits):
    layout, plain = layouts["layout"], {"extra": (0,), "planes": True}
    assert rows(layout(layouts["GREY"], bits, 2, tiled=True, **plain)) == rows(
        layout(layouts["GREY"], bits, 2, **plain)
    )


def test_half_a_step_of_light():
    """Windows drew 98 of the 8192 steps with a half as the lower one, but not 127.5."""
    for step in (1, 127, 128, 254, 1023):
        assert light_level((step + 0.5) / 8192, 8192) == light_level((step + (step == 127)) / 8192, 8192)
    assert light_level(127.5 / 8192, 8192) > light_level(127 / 8192, 8192)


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
