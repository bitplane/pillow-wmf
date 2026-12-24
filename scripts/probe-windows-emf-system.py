"""Record what Windows writes into an EMF for the calls on colours, escapes, comments, linked fonts and PolyTextOut.

``cases.json.gz`` has, for each case, what the calls returned and the file. The cases of ``called`` call functions on
the DC of CreateEnhMetaFile between two rectangles. Those of ``played`` play a file that has one or more such records
between two rectangles, with PlayEnhMetaFile, into that DC.

Each case has a process of its own, as some of the functions have no documentation and may end it. The only profile is
one made here, in ``FOLDER``, so that no name of the machine's gets into the files.
"""

import argparse
import ctypes
import gzip
import json
import os
import platform
import struct
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from windows_wmf_render import bind, check, module_versions, private_fonts, reference_surface

from pillow_wmf.emf import Metafile, fixed, system, text, variable
from pillow_wmf.emf.records import UnknownRecord

FONTS = sorted((Path(__file__).resolve().parents[1] / "test/fonts").glob("*.ttf"))
FOLDER = Path("C:/emf-system")
PROFILE = str(FOLDER / "own.icc")
FRAME = (0, 0, 3387, 3384)
PTR, INT, DWORD = ctypes.c_void_p, ctypes.c_int, wintypes.DWORD
KINDS = {"p": PTR, "i": INT, "I": DWORD, "s": ctypes.c_char_p, "w": ctypes.c_wchar_p}
SIGNATURES = {
    "CreateEnhMetaFileW": "p:pwpw",
    "CloseEnhMetaFile": "p:p",
    "GetEnhMetaFileBits": "I:pIp",
    "SetEnhMetaFileBits": "p:Ip",
    "PlayEnhMetaFile": "i:ppp",
    "Rectangle": "i:piiii",
    "SelectObject": "p:pp",
    "GetCurrentObject": "p:pI",
    "DeleteObject": "i:p",
    "CreateSolidBrush": "p:I",
    "CreateFontIndirectW": "p:p",
    "CreatePalette": "p:p",
    "SelectPalette": "p:ppi",
    "SaveDC": "i:p",
    "RestoreDC": "i:pi",
    "SetTextAlign": "I:pI",
    "SetTextColor": "I:pI",
    "SetBkMode": "i:pi",
    "SetGraphicsMode": "i:pi",
    "SetWorldTransform": "i:pp",
    "SetMapMode": "i:pi",
    "SetWindowExtEx": "i:piip",
    "SetViewportExtEx": "i:piip",
    "IntersectClipRect": "i:piiii",
    "BeginPath": "i:p",
    "GetStockObject": "p:i",
    "MoveToEx": "i:piip",
    "LineTo": "i:pii",
    "SetICMMode": "i:pi",
    "CreateColorSpaceA": "p:p",
    "CreateColorSpaceW": "p:p",
    "SetColorSpace": "p:pp",
    "GetColorSpace": "p:p",
    "DeleteColorSpace": "i:p",
    "SetICMProfileA": "i:ps",
    "SetICMProfileW": "i:pw",
    "ColorMatchToTarget": "i:ppI",
    "ColorCorrectPalette": "i:ppII",
    "PolyTextOutA": "i:ppi",
    "PolyTextOutW": "i:ppi",
    "ExtTextOutW": "i:piiIpwIp",
    "ChoosePixelFormat": "i:pp",
    "SetPixelFormat": "i:pip",
    "Escape": "i:piisp",
    "ExtEscape": "i:piisip",
    "DrawEscape": "i:piis",
    "NamedEscape": "i:pwiisip",
    "GdiComment": "i:pIs",
    "ForceUFIMapping": "i:pp",
    "SetLinkedUFIs": "i:ppI",
    "GdiAddGlsRecord": "i:pIsp",
    "GdiAddGlsBounds": "i:pp",
}


class GDI:
    """The functions by name. One that isn't exported returns None."""

    def __init__(self):
        self.library = ctypes.WinDLL("gdi32", use_last_error=True)

    def __getattr__(self, name):
        result, arguments = SIGNATURES[name].split(":")
        try:
            function = bind(self.library, name, KINDS[result], *(KINDS[kind] for kind in arguments))
        except AttributeError:
            function = None
        setattr(self, name, function or (lambda *_: None))
        return getattr(self, name)


g = GDI()


