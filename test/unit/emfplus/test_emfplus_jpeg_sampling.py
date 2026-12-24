"""JPEG with more blocks together than libjpeg takes, or in TIFF with other tags, beyond the sheets of
scripts/emfplus_jpeg_sampling_fixtures.py.

Windows drew the files of TIFF here, or nothing, as these tests say. Its picture of them is not a sheet of its own, as
other files beside them are not exact.
"""

import random
import re
import runpy
import struct
from contextlib import suppress
from itertools import batched, chain, product
from pathlib import Path
from unittest.mock import patch

import pytest
from image_rows import rows, undrawn

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emfplus import tiff_pixels
from pillow_wmf.emfplus.decoding import decoded, open_image
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.jpeg_blocks import reduced_samples, with_samples, with_scans_apart
from pillow_wmf.emfplus.jpeg_files import first_sample, parts_of, samples_of, samplings
from pillow_wmf.emfplus.pixels import UnreadableImage
from pillow_wmf.emfplus.tiff_old_jpeg import _picture
from pillow_wmf.gdi import UnsupportedOperation

ROOT = Path(__file__).resolve().parents[3]
QUARTERS, HALVES, FULL = (((factor, factor), (1, 1), (1, 1)) for factor in (4, 2, 1))
ALL, ALONE = ((0, 1, 2),), ((0,), (1,), (2,))
GREY, RGB, SEPARATED, YCBCR = 1, 2, 5, 6
SMALL = 24, 16


@pytest.fixture(scope="module")
def files():
    return runpy.run_path(str(ROOT / "scripts/emfplus_jpeg_sampling_fixtures.py"))


def adobe(jpeg, transform):
    return jpeg[:2] + b"\xff\xee\0\x0eAdobe" + struct.pack(">HHHB", 100, 0, 0, transform) + jpeg[2:]


@pytest.mark.parametrize("size", [(8, 8), (33, 9), (40, 20), (65, 70)])
@pytest.mark.parametrize("refined", [None, ALL])
def test_the_blocks_of_a_scan_can_be_taken_apart(files, size, refined):
    """The same drawing has another file with scans of their own, which libjpeg reads as it is."""
    jpeg = files["jpeg"]
    scans = ALL, ((0,), (1, 2)), ((0, 1), (2,))
    for sampling in (QUARTERS, ((2, 2),) * 3, ((4, 3), (1, 1), (2, 1)), ((1, 1), (4, 4), (2, 2)), HALVES):
        apart = samples_of(jpeg(sampling, ALONE, size, refined=refined and ALONE), converted=False)
        assert apart.size == size
        for scan, restart in product(scans, (0, 1, 3)):
            together = jpeg(sampling, scan, size, refined=refined, restart=restart)
            assert samples_of(with_scans_apart(together), converted=False).tobytes() == apart.tobytes()


def test_only_scans_of_too_many_blocks_are_taken_apart(files):
    for sampling, scans in ((HALVES, ALL), (QUARTERS, ALONE), (((4, 2), (1, 1), (1, 1)), ALL)):
        assert with_scans_apart(files["jpeg"](sampling, scans)) == files["jpeg"](sampling, scans)


@pytest.mark.parametrize("refined", [None, ALL])
def test_some_samples_of_a_file(files, refined):
    planes = samples_of(files["jpeg"](QUARTERS, ALONE), converted=False).split()
    data = files["jpeg"](refined=refined)
    for chosen in ((0,), (0, 1), (0, 2), (0, 1, 2)):
        seen = samples_of(with_samples(data, chosen), converted=False).split()[: len(chosen)]
        assert [plane.tobytes() for plane in seen] == [planes[sample].tobytes() for sample in chosen]


def in_colour(level, blue, red):
    blue, red = blue - 128, red - 128
    parts = 91881 * red, -22554 * blue - 46802 * red, 116130 * blue
    return [min(max(level + (part + 0x8000 >> 16), 0), 255) for part in parts]


