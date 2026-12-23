"""Damaged image files, and files of formats that GDI+ has no decoder for, as Windows draws them.

The files are those of scripts/emfplus_damaged_image_fixtures.py, whose sheets
Windows drew.
"""

import runpy
import struct
from io import BytesIO
from pathlib import Path
from time import monotonic

import pytest
from image_rows import rows
from PIL import Image

from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emfplus import gif_files, png_files, tiff_files
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.pixels import REFERENCE_DPI, UnreadableImage

ROOT = Path(__file__).resolve().parents[3]
BLACK, CLEAR = b"\0\0\0\xff", bytes(4)
PACKBITS = 32773


@pytest.fixture(scope="module")
def damaged():
    return runpy.run_path(str(ROOT / "scripts/emfplus_damaged_image_fixtures.py"))


def test_files_of_unknown_formats_are_not_drawn(damaged):
    for data in damaged["unknown_files"]():
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(data))


def test_png_checksums_of_chunks_are_ignored(damaged):
    png, with_crc = damaged["png"], damaged["with_crc"]
    for kind, depth, name in ((2, 8, b"IHDR"), (2, 8, b"IDAT"), (3, 4, b"PLTE")):
        assert rows(with_crc(png(kind, depth), name)) == rows(png(kind, depth))


def test_many_png_chunks_are_read_quickly_and_charged(damaged):
    count, started = 200_000, monotonic()
    key = struct.pack(">I", 2) + b"tRNS" + bytes(6)
    for kind, depth, chunk in ((2, 8, bytes(4) + b"teXt" + bytes(4)), (0, 16, key)):
        png = damaged["png"](kind, depth)
        data = png[:33] + chunk * count + png[33:]
        if depth == 8:
            assert rows(data) == rows(png)
        budget = GeometryBudget(0)
        allowance = budget.bitmap_work
        with budget.activate():
            load_image(Bitmap.from_file(data))
        assert allowance - budget.bitmap_work > 100 * count
    assert monotonic() - started < 20


def test_png_filters_that_do_not_exist_are_none(damaged):
    png, with_filter = damaged["png"], damaged["with_filter"]
    for kind, depth, row in ((2, 8, 0), (2, 8, 4), (6, 8, 4), (3, 4, 4)):
        assert rows(with_filter(png(kind, depth), row)) == rows(png(kind, depth))


def test_damaged_png_data_keeps_whole_bands(damaged):
    """Bands of 256 bytes or more, finished before the row in which the damage is found."""
    png, with_idat, stored, idat_rows = damaged["png"], damaged["with_idat"], damaged["stored"], damaged["idat_rows"]
    rgb, rgba = png(2, 8), png(6, 8)
    for kind, data in ((2, rgb), (6, rgba)):
        wrong = with_idat(data, stored(idat_rows(data))[:-4] + bytes(4))  # A wrong Adler-32 after the last row.
        kept = 0 if kind == 2 else 6  # Bands of 8 rows of 33 bytes, and of 6 rows of 44.
        empty = BLACK if kind == 2 else CLEAR
        assert rows(wrong) == rows(data)[:kept] + [empty * 11] * (8 - kept)
    lines = idat_rows(rgb)
    for stream in (
        damaged["two_blocks"](lines, 4 * 34, b"\x07"),
        damaged["fixed_huffman"](lines, far=(4 * 34, 30)),
        b"\x78\x02" + stored(lines)[2:],
    ):
        assert rows(with_idat(rgb, stream)) == [BLACK * 11] * 8
    interlaced = png(6, 8, interlaced=True)
    assert rows(with_idat(interlaced, stored(idat_rows(interlaced))[:-4] + bytes(4))) == [CLEAR * 11] * 8


