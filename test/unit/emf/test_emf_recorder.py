"""EMF recording. Expected bytes are native recordings of the same calls.

``native_recordings.json`` holds complete files Windows wrote for each
scenario through CreateEnhMetaFile on the reference DC.
"""

import json
import runpy
import struct
from pathlib import Path

import pytest

from pillow_wmf import play
from pillow_wmf.bitmap import encode_dib
from pillow_wmf.emf import Metafile, Recorder
from pillow_wmf.font import FontFace
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.objects import BitmapData, FontRequest, GlyphIndices, PaletteEntries, PaletteUpdate, RegionGeometry
from pillow_wmf.raster import RasterContext
from pillow_wmf.text import FontCollection
from pillow_wmf.wmf import Metafile as WmfMetafile
from pillow_wmf.wmf import Recorder as WmfRecorder
from pillow_wmf.wmf.player import play as play_wmf

NATIVE = json.loads((Path(__file__).with_name("native_recordings.json")).read_text())


def scenarios():
    """(name, frame, drawing) for each native recording."""

    def empty(r):
        pass

    yield "empty", None, empty
    yield "empty-frame", (0, 0, 3388, 3383), empty
    yield "rectangle", None, lambda r: r.rectangle(10, 20, 50, 40)
    yield "rectangle-frame", (0, 0, 3388, 3383), lambda r: r.rectangle(10, 20, 50, 40)

    def objects(r):
        pen = r.create_pen(0, 5, 0x0000FF)
        brush = r.create_brush(0, 0x00FF00, 0)
        unused = r.create_brush(0, 0x123456, 0)
        r.select_object(pen)
        r.select_object(brush)
        r.rectangle(10, 10, 40, 30)
        r.select_object(r.get_stock_object(0))
        r.select_object(r.get_stock_object(7))
        r.delete_object(pen)
        r.delete_object(unused)
        second = r.create_brush(2, 0xFF0000, 2)
        r.select_object(second)
        r.ellipse(50, 50, 90, 80)
        third = r.create_brush(0, 0x0000FF, 0)
        r.select_object(third)
        r.delete_object(second)
        r.delete_object(third)

    yield "objects", None, objects

    def selected_delete(r):
        b = r.create_brush(0, 0x00FF00, 0)
        r.select_object(b)
        r.delete_object(b)
        r.rectangle(1, 1, 9, 9)

    yield "selected-delete", None, selected_delete

    def wide(r):
        black = r.get_stock_object(7)
        for w in (0, 1, 2, 3, 6):
            p = r.create_pen(0, w, 0)
            r.select_object(p)
            r.line_to(20 + w, 30)
            r.rectangle(40, 40, 60 + w, 70)
            r.select_object(black)
            r.delete_object(p)

    yield "wide-pens", None, wide

    def shapes(r):
        r.ellipse(5, 6, 30, 20)
        r.round_rect(5, 30, 40, 60, 10, 8)
        r.arc(50, 5, 90, 40, 90, 20, 50, 5)
        r.pie(50, 50, 90, 90, 90, 70, 70, 50)
        r.set_pixel(3, 4, 0x00FF00)

    yield "shapes", None, shapes

    def lines(r):
        r.move_to(3, 4)
        r.line_to(30, 40)
        pts = ((1, 2), (30, 5), (60, 40))
        r.polyline(pts)
        r.polygon(pts)
        r.polyline(((1, 2), (40000, 5), (60, 40)))
        r.polyline(((-5, 2), (30, -7), (60, 40)))
        r.poly_bezier(((1, 2), (10, 30), (30, 30), (40, 2)))
        r.poly_polygon((((1, 1), (20, 1), (20, 20)), ((40, 40), (60, 40), (60, 60))))

    yield "lines", None, lines

    def mapping(r):
        r.set_map_mode(8)
        r.set_window_extent(100, 100)
        r.set_viewport_extent(50, 200)
        r.set_window_origin(10, 10)
        r.rectangle(10, 10, 50, 30)

    yield "mapping", None, mapping

    def state(r):
        r.set_background_mode(1)
        r.set_background_color(0x123456)
        r.set_text_color(0x654321)
        r.set_rop2(7)
        r.save_dc()
        r.intersect_clip_rect(5, 5, 50, 50)
        r.rectangle(0, 0, 60, 60)
        r.restore_dc(-1)
        g = r.create_region(RegionGeometry(((10, 10, 30, 30),)))
        r.select_clip_region(g)
        r.fill_region(g, r.get_stock_object(4))
        r.delete_object(g)

    yield "state", None, state

    def paths(r):
        r.begin_path()
        r.move_to(5, 5)
        r.line_to(40, 10)
        r.line_to(20, 40)
        r.end_path()
        r.stroke_path()
        r.begin_path()
        r.rectangle(50, 50, 80, 80)
        r.end_path()
        r.fill_path()

    yield "paths", None, paths
    figures = {
        "rect": lambda r: r.rectangle(20, 20, 40, 30),
        "ellipse": lambda r: r.ellipse(20, 20, 40, 30),
        "line": lambda r: (r.move_to(20, 20), r.line_to(40, 30)),
        "polyline": lambda r: r.polyline(((20, 20), (40, 30), (25, 35))),
        "polygon": lambda r: r.polygon(((20, 20), (40, 30), (25, 35))),
    }
    for f, draw in figures.items():
        for w in (0, 1, 2, 3, 4, 5, 8, 11):

            def go(r, w=w, draw=draw):
                r.select_object(r.create_pen(0, w, 0))
                draw(r)

            yield f"bounds-{f}-w{w}", None, go
    for st in (1, 5, 6):

        def styled(r, st=st):
            r.select_object(r.create_pen(st, 6, 0))
            r.rectangle(20, 20, 40, 30)

        yield f"bounds-rect-style{st}", None, styled

    def geometric(r):
        r.select_object(r.ext_create_pen(style=0x00010000 | 0x0200 | 0x2000, width=6, color=0))
        r.polyline(((20, 20), (40, 30), (25, 35)))

    yield "bounds-geometric-miter", None, geometric

    def miter(r):
        r.set_miter_limit(2.0)
        r.select_object(r.create_pen(0, 5, 0))
        r.rectangle(20, 20, 40, 30)

    yield "bounds-rect-miter2", None, miter

    def scaled(r):
        r.set_map_mode(8)
        r.set_window_extent(10, 10)
        r.set_viewport_extent(25, 25)
        r.select_object(r.create_pen(0, 2, 0))
        r.rectangle(4, 4, 20, 12)
        r.polyline(((4, 4), (20, 12)))

    yield "bounds-scaled", None, scaled

    def transfers(r):
        r.pat_blt(5, 6, 20, 10, 0x00F00021)
        info = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 0, 0, 0, 0, 0)
        r.stretch_dib(30, 30, 8, 6, 0, 0, 2, 2, 0x00CC0020, 0, BitmapData("dib", info + bytes(range(16))))

    yield "transfers", None, transfers


def dib(width, height, depth, bits, colors=(), clr_used=None):
    header = struct.pack(
        "<IiiHHIIiiII", 40, width, height, 1, depth, 0, 0, 0, 0, len(colors) if clr_used is None else clr_used, 0
    )
    return BitmapData("dib", header + b"".join(struct.pack("<I", c) for c in colors) + bits)


SOURCE = dib(4, -3, 32, bytes((7 * i) % 256 for i in range(48)))
MASK = dib(4, -3, 1, bytes((0xA0, 0, 0, 0, 0x50, 0, 0, 0, 0xA0, 0, 0, 0)))
PACKED = dib(2, 2, 24, bytes(range(16)))


def more_scenarios():
    """Palettes, clipping, transfers, gradients and state, as native recorded them."""

    def advanced_once(r):
        r.set_graphics_mode(2)
        r.set_world_transform(1.5, 0, 0, 2.0, 3.0, 4.0)
        r.rectangle(10, 10, 30, 20)

    yield "advanced-once", None, advanced_once

    def advanced_modes(r):
        r.set_graphics_mode(2)
        r.set_graphics_mode(2)
        r.rectangle(10, 10, 30, 20)
        r.set_graphics_mode(1)
        r.rectangle(10, 10, 30, 20)

    yield "advanced-modes", None, advanced_modes

    def null_brush(r):
        r.select_object(r.create_brush(1, 0, 0))
        r.rectangle(10, 10, 30, 20)
        r.select_object(r.get_stock_object(5))
        r.select_object(r.get_stock_object(8))
        r.rectangle(40, 40, 60, 60)

    yield "null-brush", None, null_brush

    def clipped(r):
        r.intersect_clip_rect(10, 10, 40, 40)
        r.polyline(((0, 0), (60, 30)))
        r.exclude_clip_rect(10, 10, 40, 25)
        r.rectangle(0, 0, 60, 60)
        r.select_clip_region(None)
        r.rectangle(70, 70, 80, 80)

    yield "clipped-bounds", None, clipped

    def regions(r):
        g = r.create_region(RegionGeometry(((10, 10, 30, 30),)))
        b = r.get_stock_object(4)
        r.frame_region(g, b, 2, 3)
        r.invert_region(g)
        r.paint_region(g)
        r.ext_select_clip_region(g, 1)
        r.offset_clip_region(5, 6)
        r.set_meta_region()
        r.rectangle(0, 0, 50, 50)
        r.delete_object(g)

    yield "regions", None, regions

    def palettes(r):
        p = r.create_palette(PaletteEntries(((255, 0, 0, 0), (0, 255, 0, 0), (0, 0, 255, 0), (9, 9, 9, 1))))
        r.select_palette(p)
        r.realize_palette()
        r.set_palette_entries(PaletteUpdate(1, ((1, 2, 3, 0),)))
        r.resize_palette(6)
        r.animate_palette(PaletteUpdate(3, ((1, 2, 3, 0),)))
        r.select_palette(r.get_stock_object(15))
        r.delete_object(p)

    yield "palettes", None, palettes

    def transfers(r):
        r.dib_bit_blt(1, 2, 4, 3, 0, 0, 0x00CC0020, SOURCE)
        r.dib_bit_blt(10, 2, 4, 3, 1, 1, 0x00660046, SOURCE)
        r.set_stretch_mode(4)
        r.dib_stretch_blt(20, 2, 8, 6, 0, 0, 4, 3, 0x00CC0020, SOURCE)
        r.mask_blt(30, 2, 4, 3, 0, 0, 0xAACC0020, SOURCE, MASK, 0, 0, 2)
        r.plg_blt(((45, 1), (60, 6), (42, 12)), 0, 0, 4, 3, SOURCE)
        r.alpha_blend(1, 20, 8, 6, 0, 0, 4, 3, 0x00800000, SOURCE)
        r.transparent_blt(20, 20, 8, 6, 0, 0, 4, 3, 0x00030201, SOURCE)
        r.set_dib_to_device(40, 20, 2, 2, 0, 0, 0, 2, 0, PACKED)

    yield "transfers-all", None, transfers

    def gradients(r):
        v = ((1, 2, 0xFF00, 0, 0, 0), (30, 20, 0, 0xFF00, 0, 0), (5, 25, 0, 0, 0xFF00, 0))
        r.gradient_fill(0, v[:2], ((0, 1),))
        r.gradient_fill(2, v, ((0, 1, 2),))

    yield "gradients", None, gradients

    def state_more(r):
        r.set_map_mode(8)
        r.set_window_extent(100, 100)
        r.set_viewport_extent(100, 100)
        r.scale_window_extent(2, 1, 3, 2)
        r.set_viewport_origin(5, 6)
        r.offset_window_origin(3, 4)
        r.set_brush_origin(2, 3)
        r.set_polygon_fill_mode(2)
        r.set_miter_limit(4.5)
        r.set_layout(0)
        r.ext_flood_fill(10, 10, 0, 1)
        r.rectangle(10, 10, 30, 30)

    yield "state-more", None, state_more


