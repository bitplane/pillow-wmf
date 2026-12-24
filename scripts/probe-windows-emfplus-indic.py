"""Ask GDI+ which glyphs it makes of texts in the scripts of India and where it puts them, and GDI of the same.

The fonts have a glyph for each character of the nine blocks whose only ink is a column of pixels, the bits of the
glyph's number over a foot, so that a picture of a text tells its glyphs and their order. ``FONTS`` differ in the forms
that they have and in what they call a mark. ``texts.json`` has the names of the glyphs by number and the texts drawn
in each script, and ``plus-FONT-TAG-N.png`` and ``gdi-FONT-TAG-N.png`` have them drawn by DrawString and ExtTextOutW,
one to a cell. ``driver-FONT-TAG-N.png`` has driver strings of single characters and pairs.

``direct-FONT.json.gz`` has for more texts, and for words in Noto fonts, what DirectWrite and Uniscribe themselves say:
for each run its place, script, glyphs, clusters, advances and offsets, or an error. The fonts' em is 1000 units there.

Windows shapes these scripts only in a font that has another layout table beside GSUB: without one (run 51571407117)
DrawString left every character its glyph, and GDI took another font.
"""

import argparse
import ctypes
import gzip
import importlib
import json
import random
import sys
import traceback
import unicodedata
import urllib.request
from contextlib import contextmanager
from ctypes import wintypes
from functools import cache
from itertools import product
from pathlib import Path

import emfplus_fonts
import windows_wmf_render as native
from kerning_font import font_bytes
from PIL import Image

SCRIPTS = {
    "dev2": 0x900,
    "bng2": 0x980,
    "gur2": 0xA00,
    "gjr2": 0xA80,
    "ory2": 0xB00,
    "tml2": 0xB80,
    "tel2": 0xC00,
    "knd2": 0xC80,
    "mlm2": 0xD00,
}
OLDER = dict(zip(SCRIPTS, ("deva", "beng", "guru", "gujr", "orya", "taml", "telu", "knda", "mlym"), strict=True))
# Scripts of other engines, for the widths of their marks: the blocks and a letter and the virama of each.
OTHER_SCRIPTS = {
    "sinh": (0xD80, 0xE00, "\u0d9a\u0dca"),
    "khmr": (0x1780, 0x1800, "\u1780\u17d2"),
    "mym2": (0x1000, 0x10A0, "\u1000\u1039"),
}
OTHERS = "A3-\xa0\u0301\u034f\u200b\u200c\u200d\u2060\u25cc"
# Vowel signs before the consonant, and of two parts.
BEFORE = dict(zip(SCRIPTS, "\u093f\u09bf\u0a3f\u0abf\u0b47\u0bc6\u0c3f\u0cbf\u0d46", strict=True))
SPLIT = dict(zip(SCRIPTS, "\u094b\u09cb\u0a4b\u0acb\u0b4b\u0bca\u0c48\u0cca\u0d4a", strict=True))
EM, UNIT, BITS, FOOT = 20, 50, 10, 1  # Pixels, units of the font in one, and pixels of a glyph's column.
CELL, ROWS, COLUMNS = (72, 16), 128, 28
PAGE = CELL[0] * COLUMNS, CELL[1] * ROWS + 16
# Places in each block.
KA, GA, YA, RA, LA, VA, SSA, NUKTA, VIRAMA = 0x15, 0x17, 0x2F, 0x30, 0x32, 0x35, 0x37, 0x3C, 0x4D

