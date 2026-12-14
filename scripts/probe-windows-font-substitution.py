"""Which face native GDI's font mapper substitutes for one it cannot use.

First the tables the mapper reads at start-up, as the registry holds them:

    table KEY | NAME = VALUE

``FontMapper`` names a default face for each charset (low byte), with 0x8000
for fixed pitch, 0x4000 for a Roman family and 0x1000 or 0x800 for a raster
face of the requested size; ``FamilyDefaults`` the face each family prefers.
Then every installed face the mapper can weigh, with its LOGFONT pitch and
family byte, weight, slant, font type and charsets:

    face NAME pitch=H weight=W italic=I type=T charsets=C,C,...

The other lines give the face and charset realized for a request, HINT being
its pitch and family byte:

    missing charset=C hint=H selected=NAME realized=R
    sized height=H weight=W hint=P selected=NAME realized=R
    refused FACE by=REASON charset=C hint=H selected=NAME realized=R

``missing`` requests a family that is not installed, at 400 weight, and
``sized`` one at other heights and weights. ``refused`` requests controlled
raster and vector faces of every family under what rules them out: the
outline-only precisions, a rotating world transform or a charset they lack.
``by=nothing`` shows that the face is otherwise realized, and ``unloadable
FACE`` names a controlled face that GDI does not load.

Last, with default faces withdrawn from the session, what missing families
and the withdrawn names realize:

    withdrawn NAMES charset=C name=NAME hint=H selected=NAME realized=R

The withdrawn fonts are added back, so run it only where that is harmless.
"""

import argparse
import ctypes
import os
import platform
import sys
import tempfile
from ctypes import wintypes
from pathlib import Path

from raster_font import fixed_glyphs, fnt_bytes, fon_bytes, strike_glyphs
from vector_font import DESCRIPTION, vector_fnt_bytes
from windows_wmf_render import bind, check, module_versions, private_fonts, reference_surface

VERSION_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
TABLES = (
    "FontMapper",
    r"FontMapper\FamilyDefaults",
    "FontMapperFamilyFallbackDeprecated",
    "FontMapperFamilyFallback",
    "FontSubstitutes",
)
MISSING = "Pillow WMF Absent"
PITCHES, FAMILIES = (0, 1, 2), (0, 0x10, 0x20, 0x30, 0x40, 0x50)
HINTS = tuple(family | pitch for family in FAMILIES for pitch in PITCHES)
CHARSETS = (0, 1, 2, 77, 128, 129, 130, 134, 136, 161, 162, 163, 177, 178, 186, 204, 222, 238, 255)
HEIGHTS = (*range(8, 25), *range(-24, -7))
# FNT pitch and family bytes: the low bit marks variable pitch.
STROKE_FAMILIES = {"None": 0x01, "Roman": 0x11, "Swiss": 0x21, "Modern": 0x31, "Script": 0x41, "Decorative": 0x51}
WITHDRAWN = (
    (("webdings.ttf",), 2),
    (("webdings.ttf", "wingding.ttf"), 2),
    (("webdings.ttf", "symbol.ttf"), 2),
    (("webdings.ttf", "wingding.ttf", "symbol.ttf"), 2),
    (("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"), 0),
    (("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"), 0),
    (("cour.ttf", "courbd.ttf", "couri.ttf", "courbi.ttf"), 0),
)
WITHDRAWN_NAMES = {2: (MISSING, "Webdings", "Wingdings", "Symbol"), 0: (MISSING,)}
TRIGGERS = {
    "nothing": {},
    "truetype-only": {"precision": 7},
    "postscript-only": {"precision": 10},
    "rotation": {"rotated": True},
    "charset": {"charset": 204},
}


