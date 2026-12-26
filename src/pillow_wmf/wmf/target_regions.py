"""The clip and the regions of an EMF as records of a WMF."""

from collections import deque
from functools import partial
from math import ceil
from operator import add, sub

from ..clip import outline_region
from ..constants import ALTERNATE, BS_SOLID, R2_COPYPEN, R2_NOP, RGN_AND, RGN_COPY, RGN_DIFF
from ..palette import colorref
from ..raster import RasterContext
from . import fixed
from .conversion_clip import RaggedClip
from .conversion_objects import NULL_PEN
from .conversion_reach import MANY, low_word
from .conversion_units import LARGEST_CLIP
from .target_objects import Objects

LARGEST_UNIT = 32000
RAGGED = 1000  # Rectangles that a clip leaves out. Other readers take the longer for each the more there are.
MANY_GAPS = 100  # Rectangles that a clip leaves out, from which on only those near to what is drawn are written.
MARGIN = 8  # Pixels around a drawing. Where the WMF is shown smaller, it can cover more than its own.
DSTINVERT = 0x550009


class Regions(Objects):
    """Writes the clip as rectangles, and draws regions."""

    # The clip

    # A clip that is one path, with its figures in units, how they are filled, and the figures in sixteenths of pixels.
    clip_outline = None, (), None, ()

    def write_clip(self, clip=None):
        """Write a whole clip, or the one there is, as rectangles: a WMF has no other region that it could combine."""
        clip = self._state.clip if clip is None else clip
        region = clip.within(LARGEST_CLIP)
        fine = self.fine_clips and self.fine_clips.of(clip)
        records = partial(self._clip_records, region, self._clip_edges, fine)
        if _count(region) > MANY_GAPS:
            self.write(fixed.SelectClipRegion(0))
            self.records.append(clip := RaggedClip(records))
            self._change_clip(clip)
            return
        self.write(fixed.SelectClipRegion(0))
        for record in records():
            self.write(record)

    def ragged_clip(self):
        """The clip on the page if it is written as very many rectangles of pixels, which are better left out, or None."""
        clip = self._state.clip
        region = clip.within(LARGEST_CLIP)
        if _count(region) <= RAGGED:
            return None
        if self.fine_clips is not None and self.fine_clips.gaps(
            self.fine_clips.of(clip), region, self.clip_units(region.bounds)
        ):
            return None
        return clip.within(self._bounds)

    def _clip_records(self, region, places, fine, near=None):
        """The rectangles of a clip with these pixels, or those that touch the box ``near``, which is in units.

        ``places`` are those of its edges, and ``fine`` is what ``fine_clips`` knew of it.
        """
        box = self._clip_box(region.bounds, places)
        if near is not None:
            around = [ceil(MARGIN * size) for size in self.units.per_pixel]
            near = *map(sub, near[:2], around), *map(add, near[2:], around)
        gaps = self.fine_clips and self.fine_clips.gaps(fine, region, tuple(box.values()), near)
        if gaps is None:
            gaps = self._gaps(region, region.bounds) if region.bands else ()
            gaps = [tuple(self._clip_box(gap, places).values()) for gap in gaps]
            if near is not None:
                left, top, right, bottom = near
                gaps = [gap for gap in gaps if gap[0] < right and left < gap[2] and gap[1] < bottom and top < gap[3]]
        gaps = (dict(zip(box, gap, strict=True)) for gap in gaps)
        return [fixed.IntersectClipRect(**box), *(fixed.ExcludeClipRect(**gap) for gap in gaps)]

    def _gaps(self, region, box):
        """The rectangles of pixels that a box has without a region."""
        left, top, right, bottom = box
        bands = [(first, last, (left, *endpoints, right)) for first, last, endpoints in region.bands]
        rows = (top, *(row for band in region.bands for row in band[:2]), bottom)
        gaps = [(start, end, (left, right)) for start, end in zip(rows[::2], rows[1::2], strict=True) if start < end]
        for first, last, edges in sorted((*bands, *gaps), reverse=self.units.page is not None):
            for start, end in zip(edges[::2], edges[1::2], strict=True):
                if start < end:
                    yield start, first, end, last

    def note_clip_edges(self, points, *, path=False):
        """Remember where the corners of a clip are in 28.4, as it only keeps their pixels.

        A box has the nearest pixels, but a path those whose middles are in it, and these are at whole numbers.
        """
        rounding, points = 15 if path else 8, tuple(points)
        if not points:
            return
        self._clip_edges = tuple(
            edges | {place + rounding >> 4: place for place in places}
            for edges, places in zip(self._clip_edges, zip(*points, strict=True), strict=True)
        )

    def clip_units(self, box, places=None):
        """The box of a clip in units, near to where its corners were, that still rounds to its pixels."""
        places = (edges.get(edge, 16 * edge) for edge, edges in zip(box, (places or self._clip_edges) * 2, strict=True))
        box = (self.units.near(edge, place) for edge, place in zip(box, places, strict=True))
        return tuple(max(-0x8000, min(0x7FFF, edge)) for edge in box)  # The farthest have no numbers this small.

    def _clip_box(self, box, places=None):
        if self.units.fineness > 1:
            box = self.clip_units(box, places)
        elif self.units.page is not None:
            box = (max(-30000, min(30000, edge)) for edge in self.units.box(*box))
        return dict(zip(("left", "top", "right", "bottom"), map(low_word, box), strict=True))

    def _apply_intersect_clip_rect(self, call, prepared, result):
        clip, a = self._state.clip, call.kwargs
        corners = None
        if self.units.fineness > 1 and not self.mapping.rotated:
            corners = self._corners(a)
            self.note_clip_edges(corners)
        RasterContext._apply_intersect_clip_rect(self, call, prepared, result)
        if self._state.clip is not clip:
            if self.fine_clips is not None and corners:
                corners = [tuple(value * self.units.fineness >> 4 for value in corner) for corner in corners]
                mode = RGN_AND if call.name == "intersect_clip_rect" else RGN_DIFF
                self.fine_clips.cut(clip, self._state.clip, corners, mode)
            self.write_clip()

    _apply_exclude_clip_rect = _apply_intersect_clip_rect

    def _prepare_create_region(self, a):
        region = super()._prepare_create_region(a)
        return region

    def _apply_ext_select_clip_region(self, call, prepared, result):
        before = self._state.clip
        super()._apply_ext_select_clip_region(call, prepared, result)
        if self._state.clip.mask is None and (before.mask is not None or id(before) in self._reset_clips):
            self._reset_clips[id(self._state.clip)] = self._state.clip
        if call.kwargs["region"] is not None:
            self.write_clip()
        else:
            if self._state.clip.meta is None:
                self.write(fixed.SelectClipRegion(0))
            else:
                self.write_clip()

    def _apply_select_clip_path(self, call, prepared, result):
        clip, figures = self._state.clip, ()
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
        super()._apply_set_meta_region(call, prepared, result)
        self.write_clip()

    def _apply_offset_clip_region(self, call, prepared, result):
        super()._apply_offset_clip_region(call, prepared, result)
        self.write_clip()  # A part of it can stay where it is, or lie beyond the numbers of a WMF till now.

    # Regions

    def _apply_fill_region(self, call, prepared, result):
        a = call.kwargs
        region = self._objects[a["region"]]
        if region is None:
            return
        region = region.whole()
        frame = (a["width"], a["height"]) if "width" in a else None
        brush = None
        if "brush" in a:
            pattern = self._objects[a["brush"]]
            moved = pattern and self._moved(pattern, opaque=False)
            brush = self._slot_for(a["brush"], moved) if moved else self._slot_of(a["brush"])
        if self._state.rop2 == R2_NOP and call.name != "invert_region":
            return
        self._draw_region(call.name, self._drawn_region(region, frame), brush)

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


def _count(region):
    """About how many rectangles a WMF has for a clip."""
    return sum(len(edges) // 2 + 1 for *_, edges in region.bands or ())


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
