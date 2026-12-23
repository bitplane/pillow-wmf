"""TIFF images in JPEG of the old kind: a JPEG file inside the TIFF file, or the parts of one in tags.

The file is where JPEGInterchangeFormat points, with or without its length.
Without that place, the tables are where other tags point, and each strip or
tile holds the pixels of a JPEG file of its own, without a header.
"""

import re
import struct
from dataclasses import dataclass, replace
from functools import cached_property, partial
from itertools import islice

from PIL import Image, ImageChops

from ..budget import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK
from . import jpeg_blocks, tiff_files
from .decoding import PROFILED_WORK, EncodedImage, Rows, check_convertible, decoded, open_image, profiled, rgba
from .jpeg_blocks import BLOCK_WORK, READING_WORK, SIDE, Plane, restart, segment
from .jpeg_files import (
    JPEG_END,
    JPEG_MARKER,
    JPEG_RESTARTS,
    first_sample,
    in_one_scan,
    in_ycbcr,
    in_ycck,
    read_jpeg,
    samples_of,
    samplings,
)
from .jpeg_read_ahead import END, MOST_AHEAD, Codes, huffman_codes, marker_ahead
from .pixels import UnreadableImage

# Windows ignores the offset of the first strip: it reads on after the header of the file, or after the directory if
# that is there, and so draws tables or other bytes as pixels in files that begin with those. It counts restart
# intervals from one strip to the next, and goes wrong without the marker that is due; and it draws the last of several
# tiles over the whole picture, or nothing but black. Such files have the picture that their tags describe here.
REBUILT_JPEG = "JPEG of the old kind in TIFF rebuilt from the tables in its tags, where Windows draws something else"
# The colour spaces that Windows draws, each with so many samples.
KINDS = {(tiff_files.GREY, 1), (tiff_files.RGB, 3), (tiff_files.YCBCR, 3), (tiff_files.SEPARATED, 4)}
AFTER_HEADER = 8
MOST_OF_BLOCK = 512  # Bytes, which 64 levels of 27 bits don't reach, even with a zero after each byte.
LONGEST_INTERVAL = 0xFFFF
LARGEST_SIDE = 65500  # Of the pictures that Windows' decoder reads, and Pillow's.
STRIP_WORK = 8000  # Of a strip or tile as a JPEG file, whatever its size.
ANY_MARKER = re.compile(rb"\xff[^\0]")
FIRST_INTERVAL, EVERYTHING = 1, 2  # What Windows' decoder loses of a strip.
# To red, green and blue from a level, blue and red chroma, as in Windows' decoder; Pillow's is up to one level off. The
# single precision that Pillow uses is exact for these.
FROM_YCBCR = [
    part / 65536
    for level, *chroma in ((65536, 0, 91881), (65536, -22554, -46802), (65536, 116130, 0))
    for part in (level, *chroma, -128 * sum(chroma))
]
# How many blocks the first sample has for each one of the others where libjpeg blends those, across and down.
BLENDED = {(2, 1), (1, 2), (2, 2)}


@dataclass
class Strip:
    column: int
    top: int
    bottom: int
    units: int
    start: int
    stop: int  # Where its pixels end at the latest.
    end: int  # Of the data that Windows' decoder has for it.


@dataclass
class Headers:
    """What the JPEG files of all strips have before their pixels."""

    samples: int
    sampling: tuple[int, int]  # Blocks of the first sample for each block of the others.
    tables: bytes
    second_tables: bool  # The samples after the first have the second table of each kind.
    codes: list[tuple[Codes, Codes]]

    @property
    def blocks(self) -> int:
        """How many are coded together."""
        return self.sampling[0] * self.sampling[1] + self.samples - 1

    @property
    def work(self) -> int:
        """Of a pixel, besides that of reading its blocks."""
        return PROFILED_WORK if self.samples == 4 else FILTERED_PIXEL_WORK

    @property
    def codes_of_blocks(self) -> list[tuple[Codes, Codes]]:
        others = self.samples - 1
        return self.codes[:1] * (self.blocks - others) + self.codes[-1:] * others

    @cached_property
    def steps_of_blocks(self) -> list[tuple[int, jpeg_blocks.Steps, jpeg_blocks.Steps]]:
        """The number of the sample of each block, and how its codes are read."""
        steps = [(jpeg_blocks.level_steps(levels), jpeg_blocks.slope_steps(others)) for levels, others in self.codes]
        first = [(0, *steps[0])] * (self.blocks - self.samples + 1)
        return first + [(sample, *steps[-1]) for sample in range(1, self.samples)]

    @property
    def grey_without_data(self) -> bool:
        """Whether zeros, which a decoder takes when it has no more data, are codes for levels of zero."""
        return not any(codes.get((length, 0)) for pair in self.codes for codes in pair for length in range(1, 17))

    def file_of_sample(self, sample: int, lines: list[bytes], blocks: int) -> bytes:
        """A grey JPEG file of lines of so many blocks, each of which is a restart interval."""
        number = int(self.second_tables and sample > 0)
        height, width = (min(SIDE * count, LARGEST_SIDE) for count in (len(lines), blocks))
        frame = struct.pack(">BHHB", 8, height, width, 1) + bytes((0, 0x11, number))
        out = b"\xff\xd8" + self.tables + segment(0xC4, b"\2" + jpeg_blocks.LEVEL_TABLE) + segment(0xC0, frame)
        out += segment(0xDD, struct.pack(">H", blocks)) + segment(0xDA, bytes((1, 0, 0x20 | number, 0, 0x3F, 0)))
        return out + jpeg_blocks.intervals(lines) + JPEG_END