def test_damaged_jpeg_files(damaged):
    files = list(damaged["jpeg_files"]())
    rgb = damaged["LOSSY_FILES"]["jpeg-444"]
    middle = (rgb.rindex(b"\xff\xda") + len(rgb)) // 2
    # A marker that does not belong in the pixels ends them there, an image within it too.
    assert rows(files[1]) == rows(files[3]) == rows(rgb[:middle])
    for undrawn in (files[8], files[9], *files[11:15]):
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(undrawn))
    # Where the header of the scan is cut, the decoder reads ends of the image in its place.
    assert len(rows(files[15])) == 20


def test_damaged_tiff_files(damaged):
    files = list(damaged["tiff_files"]())
    for undrawn in files[:4]:
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(undrawn))
    good = rows(damaged["tiff"]([damaged["page"](3, 8, 2)]))
    assert rows(files[4]) == rows(files[6]) == rows(files[7]) == good  # No rows per strip, a wrong Adler-32, and LZW.
    for cut in files[5], files[8], files[9]:
        assert rows(cut) == good[:4] + [BLACK * 11] * 4
    assert rows(files[10]) == [BLACK * 11] * 8  # LZW that starts without a clear code.


def test_tiff_lzw_until_its_damage(damaged):
    plain, lzw = damaged["rows"](3, 8), damaged["lzw_tiff"]
    assert tiff_files._lzw(lzw(plain), len(plain)) == plain
    assert tiff_files._lzw(lzw(plain, wrong_at=50), len(plain)) == plain[:50]
    assert tiff_files._lzw(lzw(plain)[:40], len(plain)) == plain[:34]
    assert tiff_files._lzw(plain, len(plain)) == b""


def test_damaged_gif_frames(damaged):
    gif, frame, pattern = damaged["gif"], damaged["frame"], damaged["pattern"]
    whole, part = damaged["WHOLE"], damaged["PART"]
    files = list(damaged["gif_files"]())
    first = rows(gif([frame(whole, pattern(whole))]))
    assert rows(files[0]) == rows(files[1]) == first  # A later frame cut in its descriptor, or of 255 bits.
    # A code beyond the table counts as the next one: the string of the code before, and its first index again.
    values = pattern(part, 7)  # Codes of 7, 10, 13, 16 and one beyond the table, which was that of 19 and 22.
    expected = (values[:4] + [16, 16, 23] + values[6:])[: len(values)]
    shown = rows(gif([frame(whole, pattern(whole)), frame(part, expected)]))
    assert rows(files[4]) != first and rows(files[4])[2:6] == shown[2:6]


def test_bmp_files_of_headers_that_windows_does_not_read(damaged):
    for undrawn in list(damaged["bmp_files"]()):
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(undrawn))


def test_bands_of_damaged_png_files_count_filter_bytes(damaged):
    """A wrong Adler-32 is found in the last of 24 rows; a band is the fewest rows of 256 bytes with filter bytes."""
    band_png, stored = damaged["band_png"], damaged["stored"]
    for kind, depth, width, kept in (
        (2, 8, 11, 16),  # Rows of 34 bytes, in bands of 8.
        (2, 8, 6, 14),  # Of 19, in bands of 14.
        (6, 8, 11, 18),
        (0, 8, 13, 19),
        (4, 8, 20, 21),
        (2, 16, 11, 20),
        (3, 4, 20, 0),  # Of 11, in bands of 24.
    ):
        whole = rows(band_png(kind, depth, width, stored))
        empty = rows(band_png(kind, depth, width, lambda lines: stored(bytes(len(lines)))))
        assert rows(band_png(kind, depth, width)) == whole[:kept] + empty[kept:]
    files = list(damaged["band_files"]())
    whole = rows(band_png(2, 8, 11, stored))
    # Damage found just after 16 rows counts in the 16th, and in the 18th row in it.
    assert rows(files[16]) == rows(files[17]) == whole[:8] + [BLACK * 11] * 16
    assert rows(files[18]) == whole[:16] + [BLACK * 11] * 8