def bitmap16(depth, width=8, height=8):
    stride = ((width * depth + 15) // 16) * 2
    data = bytes((53 * i + 7) % 256 for i in range(stride * height))
    return BitmapData("bitmap16", struct.pack("<hhhhBB", 0, width, height, stride, 1, depth) + data)


def section(depth, colors=(), *, height=-3, compression=0, masks=()):
    """The DIB a native probe's 4-pixel-wide DIB section held."""
    header = struct.pack("<IiiHHIIiiII", 40, 4, height, 1, depth, compression, 0, 0, 0, len(colors), 0)
    stride = ((4 * depth + 31) // 32) * 4
    bits = bytes((37 * i + 11) % 256 for i in range(stride * abs(height)))
    return BitmapData("dib", header + b"".join(struct.pack("<I", v) for v in (*masks, *colors)) + bits)


def gap_scenarios():
    """Fonts, pattern brushes, source depths, excluded clips and clip paths."""

    def fonts(r):
        for height, weight, italic, face, charset in (
            (-12, 400, 0, "Arial", 0),
            (20, 700, 1, "Courier New", 0),
            (-9, 0, 0, "", 1),
            (-30, 400, 0, "A Face Name Of Thirty-One Chars", 238),
        ):
            font = r.create_font(FontRequest(height, 0, 0, 0, weight, italic, 0, 0, charset, 0, 0, 0, 0, face))
            r.select_object(font)
            r.delete_object(font)
        r.select_object(r.get_stock_object(13))
        r.select_object(r.get_stock_object(17))

    yield "fonts", None, fonts

    def colour_patterns(r):
        white = r.get_stock_object(0)
        for depth in (1, 4, 8, 16, 24, 32):
            if depth in (1, 32):  # Native CreateBitmap fails for the others.
                r.select_object(r.create_pattern_brush(bitmap16(depth)))
            r.rectangle(0, 0, 10, 10)
            r.select_object(white)

    yield "colour-patterns", None, colour_patterns

    def source_depths(r):
        sources = (
            section(1, (0x000000, 0xFFFFFF)),
            section(1, (0x123456, 0xABCDEF)),
            section(4, tuple(0x111111 * i for i in range(16))),
            section(4, (0xFF0000, 0x00FF00, 0x0000FF)),
            section(8, tuple(0x010203 * i for i in range(256))),
            section(8, tuple(0x0A0B0C * i for i in range(5))),
            section(16),
            section(16, compression=3, masks=(0xF800, 0x07E0, 0x001F)),
            section(24),
            section(24, height=3),
            section(32, compression=3, masks=(0xFF0000, 0xFF00, 0xFF)),
        )
        for index, source in enumerate(sources):
            r.dib_bit_blt(5 * index, 2, 4, 3, 0, 0, 0x00CC0020, source)

    yield "source-depths", None, source_depths

    def excluded(left, top, right, bottom):
        def draw(r):
            r.intersect_clip_rect(10, 10, 50, 50)
            r.exclude_clip_rect(left, top, right, bottom)
            r.rectangle(0, 0, 60, 60)

        return draw

    yield "excluded-left", None, excluded(0, 0, 30, 60)
    yield "excluded-middle", None, excluded(20, 20, 40, 40)

    for variant in ("plain", "close", "flatten", "widen", "widen5", "close-widen"):

        def clip_path(r, variant=variant):
            if variant == "widen5":
                r.select_object(r.create_pen(0, 5, 0))
            r.begin_path()
            r.move_to(5, 5)
            r.line_to(40, 10)
            r.line_to(20, 40)
            if "close" in variant:
                r.close_figure()
            r.end_path()
            if variant == "flatten":
                r.flatten_path()
            if "widen" in variant:
                r.widen_path()
            r.select_clip_path(5)
            r.rectangle(0, 0, 60, 60)

        yield f"clip-path-{variant}", None, clip_path

    def angle_arc_turns(r):
        # Sweeps of a full turn or more: the bounds and current position.
        for args in (
            (60, 60, 10, 30.0, 360.0),
            (60, 60, 10, 90.0, 1080.0),
            (50, 50, 17, 45.0, 400.0),
            (50, 50, 17, 300.0, -540.0),
        ):
            r.move_to(0, 0)
            r.angle_arc(*args)
            r.polyline_to(((300, 300),))
        r.move_to(70, 70)
        r.angle_arc(70, 70, 20, 10.0, 725.0)

    yield "angle-arc-turns", None, angle_arc_turns

    def null_selections(r):
        # Null object and palette selections fail without a record.
        r.rectangle(0, 0, 10, 10)
        r.select_object(None)
        r.rectangle(20, 0, 30, 10)
        r.select_palette(None)
        r.rectangle(40, 0, 50, 10)

    yield "null-selections", None, null_selections

    def clip_path_shapes(r):
        # SelectClipPath of paths holding shapes and curves; each clipped
        # polyline's bounds give the clip region's box.
        shapes = (
            lambda: r.ellipse(5, 5, 40, 30),
            lambda: r.round_rect(6, 4, 41, 33, 12, 9),
            lambda: r.pie(5, 5, 41, 31, 40, 5, 5, 6),
            lambda: r.chord(3, 7, 44, 30, 2, 30, 44, 8),
            lambda: (r.move_to(2, 2), r.arc_to(10, 10, 50, 35, 50, 20, 10, 12), r.line_to(2, 2)),
            lambda: (r.move_to(30, 30), r.angle_arc(20, 20, 13, 30.0, 200.0)),
            lambda: (r.move_to(4, 4), r.poly_bezier_to(((60, 0), (0, 60), (50, 50)))),
            lambda: (r.arc(5, 5, 45, 35, 45, 10, 5, 30), r.ellipse(30, 30, 45, 50)),
        )
        for shape in shapes:
            r.save_dc()
            r.begin_path()
            shape()
            r.end_path()
            r.select_clip_path(5)
            r.polyline(((0, 0), (90, 0), (90, 90), (0, 90), (0, 0)))
            r.restore_dc(-1)
        r.set_graphics_mode(2)
        r.set_world_transform(0.9, 0.4, -0.4, 0.9, 20, 0)
        r.begin_path()
        r.ellipse(5, 5, 40, 30)
        r.end_path()
        r.select_clip_path(5)
        r.polyline(((-50, -50), (90, -50), (90, 90), (-50, 90), (-50, -50)))

    yield "clip-path-shapes", None, clip_path_shapes

    def pattern_brushes(r):
        mono = BitmapData("bitmap16", struct.pack("<hhhhBB", 0, 8, 8, 2, 1, 1) + bytes((0xAA, 0, 0x55, 0) * 4))
        r.select_object(r.create_pattern_brush(mono))
        r.rectangle(0, 0, 20, 20)
        colour = BitmapData(
            "bitmap16", struct.pack("<hhhhBB", 0, 4, 3, 16, 1, 32) + bytes((7 * i) % 256 for i in range(48))
        )
        r.select_object(r.create_pattern_brush(colour))
        r.rectangle(30, 0, 50, 20)
        r.select_object(r.create_dib_pattern_brush(5, 0, PACKED))
        r.rectangle(60, 0, 80, 20)

    yield "pattern-brushes", None, pattern_brushes

    def dib_pattern_pen(r):
        r.select_object(r.ext_create_pen(style=0x00010000, width=4, color=0, brush_style=6, bitmap=PACKED))
        r.line_to(30, 30)

    yield "dib-pattern-pen", None, dib_pattern_pen

    def mask_blt_patterns(r):
        # Source-less MaskBlt records nothing, with or without a mask.
        r.select_object(r.create_brush(2, 0x0000FF, 5))
        mono = dib(8, 6, 1, bytes((0xA5, 0, 0, 0, 0x5A, 0, 0, 0) * 3), colors=(0, 0xFFFFFF))
        r.mask_blt(4, 4, 8, 6, 0, 0, 0xAAF00021, None, mono, 0, 0, 2)
        r.mask_blt(20, 4, 8, 6, 0, 0, 0x55F00021, None, mono, 2, 1, 2)
        r.mask_blt(36, 4, 8, 6, 0, 0, 0xAAF00021, None, None, 0, 0, 2)

    yield "mask-blt-patterns", None, mask_blt_patterns

    def compressed_pattern_brushes(r):
        # DIB pattern brushes from RLE DIBs fail to be created.
        palette = b"".join(struct.pack("<I", value) for value in (0x0000FF, 0x00FF00, 0xFF0000, 0xFFFFFF))
        for compression, bits in (
            (1, bytes((4, 1, 4, 2, 0, 0, 8, 3, 0, 0, 2, 0, 0, 2, 2, 1, 0, 0, 0, 1))),
            (2, bytes((8, 0x12, 0, 0, 8, 0x30, 0, 0, 0, 3, 0x12, 0x30, 0, 0, 0, 1))),
        ):
            depth = 8 if compression == 1 else 4
            header = struct.pack("<IiiHHIIiiII", 40, 8, 4, 1, depth, compression, len(bits), 0, 0, 4, 0)
            r.select_object(r.create_dib_pattern_brush(5, 0, BitmapData("dib", header + palette + bits)))
            r.rectangle(0, 0, 20, 20)
            r.select_object(r.get_stock_object(0))

    yield "compressed-pattern-brushes", None, compressed_pattern_brushes

    def clip_path_widened_shapes(r):
        # SelectClipPath after widening shapes, arcs and extended-pen paths.
        r.select_object(r.create_pen(0, 5, 0))
        shapes = (
            lambda: r.ellipse(5, 5, 40, 30),
            lambda: r.round_rect(6, 4, 41, 33, 12, 9),
            lambda: r.pie(5, 5, 41, 31, 40, 5, 5, 6),
            lambda: (r.move_to(2, 2), r.arc_to(10, 10, 50, 35, 50, 20, 10, 12), r.line_to(2, 2)),
            lambda: r.rectangle(8, 8, 40, 30),
        )
        frame = ((0, 0), (90, 0), (90, 90), (0, 90), (0, 0))
        for shape in shapes:
            r.save_dc()
            r.begin_path()
            shape()
            r.end_path()
            r.widen_path()
            r.select_clip_path(5)
            r.polyline(frame)
            r.restore_dc(-1)
        for style in (0x00010000 | 0x0200 | 0x2000, 0x00010000 | 0x0100 | 0x1000):
            r.select_object(r.ext_create_pen(style=style, width=7, color=0))
            r.save_dc()
            r.begin_path()
            r.move_to(10, 10)
            r.line_to(40, 15)
            r.line_to(20, 35)
            r.end_path()
            r.widen_path()
            r.select_clip_path(5)
            r.polyline(frame)
            r.restore_dc(-1)

    yield "clip-path-widened-shapes", None, clip_path_widened_shapes

    def clip_path_inside_frame(r):
        # SelectClipPath of paths built and widened with inside-frame pens,
        # and of unwidened paths built with inside-frame and mitred pens.
        frame = ((-60, -60), (120, -60), (120, 120), (-60, 120), (-60, -60))
        pens = (
            lambda: r.create_pen(6, 7, 0),
            lambda: r.ext_create_pen(style=0x00010000 | 0x2000 | 6, width=7, color=0),
        )
        shapes = (
            lambda: (r.move_to(10, 10), r.line_to(40, 15), r.line_to(20, 35)),
            lambda: (r.move_to(10, 10), r.line_to(40, 15), r.line_to(20, 35), r.close_figure()),
            lambda: r.rectangle(8, 8, 40, 30),
            lambda: r.ellipse(5, 5, 40, 30),
            lambda: r.round_rect(6, 4, 41, 33, 12, 9),
            lambda: r.pie(5, 5, 41, 31, 40, 5, 5, 6),
            lambda: r.rectangle(8, 8, 13, 30),
            lambda: r.ellipse(8, 8, 13, 30),
            lambda: r.pie(8, 8, 13, 30, 13, 8, 8, 20),
            lambda: r.chord(3, 7, 44, 30, 2, 30, 44, 8),
            lambda: (r.move_to(2, 2), r.arc_to(10, 10, 50, 35, 50, 20, 10, 12), r.line_to(2, 2)),
            lambda: (r.arc(5, 5, 45, 35, 45, 10, 5, 30), r.close_figure()),
        )

        def clipped(shape, widen=True):
            r.save_dc()
            r.begin_path()
            shape()
            r.end_path()
            if widen:
                r.widen_path()
            r.select_clip_path(5)
            r.polyline(frame)
            r.restore_dc(-1)

        for pen in pens:
            r.select_object(pen())
            for shape in shapes:
                clipped(shape)
            clipped(shapes[0], widen=False)
            clipped(shapes[2], widen=False)
            r.select_object(r.get_stock_object(7))
        r.select_object(r.ext_create_pen(style=0x00010000 | 0x2000, width=7, color=0))
        clipped(shapes[0], widen=False)
        r.select_object(r.get_stock_object(7))
        # Scaled, then rotated, inside-frame pens.
        r.select_object(r.create_pen(6, 5, 0))
        r.save_dc()
        r.set_map_mode(8)
        r.set_window_extent(10, 10)
        r.set_viewport_extent(15, 20)
        clipped(shapes[2])
        clipped(shapes[3])
        r.restore_dc(-1)
        r.set_graphics_mode(2)
        r.set_world_transform(0.9, 0.4, -0.4, 0.9, 20, 0)
        clipped(shapes[2])
        clipped(shapes[3])
        clipped(shapes[0])

    yield "clip-path-inside-frame", None, clip_path_inside_frame

    def arc_to_inside_frame(r):
        # ArcTo with an inside-frame pen: clip paths and current positions,
        # counterclockwise and clockwise, in a covered box, and in GM_ADVANCED.
        frame = ((-60, -60), (120, -60), (120, 120), (-60, 120), (-60, -60))
        r.select_object(r.create_pen(6, 7, 0))
        boxes = ((10, 10, 50, 35, 50, 20, 10, 12), (10, 10, 15, 35, 15, 20, 10, 12))

        def run():
            for box in boxes:
                r.save_dc()
                r.begin_path()
                r.move_to(2, 2)
                r.arc_to(*box)
                r.line_to(2, 2)
                r.end_path()
                r.select_clip_path(5)
                r.polyline(frame)
                r.restore_dc(-1)
                r.move_to(0, 0)
                r.arc_to(*box)
                r.polyline_to(((300, 300),))

        for direction in (1, 2):
            r.set_arc_direction(direction)
            run()
        r.set_arc_direction(1)
        r.set_graphics_mode(2)
        run()
        r.set_world_transform(0.9, 0.4, -0.4, 0.9, 20, 0)
        run()

    yield "arc-to-inside-frame", None, arc_to_inside_frame

    def odd_arc_to(r):
        # The clockwise ArcTo on an odd-sized box, then its current position.
        r.set_arc_direction(2)
        for box, radials in (((10, 10, 41, 31), (40, 10, 10, 30)), ((10, 10, 41, 31), (10, 30, 40, 10))):
            r.move_to(0, 0)
            r.arc_to(*box, *radials)
            r.polyline_to(((300, 300),))

    yield "odd-arc-to", None, odd_arc_to


TEXT_FACE = "Pillow WMF Test"
FONTS = FontCollection(FontFace.from_path(path) for path in sorted((Path(__file__).parents[2] / "fonts").glob("*.ttf")))


def text_font(r, height=-12, face=TEXT_FACE, **fields):
    font = r.create_font(FontRequest(height=height, weight=400, quality=3, face_name=face, **fields))
    r.select_object(font)
    return font


def text_scenarios():
    def text_calls(r):
        text_font(r)
        r.text_out(10, 20, b"AB A")
        r.ext_text_out(10, 40, b"BA")
        r.ext_text_out(10, 60, "AB")
        r.ext_text_out(60, 60, "A B", advances=(7, 3, 9))
        r.ext_text_out(60, 80, GlyphIndices((2, 3)), advances=(8, 6))
        r.text_out(0, 0, b"")

    yield "text-calls", None, text_calls

    def text_options(r):
        text_font(r)
        r.set_background_mode(2)
        r.set_background_color(0x00C0E0F0)
        r.ext_text_out(10, 20, "AB", 2, (8, 18, 40, 36))
        r.ext_text_out(10, 40, "BA", 4, (8, 38, 20, 50))
        r.ext_text_out(10, 60, "A", 6, (30, 58, 20, 70))
        r.set_background_mode(1)
        r.ext_text_out(50, 20, "AB", 0x2000, advances=(6, 2, 8, -3))
        r.ext_text_out(50, 40, "", 2, (50, 40, 60, 48))

    yield "text-options", None, text_options

    def text_alignment(r):
        text_font(r)
        for index, align in enumerate((6, 2, 8, 24, 0x0E)):
            r.set_text_alignment(align)
            r.ext_text_out(64, 12 + 16 * index, "AB A")
        r.set_text_alignment(1)
        r.move_to(10, 100)
        r.ext_text_out(0, 0, "AB")
        r.ext_text_out(0, 0, "B")
        r.line_to(90, 120)
        r.set_text_alignment(0)
        r.set_text_character_extra(3)
        r.ext_text_out(10, 110, "AB")
        r.set_text_character_extra(0)
        r.set_text_justification(1, 6)
        r.ext_text_out(60, 110, "A A")

    yield "text-alignment", None, text_alignment

    def text_mapping(r):
        r.set_map_mode(8)
        r.set_window_extent(200, 200)
        r.set_viewport_extent(128, 100)
        text_font(r, -20)
        r.text_out(10, 20, b"AB A")
        r.ext_text_out(10, 60, "BA", advances=(13, 9))
        r.ext_text_out(10, 100, "AB", 2, (8, 98, 60, 130))
        text_font(r, 16, face="Pillow WMF Encoding")
        r.text_out(10, 140, b"A\xe9B")

    yield "text-mapping", None, text_mapping

    def text_advanced(r):
        r.set_graphics_mode(2)
        r.set_world_transform(0.9, 0.4, -0.4, 0.9, 30.0, 10.0)
        text_font(r, -10)
        r.ext_text_out(0, 0, "AB A")
        r.set_background_mode(2)
        r.ext_text_out(0, 20, "BA")
        r.set_world_transform(1.5, 0.0, 0.0, 0.75, 0.0, 60.0)
        r.ext_text_out(4, 4, "AB", advances=(9, 7))
        r.set_graphics_mode(1)
        r.set_world_transform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        text_font(r, -12, escapement=300, orientation=300, underline=1)
        r.ext_text_out(20, 110, "AB A")

    yield "text-advanced", None, text_advanced

    def text_bounds(r):
        r.set_graphics_mode(2)
        text_font(r, -10)
        for row, matrix in enumerate(((0.9, 0.4, -0.4, 0.9), (1.0, 0.0, 0.45, 1.0))):
            r.set_world_transform(*matrix, 10.0, 10.0 + 60.0 * row)
            for mode in (1, 2):
                r.set_background_mode(mode)
                for column, text in enumerate(("BA", "AB", "B", "A B")):
                    r.ext_text_out(28 * column, 24 * (mode - 1), text)

    yield "text-bounds", None, text_bounds


# A WMF of legacy-bitmap BitBlt and StretchBlt records, with and without a
# source, which the probe plays into its recording DC with PlayMetaFile.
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
    def advanced(r):
        r.set_graphics_mode(2)
        r.set_world_transform(1.5, 0, 0, 2.0, 3.0, 4.0)
        r.rectangle(10, 10, 30, 20)
        r.ellipse(10, 10, 30, 20)
        r.set_graphics_mode(2)

    yield "advanced", None, advanced

    def advanced_modify(r):
        r.set_graphics_mode(2)
        r.modify_world_transform(2, 0, 0, 2, 1, 1, 2)
        r.modify_world_transform(1, 0, 0.5, 1, 0, 0, 3)
        r.rectangle(10, 10, 30, 20)
        r.modify_world_transform(1, 0, 0, 1, 0, 0, 1)
        r.set_world_transform(1, 0, 0, 1, 0, 0)
        r.set_graphics_mode(1)
        r.ellipse(40, 40, 60, 60)

    yield "advanced-modify", None, advanced_modify

    def curves(r):
        r.set_arc_direction(2)
        r.move_to(5, 5)
        r.arc_to(10, 10, 40, 30, 40, 20, 10, 10)
        r.angle_arc(60, 60, 10, 30.0, 120.0)
        r.chord(70, 5, 100, 30, 100, 15, 70, 5)
        r.polyline_to(((1, 90), (20, 100)))
        r.poly_bezier_to(((30, 90), (40, 110), (50, 100)))
        r.poly_polyline((((5, 5), (20, 5), (20, 20)), ((60, 60), (70, 60))))
        r.poly_draw(((80, 80), (90, 80), (90, 90), (80, 90)), bytes((6, 2, 2, 3)))

    yield "curves", None, curves

    def paths_more(r):
        r.begin_path()
        r.move_to(5, 5)
        r.line_to(40, 10)
        r.close_figure()
        r.end_path()
        r.flatten_path()
        r.widen_path()
        r.select_clip_path(5)
        r.begin_path()
        r.line_to(1, 1)
        r.abort_path()
        r.rectangle(0, 0, 60, 60)

    yield "paths-more", None, paths_more

    def arc_positions(r):
        for x, y, radius, start, sweep in (
            (60, 60, 10, 30.0, 120.0),
            (60, 60, 10, 0.0, 90.0),
            (60, 60, 10, 45.0, -60.0),
            (50, 50, 17, 200.0, 75.0),
            (50, 50, 17, 10.0, 350.0),
            (40, 40, 5, 123.0, 1.5),
            (40, 40, 9, 300.0, -200.0),
        ):
            r.move_to(0, 0)
            r.angle_arc(x, y, radius, start, sweep)
            r.polyline_to(((300, 300),))
        r.set_arc_direction(2)
        for box, radials in (
            ((10, 10, 40, 30), (40, 20, 10, 10)),
            ((10, 10, 41, 31), (40, 10, 10, 30)),
            ((5, 7, 60, 50), (0, 0, 60, 60)),
        ):
            r.move_to(0, 0)
            r.arc_to(*box, *radials)
            r.polyline_to(((300, 300),))
        r.set_arc_direction(1)
        r.move_to(0, 0)
        r.arc_to(10, 10, 40, 30, 40, 20, 10, 10)
        r.polyline_to(((300, 300),))

    yield "arc-positions", None, arc_positions

    def completion(r):
        r.offset_viewport_origin(3, 4)
        r.set_map_mode(8)
        r.set_window_extent(100, 100)
        r.set_viewport_extent(100, 100)
        r.scale_viewport_extent(2, 3, 4, 5)
        r.set_map_mode(1)
        r.set_color_adjustment(1, 2, 12000, 11000, 9000, 100, 9000, 10, -20, 30, -40)
        r.set_mapper_flags(1)
        r.escape(15, b"note\0")  # MFCOMMENT
        r.escape(8)  # QUERYESCSUPPORT
        r.begin_path()
        r.rectangle(10, 10, 40, 30)
        r.end_path()
        r.stroke_and_fill_path()
        play_wmf(WmfMetafile.from_bytes(LEGACY_BLITS), r, strict=True)
        # PlayMetaFile ends by restoring the DC's selections and clip.
        r.select_object(r.get_stock_object(7))  # BLACK_PEN
        r.select_object(r.get_stock_object(0))  # WHITE_BRUSH
        r.select_palette(r.get_stock_object(15))  # DEFAULT_PALETTE
        r.select_clip_region(None)

    yield "completion", None, completion

    def legacy_depths(r):
        play_wmf(WmfMetafile.from_bytes(LEGACY_DEPTHS), r, strict=True)
        r.select_object(r.get_stock_object(7))
        r.select_object(r.get_stock_object(0))
        r.select_palette(r.get_stock_object(15))
        r.select_clip_region(None)

    yield "legacy-depths", None, legacy_depths

    def transformed_shapes(m11, m12, m21, m22):
        def draw(r):
            r.set_graphics_mode(2)
            r.set_world_transform(m11, m12, m21, m22, 20.0, 10.0)
            r.rectangle(10, 10, 30, 20)
            r.ellipse(40, 10, 60, 24)
            r.round_rect(10, 30, 30, 44, 6, 4)
            r.arc(40, 30, 60, 44, 60, 37, 40, 30)
            r.chord(10, 50, 30, 64, 30, 57, 10, 50)
            r.pie(40, 50, 60, 64, 60, 57, 40, 50)
            r.polygon(((10, 70), (25, 72), (18, 80)))
            r.polyline(((40, 70), (55, 75), (48, 82)))
            r.move_to(5, 85)
            r.line_to(30, 90)

        return draw

    yield "sheared-shapes", None, transformed_shapes(1.0, 0.0, 0.45, 1.0)
    yield "rotated-shapes", None, transformed_shapes(0.9, 0.4, -0.4, 0.9)

    def compatible_after_world(r):
        r.set_graphics_mode(2)
        r.set_world_transform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        r.set_graphics_mode(1)
        r.rectangle(10, 10, 30, 20)
        r.ellipse(40, 10, 60, 30)
        r.set_graphics_mode(2)
        r.modify_world_transform(1, 0, 0, 1, 0, 0, 1)
        r.set_graphics_mode(1)
        r.rectangle(10, 40, 30, 50)
        r.ellipse(40, 40, 60, 60)

    yield "compatible-after-world", None, compatible_after_world

    def flood_and_comment(r):
        r.flood_fill(10, 10, 0x00FF00)
        r.gdi_comment(b"note\0")

    yield "flood-and-comment", None, flood_and_comment

    shapes = {
        "rectangle": lambda r: r.rectangle(10, 10, 31, 23),
        "ellipse": lambda r: r.ellipse(10, 10, 31, 23),
        "round-rect": lambda r: r.round_rect(10, 10, 31, 23, 6, 4),
        "arc": lambda r: r.arc(10, 10, 31, 23, 31, 16, 10, 10),
        "chord": lambda r: r.chord(10, 10, 31, 23, 31, 23, 10, 10),
        "pie": lambda r: r.pie(10, 10, 31, 23, 31, 23, 10, 10),
    }
    for shape, draw_shape in shapes.items():
        for world in (False, True):

            def draw(r, draw_shape=draw_shape, world=world):
                if world:
                    r.set_graphics_mode(2)
                    r.set_world_transform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                    r.set_graphics_mode(1)
                draw_shape(r)

            yield f"compatible-{shape}{'-after-world' if world else ''}", None, draw

    resets = {
        "set": lambda r: r.set_world_transform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        "modify": lambda r: r.modify_world_transform(1, 0, 0, 1, 0, 0, 1),
        "modify-set": lambda r: (
            r.modify_world_transform(1, 0, 0, 1, 0, 0, 1),
            r.set_world_transform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
        ),
    }
    for shape in ("rectangle", "ellipse"):
        for reset_name, reset in resets.items():

            def draw(r, shape=shapes[shape], reset=reset):
                r.set_graphics_mode(2)
                r.set_world_transform(1.0, 0.0, 0.45, 1.0, 0.0, 0.0)
                reset(r)
                r.set_graphics_mode(1)
                shape(r)

            yield f"compatible-{shape}-after-shear-{reset_name}", None, draw


def degenerate_scenarios():
    """Curved shapes with empty logical boxes: all at once per mode, and each alone rotated."""
    boxes = {"w0": (20, 10, 20, 40), "h0": (10, 20, 40, 20), "both0": (20, 20, 20, 20), "w1": (20, 10, 21, 40)}
    modes = {"compatible": None, "identity": (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), "scaled": (1.5, 0.0, 0.0, 0.5, 0.0, 10.0)}

    def shape(r, call, box):
        if call == "round_rect":
            r.round_rect(*box, 8, 8)
        elif call == "ellipse":
            r.ellipse(*box)
        elif call == "angle_arc":
            r.angle_arc(box[0], box[1], 0, 30.0, 120.0)
        else:
            getattr(r, call)(*box, 50, 5, 5, 50)

    def degenerate(transform):
        def draw(r):
            if transform is not None:
                r.set_graphics_mode(2)
                r.set_world_transform(*transform)
            for box in boxes.values():
                for call in ("arc", "chord", "pie", "arc_to", "round_rect", "ellipse", "angle_arc"):
                    shape(r, call, box)

        return draw

    for mode, transform in modes.items():
        yield f"degenerate-shapes-{mode}", None, degenerate(transform)

    def rotated(call, box):
        def draw(r):
            r.set_graphics_mode(2)
            r.set_world_transform(0.866, 0.5, -0.5, 0.866, 20.0, 0.0)
            shape(r, call, box)

        return draw

    yield "degenerate-shapes-rotated", None, degenerate((0.866, 0.5, -0.5, 0.866, 20.0, 0.0))
    for box_name, box in boxes.items():
        for call in ("arc", "chord", "pie", "arc_to", "round_rect", "ellipse", "angle_arc"):
            yield f"degenerate-rotated-{box_name}-{call}", None, rotated(call, box)

    def clip(widen):
        def draw(r):
            if widen:
                r.select_object(r.ext_create_pen(0x10000, 6, 0))
            r.begin_path()
            r.move_to(5, 5)
            r.poly_draw(((30, 5), (40, 20), (10, 30)), bytes((2, 4, 3)))  # fails natively
            r.line_to(50, 10)
            r.ellipse(10, 20, 40, 50)
            r.end_path()
            if widen:
                r.widen_path()
            r.select_clip_path(1 if widen else 5)
            r.rectangle(0, 0, 60, 60)

        return draw

    yield "invalid-polydraw-clip-path", None, clip(False)
    yield "invalid-polydraw-widened-clip-path", None, clip(True)


def position_scenarios():
    """The current position across transform changes, and paths after a failed PolyDraw."""
    rotate, shift, scale = (
        (0.866, 0.5, -0.5, 0.866, 20.0, 0.0),
        (1.0, 0.0, 0.0, 1.0, 7.0, 3.0),
        (2.0, 0.0, 0.0, 1.5, 0.0, 0.0),
    )
    arc_to = ("arc_to", (20, 20, 40, 34, 40, 27, 20, 20))
    draws = {
        "line_to": ("line_to", (40, 30)),
        "arc_to": arc_to,
        "angle_arc": ("angle_arc", (30, 30, 8, 30.0, 120.0)),
        "polyline_to": ("polyline_to", (((40, 30), (30, 40)),)),
    }

    def steps(sequence):
        def draw(r):
            r.set_graphics_mode(2)
            for step in sequence:
                if len(step) == 6:
                    r.set_world_transform(*step)
                else:
                    getattr(r, step[0])(*step[1])

        return draw

    for start in ("initial", "moved"):
        for transform_name, transform in (("rotate", rotate), ("shift", shift), ("scale", scale)):
            for name, call in draws.items():
                moves = [("move_to", (10, 12))] if start == "moved" else []
                yield f"position-{start}-{transform_name}-{name}", None, steps([*moves, transform, call])
    rectangle = ("rectangle", (30, 30, 40, 40))
    for name, sequence in {
        "move-rectangle-transform-arcto": [("move_to", (10, 12)), rectangle, rotate, arc_to],
        "rectangle-transform-arcto": [rectangle, rotate, arc_to],
        "transform-rectangle-arcto": [rotate, rectangle, arc_to],
        "transform-transform-arcto": [shift, rotate, arc_to],
        "move-line-transform-arcto": [("move_to", (10, 12)), ("line_to", (15, 15)), rotate, arc_to],
        "line-transform-arcto": [("line_to", (30, 30)), rotate, arc_to],
        "anglearc-transform-arcto": [("angle_arc", (30, 30, 8, 30.0, 120.0)), rotate, arc_to],
        "arcto-transform-arcto": [arc_to, rotate, arc_to],
        "arc-transform-arcto": [("arc", (20, 20, 40, 34, 40, 27, 20, 20)), rotate, arc_to],
        "move-transform-lineto": [("move_to", (10, 12)), rectangle, rotate, ("line_to", (40, 30))],
    }.items():
        yield f"sequence-{name}", None, steps(sequence)

    def path(types, tail):
        def draw(r):
            r.begin_path()
            r.move_to(5, 5)
            r.poly_draw(((30, 5), (40, 20), (10, 30)), bytes(types))
            if tail != "alone":
                r.line_to(50, 10)
            if tail == "line-ellipse":
                r.ellipse(10, 20, 40, 50)
            r.end_path()

        return draw

    for name, types in {"lone-bezier": (2, 4, 3), "undefined": (2, 2, 9), "short-bezier": (2, 4, 4)}.items():
        for tail in ("alone", "line", "line-ellipse"):
            yield f"polydraw-path-{name}-{tail}", None, path(types, tail)

    def clip(build):
        def draw(r):
            r.begin_path()
            r.move_to(5, 5)
            build(r)
            r.ellipse(10, 20, 40, 50)
            r.end_path()
            r.select_clip_path(5)
            r.rectangle(0, 0, 60, 60)

        return draw

    def failed(r):
        r.poly_draw(((30, 5), (40, 20), (10, 30)), bytes((2, 4, 3)))
        r.line_to(50, 10)

    def rebuilt(r):
        r.line_to(30, 5)
        r.move_to(5, 5)
        r.line_to(50, 10)

    yield "clip-failed-polydraw", None, clip(failed)
    yield "clip-rebuilt-path", None, clip(rebuilt)
    yield "clip-line", None, clip(lambda r: r.line_to(50, 10))
    yield "clip-ellipse-only", None, clip(lambda r: None)


def zero_width_pen_scenarios():
    """Zero-width geometric pens: solid ones reach a pixel, dashed ones fail to create."""
    for style in (0x10000, 0x10001, 0x12200):

        def draw(r, style=style):
            r.select_object(r.ext_create_pen(style, 0, 0x80))
            r.move_to(4, 4)
            r.line_to(59, 20)

        yield f"zero-width-pen-{style:#x}", None, draw


def stale_path_scenarios():
    """WidenPath and SelectClipPath where no path is open, or after drawing consumed it."""

    def rectangle_path(r):
        r.begin_path()
        r.rectangle(10, 10, 40, 40)
        r.end_path()

    def without_path(r):
        r.widen_path()
        r.select_clip_path(1)
        r.rectangle(0, 0, 60, 60)

    def twice(r):
        rectangle_path(r)
        r.widen_path()
        r.select_clip_path(1)
        r.select_clip_path(3)
        r.rectangle(0, 0, 60, 60)

    def after_select(r):
        rectangle_path(r)
        r.select_clip_path(1)
        r.widen_path()
        r.select_clip_path(3)
        r.rectangle(0, 0, 60, 60)

    def after_fill(r):
        rectangle_path(r)
        r.fill_path()
        r.widen_path()
        r.select_clip_path(1)
        r.rectangle(0, 0, 60, 60)

    yield "clip-path-widen-without-path", None, without_path
    yield "clip-path-widen-twice", None, twice
    yield "clip-path-widen-after-select", None, after_select
    yield "clip-path-after-fill", None, after_fill


def core_dib(depth, colors, bits):
    """A 2x2 packed DIB with a BITMAPCOREHEADER and an RGBTRIPLE colour table."""
    table = b"".join(bytes((blue, green, red)) for red, green, blue in colors)
    return BitmapData("dib", struct.pack("<IHHHH", 12, 2, 2, 1, depth) + table + bits)


def null_object_scenarios():
    """Objects whose creation may fail, and failed objects given to drawing calls."""

    def core_dib_patterns(r):
        # Patterns from core-header DIBs are created, their headers converted.
        r.select_object(r.create_brush(0, 0x0000FF, 0))
        mono = core_dib(1, ((0, 0, 0), (255, 255, 255)), bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0)))
        rgb = core_dib(24, (), bytes((0, 0, 255, 0, 255, 0, 0, 0, 255, 0, 0, 255, 255, 255, 0, 0)))
        for index, bitmap in enumerate((mono, rgb)):
            r.select_object(r.create_dib_pattern_brush(5, 0, bitmap))
            r.rectangle(10 + 30 * index, 10, 30 + 30 * index, 30)
        r.select_object(r.ext_create_pen(0x00010000, 4, 0, brush_style=6, bitmap=mono))
        r.line_to(60, 60)

    def null_objects(r):
        # Region calls given a brush or region whose creation failed record nothing.
        palette = b"".join(struct.pack("<I", value) for value in (0x0000FF, 0x00FF00, 0xFF0000, 0xFFFFFF))
        bits = bytes((4, 1, 4, 2, 0, 0, 8, 3, 0, 0, 2, 0, 0, 2, 2, 1, 0, 0, 0, 1))
        header = struct.pack("<IiiHHIIiiII", 40, 8, 4, 1, 8, 1, len(bits), 0, 0, 4, 0)
        failed = r.create_dib_pattern_brush(5, 0, BitmapData("dib", header + palette + bits))
        region = r.create_region(RegionGeometry(((10, 10, 40, 40),)))
        missing = r.create_region(None)
        black = r.get_stock_object(4)
        r.fill_region(region, failed)
        r.frame_region(region, failed, 2, 3)
        r.fill_region(missing, black)
        r.frame_region(missing, black, 2, 3)
        r.paint_region(missing)
        r.invert_region(missing)
        r.delete_object(failed)
        r.rectangle(0, 0, 60, 60)

    def clip_path_inside_bracket(r):
        # SelectClipPath fails while the path is open and keeps it for RGN_DIFF.
        r.begin_path()
        r.rectangle(10, 10, 40, 40)
        r.select_clip_path(5)
        r.end_path()
        r.select_clip_path(4)
        r.rectangle(0, 0, 60, 60)

    def dib_pattern_markers(r):
        # A 1bpp RGB pattern, from either header, is written with a fresh
        # header and no marker; core 4bpp and DIB_PAL_COLORS ones keep it.
        info = dib(2, 2, 1, bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0)), colors=(0x000000, 0xFFFFFF))
        mono = core_dib(1, ((0, 0, 0), (255, 255, 255)), bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0)))
        colours = tuple((17 * i, 255 - 17 * i, 0) for i in range(16))
        nibbles = core_dib(4, colours, bytes((0x12, 0, 0, 0, 0x34, 0, 0, 0)))
        indices = BitmapData(
            "dib",
            struct.pack("<IHHHH", 12, 2, 2, 1, 1) + struct.pack("<2H", 0, 1) + bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0)),
        )
        rgb = core_dib(24, (), bytes((0, 0, 255, 0, 255, 0, 0, 0, 255, 0, 0, 255, 255, 255, 0, 0)))
        for index, (bitmap, usage) in enumerate(((info, 0), (nibbles, 0), (indices, 1))):
            r.select_object(r.create_dib_pattern_brush(5, usage, bitmap))
            r.rectangle(10 + 20 * index, 10, 25 + 20 * index, 25)
        for index, bitmap in enumerate((info, rgb, mono, mono)):
            r.select_object(r.ext_create_pen(0x00010000, 4, 0, brush_style=6, bitmap=bitmap))
            r.move_to(10 + 15 * index, 40)
            r.line_to(10 + 15 * index, 60)

    def ext_create_pen_outcomes(r):
        # ExtCreatePen fails for all but the last: nothing is recorded for them.
        pens = (
            (0x00000000, 1, 0x0000FF, 2, 1, ()),  # Cosmetic, hatched.
            (0x00000000, 1, 0, 6, 0, (), PACKED),  # Cosmetic, DIB pattern.
            (0x00000006, 1, 0x0000FF, 0, 0, ()),  # Cosmetic, inside frame.
            (0x00010008, 6, 0x0000FF, 0, 0, ()),  # Geometric, alternate.
            (0x00000300, 1, 0x0000FF, 0, 0, ()),  # End cap 3.
            (0x00013000, 6, 0x0000FF, 0, 0, ()),  # Join 3.
            (0x00010000, 6, 0, 3, 0, ()),  # BS_PATTERN without a bitmap.
            (0x00010000, 6, 0, 5, 0, ()),  # BS_DIBPATTERN without one.
            (0x00010000, 6, 0, 4, 0, ()),  # BS_INDEXED.
            (0x00010000, 6, 0, 7, 0, ()),  # BS_PATTERN8X8.
            (0x00000007, 1, 0x0000FF, 0, 0, (0, 3)),  # Cosmetic user style with a zero entry.
            (0x00010007, 6, 0x0000FF, 0, 0, (0, 0)),  # Geometric user style of zeros.
            (0x00010000, 6, 0x0000FF, 0, 0, ()),
        )
        for index, (style, width, color, brush_style, hatch, entries, *bitmap) in enumerate(pens):
            r.select_object(r.ext_create_pen(style, width, color, brush_style, hatch, entries, *bitmap))
            r.move_to(10 + 8 * index, 10)
            r.line_to(10 + 8 * index, 60)

    yield "core-dib-patterns", None, core_dib_patterns
    yield "dib-pattern-markers", None, dib_pattern_markers
    yield "ext-create-pen-outcomes", None, ext_create_pen_outcomes
    yield "null-objects", None, null_objects
    yield "clip-path-inside-bracket", None, clip_path_inside_bracket


