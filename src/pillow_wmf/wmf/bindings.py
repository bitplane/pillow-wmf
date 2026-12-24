"""The WMF record of each GDI call. File handle indexes never cross into a backend."""

from dataclasses import dataclass

from ..execution import PARAMETERS, REFERENCES
from . import bitmaps, fixed, variable
from .records import Record


@dataclass(frozen=True)
class Binding:
    record: type[Record]
    parameters: tuple[str, ...]
    # Handle parameters, with the record field that holds each one's file index.
    references: tuple[tuple[str, str], ...] = ()
    # Parameters that are signed, in fields the record reads as unsigned.
    signed_words: tuple[str, ...] = ()


RECORDS = {
    "save_dc": fixed.SaveDC,
    "realize_palette": fixed.RealizePalette,
    "set_background_mode": fixed.SetBkMode,
    "set_map_mode": fixed.SetMapMode,
    "set_rop2": fixed.SetROP2,
    "set_polygon_fill_mode": fixed.SetPolyFillMode,
    "set_stretch_mode": fixed.SetStretchBltMode,
    "set_text_character_extra": fixed.SetTextCharExtra,
    "restore_dc": fixed.RestoreDC,
    "resize_palette": fixed.ResizePalette,
    "delete_object": fixed.DeleteObject,
    "select_object": fixed.SelectObject,
    "select_palette": fixed.SelectPalette,
    "select_clip_region": fixed.SelectClipRegion,
    "paint_region": fixed.PaintRegion,
    "invert_region": fixed.InvertRegion,
    "set_text_alignment": fixed.SetTextAlign,
    "set_background_color": fixed.SetBkColor,
    "set_text_color": fixed.SetTextColor,
    "set_mapper_flags": fixed.SetMapperFlags,
    "line_to": fixed.LineTo,
    "move_to": fixed.MoveTo,
    "set_window_origin": fixed.SetWindowOrg,
    "set_window_extent": fixed.SetWindowExt,
    "set_viewport_origin": fixed.SetViewportOrg,
    "set_viewport_extent": fixed.SetViewportExt,
    "offset_window_origin": fixed.OffsetWindowOrg,
    "offset_viewport_origin": fixed.OffsetViewportOrg,
    "offset_clip_region": fixed.OffsetClipRgn,
    "scale_window_extent": fixed.ScaleWindowExt,
    "scale_viewport_extent": fixed.ScaleViewportExt,
    "exclude_clip_rect": fixed.ExcludeClipRect,
    "intersect_clip_rect": fixed.IntersectClipRect,
    "rectangle": fixed.Rectangle,
    "ellipse": fixed.Ellipse,
    "arc": fixed.Arc,
    "chord": fixed.Chord,
    "pie": fixed.Pie,
    "round_rect": fixed.RoundRect,
    "set_pixel": fixed.SetPixel,
    "flood_fill": fixed.FloodFill,
    "ext_flood_fill": fixed.ExtFloodFill,
    "pat_blt": fixed.PatBlt,
    "fill_region": fixed.FillRegion,
    "frame_region": fixed.FrameRegion,
    "set_text_justification": fixed.SetTextJustification,
    "set_layout": fixed.SetLayout,
    "create_pen": fixed.CreatePenIndirect,
    "create_brush": fixed.CreateBrushIndirect,
    "polyline": variable.Polyline,
    "polygon": variable.Polygon,
    "poly_polygon": variable.PolyPolygon,
    "text_out": variable.TextOut,
    "ext_text_out": variable.ExtTextOut,
    "create_font": variable.CreateFontIndirect,
    "create_palette": variable.CreatePalette,
    "animate_palette": variable.AnimatePalette,
    "set_palette_entries": variable.SetPalEntries,
    "create_region": variable.CreateRegion,
    "create_pattern_brush": variable.CreatePatternBrush,
    "create_dib_pattern_brush": variable.DibCreatePatternBrush,
    "escape": variable.Escape,
    "bit_blt": bitmaps.BitBlt,
    "dib_bit_blt": bitmaps.DibBitBlt,
    "stretch_blt": bitmaps.StretchBlt,
    "dib_stretch_blt": bitmaps.DibStretchBlt,
    "set_dib_to_device": bitmaps.SetDibToDev,
    "stretch_dib": bitmaps.StretchDib,
}
# Record fields named other than the handle parameter they hold.
REFERENCE_FIELDS = {"delete_object": "object_index", "select_object": "object_index", "select_palette": "palette"}
SIGNED_WORDS = {
    **dict.fromkeys(("set_map_mode", "set_background_mode", "set_rop2", "set_polygon_fill_mode"), ("mode",)),
    "set_text_character_extra": ("extra",),
    "set_text_justification": ("break_count", "break_extra"),
    "set_dib_to_device": ("x", "y", "width", "height", "src_x", "src_y"),
}
BINDINGS = {
    name: Binding(
        record,
        tuple(parameter for parameter, _ in PARAMETERS[name]),
        tuple((parameter, REFERENCE_FIELDS.get(name, parameter)) for parameter in REFERENCES.get(name, ())),
        SIGNED_WORDS.get(name, ()),
    )
    for name, record in RECORDS.items()
}
BY_KIND = {binding.record.kind: (name, binding) for name, binding in BINDINGS.items()}