def test_details_of_damage(damaged):
    files = list(damaged["rule_files"]())
    filtered, with_filter = damaged["png"](2, 8, filtered=True), damaged["with_filter"]
    assert rows(files[0]) == rows(with_filter(filtered, 3, 0)) != rows(filtered)
    assert rows(files[1]) == rows(with_filter(filtered, 1, 0))
    plain, tiff, page = damaged["rows"](3, 8), damaged["tiff"], damaged["page"]
    kept = tiff([page(3, 8, 2, strips=[plain[:142] + bytes(len(plain) - 142)])])  # Into the fifth row.
    assert rows(files[2]) == rows(files[3]) == rows(files[4]) == rows(kept)
    assert rows(files[5]) == rows(tiff([page(3, 8, 2, strips=[plain[:136] + bytes(len(plain) - 136)])]))
    gif, frame, pattern, whole = damaged["gif"], damaged["frame"], damaged["pattern"], damaged["WHOLE"]
    assert rows(files[6]) == rows(gif([frame(whole, pattern(whole))]))  # The frames before one of 255 bits.
    values = pattern(whole)  # Codes of 0, 3, 6, 9 and one beyond the table, which was that of 12.
    assert rows(files[7]) == rows(gif([frame(whole, (values[:4] + [9, 9] + values[5:])[: len(values)])]))
    for undrawn in files[8:11]:  # Headers of 52 and 16 bytes, and JPEG.
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(undrawn))
    assert rows(files[12]) == rows(files[13]) == [BLACK * 11] * 8  # Cut before the last pass.


def test_headers_of_no_pixels_and_interlaced_data_that_ends_early(damaged):
    files = list(damaged["header_files"]())
    for undrawn in (*files[:6], files[13]):  # No width or height, no pixel data, a chunk beyond the file.
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(undrawn))
    # Where the compressed data of an interlaced file ends before its last pass, the first pass stays.
    whole = rows(damaged["interlaced_png"](2, 7))
    for data in files[6:10]:
        found = rows(data)
        assert found[0] == whole[0][:4] + BLACK * 7 + whole[0][32:36] + BLACK * 2 and found[1:] == [BLACK * 11] * 7
    first = rows(files[11])[0]  # Of a pass cut short, the bytes it has: the red of the first pixel.
    assert first[:4] == bytes((0, 0, whole[0][2], 255)) and first[4:] == BLACK * 10


def test_gif_codes_of_unusual_sizes(damaged):
    files = list(damaged["gif_code_size_files"]())
    gif, frame, pattern, whole = damaged["gif"], damaged["frame"], damaged["pattern"], damaged["WHOLE"]
    # A code size of 0, read as 2 bits, of codes GDI+ cannot read, even in a later still frame; 9 to 11 bits first.
    for undrawn in (*files[:1], *files[2:8], *files[11:]):
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(undrawn))
    assert rows(files[1]) == [BLACK * 11] * 8  # Codes of 1 bit.
    first = rows(gif([frame(whole, pattern(whole))]))
    assert rows(files[9]) == rows(files[10]) == first  # A later frame of 9 or 11 bits ends the frames.
    boxed = rows(files[8])
    assert boxed[0] == first[0] and boxed[2][12:36] == BLACK * 6 != first[2][12:36]


def test_gif_files_that_end_before_a_code_size(damaged):
    """Of whole words, so no padding is read as one: no first frame is drawn, and a later one ends the frames.

    A first frame whose descriptor or color table the file cuts off is not drawn either.
    """
    files = list(damaged["gif_code_size_byte_files"]())
    for undrawn in (files[0], *files[2:5], *files[10:]):
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(undrawn))
    assert rows(files[1]) == [BLACK * 11] * 8  # One byte of padding, a code size of 0.
    gif, frame, pattern, whole, part = (damaged[name] for name in ("gif", "frame", "pattern", "WHOLE", "PART"))
    first = rows(gif([frame(whole, pattern(whole))]))
    assert rows(files[5]) == rows(files[7]) == rows(files[9]) == first
    assert rows(files[6]) != first
    assert rows(files[8]) == rows(gif([frame(whole, pattern(whole)), frame(part, pattern(part, 7))]))