def versioned_dib(size, colors, bits):
    """A 2x2 1bpp packed DIB with a BITMAPV4HEADER (108) or BITMAPV5HEADER (124), sRGB."""
    header = struct.pack("<IiiHHIIiiII", size, 2, 2, 1, 1, 0, 0, 0, 0, len(colors), 0)
    header += bytes(16) + struct.pack("<I", 0x73524742) + bytes(48)
    if size == 124:
        header += struct.pack("<4I", 4, 0, 0, 0)
    return BitmapData("dib", header + b"".join(struct.pack("<I", color) for color in colors) + bits)


def recorder_gap_scenarios():
    """Text in a path, path state across SaveDC, and DIB pattern and brush edges."""

    def text_path(mode):
        # Text adds no glyph outlines to a recording DC's path: transparent
        # text leaves it empty, so SelectClipPath fails; opaque text adds its
        # background cell.
        def draw(r):
            text_font(r, -20)
            r.set_background_mode(mode)
            r.begin_path()
            r.text_out(10, 10, b"AB")
            r.end_path()
            r.select_clip_path(5)
            r.rectangle(0, 0, 100, 100)

        return draw

    yield "text-path-transparent", None, text_path(1)
    yield "text-path-opaque", None, text_path(2)

    def text_path_rectangle(r):
        # The ETO_OPAQUE rectangle joins the path; nothing is painted.
        text_font(r, -20)
        r.set_background_mode(1)
        r.begin_path()
        r.ext_text_out(10, 10, "A", 2, (60, 60, 90, 80))
        r.end_path()
        r.select_clip_path(5)
        r.rectangle(0, 0, 50, 50)

    yield "text-path-rectangle", None, text_path_rectangle

    def text_path_scaled(r):
        r.set_map_mode(8)
        r.set_window_extent(400, 400)
        r.set_viewport_extent(100, 100)
        text_font(r, -80)
        r.set_background_mode(1)
        r.set_text_alignment(24)
        r.begin_path()
        r.ext_text_out(42, 82, "A")
        r.ext_text_out(163, 83, "A")
        r.end_path()
        r.select_clip_path(5)
        r.rectangle(0, 0, 400, 400)

    yield "text-path-scaled", None, text_path_scaled

    # SaveDC saves the path, open or closed, and RestoreDC brings it back.
    def path_restore_closed(r):
        r.begin_path()
        r.rectangle(10, 10, 40, 40)
        r.end_path()
        r.save_dc()
        r.select_clip_path(5)
        r.restore_dc(-1)
        r.select_clip_path(5)
        r.rectangle(0, 0, 100, 100)

    def path_restore_before_begin(r):
        r.save_dc()
        r.begin_path()
        r.rectangle(10, 10, 40, 40)
        r.end_path()
        r.restore_dc(-1)
        r.select_clip_path(5)
        r.rectangle(0, 0, 100, 100)

    def path_restore_open(r):
        r.save_dc()
        r.begin_path()
        r.rectangle(10, 10, 40, 40)
        r.restore_dc(-1)
        r.rectangle(50, 50, 70, 70)
        r.end_path()
        r.select_clip_path(5)
        r.rectangle(0, 0, 100, 100)

    def path_restore_into_open(r):
        r.begin_path()
        r.rectangle(10, 10, 40, 40)
        r.save_dc()
        r.ellipse(50, 50, 80, 80)
        r.restore_dc(-1)
        r.end_path()
        r.select_clip_path(5)
        r.rectangle(0, 0, 100, 100)

    def path_restore_widened(r):
        r.select_object(r.create_pen(0, 10, 0))
        r.begin_path()
        r.rectangle(20, 20, 40, 40)
        r.end_path()
        r.save_dc()
        r.widen_path()
        r.restore_dc(-1)
        r.select_clip_path(5)
        r.select_object(r.get_stock_object(7))
        r.rectangle(0, 0, 100, 100)

    yield "path-restore-closed", None, path_restore_closed
    yield "path-restore-before-begin", None, path_restore_before_begin
    yield "path-restore-open", None, path_restore_open
    yield "path-restore-into-open", None, path_restore_into_open
    yield "path-restore-widened", None, path_restore_widened

    def mono_pattern_variants(r):
        # Every 1bpp RGB pattern gets a fresh BITMAPINFOHEADER; only a black
        # and white one, in either order, goes without the marker.
        bits = bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0))
        bitmaps = (
            dib(2, 2, 1, bits, colors=(0x0000FF, 0x00FF00)),
            dib(2, 2, 1, bits, colors=(0xFFFFFF, 0x000000)),
            dib(2, 2, 1, bits, colors=(0x0000FF,)),
            core_dib(1, ((255, 0, 0), (0, 0, 255)), bits),
            versioned_dib(108, (0x000000, 0xFFFFFF), bits),
            versioned_dib(124, (0x000000, 0xFFFFFF), bits),
            versioned_dib(108, (0x0000FF, 0x00FF00), bits),
        )
        for index, bitmap in enumerate(bitmaps):
            r.select_object(r.create_dib_pattern_brush(5, 0, bitmap))
            r.rectangle(5 + 12 * index, 5, 15 + 12 * index, 15)
        for index, bitmap in enumerate((bitmaps[0], bitmaps[5])):
            r.select_object(r.ext_create_pen(0x00010000, 4, 0, brush_style=6, bitmap=bitmap))
            r.move_to(10 + 15 * index, 40)
            r.line_to(10 + 15 * index, 60)

    yield "mono-pattern-variants", None, mono_pattern_variants

    def pal_indices_patterns(r):
        # DIB_PAL_INDICES patterns keep their header, without a colour table.
        bits = bytes((0x12, 0x34, 0, 0, 0x56, 0x78, 0, 0))
        bitmaps = {depth: dib(2, 2, depth, bits if depth < 24 else bytes(range(16))) for depth in (1, 4, 8, 24)}
        r.select_object(r.create_brush(0, 0x0000FF, 0))
        for index, depth in enumerate((1, 4, 8, 24)):
            r.select_object(r.create_dib_pattern_brush(5, 2, bitmaps[depth]))
            r.rectangle(5 + 15 * index, 5, 15 + 15 * index, 15)
        for index, depth in enumerate((1, 8, 24)):
            r.select_object(r.ext_create_pen(0x00010000, 4, 2, brush_style=6, bitmap=bitmaps[depth]))
            r.move_to(10 + 15 * index, 40)
            r.line_to(10 + 15 * index, 60)

    yield "pal-indices-patterns", None, pal_indices_patterns

    def brush_styles(r):
        # Only the hatches GDI has are created; its internal ones are solid.
        r.select_object(r.create_brush(0, 0x0000FF, 0))
        brushes = ((3, 0), (4, 0), (5, 0), (7, 0), (8, 0), (9, 0), (10, 0), (0xFFFF, 0))
        brushes += ((2, 6), (2, 8), (2, 11), (2, 12), (2, 0xFFFF))
        for index, (style, hatch) in enumerate(brushes):
            r.select_object(r.create_brush(style, 0x00FF00, hatch))
            r.rectangle(5 + 8 * index, 5, 12 + 8 * index, 30)

    yield "brush-styles", None, brush_styles