def own_profile():
    """An ICC profile of three primaries and a gamma, which exchanges red and green."""

    def s15(*values):
        return b"XYZ \0\0\0\0" + b"".join(struct.pack(">i", round(value * 65536)) for value in values)

    curve = b"curv\0\0\0\0" + struct.pack(">IHxx", 1, 0x0200)
    tags = {
        b"desc": b"desc\0\0\0\0" + struct.pack(">I", 4) + b"own\0" + bytes(4 + 4 + 2 + 1 + 67 + 2),
        b"cprt": b"text\0\0\0\0own\0",
        b"wtpt": s15(0.9642, 1, 0.8249),
        b"rXYZ": s15(0.3851, 0.7169, 0.0971),
        b"gXYZ": s15(0.4361, 0.2225, 0.0139),
        b"bXYZ": s15(0.1431, 0.0606, 0.7139),
        b"rTRC": curve,
        b"gTRC": curve,
        b"bTRC": curve,
    }
    offset, table, data = 128 + 4 + 12 * len(tags), struct.pack(">I", len(tags)), b""
    for name, value in tags.items():
        table += name + struct.pack(">II", offset + len(data), len(value))
        data += value + bytes(-len(value) % 4)
    header = struct.pack(">I4sI4s4s4s6H4s", offset + len(data), b"lcms", 0x02100000, b"mntr", b"RGB ", b"XYZ ", 2020, 1, 1, 0, 0, 0, b"acsp")  # fmt: skip
    header = header.ljust(64, b"\0") + struct.pack(">I3i", 0, 0xF6D6, 0x10000, 0xD32D)
    return header.ljust(128, b"\0") + table + data


def color_space(wide=True, kind=0, intent=4, name="", **changes):
    """A LOGCOLORSPACE with the primaries of sRGB."""
    ends = (0x2A3D70A3, 0x15182878, 0x01F3B646, 0x133333BD, 0x26666666, 0x066666A0, 0x0999993A, 0x03D70A3D, 0x3285147A)
    encoded = name.encode("utf-16-le" if wide else "ascii").ljust(520 if wide else 260, b"\0")
    size = 68 + len(encoded)
    fields = {"signature": 0x50534F43, "version": 0x400, "size": size} | changes
    return struct.pack("<3IiI9i3I", *fields.values(), kind, intent, *ends, 0x20000, 0x20000, 0x20000) + encoded


SRGB, WINDOWS = 0x73524742, 0x57696E20


def font(dc, face="Pillow WMF Test", height=-12, charset=0, escapement=0):
    fields = struct.pack("<5i8B", height, 0, escapement, escapement, 400, 0, 0, 0, charset, 0, 0, 3, 0)
    made = g.CreateFontIndirectW(fields + face.encode("utf-16-le").ljust(64, b"\0"))
    return bool(g.SelectObject(dc, made))


class PolyText(ctypes.Structure):
    _fields_ = [("x", INT), ("y", INT), ("n", wintypes.UINT), ("text", PTR), ("options", wintypes.UINT)]
    _fields_ += [("rect", wintypes.RECT), ("dx", PTR)]


def poly_text(*texts, wide=True, before=(), face="Pillow WMF Test", count=None, **fields):
    """PolyTextOut of (x, y, characters, options, rectangle, advances), after calls given as (function, arguments)."""

    def call(dc):
        results, kept, entries = [font(dc, face, **fields)], [], []
        for name, *arguments in before:
            results.append(getattr(g, name)(dc, *arguments))
        for x, y, characters, options, rectangle, advances in texts:
            data = characters.encode("utf-16-le") if wide and isinstance(characters, str) else characters
            size = 0 if data is None else len(data) // (2 if wide else 1)
            data = data and ctypes.create_string_buffer(data, len(data))
            advances = advances and (INT * len(advances))(*advances)
            kept += [data, advances]
            entries.append(
                PolyText(
                    x,
                    y,
                    size,
                    ctypes.cast(data, PTR) if data else None,
                    options,
                    wintypes.RECT(*(rectangle or ())),
                    ctypes.cast(advances, PTR) if advances else None,
                )
            )
        array = (PolyText * max(1, len(entries)))(*entries)
        function = g.PolyTextOutW if wide else g.PolyTextOutA
        results.append(function(dc, array, len(entries) if count is None else count))
        position = wintypes.POINT()
        g.MoveToEx(dc, 0, 0, ctypes.byref(position))
        return [*results, position.x, position.y]

    return call


ALEF, BET = "\u05d0", "\u05d1"
MIXED = f"A{ALEF}{BET}1B"
ROTATED = struct.pack("<6f", 0.5, 0.5, -0.5, 0.5, 40, 5)


