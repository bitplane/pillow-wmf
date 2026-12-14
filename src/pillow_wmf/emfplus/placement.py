"""Where GDI+ draws a metafile, in GDI+'s order of single-precision steps.

``DrawImage`` maps a source rectangle in pixels of the metafile's device onto
the destination. GDI records then get the destination less its last row and
column, which GDI fits the frame to. EMF+ records get a transform that leaves
one pixel off the source as well as the destination.
"""

from ..emf.file import Header
from ..numeric import float32
from ..playback import PlaybackError
from .single import Matrix, PointF, RectF, add, divide, f32, root, sub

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


def _between(corners: tuple[PointF, PointF, PointF], source: RectF) -> Matrix:
    """The transform of a rectangle's top left, top right and bottom left corners to these points.

    Products with the two sizes occur before anything cancels out, so the
    result for one axis also depends on the other one.
    """
    x, y, width, height = source
    (x1, y1), (x2, y2), (x3, y3) = corners
    area = sub(f32(add(width, x) * add(y, height)), f32(y * x))
    scale = divide(1.0, add(area, sub(f32(-height * x), f32(y * width))))

    def across(start: float, end: float, length: float) -> float:
        return f32(add(f32(length * end), f32(-length * start)) * scale)

    def origin(first: float, second: float, third: float) -> float:
        total = add(f32(f32(-x * height) * second), f32(area * first))
        return f32(add(total, f32(f32(-y * width) * third)) * scale)

    return Matrix(
        across(x1, x2, height),
        across(y1, y2, height),
        across(x1, x3, width),
        across(y1, y3, width),
        origin(x1, x2, x3),
        origin(y1, y2, y3),
    )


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
    corner, *others = whole.transform(((x, y), (add(x, width), y), (x, add(y, height))))
    sides = [(sub(u, corner[0]), sub(v, corner[1])) for u, v in others]
    lengths = [root(add(f32(u * u), f32(v * v))) for u, v in sides]
    if not (width > 1 and height > 1 and min(lengths) > 1):
        return whole
    # Both sides become one device pixel shorter, for a source smaller by one pixel.
    moved = [corner]
    for (u, v), length in zip(sides, lengths, strict=True):
        part = divide(sub(length, 1), length)
        moved.append((add(f32(part * u), corner[0]), add(f32(part * v), corner[1])))
    return _between(tuple(moved), (x, y, sub(width, 1), sub(height, 1)))