def test_gif_frames_beyond_the_canvas(damaged):
    """Several still frames grow the canvas to cover them all; one frame, or an animation's later ones, do not."""
    files = [load_image(Bitmap.from_file(data)) for data in damaged["gif_beyond_files"]()]
    sizes = [(image.width, image.height) for image in files]
    assert sizes[:5] == [(11, 8)] * 5
    assert sizes[5:15] == [(13, 8), (11, 9), (13, 9), (206, 104), (16, 8), (14, 11), (13, 9), (13, 9), (13, 9), (13, 9)]
    assert sizes[15:19] == [(14, 11), (15, 8), (11, 11), (16, 8)] and sizes[19:22] == [(11, 8)] * 3
    teal = bytes((107, 95, 33, 255))  # The background color, 77.
    assert files[8].row(103)[:4] == files[9].row(0)[44:48] == teal  # It fills what is new.
    assert files[12].row(0)[44:52] == files[14].row(8)[:8] == bytes(8)  # Or the transparent one.


def gif_indexes(data, frame=0):
    """The indexes of a frame, from the file as an EMF+ record keeps it: padded with zeros to whole words."""
    found = gif_files.parse(Bitmap.from_file(data).data)
    return list(gif_files.indexes(found.frames[frame]).tobytes())


def test_gif_files_cut_inside_a_sub_block(damaged):
    """GDI+ reads sub-blocks ahead; one that the file cuts short ends the first row, and its bytes are read later."""
    files = list(damaged["gif_cut_offset_files"]())  # Each pixel has its own index, one more than its place.
    assert gif_indexes(files[0]) == [*range(1, 14), *bytes(75)]  # Ends where a size would be: not cut.
    assert gif_indexes(files[3]) == [*bytes(11), *range(1, 28), *bytes(50)]  # Two whole sub-blocks, a row later.
    # After one whole sub-block, the eight bytes of the cut one (and two of padding) are read as sub-blocks: their
    # first byte is a size too large and ends a row; the second is the size of a sub-block of the bytes after it.
    assert gif_indexes(files[2]) == [*bytes(11), *range(1, 14), *bytes(9), 66, 68, 72, 76, 80, 20, *bytes(49)]
    # In a frame 6 pixels wide, the codes run out within the third row, which the cut sub-block then ends.
    assert gif_indexes(files[25], 1) == [*bytes(6), *range(1, 13), *bytes(6)]
    # Interlaced: the rows in the order they are decoded, 0, 4, 2 and 6.
    assert gif_indexes(files[22])[22:44] == [*range(12, 23), *bytes(11)]
    assert gif_indexes(files[22])[44:55] == [*range(1, 12)]


def test_gif_codes_as_gdi_plus_reads_them(damaged):
    gif, frame, lzw, whole = damaged["gif"], damaged["frame"], damaged["lzw"], damaged["WHOLE"]
    values = [index % 200 + 1 for index in range(88)]
    # A code beyond the table right after a clear code is the index in its lower bits.
    codes = bytearray(lzw(values))
    codes[2] |= 0x03  # The first code, 1, becomes 1 + 128 + 256 = 385, beyond the table.
    assert gif_indexes(gif([frame(whole, (), data=bytes(codes))]))[:3] == [129, 2, 3]
    # Codes after an end code are read on, from an empty table: here the zero bits that fill its byte, then the
    # codes of the next bytes, out of step by those bits.
    early = lzw(values[:40])
    assert gif_indexes(gif([frame(whole, (), data=early + lzw(values[40:]))]))[38:42] == [39, 40, 0, 96]
    # Codes of 1 bit are read, but the frame is its transparent index.
    one = frame(whole, [index % 2 for index in range(88)], size=1, control=(0, 0, 7))
    assert gif_indexes(gif([one])) == [7] * 88