# The forms of consonants with a virama. Those that real fonts have, where Telugu and Kannada have one below for all
# consonants, and Telugu a reph only before a joiner.
FORMS = {
    "dev2": {"rphf": [RA], "blwf": [RA], "half": [KA, YA]},
    "bng2": {"rphf": [RA], "blwf": [RA], "half": [KA], "pstf": [YA]},
    "gur2": {"blwf": [RA, VA], "pstf": [YA]},
    "gjr2": {"rphf": [RA], "blwf": [RA], "half": [KA, YA]},
    "ory2": {"rphf": [RA], "blwf": [KA, RA, LA, SSA], "pstf": [YA]},
    "tml2": {},
    "tel2": {"rphf": [RA], "blwf": [KA, YA, RA, LA, VA, SSA]},
    "knd2": {"rphf": [RA], "blwf": [KA, YA, RA, LA, VA, SSA]},
    "mlm2": {"pref": [RA], "blwf": [LA], "pstf": [YA, VA]},
}
EVERY = {tag: {"rphf": [RA], "pref": [RA], "blwf": [LA], "half": [KA, YA], "pstf": [YA, VA]} for tag in SCRIPTS}
# Fonts with a single feature for consonants after the base, or with two, as one may count only beside another.
SINGLE = {
    " ".join(features): {tag: {feature: [YA if feature == "pstf" else RA] for feature in features} for tag in SCRIPTS}
    for features in (
        ("pref",),
        ("blwf",),
        ("pstf",),
        ("pref", "blwf"),
        ("pref", "pstf"),
        ("pref", "rphf"),
        ("pref", "half"),
    )
}
# For each font its forms, whether these have the virama after the consonant, whether its scripts have their older
# names, whether the signs and forms are marks for it, and the table it lacks.
FONTS = {
    "real": (FORMS, False, False, False, None),
    "every": (EVERY, False, False, False, None),
    "after": (EVERY, True, False, False, None),
    "old": (EVERY, True, True, False, None),
    "marks": (FORMS, False, False, True, None),
    "no-gdef": (FORMS, False, False, False, "GDEF"),
    "no-gpos": (FORMS, False, False, True, "GPOS"),
}
DRAWN_FONTS = tuple(FONTS)
FONTS |= {name: (forms, False, False, False, None) for name, forms in SINGLE.items()}
FULL = "real", "every"
NOTO = "https://raw.githubusercontent.com/notofonts/noto-fonts/v20201206-phase3/hinted/ttf/{0}/{0}-Regular.ttf"
WORDS = {
    "Devanagari": "हिन्दी संस्कृत क्षेत्र ज्ञान प्रार्थना राष्ट्र श्री कर्मों स्त्री विद्यार्थी अर्द्ध ट्रेन कृष्ण ऊर्जा रुपये हूँ ऽत्र र्‍य",
    "Bengali": "বাংলা স্বাধীনতা কর্ম জ্ঞান প্রশ্ন ক্ষুদ্র ঐতিহ্য কোথায় বৌদ্ধ স্ত্রী র‍্যাব উৎসব চাঁদ দুঃখ সূর্য কর্তৃক ঽত ৰ্ক",
    "Gurmukhi": "ਪੰਜਾਬੀ ਸ੍ਰੀ ਪ੍ਰਧਾਨ ਗੁਰਮੁਖੀ ਕਿੱਥੇ ਸਿੰਘ ਪੜ੍ਹਨਾ ਸ੍ਵੈ ਦਿਨ ਇੱਕ",
    "Gujarati": "ગુજરાતી સ્વતંત્રતા ક્ષેત્ર કર્મ જ્ઞાન પ્રશ્ન કૃષ્ણ શ્રી રાષ્ટ્રીય કિર્તિ ઑફિસ",
    "Oriya": "ଓଡ଼ିଆ ସ୍ୱାଧୀନତା କ୍ଷେତ୍ର କର୍ମ ସୂର୍ଯ୍ୟ ବିଦ୍ୟା ଲୋକ ପୌର ଭୈରବ ପ୍ରଶ୍ନ ୱାଡ଼ ଶ୍ରୀ ଜ୍ଞାନ",
    "Tamil": "தமிழ் ஸ்ரீ கொண்டு பௌர்ணமி மொழி க்ஷேத்திரம் நேரம் கை யானை போகிறேன் ஃபோன் பூங்கா",
    "Telugu": "తెలుగు స్వాతంత్ర్యం రాష్ట్రం కృష్ణ క్షేత్రం జ్ఞానం ప్రశ్న మైదానం కొత్త పౌర్ణమి సూర్యుడు శ్రీ స్త్రీ ర్‍య",
    "Kannada": "ಕನ್ನಡ ಸ್ವಾತಂತ್ರ್ಯ ರಾಷ್ಟ್ರ ಕರ್ಮ ಸೂರ್ಯ ಕ್ಷೇತ್ರ ಜ್ಞಾನ ಕೋಟಿ ಶ್ರೀ ಕೃಷ್ಣ ಪ್ರಶ್ನೆ ಮೈಸೂರು ರ‍್ಯಾಲಿ",
    "Malayalam": "മലയാളം സ്വാതന്ത്ര്യം കേരളം പൊന്ന് ക്ഷേത്രം പ്രശ്നം ത്ര ക്രിസ്തു കൃഷ്ണൻ സൂര്യൻ വിദ്യ ശ്രീ സ്ത്രീ പൗരൻ അവൻ ക്ലാസ് കൊല്ലം പ്രേമം",
    "Sinhala": "සිංහල ශ්‍රී ලංකාව ක්ෂේත්‍ර කොළඹ සූර්‍ය ධර්මය විද්‍යාව කර්‍ම",
}

