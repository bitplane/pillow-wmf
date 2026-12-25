"""Texts whose combining accents a made-up font lacks, and the ways to turn them.

``fonts`` are TrueType, bitmap and vector fonts with the letters but without the accents. They differ in what makes
Windows look for another font: the four characters of ``WHOLE_GLYPHS``, rules for Latin, and letters with accents.
``stand_ins`` are fonts by the name of the Windows font that the accents come from, with a box for each letter.
"""

import re
from functools import cache

from default_fallback_cases import raster_fnt, vector_fnt
from kerning_font import GLYPHS, WHOLE_GLYPHS, font_bytes
from raster_font import fon_bytes
from vector_font import DESCRIPTION

NAME, WINDOWS = "Pillow WMF Lack", "Microsoft Sans Serif"
SIDE = 320  # The pixels of each side of the page that a text is drawn on.
LATIN, JAPANESE, CYRILLIC = 1, 1 << 17, 1 << 2
LETTERS = {
    **{name: GLYPHS[name] for name in (".notdef", "space", "A", "B")},
    "e": (0x65, 520, (40, 0, 440, 400)),
    "ie": (0x438, 600, (60, 0, 480, 440)),
    "ka": (0x304B, 1000, (100, 0, 900, 800)),
}
COMPOSED = {"eacute": (0xE9, 520, (40, 0, 440, 640))}
JOINED = {"BB": (None, 900, (60, 0, 800, 300))}
RULES = "languagesystem latn dflt; feature liga { sub B B by BB; } liga;"
# The font and its glyphs beyond the letters, and its rules.
OUTLINES = {
    "Bare": ({}, ""),
    "Whole": (WHOLE_GLYPHS, ""),
    "Latin": (JOINED, RULES),
    "Whole Latin": (WHOLE_GLYPHS | JOINED, RULES),
    "Composed": (COMPOSED, ""),
    "Whole Composed": (WHOLE_GLYPHS | COMPOSED, ""),
    "Composed Latin": (COMPOSED | JOINED, RULES),
}
BITMAP, VECTOR = f"{NAME} Bitmap", f"{NAME} Vector"
ACCENTS = {
    "grave": (0x300, 0, (-360, 560, -220, 700)),
    "acute": (0x301, 0, (-300, 560, -160, 700)),
    "breve": (0x306, 0, (-420, 560, -160, 640)),
    "dot": (0x323, 0, (-300, -200, -200, -100)),
}
OTHERS = {
    ".notdef": (None, 700, (0, 0, 680, 60)),
    "space": (0x20, 310, None),
    "A": (0x41, 660, (60, 0, 600, 520)),
    "B": (0x42, 640, (60, 0, 560, 560)),
    "e": (0x65, 560, (60, 0, 500, 480)),
    "eacute": (0xE9, 560, (60, 0, 500, 680)),
    "ie": (0x438, 580, (60, 0, 520, 480)),
}
WIDE = {name: (code, 240, box) for name, (code, _, box) in ACCENTS.items()}
PLACED = """languagesystem DFLT dflt; languagesystem latn dflt; languagesystem cyrl dflt;
markClass [grave acute breve] <anchor -230 560> @ABOVE;
feature mark {
    pos base e <anchor 280 600> mark @ABOVE;
    pos base B <anchor 310 640> mark @ABOVE;
    pos base ie <anchor 290 600> mark @ABOVE;
} mark;"""


@cache
def fonts():
    """The family and bytes of each font."""
    result = {}
    for name, (more, rules) in OUTLINES.items():
        data = font_bytes(
            f"{NAME} {name}",
            LETTERS | more,
            rules,
            unicode=0b11 | 1 << 9 | 1 << 31,
            more_unicode=1 << 17,
            pages=LATIN | JAPANESE | CYRILLIC,
        )
        result[f"{NAME} {name}"] = data
    result[BITMAP] = fon_bytes([raster_fnt(BITMAP, 0, "|")], module=BITMAP)
    result[VECTOR] = fon_bytes([vector_fnt(VECTOR, 0, "A")], module=VECTOR, description=DESCRIPTION % VECTOR.encode())
    return result


