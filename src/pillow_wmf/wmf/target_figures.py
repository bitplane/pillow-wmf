"""Lines, figures and paths of an EMF as records of a WMF."""

from contextlib import nullcontext
from dataclasses import replace
from fractions import Fraction
from math import ceil, cos, floor, isfinite, radians, sin
from typing import NamedTuple

from ..binary import ResourceLimitError
from ..constants import (
    BS_HATCHED,
    MM_ANISOTROPIC,
    PS_INSIDEFRAME,
    PS_NULL,
    PS_SOLID,
    R2_COPYPEN,
    RGN_DIFF,
    TRANSPARENT,
    WINDING,
)
from ..ellipse import BoxFigures
from ..gdi import Call
from ..geometry import Curves, DevicePath
from ..mapping import Mapping, round_half_away
from ..numeric import float32
from ..raster import RasterContext
from ..raster_paint import RasterPainter
from ..raster_state import PEN_CALLS, RecordedPath
from ..widener import edge_distance
from . import fixed, variable
from .bindings import RECORDS
from .conversion_clip import RaggedClip
from .conversion_dashes import dashes
from .conversion_objects import NULL_PEN
from .conversion_reach import MANY, cut_area, cut_line, end_within_reach, in_parts, reached
from .conversion_units import FARTHEST
from .conversion_winding import crowded, layers, paints_again, paints_over
from .target_objects import DRAWING_RECORDS, NO_PEN, Objects

FLAT_CAP = 2  # PS_ENDCAP_FLAT, as a pen of the state numbers it.
MITER_JOIN = 2  # PS_JOIN_MITER, likewise.
DASHED = range(PS_SOLID + 1, PS_NULL)  # The pen styles that have dashes.
CURVES = "poly_bezier", "poly_bezier_to", "poly_draw"
MITERS = 1 << 20  # Limits past this can reach farther than GDI has numbers for.
DASHES = 24  # Their patterns repeat after this many pixels, or a part of it.
BOXES = "rectangle", "round_rect", "ellipse"
LINES = fixed.LineTo, fixed.Arc, variable.Polyline  # The records that draw, but don't fill.
EXTENDING = "line_to", "polyline_to", "poly_bezier_to", "arc_to", "angle_arc"  # They go on with a pen's dashes.


def _extent(figure):
    """From where to where the line of a figure runs, across and down, in 28.4."""
    points = figure.box.corners and figure.box.corners[::2]  # The others can be a sixteenth off.
    points = points or [point for command in figure.path.commands for point in command]
    return [(min(axis), max(axis)) for axis in zip(*points, strict=True)]


class _Sheet(NamedTuple):
    """The size of a surface without pixels."""

    width: int
    height: int

    def pixels(self):
        return None