# Where each character x stands: with ka, ra, ya, la, virama, nukta, a sign s above, a vowel sign a after and one i
# before the consonant, a joiner J and a non-joiner j.
CONTEXTS = (
    "x kx xk kax kix xa xi kxa kvx kvxv kxv kxvk xvk xJ xj kxJ kxj kaxJ kaxj kJx kjx kvJx kvjx rvx xx kxx xn sx ksx kxs"
    " xki kxk kvrx kvyx kvlx rvkx xvr xvrx xvri xvra xvJk"
)


def assigned(start, end=None):
    codes = range(start, end or start + 0x80)
    return [chr(code) for code in codes if unicodedata.category(chr(code)) != "Cn"]


def glyph_name(character):
    return f"u{ord(character):04X}"


def font(name):
    """The glyphs of a font, whose places are their numbers, its features, and those glyphs that it calls marks."""
    forms, after, older, _, without = FONTS[name]
    glyphs = {".notdef": None, "space": 0x20, "anchored": None}
    glyphs |= {glyph_name(character): ord(character) for character in OTHERS}
    tags = OLDER if older else {tag: tag for tag in SCRIPTS}
    rules = {}
    for tag, start in SCRIPTS.items():
        glyphs |= {glyph_name(character): ord(character) for character in assigned(start)}
        ka, ra, ssa, nukta, virama = (f"u{start + place:04X}" for place in (KA, RA, SSA, NUKTA, VIRAMA))
        wanted = [
            ("nukt", (ka, nukta), "nukta"),
            ("akhn", (ka, virama, ssa), "k_ssa"),
            ("haln", (ka, virama), "halant"),
        ]
        for feature, places in forms[tag].items():
            for place in places:
                parts = [f"u{start + place:04X}", virama]
                if feature not in ("rphf", "half") and not after:
                    parts.reverse()
                if feature == "rphf" and tag == "tel2" and forms is FORMS:
                    parts.append("u200D")
                wanted.append((feature, parts, f"{feature}.{place:02X}"))
        for feature, parts, form in wanted:
            if all(part in glyphs for part in parts):
                glyphs[f"{tag}.{form}"] = None
                rules.setdefault(feature, []).append(f"script {tags[tag]}; sub {' '.join(parts)} by {tag}.{form};")
    systems = "".join(f"languagesystem {tag} dflt;\n" for tag in ("DFLT", *tags.values()))
    features = "".join(f"feature {name} {{ {' '.join(found)} }} {name};\n" for name, found in rules.items())
    signs = [name for name, code in glyphs.items() if code and unicodedata.category(chr(code))[0] == "M"]
    signs += [name for name in glyphs if name.partition(".")[2][:4] in ("rphf", "pref", "blwf", "pstf")]
    signs += [f"u{start + GA:04X}" for start in SCRIPTS.values() if chr(start + GA) in assigned(start)]
    return glyphs, systems + features + placed(glyphs, signs if FONTS[name][3] else (), without), signs


def placed(glyphs, signs, without):
    """What a font has beside its substitutions: an anchor for a glyph that no text has, and the classes of glyphs."""
    features = ""
    if without != "GPOS":
        features += "markClass anchored <anchor 0 0> @TOP;\n"
        features += "feature abvm { pos base u0041 <anchor 0 500> mark @TOP; } abvm;\n"
    marks = {"anchored", *signs}
    bases = " ".join(name for name in glyphs if name not in (".notdef", "space", *marks))
    return features + f"table GDEF {{ GlyphClassDef [{bases}], , [{' '.join(sorted(marks))}], ; }} GDEF;\n"


def family(name):
    return f"Pillow WMF Indic {name.title()}"


def numbered_font_bytes(name):
    """A font. Its glyphs have an ink of several boxes, which those of ``font_bytes`` don't."""
    glyphs, features, _ = font(name)
    return numbered(family(name), glyphs, features, FONTS[name][4])


def numbered(family, glyphs, features, without=None, unicode=(0, *range(15, 24)), more_unicode=()):
    from io import BytesIO

    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont

    assert len(glyphs) < 1 << BITS
    boxes = {name: (code, 3 * UNIT, (0, 0, UNIT, UNIT)) for name, code in glyphs.items()}
    boxes["space"] = 0x20, 3 * UNIT, None
    ranges, more = sum(1 << bit for bit in unicode), sum(1 << bit for bit in more_unicode)
    # Features without a rule for positions make no GPOS to leave out.
    without = (without,) if without == "GDEF" else ()
    data = font_bytes(family, boxes, features, unicode=ranges, more_unicode=more, pages=1, without=without)
    result = TTFont(BytesIO(data))
    for number, name in enumerate(glyphs):
        if name == "space":
            continue
        pen = TTGlyphPen(None)
        for bottom in (0, *(bit + FOOT for bit in range(BITS) if number >> bit & 1)):
            corners = (0, bottom), (0, bottom + 1), (1, bottom + 1), (1, bottom)
            pen.moveTo((corners[0][0] * UNIT, corners[0][1] * UNIT))
            for x, y in corners[1:]:
                pen.lineTo((x * UNIT, y * UNIT))
            pen.closePath()
        result["glyf"][name] = pen.glyph()
    stream = BytesIO()
    result.save(stream)
    return stream.getvalue()


