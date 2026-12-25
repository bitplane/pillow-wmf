import random
import struct
import sys
from collections import Counter
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest

from pillow_wmf import (
    Call,
    FontCollection,
    FontFace,
    Handle,
    Limits,
    PlaybackError,
    RasterContext,
    TraceContext,
    UnsupportedOperation,
    render,
)
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.bitmap import encode_dib
from pillow_wmf.emf import (
    RECORD_CLASSES,
    FormatError,
    LogFont,
    Metafile,
    UnknownRecord,
    bitmaps,
    fixed,
    text,
    variable,
)
from pillow_wmf.emf.player import HANDLERS, embedded_metafile, fitted_outlines, fitted_rectangles, play
from pillow_wmf.numeric import float32
from pillow_wmf.objects import (
    BitmapData,
    EncodedText,
    FontRequest,
    GlyphIndices,
    PaletteEntries,
    PaletteUpdate,
    RegionGeometry,
    UnicodeText,
)
from pillow_wmf.playback import DrawingError
from pillow_wmf.plugin import EmfImageFile

DIB = bytes.fromhex("28000000 01000000 01000000 0100 1800 00000000 04000000 00000000 00000000 00000000 00000000")
PIXEL = bytes.fromhex("0000ff00")
MONO = bytes.fromhex("28000000 01000000 01000000 0100 0100 00000000 04000000 00000000 00000000 02000000 00000000")
PALETTE_DIB = MONO + bytes.fromhex("0900 1600") + bytes.fromhex("80000000")
RESOLVED_DIB = MONO + bytes.fromhex("f0caa600 00800000") + bytes.fromhex("80000000")
WHITE_BRUSH = 0x80000000
BLACK_BRUSH = 0x80000004
NULL_PEN = 0x80000008
SYSTEM_FONT = 0x8000000D


# A frame of 128 reference pixels; fitted to 128 pixels it is exactly 1:1.
UNIT_FRAME = (0, 0, 3388, 3383)
IDENTITY = dict(m11=1.0, m12=0.0, m21=0.0, m22=1.0, dx=0.0, dy=0.0)
PREAMBLE = [Call.make("set_graphics_mode", mode=2), Call.make("set_world_transform", **IDENTITY)]
# Native playback makes the clip the meta region, selects the white brush, black
# pen, default font and default palette, then resets the DC's attributes.
RESET_NAMES = [
    "set_meta_region",
    *("get_stock_object", "select_object") * 3,
    "get_stock_object",
    "select_palette",
    "set_background_color",
    "set_text_color",
    "set_text_character_extra",
    "set_background_mode",
    "set_polygon_fill_mode",
    "set_rop2",
    "set_stretch_mode",
    "set_text_alignment",
    "set_mapper_flags",
    "set_brush_origin",
    "set_miter_limit",
    "set_text_justification",
    "set_arc_direction",
    "move_to",
]


def after_reset(calls):
    """The calls after a playback's reset of the DC."""
    assert [call.name for call in calls[: len(RESET_NAMES)]] == RESET_NAMES
    return calls[len(RESET_NAMES) :]


def run(records, **options):
    """Play at 1:1 and return the calls after the playback preamble."""
    trace = TraceContext()
    omissions = play(Metafile.build(records, frame=UNIT_FRAME), trace, rect=(0, 0, 128, 128), **options)
    assert trace.calls[:2] == PREAMBLE
    return after_reset(trace.calls[2:]), omissions


def test_every_type_of_record_has_a_handler():
    assert HANDLERS.keys() == set(RECORD_CLASSES.values()) - {variable.Eof}


def test_state_and_drawing_records_translate_to_gdi_calls():
    calls, omissions = run(
        [
            fixed.SetBkMode(1),
            fixed.SetBkColor(0x00112233),
            fixed.SetTextColor(0x00445566),
            fixed.SetTextAlign(24),
            fixed.SetPolyFillMode(2),
            fixed.SetROP2(7),
            fixed.SetStretchBltMode(3),
            fixed.SetMapperFlags(1),
            fixed.SetLayout(0),
            fixed.SetTextJustification(10, 2),
            fixed.IntersectClipRect(0, 0, 50, 60),
            fixed.ExcludeClipRect(1, 2, 3, 4),
            fixed.OffsetClipRgn(5, 6),
            fixed.MoveToEx(1, 2),
            fixed.LineTo(70_000, -70_000),
            fixed.Rectangle(1, 2, 3, 4),
            fixed.Ellipse(1, 2, 3, 4),
            fixed.RoundRect(1, 2, 3, 4, 5, 6),
            fixed.Arc(1, 2, 3, 4, 5, 6, 7, 8),
            fixed.Chord(1, 2, 3, 4, 5, 6, 7, 8),
            fixed.Pie(1, 2, 3, 4, 5, 6, 7, 8),
            fixed.SetPixelV(1, 2, 0xFF),
            fixed.ExtFloodFill(1, 2, 0, 1),
            fixed.RealizePalette(),
            variable.Polygon((0, 0, 9, 9), ((0, 0), (9, 0), (9, 9))),
            variable.Polygon16((0, 0, 9, 9), ((0, 0), (9, 9))),
            variable.Polyline((0, 0, 9, 9), ((0, 0), (9, 9))),
            variable.Polyline16((0, 0, 9, 9), ((0, 0), (9, 9))),
            variable.PolyPolygon((0, 0, 9, 9), (((0, 0), (9, 0), (9, 9)), ((1, 1),))),
            variable.PolyPolygon16((0, 0, 9, 9), (((0, 0), (9, 0), (9, 9)),)),
        ],
        strict=True,
    )
    assert omissions == ()
    rect = {"left": 1, "top": 2, "right": 3, "bottom": 4}
    box = rect | {"start_x": 5, "start_y": 6, "end_x": 7, "end_y": 8}
    assert calls == [
        Call.make("set_background_mode", mode=1),
        Call.make("set_background_color", color=0x00112233),
        Call.make("set_text_color", color=0x00445566),
        Call.make("set_text_alignment", alignment=24),
        Call.make("set_polygon_fill_mode", mode=2),
        Call.make("set_rop2", mode=7),
        Call.make("set_stretch_mode", mode=3),
        Call.make("set_mapper_flags", flags=1),
        Call.make("set_text_justification", break_count=2, break_extra=10),
        Call.make("intersect_clip_rect", left=0, top=0, right=50, bottom=60),
        Call.make("exclude_clip_rect", **rect),
        Call.make("offset_clip_region", x=5, y=6),
        Call.make("move_to", x=1, y=2),
        Call.make("line_to", x=70_000, y=-70_000),
        Call.make("rectangle", **rect),
        Call.make("ellipse", **rect),
        Call.make("round_rect", **rect, ellipse_width=5, ellipse_height=6),
        Call.make("arc", **box),
        Call.make("chord", **box),
        Call.make("pie", **box),
        Call.make("set_pixel", x=1, y=2, color=0xFF),
        # A flood stays within the picture frame, whose edges are device pixels.
        Call.make("save_dc"),
        Call.make("set_world_transform", **IDENTITY),
        Call.make("intersect_clip_rect", left=0, top=0, right=129, bottom=129),
        Call.make("set_world_transform", **IDENTITY),
        Call.make("ext_flood_fill", x=1, y=2, color=0, mode=1),
        Call.make("restore_dc", saved_dc=-1),
        Call.make("realize_palette"),
        Call.make("polygon", points=((0, 0), (9, 0), (9, 9))),
        Call.make("polygon", points=((0, 0), (9, 9))),
        Call.make("polyline", points=((0, 0), (9, 9))),
        Call.make("polyline", points=((0, 0), (9, 9))),
        Call.make("poly_polygon", polygons=(((0, 0), (9, 0), (9, 9)), ((1, 1),))),
        Call.make("poly_polygon", polygons=(((0, 0), (9, 0), (9, 9)),)),
    ]


def test_objects_use_explicit_slots():
    calls, omissions = run(
        [
            fixed.CreatePen(3, 0, 2, 0, 0xFF),
            fixed.CreateBrushIndirect(1, 2, 0x00FF00, 4),
            variable.CreatePalette(2, ((1, 2, 3, 0),)),
            variable.ExtCreateFontIndirectW(
                4, LogFont(height=-12, face_name="Arial".encode("utf-16-le").ljust(64, b"\0"))
            ),
            fixed.SelectObject(3),
            fixed.SelectObject(1),
            fixed.SelectObject(4),
            fixed.SelectPalette(2),
            fixed.DeleteObject(3),
            fixed.SelectObject(3),  # Deleted: the native lookup fails without a call.
            fixed.DeleteObject(3),
            fixed.SelectObject(0),  # Slot 0 is the metafile itself.
            fixed.SelectObject(99),
            fixed.CreatePen(0, 0, 1, 0, 0),  # Slot 0 cannot hold an object.
        ],
        strict=True,
    )
    assert omissions == ()
    assert [call.name for call in calls] == [
        "create_pen",
        "create_brush",
        "create_palette",
        "create_font",
        "select_object",
        "select_object",
        "select_object",
        "select_palette",
        "delete_object",
    ]
    assert calls[0] == Call.make("create_pen", style=0, width=2, color=0xFF)
    assert calls[1] == Call.make("create_brush", style=2, color=0x00FF00, hatch=4)
    assert calls[2] == Call.make("create_palette", palette=PaletteEntries(((1, 2, 3, 0),)))
    assert calls[3] == Call.make("create_font", font=FontRequest(height=-12, face_name="Arial"))
    selected = [call.kwargs["handle"].serial for call in calls[4:9]]
    # The reset's stock objects take serials 1 to 4.
    assert selected == [5, 6, 8, 7, 5]


def test_creation_replaces_an_occupied_slot():
    calls, _ = run([fixed.CreatePen(1, 0, 1, 0, 0), fixed.CreatePen(1, 0, 2, 0, 0), fixed.SelectObject(1)])
    assert calls[-1].kwargs["handle"].serial == 6


