"""Measure native selection, metrics and drawing of the controlled raster font.

Each case creates one LOGFONT on the shared reference surface and records the
selected face, TEXTMETRIC, character widths, a text extent and the drawn
pixels. A face other than the controlled one is reported, not hidden: some
cases deliberately ask for TrueType or another charset.
"""

import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path

from PIL import Image
from raster_font import FAMILY, FONT_PATH
from windows_wmf_render import bind, check, private_fonts, reference_surface

SIZE = (320, 112)
ORIGIN = (16, 24)
TEXT = "AB| \x7f\xc0B"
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
    result = {}
    for height in (
        0,
        1,
        5,
        8,
        9,
        10,
        11,
        12,
        13,
        14,
        15,
        17,
        18,
        19,
        20,
        21,
        22,
        25,
        27,
        28,
        29,
        33,
        38,
        42,
        57,
        76,
        95,
    ):
        result[f"height-{height}"] = ({"height": height}, None)
    for height in (-6, -7, -8, -9, -10, -11, -12, -13, -16, -17, -18, -24, -32, -48):
        result[f"height-minus-{-height}"] = ({"height": height}, None)
    for width in (1, 2, 3, 4, 5, 6, 8, 9, 12, 13, 20):
        result[f"width-{width}"] = ({"height": 14, "width": width}, None)
    result["width-6-height-28"] = ({"height": 28, "width": 6}, None)
    for height in (11, 14, 28):
        for weight in (100, 400, 600, 700, 900):
            for italic in (0, 1):
                result[f"style-{height}-{weight}-{'italic' if italic else 'roman'}"] = (
                    {"height": height, "weight": weight, "italic": italic},
                    None,
                )
        result[f"underline-{height}"] = ({"height": height, "underline": 1}, None)
        result[f"strikeout-{height}"] = ({"height": height, "strikeout": 1}, None)
        result[f"decorated-bold-italic-{height}"] = (
            {"height": height, "underline": 1, "strikeout": 1, "weight": 700, "italic": 1},
            None,
        )
    for escapement in (450, 900, 1800, 2700):
        result[f"escapement-{escapement}"] = ({"height": 14, "escapement": escapement, "orientation": escapement}, None)
    for precision in (1, 2, 3, 4, 5, 6, 7, 8, 10):
        result[f"precision-{precision}"] = ({"height": 14, "out_precision": precision}, None)
    for charset in (1, 2, 128, 204, 255):
        result[f"charset-{charset}"] = ({"height": 14, "charset": charset}, None)
    for quality in (2, 3, 4, 5, 6):
        result[f"quality-{quality}"] = ({"height": 14, "quality": quality}, None)
    result["pitch-fixed"] = ({"height": 14, "pitch_and_family": 1}, None)
    result["zoom-2"] = ({"height": 14}, ("zoom", (2, 1)))
    result["zoom-3-2"] = ({"height": 14}, ("zoom", (3, 2)))
    result["advanced-scale-2"] = ({"height": 14}, ("world", (2, 0, 0, 2)))
    result["advanced-stretch-x"] = ({"height": 14}, ("world", (2, 0, 0, 1)))
    result["advanced-rotate-90"] = ({"height": 14}, ("world", (0, -1, 1, 0)))
    result["advanced-mirror-y"] = ({"height": 14}, ("world", (1, 0, 0, -1)))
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
    origin = ORIGIN
    if setup and setup[0] == "zoom":
        # Logical units are scaled about the origin; the text origin stays put on the device.
        numerator, denominator = setup[1]
        check(set_window(dc, SIZE[0] * denominator, SIZE[1] * denominator, None), "SetWindowExtEx")
        check(set_viewport(dc, SIZE[0] * numerator, SIZE[1] * numerator, None), "SetViewportExtEx")
        origin = tuple(v * denominator // numerator for v in ORIGIN)
    elif setup and setup[0] == "world":
        check(graphics_mode(dc, 2), "SetGraphicsMode")
        m11, m12, m21, m22 = setup[1]
        x, y = 160, 56
        transform = XForm(m11, m12, m21, m22, x - (m11 * x + m21 * y), y - (m12 * x + m22 * y))
        check(world(dc, ctypes.byref(transform)), "SetWorldTransform")
        origin = (x - 40, y)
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
