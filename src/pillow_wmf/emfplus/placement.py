"""Where GDI+ draws a metafile, in GDI+'s order of single-precision steps.

``DrawImage`` maps a source rectangle in pixels of the metafile's device onto
the destination. EMF+ records get a transform that leaves one pixel off the
source as well as the destination. GDI records get the destination less its
last row and column, which GDI fits the picture frame to.
"""

from math import isfinite

from ..emf.file import Header
from ..playback import PlaybackError
from .image_geometry import Extent, without_last_pixel
from .single import Matrix, add, divide, dots_per_inch, f32, sub

Rect = tuple[int, int, int, int]


def gdi_rectangle(rect: Rect) -> Rect:
    """The rectangle that GDI+ gives to EnumEnhMetaFile for a destination: all but its last column and row.

    GDI+ also takes the only column or row away, and GDI then draws nothing. Here a picture keeps that one.
    """
    left, top, right, bottom = rect
    return left, top, right - (right - left != 1), bottom - (bottom - top != 1)


def source_axis(header: Header, axis: int) -> tuple[float, float]:
    """Origin and size of the frame in device pixels, with one pixel added to the size."""
    pixels, millimetres = header.device[axis], header.millimetres[axis]
    if pixels <= 0 or millimetres <= 0:
        raise PlaybackError("EMF header has no reference device size")
    scale = divide(dots_per_inch(pixels, millimetres), 2540.0)
    low, high = header.frame[axis], header.frame[axis + 2]
    return f32(scale * f32(low)), add(f32(f32(high - low) * scale), 1)


def emf_plus_transform(header: Header, rect: Rect) -> Matrix:
    """Source pixels, the units of a new EMF+ graphics, to the device pixels of ``rect``."""
    (x, width), (y, height) = (source_axis(header, axis) for axis in range(2))
    scales, offsets = [], []
    for axis, (origin, size) in enumerate(((x, width), (y, height))):
        near, far = f32(rect[axis]), f32(rect[axis + 2])
        end = add(origin, size)
        if end == origin:
            raise PlaybackError("The EMF picture frame is empty")
        scales.append(divide(sub(far, near), sub(end, origin)))
        offsets.append(sub(far, f32(scales[axis] * end)))
    whole = Matrix(scales[0], 0.0, 0.0, scales[1], *offsets)
    return without_last_pixel(Extent(x, y, width, height), whole)


def recorded_transform(header: Header, rect: Rect) -> Matrix:
    """The frame to all of ``rect``, for records that go into another file.

    What plays that file leaves a pixel off, and does so at its own size. One
    left off here as well would grow with the picture.
    """
    scales, offsets = [], []
    for axis in range(2):
        origin, size = source_axis(header, axis)
        scales.append(divide(rect[axis + 2] - rect[axis], sub(size, 1)))
        offsets.append(f32(rect[axis] - origin * scales[axis]))
    if not all(map(isfinite, scales + offsets)):
        raise PlaybackError("The EMF picture frame is too far away")
    return Matrix(scales[0], 0.0, 0.0, scales[1], *offsets)
