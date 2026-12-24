"""Texts of East Asia whose loose marks a made-up font lacks, and bitmap and vector fonts whose default is a letter.

The same as ``missing_accent_cases`` in every name that ``probe-windows-missing-accents.py`` uses. ``LINKED`` has the
bytes of a font to link to Windows' own, whose stand-in ``linked`` has no kana, as Windows' own has none either.
"""

from functools import cache

import missing_accent_cases as accents
from default_fallback_cases import raster_fnt, vector_fnt
from kerning_font import WHOLE_GLYPHS, font_bytes
from raster_font import barcode_glyphs, fnt_bytes, fon_bytes
from vector_font import DESCRIPTION

NAME, WINDOWS = "Pillow WMF Mark", accents.WINDOWS
LETTERS = {name: accents.LETTERS[name] for name in (".notdef", "space", "A", "B", "e")}
EASTERN = {
    "ka": (0x304B, 1000, (100, 0, 900, 800)),
    "ha": (0x306F, 960, (60, 0, 880, 760)),
    "kaka": (0x30AB, 920, (80, 0, 840, 720)),
    "han": (0x4E00, 1000, (40, 0, 960, 840)),
    "bo": (0x3105, 1000, (120, 0, 860, 680)),
    "gaa": (0xAC00, 980, (100, 0, 900, 640)),
}
READY = {
    "ga": (0x304C, 1000, (100, 200, 900, 800)),
    "pa": (0x3071, 960, (60, 200, 880, 760)),
    "gaga": (0x30AC, 920, (80, 200, 840, 720)),
}
VOICED = {"voiced": (0x3099, 0, (-200, 600, -40, 760))}
RULES = """languagesystem DFLT dflt; languagesystem kana dflt; languagesystem hani dflt;
feature liga { sub ka ka by ha; sub han han by bo; } liga;"""
# The font and its glyphs beyond ``LETTERS``, and its rules.
OUTLINES = {
    "Bare": ({}, ""),
    "Kana": (EASTERN, ""),
    "Kana Whole": (EASTERN | WHOLE_GLYPHS, ""),
    "Kana Ready": (EASTERN | READY, ""),
    "Kana Voiced": (EASTERN | VOICED, ""),
    "Kana Rules": (EASTERN, RULES),
}
# The default character of each, drawn for what the font lacks.
BITMAPS = {f"{NAME} Bitmap {name}": default for name, default in {"A": "A", "Space": " ", "Late": "D"}.items()}
VECTORS = {f"{NAME} Vector {name}": default for name, default in {"A": "A", "Bar": "|"}.items()}
OTHERS = accents.OTHERS | {
    "ka": (0x304B, 900, (60, 0, 800, 640)),
    "ha": (0x306F, 860, (40, 0, 760, 600)),
    "kaka": (0x30AB, 820, (60, 0, 740, 560)),
    "han": (0x4E00, 940, (40, 0, 900, 700)),
    "bo": (0x3105, 880, (80, 0, 760, 520)),
    "gaa": (0xAC00, 840, (80, 0, 720, 480)),
}
OTHERS_READY = {
    "ga": (0x304C, 900, (60, 240, 800, 640)),
    "pa": (0x3071, 860, (40, 240, 760, 600)),
    "gaga": (0x30AC, 820, (60, 240, 740, 560)),
}
# Marks that take room, as in Windows' fonts for Japanese, and marks that stand back over the letter before them.
MARKS = {
    "voiced": (0x3099, 1000, (600, 600, 700, 760)),
    "half": (0x309A, 1000, (720, 580, 860, 680)),
    "acute": (0x301, 500, (100, 600, 180, 760)),
    "level tone": (0x302A, 800, (60, -120, 160, -20)),
    "single dot": (0x302E, 700, (40, 300, 140, 400)),
    "circle": (0x20DD, 900, (200, 660, 300, 740)),
}
BACK = {
    name: (code, 0, (left - 900, bottom, right - 900, top))
    for name, (code, _, (left, bottom, right, top)) in MARKS.items()
}


def outline(family, name):
    """The bytes of one of ``OUTLINES`` under another name."""
    more, rules = OUTLINES[name]
    return font_bytes(
        family,
        LETTERS | more,
        rules,
        unicode=0b11 | 1 << 31,
        more_unicode=1 << 17 | 1 << 18 | 1 << 19 | 1 << 24 | 1 << 27,
        pages=accents.LATIN | accents.JAPANESE,
    )


