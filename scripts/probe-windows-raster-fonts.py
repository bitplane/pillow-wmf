"""Measure native selection, metrics and drawing of controlled raster fonts.

Each case creates one LOGFONT on the shared reference surface (or selects a
stock font, or none) and records the selected face, TEXTMETRIC, character
widths, glyph indices, a text extent, the logical extent of each prefix of
the drawn text and the drawn pixels. A face other than the requested one is
reported, not hidden. Font modules native GDI may refuse are loaded one by
one and their results logged. Metafile cases play generated EMFs and WMFs.

The drawn text holds only characters the raster face draws itself: control
characters such as DEL are drawn with a system fallback face, through ANSI
output as well as Unicode.
"""

import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path

from PIL import Image
from raster_font import (
    ABC_FAMILY,
    BREAK_FAMILY,
    COLOUR_FAMILY,
    EGA_FAMILY,
    FAMILY,
    FIXED_FAMILY,
    FONT_PATH,
    LARGE_FAMILY,
    MIXED_FAMILY,
    V1_FAMILY,
    V1_FIXED_FAMILY,
    V3_FAMILY,
    metafile_cases,
    variant_modules,
)
from windows_wmf_render import bind, check, private_fonts, reference_surface, render_emf, render_wmf

SIZE = (640, 240)
ORIGIN = (16, 24)
CENTRE = (320, 120)
TEXT = "AB| \xc0B"
JUSTIFIED = "A B | B"
FAMILIES = (
    FAMILY,
    FIXED_FAMILY,
    V3_FAMILY,
    V1_FAMILY,
    V1_FIXED_FAMILY,
    ABC_FAMILY,
    COLOUR_FAMILY,
    EGA_FAMILY,
    LARGE_FAMILY,
    MIXED_FAMILY,
    BREAK_FAMILY,
)
STOCK_FONTS = (10, 11, 12, 13, 14, 16, 17)
CHARACTERS = (0x1F, 0x20, 0x41, 0x42, 0x7C, 0x7F, 0xC0)
INDEXED = "AB|\x7f\xc0 \x01"
ETO_GLYPH_INDEX, TA_UPDATECP = 0x10, 1
BYTE = ctypes.c_ubyte


