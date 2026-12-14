"""Draws shape records with anti-aliasing on an opaque white picture, for tests alone.

It knows the smoothing and the pixel offset mode, solid colours and nothing
else of the state. Delete it when the player plays these records.
"""

from dataclasses import replace

from PIL import Image

from pillow_wmf.emfplus import ObjectAssembler, aliased, fixed, payloads, system
from pillow_wmf.emfplus.antialias import WHOLE_PIXELS, grid_of
from pillow_wmf.emfplus.blending import paint
from pillow_wmf.emfplus.constants import PixelOffsetMode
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


def render(metafile, size, grid=None):
    """``grid`` is that of the initial smoothing mode."""
    image = Image.new("RGB", size, "white")
    place = replace(stage(metafile, size), grid=grid)
    matrix = place.matrix
    shifted = replace(matrix, dx=sub(matrix.dx, 0.5), dy=sub(matrix.dy, 0.5))
    objects, assembler = {}, ObjectAssembler()

    def draw(spans, color):
        if place.grid is None:
            spans = ((*span, 1) for span in spans)
        paint(image, spans, color, place.grid or WHOLE_PIXELS)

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
                case fixed.SetAntiAliasMode():
                    place = replace(place, grid=grid_of(record.mode))
                    continue
                case fixed.SetPixelOffsetMode():
                    half = record.mode in (PixelOffsetMode.HIGH_QUALITY, PixelOffsetMode.HALF)
                    place = replace(place, matrix=shifted if half else matrix)
                    continue
                case fixed.Clear():
                    paint(image, ((*span, 1) for span in aliased.clear(place)), record.color, WHOLE_PIXELS)
                    continue
            fills = isinstance(record, fixed.StrokeFillPath) and record.brush != NO_OBJECT
            if fills or type(record).__name__.startswith("Fill"):
                color = record.brush if getattr(record, "color_brush", False) else objects[record.brush].color
                draw(aliased.fill(record, place, path), color)
            if getattr(record, "pen", NO_OBJECT) != NO_OBJECT:
                pen = objects[record.pen]
                color = pen.brush.color
                draw(aliased.stroke(record, pen, place, opaque=color >= OPAQUE, path=path), color)
    return image