def stand_ins():
    """Fonts named as Windows' own: with accents without a width, with wide ones, and with a table that places them."""
    options = {"unicode": 0b11 | 1 << 6 | 1 << 9 | 1 << 31, "pages": LATIN | CYRILLIC, "windows": (920, 210)}
    glyphs = OTHERS | ACCENTS
    return {
        "flat": font_bytes(WINDOWS, glyphs, "", **options),
        "wide": font_bytes(WINDOWS, OTHERS | WIDE, "", **options),
        "placed": font_bytes(WINDOWS, glyphs, PLACED, **options),
    }


# Name -> graphics mode, world transform and escapement.
TURNS = {
    "level": (1, None, 0),
    "level advanced": (2, None, 0),
    "font 30": (1, None, 300),
    "font 90": (1, None, 900),
    "font 180": (1, None, 1800),
    "font 270": (1, None, 2700),
    "font 30 advanced": (2, None, 300),
    "world 30": (2, (0.8660254, -0.5, 0.5, 0.8660254), 0),
    "world 90": (2, (0, -1, 1, 0), 0),
    "world 180": (2, (-1, 0, 0, -1), 0),
    "down": (2, (1, 0, 0, -1), 0),
    "across": (2, (-1, 0, 0, 1), 0),
}
# Name -> text and explicit widths.
TEXTS = {
    "inside": ("Be\u0301B", ()),
    "alone": ("e\u0301", ()),
    "first": ("\u0301B", ()),
    "two": ("Be\u0301\u0323B", ()),
    "twice": ("Ae\u0301Be\u0300B", ()),
    "spaced": ("B \u0301B", ()),
    "cyrillic": ("B\u0438\u0306B", ()),
    "given": ("Be\u0301B", (27, 29, 23, 31)),
    "given two": ("Be\u0301\u0323B", (27, 29, 23, 25, 31)),
}
KANA = {"kana": ("\u304b\u3099B", ()), "kana given": ("\u304b\u3099B", (47, 9, 31))}
# Baseline at the left end, and in the middle.
ALIGNMENTS = 24, 30


def height(family):
    """The height to ask for: that of the bitmaps' cells, or an em."""
    return 14 if family == BITMAP else -40


def cases():
    """Each font, whether it is asked for with an @ for vertical text, turn, text and alignment."""
    result = []
    for family in fonts():
        outline = family not in (BITMAP, VECTOR)
        for vertical in (False, True) if outline else (False,):
            for turn in TURNS:
                for text in TEXTS | (KANA if outline else {}):
                    result += [(family, vertical, turn, text, 24)]
                    if text in ("inside", "given"):
                        result += [(family, vertical, turn, text, 30)]
    return result


def parts(data):
    """The bounds of each piece of ink and its number of pixels, and the same of all that is not white."""
    ink = {found.start() for found in re.finditer(rb"[\x00-\x3f]", data)}
    paper = [divmod(found.start(), SIDE) for found in re.finditer(rb"[^\xff]", data)]
    found = []
    while ink:
        piece, edge = [], [ink.pop()]
        while edge:
            at = edge.pop()
            piece.append(divmod(at, SIDE))
            for near in (
                at - SIDE - 1,
                at - SIDE,
                at - SIDE + 1,
                at - 1,
                at + 1,
                at + SIDE - 1,
                at + SIDE,
                at + SIDE + 1,
            ):
                if near in ink:
                    ink.remove(near)
                    edge.append(near)
        found.append(_bounds(piece))
    return sorted(found), _bounds(paper) if paper else None


def _bounds(places):
    rows, columns = zip(*places, strict=True)
    return [min(columns), min(rows), max(columns) + 1, max(rows) + 1, len(places)]
