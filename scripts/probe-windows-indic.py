"""Ask Uniscribe how it shapes the scripts of India and Sinhala in the fonts of ``indic_font.py`` and ``kerning_font.py``.

``shapes.json.gz`` has a list for each font of the names of its glyphs and of what ScriptItemize, ScriptShape and
ScriptPlace make of texts at an em of 1000 pixels, so in units of the font. For each text: the text, and for each item
the place of its first character, its script and level, and the glyphs, the clusters, the visual attributes, the
advances and the offsets of its glyphs, or the error of ScriptShape. The texts are all those of up to three characters
of a script's alphabet, longer ones at random, and every code point of the blocks beside a letter and a virama.

``ink.json.gz`` has what ExtTextOutW draws of random texts at an em of 50 pixels as column runs
``x0-x1:bottom-top``, as they stand and with explicit advances, and their extents. ``extents.json.gz`` has only the
widths of texts that Windows may draw in fonts of its own, for letters or a layout that the font lacks.
"""

import argparse
import ctypes
import gzip
import json
import random
import sys
import traceback
from contextlib import contextmanager
from ctypes import wintypes
from itertools import product
from pathlib import Path

import indic_font
import kerning_font
from windows_wmf_render import bind, check, private_fonts, reference_surface

ROOT = Path(__file__).resolve().parents[1]
WIDTH, HEIGHT, BASELINE, START = 480, 96, 70, 60
# Legacy classes of direction and merged neutral items, as the language pack asks for.
CONTROL = 0x1800000
COMMON = "A 3\u25cc\u200c\u200d\u0964"
# For each font its family, its glyphs and the alphabets of its scripts: a letter and the virama of each come first.
DEVANAGARI = "\u0915\u094d\u0924\u0930\u0937\u0905\u093c\u0902\u0903\u093e\u093f\u0941\u0947\u094b\u0967"
BENGALI = "\u0995\u09cd\u09a4\u09af\u09b0\u09b7\u0982\u09be\u09bf\u09c1\u09c7\u09cb\u09cc\u09d7"
TAMIL = "\u0b95\u0bcd\u0ba4\u0bb7\u0bbe\u0bbf\u0bc6\u0bc7\u0bca\u0bcc\u0bd7"
MALAYALAM = "\u0d15\u0d4d\u0d24\u0d28\u0d30\u0d3e\u0d3f\u0d41\u0d46\u0d4a\u0d7b"
GURMUKHI = "\u0a15\u0a4d\u0a2f\u0a30\u0a3f\u0a70\u0a71"
GUJARATI = "\u0a95\u0acd\u0aa4\u0ab0\u0ab7\u0abf"
ORIYA = "\u0b15\u0b4d\u0b2f\u0b30\u0b3e\u0b47\u0b48\u0b4b\u0b4c\u0b56\u0b57"
TELUGU = "\u0c15\u0c4d\u0c30\u0c37\u0c46\u0c48\u0c56"
KANNADA = "\u0c95\u0ccd\u0cb0\u0cb7\u0cbf\u0cc0\u0cc2\u0cc6\u0cca\u0ccb\u0cd5"
SINHALA = "\u0d9a\u0dca\u0dba\u0dbb\u0dc2\u0dcf\u0dd9\u0dda\u0ddc"


def fonts():
    """Each font's file, family, glyph names and alphabets."""
    old, _ = indic_font._turned(indic_font.GLYPHS | indic_font.FORMS, indic_font._older(indic_font.FEATURES))
    old_indic, _ = indic_font._turned(indic_font.INDIC_GLYPHS, indic_font._older(indic_font.INDIC_FEATURES))
    old_more, _ = indic_font._turned(indic_font.MORE_GLYPHS, indic_font._older(indic_font.MORE_FEATURES))
    forms, first = indic_font.GLYPHS | indic_font.FORMS, (DEVANAGARI,)
    three, five = (BENGALI, TAMIL, MALAYALAM), (GURMUKHI, GUJARATI, ORIYA, TELUGU, KANNADA)
    return (
        ("devanagari", indic_font.DEVANAGARI, forms, first),
        ("indic", indic_font.INDIC, indic_font.INDIC_GLYPHS, three),
        ("indic-more", indic_font.INDIC_MORE, indic_font.MORE_GLYPHS, five),
        ("old-devanagari", indic_font.OLD_DEVANAGARI, forms, first),
        ("both-devanagari", indic_font.BOTH_DEVANAGARI, old, first),
        ("old-indic", indic_font.OLD_INDIC, old | old_indic, (DEVANAGARI, *three)),
        ("old-indic-more", indic_font.OLD_INDIC_MORE, old_more, five),
        ("indic-positions", indic_font.INDIC_POSITIONS, indic_font.GLYPHS, first),
        ("indic-alternates", indic_font.INDIC_ALTERNATES, indic_font.GLYPHS, first),
        ("clusters", kerning_font.CLUSTERS, kerning_font._clusters()[0], (SINHALA,)),
        ("whole-clusters", kerning_font.WHOLE_CLUSTERS, kerning_font._clusters(whole=True)[0], (SINHALA,)),
        ("universal", kerning_font.UNIVERSAL, kerning_font.UNIVERSAL_GLYPHS, (SINHALA,)),
    )


