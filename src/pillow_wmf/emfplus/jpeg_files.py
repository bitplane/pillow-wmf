"""JPEG files as Windows decodes them: Pillow's pixels, but of files that Pillow does not read to their end too."""

import re
from collections.abc import Callable, Iterable, Iterator
from itertools import pairwise

from PIL import Image, ImageChops

from ..budget import charge_bitmap_work
from ..gdi import UnsupportedOperation
from ..limits import FILTERED_PIXEL_WORK
from . import tiff_files
from .decoding import (
    PROFILED_WORK,
    DamagedImage,
    EncodedImage,
    Rows,
    check_convertible,
    decoded,
    open_image,
    per_centimetre,
    profiled,
    rgba,
)
from .pixels import UnreadableImage

JPEG_END = b"\xff\xd9"
JPEG_TABLES, JPEG_SCAN, JPEG_RESTART, JPEG_APP1, JPEG_WITHOUT_LENGTH = 0xC4, 0xDA, 0xD0, 0xE1, (0x01, 0xD8, 0xD9)
JPEG_PROGRESSIVE, JPEG_ADOBE = 0xC2, 0xEE
JPEG_ALONE = b"\xff\1"  # A marker without a length, which the decoder passes.
USUAL_SCANS = 32  # More than encoders write. Pillow writes 10 for colours.
SCAN_WORK = 1  # Of a pixel in each scan beyond those.
JFIF = b"\xff\xe0\0\x10JFIF\0\1\1\0\0\1\0\1\0\0"  # Three samples of such a file are in YCbCr.
JPEG_FRAMES = {*range(0xC0, 0xD0)} - {0xC4, 0xC8, 0xCC}
# Markers of segments that may follow a scan: tables, restart intervals, comments and applications.
JPEG_SEGMENTS_BETWEEN_SCANS = {0xC4, 0xCC, 0xDA, 0xDB, 0xDD, 0xFE, *range(0xE0, 0xF0)}
MOST_IN_SCAN, MOST_LEVELS = 4, 64  # The components that are coded together, and the levels of a block.
JPEG_MARKER = re.compile(rb"\xff[^\0\xd0-\xd7\xff]")  # One that ends the pixels of a scan.
JPEG_RESTARTS = re.compile(rb"(\xff[\xd0-\xd7])")
EXIF, EXIF_STARTS = b"Exif\0\0", (b"II*\0", b"MM\0*")
JFIF_UNITS, EXIF_UNITS = {1: float, 2: per_centimetre}, {2: float, 3: per_centimetre}


def read_jpeg(data: bytes, limit: int, read: Callable[[bytes], Rows] | None = None) -> EncodedImage:
    """The picture as Pillow has it, unless ``read`` makes it of the file."""
    data, exif = _exif_apart(data)
    data = _closed(data)
    image = open_image(data, "JPEG")
    if image.mode == "CMYK":
        check_convertible(image.mode, "JPEG")
    elif image.mode not in ("L", "RGB"):
        raise UnsupportedOperation(f"JPEG images that Pillow reads as {image.mode}")
    # YCCK is CMYK here too, into which the decoder turns it.
    convert, work = (profiled, PROFILED_WORK) if image.mode == "CMYK" else (rgba, FILTERED_PIXEL_WORK)

    def whole(data: bytes) -> Rows:
        charge_scans(data)
        return convert(open_image(data, "JPEG"))

    read = read or whole

    def rows() -> Rows:
        try:
            return read(data)
        except DamagedImage:
            # The scans that are there make a progressive picture, unless the decoder stops in one.
            if image.info.get("progressive"):
                raise UnreadableImage("Windows does not draw a progressive JPEG image whose decoding fails") from None
            # A sequential one ends at a marker that does not belong in it; the error that follows comes too late.
            end = _stray_marker(data)
            if end is not None:
                try:
                    return read(data[:end] + JPEG_END)
                except DamagedImage:
                    pass
            raise UnreadableImage("Windows does not draw a JPEG image whose decoder fails before its pixels") from None

    # Without a JFIF segment, the resolution of an Exif one counts.
    dots = _exif_dots(exif)
    if "jfif" in image.info:
        unit = JFIF_UNITS.get(image.info.get("jfif_unit"))
        dots = (*image.info["jfif_density"], unit) if unit else (None, None)
    return EncodedImage(image.size, rows, dots, without_alpha=image.mode != "L", work=work)


