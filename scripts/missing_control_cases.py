"""Characters without a picture in bitmap and vector fonts, and the pages and marks that ``missing_kana_cases`` leaves.

The same as ``missing_accent_cases`` in every name that ``probe-windows-missing-accents.py`` uses. The bitmap and vector
fonts have a letter or the space as their default character. A stand-in draws each control character as a box of its
own, or has none of them and a linked font has. ``beside`` has another stand-in, for Windows' own font for Hangul.

That one changes how Windows sizes kana, so their pictures here are no reference: beside it a letter comes from a font of
the size that Windows first takes, where with its own fonts it asks for a third, as high as the cell of the text.
"""

from functools import cache

import missing_accent_cases as accents
import missing_kana_cases as kana
from default_fallback_cases import raster_fnt, vector_fnt
from kerning_font import font_bytes
from raster_font import fon_bytes
from vector_font import DESCRIPTION

NAME, WINDOWS, HANGUL = "Pillow WMF Control", accents.WINDOWS, "Malgun Gothic"
CONTROLS = "\u200b\u200c\u200d\u200e\u200f\u2060\ufeff\u202a\u202b\u202c\u202d\u202e\u00ad"
DEFAULTS = {"A": "A", "Space": " "}
BITMAPS = {f"{NAME} Bitmap {name}": default for name, default in DEFAULTS.items()}
VECTORS = {f"{NAME} Vector {name}": default for name, default in DEFAULTS.items()}
OUTLINES = "Bare", "Kana"
# Each has a width and a box of its own, so that a picture tells whether it was drawn and which.
SIGNS = {
    f"control{index}": (ord(character), 300 + 20 * index, (40, 100 + 40 * index, 240, 180 + 40 * index))
    for index, character in enumerate(CONTROLS)
}
HANGUL_GLYPHS = {
    ".notdef": (None, 700, (0, 0, 680, 60)),
    "space": (0x20, 310, None),
    "gaa": (0xAC00, 840, (80, 0, 720, 480)),
}


@cache
def fonts():
    """The family and bytes of each font."""
    result = {f"{NAME} {name}": kana.outline(f"{NAME} {name}", name) for name in OUTLINES}
    for name, default in BITMAPS.items():
        result[name] = fon_bytes([raster_fnt(name, 0, default)], module=name)
    for name, default in VECTORS.items():
        result[name] = fon_bytes([vector_fnt(name, 0, default)], module=name, description=DESCRIPTION % name.encode())
    return result


def stand_ins():
    """Fonts named as Windows' own: with the control characters, and with a link that has them."""
    options = {
        "unicode": 0b11 | 1 << 6 | 1 << 31,
        "pages": accents.LATIN | accents.CYRILLIC,
        "windows": (920, 210),
    }
    whole = kana.OTHERS | kana.OTHERS_READY | kana.MARKS
    return {
        "signs": font_bytes(WINDOWS, whole | SIGNS, "", **options),
        "linked": font_bytes(WINDOWS, accents.OTHERS | accents.ACCENTS, "", **options),
    }


@cache
def linked():
    """A font to link to the last of ``stand_ins``, of another height."""
    return kana.link_bytes(f"{NAME} Link", SIGNS)


def beside(stand_in):
    """The family and bytes of a font to load beside a stand-in: Hangul, with marks beside the first."""
    marks = kana.MARKS if stand_in == "signs" else {}
    data = font_bytes(
        HANGUL,
        HANGUL_GLYPHS | marks,
        "",
        unicode=0b11 | 1 << 28 | 1 << 31,
        more_unicode=1 << 24,
        pages=accents.LATIN | 1 << 19,
        windows=(1080, 250),
    )
    return {HANGUL: data}


