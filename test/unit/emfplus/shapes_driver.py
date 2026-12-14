"""Draws the shape records of an EMF+ file under the default state, for tests alone.

Delete it when the player plays these records.
"""

from PIL import Image

from pillow_wmf.emfplus import ObjectAssembler, aliased, fixed, payloads, system
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.single import Matrix, add, divide, f32, sub
from pillow_wmf.numeric import float32

NO_OBJECT = 0xFFFFFFFF
OPAQUE = 0xFF000000


def stage(metafile, size):
    """GDI+ maps the frame onto one pixel less than the picture; see docs/emfplus.md."""
    header = metafile.header
    scales, offsets = [], []
    for axis in (0, 1):
        low, high = header.frame[axis], header.frame[axis + 2]
        dpi = f32(divide(header.device[axis], header.millimetres[axis]) * float32(25.4))
        unit = divide(dpi, 2540.0)
        origin, extent = f32(unit * low), add(f32((high - low) * unit), 1)
        # The picture's box, then the same without its last pixel on both sides.
        end = add(origin, extent)
        scale = divide(size[axis], sub(end, origin))
        offset = sub(size[axis], f32(scale * end))
        near, far = add(f32(scale * origin), offset), add(f32(scale * end), offset)
        length = sub(far, near)
        far = add(f32(divide(sub(length, 1), length) * length), near)
        end = add(origin, sub(extent, 1))
        scales.append(divide(sub(far, near), sub(end, origin)))
        offsets.append(sub(near, f32(scales[axis] * origin)))
    return aliased.Stage(Matrix(scales[0], 0.0, 0.0, scales[1], *offsets), (0, 0, *size))


def divide255(value):
    value += 128
    return (value + (value >> 8)) >> 8


class Canvas:
    """Opaque white pixels, which solid colours are blended with."""

    def __init__(self, size):
        self.size = size
        self.image = Image.new("RGB", size, "white")
        self.pixels = self.image.load()

    def paint(self, spans, color):
        alpha, *channels = color.to_bytes(4)
        channels = [divide255(channel * alpha) for channel in channels]
        for y, start, end in spans:
            for x in range(start, end):
                under = self.pixels[x, y]
                self.pixels[x, y] = tuple(
                    channel + divide255(value * (255 - alpha)) for channel, value in zip(channels, under, strict=True)
                )


def render(metafile, size):
    canvas = Canvas(size)
    place = stage(metafile, size)
    objects, assembler = {}, ObjectAssembler()

    def brush(record):
        if getattr(record, "color_brush", False):
            return record.brush
        value = objects[record.brush]
        assert isinstance(value, SolidBrush)
        return value.color

    for _, payload in payloads(metafile):
        for part in payload.records:
            record = assembler.add(part)
            path = objects.get(getattr(record, "path", None))
            match record:
                case None | system.Header() | fixed.EndOfFile():
                    continue
                case system.Object():
                    objects[record.object_id] = record.decode()
                    continue
                case fixed.Clear():
                    assert record.color >= OPAQUE
                    canvas.paint(aliased.clear(place), record.color)
                    continue
            fills = isinstance(record, fixed.StrokeFillPath) and record.brush != NO_OBJECT
            if fills or type(record).__name__.startswith("Fill"):
                canvas.paint(aliased.fill(record, place, path), brush(record))
            if getattr(record, "pen", NO_OBJECT) != NO_OBJECT:
                pen = objects[record.pen]
                color = pen.brush.color
                canvas.paint(aliased.stroke(record, pen, place, opaque=color >= OPAQUE, path=path), color)
    return canvas.image