@pytest.mark.parametrize("sampling", [(2, 1), (1, 2), (2, 2)])
@pytest.mark.parametrize("size", [(1, 1), (5, 20), (40, 1), (37, 19), (65, 70)])
def test_reduced_samples_of_a_jpeg_file_in_tiff_are_repeated(files, sampling, size):
    pointed, (across, down) = files["pointed"], sampling
    for restart in (0, 1, 3):
        data = files["jpeg"](files["by"](*sampling), size=size, restart=restart)
        # Each in a file of its own, where there is nothing to blend.
        planes = [samples_of(with_samples(data, (sample,)), converted=False) for sample in range(3)]
        assert [plane.size for plane in planes[1:]] == [(-(-size[0] // across), -(-size[1] // down))] * 2
        assert [plane.tobytes() for plane in reduced_samples(data)] == [plane.tobytes() for plane in planes[1:]]
        level, blue, red = (plane.load() for plane in planes)
        for kind, colour in ((YCBCR, in_colour), (RGB, lambda *samples: samples)):
            expected = [
                bytes(
                    chain.from_iterable(
                        (*reversed(colour(level[x, y], blue[at], red[at])), 255)
                        for x in range(size[0])
                        for at in ((x // across, y // down),)
                    )
                )
                for y in range(size[1])
            ]
            assert rows(pointed(data, kind, size=size)) == expected


@pytest.mark.parametrize("sampling", [(2, 1), (1, 2), (2, 2)])
def test_reduced_inks_of_a_jpeg_file_in_tiff(files, sampling):
    """Windows repeats them, too, in colours of its own."""
    data = files["jpeg"]((sampling, *((1, 1),) * 3), ((0, 1, 2, 3),), size=(37, 19))
    planes = [samples_of(with_samples(data, (sample,)), converted=False) for sample in range(4)]
    assert first_sample(data).tobytes() == planes[0].tobytes()
    assert [plane.tobytes() for plane in reduced_samples(data)] == [plane.tobytes() for plane in planes[1:]]
    seen = {}
    for transform in (None, 0, 2):
        file = data if transform is None else adobe(data, transform)
        seen[transform] = rows(files["pointed"](file, SEPARATED, 4, size=(37, 19)))
    assert seen[None] == seen[0] != seen[2]


@pytest.mark.parametrize("samples", [3, 4])
@pytest.mark.parametrize("ycbcr", [False, True])
def test_samples_come_to_the_same_colours_as_in_libjpeg(files, samples, ycbcr):
    data = files["jpeg"](((1, 1),) * samples, (tuple(range(samples)),), (65, 70))
    planes = [samples_of(with_samples(data, (sample,)), converted=False) for sample in range(samples)]
    image = _picture(planes, (65, 70), (1, 1), ycbcr=ycbcr)
    transform = 0 if not ycbcr else 1 if samples == 3 else 2
    assert image.tobytes() == decoded(open_image(adobe(data, transform), "JPEG")).tobytes()


def test_the_tags_say_what_the_samples_of_a_jpeg_file_mean(files):
    pointed, jpeg = files["pointed"], files["jpeg"]
    for sampling in (FULL, QUARTERS):
        for kind in (YCBCR, RGB):
            plain = rows(pointed(jpeg(sampling), kind))
            for transform in (0, 1):
                assert rows(pointed(adobe(jpeg(sampling), transform), kind)) == plain
        assert rows(pointed(jpeg(sampling), RGB)) != rows(pointed(jpeg(sampling), YCBCR))
    # On its own, the file says it.
    assert rows(adobe(jpeg(FULL), 0)) == rows(pointed(jpeg(FULL), RGB))


def test_a_jpeg_file_with_other_samples_than_its_tags(files):
    pointed, jpeg = files["pointed"], files["jpeg"]
    grey = jpeg(((1, 1),), ((0,),))
    assert undrawn(pointed(jpeg(FULL), GREY))
    assert undrawn(pointed(grey, RGB))
    for data, kind, samples in ((grey, YCBCR, 3), (jpeg(FULL), GREY, 1), (jpeg(FULL), YCBCR, 1)):
        assert undrawn(pointed(data, kind, samples))
    assert rows(pointed(grey, GREY, 1)) == rows(grey)


@pytest.mark.parametrize("sampling", [(3, 1), (1, 3), (3, 2), (4, 1), (1, 4)])
def test_other_samplings_of_a_jpeg_file_in_tiff(files, sampling):
    data = files["jpeg"](files["by"](*sampling))
    if 3 in sampling:
        assert undrawn(files["pointed"](data))
    else:
        assert rows(files["pointed"](data)) == rows(data)


@pytest.mark.parametrize("sampling", [(2, 2), (4, 4), (3, 1)])
def test_greys_with_more_blocks_together_than_one(files, sampling):
    """A scan of a single sample has its blocks one by one, whatever its sampling."""
    strip, jpeg = files["strip"], files["jpeg"]
    plain = rows(strip(jpeg(((1, 1),), ((0,),)), GREY, 1))
    assert rows(strip(jpeg((sampling,), ((0,),)), GREY, 1)) == plain


@pytest.mark.parametrize("factor", [2, 4])
def test_samples_beside_the_colours(files, factor):
    strip, jpeg = files["strip"], files["jpeg"]

    def samples(kind, extra, *scans):
        count = sum(map(len, scans))
        sampling = ((factor, factor), *((1, 1),) * (count - 1))
        image = b"".join(rows(strip(jpeg(sampling, scans), kind, count, extra=extra)))
        return [image[at::4] for at in range(4)]

    *colours, opaque = samples(RGB, (), (0, 1, 2))
    *beside, alpha = samples(RGB, (1,), (0, 1, 2, 3))
    assert beside == colours and alpha != opaque
    for scans in (((0, 1, 2), (3, 4)), ((0, 4), (1, 2, 3)), ((0,), (1, 2, 3, 4))):
        assert samples(RGB, (1, 0), *scans) == [*colours, alpha]
    grey = b"".join(rows(strip(jpeg(((1, 1),), ((0,),)), GREY, 1)))[::4]
    *greys, alpha = samples(GREY, (1,), (0, 1))
    assert greys == [grey] * 3 and alpha != opaque


def test_strips_of_other_samplings(files):
    """The tag of the subsampling counts as little as the first strip."""
    jpeg, strip = files["jpeg"], files["strip"]
    parts = [jpeg(HALVES, size=(40, 16)), jpeg(size=(40, 4))]
    apart = [rows(strip(part, size=(40, height))) for part, height in zip(parts, (16, 4), strict=True)]
    entries = {files["WIDTH_TAG"]: (3, [40]), files["HEIGHT_TAG"]: (3, [20]), files["ROWS_PER_STRIP"]: (3, [16])}
    data = files["tiff"]([files["page"](3, 8, YCBCR, compression=7, strips=parts, entries=entries)])
    assert rows(data) == apart[0] + apart[1]


@pytest.mark.parametrize("size", [(1, 1), (2, 3), (7, 16), (24, 35)])
def test_colours_of_half_the_height_are_blended(files, size):
    """The sheet emfplus-images-jpeg-ratios has the same from Windows. libjpeg rounds by rows instead."""
    strip, jpeg, (width, height) = files["strip"], files["jpeg"], size
    data = jpeg(files["by"](1, 2), size=size)
    level, *others = (samples_of(with_samples(data, (sample,)), converted=False) for sample in range(3))
    planes = [list(level.tobytes())]
    for plane in others:
        found = plane.load()
        planes.append([])
        for y, x in product(range(height), range(width)):
            beside = min(max(y // 2 + (1 if y % 2 else -1), 0), plane.height - 1)
            planes[-1].append(3 * found[x, y // 2] + found[x, beside] + 1 + x % 2 >> 2)
    for kind, colour in ((YCBCR, in_colour), (RGB, lambda *samples: samples)):
        expected = bytes(chain.from_iterable((*reversed(colour(*pixel)), 255) for pixel in zip(*planes, strict=True)))
        for scans, refined in ((ALL, None), (ALONE, None), (ALL, ALL)):
            file = jpeg(files["by"](1, 2), scans, size, refined=refined)
            assert b"".join(rows(strip(file, kind, size=size))) == expected


def test_strips_of_another_size(files):
    """As libtiff takes them: a last strip may have more rows, and none is decoded at a size that it only declares."""
    strip, jpeg, tall = files["strip"], files["jpeg"], files["by"](1, 2)
    for kind in (YCBCR, RGB):
        assert (
            rows(strip(jpeg(tall, size=(24, 40)), kind, size=(24, 16)))
            == rows(strip(jpeg(tall, size=(24, 40)), kind, size=(24, 40)))[:16]
        )
        data = bytearray(jpeg(tall, size=(24, 16)))
        frame = data.index(b"\xff\xc0") + 5
        data[frame : frame + 4] = struct.pack(">HH", 2900, 60000)
        with patch.object(tiff_pixels, "_jpeg_pictures", side_effect=AssertionError):
            assert undrawn(strip(bytes(data), kind, size=(24, 16)))
    assert len(rows(strip(jpeg(tall, size=(24, 8)), size=(24, 16)))) == 16


def cut(data, part, scan=0):
    """The file up to such a part of the data of a scan, without the end of the image."""
    starts = [found.start() + 2 + int.from_bytes(found[1]) for found in re.finditer(rb"\xff\xda(..)", data, re.DOTALL)]
    end = min(found for marker in (b"\xff\xda", b"\xff\xd9") if (found := data.find(marker, starts[scan])) > 0)
    return data[: starts[scan] + round((end - starts[scan]) * part)]


@pytest.mark.parametrize(
    "sampling, part, kind, scans, colours",
    [
        (FULL, 0.3, YCBCR, ALL, {2: "a18790", 3: "a18790", 4: "a18790", 5: "a18790"}),
        (FULL, 0.6, YCBCR, ALL, {4: "5f7970", 5: "5f7970"}),
        (HALVES, 0.3, YCBCR, ALL, {2: "eeeeee", 5: "eeeeee"}),
        (((1, 1),), 0.3, GREY, ((0,),), {2: "909090", 5: "909090"}),
        (((1, 1),), 0.7, GREY, ((0,),), {4: "eeeeee", 5: "eeeeee"}),
        (FULL, 0.5, RGB, ALL, {3: "519874", 4: "519874", 5: "519874"}),
        (FULL, 0.5, YCBCR, ALONE, {3: "707070", 4: "707070", 5: "707070"}),
    ],
)
def test_zeros_follow_a_strip_that_ends_early(files, sampling, part, kind, scans, colours):
    """The colours of the blocks without data are from a picture that Windows drew."""
    data = cut(files["jpeg"](sampling, scans, SMALL), part)
    drawn = rows(files["strip"](data, kind, len(sampling), SMALL))
    assert {block: block_colour(drawn, block) for block in colours} == colours


def block_colour(drawn, block):
    """That of every pixel in one of the blocks, three of which are beside each other."""
    down, across = divmod(block, 3)
    (colour,) = {drawn[down * 8 + y][at : at + 4] for y in range(8) for at in range(across * 32, across * 32 + 32, 4)}
    return colour[2::-1].hex()


def test_zeros_go_on_to_the_next_restart(files):
    data = files["jpeg"](FULL, size=SMALL, restart=2)
    marker = data.index(b"\xff\xd0")
    for end, colour in ((-3, "808080"), (0, "808080"), (1, "808080"), (2, "808080"), (6, "606254")):
        drawn = rows(files["strip"](data[: marker + end], size=SMALL))
        assert [block_colour(drawn, block) for block in (3, 4, 5)] == [colour, "808080", "808080"]


def test_zeros_complete_the_header_of_a_scan(files):
    data = files["jpeg"](FULL, size=SMALL)
    header = data.index(b"\xff\xda")
    for length in (10, 14):
        drawn = rows(files["strip"](data[: header + length], size=SMALL))
        assert {pixel for row in drawn for pixel in batched(row, 4)} == {(128, 128, 128, 255)}


def test_zeros_complete_the_header_of_a_later_scan(files):
    """If they say what a scan can be. Those before it stay."""
    data = files["jpeg"](FULL, size=(24, 24), refined=ALL)
    header = data.rindex(b"\xff\xda")
    strips = [files["strip"](data[: header + length], size=(24, 24)) for length in (0, 6, 13)]
    assert middles(rows(strips[0]))[3:6] == ["727274", "cbf6ff", "9f897b"]
    assert undrawn(strips[1])
    assert middles(rows(strips[2]))[3:6] == ["828284", "7f7f81", "7e7e80"]


def test_strips_that_end_early_before_the_colours(files):
    """In scans of their own. Without one, colours are grey in any size."""
    greys = [
        rows(files["strip"](cut(files["jpeg"](files["by"](1, down), ALONE, SMALL), 0.5), size=SMALL)) for down in (1, 2)
    ]
    assert all(pixel[at] == pixel[at + 1] == pixel[at + 2] for row in greys for pixel in row for at in range(0, 96, 4))
    assert block_colour(greys[0], 5) == block_colour(greys[1], 5)


def middles(drawn):
    """The colour in the middle of each block."""
    return [row[at : at + 3][::-1].hex() for row in drawn[4::8] for at in range(16, len(row), 32)]


def drawn_apart(files, count, size=(24, 8), comment=b"", **details):
    """Files of one size, each with the next part of the drawing. A comment moves the data of a longer file."""
    blocks = size[0] * size[1] // 64
    data = files["jpeg"](FULL, size=(8 * blocks * count, 8), restart=blocks, **details)
    out = [data[:2] + (files["segment"](0xFE, comment) if comment else b"")] * count
    for marker, start, end in parts_of(data):
        part = data[start:end]
        if marker == 0xC0 or marker == 0xC2:
            part = part[:5] + struct.pack(">HH", *reversed(size)) + part[9:]
        # Each part of a scan starts on a byte, and from a level of zero.
        first, *others = re.split(rb"\xff[\xd0-\xd7]", part) if marker == 0xDA else [part] * count
        header = first[: 2 + int.from_bytes(first[2:4])] if marker == 0xDA else b""
        if marker != 0xDD:
            parts = first, *(header + other for other in others)
            out = [file + part for file, part in zip(out, parts, strict=True)]
    return [file + b"\xff\xd9" for file in out]


def strips_of(files, *parts, entries=()):
    fields = {files["WIDTH_TAG"]: (3, [24]), files["HEIGHT_TAG"]: (3, [24]), files["ROWS_PER_STRIP"]: (3, [8])}
    page = files["page"](3, 8, YCBCR, compression=7, strips=parts, entries=fields | dict(entries))
    return files["tiff"]([page])


def test_strips_that_end_early_go_on_in_those_before(files):
    """At the same place, with zeros after all of them. The colours are from a picture that Windows drew."""
    first, second, third = drawn_apart(files, 3)
    longer = drawn_apart(files, 3, comment=bytes(60))
    data = first.index(b"\xff\xda") + 14
    whole = middles(rows(strips_of(files, first, second, third)))
    assert whole == [
        *("215c1a", "a18792", "4e5f8b"),
        *("d5a6a0", "807c97", "2d6826"),
        *("b49aa5", "5f709c", "61322c"),
    ]
    for parts, changes in (
        ((first, second[: data + 16], third), {4: "00d795", 5: "00c8ff"}),
        ((first, second, third[: data + 16]), {7: "5f68c3", 8: "0d5c2c"}),
        ((longer[0], second, third[: data + 16]), {7: "5f68c3", 8: "0d5c2c"}),
        ((first, second, longer[2][: data + 80]), {7: "816099", 8: "815f9b"}),
        ((first, second[:200], third), {3: "215c1a", 4: "a18792", 5: "4e5f8b"}),
        ((first, second[:30], third), {3: "215c1a", 4: "a18792", 5: "4e5f8b"}),
    ):
        assert dict(enumerate(middles(rows(strips_of(files, *parts))))) == dict(enumerate(whole)) | changes


def test_strips_that_end_early_with_tables_or_scans_apart(files):
    """As Windows drew them."""
    shared = {files["JPEG_TABLES"]: (7, list(b"\xff\xd8" + files["tables"]() + b"\xff\xd9"))}
    first, second, third = drawn_apart(files, 3, with_tables=False)
    drawn = middles(rows(strips_of(files, first, second, cut(third, 0.5), entries=shared)))
    assert drawn[6:] == ["b49aa5", "5f68c3", "0d5c2c"]
    first, second, third = drawn_apart(files, 3, refined=ALL)
    drawn = middles(rows(strips_of(files, first, cut(second, 0.4, 2), third)))
    assert drawn[3:] == ["d5a6a0", "807c93", "2d5e5a", "b49aa5", "5f709c", "61322c"]
    drawn = middles(rows(strips_of(files, first, second, cut(third, 0.3, 1))))
    assert drawn[3:] == ["d5a6a0", "807c97", "2d6826", "c7adb8", "5f709c", "61322c"]


def test_strips_without_an_end_before_others(files):
    """Windows draws nothing of the picture then, nor where another scan comes before the end."""
    first, second, third = drawn_apart(files, 3)
    longer = drawn_apart(files, 3, comment=bytes(60))
    data = first.index(b"\xff\xda") + 14
    for parts in (
        (cut(first, 0.5), second, third),
        (first[:-2], second, third),
        (first, longer[1][:-6], third),
        (third, first[:-2], second),
        (longer[0], second[:-2], third),
        (longer[0], second[: data + 16], third),
    ):
        assert undrawn(strips_of(files, *parts))


def test_inks_with_more_blocks_together(files):
    """Windows drew these too, in colours of its own, but the same one for the same inks. They are the other way round
    in a strip."""
    sampling = (4, 4), (1, 1), (1, 1), (1, 1)
    together, apart = files["jpeg"](sampling, ((0, 1, 2, 3),)), files["jpeg"](sampling, ((0,), (1,), (2,), (3,)))
    assert undrawn(together)
    assert rows(files["pointed"](together, SEPARATED, 4)) == rows(apart)
    strips = [rows(files["strip"](data, SEPARATED, 4)) for data in (together, apart)]
    assert strips[0] == strips[1] != rows(apart)


def test_taking_blocks_apart_is_work(files):
    """That of a file of 4096 pixels square would take seconds."""
    data = bytearray(files["jpeg"]())
    frame = data.index(b"\xff\xc0") + 5
    data[frame : frame + 4] = struct.pack(">HH", 4096, 4096)
    size = {files["WIDTH_TAG"]: (3, [4096]), files["HEIGHT_TAG"]: (3, [4096]), files["ROWS_PER_STRIP"]: (3, [4096])}
    page = files["page"](3, 8, YCBCR, compression=7, strips=[bytes(data)], entries=size)
    for file in (files["tiff"]([page]), files["old_jpeg_file"](bytes(data), size | {277: (3, [3])})):
        budget = GeometryBudget(0, bitmap_work=1 << 40)
        with budget.activate():
            load_image(Bitmap.from_file(file))
        used = (1 << 40) - budget.bitmap_work
        assert used > (4096 // 8) ** 2 * 300
        with GeometryBudget(0, bitmap_work=used // 2).activate(), pytest.raises(ResourceLimitError):
            load_image(Bitmap.from_file(file))


def test_every_strip_is_work(files):
    """That of a strip of a single pixel is mostly its tables and opening it."""
    size = {files["WIDTH_TAG"]: (3, [1]), files["HEIGHT_TAG"]: (3, [50]), files["ROWS_PER_STRIP"]: (3, [1])}
    for sampling, kind, least in ((QUARTERS, YCBCR, 4 * 16000), (HALVES, RGB, 5000)):
        strips = [files["jpeg"](sampling, size=(1, 1))] * 50
        file = files["tiff"]([files["page"](3, 8, kind, compression=7, strips=strips, entries=size)])
        budget = GeometryBudget(0, bitmap_work=1 << 40)
        with budget.activate():
            load_image(Bitmap.from_file(file))
        assert (1 << 40) - budget.bitmap_work > 50 * least


@pytest.mark.parametrize("place", ["strip", "pointed"])
@pytest.mark.parametrize("refined", [None, ALL])
@pytest.mark.parametrize("sampling", [(4, 4), (2, 1), (1, 2), (2, 2)])
def test_damaged_files_are_drawn_or_told(files, place, refined, sampling):
    data, source = files["jpeg"](files["by"](*sampling), restart=1, refined=refined), random.Random(567)
    damaged = [data[:end] for end in range(2, len(data), 7)]
    for _ in range(150):
        other = bytearray(data)
        for _ in range(source.randrange(1, 4)):
            other[source.randrange(2, len(data))] = source.randrange(256)
        damaged.append(bytes(other))
    drawn = 0
    for file in damaged:
        with suppress(UnreadableImage, UnsupportedOperation):
            drawn += len(rows(files[place](file))) > 0
    assert drawn > 0


def test_samplings(files):
    assert samplings(files["jpeg"]()) == QUARTERS
    assert samplings(b"\xff\xd8") == ()