def poly_texts():
    plain, second = (10, 40, "AB", 0, None, None), (50, 60, "BA", 0, None, None)
    box = (8, 30, 60, 70)
    yield "two", poly_text(plain, second)
    yield "one", poly_text(plain)
    yield "none", poly_text()
    yield "negative", poly_text(plain, count=-1)
    yield "narrow", poly_text((10, 40, b"AB", 0, None, None), (50, 60, b"B", 0, None, None), wide=False)
    yield "narrow-odd", poly_text((10, 40, b"ABA", 0, None, None), (50, 60, b"B", 0, None, None), wide=False)
    yield "odd", poly_text((10, 40, "ABA", 0, None, None), (50, 60, "B", 0, None, None))
    yield "advances", poly_text((10, 40, "AB", 0, None, (20, 30)), second)
    yield "pairs", poly_text((10, 40, "AB", 0x2000, None, (20, 5, 30, 6)), second)
    yield "pairs-without", poly_text((10, 40, "AB", 0x2000, None, None), second)
    yield "opaque", poly_text((10, 40, "AB", 2, box, None), second)
    yield "clipped", poly_text((10, 40, "AB", 4, box, None), second)
    yield "both", poly_text((10, 40, "AB", 6, (60, 70, 8, 30), None), second)
    yield "unused-box", poly_text((10, 40, "AB", 0, box, None), second)
    yield "empty", poly_text((10, 40, "", 0, None, None), second)
    yield "empty-last", poly_text(plain, (50, 60, "", 0, None, None))
    yield "all-empty", poly_text((10, 40, "", 0, None, None), (50, 60, "", 0, None, None))
    yield "empty-opaque", poly_text((10, 40, "", 2, box, None))
    yield "empty-opaque-second", poly_text(plain, (10, 40, "", 2, (70, 80, 90, 100), None))
    yield "null", poly_text((10, 40, None, 0, None, None), second)
    yield "glyphs", poly_text((10, 40, struct.pack("<2H", 3, 4), 0x10, None, None), second)
    yield "glyphs-narrow", poly_text((10, 40, b"\3\4", 0x10, None, None), wide=False)
    yield "spaces", poly_text((10, 40, " ", 0, None, None))
    yield "missing", poly_text((10, 40, "\u4e00", 0, None, None))
    hebrew = {"face": "Pillow WMF Bidi"}
    yield "hebrew", poly_text((10, 40, MIXED, 0, None, None), second, **hebrew)
    yield "hebrew-charset", poly_text((10, 40, MIXED, 0, None, None), **hebrew, charset=177)
    yield "hebrew-narrow", poly_text((10, 40, b"A\xe0\xe1" + b"1B", 0, None, None), wide=False, **hebrew, charset=177)
    yield "hebrew-rtl", poly_text((10, 40, MIXED, 0x80, None, None), **hebrew)
    yield "hebrew-align", poly_text((10, 40, MIXED, 0, None, None), before=[("SetTextAlign", 0x100)], **hebrew)
    yield "hebrew-advances", poly_text((10, 40, MIXED, 0, None, (9, 10, 11, 12, 13)), **hebrew)
    yield "hebrew-ignored", poly_text((10, 40, MIXED, 0x1000, None, None), **hebrew)
    for name, options in (
        ("no-rect", 0x100),
        ("small", 0x200),
        ("numerals", 0x400),
        ("local", 0x800),
        ("high", 0x10000),
    ):
        yield f"option-{name}", poly_text(plain, (50, 60, "BA", options, None, None), plain)
    align = ("SetTextAlign", 1)
    yield "position", poly_text(plain, second, before=[align, ("MoveToEx", 20, 90, None)])
    yield "right", poly_text(plain, second, before=[("SetTextAlign", 2)])
    yield "center-baseline", poly_text(plain, second, before=[("SetTextAlign", 6 | 24)])
    yield "metric", poly_text((100, -100, "AB", 0, None, None), before=[("SetMapMode", 2)], height=-40)
    yield "isotropic", poly_text(plain, second, before=[("SetMapMode", 8)])
    yield "advanced", poly_text(plain, second, before=[("SetGraphicsMode", 2)])
    yield "turned", poly_text(plain, second, before=[("SetGraphicsMode", 2), ("SetWorldTransform", ROTATED)])
    yield "escapement", poly_text(plain, second, escapement=300)
    yield "opaque-mode", poly_text(plain, second, before=[("SetBkMode", 2)])
    yield "path", poly_text(plain, second, before=[("BeginPath",)])
    yield "clip", poly_text(plain, second, before=[("IntersectClipRect", 0, 0, 55, 55)])
    yield "clip-first", poly_text(plain, second, before=[("IntersectClipRect", 45, 45, 99, 99)])
    yield "opaque-path", poly_text((10, 40, "AB", 2, box, None), second, before=[("BeginPath",)])
    yield "empty-opaque-first", poly_text((10, 40, "", 2, (70, 80, 90, 100), None), second)
    yield "empty-opaque-narrow", poly_text((10, 40, b"", 2, box, None), (50, 60, b"B", 0, None, None), wide=False)


