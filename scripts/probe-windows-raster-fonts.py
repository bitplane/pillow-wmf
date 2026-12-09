"""Measure native selection, metrics and drawing of the controlled raster font.

Each case creates one LOGFONT on the shared reference surface and records the
selected face, TEXTMETRIC, character widths, a text extent, the logical
extent of each prefix of the drawn text and the drawn pixels. A face other than the controlled one is reported, not hidden: some
cases deliberately ask for TrueType or another charset.

The drawn text holds only characters the raster face draws itself: control
characters such as DEL are drawn with a system fallback face, through ANSI
output as well as Unicode. Generated faces (``raster_font.ladder_bytes``)
show per-strike metrics and weight simulation.
"""

import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path

from PIL import Image
from raster_font import FAMILY, FONT_PATH, LADDER_FAMILIES, TALL_FAMILY, ladder_bytes
from windows_wmf_render import bind, check, private_fonts, reference_surface

SIZE = (640, 240)
ORIGIN = (16, 24)
CENTRE = (320, 120)
TEXT = "AB| \xc0B"
# Heights chosen so that, together, they split the open penalty bounds most finely.
PENALTY_LADDER = (-239, -231, -223, -216, -215, -209, -207, -199, -195, -191, -185, -179, -173)
PENALTY_LEAD = (-159, -153, -131)
PENALTY_TALL = (-383, -375, -367, -363, -359, -356, -351, -349, -343, -293, -287, -286, 329, 392, 399)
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
    """Name -> (LOGFONT fields, setup steps of (kind, value))."""
    styled = {"height": 14, "weight": 700, "italic": 1, "underline": 1, "strikeout": 1}
    advances = ("advances", (12, 3, 9, 1, 8, 2))
    repeat = ("text", "AAAAABBBBB|||||     AB")
    result = {"height-14": ({"height": 14}, ())}
    # Heights whose strike choice depends on where the penalties for scaling
    # six, seven and eight times lie within the bounds the earlier runs left.
    for face, key, heights in (
        (FAMILY, "raster", (-112, -120, -127)),
        (LADDER_FAMILIES[0], "ladder", PENALTY_LADDER),
        (LADDER_FAMILIES[1], "lead", PENALTY_LEAD),
        (TALL_FAMILY, "tall", PENALTY_TALL),
    ):
        for height in heights:
            sign = "" if height > 0 else "minus-"
            result[f"penalty-{key}-{sign}{abs(height)}"] = ({"face": face, "height": height}, ())
    # Explicit heights under fractional GM_COMPATIBLE scales, with integral
    # scales for comparison; repeated glyphs show how advances accumulate.
    for (numerator, denominator), height in (
        ((3, 2), 14),
        ((3, 2), 7),
        ((3, 2), -12),
        ((4, 3), 14),
        ((5, 4), 16),
        ((2, 3), 21),
        ((5, 2), 6),
        ((7, 4), 8),
        ((1, 2), 28),
        ((2, 1), 7),
        ((3, 1), 5),
    ):
        zoom = ("zoom", (numerator, denominator))
        name = f"zoom-{numerator}-{denominator}-height-{height}".replace("--", "-minus-")
        result[name] = ({"height": height}, (zoom,))
        result[f"{name}-repeat"] = ({"height": height}, (zoom, repeat))
    result["zoom-3-2-height-14-width-6"] = ({"height": 14, "width": 6}, (("zoom", (3, 2)), repeat))
    result["zoom-3-2-height-14-styled"] = (styled, (("zoom", (3, 2)),))
    result["zoom-3-2-height-14-advances"] = ({"height": 14}, (("zoom", (3, 2)), advances))
    # Centred and right-aligned runs of even and odd widths on a horizontally
    # reflected page.
    flip = ("flip", (-1, 1))
    for align, label in ((6, "center"), (2, "right")):
        for text in ("AB", "AB|"):
            result[f"flip-x-align-{label}-{text.replace('|', 'bar')}"] = (
                {"height": 14},
                (flip, ("align", align), ("text", text)),
            )
        result[f"flip-x-align-{label}-italic"] = ({"height": 14, "italic": 1}, (flip, ("align", align)))
        result[f"flip-x-align-{label}-bold"] = ({"height": 14, "weight": 700}, (flip, ("align", align)))
        result[f"flip-x-align-{label}-styled"] = (styled, (flip, ("align", align)))
        result[f"flip-xy-align-{label}"] = ({"height": 14}, (("flip", (-1, -1)), ("align", align)))
        result[f"align-{label}-italic"] = ({"height": 14, "italic": 1}, (("align", align),))
    return result


def capture(bits, width, height):
    pixels = ctypes.string_at(bits, width * height * 4)
    return Image.frombuffer("RGBA", (width, height), pixels, "raw", "BGRA", 0, 1).convert("RGB")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    ladder = args.output / "ladder.fon"
    ladder.write_bytes(ladder_bytes())
    with private_fonts([FONT_PATH, ladder]):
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
    origin = ORIGIN
    advances = None
    text = TEXT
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
            set_text_align(dc, value)
            origin = CENTRE
        elif kind == "advances":
            advances = value
        elif kind == "text":
            text = value
    request = LogFont(weight=400, face=FAMILY)
    for field, setting in fields.items():
        setattr(request, field, setting)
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
        # Logical extents of each prefix of the drawn text.
        partial = (integer * len(text))()
        whole = wintypes.SIZE()
        check(extent_ex(dc, text, len(text), 0, None, partial, ctypes.byref(whole)), "GetTextExtentExPointW")
        set_bk_color(dc, 0xC0C0C0)
        if advances:
            spacing = (integer * len(text))(*advances)
            check(ext_text_out(dc, *origin, 0, None, text, len(text), spacing), "ExtTextOutW")
        else:
            check(text_out(dc, *origin, text, len(text)), "TextOutW")
        image = capture(bits, *SIZE)
        image.save(output / f"{name}.png")
        dark = image.convert("L").point(lambda v: 255 if v < 128 else 0)
        background = image.convert("L").point(lambda v: 255 if v < 250 else 0)
        substituted = "" if selected.value == fields.get("face", FAMILY) else " SUBSTITUTED"
        print(
            f"{name}: face={selected.value!r}{substituted} {metric.describe()}"
            f" widths={dict(zip((f'{c:02X}' for c in CHARACTERS), widths, strict=True))}"
            f" extent={(size.cx, size.cy)} text={text!r} partial={list(partial)}"
            f" ink={dark.getbbox()} cells={background.getbbox()}",
            flush=True,
        )
    finally:
        select(dc, previous)
        delete_object(font)


if __name__ == "__main__":
    main()
