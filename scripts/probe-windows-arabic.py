"""Measure how the language pack shapes and places Arabic in a controlled marker face.

Print the face GDI selects for ``arabic_font.py``'s face. Then, for each
run, read left to right and right to left (ETO_RTLREADING):

* the ink ExtTextOutW draws from x = 40 on the baseline, as column runs
  ``x0-x1:bottom-top`` in device pixels (each glyph's bar has its own
  vertical span, so the span names the glyph);
* the same with explicit advances (``dx``) of 30 + 2i pixels for the i-th
  character;
* GetTextExtentPoint32W;
* Uniscribe's items, with each item's glyphs (by name), clusters, advances
  and offsets from ScriptShape and ScriptPlace.

Runs that Windows-1256 can encode are also drawn with ExtTextOutA from the
same font created with ARABIC_CHARSET.

Then, for how the language pack resolves numbers, the ink of runs of digits
with separators, terminators and right-to-left letters, read both ways: in
the Arabic face with and without ARABIC_CHARSET, and in the reading face
(``test/fonts/reading.ttf``) with Hebrew and without HEBREW_CHARSET. Every
value is in device pixels on an unscaled DC.
"""

import argparse
import ctypes
from ctypes import wintypes
from pathlib import Path

from arabic_font import FAMILY, GLYPHS, font_bytes
from windows_wmf_render import bind, check, private_fonts, reference_surface

WIDTH, HEIGHT, BASELINE, START = 480, 96, 70, 40
NAMES = [".notdef", *GLYPHS]
ALEF, BEH, LAM, HEH = "\u0627", "\u0628", "\u0644", "\u0647"
TATWEEL, FATHA, ONE, TWO, COMMA = "\u0640", "\u064e", "\u0661", "\u0662", "\u060c"
ZWNJ, ZWJ = "\u200c", "\u200d"
RUNS = (
    BEH,
    BEH * 2,
    BEH * 3,
    ALEF + BEH,
    BEH + ALEF,
    LAM + ALEF,
    BEH + LAM + ALEF,
    BEH + " " + BEH,
    BEH + TATWEEL + BEH,
    BEH + FATHA + BEH,
    BEH + FATHA,
    BEH + ONE + TWO,
    "A " + BEH + BEH,
    BEH + BEH + "A",
    BEH + COMMA + BEH,
    HEH + BEH + HEH,
    LAM + LAM + ALEF,
    HEH + HEH,
    BEH + "1",
    ALEF + FATHA,
    LAM + FATHA + ALEF,
    BEH + ZWJ,
    BEH + ZWNJ + BEH,
    ZWJ + BEH,
    BEH + BEH + FATHA + BEH,
    "1" + BEH,
)
ARABIC_CHARSET = 178
HEBREW_CHARSET = 177
READING_PATH = Path(__file__).resolve().parents[1] / "test/fonts/reading.ttf"
READING_FAMILY = "Pillow WMF Reading"
HEBREW_ALEF = "\u05d0"
# Numbers at the start of a run, between letters, and joined by separators
# and terminators.
NUMBER_RUNS = (
    (FAMILY, "1" + BEH),
    (FAMILY, "1+2" + BEH),
    (FAMILY, "1%" + BEH),
    (FAMILY, "%1" + BEH),
    (FAMILY, "1 A" + BEH),
    (FAMILY, "A1" + BEH),
    (FAMILY, BEH + "1+2"),
    (FAMILY, BEH + "1%"),
    (FAMILY, BEH + " 12"),
    (FAMILY, "A " + BEH + " 1+2 A"),
    (READING_FAMILY, "1" + HEBREW_ALEF),
    (READING_FAMILY, "12" + HEBREW_ALEF),
    (READING_FAMILY, "1 " + HEBREW_ALEF),
    (READING_FAMILY, "A1" + HEBREW_ALEF),
    (READING_FAMILY, HEBREW_ALEF + "1 2"),
)