def charge_scans(data: bytes) -> None:
    """The work of the scans of a file before it is decoded, if there are more than usual: each goes over the whole
    picture, and may take only a few bytes for it."""
    parts = parts_of(data)
    sizes = [data[start + 5 : start + 9] for marker, start, _ in parts if marker in JPEG_FRAMES]
    pixels = max((int.from_bytes(size[:2]) * int.from_bytes(size[2:]) for size in sizes), default=0)
    scans = sum(marker == JPEG_SCAN for marker, _, _ in parts)
    charge_bitmap_work(pixels * max(scans - USUAL_SCANS, 0) * SCAN_WORK)


def _exif_apart(data: bytes) -> tuple[bytes, bytes]:
    """The file without its Exif segments, some of which Pillow fails to read, and what they hold."""
    found = [(start, end) for marker, start, end in header_segments(data) if marker == JPEG_APP1]
    found = [(start, end) for start, end in found if data[start + 4 : end].startswith(EXIF)]
    exif = b"".join(data[start + 4 + len(EXIF) : end] for start, end in found)
    for start, end in reversed(found):
        data = data[:start] + data[end:]
    return data, exif


def _exif_dots(exif: bytes) -> tuple:
    """The resolution that Exif declares, in whole dots. One is not known without its unit, and counts as one dot if it
    has one but is itself missing or no fraction."""
    found = tiff_files.directory(exif) if exif.startswith(EXIF_STARTS) else None
    unit = EXIF_UNITS.get(found.value(exif, tiff_files.RESOLUTION_UNIT)) if found else None
    if unit is None:
        return None, None
    dots = [found.fraction(exif, tag) for tag in (tiff_files.ACROSS, tiff_files.DOWN)]
    return *(1 if value is None else int(value) for value in dots), unit


def _closed(data: bytes) -> bytes:
    """The file with ends of the image after it, which Windows' decoder reads on and on where the data ends early. The
    rest of the picture is grey, or has the scans before."""
    # As many as complete the longest of segments.
    return data + JPEG_END * 0x8001


def header_segments(data: bytes) -> Iterator[tuple[int, int, int]]:
    """Marker, start and end of each segment before the pixels, the last of which is the header of the first scan."""
    at, marker = 2, 0
    while marker != JPEG_SCAN and at + 4 <= len(data) and data[at] == 0xFF and data[at + 1] not in JPEG_WITHOUT_LENGTH:
        if data[at + 1] == 0xFF:
            at += 1  # Any number of these may be before a marker.
            continue
        start, marker = at, data[at + 1]
        at += 2 + int.from_bytes(data[at + 2 : at + 4])
        yield marker, start, at


def _after_headers(data: bytes) -> int:
    """Where the segments before the pixels end."""
    return max((end for _, _, end in header_segments(data)), default=2)


def frame_marker(data: bytes) -> int | None:
    """The marker of the frame, which says how it is coded."""
    return next((marker for marker, _, _ in header_segments(data) if marker in JPEG_FRAMES), None)


def samplings(data: bytes) -> tuple[tuple[int, int], ...]:
    """How many blocks of each component are together, across and down, or nothing without a frame."""
    for marker, start, end in header_segments(data):
        if marker in JPEG_FRAMES:
            return tuple(divmod(factors, 16) for _, factors, _ in components_of(data[start:end]))
    return ()


def frame_size(data: bytes) -> tuple[int, int] | None:
    """The columns and rows that a file declares, or nothing without a frame."""
    for marker, start, _ in header_segments(data):
        if marker in JPEG_FRAMES:
            return int.from_bytes(data[start + 7 : start + 9]), int.from_bytes(data[start + 5 : start + 7])
    return None


def first_rows(data: bytes, rows: int) -> bytes:
    """The file with no more rows than these, as the decoder of TIFF takes one that has more than its strip."""
    start = next(start for marker, start, _ in header_segments(data) if marker in JPEG_FRAMES)
    return data[: start + 5] + rows.to_bytes(2) + data[start + 7 :]


def in_one_scan(data: bytes) -> bool:
    """Whether the first scan has all of each component."""
    parts = {marker: data[start:end] for marker, start, end in header_segments(data)}
    counts = {len(components_of(part)) for marker, part in parts.items() if marker in {JPEG_SCAN, *JPEG_FRAMES}}
    return JPEG_PROGRESSIVE not in parts and len(counts) < 2


def scanned(data: bytes) -> set[int]:
    """The names of the components that any scan has."""
    scans = (data[start:end] for marker, start, end in parts_of(data) if marker == JPEG_SCAN)
    return {name for scan in scans for name, _ in components_of(scan)}


def in_ycbcr(data: bytes) -> bytes:
    """The file with its three samples in YCbCr, whatever it says they mean."""
    headers = b"".join(data[start:end] for marker, start, end in header_segments(data) if marker != JPEG_ADOBE)
    return data[:2] + JFIF + headers + data[_after_headers(data) :]


