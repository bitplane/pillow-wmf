"""The face native GDI draws a font without a name in, and the measures of Symbol, as text only.

A font without a name is realized for every charset, pitch and family, and at
other heights, widths, weights and settings, in device pixels:

    unnamed charset=C hint=H height=h width=w weight=W ... selected=NAME realized=R METRICS

HINT is its pitch and family byte, METRICS what GetTextMetrics gives. ``named``
lines ask the same of a family that is not installed, for comparison.

Then come Symbol's GetTextMetrics at one pixel for each unit of its em, and for
each of its codes the advance width, the ABC widths and the size and place of
the box around the character:

    symbol CODE width=N abc=A,B,C box=LEFT,TOP,WIDTH,HEIGHT

These are plain numbers. No outline, table or picture of the font is read.

``listed`` lines ask for cells of fonts made here, whose device metrics leave out
some sizes, with the box around the A, which is 0.7 em high.
"""

import argparse
import ctypes
import platform
import sys
from ctypes import wintypes
from pathlib import Path
from tempfile import TemporaryDirectory

from test_font import UNEVEN_DEVICE_CELLS, device_font_bytes
from windows_wmf_render import bind, check, module_versions, private_fonts, reference_surface

MISSING = "Pillow WMF Absent"
HINTS = tuple(family | pitch for family in (0, 0x10, 0x20, 0x30, 0x40, 0x50) for pitch in (0, 1, 2))
SOME_HINTS = (0, 1, 2, 0x10, 0x12, 0x20, 0x22, 0x31, 0x42, 0x52)
CHARSETS = (0, 1, 2, 77, 128, 129, 130, 134, 136, 161, 162, 163, 177, 178, 186, 204, 222, 238, 255)
SYMBOL_EM = 2048
GGO_METRICS = 0


