"""Line caps that have a shape: the built-in anchors, and the custom caps of pens.

A shape is in units of the pen width. Its y axis points along the line, out
of its end, which is the origin.
"""

from dataclasses import dataclass, replace
from functools import cached_property
from math import atan2, pi, sin, sqrt

from ..geometry import charge_geometry_points
from ..numeric import float32
from .constants import LineCap, LineJoin
from .outline import CLOSE, DASH, HALF, START, TURN, Outline, ellipse, path_outline, polyline
from .paths import AdjustableArrowCap, CustomLineCap
from .pens import Pen
from .single import EPSILON, TOLERANCE, PointF, add, divide, f32, root, sub
from .validation import cap_depth

NOWHERE = 0.0, 0.0
UPWARDS = 0.0, 1.0
OPEN, ENDS = 0xFF - CLOSE, CLOSE | DASH
LONG_MITER = 20.0  # Pixels, up to which GDI+ does not measure the angles of a cap.


def placed(shape: Outline, end: PointF, direction: PointF, size: float, spot: PointF) -> Outline:
    """A shape of ``size`` at the end of a line that points in ``direction``.

    ``spot`` is the shape's hot spot, which stays in place at a size of one.
    """
    charge_geometry_points(len(shape.points))
    x, y = direction
    across, along = f32(y * size), f32(x * size)
    rest = sub(1, size)
    aside, ahead = f32(rest * spot[0]), f32(rest * spot[1])
    dx = add(add(f32(x * ahead), f32(y * aside)), end[0])
    dy = add(sub(f32(y * ahead), f32(x * aside)), end[1])
    back = f32(-size * x)
    points = tuple(
        (add(add(f32(across * u), f32(along * v)), dx), add(add(f32(back * u), f32(across * v)), dy))
        for u, v in shape.points
    )
    return Outline(points, shape.types)


def reversed_outline(outline: Outline) -> Outline:
    """The same figures in the opposite direction and order."""
    types = bytearray()
    for part in outline.figures():
        before = outline.types[part.first : part.last + 1]
        after = bytearray((*before[1:], START))
        if len(after) > 1:
            after[-2] &= OPEN
        # Whether an end belongs to a dash does not move with the pieces.
        after[0] = after[0] & 0xFF - ENDS | before[0] & DASH | (CLOSE if part.closed else 0)
        after[-1] = after[-1] & 0xFF - DASH | before[-1] & DASH
        types += after
    return Outline(outline.points[::-1], bytes(types[::-1]), outline.winding)


def _sharpest(outline: Outline) -> float:
    """The smallest angle between neighbouring lines, in radians."""
    least = TURN
    for part in outline.figures():
        figure = outline.points[part.first : part.last + 1]
        before = None
        x, y = figure[0]
        for index in range(1, len(figure) + (2 if part.closed else 0)):
            to_x, to_y = figure[index % len(figure)]
            angle = f32(atan2(sub(to_y, y), sub(to_x, x)))
            if before is not None:
                before = add(before, HALF)
                if before > pi:
                    before = add(before, -TURN)
                turn = sub(angle, before)
                if turn > pi:
                    turn = add(turn, -TURN)
                if turn < -pi:
                    turn = add(turn, TURN)
                if abs(turn) < least:
                    least = abs(turn)
            before = angle
            x, y = to_x, to_y
    return least


def _larger(first: float, second: float) -> float:
    return first if first > second else second


