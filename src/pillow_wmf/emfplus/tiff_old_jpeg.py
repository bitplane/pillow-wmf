"""TIFF images in JPEG of the old kind: a JPEG file inside the TIFF file, or the parts of one in tags.

The file is where JPEGInterchangeFormat points, with or without its length.
Without that place, the tables are where other tags point, and each strip or
tile holds the pixels of a JPEG file of its own, without a header.
"""

import struct
from dataclasses import dataclass, replace

from PIL import Image, ImageChops, ImageMath

from ..budget import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK
from . import tiff_files
from .decoding import check_convertible, decoded, open_image, profiled, rgba
from .jpeg_files import JPEG_END, JPEG_MARKER, JPEG_RESTART, JPEG_RESTARTS, load_jpeg
from .pixels import StoredPixels, UnreadableImage

# Windows ignores the offset of the first strip: it reads on after the header of the file, or after the directory if
# that is there, and so draws tables or other bytes as pixels in files that begin with those. It counts restart
# intervals from one strip to the next, leaves strips grey that begin without the marker that is due, and was seen to
# leave the first interval grey of strips that directly follow one without a byte to spare. Strips without intervals
# were seen to be right, but only after some with bytes to spare, which few files have. Of several tiles it draws the
# last over the whole picture, or nothing but black. Here such files have the picture that their tags describe.
REBUILT_JPEG = "JPEG of the old kind in TIFF rebuilt from the tables in its tags, where Windows draws something else"
# The colour spaces that Windows draws, each with so many samples.
KINDS = {(tiff_files.GREY, 1), (tiff_files.RGB, 3), (tiff_files.YCBCR, 3), (tiff_files.SEPARATED, 4)}
AFTER_HEADER = 8
SIDE = 8  # The columns and rows of a block.
MOST_OF_BLOCK = 512  # Bytes, which 64 levels of 27 bits don't reach, even with a zero after each byte.
MOST_IN_UNIT = 10  # Of JPEG, and so of libjpeg. Windows does draw the 18 of sampling 4x4.
LONGEST_INTERVAL = 0xFFFF
LARGEST_SIDE = 65500  # Of the pictures that libjpeg reads.
STRIP_WORK = 8000  # Of a strip or tile as a JPEG file, whatever its size.
HALVES = (2, 1), (1, 2), (2, 2)
# What blue and red chroma add to red, green and blue, in units of 1/65536, as in Windows' decoder.
CHROMA_PARTS = (0, 91881), (-22554, -46802), (116130, 0)


@dataclass
class Headers:
    """What the JPEG files of all strips have before their pixels."""

    samples: int
    sampling: tuple[int, int]  # Blocks of the first sample for each block of the others.
    tables: bytes
    second_tables: bool  # The samples after the first have the second table of each kind.

    @property
    def blocks(self) -> int:
        """How many are coded together."""
        return self.sampling[0] * self.sampling[1] + self.samples - 1

    def file(self, width: int, height: int, pixels: bytes, *beyond: tuple[int, int]) -> bytes:
        """A JPEG file, whose frame may have samples ``beyond`` those of the pixels."""
        samplings = [self.sampling, *[(1, 1)] * (self.samples - 1), *beyond]
        frame, scan = struct.pack(">BHHB", 8, height, width, len(samplings)), bytes((self.samples,))
        for index, (across, down) in enumerate(samplings):
            number = int(self.second_tables and index > 0)
            frame += bytes((index, across << 4 | down, number))
            if index < self.samples:
                scan += bytes((index, 0x11 * number))
        out = b"\xff\xd8" + self.tables + _segment(0xC0, frame)
        return out + _segment(0xDA, scan + b"\0\x3f\0") + pixels + JPEG_END


def load_old_jpeg(data: bytes, found: tiff_files.Directory, limit: int) -> StoredPixels:
    if found.ignored.get(tiff_files.JPEG_FORMAT) == tiff_files.IFD:
        raise UnreadableImage("Windows does not open a TIFF image whose JPEG file is the place of a directory")
    dpi = tiff_files.dots_per_inch(data, found)  # Not that of the JPEG file.
    start, size = found.value(data, tiff_files.JPEG_FORMAT), found.value(data, tiff_files.JPEG_LENGTH)
    if start:
        picture = load_jpeg(data[start : start + size] if size is not None else data[start:], limit)
        picture.without_alpha = False  # The decoder of TIFF gives alpha for a table to change.
        picture.dpi = dpi
        return picture
    image, exact = _described(data, found, limit)
    if image.mode == "CMYK":
        check_convertible(image.mode, "TIFF")
        picture = profiled(image, dpi)
    else:
        picture = rgba(image, dpi)
    if not exact:
        picture.approximation = REBUILT_JPEG
    return picture


