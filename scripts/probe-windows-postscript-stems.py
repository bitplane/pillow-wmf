"""Draw the bars of ``stem_font`` at many sizes, to see where Windows puts the stems of PostScript outlines.

``cells.zip`` has the pictures of the cells that ``cells`` lists, black on gray, but those of fonts that Windows doesn't
offer. ``widths.json.gz`` has the advances of ``stem_font.ADVANCES`` at each size. ``strikes.json`` has the sizes that
the bitmaps of the installed Courier New are for, as pixels across and down and bits a pixel.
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
from string import ascii_letters

import stem_font
import vertical_font
from fontTools.ttLib import TTFont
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
    "Thin": {"private": {**stem_font.ZONES, "StdHW": 60, "StdVW": 60}},
    "Sideways": {"private": stem_font.ZONES, "sideways": True},
    "Thin Sideways": {"private": {**stem_font.ZONES, "StdHW": 60, "StdVW": 60}, "sideways": True},
    "Advances": {"private": {}, "drawn": stem_font.advances_programs},
    "Advances 2000": {"private": {}, "drawn": stem_font.advances_programs, "units": 2000},
    "Overlaps": {"private": {}, "drawn": stem_font.overlaps_programs},
    **{
        f"Over{name}": {"private": {**stem_font.WIDE_ZONES, **more}, "drawn": stem_font.overshoots_programs, **options}
        for name, more, options in (
            ("", {}, {}),
            (" 2000", {}, {"units": 2000}),
            (" 3", {"BlueScale": 0.03}, {}),
            (" 6", {"BlueScale": 0.06}, {}),
            (" 8", {"BlueScale": 0.08}, {}),
            (" 1", {"BlueShift": 1}, {}),
        )
    },
}
# What a private dictionary says about its zones, all of it, without one thing, and with one thing alone.
CLOSE = stem_font.CLOSE_ZONES
_FAMILY = ("FamilyBlues", "FamilyOtherBlues")
_STEMS = ("StdHW", "StdVW", "StemSnapH", "StemSnapV")


def _without(*names):
    return {name: value for name, value in CLOSE.items() if name not in names}


TOPS = {
    "All": CLOSE,
    "No Family": _without(*_FAMILY),
    "No Scale": _without("BlueScale"),
    "No Fuzz": _without("BlueFuzz"),
    "No Snap": _without("StemSnapH", "StemSnapV"),
    "No Stems": _without(*_STEMS),
    "No Below": _without("OtherBlues", "FamilyOtherBlues"),
    "Only Zones": _without(*_FAMILY, *_STEMS, "BlueScale", "BlueFuzz"),
    "Only Stems": _without(*_FAMILY, "BlueScale", "BlueFuzz"),
    "Few Zones": {**_without(*_FAMILY), "BlueValues": [-12, 0, 486, 498, 656, 668]},
    "Scale 3": {**CLOSE, "BlueScale": 0.03},
    "Scale 5": {**CLOSE, "BlueScale": 0.05},
    "Shift 0": {**CLOSE, "BlueShift": 0},
    "Many Widths": {**CLOSE, "StemSnapH": [43, 57, 73, 91, 104], "StemSnapV": [53, 68, 84, 103]},
    **{f"H {width}": {**CLOSE, "StdHW": width, "StemSnapH": [width]} for width in (20, 33, 45, 60, 85, 100, 125)},
    **{f"V {width}": {**CLOSE, "StdVW": width, "StemSnapV": [width]} for width in (40, 125)},
}
FONTS |= {name: {"private": private, "drawn": stem_font.tops_programs} for name, private in TOPS.items()}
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


BOXES = "\u4e00\u3042\uff0c\u3042\u4e00"
# At other angles, and on the side.
TURNED = ((100, 400, 0), (300, 700, 0), (300, 400, 1), (450, 400, 0), (890, 400, 0), (900, 400, 0), (2700, 400, 0))
SIDEWAYS = ((0, 400, 0), (0, 700, 0), (0, 400, 1), (300, 400, 0), (900, 400, 0), (2700, 400, 0))


def boxes_font():
    """A font for Japanese that Windows is known to take, with hints for its boxes."""
    font = TTFont(BytesIO(vertical_font.outlines_font_bytes(NAME + "Boxes")))
    top = font["CFF "].cff.topDictIndex[0]
    for name, value in stem_font.ZONES.items():
        setattr(top.Private, name, value)
    for glyph, (_, _, box) in vertical_font.OUTLINE_GLYPHS.items():
        if box:
            left, low, right, high = box
            shape = top.CharStrings[glyph]
            shape.decompile()
            shape.program[1:1] = [low, high - low, "hstem", left, right - left, "vstem"]
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue()


def fonts():
    yield NAME + "Boxes", boxes_font()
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
    for em in (10, 13, 17, 22, 29, 37):
        for quality in (3, 4):
            for angle, *style in TURNED:
                for name in ("Standard", "Thin"):
                    yield name, em, 0, angle, *style, quality, LETTERS
            for angle, *style in SIDEWAYS:
                for name in ("@Sideways", "@Thin Sideways"):
                    yield name, em, 0, angle, *style, quality, LETTERS
        yield "@Sideways", em, 0, 0, 400, 0, 5, LETTERS
        yield "@Sideways", em, 0, 2700, 400, 0, 5, LETTERS
    for em in range(8, 41):
        for quality in (3, 4):
            for angle in (0, 300, 900, 2700):
                yield "@Boxes", em, 0, angle, 400, 0, quality, BOXES
    for em in range(8, 32):
        for quality in (3, 4):
            yield "Overlaps", em, 0, 0, 400, 0, quality, ascii_letters[26:][: len(stem_font.OVERLAPS)]
            yield "Overlaps", em, 0, 0, 400, 0, quality, ascii_letters[: len(stem_font.OVERLAPS)]
    count = len(stem_font.OVERSHOOTS)
    for name in FONTS:
        if name.startswith("Over") and name != "Overlaps":
            for em in range(24, 97) if name == "Over" else range(24, 97, 3):
                for quality in (3, 4):
                    for letters in (ascii_letters[26:], ascii_letters):
                        yield name, em * (1 + name.endswith("2000")), 0, 0, 400, 0, quality, letters[:count]
    for name in TOPS:
        for em in range(8, 29):
            for quality in (3, 4):
                yield name, em, 0, 0, 400, 0, quality, "ABCDEFGHIJKLabcdefghijkl01234567"


def places(text, far=False):
    """Where each letter of a text starts. Those of large letters are ``far`` from each other."""
    if len(text) == 1:
        return [(100, 240)]
    if far:
        return [(6 + 62 * (i % 8), 90 + 100 * (i // 8)) for i in range(len(text))]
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
    advance = bind(gdi, "GetCharWidth32W", wintypes.BOOL, pointer, uint, uint, pointer)
    flush = bind(gdi, "GdiFlush", wintypes.BOOL)
    missing, widths = [], {}
    with (
        private_fonts((), refusable=files),
        zipfile.ZipFile(output / "cells.zip", "w", zipfile.ZIP_DEFLATED) as archive,
    ):
        for number, (name, em, width, angle, weight, italic, quality, text) in enumerate(cells()):
            ctypes.memset(bits, 255, SIDE_X * SIDE_Y * 4)
            sideways, name = name.startswith("@"), name.removeprefix("@")
            family = "@" * sideways + NAME + name
            handle = create(-em, width, angle, angle, weight, italic, 0, 0, 1, 0, 0, quality, 0, family)
            previous, got = select(dc, handle), ctypes.create_unicode_buffer(64)
            face(dc, 64, got)
            if got.value != family:
                missing.append([number, family, got.value])
                select(dc, previous)
                delete(handle)
                continue
            far = name.startswith("Over") and name != "Overlaps"
            for letter, place in zip(text, places(text, far), strict=True):
                text_out(dc, *place, chr(ord(letter) + stem_font.IDEOGRAPHS * (sideways and letter.isascii())), 1)
            flush()
            select(dc, previous)
            delete(handle)
            data, stream = ctypes.string_at(bits, SIDE_X * SIDE_Y * 4), BytesIO()
            Image.frombytes("RGB", (SIDE_X, SIDE_Y), data, "raw", "BGRX").save(stream, "PNG")
            archive.writestr(f"{number}.png", stream.getvalue())
        for name in ("Advances", "Advances 2000"):
            for em in range(3, 301):
                handle = create(-em, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 3, 0, NAME + name)
                previous, values = select(dc, handle), (integer * len(stem_font.ADVANCES))()
                if not advance(dc, ord("a"), ord("a") + len(values) - 1, values):
                    raise ctypes.WinError()
                widths[f"{name} {em}"] = list(values)
                select(dc, previous)
                delete(handle)
    (output / "widths.json.gz").write_bytes(gzip.compress(json.dumps(widths).encode(), mtime=0))
    print(f"Cells without their font: {missing}", flush=True)


def installed_strikes(gdi, dc):
    """The size of each strike in the EBLC table of the installed Courier New, and nothing else of the font."""
    integer, pointer, dword = ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
    create = bind(gdi, "CreateFontW", pointer, *(integer,) * 5, *(dword,) * 8, ctypes.c_wchar_p)
    select = bind(gdi, "SelectObject", pointer, pointer, pointer)
    delete = bind(gdi, "DeleteObject", wintypes.BOOL, pointer)
    face = bind(gdi, "GetTextFaceW", integer, pointer, integer, ctypes.c_wchar_p)
    read = bind(gdi, "GetFontData", dword, pointer, dword, dword, pointer, dword)
    handle = create(-20, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 3, 0, "Courier New")
    previous, got = select(dc, handle), ctypes.create_unicode_buffer(64)
    face(dc, 64, got)
    tag = int.from_bytes(b"EBLC", "little")
    size = read(dc, tag, 0, None, 0)
    strikes = None
    if got.value == "Courier New" and size != 0xFFFFFFFF:
        table = ctypes.create_string_buffer(size)
        read(dc, tag, 0, table, size)
        count = int.from_bytes(table.raw[4:8], "big")
        strikes = [list(table.raw[8 + 48 * i :][44:47]) for i in range(count)]
    select(dc, previous)
    delete(handle)
    return {"face": got.value, "strikes": strikes}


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
            (output / "strikes.json").write_text(json.dumps(installed_strikes(*native[:2])))


if __name__ == "__main__":
    main()