class LogFont(ctypes.Structure):
    _fields_ = (
        [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
        + [
            (name, BYTE)
            for name in (
                "italic",
                "underline",
                "strikeout",
                "charset",
                "out_precision",
                "clip_precision",
                "quality",
                "pitch_and_family",
            )
        ]
        + [("face", wintypes.WCHAR * 32)]
    )


class TextMetric(ctypes.Structure):
    _fields_ = (
        [
            (name, wintypes.LONG)
            for name in (
                "height",
                "ascent",
                "descent",
                "internal_leading",
                "external_leading",
                "average_width",
                "maximum_width",
                "weight",
                "overhang",
                "aspect_x",
                "aspect_y",
            )
        ]
        + [(name, wintypes.WCHAR) for name in ("first", "last", "default", "break_char")]
        + [(name, BYTE) for name in ("italic", "underline", "strikeout", "pitch_and_family", "charset")]
    )

    def describe(self):
        values = []
        for name, _ in self._fields_:
            value = getattr(self, name)
            values.append(f"{name}={ord(value) if isinstance(value, str) else value}")
        return " ".join(values)


class XForm(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("m11", "m12", "m21", "m22", "dx", "dy")]


def cases():
    """Name -> (LOGFONT fields, setup steps of (kind, value))."""
    styled = {"height": 14, "weight": 700, "italic": 1, "underline": 1, "strikeout": 1}
    zoom = ("zoom", (3, 2))
    repeat = ("text", "AAAAABBBBB|||||     AB")
    justified = ("text", JUSTIFIED)
    result = {}

    def add(name, fields, *setup):
        result[name.replace("--", "-minus-")] = ({"height": 14, **fields}, setup)

    # Faces in other forms: fixed pitch, FNT versions and flags, resolutions.
    fixed = {"face": FIXED_FAMILY}
    for height in (11, 14, 19, -12, 40):
        add(f"fixed-height-{height}", {**fixed, "height": height})
    for width in (6, 14, 30):
        add(f"fixed-width-{width}", {**fixed, "width": width})
    add("fixed-styled", {**styled, **fixed})
    add("fixed-bold", {**fixed, "weight": 700})
    add("fixed-italic", {**fixed, "italic": 1})
    add("fixed-zoom-3-2", fixed, zoom, repeat)
    add("fixed-advances", fixed, ("advances", (12, 3, 9, 1, 8, 2)))
    add("fixed-align-center", fixed, ("align", 6))
    add("fixed-extra-2", fixed, ("extra", 2))
    add("fixed-justify-7-3", fixed, ("justify", (7, 3)), justified)
    for face, key in ((V3_FAMILY, "v3"), (V1_FAMILY, "v1")):
        add(f"{key}-height-14", {"face": face})
        add(f"{key}-height-40", {"face": face, "height": 40})
        add(f"{key}-styled", {**styled, "face": face})
    add("v1-fixed-height-14", {"face": V1_FIXED_FAMILY})
    add("abc-height-14", {"face": ABC_FAMILY})
    add("colour-height-14", {"face": COLOUR_FAMILY})
    for face, key, heights in (
        (EGA_FAMILY, "ega", (11, 14, 19, -12, 28)),
        (LARGE_FAMILY, "large", (11, 14, 19, -12, 28)),
        (MIXED_FAMILY, "mixed", (11, 14, 15, 16, 19, 28, -10, -12)),
    ):
        for height in heights:
            add(f"{key}-height-{height}", {"face": face, "height": height})
    add("ega-width-8", {"face": EGA_FAMILY, "width": 8})
    add("ega-zoom-3-2", {"face": EGA_FAMILY}, zoom)
    add("break-justify-6-2", {"face": BREAK_FAMILY}, ("justify", (6, 2)), ("text", "A|B |B"))
    add("break-justify-6-1", {"face": BREAK_FAMILY}, ("justify", (6, 1)))
    # Character extra and justification.
    for extra in (2, -1, -3):
        add(f"extra-{extra}", {}, ("extra", extra))
    add("extra-2-bold", {"weight": 700}, ("extra", 2))
    add("extra-2-italic", {"italic": 1}, ("extra", 2))
    add("extra-2-styled", styled, ("extra", 2))
    add("extra-2-height-40", {"height": 40}, ("extra", 2))
    for extra, ratio in ((2, (3, 2)), (1, (3, 2)), (3, (2, 3)), (2, (2, 1))):
        add(f"extra-{extra}-zoom-{ratio[0]}-{ratio[1]}", {}, ("zoom", ratio), ("extra", extra))
    add("extra-2-advances", {}, ("advances", (12, 3, 9, 1, 8, 2)), ("extra", 2))
    add("extra-2-align-center", {}, ("align", 6), ("extra", 2))
    add("extra-2-align-right", {}, ("align", 2), ("extra", 2))
    add("extra-2-flip-x-center", {}, ("flip", (-1, 1)), ("align", 6), ("extra", 2))
    add("extra-2-world-2", {}, ("world", (2, 0, 0, 2)), ("extra", 2))
    for extra, count in ((7, 3), (2, 3), (8, 2), (7, 1), (-4, 3)):
        add(f"justify-{extra}-{count}", {}, ("justify", (extra, count)), justified)
    for (extra, count), ratio in (((7, 3), (3, 2)), ((5, 3), (3, 2)), ((7, 3), (2, 3))):
        add(
            f"justify-{extra}-{count}-zoom-{ratio[0]}-{ratio[1]}",
            {},
            ("zoom", ratio),
            ("justify", (extra, count)),
            justified,
        )
    add("justify-7-3-bold", {"weight": 700}, ("justify", (7, 3)), justified)
    add("justify-7-3-align-center", {}, ("align", 6), ("justify", (7, 3)), justified)
    add("justify-7-3-align-right", {}, ("align", 2), ("justify", (7, 3)), justified)
    add("justify-5-3-extra-1", {}, ("justify", (5, 3)), ("extra", 1), justified)
    add("justify-7-3-advances", {}, ("justify", (7, 3)), justified, ("advances", (5, 6, 7, 8, 9, 10, 11)))
    add("justify-7-3-one-break", {}, ("justify", (7, 3)))
    add("justify-7-3-world-2", {}, ("world", (2, 0, 0, 2)), ("justify", (7, 3)), justified)
    # Glyph indices.
    codes, offsets = (0x41, 0x42, 0x7C, 0x20, 0x41), (0x21, 0x22, 0x5C, 0x00, 0x21)
    add("glyphs-codes", {}, ("glyphs", codes))
    add("glyphs-offsets", {}, ("glyphs", offsets))
    add("glyphs-high", {}, ("glyphs", (0x5F, 0x60, 0x61, 0x100, 0xFFFF)))
    add("glyphs-low", {}, ("glyphs", (0, 1, 2, 3)))
    add("glyphs-codes-advances", {}, ("glyphs", codes), ("advances", (12, 3, 9, 1, 8)))
    add("glyphs-codes-zoom-3-2", {}, zoom, ("glyphs", codes))
    add("glyphs-offsets-bold-italic", {"weight": 700, "italic": 1}, ("glyphs", offsets))
    # Aligned, updating and spaced runs under quarter and half turns.
    for label, matrix in (("turn-a", (0, 1, -1, 0)), ("turn-b", (0, -1, 1, 0)), ("turn-half", (-1, 0, 0, -1))):
        world = ("world", matrix)
        for align, key in ((6, "center"), (2, "right"), (8, "bottom"), (24, "baseline"), (30, "center-baseline")):
            add(f"{label}-align-{key}", {}, world, ("align", align))
        add(f"{label}-advances", {}, world, ("advances", (12, 3, 9, 1, 8, 2)))
        add(f"{label}-update", {}, world, ("update", 0))
        add(f"{label}-update-right", {}, world, ("align", 2), ("update", 0))
        add(f"{label}-extra-2", {}, world, ("extra", 2))
        add(f"{label}-justify-7-3", {}, world, ("justify", (7, 3)), justified)
        add(f"{label}-styled-align-right", styled, world, ("align", 2))
    add("update", {}, ("update", 0))
    add("update-zoom-3-2", {}, zoom, ("update", 0))
    add("update-right", {}, ("align", 2), ("update", 0))
    add("update-advances", {}, ("advances", (12, 3, 9, 1, 8, 2)), ("update", 0))
    # Turns with a non-uniform scale, and an upright one for comparison.
    for matrix in (
        (0, 2, -1, 0),
        (0, 1, -2, 0),
        (0, -2, 1, 0),
        (-2, 0, 0, -1),
        (-1, 0, 0, -3),
        (0, 3, -2, 0),
        (2, 0, 0, 1),
    ):
        add("scaled-" + "-".join(str(v).replace("-", "minus") for v in matrix), {}, ("world", matrix))
    add("scaled-0-2-minus1-0-styled", styled, ("world", (0, 2, -1, 0)))
    # Stock fonts as selected, and as fonts created from their LOGFONTs.
    for index in STOCK_FONTS:
        add(f"stock-{index}", {}, ("stock", index))
        add(f"stock-{index}-copy", {}, ("copy", index))
        add(f"stock-{index}-zoom-2-1", {}, ("zoom", (2, 1)), ("stock", index))
        add(f"stock-{index}-copy-zoom-2-1", {}, ("zoom", (2, 1)), ("copy", index))
    add("nofont", {}, ("nofont", 0))
    add("nofont-zoom-2-1", {}, ("zoom", (2, 1)), ("nofont", 0))
    return result


def capture(bits, width, height):
    pixels = ctypes.string_at(bits, width * height * 4)
    return Image.frombuffer("RGBA", (width, height), pixels, "raw", "BGRA", 0, 1).convert("RGB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    modules = []
    for name, data in variant_modules().items():
        path = args.output / name
        path.write_bytes(data)
        modules.append(path)
    with private_fonts([FONT_PATH]), optional_fonts(modules):
        with reference_surface(*SIZE) as (gdi, dc, _):
            for family in FAMILIES:
                enumerate_strikes(gdi, dc, family)
        for name, (fields, setup) in cases().items():
            with reference_surface(*SIZE) as (gdi, dc, bits):
                measure(gdi, dc, bits, name, fields, setup, args.output)
        for name, (kind, data) in metafile_cases().items():
            image = (render_emf if kind == "emf" else render_wmf)(data, *SIZE)
            image.save(args.output / f"{name}.png")
            dark = image.convert("L").point(lambda v: 255 if v < 128 else 0)
            background = image.convert("L").point(lambda v: 255 if v < 250 else 0)
            print(f"{name}: {kind} ink={dark.getbbox()} cells={background.getbbox()}", flush=True)


class optional_fonts:
    """Add font modules privately, logging each result instead of failing."""

    def __init__(self, paths):
        self.paths = paths
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        self.add = bind(gdi, "AddFontResourceExW", ctypes.c_int, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
        self.remove = bind(
            gdi, "RemoveFontResourceExW", wintypes.BOOL, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p
        )
        self.loaded = []

    def __enter__(self):
        for path in self.paths:
            path = str(path.resolve())
            count = self.add(path, 0x10, None)  # FR_PRIVATE
            print(f"module {Path(path).name}: fonts={count} error={ctypes.get_last_error() if not count else 0}")
            if count:
                self.loaded.append(path)
        return self

    def __exit__(self, *exc):
        for path in reversed(self.loaded):
            self.remove(path, 0x10, None)


def enumerate_strikes(gdi, dc, family):
    ptr = ctypes.c_void_p
    callback_type = ctypes.WINFUNCTYPE(
        ctypes.c_int, ctypes.POINTER(LogFont), ctypes.POINTER(TextMetric), wintypes.DWORD, ctypes.c_ssize_t
    )
    enum = bind(
        gdi, "EnumFontFamiliesExW", ctypes.c_int, ptr, ctypes.POINTER(LogFont), callback_type, ptr, wintypes.DWORD
    )

    @callback_type
    def callback(logfont, metric, font_type, _):
        font = logfont.contents
        print(
            f"enumerated face={font.face!r} height={font.height} width={font.width} weight={font.weight}"
            f" italic={font.italic} charset={font.charset} type={font_type} {metric.contents.describe()}",
            flush=True,
        )
        return 1

    request = LogFont(charset=1, face=family)
    enum(dc, ctypes.byref(request), callback, None, 0)


def measure(gdi, dc, bits, name, fields, setup, output):
    ptr = ctypes.c_void_p
    integer = ctypes.c_int
    create_font = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
    select = bind(gdi, "SelectObject", ptr, ptr, ptr)
    delete_object = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
    stock_object = bind(gdi, "GetStockObject", ptr, integer)
    get_object = bind(gdi, "GetObjectW", integer, ptr, integer, ptr)
    face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
    metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, ptr, ctypes.POINTER(TextMetric))
    char_width = bind(gdi, "GetCharWidth32W", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ctypes.POINTER(integer))
    glyph_indices = bind(gdi, "GetGlyphIndicesW", wintypes.DWORD, ptr, ctypes.c_wchar_p, integer, ptr, wintypes.DWORD)
    extent = bind(
        gdi, "GetTextExtentPoint32W", wintypes.BOOL, ptr, ctypes.c_wchar_p, integer, ctypes.POINTER(wintypes.SIZE)
    )
    extent_i = bind(gdi, "GetTextExtentPointI", wintypes.BOOL, ptr, ptr, integer, ctypes.POINTER(wintypes.SIZE))
    extent_ex = bind(
        gdi,
        "GetTextExtentExPointW",
        wintypes.BOOL,
        ptr,
        ctypes.c_wchar_p,
        integer,
        integer,
        ptr,
        ctypes.POINTER(integer),
        ctypes.POINTER(wintypes.SIZE),
    )
    text_out = bind(gdi, "TextOutW", wintypes.BOOL, ptr, integer, integer, ctypes.c_wchar_p, integer)
    set_bk_color = bind(gdi, "SetBkColor", wintypes.DWORD, ptr, wintypes.DWORD)
    set_viewport = bind(gdi, "SetViewportExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
    set_window = bind(gdi, "SetWindowExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
    graphics_mode = bind(gdi, "SetGraphicsMode", integer, ptr, integer)
    world = bind(gdi, "SetWorldTransform", wintypes.BOOL, ptr, ctypes.POINTER(XForm))
    ext_text_out = bind(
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
        ctypes.POINTER(integer),
    )
    set_viewport_origin = bind(gdi, "SetViewportOrgEx", wintypes.BOOL, ptr, integer, integer, ptr)
    set_text_align = bind(gdi, "SetTextAlign", wintypes.UINT, ptr, wintypes.UINT)
    character_extra = bind(gdi, "SetTextCharacterExtra", integer, ptr, integer)
    justification = bind(gdi, "SetTextJustification", wintypes.BOOL, ptr, integer, integer)
    move_to = bind(gdi, "MoveToEx", wintypes.BOOL, ptr, integer, integer, ptr)
    current_position = bind(gdi, "GetCurrentPositionEx", wintypes.BOOL, ptr, ctypes.POINTER(wintypes.POINT))
    origin = ORIGIN
    advances = None
    text = TEXT
    indices = None
    alignment = 0
    update = False
    stock = copy = None
    no_font = False
    spacing = []
    for kind, value in setup:
        if kind == "zoom":
            # Logical units are scaled about the origin; the text origin stays put on the device.
            numerator, denominator = value
            check(set_window(dc, SIZE[0] * denominator, SIZE[1] * denominator, None), "SetWindowExtEx")
            check(set_viewport(dc, SIZE[0] * numerator, SIZE[1] * numerator, None), "SetViewportExtEx")
            origin = tuple(v * denominator // numerator for v in ORIGIN)
        elif kind == "world":
            check(graphics_mode(dc, 2), "SetGraphicsMode")
            m11, m12, m21, m22 = value
            x, y = CENTRE
            transform = XForm(m11, m12, m21, m22, x - (m11 * x + m21 * y), y - (m12 * x + m22 * y))
            check(world(dc, ctypes.byref(transform)), "SetWorldTransform")
            origin = CENTRE
        elif kind == "flip":
            # A reflected compatible-mode page about the device centre.
            sx, sy = value
            check(set_window(dc, SIZE[0], SIZE[1], None), "SetWindowExtEx")
            check(set_viewport(dc, sx * SIZE[0], sy * SIZE[1], None), "SetViewportExtEx")
            check(set_viewport_origin(dc, SIZE[0] if sx < 0 else 0, SIZE[1] if sy < 0 else 0, None), "SetViewportOrgEx")
            origin = CENTRE
        elif kind == "align":
            alignment = value
            origin = CENTRE
        elif kind == "advances":
            advances = value
        elif kind == "text":
            text = value
        elif kind == "glyphs":
            indices = value
        elif kind == "update":
            update = True
        elif kind == "stock":
            stock = value
        elif kind == "copy":
            copy = value
        elif kind == "nofont":
            no_font = True
        else:
            spacing.append((kind, value))
    font = None
    logfont = ""
    if stock is not None or copy is not None:
        handle = check(stock_object(stock if stock is not None else copy), "GetStockObject")
        request = LogFont()
        check(get_object(handle, ctypes.sizeof(request), ctypes.byref(request)), "GetObjectW")
        logfont = " logfont=" + " ".join(f"{field}={getattr(request, field)!r}" for field, _ in LogFont._fields_)
        if stock is not None:
            check(select(dc, handle), "SelectObject")
        else:
            font = check(create_font(ctypes.byref(request)), "CreateFontIndirectW")
    elif not no_font:
        request = LogFont(weight=400, face=FAMILY)
        for field, setting in fields.items():
            setattr(request, field, setting)
        font = check(create_font(ctypes.byref(request)), "CreateFontIndirectW")
    previous = check(select(dc, font), "SelectObject") if font else None
    try:
        # Spacing applies to the selected font's DC state, as metafiles record it.
        for kind, value in spacing:
            if kind == "extra":
                character_extra(dc, value)
            else:
                check(justification(dc, *value), "SetTextJustification")
        if alignment or update:
            set_text_align(dc, alignment | (TA_UPDATECP if update else 0))
        if update:
            check(move_to(dc, *origin, None), "MoveToEx")
        selected = ctypes.create_unicode_buffer(64)
        check(face(dc, len(selected), selected), "GetTextFaceW")
        metric = TextMetric()
        check(metrics(dc, ctypes.byref(metric)), "GetTextMetricsW")
        widths = []
        for code in CHARACTERS:
            width = integer()
            check(char_width(dc, code, code, ctypes.byref(width)), "GetCharWidth32W")
            widths.append(width.value)
        glyphs = (wintypes.WORD * len(INDEXED))()
        mapped = glyph_indices(dc, INDEXED, len(INDEXED), glyphs, 0)
        size = wintypes.SIZE()
        check(extent(dc, "AB|", 3, ctypes.byref(size)), "GetTextExtentPoint32W")
        # Logical extents of each prefix of the drawn text.
        partial = (integer * len(text))()
        whole = wintypes.SIZE()
        check(extent_ex(dc, text, len(text), 0, None, partial, ctypes.byref(whole)), "GetTextExtentExPointW")
        drawn = text
        options = 0
        indexed = ""
        if indices is not None:
            drawn = "".join(map(chr, indices))
            options = ETO_GLYPH_INDEX
            words = (wintypes.WORD * len(indices))(*indices)
            indexed_size = wintypes.SIZE()
            ok = extent_i(dc, words, len(indices), ctypes.byref(indexed_size))
            indexed = f" extent_i={(ok, indexed_size.cx, indexed_size.cy)}"
        set_bk_color(dc, 0xC0C0C0)
        for _ in range(2 if update else 1):
            if advances or options:
                spaced = (integer * len(drawn))(*advances) if advances else None
                check(ext_text_out(dc, *origin, options, None, drawn, len(drawn), spaced), "ExtTextOutW")
            else:
                check(text_out(dc, *origin, drawn, len(drawn)), "TextOutW")
        position = ""
        if update:
            point = wintypes.POINT()
            check(current_position(dc, ctypes.byref(point)), "GetCurrentPositionEx")
            position = f" position={(point.x, point.y)}"
        image = capture(bits, *SIZE)
        image.save(output / f"{name}.png")
        dark = image.convert("L").point(lambda v: 255 if v < 128 else 0)
        background = image.convert("L").point(lambda v: 255 if v < 250 else 0)
        expected = None if stock is not None or copy is not None or no_font else fields.get("face", FAMILY)
        substituted = "" if expected in (None, selected.value) else " SUBSTITUTED"
        print(
            f"{name}: face={selected.value!r}{substituted} {metric.describe()}"
            f" widths={dict(zip((f'{c:02X}' for c in CHARACTERS), widths, strict=True))}"
            f" indices={mapped}:{list(glyphs)} extent={(size.cx, size.cy)} text={drawn!r}"
            f" partial={list(partial)}{indexed}{position}{logfont}"
            f" ink={dark.getbbox()} cells={background.getbbox()}",
            flush=True,
        )
    finally:
        if previous:
            select(dc, previous)
        if font:
            delete_object(font)


if __name__ == "__main__":
    main()
