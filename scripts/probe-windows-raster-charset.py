"""Which face native GDI realizes for a raster face asked for in a charset it lacks.

Each line names one request and what GDI realized for it, with the face
name, TEXTMETRIC, the extent of "AB|" and the advances of its characters:

    env=E face=F charset=C height=H weight=W italic=I quality=Q hint=P ->
        selected=NAME tm=HEIGHT,ASCENT,DESCENT,INTERNAL,EXTERNAL,AVERAGE,MAXIMUM,WEIGHT,PITCH,CHARSET
        extent=CX,CY widths=A,B,|

``env=alone`` has only the controlled raster and vector faces loaded;
``env=reference`` also every font the reference renderer loads, as
``update-goldens.py`` does. The requested faces are the controlled raster
face, raster faces with its strikes under other pitch and family bytes, a
vector face and a missing family, as a control. Only names and metrics are
reported; no pixels are kept.
"""

import argparse
import ctypes
import platform
import sys
import tempfile
from contextlib import ExitStack, contextmanager
from ctypes import wintypes
from pathlib import Path

from raster_font import FAMILY, FONT_PATH, STRIKES, fixed_glyphs, fnt_bytes, fon_bytes, strike_glyphs
from vector_font import DESCRIPTION, LOADABLE, vector_fnt_bytes
from windows_wmf_render import bind, check, module_versions, private_fonts, reference_surface

ROOT = Path(__file__).resolve().parents[1]
MISSING = "Pillow WMF Absent"
# Raster faces with the controlled strikes under other pitch and family bytes, and a vector face.
RASTER_VARIANTS = {
    "Pillow WMF Charset Fixed Raster": 0x30,
    "Pillow WMF Charset Roman Raster": 0x11,
    "Pillow WMF Charset Modern Raster": 0x31,
    "Pillow WMF Charset Script Raster": 0x41,
    "Pillow WMF Charset Plain Raster": 0x01,
}
VECTOR = "Pillow WMF Charset Vector"
CHARSETS = (0, 1, 2, 77, 128, 129, 134, 136, 161, 162, 163, 177, 178, 186, 204, 222, 238, 255)
HINTS = (0, 0x01, 0x02, 0x12, 0x22, 0x31, 0x32, 0x42, 0x52)
HEIGHTS = (14, -14, -20, 0)
SWEPT_CHARSETS = (0, 161, 204, 238, 255)
SWEPT_HEIGHTS = (*range(1, 49), *range(-48, 0), 0)
STYLED_CHARSETS = (161, 204, 238)
WEIGHTS = (0, 100, 300, 400, 500, 600, 700, 900)
TEXT = "AB|"