# Name -> graphics mode, world transform, escapement and, where it differs, orientation.
TURNS = accents.TURNS | {
    "font 10": (1, None, 100),
    "font 45": (1, None, 450),
    "font 60": (1, None, 600),
    "font 120": (1, None, 1200),
    "font 210": (1, None, 2100),
    "world 270": (2, (0, 1, -1, 0), 0),
    "wide": (2, (2, 0, 0, 1), 0),
    "tall": (2, (1, 0, 0, 1.5), 0),
    "small": (2, (0.5, 0, 0, 0.5), 0),
    "small down": (2, (0.5, 0, 0, -0.5), 0),
    "small across": (2, (-0.5, 0, 0, 0.5), 0),
    "wide down": (2, (2, 0, 0, -1), 0),
    "wide 90": (2, (0, -2, 1, 0), 0),
    "line 30": (2, None, 300, 0),
    "letters 90": (2, None, 0, 900),
    "line 30 letters 90": (2, None, 300, 900),
    "line 30 down": (2, (1, 0, 0, -1), 300, 0),
}
TURNS_OF_CONTROLS = "level", "level advanced", "font 90", "world 90"
TURNS_OF_LETTERS = "font 10", "font 30", "font 45", "font 60", "font 120", "font 210", "world 30", "font 30 advanced"
PAGES = [name for name, (mode, *_) in TURNS.items() if mode == 2 and name not in TURNS_OF_LETTERS]
BREAKS = (2, 10)
BOXES = "\u304b\u306f\u4e00"
WEST = {
    f"{ord(character):04x} {name}": value
    for character in CONTROLS
    for name, value in {
        "alone": (character, ()),
        "between": (f"BA{character}AB", ()),
        "without": (f"BB{character}BB", ()),
        "last": (f"BA{character}", ()),
        "first": (f"{character}BA", ()),
        "given": (f"BA{character}AB", (12, 14, 9, 11, 13)),
        "justified": (f"BA {character}A B", (), BREAKS),
    }.items()
} | {
    "two alone": ("\u200f\u200d", ()),
    "two": ("BA\u200e\u200dAB", ()),
    "two apart": ("BA\u200e A\u200dB", (), BREAKS),
}
PLAIN = {"plain": ("BABA", ()), "one plain": ("A", ()), "plain justified": ("A B AB", (), BREAKS)}
KANA = {
    "one": ("\u304b", ()),
    "row": ("\u304b\u306f\u304bB", ()),
    "voiced": ("\u304b\u309aB", ()),
    "circle": ("\u304b\u20ddB", ()),
    "among": ("\u306f\u304b\u3099\u306fB", ()),
    "justified": ("\u304b\u309a B B", (), BREAKS),
    "latin justified": ("B Be\u3099 B", (), BREAKS),
}
EAST = {
    "hangul alone": ("\uac00", ()),
    "hangul": ("\uac00\u0301B", ()),
    "hangul voiced": ("\uac00\u3099B", ()),
    "hangul tone": ("\uac00\u302eB", ()),
    "hangul after": ("BB\uac00\u0301", ()),
    "hangul row": ("\uac00\uac00\u0301\uac00B", ()),
}
TEXTS = WEST | PLAIN | EAST


def height(family):
    return 14 if family in BITMAPS else -40


def cases():
    """Each font, whether it is asked for with an @ for vertical text, turn, text and alignment."""
    strikes = BITMAPS | VECTORS
    result = [(name, False, turn, text, 24) for name in strikes for turn in TURNS_OF_CONTROLS for text in WEST]
    # From right to left.
    result += [(name, False, "level", text, 24 | 256) for name in strikes for text in WEST]
    result += [(name, False, turn, text, 24) for name in VECTORS for turn in TURNS_OF_LETTERS for text in PLAIN]
    for name in OUTLINES:
        family = f"{NAME} {name}"
        result += [(family, False, turn, text, 24) for turn in (*TURNS_OF_LETTERS, *PAGES) for text in KANA]
        turns = "level", "font 30", "font 90", "font 180"
        result += [(family, vertical, turn, text, 24) for vertical in (False, True) for turn in turns for text in EAST]
    return result
