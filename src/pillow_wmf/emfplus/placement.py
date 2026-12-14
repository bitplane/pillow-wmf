"""Where GDI+ draws a metafile, in GDI+'s order of single-precision steps.

``DrawImage`` maps a source rectangle in pixels of the metafile's device onto
the destination. GDI records then get the destination less its last row and
column, which GDI fits the frame to. EMF+ records get a transform that leaves
one pixel off the source as well as the destination.
"""

from ..emf.file import Header
from ..numeric import float32
from ..playback import PlaybackError
from .single import Matrix, add, divide, f32, sub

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
    scale = divide(f32(divide(f32(pixels), f32(millimetres)) * float32(25.4)), 2540.0)
    return f32(scale * f32(low)), add(f32(f32(high - low) * scale), 1)


def emf_plus_transform(header: Header, rect: Rect) -> Matrix:
    """Source pixels, the units of a new EMF+ graphics, to the device pixels of ``rect``."""
    scales, origins = [], []
    for axis in range(2):
        origin, size = source_axis(header, axis)
        near, far = f32(rect[axis]), f32(rect[axis + 2])
        end = add(origin, size)
        if end == origin:
            raise PlaybackError("The EMF picture frame is empty")
        scale = divide(sub(far, near), sub(end, origin))
        offset = sub(far, f32(scale * end))
        left, right = add(f32(scale * origin), offset), add(f32(scale * end), offset)
        length = sub(right, left)
        if size > 1 and length > 1:
            # The corner moves in by one device pixel, for a source smaller by one pixel.
            right = add(f32(divide(sub(length, 1), length) * length), left)
            end = add(origin, sub(size, 1))
            scale = divide(sub(right, left), sub(end, origin))
            offset = sub(left, f32(scale * origin))
        scales.append(scale)
        origins.append(offset)
    return Matrix(scales[0], 0.0, 0.0, scales[1], *origins)