@cache
def fonts():
    """The family and bytes of each font."""
    result = {f"{NAME} {name}": outline(f"{NAME} {name}", name) for name in OUTLINES}
    for name, default in BITMAPS.items():
        if name.endswith("Late"):
            # Without a space, which starts at a letter.
            data = fnt_bytes(
                barcode_glyphs(0x41, 0x7A),
                face=name,
                ascent=11,
                internal_leading=2,
                first=0x41,
                last=0x7A,
                default=ord(default),
                break_char=0x41,
            )
        else:
            data = raster_fnt(name, 0, default)
        result[name] = fon_bytes([data], module=name)
    for name, default in VECTORS.items():
        result[name] = fon_bytes([vector_fnt(name, 0, default)], module=name, description=DESCRIPTION % name.encode())
    return result


_OPTIONS = {
    "unicode": 0b11 | 1 << 6 | 1 << 31,
    "pages": accents.LATIN | accents.CYRILLIC,
    "windows": (920, 210),
}


def stand_ins():
    """Fonts named as Windows' own: with no kana, kana and marks of both kinds, ready-made letters too, or a link."""
    bare = font_bytes(WINDOWS, accents.OTHERS | accents.ACCENTS, "", **_OPTIONS)
    return {
        "bare": bare,
        "wide": font_bytes(WINDOWS, OTHERS | MARKS, "", **_OPTIONS),
        "back": font_bytes(WINDOWS, OTHERS | BACK, "", **_OPTIONS),
        "ready": font_bytes(WINDOWS, OTHERS | OTHERS_READY | MARKS, "", **_OPTIONS),
        "linked": bare,
    }


def link_bytes(family, more):
    """A font of kana and marks to link to another, of its own height."""
    return font_bytes(
        family,
        OTHERS | OTHERS_READY | MARKS | more,
        "",
        unicode=0b11 | 1 << 31,
        more_unicode=1 << 17 | 1 << 18 | 1 << 19 | 1 << 24 | 1 << 27,
        pages=accents.LATIN | accents.JAPANESE,
        windows=(860, 140),
    )


@cache
def linked():
    """A font to link to the last of ``stand_ins``, of another height."""
    return link_bytes(f"{NAME} Link", {})


TURNS = accents.TURNS
TURNS_OF_KANA = "level", "level advanced", "font 30", "font 90", "font 180", "world 30", "world 90", "down"
EAST = {
    "voiced": ("\u304b\u3099B", ()),
    "given": ("\u304b\u3099B", (47, 9, 31)),
    "half": ("B\u306f\u309aB", ()),
    "half given": ("B\u306f\u309aB", (24, 41, 13, 31)),
    "no such": ("\u304b\u309aB", ()),
    "katakana": ("\u30ab\u3099B", ()),
    "two": ("\u304b\u3099\u309aB", ()),
    "twice": ("\u304b\u3099\u306f\u309a\u304bB", ()),
    "among": ("\u306f\u304b\u3099\u306fB", ()),
    "first": ("\u3099\u304bB", ()),
    "spaced": ("\u304b \u3099B", ()),
    "ready": ("\u304cB", ()),
    "kana accent": ("\u304b\u0301B", ()),
    "kana circle": ("\u304b\u20ddB", ()),
    "latin": ("Be\u3099B", ()),
    "han voiced": ("\u4e00\u3099B", ()),
    "han accent": ("\u4e00\u0301B", ()),
    "han tone": ("\u4e00\u302aB", ()),
    "bopomofo": ("\u3105\u0301B", ()),
    "hangul": ("\uac00\u0301B", ()),
    "hangul tone": ("\uac00\u302eB", ()),
}
WEST = {
    "plain": ("ABCD", ()),
    "beside": ("BAe\u0301CD", ()),
    "apart": ("BA e\u0301 AD", ()),
    "under": ("BA\u0301D", ()),
    "all": ("Ae\u0301AAe\u0301D", ()),
    "marked": ("BA\u200eCD", ()),
    "hebrew": ("BA\u05d0D", ()),
    "widths": ("BAe\u0301AD", (24, 30, 11, 9, 28, 22)),
}
TEXTS, KANA = EAST | WEST, {}


def height(family):
    return 14 if family in BITMAPS else -40


def cases():
    """Each font, whether it is asked for with an @ for vertical text, turn, text and alignment."""
    result = [
        (f"{NAME} {name}", vertical, turn, text, 24)
        for name in OUTLINES
        for vertical in (False, True)
        for turn in TURNS_OF_KANA
        for text in EAST
    ]
    return result + [(name, False, turn, text, 24) for name in BITMAPS | VECTORS for turn in TURNS for text in WEST]
