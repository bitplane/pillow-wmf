"""Ask GDI whether it applies a font's rules to Latin letters, and on what that depends.

Each lowercase letter of the fonts is changed by one feature, to a glyph that is wider and higher, and a few pairs
become ligatures or move. The fonts, which differ in the scripts that have these rules and in the tables, are made
here and not kept. ``western.json.gz`` has the widths of texts, what the text calls draw of them, and what metafiles
that Windows recorded hold and draw, also with other options in their records.
"""

import argparse
import ctypes
import runpy
import struct
import tempfile
from ctypes import wintypes
from pathlib import Path

from kerning_font import font_bytes
from windows_wmf_render import bind, check, private_fonts, reference_surface

INDIC = runpy.run_path(str(Path(__file__).with_name("probe-windows-indic.py")))
WIDTH, HEIGHT, START, BASELINE = (INDIC[name] for name in ("WIDTH", "HEIGHT", "START", "BASELINE"))
# The feature of each letter from a on. The font has nothing for q.
# fmt: off
FEATURES = (
    "ccmp", "locl", "rlig", "liga", "clig", "calt", "rclt", "dlig", "hlig", "salt", "rvrn", "isol", "init", "medi",
    "fina", "smcp", None, "ss01", "frac", "pres", "abvs", "psts", "haln", "nukt", "cv01", "zero",
)
# fmt: on
LIGATURES = {
    ("A", "B"): "liga",
    ("C", "D"): "ccmp",
    ("E", "F"): "calt",
    ("one", "two"): "liga",
    ("G", "G", "H"): "liga",
}
OTHERS = {"hebrew": 0x5D0, "arabic": 0x628, "thai": 0xE01, "greek": 0x3B1, "cyrillic": 0x430, "han": 0x4E00}


def glyphs():
    found = {
        ".notdef": (None, 500, (50, 0, 400, 500)),
        "space": (0x20, 300, None),
        "acute": (0x301, 0, (-300, 640, -100, 760)),
        "eacute": (0xE9, 520, (40, 0, 480, 280)),
        "period": (0x2E, 240, (40, 0, 200, 60)),
        "hyphen": (0x2D, 300, (40, 160, 260, 220)),
    }
    names = [*(chr(code) for code in range(0x61, 0x7B)), *"ABCDEFGHKV"]
    codes = dict(zip(names, map(ord, names), strict=True)) | {"one": 0x31, "two": 0x32, "three": 0x33} | OTHERS
    for place, (name, code) in enumerate(codes.items()):
        found[name] = code, 400 + 10 * place, (40, 0, 340 + 10 * place, 200)
    for place, feature in enumerate(FEATURES):
        if feature:
            letter = chr(0x61 + place)
            found[f"{letter}.new"] = None, 700 + 10 * place, (40, 0, 640 + 10 * place, 600)
    for place, parts in enumerate(LIGATURES):
        found["_".join(parts)] = None, 1000 + 10 * place, (40, 0, 940 + 10 * place, 500)
    return found


def rules(systems, only=None, kerning=True, marks=True, substitutions=True, scripts=None):
    """Feature code for some scripts and languages, or for ``scripts`` alone within them."""
    lines = [f"languagesystem {system};" for system in systems]
    within = "".join(f"script {script};" for script in scripts) if scripts else ""
    if marks:
        lines.append("markClass acute <anchor -200 600> @ABOVE;")
    found = {
        feature: [f"sub {chr(0x61 + at)} by {chr(0x61 + at)}.new;"] for at, feature in enumerate(FEATURES) if feature
    }
    for parts, feature in LIGATURES.items():
        found[feature].append(f"sub {' '.join(parts)} by {'_'.join(parts)};")
    if substitutions:
        lines += [
            f"feature {name} {{ {within} {' '.join(rule)} }} {name};"
            for name, rule in found.items()
            if name in (only or found)
        ]
    if kerning:
        lines.append(f"feature kern {{ {within} pos K V -200; }} kern;")
    if marks:
        lines.append(f"feature mark {{ {within} pos base [q e.new A eacute] <anchor 200 300> mark @ABOVE; }} mark;")
    return "\n".join(lines) + "\n"