def inferred_recorder_scenarios():
    """Recorder cases first inferred without a probe."""

    def mono_pattern_uniform(r):
        # A table of black and black, or white and white, goes without the marker too.
        bits = bytes((0x40, 0, 0, 0, 0x80, 0, 0, 0))
        bitmaps = [dib(2, 2, 1, bits, colors=colors) for colors in ((0, 0), (0xFFFFFF, 0xFFFFFF))]
        for index, bitmap in enumerate(bitmaps):
            r.select_object(r.create_dib_pattern_brush(5, 0, bitmap))
            r.rectangle(5 + 12 * index, 5, 15 + 12 * index, 15)
        for index, bitmap in enumerate(bitmaps):
            r.select_object(r.ext_create_pen(0x00010000, 4, 0, brush_style=6, bitmap=bitmap))
            r.move_to(10 + 15 * index, 40)
            r.line_to(10 + 15 * index, 60)

    yield "mono-pattern-uniform", None, mono_pattern_uniform

    def text_path_fill(mode, options=0):
        # FillPath's bounds are those of what text added to the path.
        def draw(r):
            text_font(r, -20)
            r.set_background_mode(mode)
            r.begin_path()
            r.ext_text_out(10, 10, "AB", options, (60, 60, 90, 80) if options else None)
            r.end_path()
            r.fill_path()

        return draw

    yield "text-path-fill-transparent", None, text_path_fill(1)
    yield "text-path-fill-opaque", None, text_path_fill(2)
    yield "text-path-fill-rectangle", None, text_path_fill(1, 2)

    def text_path_empty(mode, finish):
        # An empty string with ETO_OPAQUE in a path.
        def draw(r):
            text_font(r, -20)
            r.set_background_mode(mode)
            r.begin_path()
            r.ext_text_out(10, 10, "", 2, (20, 20, 50, 40))
            r.end_path()
            if finish == "clip":
                r.select_clip_path(5)
                r.rectangle(0, 0, 100, 100)
            else:
                r.fill_path()

        return draw

    yield "text-path-empty-transparent", None, text_path_empty(1, "clip")
    yield "text-path-empty-opaque", None, text_path_empty(2, "clip")
    yield "text-path-empty-fill", None, text_path_empty(1, "fill")


