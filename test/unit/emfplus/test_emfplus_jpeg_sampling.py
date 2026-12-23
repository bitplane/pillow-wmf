"""JPEG with more blocks together than libjpeg takes, or in TIFF with other tags, beyond the sheets of
scripts/emfplus_jpeg_sampling_fixtures.py.

Windows drew the files of TIFF here, or nothing, as these tests say. Its picture of them is not a sheet of its own, as
other files beside them are not exact.
"""

import random
import runpy
import struct
from contextlib import suppress
from itertools import product
from pathlib import Path

import pytest
from image_rows import rows, undrawn

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.jpeg_blocks import with_samples, with_scans_apart
from pillow_wmf.emfplus.jpeg_files import samples_of, samplings
from pillow_wmf.emfplus.pixels import UnreadableImage
from pillow_wmf.gdi import UnsupportedOperation

ROOT = Path(__file__).resolve().parents[3]
QUARTERS, HALVES, FULL = (((factor, factor), (1, 1), (1, 1)) for factor in (4, 2, 1))
ALL, ALONE = ((0, 1, 2),), ((0,), (1,), (2,))
GREY, RGB, SEPARATED, YCBCR = 1, 2, 5, 6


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
def test_damaged_files_are_drawn_or_told(files, place, refined):
    data, source = files["jpeg"](restart=1, refined=refined), random.Random(567)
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