def with_space(*steps, wide=True, make=None):
    """Calls on a DC and a colour space ("space") made first, whose record may only come with its use."""

    def call(dc):
        data = color_space(wide) if make is None else make
        space = (g.CreateColorSpaceW if wide else g.CreateColorSpaceA)(data)
        results = [bool(space)]
        for name, *arguments in steps:
            arguments = [space if argument == "space" else argument for argument in arguments]
            if name != "DeleteColorSpace":
                arguments = [dc, *arguments]
            result = getattr(g, name)(*arguments)
            results.append(bool(result) if SIGNATURES[name][0] == "p" else result)
        return results

    return call


def calls(*steps):
    return lambda dc: [getattr(g, name)(dc, *arguments) for name, *arguments in steps]


def color_spaces():
    use, delete, box = ("SetColorSpace", "space"), ("DeleteColorSpace", "space"), ("Rectangle", 20, 20, 30, 30)
    yield "made", with_space()
    yield "used", with_space(use, box, delete)
    yield "used-kept", with_space(use)
    yield "used-narrow", with_space(use, delete, wide=False)
    yield "used-twice", with_space(use, use, box)
    yield "deleted-unused", with_space(delete)
    yield "with-icm", with_space(("SetICMMode", 2), use, ("SetTextColor", 0x102030), box, ("SetICMMode", 1), delete)
    yield "saved", with_space(("SaveDC",), use, ("RestoreDC", -1), use, delete)
    for name, changes in {
        "srgb": {"kind": SRGB},
        "windows": {"kind": WINDOWS},
        "intent": {"intent": 1},
        "bad-kind": {"kind": 1},
        "bad-signature": {"signature": 0},
        "bad-version": {"version": 0x300},
        "bad-size": {"size": 100},
        "profile": {"name": PROFILE},
        "no-profile": {"name": "none.icm"},
    }.items():
        yield name, with_space(use, box, delete, make=color_space(**changes))
    yield "profile-narrow", with_space(use, box, delete, make=color_space(False, name=PROFILE), wide=False)
    # What a file with a space in slot 1 and a brush gets.
    yield "none", lambda dc: [g.SetColorSpace(dc, None)]
    yield "stock", lambda dc: [bool(g.SetColorSpace(dc, g.GetColorSpace(dc)))]

    def with_brushes(dc):
        first, second = g.CreateSolidBrush(255), g.CreateSolidBrush(0xFF00)
        space = g.CreateColorSpaceW(color_space())
        results = [bool(g.SelectObject(dc, first)), bool(g.SetColorSpace(dc, space)), bool(g.SelectObject(dc, second))]
        results += [g.DeleteObject(first), g.DeleteColorSpace(space)]
        results += [bool(g.SelectObject(dc, g.CreateSolidBrush(0xFF0000)))]
        return [*results, bool(g.SetColorSpace(dc, g.CreateColorSpaceW(color_space(intent=2))))]

    yield "slots", with_brushes

    def as_object(dc):
        space = g.CreateColorSpaceW(color_space())
        return [bool(g.SelectObject(dc, space)), bool(g.SetColorSpace(dc, space)), g.DeleteObject(space)]

    yield "as-object", as_object

    def replaced(*, stock=False, delete="DeleteColorSpace"):
        """Delete a space in the file that is no longer set, and then see which slot the next object gets."""

        def call(dc):
            normal, first = g.GetColorSpace(dc), g.CreateColorSpaceW(color_space())
            second = normal if stock else g.CreateColorSpaceW(color_space(intent=2))
            results = [bool(g.SetColorSpace(dc, first)), bool(g.SetColorSpace(dc, second))]
            results.append(getattr(g, delete)(first))
            return [*results, bool(g.SelectObject(dc, g.CreateSolidBrush(255)))]

        return call

    yield "deleted-replaced", replaced()
    yield "deleted-reset", replaced(stock=True)
    yield "deleted-as-object", replaced(delete="DeleteObject")


