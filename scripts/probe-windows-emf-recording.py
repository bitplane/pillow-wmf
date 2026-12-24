"""Print complete native EMF recordings of GDI call sequences, header and EOF included.

Each scenario records into a fresh enhanced-metafile DC whose reference is
the 128x128 reference DIB DC, optionally with a picture frame, and prints
every record as type, size and payload hex. These answer how GDI chooses
record variants, bounds, object slots and header fields. No reference
images are written.

    [scenario] frame=... result=...
      type=... size=... payload=...
"""

import ctypes
import json
import platform
import runpy
import struct
from ctypes import wintypes
from functools import partial
from pathlib import Path

from windows_wmf_render import bind, module_versions, private_fonts, reference_surface

gdi = ctypes.WinDLL("gdi32", use_last_error=True)
ptr, integer, boolean, dword = ctypes.c_void_p, ctypes.c_int, wintypes.BOOL, wintypes.DWORD


def api(name, result, *args):
    return bind(gdi, name, result, *args)


create_emf = api("CreateEnhMetaFileW", ptr, ptr, ctypes.c_wchar_p, ctypes.POINTER(wintypes.RECT), ctypes.c_wchar_p)
close_emf = api("CloseEnhMetaFile", ptr, ptr)
get_bits = api("GetEnhMetaFileBits", wintypes.UINT, ptr, wintypes.UINT, ptr)
delete_emf = api("DeleteEnhMetaFile", boolean, ptr)
select = api("SelectObject", ptr, ptr, ptr)
delete = api("DeleteObject", boolean, ptr)
stock = api("GetStockObject", ptr, integer)
create_pen = api("CreatePen", ptr, integer, integer, dword)
solid_brush = api("CreateSolidBrush", ptr, dword)
hatch_brush = api("CreateHatchBrush", ptr, integer, dword)
rectangle = api("Rectangle", boolean, ptr, integer, integer, integer, integer)
ellipse = api("Ellipse", boolean, ptr, integer, integer, integer, integer)
round_rect = api("RoundRect", boolean, ptr, *(integer,) * 6)
arc = api("Arc", boolean, ptr, *(integer,) * 8)
pie = api("Pie", boolean, ptr, *(integer,) * 8)
move_to = api("MoveToEx", boolean, ptr, integer, integer, ptr)
line_to = api("LineTo", boolean, ptr, integer, integer)
polyline = api("Polyline", boolean, ptr, ctypes.POINTER(wintypes.POINT), integer)
polygon = api("Polygon", boolean, ptr, ctypes.POINTER(wintypes.POINT), integer)
poly_bezier = api("PolyBezier", boolean, ptr, ctypes.POINTER(wintypes.POINT), dword)
poly_polygon = api("PolyPolygon", boolean, ptr, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(integer), integer)
set_pixel = api("SetPixelV", boolean, ptr, integer, integer, dword)
set_map_mode = api("SetMapMode", integer, ptr, integer)
set_window_ext = api("SetWindowExtEx", boolean, ptr, integer, integer, ptr)
set_viewport_ext = api("SetViewportExtEx", boolean, ptr, integer, integer, ptr)
set_window_org = api("SetWindowOrgEx", boolean, ptr, integer, integer, ptr)
set_bk_mode = api("SetBkMode", integer, ptr, integer)
set_bk_color = api("SetBkColor", dword, ptr, dword)
set_text_color = api("SetTextColor", dword, ptr, dword)
set_rop2 = api("SetROP2", integer, ptr, integer)
save_dc = api("SaveDC", integer, ptr)
restore_dc = api("RestoreDC", boolean, ptr, integer)
begin_path = api("BeginPath", boolean, ptr)
end_path = api("EndPath", boolean, ptr)
stroke_path = api("StrokePath", boolean, ptr)
stroke_and_fill_path = api("StrokeAndFillPath", boolean, ptr)
fill_path = api("FillPath", boolean, ptr)
intersect_clip = api("IntersectClipRect", integer, ptr, integer, integer, integer, integer)
create_rect_rgn = api("CreateRectRgn", ptr, integer, integer, integer, integer)
select_clip_rgn = api("SelectClipRgn", integer, ptr, ptr)
fill_rgn = api("FillRgn", boolean, ptr, ptr, ptr)
set_graphics_mode = api("SetGraphicsMode", integer, ptr, integer)


class XForm(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("m11", "m12", "m21", "m22", "dx", "dy")]


class LogBrush(ctypes.Structure):
    _fields_ = [("style", wintypes.UINT), ("color", wintypes.DWORD), ("hatch", ctypes.c_size_t)]


class BitmapInfo(ctypes.Structure):
    _fields_ = [
        ("size", dword),
        ("width", wintypes.LONG),
        ("height", wintypes.LONG),
        ("planes", wintypes.WORD),
        ("bit_count", wintypes.WORD),
        ("compression", dword),
        ("size_image", dword),
        ("xppm", wintypes.LONG),
        ("yppm", wintypes.LONG),
        ("used", dword),
        ("important", dword),
    ]


set_world_transform = api("SetWorldTransform", boolean, ptr, ctypes.POINTER(XForm))
ext_create_pen = api("ExtCreatePen", ptr, dword, dword, ctypes.POINTER(LogBrush), dword, ptr)
pat_blt = api("PatBlt", boolean, ptr, *(integer,) * 4, dword)
stretch_dib = api("StretchDIBits", integer, ptr, *(integer,) * 8, ptr, ptr, wintypes.UINT, dword)
set_miter_limit = api("SetMiterLimit", boolean, ptr, ctypes.c_float, ptr)


def points(*values):
    return (wintypes.POINT * len(values))(*[wintypes.POINT(*value) for value in values]), len(values)


def scenarios():
    def empty(dc):
        return None

    yield "empty", None, empty
    yield "empty-frame", (0, 0, 3388, 3383), empty

    def one_rectangle(dc):
        return rectangle(dc, 10, 20, 50, 40)

    yield "rectangle", None, one_rectangle
    yield "rectangle-frame", (0, 0, 3388, 3383), one_rectangle

    def objects(dc):
        pen = create_pen(0, 5, 0x0000FF)
        brush = solid_brush(0x00FF00)
        unused = solid_brush(0x123456)  # Never selected.
        select(dc, pen)
        select(dc, brush)
        rectangle(dc, 10, 10, 40, 30)
        select(dc, stock(0))  # WHITE_BRUSH
        select(dc, stock(7))  # BLACK_PEN
        delete(pen)
        delete(unused)
        second = hatch_brush(2, 0xFF0000)
        select(dc, second)
        ellipse(dc, 50, 50, 90, 80)
        third = solid_brush(0x0000FF)
        select(dc, third)  # The second brush stays selected? No: replaced.
        delete(second)
        delete(third)
        return None

    yield "objects", None, objects

    def selected_delete(dc):
        brush = solid_brush(0x00FF00)
        select(dc, brush)
        delete(brush)  # Deleting the selected brush.
        rectangle(dc, 1, 1, 9, 9)
        return None

    yield "selected-delete", None, selected_delete

    def wide_pens(dc):
        for width in (0, 1, 2, 3, 6):
            pen = create_pen(0, width, 0)
            old = select(dc, pen)
            line_to(dc, 20 + width, 30)
            rectangle(dc, 40, 40, 60 + width, 70)
            select(dc, old)
            delete(pen)
        return None

    yield "wide-pens", None, wide_pens

    def shapes(dc):
        ellipse(dc, 5, 6, 30, 20)
        round_rect(dc, 5, 30, 40, 60, 10, 8)
        arc(dc, 50, 5, 90, 40, 90, 20, 50, 5)
        pie(dc, 50, 50, 90, 90, 90, 70, 70, 50)
        set_pixel(dc, 3, 4, 0x00FF00)
        return None

    yield "shapes", None, shapes

    def lines(dc):
        move_to(dc, 3, 4, None)
        line_to(dc, 30, 40)
        array, count = points((1, 2), (30, 5), (60, 40))
        polyline(dc, array, count)
        polygon(dc, array, count)
        array, count = points((1, 2), (40000, 5), (60, 40))
        polyline(dc, array, count)
        array, count = points((-5, 2), (30, -7), (60, 40))
        polyline(dc, array, count)
        array, count = points((1, 2), (10, 30), (30, 30), (40, 2))
        poly_bezier(dc, array, count)
        array, count = points((1, 1), (20, 1), (20, 20), (40, 40), (60, 40), (60, 60))
        counts = (integer * 2)(3, 3)
        poly_polygon(dc, array, counts, 2)
        return None

    yield "lines", None, lines

    def mapping(dc):
        set_map_mode(dc, 8)
        set_window_ext(dc, 100, 100, None)
        set_viewport_ext(dc, 50, 200, None)
        set_window_org(dc, 10, 10, None)
        rectangle(dc, 10, 10, 50, 30)
        return None

    yield "mapping", None, mapping

    def state(dc):
        set_bk_mode(dc, 1)
        set_bk_color(dc, 0x123456)
        set_text_color(dc, 0x654321)
        set_rop2(dc, 7)
        save_dc(dc)
        intersect_clip(dc, 5, 5, 50, 50)
        rectangle(dc, 0, 0, 60, 60)
        restore_dc(dc, -1)
        region = create_rect_rgn(10, 10, 30, 30)
        select_clip_rgn(dc, region)
        fill_rgn(dc, region, stock(4))
        delete(region)
        return None

    yield "state", None, state

    def paths(dc):
        begin_path(dc)
        move_to(dc, 5, 5, None)
        line_to(dc, 40, 10)
        line_to(dc, 20, 40)
        end_path(dc)
        stroke_path(dc)
        begin_path(dc)
        rectangle(dc, 50, 50, 80, 80)
        end_path(dc)
        fill_path(dc)
        return None

    yield "paths", None, paths

    # Bounds: one figure per metafile, so the header bounds belong to it.
    figures = {
        "rect": lambda dc: rectangle(dc, 20, 20, 40, 30),
        "ellipse": lambda dc: ellipse(dc, 20, 20, 40, 30),
        "line": lambda dc: (move_to(dc, 20, 20, None), line_to(dc, 40, 30)),
        "polyline": lambda dc: polyline(dc, *points((20, 20), (40, 30), (25, 35))),
        "polygon": lambda dc: polygon(dc, *points((20, 20), (40, 30), (25, 35))),
    }
    for figure, draw_figure in figures.items():
        for width in (0, 1, 2, 3, 4, 5, 8, 11):

            def draw(dc, width=width, draw_figure=draw_figure):
                pen = create_pen(0, width, 0)
                select(dc, pen)
                draw_figure(dc)
                return None

            yield f"bounds-{figure}-w{width}", None, draw
    for style in (1, 5, 6):

        def styled(dc, style=style):
            select(dc, create_pen(style, 6, 0))
            rectangle(dc, 20, 20, 40, 30)
            return None

        yield f"bounds-rect-style{style}", None, styled

    def geometric(dc):
        brush = LogBrush(0, 0, 0)
        select(dc, ext_create_pen(0x00010000 | 0x0200 | 0x2000, 6, ctypes.byref(brush), 0, None))
        polyline(dc, *points((20, 20), (40, 30), (25, 35)))
        return None

    yield "bounds-geometric-miter", None, geometric

    for join, style in (("round", 0x00010000), ("miter", 0x00010000 | 0x2000)):

        def geometric_frame(dc, style=style):
            brush = LogBrush(0, 0, 0)
            select(dc, ext_create_pen(style, 6, ctypes.byref(brush), 0, None))
            rectangle(dc, 20, 20, 40, 30)
            return None

        yield f"bounds-rect-geometric-{join}", None, geometric_frame

    def miter(dc):
        set_miter_limit(dc, 2.0, None)
        select(dc, create_pen(0, 5, 0))
        rectangle(dc, 20, 20, 40, 30)
        return None

    yield "bounds-rect-miter2", None, miter

    def scaled(dc):
        set_map_mode(dc, 8)
        set_window_ext(dc, 10, 10, None)
        set_viewport_ext(dc, 25, 25, None)
        select(dc, create_pen(0, 2, 0))
        rectangle(dc, 4, 4, 20, 12)
        polyline(dc, *points((4, 4), (20, 12)))
        return None

    yield "bounds-scaled", None, scaled

    def advanced(dc):
        set_graphics_mode(dc, 2)
        set_world_transform(dc, ctypes.byref(XForm(1.5, 0, 0, 2.0, 3.0, 4.0)))
        rectangle(dc, 10, 10, 30, 20)
        ellipse(dc, 10, 10, 30, 20)
        set_graphics_mode(dc, 2)
        return None

    yield "advanced", None, advanced

    def transfers(dc):
        pat_blt(dc, 5, 6, 20, 10, 0x00F00021)
        info = BitmapInfo(40, 2, 2, 1, 24, 0, 0, 0, 0, 0, 0)
        bits = bytes(range(16))
        stretch_dib(dc, 30, 30, 8, 6, 0, 0, 2, 2, bits, ctypes.byref(info), 0, 0x00CC0020)
        return None

    yield "transfers", None, transfers