OTHER_FAMILY = "Pillow WMF Indic Beside"


def other_font():
    """The glyphs and features of a font of ``OTHER_SCRIPTS``, whose marks have a width."""
    glyphs = {".notdef": None, "space": 0x20, "anchored": None}
    glyphs |= {glyph_name(character): ord(character) for character in OTHERS}
    rules = []
    for tag, (start, end, (letter, virama)) in OTHER_SCRIPTS.items():
        glyphs |= {glyph_name(character): ord(character) for character in assigned(start, end)}
        glyphs[f"{tag}.below"] = None
        rules.append(f"script {tag}; sub {glyph_name(virama)} {glyph_name(letter)} by {tag}.below;")
    features = "".join(f"languagesystem {tag} dflt;\n" for tag in ("DFLT", *OTHER_SCRIPTS))
    features += f"feature blwf {{ {' '.join(rules)} }} blwf;\n"
    signs = [name for name, code in glyphs.items() if code and unicodedata.category(chr(code))[0] == "M"]
    # Two letters that the font calls marks.
    return glyphs, features + placed(glyphs, [*signs, "khmr.below", "u0D9C", "u1002"], None)


def other_font_bytes():
    glyphs, features = other_font()
    return numbered(OTHER_FAMILY, glyphs, features, unicode=(0,), more_unicode=(73 - 64, 74 - 64, 80 - 64))


def other_texts(tag):
    start, end, (letter, virama) = OTHER_SCRIPTS[tag]
    contexts = "{0}", "{1}{0}", "{1}{0}{1}", "{1}{0}{0}", "{1}{2}{1}{0}{1}"
    return [context.format(x, letter, virama) for x in assigned(start, end) for context in contexts]


@cache
def texts(tag, *, full=True):
    """Every character in some contexts, all texts of up to three of an alphabet, and longer ones at random."""
    start = SCRIPTS[tag]
    letters = assigned(start)
    ka, ya, ra, la, va, ssa, nukta, virama = (chr(start + x) for x in (KA, YA, RA, LA, VA, SSA, NUKTA, VIRAMA))
    aa, before = chr(start + 0x3E), BEFORE[tag]
    names = {"k": ka, "y": ya, "l": la, "a": aa, "i": before, "v": virama, "J": "\u200d", "j": "\u200c", "r": ra}
    names |= {"n": nukta, "s": chr(start + 2)}
    found = {}
    for character in (*letters, *OTHERS, "\u0964"):
        signs = names | {"x": character}
        found.update(dict.fromkeys("".join(map(signs.get, context)) for context in CONTEXTS.split()))
    places = 0x05, 0x02, 0x03, 0x41, 0x47, 0x3D, 0x66
    alphabet = [ka, virama, ra, ya, la, va, ssa, nukta, aa, before, SPLIT[tag], *(chr(start + at) for at in places)]
    alphabet = [character for character in dict.fromkeys(alphabet) if character in letters] + ["\u200c", "\u200d"]
    if full:
        for length in (2, 3):
            found.update(dict.fromkeys(map("".join, product(alphabet, repeat=length))))
        # A vowel sign may make another vowel of the one before it, and one of two parts follow a conjunct.
        signs = [character for character in letters if unicodedata.category(character)[0] == "M"]
        vowels = [*letters[4:0x12], *(character for character in letters if ord(character) - start in (0x60, 0x61))]
        vowels += [character for character in letters if ord(character) - start in range(0x72, 0x78)]
        between = "", nukta, virama + ra, "\u200d"
        found.update(dict.fromkeys(map("".join, product(vowels, between, signs))))
        found.update(dict.fromkeys(ka + virama + ssa + sign + end for sign in signs for end in ("", signs[0])))
    chance = random.Random(533)
    weights = [5, 9, *(3 for _ in alphabet[2:])]
    for _ in range(4000 if full else 1500):
        found["".join(chance.choices(alphabet, weights, k=chance.randint(3, 8)))] = None
    missing = {name for name in names.values() if start <= ord(name) < start + 0x80} - set(letters)
    return [text for text in found if not missing.intersection(text)]