BOTH = ("DFLT dflt", "latn dflt")
VARIANTS = {
    "both": rules(BOTH),
    "default": rules(BOTH[:1]),
    "latin": rules(BOTH[1:]),
    "language": rules(("latn TRK ",)),
    "cyrillic": rules(("cyrl dflt",)),
    "hebrew and latin": rules((*BOTH, "hebr dflt")),
    "arabic and latin": rules((*BOTH, "arab dflt")),
    "nothing": "",
    "substitutions": rules(BOTH, kerning=False, marks=False),
    "positions": rules(BOTH, substitutions=False),
    "ligatures": rules(BOTH, ("liga",), kerning=False, marks=False),
    "composition": rules(BOTH, ("ccmp",), kerning=False, marks=False),
    "contexts": rules(BOTH, ("calt",), kerning=False, marks=False),
    "discretionary": rules(BOTH, ("dlig", "salt", "smcp"), kerning=False, marks=False),
    "kerning": rules(BOTH, substitutions=False, marks=False),
    "marks": rules(BOTH, substitutions=False, kerning=False),
}
OPTIONS = {
    "opaque": 0x2,
    "clipped": 0x4,
    "glyph index": 0x10,
    "right to left": 0x80,
    "numerals local": 0x400,
    "numerals latin": 0x800,
    "ignore language": 0x1000,
    "reverse index": 0x10000,
}


def texts():
    letters = [chr(code) for code in range(0x61, 0x7B)]
    found = letters + [f"q{letter}q" for letter in letters]
    found += ["AB", "CD", "EF", "GGH", "GG", "KV", "12", "3", "123", "q\u0301", "A\u0301B", "\xe9", "d\u0301", "\u0301"]
    found += [
        "A B",
        "ABAB",
        "AB AB",
        "AB.",
        "-AB",
        "A-B",
        "A\u200dB",
        "A\u200cB",
        "A\xadB",
        "qABq",
        "abcdefghijklm",
        "nopqrstuvwxyz",
    ]
    found += [text + chr(code) for code in OTHERS.values() for text in ("d", "AB", "KV", "AB ")]
    found += [chr(code) + text for code in OTHERS.values() for text in ("d", "AB", "KV")]
    return found + ["\u202dAB", "\u202eAB", "\u200eAB", "AB\u200f", "\tAB", "AB\r\n"]


