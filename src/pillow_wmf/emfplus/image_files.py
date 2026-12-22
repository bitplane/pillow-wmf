"""Image files inside EMF+ objects, decoded to the pixels that GDI+ draws.

GDI+ reads them with Windows' own codecs. Only kinds of file whose decoding is
known to give the same pixels are accepted. The others raise
``UnsupportedOperation``, because a picture that is nearly right would not be
noticed. CMYK, YCCK and CIELab are the exception: their colours are converted by
free profiles, and the pixels say that they are approximate.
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
    where the pixels it would draw are not known, and ``ResourceLimitError``
    before it decodes an image of more pixels than ``limit``.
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
    raise UnreadableImage("Windows has no decoder for an image file of this format")
