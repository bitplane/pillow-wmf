"""Measure how the language pack places right-to-left runs in the controlled raster and reading faces.

First, for many page scales, print the device-to-world factor GDI stores and
where DPtoLP maps each device pixel. Then, on a DC whose page scales the
raster face's strike, or the TrueType reading face, in each weight and slant,
print the page's transforms, where a space of each advance leaves the current
position, the font's overhang and, for each row, the widths GDI reports
(GetCharWidth32W and the prefix extents of GetTextExtentExPointW) and the
advances, glyph offsets and levels Uniscribe gives the run: item by item
through ScriptItemize, ScriptShape and ScriptPlace, and as a whole through
ScriptStringAnalyse, which splits a run into the same items. Every value is
in the DC's logical units.
"""

import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path

from raster_font import FAMILY, FONT_PATH
from windows_wmf_render import bind, check, private_fonts, reference_surface

ROWS = (
    "AB||",
    "|AB|",
    "A| |",
    "|",
    " ",
    "A",
    "B",
    "||",
    "| |",
    "|||",
    "||||",
    " |",
    "| ",
    "  ",
    "AA",
    "BB",
    "AAA",
    "A|",
    "|A",
    "A|B",
    "A B",
    "A |B",
    "A| B",
    "AB|AB",
    "A  B",
    "A.B",
    "A1B",
    "A||B",
    "A-B",
    "A+B",
    "A,B",
    "A:B",
    "A$B",
    "A%B",
    "A(B",
    "A'B",
    "1.2",
    "1-2",
    "|.|",
    "|1|",
    "| .|",
    ". |",
)
READING_FAMILY = "Pillow WMF Reading"
READING_PATH = Path(__file__).resolve().parents[1] / "test/fonts/reading.ttf"
# The face and its height, window over viewport extents, and the font's
# weight and italic flag.
SETUPS = (
    (FAMILY, 14, (128, 128), 400, 0),
    (FAMILY, 14, (192, 128), 400, 0),
    (FAMILY, 14, (128, 192), 400, 0),
    (FAMILY, 14, (192, 128), 700, 0),
    (FAMILY, 14, (160, 128), 400, 0),
    (FAMILY, 14, (224, 128), 400, 0),
    (FAMILY, 14, (128, 128), 400, 1),
    (FAMILY, 14, (128, 128), 700, 1),
    (FAMILY, 14, (192, 128), 400, 1),
    (FAMILY, 14, (192, 128), 700, 1),
    (FAMILY, 14, (160, 128), 400, 1),
    (FAMILY, 14, (128, 192), 400, 1),
    (READING_FAMILY, -24, (128, 128), 400, 0),
    (READING_FAMILY, -24, (192, 128), 400, 0),
    (READING_FAMILY, -24, (160, 128), 400, 0),
    (READING_FAMILY, -24, (224, 128), 400, 0),
    (READING_FAMILY, -24, (128, 192), 400, 0),
    (READING_FAMILY, -24, (176, 128), 400, 0),
    (READING_FAMILY, -24, (192, 128), 700, 0),
)
SSA_GLYPHS, SSA_FALLBACK, SSA_RTL = 0x80, 0x20, 0x100