def icm():
    for mode in (0, 1, 2, 3, 4, 5, -1):
        yield f"mode{mode}", calls(("SetICMMode", mode))
    yield "modes", calls(("SetICMMode", 2), ("SetICMMode", 2), ("SetICMMode", 3), ("SetICMMode", 1))
    yield "profile", calls(("SetICMProfileW", PROFILE), ("Rectangle", 20, 20, 30, 30))
    yield "profile-narrow", calls(("SetICMProfileA", PROFILE.encode()))
    yield "profile-on", calls(("SetICMMode", 2), ("SetICMProfileW", PROFILE), ("Rectangle", 20, 20, 30, 30))
    yield "profile-missing", calls(("SetICMProfileW", "none.icm"))
    yield "profile-missing-narrow", calls(("SetICMProfileA", b"none.icm"))
    yield "profile-empty", calls(("SetICMProfileW", ""))
    yield "profile-null", calls(("SetICMProfileW", None))

    def match(*actions, on=False, profile=False, recording=False):
        def call(dc):
            results = [g.SetICMMode(dc, 2)] if on else []
            with reference_surface(16, 16) as (_, target, _bits):
                target = g.CreateEnhMetaFileW(target, None, None, None) if recording else target
                if profile:
                    results += [g.SetICMProfileW(target, PROFILE)]
                return results + [g.ColorMatchToTarget(dc, target, action) for action in actions]

        return call

    yield "match", match(1, 2, 3)
    yield "match-on", match(1, 2, 3, on=True)
    yield "match-profile", match(1, 2, 3, profile=True)
    yield "match-profile-on", match(1, 2, 3, on=True, profile=True)
    yield "match-delete", match(3)
    yield "match-disable", match(2)
    yield "match-bad", match(0, 4)
    yield "match-recording", match(1, 3, on=True, recording=True)
    yield "match-none", calls(("ColorMatchToTarget", None, 1))

    def correct(selected, first=0, count=2, on=True):
        def call(dc):
            palette = g.CreatePalette(struct.pack("<2H8B", 0x300, 2, 255, 0, 0, 0, 0, 255, 0, 0))
            results = [g.SetICMMode(dc, 2)] if on else []
            if selected:
                results.append(bool(g.SelectPalette(dc, palette, 0)))
            return [*results, g.ColorCorrectPalette(dc, palette, first, count)]

        return call

    yield "correct", correct(True)
    yield "correct-off", correct(True, on=False)
    yield "correct-unselected", correct(False)
    yield "correct-range", correct(True, 1, 9)
    yield "correct-stock", lambda dc: [g.ColorCorrectPalette(dc, g.GetStockObject(15), 0, 2)]
    yield "correct-none", calls(("ColorCorrectPalette", None, 0, 1))


def escapes():
    codes = {
        "passthrough": (19, struct.pack("<H", 5) + b"%PS\n\0"),
        "postscript-data": (37, struct.pack("<H", 5) + b"%PS\n\0"),
        "postscript-passthrough": (4115, struct.pack("<H", 5) + b"%PS\n\0"),
        "postscript-ignore": (38, struct.pack("<H", 1)),
        "encapsulated": (4116, struct.pack("<II6i", 40, 0, *(0,) * 6) + b"%PS\n"),
        "query": (8, struct.pack("<I", 19)),
        "comment": (15, b"note"),
        "set-abort": (9, b""),
        "clip-to-path": (4097, struct.pack("<H", 0)),
        "begin-path": (4096, b""),
        "downloadface": (514, b"\0\0"),
        "checkjpeg": (4119, b"\xff\xd8\xff\xd9"),
        "unknown": (0x1234, b"abcde"),
        "opengl": (4352, struct.pack("<I", 1)),
        "drawpattern": (25, struct.pack("<4iHH", 1, 2, 9, 9, 0, 0)),
    }
    for name, (code, data) in codes.items():
        yield f"escape-{name}", calls(("Escape", code, len(data), data, None))
        yield f"ext-{name}", calls(("ExtEscape", code, len(data), data, 0, None))
        yield f"draw-{name}", calls(("DrawEscape", code, len(data), data))
    out = ctypes.create_string_buffer(64)
    yield "ext-output", calls(("ExtEscape", 19, 5, b"\3\0abc", 64, out))
    yield "ext-empty", calls(("ExtEscape", 19, 0, None, 0, None))
    yield "ext-pair", calls(("ExtEscape", 19, 4, b"\2\0ab", 0, None), ("ExtEscape", 19, 4, b"\2\0cd", 0, None))
    for driver in ("own.dll", "none", ""):
        yield f"named-{driver}", calls(("NamedEscape", driver, 19, 5, b"\3\0abc", 0, None))
    yield "named-null", calls(("NamedEscape", None, 19, 5, b"\3\0abc", 0, None))
    yield "ufi", calls(("ForceUFIMapping", struct.pack("<2I", 0x11223344, 0)))
    yield "linked-ufis", calls(("SetLinkedUFIs", struct.pack("<4I", 0x11223344, 0, 0x55667788, 1), 2))
    yield "linked-ufis-none", calls(("SetLinkedUFIs", None, 0))


