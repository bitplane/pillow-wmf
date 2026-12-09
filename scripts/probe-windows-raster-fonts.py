"""Measure native selection, metrics and drawing of the controlled raster font.

Each case creates one LOGFONT on the shared reference surface and records the
selected face, TEXTMETRIC, character widths, a text extent and the drawn
pixels. A face other than the controlled one is reported, not hidden: some
cases deliberately ask for TrueType or another charset.

The drawn text holds only characters the raster face draws itself: Unicode
output of control characters such as DEL is shaped with a system fallback
face. One case draws DEL through ANSI output instead.
"""

import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path

from PIL import Image
from raster_font import FAMILY, FONT_PATH
from windows_wmf_render import bind, check, private_fonts, reference_surface

SIZE = (640, 240)
ORIGIN = (16, 24)
CENTRE = (320, 120)
TEXT = "AB| \xc0B"
ANSI_TEXT = b"AB\x7f| \xc0B"
CHARACTERS = (0x1F, 0x20, 0x41, 0x42, 0x7C, 0x7F, 0xC0)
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
    """Name -> (LOGFONT fields, surface setup)."""
    result = {"height-14": ({"height": 14}, None)}
    for weight in (450, 500, 550, 599):
        result[f"weight-{weight}"] = ({"height": 14, "weight": weight}, None)
    # The default height, alone, mapped, with a width and simulated bold.
    result["default"] = ({}, None)
    result["default-zoom-2"] = ({}, ("zoom", (2, 1)))
    result["default-width-12"] = ({"width": 12}, None)
    result["default-bold"] = ({"weight": 700}, None)
    # Scale factors past five.
    for factor in range(6, 11):
        result[f"height-{19 * factor}"] = ({"height": 19 * factor}, None)
        result[f"width-{6 * factor}"] = ({"height": 14, "width": 6 * factor}, None)
    result["height-minus-90"] = ({"height": -90}, None)
    # Decoration rules across strikes and styles.
    for height in (19, 38):
        result[f"decorated-{height}"] = ({"height": height, "underline": 1, "strikeout": 1}, None)
    for height in (11, 28):
        result[f"decorated-bold-{height}"] = (
            {"height": height, "weight": 700, "underline": 1, "strikeout": 1},
            None,
        )
    for height in (14, 28, 57):
        result[f"decorated-italic-{height}"] = (
            {"height": height, "italic": 1, "underline": 1, "strikeout": 1},
            None,
        )
    for height in (19, 42):
        result[f"decorated-bold-italic-{height}"] = (
            {"height": height, "weight": 700, "italic": 1, "underline": 1, "strikeout": 1},
            None,
        )
    # Bold italic glyph placement under independent horizontal and vertical factors.
    for height, width in ((14, 12), (14, 18), (28, 6), (42, 0), (42, 6)):
        result[f"bold-italic-{height}-width-{width}"] = (
            {"height": height, "width": width, "weight": 700, "italic": 1},
            None,
        )
    # Reflected and rotated mappings.
    for name, matrix in (
        ("rotate-90", (0, -1, 1, 0)),
        ("rotate-180", (-1, 0, 0, -1)),
        ("rotate-270", (0, 1, -1, 0)),
        ("mirror-x", (-1, 0, 0, 1)),
        ("mirror-y", (1, 0, 0, -1)),
        ("shear", (1, 0, 0.5, 1)),
        ("rotate-30", (0.8660254, -0.5, 0.5, 0.8660254)),
    ):
        result[f"advanced-{name}"] = ({"height": 14}, ("world", matrix))
        if name in ("rotate-90", "rotate-180"):
            result[f"advanced-{name}-styled"] = (
                {"height": 14, "weight": 700, "italic": 1, "underline": 1, "strikeout": 1},
                ("world", matrix),
            )
    for name, signs in (("flip-x", (-1, 1)), ("flip-y", (1, -1)), ("flip-xy", (-1, -1))):
        result[name] = ({"height": 14}, ("flip", signs))
        result[f"{name}-styled"] = (
            {"height": 14, "weight": 700, "italic": 1, "underline": 1, "strikeout": 1},
            ("flip", signs),
        )
    result["escapement-900-zoom-2"] = ({"height": 14, "escapement": 900, "orientation": 900}, ("zoom", (2, 1)))
    # ANSI output reaches the font's own DEL glyph.
    result["ansi"] = ({"height": 14}, ("ansi", None))
    # Explicit advances, and alignment with italic overhang.
    styled = {"height": 14, "weight": 700, "italic": 1, "underline": 1, "strikeout": 1}
    result["advances"] = ({"height": 14}, ("advances", (12, 3, 9, 1, 8, 2)))
    result["advances-styled"] = (styled, ("advances", (12, 3, 9, 1, 8, 2)))
    for alignment, label in ((2, "right"), (6, "center"), (24, "baseline"), (8, "bottom")):
        result[f"align-{label}-italic"] = ({"height": 14, "italic": 1}, ("align", alignment))
    return result