def state_scenarios():
    """What SaveDC keeps, transforms that cannot be inverted, sweeps past a turn, and DIBs of palette indices."""

    def wide_pen(r):
        r.select_object(r.create_pen(0, 10, 0))

    def saved_fill_mode(r):
        r.set_polygon_fill_mode(1)
        r.save_dc()
        r.set_polygon_fill_mode(2)
        r.restore_dc(-1)
        r.begin_path()
        r.polygon(((20, 20), (50, 20), (50, 50), (20, 50)))
        for _ in range(2):  # Alternate fill leaves nothing of a figure drawn twice.
            r.polygon(((5, 25), (15, 25), (15, 45), (5, 45)))
        r.end_path()
        r.select_clip_path(5)
        r.rectangle(0, 0, 100, 100)

    yield "saved-fill-mode", None, saved_fill_mode

    def clip_path(*build):
        def draw(r):
            r.intersect_clip_rect(5, 5, 90, 90)
            r.begin_path()
            for step in build:
                step(r)
            r.end_path()
            r.select_clip_path(5)
            r.rectangle(0, 0, 100, 100)

        return draw

    def box(r):
        r.polygon(((20, 20), (50, 20), (50, 50), (20, 50)))

    yield "clip-path-move-only", None, clip_path(lambda r: r.move_to(30, 30))
    yield "clip-path-move-last", None, clip_path(box, lambda r: r.move_to(70, 70))
    yield "clip-path-empty-rectangle", None, clip_path(lambda r: r.rectangle(20, 20, 20, 60))
    yield "clip-path-empty-ellipse", None, clip_path(lambda r: r.ellipse(20, 20, 20, 60))
    yield "clip-path-empty-arc-to", None, clip_path(lambda r: r.arc_to(20, 20, 20, 60, 20, 30, 20, 40))
    yield (
        "clip-path-lines-elsewhere",
        None,
        clip_path(
            lambda r: r.move_to(60, 60),
            lambda r: r.polyline(((10, 10), (40, 10))),
            lambda r: r.line_to(40, 40),
            lambda r: r.line_to(70, 20),
        ),
    )

    def saved_arc_direction(outside, inside, drawn):
        def draw(r):
            r.set_arc_direction(outside)
            if drawn:
                r.arc(10, 10, 50, 40, 50, 25, 10, 25)
            r.save_dc()
            r.set_arc_direction(inside)
            r.arc(20, 20, 60, 50, 60, 35, 20, 35)
            r.restore_dc(-1)
            r.arc(30, 30, 70, 60, 70, 45, 30, 45)

        return draw

    yield "saved-arc-direction-drawn", None, saved_arc_direction(2, 1, True)
    yield "saved-arc-direction-inside", None, saved_arc_direction(1, 2, False)
    yield "saved-arc-direction-before", None, saved_arc_direction(2, 2, False)

    def singular_transform(*matrix):
        def draw(r):
            r.set_graphics_mode(2)
            r.set_world_transform(*matrix)
            wide_pen(r)
            r.arc_to(10, 10, 50, 40, 50, 25, 10, 25)
            r.line_to(60, 70)
            r.rectangle(5, 5, 20, 20)

        return draw

    yield "singular-zero", None, singular_transform(0, 0, 0, 0, 0, 0)
    yield "singular-line", None, singular_transform(1, 2, 2, 4, 3, 5)

    def angle_arcs(mode, *sweeps):
        def draw(r):
            r.set_graphics_mode(mode)
            wide_pen(r)
            r.move_to(60, 60)
            for start, sweep in sweeps:
                r.angle_arc(60, 60, 41, start, sweep)
                r.line_to(60, 60)

        return draw

    yield "angle-arc-past-turns", None, angle_arcs(1, (10, 400), (30, -400), (10, 720), (200, 1000), (4000, 50))
    yield (
        "angle-arc-past-turns-advanced",
        None,
        angle_arcs(2, (10, 400), (30, -400), (10, 720), (200, 1000), (4000, 50)),
    )

    def angle_arc_radius(r):
        wide_pen(r)
        r.angle_arc(60, 60, -1, 10, 100)
        r.line_to(20, 20)

    yield "angle-arc-negative-radius", None, angle_arc_radius

    def palette_dib(r):
        entries = tuple((40 * index, 255 - 40 * index, 128, 0) for index in range(4))
        r.select_palette(r.create_palette(PaletteEntries(entries)))
        header = struct.pack("<IiiHHIIiiII", 40, 8, 8, 1, 8, 0, 0, 0, 0, 0, 0)
        table = struct.pack("<256H", *(index % 4 for index in range(256)))
        source = BitmapData("dib", header + table + bytes((x + y) % 4 for y in range(8) for x in range(8)))
        r.stretch_dib(10, 10, 16, 16, 0, 0, 8, 8, 0xCC0020, 1, source)
        r.set_dib_to_device(40, 10, 8, 8, 0, 0, 0, 8, 1, source)

    yield "palette-index-dib", None, palette_dib

    def clipped_dib(r):
        r.intersect_clip_rect(15, 15, 30, 30)
        source = dib(4, 3, 32, bytes(range(48)))
        r.stretch_dib(10, 10, 12, 9, 0, 0, 4, 3, 0xCC0020, 0, source)
        r.stretch_dib(50, 50, 12, 9, 0, 0, 4, 3, 0xCC0020, 0, source)

    yield "clipped-dib", None, clipped_dib

    def unaligned_dib(source, usage):
        def draw(r):
            r.stretch_dib(10, 10, 8, 8, 0, 0, 2, 2, 0xCC0020, usage, source)
            r.set_dib_to_device(40, 10, 2, 2, 0, 0, 0, 2, usage, source)

        return draw

    core = struct.pack("<IHHHH", 12, 2, 2, 1, 1) + bytes((0, 0, 255, 255, 0, 0)) + b"\x40\0\0\0\x80\0\0\0"
    indices = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 8, 0, 0, 0, 0, 3, 0) + struct.pack("<3H", 1, 2, 3)
    indices = BitmapData("dib", indices + b"\0\1\0\0\2\1\0\0")
    compressed = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 8, 1, 10, 0, 0, 3, 0) + bytes(range(12))
    compressed += b"\2\1\0\0\2\2\0\0\0\1"
    # Windows does not clear the bytes that fill up a DWORD. In these recordings they happen to be zero.
    yield "unaligned-dib-core", None, unaligned_dib(BitmapData("dib", core), 0)
    yield "unaligned-dib-indices", None, unaligned_dib(indices, 1)
    yield "unaligned-dib-compressed", None, unaligned_dib(BitmapData("dib", compressed), 0)

    def unaligned_patterns(r):
        r.select_object(r.create_dib_pattern_brush(5, 1, indices))
        r.rectangle(10, 10, 30, 30)
        r.select_object(r.ext_create_pen(0x00010000, 4, 1, 6, 0, (), indices))
        r.line_to(60, 60)

    yield "unaligned-dib-patterns", None, unaligned_patterns

    def short_tables(usage, pen):
        def draw(r):
            for depth, used in ((8, 3), (4, 3), (1, 1)):
                header = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, depth, 0, 0, 0, 0, used, 0)
                table = struct.pack("<4H", 1, 2, 3, 0)[: 2 * used] if usage else bytes(range(16, 16 + 4 * used))
                source = BitmapData("dib", header + table + b"\x10\0\0\0\x01\0\0\0")
                if pen:
                    r.select_object(r.ext_create_pen(0x00010000, 4, usage, 6, 0, (), source))
                else:
                    r.select_object(r.create_dib_pattern_brush(5, usage, source))
                r.rectangle(10, 10, 30, 30)

        return draw

    for usage in range(2):
        yield f"short-table-brushes-{usage}", None, short_tables(usage, False)
        yield f"short-table-pens-{usage}", None, short_tables(usage, True)

    def turned_arc(mode, mirrored, shape):
        def draw(r):
            r.set_graphics_mode(mode)
            if mirrored:
                r.set_map_mode(8)
                r.set_window_extent(100, 100)
                r.set_viewport_extent(100, -100)
                r.set_viewport_origin(0, 100)
            r.set_arc_direction(2)
            getattr(r, shape)(10, 20, 70, 60, 68, 22, 60, 58)

        return draw

    for name, mode in (("compatible", 1), ("advanced", 2)):
        for page, mirrored in (("plain", False), ("mirrored", True)):
            yield f"clockwise-arc-{name}-{page}", None, turned_arc(mode, mirrored, "arc")
            yield f"clockwise-pie-{name}-{page}", None, turned_arc(mode, mirrored, "pie")

    def mirrored_shapes(viewport, direction):
        def draw(r):
            r.set_map_mode(8)
            r.set_window_extent(200, 100)
            r.set_viewport_extent(*viewport)
            r.set_viewport_origin(128 if viewport[0] < 0 else 0, 128 if viewport[1] < 0 else 0)
            r.set_arc_direction(direction)
            for box in ((10, 20, 71, 61), (71, 61, 10, 20), (10, 61, 71, 20)):
                r.rectangle(*box)
                r.ellipse(*box)
                r.round_rect(*box, 11, 7)
                r.move_to(5, 7)
                for shape in ("arc", "chord", "pie", "arc_to"):
                    getattr(r, shape)(*box, 68, 22, 60, 58)
                r.angle_arc(40, 40, 21, 20, 70)

        return draw

    for name, viewport in (("down", (200, -100)), ("across", (-200, 100)), ("both", (-300, -50))):
        for direction in (1, 2):
            yield f"mirrored-shapes-{name}-{direction}", None, mirrored_shapes(viewport, direction)

    for direction in (1, 2):
        for name in ("arc", "pie", "arc-to"):

            def one_shape(r, name=name, direction=direction):
                r.set_map_mode(2)
                r.set_window_origin(0, 300)
                r.set_arc_direction(direction)
                r.move_to(10, 290)
                getattr(r, name.replace("-", "_"))(30, 250, 230, 90, 220, 240, 180, 100)

            yield f"lometric-{name}-{direction}", None, one_shape

    def wide_lines(*world, mode=2):
        def draw(r):
            r.set_graphics_mode(mode)
            if mode == 2:
                r.set_world_transform(*world)
            else:
                r.set_map_mode(8)
                r.set_window_extent(4, 7)
                r.set_viewport_extent(5, 9)
            r.select_object(r.create_pen(0, 7, 0))
            r.move_to(11, 13)
            r.line_to(35, 22)
            r.polyline(((13, 17), (41, 39)))
            r.polygon(((13, 17), (41, 39), (21, 47)))
            r.poly_polygon((((13, 17), (41, 39), (21, 47)), ((3, 5), (7, 9), (15, 3))))
            r.poly_bezier(((13, 17), (41, 39), (21, 47), (33, 27)))
            r.polyline_to(((23, 37), (11, 9)))
            r.poly_bezier_to(((13, 17), (41, 39), (21, 47)))

        return draw

    yield "wide-lines-scaled", None, wide_lines(1.3, 0, 0, 0.7, 0.4, 0.3)
    yield "wide-lines-turned", None, wide_lines(0.8, 0.6, -0.5, 0.9, 40, 0.3)
    yield "wide-lines-compatible", None, wide_lines(mode=1)

    def turned_page(width, step):
        def draw(r):
            r.set_map_mode(8)
            r.set_window_extent(100, 100)
            r.set_viewport_extent(200, 50)
            r.set_graphics_mode(2)
            r.set_world_transform(0.75, 0.5, -0.5, 0.75, 10, 5)
            r.select_object(r.create_pen(0, width, 0))
            r.move_to(20, 30)
            step(r)

        return draw

    for width in (1, 10):
        yield f"turned-page-line-{width}", None, turned_page(width, lambda r: r.polyline(((20, 30), (60, 70))))
        yield (
            f"turned-page-arc-{width}",
            None,
            turned_page(width, lambda r: r.arc_to(10, 10, 50, 40, 50, 25, 10, 25)),
        )