def test_tiff_strips_and_tiles_beyond_the_limit_are_not_decoded(damaged, monkeypatch):
    """A few bytes can declare any number of pixels, and tiles larger than their image."""
    page, tiff = damaged["page"], damaged["tiff"]

    def refuse(*_):
        raise AssertionError("This would allocate the pixels before it refuses them")

    def file(size, tile=None, compression=PACKBITS):
        fields = {256: (4, [size]), 257: (4, [size]), 278: (4, [size])}
        fields |= {322: (4, [tile]), 323: (4, [tile])} if tile else {}
        bits = 1 if compression == 4 else 8
        return Bitmap.from_file(tiff([page(1, bits, 1, compression=compression, strips=[b"\x81\0"], entries=fields)]))

    assert load_image(file(1, tile=16), 1 << 10).width == 1
    monkeypatch.setattr(tiff_files, "_packbits", refuse)
    monkeypatch.setattr(tiff_files.fax_files, "decoded", refuse)
    for image in (file(100), file(1, tile=100), file(100, compression=4), file(1, tile=100, compression=5)):
        with pytest.raises(ResourceLimitError, match="100x100"):
            load_image(image, 1 << 10)


def test_overlapping_tiff_strips_are_charged(damaged):
    """Each strip of one row may claim the whole file."""
    count = 1000
    fields = {256: (4, [1]), 257: (4, [count]), 278: (4, [1])}
    file = damaged["tiff"]([damaged["page"](1, 8, 1, compression=PACKBITS, strips=[bytes(1000)], entries=fields)])
    found = tiff_files.directory(file)
    offset, size = found.value(file, 273), found.value(file, 279)
    file = tiff_files.rewritten(file, found, {273: [offset] * count, 279: [size] * count})
    with GeometryBudget(0, bitmap_work=count * size).activate(), pytest.raises(ResourceLimitError, match="Bitmap work"):
        load_image(Bitmap.from_file(file))


def test_damage_that_a_field_cannot_hold_leaves_only_the_image_out(damaged):
    page, tiff, png = damaged["page"], damaged["tiff"], damaged["png"]
    signed = bytearray(tiff([page(1, 8, 3, entries={320: (1, [200] * 768)})]))
    entry = signed.index(b"\x40\x01\x01\0")
    signed[entry + 2] = 6  # Colours of signed bytes, which are below zero.
    rgb = png(2, 8, before=[(b"tRNS", bytes(6))])
    for data in (
        tiff([page(2, 8, 1, entries={258: (4, [0x10008])})]),  # More bits per sample than a SHORT holds.
        bytes(signed),
        rgb[: rgb.index(b"tRNS") + 6],
    ):
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(data))


def test_the_first_header_of_a_png_counts_against_the_limit_too(damaged, monkeypatch):
    """Pillow reads the last header; missing rows are those of the first."""
    png, chunk = damaged["png"], damaged["chunk"]

    def first(width, height, depth=8):
        good = png(6, 8)
        return Bitmap.from_file(
            good[:8] + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, 6, 0, 0, 0)) + good[8:]
        )

    assert load_image(first(11, 8), 1 << 10).width == 11
    monkeypatch.setattr(png_files.zlib, "compress", lambda *_: pytest.fail("Rows were made"))
    with pytest.raises(ResourceLimitError, match="100x100"):
        load_image(first(100, 100), 1 << 10)
    load_image(first(11, 8, 255), 1 << 10)  # No rows are made for a depth that does not exist.


def test_tiff_samples_beyond_any_depth_are_not_decoded(damaged, monkeypatch):
    page, tiff = damaged["page"], damaged["tiff"]
    monkeypatch.setattr(tiff_files, "_packbits", lambda *_: pytest.fail("This would allocate the samples"))
    for bits in (33, 4096, 65535):
        entries = {258: (3, [bits])}
        file = tiff([page(1, 8, 1, compression=PACKBITS, strips=[b"\x81\0"], entries=entries)])
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(file))


