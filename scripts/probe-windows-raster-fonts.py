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

``--default-only`` instead loads, one by one, modules whose default
character is inside the range, one past it and far past it, and records how
each loads and draws characters the font lacks, through GDI and a WMF.
"""

import argparse
import ctypes
import json
from ctypes import wintypes
from pathlib import Path

from PIL import Image
from raster_font import (
    ABC_FAMILY,
    BREAK_FAMILY,
    CGA_FAMILY,
    COLOUR_FAMILY,
    DEFAULT_FAMILIES,
    EGA_FAMILY,
    FAMILY,
    FIXED_FAMILY,
    FONT_PATH,
    LARGE_FAMILY,
    MIXED_CGA_FAMILY,
    MIXED_FAMILY,
    MIXED_WIDE_FAMILY,
    V1_FAMILY,
    V1_FIXED_FAMILY,
    V3_FAMILY,
    WIDE_FAMILY,
    default_modules,
    fon_bytes,
    ladder_bytes,
    metafile_cases,
    variant_modules,
)
from windows_wmf_render import bind, check, private_fonts, reference_surface, render_emf, render_wmf

RECORDED = Path(__file__).resolve().parents[1] / "test/unit/raster_font_layout.json"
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
    CGA_FAMILY,
    WIDE_FAMILY,
    MIXED_CGA_FAMILY,
    MIXED_WIDE_FAMILY,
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
    justified = ("text", JUSTIFIED)
    result = {}

    def add(name, fields, *setup):
        result[name.replace("--", "-minus-")] = ({"height": 14, **fields}, setup)

    # Request qualities: PROOF_QUALITY (2) disables raster scaling.
    for quality in (1, 3, 4, 5, 6):
        add(f"quality-{quality}-height-40", {"quality": quality, "height": 40})
    for height in (8, 16, 17, 18, 22, 25, 30, 40, -12, -16):
        add(f"quality-2-height-{height}", {"quality": 2, "height": height})
    add("quality-2-width-12", {"quality": 2, "width": 12})
    add("quality-2-styled-30", {**styled, "quality": 2, "height": 30})
    add("quality-2-zoom-2-1", {"quality": 2}, ("zoom", (2, 1)))
    # Stock fonts and the default font under transforms and spacing.
    for key, step in (("stock-13", ("stock", 13)), ("nofont", ("nofont", 0)), ("stock-17", ("stock", 17))):
        add(f"{key}-turn-a", {}, ("world", (0, 1, -1, 0)), step)
        add(f"{key}-world-2", {}, ("world", (2, 0, 0, 2)), step)
        add(f"{key}-flip-x", {}, ("flip", (-1, 1)), step)
        add(f"{key}-zoom-1-2", {}, ("zoom", (1, 2)), step)
    add("stock-13-world-0-2-minus1-0", {}, ("world", (0, 2, -1, 0)), ("stock", 13))
    add("stock-13-zoom-2-1-extra-2", {}, ("zoom", (2, 1)), ("stock", 13), ("extra", 2))
    add("stock-13-zoom-2-1-advances", {}, ("zoom", (2, 1)), ("stock", 13), ("advances", (12, 3, 9, 1, 8, 2)))
    add("stock-13-zoom-2-1-align-center", {}, ("zoom", (2, 1)), ("stock", 13), ("align", 6))
    add("stock-10-zoom-3-2", {}, ("zoom", (3, 2)), ("stock", 10))
    # Negative character extra against narrow advances (| is 3, space 4).
    for extra in (-2, -4, -5, -6, -9, -10, -11):
        add(f"extra-{extra}", {}, ("extra", extra))
    add("extra-minus-4-bold", {"weight": 700}, ("extra", -4))
    add("extra-minus-5-bold", {"weight": 700}, ("extra", -5))
    add("extra-minus-3-zoom-3-2", {}, ("zoom", (3, 2)), ("extra", -3))
    add("extra-minus-2-zoom-3-2", {}, ("zoom", (3, 2)), ("extra", -2))
    add("extra-minus-3-italic", {"italic": 1}, ("extra", -3))
    add("extra-minus-4-justify-6-3", {}, ("extra", -4), ("justify", (6, 3)), justified)
    # Strikes for non-square pixels, alone and beside a square strike.
    for face, key, heights in (
        (EGA_FAMILY, "ega", (21, 35, 42, 56, 70, 84)),
        (CGA_FAMILY, "cga", (14, 28, 42, 56, 84, -12)),
        (WIDE_FAMILY, "wide", (14, 28, 42, 56)),
        (MIXED_FAMILY, "mixed", (17, 18, 20, 21, 22, 23, 24, 25, 26, 27, -15, -16, -17)),
        (MIXED_CGA_FAMILY, "mixed-cga", (19, 20, 22, 24, 26, 30, 36, 38)),
        (MIXED_WIDE_FAMILY, "mixed-wide", (19, 20, 22, 24, 26, 30, 36, 38)),
    ):
        for height in heights:
            add(f"{key}-height-{height}", {"face": face, "height": height})
    for face, key in ((EGA_FAMILY, "ega"), (CGA_FAMILY, "cga"), (WIDE_FAMILY, "wide")):
        for width in (6, 9, 12, 18):
            add(f"{key}-width-{width}", {"face": face, "width": width})
        add(f"{key}-styled-28", {**styled, "face": face, "height": 28})
        add(f"{key}-zoom-2-1", {"face": face}, ("zoom", (2, 1)))
    # Aligned, updating and spaced runs turned with a non-uniform scale.
    for matrix in ((0, 2, -1, 0), (0, 1, -2, 0), (-2, 0, 0, -1), (0, -1, 3, 0)):
        label = "scaled-" + "-".join(str(v).replace("-", "minus") for v in matrix)
        world = ("world", matrix)
        add(f"{label}-align-center", {}, world, ("align", 6))
        add(f"{label}-align-right", {}, world, ("align", 2))
        add(f"{label}-advances", {}, world, ("advances", (12, 3, 9, 1, 8, 2)))
        add(f"{label}-update", {}, world, ("update", 0))
        add(f"{label}-extra-2", {}, world, ("extra", 2))
        add(f"{label}-justify-7-3", {}, world, ("justify", (7, 3)), justified)
    return result


def default_faces():
    """Module file name -> (bytes, family, cell height) of each default-character face.

    The vector faces run from 0x20 to 0xFF. Two have glyphs placed by their
    codes, one with its default character 0x7F and one 0xF0 past its first;
    a third has the usual glyphs and the latter default.
    """
    from vector_font import DESCRIPTION, LOADABLE, vector_fnt_bytes

    faces = {name: (data, DEFAULT_FAMILIES[name][0], 14) for name, data in default_modules().items()}
    for name, family, unique, default in (
        ("default-vector.fon", "Pillow WMF Vector Beyond", True, 0xF0),
        ("default-vector-control.fon", "Pillow WMF Vector Marked", True, None),
        ("default-vector-plain.fon", "Pillow WMF Vector Crosses", False, 0xF0),
    ):
        font = bytearray(vector_fnt_bytes(face=family, unique=unique, **LOADABLE))
        if default is not None:
            font[97] = default  # dfDefaultChar
        module = fon_bytes([bytes(font)], module=family, description=DESCRIPTION % family.encode())
        faces[name] = (module, family, 40)
    return faces


def default_cases():
    """Name -> (LOGFONT fields, setup steps) of each default-character face.

    U+2026 is ANSI 0x85; glyph index 0x1B0 and U+0100 are outside every
    font, A-grave outside all but those running to 0xFF.
    """
    result = {}
    for name, (_, family, height) in default_faces().items():
        key = name.removesuffix(".fon")
        fields = {"height": height, "face": family}
        result[f"{key}-ellipsis"] = (fields, (("text", "A\u2026B"),))
        result[f"{key}-agrave"] = (fields, (("text", "A\xc0B"),))
        result[f"{key}-amacron"] = (fields, (("text", "A\u0100B"),))
        result[f"{key}-index"] = (fields, (("glyphs", (0x41, 0x1B0, 0x42)),))
    return result


def default_metafiles():
    """Name -> WMF bytes drawing ANSI A, 0x85, B with each default-character face."""
    from pillow_wmf import Font, Recorder

    result = {}
    for name, (_, family, height) in default_faces().items():
        recorder = Recorder()
        recorder.set_background_color(0xC0C0C0)
        face = family.encode("latin-1").ljust(32, b"\0")
        recorder.select_object(recorder.create_font(Font(face_name=face, height=height, weight=400)))
        recorder.text_out(*ORIGIN, b"A\x85B")
        result[f"wmf-{name.removesuffix('.fon')}"] = recorder.to_bytes()
    return result


def main_default(output):
    cases, metafiles = default_cases(), default_metafiles()
    # Each module alone, so one that native GDI refuses leaves the others' results.
    for name, (data, family, _) in default_faces().items():
        path = output / name
        path.write_bytes(data)
        with optional_fonts([path]):
            try:
                with reference_surface(*SIZE) as (gdi, dc, _):
                    enumerate_strikes(gdi, dc, family)
                for case, (fields, setup) in cases.items():
                    if fields["face"] == family:
                        with reference_surface(*SIZE) as (gdi, dc, bits):
                            measure(gdi, dc, bits, case, fields, setup, output)
                case = f"wmf-{path.stem}"
                image = render_wmf(metafiles[case], *SIZE)
                image.save(output / f"{case}.png")
                dark = image.convert("L").point(lambda v: 255 if v < 128 else 0)
                background = image.convert("L").point(lambda v: 255 if v < 250 else 0)
                print(f"{case}: wmf ink={dark.getbbox()} cells={background.getbbox()}", flush=True)
            except Exception as error:  # Reported, so the next module still runs.
                print(f"{path.name}: failed {error!r}", flush=True)


def capture(bits, width, height):
    pixels = ctypes.string_at(bits, width * height * 4)
    return Image.frombuffer("RGBA", (width, height), pixels, "raw", "BGRA", 0, 1).convert("RGB")


def recorded_cases():
    """Name -> (LOGFONT fields, setup steps, the surface as runs) of each case that the unit tests compare.

    Those that a system font drew have no surface, and are left out.
    """
    native = json.loads(RECORDED.read_text())
    return {
        name: (case["font"], case["setup"], native["images"][case["image"]])
        for name, case in native["cases"].items()
        if "font" in case and "image" in case
    }


def recorded_surface(runs):
    image = Image.new("RGB", SIZE, (255, 255, 255))
    if runs["cell"]:
        image.paste((192, 192, 192), tuple(runs["cell"]))
    for y, left, right in runs["ink"]:
        image.paste((0, 0, 0), (left, y, right, y + 1))
    return image


def main_recorded(output):
    """Draw the recorded cases again, and say which still come out as recorded."""
    modules = {"ladder.fon": ladder_bytes(), **variant_modules()}
    for name, data in modules.items():
        (output / name).write_bytes(data)
    cases, differing = recorded_cases(), []
    with private_fonts([FONT_PATH]), optional_fonts([output / name for name in modules]):
        for name, (fields, setup, runs) in cases.items():
            with reference_surface(*SIZE) as (gdi, dc, bits):
                measure(gdi, dc, bits, name, fields, setup, output)
                if capture(bits, *SIZE).tobytes() != recorded_surface(runs).tobytes():
                    differing.append(name)
    print(f"{len(cases) - len(differing)} of {len(cases)} as recorded; different: {differing}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--default-only", action="store_true")
    parser.add_argument("--recorded", action="store_true", help=main_recorded.__doc__)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    if args.default_only:
        main_default(args.output)
        return
    if args.recorded:
        main_recorded(args.output)
        return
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
        elif kind in ("flip", "advanced-flip"):
            if kind == "advanced-flip":
                check(graphics_mode(dc, 2), "SetGraphicsMode")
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
        logfont = " logfont=" + " ".join(f"{field}={getattr(request, field)!a}" for field, _ in LogFont._fields_)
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
            f"{name}: face={selected.value!a}{substituted} {metric.describe()}"
            f" widths={dict(zip((f'{c:02X}' for c in CHARACTERS), widths, strict=True))}"
            f" indices={mapped}:{list(glyphs)} extent={(size.cx, size.cy)} text={drawn!a}"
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