def noto_texts(script):
    """Words, their parts, and texts at random of the letters that they have and others."""
    words = WORDS[script].split()
    start = ord(words[0][0]) & ~0x7F
    letters, virama = assigned(start), chr(start + (0x4A if script == "Sinhala" else 0x4D))
    common = "".join(words)
    chance = random.Random(674)
    found = dict.fromkeys(
        word[at:end] for word in words for at in range(len(word)) for end in range(at + 1, len(word) + 1)
    )
    # All pairs of consonants, and vowel signs at the start of a word after other characters.
    consonants = [character for character in letters if (ord(character) - start) in range(0x15, 0x3A)]
    if script != "Sinhala":
        sign = BEFORE[next(tag for tag, block in SCRIPTS.items() if block == start)]
        for one, other in product(consonants, repeat=2):
            found |= dict.fromkeys((one + virama + other, one + virama + other + sign))
        for before in (
            " ",
            "-",
            "3",
            "\u00a0",
            "(",
            "A ",
            consonants[0],
            consonants[0] + " ",
            consonants[0] + "\u200c",
        ):
            found |= dict.fromkeys((before + consonants[0] + sign, before + consonants[0] + virama + other + sign))
    for _ in range(3000):
        parts = [chance.choice(chance.choice((common, letters, virama))) for _ in range(chance.randint(2, 7))]
        found["".join(parts)] = None
    return list(found)