def pixel_formats():
    def choose(flags, bits=32):
        descriptor = struct.pack("<HHI4B", 40, 1, flags, 0, bits, 0, 0).ljust(23, b"\0") + b"\x18"
        descriptor = ctypes.create_string_buffer(descriptor.ljust(40, b"\0"), 40)

        def call(dc):
            chosen = g.ChoosePixelFormat(dc, descriptor)
            return [chosen, g.SetPixelFormat(dc, chosen or 1, descriptor)]

        return call

    yield "bitmap", choose(0x28)
    yield "bitmap-gdi", choose(0x38)
    yield "window", choose(0x24)
    yield "window-double", choose(0x25)
    yield "unsupported", calls(("SetPixelFormat", 0, bytes(40)), ("SetPixelFormat", 9999, bytes(40)))
    yield "gls", calls(("GdiAddGlsRecord", 8, b"abcdefgh", None))
    yield "gls-bounded", calls(("GdiAddGlsRecord", 8, b"abcdefgh", struct.pack("<4i", 30, 31, 90, 91)))


def multiformats(extra=(), output=(0, 0, 128, 128)):
    """The comment that has a picture as an EMF and as others, each (signature, version, data)."""
    picture = Metafile.build([fixed.Rectangle(40, 40, 60, 60)], bounds=(40, 40, 59, 59), frame=FRAME).to_bytes()
    formats = [*extra, (0x464D4520, 0x10000, picture)]
    offset, table, data = 28 + 16 * len(formats), b"", b""
    for signature, version, content in formats:
        table += struct.pack("<4I", signature, version, len(content), offset + len(data))
        data += content
    return struct.pack("<4sI4iI", b"GDIC", 0x40000004, *output, len(formats)) + table + data


PLUS_HEADER = struct.pack("<HHII4I", 0x4001, 1, 28, 16, 0xDBC01002, 1, 96, 96)
PLUS_CLEAR = struct.pack("<HHIII", 0x4009, 0, 16, 4, 0xFF00FF00)
PLUS_END = struct.pack("<HHII", 0x4002, 0, 12, 0)
BEGIN = struct.pack("<4sI4iI", b"GDIC", 2, 10, 11, 50, 51, 6) + "own\0\0\0".encode("utf-16-le")
END = struct.pack("<4sI", b"GDIC", 3)
COMMENTS = {
    "private": (b"note",),
    "private-odd": (b"abcde",),
    "private-empty": (b"",),
    "private-short": (b"ab",),
    "private-large": (bytes(range(256)) * 300,),
    "spool": (struct.pack("<I", 0) + b"DNOT" + bytes(8),),
    "begin-group": (BEGIN,),
    "group": (BEGIN, END),
    "end-group": (END,),
    "windows-metafile": (
        struct.pack("<4s5I", b"GDIC", 0x80000001, 0x300, 0, 0, 24)
        + struct.pack("<3HI3H", 1, 9, 0x300, 12, 0, 3, 0)
        + struct.pack("<IH", 3, 0),
    ),  # fmt: skip
    "windows-metafile-bare": (struct.pack("<4sI", b"GDIC", 0x80000001) + bytes(16),),
    "multiformats": (multiformats(),),
    "multiformats-eps": (multiformats(extra=[(0x46535045, 1, b"%!PS-Adobe-3.0 EPSF-3.0\n")]),),
    "multiformats-empty": (struct.pack("<4sI4iI", b"GDIC", 0x40000004, 0, 0, 9, 9, 0),),
    "unicode-string": (struct.pack("<4sI", b"GDIC", 0x40) + b"o\0w\0n\0\0\0",),
    "unicode-end": (struct.pack("<4sI", b"GDIC", 0x80),),
    "public-unknown": (struct.pack("<4sI", b"GDIC", 0x99) + b"abcd",),
    "public-bare": (b"GDIC",),
    "public-pair": (struct.pack("<4sI", b"GDIC", 0x40),),
    "plus-dual": (b"EMF+" + PLUS_HEADER, b"EMF+" + PLUS_CLEAR + PLUS_END),
    "plus": (b"EMF+" + PLUS_HEADER[:2] + b"\0\0" + PLUS_HEADER[4:], b"EMF+" + PLUS_CLEAR + PLUS_END),
}