class LogFont(ctypes.Structure):
    _fields_ = (
        [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
        + [
            (name, ctypes.c_ubyte)
            for name in ("italic", "underline", "strikeout", "charset", "out", "clip", "quality", "pitch")
        ]
        + [("face", ctypes.c_wchar * 32)]
    )


class ScriptItem(ctypes.Structure):
    _fields_ = (("position", ctypes.c_int), ("analysis", ctypes.c_ushort), ("state", ctypes.c_ushort))


class GlyphOffset(ctypes.Structure):
    _fields_ = (("du", ctypes.c_long), ("dv", ctypes.c_long))


class ABC(ctypes.Structure):
    _fields_ = (("a", ctypes.c_int), ("b", ctypes.c_uint), ("c", ctypes.c_int))


class XForm(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("m11", "m12", "m21", "m22", "dx", "dy")]


def print_positions(gdi, dc):
    """Print the page's transforms, the logical current position a space of
    advance W leaves under TA_UPDATECP from the origin, as the language pack
    measures a run, and the logical point each device pixel maps to."""
    ptr, integer = ctypes.c_void_p, ctypes.c_int
    get_transform = bind(gdi, "GetTransform", wintypes.BOOL, ptr, wintypes.DWORD, ctypes.POINTER(XForm))
    set_align = bind(gdi, "SetTextAlign", wintypes.UINT, ptr, wintypes.UINT)
    move = bind(gdi, "MoveToEx", wintypes.BOOL, ptr, integer, integer, ptr)
    position = bind(gdi, "GetCurrentPositionEx", wintypes.BOOL, ptr, ctypes.POINTER(wintypes.POINT))
    text_out = bind(
        gdi,
        "ExtTextOutW",
        wintypes.BOOL,
        ptr,
        integer,
        integer,
        wintypes.UINT,
        ptr,
        ctypes.c_wchar_p,
        wintypes.UINT,
        ptr,
    )
    to_logical = bind(gdi, "DPtoLP", wintypes.BOOL, ptr, ctypes.POINTER(wintypes.POINT), integer)
    for name, mode in (("world-to-device", 0x204), ("device-to-world", 0x402)):
        form = XForm()
        check(get_transform(dc, mode, ctypes.byref(form)), "GetTransform")
        values = " ".join(f"{field}={getattr(form, field).hex()}" for field, _ in XForm._fields_)
        print(f"{name} {values}", flush=True)
    previous = set_align(dc, 1)
    ends = []
    for width in range(1, 121):
        check(move(dc, 0, 0, None), "MoveToEx")
        advance = (integer * 1)(width)
        check(text_out(dc, 0, 0, 0x1000, None, " ", 1, advance), "ExtTextOutW")
        point = wintypes.POINT()
        check(position(dc, ctypes.byref(point)), "GetCurrentPositionEx")
        ends.append(f"{width}:{point.x}")
    set_align(dc, previous)
    print("update-cp " + " ".join(ends), flush=True)
    points = (wintypes.POINT * 81)(*((x, 0) for x in range(81)))
    check(to_logical(dc, points, 81), "DPtoLP")
    print("DPtoLP " + " ".join(f"{x}:{point.x}" for x, point in enumerate(points)), flush=True)


def print_page_inverses():
    """Print, for many page scales, the device-to-world factor GDI stores and
    the logical point DPtoLP gives each device pixel."""
    ptr, integer = ctypes.c_void_p, ctypes.c_int
    for viewport in (128, 100, 96, 81, 64):
        for window in (*range(viewport // 2, viewport), *range(viewport + 1, 3 * viewport, 3)):
            with reference_surface(16, 16) as (gdi, dc, _):
                get_transform = bind(gdi, "GetTransform", wintypes.BOOL, ptr, wintypes.DWORD, ctypes.POINTER(XForm))
                set_window = bind(gdi, "SetWindowExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
                set_viewport = bind(gdi, "SetViewportExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
                to_logical = bind(gdi, "DPtoLP", wintypes.BOOL, ptr, ctypes.POINTER(wintypes.POINT), integer)
                check(set_window(dc, window, window, None), "SetWindowExtEx")
                check(set_viewport(dc, viewport, viewport, None), "SetViewportExtEx")
                form = XForm()
                check(get_transform(dc, 0x402, ctypes.byref(form)), "GetTransform")
                points = (wintypes.POINT * 120)(*((x, 0) for x in range(120)))
                check(to_logical(dc, points, 120), "DPtoLP")
                logical = ",".join(str(point.x) for point in points)
                print(f"page {window}/{viewport} m11={form.m11.hex()} dptolp={logical}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.parse_args().output.mkdir(parents=True, exist_ok=True)
    usp = ctypes.WinDLL("usp10", use_last_error=True)
    ptr, integer = ctypes.c_void_p, ctypes.c_int
    hresult = ctypes.c_long
    itemize = bind(usp, "ScriptItemize", hresult, ctypes.c_wchar_p, integer, integer, ptr, ptr, ptr, ptr)
    shape = bind(usp, "ScriptShape", hresult, ptr, ptr, ctypes.c_wchar_p, integer, integer, ptr, ptr, ptr, ptr, ptr)
    place = bind(usp, "ScriptPlace", hresult, ptr, ptr, ptr, integer, ptr, ptr, ptr, ptr, ptr)
    free_cache = bind(usp, "ScriptFreeCache", hresult, ptr)
    glyph_abc = bind(usp, "ScriptGetGlyphABCWidth", hresult, ptr, ptr, ctypes.c_ushort, ptr)
    cache_height = bind(usp, "ScriptCacheGetHeight", hresult, ptr, ptr, ptr)
    analyse = bind(
        usp,
        "ScriptStringAnalyse",
        hresult,
        ptr,
        ctypes.c_wchar_p,
        integer,
        integer,
        integer,
        wintypes.DWORD,
        integer,
        ptr,
        ptr,
        ptr,
        ptr,
        ptr,
        ptr,
    )
    logical_widths = bind(usp, "ScriptStringGetLogicalWidths", hresult, ptr, ptr)
    cp_to_x = bind(usp, "ScriptStringCPtoX", hresult, ptr, integer, wintypes.BOOL, ptr)
    string_free = bind(usp, "ScriptStringFree", hresult, ptr)
    print_page_inverses()
    with private_fonts([FONT_PATH, READING_PATH]):
        for family, height, (window, viewport), weight, italic in SETUPS:
            with reference_surface(128, 128) as (gdi, dc, _):
                select = bind(gdi, "SelectObject", ptr, ptr, ptr)
                delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
                create = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
                face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
                text_metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, ptr, ptr)
                char_width = bind(gdi, "GetCharWidth32W", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ptr)
                char_abc = bind(gdi, "GetCharABCWidthsW", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ptr)
                extent_ex = bind(
                    gdi,
                    "GetTextExtentExPointW",
                    wintypes.BOOL,
                    ptr,
                    ctypes.c_wchar_p,
                    integer,
                    integer,
                    ptr,
                    ptr,
                    ctypes.POINTER(wintypes.SIZE),
                )
                set_window = bind(gdi, "SetWindowExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
                set_viewport = bind(gdi, "SetViewportExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
                check(set_window(dc, window, window, None), "SetWindowExtEx")
                check(set_viewport(dc, viewport, viewport, None), "SetViewportExtEx")
                font = check(
                    create(ctypes.byref(LogFont(height=height, weight=weight, italic=italic, quality=3, face=family))),
                    "font",
                )
                previous = select(dc, font)
                selected = ctypes.create_unicode_buffer(64)
                face(dc, 64, selected)
                metrics = (wintypes.LONG * 16)()
                check(text_metrics(dc, metrics), "GetTextMetricsW")
                print(
                    f"[window {window} viewport {viewport} weight {weight} italic {italic}] face={selected.value!r}"
                    f" requested={family!r}"
                    f" height={metrics[0]} overhang={metrics[8]}",
                    flush=True,
                )
                widths = []
                for character in " AB|":
                    width = integer()
                    check(char_width(dc, ord(character), ord(character), ctypes.byref(width)), "GetCharWidth32W")
                    widths.append(f"{character!r}={width.value}")
                print("GetCharWidth32W " + " ".join(widths), flush=True)
                abc_widths = []
                for character in " AB|":
                    value = ABC()
                    status = char_abc(dc, ord(character), ord(character), ctypes.byref(value))
                    abc_widths.append(f"{character!r}=({value.a}, {value.b}, {value.c}) {status}")
                print("GetCharABCWidthsW " + " ".join(abc_widths), flush=True)
                print_positions(gdi, dc)
                for row in ROWS:
                    cache = ptr()
                    count = len(row)
                    size = wintypes.SIZE()
                    prefixes = (integer * count)()
                    check(extent_ex(dc, row, count, 0, None, prefixes, ctypes.byref(size)), "GetTextExtentExPointW")
                    print(f"row {row!r} extents={list(prefixes)} size={size.cx}", flush=True)
                    for level in (0, 1):
                        items = (ScriptItem * (count + 2))()
                        found = integer()
                        state = ctypes.c_ushort(level)
                        status = itemize(row, count, count + 1, None, ctypes.byref(state), items, ctypes.byref(found))
                        if status:
                            print(f"  level {level} ScriptItemize={status:#x}", flush=True)
                            continue
                        for index in range(found.value):
                            start, stop = items[index].position, items[index + 1].position
                            text = row[start:stop]
                            glyphs = (ctypes.c_ushort * (2 * len(text) + 16))()
                            clusters = (ctypes.c_ushort * len(text))()
                            visual = (ctypes.c_ushort * len(glyphs))()
                            produced = integer()
                            analysis = ctypes.c_uint32(items[index].analysis | items[index].state << 16)
                            status = shape(
                                dc,
                                ctypes.byref(cache),
                                text,
                                len(text),
                                len(glyphs),
                                ctypes.byref(analysis),
                                glyphs,
                                clusters,
                                visual,
                                ctypes.byref(produced),
                            )
                            if status:
                                print(f"  level {level} item {start} ScriptShape={status:#x}", flush=True)
                                continue
                            advances = (integer * produced.value)()
                            offsets = (GlyphOffset * produced.value)()
                            abc = ABC()
                            status = place(
                                dc,
                                ctypes.byref(cache),
                                glyphs,
                                produced,
                                visual,
                                ctypes.byref(analysis),
                                advances,
                                offsets,
                                ctypes.byref(abc),
                            )
                            again = (integer * produced.value)()
                            place(
                                dc,
                                ctypes.byref(cache),
                                glyphs,
                                produced,
                                visual,
                                ctypes.byref(analysis),
                                again,
                                offsets,
                                ctypes.byref(abc),
                            )
                            print(
                                f"  level {level} item {start}:{stop} analysis={analysis.value:#010x} again={list(again)}"
                                f" glyphs={list(glyphs)[: produced.value]} advances={list(advances)}"
                                f" offsets={[(o.du, o.dv) for o in offsets]} abc=({abc.a}, {abc.b}, {abc.c})"
                                f" place={status:#x}",
                                flush=True,
                            )
                    for flags in (SSA_GLYPHS | SSA_FALLBACK, SSA_GLYPHS | SSA_FALLBACK | SSA_RTL):
                        analysis = ptr()
                        status = analyse(
                            dc,
                            row,
                            count,
                            count * 3 // 2 + 16,
                            -1,
                            flags,
                            0,
                            None,
                            None,
                            None,
                            None,
                            None,
                            ctypes.byref(analysis),
                        )
                        if status:
                            print(f"  ssa {flags:#x} ScriptStringAnalyse={status:#x}", flush=True)
                            continue
                        logical = (integer * count)()
                        logical_widths(analysis, logical)
                        positions = []
                        for cp in range(count):
                            for trailing in (0, 1):
                                x = integer()
                                cp_to_x(analysis, cp, trailing, ctypes.byref(x))
                                positions.append(x.value)
                        print(f"  ssa {flags:#x} widths={list(logical)} cp-to-x={positions}", flush=True)
                        string_free(ctypes.byref(analysis))
                    if cache:
                        height = integer()
                        cache_height(dc, ctypes.byref(cache), ctypes.byref(height))
                        widths = []
                        for code in sorted({ord(character) for character in row}):
                            value = ABC()
                            status = glyph_abc(dc, ctypes.byref(cache), code, ctypes.byref(value))
                            widths.append(f"{chr(code)!r}=({value.a}, {value.b}, {value.c}) {status:#x}")
                        print(f"  cache height={height.value} glyph-abc " + " ".join(widths), flush=True)
                    free_cache(ctypes.byref(cache))
                select(dc, previous)
                delete(font)


if __name__ == "__main__":
    main()