msimg = ctypes.WinDLL("msimg32", use_last_error=True)
modify_world_transform = api("ModifyWorldTransform", boolean, ptr, ctypes.POINTER(XForm), dword)
exclude_clip = api("ExcludeClipRect", integer, ptr, integer, integer, integer, integer)
create_brush_indirect = api("CreateBrushIndirect", ptr, ctypes.POINTER(LogBrush))
create_dc = api("CreateCompatibleDC", ptr, ptr)
delete_dc = api("DeleteDC", boolean, ptr)
create_dib_section = api("CreateDIBSection", ptr, ptr, ptr, wintypes.UINT, ctypes.POINTER(ptr), ptr, dword)
create_bitmap = api("CreateBitmap", ptr, integer, integer, wintypes.UINT, wintypes.UINT, ptr)
pattern_brush = api("CreatePatternBrush", ptr, ptr)
dib_pattern_brush = api("CreateDIBPatternBrushPt", ptr, ptr, wintypes.UINT)
bit_blt = api("BitBlt", boolean, ptr, *(integer,) * 4, ptr, integer, integer, dword)
stretch_blt = api("StretchBlt", boolean, ptr, *(integer,) * 4, ptr, *(integer,) * 4, dword)
mask_blt = api("MaskBlt", boolean, ptr, *(integer,) * 4, ptr, integer, integer, ptr, integer, integer, dword)
plg_blt = api("PlgBlt", boolean, ptr, ctypes.POINTER(wintypes.POINT), ptr, *(integer,) * 4, ptr, integer, integer)
alpha_blend = bind(msimg, "AlphaBlend", boolean, ptr, *(integer,) * 4, ptr, *(integer,) * 4, dword)
transparent_blt = bind(msimg, "TransparentBlt", boolean, ptr, *(integer,) * 4, ptr, *(integer,) * 4, wintypes.UINT)
set_dib_to_device = api(
    "SetDIBitsToDevice",
    integer,
    ptr,
    integer,
    integer,
    dword,
    dword,
    integer,
    integer,
    wintypes.UINT,
    wintypes.UINT,
    ptr,
    ptr,
    wintypes.UINT,
)
set_stretch_mode = api("SetStretchBltMode", integer, ptr, integer)
create_palette = api("CreatePalette", ptr, ptr)
select_palette = api("SelectPalette", ptr, ptr, ptr, boolean)
realize_palette = api("RealizePalette", wintypes.UINT, ptr)
set_palette_entries = api("SetPaletteEntries", wintypes.UINT, ptr, wintypes.UINT, wintypes.UINT, ptr)
resize_palette = api("ResizePalette", boolean, ptr, wintypes.UINT)
animate_palette = api("AnimatePalette", boolean, ptr, wintypes.UINT, wintypes.UINT, ptr)
set_arc_direction = api("SetArcDirection", integer, ptr, integer)
arc_to = api("ArcTo", boolean, ptr, *(integer,) * 8)
angle_arc = api("AngleArc", boolean, ptr, integer, integer, dword, ctypes.c_float, ctypes.c_float)
chord = api("Chord", boolean, ptr, *(integer,) * 8)
poly_draw = api("PolyDraw", boolean, ptr, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(ctypes.c_ubyte), integer)
polyline_to = api("PolylineTo", boolean, ptr, ctypes.POINTER(wintypes.POINT), dword)
poly_bezier_to = api("PolyBezierTo", boolean, ptr, ctypes.POINTER(wintypes.POINT), dword)
poly_polyline = api("PolyPolyline", boolean, ptr, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(dword), dword)
scale_window_ext = api("ScaleWindowExtEx", boolean, ptr, integer, integer, integer, integer, ptr)
set_viewport_org = api("SetViewportOrgEx", boolean, ptr, integer, integer, ptr)
offset_window_org = api("OffsetWindowOrgEx", boolean, ptr, integer, integer, ptr)
set_brush_org = api("SetBrushOrgEx", boolean, ptr, integer, integer, ptr)
ext_flood_fill = api("ExtFloodFill", boolean, ptr, integer, integer, dword, wintypes.UINT)
set_layout = api("SetLayout", dword, ptr, dword)
set_poly_fill_mode = api("SetPolyFillMode", integer, ptr, integer)
flatten_path = api("FlattenPath", boolean, ptr)
widen_path = api("WidenPath", boolean, ptr)
select_clip_path = api("SelectClipPath", boolean, ptr, integer)
abort_path = api("AbortPath", boolean, ptr)
close_figure = api("CloseFigure", boolean, ptr)
frame_rgn = api("FrameRgn", boolean, ptr, ptr, ptr, integer, integer)
invert_rgn = api("InvertRgn", boolean, ptr, ptr)
paint_rgn = api("PaintRgn", boolean, ptr, ptr)
ext_select_clip_rgn = api("ExtSelectClipRgn", integer, ptr, ptr, integer)
offset_clip_rgn = api("OffsetClipRgn", integer, ptr, integer, integer)
set_meta_rgn = api("SetMetaRgn", integer, ptr)
gradient = bind(msimg, "GradientFill", boolean, ptr, ptr, dword, ptr, dword, dword)


def dib_info(width, height, depth, colors=()):
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, 0, 0, 0, 0, len(colors), 0)
    return header + b"".join(struct.pack("<I", color) for color in colors)


def source_dc(depth=32):
    """A memory DC holding a 4x3 DIB section with deterministic samples."""
    dc = create_dc(None)
    info = ctypes.create_string_buffer(dib_info(4, -3, depth, (0x000000, 0xFFFFFF) if depth == 1 else ()), 48)
    bits = ptr()
    bitmap = create_dib_section(dc, info, 0, ctypes.byref(bits), None, 0)
    stride = ((4 * depth + 31) // 32) * 4
    ctypes.memmove(bits, bytes((7 * i) % 256 for i in range(stride * 3)), stride * 3)
    select(dc, bitmap)
    return dc, bitmap


def more_scenarios():
    def advanced_once(dc):
        set_graphics_mode(dc, 2)
        set_world_transform(dc, ctypes.byref(XForm(1.5, 0, 0, 2.0, 3.0, 4.0)))
        rectangle(dc, 10, 10, 30, 20)

    yield "advanced-once", None, advanced_once

    def advanced_modes(dc):
        set_graphics_mode(dc, 2)
        set_graphics_mode(dc, 2)
        rectangle(dc, 10, 10, 30, 20)
        set_graphics_mode(dc, 1)
        rectangle(dc, 10, 10, 30, 20)

    yield "advanced-modes", None, advanced_modes

    def advanced_modify(dc):
        set_graphics_mode(dc, 2)
        modify_world_transform(dc, ctypes.byref(XForm(2, 0, 0, 2, 1, 1)), 2)
        modify_world_transform(dc, ctypes.byref(XForm(1, 0, 0.5, 1, 0, 0)), 3)
        rectangle(dc, 10, 10, 30, 20)
        modify_world_transform(dc, None, 1)
        set_world_transform(dc, ctypes.byref(XForm(1, 0, 0, 1, 0, 0)))
        set_graphics_mode(dc, 1)
        ellipse(dc, 40, 40, 60, 60)

    yield "advanced-modify", None, advanced_modify

    def null_brush(dc):
        select(dc, create_brush_indirect(ctypes.byref(LogBrush(1, 0, 0))))
        rectangle(dc, 10, 10, 30, 20)
        select(dc, stock(5))
        select(dc, stock(8))
        rectangle(dc, 40, 40, 60, 60)

    yield "null-brush", None, null_brush

    def clipped_bounds(dc):
        intersect_clip(dc, 10, 10, 40, 40)
        polyline(dc, *points((0, 0), (60, 30)))
        exclude_clip(dc, 10, 10, 40, 25)
        rectangle(dc, 0, 0, 60, 60)
        select_clip_rgn(dc, None)
        rectangle(dc, 70, 70, 80, 80)

    yield "clipped-bounds", None, clipped_bounds

    def regions(dc):
        region = create_rect_rgn(10, 10, 30, 30)
        frame_rgn(dc, region, stock(4), 2, 3)
        invert_rgn(dc, region)
        paint_rgn(dc, region)
        ext_select_clip_rgn(dc, region, 1)
        offset_clip_rgn(dc, 5, 6)
        set_meta_rgn(dc)
        rectangle(dc, 0, 0, 50, 50)
        delete(region)

    yield "regions", None, regions

    def palettes(dc):
        entries = struct.pack("<HH", 0x300, 4) + bytes((255, 0, 0, 0, 0, 255, 0, 0, 0, 0, 255, 0, 9, 9, 9, 1))
        buffer = ctypes.create_string_buffer(entries)
        palette = create_palette(buffer)
        select_palette(dc, palette, False)
        realize_palette(dc)
        update = ctypes.create_string_buffer(bytes((1, 2, 3, 0)))
        set_palette_entries(palette, 1, 1, update)
        resize_palette(palette, 6)
        animate_palette(palette, 3, 1, update)
        select_palette(dc, stock(15), False)
        delete(palette)

    yield "palettes", None, palettes

    def pattern_brushes(dc):
        mono = create_bitmap(8, 8, 1, 1, ctypes.create_string_buffer(bytes((0xAA, 0, 0x55, 0) * 4), 16))
        select(dc, pattern_brush(mono))
        rectangle(dc, 0, 0, 20, 20)
        source, bitmap = source_dc()
        select(dc, pattern_brush(bitmap))
        rectangle(dc, 30, 0, 50, 20)
        packed = ctypes.create_string_buffer(dib_info(2, 2, 24) + bytes(range(16)))
        select(dc, dib_pattern_brush(packed, 0))
        rectangle(dc, 60, 0, 80, 20)
        delete_dc(source)

    yield "pattern-brushes", None, pattern_brushes

    def dib_pattern_pen(dc):
        packed = ctypes.create_string_buffer(dib_info(2, 2, 24) + bytes(range(16)))
        brush = LogBrush(6, 0, ctypes.cast(packed, ctypes.c_void_p).value)
        select(dc, ext_create_pen(0x00010000, 4, ctypes.byref(brush), 0, None))
        line_to(dc, 30, 30)

    yield "dib-pattern-pen", None, dib_pattern_pen

    def transfers(dc):
        source, _ = source_dc()
        bit_blt(dc, 1, 2, 4, 3, source, 0, 0, 0x00CC0020)
        bit_blt(dc, 10, 2, 4, 3, source, 1, 1, 0x00660046)
        set_stretch_mode(dc, 4)
        stretch_blt(dc, 20, 2, 8, 6, source, 0, 0, 4, 3, 0x00CC0020)
        mono = create_bitmap(4, 3, 1, 1, ctypes.create_string_buffer(bytes((0xA0, 0, 0x50, 0, 0xA0, 0)), 6))
        mask_blt(dc, 30, 2, 4, 3, source, 0, 0, mono, 0, 0, 0xAACC0020)
        plg_blt(
            dc,
            (wintypes.POINT * 3)(wintypes.POINT(45, 1), wintypes.POINT(60, 6), wintypes.POINT(42, 12)),
            source,
            0,
            0,
            4,
            3,
            None,
            0,
            0,
        )
        alpha_blend(dc, 1, 20, 8, 6, source, 0, 0, 4, 3, 0x00800000)
        transparent_blt(dc, 20, 20, 8, 6, source, 0, 0, 4, 3, 0x00030201)
        info = ctypes.create_string_buffer(dib_info(2, 2, 24))
        set_dib_to_device(dc, 40, 20, 2, 2, 0, 0, 0, 2, bytes(range(16)), info, 0)
        delete_dc(source)

    yield "transfers-all", None, transfers

    def gradients(dc):
        class TriVertex(ctypes.Structure):
            _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)] + [(c, ctypes.c_ushort) for c in "rgba"]

        vertices = (TriVertex * 3)(
            TriVertex(1, 2, 0xFF00, 0, 0, 0), TriVertex(30, 20, 0, 0xFF00, 0, 0), TriVertex(5, 25, 0, 0, 0xFF00, 0)
        )
        gradient(dc, vertices, 2, (dword * 2)(0, 1), 1, 0)
        gradient(dc, vertices, 3, (dword * 3)(0, 1, 2), 1, 2)

    yield "gradients", None, gradients

    def curves(dc):
        set_arc_direction(dc, 2)
        move_to(dc, 5, 5, None)
        arc_to(dc, 10, 10, 40, 30, 40, 20, 10, 10)
        angle_arc(dc, 60, 60, 10, 30.0, 120.0)
        chord(dc, 70, 5, 100, 30, 100, 15, 70, 5)
        polyline_to(dc, *points((1, 90), (20, 100)))
        poly_bezier_to(dc, *points((30, 90), (40, 110), (50, 100)))
        array, count = points((5, 5), (20, 5), (20, 20), (60, 60), (70, 60))
        poly_polyline(dc, array, (dword * 2)(3, 2), 2)
        types = (ctypes.c_ubyte * 4)(6, 2, 2, 3)
        array, count = points((80, 80), (90, 80), (90, 90), (80, 90))
        poly_draw(dc, array, types, count)

    yield "curves", None, curves

    def state_more(dc):
        set_map_mode(dc, 8)
        set_window_ext(dc, 100, 100, None)
        set_viewport_ext(dc, 100, 100, None)
        scale_window_ext(dc, 2, 1, 3, 2, None)
        set_viewport_org(dc, 5, 6, None)
        offset_window_org(dc, 3, 4, None)
        set_brush_org(dc, 2, 3, None)
        set_poly_fill_mode(dc, 2)
        set_miter_limit(dc, 4.5, None)
        set_layout(dc, 0)
        ext_flood_fill(dc, 10, 10, 0, 1)
        rectangle(dc, 10, 10, 30, 30)

    yield "state-more", None, state_more

    def paths_more(dc):
        begin_path(dc)
        move_to(dc, 5, 5, None)
        line_to(dc, 40, 10)
        close_figure(dc)
        end_path(dc)
        flatten_path(dc)
        widen_path(dc)
        select_clip_path(dc, 5)
        begin_path(dc)
        line_to(dc, 1, 1)
        abort_path(dc)
        rectangle(dc, 0, 0, 60, 60)

    yield "paths-more", None, paths_more