def comments():
    for name, given in COMMENTS.items():
        yield name, calls(*(("GdiComment", len(data), data) for data in given))
    yield "null", calls(("GdiComment", 4, None))
    # Which of its rectangles count in the bounds of the file, and in what units.
    doubled = ("SetMapMode", 8), ("SetWindowExtEx", 50, 50, None), ("SetViewportExtEx", 100, 100, None)
    clip = (("IntersectClipRect", 0, 0, 64, 64),)
    for place, output in {"far": (90, 110, 140, 150), "reversed": (140, 150, 90, 110), "empty": (3, 3, 3, 3)}.items():
        given = {
            "group": struct.pack("<4sI4iI", b"GDIC", 2, *output, 0),
            "multiformats": multiformats(output=output),
            "multiformats-none": struct.pack("<4sI4iI", b"GDIC", 0x40000004, *output, 0),
        }
        for name, data in given.items():
            for state, before in {"": (), "-doubled": doubled, "-clipped": clip}.items():
                yield f"{name}-{place}{state}", calls(*before, ("GdiComment", len(data), data))


def played():
    """(name, records, place) of the files to play; a place other than the file's own shows what is scaled."""
    whole, part = (0, 0, 128, 128), (40, 8, 104, 72)
    wide, narrow = color_space(), color_space(False)
    profile = own_profile()
    name = (PROFILE + "\0").encode("utf-16-le")
    name += bytes(-len(name) % 4)
    narrow_name = (PROFILE + "\0").encode()
    narrow_name += bytes(-len(narrow_name) % 4)

    def poly(kind, data, count, options=0):
        def entry(x, y, at):
            return text.EmrText(x, y, count, at, options, (0, 0, -1, -1), at + len(data))

        start = 40 + 2 * 40
        steps = range(9, 9 + count * (2 if options & 0x2000 else 1))
        content = data + struct.pack(f"<{len(steps)}i", *steps)
        texts = (entry(10, 40, start), entry(50, 60, start + len(content)))
        return kind((10, 40, 70, 80), 1, 25.0, 25.0, texts, content * 2)

    cases = {
        **{f"icm-mode{mode}": [fixed.SetICMMode(mode)] for mode in (0, 1, 2, 3, 4)},
        "space": [system.CreateColorSpaceW(1, wide), fixed.SetColorSpace(1), fixed.DeleteColorSpace(1)],
        "space-kept": [system.CreateColorSpaceW(1, wide), fixed.SetColorSpace(1)],
        "space-unused": [system.CreateColorSpaceW(1, wide)],
        "space-narrow": [system.CreateColorSpace(1, narrow), fixed.SetColorSpace(1), fixed.DeleteColorSpace(1)],
        "space-embedded": [
            system.CreateColorSpaceW(1, color_space(name="own.icc"), 1, profile),
            fixed.SetColorSpace(1),
            fixed.DeleteColorSpace(1),
        ],
        "space-stock": [fixed.SetColorSpace(0x80000014)],
        "profile": [system.SetICMProfileW(0, name)],
        "profile-narrow": [system.SetICMProfileA(0, narrow_name)],
        "profile-embedded": [system.SetICMProfileW(1, name, profile)],
        **{f"match{action}": [system.ColorMatchToTargetW(action, 0, name)] for action in (1, 2, 3)},
        "match-embedded": [system.ColorMatchToTargetW(1, 1, name, profile)],
        "correct": [
            variable.CreatePalette(1, ((255, 0, 0, 0), (0, 255, 0, 0))),
            fixed.SelectPalette(1),
            fixed.ColorCorrectPalette(1, 0, 2, 0),
        ],
        "correct-on": [
            fixed.SetICMMode(2),
            variable.CreatePalette(1, ((255, 0, 0, 0), (0, 255, 0, 0))),
            fixed.SelectPalette(1),
            fixed.ColorCorrectPalette(1, 0, 2, 0),
        ],
        "ufi": [fixed.ForceUFIMapping(0x11223344, 0)],
        "linked-ufis": [system.SetLinkedUFIs(((0x11223344, 0),))],
        "gls": [system.GlsRecord(b"abcdefgh")],
        "gls-bounded": [system.GlsBoundedRecord((30, 31, 90, 91), b"abcdefgh")],
        "pixel-format": [system.PixelFormat(struct.pack("<HHI4B", 40, 1, 0x28, 0, 32, 0, 0).ljust(40, b"\0"))],
        **{
            f"{kind.__name__}{code}": [kind(code, b"\2\0ab")]
            for kind in (system.DrawEscape, system.ExtEscape)
            for code in (19, 37, 4115, 0x1234)
        },
        "named-escape": [system.NamedEscape(19, "own.dll\0".encode("utf-16-le"), b"\2\0ab")],
        "poly-text": [poly(text.PolyTextOutW, "AB".encode("utf-16-le"), 2)],
        "poly-text-narrow": [poly(text.PolyTextOutA, b"ABAB", 4)],
        "poly-text-hebrew": [poly(text.PolyTextOutW, f"A{ALEF}{BET}1".encode("utf-16-le"), 4)],
        "poly-text-pairs": [poly(text.PolyTextOutW, "AB".encode("utf-16-le"), 2, 0x2000)],
        "small-text": [text.SmallTextOut(10, 40, 0x100, 1, 25.0, 25.0, None, "AB".encode("utf-16-le"))],
        "unknown": [UnknownRecord(200, b"abcdefgh")],
        "unknown-far": [UnknownRecord(0x12345, b"abcdefgh")],
        **{f"comment-{name}": [variable.Comment(data) for data in given] for name, given in COMMENTS.items()},
    }
    for case, records in cases.items():
        for place, rectangle in (("", whole), ("-moved", part)):
            yield f"{case}{place}", records, rectangle


