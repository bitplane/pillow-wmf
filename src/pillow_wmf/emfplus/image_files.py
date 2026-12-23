"""Image files inside EMF+ objects, decoded to the pixels that GDI+ draws.

GDI+ reads them with Windows' own codecs, and the pixels here are meant to be the
same. Where they are not known to be, the pixels say that they are approximate:
free profiles convert the colours of CMYK, YCCK and CIELab, for example.
"""

from ..limits import DEFAULT_MAX_BITMAP_PIXELS
from .bmp_files import ICON, load_bmp, load_icon
from .gif_files import load_gif
from .images import Bitmap
from .jpeg_files import load_jpeg
from .pixels import StoredPixels, UnreadableImage
from .png_files import PNG, load_png
from .tiff_pixels import load_tiff


def load_image(bitmap: Bitmap, limit: int = DEFAULT_MAX_BITMAP_PIXELS) -> StoredPixels:
    """The pixels of a ``Bitmap`` object, whether raw or a file.

    Raises ``UnreadableImage`` where GDI+ draws nothing, ``UnsupportedOperation``
    for colours that only Pillow's ImageCms converts where Pillow lacks it, and
    ``ResourceLimitError`` before it decodes an image of more pixels than ``limit``.
    """
    if not bitmap.compressed:
        return StoredPixels.from_bitmap(bitmap, limit)
    data = bitmap.data
    if data.startswith(PNG):
        return load_png(data, limit)
    if data.startswith((b"GIF87a", b"GIF89a")):
        return load_gif(data, limit)
    if data.startswith(b"BM"):
        return load_bmp(data, limit)
    if data.startswith((b"II*\0", b"MM\0*")):
        return load_tiff(data, limit)
    if data.startswith((b"II+\0", b"MM\0+")) and data[4:8] not in (b"\x08\0\0\0", b"\0\x08\0\0"):
        raise UnreadableImage("Windows does not open a TIFF image with BigTIFF's number and another header")
    if data.startswith(b"\xff\xd8"):
        return load_jpeg(data, limit)
    if data.startswith(ICON):
        return load_icon(data, limit)
    # Seen on a Windows Server, whose GDI+ lists decoders for the formats above only. Not known for a Windows with
    # codecs from its store.
    raise UnreadableImage("Windows has no decoder for an image file of this format")
