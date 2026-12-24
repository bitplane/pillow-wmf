"""The figures GDI draws in a box, rectangles, ellipses, rounded boxes and arcs, as fixed-point device paths."""

from __future__ import annotations

from dataclasses import astuple, dataclass, replace
from fractions import Fraction
from itertools import pairwise, starmap
from math import floor
from typing import TYPE_CHECKING, Literal

from .constants import GM_ADVANCED, GM_COMPATIBLE, PS_INSIDEFRAME, PS_NULL
from .gdi_math import (
    SHORT_ANGLE,
    angle_arc,
    arc_control_normals,
    atan2_degrees,
    circle_control,
    float32,
    sincos_degrees,
)
from .geometry import DevicePath, Point
from .mapping import IDENTITY_TRANSFORM, Mapping
from .numeric import int32, round_away

if TYPE_CHECKING:
    from .raster_state import DrawingState

_SCALE = 16


# GDI's 0.32 circle-inset constant; see gdi_math.circle_control.
_CIRCLE_INSET = 0x729D7775


def box_corners(bounds):
    """Native box traversal: retain the upper edge, reflect about its centre."""
    left, top, right, bottom = bounds
    cx, cy = (left + right) // 2, (top + bottom) // 2
    upper = ((right, top), (left, top))
    return (*upper, *((2 * cx - x, 2 * cy - y) for x, y in upper))


