"""Ask GDI about text that Uniscribe draws: at other scales, with letters the font lacks, and beside other scripts.

Each part runs in a process of its own, as Uniscribe keeps the widths of a font for as long as its process lives.

``scaled.json.gz`` has the ``SCALED`` texts of ``current_position_cases.py``: their records, and for each size of
``SCALES`` the picture and the path of playing them, and of drawing them on a page or in a world of that scale, without
widths and with those of the record. A path is as in the current position probe.

The others have texts in small fonts that are made here and not kept, and in some of Windows' own, of whose glyphs only
the widths are written down. For each text: its extent and partial extents at an em of 1000, and the fonts and widths
that a metafile records of it, which name the fonts that Windows takes for letters that the asked one lacks.
``beyond.json.gz`` has the letters above U+FFFF and the symbols that may be drawn as emoji, ``digits.json.gz`` the
digits of many scripts in fonts with ten and with nine of them, ``latin.json.gz`` letters with a font's own rules
beside others, also as they are drawn, and ``ends.json.gz`` texts of two directions drawn with explicit widths.

``--only layouts`` asks something else, ``layouts.json.gz``: which font draws a script in a font that has its letters,
but not all that makes a layout of it, and digits and old symbols beside other scripts. ``--only rules least`` asks about Thai
and Lao in fonts with all their letters and rules, Hangul beside signs, and the least that a font has to have for a script
of India and for symbols: ``least.json.gz`` has that and every font that was tried for it. ``--only joiners squeezed
nested`` asks about joiners after digits, spaces and signs, Hangul beside signs in narrow advances, and whether a rule
that a contextual one calls may reach glyphs beyond those of that one, and ``--only called`` the same with contexts
of every kind and in Devanagari. ``--only marked several pointed stacked first
spaced signs`` asks about letters with combining marks beside others, letters that become several glyphs, Hebrew points without
a place, clusters of Khmer in DirectWrite, fonts without the first letters of Hebrew and Thai, joiners beside spaces,
and signs of no script beside letters.
"""

import argparse
import ctypes
import functools
import gzip
import json
import random
import re
import runpy
import struct
import subprocess
import sys
import tempfile
import types
import unicodedata
from ctypes import wintypes
from io import BytesIO
from itertools import product
from pathlib import Path

from kerning_font import font_bytes
from windows_wmf_render import bind, check, private_fonts, reference_surface

FOLDER = Path(__file__).parent
SURFACE = 256
WAYS = ("played", "page", "world", "page with widths", "world with widths")


def script(name):
    return runpy.run_path(str(FOLDER / name))


CASES = script("current_position_cases.py")


# Text at other scales.


class Scaled:
    """Records the cases, plays them and draws them scaled."""

    def __init__(self):
        self.recording = recording = script("probe-windows-emf-recording.py")
        self.parse = script("state_call_cases.py")["parse"]
        self.calls = recording["native_calls"]()
        self.texts = CASES["SHAPED"] | CASES["MIXED"]
        self.widths = None
        for name, (characters, face) in self.texts.items():
            data = characters.encode("utf-16-le")
            units = struct.unpack(f"<{len(data) // 2}H", data)
            self.calls[name] = functools.partial(self.shaped, units, face)
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        ptr, integer, uint, boolean = ctypes.c_void_p, ctypes.c_int, wintypes.UINT, wintypes.BOOL
        rectangle = ctypes.POINTER(wintypes.RECT)
        self.gdi = gdi
        self.create = bind(gdi, "CreateEnhMetaFileW", ptr, ptr, ctypes.c_wchar_p, rectangle, ctypes.c_wchar_p)
        self.close = bind(gdi, "CloseEnhMetaFile", ptr, ptr)
        self.set_bits = bind(gdi, "SetEnhMetaFileBits", ptr, uint, ptr)
        self.read_bits = bind(gdi, "GetEnhMetaFileBits", uint, ptr, uint, ptr)
        self.play = bind(gdi, "PlayEnhMetaFile", boolean, ptr, ptr, rectangle)
        self.play_record = bind(gdi, "PlayEnhMetaFileRecord", boolean, ptr, ptr, ptr, uint)
        self.callback = ctypes.WINFUNCTYPE(integer, ptr, ptr, ctypes.POINTER(ctypes.c_uint32), integer, ptr)
        self.enumerate = bind(gdi, "EnumEnhMetaFile", boolean, ptr, ptr, self.callback, ptr, rectangle)
        self.modify_world = bind(gdi, "ModifyWorldTransform", boolean, ptr, ptr, wintypes.DWORD)
        self.get_path = bind(gdi, "GetPath", integer, ptr, ctypes.POINTER(wintypes.POINT), ctypes.c_char_p, integer)

    def shaped(self, units, face, dc, height, x, y, options=0):
        self.recording["text_font"](dc, height, face, charset=CASES["CHARSETS"].get(face, 0))
        self.recording["wide"](dc, x, y, units, options, dx=self.widths, glyphs=True)

    def perform(self, dc, steps):
        self.calls["set_map_mode"](dc, 1)
        self.repeat(dc, steps)

    def repeat(self, dc, steps):
        for name, arguments in steps:
            self.calls[name](dc, *arguments)

    def exact_path(self, dc):
        """The DC's path in sixteenths of a pixel."""
        calls = self.calls
        calls["save_dc"](dc)
        calls["set_graphics_mode"](dc, 2)
        self.modify_world(dc, None, 1)  # MWT_IDENTITY
        calls["set_map_mode"](dc, 8)
        calls["set_window_origin"](dc, 0, 0)
        calls["set_viewport_origin"](dc, 0, 0)
        calls["set_window_extent"](dc, 16, 16)
        calls["set_viewport_extent"](dc, 1, 1)
        count = self.get_path(dc, None, None, 0)
        size = max(count, 1)
        points, kinds = (wintypes.POINT * size)(), ctypes.create_string_buffer(size)
        self.get_path(dc, points, kinds, count)
        calls["restore_dc"](dc, -1)
        return [(kinds.raw[i], points[i].x, points[i].y) for i in range(max(count, 0))]

    def record(self):
        """The bytes of each case, as it is and with its text in a path bracket."""
        result = {}
        for case in CASES["SCALED"]:
            steps, kept = list(self.parse(case)), []
            for calls in (steps, CASES["bracketed"](steps)):
                with reference_surface(128, 128) as (_, dc, _bits):
                    frame = wintypes.RECT(0, 0, 3388, 3383)
                    recorder = check(self.create(dc, None, ctypes.byref(frame), None), "CreateEnhMetaFileW")
                    self.perform(recorder, calls)
                    metafile = check(self.close(recorder), "CloseEnhMetaFile")
                    buffer = ctypes.create_string_buffer(self.read_bits(metafile, 0, None))
                    self.read_bits(metafile, len(buffer), buffer)
                    kept.append(buffer.raw.hex())
            result[case] = kept
        return result

    def played(self, records, size):
        paths, box = [], wintypes.RECT(0, 0, *size)

        def played(dc, table, entry, handles, _):
            if entry[0] == 14:  # EMR_EOF
                paths.append(self.exact_path(dc))
            self.play_record(dc, table, entry, handles)
            return 1

        plain, bracketed = (
            check(self.set_bits(len(data), data), "SetEnhMetaFileBits") for data in map(bytes.fromhex, records)
        )
        with reference_surface(SURFACE, SURFACE) as (_, dc, bits):
            self.play(dc, plain, ctypes.byref(box))
            self.gdi.GdiFlush()
            drawn = self.recording["drawn_spans"](bits, SURFACE)
        with reference_surface(SURFACE, SURFACE) as (_, dc, _bits):
            self.enumerate(dc, bracketed, self.callback(played), None, ctypes.byref(box))
        return drawn, paths[0]

    def drawn(self, case, way, size):
        """The case drawn on a page or in a world of this scale."""
        steps = list(self.parse(case))
        if any(name == "set_world_transform" for name, _ in steps) and way.startswith("world"):
            return None
        calls = self.calls

        def begin(dc):
            calls["set_map_mode"](dc, 1)
            if way.startswith("page"):
                calls["set_map_mode"](dc, 8)
                calls["set_window_extent"](dc, 128, 128)
                calls["set_viewport_extent"](dc, *size)
            else:
                calls["set_graphics_mode"](dc, 2)
                calls["set_world_transform"](dc, size[0] / 128, 0, 0, size[1] / 128, 0, 0)

        with reference_surface(SURFACE, SURFACE) as (_, dc, bits):
            begin(dc)
            self.repeat(dc, steps)
            self.gdi.GdiFlush()
            drawn = self.recording["drawn_spans"](bits, SURFACE)
        with reference_surface(SURFACE, SURFACE) as (_, dc, _bits):
            begin(dc)
            self.repeat(dc, CASES["bracketed"](steps))
            return drawn, self.exact_path(dc)

    def run(self, way, size, records):
        result = {}
        for case in CASES["SCALED"]:
            self.widths = None
            if way.endswith("widths"):
                texts = [found for found in text_records(bytes.fromhex(records[case][0])) if isinstance(found[0], list)]
                self.widths = texts[-1][-1]
            found = self.played(records[case], size) if way == "played" else self.drawn(case, way, size)
            result[case] = found
        return result


def text_records(data):
    """What a metafile holds of text: [height, charset, face] of each font it makes, and [bounds, options, widths]."""
    found, at = [], 0
    while at < len(data):
        kind, length = struct.unpack_from("<II", data, at)
        if kind == 82:
            height, charset = struct.unpack_from("<i", data, at + 12)[0], data[at + 12 + 23]
            found.append([height, charset, data[at + 40 : at + 104].decode("utf-16-le").split("\0")[0]])
        elif kind == 84:
            count, _, options = struct.unpack_from("<III", data, at + 44)
            widths = struct.unpack_from("<I", data, at + 72)[0]
            values = list(struct.unpack_from(f"<{count}i", data, at + widths)) if widths else None
            found.append([list(struct.unpack_from("<4i", data, at + 8)), options, values])
        at += length
    return found


# Texts in fonts made here.

INDIC = script("probe-windows-indic.py")
WESTERN = script("probe-windows-western.py")
FOUR = {"quotedbl": (0x22, 350, (40, 400, 300, 700)), "M": (0x4D, 830, (40, 0, 780, 700))}
LATIN = {"A": (0x41, 620, (20, 0, 560, 700)), "d": (0x64, 560, (40, 0, 500, 700)), "r": (0x72, 380, (40, 0, 340, 500))}
BASIC = {".notdef": (None, 500, (50, 0, 400, 500)), "space": (0x20, 300, None)} | FOUR | LATIN
SYSTEM = (
    "Arial",
    "Times New Roman",
    "Segoe UI",
    "Segoe UI Symbol",
    "Segoe UI Emoji",
    "Microsoft Sans Serif",
    "Calibri",
)


