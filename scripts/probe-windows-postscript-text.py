"""Draw text in fonts with PostScript outlines that differ in their hints only.

``cells.zip`` has the pictures of the cells that ``cells`` lists, black on gray, and ``widths.json.gz`` the advances of
the glyphs at many sizes. The fonts are ``cff_font``'s with other values in the private dictionary, or with stems.
"""

import argparse
import ctypes
import gzip
import json
import tempfile
import zipfile
from ctypes import wintypes
from io import BytesIO
from pathlib import Path

import cff_font
from PIL import Image
from windows_wmf_render import bind, private_fonts, reference_surface

SIDE_X, SIDE_Y, ORIGIN = 512, 256, (160, 160)
NAME = "Pillow WMF Stems "
# The bottom or left edge and the width of the stems of each letter.
STEMS = {
    "A": ([(0, 200)], [(50, 200)]),
    "B": ([(-200, 200), (300, 200)], [(-50, 200), (150, 150)]),
    "C": ([(30, 200), (430, 200)], [(20, 200), (420, 200)]),
    "D": ([(330, 20)], []),
    "E": ([(0, 25), (575, 25)], [(40, 25), (515, 25)]),
}
ZONES = {"BlueValues": [-20, 0, 700, 720]}
# The private dictionary of each font, and whether its letters have stems.
FONTS = {
    "None": ({}, False),
    **{f"Upright {width}": ({"StdVW": width}, False) for width in (20, 35, 50, 70, 90, 120, 160, 200)},
    "Level 50": ({"StdHW": 50}, False),
    "Level 200": ({"StdHW": 200}, False),
    "Both 90": ({"StdHW": 60, "StdVW": 90}, False),
    "Snap 90": ({"StdVW": 90, "StemSnapV": [90, 120]}, False),
    "Force": ({"ForceBold": 1}, False),
    "Zones": (ZONES, False),
    "Stems": ({}, True),
    "Stems 90": ({"StdHW": 60, "StdVW": 90}, True),
    "Stems 200": ({**ZONES, "StdHW": 200, "StdVW": 200}, True),
}
TEXT = "ACDF"


def fonts():
    from fontTools.ttLib import TTFont

    for name, (values, stems) in FONTS.items():
        family = NAME + name
        font = TTFont(BytesIO(cff_font.font_bytes()), recalcTimestamp=False)
        top = font["CFF "].cff
        top.fontNames, top[0].FullName, top[0].FamilyName = [family.replace(" ", "")], family, family
        for record in font["name"].names:
            text = {1: family, 3: family, 4: family, 6: family.replace(" ", "")}.get(record.nameID)
            if text:
                record.string = text
        for key, value in values.items():
            setattr(top[0].Private, key, value)
        for letter, axes in STEMS.items() if stems else ():
            shape = top[0].CharStrings[letter]
            shape.decompile()
            hints = []
            for axis, operator in zip(axes, ("hstem", "vstem"), strict=True):
                end = 0
                for start, width in axis:
                    hints += start - end, width
                    end = start + width
                if axis:
                    hints.append(operator)
            shape.program[1:1] = hints
        stream = BytesIO()
        font.save(stream)
        yield family, stream.getvalue()


def cells():
    """The font, em, average width, angle, weight, italic, quality and text of each cell."""
    for name in FONTS:
        for em in range(5, 31):
            yield name, em, 0, 0, 400, 0, 4, TEXT
        for em in (8, 12, 16, 24, 32, 48):
            yield name, em, 0, 0, 400, 0, 3, TEXT
    for em in (*range(5, 49), 52, 56, 60, 64, 68, 72, 80, 90):
        for quality in (3, 4):
            yield "None", em, 0, 0, 400, 0, quality, "ABC"
            if em in range(8, 41):
                yield "Stems", em, 0, 0, 400, 0, quality, "ABC"
                yield "Stems 200", em, 0, 0, 400, 0, quality, "ABC"
    for em in (12, 20, 32):
        for width in (3, 5, 8, 12, 18, 25, 40):
            yield "None", em, width, 0, 400, 0, 4, "AC"
    for em in (9, 12, 14, 16, 18, 20, 24, 30, 40):
        for weight, italic in ((700, 0), (400, 1), (700, 1)):
            for angle in (0, 300):
                for quality in (3, 4):
                    yield "None", em, 0, angle, weight, italic, quality, "ABC"
        for angle in (50, 300, 450, 900, 1300, 1800):
            for quality in (3, 4):
                yield "None", em, 0, angle, 400, 0, quality, "ABC"


def draw(native, output, files):
    gdi, dc, bits = native
    integer, pointer, dword, uint = ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, wintypes.UINT
    create = bind(gdi, "CreateFontW", pointer, *(integer,) * 5, *(dword,) * 8, ctypes.c_wchar_p)
    select = bind(gdi, "SelectObject", pointer, pointer, pointer)
    delete = bind(gdi, "DeleteObject", wintypes.BOOL, pointer)
    face = bind(gdi, "GetTextFaceW", integer, pointer, integer, ctypes.c_wchar_p)
    widths = bind(gdi, "GetCharWidth32W", wintypes.BOOL, pointer, uint, uint, pointer)
    text_out = bind(gdi, "TextOutW", wintypes.BOOL, pointer, integer, integer, ctypes.c_wchar_p, integer)
    bind(gdi, "SetTextAlign", uint, pointer, uint)(dc, 24)
    bind(gdi, "SetBkColor", dword, pointer, dword)(dc, 0x808080)
    bind(gdi, "SetBkMode", integer, pointer, integer)(dc, 2)
    flush = bind(gdi, "GdiFlush", wintypes.BOOL)

    def chosen(name, em, width, angle, weight, italic, quality):
        family = NAME + name
        handle = create(-em, width, angle, angle, weight, italic, 0, 0, 1, 0, 0, quality, 0, family)
        previous, got = select(dc, handle), ctypes.create_unicode_buffer(64)
        face(dc, 64, got)
        if got.value != family:
            raise RuntimeError(f"Windows chose {got.value} for {family}")
        return handle, previous

    answers = {}
    with private_fonts(files), zipfile.ZipFile(output / "cells.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for number, (*style, text) in enumerate(cells()):
            ctypes.memset(bits, 255, SIDE_X * SIDE_Y * 4)
            handle, previous = chosen(*style)
            text_out(dc, *ORIGIN, text, len(text))
            flush()
            select(dc, previous)
            delete(handle)
            data, stream = ctypes.string_at(bits, SIDE_X * SIDE_Y * 4), BytesIO()
            Image.frombytes("RGB", (SIDE_X, SIDE_Y), data, "raw", "BGRX").save(stream, "PNG")
            archive.writestr(f"{number}.png", stream.getvalue())
        for name in ("None", "Stems 200"):
            for em in range(3, 301):
                for weight in (400, 700):
                    handle, previous = chosen(name, em, 0, 0, weight, 0, 3)
                    values = (integer * 6)()
                    widths(dc, 65, 70, values)
                    answers[f"{name} {em} {weight}"] = list(values)
                    select(dc, previous)
                    delete(handle)
    (output / "widths.json.gz").write_bytes(gzip.compress(json.dumps(answers).encode(), mtime=0))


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