def capture(bits, width, height):
    pixels = ctypes.string_at(bits, width * height * 4)
    return Image.frombuffer("RGBA", (width, height), pixels, "raw", "BGRA", 0, 1).convert("RGB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    with private_fonts([FONT_PATH]):
        with reference_surface(*SIZE) as (gdi, dc, _):
            enumerate_strikes(gdi, dc)
        for name, (fields, setup) in cases().items():
            with reference_surface(*SIZE) as (gdi, dc, bits):
                measure(gdi, dc, bits, name, fields, setup, args.output)


def enumerate_strikes(gdi, dc):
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

    request = LogFont(charset=1, face=FAMILY)
    enum(dc, ctypes.byref(request), callback, None, 0)


def measure(gdi, dc, bits, name, fields, setup, output):
    ptr = ctypes.c_void_p
    integer = ctypes.c_int
    create_font = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
    select = bind(gdi, "SelectObject", ptr, ptr, ptr)
    delete_object = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
    face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
    metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, ptr, ctypes.POINTER(TextMetric))
    char_width = bind(gdi, "GetCharWidth32W", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ctypes.POINTER(integer))
    extent = bind(
        gdi, "GetTextExtentPoint32W", wintypes.BOOL, ptr, ctypes.c_wchar_p, integer, ctypes.POINTER(wintypes.SIZE)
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
    text_out_a = bind(gdi, "TextOutA", wintypes.BOOL, ptr, integer, integer, ctypes.c_char_p, integer)
    set_viewport_origin = bind(gdi, "SetViewportOrgEx", wintypes.BOOL, ptr, integer, integer, ptr)
    set_text_align = bind(gdi, "SetTextAlign", wintypes.UINT, ptr, wintypes.UINT)
    origin = ORIGIN
    kind, value = setup or (None, None)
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
        # Reflected compatible-mode mappings about the device centre.
        sx, sy = value
        check(set_window(dc, SIZE[0], SIZE[1], None), "SetWindowExtEx")
        check(set_viewport(dc, sx * SIZE[0], sy * SIZE[1], None), "SetViewportExtEx")
        check(set_viewport_origin(dc, SIZE[0] if sx < 0 else 0, SIZE[1] if sy < 0 else 0, None), "SetViewportOrgEx")
        origin = CENTRE
    elif kind == "align":
        set_text_align(dc, value)
        origin = CENTRE
    request = LogFont(weight=400, face=FAMILY)
    for field, value in fields.items():
        setattr(request, field, value)
    font = check(create_font(ctypes.byref(request)), "CreateFontIndirectW")
    previous = check(select(dc, font), "SelectObject")
    try:
        selected = ctypes.create_unicode_buffer(64)
        check(face(dc, len(selected), selected), "GetTextFaceW")
        metric = TextMetric()
        check(metrics(dc, ctypes.byref(metric)), "GetTextMetricsW")
        widths = []
        for code in CHARACTERS:
            width = integer()
            check(char_width(dc, code, code, ctypes.byref(width)), "GetCharWidth32W")
            widths.append(width.value)
        size = wintypes.SIZE()
        check(extent(dc, "AB|", 3, ctypes.byref(size)), "GetTextExtentPoint32W")
        set_bk_color(dc, 0xC0C0C0)
        if kind == "ansi":
            check(text_out_a(dc, *origin, ANSI_TEXT, len(ANSI_TEXT)), "TextOutA")
        elif kind == "advances":
            advances = (integer * len(TEXT))(*value)
            check(ext_text_out(dc, *origin, 0, None, TEXT, len(TEXT), advances), "ExtTextOutW")
        else:
            check(text_out(dc, *origin, TEXT, len(TEXT)), "TextOutW")
        image = capture(bits, *SIZE)
        image.save(output / f"{name}.png")
        dark = image.convert("L").point(lambda v: 255 if v < 128 else 0)
        background = image.convert("L").point(lambda v: 255 if v < 250 else 0)
        substituted = "" if selected.value == FAMILY else " SUBSTITUTED"
        print(
            f"{name}: face={selected.value!r}{substituted} {metric.describe()}"
            f" widths={dict(zip((f'{c:02X}' for c in CHARACTERS), widths, strict=True))}"
            f" extent={(size.cx, size.cy)} ink={dark.getbbox()} cells={background.getbbox()}",
            flush=True,
        )
    finally:
        select(dc, previous)
        delete_object(font)


if __name__ == "__main__":
    main()