class LogFont(ctypes.Structure):
    _fields_ = [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underline", "strikeout", "charset")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("out_precision", "clip_precision", "quality", "pitch")]
    _fields_ += [("face", ctypes.c_wchar * 32)]


class Transform(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("m11", "m12", "m21", "m22", "dx", "dy")]


def stroke_modules():
    """Controlled raster and vector faces of every family: face name -> module bytes."""
    modules = {}
    for family, bits in STROKE_FAMILIES.items():
        raster, vector = f"Pillow WMF {family} Raster", f"Pillow WMF {family} Vector"
        font = fnt_bytes(strike_glyphs(16, 13, 3), face=raster, ascent=13, internal_leading=3, pitch_and_family=bits)
        modules[raster] = fon_bytes([font], module=raster)
        font = vector_fnt_bytes(face=vector, pitch_and_family=bits)
        modules[vector] = fon_bytes([font], module=vector, description=DESCRIPTION % vector.encode())
    fixed = "Pillow WMF Fixed Raster"
    font = fnt_bytes(fixed_glyphs(16, 13, 3), face=fixed, ascent=13, internal_leading=3, pitch_and_family=0x30)
    modules[fixed] = fon_bytes([font], module=fixed)
    return modules


def print_tables():
    import winreg

    for table in TABLES:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{VERSION_KEY}\\{table}") as key:
                for index in range(winreg.QueryInfoKey(key)[1]):
                    name, value, _ = winreg.EnumValue(key, index)
                    print(f"table {table} | {name} = {hex(value) if isinstance(value, int) else value}")
        except OSError as error:
            print(f"table {table} | unavailable: {error}")


class Mapper:
    def __init__(self, gdi, dc):
        ptr, integer = ctypes.c_void_p, ctypes.c_int
        self.gdi, self.dc = gdi, dc
        self.create = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
        self.select = bind(gdi, "SelectObject", ptr, ptr, ptr)
        self.delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
        self.text_face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
        self.charset_info = bind(gdi, "GetTextCharsetInfo", integer, ptr, ptr, wintypes.DWORD)
        self.set_transform = bind(gdi, "SetWorldTransform", wintypes.BOOL, ptr, ctypes.POINTER(Transform))
        check(bind(gdi, "SetGraphicsMode", integer, ptr, integer)(dc, 2), "SetGraphicsMode")  # GM_ADVANCED

    def realized(self, face, *, charset=0, hint=0, height=-20, weight=400, precision=0, rotated=False):
        # A 3-4-5 rotation.
        transform = Transform(0.8, 0.6, -0.6, 0.8, 0, 0) if rotated else Transform(1, 0, 0, 1, 0, 0)
        check(self.set_transform(self.dc, ctypes.byref(transform)), "SetWorldTransform")
        request = LogFont(height, 0, 0, 0, weight, 0, 0, 0, charset, precision, 0, 3, hint, face)
        font = check(self.create(ctypes.byref(request)), "CreateFontIndirectW")
        previous = check(self.select(self.dc, font), "SelectObject")
        name = ctypes.create_unicode_buffer(64)
        self.text_face(self.dc, 64, name)
        charset = self.charset_info(self.dc, None, 0)
        self.select(self.dc, previous)
        self.delete(font)
        return f"selected={name.value} realized={charset}"

    def print_faces(self):
        faces = {}
        callback_type = ctypes.WINFUNCTYPE(
            ctypes.c_int, ctypes.POINTER(LogFont), ctypes.c_void_p, wintypes.DWORD, wintypes.LPARAM
        )

        def add(font, _metrics, font_type, _parameter):
            font = font.contents
            key = font.face, font.pitch, font.weight, font.italic, font_type
            faces.setdefault(key, set()).add(font.charset)
            return 1

        enumerate_faces = bind(
            self.gdi,
            "EnumFontFamiliesExW",
            ctypes.c_int,
            ctypes.c_void_p,
            ctypes.POINTER(LogFont),
            callback_type,
            wintypes.LPARAM,
            wintypes.DWORD,
        )
        callback = callback_type(add)
        families = []

        def add_family(font, _metrics, _font_type, _parameter):
            if font.contents.face not in families:
                families.append(font.contents.face)
            return 1

        family_callback = callback_type(add_family)
        enumerate_faces(self.dc, ctypes.byref(LogFont(charset=1)), family_callback, 0, 0)
        for family in families:
            enumerate_faces(self.dc, ctypes.byref(LogFont(charset=1, face=family)), callback, 0, 0)
        for (name, pitch, weight, italic, font_type), charsets in faces.items():
            print(
                f"face {name} pitch={pitch:#x} weight={weight} italic={italic} type={font_type} "
                f"charsets={','.join(map(str, sorted(charsets)))}"
            )


def print_withdrawn(mapper):
    """Withdraw default faces from the session, so that the mapper weighs the faces left."""
    add = bind(mapper.gdi, "AddFontResourceW", ctypes.c_int, ctypes.c_wchar_p)
    remove = bind(mapper.gdi, "RemoveFontResourceW", wintypes.BOOL, ctypes.c_wchar_p)
    fonts = Path(os.environ["WINDIR"]) / "Fonts"
    for names, charset in WITHDRAWN:
        removed = []
        try:
            for name in names:
                path = str(fonts / name)
                count = 0
                while count < 16 and remove(path):
                    count += 1
                removed += [path] * count
                print(f"withdraw {name}: {count} references")
            for face in WITHDRAWN_NAMES[charset]:
                for hint in HINTS:
                    print(
                        f"withdrawn {'+'.join(names)} charset={charset} name={face} hint={hint:#x} "
                        f"{mapper.realized(face, charset=charset, hint=hint)}"
                    )
        finally:
            for path in removed:
                add(path)


def main():
    argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter).parse_args()
    sys.stdout.reconfigure(errors="backslashreplace")  # Face names need not fit the console's code page.
    print(f"Windows font substitution probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    print_tables()
    with tempfile.TemporaryDirectory() as directory, reference_surface(64, 64) as (gdi, dc, _):
        mapper = Mapper(gdi, dc)
        mapper.print_faces()
        for charset in CHARSETS:
            for hint in HINTS:
                print(
                    f"missing charset={charset} hint={hint:#x} {mapper.realized(MISSING, charset=charset, hint=hint)}"
                )
        for hint in (0, 1, 0x10):
            for weight in (0, 400, 700):
                for height in HEIGHTS:
                    print(
                        f"sized height={height} weight={weight} hint={hint:#x} "
                        f"{mapper.realized(MISSING, height=height, weight=weight, hint=hint)}"
                    )
        paths = {}
        for name, data in stroke_modules().items():
            paths[name] = Path(directory) / f"{name}.fon"
            paths[name].write_bytes(data)
        loaded = []
        for name, path in paths.items():
            try:
                with private_fonts([path]):
                    loaded.append(name)
            except OSError:
                print(f"unloadable {name}")
        with private_fonts([paths[name] for name in loaded]):
            for name in loaded:
                for reason, fields in TRIGGERS.items():
                    for hint in HINTS if reason in ("truetype-only", "rotation", "charset") else (0, 0x11, 0x22, 0x31):
                        print(
                            f"refused {name} by={reason} charset={fields.get('charset', 0)} hint={hint:#x} "
                            f"{mapper.realized(name, hint=hint, **fields)}"
                        )
        print_withdrawn(mapper)


if __name__ == "__main__":
    main()