def test_stock_objects_are_fetched_once():
    calls, omissions = run(
        [
            fixed.SelectObject(WHITE_BRUSH),
            fixed.SelectObject(NULL_PEN),
            fixed.SelectObject(WHITE_BRUSH),
            fixed.DeleteObject(WHITE_BRUSH),  # Stock objects are never deleted.
            fixed.SelectObject(SYSTEM_FONT),
        ]
    )
    # The reset already fetched the white brush.
    brush, pen, font = Handle(1, "brush", None), Handle(5, "pen", None), Handle(6, "font", None)
    assert calls == [
        Call.make("select_object", handle=brush),
        Call.make("get_stock_object", index=8),
        Call.make("select_object", handle=pen),
        Call.make("select_object", handle=brush),
        Call.make("get_stock_object", index=13),
        Call.make("select_object", handle=font),
    ]
    assert omissions == ()


def test_palette_edits_name_their_palette():
    calls, omissions = run(
        [
            variable.CreatePalette(1, ((1, 2, 3, 0),)),
            variable.CreatePalette(2, ((4, 5, 6, 0),)),
            fixed.SelectPalette(1),
            variable.SetPaletteEntries(1, 0, ((7, 8, 9, 0),)),
            fixed.ResizePalette(2, 4),
            fixed.CreateBrushIndirect(3, 0, 0, 0),
            fixed.ResizePalette(3, 4),  # Not a palette: fails natively.
        ],
        strict=True,
    )
    first, second = Handle(5, "palette", None), Handle(6, "palette", None)
    assert [(call.name, call.kwargs) for call in calls[2:]] == [
        ("select_palette", {"handle": first}),
        ("set_palette_entries", {"palette": PaletteUpdate(0, ((7, 8, 9, 0),))}),
        ("select_palette", {"handle": second}),
        ("resize_palette", {"count": 4}),
        ("select_palette", {"handle": first}),
        ("create_brush", {"style": 0, "color": 0, "hatch": 0}),
    ]
    assert omissions == ()


def test_each_use_of_an_object_that_could_not_be_created_is_an_omission():
    class Context(TraceContext):
        def invoke(self, call):
            if call.name in ("create_brush", "create_palette"):
                raise UnsupportedOperation(call.name)
            return super().invoke(call)

    region = struct.pack("<4I8i", 32, 1, 1, 16, 0, 0, 4, 4, 0, 0, 4, 4)
    records = [
        fixed.CreateBrushIndirect(1, 0, 0, 0),
        variable.CreatePalette(2, ((1, 2, 3, 0),)),
        fixed.SelectObject(1),
        variable.FillRgn(bounds=(0, 0, 4, 4), brush=1, region=region),
        fixed.ResizePalette(2, 4),
        fixed.SelectObject(3),  # Nothing was ever there: fails natively.
    ]
    omissions = play(Metafile.build(records, frame=UNIT_FRAME), Context(), rect=(0, 0, 128, 128), strict=False)
    assert [omission.record_index for omission in omissions] == [0, 1, 2, 3, 4]


def test_restore_dc_brings_back_the_palette_that_edits_name():
    calls, _ = run(
        [
            variable.CreatePalette(1, ((1, 2, 3, 0),)),
            variable.CreatePalette(2, ((4, 5, 6, 0),)),
            fixed.SelectPalette(1),
            fixed.SaveDC(),
            fixed.SaveDC(),
            fixed.SelectPalette(2),
            fixed.RestoreDC(-2),
            fixed.ResizePalette(1, 4),
            fixed.ResizePalette(2, 5),
        ],
        strict=True,
    )
    first, second = Handle(5, "palette", None), Handle(6, "palette", None)
    names = [call.name for call in calls]
    assert [(call.name, call.kwargs) for call in calls[names.index("restore_dc") + 1 :]] == [
        ("resize_palette", {"count": 4}),
        ("select_palette", {"handle": second}),
        ("resize_palette", {"count": 5}),
        ("select_palette", {"handle": first}),
    ]


def test_creations_that_fail_natively_leave_their_slot_empty():
    calls, omissions = run(
        [
            bitmaps.CreateMonoBrush(1, 0, 0, 0, 0, 0, b""),  # No bitmap header.
            fixed.SelectObject(1),
        ]
    )
    assert not calls and not omissions


def ext_pen_call(style, width, color=0, entries=(), brush_style=0, hatch=0):
    fields = {"brush_style": brush_style, "hatch": hatch, "entries": entries, "bitmap": None}
    return Call.make("ext_create_pen", style=style, width=width, color=color, **fields)


@pytest.mark.parametrize(
    ("pen", "call"),
    [
        (bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x00000002, 1, 0, 0xFF, 0), ext_pen_call(2, 1, 0xFF)),
        (bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x00011200, 5, 0, 0xFF, 0), ext_pen_call(0x11200, 5, 0xFF)),
        (bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x00010001, 5, 0, 0, 0), ext_pen_call(0x10001, 5)),
        (bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x00000007, 1, 0, 0, 0, (1, 2)), ext_pen_call(7, 1, 0, (1, 2))),
        (bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x00010000, 5, 2, 0, 1), ext_pen_call(0x10000, 5, 0, (), 2, 1)),
    ],
)
def test_extended_pens_translate_with_their_style(pen, call):
    calls, omissions = run([pen])
    assert calls == [call]
    assert not omissions


