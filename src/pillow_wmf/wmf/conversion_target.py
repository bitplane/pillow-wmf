"""The DC that an EMF plays into to become a WMF."""

from dataclasses import replace
from fractions import Fraction

from ..budget import GeometryBudget
from ..clip import ClipRegion, RegionMask
from ..constants import (
    BS_SOLID,
    GM_ADVANCED,
    RGN_AND,
    RGN_DIFF,
)
from ..limits import DEFAULT_LIMITS
from ..mapping import Mapping, round_half_away
from ..palette import colorref
from ..raster import RasterContext
from ..surface import Surface
from ..transfer import TRANSFER_CALLS
from . import fixed, variable
from .adapters import region_record
from .bindings import RECORDS
from .conversion_bitmaps import Transfers
from .conversion_clip import ROWS, FineClips
from .conversion_objects import (
    Slots,
)
from .conversion_reach import low_word
from .conversion_text import Texts
from .conversion_units import LARGEST_CLIP, Units
from .recorder import _region
from .target_figures import Figures

LARGEST_UNIT = 32000
KEPT_STATE = frozenset(
    (
        "set_background_mode",
        "set_polygon_fill_mode",
        "set_rop2",
        "set_stretch_mode",
        "set_text_alignment",
        "set_text_color",
        "set_background_color",
        "set_mapper_flags",
        "set_text_character_extra",
    )
)