BOUNDS_CASES = runpy.run_path(str(Path(__file__).resolve().parents[3] / "scripts/recorded_bounds_cases.py"))


def recorded_bounds_scenarios():
    """What a call's bounds take from the DC's state, and the clip box of paths whose figures cancel out."""

    def text(r, x, y):
        text_font(r)
        r.ext_text_out(x, y, "AB")

    def advance(r, x, y, *advances):
        text_font(r)
        r.set_background_mode(1)
        r.ext_text_out(x, y, " " * len(advances), advances=advances)

    def pairs(values):
        return tuple(zip(values[::2], values[1::2], strict=True))

    def transfers(r):
        for name, _, draw in (*scenarios(), *more_scenarios()):
            if name in ("transfers", "transfers-all"):
                draw(r)

    def region(name, *arguments):
        def call(r, *rectangle):
            brush = () if name in ("paint_region", "invert_region") else (r.get_stock_object(4),)
            getattr(r, name)(r.create_region(RegionGeometry((rectangle,))), *brush, *arguments)

        return call

    calls = {
        "pen": lambda r, width: r.select_object(r.create_pen(0, width, 0xFF)),
        "inside_pen": lambda r, width: r.select_object(r.create_pen(6, width, 0xFF)),
        "poly_draw": lambda r, kinds, *values: r.poly_draw(pairs(values), bytes(map(int, str(kinds)))),
        "polyline_to": lambda r, *values: r.polyline_to(pairs(values)),
        "advance": advance,
        "no_pen": lambda r: r.select_object(r.get_stock_object(8)),
        "text": text,
        "transfers": transfers,
        "fill_region": region("fill_region"),
        "frame_region": region("frame_region", 2, 1),
        "paint_region": region("paint_region"),
        "invert_region": region("invert_region"),
        "select_clip_rectangle": lambda r, *box: r.select_clip_region(r.create_region(RegionGeometry((box,)))),
    }

    def position(words):
        def draw(r):
            for word in words.split():
                for name, *arguments in BOUNDS_CASES["STEPS"][word]:
                    (calls.get(name) or getattr(Recorder, name))(r, *arguments)

        return draw

    def clip_path(case):
        fill, combine, figures = case.split(maxsplit=2)

        def draw(r):
            r.set_graphics_mode(2)
            r.set_polygon_fill_mode(int(fill))
            r.intersect_clip_rect(2, 2, 120, 120)
            r.set_world_transform(1 / 16, 0, 0, 1 / 16, 0, 0)
            r.begin_path()
            for figure in figures.split(" / "):
                r.polygon([tuple(map(int, point.split(","))) for point in figure.split()])
            r.end_path()
            r.select_clip_path(int(combine))
            r.set_world_transform(1, 0, 0, 1, 0, 0)
            r.rectangle(0, 0, 125, 125)

        return draw

    for words in BOUNDS_CASES["POSITIONS"]:
        yield words, None, position(words)
    for case in BOUNDS_CASES["CLIP_PATHS"]:
        yield f"clip path {case}", None, clip_path(case)


