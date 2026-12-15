"""TIFF and PNG files that Pillow reads otherwise than Windows, as Windows draws them.

The files are those of scripts/emfplus_image_rule_fixtures.py, whose sheets
Windows drew.
"""

import contextlib
import random
import runpy
import struct
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, TiffImagePlugin, UnidentifiedImageError

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emfplus import decoders, tiff_files
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.pixels import UnreadableImage

ROOT = Path(__file__).resolve().parents[3]
BLACK = b"\0\0\0\xff"


@pytest.fixture(scope="module")
def rules():
    return runpy.run_path(str(ROOT / "scripts/emfplus_image_rule_fixtures.py"))


def rows(data):
    image = load_image(Bitmap.from_file(data))
    return [image.row(y) for y in range(image.height)]


def undrawn(data):
    with pytest.raises(UnreadableImage):
        load_image(Bitmap.from_file(data))
    return True


def test_samples_that_pillow_reads_otherwise(rules):
    files = list(rules["sample_files"]())
    tiff, page, grey, palette, rgb = rules["tiff"], rules["page"], rules["GREY"], rules["PALETTE"], rules["RGB"]
    # Grey with premultiplied alpha, in planes or not, is kept as it is, also where grey exceeds alpha.
    samples = rules["rows"](2, 8)
    premultiplied = [
        b"".join(bytes((samples[at],) * 3 + (samples[at + 1],)) for at in range(y * 22, y * 22 + 22, 2))
        for y in range(8)
    ]
    assert rows(files[0]) == premultiplied
    assert rows(files[1]) == rows(files[0])
    assert rows(files[2]) == rows(tiff([page(2, 8, grey, extra=(2,))]))
    # Further samples beside indexes are ignored, in planes or not.
    indexes = rows(tiff([page(1, 8, palette)]))
    assert rows(files[3]) == rows(files[4]) == rows(tiff([page(2, 8, palette, extra=(2,))])) == indexes
    # Planes of one sample are no planes.
    assert rows(files[5]) == rows(tiff([page(1, 16, grey)]))
    # The first value of bits per sample counts for every sample.
    assert rows(files[7]) == rows(tiff([page(1, 8, grey)]))
    for data in files[8:11]:
        assert rows(data) == rows(tiff([page(3, 8, rgb)]))
    assert rows(files[11]) == rows(tiff([page(1, 4, palette)]))


def test_fill_order(rules):
    """In fill order 2 the bits of each stored byte are turned before decoding, except in JPEG."""
    files = list(rules["sample_files"]())
    tiff, page, rows_of = rules["tiff"], rules["page"], rules["rows"]
    grey, palette, rgb = rules["GREY"], rules["PALETTE"], rules["RGB"]
    assert rows(files[12]) == rows(files[15]) == rows(files[19]) == rows(tiff([page(1, 8, grey)]))
    assert rows(files[13]) == rows(tiff([page(1, 4, palette)]))
    assert rows(files[14]) == rows(files[16]) == rows(tiff([page(3, 8, rgb)]))
    assert rows(files[17]) == rows(tiff([page(1, 1, grey, strips=[rows_of(1, 1)])]))
    jpeg = rules["jpeg_page"](1, grey, rules["LOSSY_FILES"]["jpeg-grey"], (24, 20))
    assert rows(files[18]) == rows(tiff([jpeg]))
    assert tiff_files.REVERSED[0b10110000] == 0b00001101


def test_jpeg_of_two_samples(rules):
    files = list(rules["sample_files"]())
    left, right = rows(files[20])[0][:4], rows(files[20])[0][-4:]
    assert (left, right) == (BLACK, b"\x80\x80\x80\x80")  # White at half alpha, premultiplied.
    first, last = rows(files[21])[0][:4], rows(files[21])[0][-4:]
    assert first[3] == last[3] == 0xFF and first != last  # Indexes 0 and 255, with alpha ignored.
    assert rows(files[22])[0][-4:] == b"\xff\xff\xff\x80"  # Kept premultiplied, though white exceeds alpha.


def test_strips_and_tiles_of_planes(rules):
    files = list(rules["strip_files"]())
    whole = rows(
        rules["tiff"](
            [
                rules["page"](
                    3, 16, rules["RGB"], strips=rules["rows"](3, 16, planes=True), entries={rules["PLANAR"]: (3, [2])}
                )
            ]
        )
    )
    # Further places are ignored, and without sizes those of uncompressed strips follow from the rows.
    assert rows(files[0]) == rows(files[1]) == whole
    # Compressed strips without sizes, missing places, and fewer places, sizes or tiles than the image needs.
    assert all(undrawn(files[index]) for index in (2, 3, 4, 5, 7))
    assert rows(files[8]) == rows(rules["tiff"]([rules["page"](3, 8, rules["RGB"])]))
    assert len(rows(files[6])) == len(rows(files[9])) == len(rows(files[10])) == 8


