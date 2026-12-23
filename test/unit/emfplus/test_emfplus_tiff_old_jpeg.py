"""JPEG of the old kind in TIFF beyond the sheets of scripts/emfplus_old_jpeg_fixtures.py: pictures that are others on
Windows, as told above ``REBUILT_JPEG``, and more of what its decoder loses by reading ahead."""

import runpy
from pathlib import Path

import pytest
from image_rows import rows, undrawn

from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.tiff_old_jpeg import REBUILT_JPEG
from pillow_wmf.gdi import UnsupportedOperation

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


def test_a_picture_too_wide_to_repeat_its_chroma(files):
    """Its chroma is blended, for want of a header with twice its columns."""
    narrow, wide = (files["drawn"](sampling=(2, 1), size=(width, 8)) for width in (32750, 32752))
    assert approximation(narrow) is None
    assert approximation(wide) == REBUILT_JPEG


def test_samples_that_windows_does_not_draw(files):
    drawn, planar, short = files["drawn"], files["PLANAR"], files["SHORT"]
    for sampling in ((3, 1), (1, 3)):
        assert undrawn(drawn(sampling=sampling))
    for kind in ("RGB", "YCBCR"):
        for changes in ({}, {files["EXTRA_SAMPLES"]: (short, [2])}):
            assert undrawn(drawn(4, components=files["GREY_TABLES"] * 4, kind=files[kind], changes=changes))
    assert undrawn(drawn(changes={planar: (short, [2])}))
    assert rows(drawn(1, changes={planar: (short, [2])})) == rows(drawn(1))


def test_what_libjpeg_does_not_read_is_refused(files):
    """Windows draws units of 18 blocks. It draws no picture larger than JPEG can be, but these are smaller."""
    entropy, units = files["entropy"], files["drawing"](1)
    large = [
        files["old_jpeg"]([entropy(units[0])], files["GREY_TABLES"], size=size) for size in ((65501, 8), (8, 65501))
    ]
    for data in (files["drawn"](sampling=(4, 4)), *large):
        with pytest.raises(UnsupportedOperation, match="JPEG of the old kind in TIFF"):
            load_image(Bitmap.from_file(data))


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