class LogFontW(ctypes.Structure):
    _fields_ = [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underline", "strikeout", "charset")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("out_precision", "clip_precision", "quality", "pitch_and_family")]
    _fields_ += [("face", ctypes.c_wchar * 32)]


create_font_indirect = api("CreateFontIndirectW", ptr, ctypes.POINTER(LogFontW))


def dib_section(depth, colors, *, height=-3, compression=0, masks=()):
    """A memory DC holding a 4-pixel-wide DIB section of ``depth``."""
    dc = create_dc(None)
    header = struct.pack("<IiiHHIIiiII", 40, 4, height, 1, depth, compression, 0, 0, 0, len(colors), 0)
    data = header + b"".join(struct.pack("<I", value) for value in (*masks, *colors))
    info = ctypes.create_string_buffer(data, len(data) + 1024)
    bits = ptr()
    bitmap = create_dib_section(dc, info, 0, ctypes.byref(bits), None, 0)
    stride = ((4 * depth + 31) // 32) * 4
    ctypes.memmove(bits, bytes((37 * i + 11) % 256 for i in range(stride * abs(height))), stride * abs(height))
    select(dc, bitmap)
    return dc


def gap_scenarios():
    def fonts(dc):
        for height, weight, italic, face, charset in (
            (-12, 400, 0, "Arial", 0),
            (20, 700, 1, "Courier New", 0),
            (-9, 0, 0, "", 1),
            (-30, 400, 0, "A Face Name Of Thirty-One Chars", 238),
        ):
            font = create_font_indirect(
                ctypes.byref(LogFontW(height, 0, 0, 0, weight, italic, 0, 0, charset, 0, 0, 0, 0, face))
            )
            select(dc, font)
            delete(font)
        select(dc, stock(13))
        select(dc, stock(17))

    yield "fonts", None, fonts

    def arc_positions(dc):
        for x, y, radius, start, sweep in (
            (60, 60, 10, 30.0, 120.0),
            (60, 60, 10, 0.0, 90.0),
            (60, 60, 10, 45.0, -60.0),
            (50, 50, 17, 200.0, 75.0),
            (50, 50, 17, 10.0, 350.0),
            (40, 40, 5, 123.0, 1.5),
            (40, 40, 9, 300.0, -200.0),
        ):
            move_to(dc, 0, 0, None)
            angle_arc(dc, x, y, radius, start, sweep)
            polyline_to(dc, *points((300, 300)))
        set_arc_direction(dc, 2)
        for box, radials in (
            ((10, 10, 40, 30), (40, 20, 10, 10)),
            ((10, 10, 41, 31), (40, 10, 10, 30)),
            ((5, 7, 60, 50), (0, 0, 60, 60)),
        ):
            move_to(dc, 0, 0, None)
            arc_to(dc, *box, *radials)
            polyline_to(dc, *points((300, 300)))
        set_arc_direction(dc, 1)
        move_to(dc, 0, 0, None)
        arc_to(dc, 10, 10, 40, 30, 40, 20, 10, 10)
        polyline_to(dc, *points((300, 300)))

    yield "arc-positions", None, arc_positions

    def colour_patterns(dc):
        for depth in (1, 4, 8, 16, 24, 32):
            stride = ((8 * depth + 15) // 16) * 2
            data = bytes((53 * i + 7) % 256 for i in range(stride * 8))
            bitmap = create_bitmap(8, 8, 1, depth, ctypes.create_string_buffer(data, len(data)))
            select(dc, pattern_brush(bitmap))
            rectangle(dc, 0, 0, 10, 10)
            select(dc, stock(0))

    yield "colour-patterns", None, colour_patterns

    def source_depths(dc):
        sources = (
            ("1", dib_section(1, (0x000000, 0xFFFFFF))),
            ("1-colours", dib_section(1, (0x123456, 0xABCDEF))),
            ("4", dib_section(4, tuple(0x111111 * i for i in range(16)))),
            ("4-short", dib_section(4, (0xFF0000, 0x00FF00, 0x0000FF))),
            ("8", dib_section(8, tuple(0x010203 * i for i in range(256)))),
            ("8-short", dib_section(8, tuple(0x0A0B0C * i for i in range(5)))),
            ("16", dib_section(16, ())),
            ("16-565", dib_section(16, (), compression=3, masks=(0xF800, 0x07E0, 0x001F))),
            ("24", dib_section(24, ())),
            ("24-bottom-up", dib_section(24, (), height=3)),
            ("32-bitfields", dib_section(32, (), compression=3, masks=(0xFF0000, 0xFF00, 0xFF))),
        )
        for index, (_, source) in enumerate(sources):
            bit_blt(dc, 5 * index, 2, 4, 3, source, 0, 0, 0x00CC0020)
            delete_dc(source)

    yield "source-depths", None, source_depths

    def excluded(dc):
        intersect_clip(dc, 10, 10, 50, 50)
        exclude_clip(dc, 0, 0, 30, 60)
        rectangle(dc, 0, 0, 60, 60)

    yield "excluded-left", None, excluded

    def excluded_middle(dc):
        intersect_clip(dc, 10, 10, 50, 50)
        exclude_clip(dc, 20, 20, 40, 40)
        rectangle(dc, 0, 0, 60, 60)

    yield "excluded-middle", None, excluded_middle

    for variant in ("plain", "close", "flatten", "widen", "widen5", "close-widen"):

        def clip_path(dc, variant=variant):
            if variant == "widen5":
                select(dc, create_pen(0, 5, 0))
            begin_path(dc)
            move_to(dc, 5, 5, None)
            line_to(dc, 40, 10)
            line_to(dc, 20, 40)
            if "close" in variant:
                close_figure(dc)
            end_path(dc)
            if variant == "flatten":
                flatten_path(dc)
            if "widen" in variant:
                widen_path(dc)
            select_clip_path(dc, 5)
            rectangle(dc, 0, 0, 60, 60)

        yield f"clip-path-{variant}", None, clip_path

    def angle_arc_turns(dc):
        # Sweeps of a full turn or more: the bounds and current position.
        for x, y, radius, start, sweep in (
            (60, 60, 10, 30.0, 360.0),
            (60, 60, 10, 90.0, 1080.0),
            (50, 50, 17, 45.0, 400.0),
            (50, 50, 17, 300.0, -540.0),
        ):
            move_to(dc, 0, 0, None)
            angle_arc(dc, x, y, radius, start, sweep)
            polyline_to(dc, *points((300, 300)))
        move_to(dc, 70, 70, None)
        angle_arc(dc, 70, 70, 20, 10.0, 725.0)

    yield "angle-arc-turns", None, angle_arc_turns

    def null_selections(dc):
        # Null object and palette selections, between drawing calls.
        rectangle(dc, 0, 0, 10, 10)
        select(dc, None)
        rectangle(dc, 20, 0, 30, 10)
        select_palette(dc, None, False)
        rectangle(dc, 40, 0, 50, 10)

    yield "null-selections", None, null_selections

    def clip_path_shapes(dc):
        # SelectClipPath of paths holding shapes and curves; each clipped
        # polyline's bounds give the clip region's box.
        shapes = (
            lambda: ellipse(dc, 5, 5, 40, 30),
            lambda: round_rect(dc, 6, 4, 41, 33, 12, 9),
            lambda: pie(dc, 5, 5, 41, 31, 40, 5, 5, 6),
            lambda: chord(dc, 3, 7, 44, 30, 2, 30, 44, 8),
            lambda: (move_to(dc, 2, 2, None), arc_to(dc, 10, 10, 50, 35, 50, 20, 10, 12), line_to(dc, 2, 2)),
            lambda: (move_to(dc, 30, 30, None), angle_arc(dc, 20, 20, 13, 30.0, 200.0)),
            lambda: (move_to(dc, 4, 4, None), poly_bezier_to(dc, *points((60, 0), (0, 60), (50, 50)))),
            lambda: (arc(dc, 5, 5, 45, 35, 45, 10, 5, 30), ellipse(dc, 30, 30, 45, 50)),
        )
        for shape in shapes:
            save_dc(dc)
            begin_path(dc)
            shape()
            end_path(dc)
            select_clip_path(dc, 5)
            polyline(dc, *points((0, 0), (90, 0), (90, 90), (0, 90), (0, 0)))
            restore_dc(dc, -1)
        set_graphics_mode(dc, 2)
        set_world_transform(dc, ctypes.byref(XForm(0.9, 0.4, -0.4, 0.9, 20, 0)))
        begin_path(dc)
        ellipse(dc, 5, 5, 40, 30)
        end_path(dc)
        select_clip_path(dc, 5)
        polyline(dc, *points((-50, -50), (90, -50), (90, 90), (-50, 90), (-50, -50)))

    yield "clip-path-shapes", None, clip_path_shapes

    def mask_blt_patterns(dc):
        # Source-less MaskBlt: the pattern through a mask, and without one.
        select(dc, hatch_brush(5, 0x0000FF))
        mono = create_bitmap(8, 6, 1, 1, ctypes.create_string_buffer(bytes((0xA5, 0, 0x5A, 0) * 3), 12))
        mask_blt(dc, 4, 4, 8, 6, None, 0, 0, mono, 0, 0, 0xAAF00021)
        mask_blt(dc, 20, 4, 8, 6, None, 0, 0, mono, 2, 1, 0x55F00021)
        mask_blt(dc, 36, 4, 8, 6, None, 0, 0, None, 0, 0, 0xAAF00021)
        delete(mono)

    yield "mask-blt-patterns", None, mask_blt_patterns

    def compressed_pattern_brushes(dc):
        # DIB pattern brushes from RLE8 and RLE4 DIBs.
        palette = b"".join(struct.pack("<I", value) for value in (0x0000FF, 0x00FF00, 0xFF0000, 0xFFFFFF))
        for compression, bits in (
            (1, bytes((4, 1, 4, 2, 0, 0, 8, 3, 0, 0, 2, 0, 0, 2, 2, 1, 0, 0, 0, 1))),
            (2, bytes((8, 0x12, 0, 0, 8, 0x30, 0, 0, 0, 3, 0x12, 0x30, 0, 0, 0, 1))),
        ):
            depth = 8 if compression == 1 else 4
            header = struct.pack("<IiiHHIIiiII", 40, 8, 4, 1, depth, compression, len(bits), 0, 0, 4, 0)
            packed = ctypes.create_string_buffer(header + palette + bits)
            select(dc, dib_pattern_brush(packed, 0))
            rectangle(dc, 0, 0, 20, 20)
            select(dc, stock(0))

    yield "compressed-pattern-brushes", None, compressed_pattern_brushes

    def clip_path_widened_shapes(dc):
        # SelectClipPath after widening shapes, arcs and extended-pen paths.
        select(dc, create_pen(0, 5, 0))
        shapes = (
            lambda: ellipse(dc, 5, 5, 40, 30),
            lambda: round_rect(dc, 6, 4, 41, 33, 12, 9),
            lambda: pie(dc, 5, 5, 41, 31, 40, 5, 5, 6),
            lambda: (move_to(dc, 2, 2, None), arc_to(dc, 10, 10, 50, 35, 50, 20, 10, 12), line_to(dc, 2, 2)),
            lambda: rectangle(dc, 8, 8, 40, 30),
        )
        for shape in shapes:
            save_dc(dc)
            begin_path(dc)
            shape()
            end_path(dc)
            widen_path(dc)
            select_clip_path(dc, 5)
            polyline(dc, *points((0, 0), (90, 0), (90, 90), (0, 90), (0, 0)))
            restore_dc(dc, -1)
        brush = LogBrush(0, 0, 0)
        for style in (0x00010000 | 0x0200 | 0x2000, 0x00010000 | 0x0100 | 0x1000):
            select(dc, ext_create_pen(style, 7, ctypes.byref(brush), 0, None))
            save_dc(dc)
            begin_path(dc)
            move_to(dc, 10, 10, None)
            line_to(dc, 40, 15)
            line_to(dc, 20, 35)
            end_path(dc)
            widen_path(dc)
            select_clip_path(dc, 5)
            polyline(dc, *points((0, 0), (90, 0), (90, 90), (0, 90), (0, 0)))
            restore_dc(dc, -1)

    yield "clip-path-widened-shapes", None, clip_path_widened_shapes

    def clip_path_inside_frame(dc):
        # SelectClipPath of paths built and widened with inside-frame pens,
        # and of unwidened paths built with inside-frame and mitred pens.
        frame = points((-60, -60), (120, -60), (120, 120), (-60, 120), (-60, -60))
        brush = LogBrush(0, 0, 0)
        pens = (
            lambda: create_pen(6, 7, 0),
            lambda: ext_create_pen(0x00010000 | 0x2000 | 6, 7, ctypes.byref(brush), 0, None),
        )
        shapes = (
            lambda: (move_to(dc, 10, 10, None), line_to(dc, 40, 15), line_to(dc, 20, 35)),
            lambda: (move_to(dc, 10, 10, None), line_to(dc, 40, 15), line_to(dc, 20, 35), close_figure(dc)),
            lambda: rectangle(dc, 8, 8, 40, 30),
            lambda: ellipse(dc, 5, 5, 40, 30),
            lambda: round_rect(dc, 6, 4, 41, 33, 12, 9),
            lambda: pie(dc, 5, 5, 41, 31, 40, 5, 5, 6),
            lambda: rectangle(dc, 8, 8, 13, 30),
            lambda: ellipse(dc, 8, 8, 13, 30),
            lambda: pie(dc, 8, 8, 13, 30, 13, 8, 8, 20),
            lambda: chord(dc, 3, 7, 44, 30, 2, 30, 44, 8),
            lambda: (move_to(dc, 2, 2, None), arc_to(dc, 10, 10, 50, 35, 50, 20, 10, 12), line_to(dc, 2, 2)),
            lambda: (arc(dc, 5, 5, 45, 35, 45, 10, 5, 30), close_figure(dc)),
        )

        def clipped(shape, widen=True):
            save_dc(dc)
            begin_path(dc)
            shape()
            end_path(dc)
            if widen:
                widen_path(dc)
            select_clip_path(dc, 5)
            polyline(dc, *frame)
            restore_dc(dc, -1)

        for pen in pens:
            select(dc, pen())
            for shape in shapes:
                clipped(shape)
            clipped(shapes[0], widen=False)
            clipped(shapes[2], widen=False)
            select(dc, stock(7))
        select(dc, ext_create_pen(0x00010000 | 0x2000, 7, ctypes.byref(brush), 0, None))
        clipped(shapes[0], widen=False)
        select(dc, stock(7))
        # Scaled, then rotated, inside-frame pens.
        select(dc, create_pen(6, 5, 0))
        save_dc(dc)
        set_map_mode(dc, 8)
        set_window_ext(dc, 10, 10, None)
        set_viewport_ext(dc, 15, 20, None)
        clipped(shapes[2])
        clipped(shapes[3])
        restore_dc(dc, -1)
        set_graphics_mode(dc, 2)
        set_world_transform(dc, ctypes.byref(XForm(0.9, 0.4, -0.4, 0.9, 20, 0)))
        clipped(shapes[2])
        clipped(shapes[3])
        clipped(shapes[0])

    yield "clip-path-inside-frame", None, clip_path_inside_frame

    def arc_to_inside_frame(dc):
        # ArcTo with an inside-frame pen: clip paths and current positions,
        # counterclockwise and clockwise, in a covered box, and in GM_ADVANCED.
        frame = points((-60, -60), (120, -60), (120, 120), (-60, 120), (-60, -60))
        select(dc, create_pen(6, 7, 0))
        boxes = ((10, 10, 50, 35, 50, 20, 10, 12), (10, 10, 15, 35, 15, 20, 10, 12))

        def run():
            for box in boxes:
                save_dc(dc)
                begin_path(dc)
                move_to(dc, 2, 2, None)
                arc_to(dc, *box)
                line_to(dc, 2, 2)
                end_path(dc)
                select_clip_path(dc, 5)
                polyline(dc, *frame)
                restore_dc(dc, -1)
                move_to(dc, 0, 0, None)
                arc_to(dc, *box)
                polyline_to(dc, *points((300, 300)))

        for direction in (1, 2):
            set_arc_direction(dc, direction)
            run()
        set_arc_direction(dc, 1)
        set_graphics_mode(dc, 2)
        run()
        set_world_transform(dc, ctypes.byref(XForm(0.9, 0.4, -0.4, 0.9, 20, 0)))
        run()

    yield "arc-to-inside-frame", None, arc_to_inside_frame

    def odd_arc_to(dc):
        # The clockwise ArcTo on an odd-sized box, then its current position.
        set_arc_direction(dc, 2)
        for box, radials in (((10, 10, 41, 31), (40, 10, 10, 30)), ((10, 10, 41, 31), (10, 30, 40, 10))):
            move_to(dc, 0, 0, None)
            arc_to(dc, *box, *radials)
            polyline_to(dc, *points((300, 300)))

    yield "odd-arc-to", None, odd_arc_to

    def path_readback(dc):
        # GetPath after building and widening the ArcTo figure, and the
        # current position after each odd ArcTo, written into GDI comments.
        api("GdiComment", boolean, ptr, wintypes.UINT, ctypes.c_char_p)
        api("GetPath", integer, ptr, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(ctypes.c_ubyte), integer)
        api("GetCurrentPositionEx", boolean, ptr, ctypes.POINTER(wintypes.POINT))

        def comment_path():
            count = gdi.GetPath(dc, None, None, 0)
            pts, kinds = (wintypes.POINT * max(count, 1))(), (ctypes.c_ubyte * max(count, 1))()
            gdi.GetPath(dc, pts, kinds, count)
            data = b"PATH" + b"".join(
                struct.pack("<iiB", p.x, p.y, k) for p, k in zip(pts[:count], kinds[:count], strict=True)
            )
            gdi.GdiComment(dc, len(data), data)

        select(dc, create_pen(0, 80, 0))  # Five device pixels once mapped.
        set_map_mode(dc, 8)  # Read the path back in sixteenths of a pixel.
        set_window_ext(dc, 16, 16, None)
        set_viewport_ext(dc, 1, 1, None)
        begin_path(dc)
        move_to(dc, 32, 32, None)
        arc_to(dc, 160, 160, 800, 560, 800, 320, 160, 192)
        line_to(dc, 32, 32)
        end_path(dc)
        comment_path()
        widen_path(dc)
        comment_path()
        abort_path(dc)
        set_arc_direction(dc, 2)
        for box, radials in (((10, 10, 41, 31), (40, 10, 10, 30)), ((10, 10, 41, 31), (10, 30, 40, 10))):
            begin_path(dc)
            move_to(dc, 0, 0, None)
            arc_to(dc, *(16 * value for value in (*box, *radials)))
            end_path(dc)
            comment_path()
            abort_path(dc)
        set_arc_direction(dc, 1)
        set_map_mode(dc, 1)
        set_arc_direction(dc, 2)
        for box, radials in (((10, 10, 41, 31), (40, 10, 10, 30)), ((10, 10, 41, 31), (10, 30, 40, 10))):
            move_to(dc, 0, 0, None)
            arc_to(dc, *box, *radials)
            point = wintypes.POINT()
            gdi.GetCurrentPositionEx(dc, ctypes.byref(point))
            data = b"CPOS" + struct.pack("<ii", point.x, point.y)
            gdi.GdiComment(dc, len(data), data)

    yield "path-readback", None, path_readback

    def inside_frame_readback(dc):
        # GetPath of curves built, then widened, with inside-frame and mitred
        # pens, in sixteenths of a pixel, written into GDI comments.
        api("GdiComment", boolean, ptr, wintypes.UINT, ctypes.c_char_p)
        api("GetPath", integer, ptr, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(ctypes.c_ubyte), integer)

        def comment_path():
            count = gdi.GetPath(dc, None, None, 0)
            pts, kinds = (wintypes.POINT * max(count, 1))(), (ctypes.c_ubyte * max(count, 1))()
            gdi.GetPath(dc, pts, kinds, count)
            data = b"PATH" + b"".join(
                struct.pack("<iiB", p.x, p.y, k) for p, k in zip(pts[:count], kinds[:count], strict=True)
            )
            gdi.GdiComment(dc, len(data), data)

        set_map_mode(dc, 8)
        set_window_ext(dc, 16, 16, None)
        set_viewport_ext(dc, 1, 1, None)
        brush = LogBrush(0, 0, 0)
        pens = (
            lambda: ext_create_pen(0x00010000 | 0x2000 | 6, 112, ctypes.byref(brush), 0, None),
            lambda: ext_create_pen(0x00010000 | 0x2000, 112, ctypes.byref(brush), 0, None),
            lambda: create_pen(6, 112, 0),
        )
        shapes = (
            lambda: ellipse(dc, 80, 80, 640, 480),
            lambda: pie(dc, 80, 80, 656, 496, 640, 80, 80, 96),
        )
        for pen in pens:
            select(dc, pen())
            for shape in shapes:
                begin_path(dc)
                shape()
                end_path(dc)
                comment_path()
                widen_path(dc)
                comment_path()
                abort_path(dc)
            select(dc, stock(7))

    yield "inside-frame-readback", None, inside_frame_readback

    def dashed_readback(dc):
        # GetPath of styled geometric pens widened along curves and lines, in
        # sixteenths of a pixel, written into GDI comments.
        api("GdiComment", boolean, ptr, wintypes.UINT, ctypes.c_char_p)
        api("GetPath", integer, ptr, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(ctypes.c_ubyte), integer)

        def comment_path():
            count = gdi.GetPath(dc, None, None, 0)
            pts, kinds = (wintypes.POINT * max(count, 1))(), (ctypes.c_ubyte * max(count, 1))()
            gdi.GetPath(dc, pts, kinds, count)
            data = b"PATH" + b"".join(
                struct.pack("<iiB", p.x, p.y, k) for p, k in zip(pts[:count], kinds[:count], strict=True)
            )
            gdi.GdiComment(dc, len(data), data)

        set_map_mode(dc, 8)
        set_window_ext(dc, 16, 16, None)
        set_viewport_ext(dc, 1, 1, None)
        brush = LogBrush(0, 0, 0)
        user = (wintypes.DWORD * 4)(14 * 16, 4 * 16, 6 * 16, 4 * 16)
        pens = (
            lambda: ext_create_pen(0x00010000 | 0x2000 | 0x0200 | 1, 64, ctypes.byref(brush), 0, None),
            lambda: ext_create_pen(0x00010000 | 0x2000 | 0x0200 | 7, 64, ctypes.byref(brush), 4, user),
        )
        shapes = (
            lambda: ellipse(dc, 64, 64, 480, 352),
            lambda: (move_to(dc, 32, 928, None), poly_bezier_to(dc, *points((128, 640), (384, 1120), (384, 768)))),
            lambda: (move_to(dc, 32, 32, None), line_to(dc, 400, 96), line_to(dc, 160, 320)),
        )
        for pen in pens:
            select(dc, pen())
            for shape in shapes:
                begin_path(dc)
                shape()
                end_path(dc)
                flatten_path(dc)
                comment_path()
                widen_path(dc)
                comment_path()
                abort_path(dc)
                # The same figure widened along its curves.
                begin_path(dc)
                shape()
                end_path(dc)
                comment_path()
                widen_path(dc)
                comment_path()
                abort_path(dc)
            select(dc, stock(7))

    yield "dashed-readback", None, dashed_readback


text_out_a = api("TextOutA", boolean, ptr, integer, integer, ctypes.c_char_p, integer)
ext_text_out_a = api(
    "ExtTextOutA", boolean, ptr, integer, integer, wintypes.UINT, ptr, ctypes.c_char_p, wintypes.UINT, ptr
)
ext_text_out_w = api("ExtTextOutW", boolean, ptr, integer, integer, wintypes.UINT, ptr, ptr, wintypes.UINT, ptr)
poly_text_out_w = api("PolyTextOutW", boolean, ptr, ptr, integer)
set_text_align = api("SetTextAlign", wintypes.UINT, ptr, wintypes.UINT)
set_text_extra = api("SetTextCharacterExtra", integer, ptr, integer)
set_text_justification = api("SetTextJustification", boolean, ptr, integer, integer)
TEXT_FACE = "Pillow WMF Test"
FONTS = sorted((Path(__file__).resolve().parents[1] / "test/fonts").glob("*.ttf"))


def wide(dc, x, y, text, options=0, rect=None, dx=None, glyphs=False):
    """ExtTextOutW of a string, or of glyph indices when ``glyphs``."""
    units = list(text) if glyphs else [ord(c) for c in text]
    buffer = (ctypes.c_ushort * max(1, len(units)))(*units)
    advances = (integer * len(dx))(*dx) if dx else None
    box = wintypes.RECT(*rect) if rect else None
    return ext_text_out_w(dc, x, y, options, ctypes.byref(box) if box else None, buffer, len(units), advances)


def text_font(dc, height=-12, face=TEXT_FACE, **fields):
    values = dict(escapement=0, orientation=0, weight=400, italic=0, underline=0, strikeout=0, charset=0)
    values.update(fields)
    font = create_font_indirect(
        ctypes.byref(
            LogFontW(
                height,
                0,
                values["escapement"],
                values["orientation"],
                values["weight"],
                values["italic"],
                values["underline"],
                values["strikeout"],
                values["charset"],
                0,
                0,
                3,
                0,
                face,
            )
        )
    )
    select(dc, font)
    return font


def text_scenarios():
    def text_calls(dc):
        text_font(dc)
        text_out_a(dc, 10, 20, b"AB A", 4)
        ext_text_out_a(dc, 10, 40, 0, None, b"BA", 2, None)
        wide(dc, 10, 60, "AB")
        wide(dc, 60, 60, "A B", dx=(7, 3, 9))
        # Glyph indices carry advances: measuring them would read the indices as
        # characters the controlled face lacks, through font fallback.
        wide(dc, 60, 80, (2, 3), glyphs=True, options=0x10, dx=(8, 6))
        text_out_a(dc, 0, 0, b"", 0)

    yield "text-calls", None, text_calls

    def text_options(dc):
        text_font(dc)
        set_bk_mode(dc, 2)
        set_bk_color(dc, 0x00C0E0F0)
        wide(dc, 10, 20, "AB", options=2, rect=(8, 18, 40, 36))
        wide(dc, 10, 40, "BA", options=4, rect=(8, 38, 20, 50))
        wide(dc, 10, 60, "A", options=6, rect=(30, 58, 20, 70))
        set_bk_mode(dc, 1)
        wide(dc, 50, 20, "AB", options=0x2000, dx=(6, 2, 8, -3))
        wide(dc, 50, 40, "", options=2, rect=(50, 40, 60, 48))

    yield "text-options", None, text_options

    def text_alignment(dc):
        text_font(dc)
        for index, align in enumerate((6, 2, 8, 24, 0x0E)):
            set_text_align(dc, align)
            wide(dc, 64, 12 + 16 * index, "AB A")
        set_text_align(dc, 1)
        move_to(dc, 10, 100, None)
        wide(dc, 0, 0, "AB")
        wide(dc, 0, 0, "B")
        line_to(dc, 90, 120)
        set_text_align(dc, 0)
        set_text_extra(dc, 3)
        wide(dc, 10, 110, "AB")
        set_text_extra(dc, 0)
        set_text_justification(dc, 6, 1)
        wide(dc, 60, 110, "A A")

    yield "text-alignment", None, text_alignment

    def text_mapping(dc):
        set_map_mode(dc, 8)
        set_window_ext(dc, 200, 200, None)
        set_viewport_ext(dc, 128, 100, None)
        text_font(dc, -20)
        text_out_a(dc, 10, 20, b"AB A", 4)
        wide(dc, 10, 60, "BA", dx=(13, 9))
        wide(dc, 10, 100, "AB", options=2, rect=(8, 98, 60, 130))
        text_font(dc, 16, face="Pillow WMF Encoding")
        text_out_a(dc, 10, 140, b"A\xe9B", 3)

    yield "text-mapping", None, text_mapping

    def text_advanced(dc):
        set_graphics_mode(dc, 2)
        set_world_transform(dc, ctypes.byref(XForm(0.9, 0.4, -0.4, 0.9, 30.0, 10.0)))
        text_font(dc, -10)
        wide(dc, 0, 0, "AB A")
        set_bk_mode(dc, 2)
        wide(dc, 0, 20, "BA")
        set_world_transform(dc, ctypes.byref(XForm(1.5, 0.0, 0.0, 0.75, 0.0, 60.0)))
        wide(dc, 4, 4, "AB", dx=(9, 7))
        set_graphics_mode(dc, 1)
        set_world_transform(dc, ctypes.byref(XForm(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)))
        text_font(dc, -12, escapement=300, orientation=300, underline=1)
        wide(dc, 20, 110, "AB A")

    yield "text-advanced", None, text_advanced

    def text_bounds(dc):
        set_graphics_mode(dc, 2)
        text_font(dc, -10)
        for row, matrix in enumerate(((0.9, 0.4, -0.4, 0.9), (1.0, 0.0, 0.45, 1.0))):
            set_world_transform(dc, ctypes.byref(XForm(*matrix, 10.0, 10.0 + 60.0 * row)))
            for mode in (1, 2):
                set_bk_mode(dc, mode)
                for column, text in enumerate(("BA", "AB", "B", "A B")):
                    wide(dc, 28 * column, 24 * (mode - 1), text)

    yield "text-bounds", None, text_bounds


class ColorAdjustment(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_ushort) for name in ("size", "flags", "illuminant", "red", "green", "blue", "black", "white")
    ]
    _fields_ += [(name, ctypes.c_short) for name in ("contrast", "brightness", "colorfulness", "tint")]


# A WMF of legacy-bitmap BitBlt and StretchBlt records, with and without a
# source, as PlayMetaFile hands them to the recording DC.
LEGACY_BLITS = bytes.fromhex(
    "0100090000035400000000001800000000001600000022092000cc000000000002000200040004000000020002000600011803020106"
    "05040908070c0b0a18000000230b2000cc0002000200000000000400060004000a0000000200020006000118030201060504090807"
    "0c0b0a0c00000022092100f00000000000000003000300040014000e000000230b49005a00020002000000000000000500050004001e"
    "00030000000000"
)

# Legacy-bitmap BitBlt from Bitmap16 sources of each depth: 1, 4, 8, 16, 24, 32.
LEGACY_DEPTHS = bytes.fromhex(
    "010009000003c300000000002e00000000001300000022092000cc00000000000300050028000400000005000300020001015000"
    "a80050001600000022092000cc00000000000300050028001400000005000300040001040b61c0001c72d0002d83e00019000000"
    "22092000cc0000000000030005002800240000000500030006000108003b76b1ec00417cb7f22d0082bdf8336e001f0000002209"
    "2000cc000000000003000500280034000000050003000a00011000003b197632b14bec6441297c42b75bf2742d8e8252bd6bf884"
    "339e6eb72800000022092000cc00000000000300050028004400000005000300100001180000003b1908763210b14b18ec642000"
    "4129007c4208b75b10f274182d8e2000825200bd6b08f88410339e186eb720002e00000022092000cc0000000000030005002800"
    "540000000500030014000120000000003b19080076321000b14b1800ec642000412900087c420808b75b1008f27418082d8e2008"
    "82520010bd6b0810f8841010339e18106eb72010030000000000"
)


def completion_scenarios():
    def completion(dc):
        api("OffsetViewportOrgEx", boolean, ptr, integer, integer, ptr)(dc, 3, 4, None)
        set_map_mode(dc, 8)
        set_window_ext(dc, 100, 100, None)
        set_viewport_ext(dc, 100, 100, None)
        api("ScaleViewportExtEx", boolean, ptr, integer, integer, integer, integer, ptr)(dc, 2, 3, 4, 5, None)
        set_map_mode(dc, 1)
        adjustment = ColorAdjustment(24, 1, 2, 12000, 11000, 9000, 100, 9000, 10, -20, 30, -40)
        api("SetColorAdjustment", boolean, ptr, ctypes.POINTER(ColorAdjustment))(dc, ctypes.byref(adjustment))
        api("SetMapperFlags", dword, ptr, dword)(dc, 1)
        escape = api("Escape", integer, ptr, integer, integer, ctypes.c_char_p, ptr)
        escape(dc, 15, 5, b"note\0", None)  # MFCOMMENT
        escape(dc, 8, 0, None, None)  # QUERYESCSUPPORT leaves no record
        begin_path(dc)
        rectangle(dc, 10, 10, 40, 30)
        end_path(dc)
        stroke_and_fill_path(dc)
        metafile = api("SetMetaFileBitsEx", ptr, wintypes.UINT, ctypes.c_char_p)(len(LEGACY_BLITS), LEGACY_BLITS)
        api("PlayMetaFile", boolean, ptr, ptr)(dc, metafile)
        api("DeleteMetaFile", boolean, ptr)(metafile)

    yield "completion", None, completion

    def legacy_depths(dc):
        metafile = api("SetMetaFileBitsEx", ptr, wintypes.UINT, ctypes.c_char_p)(len(LEGACY_DEPTHS), LEGACY_DEPTHS)
        api("PlayMetaFile", boolean, ptr, ptr)(dc, metafile)
        api("DeleteMetaFile", boolean, ptr)(metafile)

    yield "legacy-depths", None, legacy_depths

    def transformed_shapes(m11, m12, m21, m22):
        def draw(dc):
            set_graphics_mode(dc, 2)
            set_world_transform(dc, ctypes.byref(XForm(m11, m12, m21, m22, 20.0, 10.0)))
            rectangle(dc, 10, 10, 30, 20)
            ellipse(dc, 40, 10, 60, 24)
            round_rect(dc, 10, 30, 30, 44, 6, 4)
            arc(dc, 40, 30, 60, 44, 60, 37, 40, 30)
            chord(dc, 10, 50, 30, 64, 30, 57, 10, 50)
            pie(dc, 40, 50, 60, 64, 60, 57, 40, 50)
            polygon(dc, *points((10, 70), (25, 72), (18, 80)))
            polyline(dc, *points((40, 70), (55, 75), (48, 82)))
            move_to(dc, 5, 85, None)
            line_to(dc, 30, 90)

        return draw

    yield "sheared-shapes", None, transformed_shapes(1.0, 0.0, 0.45, 1.0)
    yield "rotated-shapes", None, transformed_shapes(0.9, 0.4, -0.4, 0.9)

    def compatible_after_world(dc):
        set_graphics_mode(dc, 2)
        set_world_transform(dc, ctypes.byref(XForm(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)))
        set_graphics_mode(dc, 1)
        rectangle(dc, 10, 10, 30, 20)
        ellipse(dc, 40, 10, 60, 30)
        set_graphics_mode(dc, 2)
        modify_world_transform(dc, None, 1)
        set_graphics_mode(dc, 1)
        rectangle(dc, 10, 40, 30, 50)
        ellipse(dc, 40, 40, 60, 60)

    yield "compatible-after-world", None, compatible_after_world

    def flood_and_comment(dc):
        api("FloodFill", boolean, ptr, integer, integer, dword)(dc, 10, 10, 0x00FF00)
        gdi.GdiComment(dc, 5, b"note\0")

    yield "flood-and-comment", None, flood_and_comment

    shapes = {
        "rectangle": lambda dc: rectangle(dc, 10, 10, 31, 23),
        "ellipse": lambda dc: ellipse(dc, 10, 10, 31, 23),
        "round-rect": lambda dc: round_rect(dc, 10, 10, 31, 23, 6, 4),
        "arc": lambda dc: arc(dc, 10, 10, 31, 23, 31, 16, 10, 10),
        "chord": lambda dc: chord(dc, 10, 10, 31, 23, 31, 23, 10, 10),
        "pie": lambda dc: pie(dc, 10, 10, 31, 23, 31, 23, 10, 10),
    }
    for shape, draw_shape in shapes.items():
        for world in (False, True):

            def draw(dc, draw_shape=draw_shape, world=world):
                if world:
                    set_graphics_mode(dc, 2)
                    set_world_transform(dc, ctypes.byref(XForm(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)))
                    set_graphics_mode(dc, 1)
                draw_shape(dc)

            yield f"compatible-{shape}{'-after-world' if world else ''}", None, draw

    resets = {
        "set": lambda dc: set_world_transform(dc, ctypes.byref(XForm(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))),
        "modify": lambda dc: modify_world_transform(dc, None, 1),
        "modify-set": lambda dc: (
            modify_world_transform(dc, None, 1),
            set_world_transform(dc, ctypes.byref(XForm(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))),
        ),
    }
    for shape in ("rectangle", "ellipse"):
        for reset_name, reset in resets.items():

            def draw(dc, shape=shapes[shape], reset=reset):
                set_graphics_mode(dc, 2)
                set_world_transform(dc, ctypes.byref(XForm(1.0, 0.0, 0.45, 1.0, 0.0, 0.0)))
                reset(dc)
                set_graphics_mode(dc, 1)
                shape(dc)

            yield f"compatible-{shape}-after-shear-{reset_name}", None, draw


def records(data):
    position = 0
    while position < len(data):
        kind, size = struct.unpack_from("<II", data, position)
        yield kind, size, data[position + 8 : position + size]
        position += size


def stale_path_scenarios():
    """WidenPath and SelectClipPath where no path is open, or after drawing consumed it.

    Each draw returns the calls' results; the last rectangle's bounds show the clip.
    """

    def rectangle_path(dc):
        begin_path(dc)
        rectangle(dc, 10, 10, 40, 40)
        end_path(dc)

    def without_path(dc):
        results = widen_path(dc), select_clip_path(dc, 1)
        rectangle(dc, 0, 0, 60, 60)
        return results

    def twice(dc):
        rectangle_path(dc)
        results = widen_path(dc), select_clip_path(dc, 1), select_clip_path(dc, 3)
        rectangle(dc, 0, 0, 60, 60)
        return results

    def after_select(dc):
        rectangle_path(dc)
        results = select_clip_path(dc, 1), widen_path(dc), select_clip_path(dc, 3)
        rectangle(dc, 0, 0, 60, 60)
        return results

    def after_fill(dc):
        rectangle_path(dc)
        results = fill_path(dc), widen_path(dc), select_clip_path(dc, 1)
        rectangle(dc, 0, 0, 60, 60)
        return results

    yield "clip-path-widen-without-path", None, without_path
    yield "clip-path-widen-twice", None, twice
    yield "clip-path-widen-after-select", None, after_select
    yield "clip-path-after-fill", None, after_fill


def core_dib(depth, colors, bits):
    """A packed DIB with a BITMAPCOREHEADER: 2x2, with an RGBTRIPLE colour table."""
    header = struct.pack("<IHHHH", 12, 2, 2, 1, depth)
    return header + b"".join(bytes((blue, green, red)) for red, green, blue in colors) + bits


def null_object_scenarios():
    """Objects whose creation may fail, and NULL objects given to drawing calls.

    Each draw returns whether each object was created, then the calls' results.
    """

    def core_dib_patterns(dc):
        select(dc, solid_brush(0x0000FF))
        mono = ctypes.create_string_buffer(
            core_dib(1, ((0, 0, 0), (255, 255, 255)), bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0)))
        )
        rgb = ctypes.create_string_buffer(
            core_dib(24, (), bytes((0, 0, 255, 0, 255, 0, 0, 0, 255, 0, 0, 255, 255, 255, 0, 0)))
        )
        brushes = dib_pattern_brush(mono, 0), dib_pattern_brush(rgb, 0)
        for index, brush in enumerate(brushes):
            select(dc, brush)
            rectangle(dc, 10 + 30 * index, 10, 30 + 30 * index, 30)
        logbrush = LogBrush(6, 0, ctypes.cast(mono, ctypes.c_void_p).value)
        pen = ext_create_pen(0x00010000, 4, ctypes.byref(logbrush), 0, None)
        select(dc, pen)
        line_to(dc, 60, 60)
        return tuple(bool(handle) for handle in (*brushes, pen))

    def null_objects(dc):
        # An RLE DIB pattern brush is not created; region calls get NULL.
        palette = b"".join(struct.pack("<I", value) for value in (0x0000FF, 0x00FF00, 0xFF0000, 0xFFFFFF))
        bits = bytes((4, 1, 4, 2, 0, 0, 8, 3, 0, 0, 2, 0, 0, 2, 2, 1, 0, 0, 0, 1))
        header = struct.pack("<IiiHHIIiiII", 40, 8, 4, 1, 8, 1, len(bits), 0, 0, 4, 0)
        failed = dib_pattern_brush(ctypes.create_string_buffer(header + palette + bits), 0)
        region = create_rect_rgn(10, 10, 40, 40)
        results = (
            bool(failed),
            fill_rgn(dc, region, failed),
            frame_rgn(dc, region, failed, 2, 3),
            fill_rgn(dc, None, stock(4)),
            frame_rgn(dc, None, stock(4), 2, 3),
            paint_rgn(dc, None),
            invert_rgn(dc, None),
            delete(failed),
        )
        rectangle(dc, 0, 0, 60, 60)
        return results

    def ext_create_pen_outcomes(dc):
        # Extended pens whose style, brush or user style ExtCreatePen may
        # refuse; each is selected for one vertical line. The last is valid.
        packed = ctypes.create_string_buffer(dib_info(2, 2, 24) + bytes(range(16)))
        pattern = ctypes.cast(packed, ctypes.c_void_p).value
        pens = (
            (0x00000000, 1, LogBrush(2, 0x0000FF, 1), ()),  # Cosmetic, hatched.
            (0x00000000, 1, LogBrush(6, 0, pattern), ()),  # Cosmetic, DIB pattern.
            (0x00000006, 1, LogBrush(0, 0x0000FF, 0), ()),  # Cosmetic, inside frame.
            (0x00010008, 6, LogBrush(0, 0x0000FF, 0), ()),  # Geometric, alternate.
            (0x00000300, 1, LogBrush(0, 0x0000FF, 0), ()),  # End cap 3.
            (0x00013000, 6, LogBrush(0, 0x0000FF, 0), ()),  # Join 3.
            (0x00010000, 6, LogBrush(3, 0, 0), ()),  # BS_PATTERN without a bitmap.
            (0x00010000, 6, LogBrush(5, 0, 0), ()),  # BS_DIBPATTERN without a handle.
            (0x00010000, 6, LogBrush(4, 0, 0), ()),  # BS_INDEXED.
            (0x00010000, 6, LogBrush(7, 0, 0), ()),  # BS_PATTERN8X8.
            (0x00000007, 1, LogBrush(0, 0x0000FF, 0), (0, 3)),  # Cosmetic user style with a zero entry.
            (0x00010007, 6, LogBrush(0, 0x0000FF, 0), (0, 0)),  # Geometric user style of zeros.
            (0x00010000, 6, LogBrush(0, 0x0000FF, 0), ()),
        )
        created = []
        for index, (style, width, brush, entries) in enumerate(pens):
            # lpStyle must be NULL unless the pen has a user style.
            array = ctypes.cast((dword * len(entries))(*entries), ctypes.c_void_p) if entries else None
            pen = ext_create_pen(style, width, ctypes.byref(brush), len(entries), array)
            created.append(bool(pen))
            select(dc, pen)
            move_to(dc, 10 + 8 * index, 10, None)
            line_to(dc, 10 + 8 * index, 60)
        return tuple(created)

    def clip_path_inside_bracket(dc):
        # SelectClipPath while the path is still open, then RGN_DIFF once
        # it is closed: the rectangle's bounds show which one took the path.
        begin_path(dc)
        rectangle(dc, 10, 10, 40, 40)
        results = select_clip_path(dc, 5), end_path(dc), select_clip_path(dc, 4)
        rectangle(dc, 0, 0, 60, 60)
        return results

    def dib_pattern_markers(dc):
        # Which DIB patterns lose the marker before their BITMAPINFO: an info
        # header 1bpp brush and pen, core 4bpp and DIB_PAL_COLORS brushes,
        # and core 24bpp and 1bpp pens.
        info = ctypes.create_string_buffer(
            dib_info(2, 2, 1, (0x000000, 0xFFFFFF)) + bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0))
        )
        mono = ctypes.create_string_buffer(
            core_dib(1, ((0, 0, 0), (255, 255, 255)), bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0)))
        )
        colours = tuple((17 * i, 255 - 17 * i, 0) for i in range(16))
        nibbles = ctypes.create_string_buffer(core_dib(4, colours, bytes((0x12, 0, 0, 0, 0x34, 0, 0, 0))))
        indices = ctypes.create_string_buffer(
            struct.pack("<IHHHH", 12, 2, 2, 1, 1) + struct.pack("<2H", 0, 1) + bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0))
        )
        rgb = ctypes.create_string_buffer(
            core_dib(24, (), bytes((0, 0, 255, 0, 255, 0, 0, 0, 255, 0, 0, 255, 255, 255, 0, 0)))
        )
        created = []
        for index, (packed, usage) in enumerate(((info, 0), (nibbles, 0), (indices, 1))):
            brush = dib_pattern_brush(packed, usage)
            created.append(bool(brush))
            select(dc, brush)
            rectangle(dc, 10 + 20 * index, 10, 25 + 20 * index, 25)
        for index, packed in enumerate((info, rgb, mono, mono)):
            logbrush = LogBrush(6, 0, ctypes.cast(packed, ctypes.c_void_p).value)
            pen = ext_create_pen(0x00010000, 4, ctypes.byref(logbrush), 0, None)
            created.append(bool(pen))
            select(dc, pen)
            move_to(dc, 10 + 15 * index, 40, None)
            line_to(dc, 10 + 15 * index, 60)
        return tuple(created)

    yield "core-dib-patterns", None, core_dib_patterns
    yield "dib-pattern-markers", None, dib_pattern_markers
    yield "null-objects", None, null_objects
    yield "ext-create-pen-outcomes", None, ext_create_pen_outcomes
    yield "clip-path-inside-bracket", None, clip_path_inside_bracket


