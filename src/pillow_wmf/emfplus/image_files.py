"""Image files inside EMF+ objects, decoded to the pixels that GDI+ draws.

GDI+ reads them with Windows' own codecs, and the pixels here are meant to be the
same. Where they are not known to be, the pixels say that they are approximate:
free profiles convert the colours of CMYK, YCCK and CIELab, for example.
"""

from ..limits import DEFAULT_MAX_BITMAP_PIXELS
from .bmp_files import ICON, read_bmp, read_icon
from .decoding import EncodedImage, resolution
from .gif_files import read_gif
from .images import Bitmap
from .jpeg_files import read_jpeg
from .pixels import REFERENCE_DPI, StoredPixels, UnreadableImage
from .png_files import PNG, read_png
from .tiff_pixels import read_tiff


def load_image(bitmap: Bitmap, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> StoredPixels:
    """The pixels of a ``Bitmap`` object, whether raw or a file.

    Raises ``UnreadableImage`` where GDI+ draws nothing, ``UnsupportedOperation``
    for colours that only Pillow's ImageCms converts where Pillow lacks it, and
    ``ResourceLimitError`` before it decodes an image of more pixels than ``limit``.
    """
    if not bitmap.compressed:
        return StoredPixels.from_bitmap(bitmap, limit)
    return _read(bitmap.data, limit).pixels(limit)


def recorded_image(bitmap: Bitmap, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> StoredPixels:
    """The pixels that the program had whose drawing GDI+ recorded, as a PNG file unless it had one itself."""
    if bitmap.compressed and bitmap.data.startswith(PNG):
        return read_png(bitmap.data, limit, straight=True).pixels(limit)
    return load_image(bitmap, limit)


def image_size(bitmap: Bitmap) -> tuple[tuple[int, int], tuple[float, float]]:
    """Width and height in pixels, and the resolution. The pixels of a file are not decoded for it."""
    if not bitmap.compressed:
        return (bitmap.width, bitmap.height), REFERENCE_DPI
    file = _read(bitmap.data, DEFAULT_MAX_BITMAP_PIXELS)
    return file.size, resolution(*file.dots)


def _read(data: bytes, limit: int) -> EncodedImage:
    """What the reader of the file's format finds in it. ``limit`` is for what is decoded beside the picture."""
    if data.startswith(PNG):
        return read_png(data, limit)
    if data.startswith((b"GIF87a", b"GIF89a")):
        return read_gif(data, limit)
    if data.startswith(b"BM"):
        return read_bmp(data, limit)
    if data.startswith((b"II*\0", b"MM\0*")):
        return read_tiff(data, limit)
    if data.startswith((b"II+\0", b"MM\0+")) and data[4:8] not in (b"\x08\0\0\0", b"\0\x08\0\0"):
        raise UnreadableImage("Windows does not open a TIFF image with BigTIFF's number and another header")
    if data.startswith(b"\xff\xd8"):
        return read_jpeg(data, limit)
    if data.startswith(ICON):
        return read_icon(data, limit)
    # Seen on a Windows Server, whose GDI+ lists decoders for the formats above only. Not known for a Windows with
    # codecs from its store.
    raise UnreadableImage("Windows has no decoder for an image file of this format")