def test_damage_in_one_of_several_strips(rules):
    files = list(rules["damaged_strip_files"]())
    good = rows(rules["tiff"]([rules["page"](3, 8, rules["RGB"])]))
    cut = rows(files[0])
    assert cut[4:] == good[4:] and cut[3] == BLACK * 11
    assert rows(files[1])[:4] == good[:4]
    assert rows(files[3])[:4] == rows(files[4])[:4] == [BLACK * 11] * 4
    assert rows(files[3])[4:] == rows(files[4])[4:] == good[4:]


def test_predictor_and_byte_order_only_where_a_strip_decodes(rules):
    """Damaged strips keep the differences of the predictor, and their 16-bit samples as little-endian."""
    files = list(rules["damaged_strip_files"]())
    plain = rules["rows"](3, 8)
    differences = rules["predicted_rows"](plain, 3, 8, 33)
    decoded = rows(files[5])
    first = bytes(decoded[0][at + 2 - channel] for at in range(0, 44, 4) for channel in range(3))
    assert first == differences[:33]
    assert decoded[5] == BLACK * 11
    good = rows(rules["tiff"]([rules["page"](3, 8, rules["RGB"])]))
    assert rows(files[7])[4:] == good[4:]
    big, little = rows(files[8]), rows(files[9])
    assert big[0] != little[0] and big[6] == little[6] == BLACK * 11


def test_decoded_strips():
    little = struct.pack("<2H", 0x0102, 0x0304)
    assert tiff_files._swapped(little, 16) == struct.pack(">2H", 0x0102, 0x0304)
    assert tiff_files._accumulated(bytes((1, 2, 3, 4)), 4, 1, 8, "<") == bytes((1, 3, 6, 10))
    numbers = struct.pack(">2H", 0x0100, 0x0001)
    assert tiff_files._accumulated(numbers, 4, 1, 16, ">") == struct.pack(">2H", 0x0100, 0x0101)


def test_png_ends_after_its_pixels(rules):
    whole = rows(rules["png"](2, 8))
    for data in rules["png_files"]():
        assert rows(data) == whole


def test_headers_that_windows_does_not_open(rules):
    files = list(rules["header_files"]())
    for index in (0, 1, 2, 3, 4, 7, 8, 9, 10):
        assert undrawn(files[index])
    tiff, page, rgb = rules["tiff"], rules["page"], rules["RGB"]
    assert rows(files[5]) == rows(tiff([page(3, 8, rgb)]))
    assert rows(files[11]) == rows(tiff([page(2, 8, rules["PALETTE"], extra=(2,))]))
    # Two samples of grey are grey and alpha, also without extra samples.
    assert rows(files[12]) == rows(tiff([page(2, 8, rules["GREY"], extra=(2,))]))


def test_old_jpeg_with_two_tables_for_three_samples(rules):
    """Windows' decoder gives the luma the first table and both chromas the second; it draws something else, and
    not the same as from three tables of the same bytes, so the picture they describe is drawn and said to differ."""
    whole = rows(rules["LOSSY_FILES"]["jpeg-444"])
    for counts in ((2, 2, 2), (2, 3, 2), (3, 3, 3)):
        image = load_image(Bitmap.from_file(rules["old_jpeg"](counts)))
        assert [image.row(y) for y in range(image.height)] == whole
        assert image.approximation == tiff_files.REBUILT_JPEG


def test_pillow_reads_jpeg_only_as_grey_rgb_or_cmyk(rules):
    """No JPEG file reaches the loader in another mode."""
    for count in range(8):
        frame = struct.pack(">BHHB", 8, 8, 8, count) + b"".join(bytes((index + 1, 0x11, 0)) for index in range(count))
        data = b"\xff\xd8\xff\xc0" + struct.pack(">H", len(frame) + 2) + frame + b"\xff\xd9"
        try:
            mode = Image.open(BytesIO(data), formats=["JPEG"]).mode
        except UnidentifiedImageError:
            continue
        assert mode in ("L", "RGB", "CMYK")