def versioned_dib(size, colors, bits):
    """A 2x2 1bpp packed DIB with a BITMAPV4HEADER (108) or BITMAPV5HEADER (124), sRGB."""
    header = struct.pack("<IiiHHIIiiII", size, 2, 2, 1, 1, 0, 0, 0, 0, len(colors), 0)
    header += bytes(16) + struct.pack("<I", 0x73524742) + bytes(48)  # Masks, LCS_sRGB, endpoints, gammas.
    if size == 124:
        header += struct.pack("<4I", 4, 0, 0, 0)  # LCS_GM_IMAGES, no profile.
    return header + b"".join(struct.pack("<I", color) for color in colors) + bits


def recorder_gap_scenarios():
    """Glyph outlines in a path, path state across SaveDC, and DIB pattern and brush edges.

    Each draw returns its calls' results; the last rectangle's bounds show any clip.
    """

    def text_path(dc, mode):
        # The controlled face at a 20-pixel em puts every outline point on a
        # whole pixel: A spans x 1..11, y 0..14 up; B x -1..6, y -4..10.
        text_font(dc, -20)
        set_bk_mode(dc, mode)
        results = (begin_path(dc), text_out_a(dc, 10, 10, b"AB", 2), end_path(dc), select_clip_path(dc, 5))
        rectangle(dc, 0, 0, 100, 100)
        return results

    yield "text-path-transparent", None, lambda dc: text_path(dc, 1)
    yield "text-path-opaque", None, lambda dc: text_path(dc, 2)

    def text_path_rectangle(dc):
        # An opaque rectangle given to text in a path, with transparent text.
        text_font(dc, -20)
        set_bk_mode(dc, 1)
        results = (
            begin_path(dc),
            wide(dc, 10, 10, "A", options=2, rect=(60, 60, 90, 80)),
            end_path(dc),
            select_clip_path(dc, 5),
        )
        # Inside the clip, unless the rectangle was painted instead of added.
        rectangle(dc, 0, 0, 50, 50)
        return results

    yield "text-path-rectangle", None, text_path_rectangle

    def text_path_scaled(dc):
        # A quarter scale puts the TA_BASELINE origins between pixels, at
        # device (10.5, 20.5) and (40.75, 20.75): the clip's edges show
        # whether the outlines start there, or at a rounded or floored pixel.
        set_map_mode(dc, 8)
        set_window_ext(dc, 400, 400, None)
        set_viewport_ext(dc, 100, 100, None)
        text_font(dc, -80)
        set_bk_mode(dc, 1)
        set_text_align(dc, 24)
        results = (begin_path(dc), wide(dc, 42, 82, "A"), wide(dc, 163, 83, "A"), end_path(dc))
        results += (select_clip_path(dc, 5),)
        rectangle(dc, 0, 0, 400, 400)
        return results

    yield "text-path-scaled", None, text_path_scaled

    def path_restore_closed(dc):
        # A completed path, consumed by SelectClipPath after SaveDC.
        begin_path(dc)
        rectangle(dc, 10, 10, 40, 40)
        end_path(dc)
        results = (save_dc(dc), select_clip_path(dc, 5), restore_dc(dc, -1), select_clip_path(dc, 5))
        rectangle(dc, 0, 0, 100, 100)
        return results

    def path_restore_before_begin(dc):
        # SaveDC before any path; RestoreDC after a completed one.
        results = [save_dc(dc), begin_path(dc)]
        rectangle(dc, 10, 10, 40, 40)
        results += end_path(dc), restore_dc(dc, -1), select_clip_path(dc, 5)
        rectangle(dc, 0, 0, 100, 100)
        return tuple(results)

    def path_restore_open(dc):
        # SaveDC before BeginPath, RestoreDC inside the bracket: is it still open?
        results = [save_dc(dc), begin_path(dc)]
        rectangle(dc, 10, 10, 40, 40)
        results.append(restore_dc(dc, -1))
        rectangle(dc, 50, 50, 70, 70)
        results += end_path(dc), select_clip_path(dc, 5)
        rectangle(dc, 0, 0, 100, 100)
        return tuple(results)

    def path_restore_into_open(dc):
        # SaveDC inside the bracket; a figure added after it, then RestoreDC.
        results = [begin_path(dc)]
        rectangle(dc, 10, 10, 40, 40)
        results.append(save_dc(dc))
        ellipse(dc, 50, 50, 80, 80)
        results += restore_dc(dc, -1), end_path(dc), select_clip_path(dc, 5)
        rectangle(dc, 0, 0, 100, 100)
        return tuple(results)

    def path_restore_widened(dc):
        # WidenPath between SaveDC and RestoreDC, with a 10-pixel pen.
        pen = create_pen(0, 10, 0)
        select(dc, pen)
        begin_path(dc)
        rectangle(dc, 20, 20, 40, 40)
        end_path(dc)
        results = (save_dc(dc), widen_path(dc), restore_dc(dc, -1), select_clip_path(dc, 5))
        select(dc, stock(7))
        rectangle(dc, 0, 0, 100, 100)
        return results

    yield "path-restore-closed", None, path_restore_closed
    yield "path-restore-before-begin", None, path_restore_before_begin
    yield "path-restore-open", None, path_restore_open
    yield "path-restore-into-open", None, path_restore_into_open
    yield "path-restore-widened", None, path_restore_widened

    def mono_pattern_variants(dc):
        # 1bpp patterns: coloured and reversed tables, a one-entry table, and
        # V4 and V5 headers, as brushes; then a coloured and a V5 pen.
        bits = bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0))
        coloured = dib_info(2, 2, 1, (0x0000FF, 0x00FF00)) + bits
        reversed_ = dib_info(2, 2, 1, (0xFFFFFF, 0x000000)) + bits
        single = dib_info(2, 2, 1, (0x0000FF,)) + bits
        core = core_dib(1, ((255, 0, 0), (0, 0, 255)), bits)
        v4 = versioned_dib(108, (0x000000, 0xFFFFFF), bits)
        v5 = versioned_dib(124, (0x000000, 0xFFFFFF), bits)
        v4_coloured = versioned_dib(108, (0x0000FF, 0x00FF00), bits)
        buffers = [ctypes.create_string_buffer(packed) for packed in (coloured, reversed_, single, core, v4, v5)]
        buffers.append(ctypes.create_string_buffer(v4_coloured))
        created = []
        for index, packed in enumerate(buffers):
            brush = dib_pattern_brush(packed, 0)
            created.append(bool(brush))
            select(dc, brush)
            rectangle(dc, 5 + 12 * index, 5, 15 + 12 * index, 15)
        for index, packed in enumerate((buffers[0], buffers[5])):
            logbrush = LogBrush(6, 0, ctypes.cast(packed, ctypes.c_void_p).value)
            pen = ext_create_pen(0x00010000, 4, ctypes.byref(logbrush), 0, None)
            created.append(bool(pen))
            select(dc, pen)
            move_to(dc, 10 + 15 * index, 40, None)
            line_to(dc, 10 + 15 * index, 60)
        return tuple(created)

    yield "mono-pattern-variants", None, mono_pattern_variants

    def pal_indices_patterns(dc):
        # DIB_PAL_INDICES DIB patterns, whose headers carry no colour table:
        # brushes of 1, 4, 8 and 24 bpp, then pens of 1, 8 and 24 bpp.
        bits = bytes((0x12, 0x34, 0, 0, 0x56, 0x78, 0, 0))
        packed = {
            depth: ctypes.create_string_buffer(dib_info(2, 2, depth) + (bits if depth < 24 else bytes(range(16))))
            for depth in (1, 4, 8, 24)
        }
        select(dc, solid_brush(0x0000FF))
        created = []
        for index, depth in enumerate((1, 4, 8, 24)):
            brush = dib_pattern_brush(packed[depth], 2)
            created.append(bool(brush))
            select(dc, brush)
            rectangle(dc, 5 + 15 * index, 5, 15 + 15 * index, 15)
        for index, depth in enumerate((1, 8, 24)):
            logbrush = LogBrush(6, 2, ctypes.cast(packed[depth], ctypes.c_void_p).value)
            pen = ext_create_pen(0x00010000, 4, ctypes.byref(logbrush), 0, None)
            created.append(bool(pen))
            select(dc, pen)
            move_to(dc, 10 + 15 * index, 40, None)
            line_to(dc, 10 + 15 * index, 60)
        return tuple(created)

    yield "pal-indices-patterns", None, pal_indices_patterns

    def brush_styles(dc):
        # CreateBrushIndirect without a bitmap: the bitmap styles, unknown
        # styles, and hatches GDI keeps internally or does not have.
        select(dc, solid_brush(0x0000FF))
        brushes = (
            (3, 0),  # BS_PATTERN
            (4, 0),  # BS_INDEXED
            (5, 0),  # BS_DIBPATTERN
            (7, 0),  # BS_PATTERN8X8
            (8, 0),  # BS_DIBPATTERN8X8
            (9, 0),  # BS_MONOPATTERN
            (10, 0),
            (0xFFFF, 0),
            (2, 6),
            (2, 8),
            (2, 11),
            (2, 12),
            (2, 0xFFFF),
        )
        created = []
        for index, (style, hatch) in enumerate(brushes):
            brush = create_brush_indirect(ctypes.byref(LogBrush(style, 0x00FF00, hatch)))
            created.append(bool(brush))
            select(dc, brush)
            rectangle(dc, 5 + 8 * index, 5, 12 + 8 * index, 30)
        return tuple(created)

    yield "brush-styles", None, brush_styles


