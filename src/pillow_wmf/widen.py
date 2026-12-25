"""What ``widener`` needs to know of a geometric pen: its shape, its vectors in world units, and its miter limit."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from functools import cached_property

from .geometry import Point
from .numeric import float32, int32, round_away
from .stroke import PenGeometry

CAP_ROUND, CAP_SQUARE, CAP_FLAT = 0, 1, 2
JOIN_ROUND, JOIN_BEVEL, JOIN_MITER = 0, 1, 2


@dataclass(frozen=True)
class PenShape:
    """A realized geometric pen: its polygon, mapping scale and style."""

    pen: PenGeometry
    scale: tuple[float, float]
    cap: int = CAP_ROUND
    join: int = JOIN_ROUND
    miter_limit: float = 10.0
    # The linear world transform and logical width, under a rotating transform.
    transform: tuple[float, float, float, float] | None = None
    width: int = 0

    @cached_property
    def record(self) -> list[Point]:
        return pen_record(self.pen)

    @cached_property
    def mitred(self) -> PenShape:
        """The same pen with mitred joins."""
        return replace(self, join=JOIN_MITER)

    @cached_property
    def reach(self) -> tuple[int, int]:
        """How far the pen itself can mark pixels beyond a line, on each axis."""
        return tuple(max(abs(vertex[axis]) for vertex in self.pen.vertices) + 64 for axis in (0, 1))

    @cached_property
    def dash_reach(self) -> float:
        """How far a dash can mark pixels beyond its line, for its width, caps and miters."""
        limit = self.miter_limit
        return (max(self.reach) - 64) * (limit if 2 < limit < math.inf else 2) + 64


def pen_record(pen: PenGeometry) -> list[Point]:
    """The pen as native widening stores it: its first half, from a vertex to
    the opposite one, after the vertex that precedes the half around the pen."""
    vertices = list(pen.vertices)
    for index in range(1, len(vertices)):
        if vertices[index] == vertices[index - 1]:
            half = vertices[:index]
            break
    else:
        half = vertices[: len(vertices) // 2 + 1]
    if len(half) == 1:
        half *= 2  # The pen collapsed to a point.
    return [(-half[-2][0], -half[-2][1]), *half]


def world_vector(shape: PenShape, vector: Point) -> tuple[int, int]:
    """A 28.4 device vector taken back through the pen's world transform, in whole world units.

    An identity transform converts the 28.4 components directly, rounding
    down; others round the transformed components half away from zero. One
    too large to convert keeps the device's sixteenths, as it is converted in
    place, and one that only an unsigned integer holds wraps.
    """
    if shape.transform is None and shape.scale == (1.0, 1.0):
        return (vector[0] >> 4, vector[1] >> 4)
    vx, vy = vector[0] / 16, vector[1] / 16
    if shape.transform is not None:
        m11, m12, m21, m22 = shape.transform
    else:
        (m11, m22), m12, m21 = shape.scale, 0.0, 0.0
    determinant = m11 * m22 - m12 * m21
    if not determinant or not math.isfinite(determinant):
        return (0, 0)  # GDI cannot invert the transform.
    components = ((vx * m22 - vy * m21) / determinant, (vy * m11 - vx * m12) / determinant)
    return tuple(
        int32(round_away(value)) if abs(value) < 2**32 else kept for value, kept in zip(components, vector, strict=True)
    )


def square_vector(shape: PenShape, direction: Point) -> Point:
    """Half-width extension along the line, for square caps.

    The 28.4 direction is scaled, in single precision, by half the pen's
    world width over the direction's length in whole world units, and each
    component rounded half away from zero.
    """
    wx, wy = world_vector(shape, direction)
    if not wx and not wy:
        return (0, 0)
    length = float32(math.sqrt(float32(float32(float32(wy) * float32(wy)) + float32(float32(wx) * float32(wx)))))
    ratio = float32(float32(shape.width * 0.5) / length)
    return (
        round_away(float32(float32(direction[0]) * ratio)),
        round_away(float32(float32(direction[1]) * ratio)),
    )


def miter_in_limit(shape: PenShape, vertex: Point, tip: Point) -> bool:
    """Whether the miter tip lies within the miter limit, measured in world units.

    The vertex-to-tip vector is taken back through the pen's world-to-device
    transform, rounded to whole world units, and its squared length compared,
    in single precision, with the square of half the pen width times the limit.
    """
    wx, wy = world_vector(shape, (tip[0] - vertex[0], tip[1] - vertex[1]))
    threshold = float32(float32(float32(shape.width * 0.5) * float32(shape.miter_limit)) ** 2)
    return float32(float32(float32(wy) * float32(wy)) + float32(float32(wx) * float32(wx))) <= threshold
