"""The GDI calls that EMF records stand for."""

import struct
from collections.abc import Callable

from ..binary import FormatError, ResourceLimitError
from ..constants import (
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
    SRCCOPY,
)
from ..dib_header import RUNS, DIBHeader, dib_header, with_fields
from ..objects import BitmapData, EncodedText, FontRequest, GlyphIndices, PaletteEntries, PlayedSource, UnicodeText
from ..paint import uses_source
from ..text_preparation import TEXT_OPTIONS
from . import bitmaps, fixed, system, text, variable
from .dib import (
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
