"""Build the fonts of East Asia in ``test/fonts/vertical*``, which Windows also offers under a name with an @.

Their glyphs are boxes, and more than 256, since a glyph's number may count as well as its character. The main font
has two sizes of glyph: boxes of an em for pictures, and glyphs without ink whose widths, of three ems and more, tell
by where the current position ends which glyph was taken and which way it is laid. The bare one has neither metrics nor
other glyphs for vertical text, and another has PostScript outlines. In a pair, one of either kind of outlines, the
glyphs begin before their cells. Two with PostScript outlines name a box in ``head`` that is not that of their glyphs:
one of four ems by three, as fonts for Chinese, Japanese and Korean have, and one that begins to the right of the
origin. In two that differ only in the code pages they list, every glyph is an upright bar, for the characters that lie
on their side and those next to them. The geometry is original and dedicated to the public domain under CC0 1.0.
"""

from functools import partial
from io import BytesIO
from pathlib import Path

from kerning_font import font_bytes

FONTS = Path(__file__).resolve().parents[1] / "test/fonts"
VERTICAL = "Pillow WMF Vertical"
BARE = f"{VERTICAL} Bare"
OUTLINES = f"{VERTICAL} Outlines"
OVER, OVER_CURVED = "Pillow WMF Over", "Pillow WMF Curved Over"
LARGE, INSIDE = "Pillow WMF Large Box", "Pillow WMF Inside Box"
LATIN_FIRST, JAPANESE_ONLY = f"{VERTICAL} Latin", f"{VERTICAL} Japanese"
REPLACED, LOW_CELL = f"{VERTICAL} Replaced", f"{VERTICAL} Low"
LATIN, JAPANESE, KOREAN = (1 << bit for bit in (0, 17, 19))
# The numbers of glyphs of one byte.
PADDED = 256
# Empty glyphs: 3 ems wide, 5 high.
WIDE, HIGH = 3000, 5000
CHANGED_WIDE, CHANGED_HIGH = 3500, 6000