def beyond_texts():
    """One letter or two of each block above U+FFFF, the symbols that may be emoji, and texts with these."""
    starts = *range(0x10000, 0x20000, 0x10), *range(0x20000, 0x33480, 0x800)
    single = [chr(code) for start in starts for code in range(start, start + 2)]
    single = [character for character in single if unicodedata.name(character, "")]
    symbols = [(0xA9, 0xAF), (0x203C, 0x204A), (0x2100, 0x2200), (0x2300, 0x2400), (0x24C2, 0x24C3), (0x25A0, 0x27C0)]
    symbols += [(0x2900, 0x2940), (0x2B00, 0x2B60), (0x3030, 0x303E), (0x3297, 0x329A), (0x1F000, 0x1FB00)]
    single += [chr(code) for start, stop in symbols for code in range(start, stop) if unicodedata.name(chr(code), "")]
    single += [*map(chr, (0xE0001, 0xE0100, 0xF0000, 0x100000, 0x1FFFE, 0x1C800, 0xD800, 0xDC00))]
    gothic, deseret, face, heart = "\U00010330\U00010331", "\U00010400\U00010401", "\U0001f600", "\u2764"
    mixed = [gothic, deseret, face, face * 2, heart, f"{heart}\ufe0f", f"{heart}\ufe0e", f"{face}\ufe0f"]
    mixed += ["\U0001f1e6\U0001f1e8", "\U0001f44d\U0001f3fd", "1\ufe0f\u20e3", "\U0001f468\u200d\U0001f469"]
    mixed += [f"A{text}A" for text in mixed] + [f"\u05d0{text}\u05d0" for text in (gothic, face, heart)]
    mixed += [
        f"A {face} A",
        f"A{gothic}{face}A",
        f"A{gothic} {face}A",
        f"{gothic}\u0301",
        f"{face}\u0301",
        f"{face} 12",
    ]
    mixed += [f"{gothic}\U0001d167", "\U0001d11e", "A\U00020000A", "\U00020000\u4e00", "\U0001d400\U0001d401A"]
    mixed += ["\U00010900\U00010901", "A\U00010900\U00010901", "\u0628\U0001f600", "\u0e01\u0e48\U0001f600"]
    mixed += ["\U0001e922\U0001e923", "\U00011107\U0001112c", "\ud800A", "A\udc00", "\udc00\ud800"]
    return dict.fromkeys(single), dict.fromkeys(mixed)


SCRIPTS_WITH_DIGITS = {
    # The first digit, a letter, and what a font calls the script.
    "devanagari": (0x966, 0x915, "dev2"),
    "bengali": (0x9E6, 0x995, "bng2"),
    "gurmukhi": (0xA66, 0xA15, "gur2"),
    "gujarati": (0xAE6, 0xA95, "gjr2"),
    "oriya": (0xB66, 0xB15, "ory2"),
    "tamil": (0xBE6, 0xB95, "tml2"),
    "telugu": (0xC66, 0xC15, "tel2"),
    "kannada": (0xCE6, 0xC95, "knd2"),
    "malayalam": (0xD66, 0xD15, "mlm2"),
    "sinhala": (0xDE6, 0xD9A, "sinh"),
    "thai": (0xE50, 0xE01, "thai"),
    "lao": (0xED0, 0xE81, "lao "),
    "tibetan": (0xF20, 0xF40, "tibt"),
    "myanmar": (0x1040, 0x1000, "mym2"),
    "shan": (0x1090, 0x1075, "mym2"),
    "khmer": (0x17E0, 0x1780, "khmr"),
    "khmer signs": (0x17F0, 0x1780, "khmr"),
    "nko": (0x7C0, 0x7CA, "nko "),
    "balinese": (0x1B50, 0x1B13, "bali"),
    "limbu": (0x1946, 0x1901, "limb"),
    "hebrew": (0x30, 0x5D0, "hebr"),
}
# Letters whose scripts have nothing but what the font replaces, and what it calls them.
PLAIN_SCRIPTS = {
    "latn": 0x41, "grek": 0x3B1, "cyrl": 0x430, "armn": 0x561, "geor": 0x10D0, "hani": 0x4E00, "kana": 0x3042,
    "bopo": 0x3105, "ethi": 0x1200, "cher": 0x13A0, "cans": 0x1401, "ogam": 0x1681, "runr": 0x16A0, "yi  ": 0xA000,
    "lisu": 0xA4D0, "tale": 0x1950, "talu": 0x1980, "copt": 0x2C80, "vai ": 0xA500, "goth": 0x10330, "dsrt": 0x10400,
}  # fmt: skip
BESIDE = {
    "hebrew": "\u05d0", "point": "\u05d0\u05b8", "arabic": "\u0628", "thai": "\u0e01", "thai tone": "\u0e01\u0e48",
    "devanagari": "\u0915", "conjunct": "\u0915\u094d\u0915", "hangul": "\uac00", "jamo": "\u1100\u1161",
    "acute": "\u0301", "joiner": "\u200d", "mark": "\u200e", "embedding": "\u202a", "digit": "1", "tab": "\t",
}  # fmt: skip


def digit_fonts():
    """A font for each count of digits, with rules for the scripts and without."""
    for count in (10, 9, 1):
        for ruled in (True, False):
            glyphs, tags = dict(BASIC), []
            for place, (zero, letter, tag) in enumerate(SCRIPTS_WITH_DIGITS.values()):
                glyphs.setdefault(f"u{letter:04X}", (letter, 1100 + 10 * place, (40, 0, 900, 600)))
                glyphs |= {
                    f"u{zero + digit:04X}": (zero + digit, 700 + 10 * place + digit, (40, 0, 600, 300 + 40 * digit))
                    for digit in range(count)
                }
                tags.append(tag)
            glyphs["other"] = None, 2000, (40, 0, 1900, 700)
            rule = "sub A by other;"
            lines = [f"languagesystem {tag} dflt;" for tag in dict.fromkeys(["DFLT", *tags])]
            features = "\n".join([*lines, f"feature liga {{ {rule} }} liga;"]) if ruled else ""
            yield f"{count} digits{', rules' if ruled else ''}", glyphs, features


def digit_texts():
    found = ["1", "12", "\u05d01", "1\u05d0", "A1\u05d0", "\u05d0 1", "123456789"]
    for zero, letter, _ in SCRIPTS_WITH_DIGITS.values():
        one, two, start = chr(zero + 1), chr(zero + 2), chr(letter)
        found += [one, one + two, start + one, one + start, "A" + one, one + "A", start + "1", f"{start} {one}"]
        found += ["".join(chr(zero + digit) for digit in range(10)), f"\u05d0{one}", chr(zero + 9)]
    return dict.fromkeys(found)


def latin_fonts():
    """The fonts of the western probe with all four of the characters by which GDI judges a font, and one with rules
    for each of the scripts that have no others."""
    full = {".notdef": BASIC[".notdef"]} | WESTERN["glyphs"]() | FOUR
    for name in ("both", "default", "latin", "language", "hebrew and latin", "nothing", "substitutions", "positions"):
        yield name, full, WESTERN["VARIANTS"][name]
    glyphs, lines, rules, places = dict(BASIC), [], [], []
    for place, (tag, code) in enumerate(PLAIN_SCRIPTS.items()):
        first, second, joined = (f"{tag.strip()}{end}" for end in (1, 2, "both"))
        glyphs = {name: value for name, value in glyphs.items() if value[0] not in (code, code + 1)}
        glyphs |= {
            first: (code, 600 + place, (40, 0, 500, 700)),
            second: (code + 1, 500 + place, (40, 0, 400, 400)),
            joined: (None, 1500 + place, (40, 0, 1400, 200)),
        }
        lines.append(f"languagesystem {tag} dflt;")
        rules.append(f"script {tag}; sub {first} {second} by {joined};")
        places.append(f"script {tag}; pos {second} {first} -200;")
    for place, text in enumerate(BESIDE.values()):
        for code in map(ord, text):
            if not any(value[0] == code for value in glyphs.values()) and code not in (9, 0x200D, 0x200E, 0x202A):
                glyphs[f"u{code:04X}"] = (
                    code,
                    0 if unicodedata.category(chr(code)) == "Mn" else 900 + place,
                    (0, 0, 80, 90),
                )
    lines = ["languagesystem DFLT dflt;", *lines]
    features = [f"feature liga {{ {' '.join(rules)} }} liga;", f"feature kern {{ {' '.join(places)} }} kern;"]
    yield "scripts", glyphs, "\n".join(lines + features)
    yield (
        "scripts, not four",
        {name: value for name, value in glyphs.items() if name != "quotedbl"},
        "\n".join(lines + features),
    )


def latin_texts(name):
    if not name.startswith("scripts"):
        more = [f"AB{text}" for text in BESIDE.values()] + [f"{text}KV" for text in BESIDE.values()]
        return dict.fromkeys(
            [*WESTERN["texts"](), *more, "AB CD\u05d0", "AB\u05d0CD", "KV KV \u0628 AB", "\u05d012", "12\u05d0"]
        )
    found = []
    for code in PLAIN_SCRIPTS.values():
        first, second = chr(code), chr(code + 1)
        pairs = first + second, second + first
        found += pairs
        found += [text for other in BESIDE.values() for pair in pairs for text in (pair + other, other + pair)]
        found += [f"{first}A{second}", f"{pairs[0]}A\u05d0", f"A{pairs[0]}\u05d0", f"AB{pairs[0]}\u05d0"]
    return dict.fromkeys(found)


def end_fonts():
    full = {".notdef": BASIC[".notdef"]} | WESTERN["glyphs"]() | FOUR
    full |= {
        f"u{code:04X}": (code, 420 + 10 * at, (40, 0, 300 + 10 * at, 300))
        for at, code in enumerate(range(0x5D1, 0x5D5))
    }
    full["u062D"] = 0x62D, 480, (40, 0, 420, 350)
    for name in ("nothing", "latin", "both", "hebrew and latin", "arabic and latin", "positions"):
        yield name, full, WESTERN["VARIANTS"][name]
        yield (
            f"{name}, not four",
            {key: value for key, value in full.items() if key != "quotedbl"},
            WESTERN["VARIANTS"][name],
        )


END_TEXTS = (
    "\u05d0", "\u05d0\u05d1", "q\u05d0", "q\u05d0\u05d1", "qq\u05d0\u05d1", "\u05d0q", "\u05d0\u05d1q", "q \u05d0\u05d1",
    "\u05d0\u05d1 q", "q\u05d0\u05d1q", "\u05d0q\u05d1", "q\u05d0 \u05d1", "q1\u05d0", "1\u05d0", "\u05d01", "\u05d0 1 q",
    "q.\u05d0", "q\u05d0.", "\u05d0.q", ".\u05d0q", "q\u05d0\u05d1\u05d2\u05d3", "q\u0628", "\u0628q", "q\u0628\u062d",
    "\u0628\u062dq", "q\u0e01", "\u0e01q", "q\u0430\u05d0", "\u0430\u05d0", "\u4e00\u05d0", "q\u05d0\u0628", "AB\u05d0\u05d1",
    "KV\u05d0", "\u05d0KV", "q\u05d0q\u05d1q", "\u05d0q\u05d1q\u05d2",
)  # fmt: skip


def in_fonts(made, families, ask):
    """What ``ask`` finds with (calls, surface, name) for each font that is made and each family that Windows has.

    A font is made of its name, its glyphs and its features, and may have more arguments for ``font_bytes``.
    """
    result = {}
    with tempfile.TemporaryDirectory() as folder:
        names = {}
        for place, (name, glyphs, features, *more) in enumerate(made):
            names[name] = f"Pillow WMF Beside {place}"
            described = {"unicode": 1, "pages": 1} | (more[0] if more else {})
            hollow = described.pop("hollow", False)
            data = font_bytes(names[name], glyphs, features, **described)
            data = without_features(data) if hollow else data
            (Path(folder) / f"{place}.ttf").write_bytes(data)
        files = [*sorted(Path(folder).glob("*.ttf")), FOLDER.parent / "test/fonts/astral.ttf"]
        size = INDIC["WIDTH"], INDIC["HEIGHT"]
        with private_fonts(files), reference_surface(*size) as native:
            for name, family in (names | {family: family for family in families}).items():
                result[name] = {}
                for height in (-1000, -50):
                    try:
                        with INDIC["selected"](native, family, height) as (surface, _):
                            result[name][height] = ask(WESTERN["Calls"](*native, surface), surface, name, height)
                    except RuntimeError as problem:  # Windows does not have it.
                        result[name][height] = str(problem)
                print(f"{name}: asked", flush=True)
    return result