def in_ycck(data: bytes) -> bool:
    """Whether the file says that its four samples are inks turned into YCbCr and black."""
    marks = [data[start + 4 : end] for marker, start, end in header_segments(data) if marker == JPEG_ADOBE]
    return any(mark.startswith(b"Adobe") and mark[11:12] == b"\2" for mark in marks)


def samples_of(data: bytes, *, converted: bool, halved: bool = False) -> Image.Image:
    """The picture of a file in YCbCr ``converted`` to RGB, or its samples as they are, whatever it says they mean.

    In a picture ``halved`` both ways, samples that are stored in half the size are those that are stored.
    """
    charge_scans(data)
    image = open_image(_closed(in_ycbcr(data)), "JPEG")
    if not converted:
        image.draft("YCbCr", (image.width / 2, image.height / 2) if halved else None)
    if decoded(image).mode == "YCbCr":
        return Image.frombytes("RGB", image.size, image.tobytes())
    return ImageChops.invert(image) if image.mode == "CMYK" else image  # Pillow takes inks to be stored inverted.


def first_sample(data: bytes) -> Image.Image:
    """That of a file, without the work for the others if they are colours."""
    charge_scans(data)
    image = open_image(_closed(in_ycbcr(data)), "JPEG")
    image.draft("L", None)
    return ImageChops.invert(image.getchannel(0)) if decoded(image).mode == "CMYK" else image


def parts_of(data: bytes) -> list[tuple[int, int, int]]:
    """Marker, start and end of each segment of the file, that of a scan with its pixels."""
    starts, at = [], 2
    while (found := JPEG_MARKER.search(data, at)) and found[0] != JPEG_END:
        starts.append(found.start())
        at = found.end()
        if found[0] != JPEG_ALONE:
            at += int.from_bytes(data[at : at + 2])
    end = found.start() if found else len(data)
    return [(data[start + 1], start, stop) for start, stop in pairwise([*starts, end])]


def up_to_end(data: bytes) -> tuple[bytes, bool]:
    """The file without what follows its picture, and whether that is the marker of its end. In a damaged one it may be
    another scan after that of all components."""
    parts, count, whole = parts_of(data), b"", False
    for marker, start, _ in parts:
        if marker in JPEG_FRAMES and marker != JPEG_PROGRESSIVE:
            count = data[start + 9 : start + 10]
        elif marker == JPEG_SCAN:
            if whole:
                return data[:start], False
            whole = data[start + 4 : start + 5] == count
    end = parts[-1][2] if parts else len(data)
    return data[:end], data[end : end + 2] == JPEG_END


def components_of(part: bytes) -> list[bytes]:
    """What the header of a frame or of a scan has for each component, its name first."""
    at, size = (10, 3) if part[1] in JPEG_FRAMES else (5, 2)
    found = [part[place : place + size] for place in range(at, at + size * int.from_bytes(part[at - 1 : at]), size)]
    if not found or len(found[-1]) < size:
        raise DamagedImage("a JPEG image whose headers end early")
    return found


def _frame(data: bytes) -> list[bytes]:
    """Name, sampling and table of each component."""
    frame = next((data[start:end] for marker, start, end in parts_of(data) if marker in JPEG_FRAMES), None)
    if frame is None:
        raise DamagedImage("a JPEG image without a frame")
    return components_of(frame)


def with_component(files: Iterable[bytes], tables: bytes, index: int, count: int) -> list[bytes]:
    """Each file with only this one of its ``count`` components, all of them sampled alike, as the last of four. The
    first three mean nothing: they are there for those that are coded together with it, which are no more.

    ``tables`` is a file of those that all have.
    """
    codes: dict[int, tuple[int, int]] = {}
    for marker, start, end in parts_of(tables):
        if marker == JPEG_TABLES:
            codes |= _first_codes(tables[start:end])
    return [_with_component(data, index, count, codes) for data in files]


