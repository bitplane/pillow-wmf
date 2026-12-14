"""From the coordinates of EMF+ records to pixels, in GDI+'s order of single-precision steps.

A point goes through the world transform, the page unit and scale, the pixel
offset, and then the containers it is in. The outermost container is the
metafile itself, placed on the target by ``placement``.
"""

from dataclasses import dataclass, replace
from functools import cached_property
from math import cos, isfinite, sin

from ..numeric import float32
from .constants import PixelOffsetMode, UnitType
from .outline import DEGREE
from .single import IDENTITY, Matrix, PointF, RectF, add, divide, f32, sub
from .system import Header

SHIFTED = (PixelOffsetMode.HIGH_QUALITY, PixelOffsetMode.HALF)
PER_INCH = {UnitType.POINT: 72.0, UnitType.DOCUMENT: 300.0, UnitType.MILLIMETER: float32(25.4)}


@dataclass(frozen=True)
class Device:
    """The device a file was recorded for, as its EMF+ header describes it. It gives page units their size."""

    dpi_x: float = 96.0
    dpi_y: float = 96.0
    display: bool = True

    @classmethod
    def of(cls, header: Header) -> "Device":
        return cls(f32(header.dpi_x), f32(header.dpi_y), bool(header.device_flags & 1))

    def page(self, unit: int, scale: float = 1.0) -> PointF:
        """Pixels to one page unit on both axes.

        A display's own unit is a pixel, whatever the scale. Any other device
        has 100 to the inch, as does every device for a number that is no unit.
        """
        if unit == UnitType.PIXEL:
            return scale, scale
        if unit == UnitType.DISPLAY and self.display:
            return 1.0, 1.0
        across, down = f32(scale * self.dpi_x), f32(scale * self.dpi_y)
        if unit == UnitType.INCH:
            return across, down
        per_inch = PER_INCH.get(unit, 100.0)
        return divide(across, per_inch), divide(down, per_inch)


def rectangle_transform(source: RectF, destination: RectF) -> Matrix | None:
    """The scale and translation from one rectangle to another, or None for a source without an area."""
    scales, offsets = [], []
    for axis in range(2):
        near, size = source[axis], source[axis + 2]
        far = add(near, size)
        if near == far:
            return None
        start, end = destination[axis], add(destination[axis], destination[axis + 2])
        scale = divide(sub(end, start), sub(far, near))
        scales.append(scale)
        offsets.append(sub(end, f32(scale * far)))
    return Matrix(scales[0], 0.0, 0.0, scales[1], *offsets)


@dataclass(frozen=True)
class Coordinates:
    """The transforms in force. The methods are those of the records, and return a new value.

    ``container`` maps the pixels of the page to those of the target.
    ``direct`` replaces all of it until the next record that changes a part.
    """

    device: Device = Device()
    container: Matrix = IDENTITY
    world: Matrix = IDENTITY
    unit: int = UnitType.DISPLAY
    scale: float = 1.0
    pixel_offset: int = PixelOffsetMode.DEFAULT
    direct: Matrix | None = None

    @cached_property
    def matrix(self) -> Matrix:
        """From world coordinates to pixels of the target.

        The offset by half a pixel comes before the container, whose matrix
        contains that of the state it began in.
        """
        if self.direct is not None:
            return self.direct
        world = self.world
        page = self.device.page(self.unit, self.scale)
        if page != (1, 1):
            world = world.scaled(*page, append=True)
        if self.pixel_offset in SHIFTED:
            world = replace(world, dx=sub(world.dx, 0.5), dy=sub(world.dy, 0.5))
        # GDI+ takes a container of almost no effect for none.
        return world @ self.container if self.container.kind else world

    def _with(self, **changes) -> "Coordinates":
        return replace(self, direct=None, **changes)

    def with_pixel_offset(self, mode: int) -> "Coordinates":
        return self if mode == self.pixel_offset else self._with(pixel_offset=mode)

    # World transform

    def with_world(self, matrix: Matrix) -> "Coordinates":
        """GDI+ refuses a matrix without an inverse, and keeps the one before."""
        return self if matrix.inverse() is None else self._with(world=matrix)

    def multiply(self, matrix: Matrix, *, append: bool) -> "Coordinates":
        return self.with_world(self.world @ matrix if append else matrix @ self.world)

    def translate(self, across: float, down: float, *, append: bool) -> "Coordinates":
        """The only record that GDI+ does not check, so the offset may be infinite or not a number."""
        world = self.world
        if not append:
            across, down = (
                add(f32(across * world.m11), f32(down * world.m21)),
                add(f32(across * world.m12), f32(down * world.m22)),
            )
        return self._with(world=replace(world, dx=add(across, world.dx), dy=add(down, world.dy)))

    def scale_world(self, across: float, down: float, *, append: bool) -> "Coordinates":
        return self.with_world(self.world.scaled(across, down, append=append))

    def rotate(self, degrees: float, *, append: bool) -> "Coordinates":
        """Clockwise on the picture."""
        angle = f32(degrees * DEGREE)
        if not isfinite(angle):
            return self
        return self.with_world(self.world.rotated(f32(cos(angle)), f32(sin(angle)), append=append))

    # Page

    def with_page(self, unit: int, scale: float) -> "Coordinates":
        """A unit that is none and a scale out of range have no effect. GDI+ accepts one that is not a number."""
        valid = UnitType.DISPLAY <= unit <= UnitType.MILLIMETER and not (scale < 1e-9 or scale > 1e9)
        return self._with(unit=unit, scale=scale) if valid else self

    # Containers

    def contain(self) -> "Coordinates":
        """A container that keeps the coordinates of the state it begins in, but with a page of pixels."""
        across, down = self.device.page(self.unit, self.scale)
        return Coordinates(self.device, Matrix(divide(1.0, across), 0.0, 0.0, divide(1.0, down)) @ self.matrix)

    def contain_rectangle(self, destination: RectF, source: RectF, unit: int) -> "Coordinates | None":
        """A container that fits ``source``, in ``unit``, into ``destination``, or None if GDI+ begins none."""
        across, down = self.device.page(unit)
        x, y, width, height = source
        source = f32(across * x), f32(down * y), f32(across * width), f32(down * height)
        fitted = rectangle_transform(source, destination)
        return None if fitted is None else Coordinates(self.device, fitted @ self.matrix)