def read_old_jpeg(data: bytes, found: tiff_files.Directory, limit: int) -> EncodedImage:
    if found.ignored.get(tiff_files.JPEG_FORMAT) == tiff_files.IFD:
        raise UnreadableImage("Windows does not open a TIFF image whose JPEG file is the place of a directory")
    dots = tiff_files.dots(data, found)  # Not that of the JPEG file.
    start, size = found.value(data, tiff_files.JPEG_FORMAT), found.value(data, tiff_files.JPEG_LENGTH)
    if start:
        file = data[start : start + size] if size is not None else data[start:]
        return replace(_from_file(file, limit, *_kind(data, found)), dots=dots)
    headers = _headers(data, found)

    def rows() -> Rows:
        image, exact = _described(data, found, headers, limit)
        if image.mode == "CMYK":
            check_convertible(image.mode, "TIFF")
            drawn = profiled(image)
        else:
            drawn = rgba(image)
        return drawn if exact else drawn._replace(approximation=REBUILT_JPEG)

    return EncodedImage(tiff_files.picture_size(data, found), rows, dots, work=headers.work)


def _from_file(file: bytes, limit: int, photometric: int, samples: int) -> EncodedImage:
    """A JPEG file as the decoder of TIFF reads it. It takes more blocks together than that of JPEG files, but fewer
    kinds of files, and the tags say what the samples mean."""
    if photometric == tiff_files.YCBCR:
        file = in_ycbcr(file)
    sampled = samplings(file)
    blended = len(sampled) > 1 and sampled[0] in BLENDED
    # It gives alpha for a table to change.
    picture = replace(read_jpeg(file, limit, partial(_repeated, photometric) if blended else None), without_alpha=False)
    if len(sampled) != samples or 3 in sampled[0] or {*sampled[1:]} - {(1, 1)}:
        raise UnreadableImage("Windows does not open JPEG of the old kind in TIFF whose samples are not like that")
    if not in_one_scan(file):  # The decoder leaves nothing but zeros.
        zeros = Image.new({1: "L", 3: "RGB", 4: "CMYK"}[samples], picture.size)
        return replace(picture, decode=lambda: (profiled if zeros.mode == "CMYK" else rgba)(zeros))
    rgb, (across, down) = photometric == tiff_files.RGB, sampled[0]
    if blended or not rgb and across * down + samples - 1 <= jpeg_blocks.MOST_TOGETHER:
        return picture

    def rows() -> Rows:
        apart = jpeg_blocks.with_scans_apart(file)
        return rgba(samples_of(apart, converted=False)) if rgb else read_jpeg(apart, limit).decode()

    return replace(picture, decode=rows)


def _repeated(photometric: int, file: bytes) -> Rows:
    """The picture of a file with the samples after the first repeated, where libjpeg blends them."""
    first, others = first_sample(file), jpeg_blocks.reduced_samples(file)
    ycbcr = photometric == tiff_files.YCBCR or photometric != tiff_files.RGB and in_ycck(file)
    image = _picture([first, *others], first.size, samplings(file)[0], ycbcr=ycbcr)
    return profiled(image) if image.mode == "CMYK" else rgba(image)