SCENARIOS = [
    *scenarios(),
    *more_scenarios(),
    *gap_scenarios(),
    *text_scenarios(),
    *completion_scenarios(),
    *degenerate_scenarios(),
    *position_scenarios(),
    *zero_width_pen_scenarios(),
    *stale_path_scenarios(),
    *null_object_scenarios(),
    *recorder_gap_scenarios(),
    *inferred_recorder_scenarios(),
    *state_scenarios(),
    *recorded_bounds_scenarios(),
]


@pytest.mark.parametrize(("name", "frame", "draw"), SCENARIOS, ids=[name for name, _, _ in SCENARIOS])
def test_recordings_match_native_bytes(name, frame, draw):
    recorder = Recorder(fonts=FONTS)
    draw(recorder)
    assert recorder.to_bytes(frame=frame).hex() == defined_bytes(bytes.fromhex(NATIVE[name])).hex()


def defined_bytes(data: bytes) -> bytes:
    """Zero what GDI leaves uninitialized.

    That is the padding after an odd-length text string, and the style entry
    an extended pen without a user style carries: two recordings of the same
    DIB pattern pen held 0 and 1 there.
    """
    data = bytearray(data)
    position = 0
    while position < len(data):
        kind, size = struct.unpack_from("<II", data, position)
        if kind == 84:  # EMR_EXTTEXTOUTW
            chars, offset = struct.unpack_from("<II", data, position + 44)
            if chars % 2:
                start = position + offset + 2 * chars
                data[start : start + 2] = bytes(2)
        elif kind == 95 and not struct.unpack_from("<I", data, position + 48)[0]:  # EMR_EXTCREATEPEN
            data[position + 52 : position + 56] = bytes(4)
        position += size
    return bytes(data)


def without_frame(data: bytes) -> bytes:
    """A recording with zeros for the picture frame of its header."""
    return data[:24] + bytes(16) + data[40:]


def test_every_native_recording_has_a_scenario():
    assert {name for name, _, _ in SCENARIOS} == set(NATIVE)


@pytest.mark.parametrize(
    "options, size",
    [
        ({}, (270933, 203200)),
        ({"device": ReferenceDevice((800, 600), (200, 150), None)}, (200000, 150000)),
        ({"device": ReferenceDevice((800, 600), (200, 150), None, (200100, 150200))}, (200100, 150200)),
    ],
)
def test_the_size_in_the_header_is_that_of_the_device(options, size):
    assert Recorder(**options).metafile().header.micrometres == size


def test_restore_dc_brings_back_the_palette_to_edit():
    recorder = Recorder()
    first, second = (recorder.create_palette(PaletteEntries(((level, 0, 0, 0),))) for level in (1, 2))
    recorder.select_palette(first)
    recorder.save_dc()
    recorder.select_palette(second)
    recorder.restore_dc(-1)
    recorder.set_palette_entries(PaletteUpdate(0, ((3, 0, 0, 0),)))
    created, *_, edited = recorder.records
    assert edited.object_index == created.object_index


def test_a_black_and_white_dib_of_a_wmf_takes_the_colours_of_the_palette():
    """Those that its entries have at that time, for a reader that knows only the table of the bitmap."""
    drawing, expected = WmfRecorder(), []

    def blit(text, background):
        bitmap = encode_dib(8, 8, [0, 1] * 32, depth=1, colors=((0, 0, 0), (255, 255, 255)))
        drawing.dib_bit_blt(0, 0, 8, 8, 0, 0, 0xCC0020, bitmap)
        expected.append(bytes((0, 0, text, 0, 0, 0, background, 0)))

    first, second = (
        drawing.create_palette(PaletteEntries(((red, 0, 0, 0), (red + 1, 0, 0, 0), (red + 2, 0, 0, 1))))
        for red in (10, 20)
    )
    drawing.set_text_color(0x01000001)
    drawing.set_background_color(0x01000002)
    drawing.select_palette(first)
    blit(11, 12)
    drawing.save_dc()
    drawing.set_palette_entries(PaletteUpdate(1, ((31, 0, 0, 0),)))
    blit(31, 12)
    drawing.animate_palette(PaletteUpdate(1, ((41, 0, 0, 0), (42, 0, 0, 1))))  # Only a reserved entry changes.
    blit(31, 42)
    drawing.select_palette(second)
    blit(21, 22)
    drawing.restore_dc(-1)
    blit(31, 42)
    drawing.resize_palette(2)
    blit(31, 10)  # The first entry stands for one that isn't there.
    recorder = Recorder()
    play(WmfMetafile.from_bytes(drawing.to_bytes()), recorder)
    metafile = Metafile.from_bytes(recorder.to_bytes())
    assert [record.bitmap_info[40:] for record in metafile.records if hasattr(record, "bitmap_info")] == expected


@pytest.mark.parametrize("text, records", [(b"", 1), ("", 2)])
def test_an_empty_opaque_text_is_recorded_once_if_it_is_of_bytes(text, records):
    recorder = Recorder()
    recorder.set_background_color(0x3060C0)
    recorder.ext_text_out(4, 4, text, 2, (2, 3, 20, 15))
    texts = [record for record in recorder.records if type(record).__name__ == "ExtTextOutW"]
    assert len(texts) == records
    live, played = RasterContext(32, 24), RasterContext(32, 24)
    live.set_background_color(0x3060C0)
    live.ext_text_out(4, 4, text, 2, (2, 3, 20, 15))
    play(Metafile.from_bytes(recorder.to_bytes(frame=(0, 0, 3388, 3383))), played, rect=(0, 0, 128, 128))
    assert played.image.tobytes() == live.image.tobytes()
    assert len(live.image.getcolors()) == 2


def test_recordings_play_back():
    recorder = Recorder()
    brush = recorder.create_brush(0, 0x0000FF, 0)
    recorder.select_object(brush)
    recorder.rectangle(2, 2, 10, 8)
    # A frame covering the 128-pixel canvas plays the picture 1:1.
    metafile = Metafile.from_bytes(recorder.to_bytes(frame=(0, 0, 3388, 3383)))
    context = RasterContext(128, 128, background=(255, 255, 255), trace_calls=False)
    play(metafile, context, rect=(0, 0, 128, 128))
    image = context.image.convert("RGB")
    # The recorded inclusive box plays back to the compatible-mode extent.
    assert [image.getpixel(point) for point in ((5, 5), (9, 7), (10, 8))] == [
        (255, 0, 0),
        (0, 0, 0),
        (255, 255, 255),
    ]


def test_every_call_playback_draws_is_recorded():
    """Every GDI operation has a recording; preparation rejects any other name first."""
    from pillow_wmf.gdi import OPERATION_NAMES, Call, UnsupportedOperation
    from pillow_wmf.raster_state import STATE_CALLS

    recorded = {name.removeprefix("_record_") for name in dir(Recorder) if name.startswith("_record_")}
    assert recorded | STATE_CALLS | {"save_dc"} >= OPERATION_NAMES
    recorder = Recorder()
    with pytest.raises(UnsupportedOperation, match="^draw_unicorn$"):
        recorder.invoke(Call.make("draw_unicorn"))
    # The recorder's own guard is an internal error, never a refusal.
    with pytest.raises(ValueError, match="No EMF recording"):
        recorder._record(Call.make("draw_unicorn"), recorder._state)


def _pens(r):
    """Pens of every kind, including DIB pattern pens whose bitmaps the drawing context rejects."""
    truncated = BitmapData("dib", PACKED.data[:-6])
    rle = BitmapData("dib", struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 8, 1, 2, 0, 0, 0, 0) + bytes(1024) + bytes(2))
    yield r.create_pen(0, 1, 0)
    yield r.create_pen(2, 0, 0)
    yield r.create_pen(6, 7, 0)
    yield r.ext_create_pen(0x00012200, 9, 0)
    yield r.ext_create_pen(0x00010101, 5, 0, brush_style=2, hatch=3)
    for bitmap in (PACKED, truncated, rle):
        yield r.ext_create_pen(0x00010000, 6, 0, brush_style=6, bitmap=bitmap)


def _path_shapes(r):
    yield lambda: r.ellipse(10, 12, 50, 40)
    yield lambda: r.arc_to(10, 12, 50, 40, 0, 0, 60, 60)
    yield lambda: r.angle_arc(30, 30, 15, 20.0, 200.0)
    yield lambda: r.pie(10, 12, 50, 40, 0, 0, 60, 60)
    yield lambda: r.polyline(((5, 5), (40, 9), (20, 50)))
    yield lambda: r.poly_draw(((5, 5), (40, 9), (20, 50), (9, 9)), bytes((6, 4, 4, 4)))


