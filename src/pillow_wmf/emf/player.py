"""Translate EMF records to backend calls without rasterizing or decoding text.

Playback follows PlayEnhMetaFile: the backend is put in GM_ADVANCED, and the
metafile's mapping records become one world transform that also fits the
picture frame to the target rectangle (see ``transform``). Other records
translate only where their meaning matches an existing GDI call; the rest
are reported as omissions, so a caller can tell a complete rendering from a
partial one. Comments never draw; EMF+ drawing is reported only when a file
has no GDI fallback for it. What draws nothing goes to a backend that
``keeps_undrawn``, the recorder of an EMF, and is reported if it can't.
"""

import struct
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache

from ..binary import FormatError, Limits, ResourceLimitError
from ..clip import outline_region, region_outlines
from ..constants import (
    ALTERNATE,
    BLACKONWHITE,
    BS_DIBPATTERN,
    BS_DIBPATTERNPT,
    BS_PATTERN,
    ETO_CLIPPED,
    ETO_GLYPH_INDEX,
    ETO_IGNORELANGUAGE,
    ETO_NO_RECT,
    ETO_OPAQUE,
    ETO_PDY,
    ETO_REVERSE_INDEX_MAP,
    GM_ADVANCED,
    OPAQUE,
    R2_COPYPEN,
    RGN_COPY,
    SRCCOPY,
    STOCK_OBJECT,
)
from ..dib_header import RUNS, DIBHeader, dib_header, with_fields
from ..gdi import GDI, Handle, UnsupportedOperation
from ..limits import (
    MAX_EMBEDDED_BYTES,
    METAFILE_BYTE_WORK,
    METAFILE_RECORD_WORK,
    METAFILE_WORK,
    PLAYER_BYTES,
    SLOT_BYTES,
)
from ..mapping import IDENTITY_TRANSFORM, Mapping
from ..mapping import fixed as to_fixed
from ..numeric import float32, int32, wrapped_pixel
from ..objects import (
    BitmapData,
    EncodedText,
    FontRequest,
    GlyphIndices,
    PaletteEntries,
    PaletteUpdate,
    PlayedSource,
    RegionGeometry,
    RegionOutline,
    UnicodeText,
)
from ..paint import uses_source
from ..playback import DrawingError, Omissions, PlaybackError, Player, SaveLevels
from ..playback import Omission as Omission
from ..text_preparation import TEXT_OPTIONS
from . import bitmaps, fixed, system, text, variable
from .constants import CREATION_TYPES, SIGNATURE, CommentIdentifier, PublicComment, RecordType, public_comment
from .dib import (
    DEFAULT_MEMORY_BITMAP,
    DIB_PAL_INDICES,
    DIB_RGB_COLORS,
    UNREAD_BITMAP,
    Fails,
    UnsizedLines,
    complete_dib,
    compression_of,
    dib_height,
    has_two_bits,
    info_header,
    is_device_header,
    mask_dib,
    mono_pattern,
    mono_pen_dib,
    pen_dib,
    record_dib,
    scan_band,
    source_dib,
    source_rectangle,
)
from .file import VERSION, Metafile
from .objects import region_rectangles
from .records import UnknownRecord, interpret_record, record_type
from .transform import PlaybackTransform, frame_pixels, natural_size
from .validation import accepted

CS_ENABLE = 1
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

# Records with no effect on a bitmap DC's output, established against native
# references: colour management, font linking, OpenGL and escapes. Windows
# records what a program draws with OpenGL but plays none of it, so nothing
# counts as missing here. ``render`` gives a warning of it.
#
# A backend that ``keeps_undrawn`` gets the calls of some. These have none that
# Windows records again when it plays them.
UNKEPT_RECORDS = (
    fixed.ForceUFIMapping,
    system.ColorMatchToTargetW,
    system.SetLinkedUFIs,
    system.GlsRecord,
    system.GlsBoundedRecord,
    system.PixelFormat,
    system.DrawEscape,
    system.ExtEscape,
)


# The translations of records give the calls that each stands for, as names and
# arguments. They give none for a record that fails natively without drawing.


def _direct(name, *fields, **renamed):
    parameters = dict(zip(fields, fields, strict=True)) | renamed

    def translate(record):
        yield name, {parameter: getattr(record, field) for parameter, field in parameters.items()}

    return translate


_pat_blt = _direct("pat_blt", "x", "y", "width", "height", "rop")


def _create_font(record):
    font = record.font
    arguments = {
        "font": FontRequest(
            font.height,
            font.width,
            font.escapement,
            font.orientation,
            font.weight,
            font.italic,
            font.underline,
            font.strikeout,
            font.charset,
            font.out_precision,
            font.clip_precision,
            font.quality,
            font.pitch_and_family,
            font.face,
        )
    }
    yield "create_font", arguments


def _source_blit(record):
    stretch = isinstance(record, bitmaps.StretchBlt)
    width, height = (record.src_width, record.src_height) if stretch else (record.width, record.height)
    source = _source_rectangle(record, record.src_x, record.src_y, width, height)
    if not record.bitmap_size or not uses_source(record.rop):
        # A recorded PatBlt is a BitBlt without a source bitmap. As a BitBlt, a source-less StretchBlt fills with the
        # brush. A bitmap that the operation does not read may hold anything, and have any transform.
        if stretch and record.bitmap_size and source:
            names = ("x", "y", "width", "height", "rop")
            sizes = zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True)
            yield "dib_stretch_blt", {**{name: getattr(record, name) for name in names}, **dict(sizes), "source": None}
        else:
            yield from _pat_blt(record)
        return
    if source is None:
        return
    arguments = {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        "src_x": source[0],
        "src_y": source[1],
        "rop": record.rop,
        "source": PlayedSource.of(record, source_dib(record)),
    }
    if stretch or source[2:] != (record.width, record.height):
        yield "dib_stretch_blt", arguments | {"src_width": source[2], "src_height": source[3]}
    else:
        yield "dib_bit_blt", arguments


def _source_rectangle(record, x, y, width, height):
    return source_rectangle(tuple(getattr(record, name) for name in bitmaps.SOURCE_XFORM), x, y, width, height)


def _blend_source(record):
    """The source rectangle of a blend. Its transform does not make up for recorded sizes that are negative."""
    recorded = record.src_x, record.src_y, record.src_width, record.src_height
    mapped = _source_rectangle(record, *recorded)
    return mapped if mapped is None or min(recorded[2:]) >= 0 else recorded


def _transparent_blt(record):
    source = _blend_source(record)
    if source is None:
        return
    arguments = {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        **dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True)),
        "transparent": record.transparent,
        "source": PlayedSource.of(record, source_dib(record)),
    }
    yield "transparent_blt", arguments