def _described(data: bytes, found: tiff_files.Directory, headers: Headers, limit: int) -> tuple[Image.Image, bool]:
    """The picture that the tags describe, and whether Windows draws the same."""
    width, height = tiff_files.picture_size(data, found)
    tile = found.value(data, tiff_files.TILE_WIDTH), found.value(data, tiff_files.TILE_LENGTH)
    tiff_files.check_decoded((width, height), tile if all(tile) else None, 8 * headers.samples, limit)
    tiled = tiff_files.TILE_WIDTH in found.entries
    if tiled and tiff_files.TILE_LENGTH in found.entries:
        # Tiles are read like strips, and have as many rows here.
        rows = {tiff_files.ROWS_PER_STRIP: found.entries[tiff_files.TILE_LENGTH]}
        found = replace(found, entries=found.entries | rows)
    offsets = tiff_files.layout(data, found).offsets
    rows, each = tiff_files.rows_per_strip(data, found), found.value(data, tiff_files.TILE_WIDTH) or width
    if max(width, height) > LARGEST_SIDE:
        raise UnreadableImage(f"Windows does not draw JPEG of the old kind in TIFF of more than {LARGEST_SIDE} pixels")
    if len(offsets) == 1:  # Windows reads the units of a single tile as if it was as wide as the picture.
        each = width
    charge_bitmap_work(len(offsets) * STRIP_WORK)
    # The columns and rows of a unit, which has all blocks that are coded together.
    across, down = SIDE * headers.sampling[0], SIDE * headers.sampling[1]
    in_row, columns = -(-each // across), -(-width // each)
    first, first_end = _first_place(data, found)
    strips = []
    for index, offset in enumerate(offsets):
        row, column = divmod(index, columns)
        # A row of units is in the strip where it begins, of which the first is the strip's first.
        top, bottom = (min(-(-at * rows // down) * down, height) for at in (row, row + 1))
        if top < bottom:
            units = in_row * -(-(bottom - top) // down)
            # The sizes of strips don't count: one that ends early goes on with what follows it.
            end = first_end if (index, offset) == (0, first) else len(data)
            stop = min(offset + units * headers.blocks * MOST_OF_BLOCK, end)
            strips.append(Strip(column * each, top, bottom, units, offset, stop, end))
    known = offsets[0] == first and not (tiled and len(offsets) > 1)
    interval, image = _restart_interval(data, found), None
    spoiled = _spoiled(data, headers, strips, interval) if known else None
    for strip, lost in zip(strips, spoiled or [0] * len(strips), strict=True):
        pixels = data[strip.start : strip.stop]
        marker = JPEG_RESTARTS.match(pixels)
        if marker:
            pixels = _counted_from(marker[0][1] + 1, pixels[marker.end() :])
        other = JPEG_MARKER.search(pixels)
        pixels = pixels[: other.start()] if other else pixels
        if lost:  # An interval without data is what the decoder has then, too.
            after = JPEG_RESTARTS.search(pixels) if lost == FIRST_INTERVAL else None
            pixels = pixels[after.start() :] if after else b""
        size = min(each, width - strip.column), strip.bottom - strip.top
        part = _decoded_strip(headers, size, in_row, pixels, interval)
        image = image or Image.new(part.mode, (width, height))
        image.paste(part, (strip.column, strip.top))
    return image, spoiled is not None


def _spoiled(data: bytes, headers: Headers, strips: list[Strip], interval: int) -> list[int] | None:
    """What Windows' decoder loses of each strip, or None where that was not seen.

    It reads ahead at the end of a strip. If it meets the restart marker of the next strip there, it finds no pixels
    in the first interval of that one, and goes on at the next marker. If it meets the end of an image or of the data,
    it finds no more pixels at all.
    """
    if interval >= sum(strip.units for strip in strips):
        interval = 0
    out, lost, begun = [], 0, 0
    for strip, following in zip(strips, [*strips[1:], None], strict=True):
        out.append(lost)
        number, inside = divmod(begun, interval) if interval else (0, 0)
        begun += strip.units
        pixels = data[strip.start : strip.stop]
        due, marker = restart(number - 1) if number else b"", JPEG_RESTARTS.match(pixels)
        if inside or (marker[0] if marker else b"") != due:
            return None
        if lost == EVERYTHING or not following:
            continue
        at, units = len(due), strip.units
        if interval:
            more = (units - 1) // interval
            markers = list(islice(JPEG_RESTARTS.finditer(pixels, at), more))
            if [marker[0] for marker in markers] != [restart(number + index) for index in range(more)]:
                return None
            units -= more * interval
            if markers:
                at = markers[-1].end()
            elif lost:  # The decoder is still at the marker of this strip, and looks for the next.
                lost = 0
                continue
        ahead = _marker_ahead(data, headers, strip, strip.start + at, units, following.start)
        if ahead is None:
            lost = 0
        elif ahead == END and headers.grey_without_data:
            lost = EVERYTHING
        elif interval and ahead == restart(begun // interval - 1)[1]:
            lost = FIRST_INTERVAL
        else:
            return None
    return out


def _marker_ahead(data: bytes, headers: Headers, strip: Strip, start: int, units: int, following: int) -> int | None:
    # Few strips have a marker so near that their codes must be read to tell.
    reach = min(following + MOST_AHEAD if following > start else strip.stop, strip.end)
    if reach < strip.end and not ANY_MARKER.search(data, start, reach + 1):
        return None
    charge_bitmap_work((reach - start) * READING_WORK)
    return marker_ahead(data, start, strip.end, headers.codes_of_blocks, units)


def _first_place(data: bytes, found: tiff_files.Directory) -> tuple[int, int]:
    """Where Windows reads the first strip, and up to where."""
    (directory,) = struct.unpack_from(found.order + "I", data, 4)
    if directory != AFTER_HEADER:
        return AFTER_HEADER, directory
    (count,) = struct.unpack_from(found.order + "H", data, directory)
    return directory + 2 + 12 * count + 4, len(data)


def _counted_from(first: int, pixels: bytes) -> bytes:
    """The data of a strip with its restart markers numbered as in a file of its own, where ``first`` is zero."""
    return JPEG_RESTARTS.sub(lambda marker: restart(marker[0][1] - first), pixels)


def _kind(data: bytes, found: tiff_files.Directory) -> tuple[int, int]:
    """The colour space and the number of samples."""
    photometric = found.value(data, tiff_files.PHOTOMETRIC)
    samples = found.value(data, tiff_files.SAMPLES, 3 if photometric == tiff_files.RGB else 1)
    if (photometric, samples) not in KINDS:
        raise UnreadableImage("Windows does not draw JPEG of the old kind in TIFF in such samples or colour space")
    return photometric, samples


def _headers(data: bytes, found: tiff_files.Directory) -> Headers:
    photometric, samples = _kind(data, found)
    if found.values(data, tiff_files.BITS, [1])[0] != 8:
        raise UnreadableImage("Windows does not draw JPEG of the old kind in TIFF of other than 8 bits")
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
    out, tables = b"", []
    for number, (quantisation, *codes) in enumerate(zip(*places, strict=True)):
        out += segment(0xDB, bytes((number,)) + data[quantisation : quantisation + 64])
        levels, others = (data[at : at + 16 + sum(data[at : at + 16])] for at in codes)
        out += segment(0xC4, bytes((number,)) + levels) + segment(0xC4, bytes((0x10 | number,)) + others)
        tables.append((huffman_codes(levels), huffman_codes(others)))
    sampling = found.values(data, tiff_files.SUBSAMPLING, [])[:2]
    if photometric != tiff_files.YCBCR:
        sampling = [1, 1]
    elif len(sampling) < 2:
        sampling = [2, 2]
    if any(factor not in (1, 2, 4) for factor in sampling):
        raise UnreadableImage("Windows does not draw JPEG of the old kind in TIFF with such subsampling")
    return Headers(samples, (sampling[0], sampling[1]), out, count > 1, tables)


def _restart_interval(data: bytes, found: tiff_files.Directory) -> int:
    interval = found.value(data, tiff_files.JPEG_RESTART, 0)
    return interval if interval <= LONGEST_INTERVAL else 0


def _decoded_strip(headers: Headers, size: tuple[int, int], in_row: int, pixels: bytes, interval: int) -> Image.Image:
    """A strip from a picture of each sample, as libjpeg has other limits than Windows' decoder, blends chroma that
    this one repeats, and goes on elsewhere after damage."""
    (width, height), (across, down) = size, headers.sampling
    seen, units = -(-width // (SIDE * across)), in_row * -(-height // (SIDE * down))
    charge_bitmap_work(len(pixels) * READING_WORK + units * headers.blocks * BLOCK_WORK)
    sorts = [Plane(across, down, seen * across)] + [Plane(1, 1, seen)] * (headers.samples - 1)
    blocks = jpeg_blocks.read_units(pixels, headers.steps_of_blocks, units, interval)
    lines = jpeg_blocks.read_lines(blocks, in_row, sorts, jpeg_blocks.with_levels)
    planes = [
        decoded(open_image(headers.file_of_sample(sample, lines[sample], sort.columns), "JPEG"))
        for sample, sort in enumerate(sorts)
    ]
    # Those of blue and red chroma have other tables.
    return _picture(planes, size, headers.sampling, ycbcr=headers.second_tables)


def _picture(
    planes: list[Image.Image], size: tuple[int, int], sampling: tuple[int, int], *, ycbcr: bool
) -> Image.Image:
    """The picture of the first sample and of others that are repeated so often across and down. Inks may be in YCbCr,
    too, and are the other way round, as Pillow has them."""
    (width, height), (across, down) = size, sampling
    box = 0, 0, width / across, height / down
    first, *others = planes
    planes = [first.crop((0, 0, *size)), *(plane.resize(size, Image.Resampling.NEAREST, box) for plane in others)]
    if len(planes) == 1:
        return planes[0]
    *black, colours = *planes[3:], Image.merge("RGB", planes[:3])
    if ycbcr:
        colours = colours.convert("RGB", FROM_YCBCR)
    if not black:
        return colours
    inks = colours if ycbcr else ImageChops.invert(colours)
    return Image.merge("CMYK", [*inks.split(), *map(ImageChops.invert, black)])