class Calls:
    """The ways to draw a text in a DC, and to have metafiles of it."""

    def __init__(self, gdi, dc, bits, surface):
        self.dc, self.bits, self.surface = dc, bits, surface
        ptr, integer, uint, bool_ = ctypes.c_void_p, ctypes.c_int, wintypes.UINT, wintypes.BOOL
        text, ansi = ctypes.c_wchar_p, ctypes.c_char_p

        def api(name, result, *args, library=gdi):
            return bind(library, name, result, *args)

        user = ctypes.WinDLL("user32", use_last_error=True)
        self.text_out = api("ExtTextOutW", bool_, ptr, integer, integer, uint, ptr, ptr, uint, ptr)
        self.ansi_out = api("ExtTextOutA", bool_, ptr, integer, integer, uint, ptr, ansi, uint, ptr)
        self.simple = api("TextOutW", bool_, ptr, integer, integer, text, integer)
        self.simple_ansi = api("TextOutA", bool_, ptr, integer, integer, ansi, integer)
        self.indices = api("GetGlyphIndicesW", wintypes.DWORD, ptr, text, integer, ptr, wintypes.DWORD)
        self.extra = api("SetTextCharacterExtra", integer, ptr, integer)
        self.justify = api("SetTextJustification", bool_, ptr, integer, integer)
        self.align = api("SetTextAlign", uint, ptr, uint)
        self.move = api("MoveToEx", bool_, ptr, integer, integer, ptr)
        self.mode = api("SetGraphicsMode", integer, ptr, integer)
        self.draw_text = api("DrawTextW", integer, ptr, text, integer, ptr, uint, library=user)
        self.tabbed = api(
            "TabbedTextOutW", ctypes.c_long, ptr, integer, integer, text, integer, integer, ptr, integer, library=user
        )
        self.partial = api("GetTextExtentExPointW", bool_, ptr, text, integer, integer, ptr, ptr, ptr)
        self.select = api("SelectObject", ptr, ptr, ptr)
        self.background = api("SetBkMode", integer, ptr, integer)
        self.capability = api("GetDeviceCaps", integer, ptr, integer)
        self.create_emf = api("CreateEnhMetaFileW", ptr, ptr, text, ptr, text)
        self.close_emf = api("CloseEnhMetaFile", ptr, ptr)
        self.emf_bits = api("GetEnhMetaFileBits", uint, ptr, uint, ptr)
        self.set_emf = api("SetEnhMetaFileBits", ptr, uint, ptr)
        self.play_emf = api("PlayEnhMetaFile", bool_, ptr, ptr, ptr)
        self.delete_emf = api("DeleteEnhMetaFile", bool_, ptr)
        self.create_wmf = api("CreateMetaFileW", ptr, text)
        self.close_wmf = api("CloseMetaFile", ptr, ptr)
        self.wmf_bits = api("GetMetaFileBitsEx", uint, ptr, uint, ptr)
        self.play_wmf = api("PlayMetaFile", bool_, ptr, ptr)
        self.delete_wmf = api("DeleteMetaFile", bool_, ptr)

    def ink(self, draw):
        ctypes.memset(self.bits, 255, WIDTH * HEIGHT * 4)
        result = draw()
        return INDIC["ink"](self.bits) if result else f"failed {ctypes.get_last_error()}"

    def out(self, dc, text, options=0, steps=None):
        data = ctypes.create_unicode_buffer(text)
        if options & 0x10:
            data = (ctypes.c_ushort * len(text))()
            self.indices(self.dc, text, len(text), data, 0)
        rectangle = wintypes.RECT(0, 0, WIDTH, HEIGHT)
        widths = (ctypes.c_int * len(steps))(*steps) if steps else None
        return self.text_out(dc, START, BASELINE, options, ctypes.byref(rectangle), data, len(text), widths)

    def partials(self, text):
        found = (ctypes.c_int * len(text))()
        self.partial(self.dc, text, len(text), 0, None, found, ctypes.byref(wintypes.SIZE()))
        return list(found)

    def some(self, text):
        return {
            "plain": self.ink(lambda: self.out(self.dc, text)),
            "advances": self.ink(lambda: self.out(self.dc, text, 0, [30 + at for at in range(len(text))])),
        }

    def every(self, text):
        dc, count = self.dc, len(text)
        steps = [30 + at for at in range(count)]
        result = self.some(text)
        for name, option in OPTIONS.items():
            result[name] = self.ink(lambda option=option: self.out(dc, text, option))
            result[f"{name}, advances"] = self.ink(lambda option=option: self.out(dc, text, option, steps))
        result["steps in both directions"] = self.ink(
            lambda: self.out(dc, text, 0x2000, [value for step in steps for value in (step, 0)])
        )
        result["TextOutW"] = self.ink(lambda: self.simple(dc, START, BASELINE, text, count))
        if max(text) < "\x7f":
            data = text.encode("ascii")
            result["TextOutA"] = self.ink(lambda: self.simple_ansi(dc, START, BASELINE, data, count))
            result["ExtTextOutA"] = self.ink(lambda: self.ansi_out(dc, START, BASELINE, 0, None, data, count, None))
        self.extra(dc, 3)
        result["character extra"] = self.ink(lambda: self.out(dc, text))
        self.extra(dc, 0)
        self.justify(dc, 12, 1)
        result["justification"] = self.ink(lambda: self.out(dc, text))
        self.justify(dc, 0, 0)
        for name, align in (
            ("right to left align", 0x100 | 24),
            ("current position", 1 | 24),
            ("top", 0),
            ("center", 6 | 24),
        ):
            self.align(dc, align)
            self.move(dc, START, BASELINE, None)
            result[name] = self.ink(lambda: self.out(dc, text))
        self.align(dc, 24)
        self.mode(dc, 2)
        result["advanced mode"] = self.ink(lambda: self.out(dc, text))
        self.mode(dc, 1)
        rectangle = wintypes.RECT(START, 10, WIDTH, HEIGHT)
        self.align(dc, 0)
        result["DrawTextW"] = self.ink(lambda: self.draw_text(dc, text, count, ctypes.byref(rectangle), 0x820))
        result["TabbedTextOutW"] = self.ink(lambda: self.tabbed(dc, START, 10, text, count, 0, None, 0) or True)
        self.align(dc, 24)
        return result

    def frame(self):
        """The frame that plays one to one in the DC."""
        width, height = (
            WIDTH * 100 * self.capability(self.dc, 4) // self.capability(self.dc, 8),
            HEIGHT * 100 * self.capability(self.dc, 6) // self.capability(self.dc, 10),
        )
        return wintypes.RECT(0, 0, width, height)

    def play(self, data):
        handle = check(self.set_emf(len(data), data), "SetEnhMetaFileBits")
        try:
            rectangle = wintypes.RECT(0, 0, WIDTH, HEIGHT)
            return self.ink(lambda: self.play_emf(self.dc, handle, ctypes.byref(rectangle)))
        finally:
            self.delete_emf(handle)

    def recorded(self, text, options=0, steps=None, simple=False):
        """What an EMF holds of a text, what it draws, and what it draws with other options."""
        dc = check(self.create_emf(self.dc, None, ctypes.byref(self.frame()), None), "CreateEnhMetaFileW")
        self.select(dc, self.surface.font)
        self.background(dc, 1)
        self.align(dc, 24)
        if simple:
            self.simple(dc, START, BASELINE, text, len(text))
        else:
            self.out(dc, text, options, steps)
        handle = check(self.close_emf(dc), "CloseEnhMetaFile")
        size = self.emf_bits(handle, 0, None)
        data = ctypes.create_string_buffer(size)
        self.emf_bits(handle, size, data)
        self.delete_emf(handle)
        data, at, records = data.raw, 0, []
        while at < len(data):
            kind, length = struct.unpack_from("<II", data, at)
            if kind in (83, 84, 108):
                records.append([kind, at, data[at : at + length].hex()])
            at += length
        played = {"as recorded": self.play(data)}
        for kind, at, _ in records:
            if kind == 83:
                continue
            place, kept = (at + 52, 0) if kind == 84 else (at + 20, 0x300)
            old = struct.unpack_from("<I", data, place)[0]
            for option in (0, 0x100, 0x1000, 0x400, 0x800, 0x80, 0x1100):
                if (option := option | old & kept) != old:
                    changed = bytearray(data)
                    struct.pack_into("<I", changed, place, option)
                    played[f"{option:#x}"] = self.play(bytes(changed))
        return [[kind, value] for kind, _, value in records], played

    def recorded_wmf(self, text, ansi, steps=None):
        dc = check(self.create_wmf(None), "CreateMetaFileW")
        self.select(dc, self.surface.font)
        self.background(dc, 1)
        self.align(dc, 24)
        data = text.encode("ascii")
        if ansi == "TextOutA":
            self.simple_ansi(dc, START, BASELINE, data, len(data))
        else:
            widths = (ctypes.c_int * len(steps))(*steps) if steps else None
            self.ansi_out(dc, START, BASELINE, 0, None, data, len(data), widths)
        handle = check(self.close_wmf(dc), "CloseMetaFile")
        size = self.wmf_bits(handle, 0, None)
        found = ctypes.create_string_buffer(size)
        self.wmf_bits(handle, size, found)
        drawn = self.ink(lambda: self.play_wmf(self.dc, handle))
        self.delete_wmf(handle)
        return found.raw.hex(), drawn


