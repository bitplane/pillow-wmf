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
"""

import argparse
import ctypes
import functools
import gzip
import json
import runpy
import struct
import subprocess
import sys
import tempfile
import unicodedata
from ctypes import wintypes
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
    """What ``ask`` finds with (calls, surface, name) for each font that is made and each family that Windows has."""
    result = {}
    with tempfile.TemporaryDirectory() as folder:
        names = {}
        for place, (name, glyphs, features) in enumerate(made):
            names[name] = f"Pillow WMF Beside {place}"
            data = font_bytes(names[name], glyphs, features, unicode=1, pages=1)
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


def of_text(calls, surface, text):
    """The extents of a text, and what a metafile holds of it."""
    dc = check(calls.create_emf(calls.dc, None, ctypes.byref(calls.frame()), None), "CreateEnhMetaFileW")
    calls.select(dc, surface.font)
    calls.align(dc, 24)
    data = text.encode("utf-16-le", "surrogatepass")
    units = (ctypes.c_ushort * (len(data) // 2)).from_buffer_copy(data)
    calls.text_out(dc, INDIC["START"], INDIC["BASELINE"], 0, None, units, len(units), None)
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


PARTS = {"beyond": beyond, "digits": digits, "latin": latin, "ends": ends}


def part(name, output):
    if name in PARTS:
        return PARTS[name]()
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

    scaled = {"records": ask("records")}
    for size in CASES["SCALES"]:
        for way in WAYS:
            scaled[f"{way} {size[0]}"] = ask(f"{way},{size[0]},{size[1]}")
    save("scaled", scaled)
    for name in PARTS:
        save(name, ask(name))
    for kept in output.glob("*.json"):
        kept.unlink()
    if failed:
        print("Failed:", *failed, sep="\n  ")
    return bool(failed)


if __name__ == "__main__":
    raise SystemExit(main())