def inferred_recorder_scenarios():
    """Recorder cases #263 inferred without a probe.

    1bpp pattern tables of one colour, FillPath after text in a path, and
    an empty string with ETO_OPAQUE in a path.
    """

    def mono_pattern_uniform(dc):
        # 1bpp patterns whose tables are black and black, or white and white.
        bits = bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0))
        buffers = [
            ctypes.create_string_buffer(dib_info(2, 2, 1, colors) + bits)
            for colors in ((0x000000, 0x000000), (0xFFFFFF, 0xFFFFFF))
        ]
        created = []
        for index, packed in enumerate(buffers):
            brush = dib_pattern_brush(packed, 0)
            created.append(bool(brush))
            select(dc, brush)
            rectangle(dc, 5 + 12 * index, 5, 15 + 12 * index, 15)
        for index, packed in enumerate(buffers):
            logbrush = LogBrush(6, 0, ctypes.cast(packed, ctypes.c_void_p).value)
            pen = ext_create_pen(0x00010000, 4, ctypes.byref(logbrush), 0, None)
            created.append(bool(pen))
            select(dc, pen)
            move_to(dc, 10 + 15 * index, 40, None)
            line_to(dc, 10 + 15 * index, 60)
        return tuple(created)

    yield "mono-pattern-uniform", None, mono_pattern_uniform

    def text_path_fill(mode, options=0, text="AB"):
        def draw(dc):
            # FillPath after text in a path: its bounds show what the path held.
            text_font(dc, -20)
            set_bk_mode(dc, mode)
            rect = (60, 60, 90, 80) if options else None
            results = (begin_path(dc), wide(dc, 10, 10, text, options=options, rect=rect), end_path(dc))
            return (*results, fill_path(dc))

        return draw

    yield "text-path-fill-transparent", None, text_path_fill(1)
    yield "text-path-fill-opaque", None, text_path_fill(2)
    yield "text-path-fill-rectangle", None, text_path_fill(1, 2)

    def text_path_empty(mode, finish):
        def draw(dc):
            # An empty string with ETO_OPAQUE in a path, then the path used.
            text_font(dc, -20)
            set_bk_mode(dc, mode)
            results = (begin_path(dc), wide(dc, 10, 10, "", options=2, rect=(20, 20, 50, 40)), end_path(dc))
            if finish == "clip":
                results += (select_clip_path(dc, 5),)
                rectangle(dc, 0, 0, 100, 100)
            else:
                results += (fill_path(dc),)
            return results

        return draw

    yield "text-path-empty-transparent", None, text_path_empty(1, "clip")
    yield "text-path-empty-opaque", None, text_path_empty(2, "clip")
    yield "text-path-empty-fill", None, text_path_empty(1, "fill")