def observe(output):
    asked, result = texts(), {"glyphs": {name: value[:2] for name, value in glyphs().items()}, "widths": {}}
    result |= {"drawn": {}, "recorded": {}, "uniscribe": {}}
    with tempfile.TemporaryDirectory() as folder:
        families = {}
        for place, (name, features) in enumerate(VARIANTS.items()):
            families[name] = f"Pillow WMF Western {place}"
            (Path(folder) / f"{place}.ttf").write_bytes(
                font_bytes(families[name], glyphs(), features, unicode=1, pages=1)
            )
        with private_fonts(sorted(Path(folder).glob("*.ttf"))), reference_surface(WIDTH, HEIGHT) as native:
            for name, family in families.items():
                with INDIC["selected"](native, family, -1000) as (surface, uniscribe):
                    calls = Calls(*native, surface)
                    result["widths"][name] = [[text, surface.width(text), calls.partials(text)] for text in asked]
                    result["uniscribe"][name] = [[text, uniscribe.items(text)] for text in asked]
                with INDIC["selected"](native, family, -50) as (surface, _):
                    calls = Calls(*native, surface)
                    every = name in ("both", "nothing")
                    result["drawn"][name] = [[text, (calls.every if every else calls.some)(text)] for text in asked]
                    rows = result["recorded"][name] = {}
                    for text in ("d", "AB", "abcde", "KV", "q\u0301", "AB\u05d0", "\u05d0AB", "AB 12"):
                        steps = [30 + at for at in range(len(text))]
                        rows[text] = {
                            "ExtTextOutW": calls.recorded(text),
                            "advances": calls.recorded(text, 0, steps),
                            "TextOutW": calls.recorded(text, simple=True),
                            "ignore language": calls.recorded(text, 0x1000),
                        }
                        if max(text) < "\x7f":
                            rows[text]["WMF TextOutA"] = calls.recorded_wmf(text, "TextOutA")
                            rows[text]["WMF ExtTextOutA"] = calls.recorded_wmf(text, "ExtTextOutA")
                            rows[text]["WMF advances"] = calls.recorded_wmf(text, "ExtTextOutA", steps)
                print(f"{name}: drawn", flush=True)
    INDIC["save"](output / "western.json.gz", result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    observe(output)


if __name__ == "__main__":
    main()
