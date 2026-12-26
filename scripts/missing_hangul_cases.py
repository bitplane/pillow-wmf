"""Hangul in fonts that have it and fonts that lack it: syllables, old letters, tone marks, accents and given widths.

The same as ``missing_accent_cases`` in every name that ``probe-windows-missing-accents.py`` uses. Windows takes the
letters from its own font for Hangul, for which the stand-in brings another. It reuses the widths that it measured for
a font of the same size, whatever the page, so that each of ``CASES`` has a size of its own.
"""

from functools import cache

import missing_accent_cases as accents
import missing_control_cases as controls
import missing_kana_cases as kana
from kerning_font import font_bytes

NAME, WINDOWS, HANGUL = "Pillow WMF Hangul", accents.WINDOWS, controls.HANGUL
OLD = {
    "hieuh": (0x1112, 560, (40, 0, 520, 300)),
    "arae": (0x119E, 220, (40, 0, 180, 200)),
    "nieun": (0x11AB, 420, (40, 0, 380, 120)),
}
LONE = {"giyeok": (0x3131, 900, (100, 0, 700, 600)), "half": (0xFFA1, 480, (60, 0, 400, 560))}
TONES = {"single dot": (0x302E, 260, (60, 300, 200, 440)), "double dot": (0x302F, 300, (60, 200, 240, 640))}
TURNS = controls.TURNS
BOXES = "\uac00\u1112"
# Texts, given widths, justification as count and extra, and character extra.
TEXTS = {
    "plain": ("\uac00B", ()),
    "old": ("\u1112\u119e\u11abB", ()),
    "old lone": ("\u1112B", ()),
    "old among": ("\uac00\u1112\u119e\u11ab\uac00B", ()),
    "old apart": ("\uac00\u0301 \u1112\u119e\u11abB", ()),
    "old tone": ("\u1112\u119e\u11ab\u302eB", ()),
    "tone": ("\uac00\u302fB", ()),
    "tone among": ("\uac00\uac00\u302e\uac00B", ()),
    "spaced": ("\uac00 \uac00B", ()),
    "latin": ("B\uac00B", ()),
    "accent": ("\uac00\u0301B", ()),
    "accent apart": ("\uac00 \uac00\u0301B", ()),
    "accent behind": ("\uac00\u0301 \uac00B", ()),
    "accent western": ("\uac00B\uac00\u0301B", ()),
    "accent two": ("\uac00\uac00\u0301 B", ()),
    "given": ("\uac00\uac00B", (31, 29, 25)),
    "given broad": ("\uac00\uac00B", (71, 69, 25)),
    "given three": ("\uac00\uac00\uac00B", (21, 71, 29, 25)),
    "given spaced": ("\uac00 \uac00B", (31, 9, 29, 25)),
    "given mixed": ("B\uac00B\uac00", (19, 29, 23, 27)),
    "given lone": ("\uac00B", (19, 25)),
    "given old": ("\u1112\u119e\u11abB", (11, 7, 13, 25)),
    "justified": ("\uac00 \uac00 B", (), (2, 10)),
    "justified mixed": ("B B \uac00B", (), (2, 10)),
    "justified given": ("\uac00 \uac00B", (41, 21, 29, 25), (1, 10)),
    "extra": ("\uac00\uac00B", (), (0, 0), 7),
    "extra given": ("\uac00\uac00B", (31, 29, 25), (0, 0), 7),
    "extra spaced": ("\uac00 \uac00B", (), (1, 10), 7),
}
# Those with letters that only the font with Hangul has, and without any.
OWN = {
    "jamo": ("\u3131\uac00B", ()),
    "half": ("\uffa1\uffa1B", ()),
    "given jamo": ("\u3131\u3131B", (21, 19, 25)),
    "given kana": ("\u304b\uac00\u304bB", (21, 19, 17, 25)),
    "justified jamo": ("\u3131 \u3131 B", (), (2, 10)),
    "justified half": ("\uffa1 \uffa1 B", (), (2, 10)),
    "justified behind": ("\uac00B \u304b B", (), (2, 10)),
}
OTHERS = {
    "justified latin": ("B B B", (), (2, 10)),
    "justified kana": ("\u304b \u304b B", (), (2, 10)),
    "justified han": ("\u4e00 \u4e00 B", (), (2, 10)),
}
SIZES = "plain", "old", "tone"
UPRIGHT = tuple(name for name in OWN if "half" not in name)
# The height, turn and texts of fonts without Hangul (Bare) and with it (Kana), and whether they are vertical ones too.
CASES = {
    "Bare Level": (-40, "level", (*TEXTS,), True),
    "Bare Slanted": (-38, "font 30", (*TEXTS,), True),
    "Bare Steep": (-42, "font 90", (*TEXTS,), True),
    "Bare Down": (-54, "font 180", (*TEXTS,), False),
    "Bare Page": (-46, "world 90", (*TEXTS,), False),
    "Bare Leaning": (-48, "world 30", (*TEXTS,), False),
    "Bare Wide": (-36, "wide", SIZES, False),
    "Bare Tall": (-49, "tall", SIZES, False),
    "Bare Tiny": (-13, "level", SIZES, False),
    "Bare Cell": (19, "level", SIZES, False),
    "Bare Large": (-97, "level", SIZES, False),
    **{f"Bare Small {height}": (-height, "small", SIZES, False) for height in (30, 34, 44, 50, 52, 56, 58, 62, 70)},
    "Kana Level": (-35, "level", (*TEXTS, *UPRIGHT, *OTHERS), True),
    "Kana Slanted": (-37, "font 30", (*TEXTS, *UPRIGHT), True),
    "Kana Steep": (-41, "font 90", (*TEXTS, *UPRIGHT, *OTHERS), True),
    "Kana Down": (-55, "font 180", (*TEXTS, *UPRIGHT), False),
    "Kana Page": (-45, "world 90", (*TEXTS, *UPRIGHT), False),
    "Kana Leaning": (-47, "world 30", (*TEXTS, *UPRIGHT), False),
    "Kana Half": (-39, "level", ("half", "justified half"), False),
    "Kana Half Steep": (-43, "font 90", ("half", "justified half"), False),
}
TEXTS |= OWN | OTHERS
KANA = {}