def families():
    return {
        "poly-text": poly_texts,
        "color-space": color_spaces,
        "icm": icm,
        "escape": escapes,
        "pixel-format": pixel_formats,
        "comment": comments,
    }


def cases():
    """The function of each case, by name, which is given the DC."""
    result = {f"called {family} {name}": call for family, found in families().items() for name, call in found()}
    for name, records, rectangle in played():
        result[f"played {name}"] = lambda dc, records=records, rectangle=rectangle: play(dc, records, rectangle)
    return result


def play(dc, records, rectangle):
    records = [fixed.Rectangle(5, 5, 20, 20), *records, fixed.Rectangle(100, 100, 120, 120)]
    data = Metafile.build(records, bounds=(0, 0, 127, 127), frame=FRAME).to_bytes()
    metafile = check(
        g.SetEnhMetaFileBits(len(data), ctypes.create_string_buffer(data, len(data))), "SetEnhMetaFileBits"
    )
    return [g.PlayEnhMetaFile(dc, metafile, ctypes.byref(wintypes.RECT(*rectangle)))]


def record(name):
    call = cases()[name]
    with private_fonts(FONTS), reference_surface(128, 128) as (_, reference, _bits):
        dc = check(g.CreateEnhMetaFileW(reference, None, None, None), "CreateEnhMetaFileW")
        native = name.startswith("called ")
        if native:
            g.Rectangle(dc, 5, 5, 20, 20)
        try:
            results = call(dc)
        except OSError as error:
            results = [str(error)]
        if native:
            g.Rectangle(dc, 100, 100, 120, 120)
        metafile = check(g.CloseEnhMetaFile(dc), "CloseEnhMetaFile")
        size = g.GetEnhMetaFileBits(metafile, 0, None)
        data = ctypes.create_string_buffer(size)
        g.GetEnhMetaFileBits(metafile, size, data)
    print(json.dumps({"results": results, "records": data.raw.hex()}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--case", help="Record this one, in this process")
    options = parser.parse_args()
    if options.case is not None:
        record(options.case)
        os._exit(0)  # What a failing function has done to the heap doesn't matter now.
    print(f"Windows EMF system record probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    print("Exported:", {name: hasattr(g.library, name) for name in SIGNATURES})
    FOLDER.mkdir(exist_ok=True)
    Path(PROFILE).write_bytes(own_profile())
    found = {}
    for name in cases():
        command, ended = [sys.executable, __file__, "--case", name], None
        try:
            ended = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=60)
            found[name] = json.loads(ended.stdout.splitlines()[-1])
        except (subprocess.TimeoutExpired, IndexError, ValueError) as error:
            print(f"{name}: no file: {error!r:.200} {getattr(ended, 'stderr', '')[-500:]}", flush=True)
            continue
        print(f"{name}: {found[name]['results']}", flush=True)
    options.output.mkdir(parents=True, exist_ok=True)
    (options.output / "cases.json.gz").write_bytes(gzip.compress(json.dumps(found).encode(), mtime=0))


if __name__ == "__main__":
    main()