@pytest.mark.parametrize("widen", [False, True])
def test_select_clip_path_records_every_path_whatever_the_pen(widen):
    """The shadow DC follows every path, so a clip path is always recorded.

    Neither the pen nor the figures can make SelectClipPath unrecordable.
    """
    probe = Recorder()
    for pen_index, shape_index in ((p, s) for p in range(len(list(_pens(probe)))) for s in range(6)):
        recorder = Recorder()
        recorder.select_object(list(_pens(recorder))[pen_index])
        recorder.begin_path()
        list(_path_shapes(recorder))[shape_index]()
        recorder.end_path()
        if widen:
            recorder.widen_path()
        recorder.select_clip_path(1)
        recorder.rectangle(0, 0, 60, 60)
        assert type(recorder.records[-2]).__name__ == "SelectClipPath"
        assert recorder.bounds != (0, 0, 59, 59), (pen_index, shape_index)


def test_a_pattern_pen_widens_by_its_geometry_whatever_its_bitmap_holds():
    def clipped(bitmap):
        recorder = Recorder()
        recorder.select_object(recorder.ext_create_pen(0x00010000, 6, 0, brush_style=6, bitmap=bitmap))
        recorder.begin_path()
        recorder.ellipse(10, 12, 50, 40)
        recorder.end_path()
        recorder.widen_path()
        recorder.select_clip_path(1)
        recorder.rectangle(0, 0, 60, 60)
        return recorder.bounds

    assert clipped(BitmapData("dib", PACKED.data[:-6] + bytes(6))) == clipped(PACKED) == (7, 10, 51, 41)


@pytest.mark.parametrize("radius, pen", [(2**25, 0), (7_000_000, 100)])
def test_a_huge_clip_path_is_measured_without_scanning_its_rows(radius, pen):
    recorder = Recorder()
    recorder.begin_path()
    recorder.ellipse(-radius, -radius, radius, radius)
    recorder.end_path()
    if pen:
        recorder.select_object(recorder.ext_create_pen(style=0x10000, width=pen, color=0))
        recorder.widen_path()
    recorder.select_clip_path(1)
    recorder.pat_blt(-radius - 200, 5, 2 * radius + 400, 1, 0xF00021)
    left, top, right, bottom = recorder.bounds
    assert (top, bottom) == (5, 5)
    assert abs(left + radius + pen // 2) <= 2 and abs(right - radius - pen // 2) <= 2
    assert Metafile.from_bytes(recorder.to_bytes()).header.bounds == recorder.bounds


def test_text_in_a_missing_face_is_measured_in_the_one_standing_in():
    fonts = FontCollection([])
    recorder = Recorder(fonts=fonts)
    recorder.text_out(0, 0, b"x")
    assert recorder.records
    assert [s.selected for s in fonts.substitutions] == ["Liberation Sans"]


@pytest.mark.parametrize(
    ("call", "args", "expected"),
    [
        # Native current positions after AngleArc: the exact end, floored.
        ("angle_arc", (60, 60, 10, 30.0, 120.0), (51, 55)),
        ("angle_arc", (60, 60, 10, 0.0, 90.0), (60, 50)),
        ("angle_arc", (60, 60, 10, 45.0, -60.0), (69, 62)),
        ("angle_arc", (50, 50, 17, 200.0, 75.0), (51, 66)),
        ("angle_arc", (50, 50, 17, 10.0, 350.0), (67, 50)),
        ("angle_arc", (40, 40, 5, 123.0, 1.5), (37, 35)),
        ("angle_arc", (40, 40, 9, 300.0, -200.0), (38, 31)),
        # ArcTo ends on the recorded inclusive box's ellipse, floored.
        ("arc_to", (10, 10, 40, 30, 40, 20, 10, 10), (14, 12)),
        ("arc_to", (5, 7, 60, 50, 0, 0, 60, 60), (47, 45)),
    ],
)
def test_arcs_leave_the_native_current_position(call, args, expected):
    recorder = Recorder()
    recorder.move_to(0, 0)
    getattr(recorder, call)(*args)
    recorder.polyline_to(((300, 300),))
    # The following PolylineTo's bounds start at the current position.
    assert recorder.records[-1].bounds[:2] == expected


def test_native_dib_pattern_pens_play_despite_their_header_marker():
    # Native recording writes 0x20000000 in place of the pen bitmap's header size.
    metafile = Metafile.from_bytes(bytes.fromhex(NATIVE["dib-pattern-pen"]))
    context = RasterContext(64, 64, background=(255, 255, 255), trace_calls=False)
    assert play(metafile, context, rect=(0, 0, 64, 64)) == ()


@pytest.mark.parametrize(
    "name",
    [
        "pal-indices-patterns",
        "mono-pattern-uniform",
        "text-path-transparent",
        "text-path-opaque",
        "text-path-rectangle",
        "text-path-scaled",
        "text-path-fill-transparent",
        "text-path-fill-opaque",
        "text-path-fill-rectangle",
        "text-path-empty-transparent",
        "text-path-empty-opaque",
        "text-path-empty-fill",
    ],
)
def test_live_recording_records_what_windows_records(name):
    """The drawing context creates DIB_PAL_INDICES patterns and draws text in a path, so nothing is lost."""
    from pillow_wmf import RecordingContext

    frame, draw = next((frame, draw) for scenario, frame, draw in SCENARIOS if scenario == name)
    context = RecordingContext(RasterContext(128, 128, fonts=FONTS), Recorder(fonts=FONTS))
    draw(context)
    native = defined_bytes(bytes.fromhex(NATIVE[name]))
    assert context.recorder.to_bytes(frame=frame).hex() == native.hex()


def test_text_in_a_path_replays_as_drawn_live():
    """Playback adds the text to the path as the live drawing context did."""
    from pillow_wmf import RecordingContext

    context = RecordingContext(RasterContext(128, 128, fonts=FONTS), Recorder(fonts=FONTS))
    text_font(context, -20)
    context.set_background_mode(2)
    context.select_object(context.create_brush(0, 0xFF0000, 0))
    context.begin_path()
    context.ext_text_out(10, 10, "AB", 2, (60, 60, 90, 80))
    context.end_path()
    context.fill_path()
    replay = RasterContext(128, 128, fonts=FONTS)
    play(Metafile.from_bytes(context.recorder.to_bytes(frame=(0, 0, 3388, 3383))), replay, rect=(0, 0, 128, 128))
    assert context.image.tobytes() == replay.image.tobytes()
    assert context.image.getpixel((11, 14))[:3] == (255, 255, 255)  # A glyph: a hole in its opaque cell.
    assert context.image.getpixel((10, 14))[:3] == (0, 0, 255)


def recorded(draw):
    """The records of a drawing, and the bounds of all that it draws."""
    r = Recorder()
    draw(r)
    metafile = r.metafile()
    return [type(record).__name__ for record in metafile.records[:-1]], metafile.header.bounds


@pytest.mark.parametrize("width, reach", [(3, 0), (4, 2)])
def test_a_pen_narrower_than_a_pixel_and_a_half_reaches_no_further_than_its_line(width, reach):
    def draw(r):
        r.set_map_mode(2)  # Three units are 1.13 pixels, four are 1.51.
        r.select_object(r.create_pen(0, width, 0))
        r.ellipse(50, 0, 100, -50)

    assert recorded(draw)[1][0] == 19 - reach


def test_a_round_rect_without_round_corners_has_the_bounds_of_a_rectangle():
    def boxes(name, *corner):
        def draw(r):
            r.select_object(r.create_pen(0, 7, 0))
            getattr(r, name)(60, 60, 100, 100, *corner)

        return recorded(draw)[1]

    assert boxes("round_rect", 0, 9) == boxes("round_rect", 9, 0) == boxes("rectangle") != boxes("round_rect", 9, 9)


def test_calls_that_fail_or_change_nothing_are_not_recorded():
    def draw(r):
        r.polygon(())
        r.polyline(())
        r.poly_polygon((((1, 1),),))
        r.dib_bit_blt(0, 0, 9, 9, 0, 0, 0x00CC0020)
        r.dib_stretch_blt(0, 0, 9, 9, 0, 0, 9, 9, 0x00CC0020)
        r.stretch_dib(0, 0, 9, 9, 0, 0, 9, 9, 0x00CC0020, 0, None)
        r.realize_palette()  # The default one.

    assert recorded(draw) == ([], (0, 0, -1, -1))
    assert recorded(lambda r: r.poly_polygon(())) == (["PolyPolygon16"], (0, 0, -1, -1))  # Though it fails as well.


def test_a_transfer_that_needs_no_bitmap_is_recorded_without_one():
    def draw(r):
        r.dib_stretch_blt(0, 0, 9, 9, 0, 0, 9, 9, 0x00F00021)
        r.stretch_dib(20, 0, 9, 9, 0, 0, 9, 9, 0x00F00021, 0, None)

    assert recorded(draw) == (["BitBlt", "StretchDIBits"], (0, 0, 28, 8))


def test_a_pen_of_a_monochrome_bitmap_is_recorded_with_its_bits():
    source = encode_dib(8, 2, [0, 1, 1, 0, 1, 0, 0, 1] * 2, depth=1, colors=((255, 255, 255), (9, 9, 9)))

    def draw(dc):
        dc.select_object(dc.ext_create_pen(0x10000, 6, 0, 3, 0, (), source))
        dc.set_text_color(0x0000FF)
        dc.set_background_color(0xFF0000)
        dc.move_to(2, 6)
        dc.line_to(30, 6)

    recorder, live, played = Recorder(), RasterContext(32, 12), RasterContext(32, 12)
    draw(recorder)
    draw(live)
    metafile = Metafile.from_bytes(recorder.to_bytes(frame=(0, 0, 3388, 3383)))
    pen = metafile.records[0]
    assert (pen.brush_style, pen.color, len(pen.bitmap_info)) == (3, 2, 40)
    assert pen.bits == bytes((0b10010110, 0, 0, 0)) * 2  # White, the first colour, becomes 1.
    play(metafile, played, rect=(0, 0, 128, 128))
    assert played.image.tobytes() == live.image.tobytes()
    assert len(live.image.getcolors()) == 3  # The page and the two colours of the DC.


@pytest.mark.parametrize("height, kinds", [(-4, ["CreateMonoBrush", "SelectObject"]), (4, [])])
def test_the_monochrome_brush_of_a_wmf_is_recorded_as_one(height, kinds):
    source = BitmapData("dib", struct.pack("<IiiHHIIiiII", 40, 4, -height, 1, 24, 0, 0, 0, 0, 0, 0) + bytes(48))
    assert recorded(lambda r: r.select_object(r.create_dib_pattern_brush(3, 0, source)))[0] == kinds


def test_a_recorder_without_fonts_reads_the_bundled_one_once(monkeypatch):
    made, read = [], FontFace.bundled_sans
    monkeypatch.setattr(FontFace, "bundled_sans", lambda *given: made.append(given) or read(*given))
    recorder = Recorder()
    for y in range(5):
        recorder.ext_text_out(0, 20 * y, "text")
    assert len(made) <= 1


@pytest.mark.parametrize(
    "face, height, escapement, place, text, advances, expected",
    [
        # The last letter has no step, and reaches as far as it is wide.
        ("Liberation Sans", -14, 3231, (20, 40), "Drive", (11, 11, 11, 11, 0), (15, 26, 71, 77)),
        # This font lacks common characters, so its steps count alone, and at least a pixel.
        (TEXT_FACE, -17, 3450, (89, 71), "A", (0,), (51, 39, 58, 51)),
        (TEXT_FACE, -17, 2850, (71, 90), "A", (0,), (41, 53, 53, 60)),
    ],
)
def test_a_turned_run_whose_last_step_is_0_has_the_box_windows_records(
    face, height, escapement, place, text, advances, expected
):
    recorder = Recorder(fonts=FONTS)
    if face == TEXT_FACE:
        scale = 0.4960629343986511
        recorder.set_graphics_mode(2)
        recorder.set_world_transform(scale, 0, 0, scale, 10, 12)
    recorder.set_text_alignment(24)
    text_font(recorder, height, face, escapement=escapement, orientation=escapement)
    recorder.ext_text_out(*place, text, advances=advances)
    assert recorder.bounds == expected


def test_text_in_a_font_past_any_size_has_no_advances():
    recorder = Recorder()
    text_font(recorder, 0x7FFFFFFF, TEXT_FACE)
    recorder.ext_text_out(5, 5, "AB")
    (record,) = (record for record in recorder.records if type(record).__name__ == "ExtTextOutW")
    assert record.dx_offset == 0