@dataclass(frozen=True)
class CapShape:
    """A filled and a stroked outline. An end with both shows the stroked one, but is shortened for both.

    The line ends ``inset`` from the origin. ``start_cap`` to ``miter_limit``
    are those of the stroke; only the reach of a cap depends on its limit.
    """

    fill: Outline = Outline()
    stroke: Outline = Outline()
    inset: float = 0.0
    scale: float = 1.0
    fill_spot: PointF = NOWHERE
    stroke_spot: PointF = NOWHERE
    start_cap: int = LineCap.FLAT
    end_cap: int = LineCap.FLAT
    join: int = LineJoin.MITER
    miter_limit: float = 10.0

    @classmethod
    def of(cls, cap: CustomLineCap | AdjustableArrowCap) -> "CapShape":
        # GDI+ reads the base cap, but does not use it.
        shared = cls(
            scale=cap.width_scale,
            fill_spot=cap.fill_hot_spot,
            stroke_spot=cap.line_hot_spot,
            start_cap=cap.start_cap,
            end_cap=cap.end_cap,
            join=cap.join,
            miter_limit=cap.miter_limit,
        )
        if isinstance(cap, CustomLineCap):
            fill, stroke = (path_outline(path) if path else Outline() for path in (cap.fill_path, cap.line_path))
            return replace(shared, fill=fill, stroke=stroke, inset=cap.base_inset)
        points = [(f32(cap.width * 0.5), -cap.height), NOWHERE, (f32(-cap.width * 0.5), -cap.height)]
        if cap.filled and cap.middle_inset:
            points.append((0.0, sub(cap.middle_inset, cap.height)))
        arrow = polyline(points, closed=bool(cap.filled))
        # The line ends where the arrow is as wide.
        inset = divide(cap.height, cap.width) if cap.width else 0.0
        return replace(shared, inset=inset, **{"fill" if cap.filled else "stroke": arrow})

    @cached_property
    def fill_depth(self) -> float:
        return cap_depth(self.fill.points, self.fill.types)

    @cached_property
    def stroke_depth(self) -> float:
        return cap_depth(self.stroke.points, self.stroke.types)

    def reach(self, width: float) -> float:
        """How far GDI+ expects a cap for a pen of ``width`` pixels to extend.

        It looks only at the left and upper edges of a stroked outline's box,
        so a cap that is not centred can extend further.
        """
        if width <= 0:
            return 0.0
        squared = 0.0
        size = _larger(width, 1.0)
        if self.fill.points:
            (x, y), *rest = placed(self.fill, NOWHERE, UPWARDS, size, self.fill_spot).points
            squared = add(f32(y * y), f32(x * x))
            for x, y in rest:
                squared = _larger(add(f32(x * x), f32(y * y)), squared)
        if self.stroke.points:
            outline = placed(self.stroke, NOWHERE, UPWARDS, size, self.stroke_spot)
            left, top, angle = _measured(outline)
            line = _larger(f32(width * self.scale), 1.0)
            beyond = f32(line * 0.5)
            if self.join in (LineJoin.MITER, LineJoin.MITER_CLIPPED):
                beyond = f32(self.miter_limit * line)
                if beyond > LONG_MITER:
                    beyond = f32(_miter_length(angle, self.miter_limit) * line)
            right, bottom = add(left, beyond), add(top, beyond)
            left, top = sub(left, beyond), sub(top, beyond)
            left, top, right, bottom = (f32(edge * edge) for edge in (left, top, right, bottom))
            for corner in add(left, top), add(bottom, left), add(right, top), add(right, bottom):
                squared = _larger(corner, squared)
        return root(squared) if squared > 0 else squared


def _measured(outline: Outline) -> tuple[float, float, float]:
    """The left and upper edges of the points' box and the sharpest angle, with the values of a path without size."""
    if len(outline.points) < 2:
        return 0.0, 0.0, 2.0
    xs, ys = zip(*outline.points, strict=True)
    left, top = min(xs), min(ys)
    if sub(max(xs), left) < TOLERANCE and sub(max(ys), top) < TOLERANCE:
        return left, 0.0, 2.0
    return left, top, _sharpest(outline)


def _miter_length(angle: float, limit: float) -> float:
    half = f32(sin(angle * 0.5))
    if abs(half) >= EPSILON and (length := divide(1.0, half)) <= limit:
        return length
    return limit


@dataclass
class CustomCaps:
    """The custom caps of one pen object.

    GDI+ reverses the paths of a mirrored pen's caps before every stroke, and
    never back, so ``turned`` depends on how often the pen has been used.
    """

    start: CapShape | None = None
    end: CapShape | None = None
    turned: bool = False

    @classmethod
    def of(cls, pen: Pen) -> "CustomCaps":
        """The caps that a pen uses, always the same object for it."""
        memory = vars(pen)
        if "custom_caps" not in memory:
            memory["custom_caps"] = cls(
                *(
                    CapShape.of(cap) if kind == LineCap.CUSTOM and cap is not None else None
                    for kind, cap in ((pen.start_cap, pen.custom_start_cap), (pen.end_cap, pen.custom_end_cap))
                )
            )
        return memory["custom_caps"]


TALL, DIAGONAL = float32(sqrt(3)), 0.7071068286895752  # The latter is one step above the nearest single.


def _anchor(*points: PointF, inset: float = 0.0) -> CapShape:
    return CapShape(polyline(points, closed=True), inset=inset)


ANCHORS = {
    LineCap.SQUARE_ANCHOR: _anchor(
        (-DIAGONAL, -DIAGONAL), (DIAGONAL, -DIAGONAL), (DIAGONAL, DIAGONAL), (-DIAGONAL, DIAGONAL)
    ),
    LineCap.ROUND_ANCHOR: CapShape(ellipse((-1.0, -1.0, 2.0, 2.0))),
    LineCap.DIAMOND_ANCHOR: _anchor((0.0, 1.0), (-1.0, 0.0), (0.0, -1.0), (1.0, 0.0)),
    LineCap.ARROW_ANCHOR: _anchor(NOWHERE, (-1.0, -TALL), (1.0, -TALL), inset=1.0),
}
