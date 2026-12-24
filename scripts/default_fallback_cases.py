"""Controlled faces whose default character is printable, and the runs that use it.

Each raster face holds one 14 pixel strike of barcode glyphs (see
``raster_font.barcode_glyphs``) from 0x20 to 0x7F; the vector face is the
loadable controlled one. They differ in charset, kind and which character is
the default. ``modules`` builds them; ``faces`` says, by module, the family,
the charset requested, the default character and the cell height requested.

``LETTER_FACES`` are outline faces of a few boxes that differ in which of the
characters they map by which GDI finds a font for western text; ``LETTERS``
are characters that none of them has.
"""

from kerning_font import GLYPHS, WHOLE_GLYPHS, font_bytes
from raster_font import barcode_glyphs, fnt_bytes, fon_bytes
from vector_font import DESCRIPTION, LOADABLE, vector_fnt_bytes

FIRST, LAST = 0x20, 0x7F
# Module -> (family, charset, default character, kind).
FACES = {
    "fallback-anchor.fon": ("Pillow WMF Fallback Anchor", 0, "A", "raster"),
    "fallback-spacer.fon": ("Pillow WMF Fallback Spacer", 0, " ", "raster"),
    "fallback-bar.fon": ("Pillow WMF Fallback Bar", 0, "|", "raster"),
    "fallback-oem.fon": ("Pillow WMF Fallback OEM", 255, "A", "raster"),
    "fallback-symbol.fon": ("Pillow WMF Fallback Symbol", 2, "A", "raster"),
    "fallback-vector.fon": ("Pillow WMF Fallback Vector", 0, "A", "vector"),
}
VECTOR_FIRST = 0x20
# Module -> (family, charset, a missing character, kind). A number says which of the four characters the face lacks.
LETTER_FACES = {
    "letters-bare.ttf": ("Pillow WMF Letters Bare", 0, "!", "outline"),
    "letters-latin.ttf": ("Pillow WMF Letters Latin", 0, "!", "outline"),
    "letters-whole.ttf": ("Pillow WMF Letters Whole", 0, "!", "outline"),
    **{
        f"letters-{index}.ttf": (f"Pillow WMF Letters {index}", 0, "!", "lacking")
        for index, _ in enumerate(WHOLE_GLYPHS)
    },
}
# Letters and signs of code page 1252, spaces and hyphens, then letters of other scripts, a private character,
# one that Unicode has not assigned and a symbol.
LETTERS = {
    "sign": "!",
    "letter": "e",
    "accent": "\u00e9",
    "euro": "\u20ac",
    "bullet": "\u2022",
    "no-break": "\u00a0",
    "soft": "\u00ad",
    "hyphen": "\u2010",
    "quad": "\u2000",
    "hair": "\u200a",
    "ideographic": "\u3000",
    "cyrillic": "\u0416",
    "han": "\u4e00",
    "private": "\ue000",
    "unassigned": "\u0378",
    "check": "\u2713",
}


def raster_fnt(family, charset, default):
    return fnt_bytes(
        barcode_glyphs(FIRST, LAST),
        face=family,
        ascent=11,
        internal_leading=2,
        charset=charset,
        first=FIRST,
        last=LAST,
        default=ord(default),
        break_char=0x20,
    )


def vector_fnt(family, charset, default):
    font = bytearray(vector_fnt_bytes(face=family, charset=charset, unique=True, **LOADABLE))
    font[97] = ord(default) - VECTOR_FIRST  # dfDefaultChar
    return bytes(font)


def modules():
    """Module file name -> bytes, one face each."""
    result = {}
    for name, (family, charset, default, kind) in FACES.items():
        if kind == "raster":
            result[name] = fon_bytes([raster_fnt(family, charset, default)], module=family)
        else:
            font = vector_fnt(family, charset, default)
            result[name] = fon_bytes([font], module=family, description=DESCRIPTION % family.encode())
    return result


def letter_modules():
    """Module file name -> bytes of ``LETTER_FACES``."""
    plain = {name: GLYPHS[name] for name in (".notdef", "space", "A", "B")}
    latin = plain | {name: GLYPHS[name] for name in ("f", "i", "l", "fi")}
    result = {}
    for name, (family, *_) in LETTER_FACES.items():
        kind = name.removeprefix("letters-").removesuffix(".ttf")
        if kind == "latin":
            rules = "languagesystem latn dflt; feature liga { sub f i by fi; } liga;"
            result[name] = font_bytes(family, latin, rules)
            continue
        four = list(WHOLE_GLYPHS.items())
        if kind == "bare":
            four = []
        elif kind != "whole":
            del four[int(kind)]
        result[name] = font_bytes(family, plain | dict(four), "")
    return result


def requests(kind):
    """Name -> LOGFONT fields beyond the face and charset; the first is the plain request."""
    if kind == "vector":
        return {"cell-40": {"height": 40}, "cell-20": {"height": 20}}
    if kind == "lacking":
        return {"cell-24": {"height": 24, "quality": 3}}
    if kind == "outline":
        return {
            "cell-24": {"height": 24, "quality": 3},
            "em-16": {"height": -16, "quality": 3},
            "cell-24-gray": {"height": 24, "quality": 4},
            "cell-24-cleartype": {"height": 24, "quality": 5},
        }
    return {
        "cell-14": {"height": 14},
        "cell-28": {"height": 28},
        "cell-28-proof": {"height": 28, "quality": 2},
        "cell-14-nonantialiased": {"height": 14, "quality": 3},
        "cell-14-cleartype": {"height": 14, "quality": 5},
    }


def texts(default):
    """Name -> run: the default character inside, alone, beside spaces and a control, and
    characters the face has no code for (A-macron) or a code past its glyphs for (the ellipsis)."""
    return {
        "inside": f"B{default}B",
        "alone": default,
        "spaced": f"B{default} B{default}",
        "control": f"B{default}\x01B",
        "macron": "BĀB",
        "ellipsis": "B…B",
    }


def letter_texts(_):
    """Name -> run: each of ``LETTERS`` between two that the face has, and one alone, first, last and with others."""
    return {name: f"B{character}B" for name, character in LETTERS.items()} | {
        "alone": "!",
        "first": "!B",
        "last": "B!",
        "several": "A!eB",
        "none": "AB",
    }
