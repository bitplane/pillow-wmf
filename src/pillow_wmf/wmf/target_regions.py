"""The clip and the regions of an EMF as records of a WMF."""

from collections import deque
from dataclasses import replace
from fractions import Fraction

from ..clip import MOST_ROWS, ClipRegion, PolygonRegion, RegionMask, outline_region
from ..constants import ALTERNATE, BS_SOLID, R2_COPYPEN, R2_NOP, RGN_AND, RGN_COPY, RGN_DIFF
from ..mapping import round_half_away
from ..palette import colorref
from ..raster import RasterContext
from . import fixed, variable
from .adapters import region_record
from .bindings import RECORDS
from .conversion_objects import NULL_PEN
from .conversion_reach import LEAST, MANY, MOST, low_word
from .conversion_units import LARGEST_CLIP
from .recorder import _region
from .target_objects import Objects

LARGEST_UNIT = 32000
RAGGED = 1000  # Rectangles that a clip leaves out. Other readers take the longer for each the more there are.
DSTINVERT = 0x550009


class Regions(Objects):
    """Writes the clip as rectangles, and draws regions."""

    # The clip

    # A clip that is one path, with its figures in units, how they are filled, and the figures in sixteenths of pixels.
    clip_outline = None, (), None, ()

    def write_clip(self, clip=None):
        """Write a whole clip, or the one there is, as rectangles: a WMF has no other region that it could combine."""
        clip = self._state.clip if clip is None else clip
        self.write(fixed.SelectClipRegion(0))
        for record in self._clip_records(clip):
            self.write(record)

    def ragged_clip(self):
        """The clip on the page if it is written as very many rectangles of pixels, which are better left out, or None."""
        clip = self._state.clip
        region = clip.within(LARGEST_CLIP)
        if self.as_windows or sum(len(edges) // 2 + 1 for *_, edges in region.bands or ()) <= RAGGED:
            return None
        if self.fine_clips is not None and self.fine_clips.gaps(clip, region, self.clip_units(region.bounds)):
            return None
        return clip.within(self._bounds)

    def _own_clip(self, clip):
        """The clip that Windows writes: in a metafile within the EMF, without the clip it was started in."""
        return replace(clip, meta=None) if any(clip.meta is outer for outer in self._outer_clips) else clip

    def _clip_records(self, clip):
        if self.as_windows:
            clip = self._own_clip(clip)
            if self.units.ahead is not None and clip.whole_box(LARGEST_CLIP) is not None:
                # Its rows and columns can become fewer on the device of the WMF.
                boxes = (self.units.box(*box) for box in clip.within(LARGEST_CLIP).rectangles())
                clip = ClipRegion(RegionMask.from_rectangles(tuple(boxes)))
            box = clip.whole_box(LARGEST_CLIP)
            if box is None:
                return [fixed.IntersectClipRect(0, 0, 0, 0)]
            # The far edges of a clip that lies beyond the numbers of a WMF come before the near ones then.
            box = *map(max, box[:2], LARGEST_CLIP[:2]), *map(min, box[2:], LARGEST_CLIP[2:])
            (left, right), (top, bottom) = sorted(box[::2]), sorted(box[1::2])
            region = clip.offset(0, 0, (left, top, right, bottom)).within((left, top, right, bottom))
        else:
            region = clip.within(LARGEST_CLIP)
            left, top, right, bottom = box = region.bounds
            if self.fine_clips is not None:
                gaps = self.fine_clips.gaps(clip, region, self.clip_units(box))
                if gaps is not None:
                    whole = fixed.IntersectClipRect(
                        **dict(zip(("left", "top", "right", "bottom"), self.clip_units(box), strict=True))
                    )
                    return [whole, *(fixed.ExcludeClipRect(left=a, top=b, right=c, bottom=d) for a, b, c, d in gaps)]
        records = [self._clip_record(fixed.IntersectClipRect, box)]
        if not self.as_windows and not region.bands:
            return records
        bands = [
            (band_top, band_bottom, (left, *endpoints, right)) for band_top, band_bottom, endpoints in region.bands
        ]
        rows = (top, *(row for band in region.bands for row in band[:2]), bottom)
        gaps = [(start, end, (left, right)) for start, end in zip(rows[::2], rows[1::2], strict=True) if start < end]
        for band_top, band_bottom, edges in sorted((*bands, *gaps), reverse=self.units.page is not None):
            records += [
                self._clip_record(fixed.ExcludeClipRect, (start, band_top, end, band_bottom))
                for start, end in zip(edges[::2], edges[1::2], strict=True)
                if start < end
            ]
        return records

    def note_clip_edges(self, points, *, path=False):
        """Remember where the corners of a clip are in 28.4, as it only keeps their pixels.

        A box has the nearest pixels, but a path those whose middles are in it, and these are at whole numbers.
        """
        rounding = 15 if path else 8
        for edges, places in zip(self._clip_edges, zip(*points, strict=True), strict=True):
            edges.update((place + rounding >> 4, place) for place in places)

    def clip_units(self, box):
        """The box of a clip in units, near to where its corners were, that still rounds to its pixels."""
        places = (edges.get(edge, 16 * edge) for edge, edges in zip(box, self._clip_edges * 2, strict=True))
        box = (self.units.near(edge, place) for edge, place in zip(box, places, strict=True))
        return tuple(max(-0x8000, min(0x7FFF, edge)) for edge in box)  # The farthest have no numbers this small.

    def _clip_record(self, record, box):
        if self.units.fineness > 1:
            box = self.clip_units(box)
        elif self.units.page is not None or self.units.ahead is not None and not self.as_windows:
            box = (max(-30000, min(30000, edge)) for edge in self.units.box(*box))
        left, top, right, bottom = map(low_word, box)
        return record(left=left, top=top, right=right, bottom=bottom)

    def _apply_intersect_clip_rect(self, call, prepared, result):
        clip, a = self._state.clip, call.kwargs
        corners = None
        if self.units.fineness > 1 and not self.mapping.rotated:
            corners = self._corners(a)
            self.note_clip_edges(corners)
        RasterContext._apply_intersect_clip_rect(self, call, prepared, result)
        if self._state.clip is not clip:
            if self.as_windows and clip.mask is None and call.name == "intersect_clip_rect":
                left, top, right, bottom = self._state.clip.mask.bounds
                if max(left, top) >= MOST or min(right, bottom) <= LEAST:
                    self._state.clip = clip.select(RegionMask())  # There is nothing to clip that far away.
            if self.fine_clips is not None and corners:
                corners = [tuple(value * self.units.fineness >> 4 for value in corner) for corner in corners]
                mode = RGN_AND if call.name == "intersect_clip_rect" else RGN_DIFF
                self.fine_clips.cut(clip, self._state.clip, corners, mode)
            self.write_clip()

    _apply_exclude_clip_rect = _apply_intersect_clip_rect

    def _prepare_create_region(self, a):
        region = super()._prepare_create_region(a)
        if self.as_windows and isinstance(region, PolygonRegion) and region.bounds[3] - region.bounds[1] > MOST_ROWS:
            return None  # Also of an outline that drawing could still make a region of.
        return region

    def _apply_ext_select_clip_region(self, call, prepared, result):
        before = self._state.clip
        super()._apply_ext_select_clip_region(call, prepared, result)
        if self._state.clip.mask is None and (before.mask is not None or id(before) in self._reset_clips):
            self._reset_clips[id(self._state.clip)] = self._state.clip
        if call.kwargs["region"] is not None:
            self.write_clip()
        elif not self.as_windows:
            if self._state.clip.meta is None:
                self.write(fixed.SelectClipRegion(0))
            else:
                self.write_clip()

    def _apply_select_clip_path(self, call, prepared, result):
        clip, figures = self._state.clip, ()
        if self.as_windows and call.kwargs["mode"] == RGN_AND and id(clip) in self._reset_clips:
            # Windows has the path within a clip that was taken away as an empty one.
            super()._apply_select_clip_path(call, prepared, result)
            if self._state.clip is not clip:
                self._state.clip = clip.select(RegionMask())
                self.write_clip()
            return
        if self.units.fineness > 1 and self._completed_path():
            figures = self._state.path_figures(close=True)
            for figure in figures:
                self.note_clip_edges(figure.flattened().vertices, path=True)
        super()._apply_select_clip_path(call, prepared, result)
        if self._state.clip is not clip:
            if self.fine_clips is not None:
                contours = [self.places.figure(figure, close=True) for figure in figures]
                self.fine_clips.add(clip, self._state.clip, contours, call.kwargs["mode"])
                whole = clip.mask is None or call.kwargs["mode"] == RGN_COPY
                if whole and self._state.clip.meta is None:
                    self.clip_outline = self._state.clip, contours, self._state.polygon_fill_mode, figures
            self.write_clip()

    def fills_as_clip(self):
        """Whether polygons, whose corners go to whole pixels, cover the pixels of the clip that a path of lines made."""
        clip, _, mode, figures = self.clip_outline
        if not all(len(command) == 2 for figure in figures for command in figure.commands):
            return False
        corners = [[(x + 8 & ~15, y + 8 & ~15) for x, y in figure.vertices] for figure in figures]
        filled = outline_region(corners, mode)
        return filled is not None and filled.whole() == clip.mask.whole()

    def _apply_set_meta_region(self, call, prepared, result):
        changed = self._state.clip.mask is not None
        super()._apply_set_meta_region(call, prepared, result)
        if self.unwritten:  # A metafile within the EMF starts.
            self._outer_clips.append(self._state.clip.meta)
        if changed or not self.as_windows:
            self.write_clip()

    def _apply_offset_clip_region(self, call, prepared, result):
        super()._apply_offset_clip_region(call, prepared, result)
        if not self.as_windows:
            self.write_clip()  # A part of it can stay where it is, or lie beyond the numbers of a WMF till now.
            return
        if self._own_clip(self._state.clip).meta is not None:  # This stays where it is.
            self.write_clip()
            return
        x, y = self.units.direct(*self.places.displacement(**call.kwargs))
        self.write(fixed.OffsetClipRgn(y=y, x=x))

    # Regions

    def _apply_fill_region(self, call, prepared, result):
        a = call.kwargs
        region = self._objects[a["region"]]
        if region is None:
            return
        region = region.whole()
        if not self.as_windows:
            frame = (a["width"], a["height"]) if "width" in a else None
            brush = None
            if "brush" in a:
                pattern = self._objects[a["brush"]]
                moved = pattern and self._moved(pattern, opaque=False)
                brush = self._slot_for(a["brush"], moved) if moved else self._slot_of(a["brush"])
            if self._state.rop2 == R2_NOP and call.name != "invert_region":
                return
            self._draw_region(call.name, self._drawn_region(region, frame), brush)
            return
        drawn = self._far_region(region) if self.mapping.rotated else region.transformed(self.places.far.device_point)
        rectangles = (
            drawn.rectangles() if self.units.page is None else tuple(self.units.box(*b) for b in drawn.rectangles())
        )
        geometry = region_record(
            _Rectangles(rectangles if self.units.page is None else tuple(sorted(rectangles, key=_row)))
        )
        slot = self.slots.make("region", variable.CreateRegion(_region(geometry, True)))
        fields = {"region": slot}
        if "brush" in a:
            fields["brush"] = self._slot_of(a["brush"])
        if "width" in a:
            world = self.places.far.device_world
            fields["width"] = round_half_away(abs(a["width"] * Fraction(world[0])))
            fields["height"] = round_half_away(abs(a["height"] * Fraction(world[3])))
        self.write(RECORDS[call.name](**fields))
        self.slots.delete("region")

    def _far_region(self, region):
        """The pixels of a turned region on the device of the WMF."""
        state, self._state = self._state, replace(self._state, mapping=self.places.far)
        try:
            return self._drawn_region(region, None)
        finally:
            self._state = state

    def _draw_region(self, name, drawn, brush=None):
        """Draw pixels with the brush of a slot, with the one that is selected or by inverting them."""
        rectangles = (
            tuple(max(-LARGEST_UNIT, min(LARGEST_UNIT, edge)) for edge in self.units.box(*box))
            for box in drawn.rectangles()
        )
        rectangles = sorted((box for box in rectangles if box[0] < box[2] and box[1] < box[3]), key=_row)
        if name == "invert_region":
            for left, top, right, bottom in rectangles:
                self.write(fixed.PatBlt(rop=DSTINVERT, height=bottom - top, width=right - left, y=top, x=left))
            return
        if not rectangles:
            return
        # Other readers know no regions, but a polygon has the same pixels.
        if brush is None and self._brush is not None:
            self._fit_brush(opaque=False)
        self.write(fixed.SaveDC())
        if brush is not None:
            self.write(fixed.SelectObject(brush))
        self.write(fixed.SelectObject(self._stock_slot(NULL_PEN)))
        with self.own_objects():
            figures = _columns(rectangles)
            for first in range(0, len(figures), MANY):
                self._polygons(figures[first : first + MANY], mode=ALTERNATE)
        self.write(fixed.RestoreDC(-1))

    _apply_paint_region = _apply_fill_region

    _apply_invert_region = _apply_fill_region

    _apply_frame_region = _apply_fill_region

    def fill_pixels(self, drawn, color):
        """Give pixels a colour, whatever the operation of the moment."""
        slot = self.slots.make("filling", fixed.CreateBrushIndirect(BS_SOLID, colorref(color), 0))
        self.write(fixed.SaveDC())
        self.write(fixed.SetROP2(R2_COPYPEN))
        self._draw_region("fill_region", drawn, slot)
        self.write(fixed.RestoreDC(-1))
        self.slots.delete("filling")


def _row(box):
    return box[1], box[0]


def _columns(rectangles):
    """Outlines around the rectangles of a region, each around those below each other."""
    found, above = [], {}
    for left, top, right, bottom in rectangles:
        rest = above.get(top, deque())
        while rest and rest[0][0][-1][0] <= left:
            rest.popleft()
        if rest and rest[0][1][-1][0] < right:
            sides = rest.popleft()
        else:
            sides = [], []
            found.append(sides)
        for side, x in zip(sides, (right, left), strict=True):
            if side and side[-1][0] == x:
                side.pop()
            else:
                side.append((x, top))
            side.append((x, bottom))
        above.setdefault(bottom, deque()).append(sides)
    return [(*rights, *reversed(lefts)) for rights, lefts in found]


class _Rectangles:
    def __init__(self, rectangles):
        self.rectangles = rectangles