class Target(Figures):
    """The DC that the EMF plays into. It follows the DC's state, and drawing writes records."""

    def __init__(self, mode, device, header, *, as_windows, fonts, fineness, origin=(0, 0)):
        self._start(
            Surface(1, 1, (255, 255, 255)),
            DEFAULT_LIMITS,
            GeometryBudget.within(DEFAULT_LIMITS, *device.pixels),
            fonts,
            False,
        )
        self.units = Units(mode, device, header, as_windows=as_windows, fineness=fineness, origin=origin)
        self.as_windows = as_windows
        self._ended = False  # What a comment held has just been played.
        self.unwritten = ()  # Kinds of records that Windows leaves out here.
        self.nested = 0  # How many metafiles within one another play at the moment.
        self._outer_clips = []  # The meta regions of metafiles within the EMF, as they start.
        self._outer_stretch = self._outer_origin = None  # Of the transform that the last of them starts in.
        self.device_bits = False  # The bitmap comes from SetDIBitsToDevice.
        self.lose = None  # Set by the player.
        self.lost = None  # The first thing that it was told.
        self.too_far = False  # Some number was too large for a WMF.
        self._page_box = None  # The pixels of the picture.
        self.ground = None  # What it shows so far.
        self.place = None  # The number of the record that is played, unless that is in a metafile within the EMF.
        self._state.mapping = Mapping.pixels(
            device=self.units.screen, graphics_mode=GM_ADVANCED, surface_width=self.units.screen.pixels[0]
        )
        self.records = []
        self.slots = Slots(self.write)
        self.transfers = Transfers(self)
        self.texts = Texts(self)
        self._stock = {}
        self._palette, self._unsized, self.changes_palette = None, [], False
        self._pen = None  # The handle of the pen that is selected.
        self._own_objects = False  # The WMF has others selected than the EMF.
        self._brush = None  # Likewise, but None for a stock brush, which has no pattern.
        self._font = None
        self._makers = {}  # What gives the record for the pen of a handle under the transform of the moment.
        self._pens = {}  # The arguments that they were made of.
        self._fonts = {}  # The fonts of handles in logical units.
        self._first = {}  # The records that they were made with.
        self._shown = {}  # The records of the pen and the font that the WMF has selected.
        self._drawing = None  # The name of the call.
        self._flat = False  # The figure is a line.
        self.fine_clips = FineClips(self) if fineness >= 2 * ROWS else None
        self._clip_edges = {}, {}  # Where the edges of clips are in 28.4, by the pixels they became.
        self._outlined = False  # The WMF can't have the pen that the last record needs, so it takes its outlines.
        self.position = None  # The current position that the records so far give the WMF.

    def show_page(self, header):
        """The clip box that a picture of the frame has as it starts. It is None for an empty one."""
        self._page_box = self.units.page_box(header)
        return self.get_clip_box()

    def _prepare_effect(self, call):
        if call.name in TRANSFER_CALLS:
            return None
        return super()._prepare_effect(call)

    def _apply_state_call(self, call, prepared, result):
        super()._apply_state_call(call, prepared, result)
        if call.name in KEPT_STATE and (self.as_windows or call.name != "set_text_character_extra"):
            record = RECORDS[call.name]
            value, *_ = call.kwargs.values()
            if self.as_windows and self.nested and record is fixed.SetMapperFlags:
                return
            size = 0xFFFFFFFF if call.name in ("set_text_color", "set_background_color", "set_mapper_flags") else 0xFFFF
            self.write(record(value & size))

    # Saved DCs

    def _capture_saved_state(self):
        return super()._capture_saved_state(), self._pen, self._brush, self._font, self._shown, self.position

    def _restore_saved_state(self, state):
        state, self._pen, self._brush, self._font, self._shown, self.position = state
        super()._restore_saved_state(state)

    @property
    def clip_bytes(self):
        return 0

    def start_nested(self):
        """A metafile within the EMF starts from a state of its own. Windows doesn't write all of it."""
        self.place = None
        self.nested += 1
        if self.as_windows:
            self.write(fixed.SetMapMode(self.units.mode))
            self.write(fixed.SaveDC())
            self.slots.forget_stock()
            self._outer_stretch, self._outer_origin = self.places.stretch, self.places.at(0, 0)
            self.unwritten = (
                fixed.SelectClipRegion,
                fixed.IntersectClipRect,
                variable.CreatePalette,
                fixed.SelectPalette,
                fixed.SetTextCharExtra,
                fixed.SetMapperFlags,
            )

    def end_nested(self, handles):
        self._ended = self.as_windows
        self.nested -= 1
        if self.as_windows:
            self.write(fixed.RestoreDC(-1))
        for handle in handles:
            self._forget(handle)

    def _apply_save_dc(self, call, prepared, result):
        self.write(fixed.SaveDC())

    def _apply_restore_dc(self, call, prepared, result):
        level = call.kwargs["saved_dc"]
        # From the last one, as the DC of whoever plays the WMF can have saved states already.
        level -= len(self._saved) + 1 if level > 0 else 0
        if self._ended:
            level = -1
        self._ended = False
        self.write(fixed.RestoreDC(level))

    # The clip

    def write_clip(self, clip=None):
        """Write a whole clip, or the one there is, as rectangles: a WMF has no other region that it could combine."""
        clip = self._state.clip if clip is None else clip
        self.write(fixed.SelectClipRegion(0))
        for record in self._clip_records(clip):
            self.write(record)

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
            corners = self.mapping.fixed_points(((a["left"], a["top"]), (a["right"], a["bottom"])))
            self.note_clip_edges(corners)
        RasterContext._apply_intersect_clip_rect(self, call, prepared, result)
        if self._state.clip is not clip:
            if self.fine_clips is not None and corners:
                corners = [tuple(value * self.units.fineness >> 4 for value in corner) for corner in corners]
                mode = RGN_AND if call.name == "intersect_clip_rect" else RGN_DIFF
                self.fine_clips.cut(clip, self._state.clip, corners, mode)
            self.write_clip()

    _apply_exclude_clip_rect = _apply_intersect_clip_rect

    def _apply_ext_select_clip_region(self, call, prepared, result):
        super()._apply_ext_select_clip_region(call, prepared, result)
        if call.kwargs["region"] is not None:
            self.write_clip()
        elif not self.as_windows:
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
            self.write_clip()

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

    # Bitmaps

    def _apply_transfer(self, call, prepared, result):
        self.transfers.write(call)

    def _apply_gradient_fill(self, call, prepared, result):
        self.transfers.write_gradient(call)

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
                moved = pattern and self._moved(pattern, opaque=True)
                brush = self._slot_for(a["brush"], moved) if moved else self._slot_of(a["brush"])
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
        if not rectangles:
            return
        slot = self.slots.make(
            "region", variable.CreateRegion(_region(region_record(_Rectangles(tuple(rectangles))), True))
        )
        if name == "invert_region":
            self.write(fixed.InvertRegion(slot))
        elif brush is None:
            self.write(fixed.PaintRegion(slot))
        else:
            self.write(fixed.FillRegion(region=slot, brush=brush))
        self.slots.delete("region")

    _apply_paint_region = _apply_fill_region

    _apply_invert_region = _apply_fill_region

    _apply_frame_region = _apply_fill_region

    # Text

    def _prepare_ext_text_out(self, a):
        return super()._prepare_ext_text_out(a) if self._state.recording_path else None

    def _apply_ext_text_out(self, call, prepared, result):
        a = call.kwargs
        if self._state.recording_path and a["text"]:
            self._text_to_path(*prepared, a["options"])
        elif self.as_windows:
            self.texts.write_as_windows(a)
        else:
            self.texts.write(a)

    _apply_text_out = _apply_ext_text_out

    def fill_pixels(self, drawn, color):
        slot = self.slots.make("filling", fixed.CreateBrushIndirect(BS_SOLID, colorref(color), 0))
        self._draw_region("fill_region", drawn, slot)
        self.slots.delete("filling")


def _row(box):
    return box[1], box[0]


class _Rectangles:
    def __init__(self, rectangles):
        self.rectangles = rectangles