def _described(data: bytes, found: tiff_files.Directory, limit: int) -> tuple[Image.Image, bool]:
    """The picture that the tags describe, and whether Windows draws the same."""
    headers = _headers(data, found)
    tiff_files.check_decoded(data, found, limit)
    tiled = tiff_files.TILE_WIDTH in found.entries
    if tiled and tiff_files.TILE_LENGTH in found.entries:
        # Tiles as wide as the picture are read like strips, and have as many rows here.
        rows = {tiff_files.ROWS_PER_STRIP: found.entries[tiff_files.TILE_LENGTH]}
        found = replace(found, entries=found.entries | rows)
    offsets = tiff_files.layout(data, found).offsets
    width, height = found.value(data, tiff_files.WIDTH), found.value(data, tiff_files.HEIGHT)
    rows, each = tiff_files.rows_per_strip(data, found), found.value(data, tiff_files.TILE_WIDTH) or width
    if max(each, height) > LARGEST_SIDE:
        raise UnreadableImage("Windows does not draw JPEG of the old kind in TIFF of sizes that JPEG does not have")
    charge_bitmap_work(len(offsets) * STRIP_WORK)
    # The columns and rows of a unit, which has all blocks that are coded together.
    across, down = SIDE * headers.sampling[0], SIDE * headers.sampling[1]
    in_row, columns = -(-each // across), -(-width // each)
    first, end = _first_place(data, found)
    exact = offsets == [first]
    image = None
    for index, offset in enumerate(offsets):
        row, column = divmod(index, columns)
        # A row of units is in the strip where it begins, of which the first is the strip's first.
        top, bottom = (min(-(-at * rows // down) * down, height) for at in (row, row + 1))
        if top == bottom:
            continue
        # The sizes of strips don't count: one that ends early goes on with what follows it.
        stop = end if (index, offset) == (0, first) else len(data)
        most = in_row * -(-(bottom - top) // down) * headers.blocks * MOST_OF_BLOCK
        pixels = data[offset : min(offset + most, stop)]
        marker = JPEG_RESTARTS.match(pixels)
        if marker:
            pixels = _counted_from(marker[0][1] + 1, pixels[marker.end() :])
        other = JPEG_MARKER.search(pixels)
        strip, repeated = _decoded_strip(headers, each, bottom - top, pixels[: other.start()] if other else pixels)
        exact = exact and repeated and not marker
        image = image or Image.new(strip.mode, (width, height))
        image.paste(strip, (column * each, top))
    return image, exact


def _first_place(data: bytes, found: tiff_files.Directory) -> tuple[int, int]:
    """Where Windows reads the first strip, and up to where."""
    (directory,) = struct.unpack_from(found.order + "I", data, 4)
    if directory != AFTER_HEADER:
        return AFTER_HEADER, directory
    (count,) = struct.unpack_from(found.order + "H", data, directory)
    return directory + 2 + 12 * count + 4, len(data)


def _restart(number: int) -> bytes:
    return bytes((0xFF, JPEG_RESTART + number % 8))


def _counted_from(first: int, pixels: bytes) -> bytes:
    """The data of a strip with its restart markers numbered as in a file of its own, where ``first`` is zero."""
    return JPEG_RESTARTS.sub(lambda marker: _restart(marker[0][1] - first), pixels)


def _headers(data: bytes, found: tiff_files.Directory) -> Headers:
    photometric = found.value(data, tiff_files.PHOTOMETRIC)
    samples = found.value(data, tiff_files.SAMPLES, 3 if photometric == tiff_files.RGB else 1)
    if (photometric, samples) not in KINDS or found.values(data, tiff_files.BITS, [1])[0] != 8:
        raise UnreadableImage("Windows does not draw JPEG of the old kind in TIFF in such samples or colour space")
    if samples > 1 and found.value(data, tiff_files.PLANAR) == 2:
        raise UnreadableImage("Windows does not draw JPEG of the old kind in TIFF whose samples are apart")
    # Windows' decoder takes the first table of each kind for the first sample and the second for the others of
    # YCbCr, and the first for all other samples. Without one of these, it draws nothing.
    count = 2 if photometric == tiff_files.YCBCR else 1
    places = [
        found.values(data, tag, [])[:count]
        for tag in (tiff_files.JPEG_Q_TABLES, tiff_files.JPEG_DC_TABLES, tiff_files.JPEG_AC_TABLES)
    ]
    if any(len(tables) < count for tables in places):
        raise UnreadableImage("Windows does not open a TIFF image in JPEG of the old kind without the tables it uses")
    out = b""
    if photometric == tiff_files.RGB:
        out += _segment(0xEE, b"Adobe\0\x64" + bytes(5))  # Or a decoder takes three samples as YCbCr.
    for number, (quantisation, *codes) in enumerate(zip(*places, strict=True)):
        out += _segment(0xDB, bytes((number,)) + data[quantisation : quantisation + 64])
        for kind, at in enumerate(codes):
            end = at + 16 + sum(data[at : at + 16])
            out += _segment(0xC4, bytes((kind << 4 | number,)) + data[at:end])
    interval = found.value(data, tiff_files.JPEG_RESTART, 0)
    if 0 < interval <= LONGEST_INTERVAL:
        out += _segment(0xDD, struct.pack(">H", interval))
    sampling = found.values(data, tiff_files.SUBSAMPLING, [])[:2]
    if photometric != tiff_files.YCBCR:
        sampling = [1, 1]
    elif len(sampling) < 2:
        sampling = [2, 2]
    if any(factor not in (1, 2, 4) for factor in sampling):
        raise UnreadableImage("Windows does not draw JPEG of the old kind in TIFF with such subsampling")
    headers = Headers(samples, (sampling[0], sampling[1]), out, count > 1)
    if headers.blocks > MOST_IN_UNIT:
        raise UnreadableImage("JPEG of the old kind in TIFF with more blocks in a unit than JPEG has, as in 4x4")
    return headers


def _decoded_strip(headers: Headers, width: int, height: int, pixels: bytes) -> tuple[Image.Image, bool]:
    """A strip, and whether its chroma is as Windows' decoder has it.

    That repeats chroma, which libjpeg blends where there is half as much of it as of the first sample, but not where
    there is a quarter. So it is read from a file with twice the columns or rows, in which another sample, that is
    not in the pixels, has twice the blocks of the first.
    """
    image = _opened(headers.file(width, height, pixels))
    across, down = headers.sampling
    if headers.sampling not in HALVES:
        return decoded(image), True
    if across == 2 and 2 * width <= LARGEST_SIDE:
        size, beyond = (2 * width, height), (4, down)
    elif down == 2 and 2 * height <= LARGEST_SIDE:
        size, beyond = (width, 2 * height), (across, 4)
    else:
        return decoded(image), False
    image.draft("L", None)
    larger = decoded(_opened(headers.file(*size, pixels, beyond)))
    # Pillow takes four samples as inks and inverts them.
    _, blue, red, _ = ImageChops.invert(larger.resize((width, height), Image.Resampling.NEAREST)).split()
    charge_bitmap_work(width * height * FILTERED_PIXEL_WORK)
    return Image.merge("RGB", [_with_chroma(decoded(image), blue, red, parts) for parts in CHROMA_PARTS]), True


def _opened(data: bytes) -> Image.Image:
    # The sizes of the picture were checked, of which this may have twice as many pixels.
    return open_image(data, "JPEG", LARGEST_SIDE**2)


def _with_chroma(level: Image.Image, blue: Image.Image, red: Image.Image, parts: tuple[int, int]) -> Image.Image:
    """Red, green or blue, in the arithmetic of Windows' decoder; that of Pillow is up to one level off."""
    of_blue, of_red = parts
    return ImageMath.lambda_eval(
        lambda of: of["convert"](
            of["level"] + (((of["blue"] - 128) * of_blue + (of["red"] - 128) * of_red + 0x8000) >> 16), "L"
        ),
        level=level,
        blue=blue,
        red=red,
    )


def _segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body
