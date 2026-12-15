"""Which faces place a scaled run without advances by device advances, and which through logical units.

Windows drew the 8 of a real file's "18", in Times New Roman at a height of
-384 in a 448 window shown at 128 pixels, at pen 60: the precise reference
point 4.5625 plus the device advance 55. A controlled face of the same em and
advances lands at 59, as the advance converted to 192 logical units and back
gives. This probe draws the same run in the system face, in private copies of
it made on the runner with one kind of table removed each, and in a controlled
face, and reports which pen each run's 8 equals: it draws the 8 alone at both
candidate pens, in images of their own, and compares pixels. It also reports
what GDI says about each face. Copies of system fonts stay on the runner; only
text is uploaded.
"""

import argparse
import ctypes
import os
import platform
import tempfile
from ctypes import wintypes
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.ttProgram import Program
from windows_wmf_render import bind, check, private_fonts, reference_surface, render_wmf

from pillow_wmf import Recorder
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[1]
SIZE = (128, 128)
X, Y, HEIGHT = 16, 352, -384  # Device reference point (4.5625, 100.5625) at 2/7.
PRECISE, WHOLE = 59, 60
SHAPING = ("kern", "GSUB", "GPOS", "GDEF", "JSTF", "BASE", "morx", "DSIG")
HINTING = ("fpgm", "prep", "cvt ", "hdmx", "LTSH", "VDMX", "gasp")


class LogFont(ctypes.Structure):
    _fields_ = [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underline", "strikeout", "charset")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("out_precision", "clip_precision", "quality", "pitch")]
    _fields_ += [("face", ctypes.c_wchar * 32)]


def renamed(font, family):
    for record in font["name"].names:
        if record.nameID in (1, 3, 4, 16, 17, 21, 22):
            record.string = family
        elif record.nameID == 6:
            record.string = family.replace(" ", "")


def variants(source, directory):
    """Private copies of a system face: renamed only, then without shaping tables, hinting, or both."""
    made = []
    for family, drop_shaping, drop_hinting in (
        ("Probe Face Copy", False, False),
        ("Probe Face Unshaped", True, False),
        ("Probe Face Unhinted", False, True),
        ("Probe Face Bare", True, True),
    ):
        with TTFont(source) as font:
            renamed(font, family)
            for tag in (SHAPING if drop_shaping else ()) + (HINTING if drop_hinting else ()):
                if tag in font:
                    del font[tag]
            if drop_hinting:
                for name in font.getGlyphOrder():
                    glyph = font["glyf"][name]
                    if hasattr(glyph, "program"):
                        glyph.program = Program()
                        glyph.program.fromBytecode(b"")
                font["head"].flags &= ~0x1C
            path = directory / f"{family.replace(' ', '-').lower()}.ttf"
            font.save(path)
        made.append((family, path))
    return made


def run_wmf(face, text, x, quality):
    recorder = Recorder()
    recorder.set_text_color(0)
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    recorder.set_mapper_flags(1)
    recorder.set_window_origin(0, 0)
    recorder.set_window_extent(448, 448)
    font = Font(
        height=HEIGHT,
        weight=400,
        out_precision=4,
        clip_precision=2,
        quality=quality,
        pitch_and_family=16,
        face_name=face.encode("latin-1").ljust(32, b"\0"),
    )
    recorder.select_object(recorder.create_font(font))
    recorder.ext_text_out(x, Y, text, options=0)
    return recorder.to_bytes()


def describe(face):
    """What GDI reports for the face, selected under the run's mapping."""
    with reference_surface(*SIZE) as (gdi, dc, _):
        ptr, integer = ctypes.c_void_p, ctypes.c_int
        create_font = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
        select = bind(gdi, "SelectObject", ptr, ptr, ptr)
        delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
        text_face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
        language = bind(gdi, "GetFontLanguageInfo", wintypes.DWORD, ptr)
        window = bind(gdi, "SetWindowExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
        mapper = bind(gdi, "SetMapperFlags", wintypes.DWORD, ptr, wintypes.DWORD)
        char_width = bind(gdi, "GetCharWidth32W", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ptr)
        extent_ex = bind(
            gdi, "GetTextExtentExPointW", wintypes.BOOL, ptr, ctypes.c_wchar_p, integer, integer, ptr, ptr, ptr
        )
        check(window(dc, 448, 448, None), "SetWindowExtEx")
        mapper(dc, 1)
        logfont = LogFont(HEIGHT, 0, 0, 0, 400, 0, 0, 0, 0, 4, 2, 3, 16, face)
        font = check(create_font(ctypes.byref(logfont)), "CreateFontIndirectW")
        previous = select(dc, font)
        try:
            selected = ctypes.create_unicode_buffer(64)
            text_face(dc, len(selected), selected)
            widths = []
            for character in "18":
                width = ctypes.c_int()
                check(char_width(dc, ord(character), ord(character), ctypes.byref(width)), "GetCharWidth32W")
                widths.append(width.value)
            prefixes, total = (ctypes.c_int * 2)(), wintypes.SIZE()
            check(extent_ex(dc, "18", 2, 0x7FFFFFFF, None, prefixes, ctypes.byref(total)), "GetTextExtentExPointW")
            return (
                f"selected={selected.value!r} language_info=0x{language(dc):08x} "
                f"char_widths={widths} logical_prefixes={list(prefixes)}"
            )
        finally:
            select(dc, previous)
            delete(font)


def placement(face, quality):
    """Which candidate pen the run's 8 equals, by the pixels right of the 1."""
    run = render_wmf(run_wmf(face, b"18", X, quality), *SIZE).convert("RGB")
    # A lone 8 whose logical x rounds to each candidate pen.
    alone = {
        pen: render_wmf(run_wmf(face, b"8", pen * 7 // 2, quality), *SIZE).convert("RGB") for pen in (PRECISE, WHOLE)
    }
    box = (52, 0, 128, 128)  # Right of the 1's ink, which ends before column 50.
    pixels = run.crop(box).tobytes()
    return {pen: image.crop(box).tobytes() == pixels for pen, image in alone.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    print(f"Windows: {platform.platform()}", flush=True)
    system = Path(os.environ["WINDIR"]) / "Fonts" / "times.ttf"
    with tempfile.TemporaryDirectory() as directory:
        copies = variants(system, Path(directory))
        controlled = [ROOT / "test/fonts/digits.ttf", ROOT / "test/fonts/digits-hinted.ttf"]
        with private_fonts([path for _, path in copies] + controlled):
            faces = ["Times New Roman"] + [family for family, _ in copies]
            faces += ["Pillow WMF Digits", "Pillow WMF Digits Hinted"]
            for face in faces:
                print(f"[{face}] {describe(face)}", flush=True)
                for quality in (3, 0):  # NONANTIALIASED_QUALITY, and the file's DEFAULT_QUALITY
                    found = placement(face, quality)
                    verdict = "precise" if found[PRECISE] else "whole" if found[WHOLE] else "neither"
                    print(f"  quality {quality}: 8 at {verdict} {found}", flush=True)


if __name__ == "__main__":
    main()
