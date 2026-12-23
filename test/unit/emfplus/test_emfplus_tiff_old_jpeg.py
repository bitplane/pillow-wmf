"""JPEG of the old kind in TIFF beyond the sheets of scripts/emfplus_old_jpeg_fixtures.py: pictures that are others on
Windows, as told above ``REBUILT_JPEG``, and more of what its decoder loses by reading ahead."""

import io
import runpy
from pathlib import Path

import pytest
from image_rows import rows, undrawn
from PIL import Image

from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.tiff_old_jpeg import REBUILT_JPEG

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def files():
    return runpy.run_path(str(ROOT / "scripts/emfplus_old_jpeg_fixtures.py"))


def approximation(data):
    return load_image(Bitmap.from_file(data)).approximation


@pytest.mark.parametrize("samples", [1, 3])
def test_a_first_strip_that_windows_does_not_find(files, samples):
    tables, directory, values = files["TABLES"], files["DIRECTORY"], files["VALUES"]
    drawn = files["drawn"]
    plain = drawn(samples)
    assert approximation(plain) is None
    for order in ([tables, 0, directory, values], [directory, values, tables, 0]):
        elsewhere = drawn(samples, order=order)
        assert rows(elsewhere) == rows(plain)
        assert approximation(elsewhere) == REBUILT_JPEG


def test_intervals_that_do_not_go_on_from_strip_to_strip(files):
    old_jpeg, entropy, markers = files["old_jpeg"], files["entropy"], files["MARKERS"]
    units = files["drawing"](3)
    strips = files["apart"](units)
    plain = rows(old_jpeg(strips, rows=8))
    for number in (0, 7):  # Without the marker that is due, or with another one.
        marked = [strips[0], *(markers[number] + data for data in strips[1:])]
        for data in (strips, marked):
            assert rows(old_jpeg(data, rows=8, restart=3)) == plain
            assert approximation(old_jpeg(data, rows=8, restart=3)) == REBUILT_JPEG
    alone = zip(units, (8, 8, 4), strict=True)
    anew = [old_jpeg([entropy(row, 2)], size=(24, height), restart=2) for row, height in alone]
    together = old_jpeg([entropy(row, 2) for row in units], rows=8, restart=2)
    assert rows(together) == [row for data in anew for row in rows(data)]
    assert approximation(together) == REBUILT_JPEG


def lost_blocks(data):
    """The rows of blocks of a grey picture, with an x for each block that is flat, as none of the drawing is."""
    lines, block = rows(data), 8 * 4
    return [
        "".join(
            "x" if {line[x : x + block] for line in lines[y : y + 8]} == {lines[y][x : x + 4] * 8} else "."
            for x in range(0, len(lines[0]), block)
        )
        for y in range(0, len(lines), 8)
    ]


@pytest.mark.parametrize(
    "restart, spare, expected",
    [
        # A decoder that has read as far as the marker of the next strip finds no data in the first interval there.
        (3, 0, "... xxx ... xxx ..."),
        (3, 1, "... ... xxx ... xxx"),
        (3, 2, "... ... ... ... ..."),
        (1, 0, "... x.. ... x.. x.."),
        (1, 2, "... x.. ... x.. x.."),
        (1, 3, "... ... ... ... ..."),
    ],
)
def test_bytes_left_over_before_the_marker_of_the_next_strip(files, restart, spare, expected):
    units = files["drawing"](1, size=(24, 40))
    strips = files["counted"](units, restart, spare)
    data = files["old_jpeg"](strips, files["GREY_TABLES"], size=(24, 40), rows=8, restart=restart)
    assert lost_blocks(data) == expected.split()
    assert approximation(data) is None


@pytest.mark.parametrize(
    "spare, expected",
    [(0, "... xxx xxx xxx xxx"), (1, "... ... xxx xxx xxx"), (2, "... ... ... ... ...")],
)
def test_bytes_left_over_before_the_end_of_an_image(files, spare, expected):
    """A decoder that has read as far as that finds no more data in any strip."""
    strips = [data + bytes(spare) + files["END"] for data in files["apart"](files["drawing"](1, size=(24, 40)))]
    data = files["old_jpeg"](strips, files["GREY_TABLES"], size=(24, 40), rows=8)
    assert lost_blocks(data) == expected.split()
    assert approximation(data) is None


def test_the_directory_ends_the_data_of_the_first_strip(files):
    strips = files["apart"](files["drawing"](1))
    order = [0, files["DIRECTORY"], files["VALUES"], files["TABLES"], 1, 2]
    for spare, expected in ((0, ["...", "xxx", "xxx"]), (4, ["..."] * 3)):
        data = files["old_jpeg"](files["spared"](strips, spare), files["GREY_TABLES"], rows=8, order=order)
        assert lost_blocks(data) == expected
        assert approximation(data) is None