def pages(count):
    size = ROWS * COLUMNS
    for first in range(0, count, size):
        places = ((4 + at % COLUMNS * CELL[0], at // COLUMNS * CELL[1]) for at in range(size))
        yield first // size, list(zip(range(first, min(first + size, count)), places, strict=False))


def save(image, path):
    image.convert("L").point(lambda value: 255 * (value > 127)).convert("1").save(path, optimize=True)


def surface_image(bits):
    return Image.frombuffer("RGB", PAGE, ctypes.string_at(bits, PAGE[0] * PAGE[1] * 4), "raw", "BGRX", 0, 1)


HANDLE, REAL = native.HANDLE, ctypes.c_float


class Rect(ctypes.Structure):
    _fields_ = [(name, REAL) for name in ("x", "y", "width", "height")]


class Point(ctypes.Structure):
    _fields_ = [(name, REAL) for name in ("x", "y")]


API = {
    "GdipCreateFont": (HANDLE, REAL, ctypes.c_int, ctypes.c_int, native.HANDLE_OUT),
    "GdipDeleteFont": (HANDLE,),
    "GdipCreateSolidFill": (ctypes.c_uint, native.HANDLE_OUT),
    "GdipDeleteBrush": (HANDLE,),
    "GdipSetTextRenderingHint": (HANDLE, ctypes.c_int),
    "GdipStringFormatGetGenericTypographic": (native.HANDLE_OUT,),
    "GdipCloneStringFormat": (HANDLE, native.HANDLE_OUT),
    "GdipDeleteStringFormat": (HANDLE,),
    "GdipSetStringFormatFlags": (HANDLE, ctypes.c_int),
    "GdipDrawString": (HANDLE, ctypes.c_wchar_p, ctypes.c_int, HANDLE, ctypes.POINTER(Rect), HANDLE, HANDLE),
    "GdipDrawDriverString": (
        HANDLE, ctypes.c_wchar_p, ctypes.c_int, HANDLE, HANDLE, ctypes.POINTER(Point), ctypes.c_int, HANDLE,
    ),
    "GdipFlush": (HANDLE, ctypes.c_int),
}  # fmt: skip
NO_FALLBACK_WRAP_CLIP = 0x400 | 0x1000 | 0x4000
GRID_FITTED = 1
CMAP_LOOKUP_REALIZED = 1 | 4


# The flags of the format, None for those that it has, and whether GDI+ draws on a device context or on a bitmap.
SETUPS = tuple(product((NO_FALLBACK_WRAP_CLIP, None), (True, False)))


@contextmanager
def drawing(gdiplus, graphics, name, flags):
    """What draws a string of a font family at a place with GDI+, and what a driver string."""
    typographic = HANDLE()
    gdiplus("GdipStringFormatGetGenericTypographic", ctypes.byref(typographic))
    with (
        gdiplus.created("GdipCreateFontFamilyFromName", name, None, delete="GdipDeleteFontFamily") as family,
        gdiplus.created("GdipCreateFont", family, EM, 0, 2, delete="GdipDeleteFont") as font,
        gdiplus.created("GdipCreateSolidFill", 0xFF000000, delete="GdipDeleteBrush") as brush,
        gdiplus.created("GdipCloneStringFormat", typographic, delete="GdipDeleteStringFormat") as layout,
    ):
        if flags is not None:
            gdiplus("GdipSetStringFormatFlags", layout, flags)
        gdiplus("GdipSetTextRenderingHint", graphics, GRID_FITTED)

        def string(text, x, y):
            rect = Rect(x, y, 0, 0)
            gdiplus("GdipDrawString", graphics, text, len(text), font, ctypes.byref(rect), layout, brush)

        def driver(text, x, y):
            at = Point(x, y + 12)
            count = len(text)
            gdiplus(
                "GdipDrawDriverString",
                graphics, text, count, font, brush, ctypes.byref(at), CMAP_LOOKUP_REALIZED, None,
            )  # fmt: skip

        yield {"plus": string, "driver": driver}


def drawn_page(gdiplus, family, name, rows, cells, setup):
    """A page of texts, and the status of those that GDI+ fails to draw."""
    flags, on_context = setup
    failed = {}

    def draw(graphics):
        with drawing(gdiplus, graphics, family, flags) as draws:
            for at, (x, y) in cells:
                try:
                    draws[name](rows[at], x, y)
                except native.GdiplusError as error:
                    failed[at] = error.status

    if on_context:
        return native.gdiplus_render_window(gdiplus, *PAGE, draw), failed
    return native.gdiplus_render(gdiplus, *PAGE, draw), failed


def working_setup(gdiplus):
    """The first setup that draws letters without marks, and what the others do."""
    controls = ["A", "A3", *(chr(start + KA) for start in SCRIPTS.values())]
    results = {}
    for setup in SETUPS:
        image, failed = drawn_page(gdiplus, family("real"), "plus", controls, next(pages(len(controls)))[1], setup)
        results[setup] = len(failed) + (image.convert("L").getextrema()[0] > 127) * len(controls)
        print(f"setup {setup}: failed {failed}, ink {image.convert('L').getextrema()}", flush=True)
    return min(SETUPS, key=results.get)


def clear(bits):
    ctypes.memset(bits, 255, PAGE[0] * PAGE[1] * 4)


def drawn_by_gdiplus(output):
    failures = {}
    with native.gdiplus_session(api=API) as gdiplus:
        setup = working_setup(gdiplus)
        for font_name, tag in product(DRAWN_FONTS, SCRIPTS):
            native.check_gdiplus_family(gdiplus, family(font_name))
            found, ka = texts(tag, full=font_name in FULL), chr(SCRIPTS[tag] + KA)
            singles = [text for text in found if len(text) == 1 or (len(text) == 2 and text[0] == ka)]
            kinds = [("plus", found), ("driver", singles)] if font_name in ("real", "marks") else [("plus", found)]
            for kind, rows in kinds:
                name = f"{kind}-{font_name}-{tag}"
                failed = failures[name] = {}
                for number, cells in pages(len(rows)):
                    image, statuses = drawn_page(gdiplus, family(font_name), kind, rows, cells, setup)
                    failed |= statuses
                    save(image, output / f"{name}-{number}.png")
                print(f"{name}: {len(rows)} texts, {len(failed)} failed", flush=True)
                (output / "failures.json").write_text(json.dumps(failures))


def drawn_by_gdi(output):
    ptr, integer, text_type = ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p
    with native.reference_surface(*PAGE) as (gdi, dc, bits):
        out = native.bind(gdi, "ExtTextOutW", integer, ptr, integer, integer, integer, ptr, text_type, integer, ptr)
        for font_name in DRAWN_FONTS:
            with selected(gdi, dc, family(font_name), -EM):
                for tag in SCRIPTS:
                    found = texts(tag, full=font_name in FULL)
                    for number, cells in pages(len(found)):
                        clear(bits)
                        for at, (x, y) in cells:
                            native.check(out(dc, x, y, 0, None, found[at], len(found[at]), None), "ExtTextOutW")
                        save(surface_image(bits), output / f"gdi-{font_name}-{tag}-{number}.png")
            print(f"gdi {font_name}", flush=True)


@contextmanager
def selected(gdi, dc, name, height):
    ptr, integer, text_type = ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p
    create = native.bind(gdi, "CreateFontW", ptr, *(integer,) * 5, *(wintypes.DWORD,) * 8, text_type)
    select, delete = native.bind(gdi, "SelectObject", ptr, ptr, ptr), native.bind(gdi, "DeleteObject", integer, ptr)
    face = native.bind(gdi, "GetTextFaceW", integer, ptr, integer, text_type)
    native.bind(gdi, "SetBkMode", integer, ptr, integer)(dc, 1)
    handle = native.check(create(height, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 3, 0, name), "CreateFontW")
    previous = select(dc, handle)
    try:
        found = ctypes.create_unicode_buffer(64)
        face(dc, 64, found)
        if found.value != name:
            raise RuntimeError(f"Windows takes {found.value!r} for {name!r}")
        yield
    finally:
        select(dc, previous)
        delete(handle)


class Analysis(ctypes.Structure):
    _fields_ = [("script", ctypes.c_uint16), ("shapes", ctypes.c_int)]


class Offset(ctypes.Structure):
    _fields_ = [("advance", REAL), ("ascender", REAL)]


UINT, SHORTS = wintypes.UINT, ctypes.POINTER(ctypes.c_uint16)
ANALYSIS = ctypes.POINTER(Analysis)
UINTS, WIDE, POINTER = ctypes.POINTER(UINT), ctypes.c_wchar_p, ctypes.c_void_p


class Callbacks:
    """An object whose methods DirectWrite calls: the text to analyse, and what takes the scripts found in it."""

    def __init__(self, methods):
        prototype = ctypes.WINFUNCTYPE
        self.kept = [prototype(ctypes.c_long, POINTER, POINTER, POINTER)(self.query)]
        self.kept += [prototype(ctypes.c_ulong, POINTER)(lambda _: 1) for _ in range(2)]
        self.kept += [prototype(result, POINTER, *types)(call) for call, result, types in methods]
        self.table = (POINTER * len(self.kept))(*(ctypes.cast(call, POINTER) for call in self.kept))
        self.object = POINTER(ctypes.addressof(self.table))
        self.pointer = ctypes.addressof(self.object)

    def query(self, this, _, result):
        ctypes.cast(result, ctypes.POINTER(POINTER))[0] = this
        return 0


class Analyzer:
    """DirectWrite's own analysis of texts."""

    def __init__(self, factory):
        self.analyzer = factory.get(21)  # CreateTextAnalyzer
        self.factory, self.runs, self.text = factory, [], None
        long = ctypes.c_long
        self.locale = ctypes.create_unicode_buffer("en-us")
        self.source = Callbacks([
            (self._text_at, long, (UINT, ctypes.POINTER(POINTER), UINTS)),
            (self._text_before, long, (UINT, ctypes.POINTER(POINTER), UINTS)),
            (lambda _: 0, ctypes.c_int, ()),
            (self._locale, long, (UINT, UINTS, ctypes.POINTER(POINTER))),
            (self._numbers, long, (UINT, UINTS, ctypes.POINTER(POINTER))),
        ])  # fmt: skip
        self.sink = Callbacks([
            (self._script, long, (UINT, UINT, ANALYSIS)),
            (lambda *_: 0, long, (UINT, UINT, POINTER)),
            (lambda *_: 0, long, (UINT, UINT, ctypes.c_uint8, ctypes.c_uint8)),
            (lambda *_: 0, long, (UINT, UINT, POINTER)),
        ])  # fmt: skip
        self.scripts = cache(self._scripts)

    def _text_at(self, _, place, text, count):
        left = len(self.text) - 1 - place
        text[0] = ctypes.addressof(self.text) + 2 * place if left > 0 else None
        count[0] = max(left, 0)
        return 0

    def _text_before(self, _, place, text, count):
        text[0], count[0] = ctypes.addressof(self.text) if place else None, place
        return 0

    def _locale(self, _, place, count, name):
        count[0], name[0] = len(self.text) - 1 - place, ctypes.addressof(self.locale)
        return 0

    def _numbers(self, _, place, count, result):
        count[0], result[0] = len(self.text) - 1 - place, None
        return 0

    def _script(self, _, place, count, analysis):
        self.runs.append((place, count, analysis[0].script, analysis[0].shapes))
        return 0

    def _scripts(self, text):
        # The characters here are all of the basic plane, one unit each.
        self.text, self.runs = ctypes.create_unicode_buffer(text), []
        types = POINTER, UINT, UINT, POINTER
        self.analyzer.call(3, self.source.pointer, 0, len(text), self.sink.pointer, types=types)
        return tuple(self.runs)

    @contextmanager
    def face(self, path):
        file = self.factory.get(7, str(path), None, types=(WIDE, POINTER))  # CreateFontFileReference
        types = ctypes.c_int, UINT, ctypes.POINTER(POINTER), UINT, ctypes.c_int
        with file, self.factory.get(9, 1, 1, ctypes.byref(file.pointer), 0, 0, types=types) as face:  # CreateFontFace
            yield face

    def shaped(self, face, text):
        """For each run its place and script, and its glyphs, clusters, advances and offsets, or an error."""
        result = []
        for start, count, *script in self.scripts(text):
            try:
                result.append([start, script[0], *self._run(face, text[start : start + count], Analysis(*script))])
            except OSError as error:
                result.append([start, script[0], f"{error.winerror & 0xFFFFFFFF:#x}"])
        return result

    def _run(self, face, text, analysis):
        count, size, found = len(text), 3 * len(text) + 16, UINT()
        clusters, kinds, glyphs, traits = ((ctypes.c_uint16 * n)() for n in (count, count, size, size))
        common = UINT, POINTER, wintypes.BOOL, wintypes.BOOL, ANALYSIS, WIDE
        self.analyzer.call(
            7,  # GetGlyphs
            text, count, face.pointer, False, False, ctypes.byref(analysis), "en-us", None, None, None, 0, size,
            clusters, kinds, glyphs, traits, ctypes.byref(found),
            types=(WIDE, *common, POINTER, POINTER, POINTER, UINT, UINT, SHORTS, SHORTS, SHORTS, SHORTS, UINTS),
        )  # fmt: skip
        advances, offsets = (REAL * size)(), (Offset * size)()
        self.analyzer.call(
            8,  # GetGlyphPlacements
            text, clusters, kinds, count, glyphs, traits, found, face.pointer, 1000.0, False, False,
            ctypes.byref(analysis), "en-us", None, None, 0, advances, offsets,
            types=(
                WIDE, SHORTS, SHORTS, UINT, SHORTS, SHORTS, UINT, POINTER, REAL, wintypes.BOOL, wintypes.BOOL,
                ANALYSIS, WIDE, POINTER, POINTER, UINT, ctypes.POINTER(REAL), ctypes.POINTER(Offset),
            ),
        )  # fmt: skip
        places = [[round(offset.advance, 2), round(offset.ascender, 2)] for offset in offsets[: found.value]]
        return list(glyphs[: found.value]), list(clusters), [round(x, 2) for x in advances[: found.value]], places


def asked_directly(output, files):
    """The answers of DirectWrite and Uniscribe for each of the font files, by its name, family and texts."""
    indic = importlib.import_module("probe-windows-indic")
    with emfplus_fonts.DirectWrite() as factory, native.reference_surface(16, 16) as (gdi, dc, _):
        analyzer = Analyzer(factory)
        for name, (path, family_name, rows) in files.items():
            answers = {"texts": rows}
            for engine in ("directwrite", "uniscribe"):
                try:
                    if engine == "directwrite":
                        with analyzer.face(path) as face:
                            answers[engine] = [analyzer.shaped(face, text) for text in rows]
                    else:
                        with selected(gdi, dc, family_name, -1000):
                            uniscribe = indic.Uniscribe(dc)
                            answers[engine] = [uniscribe.items(text) for text in rows]
                            uniscribe.close()
                except Exception:
                    traceback.print_exc(file=sys.stdout)
                print(f"{engine} {name}: {len(answers.get(engine, ()))} of {len(rows)} texts", flush=True)
            data = json.dumps(answers, separators=(",", ":")).encode()
            (output / f"direct-{name}.json.gz").write_bytes(gzip.compress(data, 9, mtime=0))


def noto_fonts(folder):
    """The fonts of ``WORDS``, which stay out of the results."""
    found = {}
    for script in WORDS:
        path = folder / f"NotoSans{script}-Regular.ttf"
        try:
            if not path.exists():
                path.write_bytes(urllib.request.urlopen(NOTO.format(f"NotoSans{script}"), timeout=60).read())
            found[f"noto-{script}"] = path, f"Noto Sans {script}", noto_texts(script)
        except OSError as error:
            print(f"no font for {script}: {error}")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    files = {}
    for name in FONTS:
        path = output / f"{name}.ttf"
        path.write_bytes(numbered_font_bytes(name))
        files[name] = path, family(name), [text for tag in SCRIPTS for text in texts(tag, full=name in FULL)]
    path = output / "beside.ttf"
    path.write_bytes(other_font_bytes())
    files["beside"] = path, OTHER_FAMILY, [text for tag in OTHER_SCRIPTS for text in other_texts(tag)]
    asked = {full: {tag: texts(tag, full=full == "full") for tag in SCRIPTS} for full in ("full", "few")}
    glyphs = {name: list(font(name)[0]) for name in FONTS} | {"beside": list(other_font()[0])}
    (output / "texts.json").write_text(json.dumps({"glyphs": glyphs, "texts": asked}))
    print(f"versions {native.module_versions(('gdiplus.dll', 'DWrite.dll', 'gdi32.dll', 'gdi32full.dll'))}")
    folder = output.parent / "indic-noto-fonts"
    folder.mkdir(exist_ok=True)
    more = noto_fonts(folder)
    paths = [path for path, *_ in files.values()]
    complete = True
    # As the references are drawn, with the font for GDI too.
    with emfplus_fonts.installed_fonts(paths), native.private_fonts([*paths, *(path for path, *_ in more.values())]):
        for draw in (lambda: asked_directly(output, files | more), *(lambda draw=draw: draw(output) for draw in DRAWN)):
            try:
                draw()
            except Exception:
                traceback.print_exc(file=sys.stdout)
                complete = False
    return 0 if complete else 1


DRAWN = drawn_by_gdiplus, drawn_by_gdi


if __name__ == "__main__":
    sys.exit(main())
