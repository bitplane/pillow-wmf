"""The EMF records of regions and of clipping."""

from ..clip import ClipRegion, PolygonRegion, Region, RegionMask, region_outlines
from ..constants import RGN_AND, RGN_COPY, RGN_DIFF
from ..mapping import rounded
from ..objects import RegionGeometry
from ..stroke import frame_pen, stroke_reach, widened_box
from . import fixed, variable
from .recorder_base import RecorderBase
from .recorder_bounds import box_around, clipped_box, common_box, pixel_at, region_pixels, united
from .recorder_state import EMPTY_BOX, Rect

# What IntersectClipRect and ExcludeClipRect change on a recording DC without a clip region.
UNCLIPPED = RegionMask.from_rectangles(((-32768, -32768, 32767, 32767),))


def _turned_box(contours) -> Rect | None:
    """The box of the pixels that filling a rotated region's 28.4 contours covers."""
    box = _kept_box(PolygonRegion(tuple(contours))) if contours else EMPTY_BOX
    return box if box != EMPTY_BOX else None


def _kept_box(region: Region) -> Rect:
    """The inclusive box that GDI has for a region."""
    left, top, right, bottom = region.box if isinstance(region, PolygonRegion) else region.bounds
    return left, top, right - 1, bottom - 1


def _outlives(region: Region, box: Rect, other: Region, other_box: Rect) -> bool:
    """Whether a path's region stays as it is, box and all, in the RGN_AND with one rectangle around it."""
    return isinstance(region, PolygonRegion) and common_box(box, other_box) == box and other.rectangle is not None