# The advance and box of each glyph: those of low numbers, then those from 256.
LOW = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 600, (60, 0, 500, 700)),
    "a": (0x61, WIDE, None),
    "b": (0x62, WIDE, None),
    "b.vert": (None, CHANGED_WIDE, None),
    "low": (0x4E01, WIDE, None),
    "open": (0x3008, WIDE, None),
    "open.vert": (None, CHANGED_WIDE, None),
    "close": (0x3009, WIDE, None),
}
BOXES = {
    "ideograph": (0x4E00, 900, (120, 40, 620, 700)),
    "kana": (0x3042, 1000, (300, -100, 900, 300)),
    "comma": (0xFF0C, 1000, (60, -60, 260, 160)),
    "comma.vert": (None, 1000, (660, 560, 860, 780)),
    "half": (0xFF71, 500, (60, 0, 440, 600)),
}
EMPTY = {
    "high": (0x4E02, WIDE, None),
    "close.vert": (None, CHANGED_WIDE, None),
    "c": (0x63, WIDE, None),
    "c.vert": (None, CHANGED_WIDE, None),
    # One character for each script that a font may give its other forms for, and one for its feature vrt2.
    **{
        name: (code, WIDE, None)
        for name, code in zip(
            ("dflt", "kana_only", "hani_only", "hang_only", "latn_only", "vrt2_only", "jan_only"),
            (0x3001, 0x3002, 0x300C, 0x300D, 0x300E, 0x300F, 0xFF08),
            strict=True,
        )
    },
    "changed": (None, CHANGED_WIDE, None),
}
# The heights of the cells of glyphs on their side, and what is free above their ink.
CELLS = {
    "ideograph": (940, 220),
    "kana": (800, 100),
    "comma.vert": (700, 40),
    "half": (900, 200),
}
FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem kana dflt;
languagesystem kana JAN;
languagesystem hani dflt;
languagesystem hang dflt;
feature vert {
    script DFLT;
    sub comma by comma.vert;
    sub b by b.vert;
    sub c by c.vert;
    sub open by open.vert;
    sub close by close.vert;
    sub dflt by changed;
    script kana;
    sub kana_only by changed;
    sub comma by comma.vert;
    language JAN exclude_dflt;
    sub jan_only by changed;
    script hani;
    sub hani_only by changed;
    script hang;
    sub hang_only by changed;
    script latn;
    sub latn_only by changed;
} vert;
feature vrt2 { script kana; sub vrt2_only by changed; } vrt2;
"""


# Around the borders of the ranges of characters on their side, then those of two bytes in Japanese and others like them.
CHARACTERS = (
    "\u10ff\u1100\u11ff\u1200\u1ffe\u20ac\u2150\u245f\u2800\u3001\u319f\u31a0\u31ef\u31f0\ua4cf\ua4d0"
    "\uabfe\uac00\ud7a3\ue000\uf8ff\uf900\ufaff\ufb00\ufb01\ufe20\ufe30\ufe4f\ufe50\ufe70\uff01\uff60"
    "\uff61\uffe0\uffee\uffef\ufffdA~\\\uff71"
    "\xa2\xa3\xa5\xa6\xa7\xa8\xa9\xab\xac\xae\xaf\xb0\xb1\xb4\xb5\xb6\xb7\xb8\xba\xbb\xbc"
    "\xc6\xd6\xd7\xd8\xdf\xe9\xf6\xf7\xf8\u0390\u0391\u03a1\u03a3\u03a9\u03aa\u03b0\u03b1\u03c1\u03c2"
    "\u03c3\u03c9\u03ca\u0400\u0401\u0402\u040f\u0410\u044f\u0450\u0451\u0452"
)
# Those that Windows takes from other fonts unless it is told not to shape the text.
SYMBOLS = (
    "\u1fff\u2000\u2010\u206f\u2070\u20ff\u2100\u214f\u2460\u24ff\u2500\u259f\u25a0\u27ff\ud7b0\ud7fb"
    "\uffa1\uffc2\uffdc\xb2\xb3\xb9\u2200\u2201\u2202\u2211\u2212\u221a\u221e\u2225\u223d\u2252"
    "\u2260\u2261\u22bf\u2312\u2501\u254b\u254c"
)
BAR = 1000, (125, 0, 375, 750)


def characters_font_bytes(family, pages):
    # Windows cuts a glyph on its side to the size of the font's box, which the first one makes large enough.
    glyphs = {".notdef": (None, 1000, (0, 0, 1000, 850)), "space": (0x20, 300, None)}
    glyphs |= {f"u{ord(character):04X}": (ord(character), *BAR) for character in CHARACTERS + SYMBOLS}
    cells = {name: (1000, 125) for name in glyphs if name.startswith("u")}
    return _finished(font_bytes(family, glyphs, "", pages=pages, cells=cells))


OUTLINE_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 600, (60, 0, 500, 700)),
    "C": (0x43, 600, (60, 0, 260, 700)),
    "C.side": (None, 700, (0, -400, 640, -60)),
    **{name: BOXES[name] for name in ("ideograph", "kana", "comma", "comma.vert")},
}
OUTLINE_FEATURES = """
languagesystem DFLT dflt;
languagesystem hani dflt;
languagesystem latn dflt;
feature vert { sub comma by comma.vert; } vert;
feature vrt2 { sub comma by comma.vert; sub C by C.side; } vrt2;
"""
# Its vertical metrics all differ.
OUTLINE_METRICS = {
    "windows": (930, 210),
    "typographic": (740, -290),
    "horizontal": (880, -130),
    "origins": {None: 820, "kana": 900},
}


def outlines_font_bytes(family=OUTLINES, **metrics):
    return font_bytes(
        family,
        OUTLINE_GLYPHS,
        OUTLINE_FEATURES,
        pages=LATIN | JAPANESE,
        strikeout=(280, 50),
        cells={"ideograph": (940, 220), "kana": (800, 640), "comma.vert": (700, 40), "C.side": (700, 100)},
        cff=True,
        **(OUTLINE_METRICS | metrics),
    )


# Letters that lie down in vertical text, by replacements that a table says in three ways: how much further the number of
# the other glyph is, a list of the others, and again how much further, but by less than nothing.
REPLACED_GLYPHS = {
    **{name: OUTLINE_GLYPHS[name] for name in (".notdef", "space", "A", "ideograph")},
    "first.side": (None, 700, (0, 440, 640, 780)),
    "B": (0x42, 600, (60, 0, 160, 700)),
    "C": (0x43, 600, (60, 0, 260, 700)),
    "D": (0x44, 600, (60, 0, 360, 700)),
    "E": (0x45, 600, (60, 0, 460, 700)),
    "last.side": (None, 700, (0, 640, 640, 780)),
}
REPLACED_FEATURES = """
languagesystem DFLT dflt;
languagesystem hani dflt;
languagesystem latn dflt;
lookup forward { sub E by last.side; } forward;
lookup listed { sub C by first.side; sub D by last.side; } listed;
lookup back { sub B by first.side; } back;
feature vert { lookup forward; lookup listed; lookup back; } vert;
feature vrt2 { lookup forward; lookup listed; lookup back; } vrt2;
"""


def replaced_font_bytes(family=REPLACED):
    return font_bytes(
        family,
        REPLACED_GLYPHS,
        REPLACED_FEATURES,
        pages=LATIN | JAPANESE,
        cells={"ideograph": (940, 220), "first.side": (700, 40), "last.side": (700, 40)},
        cff=True,
        **(OUTLINE_METRICS | {"origins": {None: 820}}),
    )


def overhanging_font_bytes(family, *, curved, tags=("vert", "vrt2"), heights=True):
    """A font whose glyphs begin before their cells."""
    glyphs = {
        ".notdef": (None, 500, (50, 0, 400, 500)),
        "space": (0x20, 300, None),
        "A": (0x41, 600, (-60, 0, 500, 700)),
        "ideograph": (0x4E00, 900, (-60, 40, 620, 700)),
        "comma": (0xFF0C, 1000, (-60, -60, 260, 160)),
        "comma.vert": (None, 1000, (-60, -60, 260, 160)),
    }
    return font_bytes(
        family,
        glyphs,
        "".join(f"feature {tag} {{ sub comma by comma.vert; }} {tag};\n" for tag in tags),
        pages=LATIN | JAPANESE,
        windows=(900, 200),
        cells={"ideograph": (940, -60), "comma": (700, -60), "comma.vert": (700, -60)} if heights else None,
        cff=curved,
    )


# The box of the glyphs below, that of a font for Chinese, Japanese and Korean, and one that begins inside the em.
GLYPHS_BOX, LARGE_BOX, INSIDE_BOX = (0, -100, 900, 800), (-1002, -1048, 2928, 1808), (120, -100, 620, 800)
# The heights that such a font names, and others.
TYPICAL = {"windows": (1160, 288), "typographic": (880, -120), "horizontal": (1160, -288), "origins": {None: 880}}
USUAL = {"windows": (900, 200), "typographic": (760, -260)}


def boxed_font_bytes(family, box, *, curved=True, change=None, **heights):
    """A font that names a ``box`` in ``head`` which is not that of its glyphs; ``change`` works on it at the end."""
    from fontTools.ttLib import TTFont

    glyphs = {
        ".notdef": (None, 500, (50, 0, 400, 500)),
        "space": (0x20, 300, None),
        "A": (0x41, 600, (60, 0, 500, 700)),
        "ideograph": (0x4E00, 900, (120, 40, 620, 700)),
        "comma": (0xFF0C, 1000, (60, -60, 260, 160)),
        "comma.vert": (None, 1000, (660, 560, 860, 780)),
    }
    data = font_bytes(
        family,
        glyphs,
        "".join(f"feature {tag} {{ sub comma by comma.vert; }} {tag};" for tag in ("vert", "vrt2")),
        pages=LATIN | JAPANESE,
        cells={"ideograph": (940, 220), "comma.vert": (700, 40)},
        cff=curved,
        **heights,
    )
    font = TTFont(BytesIO(data), recalcBBoxes=False, recalcTimestamp=False)
    head = font["head"]
    head.xMin, head.yMin, head.xMax, head.yMax = box
    if change is not None:
        change(font)
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue()


def _glyphs():
    pads = {f"pad{number}": (None, 0, None) for number in range(PADDED - len(LOW) - 2)}
    edges = {"last": (0x5000, WIDE, None)}, {"first": (0x5001, WIDE, None)}
    # The numbers 255 and 256.
    return {
        **LOW,
        "low_box": (0x4E03, 900, (120, 40, 620, 700)),
        **pads,
        **edges[0],
        **edges[1],
        **BOXES,
        **EMPTY,
    }


def _cells(glyphs):
    empty = {WIDE: (HIGH, 0), CHANGED_WIDE: (CHANGED_HIGH, 0)}
    cells = {name: empty[advance] for name, (_, advance, box) in glyphs.items() if advance in empty}
    return cells | CELLS | {"low_box": CELLS["ideograph"]}


def vertical_font_bytes(family=VERTICAL, *, features=FEATURES, heights=True):
    glyphs = _glyphs()
    return _finished(
        font_bytes(
            family,
            glyphs,
            features,
            pages=LATIN | JAPANESE | KOREAN,
            windows=(900, 200),
            typographic=(760, -260),
            strikeout=(280, 50),
            cells=_cells(glyphs) if heights else None,
        )
    )


def _finished(data):
    """The font without names for its glyphs."""
    from fontTools.ttLib import TTFont

    font = TTFont(BytesIO(data), recalcTimestamp=False)
    font["post"].formatType = 3
    font["OS/2"].xAvgCharWidth = 500
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue()


FILES = {
    "vertical.ttf": lambda: vertical_font_bytes(),
    "vertical-bare.ttf": lambda: vertical_font_bytes(BARE, features="", heights=False),
    "vertical-outlines.otf": outlines_font_bytes,
    "vertical-replaced.otf": replaced_font_bytes,
    # Its cell is 650 units high, less than the em.
    "vertical-low.otf": partial(outlines_font_bytes, LOW_CELL, windows=(500, 150)),
    "vertical-over.ttf": partial(overhanging_font_bytes, OVER, curved=False),
    "vertical-over.otf": partial(overhanging_font_bytes, OVER_CURVED, curved=True),
    "vertical-large-box.otf": partial(boxed_font_bytes, LARGE, LARGE_BOX, **TYPICAL),
    "vertical-inside-box.otf": partial(boxed_font_bytes, INSIDE, INSIDE_BOX, **USUAL),
    "vertical-latin.ttf": partial(characters_font_bytes, LATIN_FIRST, LATIN | JAPANESE),
    "vertical-japanese.ttf": partial(characters_font_bytes, JAPANESE_ONLY, JAPANESE),
}


if __name__ == "__main__":
    for name, data in FILES.items():
        (FONTS / name).write_bytes(data())
        print(FONTS / name)