def test_many_deep_tiff_samples_count_against_the_limit(damaged, monkeypatch):
    """Eight planes of 16 bits take more than the pixels that they make."""
    page, tiff = damaged["page"], damaged["tiff"]
    monkeypatch.setattr(tiff_files, "_packbits", lambda *_: pytest.fail("This would allocate the samples"))
    entries = {256: (4, [30]), 257: (4, [30]), 278: (4, [30]), 258: (3, [16] * 8), 277: (3, [8]), 284: (3, [2])}
    strips, extra = [b"\x81\0"] * 8, [2, 0, 0, 0, 0]
    file = tiff([page(1, 8, 2, compression=PACKBITS, strips=strips, extra=extra, entries=entries)])
    with pytest.raises(ResourceLimitError, match="30x30"):
        load_image(Bitmap.from_file(file), 1 << 10)


def test_tiff_sizes_of_more_than_32_bits_are_over_the_limit(damaged):
    file = damaged["tiff"]([damaged["page"](1, 8, 1)])
    found = tiff_files.directory(file)
    with pytest.raises(ResourceLimitError):
        tiff_files.rewritten(file, found, {279: [1 << 32]})


def exif_resolution(kind, count, *values):
    """The resolution of a JPEG file without a JFIF segment, whose Exif tags hold these bytes across and down."""
    file = BytesIO()
    Image.new("RGB", (8, 8)).save(file, "JPEG")
    data = file.getvalue()
    data = data[:2] + data[4 + int.from_bytes(data[4:6], "big") :]
    at = 8 + 2 + 3 * 12 + 4
    entries = [(282, kind, count, at), (283, kind, count, at + len(values[0])), (296, 3, 1, 2)]
    exif = b"Exif\0\0II*\0" + struct.pack("<IH", 8, 3) + b"".join(struct.pack("<HHII", *entry) for entry in entries)
    exif += bytes(4) + b"".join(values)
    image = load_image(Bitmap.from_file(data[:2] + b"\xff\xe1" + struct.pack(">H", len(exif) + 2) + exif + data[2:]))
    assert (image.width, image.height) == (8, 8)
    return image.dpi


@pytest.mark.parametrize("above", [0, 1])
def test_a_fraction_of_nothing_in_exif_is_a_resolution_near_nothing(above):
    # The sheet emfplus-images-odd-resolutions stretches a pixel over the whole axis, for any from 0 to 4.
    of_nothing, some = struct.pack("<II", above, 0), struct.pack("<II", 48, 1)
    assert exif_resolution(5, 1, some, of_nothing) == (48.0, 1.0)
    assert exif_resolution(5, 1, of_nothing, some) == (1.0, 48.0)


def test_exif_resolutions_of_no_dots_are_absent_and_those_that_are_no_fraction_are_one():
    # As the sheet emfplus-images-exif-types has them, besides a fraction of zero.
    nothing = struct.pack("<II", 0, 1)
    assert exif_resolution(5, 1, nothing, nothing) == REFERENCE_DPI
    for kind, count, value in (
        (2, 12, b"ninety-six\0\0"),
        (5, 2, struct.pack("<IIII", 96, 1, 96, 1)),
        (12, 1, struct.pack("<d", float("nan"))),
    ):
        assert exif_resolution(kind, count, value, value) == (1.0, 1.0)


def test_an_icon_that_ends_in_its_header_is_left_out():
    for data in (b"\0\0\1\0", b"\0\0\1\0\1", b"\0\0\1\0\1\0"):
        with pytest.raises(UnreadableImage):
            load_image(Bitmap.from_file(data))


def test_a_gif_frame_beyond_the_canvas_counts_against_the_limit(damaged):
    box = (0, 0, 100, 100)
    file = damaged["gif"]([damaged["frame"](box, damaged["pattern"](box))])
    with pytest.raises(ResourceLimitError, match="100x100"):
        load_image(Bitmap.from_file(file), 1 << 10)