class LogFont(ctypes.Structure):
    _fields_ = (
        [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
        + [
            (name, ctypes.c_ubyte)
            for name in ("italic", "underline", "strikeout", "charset", "out", "clip", "quality", "pitch")
        ]
        + [("face", ctypes.c_wchar * 32)]
    )


class ScriptItem(ctypes.Structure):
    _fields_ = (("position", ctypes.c_int), ("analysis", ctypes.c_ushort), ("state", ctypes.c_ushort))


class GlyphOffset(ctypes.Structure):
    _fields_ = (("du", ctypes.c_long), ("dv", ctypes.c_long))


class ABC(ctypes.Structure):
    _fields_ = (("a", ctypes.c_int), ("b", ctypes.c_uint), ("c", ctypes.c_int))


def ink(bits):
    """Column runs of changed pixels, each with its vertical extent."""
    data = ctypes.string_at(bits, WIDTH * HEIGHT * 4)
    columns = []
    for x in range(WIDTH):
        rows = [y for y in range(HEIGHT) if data[4 * (y * WIDTH + x) : 4 * (y * WIDTH + x) + 3] != b"\xff\xff\xff"]
        columns.append((min(rows), max(rows)) if rows else None)
    runs = []
    for x, span in enumerate(columns):
        if span and runs and runs[-1][1] == x - 1 and runs[-1][2] == span:
            runs[-1][1] = x
        elif span:
            runs.append([x, x, span])
    return " ".join(f"{a}-{b}:{span[0]}-{span[1]}" for a, b, span in runs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    path = output / "arabic.ttf"
    path.write_bytes(font_bytes())
    paths = [path, READING_PATH]
    usp = ctypes.WinDLL("usp10", use_last_error=True)
    ptr, integer, hresult = ctypes.c_void_p, ctypes.c_int, ctypes.c_long
    itemize = bind(usp, "ScriptItemize", hresult, ctypes.c_wchar_p, integer, integer, ptr, ptr, ptr, ptr)
    shape = bind(usp, "ScriptShape", hresult, ptr, ptr, ctypes.c_wchar_p, integer, integer, ptr, ptr, ptr, ptr, ptr)
    place = bind(usp, "ScriptPlace", hresult, ptr, ptr, ptr, integer, ptr, ptr, ptr, ptr, ptr)
    free_cache = bind(usp, "ScriptFreeCache", hresult, ptr)
    with private_fonts(paths):
        for family in (FAMILY,):
            for charset in (1, ARABIC_CHARSET):
                with reference_surface(WIDTH, HEIGHT) as (gdi, dc, bits):
                    create = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
                    select = bind(gdi, "SelectObject", ptr, ptr, ptr)
                    delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
                    face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
                    set_align = bind(gdi, "SetTextAlign", wintypes.UINT, ptr, wintypes.UINT)
                    set_mode = bind(gdi, "SetBkMode", integer, ptr, integer)
                    text_out_w = bind(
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
                        ptr,
                    )
                    text_out_a = bind(
                        gdi,
                        "ExtTextOutA",
                        wintypes.BOOL,
                        ptr,
                        integer,
                        integer,
                        wintypes.UINT,
                        ptr,
                        ctypes.c_char_p,
                        wintypes.UINT,
                        ptr,
                    )
                    extent = bind(gdi, "GetTextExtentPoint32W", wintypes.BOOL, ptr, ctypes.c_wchar_p, integer, ptr)
                    font = check(
                        create(ctypes.byref(LogFont(height=-50, weight=400, charset=charset, quality=3, face=family))),
                        "font",
                    )
                    previous = select(dc, font)
                    selected = ctypes.create_unicode_buffer(64)
                    face(dc, 64, selected)
                    print(f"[charset {charset}] face={selected.value!r}", flush=True)
                    set_align(dc, 24)
                    set_mode(dc, 1)
                    for run in RUNS:
                        codes = " ".join(f"{ord(c):04X}" for c in run)
                        size = wintypes.SIZE()
                        extent(dc, run, len(run), ctypes.byref(size))
                        print(f"run {codes} extent={size.cx}", flush=True)
                        for options in (0, 0x80):
                            ctypes.memset(bits, 255, WIDTH * HEIGHT * 4)
                            check(text_out_w(dc, START, BASELINE, options, None, run, len(run), None), "ExtTextOutW")
                            print(f"  W options={options:#x} ink {ink(bits)}", flush=True)
                            advances = (integer * len(run))(*(30 + 2 * i for i in range(len(run))))
                            ctypes.memset(bits, 255, WIDTH * HEIGHT * 4)
                            check(
                                text_out_w(dc, START, BASELINE, options, None, run, len(run), advances), "ExtTextOutW"
                            )
                            print(f"  W dx options={options:#x} ink {ink(bits)}", flush=True)
                            if charset == ARABIC_CHARSET:
                                try:
                                    data = run.encode("cp1256")
                                except UnicodeEncodeError:
                                    continue
                                ctypes.memset(bits, 255, WIDTH * HEIGHT * 4)
                                check(
                                    text_out_a(dc, START, BASELINE, options, None, data, len(data), None),
                                    "ExtTextOutA",
                                )
                                print(f"  A options={options:#x} ink {ink(bits)}", flush=True)
                        if charset != 1:
                            continue
                        for level in (0, 1):
                            cache = ptr()
                            items = (ScriptItem * (len(run) + 2))()
                            found = integer()
                            state = ctypes.c_ushort(level)
                            status = itemize(
                                run, len(run), len(run) + 1, None, ctypes.byref(state), items, ctypes.byref(found)
                            )
                            if status:
                                print(f"  level {level} ScriptItemize={status:#x}", flush=True)
                                continue
                            for index in range(found.value):
                                start, stop = items[index].position, items[index + 1].position
                                text = run[start:stop]
                                glyphs = (ctypes.c_ushort * (2 * len(text) + 16))()
                                clusters = (ctypes.c_ushort * len(text))()
                                visual = (ctypes.c_ushort * len(glyphs))()
                                produced = integer()
                                analysis = ctypes.c_uint32(items[index].analysis | items[index].state << 16)
                                status = shape(
                                    dc,
                                    ctypes.byref(cache),
                                    text,
                                    len(text),
                                    len(glyphs),
                                    ctypes.byref(analysis),
                                    glyphs,
                                    clusters,
                                    visual,
                                    ctypes.byref(produced),
                                )
                                if status:
                                    print(
                                        f"  level {level} item {start}:{stop} analysis={analysis.value:#010x}"
                                        f" ScriptShape={status & 0xFFFFFFFF:#x}",
                                        flush=True,
                                    )
                                    continue
                                advances = (integer * produced.value)()
                                offsets = (GlyphOffset * produced.value)()
                                abc = ABC()
                                status = place(
                                    dc,
                                    ctypes.byref(cache),
                                    glyphs,
                                    produced,
                                    visual,
                                    ctypes.byref(analysis),
                                    advances,
                                    offsets,
                                    ctypes.byref(abc),
                                )
                                names = [
                                    NAMES[glyphs[i]] if glyphs[i] < len(NAMES) else str(glyphs[i])
                                    for i in range(produced.value)
                                ]
                                attributes = [visual[i] for i in range(produced.value)]
                                print(
                                    f"  level {level} item {start}:{stop} analysis={analysis.value:#010x}"
                                    f" glyphs={names} clusters={list(clusters)} visual={attributes}"
                                    f" advances={list(advances)}"
                                    f" offsets={[(o.du, o.dv) for o in offsets]} place={status & 0xFFFFFFFF:#x}",
                                    flush=True,
                                )
                            free_cache(ctypes.byref(cache))
                    select(dc, previous)
                    delete(font)
        print_numbers()


def print_numbers():
    """The ink of each number run in its face, read left to right and right to left."""
    for family, charset in (
        (FAMILY, 1),
        (FAMILY, ARABIC_CHARSET),
        (READING_FAMILY, 1),
        (READING_FAMILY, HEBREW_CHARSET),
    ):
        with reference_surface(WIDTH, HEIGHT) as (gdi, dc, bits):
            ptr, integer = ctypes.c_void_p, ctypes.c_int
            create = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
            select = bind(gdi, "SelectObject", ptr, ptr, ptr)
            delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
            face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
            set_align = bind(gdi, "SetTextAlign", wintypes.UINT, ptr, wintypes.UINT)
            set_mode = bind(gdi, "SetBkMode", integer, ptr, integer)
            text_out_w = bind(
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
                ptr,
            )
            font = check(
                create(ctypes.byref(LogFont(height=-50, weight=400, charset=charset, quality=3, face=family))), "font"
            )
            previous = select(dc, font)
            selected = ctypes.create_unicode_buffer(64)
            face(dc, 64, selected)
            print(f"[numbers {family!r} charset {charset}] face={selected.value!r}", flush=True)
            set_align(dc, 24)
            set_mode(dc, 1)
            for run_family, run in NUMBER_RUNS:
                if run_family != family:
                    continue
                codes = " ".join(f"{ord(c):04X}" for c in run)
                for options in (0, 0x80):
                    ctypes.memset(bits, 255, WIDTH * HEIGHT * 4)
                    check(text_out_w(dc, START, BASELINE, options, None, run, len(run), None), "ExtTextOutW")
                    print(f"number {codes} options={options:#x} ink {ink(bits)}", flush=True)
            select(dc, previous)
            delete(font)


if __name__ == "__main__":
    main()
