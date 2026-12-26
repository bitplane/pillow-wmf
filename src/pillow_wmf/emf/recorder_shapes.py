"""The EMF records of lines, shapes and paths."""

import contextlib
from dataclasses import replace
from fractions import Fraction

from ..clip import outline_region
from ..constants import (
    FLOODFILLBORDER,
    GM_ADVANCED,
    GM_COMPATIBLE,
    MM_ANISOTROPIC,
    MM_ISOTROPIC,
    MM_TEXT,
    PS_INSIDEFRAME,
    PS_NULL,
)
from ..ellipse import angle_arc_figure, circle_box
from ..gdi import InvalidOperation
from ..mapping import rounded
from ..raster_state import RecordedPath
from ..stroke import widened_box
from . import fixed, variable
from .recorder_bounds import (
    box_around,
    clipped_box,
    device_box,
    device_rect,
    line_box,
    line_start,
    page_reversed,
    path_box,
    pixel_at,
    pixels_across,
    shape_box,
    stroked_box,
    strokes_wide,
    united,
    wrapped_point,
)
from .recorder_boxes import replayed_box, replayed_corners
from .recorder_paths import arc_to_path, box_figures, path_context
from .recorder_regions import Regions
from .recorder_state import EMPTY_BOX, Rect

PT_MOVETO = 6


def _fits16(points) -> bool:
    return all(-32768 <= value <= 32767 for point in points for value in point)


def _poly_draw_valid(types, count) -> bool:
    """Whether PolyDraw accepts these point types: moves, lines and whole cubics."""
    if len(types) != count:
        return False
    index = 0
    while index < count:
        kind = types[index] & ~1
        if kind in (2, 6):  # PT_LINETO, PT_MOVETO
            index += 1
        elif kind == 4 and index + 2 < count and all(t & ~1 == 4 for t in types[index : index + 3]):
            index += 3
        else:
            return False
    return True


RADIAL_LENGTH = 1024  # In boxes.