class Figures(Objects):
    """Writes lines, figures and paths, and the outlines of pens that a WMF doesn't have."""

    def invoke(self, call):
        self._outlined = self._flat = self._merged = self._pictured = False
        self._drawing = call.name
        before = None if self.as_windows else self._state.snapshot()
        start = len(self.records)
        result = super().invoke(call)
        drawn = True
        if before is not None and self._beyond(call, before):
            self._outlined, self._pictured = False, True
        if self._outlined:
            self._outlined = False
            drawn = self._outline(call, before.snapshot(), start)
        elif before is not None and before.miter_limit > MITERS and call.name in PEN_CALLS:
            drawn = self._reaches(call, before.snapshot())
        if self._pictured or not drawn:  # GDI doesn't fill what its pen reaches too far for.
            self._drop_drawing(start)
            self.position = None
        if self._pictured:
            self._draw_pixels(call, before)
        return result

    def _drop_drawing(self, start):
        self.records[start:] = [each for each in self.records[start:] if not isinstance(each, DRAWING_RECORDS)]

    def picture(self):
        """Hold what this call draws as a picture, instead of its records."""
        self._pictured = True

    def _beyond(self, call, state):
        """Whether GDI has no numbers for a pen or for the points of curves, which their lines don't show."""
        name = call.name
        if name == "begin_path":
            self._far_path = False
        far = name in CURVES and self.overflows(call.kwargs["points"])
        if state.recording_path:
            self._far_path |= far
            return False
        if name not in PEN_CALLS and name != "fill_path":
            return False
        pen = state.pen
        wide = name != "fill_path" and pen.style != PS_NULL and self.places.widest(pen.width) >= FARTHEST
        return wide or far or name.endswith("_path") and bool(state.path) and self._far_path

    def _reaches(self, call, state):
        """Whether GDI has numbers for all that a pen could draw with its miter limit, which a WMF doesn't hold."""
        context = RasterContext.measuring(state, fonts=self._given_fonts)
        for each in self._path_calls(call, state):
            context.invoke(each)
        return context._painter().strokes(state.path_figures(close=False), miter=call.name == "rectangle")

    def _path_calls(self, call, state):
        """What makes the path that the pen draws along, unless the state has that already."""
        if call.name not in ("stroke_path", "stroke_and_fill_path"):
            return Call("begin_path", ()), call, Call("end_path", ())
        if call.name == "stroke_and_fill_path" and state.path:
            state.path = RecordedPath((commands, True) for commands, _ in state.path)
        return ()

    def _draw_pixels(self, call, state):
        """Draw what the page has of a figure as a picture, where GDI has no numbers for the figure within a WMF."""
        after, self._state = self._state, state
        try:
            self.transfers.stamp_page(call)
        except ResourceLimitError:
            self.lose(f"What this {call.name} draws takes too much work to find")
        finally:
            self._state = after

    def _outline(self, call, state, start):
        """Fill the outlines of what a pen draws that no pen of a WMF does. False where it reaches too far for GDI.

        The records from ``start`` on fill the figure itself.
        """
        box = self._box(call, state)
        if box and box.covered:  # The pen fills it, for it is no wider than what goes inside of it.
            self._drop_drawing(start)
            self._draw_as_pen([self.places.figure(box.path, close=True)])
            return True
        calls = self._path_calls(call, state)
        if not state.pen.geometric and state.pen.pattern:
            beside = start if box and box.plain and self._fills(start) else None
            self._draw_dashes(calls, state, beside, extend=call.name in EXTENDING)
            return True
        if call.name == "rectangle" and not state.pen.geometric:
            state.pen = replace(state.pen, geometric=True, join=MITER_JOIN)  # Only a path rounds its corners.
        if self._flat:
            state.pen = replace(state.pen, cap=FLAT_CAP)
        context = RasterContext.measuring(state, fonts=self._given_fonts)
        try:
            for each in calls:
                context.invoke(each)
            painter = context._painter()
            if not painter.strokes(state.path_figures(close=False)):
                return False
            if not painter.widens():
                return True
            covered = self._covered(state) if self._fills_beside(start) else None
            context.invoke(Call("widen_path", ()))
        except ResourceLimitError:
            self._pictured = True
            return True
        figures = [self.places.figure(figure, close=True) for figure in state.path_figures(close=True)]
        # The same one again adds nothing, and tiny dashes have thousands of them.
        figures = [figure for figure in dict.fromkeys(figures) if len(figure) > 2]
        if not figures:
            return True
        if covered is not None:
            self._keep_off(start, covered, figures)
        self._draw_as_pen(figures)
        return True

    def _box(self, call, state):
        """What GDI makes of a box that isn't for a path."""
        if call.name in BOXES and not state.recording_path:
            pen = RasterContext.measuring(state, fonts=self._given_fonts)._painter().realized_pen
            return BoxFigures(state).figure(call.name, call.kwargs, pen)

    def _covered(self, state):
        """The pixels of the page that the pen covers along the path of a DC."""
        left, top, right, bottom = self._bounds
        paths = state.path_figures(close=False)
        if state.rop2 == R2_COPYPEN:
            paths = [path.flattened() for path in paths]  # As GDI does where it fills the figure too.
        moved = [
            replace(path, commands=[tuple((x - 16 * left, y - 16 * top) for x, y in each) for each in path.commands])
            for path in paths
        ]
        region = RasterPainter(_Sheet(right - left, bottom - top), state).stroke_region(moved)
        return region.offset(left, top)

    def _fills(self, start):
        return any(isinstance(each, DRAWING_RECORDS) and not isinstance(each, LINES) for each in self.records[start:])

    def _fills_beside(self, start):
        """Whether it shows that GDI fills a figure only beside its outline, and not below it."""
        if not self._fills(start):
            return False
        pen = self._state.pen
        gaps = pen.brush is not None and pen.brush.style == BS_HATCHED and self._state.background_mode == TRANSPARENT
        return gaps or not paints_over(self._state.rop2)

    def _keep_off(self, start, covered, figures=()):
        """Clip what was drawn since ``start`` to what lies outside of an outline, which has these pixels."""
        at = next(at for at in range(start, len(self.records)) if isinstance(self.records[at], DRAWING_RECORDS))
        drawn, self.records[at:] = self.records[at:], ()
        before = self._state.clip
        clip = before.combine(covered, RGN_DIFF, self._bounds)
        if self.fine_clips is not None and figures:
            self.fine_clips.add(before, clip, figures, RGN_DIFF, WINDING)
        self.write(fixed.SaveDC())
        self.write_clip(clip)
        for each in drawn:
            self.records.append(each)
            if not isinstance(each, RaggedClip):
                self._follow_clip(each)
        self.write(fixed.RestoreDC(-1))

    def _draw_as_pen(self, figures):
        """Fill figures with what the pen draws."""
        self.write(fixed.SaveDC())
        self.write(fixed.SetPolyFillMode(WINDING))
        brush = self._state.pen.brush
        moved = brush and self._moved(brush, opaque=False)
        self._show(self._pen, moved or self._pen_brush(self._pen))
        if self._flat or self._merged:  # The WMF has a pen for other lines.
            self.write(fixed.SelectObject(self._stock_slot(NULL_PEN)))
        with self.own_objects():
            self._polygons(figures, mode=WINDING)
        self.write(fixed.RestoreDC(-1))

    def _draw_dashes(self, calls, state, beside, *, extend):
        """Draw the dashes of a thin pen one by one. What the records from ``beside`` on fill stays off the outline."""
        context = RasterContext.measuring(state, fonts=self._given_fonts)
        for each in calls:
            context.invoke(each)
        if beside is not None:
            self._keep_off(beside, self._covered(state))
        position = self._state.use_pen() if extend else 0
        lines = []
        for path in state.path_figures(close=False):
            pieces, position = dashes(path.flattened().vertices, state.pen.pattern, position, self._bounds)
            lines += pieces
            self._state.dash, position = (self._state.pen, position), 0
        if not lines:
            return
        self.write(fixed.SaveDC())
        self._show(self._pen, fixed.CreatePenIndirect(PS_SOLID, 0, 0, self._pens[self._pen]["color"]))
        with self.own_objects():
            for line in lines:
                self._polyline(map(self.places.whole, line))
        self.write(fixed.RestoreDC(-1))

    # Lines and figures

    def _places(self, points, **how):
        """Where the points of a figure go. One that GDI can't convert takes numbers of the point before it.

        Windows leaves out a figure that has one, but for some under far larger transforms.
        """
        if self.as_windows or self.mapping.converts(points):
            return self.places.all(points)
        return tuple(map(self.places.whole, self._mapped_path(points, **how)))

    def _polyline(self, points):
        points = tuple(points)
        if self.as_windows or reached(*points):
            if len(points) > MANY and not self.as_windows and self._state.pen.style not in DASHED:
                for first in range(0, len(points) - 1, MANY - 1):
                    self.write(variable.Polyline(points[first : first + MANY]))
                return
            self.write(variable.Polyline(points))
            return
        if not self._cuts(points):
            return
        dashed = self._state.pen.style in DASHED and self._has_room(DASHES)
        for piece in cut_line(points, float(DASHES * self.units.per_pixel[0]) if dashed else 0):
            self.write(variable.Polyline(piece))

    def _cuts(self, *figures):
        """Whether figures can be cut to what a WMF reaches. It asks for coarser units if the pen would show where."""
        most = FARTHEST * max(self.units.per_pixel)
        if any(abs(value) >= most for figure in figures for point in figure for value in point):
            self._pictured = True  # GDI can still draw it from the EMF.
            return False
        if not self._has_room(self.places.widest(self._pens.get(self._pen, {}).get("width", 0)) // 2 + 1):
            self.too_far = True
        return True

    def _has_room(self, pixels):
        """Whether a WMF has numbers for places this far outside the picture."""
        left, top, right, bottom = self._bounds
        box = self.units.box(left - pixels, top - pixels, right + pixels, bottom + pixels)
        return reached(box)

    def _recorded(self, call, prepared, result):
        """Whether an open path takes the figure."""
        if not self._state.recording_path:
            return False
        getattr(RasterContext, f"_apply_{call.name}")(self, call, prepared, result)
        return True

    def _move(self, x, y):
        if self.write(fixed.MoveTo(y=y, x=x)):
            self.position = x, y

    def _apply_move_to(self, call, prepared, result):
        super()._apply_move_to(call, prepared, result)
        # Windows starts a metafile within the EMF at the origin of what surrounds it.
        place = self._outer_origin if self.unwritten else self.places.at(**call.kwargs)
        # What draws from a place too far away writes it, or loses it.
        fits = self.as_windows or all(-0x8000 <= value <= 0x7FFF for value in place)
        if not self._state.recording_path and place != self.position and fits:
            self._move(*place)

    def start_position(self):
        """Playback starts with a MoveTo the logical origin, which follows changes of the mapping."""
        self._state.move_to(0, 0)

    def _start_place(self):
        logical, device = self._state.current.logical, self._state.current.device
        if logical is None:
            return self.places.end(self._start_point())
        if not self.as_windows and device not in (None, self.mapping.figure_point(*logical)):
            return self.places.whole(self._start_point())  # Of an arc after a change of the mapping, which stays.
        return self.places.at(*logical)

    def _starts_or_goes_too_far(self, *points):
        return not self.as_windows and not reached(self._start_place(), *points)

    def started(self, start=None):
        """Move the WMF's position to where the EMF's is, unless it is there."""
        start = start or self._start_place()
        if start != self.position:
            self._move(*start)
        return start

    def _apply_line_to(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        a = call.kwargs
        x, y = self.places.at(a["x"], a["y"])
        if self._starts_or_goes_too_far((x, y)):
            self._polyline((self._start_place(), (x, y)))
        else:
            self.started()
            if self.write(fixed.LineTo(y=y, x=x)):
                self.position = x, y
        self._state.drawn_to(a["x"], a["y"])

    def _apply_polyline(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._polyline(self._places(call.kwargs["points"], polyline=True))

    def _apply_poly_polyline(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._polylines([self._places(points, polyline=True) for points in call.kwargs["polylines"]])

    def _polylines(self, lines):
        """The lines of one call, of which GDI paints all that a wide pen covers once."""
        if self._painted_again(lines):
            self._outlined = self._merged = True
            return
        for line in lines:
            self._polyline(line)

    def _painted_again(self, lines):
        """Whether it shows that a WMF needs more than one record for lines, which then lie on each other."""
        if self.as_windows or paints_again(self._state.rop2) or self._painter().realized_pen.cosmetic:
            return False
        reach = [self.places.widest(self._state.pen.width) * unit // 2 + 1 for unit in self.units.per_pixel]
        return max(map(len, lines), default=0) > MANY or crowded([line for line in lines if len(line) > 1], reach)

    def _apply_polygon(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            points = self._places(call.kwargs["points"])
            if self.as_windows or len(points) < MANY and reached(*points):
                self.write(variable.Polygon(points))
            else:
                self._polygons((points,))

    def _apply_poly_polygon(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        polygons = call.kwargs["polygons"]
        if self.as_windows or all(
            len(points) > 1 for points in polygons
        ):  # GDI draws none if one is no more than that.
            self._polygons(map(self._places, polygons))

    def _polygons(self, figures, *, mode=None):
        figures = tuple(
            figure if figure[:1] == figure[-1:] and len(figure) > 1 else figure + figure[:1]
            for figure in figures
            if figure
        )
        within = self.as_windows or all(reached(*figure) for figure in figures)
        if self.as_windows or within and all(len(figure) <= MANY for figure in figures):
            for layer in self._layers(figures, mode or self._state.polygon_fill_mode):
                self.write(variable.PolyPolygon(layer))
            return
        # The area is cut, and then the outline, which has no line along the cut.
        if not within and not self._cuts(*figures):
            return
        areas = [part for area in map(cut_area, figures) for part in in_parts(area) if len(part) > 2]
        outlined = self._outlines()
        if areas:
            with self._no_pen() if outlined else nullcontext():
                self.write(variable.PolyPolygon(tuple((*area, area[0]) for area in areas)))
        for figure in figures if outlined else ():
            self._polyline(figure)

    def _outlines(self):
        return not (self._own_objects or self._penless) and self._state.pen.style != PS_NULL

    def _layers(self, figures, mode):
        if not figures:
            return []
        if self.as_windows or mode != WINDING or self._outlines() or not paints_again(self._state.rop2):
            return [figures]
        return layers(figures)

    def _apply_poly_bezier(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._polyline(self.places.figure(DevicePath(Curves(self._mapped_path(call.kwargs["points"])))))

    def _apply_polyline_to(self, call, prepared, result):
        points = call.kwargs["points"]
        if self._recorded(call, prepared, result) or not points:
            return
        places = self._places(points, opened=False)
        if self._starts_or_goes_too_far(*places):
            self._polyline((self._start_place(), *places))
            self._state.drawn_to(*points[-1])
            return
        start = self.started()
        if self.as_windows and start != self.position:  # It is too far away.
            return
        self.write(fixed.LineTo(y=places[0][1], x=places[0][0]))
        self._polyline(places)
        self._move(*places[-1])
        self._state.drawn_to(*points[-1])

    def _apply_poly_bezier_to(self, call, prepared, result):
        points = call.kwargs["points"]
        if self._recorded(call, prepared, result) or not points:
            return
        curve = DevicePath(Curves((self._start_point(), *self._mapped_path(points))))
        places = self.places.figure(curve)
        self._polyline(places)
        self._state.drawn_to(*points[-1])

    def _apply_poly_draw(self, call, prepared, result):
        """``_stroke_paths`` gets the figures."""
        super()._apply_poly_draw(call, prepared, result)
        points = call.kwargs["points"]
        if self.as_windows and not self._state.recording_path and points:
            self._state.drawn_to(*points[-1])  # Also where GDI is back at the start of a closed figure.

    def _stroke_paths(self, paths, *, miter=False, extend=False):
        if self._state.recording_path:
            super()._stroke_paths(paths, miter=miter, extend=extend)
            return
        self._polylines([self.places.figure(path) for path in paths])

    def _apply_set_pixel(self, call, prepared, result):
        a = call.kwargs
        x, y = self.places.at(a["x"], a["y"])
        if self.as_windows or reached((x, y)):
            self.write(fixed.SetPixel(a["color"], y=y, x=x))

    def _apply_ext_flood_fill(self, call, prepared, result):
        a = call.kwargs
        x, y = self.places.at(a["x"], a["y"])
        if self.as_windows or reached((x, y)):  # It fills nothing from outside.
            self.write(fixed.ExtFloodFill(a["mode"], a["color"], y=y, x=x))

    # Boxes

    def _thin_box(self, name, a):
        """The box of a figure whose edges are not simply the nearest pixels, or None.

        They are rounded up with a pen of one pixel around a rectangle and without a pen. A wide pen draws the pixels
        whose middle its line reaches.
        """
        pen = self._painter().realized_pen
        wide = self._state.pen.style != PS_NULL and not pen.cosmetic
        thin = pen.cosmetic and (name == "rectangle" or self._state.pen.style == PS_NULL)
        figure = BoxFigures(self._state).figure(name, a, pen) if (thin or wide) and not self.as_windows else None
        if figure is None:
            return None
        edges = figure.box.pixels
        if wide:
            if figure.covered:
                return None
            box = self._box_of_line(name, pen, a)
            if box is None:
                return None
        elif self.units.fineness == 1:
            box = self.units.box(*edges)
        else:
            meant = figure.box.advanced
            if meant is None:
                corners = self._corners(a)
                (left, right), (top, bottom) = map(sorted, zip(*corners, strict=True))
                meant = left, top, right, bottom
            box = [self.units.near(edge, place) for edge, place in zip(edges, meant, strict=True)]
        return dict(zip(("left", "top", "right", "bottom"), box, strict=True))

    def _box_of_line(self, name, pen, a):
        """The edges with which a wide pen draws the same pixels around a box from a WMF.

        GDI rounds the edges to pixels there, and moves the line in by half of its width if the pen stays inside of the
        box. Which pixels it reaches then is up to the width that the pen has in the WMF.
        """
        shape = name if name in ("rectangle", "round_rect") else "ellipse"
        fineness, width = self.units.fineness, self.places.pen_width(self._state.pen.width)
        page = self.units.page or Mapping(
            mode=MM_ANISOTROPIC, window_extent=(fineness, fineness), viewport_extent=(1, 1)
        )
        written = replace(self._state, mapping=page, pen=replace(self._state.pen, width=width, geometric=False))
        written_pen = written.realize_pen()
        size = 2 * self.places.widest(self._state.pen.width) + 100
        ends = [round_half_away(size * unit) for unit in self.units.per_pixel]
        sample = {"left": 0, "top": 0, "right": ends[0], "bottom": ends[1]}
        if shape == "round_rect":
            sample |= {"ellipse_width": ends[0] // 4, "ellipse_height": ends[1] // 4}
        figures = BoxFigures(self._state).figure(shape, a, pen), BoxFigures(written).figure(shape, sample, written_pen)
        if None in figures:
            return None
        line, lies = map(_extent, figures)
        meant = [sorted(axis) for axis in zip(*self._corners(a), strict=True)]
        box = []
        for axis, ((low, high), (near, far)) in enumerate(zip(line, lies, strict=True)):
            reach, goes = (edge_distance(max(vertex[axis] for vertex in each.vertices)) for each in (pen, written_pen))
            far = 16 * size - far
            if shape == "ellipse" or written_pen.cosmetic:  # Of an ellipse, only four points are at the edges.
                half = 7 if written_pen.cosmetic else 8  # Hairlines go to the lower of two pixels.
                box.append((low - near + half >> 4, high + far + half >> 4))
            else:
                box.append((-(reach - low >> 4) + (goes - near >> 4), -(-(high + reach) >> 4) + (far - goes >> 4)))
        if fineness > 1:
            box = [list(map(self.units.near, *each)) for each in zip(box, meant, strict=True)]
        (left, right), (top, bottom) = box
        return (left, top, right, bottom) if fineness > 1 else self.units.box(left, top, right, bottom)

    @property
    def _clockwise(self):
        m11, m12, m21, m22 = self.mapping.device_world[:4]
        return (self._state.arc_direction == 2) != (m11 * m22 - m12 * m21 < 0)

    @property
    def _dashed_clockwise(self):
        """Whether dashes would start elsewhere around a figure of a WMF, as those run counterclockwise."""
        return not self.as_windows and self._clockwise and self._state.pen.style in DASHED

    def _radials(self, a, box):
        """The ends of an arc in a box of the WMF, which always draws it counterclockwise."""
        ends = [self.places.at(a[f"{end}_x"], a[f"{end}_y"]) for end in ("start", "end")]
        if not self.as_windows:
            middle = Fraction(box["left"] + box["right"], 2), Fraction(box["top"] + box["bottom"], 2)
            ends = [end_within_reach(end, middle) for end in ends]
        return self._ordered(ends)

    def _ordered(self, ends):
        if self._clockwise:
            ends.reverse()
        (start_x, start_y), (end_x, end_y) = ends
        return {"start_x": start_x, "start_y": start_y, "end_x": end_x, "end_y": end_y}

    def _apply_rectangle(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        name, a = call.name, call.kwargs
        if not self.as_windows and self.overflows(
            (x, y) for x in (a["left"], a["right"]) for y in (a["top"], a["bottom"])
        ):
            self._pictured = True
            return
        pen, wide = self._state.pen, not self._painter().realized_pen.cosmetic
        flat = name == "rectangle" and (a["left"] == a["right"]) != (a["top"] == a["bottom"])
        if flat and wide and pen.style != PS_NULL and not self.as_windows and (self.mapping.rotated or self._outlined):
            self._outlined = self._flat = True  # A line without the round ends that a pen of a WMF has.
            return
        fields = {} if self.mapping.rotated else self._thin_box(name, a) or self.places.figure_box(a)
        far = not self.as_windows and not reached(fields.values())
        # Without its pen, a box is filled up to the edges that the pen was to stay inside of.
        inside = pen.style == PS_INSIDEFRAME and self._pen in self._makers and self._makers[self._pen]() is NO_PEN
        if self.mapping.rotated or far or inside or self._dashed_clockwise:
            self._state.recording_path = True  # A figure of a path is not cut to a pen's width.
            figure = BoxFigures(self._state).figure(name, a, self._painter().realized_pen)
            self._state.recording_path = False
            if figure is None:
                return
            if name == "arc":
                self._polyline(self.places.figure(figure.path))
            else:
                self._polygons((self.places.figure(figure.path, close=True),))
            return
        if name == "round_rect":
            world = self.mapping.device_world
            scales = (Fraction(world[index]) * unit for index, unit in zip((0, 3), self.units.per_pixel, strict=True))
            for field, scale in zip(("ellipse_width", "ellipse_height"), scales, strict=True):
                fields[field] = round_half_away(abs(a[field] * Fraction(scale)))
            if not self.as_windows:  # Corners larger than the box are as large as it.
                fields["ellipse_width"] = min(fields["ellipse_width"], fields["right"] - fields["left"])
                fields["ellipse_height"] = min(fields["ellipse_height"], fields["bottom"] - fields["top"])
        elif name in ("arc", "chord", "pie"):
            fields |= self._radials(a, fields)
        self.write(RECORDS[name](**fields))

    _apply_ellipse = _apply_rectangle

    _apply_round_rect = _apply_rectangle

    _apply_arc = _apply_rectangle

    _apply_chord = _apply_rectangle

    _apply_pie = _apply_rectangle

    def _apply_arc_to(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        path = BoxFigures(self._state).arc_to_path(call.kwargs)
        if path is not None:
            self._arc_from_position(path, call.kwargs)

    def _arc_from_position(self, path, a, *, swept=False):
        """A line to an arc and the arc, which a WMF has no single record for."""
        # An arc alone is moved inside of its box by some pens, and has another end where it meets the line.
        pen, single = self._state.pen, not (self.as_windows or self._painter().realized_pen.cosmetic)
        single = single and (swept and pen.style == PS_INSIDEFRAME or not paints_again(self._state.rop2))
        box = {} if self.mapping.rotated or single else self.places.figure_box(a)
        radials = {}
        if box and swept and not self.as_windows:  # Those of the angles can be far from whole logical points.
            ends = [self.places.whole(end) for end in (path.commands[0][0], path.commands[-1][-1])]
            if ends[0] != ends[1] and abs(self._angle["sweep"]) < 360:
                radials = self._ordered(ends)
            else:
                box = {}  # The ends of an arc don't say how often it goes around, or whether it does.
        elif box:
            radials = self._radials(a, box)
        if not box or self._dashed_clockwise or self._starts_or_goes_too_far(box.values()):
            start = self._start_place() if box else self.started()
            figure = self.places.figure(path)
            if self.as_windows and not swept:
                x, y = self.places.end(path.commands[0][0])
                self.write(fixed.LineTo(y=y, x=x))
                self._polyline(figure)
            else:
                self._polyline((start, *figure))
        else:
            self.started()
            if swept and self.as_windows:  # It draws the arc between whole logical points, as ArcTo does.
                path = BoxFigures(self._state).arc_to_path(a) or path
            x, y = self.places.end(path.commands[0][0])
            self.write(fixed.LineTo(y=y, x=x))
            self.write(fixed.Arc(**box, **radials))
        self._state.ended_at(path.commands[-1][-1])
        if self.as_windows:
            self._state.drawn_to(*self.mapping.text_end(path.commands[-1][-1]))
            self._move(*self.places.at(*self._state.current.logical))

    def _apply_angle_arc(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._angle = call.kwargs
            super()._apply_angle_arc(call, prepared, result)

    def stroke_from_position(self, path):
        if self._state.recording_path:
            super().stroke_from_position(path)
            return
        a = self._angle
        x, y, radius = a["x"], a["y"], a["radius"]
        ends = {}
        for name, angle in (("start", a["start"]), ("end", a["start"] + a["sweep"])):
            angle = radians(angle) if isfinite(angle) else 0.0
            across, up = cos(angle), sin(angle)
            if self.as_windows:  # One more than the nearest where that is negative, for some reason.
                across, up = (floor(radius * float32(ratio) + 0.5) for ratio in (across, up))
                across, up = across + (across < 0), up + (up < 0)
            else:
                across, up = ceil(radius * across), ceil(radius * up)
            ends[f"{name}_x"], ends[f"{name}_y"] = x + across, y - up
        box = {"left": x - radius, "top": y - radius, "right": x + radius, "bottom": y + radius}
        direction, self._state.arc_direction = self._state.arc_direction, 1 if a["sweep"] >= 0 else 2
        try:
            self._arc_from_position(path, box | ends, swept=True)
        finally:
            self._state.arc_direction = direction

    # Paths

    def _apply_stroke_path(self, call, prepared, result):
        if self._completed_path():
            figures, self._state.path = self._state.path_figures(close=False), None
            self._stroke_paths(figures)

    def _apply_stroke_and_fill_path(self, call, prepared, result):
        if self._completed_path():
            figures, self._state.path = self._state.path_figures(close=True), None
            self._polygons(self.places.figure(figure, close=True) for figure in figures)

    def _apply_fill_path(self, call, prepared, result):
        if not self._completed_path():
            return
        if not self._state.path:
            self._state.path = None
            return
        with self._no_pen():
            self._apply_stroke_and_fill_path(call, prepared, result)