def test_tiff_layouts_that_pillow_reads_reach_no_refusal(rules):
    """Every sample layout Pillow opens, in planes or not, deflated or with more bits per sample than samples, is
    drawn or not drawn; none reaches a mode, compression or count of planes that the loader does not expect."""
    tiff, short = rules["tiff"], rules["SHORT"]
    for prefix, photometric, sample_format, fill, depths, extra in TiffImagePlugin.OPEN_INFO:
        if prefix != b"II":
            continue
        samples = len(depths)
        for planar, deflated, more in ((1, False, ()), (2, False, ()), (1, True, ()), (1, False, (16,))):
            fields = {
                256: (short, [8]),
                257: (short, [6]),
                258: (short, [*depths, *more]),
                259: (short, [8 if deflated else 1]),
                262: (short, [photometric]),
                266: (short, [fill]),
                277: (short, [samples]),
                278: (short, [6]),
                284: (short, [planar]),
                339: (short, list(sample_format) * samples if len(sample_format) == 1 else list(sample_format)),
            }
            if extra:
                fields[338] = (short, list(extra))
            if photometric == 3:
                fields[320] = (short, list(range(3 << min(depths[0], 16))))
            if planar == 2:
                strips = [bytes(range(256))[: (8 * depth + 7) // 8 * 6] for depth in depths]
            else:
                strips = [bytes(range(256))[: (8 * sum(depths) + 7) // 8 * 6]]
            if deflated:
                strips = [rules["stored"](strip) for strip in strips]
            with contextlib.suppress(UnreadableImage, ResourceLimitError):
                load_image(Bitmap.from_file(tiff([(fields, strips)])))


def test_damaged_gif_files_reach_no_refusal(rules):
    """GIF files cut and changed at random are drawn or not drawn; none fails while it is decoded."""
    gifs = runpy.run_path(str(ROOT / "scripts/emfplus_refused_image_fixtures.py"))
    seeds = [*gifs["gif_frame_files"](), *gifs["gif_palette_files"](), *gifs["gif_damaged_files"]()]
    generator = random.Random(287)
    for _ in range(400):
        data = bytearray(generator.choice(seeds))
        for _ in range(generator.randint(1, 4)):
            if generator.random() < 0.3 and len(data) > 20:
                del data[generator.randrange(10, len(data)) :]
            else:
                data[generator.randrange(len(data))] = generator.randrange(256)
        with contextlib.suppress(UnreadableImage, ResourceLimitError):
            load_image(Bitmap.from_file(bytes(data)))


def test_interlaced_png_with_passes_of_no_columns(rules):
    """A file narrower than the first passes, whose data ends early, has rows of those passes of no bytes."""
    header = struct.pack(">IIBBBBB", 2, 8, 8, 2, 0, 0, 1)
    data = b"\x89PNG\r\n\x1a\n" + rules["chunk"](b"IHDR", header) + rules["chunk"](b"IDAT", rules["stored"](b"\0" * 7))
    assert decoders.complete_png(data + rules["chunk"](b"IEND", b""), header).startswith(data[:33])


def test_lzw_of_the_old_kind_and_floating_point_predictions(rules):
    """Decoded here as Pillow decodes the whole strips, and until the damage where they are cut."""
    plain = rules["rows"](3, 8)
    codes = rules["old_lzw"](plain)
    assert tiff_files._old_lzw(codes, len(plain)) == plain
    assert plain.startswith(tiff_files._old_lzw(codes[:150], len(plain)))
    floats = [x / 7 for x in range(14)]
    predicted = rules["float_predicted"](floats, 7)
    assert tiff_files._float_accumulated(predicted, 28, 1) == struct.pack("<14f", *floats)


def test_rules_of_the_decoder(rules):
    files = list(rules["decompile_files"]())
    tiff, page, rgb, grey = rules["tiff"], rules["page"], rules["RGB"], rules["GREY"]
    # Predictors it does not know or cannot undo, strip places and sizes that are not integers of 16 or 32 bits,
    # CMYK and CIELab of too few samples, and RGB of 2 bits with alpha.
    for index in (0, 1, 2, 7, 8, 9, 10, 12):
        assert undrawn(files[index])
    # A predictor beside compressions without one is ignored.
    assert rows(files[3]) == rows(files[14]) == rows(tiff([page(3, 8, rgb)]))
    assert rows(files[4]) == rows(tiff([page(1, 8, grey)]))
    assert rows(files[6]) == rows(files[5])
    # Bits per sample that cannot be read are one bit: RGB of single bits, each 0 or 255.
    plain = rules["rows"](3, 8)
    first = int.from_bytes(plain[5:10], "big")
    levels = [255 * (first >> 39 - at & 1) for at in range(33)]
    assert rows(files[13])[1] == b"".join(bytes((*levels[x : x + 3][::-1], 255)) for x in range(0, 33, 3))
    # LZW of the old kind keeps what it decoded before it was cut; floating point predictions are not undone.
    whole = rows(files[17])
    assert rows(files[15])[:3] == whole[:3] and rows(files[15])[7] == BLACK * 11
    assert rows(files[18]) != rows(files[16]) and rows(files[16])[4:] == [BLACK * 11] * 4


def test_cmyk_without_samples_per_pixel_has_four(rules):
    """Windows draws it, converted by its own colour profile; it is drawn here, said to be approximate."""
    fields, strips = rules["page"](4, 8, rules["SEPARATED"])
    del fields[rules["SAMPLES"]]
    image = load_image(Bitmap.from_file(rules["tiff"]([(fields, strips)])))
    whole = load_image(Bitmap.from_file(rules["tiff"]([rules["page"](4, 8, rules["SEPARATED"])])))
    assert [image.row(y) for y in range(8)] == [whole.row(y) for y in range(8)]
    assert image.approximation is not None