@cache
def fonts():
    """The family and bytes of each font."""
    return {f"{NAME} {name}": _outline(f"{NAME} {name}", name.startswith("Kana")) for name in CASES}


def _outline(family, whole):
    return font_bytes(
        family,
        kana.LETTERS | (kana.EASTERN | LONE if whole else {}),
        "",
        unicode=0b11 | 1 << 31,
        more_unicode=1 << 17 | 1 << 18 | 1 << 19 | 1 << 24 | 1 << 27,
        pages=accents.LATIN | accents.JAPANESE,
    )


def stand_ins():
    """A font named as Windows' own, with an accent."""
    options = {
        "unicode": 0b11 | 1 << 6 | 1 << 31,
        "pages": accents.LATIN | accents.CYRILLIC,
        "windows": (920, 210),
    }
    return {"marks": font_bytes(WINDOWS, kana.OTHERS | kana.MARKS, "", **options)}


def linked():
    raise NotImplementedError("No stand-in is linked")


def beside(stand_in):
    """The family and bytes of a font to load beside a stand-in: Hangul, with old letters and tones."""
    data = font_bytes(
        HANGUL,
        controls.HANGUL_GLYPHS | OLD | TONES,
        "",
        unicode=0b11 | 1 << 28 | 1 << 31,
        more_unicode=1 << 24,
        pages=accents.LATIN | 1 << 19,
        windows=(1080, 250),
    )
    return {HANGUL: data}


def height(family):
    return CASES[family.removeprefix(f"{NAME} ")][0]


def cases():
    """Each font, whether it is asked for with an @ for vertical text, turn, text and alignment."""
    return [
        (f"{NAME} {name}", vertical, turn, text, alignment)
        for name, (_, turn, texts, both) in CASES.items()
        for vertical in ((False, True) if both else (False,))
        for text in texts
        for alignment in ((24, 24 | 256) if turn == "level" and text in SIZES else (24,))
    ]