class Shapes(Regions):
    """Records figures, whether they are drawn or join the path, and what is done with that."""

    def _world_direction(self, state) -> int:
        """The arc direction in world space, where playback takes it.

        GM_COMPATIBLE has it in device space, so a page mirrored along one
        axis reverses it. Where the mode fixes the scale, GDI goes by the mode
        alone: the units of all but MM_TEXT run upward.
        """
        mapping, mode = state.mapping, state.mapping.mode
        if mapping.graphics_mode != GM_COMPATIBLE:
            return state.arc_direction
        across, down = page_reversed(state)
        if self._page_width is not None:
            across ^= mapping.rtl  # The layout mirrors the page too, which Windows doesn't count.
        elif mode not in (MM_ISOTROPIC, MM_ANISOTROPIC):
            across, down = False, mode != MM_TEXT
        return state.arc_direction if across == down else 3 - state.arc_direction

    def _arc_direction(self, state, records):
        direction = self._world_direction(state)
        if direction != state.file.arc_direction:
            records.append(fixed.SetArcDirection(direction))
            state.file = replace(state.file, arc_direction=direction)

    def _draw_figure(self, state, name, a) -> None:
        """Account a shape by the points of its figure, control points included."""
        figures = box_figures(state)
        figure = figures.figure(name, a, figures.state.realize_pen())
        points = [point for command in figure.path.commands for point in command] if figure is not None else ()
        if figure is not None and figure.covered:  # A pen wider than its box fills that, and reaches no further.
            self._draw(state, pixels_across(points))
            return
        box, points = (None, points) if strokes_wide(state) else (pixels_across(points), ())
        self._draw(state, stroked_box(state, box, frame=name == "rectangle", fixed_points=points))

    def _shape_box(self, state, a, *, twice=False) -> tuple[dict, Rect | None]:
        """The arguments of a shape with the box that its record is to draw, and that box as the record holds it."""
        if self._as_drawn and state.mapping.rtl:  # Which playback doesn't move as GDI does.
            left, right = state.mapping.shape_edges(a["left"], a["right"], twice=twice)
            a = {**a, "left": left, "right": right}
        return a, shape_box(state, a)[1]

    def _replayed(self, state) -> bool:
        """Whether a shape is recorded for what a replay makes of it, and not as Windows does."""
        return self._as_drawn and state.mapping.graphics_mode == GM_COMPATIBLE and not state.mapping.rotated

    def _record_box(self, a, state, records, record_type, *extra):
        rectangle = record_type is fixed.Rectangle or 0 in extra  # Without round corners it is a rectangle.
        wide = state.wide_pen
        outer, _ = shape_box(state, a)
        placed, inner = self._shape_box(state, a, twice=rectangle and wide)
        if self._replayed(state):
            inner, fine = replayed_box(state, placed, rectangle=rectangle)
            if inner is not None and extra and not rectangle:
                extra, corners_fine = replayed_corners(state, placed, inner, extra)
                fine = fine and corners_fine
            self._fine_enough(state, fine)
        self._arc_direction(state, records)  # Drawn the same either way, but recorded.
        if inner is not None:
            records.append(record_type(*inner, *extra))
        style = state.pen_object.style
        if style == PS_NULL and state.brush_null:
            return  # Neither outline nor interior is drawn.
        advanced = state.mapping.graphics_mode == GM_ADVANCED
        left, top, right, bottom = outer
        left, right = state.mapping.shape_edges(left, right, twice=rectangle and wide)
        curve = None
        if not (rectangle or advanced or state.mapping.rotated):
            place = {"left": left, "top": top, "right": right, "bottom": bottom}
            curve = box_figures(state).compatible_box("ellipse", place)
        if style == PS_NULL and curve is not None and 1 in (curve.right - curve.left, curve.bottom - curve.top):
            return  # Without an outline it is smaller than its box, which leaves nothing of a pixel.
        if (
            (style == PS_INSIDEFRAME and wide)
            or not rectangle
            and (advanced or style == PS_NULL or curve is not None and curve.corners)
        ):
            curved = "ellipse" if record_type is fixed.Ellipse else "round_rect"
            self._draw_figure(state, "rectangle" if rectangle else curved, a)
            return
        box, points = None, ()
        if curve is not None:
            # Its far edges stay in the bounds once the DC has held a world transform.
            inset = int(not state.world_transformed)
            if not (inset and curve.empty):
                box = curve.left, curve.top, curve.right - inset, curve.bottom - inset
        elif rectangle and advanced and wide:
            # A wide pen reaches out from where the corners are exactly.
            corners = ((left, top), (right, top), (right, bottom), (left, bottom))
            points = tuple(wrapped_point(state.mapping.fixed_point(x, y)) for x, y in corners)
        else:
            box = device_rect(state, left, top, right, bottom, rectangle=rectangle, wide=wide)
        self._draw(state, stroked_box(state, box, frame=rectangle, fixed_points=points))

    def _record_rectangle(self, a, state, records):
        self._record_box(a, state, records, fixed.Rectangle)

    def _record_ellipse(self, a, state, records):
        self._record_box(a, state, records, fixed.Ellipse)

    def _record_round_rect(self, a, state, records):
        self._record_box(a, state, records, fixed.RoundRect, a["ellipse_width"], a["ellipse_height"])

    def _radial(self, a, state, records, record_type, name):
        """Arcs, chords and pies count only the drawn sweep, and a pie its centre."""
        placed, inner = self._shape_box(state, a)
        if self._replayed(state):
            inner, fine = replayed_box(state, placed, rectangle=False)
            self._fine_enough(state, fine)
        self._arc_direction(state, records)
        if inner is not None:
            radials = a["start_x"], a["start_y"], a["end_x"], a["end_y"]
            if self._as_drawn and state.mapping.graphics_mode == GM_COMPATIBLE:
                if inner[0] == inner[2] or inner[1] == inner[3]:
                    self._flat_arc(a, state, records, name)
                    return
                radials = self._moved_radials(placed, inner)
            records.append(record_type(*inner, *radials))
        self._draw_figure(state, name, a)

    def _flat_arc(self, a, state, records, name):
        """The part of a line that is drawn in a box a pixel wide, where a replay draws all of it."""
        figures = box_figures(state)
        figure = figures.figure(name, a, figures.state.realize_pen())
        if figure is not None:
            curves = figure.path.commands
            corners = curves[0][0], *(curve[-1] for curve in curves)
            line = {"points": tuple(state.mapping.fixed_logical_point(*corner) for corner in corners)}
            (self._record_polyline if name == "arc" else self._record_polygon)(line, state, records)

    @staticmethod
    def _moved_radials(a, box) -> tuple[int, int, int, int]:
        """Points in the same directions from the centre of the recorded ``box`` as those of the call have from its own.

        They are far out, so that rounding turns them little, but not beyond 32 bits.
        """
        result, side = [], max(abs(box[2] - box[0]), abs(box[3] - box[1]))
        room = 0x7FFFFFFF - max(map(abs, box))
        length = min(RADIAL_LENGTH, max(Fraction(1, 2), Fraction(room, side)))
        for x, y in ((a["start_x"], a["start_y"]), (a["end_x"], a["end_y"])):
            across = Fraction(2 * x - a["left"] - a["right"], abs(a["right"] - a["left"]))
            down = Fraction(2 * y - a["top"] - a["bottom"], abs(a["bottom"] - a["top"]))
            longest = max(abs(across), abs(down)) or 1
            for part, near, far in ((across, box[0], box[2]), (down, box[1], box[3])):
                result.append(rounded(Fraction(near + far, 2) + part / longest * length * abs(far - near)))
        return tuple(result)

    def _record_arc(self, a, state, records):
        self._radial(a, state, records, fixed.Arc, "arc")

    def _record_chord(self, a, state, records):
        self._radial(a, state, records, fixed.Chord, "chord")

    def _record_pie(self, a, state, records):
        self._radial(a, state, records, fixed.Pie, "pie")

    def _stroke_from_position(self, state, path):
        """Account a line from the current position into ``path``; move to where it ends."""
        points = [point for command in path.commands for point in command]
        logical, exact, pixels = line_start(state)
        wide = strokes_wide(state)
        if wide and state.mapping.graphics_mode == GM_ADVANCED:
            logical, exact = (), (*exact, *state.mapping.fixed_points(logical))
        start = united(path_box(state, logical), box_around(pixels))
        if not wide:
            # A thin figure spans the pixels its 28.4 points lie across.
            start, exact, points = united(pixels_across(points), start), (), ()
        self._draw(state, stroked_box(state, start, fixed_points=(*exact, *points)))
        state.ended_at(path.commands[-1][-1])

    def _record_arc_to(self, a, state, records):
        placed, inner = self._shape_box(state, a)
        self._arc_direction(state, records)
        if inner is None:
            return
        start, end = (a["start_x"], a["start_y"]), (a["end_x"], a["end_y"])
        self._start_line(state, records)
        records.append(fixed.ArcTo(*inner, *start, *end))
        path = arc_to_path(state, a)
        if path is None:
            return  # A box narrower than an inside-frame pen: the call does nothing.
        self._stroke_from_position(state, path)

    def _record_move_to(self, a, state, records):
        records.append(fixed.MoveToEx(a["x"], a["y"]))
        state.move_to(a["x"], a["y"])

    def _record_line_to(self, a, state, records):
        self._start_line(state, records, line=True)
        records.append(fixed.LineTo(a["x"], a["y"]))
        self._draw(state, line_box(state, ((a["x"], a["y"]),), line_start(state, line=True)))
        state.drawn_to(a["x"], a["y"])

    def _points(self, a, state, records, wide, narrow, *, key="points", to=False):
        points = tuple(tuple(point) for point in a[key])
        # The *To forms start from the current position, unless PolyDraw
        # opens with a move.
        moves = "types" in a and a["types"][:1] == bytes((PT_MOVETO,))
        if to and not moves:
            self._start_line(state, records)
        start = line_start(state) if to and not moves else ((), (), ())
        figure = narrow in (variable.Polyline16, variable.Polygon16)
        if figure and not points:
            return  # The call fails.
        drawn = not figure or len(points) > 1
        bounds = clipped_box(state, line_box(state, points, start)) if drawn else None
        record_type = narrow if _fits16(points) else wide
        extra = (a["types"],) if "types" in a else ()
        records.append(record_type(bounds or EMPTY_BOX, points, *extra))
        self._settle(state, bounds)
        if to and points:
            if "types" not in a:
                state.drawn_to(*points[-1])
            elif _poly_draw_valid(a["types"], len(points)):  # An invalid PolyDraw is recorded but moves nothing.
                state.poly_drawn(points, a["types"])

    def _record_polyline(self, a, state, records):
        self._points(a, state, records, variable.Polyline, variable.Polyline16)

    def _record_polygon(self, a, state, records):
        self._points(a, state, records, variable.Polygon, variable.Polygon16)

    def _record_poly_bezier(self, a, state, records):
        self._points(a, state, records, variable.PolyBezier, variable.PolyBezier16)

    def _record_polyline_to(self, a, state, records):
        self._points(a, state, records, variable.PolylineTo, variable.PolylineTo16, to=True)

    def _record_poly_bezier_to(self, a, state, records):
        self._points(a, state, records, variable.PolyBezierTo, variable.PolyBezierTo16, to=True)

    def _record_poly_draw(self, a, state, records):
        self._points(a, state, records, variable.PolyDraw, variable.PolyDraw16, to=True)

    def _figures(self, figures, state, records, wide, narrow):
        figures = tuple(tuple(tuple(point) for point in figure) for figure in figures)
        flat = tuple(point for figure in figures for point in figure)
        closed = narrow is variable.PolyPolygon16
        if closed and len(flat) < 2 and not self.replaying:
            return  # The call fails.
        drawn = not closed or min(map(len, figures)) > 1
        bounds = clipped_box(state, line_box(state, flat)) if drawn else None
        record_type = narrow if _fits16(flat) else wide
        records.append(record_type(bounds or EMPTY_BOX, figures))
        self._settle(state, bounds)

    def _record_poly_polygon(self, a, state, records):
        if not a["polygons"]:
            records.append(variable.PolyPolygon16(EMPTY_BOX, ()))  # The call fails.
            return
        self._figures(a["polygons"], state, records, variable.PolyPolygon, variable.PolyPolygon16)

    def _record_poly_polyline(self, a, state, records):
        self._figures(a["polylines"], state, records, variable.PolyPolyline, variable.PolyPolyline16)

    def _record_angle_arc(self, a, state, records):
        x, y, radius = a["x"], a["y"], a["radius"]
        records.append(fixed.AngleArc(x, y, radius & 0xFFFFFFFF, a["start"], a["sweep"]))
        box = circle_box(x, y, radius)
        if box is None:
            return  # The call fails.
        path = angle_arc_figure(state.mapping, box, a["start"], a["sweep"])
        self._stroke_from_position(state, path)

    def _record_set_pixel(self, a, state, records):
        records.append(fixed.SetPixelV(a["x"], a["y"], a["color"]))
        place = wrapped_point if state.mapping.translation_only else pixel_at
        x, y = place(state.mapping.device_point(a["x"], a["y"]))
        self._draw(state, (x, y, x, y) if x < 0x7FFFFFFF and y < 0x7FFFFFFF else None)

    def _record_flood_fill(self, a, state, records):
        self._record_ext_flood_fill(a | {"mode": FLOODFILLBORDER}, state, records)

    def _record_ext_flood_fill(self, a, state, records):
        records.append(fixed.ExtFloodFill(a["x"], a["y"], a["color"], a["mode"]))
        # A flood can reach anywhere: it claims the whole reference device.
        width, height = self.device.pixels
        self._draw(state, (0, 0, width - 1, height - 1))

    # Paths

    def _record_begin_path(self, a, state, records):
        records.append(fixed.BeginPath())
        state.recording_path, state.path = True, RecordedPath()

    def _record_close_figure(self, a, state, records):
        records.append(fixed.CloseFigure())

    def _record_flatten_path(self, a, state, records):
        records.append(fixed.FlattenPath())  # It changes neither what the path covers nor its bounds.

    def _record_widen_path(self, a, state, records):
        records.append(fixed.WidenPath())
        if state.path is None:
            return
        with contextlib.suppress(InvalidOperation):  # WidenPath failed and left the path as it was.
            context = path_context(state)
            context.widen_path()
            state.path = context.state.path

    def _record_end_path(self, a, state, records):
        records.append(fixed.EndPath())
        state.recording_path = False

    def _record_abort_path(self, a, state, records):
        records.append(fixed.AbortPath())
        state.recording_path, state.path = False, None

    def _consume_path(self, state, records, record_type, *, stroke):
        """Draw the path and discard it. An open one cannot be drawn: the call fails and keeps it."""
        bounds = None
        if not state.recording_path:
            points = [
                point for path in state.path_figures(close=False) for command in path.commands for point in command
            ]
            reach = state.extent() if stroke else (0, 0)
            box = box_around(points)
            if box and reach != (0, 0):
                box = widened_box(box, reach)
            bounds = clipped_box(state, box and pixels_across((box[:2], box[2:])))
            state.path = None
        records.append(record_type(*(bounds or EMPTY_BOX)))
        self._settle(state, bounds)

    def _record_fill_path(self, a, state, records):
        self._consume_path(state, records, fixed.FillPath, stroke=False)

    def _record_stroke_path(self, a, state, records):
        self._consume_path(state, records, fixed.StrokePath, stroke=True)

    def _record_stroke_and_fill_path(self, a, state, records):
        self._consume_path(state, records, fixed.StrokeAndFillPath, stroke=True)

    def _record_select_clip_path(self, a, state, records):
        records.append(fixed.SelectClipPath(a["mode"]))
        if state.recording_path:
            return  # An open path cannot clip: the call fails and keeps it.
        if state.path is not None:
            contours = tuple(list(path.flattened().vertices) for path in state.path_figures(close=True))
            # A path without figures makes no region and keeps the clip. For a very tall one the call fails.
            region = outline_region(contours, state.polygon_fill_mode) if contours else None
            if region is not None:
                self._combine_clip(state, region, a["mode"])
        state.path = None

    def _record_gradient_fill(self, a, state, records):
        vertices = tuple(tuple(vertex) for vertex in a["vertices"])
        corners = [state.mapping.device_point(x, y) for x, y, *_ in vertices]
        if not all(abs(value) <= 1 << 27 for corner in corners for value in corner):
            box = None  # The call fails so far out, and is recorded all the same.
        elif state.mapping.rotated and state.mapping.graphics_mode == GM_ADVANCED:
            box = device_box(state, ((x, y) for x, y, *_ in vertices))
        else:
            box = box_around(corners)
        if box is not None and (box[0] == box[2] or box[1] == box[3]):
            box = None  # Nothing lies between its edges.
        bounds = clipped_box(state, (box[0], box[1], box[2] - 1, box[3] - 1) if box else None)
        meshes = tuple(tuple(mesh) for mesh in a["meshes"])
        records.append(variable.GradientFill(bounds or EMPTY_BOX, a["mode"], vertices, meshes))
        self._settle(state, bounds)