def _gradient_fill(record):
    yield "gradient_fill", {"mode": record.mode, "vertices": record.vertices, "meshes": record.shapes}


def _alpha_blend(record):
    source = _blend_source(record)
    if source is None:
        return
    bitmap, drawn = source_dib(record), None
    height = dib_height(record.bitmap_info)
    if not (source[2] and source[3]) and record.src_width and record.src_height and height is not None:
        # The stretch of a source the transform leaves no pixels of paints
        # nothing into the buffer it blends from, which stays black. As for
        # any blend, the source has to lie inside the bitmap.
        constant, alpha = record.blend >> 16 & 255, record.blend >> 24
        x, y, across, down = source
        width = DIBHeader.read(record.bitmap_info).width
        inside = min(source) >= 0 and x + across <= width and y + down <= abs(height)
        if record.blend & 0x100 or not inside or (constant == 255 and not alpha):
            return
        source = 0, 0, 1, 1
        drawn = BitmapData("dib", dib_header(1, 1, 32) + bytes(4))
    arguments = {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        **dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True)),
        "blend": record.blend,
        "source": PlayedSource.of(record, bitmap, drawn),
    }
    yield "alpha_blend", arguments


def _mask_blt(record, limit):
    source = (record.src_x, record.src_y, record.width, record.height)
    if record.bitmap_size:
        mapped = _source_rectangle(record, *source)
        if mapped is None:
            # A source that is turned fails only where it is read, unlike one without a width or height.
            flat = record.src_m11 * record.src_m22 == record.src_m12 * record.src_m21
            if flat or record.mask_size or uses_source(record.rop & 0xFFFFFF):
                return
        source = mapped or source
    if not record.bitmap_size:
        bitmap = None
    elif uses_source(record.rop & 0xFFFFFF) or (record.mask_size and uses_source(record.rop >> 8 & 0xFF0000)):
        bitmap = PlayedSource.of(record, source_dib(record))
    else:
        bitmap = PlayedSource.of(record, UNREAD_BITMAP)  # The record's own may be damaged.
    # The mask covers the mapped source rectangle and stretches with it.
    sized = {} if source[2:] == (record.width, record.height) else {"src_size": source[2:]}
    arguments = {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        "src_x": source[0],
        "src_y": source[1],
        "rop": record.rop,
        "source": bitmap,
        **mask_dib(record, limit),
        "mask_x": record.mask_x,
        "mask_y": record.mask_y,
        **sized,
    }
    yield "mask_blt", arguments


def _color_adjustment(record):
    if record.size != 24:
        raise Fails
    arguments = {
        "flags": record.values,
        "illuminant": record.illuminant_index,
        "red_gamma": record.red_gamma,
        "green_gamma": record.green_gamma,
        "blue_gamma": record.blue_gamma,
        "black": record.reference_black,
        "white": record.reference_white,
        "contrast": record.contrast,
        "brightness": record.brightness,
        "colorfulness": record.colorfulness,
        "tint": record.red_green_tint,
    }
    yield "set_color_adjustment", arguments


def _plg_blt(record, limit):
    if not record.bitmap_size:
        raise Fails
    rectangle = (record.src_x, record.src_y, record.src_width, record.src_height)
    source = _source_rectangle(record, *rectangle)
    if source is None:
        return
    arguments = {
        "points": ((record.x0, record.y0), (record.x1, record.y1), (record.x2, record.y2)),
        **dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True)),
        "source": PlayedSource.of(record, source_dib(record)),
        **mask_dib(record, limit),
        "mask_x": record.mask_x,
        "mask_y": record.mask_y,
    }
    yield "plg_blt", arguments


def _played(record, source: BitmapData) -> BitmapData:
    return source if isinstance(source, UnsizedLines) else PlayedSource.of(record, source)


def _stretch_dib(record, limit):
    if not record.bitmap_size:
        if uses_source(record.rop):
            raise Fails
        yield from _pat_blt(record)
        return
    if uses_source(record.rop) and has_two_bits(record.bitmap_info):
        raise Fails
    source = complete_dib(record_dib(record, info_header(record.bitmap_info, record.usage)), record.usage, limit)
    arguments = {
        "x": record.x,
        "y": record.y,
        "width": record.width,
        "height": record.height,
        "src_x": record.src_x,
        "src_y": record.src_y,
        "src_width": record.src_width,
        "src_height": record.src_height,
        "rop": record.rop,
        "color_usage": record.usage,
        "source": _played(record, source),
    }
    yield "stretch_dib", arguments


def _create_mono_brush(record, limit):
    """CreateMonoBrush is CreatePatternBrush on a monochrome bitmap."""
    yield "create_pattern_brush", {"bitmap": mono_pattern(record, limit)}


def _set_dib_to_device(record):
    """Native playback stretches the bitmap by the frame fit alone; its size is in pixels of the reference device.

    A record carrying every scan line plays exactly as a SRCCOPY stretch of
    the whole source rectangle. So does a partial band, as a bitmap of its
    own; rows of the rectangle outside the band draw nothing.
    """
    if not record.bitmap_size or not is_device_header(record.bitmap_info):
        raise Fails
    height, src_y = dib_height(record.bitmap_info), record.src_y
    if record.start_scan == 0 and height and record.scan_count >= abs(height):
        info = record.bitmap_info
        if compression_of(info) in RUNS:
            if height < 0:
                raise Fails  # GDI cannot realize a top-down compressed DIB.
            if not DIBHeader.read(info).image_size:
                # An unsized stream is sized by the record's bits.
                info = with_fields(info, image_size=len(record.bits))
        source = record_dib(record, info)
    else:
        band = scan_band(record)
        if band is None:
            return
        source, rows, end = band
        # The band's row that the bottom of the source rectangle lies on.
        offset = end - record.src_y - record.src_height
        if not (-record.src_height < offset < rows):
            return
        src_y = rows - offset - record.src_height
    arguments = {
        "x": record.x,
        "y": record.y,
        "width": record.src_width,
        "height": record.src_height,
        "src_x": record.src_x,
        "src_y": src_y,
        "src_width": record.src_width,
        "src_height": record.src_height,
        "rop": SRCCOPY,
        "color_usage": record.usage,
        "source": _played(record, source),
    }
    yield "stretch_dib", arguments


def _ext_create_pen(record, limit):
    """A pen with its LOGBRUSH; pattern pens carry the record's bitmap, whose colour usage is the LOGBRUSH colour.

    Playback creates no DIB pattern pen with DIB_PAL_INDICES, whatever its depth.
    """
    color, bitmap = record.color, None
    if record.brush_style in (BS_DIBPATTERN, BS_DIBPATTERNPT):
        if color == DIB_PAL_INDICES:
            raise Fails
        bitmap = pen_dib(record) if record.bitmap_size else None
    elif record.brush_style == BS_PATTERN and record.bitmap_size:
        color, bitmap = DIB_RGB_COLORS, mono_pen_dib(record, limit)
    arguments = {
        "style": record.style,
        "width": record.width,
        "color": color,
        "brush_style": record.brush_style,
        "hatch": record.hatch,
        "entries": tuple(record.style_entries),
        "bitmap": bitmap,
    }
    yield "ext_create_pen", arguments


