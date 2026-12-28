"""Which of the ``named_fonts`` GDI chooses for a name, weight, slant, and pitch and family.

``choices.json`` has for each request of ``named_fonts.requests()`` the name of the family that GDI selected, the width
of its A at an em of 1000 pixels, which tells the font, and its weight and slant as GDI gives them. ``families.json`` has
for each name the family that GDI+ finds by it, or null, without the variable fonts.
"""

import argparse
import ctypes
import json
import struct
import tempfile
from ctypes import wintypes
from pathlib import Path

from emfplus_fonts import installed_fonts
from named_fonts import EM, FONTS, fonts, names, requests
from windows_wmf_render import GdiplusError, bind, check, gdiplus_session, private_fonts, reference_surface


def choices(gdi, dc):
    integer, pointer, dword, uint = ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, wintypes.UINT
    create = bind(gdi, "CreateFontW", pointer, *(integer,) * 5, *(dword,) * 8, ctypes.c_wchar_p)
    select = bind(gdi, "SelectObject", pointer, pointer, pointer)
    delete = bind(gdi, "DeleteObject", wintypes.BOOL, pointer)
    face = bind(gdi, "GetTextFaceW", integer, pointer, integer, ctypes.c_wchar_p)
    metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, pointer, pointer)
    advance = bind(gdi, "GetCharWidth32W", wintypes.BOOL, pointer, uint, uint, pointer)
    result = []
    for name, weight, italic, classes in requests():
        handle = create(-EM, 0, 0, 0, weight, italic, 0, 0, 1, 0, 0, 3, classes, name)
        previous = select(dc, handle)
        got, measured, width = ctypes.create_unicode_buffer(64), ctypes.create_string_buffer(60), integer()
        face(dc, 64, got)
        check(metrics(dc, measured), "GetTextMetricsW")
        check(advance(dc, 65, 65, ctypes.byref(width)), "GetCharWidth32W")
        # The members tmWeight and tmItalic of TEXTMETRICW.
        (heavy,), slanted = struct.unpack_from("i", measured, 28), measured.raw[52] != 0
        result.append((got.value, width.value, heavy, slanted))
        select(dc, previous)
        delete(handle)
    return result


def families(gdiplus):
    result = {}
    for name in names():
        try:
            with gdiplus.created("GdipCreateFontFamilyFromName", name, None, delete="GdipDeleteFontFamily") as handle:
                found = ctypes.create_unicode_buffer(32)
                gdiplus("GdipGetFamilyName", handle, found, 0)
                result[name] = found.value
        except GdiplusError:
            result[name] = None
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        files = []
        for number, data in enumerate(fonts()):
            files.append(Path(folder) / f"{number}.ttf")
            files[-1].write_bytes(data)
        with private_fonts(files), reference_surface(16, 16) as (gdi, dc, _):
            (output / "choices.json").write_text(json.dumps(choices(gdi, dc), separators=(",", ":")))
        with installed_fonts(files[: len(FONTS)]), gdiplus_session() as gdiplus:
            (output / "families.json").write_text(json.dumps(families(gdiplus)))


if __name__ == "__main__":
    main()
