"""Draw the bars of ``stem_font`` at many sizes, to see where Windows puts the stems of PostScript outlines.

``cells.zip`` has the pictures of the cells that ``cells`` lists, black on gray.
"""

import argparse
import ctypes
import tempfile
import zipfile
from ctypes import wintypes
from io import BytesIO
from pathlib import Path
from string import ascii_letters

import stem_font
from PIL import Image
from windows_wmf_render import bind, private_fonts, reference_surface

SIDE_X, SIDE_Y = 512, 320
NAME = "Pillow WMF Bars "
FONTS = {
    "None": {"private": {}},
    "Zones": {"private": stem_font.ZONES},
    "Standard": {},
    "Places": {"private": {}, "drawn": stem_font.places_programs},
    "Places 2000": {"private": {}, "drawn": stem_font.places_programs, "units": 2000},
    "Edges": {"private": stem_font.ZONES, "drawn": stem_font.edges_programs},
}
LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz01234567"
# (Average width, angle, weight, italic) as a share of the em and otherwise as in CreateFont.
STYLES = (
    (0, 0, 700, 0),
    (0, 0, 400, 1),
    (0, 0, 700, 1),
    (0.4, 0, 400, 0),
    (1.1, 0, 400, 0),
    (0, 900, 400, 0),
    (0, 1800, 400, 0),
    (0, 300, 400, 0),
)


def fonts():
    for name, options in FONTS.items():
        yield NAME + name, stem_font.font_bytes(NAME + name, **options)


def cells():
    """The font, em, average width, angle, weight, italic, quality and text of each cell. A text of one letter is at
    (100, 240), the letters of others in rows of thirteen."""
    for name in ("None", "Zones", "Standard"):
        for em in range(8, 46):
            for quality in (3, 4):
                yield name, em, 0, 0, 400, 0, quality, LETTERS
    for em in (9, 12, 15, 18, 22, 27, 33, 40):
        yield "Zones", em, 0, 0, 400, 0, 5, LETTERS
    for em in (13, 17, 22, 29, 37):
        for width, *style in STYLES:
            for quality in (3, 4):
                yield "Zones", em, round(em * width), *style, quality, LETTERS
    for em in (50, 60, 70, 80, 99, 100, 101, 110, 130, 150, 200, 250, 300):
        for letter in "AEGLRe":
            for quality in (3, 4):
                yield "Zones", em, 0, 0, 400, 0, quality, letter
    for em in range(12, 46, 3):
        for quality in (3, 4):
            yield "Places", em, 0, 0, 400, 0, quality, ascii_letters[: len(stem_font.PLACES)]
            yield "Places 2000", 2 * em, 0, 0, 400, 0, quality, ascii_letters[: len(stem_font.PLACES)]
    for em in (*range(8, 46), *range(47, 100, 4)):
        for quality in (3, 4):
            if em < 46:
                yield "Edges", em, 0, 0, 400, 0, quality, "ABCDEFGHIabcdefghi"
            else:
                for letter in "ACFGHI":
                    yield "Edges", em, 0, 0, 400, 0, quality, letter


def places(text):
    """Where each letter of a text starts."""
    if len(text) == 1:
        return [(100, 240)]
    return [(6 + 39 * (i % 13), 50 + 62 * (i // 13)) for i in range(len(text))]


def draw(native, output, files):
    gdi, dc, bits = native
    integer, pointer, dword, uint = ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, wintypes.UINT
    create = bind(gdi, "CreateFontW", pointer, *(integer,) * 5, *(dword,) * 8, ctypes.c_wchar_p)
    select = bind(gdi, "SelectObject", pointer, pointer, pointer)
    delete = bind(gdi, "DeleteObject", wintypes.BOOL, pointer)
    face = bind(gdi, "GetTextFaceW", integer, pointer, integer, ctypes.c_wchar_p)
    text_out = bind(gdi, "TextOutW", wintypes.BOOL, pointer, integer, integer, ctypes.c_wchar_p, integer)
    bind(gdi, "SetTextAlign", uint, pointer, uint)(dc, 24)
    bind(gdi, "SetBkMode", integer, pointer, integer)(dc, 1)
    flush = bind(gdi, "GdiFlush", wintypes.BOOL)
    with private_fonts(files), zipfile.ZipFile(output / "cells.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for number, (name, em, width, angle, weight, italic, quality, text) in enumerate(cells()):
            ctypes.memset(bits, 255, SIDE_X * SIDE_Y * 4)
            family = NAME + name
            handle = create(-em, width, angle, angle, weight, italic, 0, 0, 1, 0, 0, quality, 0, family)
            previous, got = select(dc, handle), ctypes.create_unicode_buffer(64)
            face(dc, 64, got)
            if got.value != family:
                raise RuntimeError(f"Windows chose {got.value} for {family}")
            for letter, place in zip(text, places(text), strict=True):
                text_out(dc, *place, letter, 1)
            flush()
            select(dc, previous)
            delete(handle)
            data, stream = ctypes.string_at(bits, SIDE_X * SIDE_Y * 4), BytesIO()
            Image.frombytes("RGB", (SIDE_X, SIDE_Y), data, "raw", "BGRX").save(stream, "PNG")
            archive.writestr(f"{number}.png", stream.getvalue())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        files = []
        for number, (_, data) in enumerate(fonts()):
            files.append(Path(folder) / f"{number}.otf")
            files[-1].write_bytes(data)
        with reference_surface(SIDE_X, SIDE_Y) as native:
            draw(native, output, files)


if __name__ == "__main__":
    main()