def without_features(data):
    """The font, whose scripts name no features any more."""
    from fontTools.ttLib import TTFont

    font, stream = TTFont(BytesIO(data)), BytesIO()
    for tag in ("GSUB", "GPOS"):
        for record in font[tag].table.ScriptList.ScriptRecord if tag in font else ():
            systems = [record.Script.DefaultLangSys, *(found.LangSys for found in record.Script.LangSysRecord)]
            for system in filter(None, systems):
                system.FeatureIndex, system.FeatureCount = [], 0
    font.save(stream)
    return stream.getvalue()


def of_text(calls, surface, text, steps=None):
    """The extents of a text, and what a metafile holds of it."""
    dc = check(calls.create_emf(calls.dc, None, ctypes.byref(calls.frame()), None), "CreateEnhMetaFileW")
    calls.select(dc, surface.font)
    calls.align(dc, 24)
    data = text.encode("utf-16-le", "surrogatepass")
    units = (ctypes.c_ushort * (len(data) // 2)).from_buffer_copy(data)
    widths = (ctypes.c_int * len(steps))(*steps) if steps else None
    calls.text_out(dc, INDIC["START"], INDIC["BASELINE"], 0, None, units, len(units), widths)
    handle = check(calls.close_emf(dc), "CloseEnhMetaFile")
    buffer = ctypes.create_string_buffer(calls.emf_bits(handle, 0, None))
    calls.emf_bits(handle, len(buffer), buffer)
    calls.delete_emf(handle)
    # The first font is the one asked for.
    return text_records(buffer.raw)[1:]


def beyond():
    single, mixed = beyond_texts()

    def ask(calls, surface, name, height):
        alone = height == -1000 and name in ("nothing", "Arial", "Segoe UI", "Segoe UI Emoji")
        texts = [*mixed, *(single if alone else ())]
        return [[text.encode("utf-16-be", "surrogatepass").hex(), of_text(calls, surface, text)] for text in texts]

    result = in_fonts([("nothing", BASIC, "")], ("Pillow WMF Astral", *SYSTEM), ask)
    return {"texts": result, "registry": registry()}


def registry():
    """The names under which Windows keeps the fonts that others fall back to."""
    import winreg

    found = {}

    def walk(path):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                keys, values, _ = winreg.QueryInfoKey(key)
                found[path] = [[str(value) for value in winreg.EnumValue(key, place)[:2]] for place in range(values)]
                names = [winreg.EnumKey(key, place) for place in range(keys)]
        except OSError as problem:
            found[path] = str(problem)
            return
        for name in names:
            walk(rf"{path}\{name}")

    root = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
    for name in ("LanguagePack", "FontLink", "FontMapper", "FontSubstitutes"):
        walk(rf"{root}\{name}")
    return found


def digits():
    def ask(calls, surface, name, height):
        return [[text, of_text(calls, surface, text)] for text in digit_texts()]

    return in_fonts(digit_fonts(), (), ask)


def latin():
    def ask(calls, surface, name, height):
        texts = latin_texts(name)
        if height == -1000:
            return [[text, of_text(calls, surface, text)] for text in texts]
        return [[text, calls.some(text) if max(text) <= "\uffff" else None] for text in texts]

    return in_fonts(latin_fonts(), (), ask)


def ends():
    def ask(calls, surface, name, height):
        result = []
        for text in END_TEXTS if height == -50 else ():
            count = len(text)
            steps = [
                [60] * count,
                [40 + 15 * at for at in range(count)],
                [100 - 10 * at for at in range(count)],
                [9] * count,
            ]
            plain = calls.ink(lambda text=text: calls.out(calls.dc, text))
            drawn = [calls.ink(lambda text=text, some=some: calls.out(calls.dc, text, 0, some)) for some in steps]
            reading = calls.ink(lambda text=text, some=steps[0]: calls.out(calls.dc, text, 0x80, some))
            result.append([text, plain, *drawn, reading])
        return result

    return in_fonts(end_fonts(), (), ask)


# Which font draws a script.

LETTERS = {
    # What fonts call the script, two letters, signs, and the block and code page that OS/2 has a bit for.
    "thai": ("thai", "\u0e01\u0e02", "\u0e48\u0e34\u0e33\u0e32", 24, 16),
    "lao": ("lao ", "\u0e81\u0e82", "\u0ec8\u0eb4\u0eb3", 25, None),
    "hebrew": ("hebr", "\u05d0\u05d1", "\u05b8", 11, 5),
    "arabic": ("arab", "\u0628\u062a", "\u064e", 13, 6),
    "syriac": ("syrc", "\u0710\u0712", "\u0730", 71, None),
    "thaana": ("thaa", "\u0780\u0781", "\u07a6", 72, None),
    "nko": ("nko ", "\u07ca\u07cb", "\u07eb", 14, None),
    "devanagari": ("dev2", "\u0915\u0916", "\u094d\u093f", 15, None),
    "tamil": ("tml2", "\u0b95\u0ba4", "\u0bcd\u0bc6", 20, None),
    "sinhala": ("sinh", "\u0d9a\u0dba", "\u0dca\u0dd9", 73, None),
    "khmer": ("khmr", "\u1780\u1781", "\u17d2\u17c1", 80, None),
    "tibetan": ("tibt", "\u0f40\u0f41", "\u0f72", 70, None),
    "mongolian": ("mong", "\u1820\u1821", "", 81, None),
    "phags-pa": ("phag", "\ua840\ua841", "", 53, None),
    "balinese": ("bali", "\u1b13\u1b14", "\u1b36", 27, None),
    "hangul": ("hang", "\uac00\u1100", "\u1161", 28, None),
    "myanmar": ("mym2", "\u1000\u1010", "\u1031\u1039\u103a\u1004\u102d\u103c\u103b\u1037\u102c", 74, None),
}
RULES = "feature liga { sub A by other; } liga;"
PLACES = "feature kern { pos A d -200; } kern;"
SYMBOLS = "\u2764\u2660\u2665\u263a\u2713\u25a0\u2190\u2661"


def described(blocks, codes):
    # The scripts with a block in the third word are asked without it.
    words = [sum(1 << bit % 32 for bit in {0, *blocks} if bit // 32 == word) for word in (0, 1)]
    return {"unicode": words[0], "more_unicode": words[1], "pages": sum(1 << bit for bit in {0, *codes})}


def layout_fonts():
    """A font with the letters of all scripts for each part of what may count as their layout."""
    glyphs = dict(BASIC) | {"other": (None, 2000, (40, 0, 1900, 700)), "u25CC": (0x25CC, 700, (60, 100, 640, 300))}
    for place, (_, letters, signs, *_) in enumerate(LETTERS.values()):
        for at, character in enumerate(letters + signs):
            mark = unicodedata.category(character) == "Mn"
            box = (-300, 720 + 10 * at, -100, 760 + 10 * at) if mark else (40, 0, 400 + 10 * at, 300 + 30 * at)
            glyphs[f"u{ord(character):04X}"] = ord(character), 0 if mark else 1100 + 20 * place + at, box
    for zero in (0x30, 0xE50):
        for digit in range(10):
            glyphs[f"u{zero + digit:04X}"] = zero + digit, 700 + digit + zero % 0x50, (40, 0, 600, 300 + 40 * digit)
    systems = "\n".join(f"languagesystem {tag} dflt;" for tag, *_ in LETTERS.values())
    default = "languagesystem DFLT dflt;\n"
    blocks, codes = ({row[at] for row in LETTERS.values() if row[at] is not None} for at in (3, 4))
    yield "nothing", glyphs, ""
    yield "blocks", glyphs, "", described(blocks, ())
    yield "pages", glyphs, "", described((), codes)
    yield "blocks and pages", glyphs, "", described(blocks, codes)
    yield "substitutions", glyphs, systems + RULES
    yield "positions", glyphs, systems + PLACES
    yield "both", glyphs, systems + RULES + PLACES
    yield "both, no features", glyphs, systems + RULES + PLACES, {"hollow": True}
    yield "default", glyphs, default + RULES + PLACES
    yield "default changes thai", glyphs, default + "feature liga { sub u0E01 by other; } liga;"
    yield "latin", glyphs, "languagesystem latn dflt;\n" + RULES + PLACES
    yield "classes", glyphs, "table GDEF { GlyphClassDef [A],,[u0E48],; } GDEF;"
    yield (
        "other feature",
        glyphs,
        "languagesystem DFLT dflt;\nlanguagesystem thai dflt;\nfeature smcp { sub A by other; } smcp;",
    )


def layout_texts():
    found = []
    for name, (_, (one, two), signs, *_) in LETTERS.items():
        found += [
            one,
            one + two,
            f"A{one}",
            f"{one}A",
            f"{one} {two}",
            f"{one}1",
            f"{one}.",
            f"{one}\u25cc",
            f"\u05d0{one}",
        ]
        found += [text for sign in signs for text in (sign, one + sign, f"{one}{sign}{two}", f"A{sign}")]
        if name == "thai":
            digit = "\u0e51"
            found += [
                digit,
                one + digit,
                digit + one,
                f"{one}\u200b{two}",
                f"{one}\xa0{two}",
                f"{one}\u0e48\u0e33",
                f"{one}\u0e3f",
            ]
            found += [f"{one}\u0e03", f"{one}\u0e33\u0e48", "A\u0301", "\u0e3f"]
    return list(dict.fromkeys(found))


def myanmar_texts():
    alphabet = "\u1000\u1031\u1039\u103a\u1004\u102d\u103c\u1037"
    found = ["".join(text) for length in (1, 2, 3) for text in product(alphabet, repeat=length)]
    chance = random.Random(490)
    more = alphabet + "\u1010\u103b\u102cA \u25cc\u200c\u200d"
    return found + ["".join(chance.choices(more, k=chance.randint(3, 8))) for _ in range(400)]


def beside_fonts():
    """Fonts with ten digits and nine, and with old symbols and without, with rules for some scripts."""
    letters = "".join(dict.fromkeys(character for text in BESIDE.values() for character in text))
    glyphs = dict(BASIC) | {"other": (None, 2000, (40, 0, 1900, 700))}
    kept = [character for character in letters if character not in "1\t\u200d\u200e\u202a"]
    for at, character in enumerate([*kept, *",.()%-"]):
        mark = unicodedata.category(character) in ("Mn", "Cf")
        glyphs[f"u{ord(character):04X}"] = ord(character), 0 if mark else 900 + at, (40, 0, 300, 300 + 10 * at)
    digits = {f"u{code:04X}": (code, 700 + code, (40, 0, 600, 300)) for code in range(0x30, 0x3A)}
    symbols = {f"u{ord(c):04X}": (ord(c), 1300 + at, (40, 0, 900, 300)) for at, c in enumerate(SYMBOLS)}
    systems = {"nothing": (), "latn": ("latn",), "DFLT and latn": ("DFLT", "latn"), "DFLT": ("DFLT",)}
    systems |= {tag: (tag,) for tag in ("grek", "cyrl", "hebr", "arab", "thai")}
    for name, tags in systems.items():
        lines = "".join(f"languagesystem {tag} dflt;\n" for tag in tags)
        for lacked in ("", "0", "9") if tags else ("",):
            some = {key: value for key, value in digits.items() if not lacked or value[0] != ord(lacked)}
            yield f"{name}, without {lacked!r}", glyphs | some, lines + RULES if tags else ""
        if tags == ("latn",):
            some = {key: value for key, value in digits.items() if value[0] != 0x39}
            yield "latn positions, without '9'", glyphs | some, lines + PLACES
            yield "latn, no features, without '9'", glyphs | some, lines + RULES, {"hollow": True}
    yield "symbols", glyphs | digits | symbols, ""
    yield "symbols, latn", glyphs | digits | symbols, "languagesystem latn dflt;\n" + RULES


def beside_texts(name):
    if name not in ("nothing, without ''", "symbols", "symbols, latn", *SYSTEM, "Tahoma"):
        found = ["12", "9", "A12", "A9", "1 2", "1,2"]
        for other in BESIDE.values():
            found += [
                f"{other}12",
                f"12{other}",
                f"{other} 12",
                f"A12{other}",
                f"A 12{other}",
                f"12A{other}",
                f"9{other}",
            ]
            found += [f"{other}(12)", f"{other}1,2", f"{other}12%", f"{other}-1.2"]
        return list(dict.fromkeys(found))
    found = []
    for symbol in SYMBOLS:
        found += [
            symbol,
            symbol * 2,
            f"A{symbol}",
            f"{symbol}A",
            f"A {symbol} A",
            f"{symbol}\ufe0f",
            f"{symbol}\ufe0e",
            f"{symbol}1",
        ]
        found += [text for other in BESIDE.values() for text in (other + symbol, symbol + other, f"{other} {symbol}")]
    return list(dict.fromkeys(found))


def with_charset(surface, charset):
    """The surface's font asked for with another character set."""
    create = bind(ctypes.WinDLL("gdi32"), "CreateFontIndirectW", ctypes.c_void_p, ctypes.c_void_p)
    font = INDIC["LogFont"](height=-1000, weight=400, charset=charset, quality=3, face=surface.family)
    return types.SimpleNamespace(font=check(create(ctypes.byref(font)), "font"))


def layouts():
    names = [name for name, *_ in layout_fonts()]

    def ask(calls, surface, name, height):
        of_layout = name in names
        texts = layout_texts() if of_layout else beside_texts(name)
        if of_layout and name in ("nothing", "positions", "default", "substitutions", "both, no features"):
            texts = list(dict.fromkeys(texts + myanmar_texts()))
        shaper, result = INDIC["Uniscribe"](surface.dc), []
        asked = {charset: with_charset(surface, charset) for charset in ((0, 222) if of_layout else ())}
        for text in texts:
            records = of_text(calls, surface, text)
            if height == -50:
                # Nothing is kept of what other fonts draw.
                own = not any(isinstance(record[0], int) for record in records)
                result.append([text, calls.some(text) if own else None])
                continue
            stepped = of_text(calls, surface, text, [1000 + 10 * at for at in range(len(text))])
            sets = {charset: of_text(calls, font, text) for charset, font in asked.items() if text[0] in "\u0e01A"}
            result.append([text, records, stepped, shaper.items(text), sets])
        shaper.close()
        for font in asked.values():
            surface.delete(font.font)
        return result

    return in_fonts([*layout_fonts(), *beside_fonts()], (*SYSTEM, "Tahoma"), ask)


# What a font without rules for Thai or Hebrew has beside the letter that is asked: too little in the first, enough in
# the second.
SPARSE = {"thai": ("\u0e01\u0e48", "\u0e02\u0e32\u0e33\u0e34"), "hebrew": ("\u05d0\u05b8", "\u05d1")}
LETTERS_OF = {"thai": range(0xE01, 0xE5C), "hebrew": (*range(0x5D0, 0x5EB), *range(0x5B0, 0x5C8), *range(0x5F0, 0x5F5))}
# The arrows, shapes, symbols and dingbats, the characters beyond U+FFFF, and the code pages of old IBM machines.
SIGN_BLOCKS, SIGN_PAGES = (37, 45, 46, 47, 57), (30, 31, 63)
TONES = "\u0e48\u0e49\u0e4a\u0e4b\u0e4c"


def with_characters(characters):
    """Glyphs each of a width of its own, but for marks, which have none."""
    found = dict(BASIC) | {"other": (None, 2000, (40, 0, 1900, 700))}
    for at, character in enumerate(dict.fromkeys(characters)):
        mark = unicodedata.category(character) == "Mn"
        box = (-300, 700, -100, 760) if mark else (40, 0, 400, 300)
        found.setdefault(f"u{ord(character):04X}", (ord(character), 0 if mark else 600 + at, box))
    return found


def needs_fonts():
    """Fonts without rules that have few characters of a script, or signs with what OS/2 tells of them."""
    for script, (few, more) in SPARSE.items():
        yield f"{script}: few", with_characters(few), ""
        yield f"{script}: enough", with_characters(few + more), ""
        for character in map(chr, LETTERS_OF[script]):
            if unicodedata.category(character) != "Cn" and character not in few:
                yield f"{script}: with {ord(character):04X}", with_characters(few + character), ""
        for character in few + more:
            kept = (few + more).replace(character, "")
            yield f"{script}: without {ord(character):04X}", with_characters(kept), ""
    for place in (0, 1):
        yield f"letter {place}", with_characters(letters[place] for _, letters, *_ in LETTERS.values()), ""
    thai = "".join(chr(code) for code in LETTERS_OF["thai"] if code not in range(0xE3B, 0xE3F))
    yield "thai: all", with_characters(thai), ""
    yield "thai: all, variants", with_characters([*thai, *map(chr, range(0xF700, 0xF71B))]), ""

    signs, face = SYMBOLS, "\U0001f600"
    everything = "".join(map(chr, range(0x20, 0x7F)))
    everything += "".join(bytes(range(128, 256)).decode(f"cp{page}", "ignore") for page in (437, 850, 1250, 1251, 1252))
    everything = "".join(character for character in everything if character.isprintable())
    yield "signs", with_characters(signs + face), ""
    for block in SIGN_BLOCKS:
        yield f"signs: block {block}", with_characters(signs + face), "", described((block,), ())
    for page in SIGN_PAGES:
        yield f"signs: page {page}", with_characters(signs + face), "", described((), (page,))
    yield "signs: blocks", with_characters(signs + face), "", described(SIGN_BLOCKS, ())
    yield "signs: blocks and pages", with_characters(signs + face), "", described(SIGN_BLOCKS, SIGN_PAGES)
    yield "signs: rules", with_characters(signs + face), "languagesystem DFLT dflt;\n" + RULES + PLACES
    yield "signs: western", with_characters(everything + signs + face), ""
    all_bits = {"unicode": 0xFFFFFFFF, "more_unicode": 0xFFFFFFFF, "pages": (1 << 64) - 1}
    yield "signs: all bits", with_characters(signs + face), "", all_bits
    yield "signs: western, all bits", with_characters(everything + signs + face), "", all_bits
    for sign in signs + face:
        yield f"signs: only {ord(sign):04X}", with_characters(sign), ""
        yield f"signs: without {ord(sign):04X}", with_characters((signs + face).replace(sign, "")), ""

    glyphs = with_characters("".join(letters + signs for _, letters, signs, *_ in LETTERS.values()))
    systems = "\n".join(f"languagesystem {tag} dflt;" for tag, *_ in LETTERS.values())
    older = systems.replace("dev2", "deva").replace("tml2", "taml").replace("mym2", "mymr")
    classes = "table GDEF { GlyphClassDef [A],,[u0E48],; } GDEF;"
    yield "layout: rules, classes", glyphs, systems + RULES + classes
    yield "layout: places, classes", glyphs, systems + PLACES + classes
    yield "layout: rules, places, classes", glyphs, systems + RULES + PLACES + classes
    yield "layout: older, rules, places", glyphs, older + RULES + PLACES
    yield "layout: older, rules, places, classes", glyphs, older + RULES + PLACES + classes


def needs_texts(name):
    if name.startswith("signs") or name in SYSTEM:
        return [*SYMBOLS, "\U0001f600", "A\u2665", "\u05d0\u2665"]
    if name.startswith("thai: all"):
        letters = "\u0e01\u0e1b\u0e0d\u0e10\u0e0e"
        above, below = "\u0e31\u0e34\u0e35\u0e4d", "\u0e38\u0e39\u0e3a"
        found = [letter + mark for letter in letters for mark in above + below + TONES + "\u0e33"]
        found += [letter + mark + tone for letter in letters for mark in above + below for tone in TONES[:2]]
        return found + [letter + tone + "\u0e33" for letter in letters for tone in TONES]
    if name.startswith(("letter", "layout")):
        return [character for _, letters, *_ in LETTERS.values() for character in letters]
    return {"thai": ["\u0e01", "\u0e02", "\u0e01\u0e48"], "hebrew": ["\u05d0", "\u05d1", "\u05d0\u05b8"]}[
        name.split(":")[0]
    ]


def needs():
    """Which characters of a script a font has to have, or what it tells of itself, for Windows to draw them in it."""

    def ask(calls, surface, name, height):
        if height != -1000:
            return None
        shaper = INDIC["Uniscribe"](surface.dc)
        result = [
            [text, of_text(calls, surface, text), shaper.items(text) if max(text) < "\ud800" else None]
            for text in needs_texts(name)
        ]
        shaper.close()
        return result

    return in_fonts(needs_fonts(), SYSTEM, ask)


def whole_scripts():
    """Fonts with all of Thai and Lao, with rules that do nothing for the texts, and with less than a script takes."""
    letters = {
        name: "".join(chr(code) for code in range(start, start + 0x60) if unicodedata.category(chr(code)) != "Cn")
        for name, start in (("thai", 0xE00), ("lao", 0xE80))
    }
    for name, tag in (("thai", "thai"), ("lao", "lao ")):
        glyphs = with_characters(letters[name] + "1.\u25cc\u200b\u200c\u200d")
        marks = " ".join(key for key, (code, *_) in glyphs.items() if code and unicodedata.category(chr(code)) == "Mn")
        classes = f"table GDEF {{ GlyphClassDef [A],,[{marks}],; }} GDEF;"
        system = f"languagesystem {tag} dflt;\n"
        yield name, glyphs, system + RULES + PLACES + classes
        yield f"{name}: substitutions", glyphs, system + RULES
        yield f"{name}: no features", glyphs, system + RULES + PLACES, {"hollow": True}
        nikhahit = "u0E4D" if name == "thai" else "u0ECD"
        few = {key: value for key, value in glyphs.items() if key not in (nikhahit, "u25CC")}
        yield f"{name}: few", few, system + RULES + PLACES


def whole_texts(name):
    """Each character alone and beside others, marks in all orders, and texts by chance."""
    thai = "\u0e01\u0e34\u0e38\u0e48\u0e4d\u0e32\u0e33\u0e40"
    start = 0xE00 if name.startswith("thai") else 0xE80
    alphabet = "".join(chr(ord(character) - 0xE00 + start) for character in thai)
    letter, tone = alphabet[0], alphabet[3]
    every = [chr(code) for code in range(start, start + 0x60) if unicodedata.category(chr(code)) != "Cn"]
    found = [text for one in every for text in (one, letter + one, letter + one + tone, "A" + one, one + letter)]
    found += ["".join(text) for length in (2, 3) for text in product(alphabet, repeat=length)]
    chance = random.Random(491)
    more = alphabet * 3 + every[0] + chr(start + 0x51) + "A1. \u25cc\u200b\u200c\u200d"
    found += ["".join(chance.choices(more, k=chance.randint(3, 8))) for _ in range(300)]
    return list(dict.fromkeys(found))


def hangul_fonts():
    glyphs = with_characters("\uac00\ub098\u1100\u1161\u11a8\u05d0\u0e01\u4e00\u3042" + "123().,-/%")
    yield "hangul", glyphs, ""
    yield "hangul: rules", glyphs, "languagesystem hang dflt;\n" + RULES + PLACES


def hangul_texts():
    signs = ("", " ", "  ", "(", ")", "-", ".", ",", "%", " (", ") ", ", ", " - ", " .", "((", "(-")
    sides = ("\uac00", "\uac00\ub098", "\u1100\u1161", "A", "12", "\u4e00", "\u05d0", "")
    found = [before + sign + after for before in sides for sign in signs for after in sides]
    found += ["\uac00(12)\ub098", "\uac00 (12) \ub098", "\uac00 1 \ub098", "\uac00.1.\ub098", "\uac00 \ub098 \uac00"]
    return [text for text in dict.fromkeys(found) if text]


# The start of each script of India's block, and what fonts call its older layout.
OLDER = {
    "dev2": (0x900, "deva"),
    "bng2": (0x980, "beng"),
    "gur2": (0xA00, "guru"),
    "gjr2": (0xA80, "gujr"),
    "ory2": (0xB00, "orya"),
    "tml2": (0xB80, "taml"),
    "tel2": (0xC00, "telu"),
    "knd2": (0xC80, "knda"),
    "mlm2": (0xD00, "mlym"),
}


def indian_font(tag, parts):
    """A font with a script of India, of ``parts``: characters, features, tables, and what they are changed to."""
    block, old = OLDER[tag]
    called = old if "older" in parts else tag
    names = {"ka": 0x15, "ya": 0x2F, "ra": 0x30, "aa": 0x3E, "virama": 0x4D}
    glyphs = {".notdef": BASIC[".notdef"]} | {
        name: (block + place if name in parts else None, 0 if name == "virama" else 500, (40, 0, 440, 600))
        for name, place in names.items()
    }
    for name, code in (("space", 0x20), ("A", 0x41), ("circle", 0x25CC), ("joiner", 0x200D), ("apart", 0x200C)):
        if name in parts:
            glyphs[name] = code, 400, (40, 0, 300, 300)
    glyphs |= {name: (None, 0, (-300, 700, -100, 900)) for name in ("reph", "below")}
    glyphs |= {name: (None, 300, (40, 0, 240, 300)) for name in ("half", "after")}
    rules = {
        "rphf": "sub ra virama by reph;",
        "half": "sub ka virama by half;",
        "blwf": "sub virama ra by below; sub ra ra by below;",
        "pstf": "sub virama ya by after;",
        "liga": "sub ya ya by after;",
        "kern": "pos ya ya -100;",
        "blwm": "pos ka ka -100;",
    }
    features = f"languagesystem DFLT dflt;\nlanguagesystem {called} dflt;\n"
    features += "".join(f"feature {name} {{ {rule} }} {name};\n" for name, rule in rules.items() if name in parts)
    for name, (feature, rule) in ONE_RULE.items():
        features += f"feature {feature} {{ {rule} }} {feature};\n" if name in parts else ""
    if "classes" in parts:
        features += "table GDEF { GlyphClassDef [ka ya ra],,[virama reph below],; } GDEF;"
    elif "other classes" in parts:
        features += "table GDEF { GlyphClassDef [ya],,,; } GDEF;"
    bits = {"unicode": 1 | 1 << 15 + list(OLDER).index(tag) if "block" in parts else 1, "pages": 1}
    return glyphs, features, bits


SUBSTITUTIONS, POSITIONS = ("rphf", "half", "blwf", "pstf", "liga"), ("kern", "blwm")
LETTERS_ALONE = ("ka", "ya", "ra", "aa", "virama", "space", "A", "circle", "joiner", "apart")
INDIAN = [*LETTERS_ALONE, "block", "classes", *SUBSTITUTIONS, *POSITIONS]
# Fonts that have one rule each, for letters and a virama in the orders of the newer and the older layouts.
ONE_RULE = {
    f"{feature}: {letters}": (feature, f"sub {letters} by {'reph' if ' ' in letters else 'after'};")
    for feature in [
        "rphf",
        "half",
        "blwf",
        "pstf",
        "pref",
        "akhn",
        "nukt",
        "rkrf",
        "vatu",
        "cjct",
        "pres",
        "abvs",
        "blws",
        "psts",
        "haln",
        "calt",
        "liga",
        "ccmp",
    ]
    for letters in ("ka virama", "ya virama", "ra virama", "virama ka", "virama ya", "virama ra", "ka ya", "virama")
}


# Signs, punctuation and pictures.
SIGN_SWEEP = [
    chr(code)
    for start, end in ((0xA0, 0x100), (0x2000, 0x2C00), (0x3000, 0x3040), (0x3200, 0x3400), (0x1F000, 0x1FB00))
    for code in range(start, end)
    if unicodedata.category(chr(code)) not in ("Cn", "Mn", "Me")
]


def swept(native, folder, characters):
    """The signs that Windows takes from another font than the one with all these characters, and from which."""
    path, taken = Path(folder) / f"swept {len(characters)}.ttf", []
    family = f"Pillow WMF Swept {len(characters)}"
    path.write_bytes(font_bytes(family, signs_font(characters), "", unicode=1, pages=1))
    with private_fonts([path]), INDIC["selected"](native, family, -1000) as (surface, _):
        calls = WESTERN["Calls"](*native, surface)
        for sign in SIGN_SWEEP:
            records = of_text(calls, surface, sign)
            others = [record[2] for record in records if isinstance(record[0], int)]
            if others:
                taken.append([sign, others[0]])
        return taken


class Kept:
    """Whether Windows draws a text in a font that has it, for fonts made one after the other."""

    def __init__(self, native, folder):
        self.native, self.folder, self.tried = native, folder, []

    def __call__(self, text, glyphs, features="", bits=None, note=None, hollow=False):
        family = f"Pillow WMF Kept {len(self.tried)}"
        path = Path(self.folder) / f"{len(self.tried)}.ttf"
        data = font_bytes(family, glyphs, features, **(bits or {"unicode": 1, "pages": 1}))
        path.write_bytes(without_features(data) if hollow else data)
        kept = None
        with private_fonts([path]), INDIC["selected"](self.native, family, -1000) as (surface, _):
            records = of_text(WESTERN["Calls"](*self.native, surface), surface, text)
            kept = not any(isinstance(record[0], int) for record in records)
        self.tried.append([note, text, kept])
        return kept


def fewest(kept, parts):
    """The parts that are left once none can be taken away any more, halves first and then single ones."""
    size = max(1, len(parts) // 2)
    while True:
        at = 0
        while at < len(parts):
            rest = parts[:at] + parts[at + size :]
            if kept(rest):
                parts = rest
            else:
                at += size
        if size == 1:
            return parts
        size //= 2


ORDINARY = [*range(ord("A"), ord("Z") + 1), *range(ord("a"), ord("z") + 1)]


def drawn_before(kept):
    """The least of the Devanagari font of ``indic_font.py``, which Windows has drawn its letters with."""
    from indic_font import BITS, FEATURES, FORMS, GLYPHS

    pieces = re.split(r"(?<=;\n)(?=feature )", FEATURES)
    named = {re.match(r"feature (\w+)", piece)[1]: piece for piece in pieces[1:]}
    characters = [name for name, (code, *_) in GLYPHS.items() if code]

    def of(parts):
        glyphs = {name: (code if name in parts else None, *rest) for name, (code, *rest) in (GLYPHS | FORMS).items()}
        features = pieces[0] + "".join(piece for name, piece in named.items() if name in parts)
        bits = BITS if "block" in parts else {"unicode": 1, "pages": 1}
        return kept("\u0915", glyphs, features, bits, note=["drawn before", sorted(parts)])

    parts = [*characters, *named, "block"]
    found = {f"without {part}": of([one for one in parts if one != part]) for part in parts if part != "ka"}
    return found | {"all": of(parts), "least": fewest(lambda some: "ka" in some and of(some), parts)}


def signs_font(characters):
    glyphs = {".notdef": BASIC[".notdef"]}
    for at, character in enumerate(dict.fromkeys(characters)):
        glyphs[f"u{ord(character):04X}"] = ord(character), 600 + at, (40, 0, 400, 300)
    return glyphs


def western_characters():
    found = "".join(map(chr, range(0x20, 0x7F)))
    found += "".join(bytes(range(128, 256)).decode(f"cp{page}", "ignore") for page in (437, 850, 1250, 1251, 1252))
    return "".join(dict.fromkeys(character for character in found if character.isprintable()))


def least():
    """The least that a font has to have, for the scripts of India and for symbols. What it prints is plain ASCII."""
    result = {}
    size = INDIC["WIDTH"], INDIC["HEIGHT"]
    with tempfile.TemporaryDirectory() as folder, reference_surface(*size) as native:
        kept = Kept(native, folder)
        for tag, (block, _) in OLDER.items():
            letter = chr(block + 0x15)

            def of(parts, tag=tag, text=letter, **more):
                return kept(text, *indian_font(tag, parts), note=[tag, sorted(parts)], **more)

            found = {"all": of(INDIAN), "older": of([*INDIAN, "older"])}
            for part in INDIAN:
                if part != "ka":
                    found[f"without {part}"] = of([one for one in INDIAN if one != part])
            if found["all"]:
                least = fewest(lambda parts, of=of: "ka" in parts and of(parts), INDIAN)
                found["least"] = least
                found["least, older"] = of([*least, "older"])
                for names in (SUBSTITUTIONS, POSITIONS):
                    bare = [part for part in least if part not in names]
                    for name in names:
                        found[f"least with {name}"] = of([*bare, name])
                other = [part for part in least if part != "classes"]
                found["least with other classes"] = of([*other, "other classes"])
            bare = ["ka", "ya", "ra", "virama", "classes", "kern"]
            found["nothing"], found["no features"] = of(bare), of([*bare, *SUBSTITUTIONS], hollow=True)
            for rule in ONE_RULE:
                found[rule], found[f"{rule}, older"] = of([*bare, rule]), of([*bare, rule, "older"])
            result[tag] = found
            print(tag, [name for name, answer in found.items() if not answer], flush=True)
        result["drawn before"] = drawn_before(kept)
        print(result["drawn before"], flush=True)

        def western(characters, sign=SYMBOLS[0]):
            return kept(sign, signs_font([*characters, *SYMBOLS]), note="".join(characters))

        everything, found = list(western_characters()), []
        starts = {"ascii": list(map(chr, range(0x20, 0x7F))), "letters": [*map(chr, ORDINARY)], "none": []}
        starts |= {
            f"cp{page}": [*starts["ascii"], *bytes(range(128, 256)).decode(f"cp{page}", "ignore")]
            for page in (437, 850, 1250, 1251, 1252)
        }
        result["signs in"] = {
            name: western([one for one in characters if one.isprintable()]) for name, characters in starts.items()
        }
        rest = everything
        while len(found) < 4 and western(rest):
            found.append("".join(fewest(western, rest)))
            rest = [character for character in rest if character not in found[-1]]
        result["signs"] = found
        result["swept"] = {}
        for name, characters in {
            "enough": found[0] if found else "",
            "too little": [one for one in everything if one not in "".join(found)],
        }.items():
            result["swept"][name] = swept(native, folder, [*characters, *SIGN_SWEEP])
        print({name: len(taken) for name, taken in result["swept"].items()}, ascii(found), flush=True)
        result["tried"] = kept.tried
    return result


def rules():
    """Thai, Lao and Hangul as they are laid out, and what fonts need."""

    def ask(calls, surface, name, height):
        texts, result = hangul_texts() if name.startswith("hangul") else whole_texts(name), []
        shaper = INDIC["Uniscribe"](surface.dc)
        for text in texts:
            records = of_text(calls, surface, text)
            own = not any(isinstance(record[0], int) for record in records)
            if height == -50:
                result.append([text, calls.some(text) if own else None])
                continue
            # Narrower and wider than the letters.
            steps = [[start + 10 * at for at in range(len(text))] for start in (300, 2000)]
            stepped = [of_text(calls, surface, text, widths) for widths in steps]
            result.append([text, records, stepped, shaper.items(text)])
        shaper.close()
        return result

    return in_fonts([*whole_scripts(), *hangul_fonts()], (), ask)


def joiner_fonts():
    return [font for font in whole_scripts() if font[0] in ("thai", "lao")]


def joiner_texts(name):
    """All short texts of a letter, marks, digits, signs and joiners, and longer ones by chance."""
    start = 0xE00 if name == "thai" else 0xE80
    alphabet = [*(chr(start + place) for place in (0x01, 0x34, 0x33, 0x51)), *"A1. \u200c\u200d"]
    found = ["".join(text) for length in (1, 2, 3) for text in product(alphabet, repeat=length)]
    chance = random.Random(490)
    weights = [2] * 8 + [5] * 2
    found += ["".join(chance.choices(alphabet, weights, k=chance.randint(4, 7))) for _ in range(1500)]
    return [text for text in dict.fromkeys(found) if not {"\u200c", "\u200d"}.isdisjoint(text)]


def joiners():
    """Joiners after digits, spaces and signs, beside Thai and Lao and alone."""

    def ask(calls, surface, name, height):
        texts = joiner_texts(name)
        if height == -50:
            return [[text, calls.some(text)] for text in texts]
        shaper = INDIC["Uniscribe"](surface.dc)
        result = [[text, of_text(calls, surface, text), shaper.items(text)] for text in texts]
        shaper.close()
        return result

    return in_fonts(joiner_fonts(), (), ask)


def squeezed_steps(text):
    """Advances narrower than the glyphs of ``hangul_fonts`` at an em of 50, whose ink stays apart in them."""
    return [22 + at % 4 for at in range(len(text))]


def squeezed():
    """The ink of Hangul beside signs in narrow advances."""

    def ask(calls, surface, name, height):
        if height != -50:
            return None
        return [
            [text, calls.ink(lambda text=text: calls.out(calls.dc, text, 0, squeezed_steps(text)))]
            for text in hangul_texts()
        ]

    return in_fonts(hangul_fonts(), (), ask)


# For each script the letters a, b and c and the mark m of the rules below, and the features that have these. The
# letters of a script of India make one syllable.
NESTED_SCRIPTS = {
    "latn": ("bcf\u0301", "ccmp", "mark"),
    "arab": ("\u0628\u062a\u062b\u064e", "ccmp", "mark"),
    "hebr": ("\u05d0\u05d1\u05d2\u05b8", "ccmp", "mark"),
    "thai": ("\u0e01\u0e02\u0e04\u0e48", "ccmp", "mark"),
    "lao ": ("\u0e81\u0e82\u0e84\u0ec8", "ccmp", "mark"),
    "dev2": ("\u0915\u094d\u0937\u0901", "pres", "abvm"),
    "khmr": ("\u1780\u17d2\u1781\u17c6", "pres", "abvm"),
}
# Lookups N that a contextual rule calls, and the rule.
NESTED_SUBSTITUTIONS = {
    "ligature behind one": ("lookup N { sub a b by X; } N;", "sub a' lookup N"),
    "ligature in the lookahead": ("lookup N { sub a b by X; } N;", "sub a' lookup N b"),
    "ligature behind the second": ("lookup N { sub b c by X; } N;", "sub a' b' lookup N"),
    "ligatures of three and two": ("lookup N { sub a b c by X; sub a b by Y; } N;", "sub a' lookup N b'"),
    "ligature inside": ("lookup N { sub a b by X; } N;", "sub a' lookup N b'"),
    "ligature over a mark": ("lookup N { lookupflag IgnoreMarks; sub a b by X; } N;", "sub a' lookup N m'"),
    "ligature with a mark inside": (
        "lookup N { sub a m b by X; } N;", "lookupflag IgnoreMarks; sub a' lookup N b'",
    ),
    "context behind": ("lookup S { sub a by X; } S; lookup N { sub a' lookup S b'; } N;", "sub a' lookup N"),
    "context before a lookahead": ("lookup S { sub a by X; } S; lookup N { sub a' lookup S b; } N;", "sub a' lookup N"),
    "context after a backtrack": ("lookup S { sub b by X; } S; lookup N { sub a b' lookup S; } N;", "sub b' lookup N"),
    "ligature of a grown rule": (
        "lookup G { sub a by a b; } G; lookup N { sub a b by X; } N;", "sub a' lookup G lookup N",
    ),
    "ligature behind a grown rule": (
        "lookup G { sub a by a b; } G; lookup N { sub a b b by X; } N;", "sub a' lookup G lookup N",
    ),
    "ligature behind a shrunk rule": (
        "lookup G { sub a b by Y; } G; lookup N { sub Y c by X; } N;", "sub a' lookup G lookup N b'",
    ),
}  # fmt: skip
CURSIVE = """
    pos cursive a <anchor 0 100> <anchor 500 300>;
    pos cursive b <anchor 0 150> <anchor 550 400>;
    pos cursive c <anchor 0 200> <anchor 600 500>;
"""
ON_LETTERS = "pos base [a b c] <anchor 300 500> mark @TOP;"
NESTED_POSITIONS = {
    "pair behind one": ("lookup N { pos a b 200; } N;", "pos a' lookup N"),
    "both of a pair behind one": ("lookup N { pos a <0 0 100 0> b <0 0 200 0>; } N;", "pos a' lookup N"),
    "classes behind one": ("lookup N { pos [a c] [b m] 200; } N;", "pos a' lookup N"),
    "pair in the lookahead": ("lookup N { pos a b 200; } N;", "pos a' lookup N b"),
    "pair behind the second": ("lookup N { pos b c 200; } N;", "pos a' b' lookup N"),
    "pair inside": ("lookup N { pos a b 200; } N;", "pos a' lookup N b'"),
    "pair over a mark": ("lookup N { lookupflag IgnoreMarks; pos a b 200; } N;", "pos a' lookup N m'"),
    "cursive to the next": (f"lookup N {{ lookupflag RightToLeft; {CURSIVE} }} N;", "pos a' lookup N"),
    "cursive to the next inside": (f"lookup N {{ lookupflag RightToLeft; {CURSIVE} }} N;", "pos a' lookup N b'"),
    "cursive to the one before": (f"lookup N {{ {CURSIVE} }} N;", "pos b' lookup N"),
    "cursive to the one before inside": (f"lookup N {{ {CURSIVE} }} N;", "pos a' b' lookup N"),
    "cursive to the one before after a backtrack": (f"lookup N {{ {CURSIVE} }} N;", "pos a b' lookup N"),
    "mark on the one before": (f"lookup N {{ {ON_LETTERS} }} N;", "pos m' lookup N"),
    "mark after a backtrack": (f"lookup N {{ {ON_LETTERS} }} N;", "pos a m' lookup N"),
    "mark inside": (f"lookup N {{ {ON_LETTERS} }} N;", "pos a' m' lookup N"),
    "mark on a mark": ("lookup N { pos mark m <anchor -200 900> mark @TOP; } N;", "pos m' lookup N"),
    "mark on a mark inside": ("lookup N { pos mark m <anchor -200 900> mark @TOP; } N;", "pos m' m' lookup N"),
    "context behind": ("lookup S { pos a 200; } S; lookup N { pos a' lookup S b'; } N;", "pos a' lookup N"),
    "context before a lookahead": ("lookup S { pos a 200; } S; lookup N { pos a' lookup S b; } N;", "pos a' lookup N"),
    "context after a backtrack": ("lookup S { pos b 200; } S; lookup N { pos a b' lookup S; } N;", "pos b' lookup N"),
}
NESTED_TEXTS = [
    "a",
    "ab",
    "abc",
    "aab",
    "abab",
    "ba",
    "bc",
    "am",
    "amb",
    "ambc",
    "abm",
    "amm",
    "ammb",
    "bm",
    "abmc",
    "acb",
]


def nested_fonts(substitutions=NESTED_SUBSTITUTIONS, positions=NESTED_POSITIONS):
    """A font for each script and rule that calls another, with a name like ``latn, GSUB, ligature inside``."""
    for tag, (letters, substitutes, places) in NESTED_SCRIPTS.items():
        glyphs = dict(BASIC) | {
            name: (ord(letter), 600 + 40 * at, (40, 0, 300 + 40 * at, 300 + 50 * at))
            for at, (name, letter) in enumerate(zip("abc", letters[:3], strict=True))
        }
        glyphs |= {"m": (ord(letters[3]), 0, (-300, 700, -100, 760))}
        glyphs |= {name: (None, 900 + 50 * at, (40, 0, 700 + 50 * at, 600)) for at, name in enumerate("XY")}
        start = f"languagesystem DFLT dflt;\nlanguagesystem {tag} dflt;\nmarkClass m <anchor -200 700> @TOP;\n"
        end = "table GDEF { GlyphClassDef [a b c],[X Y],[m],; } GDEF;"
        # A script counts only in a font that has the other table for it, too.
        others = {
            "GSUB": f"feature {places} {{ pos A -1; }} {places};",
            "GPOS": f"feature {substitutes} {{ sub A by A; }} {substitutes};",
        }
        for table, feature, rules in (
            ("GSUB", substitutes, substitutions),
            ("GPOS", places, positions),
        ):
            for name, (lookups, rule) in rules.items():
                text = f"{start}{lookups}\nfeature {feature} {{ {rule}; }} {feature};\n{others[table]}\n{end}"
                yield f"{tag}, {table}, {name}", glyphs, text


# More rules that call others: contexts that name glyphs and classes, marks on ligatures, and single positions.
CALLED_SUBSTITUTIONS = {
    "ligature in contexts of glyphs": (
        "lookup N { sub a b by X; sub b c by Y; } N;",
        "sub a' lookup N a; sub a' lookup N b; sub b' lookup N c'; sub b' lookup N a; sub b' lookup N b",
    ),
    "ligature in plain contexts of glyphs": (
        "lookup N { sub a b by X; sub b c by Y; } N;",
        "sub a' lookup N; sub b' lookup N c'; sub b' lookup N a'; sub b' lookup N b'",
    ),
    "ligature in contexts of classes": (
        "lookup N { sub a b by X; sub b c by Y; } N;",
        "; ".join(
            f"sub [a b]' lookup N {' '.join(ahead)}"
            for count in (3, 2, 1)
            for ahead in product(("[a b]", "m", "c"), repeat=count)
        ),
    ),
    "ligature in plain contexts of classes": (
        "lookup N { sub a b by X; sub b c by Y; } N;",
        "; ".join(f"sub {before}[a b]' lookup N" for before in ("", "c' ", "m' ", "m' m' ", "m' c' ", "c' m' ", "c' c' ")),
    ),
}  # fmt: skip
CALLED_PAIRS = "lookup N { pos a b 200; pos b c 300; } N;"
CALLED_POSITIONS = {
    name: (lookups, rule.replace("sub ", "pos ")) for name, lookups, rule in (
        (name.replace("ligature", "pair"), CALLED_PAIRS, rule) for name, (_, rule) in CALLED_SUBSTITUTIONS.items()
    )
} | {
    "single": ("lookup N { pos a 200; pos b 300; } N;", "pos a' lookup N"),
    "single at the end": ("lookup N { pos a 200; pos b 300; } N;", "pos a' b' lookup N"),
    "single over a mark": ("lookup N { pos a 200; pos b 300; } N;", "lookupflag IgnoreMarks; pos a' b' lookup N"),
    "mark on a ligature": (
        "lookup N { pos ligature X <anchor 200 500> mark @TOP ligComponent <anchor 600 550> mark @TOP; } N;",
        "pos m' lookup N",
    ),
    "mark on a ligature inside": (
        "lookup N { pos ligature X <anchor 200 500> mark @TOP ligComponent <anchor 600 550> mark @TOP; } N;",
        "pos X' m' lookup N",
    ),
    "mark at the letter": (f"lookup N {{ {ON_LETTERS} }} N;", "pos a' lookup N m'"),
}  # fmt: skip


def whole_indian(glyphs, text):
    """The glyphs and rules of a script of India with what Uniscribe and DirectWrite ask a font for, in which a is ka and
    b virama. As ka is glyph 0, GDI itself draws another font."""
    parts = [part for part in INDIAN if part not in ("classes", "half", "liga", *POSITIONS)]
    more, rules, bits = indian_font("dev2", parts)
    named = {"ka": "a", "virama": "b"}
    glyphs = {named.get(name, name): value for name, value in more.items() if name not in glyphs} | glyphs
    rules = re.sub(r"\b(ka|virama)\b", lambda found: named[found[0]], rules.split("dev2 dflt;\n")[1])
    glyphs = {name: glyphs[name] for name in glyphs if name not in named}
    return glyphs, text.replace("table GDEF", rules + "table GDEF").replace("[a b c]", "[a b c ya ra]"), bits


def called_fonts():
    """More fonts whose rules call others: with contexts of the plain kind for positions too, and for Devanagari."""
    for name, glyphs, text in nested_fonts():
        tag, table, _ = name.split(", ")
        if tag == "dev2":
            yield name, *whole_indian(glyphs, text)
        elif tag in ("latn", "arab") and table == "GPOS":
            yield f"{name}, plain", glyphs, text, {"plain_contexts": True}
    for name, glyphs, text in nested_fonts(CALLED_SUBSTITUTIONS, CALLED_POSITIONS):
        tag, _, rule = name.split(", ")
        if tag in ("latn", "arab"):
            if "mark on a ligature" in rule:
                text = text.replace("sub A by A;", "sub a b by X;")
            yield name, glyphs, text, {"plain_contexts": True}


def nested_texts(name):
    letters = dict(zip("abcm", NESTED_SCRIPTS[name[:4]][0], strict=True))
    return ["".join(map(letters.get, text)) for text in NESTED_TEXTS]


def nested(fonts=nested_fonts):
    """What rules that others call do beyond those, by Uniscribe and DirectWrite at an em of 1000, and as GDI draws it."""
    import emfplus_fonts

    def ask(calls, surface, name, height):
        texts = nested_texts(name)
        if height == -50:
            return [calls.some(text) for text in texts]
        shaper = INDIC["Uniscribe"](surface.dc)
        kept = [not any(isinstance(record[0], int) for record in of_text(calls, surface, text)) for text in texts]
        result = {"kept": all(kept), "uniscribe": [shaper.items(text) for text in texts]}
        shaper.close()
        return result

    result = in_fonts(fonts(), (), ask)
    with tempfile.TemporaryDirectory() as folder, emfplus_fonts.DirectWrite() as factory:
        analyzer = script("probe-windows-emfplus-indic.py")["Analyzer"](factory)
        for place, (name, glyphs, features, *more) in enumerate(fonts()):
            path = Path(folder) / f"{place}.ttf"
            described = {"unicode": 1, "pages": 1} | (more[0] if more else {})
            path.write_bytes(font_bytes(f"Pillow WMF Nested {place}", glyphs, features, **described))
            with analyzer.face(path) as face:
                result[name]["directwrite"] = [analyzer.shaped(face, text) for text in nested_texts(name)]
    return result


# Marks and what else one cluster has more than one glyph for.
MARK = "\u0301"
WESTERN_RULES = {
    "liga": "sub f i by other;",
    "kern": "pos A V -200; pos V A -300;",
    "mark": "pos base [A V f i] <anchor 300 500> mark @TOP;",
}
# Letters of scripts whose items stand beside those of Latin.
OF_OTHERS = "\u03b1\u0431\u0561\u10d0\u05d0\u05d1\u0e01\u0e02\u3042\u4e00\uac00"


def classed(glyphs, marks):
    """The GDEF table that tells marks from the others."""
    others = " ".join(name for name in glyphs if name not in (*marks, ".notdef"))
    return f"table GDEF {{ GlyphClassDef [{others}],,[{' '.join(marks)}],; }} GDEF;"


def chosen(alphabet, whole, longest, count, seed, weights=None):
    """All texts of an alphabet up to a length, and some by chance up to another."""
    found = ["".join(text) for length in range(1, whole + 1) for text in product(alphabet, repeat=length)]
    chance = random.Random(seed)
    found += ["".join(chance.choices(alphabet, weights, k=chance.randint(whole + 1, longest))) for _ in range(count)]
    return list(dict.fromkeys(found))


def lettered(characters):
    """Glyphs as those of ``with_characters``, in which Latin letters go by their own names."""
    named = {}
    for name, (code, *more) in with_characters(characters).items():
        letter = chr(code or 0)
        named[letter if letter.isascii() and letter.isalpha() else name] = (code, *more)
    return named


def marked_fonts():
    """Fonts with Latin letters and an accent, with rules for these or none."""
    glyphs = lettered("AVfi" + MARK + "-1,")
    wide = glyphs | {"u0301": (0x301, 250, (40, 700, 200, 760))}
    start = "markClass u0301 <anchor -200 700> @TOP;\n"
    rules = {tag: f"feature {tag} {{ {rule} }} {tag};\n" for tag, rule in WESTERN_RULES.items()}
    every, classes = "".join(rules.values()), classed(glyphs, ["u0301"])
    latin, default = "languagesystem latn dflt;\n", "languagesystem DFLT dflt;\n"
    yield "latin: rules", glyphs, latin + start + every + classes
    yield "latin: default", glyphs, default + start + every + classes
    yield "latin: places", glyphs, latin + start + rules["kern"] + rules["mark"] + classes
    yield "latin: none", glyphs, ""
    yield "latin: wide", wide, ""
    yield "latin: rules, wide", wide, latin + rules["liga"] + rules["kern"]
    beside = lettered("AV" + MARK + "-1" + OF_OTHERS)
    systems = "".join(f"languagesystem {tag} dflt;\n" for tag in ("latn", "grek", "cyrl"))
    kern = "feature kern { pos A V -200; pos V A -300; pos [A u03B1 u0431] [u03B1 u0431] -150; } kern;\n"
    yield "beside: none", beside, ""
    yield "beside: rules", beside, systems + "feature liga { sub A by A; } liga;\n" + kern


def marked_texts(name):
    if name.startswith("beside"):
        alphabet = [*"AV1 -", MARK, *OF_OTHERS]
        found = [one + MARK + other for one in alphabet for other in alphabet]
        return found + chosen(alphabet, 1, 6, 900, 490, [3, 2, 2, 5, 2, 9] + [1] * len(OF_OTHERS))
    found = chosen(["A", "V", MARK, " ", "1", "-"], 3, 7, 200, 491, [3, 3, 3, 2, 1, 1])
    return list(dict.fromkeys(found + chosen(["A", "V", "f", "i", MARK, " ", ","], 2, 7, 200, 492)))


def widened(calls, text):
    """The ink of a text as it is and with four sets of advances."""
    count = range(len(text))
    sets = {"wide": [60 + 3 * at for at in count], "narrow": [12 + at for at in count], "large": [90] * len(text)}
    inks = {
        name: calls.ink(lambda steps=steps: calls.out(calls.dc, text, 0, steps))
        for name, steps in sets.items()
        if name != "large" or len(text) < 4
    }
    return calls.some(text) | inks


def asked(texts, drawn=True):
    """Asks for the record and the items of the texts for each font, and their ink where that is its own."""

    def ask(calls, surface, name, height):
        if height == -50:
            return [[text, widened(calls, text)] for text in texts(name)] if drawn else None
        shaper = INDIC["Uniscribe"](surface.dc)
        result = [[text, of_text(calls, surface, text), shaper.items(text)] for text in texts(name)]
        shaper.close()
        return result

    return ask


def marked():
    """Items, glyphs and ink of texts with combining marks, and the items beside every such mark there is."""
    result = in_fonts(marked_fonts(), (), asked(marked_texts))
    ranges = ((0x300, 0x590), (0x1AB0, 0x1B00), (0x1DC0, 0x1E00), (0x20D0, 0x2100), (0x2DE0, 0x2E00), (0x3000, 0x3100))
    ranges += ((0x200B, 0x2070), (0xA640, 0xA6A0), (0xFE00, 0xFE30))
    marks = [
        chr(code)
        for ends in ranges
        for code in range(*ends)
        if unicodedata.category(chr(code)) in ("Mn", "Me", "Mc", "Cf")
    ]
    texts = [text for mark in marks for text in (mark, f"A{mark}A", f"\u0431{mark}\u0431", f"\u3042{mark}\u3042")]
    found = in_fonts([("every", with_characters("A\u0431\u3042"), "")], (), asked(lambda name: texts, drawn=False))
    return result | found


# What a rule makes of the letter a, the mark m or both a and b.
SEVERAL = {
    "nothing": "sub X by X;",
    "two": "sub a by X Y;",
    "three": "sub a by X Y X;",
    "letter and mark": "sub a by a m;",
    "mark and letter": "sub a by m X;",
    "a mark becomes two": "sub m by m Y;",
    "a pair becomes two": "sub a b by X; } {feature}; feature {feature} { sub X by X Y;",
}
SEVERAL_SCRIPTS = NESTED_SCRIPTS | {
    "mym2": ("\u1000\u1039\u1001\u1036", "pres", "abvm"),
    "sinh": ("\u0d9a\u0dca\u0d9b\u0d82", "pres", "abvm"),
    "java": ("\ua98f\ua9c0\ua990\ua981", "pres", "abvm"),
    "hang": ("\uac00\ub098\ub2e4\u302e", "ccmp", "mark"),
}
SEVERAL_TEXTS = ["a", "aa", "ab", "ba", "ac", "am", "amm", "ama", "abm", "aba", "bab", "a a", "a1", "aA", "cac"]


def several_fonts():
    """A font for each script and rule by which one letter has several glyphs."""
    for tag, (letters, substitutes, places) in SEVERAL_SCRIPTS.items():
        glyphs = dict(BASIC) | {
            name: (ord(letter), 600 + 40 * at, (40, 0, 300 + 40 * at, 300 + 50 * at))
            for at, (name, letter) in enumerate(zip("abc", letters[:3], strict=True))
        }
        glyphs |= {"one": (0x31, 500, (40, 0, 300, 650)), "m": (ord(letters[3]), 0, (-300, 700, -100, 760))}
        glyphs |= {name: (None, 700 + 50 * at, (40, 0, 500 + 50 * at, 600)) for at, name in enumerate("XY")}
        start = f"languagesystem DFLT dflt;\nlanguagesystem {tag} dflt;\n"
        end = f"feature {places} {{ pos A -1; }} {places};\n" + classed(glyphs, ["m"])
        for name, rule in SEVERAL.items():
            rule = rule.replace("{feature}", substitutes)
            yield f"{tag}, {name}", glyphs, f"{start}feature {substitutes} {{ {rule} }} {substitutes};\n{end}"


def several_texts(name):
    letters = dict(zip("abcm", SEVERAL_SCRIPTS[name[:4]][0], strict=True))
    return ["".join(letters.get(one, one) for one in text) for text in SEVERAL_TEXTS]


def several():
    """The glyphs and ink of letters that have more than one, with and without explicit advances."""
    return in_fonts(several_fonts(), (), asked(several_texts))


POINTS = "\u05b8\u05b7\u05bc"


def pointed_fonts():
    """Hebrew fonts whose rules place all points, some or none, and tell them from letters or not."""
    glyphs = with_characters("\u05d0\u05d1\u05e9A1" + POINTS)
    wide = glyphs | {"u05B7": (0x5B7, 200, (20, -200, 160, -100))}
    start, marks = "languagesystem hebr dflt;\n", [f"u{ord(point):04X}" for point in POINTS]
    rules = "feature liga { sub A by A; } liga;\n"
    letters = "pos base [u05D0 u05D1 u05E9] <anchor 300 0> mark @LOW;"
    some = f"markClass u05B8 <anchor -200 700> @LOW;\nfeature mark {{ {letters} }} mark;\n"
    every = f"markClass [u05B7 u05BC] <anchor -200 600> @LOW;\n{some}"
    yield "none", glyphs, ""
    yield "rules", glyphs, start + rules + classed(glyphs, marks)
    yield "rules, no classes", glyphs, start + rules
    yield "rules, qamats placed", glyphs, start + rules + some + classed(glyphs, marks)
    yield "rules, all placed", glyphs, start + rules + every + classed(glyphs, marks)
    yield "qamats placed", glyphs, start + some + classed(glyphs, marks)
    yield "rules, wide", wide, start + rules + classed(wide, marks)
    yield "rules, wide, no classes", wide, start + rules


def pointed():
    """Hebrew points without a width or place of their own, one after another and with explicit advances."""
    texts = chosen(["\u05d0", "\u05e9", *POINTS, " "], 3, 6, 150, 493)
    return in_fonts(pointed_fonts(), (), asked(lambda name: texts))


# Of Khmer: letters, the coeng, vowel signs before, around, above, below and after a letter, signs and joiners.
KHMER = [*"\u1780\u179a\u17a5\u17d2\u17c1\u17be\u17b7\u17bb\u17b6\u17c6\u17c7\u17c9\u17cc\u17d0\u200c\u200d"]


def stacked_font():
    """The characters of ``KHMER``, with a form below and a mark that is placed."""
    glyphs = with_characters([*KHMER, "\u25cc"])
    rules = "feature blwf { sub u17D2 u1780 by other; } blwf;\nfeature abvm { pos A -1; } abvm;\n"
    marks = [name for name, (code, *_) in glyphs.items() if code and unicodedata.category(chr(code)) == "Mn"]
    features = "languagesystem DFLT dflt;\nlanguagesystem khmr dflt;\n" + rules + classed(glyphs, marks)
    return glyphs, features


def stacked():
    """How DirectWrite divides Khmer into clusters."""
    import emfplus_fonts

    glyphs, features = stacked_font()
    texts = chosen(KHMER, 3, 7, 1500, 494)
    texts += [f"\u1780\u17d2{one}{other}" for one in KHMER for other in KHMER]
    with tempfile.TemporaryDirectory() as folder, emfplus_fonts.DirectWrite() as factory:
        analyzer = script("probe-windows-emfplus-indic.py")["Analyzer"](factory)
        path = Path(folder) / "khmer.ttf"
        path.write_bytes(font_bytes("Pillow WMF Khmer", glyphs, features, unicode=1, pages=1))
        with analyzer.face(path) as face:
            return [[text, analyzer.shaped(face, text)] for text in texts]


FIRST_LETTERS = {
    "hebr": ("\u05d0", "\u05d1", "\u05d2\u05d3\u05e9\u05ea\u05b8"),
    "thai": ("\u0e01", "\u0e02", "\u0e04\u0e07\u0e48"),
}


def first_fonts():
    """Fonts with some of the first letters of a script, and with rules for it or none."""
    rules = {
        "rules": RULES,
        "places": PLACES,
        "rules, places": RULES + PLACES,
        "points": None,
        "rules that do something": None,
        "": "",
    }
    for tag, (first, second, more) in FIRST_LETTERS.items():
        for letters in (first + second, first, second, ""):
            glyphs = with_characters(letters + more)
            names = [f"u{ord(letter):04X}" for letter in more]
            own = {
                "points": f"markClass {names[-1]} <anchor 0 0> @ONE;\n"
                f"feature mark {{ pos base {names[0]} <anchor 300 0> mark @ONE; }} mark;",
                "rules that do something": f"feature ccmp {{ sub {names[0]} by {names[1]}; }} ccmp;",
            }
            for name, rule in rules.items():
                rule = own.get(name, rule)
                system = f"languagesystem {tag} dflt;\n" if rule else ""
                has = "".join(f"{ord(letter):04X} " for letter in letters)
                yield f"{tag}, {has}{name}", glyphs, system + rule
                if name in ("rules", "rules, places"):
                    yield f"{tag}, {has}{name}, classes", glyphs, system + rule + classed(glyphs, names[-1:])


def first():
    """Which font draws a script in one without its first letters."""

    def ask(calls, surface, name, height):
        letters = FIRST_LETTERS[name[:4]]
        texts = [letters[0], letters[1], letters[2][0], letters[2][0] + letters[2][-1]]
        return [[text, of_text(calls, surface, text)] for text in texts] if height == -1000 else None

    return in_fonts(first_fonts(), (), ask)


def spaced():
    """Thai with joiners, spaces and digits in fonts without a full stop."""
    fonts = [(name, glyphs, rules, *more) for name, glyphs, rules, *more in whole_scripts() if name.startswith("thai")]
    fonts = [
        (name, {key: one for key, one in glyphs.items() if one[0] != 0x2E}, *more) for name, glyphs, *more in fonts
    ]
    fonts.append(("none", fonts[0][1], ""))
    texts = chosen([*"\u0e01\u0e48 1\u200c\u200d"], 3, 6, 500, 495)
    return in_fonts(fonts, (), asked(lambda name: texts))


# Signs of no script, a sign that some fonts draw as a picture, a raised digit and a wide one, signs that go with Latin,
# and letters and signs of others.
OF_NO_SCRIPT = "\u2026\u2014\u201c\u2605\u263a"
SIGNS = OF_NO_SCRIPT + "\u00b2\uff11\u2011\u20ac\u20aa\u2153\u30a2\u3042\u3001\u3005\u4e00\u05d0"
# How far each script's rules move every glyph but the last of an item.
MOVES = {"DFLT": 100, "latn": 200, "kana": 300, "hani": 400, "hebr": 500}


def sign_fonts():
    """Fonts with signs whose rules, for some scripts, tell by the widths of which script they are."""
    glyphs = lettered("AV1 ." + SIGNS)
    every = " ".join(name for name in glyphs if name != ".notdef")
    for tags in ((), ("DFLT",), ("latn",), ("DFLT", "latn"), tuple(MOVES)):
        moves = "".join(f"    script {tag}; pos [{every}] [{every}] {MOVES[tag]};\n" for tag in tags)
        systems = "".join(f"languagesystem {tag} dflt;\n" for tag in tags)
        rule = f"feature kern {{\n{moves}}} kern;\n" if tags else ""
        yield f"rules: {', '.join(tags)}", glyphs, systems + rule
    yield "letters", lettered("AV1 ."), ""


def signs():
    """Items and glyphs of signs beside letters, and the items beside every sign there is."""
    texts = chosen([*"AV1 .", *SIGNS], 2, 6, 900, 569, [4, 2, 2, 3, 2] + [1] * len(SIGNS))
    result = in_fonts(sign_fonts(), (), asked(lambda name: texts))
    ranges = (0xA1, 0x370), (0x2000, 0x2E80), (0x2E80, 0x3400), (0xA700, 0xA720), (0xFE10, 0xFE70), (0xFF00, 0xFFF0)
    kinds = [chr(code) for ends in ranges for code in range(*ends) if unicodedata.category(chr(code))[0] in "LNPS"]
    beside = [text for sign in kinds for text in (sign + other + sign for other in "A1\u2026\u3042\u4e00\u05d0")]
    # The other signs and digits of scripts, and the first and last letter of each kind in a row of 128.
    rows, others = {}, []
    for code in (*range(0x370, 0x2000), *range(0x3400, 0xD800), *range(0xF900, 0xFFF0), *range(0x10000, 0x40000)):
        kind = unicodedata.category(chr(code))
        if kind in ("Lo", "Lu", "Ll"):
            first = rows.setdefault((code >> 7, kind, unicodedata.name(chr(code), "").partition(" ")[0]), [code, code])
            first[1] = code
        elif kind[0] in "LNPS":
            others.append(code)
    others += {code for ends in rows.values() for code in ends}
    beside += [f"{chr(code)}{other}{chr(code)}" for code in sorted(others) for other in "A1\u2026"]
    marks = "\u0300", "\u05b0", "\u064b", "\u093e", "\u0e31", "\u0e4d", "\u17b6", "\u20dd", "\u3099"
    beside += [
        before + "\u25cc" + mark + after
        for before in ("", *"A1\u2026\u05d0\u0915")
        for mark in ("", *marks)
        for after in ("", *"A1\u2026\u05d0\u0915")
    ]

    def items(calls, surface, name, height):
        shaper = INDIC["Uniscribe"](surface.dc)
        result = [[text, [item[:2] for item in shaper.items(text)]] for text in beside] if height == -1000 else None
        shaper.close()
        return result

    return result | in_fonts([("every sign", with_characters("A"), "")], (), items)


LAYOUTS = {
    "layouts": layouts,
    "needs": needs,
    "rules": rules,
    "least": least,
    "joiners": joiners,
    "squeezed": squeezed,
    "nested": nested,
    "called": functools.partial(nested, called_fonts),
    "marked": marked,
    "several": several,
    "pointed": pointed,
    "stacked": stacked,
    "first": first,
    "spaced": spaced,
    "signs": signs,
}
PARTS = {"beyond": beyond, "digits": digits, "latin": latin, "ends": ends}


def part(name, output):
    if name in PARTS | LAYOUTS:
        return (PARTS | LAYOUTS)[name]()
    scaled = Scaled()
    recording = scaled.recording
    files = [*recording["FONTS"], *sorted((FOLDER.parent / "test/fonts").glob("bidi-*.fon"))]
    with private_fonts(files):
        if name == "records":
            return scaled.record()
        way, width, height = name.split(",")
        records = json.loads((output / "records.json").read_text())
        return scaled.run(way, (int(width), int(height)), records)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--part")
    parser.add_argument("--only", nargs="+", choices=LAYOUTS)
    options = parser.parse_args()
    output = options.output
    output.mkdir(parents=True, exist_ok=True)
    if options.part:
        (output / f"{options.part}.json").write_text(json.dumps(part(options.part, output)))
        return 0

    failed = []

    def ask(name):
        """A part's answers, from a process of its own."""
        done = subprocess.run([sys.executable, __file__, "--output", output, "--part", name], check=False)
        kept = output / f"{name}.json"
        if done.returncode or not kept.exists():
            failed.append(name)
            return None
        return json.loads(kept.read_text())

    def save(name, value):
        (output / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(value).encode(), 9, mtime=0))
        print(f"{name}: saved", flush=True)

    if not options.only:
        scaled = {"records": ask("records")}
        for size in CASES["SCALES"]:
            for way in WAYS:
                scaled[f"{way} {size[0]}"] = ask(f"{way},{size[0]},{size[1]}")
        save("scaled", scaled)
    for name in options.only or PARTS:
        save(name, ask(name))
    for kept in output.glob("*.json"):
        kept.unlink()
    if failed:
        print("Failed:", *failed, sep="\n  ")
    return bool(failed)


if __name__ == "__main__":
    raise SystemExit(main())