def texts(alphabets):
    """What to ask of a font, without what would be missing from it."""
    found = {}
    for alphabet in alphabets:
        for length in (1, 2, 3):
            found.update(dict.fromkeys(map("".join, product(alphabet + COMMON, repeat=length))))
        chance = random.Random(490)
        weights = [5, 7, *(3 for _ in alphabet[2:]), *(1 for _ in COMMON)]
        for _ in range(3000):
            found["".join(chance.choices(alphabet + COMMON, weights, k=chance.randint(4, 10)))] = None
        for _ in range(100):
            found["\u202e" + "".join(chance.choices(alphabet + COMMON, weights, k=chance.randint(2, 6)))] = None
        # Every code point of the block, most of which the font has no glyph for.
        letter, virama = alphabet[:2]
        start = ord(letter) & ~0x7F
        extended = (*range(0x1CD0, 0x1D00), *range(0xA8E0, 0xA900), 0x964, 0x965) if start == 0x900 else ()
        extended += (0xA0, 0x2D, 0x34F, 0x301, 0x200B, 0x200E, 0x200F, 0x2060, 0xFEFF)
        for code in (*range(start, start + 0x80), *extended):
            one = chr(code)
            contexts = "{}", "{0}{1}", "{1}{0}", "{1}{2}{0}", "{1}{0}{1}", "{1}{2}{0}{2}{1}", "{1}{0}{0}", "{0}{2}{1}"
            found.update(dict.fromkeys(context.format(one, letter, virama) for context in contexts))
    if len(alphabets) > 1:
        chance = random.Random(491)
        for _ in range(1000):
            found["".join(chance.choices("".join(alphabets) + COMMON, k=chance.randint(3, 8)))] = None
    return list(found)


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
    rows = [data[4 * WIDTH * y : 4 * WIDTH * (y + 1)][::4] for y in range(HEIGHT)]
    runs = []
    for x, column in enumerate(zip(*rows, strict=True)):
        if min(column) == 255:
            continue
        dark = [y for y, value in enumerate(column) if value != 255]
        span = min(dark), max(dark)
        if runs and runs[-1][1] == x - 1 and runs[-1][2] == span:
            runs[-1][1] = x
        else:
            runs.append([x, x, span])
    return " ".join(f"{a}-{b}:{span[0]}-{span[1]}" for a, b, span in runs)


