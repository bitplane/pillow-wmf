"""JPEG files as Windows decodes them: Pillow's pixels, but of files that Pillow does not read to their end too."""

import re
from collections.abc import Collection, Iterator
from itertools import pairwise

from PIL import Image

from ..gdi import UnsupportedOperation
from . import tiff_files
from .decoding import DamagedImage, check_convertible, open_image, per_centimetre, profiled, resolution, rgba
from .pixels import REFERENCE_DPI, StoredPixels, UnreadableImage

JPEG_END = b"\xff\xd9"
JPEG_SCAN, JPEG_RESTART, JPEG_APP1, JPEG_WITHOUT_LENGTH = 0xDA, 0xD0, 0xE1, (0x01, 0xD8, 0xD9)
JPEG_FRAMES = {*range(0xC0, 0xD0)} - {0xC4, 0xC8, 0xCC}
# Markers of segments that may follow a scan: tables, restart intervals, comments and applications.
JPEG_SEGMENTS_BETWEEN_SCANS = {0xC4, 0xCC, 0xDA, 0xDB, 0xDD, 0xFE, *range(0xE0, 0xF0)}
JPEG_MARKER = re.compile(rb"\xff[^\0\xd0-\xd7\xff]")  # One that ends the pixels of a scan.
JPEG_RESTARTS = re.compile(rb"(\xff[\xd0-\xd7])")
EXIF, EXIF_STARTS = b"Exif\0\0", (b"II*\0", b"MM\0*")
EXIF_UNITS = {2: float, 3: per_centimetre}


def load_jpeg(data: bytes, limit: int) -> StoredPixels:
    data, exif = _exif_apart(data)
    data = _closed(data)
    image = open_image(data, "JPEG", limit)
    if image.mode == "CMYK":
        check_convertible(image.mode, "JPEG")
    elif image.mode not in ("L", "RGB"):
        raise UnsupportedOperation(f"JPEG images that Pillow reads as {image.mode}")
    dpi = REFERENCE_DPI
    if "jfif" not in image.info:
        # Without a JFIF segment, the resolution of an Exif one counts.
        dpi = _exif_resolution(exif)
    elif image.info.get("jfif_unit") in (1, 2):
        dpi = resolution(*image.info["jfif_density"], float if image.info["jfif_unit"] == 1 else per_centimetre)
    try:
        return _jpeg_pixels(image, dpi)
    except DamagedImage:
        # The scans that are there make a progressive picture, unless the decoder stops in one.
        if image.info.get("progressive"):
            raise UnreadableImage("Windows does not draw a progressive JPEG image whose decoding fails") from None
        # A sequential one ends at a marker that does not belong in it; the error that follows comes too late.
        end = _stray_marker(data)
        if end is not None:
            try:
                return _jpeg_pixels(open_image(data[:end] + JPEG_END, "JPEG", limit), dpi)
            except DamagedImage:
                pass
        raise UnreadableImage("Windows does not draw a JPEG image whose decoder fails before its pixels") from None


def _exif_apart(data: bytes) -> tuple[bytes, bytes]:
    """The file without its Exif segments, some of which Pillow fails to read, and what they hold."""
    found = [(start, end) for marker, start, end in _header_segments(data) if marker == JPEG_APP1]
    found = [(start, end) for start, end in found if data[start + 4 : end].startswith(EXIF)]
    exif = b"".join(data[start + 4 + len(EXIF) : end] for start, end in found)
    for start, end in reversed(found):
        data = data[:start] + data[end:]
    return data, exif


def _exif_resolution(exif: bytes) -> tuple[float, float]:
    """What Exif declares, in whole dots. One is not known without its unit, and counts as one dot if it has one but
    is itself missing or no fraction."""
    found = tiff_files.directory(exif) if exif.startswith(EXIF_STARTS) else None
    unit = EXIF_UNITS.get(found.value(exif, tiff_files.RESOLUTION_UNIT)) if found else None
    if unit is None:
        return REFERENCE_DPI
    dots = [found.fraction(exif, tag) for tag in (tiff_files.ACROSS, tiff_files.DOWN)]
    return resolution(*(1 if value is None else int(value) for value in dots), unit)


def _jpeg_pixels(image: Image.Image, dpi: tuple[float, float]) -> StoredPixels:
    if image.mode == "CMYK":
        # YCCK too, which the decoder turns into CMYK.
        return profiled(image, dpi, without_alpha=True)
    return rgba(image, dpi, without_alpha=image.mode == "RGB")


