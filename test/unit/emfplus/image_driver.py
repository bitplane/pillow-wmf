"""Draws the images of an EMF+ file with the default state, until playback has an EMF+ mode.

It knows the modes, the world transforms and the objects that image fixtures
use, and expects a file that GDI+ draws at 1:1. Delete it with its test once
the player calls ``draw_image``.
"""

from dataclasses import replace

from pillow_wmf import emfplus
from pillow_wmf.emfplus import drawing, fixed, system
from pillow_wmf.emfplus.bitmap_target import BitmapTarget
from pillow_wmf.emfplus.constants import InterpolationMode, ObjectType, PixelOffsetMode
from pillow_wmf.emfplus.image_drawing import CENTERED, draw_image
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.pixels import UnreadableImage
from pillow_wmf.emfplus.single import IDENTITY, Matrix, add

# The placement of a picture with 128x128 pixels, calculated as docs/emfplus.md
# describes it. Rounding down leaves it just short of 1:1.
SCALE, SHIFT = 1 - 2.0**-23, 2.0**-17
PLACEMENT = Matrix(m11=SCALE, m22=SCALE, dx=SHIFT, dy=SHIFT)


def render(metafile, size, background=0xFFFFFFFF):
    """The picture as RGBA."""
    target = BitmapTarget(*size, background)
    assembler = emfplus.ObjectAssembler()
    objects, images = {}, {}
    mode, offset, world = InterpolationMode.BILINEAR, PixelOffsetMode.DEFAULT, IDENTITY
    for _, payload in emfplus.payloads(metafile):
        for part in payload.records:
            match assembler.add(part):
                case None | system.Header() | fixed.EndOfFile():
                    pass
                case system.Object() as record:
                    objects[record.object_id] = record.decode()
                    images.pop(record.object_id, None)
                case fixed.SetInterpolationMode() as record:
                    mode = record.mode
                case fixed.SetPixelOffsetMode() as record:
                    offset = record.mode
                case fixed.SetWorldTransform() as record:
                    world = Matrix(*record.matrix)
                case fixed.ResetWorldTransform():
                    world = IDENTITY
                case drawing.FillRects() as record:  # An opaque background in whole pixels.
                    for left, top, width, height in record.rects:
                        for y in range(top, top + height):
                            target.blend(left, y, record.brush.to_bytes(4, "little") * width)
                case drawing.DrawImage() | drawing.DrawImagePoints() as record:
                    attributes = objects.get(record.attributes)
                    if attributes is not None and attributes.object_type != ObjectType.IMAGE_ATTRIBUTES:
                        attributes = None
                    if record.image not in images:
                        try:
                            images[record.image] = load_image(objects[record.image])
                        except UnreadableImage:
                            images[record.image] = None
                    if images[record.image] is None:
                        continue
                    points = isinstance(record, drawing.DrawImagePoints)
                    shift = -0.5 if offset in CENTERED else 0.0
                    draw_image(
                        target,
                        images[record.image],
                        record.source,
                        record.points.coordinates if points else record.rect,
                        unit=record.unit,
                        world_to_device=replace(world, dx=add(world.dx, shift), dy=add(world.dy, shift)) @ PLACEMENT,
                        interpolation=mode,
                        pixel_offset=offset,
                        attributes=attributes,
                    )
                case record:
                    raise NotImplementedError(type(record).__name__)
    return target.image()