class Uniscribe:
    def __init__(self, dc):
        usp = ctypes.WinDLL("usp10", use_last_error=True)
        ptr, integer, hresult = ctypes.c_void_p, ctypes.c_int, ctypes.c_long
        text = ctypes.c_wchar_p
        self.dc = dc
        self.itemize = bind(usp, "ScriptItemize", hresult, text, integer, integer, ptr, ptr, ptr, ptr)
        self.shape = bind(usp, "ScriptShape", hresult, ptr, ptr, text, integer, integer, ptr, ptr, ptr, ptr, ptr)
        self.place = bind(usp, "ScriptPlace", hresult, ptr, ptr, ptr, integer, ptr, ptr, ptr, ptr, ptr)
        self.free = bind(usp, "ScriptFreeCache", hresult, ptr)
        self.cache = ptr()

    def items(self, text):
        integer = ctypes.c_int
        items, found = (ScriptItem * (len(text) + 2))(), integer()
        control, state = wintypes.DWORD(CONTROL), ctypes.c_ushort(0)
        status = self.itemize(
            text,
            len(text),
            len(text) + 1,
            ctypes.byref(control),
            ctypes.byref(state),
            items,
            ctypes.byref(found),
        )
        if status:
            return f"ScriptItemize {status & 0xFFFFFFFF:#x}"
        result = []
        for index in range(found.value):
            start, stop = items[index].position, items[index + 1].position
            part = text[start:stop]
            size = 3 * len(part) + 16
            glyphs, clusters = (ctypes.c_ushort * size)(), (ctypes.c_ushort * len(part))()
            visual, produced = (ctypes.c_ushort * size)(), integer()
            analysis = ctypes.c_uint32(items[index].analysis | items[index].state << 16)
            item = [start, analysis.value & 0x3FF, analysis.value >> 16 & 0x1F]
            status = self.shape(
                self.dc,
                ctypes.byref(self.cache),
                part,
                len(part),
                size,
                ctypes.byref(analysis),
                glyphs,
                clusters,
                visual,
                ctypes.byref(produced),
            )
            if status:
                result.append([*item, f"ScriptShape {status & 0xFFFFFFFF:#x}"])
                continue
            count = produced.value
            advances, offsets, abc = (integer * count)(), (GlyphOffset * count)(), ABC()
            status = self.place(
                self.dc,
                ctypes.byref(self.cache),
                glyphs,
                count,
                visual,
                ctypes.byref(analysis),
                advances,
                offsets,
                ctypes.byref(abc),
            )
            moved = [[offset.du, offset.dv] for offset in offsets]
            placed = [list(advances), moved] if not status else [f"ScriptPlace {status & 0xFFFFFFFF:#x}"]
            result.append(
                [*item, list(glyphs[:count]), list(clusters), [value & 0xFF for value in visual[:count]], *placed]
            )
        return result

    def close(self):
        self.free(ctypes.byref(self.cache))


class Surface:
    """A DC with a font."""

    def __init__(self, gdi, dc, bits, family, height):
        ptr, integer = ctypes.c_void_p, ctypes.c_int
        self.dc, self.bits, self.family = dc, bits, family
        create = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
        self.select = bind(gdi, "SelectObject", ptr, ptr, ptr)
        self.delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
        face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
        text = ctypes.c_wchar_p
        self.text_out = bind(
            gdi, "ExtTextOutW", wintypes.BOOL, ptr, integer, integer, wintypes.UINT, ptr, text, wintypes.UINT, ptr
        )
        self.extent = bind(gdi, "GetTextExtentPoint32W", wintypes.BOOL, ptr, text, integer, ptr)
        self.justify = bind(gdi, "SetTextJustification", wintypes.BOOL, ptr, integer, integer)
        bind(gdi, "SetTextAlign", wintypes.UINT, ptr, wintypes.UINT)(dc, 24)
        bind(gdi, "SetBkMode", integer, ptr, integer)(dc, 1)
        font = LogFont(height=height, weight=400, charset=1, quality=3, face=family)
        self.font = check(create(ctypes.byref(font)), "font")
        self.previous = self.select(dc, self.font)
        name = ctypes.create_unicode_buffer(64)
        face(dc, 64, name)
        if name.value != family:
            raise RuntimeError(f"Windows takes {name.value!r} for {family!r}")

    def width(self, text):
        size = wintypes.SIZE()
        check(self.extent(self.dc, text, len(text), ctypes.byref(size)), "GetTextExtentPoint32W")
        return size.cx

    def drawn(self, text, advances=None, extra=0):
        ctypes.memset(self.bits, 255, WIDTH * HEIGHT * 4)
        steps = (ctypes.c_int * len(advances))(*advances) if advances else None
        self.justify(self.dc, extra, text.count(" ") if extra else 0)
        check(self.text_out(self.dc, START, BASELINE, 0, None, text, len(text), steps), "ExtTextOutW")
        self.justify(self.dc, 0, 0)
        return ink(self.bits)

    def close(self):
        self.select(self.dc, self.previous)
        self.delete(self.font)


def inks(surface, uniscribe, alphabets):
    """What random texts of an alphabet draw as they stand, with explicit advances and with wider spaces."""
    result, chance = [], random.Random(492)
    for alphabet in alphabets:
        weights = [5, 7, *(3 for _ in alphabet[2:]), *(1 for _ in COMMON)]
        for number in range(200):
            text = "".join(chance.choices(alphabet + COMMON, weights, k=chance.randint(2, 8)))
            # What the font lacks would have the pixels of a font of Windows' own.
            if any(isinstance(item[3], str) or 0 in item[3] for item in uniscribe.items(text)):
                continue
            advances = [chance.randint(15, 45) for _ in text]
            extra = 7 * text.count(" ") + 1 if number % 3 == 0 and " " in text else 0
            row = [text, surface.width(text), surface.drawn(text), advances, surface.drawn(text, advances)]
            result.append(row + ([extra, surface.drawn(text, None, extra)] if extra else []))
    return result