def _closed(data: bytes) -> bytes:
    """The file with as many ends of the image after it as are read, as Windows' decoder reads at its end.

    Where the data ends early, the rest of the picture is grey.
    """
    return data + JPEG_END * (max(_after_headers(data) - len(data), 0) // 2 + 2)


def _header_segments(data: bytes) -> Iterator[tuple[int, int, int]]:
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
    return max((end for _, _, end in _header_segments(data)), default=2)


def frame_marker(data: bytes) -> int | None:
    """The marker of the frame, which says how it is coded."""
    return next((marker for marker, _, _ in _header_segments(data) if marker in JPEG_FRAMES), None)


def _parts(data: bytes) -> list[tuple[int, int, int]]:
    """Marker, start and end of each segment of the file, that of a scan with its pixels."""
    starts, at = [], 2
    while (found := JPEG_MARKER.search(data, at)) and found[0] != JPEG_END:
        starts.append(found.start())
        at = found.end() + int.from_bytes(data[found.end() : found.end() + 2])
    end = found.start() if found else len(data)
    return [(data[start + 1], start, stop) for start, stop in pairwise([*starts, end])]


def _components(part: bytes) -> list[bytes]:
    """What the header of a frame or of a scan has for each component, its name first."""
    at, size = (10, 3) if part[1] in JPEG_FRAMES else (5, 2)
    found = [part[place : place + size] for place in range(at, at + size * int.from_bytes(part[at - 1 : at]), size)]
    if not found or len(found[-1]) < size:
        raise DamagedImage("a JPEG image whose headers end early")
    return found


def _frame(data: bytes) -> list[bytes]:
    """Name, sampling and table of each component."""
    frame = next((data[start:end] for marker, start, end in _parts(data) if marker in JPEG_FRAMES), None)
    if frame is None:
        raise DamagedImage("a JPEG image without a frame")
    return _components(frame)


def _refines(scan: bytes) -> bool:
    """Whether a scan gives a further bit of the mean levels of blocks: one for each component in turn, uncoded."""
    spectrum = scan[5 + 2 * len(_components(scan)) :][:3]
    return spectrum[:2] == bytes(2) and spectrum[2:] >= b"\x10"


def scanned_components(data: bytes, count: int) -> list[frozenset[int]]:
    """Which of its ``count`` components, all of them sampled alike, are in the same scans and coded together."""
    frame = _frame(data)
    names = [name for name, _, _ in frame]
    if len(set(names)) != count or len(frame) != count or any(sampling != 0x11 for _, sampling, _ in frame):
        raise DamagedImage(f"a JPEG image of other than {count} components that are sampled alike")
    parts = [data[start:end] for marker, start, end in _parts(data) if marker == JPEG_SCAN]
    scans = [[name for name, _ in _components(part)] for part in parts if not _refines(part)]
    if not scans or any(name not in names for scan in scans for name in scan):
        raise DamagedImage("a JPEG image without scans, or with one of a component that it does not have")
    return [frozenset(map(names.index, scan)) for scan in scans]


def with_components(data: bytes, kept: Collection[int]) -> bytes:
    """The file with only these components, which are coded together."""
    frame = _frame(data)
    taken = [frame[index] for index in sorted(kept)]
    names = {name for name, _, _ in taken}
    out = bytearray(data[:2])
    for marker, start, end in _parts(data):
        part = data[start:end]
        if marker in JPEG_FRAMES:
            size = (8 + 3 * len(taken)).to_bytes(2)
            part = part[:2] + size + part[4:9] + bytes([len(taken)]) + b"".join(taken)
        if marker == JPEG_SCAN:
            part = _scan_of(part, names)
        out += part
    return bytes(out + JPEG_END)


def _scan_of(part: bytes, names: Collection[int]) -> bytes:
    """The scan with only the components of these names, or nothing."""
    components = _components(part)
    kept = [index for index, (name, _) in enumerate(components) if name in names]
    if len(kept) in (0, len(components)) or not _refines(part):
        return part if len(kept) == len(components) else b""
    header = 5 + 2 * len(components)
    out = part[:2] + (6 + 2 * len(kept)).to_bytes(2) + bytes([len(kept)]) + b"".join(components[at] for at in kept)
    out += part[header : header + 3]
    for piece in JPEG_RESTARTS.split(part[header + 3 :]):
        if JPEG_RESTARTS.fullmatch(piece):
            out += piece
            continue
        piece = piece.replace(b"\xff\0", b"\xff")
        digits = f"{int.from_bytes(piece):0{8 * len(piece)}b}" if piece else ""
        blocks = [digits[at : at + len(components)] for at in range(0, len(digits), len(components))]
        bits = "".join(block[at : at + 1] for block in blocks for at in kept)
        bits += "1" * (-len(bits) % 8)
        out += bytes(int(bits[at : at + 8], 2) for at in range(0, len(bits), 8)).replace(b"\xff", b"\xff\0")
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
