"""JPEG files as Windows decodes them: Pillow's pixels, but of files that Pillow does not read to their end too."""

from PIL import Image
from PIL.TiffImagePlugin import IFDRational

from .decoding import DamagedImage, check_convertible, open_image, per_centimetre, profiled, resolution, rgba
from .pixels import REFERENCE_DPI, StoredPixels, UnreadableImage

JPEG_END = b"\xff\xd9"
JPEG_SCAN, JPEG_RESTART, JPEG_WITHOUT_LENGTH = 0xDA, 0xD0, (0x01, 0xD8, 0xD9, 0xFF)
# Markers of segments that may follow a scan: tables, restart intervals, comments and applications.
JPEG_SEGMENTS_BETWEEN_SCANS = {0xC4, 0xCC, 0xDA, 0xDB, 0xDD, 0xFE, *range(0xE0, 0xF0)}
EXIF_DENSITY, EXIF_UNIT = (282, 283), 296


def load_jpeg(data: bytes, limit: int) -> StoredPixels:
    data = _closed(data)
    image = open_image(data, "JPEG", limit)
    if image.mode == "CMYK":
        check_convertible(image.mode, "JPEG")
    elif image.mode not in ("L", "RGB"):
        raise UnreadableImage(f"Pillow reads JPEG files only as L, RGB and CMYK, not {image.mode}")
    unit, density = image.info.get("jfif_unit"), image.info.get("jfif_density", (0, 0))
    if "jfif" not in image.info:
        # Without a JFIF segment, the resolution of an Exif one counts.
        exif = image.getexif()
        unit = {2: 1, 3: 2}.get(exif.get(EXIF_UNIT, 2))
        density = tuple(_exif_dots(exif.get(tag, 0)) for tag in EXIF_DENSITY)
    dpi = REFERENCE_DPI
    if unit in (1, 2):
        dpi = resolution(*density, float if unit == 1 else per_centimetre)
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


def _exif_dots(value):
    """An Exif resolution; Windows takes a few dots at most for one over zero, which are not nothing."""
    return 1 if isinstance(value, IFDRational) and value.denominator == 0 else value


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


def _after_headers(data: bytes) -> int:
    """Where the segments before the pixels end: after the header of the first scan."""
    at = 2
    while at + 4 <= len(data) and data[at] == 0xFF and data[at + 1] not in JPEG_WITHOUT_LENGTH:
        marker = data[at + 1]
        at += 2 + int.from_bytes(data[at + 2 : at + 4])
        if marker == JPEG_SCAN:
            break
    return at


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