def state_scenarios():
    """What SaveDC keeps, transforms that cannot be inverted, sweeps past a turn, and DIBs of palette indices."""

    def pens(dc):
        select(dc, create_pen(0, 10, 0))

    def saved_fill_mode(dc):
        set_poly_fill_mode(dc, 1)
        save_dc(dc)
        set_poly_fill_mode(dc, 2)
        restore_dc(dc, -1)
        begin_path(dc)
        polygon(dc, *points((20, 20), (50, 20), (50, 50), (20, 50)))
        for _ in range(2):  # Alternate fill leaves nothing of a figure drawn twice.
            polygon(dc, *points((5, 25), (15, 25), (15, 45), (5, 45)))
        end_path(dc)
        result = select_clip_path(dc, 5)
        rectangle(dc, 0, 0, 100, 100)
        return result

    yield "saved-fill-mode", None, saved_fill_mode

    def clip_path(*build):
        def draw(dc):
            intersect_clip(dc, 5, 5, 90, 90)
            begin_path(dc)
            for step in build:
                step(dc)
            end_path(dc)
            result = select_clip_path(dc, 5)
            rectangle(dc, 0, 0, 100, 100)
            return result

        return draw

    def box(dc):
        polygon(dc, *points((20, 20), (50, 20), (50, 50), (20, 50)))

    # A figure that only a move begins, alone and after another.
    yield "clip-path-move-only", None, clip_path(lambda dc: move_to(dc, 30, 30, None))
    yield "clip-path-move-last", None, clip_path(box, lambda dc: move_to(dc, 70, 70, None))
    # Boxes without a width.
    yield "clip-path-empty-rectangle", None, clip_path(lambda dc: rectangle(dc, 20, 20, 20, 60))
    yield "clip-path-empty-ellipse", None, clip_path(lambda dc: ellipse(dc, 20, 20, 20, 60))
    yield "clip-path-empty-arc-to", None, clip_path(lambda dc: arc_to(dc, 20, 20, 20, 60, 20, 30, 20, 40))
    # Lines from the current position, which the open polyline before them does not end at.
    yield (
        "clip-path-lines-elsewhere",
        None,
        clip_path(
            lambda dc: move_to(dc, 60, 60, None),
            lambda dc: polyline(dc, *points((10, 10), (40, 10))),
            lambda dc: line_to(dc, 40, 40),
            lambda dc: line_to(dc, 70, 20),
        ),
    )

    def saved_arc_direction(outside, inside, drawn):
        def draw(dc):
            set_arc_direction(dc, outside)
            if drawn:
                arc(dc, 10, 10, 50, 40, 50, 25, 10, 25)
            save_dc(dc)
            set_arc_direction(dc, inside)
            arc(dc, 20, 20, 60, 50, 60, 35, 20, 35)
            restore_dc(dc, -1)
            arc(dc, 30, 30, 70, 60, 70, 45, 30, 45)

        return draw

    yield "saved-arc-direction-drawn", None, saved_arc_direction(2, 1, True)
    yield "saved-arc-direction-inside", None, saved_arc_direction(1, 2, False)
    yield "saved-arc-direction-before", None, saved_arc_direction(2, 2, False)

    def singular_transform(*matrix):
        def draw(dc):
            set_graphics_mode(dc, 2)
            result = set_world_transform(dc, ctypes.byref(XForm(*matrix)))
            pens(dc)
            return (
                result,
                arc_to(dc, 10, 10, 50, 40, 50, 25, 10, 25),
                line_to(dc, 60, 70),
                rectangle(dc, 5, 5, 20, 20),
            )

        return draw

    yield "singular-zero", None, singular_transform(0, 0, 0, 0, 0, 0)
    yield "singular-line", None, singular_transform(1, 2, 2, 4, 3, 5)

    def angle_arcs(mode, *sweeps):
        def draw(dc):
            set_graphics_mode(dc, mode)
            pens(dc)
            move_to(dc, 60, 60, None)
            results = []
            for start, sweep in sweeps:
                results += [angle_arc(dc, 60, 60, 41, start, sweep), line_to(dc, 60, 60)]
            return tuple(results)

        return draw

    yield "angle-arc-past-turns", None, angle_arcs(1, (10, 400), (30, -400), (10, 720), (200, 1000), (4000, 50))
    yield (
        "angle-arc-past-turns-advanced",
        None,
        angle_arcs(2, (10, 400), (30, -400), (10, 720), (200, 1000), (4000, 50)),
    )

    def angle_arc_radius(dc):
        pens(dc)
        return angle_arc(dc, 60, 60, 0xFFFFFFFF, 10, 100), line_to(dc, 20, 20)

    yield "angle-arc-negative-radius", None, angle_arc_radius

    def palette_dib(dc):
        entries = b"".join(bytes((40 * index, 255 - 40 * index, 128, 0)) for index in range(4))
        palette = create_palette(ctypes.create_string_buffer(struct.pack("<HH", 0x300, 4) + entries))
        select_palette(dc, palette, False)
        info = dib_info(8, 8, 8) + struct.pack("<256H", *(index % 4 for index in range(256)))
        bits = bytes((x + y) % 4 for y in range(8) for x in range(8))
        return (
            stretch_dib(dc, 10, 10, 16, 16, 0, 0, 8, 8, bits, info, 1, 0xCC0020),
            set_dib_to_device(dc, 40, 10, 8, 8, 0, 0, 0, 8, bits, info, 1),
        )

    yield "palette-index-dib", None, palette_dib

    def clipped_dib(dc):
        intersect_clip(dc, 15, 15, 30, 30)
        info, bits = dib_info(4, 3, 32), bytes(range(48))
        return (
            stretch_dib(dc, 10, 10, 12, 9, 0, 0, 4, 3, bits, info, 0, 0xCC0020),
            stretch_dib(dc, 50, 50, 12, 9, 0, 0, 4, 3, bits, info, 0, 0xCC0020),
        )

    yield "clipped-dib", None, clipped_dib

    # Bitmaps whose colour table or bits do not end on a DWORD: two RGBTRIPLEs, three palette indices, and an RLE8
    # stream of ten bytes.
    unaligned = (
        ("core", struct.pack("<IHHHH", 12, 2, 2, 1, 1) + bytes((0, 0, 255, 255, 0, 0)), b"\x40\0\0\0\x80\0\0\0", 0),
        (
            "indices",
            struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 8, 0, 0, 0, 0, 3, 0) + struct.pack("<3H", 1, 2, 3),
            b"\0\1\0\0\2\1\0\0",
            1,
        ),
        (
            "compressed",
            struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 8, 1, 10, 0, 0, 3, 0) + bytes(range(12)),
            b"\2\1\0\0\2\2\0\0\0\1",
            0,
        ),
    )

    def unaligned_dib(info, bits, usage):
        return lambda dc: (
            stretch_dib(dc, 10, 10, 8, 8, 0, 0, 2, 2, bits, info, usage, 0xCC0020),
            set_dib_to_device(dc, 40, 10, 2, 2, 0, 0, 0, 2, bits, info, usage),
        )

    for name, info, bits, usage in unaligned:
        yield f"unaligned-dib-{name}", None, unaligned_dib(info, bits, usage)

    def unaligned_patterns(dc):
        packed = ctypes.create_string_buffer(unaligned[1][1] + unaligned[1][2])
        brush = dib_pattern_brush(packed, 1)
        select(dc, brush)
        rectangle(dc, 10, 10, 30, 30)
        pen = ext_create_pen(0x00010000, 4, ctypes.byref(LogBrush(6, 1, ctypes.cast(packed, ptr).value)), 0, None)
        select(dc, pen)
        line_to(dc, 60, 60)
        return bool(brush), bool(pen)

    yield "unaligned-dib-patterns", None, unaligned_patterns

    def short_tables(usage, pen):
        """Patterns of 8 and 4 bits with three colours, and of 1 bit with one."""

        def draw(dc):
            result = []
            for depth, used in ((8, 3), (4, 3), (1, 1)):
                header = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, depth, 0, 0, 0, 0, used, 0)
                table = struct.pack("<4H", 1, 2, 3, 0)[: 2 * used] if usage else bytes(range(16, 16 + 4 * used))
                packed = ctypes.create_string_buffer(header + table + b"\x10\0\0\0\x01\0\0\0" + bytes(1024))
                if pen:
                    logbrush = LogBrush(6, usage, ctypes.cast(packed, ptr).value)
                    pattern = ext_create_pen(0x00010000, 4, ctypes.byref(logbrush), 0, None)
                else:
                    pattern = dib_pattern_brush(packed, usage)
                result.append(bool(pattern))
                select(dc, pattern)
                rectangle(dc, 10, 10, 30, 30)
            return tuple(result)

        return draw

    for usage in range(2):
        yield f"short-table-brushes-{usage}", None, short_tables(usage, False)
        yield f"short-table-pens-{usage}", None, short_tables(usage, True)

    def turned_arc(mode, mirrored, shape):
        def draw(dc):
            set_graphics_mode(dc, mode)
            if mirrored:
                set_map_mode(dc, 8)
                set_window_ext(dc, 100, 100, None)
                set_viewport_ext(dc, 100, -100, None)
                set_viewport_org(dc, 0, 100, None)
            set_arc_direction(dc, 2)
            shape(dc, 10, 20, 70, 60, 68, 22, 60, 58)

        return draw

    for name, mode in (("compatible", 1), ("advanced", 2)):
        for page, mirrored in (("plain", False), ("mirrored", True)):
            yield f"clockwise-arc-{name}-{page}", None, turned_arc(mode, mirrored, arc)
            yield f"clockwise-pie-{name}-{page}", None, turned_arc(mode, mirrored, pie)

    def mirrored_shapes(viewport, direction):
        def draw(dc):
            set_map_mode(dc, 8)
            set_window_ext(dc, 200, 100, None)
            set_viewport_ext(dc, *viewport, None)
            set_viewport_org(dc, 128 if viewport[0] < 0 else 0, 128 if viewport[1] < 0 else 0, None)
            set_arc_direction(dc, direction)
            for box in ((10, 20, 71, 61), (71, 61, 10, 20), (10, 61, 71, 20)):
                rectangle(dc, *box)
                ellipse(dc, *box)
                round_rect(dc, *box, 11, 7)
                move_to(dc, 5, 7, None)
                for shape in (arc, chord, pie, arc_to):
                    shape(dc, *box, 68, 22, 60, 58)
                angle_arc(dc, 40, 40, 21, 20, 70)

        return draw

    for name, viewport in (("down", (200, -100)), ("across", (-200, 100)), ("both", (-300, -50))):
        for direction in (1, 2):
            yield f"mirrored-shapes-{name}-{direction}", None, mirrored_shapes(viewport, direction)

    for direction in (1, 2):
        for name, shape in (("arc", arc), ("pie", pie), ("arc-to", arc_to)):

            def one_shape(dc, shape=shape, direction=direction):
                set_map_mode(dc, 2)
                set_window_org(dc, 0, 300, None)
                set_arc_direction(dc, direction)
                move_to(dc, 10, 290, None)
                shape(dc, 30, 250, 230, 90, 220, 240, 180, 100)

            yield f"lometric-{name}-{direction}", None, one_shape

    def wide_lines(*world, mode=2):
        def draw(dc):
            set_graphics_mode(dc, mode)
            if mode == 2:
                set_world_transform(dc, ctypes.byref(XForm(*world)))
            else:
                set_map_mode(dc, 8)
                set_window_ext(dc, 4, 7, None)
                set_viewport_ext(dc, 5, 9, None)
            select(dc, create_pen(0, 7, 0))
            move_to(dc, 11, 13, None)
            line_to(dc, 35, 22)
            polyline(dc, *points((13, 17), (41, 39)))
            polygon(dc, *points((13, 17), (41, 39), (21, 47)))
            both, _ = points((13, 17), (41, 39), (21, 47), (3, 5), (7, 9), (15, 3))
            poly_polygon(dc, both, (integer * 2)(3, 3), 2)
            poly_bezier(dc, *points((13, 17), (41, 39), (21, 47), (33, 27)))
            polyline_to(dc, *points((23, 37), (11, 9)))
            poly_bezier_to(dc, *points((13, 17), (41, 39), (21, 47)))

        return draw

    yield "wide-lines-scaled", None, wide_lines(1.3, 0, 0, 0.7, 0.4, 0.3)
    yield "wide-lines-turned", None, wide_lines(0.8, 0.6, -0.5, 0.9, 40, 0.3)
    yield "wide-lines-compatible", None, wide_lines(mode=1)

    def turned_page(width, *steps):
        def draw(dc):
            set_map_mode(dc, 8)
            set_window_ext(dc, 100, 100, None)
            set_viewport_ext(dc, 200, 50, None)
            set_graphics_mode(dc, 2)
            set_world_transform(dc, ctypes.byref(XForm(0.75, 0.5, -0.5, 0.75, 10, 5)))
            select(dc, create_pen(0, width, 0))
            move_to(dc, 20, 30, None)
            for step in steps:
                step(dc)

        return draw

    def turned_line(dc):
        polyline(dc, *points((20, 30), (60, 70)))

    def turned_arc_to(dc):
        arc_to(dc, 10, 10, 50, 40, 50, 25, 10, 25)

    for width in (1, 10):
        yield f"turned-page-line-{width}", None, turned_page(width, turned_line)
        yield f"turned-page-arc-{width}", None, turned_page(width, turned_arc_to)