def _texts(record, *texts):
    """Draw each of ``texts``, given as arguments.

    Native playback sizes a GM_COMPATIBLE record's font by the scales it was recorded with, then clears them.
    """
    compatible = record.graphics_mode != GM_ADVANCED
    if compatible:
        yield "set_font_xform", {"x_scale": record.ex_scale, "y_scale": record.ey_scale}
    for arguments in texts:
        yield "ext_text_out", arguments
    if compatible:
        yield "set_font_xform", {"x_scale": None, "y_scale": None}


def _text_arguments(x, y, value, options, rectangle, advances):
    # Playback passes these through; GDI ignores them.
    options &= ~(ETO_NO_RECT | ETO_REVERSE_INDEX_MAP)
    return {
        "x": x,
        "y": y,
        "text": value,
        "options": options,
        "rectangle": rectangle if options & (ETO_OPAQUE | ETO_CLIPPED) else None,
        "advances": advances,
    }


def utf16_text(data, options):
    """What the 16-bit units of a wide text function are: characters, or glyph indices if ``options`` say so."""
    if options & ETO_GLYPH_INDEX:
        return GlyphIndices(struct.unpack(f"<{len(data) // 2}H", data))
    return UnicodeText.from_utf16(data)


def _ext_text_out(record):
    options = record.options
    advances = record.advances
    if isinstance(record, text.ExtTextOutW):
        value = utf16_text(record.text, options)
    elif options & ETO_GLYPH_INDEX:
        # ExtTextOutA reads WORD glyph indices, as many as the record holds.
        size = len(record.to_bytes())
        count = min(record.chars, max(0, size - record.string_offset) // 2)
        data = record.record_bytes(record.string_offset, 2 * count)
        value = GlyphIndices(struct.unpack(f"<{count}H", data))
        advances = advances[: count * (2 if options & ETO_PDY else 1)]
    else:
        value = EncodedText(record.text)
    return _texts(record, _text_arguments(record.x, record.y, value, options, record.rectangle, advances))


def _poly_text_out(record):
    """PolyTextOut draws each entry as ExtTextOut, always with its advances and never through the language pack."""
    texts = []
    for index, entry in enumerate(record.texts):
        if entry.options & ~TEXT_OPTIONS:
            break  # GDI rejects the entry and draws none after it. ExtTextOut records only pass ETO_NO_RECT.
        data = record.text(index) if entry.chars else b""
        if isinstance(record, text.PolyTextOutW):
            value = utf16_text(data, entry.options)
        elif entry.options & ETO_GLYPH_INDEX:
            value = GlyphIndices(tuple(data))
        else:
            value = EncodedText(data)
        advances = record.advances(index) if entry.chars else ()
        options = entry.options | ETO_IGNORELANGUAGE
        texts.append(_text_arguments(entry.x, entry.y, value, options, entry.rectangle, advances))
    return _texts(record, *texts)


def _small_text_out(record):
    """8-bit SmallTextOut characters and glyph indices widen to 16 bits, not through a code page.

    Without a rectangle there is nothing to fill or to clip to, and the text still draws.
    """
    data = record.text
    if record.options & text.SMALLTEXT_TYPE_ANSI:
        data = bytes(byte for low in data for byte in (low, 0))
    value = utf16_text(data, record.options)
    options = record.options & ~(ETO_NO_RECT | text.SMALLTEXT_TYPE_ANSI)
    if record.bounds is None:
        options &= ~(ETO_OPAQUE | ETO_CLIPPED)
    return _texts(record, _text_arguments(record.x, record.y, value, options, record.bounds, ()))


def _create_palette(record):
    yield "create_palette", {"palette": PaletteEntries(record.entries) if record.entries else None}


def _create_dib_pattern_brush(record):
    """The brush reads one packed DIB from the BitmapInfo block onwards."""
    bitmap = BitmapData("dib", info_header(record.bitmap_info, record.usage) + record.bits)
    yield "create_dib_pattern_brush", {"style": BS_DIBPATTERN, "color_usage": record.usage, "bitmap": bitmap}


def _create_color_space(record):
    if getattr(record, "data", b""):
        raise Fails  # The profile itself is there, which no call takes.
    yield "create_color_space", {"color_space": record.color_space}


def _set_icm_profile(record):
    if isinstance(record, system.SetICMProfileA):
        profile = record.name.partition(b"\0")[0]
    else:
        profile = record.name.decode("utf-16-le", "replace").partition("\0")[0]
    yield "set_icm_profile", {"profile": profile}


def _named_escape(record):
    driver = record.driver.decode("utf-16-le", "replace").partition("\0")[0]
    yield "named_escape", {"driver": driver, "escape_function": record.escape, "data": record.data}


def _set_arc_direction(record):
    if record.direction in (1, 2):  # The native function fails for other values.
        yield "set_arc_direction", {"direction": record.direction}


def _set_miter_limit(record):
    """Native recording truncates the limit to an integer; playback reads it back."""
    yield "set_miter_limit", {"limit": float(min(record.limit, 0xFFFFFF00))}  # The highest float in 32 bits.


RECTANGLE = ("left", "top", "right", "bottom")
RADIALS = ("start_x", "start_y", "end_x", "end_y")
TRANSLATIONS: dict[type, Callable] = {
    fixed.SetPixelV: _direct("set_pixel", "x", "y", "color"),
    fixed.SetMapperFlags: _direct("set_mapper_flags", "flags"),
    fixed.SetBkMode: _direct("set_background_mode", "mode"),
    fixed.SetPolyFillMode: _direct("set_polygon_fill_mode", "mode"),
    fixed.SetROP2: _direct("set_rop2", "mode"),
    fixed.SetStretchBltMode: _direct("set_stretch_mode", "mode"),
    fixed.SetTextAlign: _direct("set_text_alignment", "alignment"),
    fixed.SetTextColor: _direct("set_text_color", "color"),
    fixed.SetBkColor: _direct("set_background_color", "color"),
    fixed.OffsetClipRgn: _direct("offset_clip_region", "x", "y"),
    fixed.MoveToEx: _direct("move_to", "x", "y"),
    fixed.LineTo: _direct("line_to", "x", "y"),
    fixed.ExcludeClipRect: _direct("exclude_clip_rect", *RECTANGLE),
    fixed.IntersectClipRect: _direct("intersect_clip_rect", *RECTANGLE),
    fixed.CreatePen: _direct("create_pen", "style", "width", "color"),
    fixed.CreateBrushIndirect: _direct("create_brush", "style", "color", "hatch"),
    fixed.Ellipse: _direct("ellipse", *RECTANGLE),
    fixed.Rectangle: _direct("rectangle", *RECTANGLE),
    fixed.RoundRect: _direct("round_rect", *RECTANGLE, ellipse_width="corner_width", ellipse_height="corner_height"),
    fixed.Arc: _direct("arc", *RECTANGLE, *RADIALS),
    fixed.Chord: _direct("chord", *RECTANGLE, *RADIALS),
    fixed.Pie: _direct("pie", *RECTANGLE, *RADIALS),
    fixed.RealizePalette: _direct("realize_palette"),
    fixed.BeginPath: _direct("begin_path"),
    fixed.EndPath: _direct("end_path"),
    fixed.AbortPath: _direct("abort_path"),
    fixed.CloseFigure: _direct("close_figure"),
    fixed.FillPath: _direct("fill_path"),
    fixed.StrokePath: _direct("stroke_path"),
    fixed.StrokeAndFillPath: _direct("stroke_and_fill_path"),
    fixed.FlattenPath: _direct("flatten_path"),
    fixed.WidenPath: _direct("widen_path"),
    fixed.SelectClipPath: _direct("select_clip_path", "mode"),
    fixed.SetArcDirection: _set_arc_direction,
    fixed.ArcTo: _direct("arc_to", *RECTANGLE, *RADIALS),
    fixed.AngleArc: _direct("angle_arc", "x", "y", "radius", start="start_angle", sweep="sweep_angle"),
    fixed.SetMetaRgn: _direct("set_meta_region"),
    fixed.SetBrushOrgEx: _direct("set_brush_origin", "x", "y"),
    fixed.SetMiterLimit: _set_miter_limit,
    fixed.SetTextJustification: _direct("set_text_justification", "break_count", "break_extra"),
    variable.Polygon: _direct("polygon", "points"),
    variable.Polygon16: _direct("polygon", "points"),
    variable.Polyline: _direct("polyline", "points"),
    variable.Polyline16: _direct("polyline", "points"),
    variable.PolyPolygon: _direct("poly_polygon", polygons="figures"),
    variable.PolyBezier: _direct("poly_bezier", "points"),
    variable.PolyBezier16: _direct("poly_bezier", "points"),
    variable.PolyBezierTo: _direct("poly_bezier_to", "points"),
    variable.PolyBezierTo16: _direct("poly_bezier_to", "points"),
    variable.PolylineTo: _direct("polyline_to", "points"),
    variable.PolylineTo16: _direct("polyline_to", "points"),
    variable.PolyPolyline: _direct("poly_polyline", polylines="figures"),
    variable.PolyPolyline16: _direct("poly_polyline", polylines="figures"),
    variable.PolyDraw: _direct("poly_draw", "points", "types"),
    variable.PolyDraw16: _direct("poly_draw", "points", "types"),
    variable.PolyPolygon16: _direct("poly_polygon", polygons="figures"),
    variable.CreatePalette: _create_palette,
    variable.ExtCreateFontIndirectW: _create_font,
    bitmaps.BitBlt: _source_blit,
    bitmaps.StretchBlt: _source_blit,
    bitmaps.SetDIBitsToDevice: _set_dib_to_device,
    bitmaps.TransparentBlt: _transparent_blt,
    bitmaps.MaskBlt: _mask_blt,
    bitmaps.PlgBlt: _plg_blt,
    fixed.SetColorAdjustment: _color_adjustment,
    bitmaps.AlphaBlend: _alpha_blend,
    variable.GradientFill: _gradient_fill,
    bitmaps.StretchDIBits: _stretch_dib,
    bitmaps.CreateMonoBrush: _create_mono_brush,
    bitmaps.CreateDIBPatternBrushPt: _create_dib_pattern_brush,
    bitmaps.ExtCreatePen: _ext_create_pen,
    text.ExtTextOutA: _ext_text_out,
    text.ExtTextOutW: _ext_text_out,
    text.PolyTextOutA: _poly_text_out,
    text.PolyTextOutW: _poly_text_out,
    text.SmallTextOut: _small_text_out,
    fixed.SetICMMode: _direct("set_icm_mode", "mode"),
    system.CreateColorSpace: _create_color_space,
    system.CreateColorSpaceW: _create_color_space,
    system.SetICMProfileA: _set_icm_profile,
    system.SetICMProfileW: _set_icm_profile,
    system.NamedEscape: _named_escape,
}
# Those whose translations make a bitmap of the size that the record declares, and take the pixels it may have.
SIZED_RECORDS = (
    bitmaps.StretchDIBits,
    bitmaps.CreateMonoBrush,
    bitmaps.ExtCreatePen,
    bitmaps.MaskBlt,
    bitmaps.PlgBlt,
)


def calls_of(record, max_bitmap_pixels: int) -> list[tuple[str, dict[str, object]]]:
    """The calls that a record stands for. If its data is no good for one of them there are none."""
    limit = (max_bitmap_pixels,) if isinstance(record, SIZED_RECORDS) else ()
    try:
        return list(TRANSLATIONS[type(record)](record, *limit))
    except ResourceLimitError:
        raise
    except (Fails, FormatError):
        return []  # FormatError: offset-addressed data lies outside the record.


# The records that paint a region of their own.
REGION_CALLS = {
    variable.FillRgn: "fill_region",
    variable.FrameRgn: "frame_region",
    variable.InvertRgn: "invert_region",
    variable.PaintRgn: "paint_region",
}
# Records native playback skips when their bounds miss the clip box it reads
# before the first record.
CULLED_RECORDS = (
    bitmaps.AlphaBlend,
    bitmaps.BitBlt,
    bitmaps.MaskBlt,
    bitmaps.PlgBlt,
    bitmaps.SetDIBitsToDevice,
    bitmaps.StretchBlt,
    bitmaps.StretchDIBits,
    bitmaps.TransparentBlt,
    *REGION_CALLS,
)
# The reference display's resolution in pixels per millimetre.
REFERENCE_DENSITY = (float32(1024 / 271), float32(768 / 203))
AD_COUNTERCLOCKWISE = 1
# The stock objects native playback selects before the first record: the white
# brush, black pen, device default font and default palette.
RESET_OBJECTS = ((0, "select_object"), (7, "select_object"), (14, "select_object"), (15, "select_palette"))
# Attributes it resets after that.
RESET_ATTRIBUTES = (
    ("set_background_color", {"color": 0xFFFFFF}),
    ("set_text_color", {"color": 0}),
    ("set_text_character_extra", {"extra": 0}),
    ("set_background_mode", {"mode": OPAQUE}),
    ("set_polygon_fill_mode", {"mode": ALTERNATE}),
    ("set_rop2", {"mode": R2_COPYPEN}),
    ("set_stretch_mode", {"mode": BLACKONWHITE}),
    ("set_text_alignment", {"alignment": 0}),
    ("set_mapper_flags", {"flags": 0}),
    ("set_brush_origin", {"x": 0, "y": 0}),
    ("set_miter_limit", {"limit": 10.0}),
    ("set_text_justification", {"break_count": 0, "break_extra": 0}),
    ("set_arc_direction", {"direction": AD_COUNTERCLOCKWISE}),
    ("move_to", {"x": 0, "y": 0}),
)


def record_bounds(record):
    if isinstance(record, variable.RegionRecord):
        return record.bounds
    return record.bounds_left, record.bounds_top, record.bounds_right, record.bounds_bottom


def culling_box(box, header):
    """The clip box, ordered, widened by the margin native playback allows for rounding.

    Each axis widens by one logical unit, or by one more than the whole
    number of reference-display pixels per metafile device pixel when the
    metafile's device is denser.
    """
    left, right = sorted(box[0::2])
    top, bottom = sorted(box[1::2])
    margins = []
    for axis in range(2):
        density = float32(float32(header.device[axis]) / float32(header.millimetres[axis]))
        reference = REFERENCE_DENSITY[axis]
        margins.append(int(float32(density / reference)) + 1 if reference < density else 1)
    return left - margins[0], top - margins[1], right + margins[0], bottom + margins[1]


def culled(record, box) -> bool:
    """Whether a record's non-empty bounds lie wholly outside the culling box."""
    left, top, right, bottom = record_bounds(record)
    if right < left or bottom < top:
        return False
    return right < box[0] or box[2] < left or bottom < box[1] or box[3] < top


@lru_cache(maxsize=8)
def _region_mapping(fit) -> tuple[Mapping, Callable]:
    """The mapping of ExtCreateRegion's transform, and what gives 28.4 positions. It rounds the translation first."""
    mapping = Mapping.pixels(graphics_mode=GM_ADVANCED, world=(*fit[:4], 0.0, 0.0))
    dx, dy = (16 * to_fixed(offset / 16) for offset in fit[4:])
    return mapping, lambda points: [(x + dx, y + dy) for x, y in mapping.fixed_points(points)]


def fitted_rectangles(rectangles, fit):
    """Region rectangles are reference-device pixels; fit them like points. None if a corner is too far for that."""
    if tuple(fit) == IDENTITY_TRANSFORM:
        return rectangles
    mapping, positions = _region_mapping(fit)
    result = []
    for left, top, right, bottom in rectangles:
        corners = (left, top), (right, bottom)
        xs, ys = zip(*positions(corners), strict=True)
        if not mapping.converts(corners) or any(int32(value + 8) != value + 8 for value in (*xs, *ys)):
            return None
        xs, ys = sorted(map(wrapped_pixel, xs)), sorted(map(wrapped_pixel, ys))
        result.append((xs[0], ys[0], xs[1], ys[1]))
    return tuple(result)


def fitted_outlines(rectangles, fit) -> RegionOutline | None:
    """Region rectangles under a fit that turns, shears or moves them far: their outlines, filled like a polygon.

    Each corner goes to a whole pixel first. None if GDI cannot create the region.
    """
    mapping, positions = _region_mapping(fit)
    contours = []
    for loop in region_outlines(rectangles):
        calls = [loop] if mapping.converts(loop) else _converted_together(loop)
        contours.append([(16 * wrapped_pixel(x), 16 * wrapped_pixel(y)) for call in calls for x, y in positions(call)])
    region = outline_region(contours, loose=False)
    return region and RegionOutline(region)


def _converted_together(loop) -> list[list[tuple[int, int]]]:
    """The corners of an outline that GDI converts in one call.

    It starts with the two ends of the topmost side, each on its own. The ends
    of every other horizontal side come together.
    """
    sides = zip(range(len(loop)), loop, [*loop[1:], loop[0]], strict=True)
    _, _, first = min((y, min(x, end), index) for index, (x, y), (end, level) in sides if y == level)
    loop = loop[first:] + loop[:first]
    return [loop[:1], loop[1:2], *(loop[index : index + 2] for index in range(2, len(loop), 2))]


def emf_plus_only(metafile) -> bool:
    """Whether the file draws with EMF+ and gives GDI no fallback for it."""
    from .. import emfplus  # Never a module of it first: a thread that loads the whole then waits for this one.

    header = emfplus.validation.file_header(metafile)
    return header is not None and not header.dual


# What the reason of an omission in an embedded metafile starts with, however deep that is.
EMBEDDED = "Embedded metafile: "
# And that of a note of what a recording lacks.
LOST = "Not kept in the recording: "


def embedded_metafile(record: variable.Comment):
    """The output rectangle and EMF bytes of a GDIC multi-format comment, or None.

    The first format with the enhanced-metafile signature is used that needs
    no later version than 0x10000; offsets count from the start of the comment data.
    """
    data = record.data
    if len(data) < 28:
        return None
    identifier, kind, *output, count = struct.unpack_from("<II4iI", data)
    if identifier != CommentIdentifier.PUBLIC or kind != PublicComment.MULTIFORMATS:
        return None
    for index in range(min(count, (len(data) - 28) // 16)):
        signature, version, size, offset = struct.unpack_from("<4I", data, 28 + 16 * index)
        if signature == SIGNATURE and version <= VERSION and offset + size <= len(data):
            return tuple(output), data[offset : offset + size]
    return None


class Playback(Player):
    """One enhanced metafile playing into a DC, with the state that lasts between its records.

    ``run`` plays it as PlayEnhMetaFile does. A player that takes the records
    itself, as EnumEnhMetaFile callers do, calls ``begin`` and then
    ``play_record`` for those it wants played.
    """

    fit_rounding = staticmethod(float32)
    parent_rounding = staticmethod(float32)
    kept_bytes = 0  # What the embedded metafiles take that are being played, this one included.

    def __init__(
        self,
        metafile: Metafile,
        backend: GDI,
        *,
        strict: bool = False,
        limits: Limits | None = None,
        rect: tuple[int, int, int, int] | None = None,
        parent: tuple[float, float, float, float, float, float] | None = None,
    ):
        self.limits = limits if limits is not None else Limits()
        self.metafile = metafile
        self.plus_only = emf_plus_only(metafile)
        self.backend = backend
        self.strict = strict
        # Slot 0 refers to the metafile itself and is never an object.
        self.slots: list[object] = [None] * metafile.header.handle_count
        self.stock: dict[int, Handle] = {}
        self.omissions = Omissions(strict=strict)
        self.levels = SaveLevels()
        self.transform = PlaybackTransform(
            metafile.header,
            rect if rect is not None else (0, 0, *natural_size(metafile.header)),
            parent=parent,
            rounded=self.fit_rounding,
            combined=self.parent_rounding,
        )
        self.selected_palette = None  # None is the stock default palette the DC starts with.
        self.cull = None  # The culling box, once ``begin`` knows the clip.
        self.lost_plus = self.plus_only  # Whether it was said that EMF+ records are lost: once is enough.
        self.max_bitmap_pixels = backend.limits.max_bitmap_pixels

    def lookup(self, index, kind, object_index):
        """The backend object for a file reference, or None.

        A reference to nothing fails natively. An object that the backend could
        not create is reported as an omission; ``invoke`` does so for stock ones.
        """
        if object_index & STOCK_OBJECT:
            # EMF has no record to change the DC brush or pen colour, so those
            # stock objects keep their default colours.
            if object_index not in self.stock:
                ok, handle = self.invoke(index, kind, "get_stock_object", {"index": object_index & ~STOCK_OBJECT})
                if not ok:
                    return None
                self.stock[object_index] = handle
            return self.stock[object_index]
        handle = self.slots[object_index] if 0 < object_index < len(self.slots) else None
        if handle is self.UNAVAILABLE:
            self.omissions.omit(index, kind, "Object creation was unsupported")
            return None
        return handle

    def set_transform(self, index, kind, matrix=None):
        """Set the target's transform to ``matrix``, by default the one that the records so far make."""
        matrix = self.transform.device if matrix is None else matrix
        names = ("m11", "m12", "m21", "m22", "dx", "dy")
        self.invoke(index, kind, "set_world_transform", dict(zip(names, matrix, strict=True)))

    def play_embedded(self, index, kind, output, data):
        """Play a metafile that a comment holds, and in turn those within it.

        They can lie thousands deep, where playing each in a call of its own would be too much for Python's stack.
        """
        playing = [self.embedded(index, kind, output, data)]
        while playing:
            within = next(playing[-1], None)
            if within is None:
                playing.pop()
            else:
                playing.append(within)

    def embedded(self, index, kind, output, data):
        """Play a metafile that a comment holds, all but those within it, which are yielded as more of these."""
        self.backend.charge_work(METAFILE_WORK + METAFILE_BYTE_WORK * len(data))
        try:
            player = self.embedded_player(output, data)
        except ResourceLimitError:
            raise
        except (FormatError, PlaybackError) as error:
            self.omissions.omit(index, kind, f"{EMBEDDED}{error}")
            return
        if player is None:
            return
        del data
        self.backend.charge_work(METAFILE_RECORD_WORK * len(player.metafile.records))
        ok, saved = self.invoke(index, kind, "save_dc", {})
        if not ok:
            return
        try:
            yield from player.steps()
            for omission in player.omissions.result():  # If ``strict``, only notes.
                self.omissions.note(index, kind, EMBEDDED + omission.reason.removeprefix(EMBEDDED))
        except DrawingError:
            raise
        except PlaybackError as error:
            self.omissions.omit(index, kind, f"{EMBEDDED}{error}")
        # By its number: the embedded file may have left levels of its own open.
        self.invoke(index, kind, "restore_dc", {"saved_dc": saved})
        self.set_transform(index, kind)

    def embedded_player(self, output, data):
        """The player of a metafile that a comment holds, or None for one of which Windows draws nothing.

        PlayEnhMetaFile fails if the frame is reversed, as it is if nothing was drawn, and without a device size
        there is nothing to see. What is around it goes on.
        """
        metafile = Metafile.from_bytes(data, limits=self.limits, stop_at_invalid_size=True)
        header = metafile.header
        left, top, right, bottom = header.frame
        if right < left or bottom < top or any(value <= 0 for value in (*header.device, *header.millimetres)):
            return None
        kept = self.kept_bytes + PLAYER_BYTES + SLOT_BYTES * metafile.header.handle_count
        if kept > MAX_EMBEDDED_BYTES:
            raise ResourceLimitError("Embedded metafiles nest too deeply for the memory they may take")
        return self.nested(
            metafile,
            self.backend,
            strict=self.strict,
            limits=self.limits,
            rect=output,
            parent=self.transform.device,
            kept_bytes=kept,
        )

    def nested(self, metafile, backend, **options):
        return EmbeddedPlayback(metafile, backend, **options)

    def begin(self) -> bool:
        """Prepare the DC before the first record; False when nothing is visible, and so no record plays."""
        # Attributed to the header record, which native playback starts from.
        self.invoke(-1, RecordType.HEADER, "set_graphics_mode", {"mode": GM_ADVANCED})
        self.set_transform(-1, RecordType.HEADER)
        self.invoke(-1, RecordType.HEADER, "set_meta_region", {})
        for stock_index, name in RESET_OBJECTS:
            handle = self.lookup(-1, RecordType.HEADER, STOCK_OBJECT | stock_index)
            if handle is not None:
                self.invoke(-1, RecordType.HEADER, name, {"handle": handle})
        for name, arguments in RESET_ATTRIBUTES:
            self.invoke(-1, RecordType.HEADER, name, arguments)
        try:
            box = self.backend.get_clip_box()
        except UnsupportedOperation:
            return True
        if box is None:
            return False  # Nothing is visible; native playback plays no records.
        self.cull = culling_box(box, self.metafile.header)
        return True

    def play_record(self, index: int, record) -> bool:
        """Play one record; False where native playback ends."""
        kind = record_type(record)
        if kind == RecordType.EOF:
            return False
        if not accepted(record, self.transform.page.mode):
            return False  # Native playback stops here; earlier drawing remains.
        if isinstance(record, UnknownRecord):
            # Native playback ignores types it does not know, and fails valid
            # records whose contents it cannot use.
            given, record = record, interpret_record(kind, record.data)
            if record is None:
                if kind not in RecordType and not self.backend.copy_record(given):
                    self.lose(index, kind, f"a record of the unknown type {kind}")
                return True
        if self.cull is not None and isinstance(record, CULLED_RECORDS) and culled(record, self.cull):
            return True
        HANDLERS[type(record)](self, index, kind, record)
        return True

    # The methods that play a type of record, by ``HANDLERS``

    def lose(self, index, kind, what):
        """Say what a recording lacks. A picture that is only drawn lacks nothing."""
        if self.backend.keeps_undrawn:
            self.omissions.note(index, kind, LOST + what)

    def lose_record(self, index, kind, record):
        self.lose(index, kind, f"{RecordType(kind).name} record")

    def keep_calls(self, index, kind, record):
        if self.backend.keeps_undrawn:
            self.make_calls(index, kind, record)

    def keep_profile(self, index, kind, record):
        self.keep_calls(index, kind, record)
        if record.data:
            self.lose(index, kind, f"the colour profile in a {RecordType(kind).name} record")

    def keep_color_space(self, index, kind, record):
        if self.backend.keeps_undrawn:
            self.create_object(index, kind, record)
            if getattr(record, "data", b""):
                self.lose(index, kind, f"the colour space and profile of a {RecordType(kind).name} record")

    def use_color_space(self, index, kind, record):
        if self.backend.keeps_undrawn:
            handle = self.lookup(index, kind, record.object_index)
            if handle is not None:
                self.invoke(index, kind, "set_color_space", {"handle": handle})

    def free_color_space(self, index, kind, record):
        slot = record.object_index
        handle = self.slots[slot] if slot < len(self.slots) else None
        if isinstance(handle, Handle) and handle.kind == "color_space":
            self.free_object(index, kind, record)

    def correct_palette(self, index, kind, record):
        if self.backend.keeps_undrawn:
            palette = self.lookup(index, kind, record.object_index)
            if palette is not None:
                arguments = {"palette": palette, "first": record.first, "count": record.count}
                self.invoke(index, kind, "color_correct_palette", arguments)

    def make_calls(self, index, kind, record):
        for name, arguments in self.translate(record):
            # Windows records a transfer from the bitmap that a DC has at first, but draws nothing.
            source = arguments.get("source")
            fails = isinstance(source, PlayedSource) and source.bitmap is DEFAULT_MEMORY_BITMAP
            self.invoke(index, kind, name, arguments, fails=fails)

    def translate(self, record) -> list[tuple[str, dict[str, object]]]:
        return calls_of(record, self.max_bitmap_pixels)

    def create_object(self, index, kind, record):
        if not 0 < record.object_index < len(self.slots):
            return  # Native playback cannot store the object.
        result = None
        for name, arguments in self.translate(record):
            ok, result = self.invoke(index, kind, name, arguments)
            if ok and not isinstance(result, Handle):
                raise PlaybackError(f"Record {index}: object creation did not return a handle")
        # Replacing an occupied slot leaves the earlier object alive, as natively.
        self.slots[record.object_index] = result

    def use_object(self, index, kind, record):
        handle = self.lookup(index, kind, record.object_index)
        if handle is not None:
            self.invoke(index, kind, "select_object", {"handle": handle})

    def use_palette(self, index, kind, record):
        handle = self.lookup(index, kind, record.object_index)
        if handle is None:
            return
        ok, _ = self.invoke(index, kind, "select_palette", {"handle": handle})
        if ok:
            self.selected_palette = handle

    def edit_palette(self, index, kind, record):
        """EMF names the palette to edit; the shared calls edit the selected one."""
        target = self.lookup(index, kind, record.object_index)
        if target is None or target.kind != "palette":
            return  # Native palette functions fail on other objects.
        if isinstance(record, variable.SetPaletteEntries):
            name, arguments = "set_palette_entries", {"palette": PaletteUpdate(record.start, record.entries)}
        else:
            name, arguments = "resize_palette", {"count": record.count}
        previous = self.selected_palette
        if target is not previous:
            self.invoke(index, kind, "select_palette", {"handle": target})
        self.invoke(index, kind, name, arguments)
        if target is not previous:
            if previous is None:
                previous = self.lookup(index, kind, STOCK_OBJECT | 15)
            self.invoke(index, kind, "select_palette", {"handle": previous})

    def free_object(self, index, kind, record):
        if record.object_index & STOCK_OBJECT or not 0 < record.object_index < len(self.slots):
            return  # Stock objects are never deleted; bad slots fail natively.
        handle = self.slots[record.object_index]
        self.slots[record.object_index] = None
        if isinstance(handle, Handle):
            self.invoke(index, kind, "delete_object", {"handle": handle})

    def save_level(self, index, kind, record):
        self.levels.save((self.transform.state(), self.selected_palette))
        ok, result = self.invoke(index, kind, "save_dc", {})
        if ok and not self.levels.saved(result):
            raise PlaybackError(f"Record {index}: save did not return a valid saved DC identifier")

    def restore_level(self, index, kind, record):
        level = record.saved_dc
        if level >= 0:
            return  # Native playback ignores absolute levels.
        saved = self.levels.restore(level)
        if saved is None:
            return  # A failed native restore leaves the DC unchanged.
        native_saved, (transform, palette) = saved
        self.transform.restore(transform)
        if native_saved is None:
            self.omissions.omit(index, kind, "Saved DC was unsupported")
            return
        ok, _ = self.invoke(index, kind, "restore_dc", {"saved_dc": self.levels.backend_level(native_saved, level)})
        if ok:
            self.levels.restored(native_saved)
            self.selected_palette = palette

    def change_mapping(self, index, kind, record):
        before = self.transform.device
        # Set again to what it was, a transform still starts a pen's dashes again, unless it is the identity.
        if self.transform.apply(record) and not before == self.transform.device == IDENTITY_TRANSFORM:
            self.set_transform(index, kind)

    def clip_region(self, index, kind, record):
        if not record.region:
            if record.mode == RGN_COPY:
                self.invoke(index, kind, "ext_select_clip_region", {"region": None, "mode": RGN_COPY})
            return  # Native playback rejects other modes without a region.
        try:
            rectangles, fit = region_rectangles(record.region, transformed=True), self.transform.fit
        except FormatError:
            return  # GDI cannot create the region.
        fitted = None if fit[1] or fit[2] else fitted_rectangles(rectangles, fit)
        geometry = fitted_outlines(rectangles, fit) if fitted is None else RegionGeometry(fitted)
        if geometry is None:
            return
        # ExtSelectClipRgn copies the region, so a temporary one suffices.
        self.with_region(index, kind, geometry, "ext_select_clip_region", {"mode": record.mode})

    def paint_region(self, index, kind, record):
        """Region painting records carry their region; the brush is a file slot."""
        try:
            geometry = RegionGeometry(region_rectangles(record.region))
        except FormatError:
            return  # GDI cannot create the region.
        arguments = {}
        if isinstance(record, (variable.FillRgn, variable.FrameRgn)):
            brush = self.lookup(index, kind, record.brush)
            if brush is None:
                return
            arguments["brush"] = brush
        if isinstance(record, variable.FrameRgn):
            arguments |= {"width": record.width, "height": record.height}
        self.with_region(index, kind, geometry, REGION_CALLS[type(record)], arguments)

    def with_region(self, index, kind, geometry, name, arguments):
        """Make a call with a region, unless GDI cannot create that."""
        ok, region = self.invoke(index, kind, "create_region", {"region": geometry})
        if ok:
            if not self.backend.is_null_object(region):
                self.invoke(index, kind, name, {"region": region, **arguments})
            self.invoke(index, kind, "delete_object", {"handle": region})

    def flood_fill(self, index, kind, record):
        """A flood stays within the metafile's picture frame."""
        ok, _ = self.invoke(index, kind, "save_dc", {})
        if not ok:
            return
        names = ("m11", "m12", "m21", "m22", "dx", "dy")
        self.invoke(index, kind, "set_world_transform", dict(zip(names, self.transform.fit, strict=True)))
        left, top, right, bottom = frame_pixels(self.metafile.header)
        box = {"left": left, "top": top, "right": right + 1, "bottom": bottom + 1}
        self.invoke(index, kind, "intersect_clip_rect", box)
        self.set_transform(index, kind)
        fields = ("x", "y", "color", "mode")
        self.invoke(index, kind, "ext_flood_fill", {field: getattr(record, field) for field in fields})
        self.invoke(index, kind, "restore_dc", {"saved_dc": -1})

    def set_dib_to_device(self, index, kind, record):
        """The page and the world transform give the bitmap's place, in pixels of the reference device, not its size."""
        fitted = not self.transform.fit == self.transform.device == IDENTITY_TRANSFORM
        for name, arguments in self.translate(record):
            if fitted:
                arguments |= zip(("x", "y"), self.transform.reference_pixel(record.x, record.y), strict=True)
                self.set_transform(index, kind, self.transform.fit)
            self.invoke(index, kind, name, arguments)
            if fitted:
                self.set_transform(index, kind)

    def comment(self, index, kind, record):
        if record.emf_plus and self.backend.copy_record(record):
            return
        if index == 0 and self.plus_only:
            self.omissions.omit(index, kind, 'EMF+ drawing without a GDI fallback needs playback="gdi+"')
        embedded = embedded_metafile(record)
        if embedded is not None:
            if struct.unpack_from("<I", record.data, 24)[0] > 1:
                self.lose(index, kind, "the other formats of a picture in a comment")
            self.play_embedded(index, kind, *embedded)
        elif record.emf_plus:
            # They draw all of the picture again, in the place that it had.
            if not self.lost_plus:
                self.lose(index, kind, "EMF+ records")
            self.lost_plus = True
        elif public_comment(record.data) == PublicComment.WINDOWS_METAFILE:
            self.lose(index, kind, "a copy of the whole picture as a WMF, in a comment")
        elif self.backend.keeps_undrawn:
            self.invoke(index, kind, "gdi_comment", {"data": record.data})

    def run(self) -> tuple[Omission, ...]:
        """Play every record; return diagnostics for unsupported work."""
        records = enumerate(self.metafile.records)
        if self.begin() and all(self.play_record(index, record) for index, record in records):
            self.stopped(len(self.metafile.records))
        return self.omissions.result()

    def stopped(self, index: int) -> None:
        """Report an invalid record size that ends the file early; earlier drawing remains."""
        if self.metafile.stopped_at is not None:
            message = f"Invalid record size at byte {self.metafile.stopped_at}; playback stops"
            self.omissions.omit(index, 0, message)


# What plays each type of record, all but EOF.
HANDLERS: dict[type, Callable] = {
    **dict.fromkeys(UNKEPT_RECORDS, Playback.lose_record),
    **dict.fromkeys(TRANSLATIONS, Playback.make_calls),
    **{record: Playback.create_object for record in TRANSLATIONS if record.kind in CREATION_TYPES},
    **dict.fromkeys(PlaybackTransform.MAPPING_RECORDS, Playback.change_mapping),
    **dict.fromkeys(REGION_CALLS, Playback.paint_region),
    fixed.SaveDC: Playback.save_level,
    fixed.RestoreDC: Playback.restore_level,
    fixed.SelectObject: Playback.use_object,
    fixed.SelectPalette: Playback.use_palette,
    fixed.ResizePalette: Playback.edit_palette,
    variable.SetPaletteEntries: Playback.edit_palette,
    fixed.DeleteObject: Playback.free_object,
    fixed.ExtFloodFill: Playback.flood_fill,
    variable.ExtSelectClipRgn: Playback.clip_region,
    bitmaps.SetDIBitsToDevice: Playback.set_dib_to_device,
    variable.Comment: Playback.comment,
    **dict.fromkeys((fixed.SetICMMode, system.NamedEscape), Playback.keep_calls),
    **dict.fromkeys((system.SetICMProfileA, system.SetICMProfileW), Playback.keep_profile),
    **dict.fromkeys((system.CreateColorSpace, system.CreateColorSpaceW), Playback.keep_color_space),
    fixed.SetColorSpace: Playback.use_color_space,
    fixed.DeleteColorSpace: Playback.free_color_space,
    fixed.ColorCorrectPalette: Playback.correct_palette,
}


class EmbeddedPlayback(Playback):
    """A metafile in a comment of another, which leaves those in its own comments to what plays it."""

    def __init__(self, metafile: Metafile, backend: GDI, *, kept_bytes: int, **options):
        super().__init__(metafile, backend, **options)
        self.kept_bytes = kept_bytes
        self.waiting = None

    def play_embedded(self, index, kind, output, data):
        self.waiting = self.embedded(index, kind, output, data)

    def steps(self):
        """Play as ``run`` does, but yield each embedded metafile, to be played before the next record."""
        if not self.begin():
            return
        # A comment has a copy of all that lies within it, so the bytes of none are kept once it has been read.
        read, pieces = self.metafile.records.read, deque(self.metafile.records.pieces())
        self.metafile = replace(self.metafile, records=())
        count = len(pieces)
        for index in range(count):
            if not self.play_record(index, read(pieces.popleft(), 0)):
                return
            if self.waiting is not None:
                waiting, self.waiting = self.waiting, None
                yield waiting
        self.stopped(count)


def play(
    metafile: Metafile,
    backend: GDI,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: tuple[int, int, int, int] | None = None,
) -> tuple[Omission, ...]:
    """Play into a supplied context; return diagnostics for unsupported work.

    The picture frame is fitted to ``rect`` in the backend's device pixels;
    the default is the frame's own size in header device pixels at the
    origin. Playback starts as natively: the clip becomes the meta region,
    stock objects and attributes are reset, and when the backend answers
    ``get_clip_box``, transfers and region painting whose record bounds miss
    the widened clip box are skipped.

    A GDIC multi-format comment carrying an enhanced metafile plays it as
    PlayEnhMetaFile would: its frame is fitted to the comment's output
    rectangle in this metafile's logical units, under the current world
    transform, inside a saved DC. One whose header says that it is empty
    (``Header.empty``) plays nothing, there or by itself.

    A recorder of an EMF also gets the comments, the escapes and the colour
    management of the file. What it has no call for is among the diagnostics,
    and ``strict`` does not refuse a file for that: it draws nothing.
    """
    if metafile.header.empty:
        return ()
    backend.extend_limits(metafile.byte_count)
    return Playback(metafile, backend, strict=strict, limits=limits, rect=rect).run()