class Regions(RecorderBase):
    """Records what is done with regions, and keeps the clip region and the meta region."""

    def _region(self, state, handle) -> RegionGeometry:
        return self._object(state, handle).region

    def _drawn_region(self, state, geometry: RegionGeometry) -> Rect | None:
        """The device pixels of a region that is drawn, as its corners map; rotated, its outline is filled."""
        mapping = state.mapping
        if mapping.rotated:
            loops = region_outlines(geometry.rectangles)
            with self._budget.activate():
                return _turned_box([[mapping.figure_point(*point) for point in loop] for loop in loops])
        box = None
        for left, top, right, bottom in geometry.rectangles:
            corners = mapping.region_point(left, top), mapping.region_point(right, bottom)
            x0, y0, x1, y1 = box_around(map(pixel_at, corners))
            if x0 < x1 and y0 < y1:
                box = united(box, (x0, y0, x1 - 1, y1 - 1))
        return box

    def _has_frame(self, state, geometry: RegionGeometry, width: int, height: int) -> bool:
        """Whether GDI can stroke the outline of a region with the pen of this frame."""
        pen = frame_pen(state.mapping, width, height)
        if pen is None or not geometry.rectangles:
            return True
        reach = stroke_reach(*pen, miter_limit=state.miter_limit)
        ends = (((left, top), (right, bottom)) for left, top, right, bottom in geometry.rectangles)
        return (
            widened_box(box_around(state.mapping.figure_point(*end) for pair in ends for end in pair), reach)
            is not None
        )

    def _combine_clip(self, state, region: Region, mode: int) -> None:
        """Change the clip region in one of ExtSelectClipRgn's modes.

        The box of a path's region can hold more than its pixels (``PolygonRegion.box``). It stays with
        the region until a change makes a new one, and so does the outline the region is made of.
        """
        if mode not in range(1, 6):
            return
        clip, clip_box = state.clip.mask, state.clip_box
        if clip is None and mode not in (RGN_AND, RGN_COPY):  # The surface is what changes.
            clip = RegionMask.from_rectangles(((0, 0, *self.device.pixels),))
            clip_box = _kept_box(clip)
        with self._budget.activate():
            box = _kept_box(region)
            if mode == RGN_COPY or clip is None or (mode == RGN_AND and _outlives(region, box, clip, clip_box)):
                state.clip, state.clip_box = state.clip.select(region), box
            elif mode != RGN_AND or not _outlives(clip, clip_box, region, box):
                shared = common_box(clip_box, box) or EMPTY_BOX
                clip = state.clip.select(region_pixels(clip, shared if mode == RGN_AND else clip_box))
                region = region_pixels(region, shared if mode in (RGN_AND, RGN_DIFF) else box)
                state.clip = clip.combine(region, mode, clip_box)
                state.clip_box = _kept_box(state.clip.mask)

    def _record_intersect_clip_rect(self, a, state, records):
        records.append(fixed.IntersectClipRect(**a))
        self._combine_clip_rect(state, "intersect_clip_rect", a, RGN_AND)

    def _record_exclude_clip_rect(self, a, state, records):
        records.append(fixed.ExcludeClipRect(**a))
        self._combine_clip_rect(state, "exclude_clip_rect", a, RGN_DIFF)

    def _combine_clip_rect(self, state, name, a, mode):
        if state.clip.mask is None:
            state.clip, state.clip_box = state.clip.select(UNCLIPPED), _kept_box(UNCLIPPED)
        shape = state.clip_shape(name, **a)
        if isinstance(shape, PolygonRegion):  # A turned rectangle, of which only what the clip reaches counts.
            with self._budget.activate():
                shape = self._turned_pixels(shape, state.clip_box)
                state.clip = state.clip.select(region_pixels(state.clip.mask, state.clip_box))
            state.clip_box = _kept_box(state.clip.mask)
        if shape is not None:  # Or the call fails.
            self._combine_clip(state, shape, mode)

    def _record_offset_clip_region(self, a, state, records):
        records.append(fixed.OffsetClipRgn(a["x"], a["y"]))
        if state.clip.mask is not None:
            dx, dy = state.mapping.clip_displacement(a["x"], a["y"])
            left, top, right, bottom = state.clip_box
            with self._budget.activate():
                moved = state.clip.offset(dx, dy, state.clip_box)
            if moved is not state.clip and state.clip_box != EMPTY_BOX:  # Or the call does nothing.
                state.clip, state.clip_box = moved, (left + dx, top + dy, right + dx, bottom + dy)

    def _record_set_meta_region(self, a, state, records):
        """The clip region narrows the meta region and is then as if never set."""
        records.append(fixed.SetMetaRgn())
        if state.clip_box is not None:
            state.meta_box = clipped_box(state, state.clip_box) or EMPTY_BOX
            state.clip, state.clip_box = ClipRegion(), None

    def _record_select_clip_region(self, a, state, records):
        self._record_ext_select_clip_region({"region": a["region"], "mode": RGN_COPY}, state, records)

    def _record_ext_select_clip_region(self, a, state, records):
        if a["region"] is None:
            if a["mode"] == RGN_COPY:  # Or the call fails, which records nothing.
                records.append(variable.ExtSelectClipRgn(a["mode"], b""))
                state.clip, state.clip_box = ClipRegion(), None
            return
        entry = self._object(state, a["region"])
        if self.picture_pixel != (1, 1):
            self._select_clip(state, records, entry.region.rectangles, a["mode"])
            return
        records.append(variable.ExtSelectClipRgn(a["mode"], entry.region.data))
        if entry.mask is None:
            with self._budget.activate():
                entry.mask = RegionMask.from_rectangles(entry.region.rectangles)
        self._combine_clip(state, entry.mask, a["mode"])

    def _select_clip(self, state, records, rectangles, mode):
        """Clip to rectangles in the pixels of the picture."""
        across, down = self.picture_pixel
        with self._budget.activate():
            mask = RegionMask.from_rectangles(
                (rounded(left * across), rounded(top * down), rounded(right * across), rounded(bottom * down))
                for left, top, right, bottom in rectangles
            )
            region = RegionGeometry(tuple(mask.rectangles()))
        records.append(variable.ExtSelectClipRgn(mode, region.data))
        self._combine_clip(state, mask, mode)

    def _record_fill_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        brush = self._written(state, a["brush"], records)[0]
        bounds = clipped_box(state, self._drawn_region(state, geometry))
        records.append(variable.FillRgn(bounds=bounds or EMPTY_BOX, brush=brush, region=geometry.data))
        self._settle(state, bounds)

    def _record_frame_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        brush = self._written(state, a["brush"], records)[0]
        framed = self._has_frame(state, geometry, a["width"], a["height"])
        bounds = clipped_box(state, self._drawn_region(state, geometry) if framed else None)
        records.append(
            variable.FrameRgn(
                bounds=bounds or EMPTY_BOX,
                brush=brush,
                width=a["width"],
                height=a["height"],
                region=geometry.data,
            )
        )
        self._settle(state, bounds)

    def _record_paint_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        bounds = clipped_box(state, self._drawn_region(state, geometry))
        records.append(variable.PaintRgn(bounds=bounds or EMPTY_BOX, region=geometry.data))
        self._settle(state, bounds)

    def _record_invert_region(self, a, state, records):
        geometry = self._region(state, a["region"])
        bounds = clipped_box(state, self._drawn_region(state, geometry))
        records.append(variable.InvertRgn(bounds=bounds or EMPTY_BOX, region=geometry.data))
        self._settle(state, bounds)