def box_axes(bounds):
    """Quantize the box's half-edge vectors before angular/corner scaling."""
    top_right, top_left, _, bottom_right = box_corners(bounds)
    horizontal = tuple((a - b + 1) // 2 for a, b in zip(top_right, top_left, strict=False))
    north = tuple((a - b + 1) // 2 for a, b in zip(top_right, bottom_right, strict=False))
    centre = tuple(
        a + (b - a + 1) // 2 + (d - a + 1) // 2 for a, b, d in zip(top_right, top_left, bottom_right, strict=False)
    )
    return centre, horizontal, north


def _half(vector, *, up=False):
    return tuple(-((-value) >> 1) if up else value >> 1 for value in vector)


def _sub(a, b):
    return int32(a[0] - b[0]), int32(a[1] - b[1])


def _add(a, b):
    return int32(a[0] + b[0]), int32(a[1] + b[1])


def _corner_middles(corners):
    """Top and left edge midpoints, and the right one reflected through RT + LB."""
    lt, rt, _, lb = corners
    top = _add(lt, _half(_sub(rt, lt)))
    left = _add(lt, _half(_sub(lb, lt)))
    return top, left, _sub(_add(rt, lb), left)


def corner_axes(corners):
    """Centre, horizontal and north half-axis vectors of a transformed box.

    The four 28.4 corners are mapped separately, so they need not form an
    exact parallelogram; each quantity uses the corners native GDI does.
    """
    lt, rt, _, lb = corners
    _, _, right = _corner_middles(corners)
    horizontal = _half(_sub(rt, lt), up=True)
    return _sub(right, _half(_sub(rt, lt))), horizontal, tuple(-value for value in _half(_sub(lb, lt)))


def _wrapped_edges(near, far) -> tuple[int, int, bool]:
    """Two pixel edges in 28.4 as 32 bits hold them, the greater a pixel further in, and whether that is the first.

    It is where their difference wraps as well.
    """
    first, last = int32(near * 16), int32(far * 16)
    turned = int32(last - first) < 0
    return int32(first - 16 * turned), int32(last - 16 * (not turned)), turned


def _wrapped_corners(corners):
    """The 28.4 corners of a round shape's box as 32 bits hold them."""
    return tuple((int32(x), int32(y)) for x, y in corners)


def null_pen_corners(corners):
    """The corners of a transformed box for a null pen: a quarter pixel further out.

    Only a box whose corners are all whole pixels grows.
    """
    lt, rt, rb, lb = corners
    if any(value & 15 for value in (*rt, *lb)):
        return corners
    x = 4 if rt[0] > lb[0] else -4
    y = 4 if lb[1] > rt[1] else -4
    return (lt[0] - x, lt[1] - y), (rt[0] + x, rt[1] - y), (rb[0] + x, rb[1] + y), (lb[0] - x, lb[1] + y)


def _ellipse_bounds(left, top, right, bottom, *, null_pen=False):
    # Native compatible-mode paths with PS_NULL move the center by -1/2
    # pixel and reduce each radius by 1/4 pixel. This is path geometry,
    # independent of the pen's requested width or subsequent scan conversion.
    return (
        left * _SCALE - (4 if null_pen else 0),
        top * _SCALE - (4 if null_pen else 0),
        (right - 1) * _SCALE - (12 if null_pen else 0),
        (bottom - 1) * _SCALE - (12 if null_pen else 0),
    )


def ellipse_cubics(
    left: int, top: int, right: int, bottom: int, *, null_pen=False, clockwise=False
) -> tuple[tuple[Point, Point, Point, Point], ...]:
    """Four GDI-style cubics, with orientation applied before quantization."""
    left_fixed, top_fixed, right_fixed, bottom_fixed = _ellipse_bounds(left, top, right, bottom, null_pen=null_pen)
    cx, cy = (left_fixed + right_fixed) // 2, (top_fixed + bottom_fixed) // 2
    rx, lx, ry = right_fixed - cx, cx - left_fixed, cy - top_fixed
    if clockwise:
        ry = -ry
    cy_control = circle_control(ry, upward=False)
    # Translate the same horizontal control inset from both upper corners.
    # An odd box span must not independently round its shorter left radius.
    x_inset = rx - circle_control(rx, upward=True)
    upper = (
        ((rx, 0), (rx, -cy_control), (rx - x_inset, -ry), (0, -ry)),
        ((0, -ry), (-lx + x_inset, -ry), (-lx, -cy_control), (-rx, 0)),
    )
    curves = (*upper, *(tuple((-x, -y) for x, y in curve) for curve in upper))
    return tuple(tuple((cx + x, cy + y) for x, y in curve) for curve in curves)


def corner_ellipse_cubics(corners) -> tuple[tuple[Point, Point, Point, Point], ...]:
    """GM_ADVANCED ellipse cubics from the four transformed corners of its box.

    The upper half starts at the right edge's midpoint. Control insets are
    GDI's circle constant times half an edge: half the top edge rounded up
    with its inset rounded down, half the left edge rounded down with its
    inset rounded up, per device component. The lower half reflects the
    upper through the sum of the right-top and left-bottom corners, so odd
    spans place opposite points a sixteenth apart. For an axis-aligned even
    integer box this is the compatible-mode construction.
    """
    lt, rt, _, lb = corners
    top, left, right = _corner_middles(corners)

    def inset(vector, *, up):
        return tuple(-((-value * _CIRCLE_INSET) >> 32) if up else (value * _CIRCLE_INSET) >> 32 for value in vector)

    across = inset(_half(_sub(rt, lt), up=True), up=False)
    down = inset(_half(_sub(lb, lt)), up=True)
    upper = (right, _add(rt, down), _sub(rt, across), top, _add(lt, across), _add(lt, down))
    centre = _add(rt, lb)
    points = (*upper, *(_sub(centre, point) for point in upper), upper[0])
    return tuple(tuple(points[index : index + 4]) for index in range(0, 12, 3))


def round_rect_figure(
    left,
    top,
    right,
    bottom,
    ellipse_width,
    ellipse_height,
    *,
    null_pen=False,
    clockwise=False,
    corners=None,
) -> DevicePath:
    """Place canonical ellipse quarters at four centres and connect the edges.

    ``corners`` gives the box by its 28.4 corners instead.
    """
    if corners is not None:
        return corner_round_rect_figure(corners, ellipse_width, ellipse_height, right - left, bottom - top)
    if not ellipse_width or not ellipse_height:
        bounds = left * 16, top * 16, (right - 1) * 16, (bottom - 1) * 16
        return DevicePath.polyline(box_corners(bounds), closed=True)
    x0, y0, x1, y1 = _ellipse_bounds(left, top, right, bottom, null_pen=null_pen)
    # Corner diameters are fractions of the original logical box. Quantize
    # the adjusted box axes first, then scale them by those proportions.
    top_right, top_left, _, _ = box_corners((x0, y0, x1, y1))
    _, horizontal, north = box_axes((x0, y0, x1, y1))

    def scale(vector, proportion):
        return tuple(floor(value * proportion + 0.5) for value in vector)

    horizontal = scale(horizontal, min(abs(ellipse_width), right - left) / (right - left))
    north = scale(north, min(abs(ellipse_height), bottom - top) / (bottom - top))
    vertical = tuple(-value for value in north)

    def add(point, vector, sign=1):
        return tuple(a + sign * b for a, b in zip(point, vector, strict=False))

    def control(point, corner):
        # Apply oriented X/Y control rounding before reflecting the lower
        # half. Rounding final transformed coordinates loses that bias.
        rounding = (horizontal[0] >= 0, (vertical[1] >= 0) == clockwise)
        return tuple(
            a + (1 if b >= a else -1) * circle_control(abs(b - a), upward=upward)
            for a, b, upward in zip(point, corner, rounding, strict=False)
        )

    upper = []
    for corner, start, end in (
        (top_right, add(top_right, vertical), add(top_right, horizontal, -1)),
        (top_left, add(top_left, horizontal), add(top_left, vertical)),
    ):
        upper.append((start, control(start, corner), control(end, corner), end))
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    curves = (*upper, *(tuple((2 * cx - x, 2 * cy - y) for x, y in curve) for curve in upper))
    if clockwise:
        curves = tuple(tuple((x, 2 * cy - y) for x, y in curve) for curve in curves)
    commands = tuple(
        command for i, curve in enumerate(curves) for command in (curve, (curve[-1], curves[(i + 1) % 4][0]))
    )
    return DevicePath(commands, closed=True)


def corner_round_rect_figure(corners, ellipse_width, ellipse_height, width, height) -> DevicePath:
    """A GM_ADVANCED rounded rectangle on the four transformed corners of its box.

    Corner radii are the logical proportions of half the top edge and half
    the right edge, each rounded up and then scaled to the nearest 28.4
    unit. Controls round each device component by the sign of its axis, as
    the axis-aligned construction does, and the lower half reflects the
    upper through the sum of the right-top and left-bottom corners.
    """
    lt, rt, rb, lb = corners
    if not ellipse_width or not ellipse_height:
        return DevicePath.polyline((rt, lt, lb, rb), closed=True)

    def scale(vector, proportion):
        return tuple(floor(value * proportion + Fraction(1, 2)) for value in vector)

    horizontal = scale(_half(_sub(rt, lt), up=True), Fraction(min(abs(ellipse_width), width), width))
    north = scale(_half(_sub(rt, rb), up=True), Fraction(min(abs(ellipse_height), height), height))
    vertical = (-north[0], -north[1])
    across = tuple(value >= 0 for value in horizontal)
    down = tuple(value < 0 for value in vertical)

    def control(point, corner, upward):
        return tuple(
            a + (1 if b >= a else -1) * circle_control(abs(b - a), upward=up)
            for a, b, up in zip(point, corner, upward, strict=True)
        )

    start, end = _add(rt, vertical), _sub(rt, horizontal)
    upper = [(start, control(start, rt, down), control(end, rt, across), end)]
    start, end = _add(lt, horizontal), _add(lt, vertical)
    upper.append((start, control(start, lt, across), control(end, lt, down), end))
    centre = _add(rt, lb)
    curves = (*upper, *(tuple(_sub(centre, point) for point in curve) for curve in upper))
    commands = tuple(
        command for i, curve in enumerate(curves) for command in (curve, (curve[-1], curves[(i + 1) % 4][0]))
    )
    return DevicePath(commands, closed=True)


def arc_cubics(
    left: int,
    top: int,
    right: int,
    bottom: int,
    start: tuple[int, int],
    end: tuple[int, int],
    *,
    null_pen=False,
    radial_bounds=None,
    clockwise=False,
    corners=None,
    sweep=None,
) -> tuple[tuple[Point, Point, Point, Point], ...]:
    """Cut an exclusive-bound ellipse at two radial directions.

    Normalize radials in the inclusive device box, then construct cubics in
    the exclusive-bound drawing box. WMF stores points on the radials, not
    points required to lie on the ellipse. ``corners`` gives the box by its
    28.4 corners instead.
    ``sweep`` is one of AngleArc's arcs instead; see ``angle_arc``.
    """
    x0, y0, x1, y1 = _ellipse_bounds(left, top, right, bottom, null_pen=null_pen)
    centre, horizontal, north = corner_axes(corners) if corners else box_axes((x0, y0, x1, y1))
    radial_left, radial_top, radial_right, radial_bottom = radial_bounds or (left, top, right, bottom)
    radial_cx = (radial_left + radial_right) / 2
    radial_cy = (radial_top + radial_bottom) / 2
    radial_rx = (radial_right - radial_left) / 2
    radial_ry = (radial_bottom - radial_top) / 2
    if clockwise:
        north = tuple(-value for value in north)
        radial_ry = -radial_ry

    def angle(point: tuple[int, int]):
        offset_x = float32(float32(point[0]) - radial_cx)
        offset_y = float32(radial_cy - float32(point[1]))
        x, y = float32(offset_x / radial_rx), float32(offset_y / radial_ry)
        # vArctan retains the radial's quadrant separately from its rounded
        # angle. Axis ties belong according to coordinate signs, not floor
        # of angle/90; this preserves native zero-length boundary pieces.
        quadrant = (0, 1, 3, 2)[(x < 0) + 2 * (y < 0)]
        return atan2_degrees(y, x), quadrant

    if sweep is not None:
        first, last, through = sweep
        (first, first_normal, first_quadrant), (last, last_normal, last_quadrant) = astuple(first), astuple(last)
    elif not (radial_rx and radial_ry):
        # A radial box without width or height cuts nowhere: the arc is the
        # whole degenerate ellipse, from and back to its zero-angle point.
        (first, first_quadrant), (last, last_quadrant) = (float32(0), 0), (float32(0), 0)
    else:
        (first, first_quadrant), (last, last_quadrant) = angle(start), angle(end)
    if sweep is None:
        # Choose endpoint precision before unwrapping. Nearly coincident angles
        # that compare equal request a full sweep, not the short-angle mode.
        accurate = 0 < abs(float32(last - first)) < SHORT_ANGLE
        first_normal = tuple(reversed(sincos_degrees(first, accurate=accurate)))
        last_normal = tuple(reversed(sincos_degrees(last, accurate=accurate)))
        through = first_quadrant != last_quadrant or last <= first
    axis_normals = ((1, 0), (0, 1), (-1, 0), (0, -1))
    boundaries = [first]
    if through:
        quadrant = (first_quadrant + 1) % 4
        boundaries.append(quadrant * 90)
        while quadrant != last_quadrant:
            quadrant = (quadrant + 1) % 4
            boundaries.append(quadrant * 90)
    boundaries.append(last)

    def device_point(nx: float, ny: float) -> Point:
        result = []
        for origin, horizontal_axis, vertical_axis in zip(centre, horizontal, north, strict=True):
            horizontal_offset = float32(float32(horizontal_axis) * nx)
            vertical_offset = float32(float32(vertical_axis) * ny)
            offset = float32(horizontal_offset + vertical_offset)
            # EBOX rounds the relative vector away from zero at ties, then
            # adds its integer centre. Translation must not change tie sense.
            result.append(origin + round_away(offset))
        return tuple(result)

    cubics = []
    if corners:
        quadrants = corner_ellipse_cubics(corners)
    else:
        quadrants = ellipse_cubics(left, top, right, bottom, null_pen=null_pen, clockwise=clockwise)
    for index, (a, b) in enumerate(pairwise(boundaries)):
        if 0 < index < len(boundaries) - 2:
            cubic = quadrants[round(a / 90) % 4]
            # Native BezierTo inherits the previous endpoint; a rounded
            # terminal point need not equal the canonical quadrant start.
            cubics.append((cubics[-1][-1], *cubic[1:]))
            continue
        # Only the radial endpoints use trigonometry. Quadrant boundaries
        # carry exact axis normals, even when the endpoints use Taylor mode.
        start_normal = first_normal if index == 0 else axis_normals[round(a / 90) % 4]
        end_normal = last_normal if index == len(boundaries) - 2 else axis_normals[round(b / 90) % 4]
        normals = arc_control_normals(a, b, start_normal, end_normal)
        # Quantize terminal-piece controls before flattening. Intermediate
        # quadrants use the ellipse construction, not this trigonometric cut.
        cubic = tuple(device_point(*normal) for normal in normals)
        if cubics:
            cubic = (cubics[-1][-1], *cubic[1:])
        cubics.append(cubic)
    return tuple(cubics)


def arc_figure(
    left: int,
    top: int,
    right: int,
    bottom: int,
    start: Point,
    end: Point,
    *,
    closure: Literal["open", "chord", "pie"] = "open",
    null_pen=False,
    radial_bounds=None,
    clockwise=False,
    corners=None,
    sweep=None,
) -> DevicePath:
    """Retain one arc figure, optionally closed directly or through its centre."""
    curves = arc_cubics(
        left,
        top,
        right,
        bottom,
        start,
        end,
        null_pen=null_pen,
        radial_bounds=radial_bounds,
        clockwise=clockwise,
        corners=corners,
        sweep=sweep,
    )
    if closure == "open":
        return DevicePath(curves, closed=start == end)
    if closure == "chord":
        closing = ((curves[-1][-1], curves[0][0]),)
    elif closure == "pie":
        bounds = _ellipse_bounds(left, top, right, bottom, null_pen=null_pen)
        centre, _, _ = corner_axes(corners) if corners else box_axes(bounds)
        # Native Pie appends the centre after the cubics and closes there,
        # including full revolutions. Preserve that order for styled pens.
        closing = ((curves[-1][-1], centre), (centre, curves[0][0]))
    else:
        raise ValueError(f"Unknown arc closure: {closure}")
    return DevicePath((*curves, *closing), closed=True)


def advanced_arc(
    mapping,
    box,
    start,
    end,
    *,
    direction=1,
    closure="open",
    null_pen=False,
    sweep=None,
    inside_frame=0,
    radial_box=None,
):
    """An arc figure on the corners of a logical box, as GM_ADVANCED and inside-frame pens draw it.

    A clockwise arc is the y-mirror image of a counterclockwise one, as a
    mirroring transform gives. ``sweep`` gives one of AngleArc's arcs, as the
    image has it, in place of the radial points. ``inside_frame`` is the width of
    a wide inside-frame pen, which insets the box at its corners; a box
    narrower than the pen gives None, as the native call then does nothing.
    ``radial_box`` normalizes the radials when it differs from the drawn box.
    """
    if inside_frame and inside_frame > min(abs(box[2] - box[0]), abs(box[3] - box[1])):
        return None
    clockwise = direction == 2
    radials = mapping.shape_box(*(radial_box or box), clockwise=clockwise)
    if sweep is None:
        box = mapping.shape_box(*box, clockwise=clockwise)
    elif clockwise:
        box = box[0], box[3], box[2], box[1]
    corners = _wrapped_corners(mapping.shape_corners(box, inside_frame=inside_frame))
    if null_pen and sweep is None:
        corners = null_pen_corners(corners)
    return arc_figure(
        *(value >> 4 for value in (*corners[0], *corners[2])),
        start,
        end,
        closure=closure,
        null_pen=null_pen,
        radial_bounds=radials,
        corners=corners,
        sweep=sweep,
    )


def circle_box(x: int, y: int, radius: int) -> tuple[int, int, int, int] | None:
    """The logical box of AngleArc's circle, or None if it leaves the 32-bit coordinates, where the call fails."""
    box = x - radius, y - radius, x + radius, y + radius
    return box if radius >= 0 and all(int32(edge) == edge for edge in (radius, *box)) else None


def angle_arc_figure(mapping, box, start, sweep, *, null_pen=False) -> DevicePath:
    """What AngleArc draws of the circle in a logical box.

    It sweeps counterclockwise for positive angles, whatever the arc
    direction; a negative sweep is the mirror image of its opposite. A
    mirrored page mirrors the arc. In GM_COMPATIBLE the box's corners map to
    whole pixels.
    """
    mirror = -1 if sweep < 0 else 1
    arcs = angle_arc(mirror * start, mirror * sweep)
    commands = ()
    for arc in arcs:
        commands += advanced_arc(
            mapping,
            box,
            None,
            None,
            direction=2 if mirror < 0 else 1,
            null_pen=null_pen,
            sweep=arc,
        ).commands
    return DevicePath(commands)


@dataclass(frozen=True)
class ShapeBox:
    """The device box that a rectangle, an ellipse or an arc is drawn in, its pixel edges exclusive at the far side."""

    left: int
    top: int
    right: int
    bottom: int
    # The 28.4 bounds under GM_ADVANCED.
    advanced: tuple[int, int, int, int] | None = None
    # The 28.4 corners that a figure is built on under GM_ADVANCED, with a wide
    # inside-frame pen (see ``Mapping.shape_corners``), and where 32 bits don't hold its edges.
    corners: tuple | None = None

    @property
    def pixels(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.right, self.bottom

    @property
    def empty(self) -> bool:
        return self.right <= self.left or self.bottom <= self.top


@dataclass(frozen=True)
class BoxFigure:
    """What a call draws in a box."""

    name: str  # The call's, or "rectangle" for a rounded box whose corners have no size.
    box: ShapeBox
    path: DevicePath
    # Whether it draws as a rectangle, as a rounded box without a logical width or height does.
    plain: bool
    # Whether the box is narrower than its inside-frame pen, which then fills it.
    covered: bool


@dataclass(frozen=True)
class BoxFigures:
    """The figures that calls draw in a box, by the mapping, pen and arc direction of a DC."""

    state: DrawingState

    @property
    def mapping(self) -> Mapping:
        return self.state.mapping

    def figure(self, name, a, pen) -> BoxFigure | None:
        """What the call draws with its realized ``pen``; None if it draws nothing."""
        if name == "round_rect" and not (a["ellipse_width"] and a["ellipse_height"]):
            name = "rectangle"
        a = self._shape_arguments(a, twice=name == "rectangle" and not pen.cosmetic)
        advanced = self._world_box
        if self.mapping.graphics_mode == GM_COMPATIBLE and name == "rectangle" and not self.mapping.rotated:
            advanced = advanced and self.state.pen.style != PS_NULL and not pen.cosmetic
        width = self._inside_frame(pen)
        covered = width > min(abs(a["right"] - a["left"]), abs(a["bottom"] - a["top"]))
        box = self._advanced_box(name, a, 0 if covered else width, pen) if advanced or width else None
        if not advanced:
            inset, box = box, self.compatible_box(name, a)
            box = replace(box, corners=inset.corners) if inset else box
        # In GM_COMPATIBLE an ExtCreatePen pen draws the far edges of an ellipse's box, and a
        # geometric one those of a rectangle's, which CreatePen pens and paths leave out.
        far = self.state.pen.geometric or (name == "ellipse" and self.state.pen.cosmetic)
        if advanced or (far and name in ("rectangle", "ellipse") and not self.state.recording_path):
            box = replace(box, right=box.right + 1, bottom=box.bottom + 1)
        if box.empty or covered and name in {"arc", "chord", "pie"}:
            return None
        plain = name == "rectangle"
        if plain:
            path = self._rectangle_path(box, pen)
        elif name == "ellipse":
            path = self._ellipse_path(box)
        elif name == "round_rect":
            path, plain = self._round_rect_path(a, box)
        else:
            path = self._arc_path(name, a, box)
        return BoxFigure(name, box, path, plain, covered)

    def _inside_frame(self, pen) -> int:
        """The width of a wide inside-frame pen, which draws within a figure's box; otherwise 0."""
        return self.state.pen.width if self.state.pen.style == PS_INSIDEFRAME and not pen.cosmetic else 0

    @property
    def _world_box(self) -> bool:
        """Whether shapes are drawn as in GM_ADVANCED, as they still are with a world transform it left behind."""
        return self.mapping.graphics_mode == GM_ADVANCED or self.mapping.world != IDENTITY_TRANSFORM

    def _advanced_box(self, name, a, inside_frame, pen) -> ShapeBox:
        """The box of a GM_ADVANCED call.

        Its paths use the transformed 28.4 box itself, lower-right inclusive.
        The integer box takes the ceiling of each edge.
        """
        box = self.mapping.shape_box(a["left"], a["top"], a["right"], a["bottom"], clockwise=self._clockwise)
        if name == "rectangle" and pen.cosmetic and not self.mapping.rotated:
            # Two corners give the box, which keeps its pixels where nothing scales it.
            corners = self.mapping.fixed_point(*box[:2]), self.mapping.fixed_point(*box[2:])
            if not self.mapping.translation_only:
                corners = _wrapped_corners(corners)
            (x0, y0), (x1, y1) = corners
            corners = (x0, y0), (x1, y0), (x1, y1), (x0, y1)
        else:
            corners = _wrapped_corners(self.mapping.shape_corners(box, inside_frame=inside_frame))
        if name != "rectangle" and self.state.pen.style == PS_NULL:
            corners = null_pen_corners(corners)
        xs, ys = zip(*corners, strict=True)
        bounds = min(xs), min(ys), max(xs), max(ys)
        return ShapeBox(*((value + 15) // 16 for value in bounds), bounds, corners)

    def compatible_box(self, name, a) -> ShapeBox:
        """The box of a GM_COMPATIBLE call."""
        corners = (a["left"], a["top"]), (a["right"], a["bottom"])
        if name == "rectangle":
            corners = starmap(self.mapping.device_point, corners)
            if not self.mapping.translation_only:
                corners = (tuple(int32(value * 16) >> 4 for value in point) for point in corners)
        else:
            corners = ((x + 8 >> 4, y + 8 >> 4) for x, y in self.mapping.fixed_points(corners))
        (left, right), (top, bottom) = map(sorted, zip(*corners, strict=True))
        if name == "rectangle" or left == right or top == bottom:
            return ShapeBox(left, top, right, bottom)
        # Curves are built from the 28.4 box, inclusive at the far edges, whose
        # 32-bit values wrap. That can turn the box over, or make it too wide.
        (x0, x1, across), (y0, y1, down) = _wrapped_edges(left, right), _wrapped_edges(top, bottom)
        (left, right), (top, bottom) = sorted((x0 >> 4, x1 >> 4)), sorted((y0 >> 4, y1 >> 4))
        corners = None
        if not (0 <= x1 - x0 < 1 << 31 and 0 <= y1 - y0 < 1 << 31):
            if self.state.pen.style == PS_NULL:  # As in ``_ellipse_bounds``.
                x0, x1, y0, y1 = x0 - 4 - 8 * across, x1 - 12 + 8 * across, y0 - 4 - 8 * down, y1 - 12 + 8 * down
            upper, lower = (y1, y0) if self._clockwise else (y0, y1)
            corners = _wrapped_corners(((x0, upper), (x1, upper), (x1, lower), (x0, lower)))
        return ShapeBox(left, top, right + 1, bottom + 1, corners=corners)

    def arc_to_path(self, a) -> DevicePath | None:
        """The arc that ArcTo draws a line to; None if it draws nothing."""
        return self._advanced_arc(self._shape_arguments(a)) if self._world_box else self.compatible_arc(a)

    def compatible_arc(self, a):
        """The figure a GM_COMPATIBLE Arc of the same box and radials draws; None if it draws nothing."""
        a = self._shape_arguments(a)
        box = self.compatible_box("arc", a)
        if box.empty:
            return None
        path = self._arc_path("arc", a, box)
        return path if path and path.commands else None

    @property
    def _clockwise(self) -> bool:
        """Whether figures run clockwise: with AD_CLOCKWISE, or on a page that its layout mirrors, but not with both."""
        return self.mapping.rtl != (self.state.arc_direction == 2)

    def _shape_arguments(self, a, *, twice=False) -> dict:
        """A shape's arguments, with its box where ``shape_edges`` puts it."""
        left, right = self.mapping.shape_edges(a["left"], a["right"], twice=twice)
        return {**a, "left": left, "right": right}

    def _advanced_arc(self, a, closure="open"):
        """A GM_ADVANCED arc figure in world orientation; see ``advanced_arc``.

        A wide inside-frame pen insets the box, and a box narrower than the
        pen gives None.
        """
        return advanced_arc(
            self.mapping,
            (a["left"], a["top"], a["right"], a["bottom"]),
            (a["start_x"], a["start_y"]),
            (a["end_x"], a["end_y"]),
            direction=1 + self._clockwise,
            closure=closure,
            null_pen=self.state.pen.style == PS_NULL,
            inside_frame=self._inside_frame(self.state.realize_pen()),
        )

    def _rectangle_path(self, box, pen) -> DevicePath:
        # Hairline rectangles use the integer box, except in paths.
        if box.corners and (self.mapping.rotated or not pen.cosmetic or self.state.recording_path):
            lt, rt, rb, lb = box.corners
        else:
            x0, y0, x1, y1 = box.left * 16, box.top * 16, (box.right - 1) * 16, (box.bottom - 1) * 16
            if self._clockwise:
                y0, y1 = y1, y0
            lt, rt, rb, lb = (x0, y0), (x1, y0), (x1, y1), (x0, y1)
        return DevicePath.polyline((rt, lt, lb, rb), closed=True)

    def _ellipse_path(self, box) -> DevicePath:
        if box.corners:
            return DevicePath(corner_ellipse_cubics(box.corners), closed=True)
        null_pen = self.state.pen.style == PS_NULL
        commands = ellipse_cubics(*box.pixels, null_pen=null_pen, clockwise=self._clockwise)
        return DevicePath(commands, closed=True)

    def _round_rect_path(self, a, box) -> tuple[DevicePath, bool]:
        """A rounded box, and whether it draws as a plain one."""
        # Corner proportions are established before integer device
        # mapping, just like arc radial directions.
        # A box with no logical width or height draws as the plain box.
        logical_width, logical_height = abs(a["right"] - a["left"]), abs(a["bottom"] - a["top"])
        across, down = box.right - box.left, box.bottom - box.top
        width = Fraction(abs(a["ellipse_width"]) * across, logical_width) if logical_width else 0
        height = Fraction(abs(a["ellipse_height"]) * down, logical_height) if logical_height else 0
        path = round_rect_figure(
            *box.pixels,
            width,
            height,
            null_pen=self.state.pen.style == PS_NULL,
            clockwise=self._clockwise,
            corners=box.corners,
        )
        return path, not width or not height

    def _arc_path(self, name, a, box) -> DevicePath | None:
        closure = "open" if name == "arc" else name
        if self._world_box or self._inside_frame(self.state.realize_pen()):
            return self._advanced_arc(a, closure)
        # GM_COMPATIBLE arcs run counterclockwise in device space, so
        # a mirroring mapping reflects the radials.
        sx, sy = (1 if value >= 0 else -1 for value in self.mapping.linear_scale)
        x0, x1 = sorted((sx * a["left"], sx * a["right"]))
        y0, y1 = sorted((sy * a["top"], sy * a["bottom"]))
        return arc_figure(
            *box.pixels,
            (sx * a["start_x"], sy * a["start_y"]),
            (sx * a["end_x"], sy * a["end_y"]),
            closure=closure,
            null_pen=self.state.pen.style == PS_NULL,
            radial_bounds=(x0, y0, x1, y1),
            clockwise=self._clockwise,
            corners=box.corners,
        )