class LogFont(ctypes.Structure):
    _fields_ = [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underline", "strikeout", "charset")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("out_precision", "clip_precision", "quality", "pitch")]
    _fields_ += [("face", ctypes.c_wchar * 32)]


class TextMetric(ctypes.Structure):
    _fields_ = [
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
    _fields_ += [(name, wintypes.WCHAR) for name in ("first", "last", "default", "break_char")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underline", "strikeout", "pitch_and_family", "charset")]


def modules():
    """The probe's own controlled faces: face name -> module bytes."""
    result = {}
    for name, bits in RASTER_VARIANTS.items():
        glyphs = strike_glyphs if bits & 1 else fixed_glyphs  # The low bit marks variable pitch.
        fonts = [
            fnt_bytes(
                glyphs(height, ascent, leading),
                face=name,
                ascent=ascent,
                internal_leading=leading,
                pitch_and_family=bits,
            )
            for height, ascent, leading in STRIKES
        ]
        result[name] = fon_bytes(fonts, module=name)
    font = vector_fnt_bytes(face=VECTOR, **LOADABLE)
    result[VECTOR] = fon_bytes([font], module=VECTOR, description=DESCRIPTION % VECTOR.encode())
    return result


class Probe:
    def __init__(self, gdi, dc):
        ptr, integer = ctypes.c_void_p, ctypes.c_int
        self.dc = dc
        self.create = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
        self.select = bind(gdi, "SelectObject", ptr, ptr, ptr)
        self.delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
        self.face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
        self.metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, ptr, ctypes.POINTER(TextMetric))
        self.extent = bind(
            gdi, "GetTextExtentPoint32W", wintypes.BOOL, ptr, ctypes.c_wchar_p, integer, ctypes.POINTER(wintypes.SIZE)
        )
        self.width = bind(gdi, "GetCharWidth32W", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ctypes.c_void_p)

    def report(self, env, face, *, charset, height, hint, weight=400, italic=0, quality=3):
        request = LogFont(height, 0, 0, 0, weight, italic, 0, 0, charset, 0, 0, quality, hint, face)
        font = check(self.create(ctypes.byref(request)), "CreateFontIndirectW")
        previous = check(self.select(self.dc, font), "SelectObject")
        try:
            name = ctypes.create_unicode_buffer(64)
            check(self.face(self.dc, 64, name), "GetTextFaceW")
            metric = TextMetric()
            check(self.metrics(self.dc, ctypes.byref(metric)), "GetTextMetricsW")
            size = wintypes.SIZE()
            check(self.extent(self.dc, TEXT, len(TEXT), ctypes.byref(size)), "GetTextExtentPoint32W")
            widths = []
            for character in TEXT:
                width = ctypes.c_int()
                check(self.width(self.dc, ord(character), ord(character), ctypes.byref(width)), "GetCharWidth32W")
                widths.append(width.value)
        finally:
            self.select(self.dc, previous)
            self.delete(font)
        fields = ("height", "ascent", "descent", "internal_leading", "external_leading", "average_width")
        fields += ("maximum_width", "weight", "pitch_and_family", "charset")
        print(
            f"env={env} face={face!a} charset={charset} height={height} weight={weight} italic={italic}"
            f" quality={quality} hint={hint:#04x} -> selected={name.value!a}"
            f" tm={','.join(str(getattr(metric, field)) for field in fields)}"
            f" extent={size.cx},{size.cy} widths={','.join(map(str, widths))}",
            flush=True,
        )

    def run(self, env, faces):
        for face in faces:
            for charset in CHARSETS:
                for height in HEIGHTS:
                    for hint in HINTS:
                        self.report(env, face, charset=charset, height=height, hint=hint)
        for charset in SWEPT_CHARSETS:
            for height in SWEPT_HEIGHTS:
                for hint in (0, 0x22):
                    self.report(env, FAMILY, charset=charset, height=height, hint=hint)
        for charset in STYLED_CHARSETS:
            for height in (14, -20):
                for weight in WEIGHTS:
                    for quality in range(7):
                        for italic in (0, 1):
                            self.report(
                                env,
                                FAMILY,
                                charset=charset,
                                height=height,
                                hint=0,
                                weight=weight,
                                italic=italic,
                                quality=quality,
                            )


def reference_fonts():
    """The fonts the reference renderer loads, and those Windows may refuse."""
    fonts = [path for suffix in ("ttf", "otf", "fon") for path in sorted((ROOT / "test/fonts").glob(f"*.{suffix}"))]
    fonts.append(ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf")
    return [path for path in fonts if path != FONT_PATH], sorted((ROOT / "test/fonts/broken").glob("*.ttf"))


@contextmanager
def optional_fonts(gdi, paths):
    """Load each module for this process alone, and log how many fonts it gave; yield those that gave any."""
    add = bind(gdi, "AddFontResourceExW", ctypes.c_int, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    remove = bind(gdi, "RemoveFontResourceExW", wintypes.BOOL, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    loaded = {}
    try:
        for name, path in paths.items():
            count = add(str(path.resolve()), 0x10, None)  # FR_PRIVATE
            print(f"module {name!a} fonts={count} error={ctypes.get_last_error() if not count else 0}", flush=True)
            if count:
                loaded[name] = path
        yield tuple(loaded)
    finally:
        for path in loaded.values():
            remove(str(path.resolve()), 0x10, None)


def main():
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")
    print(f"Windows raster charset probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    with tempfile.TemporaryDirectory() as directory, reference_surface(128, 128) as (gdi, dc, _), ExitStack() as fonts:
        paths = {FAMILY: FONT_PATH}
        for index, (name, data) in enumerate(modules().items()):
            paths[name] = Path(directory) / f"probe-{index}.fon"
            paths[name].write_bytes(data)
        loaded = fonts.enter_context(optional_fonts(gdi, paths))
        faces = (*loaded[:1], MISSING, *loaded[1:]) if FAMILY in loaded else (MISSING, *loaded)
        probe = Probe(gdi, dc)
        probe.run("alone", faces)
        fonts.enter_context(private_fonts(*reference_fonts()))
        probe.run("reference", faces)


if __name__ == "__main__":
    main()
