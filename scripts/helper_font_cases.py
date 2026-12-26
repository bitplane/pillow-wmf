"""Texts of which a font lacks something, by which Windows is asked what fonts it makes to measure them.

``fonts`` has an outline font with two letters, one that has some of each script as well, and bitmap and vector fonts
that have the first 256 characters, with a letter and with a space for others.
"""

import random

import missing_control_cases as controls
from kerning_font import GLYPHS, font_bytes

NAME = "Pillow WMF Helped"
# Some letters, digits and signs, with the outline of an A.
SOME = "12,()-e\u0301\u2013\u2192\u03b1\u0416\u05d0\u0628\u0e01\u0915\u3042\u4e00\uac00"
BITMAPS = *controls.BITMAPS, *controls.VECTORS
OUTLINES = f"{NAME} Bare", f"{NAME} Some"
# The same, for the code page of Japanese, so that Windows has faces for vertical text of them.
UPRIGHT = f"{NAME} Tall Bare", f"{NAME} Tall Some"
TURNS = {"level": 0, "font 30": 300, "font 90": 900}
TEXTS = (
    "A\u03b1B",
    "\u03b1\u0416",
    "\u03b1A\u0416",
    "\u03b1 \u0416",
    "A \u03b1 B",
    "\u03b1\u03b2 \u03b3",
    "\u0416\u03b1\u0416",
    "\u05e9\u05dc\u05d5\u05dd",
    "\u05e9\u05dc A",
    "A\u05e91",
    "A \u05e9\u05dc 12 B",
    "\u05d0\u05e9",
    "\u05e9\u05b0A",
    "\u05d0\u05b0",
    "\u0639\u0631\u0628\u064a",
    "\u0639\u0631 12",
    "\u0628\u0639",
    "A\u0639\u2013",
    "A\u2013B",
    "\u2013",
    "\u00e9\u2013\u00e9",
    "!\u2013!",
    "\u201cA\u201d",
    "\u2192A\u2190",
    "\u221a2\u22481",
    "\u263aA\u2713",
    "A\U0001f600B",
    "\U0001f600\u2713\U0001f600",
    "\U0001f600\u263a",
    "\u0e44\u0e17\u0e22",
    "\u0e01\u0e44 A",
    "A\u0e44\u0e17A",
    "\u0928\u092e",
    "\u0928A \u0928\u092e",
    "\u0915\u094d\u0928",
    "\u0915\u0928",
    "\u3042\u3044",
    "\u3044A\u2013",
    "\u6f22\u2013\u5b57",
    "\u6f22\u3044",
    "\U00020000\u6f22",
    "\u6f22\U00020000",
    "\ud55c\u2013\uae00",
    "\ud55c\u03b1",
    "\u03b1\ud55c",
    "\ud55c\uae00 A \ud55c",
    "\uac00\ud55c",
    "\ud55c\u3044",
    "\u3044\ud55c",
    "\u6f22\u05e9",
    "\u0416a\u0301",
    "\u03b1\u0301",
    "\u0439",
    "\u0438\u0306",
    "\u0438\u0306\u0416",
    "e\u0301",
    "A\u0301",
    "A\u0301\u0416",
    "1\u03b12",
    "\u03b11",
    "\u04163",
    "(\u03b1)",
    "[\u03b1]",
    "(\u05e9)",
    "\u05e9(",
    "A,\u03b1,",
    "A;\u03b1;",
    "\u20ab",
    "\u20ab\u20ac",
    "\u20ac\u03b1",
    "\u200e\u03b1",
    "\u03b1\u200f",
    "\u03b1\u200b\u0416",
    "\u200d",
    "A\u200dB",
    "\ue000\u03b1",
    "\ue000",
    "A\ue000B",
    "\u0378",
    "\u0378\u03b1",
    "\u03b1\u0378\u03b1",
    "\u0378\u0379",
    "\U000104a0",
    "\U000104a0\u03b1",
    "\u1946\u0378",
    "\u2000\u03b1",
    "\u3000\u03b1",
    "\u00a0\u03b1",
    "\u00ad\u03b1",
    "\ufb01\u0416",
    "\ufb01",
    "\u2011\u2010",
    "\u2070\u2160",
    "\u0101\u0153",
    "a\u0101\u03b1",
    "\u0531\u0561",
    "\u10d0\u0531",
    "\u0f40\u0f41",
    "\u1000\u1031",
    "\ua000\ua001",
    "\u1820\u1821",
    "\u0780\u07a6",
    "\u0710\u0712",
    "\u13a0\u13a1",
    "\u1200\u1201",
    "\u1980\u1981",
    "\u1950\u1951",
    "\ua840\ua841",
    "\ua984\ua985",
    "\u1780\u17d2\u1781",
    "\u0e81\u0e82",
    "\x01",
    "\x01\u03b1",
    "\u03b1\x01\u0416",
    "\u05e9\x01",
    "\t\u03b1",
)
# One character for each of Windows' fonts that lends any, in two orders.
ALL = (
    "\u03b1\u05e9\u0e44\u0e81\u0928\u0f40\u1000\uac01\u13a0\u1820\u1200\u1980\u1950\ua840\ua984\ua000"
    "\u0780\u0710\u2713\u263a\u3044\U00010d00\U00020000\U00030000"
)
PARTS = (
    *"AB 1,(-\u2013\u00e9\u20ac\u00a0\u2192\u2190\u263a\u2713",
    *"\u03b1\u03b2\u0416\u0439\u0101\u20ab\u0378\ue000\x01\t\u200e\u200b\u200d\u00ad",
    *"\u05d0\u05e9\u0628\u0639\u0631\u0e01\u0e44\u0e17\u0915\u0928\u0f40\u1000\ua000\u0531\u0710",
    *"\u3042\u3044\u4e00\u6f22\uac00\ud55c\U0001f600\U00020000\U000104a0",
    "e\u0301",
    "\u0438\u0306",
    "\u05e9\u05b0",
)


