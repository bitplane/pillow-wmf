"""JPEG files as Windows decodes them: Pillow's pixels, but of files that Pillow does not read to their end too."""

from collections.abc import Iterator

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