get_text_face = api("GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
get_path = api("GetPath", integer, ptr, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(ctypes.c_ubyte), integer)
CURVE_FACE = "Pillow WMF Curves"
RASTER_FONTS = [Path(__file__).resolve().parents[1] / f"test/fonts/{name}.fon" for name in ("raster", "vector")]
VECTOR_FACE = "Pillow WMF Several"


def drawn_spans(bits, size=128, ignore=b"\xff\xff\xff"):
    """Each row's runs of one colour other than ``ignore`` (white), as y:x0-x1#rrggbb, x1 exclusive."""
    data = ctypes.string_at(bits, size * size * 4)
    rows = []
    for y in range(size):
        row, x = data[4 * size * y : 4 * size * (y + 1)], 0
        runs = []
        while x < size:
            color = row[4 * x : 4 * x + 3]
            end = x + 1
            while end < size and row[4 * end : 4 * end + 3] == color:
                end += 1
            if color != ignore:
                runs.append(f"{x}-{end}#{color[2]:02x}{color[1]:02x}{color[0]:02x}")
            x = end
        if runs:
            rows.append(f"{y}:" + ",".join(runs))
    return " ".join(rows) or "none"


def device_path(dc):
    """The DC's path in 28.4 device units, as (type,x16,y16), read under a 1/16 page scale."""
    save_dc(dc)
    set_graphics_mode(dc, 1)
    set_map_mode(dc, 8)
    set_window_org(dc, 0, 0, None)
    set_viewport_org(dc, 0, 0, None)
    set_window_ext(dc, 16, 16, None)
    set_viewport_ext(dc, 1, 1, None)
    count = get_path(dc, None, None, 0)
    result = f"count={count}"
    if count > 0:
        pts, kinds = (wintypes.POINT * count)(), (ctypes.c_ubyte * count)()
        get_path(dc, pts, kinds, count)
        result += " " + " ".join(f"({kinds[i]},{pts[i].x},{pts[i].y})" for i in range(count))
    restore_dc(dc, -1)
    return result


def realized_face(dc):
    face = ctypes.create_unicode_buffer(64)
    get_text_face(dc, 64, face)
    return face.value


def drawing_path_scenarios():
    """Text in a path bracket on a drawing DC: the 32bpp reference DIB, not a recording DC.

    Each case builds the path on a fresh DIB DC and reports, in its result:
    the calls' results and the realized face; what the DIB holds after EndPath
    (whether the text painted); the path in 28.4 device units; the pixels
    FillPath paints with the black brush; and, from the path built again,
    the pixels BLACKNESS paints through SelectClipPath's region. Text is red
    on a green background, so painted text and cells show. Nothing is
    recorded.
    """

    def readback(build, fonts=()):
        def draw(_dc):
            with private_fonts(fonts), reference_surface(128, 128) as (_, target, bits):
                set_text_color(target, 0x0000FF)
                set_bk_color(target, 0x00FF00)
                built, face = build(target)
                lines = [f"calls={built} face={face!r}", "painted=" + drawn_spans(bits), device_path(target)]
                select(target, stock(4))
                lines.append(f"fill={fill_path(target)} " + drawn_spans(bits))
                ctypes.memset(bits, 255, 128 * 128 * 4)
                build(target)
                clipped = select_clip_path(target, 5)
                pat_blt(target, 0, 0, 128, 128, 0x00000042)
                lines.append(f"clip={clipped} " + drawn_spans(bits))
                select_clip_rgn(target, None)
            return tuple(lines)

        return draw

    def text(height=-20, face=TEXT_FACE, mode=1, x=10, y=10, string="AB", options=0, rect=None, dx=None, **fields):
        def build(dc):
            font = text_font(dc, height, face, **fields)
            set_bk_mode(dc, mode)
            results = (begin_path(dc), wide(dc, x, y, string, options, rect, dx), end_path(dc))
            face_name = realized_face(dc)
            select(dc, stock(13))
            delete(font)
            return results, face_name

        return build

    # The controlled face at a 20-pixel em puts every outline point on a whole pixel.
    yield "dib-text-path-transparent", None, readback(text())
    yield "dib-text-path-opaque", None, readback(text(mode=2))
    yield "dib-text-path-rectangle", None, readback(text(string="A", options=2, rect=(60, 60, 90, 80)))
    yield "dib-text-path-rectangle-opaque", None, readback(text(mode=2, string="A", options=2, rect=(60, 60, 90, 80)))
    # A clipping rectangle cutting through both glyphs.
    yield "dib-text-path-clipped", None, readback(text(options=4, rect=(14, 10, 30, 40)))
    yield "dib-text-path-empty", None, readback(text(string="", options=2, rect=(20, 20, 50, 40)))
    yield "dib-text-path-empty-opaque", None, readback(text(mode=2, string="", options=2, rect=(20, 20, 50, 40)))
    yield "dib-text-path-advances", None, readback(text(dx=(15, 9)))
    # 13 pixels to the em puts outline points between 28.4 units.
    yield "dib-text-path-fractional", None, readback(text(height=-13))
    yield "dib-text-path-turned", None, readback(text(x=40, y=100, escapement=900, orientation=900))
    # Quadratic curves: an all-off-curve contour, a counter, and two off-curve points in a row.
    yield "dib-text-path-curves", None, readback(text(height=-16, face=CURVE_FACE, string="OD"))
    yield "dib-text-path-curves-fractional", None, readback(text(height=-13, face=CURVE_FACE, string="OD"))

    def scaled(dc):
        # A quarter scale puts the TA_BASELINE origins between pixels, at
        # device (10.5, 20.5) and (40.75, 20.75).
        set_map_mode(dc, 8)
        set_window_ext(dc, 400, 400, None)
        set_viewport_ext(dc, 100, 100, None)
        font = text_font(dc, -80)
        set_bk_mode(dc, 1)
        set_text_align(dc, 24)
        results = (begin_path(dc), wide(dc, 42, 82, "A"), wide(dc, 163, 83, "A"), end_path(dc))
        face_name = realized_face(dc)
        select(dc, stock(13))
        delete(font)
        set_map_mode(dc, 8)
        set_window_ext(dc, 128, 128, None)
        set_viewport_ext(dc, 128, 128, None)
        set_text_align(dc, 0)
        return results, face_name

    yield "dib-text-path-scaled", None, readback(scaled)
    # The controlled raster and vector faces.
    yield "dib-text-path-raster", None, readback(text(height=14, face="Pillow WMF Raster"), RASTER_FONTS)
    yield "dib-text-path-vector", None, readback(text(height=-20, face="Pillow WMF Vector"), RASTER_FONTS)
    # The controlled vector face, by its own family name.
    yield "dib-text-path-several", None, readback(text(height=-20, face=VECTOR_FACE), RASTER_FONTS)
    yield "dib-text-path-several-opaque", None, readback(text(height=-20, face=VECTOR_FACE, mode=2), RASTER_FONTS)
    # Underline and strikeout.
    yield "dib-text-path-decorated", None, readback(text(underline=1, strikeout=1))
    yield "dib-text-path-decorated-opaque", None, readback(text(mode=2, underline=1, strikeout=1))
    yield (
        "dib-text-path-decorated-turned",
        None,
        readback(text(x=40, y=100, escapement=900, orientation=900, underline=1, strikeout=1)),
    )


def drawing_followup_scenarios():
    """DIB_PAL_INDICES patterns, decorated, vector and turned text on the 32bpp reference DIB.

    Each case draws on a fresh DIB DC filled with orange (0x0080FF), which
    no pattern or palette holds, and reports its calls' results and the
    pixels that are not orange. Nothing is recorded.
    """
    patterns = runpy.run_path(str(Path(__file__).with_name("pal_indices_pattern_cases.py")))
    orange = 0x0080FF

    def on_orange(build, fonts=()):
        def draw(_dc):
            with private_fonts(fonts), reference_surface(128, 128) as (_, target, bits):
                background = solid_brush(orange)
                old = select(target, background)
                pat_blt(target, 0, 0, 128, 128, 0x00F00021)
                select(target, old)
                delete(background)
                built = build(target)
                return f"calls={built}", "drawn=" + drawn_spans(bits, ignore=bytes((0x00, 0x80, 0xFF)))

        return draw

    def packed(depth):
        head, bits = patterns["pattern"](depth)
        return ctypes.create_string_buffer(head + bits)

    def select_palette_of_four(dc):
        entries = b"".join(bytes((*color, 0)) for color in ((255, 0, 0), (0, 0, 255), (0, 255, 0), (255, 0, 255)))
        palette = create_palette(ctypes.create_string_buffer(struct.pack("<HH", 0x300, 4) + entries))
        return bool(select_palette(dc, palette, False))

    def brushes(selected):
        def build(dc):
            results = [select_palette_of_four(dc)] if selected else []
            for row, depth in enumerate(patterns["DEPTHS"]):
                buffer = packed(depth)
                brush = dib_pattern_brush(buffer, 2)
                results.append(bool(brush))
                select(dc, brush)
                results.append(pat_blt(dc, 2, 2 + 20 * row, 24, 12, 0x00F00021))
                select(dc, stock(4))
                delete(brush)
            return tuple(results)

        return build

    def pens(selected):
        def build(dc):
            results = [select_palette_of_four(dc)] if selected else []
            for row, depth in enumerate(patterns["DEPTHS"]):
                buffer = packed(depth)
                logbrush = LogBrush(6, 2, ctypes.cast(buffer, ctypes.c_void_p).value)
                pen = ext_create_pen(0x00010000 | 0x200, 6, ctypes.byref(logbrush), 0, None)
                results.append(bool(pen))
                select(dc, pen)
                move_to(dc, 2, 8 + 20 * row, None)
                results.append(line_to(dc, 40, 8 + 20 * row))
                select(dc, stock(7))
                delete(pen)
            return tuple(results)

        return build

    yield "dib-pal-indices-brushes", None, on_orange(brushes(False))
    yield "dib-pal-indices-brushes-palette", None, on_orange(brushes(True))
    yield "dib-pal-indices-pens", None, on_orange(pens(False))
    yield "dib-pal-indices-pens-palette", None, on_orange(pens(True))

    def quarter(alignment):
        def build(dc):
            # Painted, not in a path: a quarter turn from the cell's top or its baseline.
            font = text_font(dc, -20, escapement=900, orientation=900)
            set_bk_mode(dc, 1)
            set_text_color(dc, 0x000000)
            set_text_align(dc, alignment)
            result = wide(dc, 40, 100, "AB")
            face = realized_face(dc)
            select(dc, stock(13))
            delete(font)
            return result, face

        return build

    yield "dib-text-quarter-top", None, on_orange(quarter(0))
    yield "dib-text-quarter-baseline", None, on_orange(quarter(24))


RECORDED_BOUNDS = runpy.run_path(str(Path(__file__).with_name("recorded_bounds_cases.py")))


def native_calls():
    """The GDI calls by our methods' names, for the case files that the tests read too."""

    set_adjustment = api("SetColorAdjustment", boolean, ptr, ctypes.POINTER(ColorAdjustment))

    def text(dc, x, y, characters="AB", font=None):
        text_font(dc, **(font or {}))
        wide(dc, x, y, characters)

    def clip_twice(dc, left, top, right, bottom):
        """A clip of a figure drawn twice, of which alternate filling leaves nothing."""
        begin_path(dc)
        for _ in range(2):
            polygon(dc, *points((left, top), (right, top), (right, bottom), (left, bottom)))
        end_path(dc)
        return select_clip_path(dc, 5)

    def old(function):  # Its last argument returns the old value.
        return lambda dc, *arguments: function(dc, *arguments, None)

    def figures(function, count):
        def call(dc, all_points):
            sizes = (count * len(all_points))(*map(len, all_points))
            function(dc, points(*(point for figure in all_points for point in figure))[0], sizes, len(sizes))

        return call

    def transfers(dc):
        for name, _, draw in (*scenarios(), *more_scenarios()):
            if name in ("transfers", "transfers-all"):
                draw(dc)

    def flat(function):
        return lambda dc, *values: function(dc, *points(*zip(values[::2], values[1::2], strict=True)))

    def poly_draw(dc, kinds, *values):
        """PolyDraw with the type of each point as a digit."""
        vertices, count = points(*zip(values[::2], values[1::2], strict=True))
        draw = api("PolyDraw", boolean, ptr, ctypes.POINTER(wintypes.POINT), ctypes.c_char_p, integer)
        return draw(dc, vertices, bytes(map(int, str(kinds))), count)

    def advance(dc, x, y, *advances):
        """Spaces of these widths, which move the current position and draw nothing."""
        text_font(dc)
        set_bk_mode(dc, 1)
        return wide(dc, x, y, " " * len(advances), dx=advances)

    def region(function, *arguments):
        def call(dc, *rectangle):
            handle = create_rect_rgn(*rectangle)
            function(dc, handle, *arguments)
            delete(handle)

        return call

    return {
        "set_graphics_mode": set_graphics_mode,
        "set_map_mode": set_map_mode,
        "set_window_extent": old(set_window_ext),
        "set_viewport_extent": old(set_viewport_ext),
        "scale_window_extent": old(scale_window_ext),
        "scale_viewport_extent": old(api("ScaleViewportExtEx", boolean, ptr, *(integer,) * 4, ptr)),
        "set_window_origin": old(set_window_org),
        "set_viewport_origin": old(set_viewport_org),
        "offset_window_origin": old(offset_window_org),
        "offset_viewport_origin": old(api("OffsetViewportOrgEx", boolean, ptr, integer, integer, ptr)),
        "set_world_transform": lambda dc, *matrix: set_world_transform(dc, ctypes.byref(XForm(*matrix))),
        "modify_world_transform": lambda dc, *a: modify_world_transform(dc, ctypes.byref(XForm(*a[:6])), a[6]),
        "set_layout": set_layout,
        "set_rop2": set_rop2,
        "set_polygon_fill_mode": set_poly_fill_mode,
        "set_stretch_mode": set_stretch_mode,
        "set_background_mode": set_bk_mode,
        "set_background_color": set_bk_color,
        "set_text_color": set_text_color,
        "set_text_alignment": set_text_align,
        "set_text_character_extra": set_text_extra,
        "set_text_justification": set_text_justification,
        "set_miter_limit": old(set_miter_limit),
        "set_brush_origin": old(set_brush_org),
        "set_mapper_flags": api("SetMapperFlags", dword, ptr, dword),
        "set_icm_mode": api("SetICMMode", integer, ptr, integer),
        "set_color_adjustment": lambda dc, *fields: set_adjustment(dc, ctypes.byref(ColorAdjustment(24, *fields))),
        "move_to": old(move_to),
        "line_to": line_to,
        "arc_to": arc_to,
        "angle_arc": angle_arc,
        "set_arc_direction": set_arc_direction,
        "save_dc": save_dc,
        "restore_dc": restore_dc,
        "rectangle": rectangle,
        "ellipse": ellipse,
        "arc": arc,
        "round_rect": round_rect,
        "pie": pie,
        "chord": chord,
        "polyline": lambda dc, vertices: polyline(dc, *points(*vertices)),
        "polyline_to": flat(api("PolylineTo", boolean, ptr, ctypes.POINTER(wintypes.POINT), dword)),
        "polygon": flat(polygon),
        "poly_bezier": flat(poly_bezier),
        "poly_bezier_to": flat(api("PolyBezierTo", boolean, ptr, ctypes.POINTER(wintypes.POINT), dword)),
        "poly_draw": poly_draw,
        "poly_polyline": figures(poly_polyline, dword),
        "poly_polygon": figures(poly_polygon, integer),
        "set_pixel": set_pixel,
        "text": text,
        "advance": advance,
        **{
            name: partial(text, characters=characters, font=font)
            for name, (characters, font) in STATE_CALLS["TEXTS"].items()
        },
        "pat_blt": pat_blt,
        "transfers": transfers,
        "fill_region": region(fill_rgn, stock(4)),
        "frame_region": region(frame_rgn, stock(4), 2, 1),
        "paint_region": region(paint_rgn),
        "invert_region": region(invert_rgn),
        "intersect_clip_rect": intersect_clip,
        "exclude_clip_rect": exclude_clip,
        "select_clip_region": lambda dc, clip: ext_select_clip_rgn(dc, clip, 5),
        "select_clip_rectangle": region(ext_select_clip_rgn, 5),
        "offset_clip_region": offset_clip_rgn,
        "set_meta_region": set_meta_rgn,
        "pen": lambda dc, width: select(dc, create_pen(0, width, 0xFF)),
        "inside_pen": lambda dc, width: select(dc, create_pen(6, width, 0xFF)),
        "geometric_pen": lambda dc, width, style: select(
            dc, ext_create_pen(0x00010000 | style, width, ctypes.byref(LogBrush(0, 0, 0)), 0, None)
        ),
        "no_pen": lambda dc: select(dc, stock(8)),
        "brush": lambda dc, color: select(dc, solid_brush(color)),
        "clip_twice": clip_twice,
        "begin_path": begin_path,
        "end_path": end_path,
        "close_figure": api("CloseFigure", boolean, ptr),
        "fill_path": fill_path,
        "stroke_path": stroke_path,
        "stroke_and_fill_path": stroke_and_fill_path,
        "select_clip_path": select_clip_path,
    }


def recorded_bounds_scenarios():
    """What a call's bounds take from the DC's state, and the clip box of paths whose figures cancel out."""
    calls = native_calls()

    def position(words):
        def draw(dc):
            for word in words.split():
                for name, *arguments in RECORDED_BOUNDS["STEPS"][word]:
                    calls[name](dc, *arguments)

        return draw

    def clip_path(case):
        fill, combine, figures = case.split(maxsplit=2)

        def draw(dc):
            set_graphics_mode(dc, 2)
            set_poly_fill_mode(dc, int(fill))
            intersect_clip(dc, 2, 2, 120, 120)
            set_world_transform(dc, ctypes.byref(XForm(1 / 16, 0, 0, 1 / 16, 0, 0)))
            begin_path(dc)
            for figure in figures.split(" / "):
                polygon(dc, *points(*(tuple(map(int, point.split(","))) for point in figure.split())))
            end_path(dc)
            result = select_clip_path(dc, int(combine))
            set_world_transform(dc, ctypes.byref(XForm(1, 0, 0, 1, 0, 0)))
            rectangle(dc, 0, 0, 125, 125)
            return result

        return draw

    for words in RECORDED_BOUNDS["POSITIONS"]:
        yield words, None, position(words)
    for case in RECORDED_BOUNDS["CLIP_PATHS"]:
        yield f"clip path {case}", None, clip_path(case)


STATE_CALLS = runpy.run_path(str(Path(__file__).with_name("state_call_cases.py")))


def state_call_scenarios():
    calls = native_calls()

    def recorded(case):
        def draw(dc):
            for name, arguments in STATE_CALLS["parse"](case):
                calls[name](dc, *arguments)

        return draw

    for case in STATE_CALLS["CASES"]:
        yield case, None, recorded(case)


def dc_state(dc):
    """What the DC says its state is, by the names of our own."""

    def pair(name, kind=wintypes.POINT):
        value = kind()
        api(name, boolean, ptr, ctypes.POINTER(kind))(dc, ctypes.byref(value))
        return [getattr(value, field) for field, _ in kind._fields_]

    miter = ctypes.c_float()
    api("GetMiterLimit", boolean, ptr, ctypes.POINTER(ctypes.c_float))(dc, ctypes.byref(miter))
    numbers = {
        "map_mode": "GetMapMode",
        "graphics_mode": "GetGraphicsMode",
        "layout": "GetLayout",
        "polygon_fill_mode": "GetPolyFillMode",
        "rop2": "GetROP2",
        "stretch_mode": "GetStretchBltMode",
        "background_mode": "GetBkMode",
        "background_color": "GetBkColor",
        "text_color": "GetTextColor",
        "text_alignment": "GetTextAlign",
        "text_character_extra": "GetTextCharacterExtra",
        "arc_direction": "GetArcDirection",
    }
    return {
        **{key: api(name, dword, ptr)(dc) for key, name in numbers.items()},
        "window_origin": pair("GetWindowOrgEx"),
        "viewport_origin": pair("GetViewportOrgEx"),
        "window_extent": pair("GetWindowExtEx", wintypes.SIZE),
        "viewport_extent": pair("GetViewportExtEx", wintypes.SIZE),
        "world": pair("GetWorldTransform", XForm),
        "brush_origin": pair("GetBrushOrgEx"),
        "position": pair("GetCurrentPositionEx"),
        "color_adjustment": pair("GetColorAdjustment", ColorAdjustment),
        "miter_limit": miter.value,
        "icm_mode": api("SetICMMode", integer, ptr, integer)(dc, 3),  # ICM_QUERY
    }


def print_state_calls():
    """What each call of the state cases returns and changes, on a recording DC and on a bitmap's, and what is drawn."""
    calls = native_calls()
    for case in STATE_CALLS["CASES"]:
        for recording in (True, False):
            with private_fonts(FONTS + RASTER_FONTS), reference_surface(128, 128) as (_, reference, bits):
                dc = create_emf(reference, None, None, None) if recording else reference
                before, steps = dc_state(dc), []
                for name, arguments in STATE_CALLS["parse"](case):
                    result = calls[name](dc, *arguments)
                    after = dc_state(dc)
                    changes = {key: value for key, value in after.items() if value != before[key]}
                    steps.append([name, *arguments, result, changes])
                    before = after
                seen = {"case": case, "recording": recording, "steps": steps}
                if recording:
                    delete_emf(close_emf(dc))
                elif (drawn := drawn_spans(bits)) != "none":
                    seen["drawn"] = drawn
            print("state calls " + json.dumps(seen), flush=True)


def main():
    print(f"Windows EMF recording probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    for name, frame, draw in (
        *scenarios(),
        *more_scenarios(),
        *gap_scenarios(),
        *text_scenarios(),
        *completion_scenarios(),
        *stale_path_scenarios(),
        *null_object_scenarios(),
        *recorder_gap_scenarios(),
        *inferred_recorder_scenarios(),
        *state_scenarios(),
        *drawing_path_scenarios(),
        *drawing_followup_scenarios(),
        *recorded_bounds_scenarios(),
        *state_call_scenarios(),
    ):
        with private_fonts(FONTS + RASTER_FONTS), reference_surface(128, 128) as (_, reference, _bits):
            rect = wintypes.RECT(*frame) if frame else None
            dc = create_emf(reference, None, ctypes.byref(rect) if rect else None, None)
            result = draw(dc)
            metafile = close_emf(dc)
        size = get_bits(metafile, 0, None)
        buffer = ctypes.create_string_buffer(size)
        get_bits(metafile, size, buffer)
        delete_emf(metafile)
        print(f"\n[{name}] frame={frame} result={result!r}")
        for kind, length, payload in records(buffer.raw):
            print(f"  type={kind} size={length} payload={payload.hex()}")
    print_state_calls()


if __name__ == "__main__":
    main()