def mixed(count):
    """Texts of some parts by chance, always the same."""
    chance = random.Random(851)
    return ["".join(chance.choice(PARTS) for _ in range(chance.randint(2, 6))) for _ in range(count)]


# As people write them, with spaces that have no width, joiners and signs.
SENTENCES = (
    "สวัสดี​ครับ",
    "ราคา 100 บาท",
    "អក្សរ​ខ្មែរ",
    "អក្សរ ខ្មែរ។",
    "می‌خواهم",
    "مرحبا، 12 كتاب.",
    "שלום, עולם!",
    "מחיר: ₪ 50",
    "שָׁלוֹם",
    "नमस्ते दुनिया।",
    "क्‍ष क्‌ष",
    "বাংলা ভাষা",
    "தமிழ் 3 மொழி",
    "မြန်မာ စာ။",
    "བོད་ཡིག།",
    "ລາວ ພາສາ",
    "සිංහල භාෂාව",
    "한국어 문장, 3개.",
    "日本語の文章、テスト。",
    "中文 文字，12 个。",
    "Привет, мир! № 5",
    "Γειά σου κόσμε;",
    "ქართული ენა",
    "Հայերեն լեզու",
    "አማርኛ ፊደል።",
    "ᠠᠢ ᠨᠠ",
    "naïve café — “AB”…",
    "€ 5, £ 3, ₹ 100",
    "x² ≤ 4 ≠ ∞",
    "½ × ¾ = 37.5 %",
    "A → B, ← A",
    "• A • B",
    "☑ A ☐ B",
    "👨‍👩‍👧 A",
    "❤️ A 👍🏽",
    "🇬🇧 B",
    "1️⃣ A",
    "α₁ + β² = γ",
    "Łódź řeč",
    "Tiếng Việt ₫ 5",
)
TEXTS = *TEXTS, ALL, ALL[::-1], *SENTENCES, *mixed(400)
SIZES = {"outline": -40, "strikes": 14, "strokes": -40}


def fonts():
    """The family and bytes of each font."""
    letters = {name: GLYPHS[name] for name in (".notdef", "space", "A", "B")}
    some = {f"uni{ord(one):04X}": (ord(one), *GLYPHS["A"][1:]) for one in SOME}
    outlines = [*zip(OUTLINES, (letters, letters | some), strict=True)]
    upright = zip(UPRIGHT, (letters, letters | some), strict=True)
    others = controls.fonts()
    return (
        {name: font_bytes(name, glyphs, "") for name, glyphs in outlines}
        | {name: font_bytes(name, glyphs, "", pages=0b101 | 1 << 17) for name, glyphs in upright}
        | {name: others[name] for name in BITMAPS}
    )


def height(family):
    return SIZES["strikes" if family in controls.BITMAPS else "strokes" if family in controls.VECTORS else "outline"]


def cases():
    """Each font, whether it is asked for with an @ for vertical text, the turn and the text."""
    return [
        (family, vertical, turn, text)
        for family, vertical in (
            *((family, False) for family in (*OUTLINES, *BITMAPS)),
            *((family, vertical) for family in UPRIGHT for vertical in (False, True)),
        )
        for turn in TURNS
        for text in TEXTS
    ]