def test_reading_ahead_where_windows_was_not_seen(files):
    """The tags' picture, where the marker that is met is neither of those, or the codes lead nowhere."""
    first, *others = files["apart"](files["drawing"](1))
    for strip in (first + files["MARKERS"][0], first + b"\xff\xda", b"\xbb" * 8 + files["END"]):
        data = files["old_jpeg"]([strip, *others], files["GREY_TABLES"], rows=8)
        assert lost_blocks(data)[1:] == ["...", "..."]
        assert approximation(data) == REBUILT_JPEG


def test_an_end_of_an_image_with_tables_whose_zeros_are_a_level(files):
    """Without data these give another block than a grey one."""
    photograph, halves, marker = files["photograph"], files["halves"], files["END"]
    options = {"files": files["CODED_FILES"], "sampling": (2, 2), "rows": 16}
    plain = photograph("restart", cut=halves(), **options)
    ended = photograph("restart", cut=lambda data: [strip + marker for strip in halves()(data)], **options)
    assert approximation(plain) is None
    assert rows(ended) == rows(plain)
    assert approximation(ended) == REBUILT_JPEG


@pytest.mark.parametrize(
    "each, drawn_rows",
    [(12, (0, 1, 2, 4, 5)), (5, (0, 1, 3, 4, 6))],
)
def test_strips_that_begin_inside_a_row_of_blocks(files, each, drawn_rows):
    """A row of blocks is in the strip where it begins, and is the first of that strip, as Windows drew these."""
    old_jpeg, entropy, whole = files["old_jpeg"], files["entropy"], files["whole"]
    grey, size = files["GREY_TABLES"], (24, 40)
    units = files["drawing"](1, size=(24, 64))
    in_strip = -(-each // 8)
    strips = [entropy(whole(units[at : at + in_strip])) for at in range(0, 8, in_strip)]
    data = old_jpeg(strips, grey, size=size, rows=each)
    assert rows(data) == rows(old_jpeg([entropy(whole([units[at] for at in drawn_rows]))], grey, size=size))
    assert approximation(data) is None


def test_several_tiles(files):
    """Windows draws the last over the whole picture, or nothing but black."""
    entropy, whole, drawing = files["entropy"], files["whole"], files["drawing"]
    offsets, counts = files["TILE_OFFSETS"], files["TILE_COUNTS"]
    strips = {files[tag]: None for tag in ("STRIP_OFFSETS", "STRIP_COUNTS", "ROWS_PER_STRIP")}
    first, second = entropy(whole(drawing(1, size=(16, 16)))), entropy(whole(drawing(1, size=(16, 32))[2:]))
    sizes = {files["TILE_WIDTH"]: (files["SHORT"], [16]), files["TILE_LENGTH"]: (files["SHORT"], [16])}
    one = rows(files["tiled"]((16, 16), (16, 16), first, components=files["GREY_TABLES"]))
    other = rows(files["tiled"]((16, 16), (16, 16), second, components=files["GREY_TABLES"]))
    for size, tiles, expected in (
        ((16, 20), [first, second], one + other[:4]),
        ((24, 16), [first, second], [left + right[: 4 * 8] for left, right in zip(one, other, strict=True)]),
    ):
        changes = strips | sizes
        changes |= {offsets: (files["LONG"], [0, 0]), counts: (files["LONG"], list(map(len, tiles)))}
        data = files["old_jpeg"](tiles, files["GREY_TABLES"], size=size, changes=changes)
        assert rows(data) == expected
        assert approximation(data) == REBUILT_JPEG


@pytest.mark.parametrize("sampling", [(1, 1), (2, 1)])
@pytest.mark.parametrize("tile", [(32, 32), (4096, 16), (65504, 16), (32, 65488)])
def test_a_tile_wider_than_the_picture(files, sampling, tile):
    """Its rows of blocks are read as if they were no longer than those of the picture, as Windows drew these."""
    entropy, whole, size = files["entropy"], files["whole"], (16, 16)
    data = entropy(whole(files["drawing"](3, sampling, (tile[0], 16))[:4]))
    drawn = files["tiled"](size, tile, data, sampling=sampling)
    assert rows(drawn) == rows(files["old_jpeg"]([data], sampling=sampling, size=size))
    assert approximation(drawn) is None


def test_tiles_wider_than_a_jpeg_image(files):
    """Windows draws several tiles as something else, and these are wider than what libjpeg reads."""
    entropy, whole, drawing = files["entropy"], files["whole"], files["drawing"]
    long, size = files["LONG"], (24, 32)
    units = [row + [[(0, 0)]] * (8192 - len(row)) for row in drawing(1, size=size)]
    tiles = [entropy(whole(units[at : at + 2])) for at in (0, 2)]
    changes = {files[tag]: None for tag in ("STRIP_OFFSETS", "STRIP_COUNTS", "ROWS_PER_STRIP")}
    changes |= {files["TILE_WIDTH"]: (long, [65536]), files["TILE_LENGTH"]: (long, [16])}
    changes |= {files["TILE_OFFSETS"]: (long, [0, 0]), files["TILE_COUNTS"]: (long, list(map(len, tiles)))}
    data = files["old_jpeg"](tiles, files["GREY_TABLES"], size=size, changes=changes)
    assert rows(data) == rows(files["drawn"](1, size=size))
    assert approximation(data) == REBUILT_JPEG


def damaged_block(files, bits):
    """A picture of three blocks, of which the second has ``bits`` in its codes and the third follows them."""
    before = files["code"](40) + files["code"](0)
    digits = before + bits + files["code"](-90) + files["code"](0)
    digits += "1" * (-len(digits) % 8)
    data = int(digits, 2).to_bytes(len(digits) // 8).replace(b"\xff", b"\xff\0")
    picture = files["old_jpeg"]([data], files["GREY_TABLES"], size=(24, 8))
    return [rows(picture)[0][at] for at in (0, 32, 64)]


def test_bits_that_are_no_code(files):
    """Windows' decoder passes 32 of them, and takes them for an unchanged level or the end of a block. Libjpeg passes
    17."""
    none, code = "1111" + "0" * 28, files["code"]
    whole = damaged_block(files, code(16) + code(0))
    assert len(set(whole)) == 3
    assert damaged_block(files, code(16) + none) == whole
    first, second, third = damaged_block(files, none + code(0))
    assert first == second == whole[0] and third == whole[2] - 16


def test_restart_markers_that_are_not_there_or_not_due(files):
    """As libjpeg finds its way after them."""
    size, stream = (64, 40), io.BytesIO()
    levels = bytes((x * 5 + y * 3 + x * y) % 256 for y in range(size[1]) for x in range(size[0]))
    Image.frombytes("L", size, levels).save(stream, "JPEG", restart_marker_blocks=2)
    jpeg, markers = stream.getvalue(), files["MARKERS"]
    *_, data = files["jpeg_parts"](jpeg)
    before = jpeg[: jpeg.index(data)]
    first, second, third = (data.index(marker) for marker in markers[:3])
    seen = set()
    for damaged in (
        data,
        data[:second],
        data[:first] + data[second:],
        data[:first] + data[third:],
        data[:first] + data[data.index(markers[5]) :],
        data[:first] + markers[0] + data[first:],
        data[:first] + markers[2] + data[first + 2 :],
        data[:first] + markers[4] + data[first + 2 :],
        data[:first] + markers[7] + data[first + 2 :],
        data.replace(markers[0], b""),
        data.replace(markers[0], b"").replace(markers[1], markers[2]),
    ):
        with Image.open(io.BytesIO(before + damaged + files["END"])) as image:
            expected = image.convert("RGBA").tobytes()
        together = {"x": before + damaged + files["END"]}
        assert b"".join(rows(files["photograph"]("x", files=together, sampling=None, size=size, restart=2))) == expected
        seen.add(expected)
    assert len(seen) > 6


def test_damaged_tables(files):
    """Of more codes than their lengths allow, and of levels that JPEG doesn't have."""
    levels, slopes = files["HUFFMAN"]
    for lengths, symbols in ((b"\3" + levels[1:16], levels[16:]), (levels[:16], levels[16:-1] + b"\x10")):
        damaged = lengths + symbols.ljust(sum(lengths), b"\0")
        tables = files["STEPS"], files["OTHER_STEPS"], damaged, levels, slopes, slopes
        assert undrawn(files["drawn"](tables=tables))


def test_samples_that_windows_does_not_draw(files):
    drawn, planar, short = files["drawn"], files["PLANAR"], files["SHORT"]
    for sampling in ((3, 1), (1, 3)):
        assert undrawn(drawn(sampling=sampling))
    for kind in ("RGB", "YCBCR"):
        for changes in ({}, {files["EXTRA_SAMPLES"]: (short, [2])}):
            assert undrawn(drawn(4, components=files["GREY_TABLES"] * 4, kind=files[kind], changes=changes))
    assert undrawn(drawn(changes={planar: (short, [2])}))
    assert rows(drawn(1, changes={planar: (short, [2])})) == rows(drawn(1))


def test_inks(files):
    """Windows drew these too, in colours of its own."""
    data = files["drawn"](4, components=files["GREY_TABLES"] * 4, kind=5)
    assert "CMYK" in approximation(data)
    levels = [sum(row[at] for row in rows(data) for at in range(0, len(row), 4)) for data in (data, files["drawn"](1))]
    assert levels[0] < levels[1]  # More ink is darker.


def test_a_strip_for_each_row(files):
    """These are more than the values that are read of most tags. A strip has the rows of blocks that begin in it."""
    old_jpeg, grey = files["old_jpeg"], files["GREY_TABLES"]
    strips = files["apart"](files["drawing"](1, size=(24, 64)))
    data = old_jpeg([strips[at % 8] for at in range(1200)], grey, size=(24, 1200), rows=1)
    assert rows(data) == rows(old_jpeg(strips[:1], grey, size=(24, 8))) * 150
    assert approximation(data) is None