def extents(surface, alphabet):
    """The widths of texts, some of whose letters or whose layout a font may lack."""
    found = ["".join(parts) for length in (1, 2, 3) for parts in product(alphabet, repeat=length)]
    return [[text, surface.width(text)] for text in found]


def save(path, value):
    data = json.dumps(value, separators=(",", ":")).encode()
    path.write_bytes(gzip.compress(data, 9, mtime=0))
    print(f"{path.name}: {len(data)} bytes", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    shapes, drawn, widths = {}, {}, {}
    rows = [*fonts(), ("indic-features", indic_font.INDIC_FEATURES_FAMILY, None, ())]
    plain = "\u0915\u0930\u094d\u093f\u0947\u0916 A3"
    others = (
        ("plain-scripts", indic_font.PLAIN_SCRIPTS, plain),
        ("plain-scripts", indic_font.PLAIN_SCRIPTS, "\u0995\u09b0\u09cd\u09bf\u09cb\u0996 A"),
        ("plain-scripts", indic_font.PLAIN_SCRIPTS, "\u0b95\u0bcd\u0bc6\u0bca\u0b99 A"),
        ("devanagari", indic_font.DEVANAGARI, plain + "\u0948\u0946\u0901"),
        ("devanagari", indic_font.DEVANAGARI, "\u0915\u094d\u0967\u0964\u25cc\u200d 3A"),
        ("old-devanagari", indic_font.OLD_DEVANAGARI, plain),
        ("indic-positions", indic_font.INDIC_POSITIONS, plain),
        ("indic-alternates", indic_font.INDIC_ALTERNATES, plain),
        ("conjuncts", kerning_font.CONJUNCTS, "\u0d9a\u0dbb\u0dca\u0dd9\u0dda A\u200d"),
        ("syllabics", kerning_font.SYLLABICS, "\u0af0\u0af1\u0b70\u0b71\u0cf1 A"),
    )
    names = dict.fromkeys(f"{name}.ttf" for name, *_ in (*rows, *others))
    files = [ROOT / "test/fonts" / name for name in names]
    with private_fonts(files), reference_surface(WIDTH, HEIGHT) as native:
        for name, family, glyphs, alphabets in rows:
            with selected(native, family, -1000) as (surface, uniscribe):
                asked = texts(alphabets) if alphabets else staged()
                shapes[name] = [list(glyphs or ()), [[text, uniscribe.items(text)] for text in asked]]
                print(f"{name}: {len(asked)} texts", flush=True)
        for name, family, alphabet in others:
            with selected(native, family, -1000) as (surface, uniscribe):
                shapes[f"{name} {alphabet}"] = [[], [[text, uniscribe.items(text)] for text in alphabet]]
        save(output / "shapes.json.gz", shapes)
        for name, family, alphabet in others:
            with selected(native, family, -1000) as (surface, uniscribe):
                widths[f"{name} {alphabet}"] = extents(surface, alphabet)
        save(output / "extents.json.gz", widths)
        for name, family, _, alphabets in rows:
            if name in ("indic-positions", "indic-alternates"):
                continue  # Windows draws them in a font of its own.
            with selected(native, family, -50) as (surface, uniscribe):
                drawn[name] = inks(surface, uniscribe, alphabets)
                print(f"{name}: {len(drawn[name])} texts drawn", flush=True)
        save(output / "ink.json.gz", drawn)


@contextmanager
def selected(native, family, height):
    """A font in a DC, and Uniscribe with it. What goes wrong with one font does not take the others' answers along."""
    surface, uniscribe = Surface(*native, family, height), Uniscribe(native[1])
    try:
        yield surface, uniscribe
    except Exception:
        traceback.print_exc(file=sys.stdout)
    finally:
        uniscribe.close()
        surface.close()


def staged():
    """Letters that only one feature changes: alone, before and after a virama, between two and after a vowel sign."""
    contexts = "{0}", "{0}{2}{1}", "{1}{2}{0}", "{0}{2}", "{1}{2}{0}{2}{1}", "{1}{0}", "{0}{2}\u200d", "{1}{2}\u200d{0}"
    result = []
    for start, letter, virama in (
        (0x900, "\u0915", "\u094d"),
        (0x980, "\u0995", "\u09cd"),
        (0xD80, "\u0d9a", "\u0dca"),
    ):
        for code in range(start, start + 0x80):
            result += [context.format(chr(code), letter, virama) for context in contexts]
    return result


if __name__ == "__main__":
    main()