def _with_component(data: bytes, index: int, count: int, codes: dict[int, tuple[int, int]]) -> bytes:
    frame = _frame(data)
    names = [name for name, _, _ in frame]
    if len(set(names)) != count or len(frame) != count or any(sampling != 0x11 for _, sampling, _ in frame):
        raise DamagedImage(f"a JPEG image of other than {count} components that are sampled alike")
    progressive = frame_marker(data) == JPEG_PROGRESSIVE
    out, begun = bytearray(data[:2]), False
    for marker, start, end in parts_of(data):
        part = data[start:end]
        if marker in JPEG_FRAMES:
            components = b"".join(bytes([name]) + frame[index][1:] for name in range(MOST_IN_SCAN))
            part = part[:2] + (8 + len(components)).to_bytes(2) + part[4:9] + bytes([MOST_IN_SCAN]) + components
        elif marker == JPEG_TABLES:
            codes |= _first_codes(part)
        elif marker == JPEG_SCAN:
            scan = [name for name, _ in components_of(part)]
            if len(scan) > MOST_IN_SCAN or len({*scan} & {*names}) < len(scan):
                raise DamagedImage("a JPEG image with a scan of components that it does not have, or of too many")
            if not begun:
                # Without data it leaves the first three grey. After it the decoder expects further scans, which it
                # does not after one of all four. Refining the mean levels takes no tables, which may not be there yet.
                spectrum = b"\0\0\x10" if progressive else b"\0\x3f\0"
                out += scan_header([(name, part[6]) for name in range(MOST_IN_SCAN - 1)], spectrum)
                begun = True
            if names[index] not in scan:
                continue
            part = _with_last(part, scan.index(names[index]), progressive, codes)
        out += part
    if not begun:
        raise DamagedImage("a JPEG image without scans")
    return bytes(out + JPEG_END)


def scan_header(components: Iterable[tuple[int, int]], spectrum: bytes) -> bytes:
    listed = b"".join(map(bytes, components))
    return bytes([0xFF, JPEG_SCAN]) + (6 + len(listed)).to_bytes(2) + bytes([len(listed) // 2]) + listed + spectrum


def _with_last(part: bytes, at: int, progressive: bool, codes: dict[int, tuple[int, int]]) -> bytes:
    """The scan with its component at ``at`` as the last one of the frame."""
    tables, last = [table for _, table in components_of(part)], MOST_IN_SCAN - 1
    header = 5 + 2 * len(tables)
    spectrum, pixels = part[header : header + 3], part[header + 3 :]
    if len(tables) < MOST_IN_SCAN:
        names = [last if index == at else index for index in range(len(tables))]
        return scan_header(zip(names, tables, strict=True), spectrum) + pixels
    # The decoder takes four only in the order of the frame. With other blocks before the first, those of this one
    # get to the end of each four.
    before = tables[at + 1 :]
    if progressive and spectrum[2:] >= b"\x10":
        bits = len(before)  # One bit refines a block.
    else:
        bits = sum(_bits_of_block(codes, table, progressive) for table in before)
    return scan_header(enumerate(before + tables[: at + 1]), spectrum) + _with_zero_bits(pixels, bits)


def _first_codes(part: bytes) -> dict[int, tuple[int, int]]:
    """The length of the first code of each Huffman table in a segment, all of whose bits are zero, and its symbol."""
    found, at = {}, 4
    while at + 17 < len(part):
        counts = part[at + 1 : at + 17]
        if any(counts):
            found[part[at]] = next(length for length, number in enumerate(counts, 1) if number), part[at + 17]
        at += 17 + sum(counts)
    return found


def _bits_of_block(codes: dict[int, tuple[int, int]], tables: int, progressive: bool) -> int:
    """How many bits of zero make up a block, or its mean level alone in a progressive file."""
    try:
        length, size = codes[tables >> 4]
        bits, at = length + size, MOST_LEVELS if progressive else 1
        length, symbol = (0, 0) if progressive else codes[0x10 | tables & 15]
    except KeyError:
        raise DamagedImage("a JPEG image without the tables of a scan") from None
    while at < MOST_LEVELS:
        run, size = divmod(symbol, 16)
        bits += length + size
        # Without a size, the code is of 16 levels of zero or ends the block.
        at += run + 1 if size or run == 15 else MOST_LEVELS
    return bits


def _with_zero_bits(pixels: bytes, bits: int) -> bytes:
    """The data of a scan with so many more bits at the start and after each restart."""
    out, spare = b"", -bits % 8
    for piece in JPEG_RESTARTS.split(pixels):
        if not JPEG_RESTARTS.fullmatch(piece):
            piece = piece.replace(b"\xff\0", b"\xff")
            number = (int.from_bytes(piece) + 1 << spare) - 1  # The last bits are ones.
            piece = number.to_bytes(len(piece) + (bits + spare) // 8).replace(b"\xff", b"\xff\0")
        out += piece
    return out


def _stray_marker(data: bytes) -> int | None:
    """Where the first marker lies among the pixels that the decoder does not take there."""
    at = _after_headers(data)
    while at < len(data) - 1:
        if data[at] != 0xFF or data[at + 1] in (0, 0xFF) or JPEG_RESTART <= data[at + 1] < JPEG_RESTART + 8:
            at += 1
            continue
        marker = data[at + 1]
        if marker == JPEG_END[1]:
            return None
        if marker not in JPEG_SEGMENTS_BETWEEN_SCANS:
            return at
        at += 2 + int.from_bytes(data[at + 2 : at + 4])
    return None
