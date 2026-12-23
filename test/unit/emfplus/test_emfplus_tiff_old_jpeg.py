"""JPEG of the old kind in TIFF whose picture is another on Windows, so that no sheet of
scripts/emfplus_old_jpeg_fixtures.py can show it. What Windows drew instead is above ``REBUILT_JPEG``."""

import runpy
from pathlib import Path

import pytest
from image_rows import rows, undrawn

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


def test_short_intervals_that_go_on_from_strip_to_strip(files):
    """Windows drew this but for the first blocks of three strips, which it left grey."""
    old_jpeg, entropy, markers, grey = files["old_jpeg"], files["entropy"], files["MARKERS"], files["GREY_TABLES"]
    units = files["whole"](files["drawing"](1, size=(24, 40)))
    pieces = [markers[(at - 1) % 8] + entropy([unit]) for at, unit in enumerate(units)]
    strips = [b"".join(pieces[at : at + 3]) for at in range(0, 15, 3)]
    strips[0] = strips[0].removeprefix(markers[7])
    data = old_jpeg(strips, grey, size=(24, 40), rows=8, restart=1)
    assert rows(data) == rows(old_jpeg([entropy(units)], grey, size=(24, 40)))
    assert approximation(data) == REBUILT_JPEG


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
    assert approximation(data) == REBUILT_JPEG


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


def test_more_blocks_in_a_unit_than_jpeg_has(files):
    """Windows draws these 18, which libjpeg does not read."""
    assert undrawn(files["drawn"](sampling=(4, 4)))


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
    assert approximation(data) == REBUILT_JPEG
