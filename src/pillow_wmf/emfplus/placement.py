"""Where GDI+ draws a metafile, in GDI+'s order of single-precision steps.

``DrawImage`` maps a source rectangle in pixels of the metafile's device onto
the destination. GDI records then get the destination less its last row and
column, which GDI fits the frame to. EMF+ records get a transform that leaves
one pixel off the source as well as the destination.
"""

from ..emf.file import Header
from ..numeric import float32 as f
from ..playback import PlaybackError
from ..world import Transform

Rect = tuple[int, int, int, int]


def gdi_rectangle(rect: Rect) -> Rect:
    """The rectangle that GDI+ gives to EnumEnhMetaFile for a destination."""
    left, top, right, bottom = rect
    return left, top, right - 1, bottom - 1


def source_axis(header: Header, axis: int) -> tuple[float, float]:
    """Origin and size of the frame in device pixels, with one pixel added to the size."""
    pixels, millimetres = header.device[axis], header.millimetres[axis]
    if pixels <= 0 or millimetres <= 0:
        raise PlaybackError("EMF header has no reference device size")
    low, high = header.frame[axis], header.frame[axis + 2]
    scale = f(f(f(f(pixels) / f(millimetres)) * f(25.4)) / 2540)
    return f(scale * f(low)), f(f(f(high - low) * scale) + 1)


def emf_plus_transform(header: Header, rect: Rect) -> Transform:
    """Source pixels, the units of a new EMF+ graphics, to the device pixels of ``rect``."""
    scales, origins = [], []
    for axis in range(2):
        origin, size = source_axis(header, axis)
        near, far = rect[axis], rect[axis + 2]
        end = f(origin + size)
        if end == origin:
            raise PlaybackError("The EMF picture frame is empty")
        scale = f(f(far - near) / f(end - origin))
        offset = f(far - f(scale * end))
        left, right = f(f(scale * origin) + offset), f(f(scale * end) + offset)
        length = f(right - left)
        if size > 1 and length > 1:
            # The corner moves in by one device pixel, for a source smaller by one pixel.
            right = f(f(f(f(length - 1) / length) * length) + left)
            end = f(origin + f(size - 1))
            scale = f(f(right - left) / f(end - origin))
            offset = f(left - f(scale * origin))
        scales.append(scale)
        origins.append(offset)
    return scales[0], 0.0, 0.0, scales[1], *origins