@pytest.mark.parametrize("depth,usage", ((1, 0), (1, 1), (4, 0), (4, 1), (8, 0), (8, 1), (24, 0), (24, 1)))
def test_dib_pattern_pens_convert_a_core_header(depth, usage):
    # WMF playback creates no brush from a core header; EMF playback converts it for pens as for brushes.
    from pillow_wmf.bitmap import encode_dib

    samples = tuple((x + y) % 2 if depth <= 8 else 0xFF << 8 * ((x + y) % 3) for y in range(3) for x in range(3))
    colors = (((255, 0, 0), (0, 0, 255)), (13, 16))[usage] if depth <= 8 else ()

    def stroked(header_size):
        dib = encode_dib(
            3, 3, samples, depth=depth, colors=colors, header_size=header_size, color_usage=usage * (depth <= 8)
        ).data
        bits = 3 * ((3 * depth + 31) // 32 * 4)
        head = dib[:-bits]
        pen = bitmaps.ExtCreatePen(
            1, 52, len(head), 52 + len(head), bits, 0x10000, 4, 6, usage, 0, data=dib + bytes(-len(dib) % 4)
        )
        records = [pen, fixed.SelectObject(1), fixed.MoveToEx(0, 6), fixed.LineTo(12, 6)]
        context = RasterContext(12, 12, background=(0, 255, 255), trace_calls=False)
        play(Metafile.build(records, frame=UNIT_FRAME), context, rect=(0, 0, 128, 128))
        return context.image.tobytes()

    assert stroked(12) == stroked(40) != RasterContext(12, 12, background=(0, 255, 255)).image.tobytes()


def test_relative_save_levels():
    calls, omissions = run(
        [fixed.SaveDC(), fixed.SaveDC(), fixed.RestoreDC(-2), fixed.RestoreDC(-1), fixed.SaveDC(), fixed.RestoreDC(1)]
    )
    assert [(call.name, call.kwargs) for call in calls] == [
        ("save_dc", {}),
        ("save_dc", {}),
        ("restore_dc", {"saved_dc": -2}),
        ("save_dc", {}),
    ]
    assert omissions == ()  # Native playback ignores the absolute level.


def transform(**values):
    return Call.make("set_world_transform", **IDENTITY | values)


def test_mapping_records_become_world_transforms():
    calls, omissions = run(
        [
            fixed.SetMapMode(8),  # The extents are still 1:1, so nothing changes yet.
            fixed.SetWindowExtEx(256, 64),
            fixed.SetViewportOrgEx(3, 4),
            fixed.SetViewportExtEx(128, 128),
            fixed.SetWindowOrgEx(-2, 2),
            fixed.SetWindowOrgEx(-2, 2),  # The same matrix is set again, which restarts dashes.
        ],
        strict=True,
    )
    assert omissions == ()
    assert calls == [
        transform(m11=1 / 256, m22=1 / 64),
        transform(m11=1 / 256, m22=1 / 64, dx=3.0, dy=4.0),
        transform(m11=0.5, m22=2.0, dx=3.0, dy=4.0),
        transform(m11=0.5, m22=2.0, dx=4.0, dy=0.0),
        transform(m11=0.5, m22=2.0, dx=4.0, dy=0.0),
    ]


def test_physical_modes_and_world_transforms():
    calls, omissions = run(
        [
            fixed.SetMapMode(2),  # MM_LOMETRIC: extents from the header millimetres, not a DPI.
            fixed.SetWorldTransform(2.0, 0.0, 0.0, 2.0, 1.0, 0.0),
            fixed.SetWorldTransform(1.0, 0.0, 0.0, 0.0, 0.0, 0.0),  # Singular: rejected.
            fixed.ModifyWorldTransform(2.0, 0.0, 0.0, 2.0, 0.0, 0.0, 9),  # Unknown mode: rejected.
            fixed.ModifyWorldTransform(3.0, 0.0, 0.0, 3.0, 0.0, 0.0, 1),  # MWT_IDENTITY ignores the matrix.
        ],
        strict=True,
    )
    assert omissions == ()
    x, y = float32(1024 / 2710), float32(-768 / 2030)
    assert calls == [
        transform(m11=x, m22=y),
        transform(m11=float32(2 * x), m22=float32(2 * y), dx=x),
        transform(m11=x, m22=y),
    ]


def test_frame_fit_and_saved_transforms():
    trace = TraceContext()
    records = [
        fixed.SaveDC(),
        fixed.SetWorldTransform(2.0, 0.0, 0.0, 2.0, 0.0, 0.0),
        fixed.RestoreDC(-1),
        fixed.SetMapMode(1),
    ]
    play(Metafile.build(records, frame=(100, 0, 1100, 1000)), trace, rect=(10, 20, 74, 52), strict=True)
    fit = dict(
        m11=float32(float32(64 / 1000) * float32(27100 / 1024)), m22=float32(float32(32 / 1000) * float32(20300 / 768))
    )
    fit |= dict(dx=float32(10 - float32(100 * float32(64 / 1000))), dy=20.0)
    assert [call.name for call in after_reset(trace.calls[2:])] == [
        "save_dc",
        "set_world_transform",
        "restore_dc",
    ]
    assert trace.calls[1] == transform(**fit)
    assert after_reset(trace.calls[2:])[1] == transform(
        **{key: float32(2 * value) if key in ("m11", "m22") else value for key, value in fit.items()}
    )


def test_frames_native_playback_rejects():
    with pytest.raises(PlaybackError, match="reversed"):
        play(Metafile.build([], frame=(10, 0, 0, 10)), TraceContext())
    header = Metafile.build([], frame=UNIT_FRAME).header
    with pytest.raises(PlaybackError, match="device size"):
        play(Metafile(replace(header, millimetres=(0, 1)), (variable.Eof(),)), TraceContext())


# What Windows writes for a picture without any drawing.
EMPTY = {"bounds": (0, 0, -1, -1), "frame": (0, 0, -26, -26)}


@pytest.mark.parametrize("mode", ["gdi", "gdi+", "gdi+window", None])
def test_a_picture_without_any_drawing_is_blank(mode):
    data = Metafile.build([fixed.SetBkMode(1), fixed.Rectangle(0, 0, 9, 9)], **EMPTY).to_bytes()
    image = render(data, (4, 4), playback=mode)
    assert image.getcolors() == [(16, (255, 255, 255))] and "nothing was drawn" in image.info["wmf_warning"]
    assert render(data, (4, 4), playback=mode, transparent=True).getcolors() == [(16, (255, 255, 255, 0))]
    with EmfImageFile(BytesIO(data)) as opened:
        assert opened.size == (1, 1)
        opened.load(playback=mode)
        assert opened.getcolors() == [(1, (255, 255, 255))] and "dpi" not in opened.info
    trace = TraceContext()
    assert play(Metafile.from_bytes(data), trace) == () and not trace.calls


@pytest.mark.parametrize(
    ("bounds", "frame", "device", "empty"),
    [
        ((0, 0, -1, -1), (0, 0, -26, -26), {}, True),
        ((0, 0, -1, -1), (0, 0, -4, -4), {"device": (4800, 6600), "millimetres": (203, 279)}, True),
        ((0, 0, -1, -1), (0, 0, -1, 0), {"device": (4800, 6600), "millimetres": (30, 30)}, True),
        ((0, 0, -1, -1), (0, 0, -1, -1), {}, False),
        ((0, 0, -1, -1), (0, 0, -26, 26), {}, False),
        ((0, 0, -1, -1), (100, 100, 0, 0), {}, False),
        ((0, 0, 9, 9), (0, 0, -26, -26), {}, False),
        ((0, 0, -1, -1), (0, 0, -26, -26), {"device": (0, 0)}, False),
        ((0, 0, -1, -1), (0, 0, 100, 100), {}, False),  # The frame that the program chose.
    ],
)
def test_only_a_frame_of_one_pixel_less_than_nothing_is_empty(bounds, frame, device, empty):
    metafile = Metafile.build([], bounds=bounds, frame=frame)
    metafile = replace(metafile, header=replace(metafile.header, **device))
    assert metafile.header.empty == empty
    if not empty and frame != (0, 0, 100, 100):
        for mode in ("gdi", "gdi+"):
            with pytest.raises((PlaybackError, FormatError), match="reversed|device size"):
                render(metafile.to_bytes(), (4, 4), playback=mode)


def test_blits():
    blit = dict.fromkeys(bitmaps.BitBlt.fields, 0) | {"x": 1, "y": 2, "width": 3, "height": 4, "rop": 0x00F00021}
    blit |= {"src_m11": 1.0, "src_m22": 1.0, "data": b""}
    sourced = blit | {"rop": 0x00CC0020, "bitmap_offset": 100, "bitmap_size": 40, "bits_offset": 140, "bits_size": 4}
    sourced["data"] = DIB + PIXEL
    stretch = sourced | {"bitmap_offset": 108, "bits_offset": 148, "src_width": 5, "src_height": 6}
    calls, omissions = run(
        [
            bitmaps.BitBlt(**blit),
            bitmaps.BitBlt(**sourced),
            bitmaps.StretchBlt(**stretch),
            bitmaps.BitBlt(**sourced | {"src_m11": 2.0, "src_dx": 0.5}),
            bitmaps.BitBlt(**sourced | {"src_m12": 0.5}),
            bitmaps.BitBlt(**sourced | {"src_m22": 0.0}),
            bitmaps.BitBlt(**sourced | {"src_m22": 0.0, "rop": 0x00F00021}),
            bitmaps.BitBlt(**sourced | {"usage": 1, "bitmap_size": 44, "bits_offset": 144, "data": PALETTE_DIB}),
        ]
    )
    source = BitmapData("dib", DIB + PIXEL)
    arguments = {"x": 1, "y": 2, "width": 3, "height": 4, "src_x": 0, "src_y": 0}
    assert calls == [
        Call.make("pat_blt", x=1, y=2, width=3, height=4, rop=0x00F00021),
        Call.make("dib_bit_blt", **arguments, rop=0x00CC0020, source=source),
        Call.make("dib_stretch_blt", **arguments, src_width=5, src_height=6, rop=0x00CC0020, source=source),
        # A scaled source DC stretches its rectangle, rounding edges half up.
        Call.make(
            "dib_stretch_blt", **arguments | {"src_x": 1}, src_width=6, src_height=4, rop=0x00CC0020, source=source
        ),
        # A source DC that is rotated or has no height fails without drawing,
        # unless nothing is read from it.
        Call.make("pat_blt", x=1, y=2, width=3, height=4, rop=0x00F00021),
        # WORD palette indexes resolve against the default palette, wrapping.
        Call.make("dib_bit_blt", **arguments, rop=0x00CC0020, source=BitmapData("dib", RESOLVED_DIB)),
    ]
    assert omissions == ()


def test_dib_transfers_join_the_header_and_bits():
    stretch = bitmaps.StretchDIBits(0, 0, 0, 0, 1, 2, 0, 0, 1, 1, 80, 40, 120, 4, 0, 0x00CC0020, 3, 4, DIB + PIXEL)
    device = bitmaps.SetDIBitsToDevice(0, 0, 0, 0, 1, 2, 0, 0, 1, 1, 76, 40, 116, 4, 0, 0, 1, DIB + PIXEL)
    brush = bitmaps.CreateDIBPatternBrushPt(1, 0, 32, 40, 72, 4, DIB + PIXEL)
    calls, omissions = run([stretch, device, brush], strict=True)
    source = BitmapData("dib", DIB + PIXEL)
    assert calls == [
        Call.make(
            "stretch_dib",
            x=1,
            y=2,
            width=3,
            height=4,
            src_x=0,
            src_y=0,
            src_width=1,
            src_height=1,
            rop=0x00CC0020,
            color_usage=0,
            source=source,
        ),
        # A whole-image SetDIBitsToDevice plays as a SRCCOPY stretch.
        Call.make(
            "stretch_dib",
            x=1,
            y=2,
            width=1,
            height=1,
            src_x=0,
            src_y=0,
            src_width=1,
            src_height=1,
            rop=0x00CC0020,
            color_usage=0,
            source=source,
        ),
        Call.make("create_dib_pattern_brush", style=5, color_usage=0, bitmap=source),
    ]


def test_set_dib_to_device_bands():
    """A band stretches the whole source rectangle over a bitmap of its own lines."""
    tall = DIB[:8] + struct.pack("<i", 2) + DIB[12:]  # Two scan lines, the upper one supplied.
    band = bitmaps.SetDIBitsToDevice(0, 0, 0, 0, 1, 2, 0, 0, 1, 2, 76, 40, 116, 4, 0, 1, 1, tall + PIXEL)
    outside = replace(band, src_height=1)  # The rectangle holds only scan line 0.
    calls, omissions = run([band, outside], strict=True)
    line = DIB[:8] + struct.pack("<i", 1) + DIB[12:20] + bytes(4) + DIB[24:]
    assert calls == [
        Call.make(
            "stretch_dib",
            x=1,
            y=2,
            width=1,
            height=2,
            src_x=0,
            src_y=-1,
            src_width=1,
            src_height=2,
            rop=0x00CC0020,
            color_usage=0,
            source=BitmapData("dib", line + PIXEL),
        )
    ]


def test_a_top_down_bitmap_copied_from_its_origin_counts_its_rows_from_the_top():
    """Any other part of it, and a band, count them from the bottom."""
    info = DIB[:8] + struct.pack("<i", -4) + DIB[12:20] + bytes(4) + DIB[24:]
    bits = b"".join(bytes((value, 0, 0, 0)) for value in (10, 20, 30, 40))

    def rows(src_y, height, count):
        blocks = 76, 40, 116, 4 * count, 0, 0, count
        record = bitmaps.SetDIBitsToDevice(0, 0, 0, 0, 0, 0, 0, src_y, 1, height, *blocks, info + bits[: 4 * count])
        context = RasterContext(1, 4, background=(0, 0, 0), trace_calls=False)
        play(Metafile.build([record], frame=UNIT_FRAME), context, rect=(0, 0, 128, 128))
        return [context.image.getpixel((0, y))[2] for y in range(4)]

    assert rows(0, 4, 4) == [10, 20, 30, 40]
    assert rows(0, 3, 4) == [10, 20, 30, 0]
    assert rows(1, 1, 4) == [30, 0, 0, 0]
    assert rows(0, 2, 3) == [20, 30, 0, 0]


def test_a_blit_of_a_top_down_bitmap_has_the_rows_it_names():
    """Playback copies it from a bitmap in a DC, not as a WMF's with StretchDIBits."""
    source = encode_dib(1, 4, tuple(v * 0x10101 for v in (10, 20, 30, 40)), depth=32, top_down=True).data
    fields = dict.fromkeys(bitmaps.BitBlt.fields, 0) | {"width": 1, "height": 3, "src_y": 1, "rop": 0xCC0020}
    fields |= {"src_m11": 1.0, "src_m22": 1.0, "bitmap_offset": 100, "bitmap_size": 40, "bits_offset": 140}
    context = RasterContext(1, 4, background=(0, 0, 0), trace_calls=False)
    record = bitmaps.BitBlt(**fields | {"bits_size": 16, "data": source})
    play(Metafile.build([record], frame=UNIT_FRAME), context, rect=(0, 0, 128, 128))
    assert [context.image.getpixel((0, y))[0] for y in range(4)] == [20, 30, 40, 0]


def test_the_page_places_a_set_dib_to_device_and_does_not_scale_it():
    device = bitmaps.SetDIBitsToDevice(0, 0, 0, 0, 10, 20, 0, 0, 1, 1, 76, 40, 116, 4, 0, 0, 1, DIB + PIXEL)
    page = (fixed.SetMapMode(8), fixed.SetWindowExtEx(1, 1), fixed.SetViewportExtEx(3, 2))
    calls, _ = run([*page, device, fixed.Rectangle(0, 0, 1, 1)], strict=True)
    unit, scaled, drawn = calls[-4], calls[-2], calls[-3]
    assert (unit.kwargs["m11"], unit.kwargs["m22"], scaled.kwargs["m11"], scaled.kwargs["m22"]) == (1, 1, 3, 2)
    assert [drawn.kwargs[key] for key in ("x", "y", "width", "height")] == [30, 40, 1, 1]


@pytest.mark.parametrize("rop, names", [(0x00F00021, ["pat_blt"]), (0x00CC0020, [])])
def test_a_stretch_without_a_bitmap_draws_what_needs_none(rop, names):
    record = bitmaps.StretchDIBits(0, 0, 0, 0, 1, 2, 0, 0, 1, 1, 0, 0, 0, 0, 0, rop, 3, 4, b"")
    assert [call.name for call in run([record], strict=True)[0]] == names


def test_offsets_outside_the_record_fail_without_effect():
    stretch = bitmaps.StretchDIBits(0, 0, 0, 0, 1, 2, 0, 0, 1, 1, 80, 40, 200, 4, 0, 0x00CC0020, 3, 4, DIB + PIXEL)
    calls, omissions = run([stretch, fixed.Rectangle(0, 0, 1, 1)], strict=True)
    assert [call.name for call in calls] == ["rectangle"]
    assert omissions == ()


def test_text():
    # ETO_NO_RECT does not remove the rectangle: playback reads the fixed layout.
    narrow = text.ExtTextOutA(
        (0, 0, 0, 0), 1, 0.0, 0.0, 3, 4, 2, 76, 0x0100, (0, 0, 0, 0), 80, b"ab\0\0" + struct.pack("<2i", 5, 6)
    )
    opaque = text.ExtTextOutA((0, 0, 0, 0), 1, 0.0, 0.0, 3, 4, 1, 76, 2, (1, 2, 3, 4), 80, b"a\0\0\0" + bytes(4))
    glyphs = text.ExtTextOutW((0, 0, 0, 0), 1, 0.0, 0.0, 3, 4, 2, 76, 0x10, (1, 2, 3, 4), 0, struct.pack("<2H", 7, 8))
    unicode = text.ExtTextOutW((0, 0, 0, 0), 2, 0.0, 0.0, 3, 4, 1, 76, 0, (1, 2, 3, 4), 0, "é\0".encode("utf-16-le"))
    advanced = text.ExtTextOutA((0, 0, 0, 0), 2, 1.0, 1.0, 3, 4, 1, 76, 0, (1, 2, 3, 4), 0, b"a\0\0\0")
    calls, omissions = run([narrow, opaque, glyphs, unicode, advanced])
    # GM_COMPATIBLE records are bracketed by their font transform scales.
    mark = Call.make("set_font_xform", x_scale=0.0, y_scale=0.0)
    clear = Call.make("set_font_xform", x_scale=None, y_scale=None)
    assert calls == [
        mark,
        Call.make("ext_text_out", x=3, y=4, text=EncodedText(b"ab"), options=0, rectangle=None, advances=(5, 6)),
        clear,
        mark,
        Call.make("ext_text_out", x=3, y=4, text=EncodedText(b"a"), options=2, rectangle=(1, 2, 3, 4), advances=(0,)),
        clear,
        mark,
        Call.make("ext_text_out", x=3, y=4, text=GlyphIndices((7, 8)), options=0x10, rectangle=None, advances=()),
        clear,
        Call.make("ext_text_out", x=3, y=4, text=UnicodeText("é"), options=0, rectangle=None, advances=()),
        Call.make("ext_text_out", x=3, y=4, text=EncodedText(b"a"), options=0, rectangle=None, advances=()),
    ]
    assert not omissions


def test_poly_and_small_text():
    entries = (
        text.EmrText(1, 2, 2, 200, 0, (0, 0, 0, 0), 204),
        text.EmrText(5, 6, 0, 0, 2, (1, 2, 3, 4), 0),
        # GDI fails an entry with ETO_NO_RECT, and the entries after it.
        text.EmrText(1, 2, 2, 200, 0x100, (0, 0, 0, 0), 204),
        text.EmrText(1, 2, 2, 200, 0, (0, 0, 0, 0), 204),
    )
    poly = text.PolyTextOutW((0, 0, 0, 0), 2, 0.0, 0.0, entries, "hi".encode("utf-16-le") + struct.pack("<2i", 7, 8))
    small = text.SmallTextOut(1, 2, 0x302, 2, 0.0, 0.0, None, b"\xe9a")
    wide = text.SmallTextOut(1, 2, 2, 2, 0.0, 0.0, (1, 2, 3, 4), "x".encode("utf-16-le"))
    calls, omissions = run([poly, small, wide])
    assert calls == [
        # PolyTextOut leaves out the language pack.
        Call.make("ext_text_out", x=1, y=2, text=UnicodeText("hi"), options=0x1000, rectangle=None, advances=(7, 8)),
        Call.make("ext_text_out", x=5, y=6, text=UnicodeText(""), options=0x1002, rectangle=(1, 2, 3, 4), advances=()),
        # 8-bit characters widen to code units; without a rectangle nothing is opaque.
        Call.make("ext_text_out", x=1, y=2, text=UnicodeText("\xe9a"), options=0, rectangle=None, advances=()),
        Call.make("ext_text_out", x=1, y=2, text=UnicodeText("x"), options=2, rectangle=(1, 2, 3, 4), advances=()),
    ]
    assert not omissions


@pytest.mark.parametrize("bounds", [(1, 2, 3, 4), None])
@pytest.mark.parametrize("eight_bits", [False, True])
def test_small_text_has_characters_or_glyph_indices(eight_bits, bounds):
    data = b"\x02\xe9" if eight_bits else b"\x02\0\xe9\0"
    flags = (0x200 if eight_bits else 0) | (0 if bounds else 0x100)
    calls, omissions = run(
        [text.SmallTextOut(1, 2, options | flags, 1, 0.0, 0.0, bounds, data) for options in (0x16, 0x06, 0x10)]
    )
    drawn = [dict(call.arguments) for call in calls if call.name == "ext_text_out"]
    assert [call["text"] for call in drawn] == [
        GlyphIndices((2, 0xE9)),
        UnicodeText("\x02\xe9"),
        GlyphIndices((2, 0xE9)),
    ]
    # Filling and clipping need the rectangle; the text does not.
    assert [call["options"] for call in drawn] == ([0x16, 0x06, 0x10] if bounds else [0x10, 0, 0x10])
    assert not omissions


def test_text_ignores_the_option_to_map_indexes_back():
    """Only PolyTextOut fails with ETO_REVERSE_INDEX_MAP."""
    option, box = 0x10000, (1, 2, 3, 4)
    wide = text.ExtTextOutW((0, 0, 0, 0), 2, 0.0, 0.0, 3, 4, 1, 76, option | 2, box, 0, b"a\0\0\0")
    narrow = text.ExtTextOutA((0, 0, 0, 0), 2, 0.0, 0.0, 3, 4, 1, 76, option, box, 0, b"a\0\0\0")
    small = text.SmallTextOut(3, 4, option | 0x300, 2, 0.0, 0.0, None, b"a")
    entry = text.EmrText(3, 4, 1, 80, option, box, 84)
    poly = text.PolyTextOutW((0, 0, 0, 0), 2, 0.0, 0.0, (entry,), b"a\0\0\0" + bytes(4))
    calls, omissions = run([wide, narrow, small, poly])
    assert [call.kwargs["options"] for call in calls] == [2, 0, 0]
    assert not omissions


def test_short_text_record_stops_playback():
    short = text.ExtTextOutA((0, 0, 0, 0), 2, 0.0, 0.0, 3, 4, 3, 56, 0x0100, None, None, b"abc\0")
    calls, omissions = run([short, fixed.MoveToEx(1, 2)])
    assert calls == [] and not omissions


def test_clip_regions_are_combined_from_device_rectangles():
    region = struct.pack("<4I4i", 32, 1, 2, 32, 0, 0, 9, 9) + struct.pack("<8i", 0, 0, 4, 4, 5, 5, 9, 9)
    calls, omissions = run(
        [
            variable.ExtSelectClipRgn(5, region),
            variable.ExtSelectClipRgn(5),
            variable.ExtSelectClipRgn(1, region),
            variable.ExtSelectClipRgn(4),  # Only RGN_COPY plays without a region.
            variable.ExtSelectClipRgn(5, bytes(32)),
            fixed.SetMetaRgn(),
        ]
    )
    geometry = RegionGeometry(((0, 0, 4, 4), (5, 5, 9, 9)))
    assert calls == [
        Call.make("create_region", region=geometry),
        Call.make("ext_select_clip_region", region=Handle(5, "region", None), mode=5),
        Call.make("delete_object", handle=Handle(5, "region", None)),
        Call.make("ext_select_clip_region", region=None, mode=5),
        Call.make("create_region", region=geometry),
        Call.make("ext_select_clip_region", region=Handle(6, "region", None), mode=1),
        Call.make("delete_object", handle=Handle(6, "region", None)),
        Call.make("set_meta_region"),
    ]
    assert omissions == ()


def emf_plus(flags: int, dpi: int = 96) -> variable.Comment:
    header = struct.pack("<HHII4I", 0x4001, flags, 28, 16, 0xDBC01002, 0, dpi, dpi)
    return variable.Comment(b"EMF+" + header)


def test_comments_never_draw():
    records = [emf_plus(1), variable.Comment(b"GDIC" + bytes(4)), variable.Comment(b"")]
    assert run(records) == ([], ())


def test_emf_plus_without_a_fallback_is_reported():
    _, omissions = run([emf_plus(0), RECTANGLE])
    assert [(o.record_index, o.reason) for o in omissions] == [
        (0, 'EMF+ drawing without a GDI fallback needs playback="gdi+"')
    ]


@pytest.mark.parametrize("records", [(emf_plus(0, dpi=0),), (variable.Comment(b""), emf_plus(0))])
def test_a_header_gdi_plus_does_not_accept_leaves_a_plain_emf(records):
    # GDI+ plays such a file as GDI does, so nothing of it is missing.
    calls, omissions = run([*records, RECTANGLE])
    assert [call.name for call in calls] == ["rectangle"]
    assert omissions == ()


RECTANGLE = fixed.Rectangle(0, 0, 1, 1)


@pytest.mark.parametrize(
    "record",
    [
        UnknownRecord(0x7777, b""),  # A type playback does not know.
        UnknownRecord(103, b""),  # Types playback never checks.
        UnknownRecord(104, bytes(3 * 4)),
        UnknownRecord(107, bytes(40)),  # The one reserved type that is checked, when it is long enough.
        UnknownRecord(117, b""),
        UnknownRecord(31, bytes(4)),  # The fixed map modes ignore extent scaling first.
        UnknownRecord(22, struct.pack("<3I", 6, 1, 2)),  # One-value records may be longer.
        fixed.SetColorAdjustment(24, 0, 0, 10000, 10000, 10000, 0, 0, 0, 0, 0, 0),  # White below its range.
        fixed.SetMiterLimit(0),
        variable.PolyBezier((0, 0, 0, 0), ()),
    ],
)
def test_playback_continues_after_records_gdi_ignores_or_fails(record):
    dc = RasterContext(8, 8, trace_calls=True)
    assert play(Metafile.build([record, RECTANGLE], frame=UNIT_FRAME), dc, strict=True, rect=(0, 0, 8, 8)) == ()
    assert dc.calls[-1].name == "rectangle"


@pytest.mark.parametrize(
    "record",
    [
        UnknownRecord(43, bytes(12)),  # Too short,
        UnknownRecord(43, bytes(20)),  # and too long.
        UnknownRecord(86, struct.pack("<4iI", 0, 0, 0, 0, 3) + bytes(8)),
        UnknownRecord(86, struct.pack("<4iI", 0, 0, 0, 0, 1) + bytes(8)),
        fixed.SetColorAdjustment(20, 0, 0, 10000, 10000, 10000, 0, 10000, 0, 0, 0, 0),
        UnknownRecord(97, struct.pack("<4iIffi", 0, 0, 0, 0, 1, 1, 1, -1)),
        UnknownRecord(107, bytes(36)),
    ],
)
def test_playback_stops_at_records_that_fail_the_size_check(record):
    calls, omissions = run([RECTANGLE, record, RECTANGLE], strict=True)
    assert [call.name for call in calls] == ["rectangle"]
    assert omissions == ()


def test_figures_may_leave_points_unused():
    payload = struct.pack("<4iIII", 0, 0, 9, 9, 1, 4, 2) + struct.pack("<8h", 0, 0, 5, 5, 7, 7, 9, 9)
    calls, _ = run([UnknownRecord(90, payload)], strict=True)
    assert calls == [Call.make("poly_polyline", polylines=(((0, 0), (5, 5)),))]


def test_mutated_files_play_or_raise_playback_error():
    from test_emf_codec import CASES, mutations

    records = [case for case in CASES if not isinstance(case, variable.Eof)]
    seed = Metafile.build(records, frame=UNIT_FRAME).to_bytes()
    played = 0
    for data in mutations(seed, random.Random(0x91A7), 1500):
        try:
            metafile = Metafile.from_bytes(data)
        except FormatError:
            continue
        try:
            play(metafile, TraceContext())
        except PlaybackError:
            continue
        played += 1
    assert played > 100


# Values at the ends of the ranges that record fields and floats have.
EXTREMES = (
    *(0, 1, 2, 255, 0x7FFF, 10**5, 10**7, 2**27, 2**28, 2**31 - 1, 2**31, 2**32 - 10**7, 2**32 - 1),
    *(
        struct.unpack("<I", struct.pack("<f", value))[0]
        for value in (float("nan"), float("inf"), float("-inf"), 1e30, 3e38, 1e-30, -1e5, -1.0)
    ),
)


def test_extreme_values_in_drawing_records_raise_only_documented_errors():
    root = Path(__file__).parents[2]
    fonts = FontCollection(FontFace.from_path(path) for path in sorted((root / "fonts").glob("*.ttf")))
    names = (
        "extreme-*",
        "malformed-*",
        "text-*-unit",
        "rot*-unit",
        "grad*-unit",
        "dashed*-unit",
        "alphablend*",
        "dib-*",
    )
    paths = sorted({path for name in names for path in (root / "compatibility/emf").glob(f"emf-{name}.emf")})
    files = [Metafile.from_bytes(path.read_bytes()) for path in paths if path.stat().st_size < 6000]
    assert len(files) > 20
    # The cells of the sheets of extreme and malformed records, as files of their own.
    for path in paths:
        if path.stem.startswith(("emf-extreme", "emf-malformed")):
            cells = [record for record in Metafile.from_bytes(path.read_bytes()).records if hasattr(record, "data")]
            files += [Metafile.from_bytes(embedded_metafile(cell)[1]) for cell in cells if embedded_metafile(cell)]
    rng = random.Random(0x61)
    outcomes = Counter()
    for _ in range(1500):
        metafile = rng.choice(files)
        records = list(metafile.records)
        for _ in range(rng.choice((1, 1, 2, 4))):
            index = rng.randrange(len(records))
            record = records[index]
            kind, data = struct.unpack_from("<I", record.to_bytes())[0], bytearray(record.to_bytes()[8:])
            for _ in range(rng.randint(1, 3) if data else 0):
                position = 4 * rng.randrange(min(len(data) // 4, 60))
                struct.pack_into("<I", data, position, rng.choice(EXTREMES))
            records[index] = UnknownRecord(kind, bytes(data))
        context = RasterContext(24, 24, fonts=fonts, trace_calls=False, limits=Limits(max_geometry_points=20_000))
        context._geometry_budget.bitmap_work = 1 << 22
        try:
            play(replace(metafile, records=tuple(records)), context, rect=(0, 0, 24, 24))
        except DrawingError:
            raise  # An effect must not fail part way through for a reason of its own.
        except (UnsupportedOperation, PlaybackError, FormatError) as error:
            outcomes[type(error).__name__] += 1
        else:
            outcomes["played"] += 1
    assert outcomes["played"] > 1000
    # A drawing budget runs out as a documented error too. Which random draws
    # reach one depends on the sheets in the pool, so a styled pen 2**31 wide
    # under a nearly degenerate transform is played on its own.
    huge_pen = [
        fixed.IntersectClipRect(0, 0, 16, 16),
        fixed.SetWorldTransform(-1.0, 0.0, 1.7e38, -1.00003, 12.0, 12.0),
        bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x10003, 2**31, 0, 255, 0),
        fixed.SelectObject(1),
        variable.Polyline((0, 0, 15, 15), ((2, 2), (12, 3), (3, 12))),
    ]
    context = RasterContext(24, 24, fonts=fonts, trace_calls=False, limits=Limits(max_geometry_points=20_000))
    with pytest.raises(ResourceLimitError):
        play(Metafile.build(huge_pen, frame=(0, 0, 2400, 2400)), context, rect=(0, 0, 24, 24))


def multiformats(embedded: bytes, output=(0, 0, 100, 100), signature=0x464D4520) -> variable.Comment:
    header = struct.pack("<II4iI", 0x43494447, 0x40000004, *output, 1)
    return variable.Comment(header + struct.pack("<4I", signature, 0x00010000, len(embedded), 44) + embedded)


def test_the_first_embedded_format_that_needs_no_later_version_plays():
    def played(*versions):
        files = [Metafile.build([fixed.SetPixelV(x, 0, 0)], frame=UNIT_FRAME).to_bytes() for x in range(len(versions))]
        at = 28 + 16 * len(files)
        offsets = [at + sum(map(len, files[:index])) for index in range(len(files))]
        entries = [
            struct.pack("<4I", 0x464D4520, version, len(data), offset)
            for version, data, offset in zip(versions, files, offsets, strict=True)
        ]
        header = struct.pack("<II4iI", 0x43494447, 0x40000004, 0, 0, 128, 128, len(files))
        calls, _ = run([variable.Comment(header + b"".join(entries + files))])
        return [call.kwargs["x"] for call in calls if call.name == "set_pixel"]

    assert played(0x10000, 0x10000) == [0]
    assert [played(version) for version in (0, 1, 0xFFFF)] == [[0]] * 3
    assert played(0x10001, 0x20000, 0xFFFFFFFF, 0x10000) == [3]
    assert played(0x10001) == []


def test_embedded_metafiles_play_into_their_output_rectangle():
    inner = Metafile.build([fixed.Rectangle(0, 0, 100, 100)], frame=(0, 0, 2000, 2000)).to_bytes()
    trace = TraceContext()
    play(Metafile.build([multiformats(inner)], frame=UNIT_FRAME), trace, rect=(0, 0, 128, 128))
    names = [call.name for call in trace.calls]
    # The nested playback runs inside a saved DC, resets it as a top-level
    # playback does, and the parent's transform is set again afterwards.
    nested = names[names.index("save_dc") :]
    assert nested[:3] == ["save_dc", "set_graphics_mode", "set_world_transform"]
    assert nested[3 : 3 + len(RESET_NAMES)] == RESET_NAMES
    assert nested[3 + len(RESET_NAMES) :] == ["rectangle", "restore_dc", "set_world_transform"]
    nested = [call for call in trace.calls if call.name == "set_world_transform"][1].kwargs
    # A 20 mm frame fitted to 100 logical units, under the 1:1 parent.
    assert nested["m11"] == pytest.approx(100 / (2000 / 100 * 1024 / 271), rel=1e-3)


@pytest.mark.parametrize("invalid", [0, 1])
def test_an_embedded_metafile_plays_up_to_an_invalid_record_size(invalid):
    inner = Metafile.build([fixed.Rectangle(0, 0, 9, 9), fixed.Ellipse(0, 0, 9, 9)], frame=UNIT_FRAME)
    data = bytearray(inner.to_bytes())
    at = data.index(inner.records[invalid].to_bytes())
    data[at + 4 : at + 8] = struct.pack("<I", 3)
    trace = TraceContext()
    omissions = play(Metafile.build([multiformats(bytes(data))], frame=UNIT_FRAME), trace, rect=(0, 0, 128, 128))
    names = [call.name for call in trace.calls]
    assert ("rectangle" in names) == (invalid > 0) and "ellipse" not in names
    assert ["Invalid record size" in omission.reason for omission in omissions] == [True]


@pytest.mark.parametrize(
    ("frame", "sizes"),
    [
        (EMPTY["frame"], {}),
        ((0, 0, -1, -1), {}),
        ((0, 0, -26, 2500), {}),
        ((0, 2500, 2500, 0), {}),
        ((2500, 2500, 0, 0), {}),
        (UNIT_FRAME, {"device": (0, 0), "millimetres": (0, 0)}),
    ],
)
def test_the_outer_file_goes_on_after_one_that_cannot_play(frame, sizes):
    metafile = Metafile.build([fixed.Rectangle(0, 0, 9, 9)], frame=frame)
    empty = multiformats(replace(metafile, header=replace(metafile.header, **sizes)).to_bytes())
    within = multiformats(Metafile.build([empty, fixed.Ellipse(0, 0, 9, 9)], frame=UNIT_FRAME).to_bytes())
    trace = TraceContext()
    metafile = Metafile.build([empty, within, fixed.SetPixelV(1, 1, 0)], frame=UNIT_FRAME)
    assert play(metafile, trace, strict=True, rect=(0, 0, 128, 128)) == ()
    names = [call.name for call in trace.calls]
    assert "rectangle" not in names and names[-1] == "set_pixel" and names.count("ellipse") == 1


def nested(levels, *records, handles=1):
    """Files within each other, the innermost with these records. Each draws a pixel after the one within it."""
    metafile = Metafile.build(records, frame=UNIT_FRAME)
    for level in range(levels):
        within = replace(metafile, header=replace(metafile.header, handle_count=handles)).to_bytes()
        after = fixed.SetPixelV(level % 32, 31, 0xFF)
        metafile = Metafile.build([multiformats(within, output=(0, 0, 128, 128)), after], frame=UNIT_FRAME)
    return metafile


def test_embedded_metafiles_nest_deeper_than_calls_in_python_can():
    levels = 3 * sys.getrecursionlimit()
    metafile = nested(
        levels, fixed.SelectObject(NULL_PEN), fixed.SelectObject(BLACK_BRUSH), fixed.Rectangle(0, 0, 9, 9)
    )
    context = RasterContext(32, 32)
    assert play(metafile, context, strict=True, rect=(0, 0, 128, 128)) == ()
    assert sorted(context.image.getcolors()) == [(32, (255, 0, 0)), (81, (0, 0, 0)), (911, (255, 255, 255))]


def test_embedded_metafiles_play_in_the_order_of_their_records():
    trace = TraceContext()
    play(nested(3), trace, rect=(0, 0, 128, 128))
    assert [call.kwargs["x"] for call in trace.calls if call.name == "set_pixel"] == [0, 1, 2]
    within = nested(1, fixed.Rectangle(0, 0, 9, 9)).to_bytes()
    trace = TraceContext()
    play(Metafile.build([multiformats(within)] * 2, frame=UNIT_FRAME), trace, rect=(0, 0, 128, 128))
    drawn = [call.name for call in trace.calls if call.name in ("rectangle", "set_pixel")]
    assert drawn == ["rectangle", "set_pixel"] * 2


def test_an_omission_says_once_that_it_is_in_an_embedded_metafile():
    unknown = fixed.AngleArc(0, 0, 5, 0.0, 90.0)

    class Backend(TraceContext):
        def invoke(self, call):
            if call.name == "angle_arc":
                raise UnsupportedOperation("No arcs")
            return super().invoke(call)

    (omission,) = play(nested(3, unknown), Backend(), rect=(0, 0, 128, 128))
    assert (omission.record_index, omission.reason) == (0, "Embedded metafile: No arcs")
    with pytest.raises(UnsupportedOperation, match="^Record 0: Embedded metafile: No arcs"):
        play(nested(3, unknown), Backend(), strict=True, rect=(0, 0, 128, 128))
    file = nested(3, unknown)  # The comment that has them all is a record of the file, and those within it are not.
    file = replace(file, records=(fixed.SetPixelV(1, 1, 0), *file.records))
    with pytest.raises(UnsupportedOperation, match="^Record 1: Embedded metafile: No arcs"):
        play(file, Backend(), strict=True, rect=(0, 0, 128, 128))
    (omission,) = play(nested(3, multiformats(bytes(200))), TraceContext(), rect=(0, 0, 128, 128))
    assert omission.reason.count("Embedded metafile: ") == 1


def test_the_work_and_the_memory_of_embedded_metafiles_are_limited():
    with pytest.raises(ResourceLimitError, match="work"):
        play(nested(200), RasterContext(16, 16, limits=Limits(max_bitmap_pixels=1)), rect=(0, 0, 128, 128))
    # A header of a hundred bytes can ask for a table of 65535 handles.
    with pytest.raises(ResourceLimitError, match="memory"):
        play(nested(1100, handles=65535), TraceContext(trace_calls=False), rect=(0, 0, 128, 128))


CLIP = fixed.IntersectClipRect(0, 0, 8, 128)


@pytest.mark.parametrize(
    "inner",
    [
        [CLIP],
        [CLIP, fixed.SaveDC()],
        [fixed.SaveDC(), CLIP, fixed.SaveDC()],
        [fixed.SaveDC(), fixed.SaveDC(), CLIP],
        [fixed.SaveDC(), fixed.RestoreDC(-1), fixed.RestoreDC(-1), CLIP],
        [fixed.SaveDC(), CLIP, UnknownRecord(fixed.Rectangle.kind, bytes(4))],
    ],
    ids=["none", "one-open", "two-open", "two-open-first", "restored-too-often", "ended-early"],
)
def test_an_embedded_metafile_leaves_the_outer_file_its_save_levels(inner):
    outer = [
        fixed.CreateBrushIndirect(1, 0, 0x0000FF, 0),
        fixed.CreateBrushIndirect(2, 0, 0x00FF00, 0),
        fixed.SelectObject(NULL_PEN),
        fixed.SelectObject(1),
        fixed.SaveDC(),
        fixed.SelectObject(2),
        multiformats(Metafile.build(inner, frame=UNIT_FRAME).to_bytes(), output=(0, 0, 128, 128)),
        fixed.Rectangle(0, 0, 33, 17),
        fixed.RestoreDC(-1),
        fixed.Rectangle(0, 16, 33, 33),
    ]
    context = RasterContext(32, 32)
    assert play(Metafile.build(outer, frame=UNIT_FRAME), context, rect=(0, 0, 128, 128)) == ()
    assert context.image.crop((0, 0, 32, 16)).getcolors() == [(512, (0, 255, 0))]
    assert context.image.crop((0, 16, 32, 32)).getcolors() == [(512, (255, 0, 0))]


def test_text_before_any_font_is_selected_takes_the_default_font():
    faces = [FontFace.from_path(Path(__file__).parents[2] / f"fonts/{name}.ttf") for name in ("system", "layout")]
    string = "AB".encode("utf-16-le") + struct.pack("<2I", 12, 12)
    words = text.ExtTextOutW((0, 0, -1, -1), 2, 0.0, 0.0, 2, 2, 2, 76, 0, (0, 0, -1, -1), 80, string)
    embedded = multiformats(Metafile.build([words], frame=UNIT_FRAME).to_bytes(), output=(0, 0, 128, 128))

    def select(height, face_name):
        name = face_name.encode("utf-16-le").ljust(64, b"\0")
        return variable.ExtCreateFontIndirectW(1, LogFont(height=height, face_name=name)), fixed.SelectObject(1)

    def drawn(*records, **options):
        context = RasterContext(64, 64, fonts=FontCollection(faces, **options))
        assert play(Metafile.build(records, frame=UNIT_FRAME), context, rect=(0, 0, 128, 128)) == ()
        return context.image.tobytes()

    large = select(-40, "Pillow WMF Test")
    system = drawn(fixed.SelectObject(SYSTEM_FONT), words)
    assert drawn(words) == drawn(embedded) == drawn(*large, embedded) == system
    assert drawn(*large, words) != system
    # The caller's default stands in for it, in an embedded file too.
    configured = drawn(*select(-20, "Pillow WMF Test"), words)
    options = {"default_font": FontRequest(height=-20, face_name="Pillow WMF Test")}
    assert drawn(words, **options) == drawn(*large, embedded, **options) == configured != system


@pytest.mark.parametrize("values", [(700, 150), (700 << 16, 150 << 16), (1000, 300), (700,), (700, 150, *(5,) * 14)])
def test_the_axis_values_of_a_font_record_change_nothing(values):
    fonts = FontCollection([FontFace.from_path(Path(__file__).parents[2] / "fonts/axes.ttf")])
    font = LogFont(height=-40, face_name="Pillow WMF Axes".encode("utf-16-le").ljust(64, b"\0"))
    string = "AB".encode("utf-16-le")
    words = text.ExtTextOutW((0, 0, -1, -1), 2, 0.0, 0.0, 2, 2, 2, 76, 0, (0, 0, -1, -1), 0, string)

    def played(*values):
        design = bytes(256) + struct.pack(f"<II{len(values)}i", 0x08007664, len(values), *values)
        records = [variable.ExtCreateFontIndirectW(1, font, design), fixed.SelectObject(1), words]
        metafile = Metafile.build(records, frame=UNIT_FRAME)
        context, trace = RasterContext(64, 64, fonts=fonts), TraceContext()
        for target in context, trace:
            assert play(metafile, target, rect=(0, 0, 128, 128)) == ()
        return trace.calls, context.image.tobytes()

    calls, picture = played(*values)
    assert (calls, picture) == played()
    assert set(picture) > {0xFF}


def test_comments_without_an_enhanced_metafile_format_do_not_play():
    inner = Metafile.build([fixed.Rectangle(0, 0, 100, 100)], frame=(0, 0, 2000, 2000)).to_bytes()
    trace = TraceContext()
    play(Metafile.build([multiformats(inner, signature=0)], frame=UNIT_FRAME), trace, rect=(0, 0, 128, 128))
    assert "rectangle" not in [call.name for call in trace.calls]


def test_right_to_left_layout_mirrors_the_playback_transform():
    trace = TraceContext()
    records = [fixed.SetLayout(1), fixed.Rectangle(0, 0, 9, 9), fixed.SetLayout(0)]
    play(Metafile.build(records, frame=UNIT_FRAME), trace, rect=(0, 0, 128, 128))
    transforms = [call.kwargs for call in trace.calls if call.name == "set_world_transform"]
    # Native playback mirrors about the reference device width, not the DC;
    # the DC's own layout is never set.
    assert [(t["m11"], t["dx"]) for t in transforms] == [(1.0, 0.0), (-1.0, 1023.0), (1.0, 0.0)]
    assert "set_layout" not in [call.name for call in trace.calls]


@pytest.mark.parametrize(
    ("action", "name", "drawn"),
    [
        (1, b"", 1),  # CS_ENABLE without a profile stops native playback.
        (2, b"", 2),
        (3, b"", 2),
        (1, "sRGB Color Space Profile.icm\0\0".encode("utf-16-le"), 2),
    ],
)
def test_color_match_to_target_stops_playback_only_when_enabling_without_a_profile(action, name, drawn):
    from pillow_wmf.emf import system

    records = [
        fixed.Rectangle(0, 0, 1, 1),
        system.ColorMatchToTargetW(action, 0, name, b""),
        fixed.Rectangle(2, 2, 3, 3),
    ]
    calls, omissions = run(records)
    assert omissions == () and [call.name for call in calls].count("rectangle") == drawn


def test_culling_box_widens_by_the_header_density():
    from pillow_wmf.emf.player import culling_box
    from pillow_wmf.mapping import ReferenceDevice

    reference = Metafile.build([], frame=UNIT_FRAME).header
    dense = Metafile.build([], frame=UNIT_FRAME, device=ReferenceDevice((4096, 3072), (271, 203), dpi=None)).header
    assert culling_box((0, 0, 128, 128), reference) == (-1, -1, 129, 129)
    # Four reference-display pixels per metafile pixel: one more than four.
    assert culling_box((0, 0, 128, 128), dense) == (-5, -5, 133, 133)
    # Playback orders a reflected clip box before widening it.
    assert culling_box((128, 0, -38, 171), reference) == (-39, -1, 129, 172)


@pytest.mark.parametrize(
    ("layout", "window", "world", "clip", "expected"),
    [
        # GDI's float32 inverse rounds these halves up.
        (0, (224, 160), None, (1, 1, 2, 2), (2, 1, 3, 3)),
        (0, (128, 128), (0.5714286, 0.0, 0.0, 1.75, -0.5, 2.5), (1, 1, 2, 2), (3, 0, 5, 0)),
        # A reflection keeps the corners' order.
        (0, (-192, 192), None, None, (0, 0, -192, 192)),
        (0, (128, 128), (-0.75, 0.0, 0.0, 0.75, 100.0, 0.0), None, (133, 0, -38, 171)),
        # A rotation bounds the four corners.
        (0, (192, 192), (0.8, 0.6, -0.6, 0.8, 30.0, 0.0), (3, 5, 77, 91), (-16, -45, 150, 125)),
        # A mirrored layout moves left and right one unit on, in order.
        (1, (224, 224), None, None, (-1, 0, 223, 224)),
        (1, (128, 128), (2.5, 0.0, 0.0, 2.5, 3.0, 0.0), None, (0, 0, 51, 51)),
    ],
)
def test_clip_box_matches_native_rounding(layout, window, world, clip, expected):
    from pillow_wmf.objects import RegionGeometry
    from pillow_wmf.raster import RasterContext

    context = RasterContext(128, 128, trace_calls=False)
    context.set_map_mode(8)
    context.set_layout(layout)
    context.set_window_extent(*window)
    context.set_viewport_extent(128, 128)
    if world is not None:
        context.set_graphics_mode(2)
        context.set_world_transform(*world)
    if clip is not None:
        context.select_clip_region(context.create_region(RegionGeometry((clip,))))
    assert context.get_clip_box() == expected


def test_clip_box_maps_the_clip_back_to_logical_units():
    from pillow_wmf.raster import RasterContext

    context = RasterContext(100, 80, trace_calls=False)
    assert context.get_clip_box() == (0, 0, 100, 80)
    context.set_graphics_mode(2)
    context.set_world_transform(2.5, 0.0, 0.0, 2.5, 3.0, 0.0)
    assert context.get_clip_box() == (-1, 0, 39, 32)
    # A rotation bounds the four mapped corners.
    context.set_world_transform(0.8, 0.6, -0.6, 0.8, 30.0, 0.0)
    assert context.get_clip_box() == (-24, -42, 104, 82)
    context.intersect_clip_rect(200, 200, 300, 300)
    assert context.get_clip_box() is None


def test_regions_lose_the_fraction_of_the_fit():
    """ExtCreateRegion rounds its transform's offset, and under a turn each corner too."""
    half = (1.0, 0.0, 0.0, 1.0, 10.5, -3.25)
    assert fitted_rectangles([(0, 0, 4, 4)], half) == ((11, -3, 15, 1),)
    assert fitted_rectangles([(1, 1, 4, 4)], (0.5, 0.0, 0.0, 0.5, 0.4, -0.5)) == ((1, 0, 2, 1),)
    quarter = (0.0, 0.7, -0.7, 0.0, 20.4, 0.0)
    # From 13.7 to 17.9 across and from 1.4 to 7 down.
    assert fitted_outlines([(2, 3, 10, 9)], quarter).rectangles == ((14, 1, 18, 7),)
    assert fitted_outlines([], quarter).rectangles == ()


def one_bit(width, height, rows):
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 1, 0, 0, 0, 0, 0, 0) + b"\0\0\xff\0\xff\0\0\0"
    return info, bytes((width + 31) // 32 * 4 * rows)


def stretched(width, height, rows):
    info, bits = one_bit(width, height, rows)
    offsets = (80, len(info), 80 + len(info), len(bits))
    return bitmaps.StretchDIBits(0, 0, 0, 0, 0, 0, 0, 0, width, height, *offsets, 0, 0xCC0020, 8, 8, info + bits)


def test_short_bitmaps_are_completed_up_to_the_limit_of_the_backend():
    def source(record, limit):
        trace = TraceContext()
        if limit is not None:
            trace.limits = Limits(max_bitmap_pixels=limit)
        play(Metafile.build([record], frame=UNIT_FRAME), trace, rect=(0, 0, 128, 128))
        return trace.calls[-1].kwargs["source"].data

    whole, short = stretched(5000, 4000, 4000), stretched(5000, 4000, 2000)
    assert len(source(short, 10**8)) == len(source(whole, 10**8))
    # A bitmap is never too large for being stored, but beyond the limit nothing is
    # made of a size that is only declared; the backend refuses it.
    assert len(source(stretched(5000, 4000, 20), None)) < len(source(short, None)) == len(source(whole, None))
    context = RasterContext(8, 8, trace_calls=False, limits=Limits(max_bitmap_pixels=1000))
    for rows in (20, 40):
        with pytest.raises(ResourceLimitError, match="pixel limit"):
            play(Metafile.build([stretched(40, 40, rows)], frame=UNIT_FRAME), context, rect=(0, 0, 128, 128))


def packed(depth, *samples, usage=0, colors=()):
    """The header with its table, and eight rows of these samples, each two pixels wide."""
    row = [sample for sample in samples for _ in range(8 // len(samples))]
    data = encode_dib(8, 8, row * 8, depth=depth, colors=colors, color_usage=usage).data
    return data[: -8 * max(4, depth)], data[-8 * max(4, depth) :]


def patterned(usage, info, bits):
    """What a CreateMonoBrush and a pen with this bitmap draw: 1 is the background colour, None is no such object."""
    offsets = [(start, len(info), start + len(info), len(bits)) for start in (32, 56)]
    brush = bitmaps.CreateMonoBrush(1, usage, *offsets[0], info + bits)
    pen = bitmaps.ExtCreatePen(1, *offsets[1], 0x10000, 8, 3, usage, 0, (), bytes(4) + info + bits)
    fill = [fixed.SelectObject(NULL_PEN), fixed.Rectangle(0, 0, 9, 9)]
    line = [fixed.MoveToEx(-9, 4), fixed.LineTo(20, 4)]
    for record, drawing in ((brush, fill), (pen, line)):
        if not run([record], strict=True)[0]:
            yield None
            continue
        context = RasterContext(8, 8, background=(255, 0, 0), trace_calls=False)
        records = [record, fixed.SelectObject(1), *drawing]
        play(Metafile.build(records, frame=UNIT_FRAME), context, rect=(0, 0, 128, 128))
        row = [context.image.getpixel((x, 4)) for x in range(8)]
        assert set(row) <= {(0, 0, 0), (255, 255, 255)}
        yield [channel // 255 for channel, _, _ in row[1::2]]


BLACK, RED, WHITE = (0, 0, 0), (255, 0, 0), (255, 255, 255)
CONVERTED = [
    # The first white, or else the nearest to it.
    (0, packed(1, 0, 1, 1, 0, colors=(WHITE, RED)), [1, 0, 0, 1]),
    (0, packed(4, 0, 1, 2, 3, colors=(RED, WHITE, WHITE, RED)), [0, 1, 0, 0]),
    # Palette indexes by their colours in the default palette, even where a table has two that are light.
    (1, packed(1, 0, 1, 1, 0, usage=1, colors=(19, 0)), [1, 0, 0, 1]),
    (1, packed(8, 0, 1, 2, 3, usage=1, colors=(0, 19, 12, 16)), [0, 1, 1, 0]),
    # No table: the bits of a monochrome bitmap, and nothing of any other.
    (2, packed(1, 0, 1, 1, 0, usage=2), [0, 1, 1, 0]),
    (2, packed(8, 0, 1, 19, 255, usage=2), [0, 0, 0, 0]),
    # The pixels that have all the bits of the channels and no other.
    (0, packed(16, 0x7FFF, 0xFFFF, 0x7FFE, 0), [1, 0, 0, 0]),
    (0, packed(24, 0xFFFFFF, 0xFFFFFE, 0, 0xFFFFFF), [1, 0, 0, 1]),
    (0, packed(32, 0xFFFFFF, 0xFFFFFFFF, 0, 0xFFFFFF), [1, 0, 0, 1]),
    (2, packed(32, 0xFFFFFF, 0xFFFFFFFF, 0, 0xFFFFFF), [0, 0, 0, 0]),
]


@pytest.mark.parametrize("usage, blocks, expected", CONVERTED)
def test_bitmaps_that_become_monochrome(usage, blocks, expected):
    assert list(patterned(usage, *blocks)) == [expected] * 2


@pytest.mark.parametrize("usage, blocks, expected", CONVERTED)
@pytest.mark.parametrize("cls", [bitmaps.MaskBlt, bitmaps.PlgBlt])
def test_masks_become_monochrome(cls, usage, blocks, expected):
    assert masked(cls, usage, *blocks) == expected


def masked(cls, usage, info, bits, padding=0):
    """What a copy of white through this mask draws on black."""
    context = RasterContext(8, 8, background=(0, 0, 0), trace_calls=False)
    records = [masked_record(cls, usage, info, bits, padding=padding)]
    play(Metafile.build(records, frame=UNIT_FRAME), context, rect=(0, 0, 128, 128))
    return [context.image.getpixel((x, 4))[0] // 255 for x in range(1, 8, 2)]


def masked_record(cls, usage, info, bits, *, scale=(1.0, 1.0), padding=0):
    source = packed(24, 0xFFFFFF)
    lead = 8 + struct.calcsize("<" + cls.wire_layout)
    blocks, offsets = (*source, info, bits), []
    for block in blocks:
        offsets += [lead + sum(offsets[1::2]), len(block)]
    names = ("bitmap_offset", "bitmap_size", "bits_offset", "bits_size")
    names += ("mask_offset", "mask_size", "mask_bits_offset", "mask_bits_size")
    fields = dict.fromkeys(cls.fields, 0) | {"src_m11": scale[0], "src_m22": scale[1], "mask_usage": usage}
    fields |= dict(zip(names, offsets, strict=True))
    if cls is bitmaps.MaskBlt:
        fields |= {"width": 8, "height": 8, "rop": 0xAACC0020}
    else:
        fields |= {"x1": 8, "y2": 8, "src_width": 8, "src_height": 8}
    return cls(**fields, data=b"".join(blocks) + bytes(padding))


def test_bitmaps_that_become_no_monochrome_one():
    info, bits = packed(1, 0, 1, 1, 0, colors=(WHITE, RED))
    core = struct.pack("<IHHHH", 12, 8, 8, 1, 1) + bytes((255, 255, 255, 0, 0, 255, 0, 0))
    top_down = info[:8] + struct.pack("<i", -8) + info[12:]
    marked = struct.pack("<I", 0x20000000) + info[4:]
    for usage, header, data in (
        (0, core, bits),
        (0, top_down, bits),
        (0, marked, bits),
        (0, info[:40], bits),  # The table is missing.
        (1, info[:40], bits),
        (0, info, bits[:-4]),
    ):
        assert list(patterned(usage, header, data)) == [None, None]
    assert [masked(cls, 0, core, bits) for cls in (bitmaps.MaskBlt, bitmaps.PlgBlt)] == [[0] * 4] * 2


def compressed(*samples, colors):
    """As ``packed``, with 8 bits a pixel in runs; None is for pixels that the runs leave out."""
    row = b"".join(bytes((0, 2, 2, 0)) if sample is None else bytes((2, sample)) for sample in samples)
    bits = (row + bytes(2)) * 7 + row + bytes((0, 1))
    info, _ = packed(8, 0, colors=colors)
    return info[:16] + struct.pack("<II", 1, len(bits)) + info[24:], bits + bytes(-len(bits) % 4)


@pytest.mark.parametrize(
    "samples, expected",
    [
        ((0, 1, 2, 3), [1, 1, 0, 1]),  # The first white, and the lowest bit of any other.
        ((2, None, 0, 1), [0, 0, 1, 1]),
        ((4, 5, None, 254), [0, 1, 0, 0]),
    ],
)
def test_compressed_bitmaps_that_become_monochrome(samples, expected):
    blocks = compressed(*samples, colors=(WHITE, RED, WHITE, RED))
    assert list(patterned(0, *blocks)) == [expected] * 2
    assert [masked(cls, 0, *blocks) for cls in (bitmaps.MaskBlt, bitmaps.PlgBlt)] == [expected] * 2


@pytest.mark.parametrize("cls", [bitmaps.MaskBlt, bitmaps.PlgBlt])
def test_a_compressed_mask_of_a_number_of_bytes_that_is_no_multiple_of_four_draws_nothing(cls):
    info, bits = compressed(1, 1, 1, 1, colors=(RED, WHITE))
    assert masked(cls, 0, info, bits) == [1] * 4
    for more in (1, 2, 3):
        assert masked(cls, 0, info, bits + bytes(more), padding=4 - more) == [0] * 4


@pytest.mark.parametrize(
    "usage, colors, expected",
    [
        # The first entry if it is light, and the lowest bit of any other.
        (1, (19, 0, 0, 18), [1, 1, 0, 1]),
        (1, (0, 19, 19, 1), [0, 1, 0, 1]),
        (1, (4, 0, 0, 0), [0, 1, 0, 1]),
        (1, (8, 0, 19, 10), [1, 1, 0, 1]),
        (1, (8, 0), [1, 1, 0, 1]),
        (2, (), [0, 0, 0, 0]),
    ],
)
def test_compressed_palette_indexes_that_become_monochrome(usage, colors, expected):
    info, bits = compressed(0, 1, 2, 3, colors=(WHITE,))
    table = struct.pack(f"<{len(colors)}H", *colors)
    blocks = info[:32] + struct.pack("<I", len(colors)) + info[36:40] + table, bits
    assert list(patterned(usage, *blocks)) == [expected] * 2
    assert [masked(cls, usage, *blocks) for cls in (bitmaps.MaskBlt, bitmaps.PlgBlt)] == [expected] * 2


@pytest.mark.parametrize("size", (40, 52))
@pytest.mark.parametrize("bits, white", ((8, (1, 0, 0, 0)), (10, (0, 1, 0, 0))))
def test_white_as_the_masks_of_a_header_have_it_becomes_white(size, bits, white):
    """With 10 bits a channel that is not the pixel with all of them, as white has only 8."""
    masks = [(1 << bits) - 1 << bits * channel for channel in (2, 1, 0)]
    full = sum(masks)
    info, pixels = packed(32, full, 0x3FCFF3FC if bits == 10 else 0xFEFEFE, masks[0], 0)
    fields = info[4:16] + struct.pack("<I", 3) + info[20:40] + struct.pack("<3I", *masks)
    assert list(patterned(0, struct.pack("<I", size) + fields, pixels)) == [list(white)] * 2


@pytest.mark.parametrize("scale", ((0.0, 1.0), (1.0, 0.0)))
@pytest.mark.parametrize("cls", [bitmaps.MaskBlt, bitmaps.PlgBlt])
def test_a_transfer_with_a_source_scale_of_zero_fails(cls, scale):
    blocks = packed(1, 1, colors=(BLACK, WHITE))
    assert run([masked_record(cls, 0, *blocks)], strict=True)[0]
    assert not run([masked_record(cls, 0, *blocks, scale=scale)], strict=True)[0]


@pytest.mark.parametrize(
    "rop, with_mask, transform, drawn",
    [
        (0xAAF00021, False, {"src_m12": 0.5, "src_m21": 0.25}, True),
        (0xAAF00021, False, {"src_m22": 0.0}, False),
        (0xAACC0020, False, {"src_m12": 0.5, "src_m21": 0.25}, False),
        (0xAAF00021, True, {"src_m12": 0.5, "src_m21": 0.25}, False),
    ],
)
def test_a_mask_transfer_that_reads_no_source_fails_only_if_that_has_no_size(rop, with_mask, transform, drawn):
    record = masked_record(bitmaps.MaskBlt, 0, *packed(1, 1, colors=(BLACK, WHITE)))
    if not with_mask:
        names = "mask_offset", "mask_size", "mask_bits_offset", "mask_bits_size"
        record = replace(record, **dict.fromkeys(names, 0), data=record.data[: record.bitmap_size + record.bits_size])
    calls, _ = run([replace(record, rop=rop, **transform)])
    assert [call.name for call in calls] == ["mask_blt"] * drawn


def test_monochrome_brushes_beyond_what_a_pattern_holds():
    def played(width, height, limit=None):
        info, bits = one_bit(width, height, height)
        brush = bitmaps.CreateMonoBrush(1, 0, 32, len(info), 32 + len(info), len(bits), info + bits)
        trace = TraceContext()
        if limit is not None:
            trace.limits = Limits(max_bitmap_pixels=limit)
        return play(Metafile.build([brush], frame=UNIT_FRAME), trace, rect=(0, 0, 128, 128))

    assert played(40, 20) == ()
    with pytest.raises(ResourceLimitError, match="40000x1"):
        played(40000, 1)
    with pytest.raises(ResourceLimitError, match="40x20"):
        played(40, 20, limit=799)