class LogFont(ctypes.Structure):
    _fields_ = [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underline", "strikeout", "charset")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("out_precision", "clip_precision", "quality", "pitch")]
    _fields_ += [("face", ctypes.c_wchar * 32)]


class TextMetric(ctypes.Structure):
    _fields_ = [
        (name, wintypes.LONG)
        for name in ("height", "ascent", "descent", "internal", "external", "average", "maximum", "weight")
    ]
    _fields_ += [(name, wintypes.LONG) for name in ("overhang", "aspect_x", "aspect_y")]
    _fields_ += [(name, ctypes.c_wchar) for name in ("first", "last", "default", "break_")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underlined", "struck", "pitch", "charset")]


class ABC(ctypes.Structure):
    _fields_ = [("a", ctypes.c_int), ("b", wintypes.UINT), ("c", ctypes.c_int)]


class GlyphMetrics(ctypes.Structure):
    _fields_ = [("width", wintypes.UINT), ("height", wintypes.UINT), ("left", wintypes.LONG), ("top", wintypes.LONG)]
    _fields_ += [("advance_x", ctypes.c_short), ("advance_y", ctypes.c_short)]


class Matrix(ctypes.Structure):
    # FIXED values: a fraction of 65536 and a whole number.
    _fields_ = [(name, wintypes.DWORD) for name in ("m11", "m12", "m21", "m22")]


class Fonts:
    def __init__(self, gdi, dc):
        ptr, integer = ctypes.c_void_p, ctypes.c_int
        self.gdi, self.dc = gdi, dc
        self.create = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
        self.select = bind(gdi, "SelectObject", ptr, ptr, ptr)
        self.delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
        self.text_face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
        self.charset_info = bind(gdi, "GetTextCharsetInfo", integer, ptr, ptr, wintypes.DWORD)
        self.text_metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, ptr, ctypes.POINTER(TextMetric))
        self.outline = bind(
            gdi, "GetGlyphOutlineW", wintypes.DWORD, ptr, *[wintypes.UINT] * 2, ptr, wintypes.DWORD, ptr, ptr
        )
        self.previous = None

    def choose(self, face, *, height, width=0, weight=400, charset=0, hint=0, precision=0, quality=0, italic=0):
        request = LogFont(height, width, 0, 0, weight, italic, 0, 0, charset, precision, 0, quality, hint, face)
        font = check(self.create(ctypes.byref(request)), "CreateFontIndirectW")
        old = check(self.select(self.dc, font), "SelectObject")
        if self.previous:
            self.delete(old)
        else:
            self.previous = old

    def release(self):
        self.delete(self.select(self.dc, self.previous))

    def described(self):
        name = ctypes.create_unicode_buffer(64)
        self.text_face(self.dc, 64, name)
        metric = TextMetric()
        check(self.text_metrics(self.dc, ctypes.byref(metric)), "GetTextMetricsW")
        return (
            f"selected={name.value} realized={self.charset_info(self.dc, None, 0)} "
            f"cell={metric.height} ascent={metric.ascent} descent={metric.descent} internal={metric.internal} "
            f"average={metric.average} weight={metric.weight} italic={metric.italic} pitch={metric.pitch:#x}"
        )

    def box(self, character):
        """The size and place of the box around a character; there is no buffer for an outline."""
        box, identity = GlyphMetrics(), Matrix(1 << 16, 0, 0, 1 << 16)
        measured = self.outline(self.dc, character, GGO_METRICS, ctypes.byref(box), 0, None, ctypes.byref(identity))
        return "none" if measured == 0xFFFFFFFF else f"{box.left},{box.top},{box.width},{box.height}"

    def ask(self, label, face, **request):
        self.choose(face, **request)
        asked = " ".join(
            f"{name}={value:#x}" if name == "hint" else f"{name}={value}" for name, value in request.items()
        )
        print(f"{label} {asked} {self.described()}")


def print_unnamed(fonts):
    for charset in CHARSETS:
        for hint in HINTS:
            for height in (0, 15, -20, 41):
                fonts.ask("unnamed", "", charset=charset, hint=hint, height=height)
    for hint in SOME_HINTS:
        for height in (*range(1, 41), *range(-40, 0), 60, 100, -60, -100):
            fonts.ask("unnamed", "", hint=hint, height=height)
    for hint in (0, 0x12, 0x22, 0x31):
        for height in (0, 8, 10, 13, 15, 16, 20, 24, 29, 40, -11, -15):
            for width in (*range(1, 17), 20, 30):
                fonts.ask("unnamed", "", hint=hint, height=height, width=width)
    for charset in (0, 1, 128):
        for hint in (0, 1, 0x12, 0x20, 0x22, 0x31):
            for weight in (0, 100, 300, 350, 399, 401, 500, 550, 600, 700, 900):
                for height in (0, 13, 15, 20, 41, -88):
                    fonts.ask("unnamed", "", charset=charset, hint=hint, weight=weight, height=height)
    for hint in (0, 1, 0x12, 0x22, 0x31):
        for weight in (0, 400, 700):
            for height in (0, 13, 15, 20, 41, -88):
                for field, values in (
                    ("precision", (1, 2, 3, 4, 5, 6, 7, 8, 10)),
                    ("quality", (1, 2, 3, 4)),
                    ("italic", (1,)),
                ):
                    for value in values:
                        fonts.ask("unnamed", "", hint=hint, weight=weight, height=height, **{field: value})
    for hint in SOME_HINTS:
        for weight in (0, 400):
            for height in (0, 13, 15, 41):
                fonts.ask("named", MISSING, hint=hint, weight=weight, height=height)


def print_symbol(fonts):
    fonts.choose("Symbol", height=-SYMBOL_EM, charset=2)
    print(f"symbol em={SYMBOL_EM} {fonts.described()}")
    ptr, uint = ctypes.c_void_p, wintypes.UINT
    widths = bind(fonts.gdi, "GetCharWidth32W", wintypes.BOOL, ptr, uint, uint, ptr)
    spaces = bind(fonts.gdi, "GetCharABCWidthsW", wintypes.BOOL, ptr, uint, uint, ptr)
    for code in range(0x20, 0x100):
        character = 0xF000 | code
        width, space = ctypes.c_int(), ABC()
        check(widths(fonts.dc, character, character, ctypes.byref(width)), "GetCharWidth32W")
        check(spaces(fonts.dc, character, character, ctypes.byref(space)), "GetCharABCWidthsW")
        spaces_around = f"{space.a},{space.b},{space.c}"
        print(f"symbol {code:#x} width={width.value} abc={spaces_around} box={fonts.box(character)}")
    for height, width in ((-100, 0), (-100, 40), (-100, 80), (100, 0), (15, 0), (15, 11), (-12, 0), (-12, 5)):
        fonts.ask("symbol", "Symbol", height=height, width=width, charset=2)


def print_listed(fonts, folder):
    paths = []
    for family, cells in UNEVEN_DEVICE_CELLS.items():
        paths.append(Path(folder, f"{family}.ttf"))
        paths[-1].write_bytes(device_font_bytes(family, cells))
    with private_fonts(paths):
        for family in UNEVEN_DEVICE_CELLS:
            for height in (*range(1, 31), *range(-17, -6)):
                fonts.choose(family, height=height)
                print(f"listed height={height} box={fonts.box(ord('A'))} {fonts.described()}")
        fonts.choose("", height=0)


def main():
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")  # Face names need not fit the console's code page.
    print(f"Windows face metrics probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    with reference_surface(64, 64) as (gdi, dc, _), TemporaryDirectory() as folder:
        fonts = Fonts(gdi, dc)
        print_listed(fonts, folder)
        print_symbol(fonts)
        print_unnamed(fonts)
        fonts.release()


if __name__ == "__main__":
    main()
