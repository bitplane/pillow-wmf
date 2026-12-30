"""A small font with ligatures and kerning, for text that GDI+ shapes through DirectWrite.

Every glyph is a box of its own height and width, so that pixels show which one
was drawn and where. The geometry is original and dedicated to the public
domain under CC0 1.0. ``FEATURES`` has each kind of lookup that matters for
left-to-right text without marks. The ``cyrl`` script has kerning of its own. A
language system for Turkish, a feature that nobody asks for and a ``kern`` table
outside GPOS would all be plain to see if Windows applied them. DirectWrite
applies none of the three by default.

Its copy ``kerning-whole.ttf`` has the four characters by which GDI finds that a
font goes by whole pixels.

A second font has Hebrew letters with ink outside their advances, brackets that
differ, and kerning that moves glyphs to either side. Two more have Latin and
Hebrew letters with combining marks, the second one without any OpenType layout.
Their formatting characters have boxes that nothing should show, except for U+202A.

Two more are for font fallback: one with a few Latin letters, and one with
kana, characters for private use and full-width digits, smaller in its cell,
whose underline is lower and strikeout higher. ``LINKS`` makes the
second and the font for vertical text the links of the first, as Windows'
registry key ``FontLink\\SystemLink`` does.

A font for control characters has boxes for them, which show where its own
glyphs are drawn. Its dashes, joiners and no-break spaces carry marks, as do its
Latin letters and two Arabic letters from U+0750 on, which read from left to
right. It has Hebrew letters and a backslash for paths read from right to left.
Three fonts have only its Arabic letters, with a dotted circle, kerning and
placements: the second one's composition deletes noon, the third one's replaces it.

Another has glyphs with boxes and advances for carriage returns and line feeds, and
one more for every separator and a few of the controls above U+007F.

Two fonts have its Hebrew letters with soft hyphens of other widths, one at an em of
2048 units. Two copies of the first add a hyphen-minus, or have a narrower glyph 0.

A font for Hangul has syllables and modern and old jamo, with other forms for
the features of jamo, and a language system for Korean whose ``ccmp`` differs from
the default one's. A copy of it adds tone marks and positions upright glyphs in ``vpal``
and ``vkrn``.

A font for scripts of the universal engine has Tibetan, Sinhala and Mongolian
letters with vowel signs, ligatures that show the order of the shaping stages and
joining forms, a dotted circle, and Balinese, which GDI+ takes for Latin. Another
has Khmer and Myanmar, whose engines reorder vowel signs and medials and stack
letters. One more has Sinhala letters that a zero width joiner joins in the three
ways of real fonts: with a mark, with a glyph of its own width and as one glyph.
``CLUSTERS`` has these again, and in four scripts pairs of letters that each feature
joins, which shows whether it applies across clusters. ``WHOLE_CLUSTERS`` joins each
letter with a vowel sign, too, to show whether it applies within them, and has another
feature for Sinhala's repaya. Windows does not shape Khmer in either of the two, nor
in a copy that has a GPOS table, but in one that has a GDEF table as well.

The last font has characters of East Asia for vertical text. Some have another
form there, and all have heights of their own. Its typographic metrics differ
from those for Windows. Copies of it position glyphs in GPOS, and one of these
has a long vowel mark whose two forms lie in different parts of the em. More
copies, ``VERT_FONTS``, have a third form of that mark and differ in the tables
they have beside GSUB, in the features that give the forms and in the scripts
these are under. One more has marks with heights of their own in vertical text,
a copy of it has marks too large to hide behind its kana, and another has
glyphs with the Hangul syllable's ink and cell at other advances and in other
scripts.

Five fonts have the family names of the stock fonts that GDI+ asks for again as
TrueType ones, and their pitch, family, weight and charset: ``STOCK``.

FontTools is a development dependency; native probes use the committed TTFs.
"""

from dataclasses import dataclass
from functools import partial
from io import BytesIO
from pathlib import Path

FAMILY, HEBREW = "Pillow WMF Kerning", "Pillow WMF Hebrew"
FAMILY_WHOLE = "Pillow WMF Kerning Whole"
ANY_MARKS, POINTED_FORMS = "Pillow WMF Any Marks", "Pillow WMF Pointed Forms"
MARKS, PLAIN_MARKS = "Pillow WMF Marks", "Pillow WMF Plain Marks"
LOOSE_ACCENTS = "Pillow WMF Loose Accents"
UPRIGHT = "Pillow WMF Upright"
UPRIGHT_CFF, UPRIGHT_POSITIONS = "Pillow WMF Upright CFF", "Pillow WMF Upright Positions"
UPRIGHT_PLAIN_CFF = "Pillow WMF Upright Plain CFF"
UPRIGHT_ANCHORS = "Pillow WMF Upright Anchors"
UPRIGHT_JOINS = "Pillow WMF Upright Joins"
UPRIGHT_VERT = "Pillow WMF Upright Vert"
UPRIGHT_HEIGHTS, UPRIGHT_WIDTHS = "Pillow WMF Upright Mark Heights", "Pillow WMF Upright Widths"
FALLBACK, FALLBACK_LINK = "Pillow WMF Fallback", "Pillow WMF Fallback Link"
HANGUL, HANGUL_MORE = "Pillow WMF Hangul", "Pillow WMF Hangul More"
# The files and families that a family links to, in order.
LINKED, LEADED = "Pillow WMF Linked", "Pillow WMF Leaded"
LINKS = {
    FALLBACK: (("fallback-link.ttf", FALLBACK_LINK), ("upright.ttf", UPRIGHT)),
    LINKED: (("upright.ttf", UPRIGHT),),
    LEADED: (("upright.ttf", UPRIGHT),),
}
CONTROLS = "Pillow WMF Controls"
SPECIALS = "Pillow WMF Specials"
TURNED_ARABIC = "Pillow WMF Turned Arabic"
TURNED_DELETION, TURNED_ALTERNATE = "Pillow WMF Turned Deletion", "Pillow WMF Turned Alternate"
DELETION, DELETIONS = "Pillow WMF Deletion", "Pillow WMF Deletions"
GAPS = "Pillow WMF Gaps"
SPACED = SPACED_INKED, SPACED_LACKING, SPACED_LAO = (
    "Pillow WMF Spaced Inked",
    "Pillow WMF Spaced Lacking",
    "Pillow WMF Spaced Lao",
)
RETURNS = "Pillow WMF Returns"
SEPARATORS = "Pillow WMF Separators"
UNIVERSAL, KHMER_MYANMAR = "Pillow WMF Universal", "Pillow WMF Khmer Myanmar"
CONJUNCTS = "Pillow WMF Conjuncts"
CLUSTERS, WHOLE_CLUSTERS = "Pillow WMF Clusters", "Pillow WMF Whole Clusters"
KHMER_WITHOUT_GDEF, KHMER_WITH_GDEF = "Pillow WMF Khmer w9", "Pillow WMF Khmer w10"
SYLLABICS = "Pillow WMF Syllabics"
THAANA, PLAIN_THAANA = "Pillow WMF Thaana", "Pillow WMF Plain Thaana"
ASTRAL = "Pillow WMF Astral"
EMOJI_SIGNS = "Pillow WMF Emoji Signs"
SIGNS, KERNED_SIGNS, TURNED_SIGNS = "Pillow WMF Signs", "Pillow WMF Kerned Signs", "Pillow WMF Turned Signs"
HYPHENS, HYPHENS_LARGE = "Pillow WMF Hyphens", "Pillow WMF Hyphens Large"
HYPHENS_DASH, HYPHENS_NOTDEF = "Pillow WMF Hyphens Dash", "Pillow WMF Hyphens Notdef"
FONTS = Path(__file__).resolve().parents[1] / "test/fonts"

# Glyph name: code point or None, advance, and left, bottom, right and top of its box if it has any.
GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "B": (0x42, 540, (60, 0, 460, 700)),
    "T": (0x54, 600, (0, 500, 600, 700)),
    "V": (0x56, 620, (20, 450, 560, 700)),
    "f": (0x66, 320, (40, 0, 200, 720)),
    "i": (0x69, 260, (60, 0, 180, 450)),
    "l": (0x6C, 270, (60, 0, 200, 800)),
    "o": (0x6F, 520, (50, 100, 450, 450)),
    "x": (0x78, 500, (40, 200, 440, 380)),
    "x.alt": (None, 560, (40, 200, 500, 280)),
    "ae": (0xE6, 780, (40, 0, 720, 120)),
    "a.half": (None, 400, (40, 0, 340, 350)),
    "e.half": (None, 380, (40, 150, 320, 500)),
    "ffi": (None, 800, (40, 250, 720, 720)),
    "fi": (None, 540, (40, 350, 480, 720)),
    "hyphen": (0x2D, 340, (40, 250, 300, 330)),
    "nonbreakinghyphen": (0x2011, 340, (40, 210, 300, 330)),
    "endash": (0x2013, 500, (0, 250, 500, 330)),
    "emdash": (0x2014, 1000, (0, 250, 1000, 330)),
    "nonbreakingspace": (0xA0, 300, None),
    "enspace": (0x2002, 500, None),
    "emspace": (0x2003, 1000, None),
    "thinspace": (0x2009, 200, None),
    "Ghe": (0x413, 560, (40, 0, 200, 700)),
    "De": (0x414, 640, (20, 0, 600, 300)),
}
# The characters by which GDI finds that a font goes by whole pixels.
WHOLE_GLYPHS = {
    "quotedbl": (0x22, 380, (60, 450, 300, 700)),
    "M": (0x4D, 820, (60, 0, 760, 700)),
    "d": (0x64, 560, (40, 0, 480, 720)),
    "r": (0x72, 360, (60, 0, 340, 450)),
}
# These are for Basic Latin, Latin-1, Cyrillic and general punctuation, in Windows-1252 and Windows-1251.
FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem latn TRK;
languagesystem cyrl dflt;
feature ccmp { script latn; sub ae by a.half e.half; } ccmp;
feature liga { script latn; sub f f i by ffi; sub f i by fi; } liga;
feature calt { script latn; sub x' x by x.alt; } calt;
feature locl { script latn; language TRK exclude_dflt; sub B by x.alt; } locl;
feature dlig { script latn; sub o o by ae; } dlig;
feature kern {
    script latn;
    lookup pairs {
        pos T o -180;
        pos T <0 0 -90 0> A <-30 40 -20 0>;
    } pairs;
    lookup classes {
        pos [A] [V] -170;
        pos [V] [A] -170;
        pos [V] [o a.half e.half] -60;
        pos [emdash] [B] -400;
        pos [B] [emdash nonbreakingspace space] -120;
        pos [nonbreakingspace enspace] [V] -200;
        pos [ffi fi] [o] 110;
    } classes;
    script cyrl;
    pos Ghe De -230;
} kern;
feature dist { script latn; pos l' <0 120 0 0> l; } dist;
"""

HEBREW_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "parenleft": (0x28, 360, (120, -100, 300, 750)),
    "parenright": (0x29, 320, (20, 150, 200, 500)),
    "period": (0x2E, 250, (60, 0, 180, 120)),
    "one": (0x31, 520, (160, 0, 360, 650)),
    "two": (0x32, 520, (40, 300, 480, 650)),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "B": (0x42, 540, (-60, 0, 460, 700)),
    "endash": (0x2013, 500, (0, 250, 500, 330)),
    "ellipsis": (0x2026, 900, (60, 0, 840, 120)),
    "alef": (0x5D0, 600, (-80, 0, 520, 600)),
    "bet": (0x5D1, 560, (40, 0, 640, 140)),
    "gimel": (0x5D2, 440, (60, 0, 360, 450)),
    "vav": (0x5D5, 260, (80, 0, 200, 600)),
    "lamed": (0x5DC, 540, (40, 350, 480, 850)),
    "aleflamed": (None, 900, (20, 0, 840, 300)),
}
HEBREW_FEATURES = """
languagesystem DFLT dflt;
languagesystem hebr dflt;
feature liga { script hebr; sub alef lamed by aleflamed; } liga;
feature kern {
    script hebr;
    pos bet gimel -160;
    pos gimel <0 0 -90 0> vav <-60 80 -30 0>;
    pos vav <90 0 0 0> bet;
} kern;
"""

# Hebrew whose letters are narrower at each size than their outlines say, with rules for Latin.
FITTED_FEATURES = "languagesystem DFLT dflt;\nlanguagesystem latn dflt;\nfeature liga { sub A B by one; } liga;"

MARKS_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "period": (0x2E, 250, (60, 0, 180, 120)),
    "parenleft": (0x28, 360, (120, -100, 300, 650)),
    "parenright": (0x29, 320, (20, 150, 200, 500)),
    "one": (0x31, 520, (160, 0, 360, 600)),
    "A": (0x41, 620, (20, 0, 560, 600)),
    "a": (0x61, 540, (40, 0, 480, 400)),
    "f": (0x66, 320, (40, 0, 200, 620)),
    "i": (0x69, 260, (60, 0, 180, 400)),
    "fi": (None, 540, (40, 200, 480, 620)),
    "aacute": (0xE1, 560, (40, 0, 500, 300)),
    "grave": (0x300, 200, (40, 480, 160, 640)),
    "acute": (0x301, 240, (100, 500, 220, 780)),
    "dotbelow": (0x323, 180, (40, -180, 140, -80)),
    "ring": (0x20DD, 700, (0, -60, 60, 700)),
    "nonbreakingspace": (0xA0, 300, None),
    "zwsp": (0x200B, 300, (0, 700, 300, 800)),
    "zwnj": (0x200C, 310, (0, 700, 310, 800)),
    "zwj": (0x200D, 320, (0, 700, 320, 800)),
    "lrm": (0x200E, 330, (0, 700, 330, 800)),
    "rlm": (0x200F, 340, (0, 700, 340, 800)),
    "lre": (0x202A, 200, (40, -100, 160, 800)),
    "dottedcircle": (0x25CC, 600, (100, 250, 500, 350)),
    "alef": (0x5D0, 600, (-40, 0, 520, 420)),
    "bet": (0x5D1, 560, (40, 0, 600, 140)),
    "shin": (0x5E9, 700, (40, 0, 660, 300)),
    "shindot": (0x5C1, 0, (-60, 480, 60, 600)),
    "dagesh": (0x5BC, 0, (-50, 200, 50, 300)),
    "holam": (0x5B9, 140, (20, 520, 120, 700)),
    "qamats": (0x5B8, 160, (20, -180, 140, -60)),
    "patah": (0x5B7, 260, (20, -140, 240, -80)),
}
MARKS_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem hebr dflt;
markClass [grave] <anchor 100 460> @ABOVE;
markClass [acute] <anchor 160 480> @ABOVE;
markClass [dotbelow] <anchor 90 -60> @BELOW;
markClass [shindot] <anchor 0 460> @HEBREW_ABOVE;
markClass [holam] <anchor 70 500> @HEBREW_ABOVE;
markClass [dagesh] <anchor 0 250> @INSIDE;
markClass [qamats] <anchor 80 -40> @HEBREW_BELOW;
markClass [patah] <anchor 130 -40> @HEBREW_BELOW;
feature liga { script latn; sub f i by fi; } liga;
feature kern { script latn; pos A a -90; pos a <-40 0 -60 0> f; } kern;
feature mark {
    script latn;
    lookup latin {
        pos base [a aacute] <anchor 260 430> mark @ABOVE <anchor 240 -20> mark @BELOW;
        pos base [A dottedcircle] <anchor 300 620> mark @ABOVE <anchor 300 -20> mark @BELOW;
    } latin;
    script hebr;
    lookup hebrew {
        pos base [alef bet dottedcircle]
            <anchor 120 440> mark @HEBREW_ABOVE <anchor 260 230> mark @INSIDE <anchor 250 -20> mark @HEBREW_BELOW;
        pos base shin
            <anchor 620 320> mark @HEBREW_ABOVE <anchor 340 160> mark @INSIDE <anchor 350 -20> mark @HEBREW_BELOW;
    } hebrew;
} mark;
feature mkmk { script latn; pos mark [grave acute] <anchor 130 760> mark @ABOVE; } mkmk;
"""
# For any script, and no layout for Hebrew.
ANY_MARKS_FEATURES = """
languagesystem DFLT dflt;
markClass [shindot holam] <anchor 0 460> @ABOVE;
markClass [qamats patah] <anchor 80 -40> @BELOW;
feature liga { sub alef bet by shin; } liga;
feature mark { pos base [alef bet shin] <anchor 120 440> mark @ABOVE <anchor 250 -20> mark @BELOW; } mark;
"""

UPRIGHT_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "B": (0x42, 540, (60, 0, 460, 700)),
    "one": (0x31, 520, (160, 0, 360, 650)),
    "ideographicspace": (0x3000, 1000, None),
    "comma": (0x3001, 1000, (60, -60, 260, 160)),
    "comma.vert": (None, 960, (660, 560, 860, 780)),
    "bracket": (0x300C, 1000, (600, 180, 940, 780)),
    "bracket.vert": (None, 1000, (220, -80, 820, 260)),
    "kana": (0x3042, 1000, (100, -50, 520, 700)),
    "long": (0x30FC, 1000, (100, 320, 900, 440)),
    "long.vert": (None, 1000, (440, -40, 560, 780)),
    "ideograph": (0x4E00, 1100, (80, 280, 1020, 420)),
    "syllable": (0xAC00, 920, (120, 40, 800, 640)),
    "wideletter": (0xFF21, 1000, (200, 0, 800, 300)),
}
# The height of each cell in vertical text, and what is free above the ink.
UPRIGHT_CELLS = {
    "comma": (1000, 700),
    "comma.vert": (640, 80),
    "bracket.vert": (560, 180),
    "kana": (940, 130),
    "long": (1000, 400),
    "long.vert": (1040, 60),
    "ideograph": (1000, 450),
    "syllable": (1120, 260),
}
FALLBACK_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "period": (0x2E, 250, (60, 0, 180, 120)),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "B": (0x42, 540, (60, 0, 460, 700)),
}
# A font for Japanese without kana, and with the letters that make a font western for Windows.
LINKED_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 280, None),
    "quotedbl": (0x22, 360, (60, 440, 300, 680)),
    "A": (0x41, 600, (40, 0, 540, 260)),
    "M": (0x4D, 840, (60, 0, 780, 640)),
    "d": (0x64, 540, (40, 0, 480, 700)),
    "r": (0x72, 380, (60, 0, 340, 480)),
    "comma": (0x3001, 1000, (80, -40, 300, 180)),
    "comma.vert": (None, 1000, (640, 520, 880, 760)),
    "ideograph": (0x4E00, 1000, (60, 260, 940, 400)),
}
FALLBACK_LINK_GLYPHS = {
    ".notdef": (None, 700, (100, 0, 600, 300)),
    "space": (0x20, 260, None),
    "kana": (0x3042, 960, (80, -120, 420, 640)),
    "private": (0xE000, 820, (100, 400, 700, 560)),
    "enduser": (0xE800, 900, (120, 0, 780, 200)),
    # Full-width digits and a plus sign, which numbers take in, at the average advance of the others.
    "onewide": (0xFF11, 728, (300, 0, 420, 600)),
    "twowide": (0xFF12, 728, (200, 0, 600, 240)),
    "pluswide": (0xFF0B, 728, (160, 260, 560, 380)),
}
CONTROLS_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "B": (0x42, 540, (60, 0, 460, 700)),
    "period": (0x2E, 250, (60, 0, 180, 120)),
    "hyphen": (0x2D, 340, (40, 250, 300, 330)),
    "backslash": (0x5C, 400, (40, 0, 120, 700)),
    "start": (0x01, 450, (40, 600, 410, 700)),
    "vertical": (0x0B, 460, (40, 500, 420, 600)),
    "formfeed": (0x0C, 470, (40, 400, 430, 500)),
    "unit": (0x1F, 480, (40, 300, 440, 400)),
    "delete": (0x7F, 490, (40, 200, 450, 300)),
    "nextline": (0x85, 510, (40, 100, 470, 200)),
    "nbsp": (0xA0, 300, None),
    "softhyphen": (0xAD, 360, (40, 450, 320, 530)),
    "zwnj": (0x200C, 310, (0, 700, 310, 800)),
    "zwj": (0x200D, 320, (0, 700, 320, 800)),
    "nbhyphen": (0x2011, 340, (40, 210, 300, 330)),
    "endash": (0x2013, 500, (0, 250, 500, 330)),
    "emdash": (0x2014, 1000, (0, 250, 1000, 330)),
    "linesep": (0x2028, 530, (40, 600, 490, 760)),
    "parasep": (0x2029, 550, (40, -100, 510, 60)),
    "zwnbsp": (0xFEFF, 330, (0, -200, 330, -100)),
    "acute": (0x301, 0, (-140, 600, -60, 800)),
    "dotbelow": (0x323, 0, (-120, -180, -40, -80)),
    "fatha": (0x64E, 0, (-200, 600, -40, 680)),
    "alef": (0x5D0, 600, (-80, 0, 520, 600)),
    "bet": (0x5D1, 560, (40, 0, 640, 140)),
    "gimel": (0x5D2, 440, (60, 0, 360, 450)),
    "beh": (0x750, 640, (40, 0, 600, 300)),
    "beh.init": (None, 500, (40, 0, 500, 260)),
    "beh.medi": (None, 420, (0, 0, 420, 220)),
    "beh.fina": (None, 580, (0, 0, 540, 180)),
    "noon": (0x751, 600, (40, 0, 560, 400)),
    "noon.init": (None, 460, (40, 0, 460, 360)),
    "noon.medi": (None, 400, (0, 0, 400, 320)),
    "noon.fina": (None, 540, (0, 0, 500, 280)),
}
CONTROLS_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem hebr dflt;
languagesystem arab dflt;
markClass [acute] <anchor -100 560> @ABOVE;
markClass [dotbelow] <anchor -80 -40> @BELOW;
markClass [fatha] <anchor -120 560> @ARABIC;
feature init { script arab; sub [beh noon] by [beh.init noon.init]; } init;
feature medi { script arab; sub [beh noon] by [beh.medi noon.medi]; } medi;
feature fina { script arab; sub [beh noon] by [beh.fina noon.fina]; } fina;
feature mark {
    lookup latin {
        pos base [A B hyphen endash emdash nbhyphen nbsp zwj zwnj zwnbsp]
            <anchor 200 520> mark @ABOVE <anchor 200 -20> mark @BELOW;
    } latin;
    lookup arabic {
        pos base [beh beh.init beh.medi beh.fina noon noon.init noon.medi noon.fina] <anchor 260 440> mark @ARABIC;
    } arabic;
} mark;
"""
HANGUL_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "hyphen": (0x2D, 340, (40, 250, 300, 330)),
    "acute": (0x301, 0, (-140, 600, -60, 800)),
    "circle": (0x25CC, 700, (100, 250, 600, 350)),
    "ga": (0xAC00, 920, (80, 0, 840, 700)),
    "ga.kor": (None, 920, (80, 300, 840, 400)),
    "na": (0xB098, 900, (100, 100, 300, 700)),
    "kiyeok": (0x1100, 500, (40, 400, 460, 700)),
    "kiyeok.ljmo": (None, 400, (40, 600, 360, 700)),
    "a": (0x1161, 300, (100, 0, 200, 700)),
    "a.vjmo": (None, 260, (100, 0, 160, 500)),
    "trailing": (0x11A8, 500, (40, 0, 460, 200)),
    "trailing.tjmo": (None, 420, (40, 0, 380, 100)),
    "kiyeok_a": (None, 800, (40, 300, 760, 700)),
    "old": (0x1113, 560, (40, 450, 520, 700)),
    "old.ljmo": (None, 480, (40, 550, 440, 700)),
    "oldvowel": (0x1176, 340, (120, 100, 220, 700)),
    "oldvowel.vjmo": (None, 300, (120, 200, 180, 600)),
    "oldtrailing": (0x11C3, 520, (40, 0, 480, 250)),
    "oldtrailing.tjmo": (None, 440, (40, 0, 400, 150)),
}
HANGUL_FEATURES = """
languagesystem DFLT dflt;
languagesystem hang dflt;
languagesystem hang KOR;
table GDEF { GlyphClassDef [ga na kiyeok a trailing old oldvowel oldtrailing circle hyphen], [kiyeok_a], [acute], ; } GDEF;
feature ccmp {
    script hang;
    language dflt;
    sub kiyeok a by kiyeok_a;
    language KOR exclude_dflt;
    sub kiyeok a by kiyeok_a;
    sub ga by ga.kor;
} ccmp;
feature ljmo { sub [kiyeok old] by [kiyeok.ljmo old.ljmo]; } ljmo;
feature vjmo { sub [a oldvowel] by [a.vjmo oldvowel.vjmo]; } vjmo;
feature tjmo { sub [trailing oldtrailing] by [trailing.tjmo oldtrailing.tjmo]; } tjmo;
"""
# The same with Hangul's tone marks, the first without an advance and the second with one, and with positions for
# upright glyphs: a placement and an advance down the column, one across it, and vertical kerning, also for the first
# form of an old jamo.
HANGUL_MORE_GLYPHS = HANGUL_GLYPHS | {
    "tone": (0x302E, 0, (-200, 500, -80, 620)),
    "tones": (0x302F, 260, (40, 300, 120, 700)),
}
HANGUL_MORE_FEATURES = (
    HANGUL_FEATURES
    + """
feature vpal { script hang; pos ga <0 -80 0 -240>; pos na <300 0 0 0>; pos old.ljmo <0 120 0 0>; } vpal;
feature vkrn { script hang; pos ga na <0 0 0 -200>; } vkrn;
"""
)
UPRIGHT_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem hani dflt;
languagesystem kana dflt;
feature vert { sub comma by comma.vert; sub bracket by bracket.vert; sub long by long.vert; } vert;
"""
# A mark above kana and ideographs, without an advance either way.
POSITIONS_GLYPHS = UPRIGHT_GLYPHS | {"dakuten": (0x3099, 0, (-300, 760, -120, 940))}
POSITIONS_CELLS = UPRIGHT_CELLS | {"dakuten": (0, -90)}
POSITIONS_FEATURES = (
    UPRIGHT_FEATURES
    + """
feature vkrn { pos kana kana <0 0 0 -260>; pos ideograph kana <0 0 0 -120>; } vkrn;
feature vpal { pos kana <0 -80 0 -240>; } vpal;
markClass dakuten <anchor -210 760> @TOP;
feature mark { pos base [kana ideograph] <anchor 700 820> mark @TOP; } mark;
table GDEF {
    GlyphClassDef [space A B one ideographicspace comma comma.vert bracket bracket.vert kana long long.vert ideograph
        syllable wideletter], , [dakuten], ;
} GDEF;
"""
)
# The same with a long vowel mark whose forms lie in other parts of the em: the first one left, the vertical one up,
# so that whether it stands upright or is turned, and in which form, shows.
VERT_GLYPHS = POSITIONS_GLYPHS | {
    "long": (0x30FC, 1000, (100, 320, 600, 440)),
    "long.vert": (None, 1000, (440, 300, 560, 780)),
}
# The same with a form of the long vowel mark for ``vrt2`` low in the em, and the parts that the copies are made of:
# language systems, the substitutions of each feature, positions without a GDEF table and the GDEF table.
VERT_TABLES_GLYPHS = VERT_GLYPHS | {"long.vrt2": (None, 1000, (440, -200, 560, 280))}
VERT_LANGUAGES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem hani dflt;
languagesystem kana dflt;
"""
VERT_SUBSTITUTIONS = "sub comma by comma.vert; sub bracket by bracket.vert; sub long by long.vert;"
VRT2_SUBSTITUTIONS = "sub comma by comma.vert; sub bracket by bracket.vert; sub long by long.vrt2;"
VERT_POSITIONS = """
feature vkrn { pos kana kana <0 0 0 -260>; pos ideograph kana <0 0 0 -120>; } vkrn;
feature vpal { pos kana <0 -80 0 -240>; } vpal;
markClass dakuten <anchor -210 760> @TOP;
feature mark { pos base [kana ideograph] <anchor 700 820> mark @TOP; } mark;
"""
VERT_CLASSES = f"""
table GDEF {{
    GlyphClassDef [{" ".join(name for name in VERT_TABLES_GLYPHS if name not in (".notdef", "dakuten"))}], , [dakuten], ;
}} GDEF;
"""
VERT = f"feature vert {{ {VERT_SUBSTITUTIONS} }} vert;\n"
# Where the lookup of ``vrt2`` comes first, its form shows wherever it is applied.
VRT2 = f"feature vrt2 {{ {VRT2_SUBSTITUTIONS} }} vrt2;\n"
# A ccmp that the text does not need, a lookup that no feature has, a GDEF table with only the class of the mark, and
# vert in two lookups, the long vowel mark in the second.
VERT_CCMP = "feature ccmp { sub syllable by ideograph; } ccmp;\n"
VERT_UNUSED = "lookup unused { sub syllable by ideograph; } unused;\n"
VERT_MARK_CLASS = "table GDEF { GlyphClassDef , , [dakuten], ; } GDEF;\n"
VERT_SPLIT = (
    "feature vert { lookup brackets { sub comma by comma.vert; sub bracket by bracket.vert; } brackets;\n"
    "lookup longs { sub long by long.vert; } longs; } vert;\n"
)
# Each file's family, features and the tables left out of it.
VERT_FONTS = {
    "upright-vert-gsub.ttf": ("Pillow WMF Vert GSUB", VERT, ()),
    "upright-vert-gdef.ttf": ("Pillow WMF Vert GDEF", VERT + VERT_CLASSES, ()),
    "upright-vert-gpos.ttf": ("Pillow WMF Vert GPOS", VERT + VERT_POSITIONS, ("GDEF",)),
    "upright-vert-kern.ttf": ("Pillow WMF Vert Kern", VERT + "feature kern { script latn; pos A B -300; } kern;\n", ()),
    "upright-vrt2-gsub.ttf": ("Pillow WMF Vrt2 GSUB", VRT2, ()),
    "upright-vrt2.ttf": ("Pillow WMF Vrt2", VRT2 + VERT_POSITIONS + VERT_CLASSES, ()),
    "upright-vert-vrt2.ttf": ("Pillow WMF Vert Vrt2", VRT2 + VERT, ()),
    "upright-vert-vrt2-gpos.ttf": ("Pillow WMF Vert Vrt2 GPOS", VRT2 + VERT + VERT_POSITIONS + VERT_CLASSES, ()),
    "upright-vert-kana.ttf": (
        "Pillow WMF Vert Kana",
        f"feature vert {{ script kana; {VERT_SUBSTITUTIONS} }} vert;\n",
        (),
    ),
    "upright-vert-dflt.ttf": (
        "Pillow WMF Vert DFLT",
        f"feature vert {{ script DFLT; {VERT_SUBSTITUTIONS} }} vert;\n",
        (),
    ),
    # With GDEF, where vert's lookups lie in the list: first, before or after vrt2 and ccmp, after one that no feature
    # has, and split in two. One GDEF table has only the class of the mark.
    "upright-vert-first.ttf": ("Pillow WMF Vert First", VERT + VRT2 + VERT_CLASSES, ()),
    "upright-vrt2-first.ttf": ("Pillow WMF Vrt2 First", VRT2 + VERT + VERT_CLASSES, ()),
    "upright-vert-ccmp-first.ttf": ("Pillow WMF Vert Ccmp First", VERT_CCMP + VERT + VERT_CLASSES, ()),
    "upright-vert-ccmp-last.ttf": ("Pillow WMF Vert Ccmp Last", VERT + VERT_CCMP + VERT_CLASSES, ()),
    "upright-vert-unused.ttf": ("Pillow WMF Vert Unused", VERT_UNUSED + VERT + VERT_CLASSES, ()),
    "upright-vert-mark-class.ttf": ("Pillow WMF Vert Mark Class", VERT + VERT_MARK_CLASS, ()),
    "upright-vert-split.ttf": ("Pillow WMF Vert Split", VERT_SPLIT + VERT_CLASSES, ()),
}
# Katakana that GPOS moves across the column, widens across it and joins cursively, and one that takes a mark,
# which is Katakana too, far to its right and below it.
ANCHORS_GLYPHS = POSITIONS_GLYPHS | {
    "ka": (0x30AB, 1000, (100, -50, 520, 700)),
    "ki": (0x30AD, 1000, (300, 0, 700, 600)),
    "ku": (0x30AF, 1000, (200, 100, 800, 500)),
    "ke": (0x30B1, 1000, (300, -100, 600, 800)),
}
ANCHORS_FEATURES = (
    UPRIGHT_FEATURES
    + """
feature vpal { pos ki <400 0 0 0>; pos ku <0 0 500 0>; } vpal;
feature dist { pos cursive ke <anchor 200 900> <anchor 700 -100>; } dist;
markClass dakuten <anchor -300 760> @TOP;
feature mark { pos base ka <anchor 520 300> mark @TOP; } mark;
table GDEF {
    GlyphClassDef [space A B one ideographicspace comma comma.vert bracket bracket.vert kana long long.vert ideograph
        syllable wideletter ka ki ku ke], , [dakuten], ;
} GDEF;
"""
)

# Katakana for upright text from right to left: ka takes the mark as in the font before, ke joins cursively as there,
# and ko joins cursively in a lookup with the RightToLeft flag, by anchors of other heights and distance across.
JOINS_GLYPHS = POSITIONS_GLYPHS | {
    "ka": (0x30AB, 1000, (100, -50, 520, 700)),
    "ke": (0x30B1, 1000, (300, -100, 600, 800)),
    "ko": (0x30B3, 1000, (150, 200, 850, 500)),
}
JOINS_FEATURES = (
    UPRIGHT_FEATURES
    + """
feature dist {
    lookup JOIN { pos cursive ke <anchor 200 900> <anchor 700 -100>; } JOIN;
    lookup BACK { lookupflag RightToLeft; pos cursive ko <anchor 250 820> <anchor 650 200>; } BACK;
} dist;
markClass dakuten <anchor -300 760> @TOP;
feature mark { pos base ka <anchor 520 300> mark @TOP; } mark;
table GDEF {
    GlyphClassDef [space A B one ideographicspace comma comma.vert bracket bracket.vert kana long long.vert ideograph
        syllable wideletter ka ke ko], , [dakuten], ;
} GDEF;
"""
)

# Kana for marks with heights of their own in vertical text: ka has an anchor for them, ki has none. Dakuten is
# shorter than the kana's cells and handakuten taller.
HEIGHTS_GLYPHS = POSITIONS_GLYPHS | {
    "handakuten": (0x309A, 0, (-300, 560, -180, 680)),
    "ka": (0x30AB, 1000, (100, -50, 520, 700)),
    "ki": (0x30AD, 1000, (300, 0, 700, 600)),
}
HEIGHTS_CELLS = UPRIGHT_CELLS | {"dakuten": (450, -90), "handakuten": (1300, 40), "ka": (940, 130), "ki": (1000, 180)}
HEIGHTS_FEATURES = (
    UPRIGHT_FEATURES
    + """
markClass dakuten <anchor -210 760> @TOP;
markClass handakuten <anchor -240 620> @TOP;
feature mark { pos base ka <anchor 700 820> mark @TOP; } mark;
table GDEF {
    GlyphClassDef [space A B one ideographicspace comma comma.vert bracket bracket.vert kana long long.vert ideograph
        syllable wideletter ka ki], , [dakuten handakuten], ;
} GDEF;
"""
)
# Glyphs with the Hangul syllable's ink and cell: an ideograph and kana of its advance, and syllables an em and more
# wide.
WIDTHS_GLYPHS = UPRIGHT_GLYPHS | {
    "ideograph": (0x4E00, 920, (120, 40, 800, 640)),
    "kana": (0x3042, 920, (120, 40, 800, 640)),
    "syllable.em": (0xAC01, 1000, (120, 40, 800, 640)),
    "syllable.wide": (0xAC02, 1100, (120, 40, 800, 640)),
}
WIDTHS_CELLS = UPRIGHT_CELLS | {
    name: UPRIGHT_CELLS["syllable"] for name in ("ideograph", "kana", "syllable.em", "syllable.wide")
}


def font_bytes(
    family=FAMILY,
    glyphs=GLYPHS,
    features=FEATURES,
    *,
    unicode=0b11 | 1 << 9 | 1 << 31,
    pages=0b101,
    typographic=(850, -150),
    cells=None,
    windows=(850, 150),
    cff=False,
    more_unicode=0,
    underline=(-80, 50),
    strikeout=(0, 0),
    units=1000,
    stock=None,
    without=(),
    horizontal=None,
    origins=None,
    plain_contexts=False,
):
    """A font with a box for each glyph. ``unicode`` and ``pages`` are the bits for its blocks and code pages,
    ``more_unicode`` those of the second word of blocks.

    ``typographic`` has the ascender and descender that Windows does not take for horizontal text, and ``cells`` the
    heights and free tops of some glyphs in vertical text. A ``cff`` font has PostScript outlines. ``underline`` and
    ``strikeout`` are the positions and thicknesses of these lines. A ``stock`` font is described by a ``Stock``.
    The tables named ``without`` are left out. ``horizontal`` has the ascender and descender of hhea, and ``origins``
    the tops of glyphs in vertical text in a CFF font, that of the others under None. With ``plain_contexts`` rules of
    GPOS that call others are in contextual lookups where they can be, not all in chained ones.
    """
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import newTable
    from fontTools.ttLib.tables._k_e_r_n import KernTable_format_0

    builder = FontBuilder(units, isTTF=not cff)
    shapes = glyphs
    builder.setupGlyphOrder(list(shapes))
    builder.setupCharacterMap({code: name for name, (code, _, _) in shapes.items() if code is not None})
    glyphs, metrics = {}, {}
    for name, (_, advance, box) in shapes.items():
        pen = T2CharStringPen(advance, None) if cff else TTGlyphPen(None)
        if box is not None:
            left, bottom, right, top = box
            pen.moveTo((left, bottom))
            for point in ((left, top), (right, top), (right, bottom)):
                pen.lineTo(point)
            pen.closePath()
        glyphs[name], metrics[name] = pen.getCharString() if cff else pen.glyph(), (advance, box[0] if box else 0)
    if cff:
        builder.setupCFF(family.replace(" ", "") + "-Regular", {"FullName": family}, glyphs, {})
    else:
        builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    ascent, descent = (850 * units // 1000, -150 * units // 1000) if stock is None else (windows[0], -windows[1])
    if horizontal is not None:
        ascent, descent = horizontal
    builder.setupHorizontalHeader(ascent=ascent, descent=descent, lineGap=0)
    style = "Bold" if stock is not None and stock.weight == 700 else "Regular"
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": style,
            "uniqueFontIdentifier": family.replace(" ", "") + f"-{style}-1",
            "fullName": family if style == "Regular" else f"{family} {style}",
            "psName": family.replace(" ", "") + f"-{style}",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=typographic[0],
        sTypoDescender=typographic[1],
        sTypoLineGap=0,
        usWinAscent=windows[0],
        usWinDescent=windows[1],
        fsType=0,
        ulUnicodeRange1=unicode,
        ulUnicodeRange2=more_unicode,
        ulCodePageRange1=pages & 0xFFFFFFFF,
        ulCodePageRange2=pages >> 32,
        yStrikeoutPosition=strikeout[0],
        yStrikeoutSize=strikeout[1],
        **({"fsSelection": 0x40} if stock is None else stock.os2()),
    )
    fixed = {} if stock is None else {"isFixedPitch": int(stock.fixed)}
    builder.setupPost(keepGlyphNames=not cff, underlinePosition=underline[0], underlineThickness=underline[1], **fixed)
    if style == "Bold":
        builder.font["head"].macStyle = 1
    if cells is not None:
        tops = {name: typographic[0] - (box[3] if box else 0) for name, (_, _, box) in shapes.items()}
        height = typographic[0] - typographic[1]
        builder.setupVerticalMetrics({name: cells.get(name, (height, tops[name])) for name in shapes})
        builder.setupVerticalHeader(ascent=500, descent=-500, lineGap=0)
    if origins is not None:
        builder.setupVerticalOrigins({name: top for name, top in origins.items() if name}, origins[None])
    builder.font.cfg["fontTools.otlLib.builder:WRITE_GPOS7"] = plain_contexts
    addOpenTypeFeaturesFromString(builder.font, features)
    for tag in without:
        del builder.font[tag]
    legacy = KernTable_format_0()
    legacy.version, legacy.coverage, legacy.tupleIndex, legacy.kernTable = 0, 1, None, {("A", "B"): -300}
    if "B" in shapes and stock is None:
        builder.font["kern"] = kern = newTable("kern")
        kern.version, kern.kernTables = 0, [legacy]
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


UNIVERSAL_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "circle": (0x25CC, 500, (60, 100, 440, 300)),
    # Tibetan: two letters, a subjoined one, two vowel signs and the tsheg.
    "ka": (0xF40, 600, (40, 0, 560, 500)),
    "kha": (0xF41, 640, (40, 0, 600, 300)),
    "subka": (0xF90, 0, (-500, -300, -100, -100)),
    "kha_subka": (None, 640, (40, -300, 600, 300)),
    "tibi": (0xF72, 0, (-160, 600, -40, 760)),
    "tibu": (0xF74, 0, (-200, -260, -80, -120)),
    "tsheg": (0xF0B, 240, (60, 400, 180, 520)),
    # Sinhala: a letter, the pre-base vowel sign, a post-base one, al-lakuna and the vowel sign of both.
    "sika": (0xD9A, 560, (40, 0, 520, 400)),
    "kombuva": (0xDD9, 300, (40, 0, 260, 600)),
    "aela": (0xDCF, 260, (40, 0, 220, 250)),
    "aela.psts": (None, 260, (40, 250, 220, 500)),
    "lakuna": (0xDCA, 0, (-300, 500, -60, 600)),
    "kombuva_sika": (None, 860, (40, 0, 820, 200)),
    "sika_lakuna": (None, 560, (40, 0, 520, 700)),
    "kombuva_aela": (0xDDC, 560, (40, 0, 520, 100)),
    # Mongolian: two letters with their forms.
    "mona": (0x1820, 500, (40, 0, 460, 300)),
    "mona.init": (None, 420, (40, 0, 420, 260)),
    "mona.medi": (None, 380, (0, 0, 380, 220)),
    "mona.fina": (None, 440, (0, 0, 400, 180)),
    "mone": (0x1821, 520, (40, 0, 480, 500)),
    "mone.init": (None, 440, (40, 0, 440, 460)),
    "mone.medi": (None, 400, (0, 0, 400, 420)),
    "mone.fina": (None, 460, (0, 0, 420, 380)),
    # Balinese, with a vowel sign below.
    "bka": (0x1B13, 580, (40, 0, 540, 450)),
    "bu": (0x1B38, 0, (-260, -240, -80, -100)),
    "bka_bka": (None, 900, (40, 0, 860, 300)),
}
UNIVERSAL_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem tibt dflt;
languagesystem sinh dflt;
languagesystem mong dflt;
markClass [tibi] <anchor -100 560> @TIBETAN_ABOVE;
markClass [tibu] <anchor -140 -60> @TIBETAN_BELOW;
markClass [lakuna] <anchor -180 460> @SINHALA;
markClass [bu] <anchor -170 -60> @BALINESE;
feature blws { script tibt; sub kha subka by kha_subka; } blws;
feature pres { script sinh; sub kombuva sika by kombuva_sika; } pres;
feature haln { script sinh; sub sika lakuna by sika_lakuna; } haln;
feature psts { script sinh; sub aela by aela.psts; } psts;
feature init { script mong; sub [mona mone] by [mona.init mone.init]; } init;
feature medi { script mong; sub [mona mone] by [mona.medi mone.medi]; } medi;
feature fina { script mong; sub [mona mone] by [mona.fina mone.fina]; } fina;
feature liga { script latn; sub bka bka by bka_bka; } liga;
feature abvm { script tibt; pos base [ka kha kha_subka circle] <anchor 300 520> mark @TIBETAN_ABOVE; } abvm;
feature blwm { script tibt; pos base [ka kha kha_subka circle] <anchor 300 -20> mark @TIBETAN_BELOW; } blwm;
feature mark {
    script latn;
    pos base [bka bka_bka] <anchor 290 -20> mark @BALINESE;
    script sinh;
    pos base [sika circle] <anchor 280 420> mark @SINHALA;
} mark;
"""
CONJUNCTS_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "ellipsis": (0x2026, 300, (40, 0, 260, 120)),
    "joiner": (0x200D, 0, None),
    "ka": (0xD9A, 560, (40, 0, 520, 480)),
    "pa": (0xDB4, 500, (40, 0, 460, 240)),
    "ya": (0xDBA, 540, (40, 0, 500, 360)),
    "ra": (0xDBB, 420, (40, 0, 380, 600)),
    "ssa": (0xDC2, 580, (40, 0, 540, 120)),
    "lakuna": (0xDCA, 0, (-300, 540, -60, 660)),
    "rakar": (None, 0, (-480, -150, -80, -30)),
    "yansa": (None, 320, (20, 120, 280, 720)),
    "ka_ssa": (None, 900, (40, 0, 860, 660)),
}
CONJUNCTS_FEATURES = """
languagesystem DFLT dflt;
languagesystem sinh dflt;
feature akhn { script sinh; sub ka lakuna joiner ssa by ka_ssa; } akhn;
feature vatu { script sinh; sub lakuna joiner ra by rakar; sub lakuna joiner ya by yansa; } vatu;
"""
CLUSTERS_GLYPHS = {name: CONJUNCTS_GLYPHS[name] for name in CONJUNCTS_GLYPHS if name != "ellipsis"} | {
    "circle": (0x25CC, 500, (60, 100, 440, 300)),
    "nonjoiner": (0x200C, 0, None),
    "e": (0xDD9, 300, (40, 0, 260, 840)),
    "aa": (0xDCF, 260, (40, 0, 220, 360)),
    "ee": (0xDDA, 560, (40, 0, 520, 60)),
    "o": (0xDDC, 560, (40, 0, 520, 60)),
    "ssa_lakuna": (None, 580, (40, 0, 540, 780)),
    "repaya": (None, 250, (0, 600, 250, 840)),
    "halanta": (0xF84, 0, (-300, -150, -60, -30)),
    "khmr.e": (0x17C1, 300, (40, 0, 260, 840)),
    "coeng": (0x17D2, 0, (-300, -150, -60, -30)),
    "mym2.e": (0x1031, 300, (40, 0, 260, 840)),
    "nga": (0x1004, 560, (40, 0, 520, 350)),
    "asat": (0x103A, 0, (-180, 620, -60, 740)),
    "virama": (0x1039, 0, (-300, -150, -60, -30)),
    "medya": (0x103B, 220, (40, -100, 180, 350)),
    "medwa": (0x103D, 0, (-440, -150, -320, -30)),
    "medha": (0x103E, 0, (-180, -150, -60, -30)),
    # Two letters as one glyph, a letter beside another, and a letter with a vowel sign after and before it.
    "joined": (None, 1000, (40, 0, 960, 120)),
    "beside": (None, 500, (40, 0, 460, 120)),
    "sign_after": (None, 800, (40, 0, 760, 120)),
    "sign_before": (None, 800, (40, 360, 760, 480)),
}
WHOLE_CLUSTERS_GLYPHS = {
    "kka": (0x1780, 500, (40, 0, 460, 600)),
    "khmr.aa": (0x17B6, 300, (40, 0, 260, 360)),
    "mym2.aa": (0x102C, 300, (40, 0, 260, 360)),
    "medra": (0x103C, 200, (40, -200, 160, 240)),
}
# What joins two letters of each script, x and y, within a cluster. ``pres`` joins them the other way round.
CLUSTERS_FEATURES = {"sinh": "akhn", "tibt": "akhn", "khmr": "blwf", "mym2": "blwf"}
CLUSTERS_LETTERS = {"sinh": "\u0d9c\u0da2", "tibt": "\u0f42\u0f44", "khmr": "\u1781\u1782", "mym2": "\u1002\u1003"}
# A letter, those that each become one glyph with it if they are before it, in features of their own, then one that
# changes before it in the feature above, one that does so in ``pres``, and one that becomes a glyph with a vowel sign.
_SPLIT = "locl ccmp rphf pref blwf abvf pstf cfar pres abvs blws psts clig rlig rclt calt liga"
CLUSTERS_PAIRS = {
    "sinh": (
        "\u0d9b\u0d9d\u0d9e\u0d9f\u0da0\u0da1\u0da3\u0da4\u0da5\u0da6\u0da7\u0da8\u0da9\u0daa"
        "\u0dab\u0dac\u0dad\u0dae\u0daf\u0db0\u0db1\u0db3\u0db5\u0db6\u0db7\u0db8\u0db9",
        "locl ccmp nukt akhn rphf pref rkrf half abvf blwf vatu cjct pstf "
        "pres abvs blws psts haln rlig rclt calt liga clig",
    ),
    "khmr": ("".join(map(chr, range(0x1783, 0x1798))), _SPLIT),
    "mym2": ("".join(map(chr, range(0x1005, 0x101A))), _SPLIT),
}


def _clusters(whole=False):
    """The glyphs and features of a font for clusters."""
    glyphs, rules = CLUSTERS_GLYPHS | (WHOLE_CLUSTERS_GLYPHS if whole else {}), {}

    def add(feature, tag, rule):
        rules.setdefault(feature, {}).setdefault(tag, []).append(rule)

    for tag, (letters, features) in CLUSTERS_PAIRS.items():
        names = [f"{tag}.{number}" for number in range(len(letters))]
        glyphs |= {name: (ord(letter), 500, (40, 0, 460, 600)) for name, letter in zip(names, letters, strict=True)}
        first, *pairs, early, late, signed = names
        for name, feature in zip(pairs, features.split(), strict=True):
            add(feature, tag, f"sub {name} {first} by joined;")
            if whole:
                add(feature, tag, f"sub {name} {'aa' if tag == 'sinh' else f'{tag}.aa'} by sign_after;")
        add(CLUSTERS_FEATURES[tag], tag, f"sub {early}' {first} by beside;")
        add("pres", tag, f"sub {late}' {first} by beside;")
        sign = "e" if tag == "sinh" else f"{tag}.e"
        add(CLUSTERS_FEATURES[tag], tag, f"sub {signed} {sign} by sign_after; sub {sign} {signed} by sign_before;")
    for tag, (x, y) in CLUSTERS_LETTERS.items():
        glyphs |= {
            f"{tag}.x": (ord(x), 500, (40, 0, 460, 240)),
            f"{tag}.y": (ord(y), 500, (40, 0, 460, 600)),
            f"{tag}.xy": (None, 1000, (40, 0, 960, 120)),
            f"{tag}.yx": (None, 1000, (40, 360, 960, 480)),
        }
        add(CLUSTERS_FEATURES[tag], tag, f"sub {tag}.x {tag}.y by {tag}.xy;")
        add("pres", tag, f"sub {tag}.y {tag}.x by {tag}.yx;")
    add("akhn", "sinh", "sub ka [lakuna joiner] [joiner lakuna] ssa by ka_ssa; sub ssa lakuna by ssa_lakuna;")
    # Whether a repaya moves could depend on the feature that makes it.
    add("akhn" if whole else "rphf", "sinh", "sub ra lakuna joiner by repaya;")
    if whole:
        add("akhn", "tibt", "sub tibt.x halanta tibt.y by tibt.xy;")
    add("vatu", "sinh", "sub lakuna joiner ra by rakar; sub lakuna joiner ya by yansa;")
    languages = "".join(f"languagesystem {tag} dflt;\n" for tag in CLUSTERS_LETTERS)
    blocks = (
        f"feature {feature} {{\n"
        + "".join(f"script {tag}; {' '.join(found)}\n" for tag, found in scripts.items())
        + f"}} {feature};\n"
        for feature, scripts in rules.items()
    )
    return glyphs, "languagesystem DFLT dflt;\n" + languages + "".join(blocks)


MYANMAR_MARK = """
markClass [asat] <anchor -150 -20> @BELOW;
feature blwm { script mym2; pos base [nga mym2.0] <anchor 300 -20> mark @BELOW; } blwm;
"""
KHMER_MYANMAR_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "circle": (0x25CC, 500, (60, 100, 440, 300)),
    # Khmer: two letters, the coeng that makes the next one subscript, vowel signs before, after, above and below
    # the letter, and the second part of a vowel sign of two.
    "kka": (0x1780, 600, (40, 0, 560, 500)),
    "kro": (0x179A, 580, (40, 0, 540, 300)),
    "coeng": (0x17D2, 0, None),
    "kka.sub": (None, 0, (-520, -300, -120, -100)),
    "kro.pre": (None, 240, (40, -300, 200, 300)),
    "ke": (0x17C1, 300, (40, 0, 260, 650)),
    "kaa": (0x17B6, 260, (40, 0, 220, 500)),
    "koo": (0x17C4, 280, (40, 0, 240, 250)),
    "ki": (0x17B7, 0, (-200, 600, -60, 760)),
    "ku": (0x17BB, 0, (-220, -260, -100, -120)),
    "ke_kka": (None, 900, (40, 0, 860, 150)),
    # Myanmar: two letters, asat, the virama that stacks the next letter, medial ra and ya, and vowel signs before,
    # after and above the letter.
    "mka": (0x1000, 600, (40, 0, 560, 450)),
    "mnga": (0x1004, 560, (40, 0, 520, 350)),
    "asat": (0x103A, 0, (-180, 620, -60, 740)),
    "virama": (0x1039, 0, None),
    "mka.sub": (None, 0, (-500, -300, -100, -120)),
    "kinzi": (None, 0, (-300, 640, -100, 800)),
    "medra": (0x103C, 200, (40, -200, 160, 650)),
    "medya": (0x103B, 220, (40, -100, 180, 350)),
    "me": (0x1031, 300, (40, 0, 260, 400)),
    "maa": (0x102C, 260, (40, 0, 220, 450)),
    "mi": (0x102D, 0, (-220, 600, -80, 720)),
    "me_mka": (None, 900, (40, 0, 860, 120)),
    "medra_mka": (None, 800, (40, 0, 760, 650)),
}
KHMER_MYANMAR_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem khmr dflt;
languagesystem mym2 dflt;
markClass [ki] <anchor -130 560> @KHMER_ABOVE;
markClass [ku] <anchor -160 -60> @KHMER_BELOW;
markClass [mi asat kinzi] <anchor -150 560> @MYANMAR_ABOVE;
feature pref { script khmr; sub coeng kro by kro.pre; } pref;
feature blwf { script khmr; sub coeng kka by kka.sub; script mym2; sub virama mka by mka.sub; } blwf;
feature rphf { script mym2; sub mnga asat virama by kinzi; } rphf;
feature pres {
    script khmr;
    sub ke kka by ke_kka;
    script mym2;
    sub me mka by me_mka;
    sub medra mka by medra_mka;
} pres;
feature abvm {
    script khmr;
    pos base [kka kro circle] <anchor 300 520> mark @KHMER_ABOVE;
    script mym2;
    pos base [mka mnga circle] <anchor 300 480> mark @MYANMAR_ABOVE;
} abvm;
feature blwm { script khmr; pos base [kka kro circle] <anchor 300 -20> mark @KHMER_BELOW; } blwm;
"""
HEBREW_BITS = {"unicode": 0b1 | 1 << 11 | 1 << 31, "pages": 0b100001}


def fitted_font_bytes(family="Pillow WMF Hebrew Fitted", *, instructed=False):
    """A font for Hebrew with other widths on the device: four fifths of the scaled ones by a table for each size, or
    three pixels less by the letters' instructions."""
    from fontTools.ttLib import TTFont, newTable
    from fontTools.ttLib.tables.ttProgram import Program

    data = font_bytes(family, HEBREW_GLYPHS, FITTED_FEATURES, **HEBREW_BITS)
    with TTFont(BytesIO(data), recalcTimestamp=False) as font:
        font["head"].flags |= 0x10
        if instructed:
            for name in ("alef", "bet"):
                glyph = font["glyf"][name]
                glyph.program = Program()
                # The advance's point follows those of the outline and the origin.
                glyph.program.fromAssembly(["SVTCA[1]", f"PUSHW[] {len(glyph.coordinates) + 1} -192", "SHPIX[]"])
            font["maxp"].maxSizeOfInstructions, font["maxp"].maxStackElements = 8, 2
        else:
            table = font["hdmx"] = newTable("hdmx")
            table.version = 0
            table.hdmx = {
                size: {name: round(advance * size * 0.8 / 1000) for name, (advance, _) in font["hmtx"].metrics.items()}
                for size in range(6, 101)
            }
        data = BytesIO()
        font.save(data)
    return data.getvalue()


def hebrew_font_bytes():
    return font_bytes(HEBREW, HEBREW_GLYPHS, HEBREW_FEATURES, **HEBREW_BITS)


def marks_font_bytes():
    return font_bytes(MARKS, MARKS_GLYPHS, MARKS_FEATURES, **HEBREW_BITS)


def any_marks_font_bytes():
    """With presentation forms for alef with patah and for shin with dagesh, without and with its dot."""
    forms = {
        "alefpatah": (0xFB2E, 600, (40, 100, 520, 420)),
        "shindagesh": (0xFB49, 700, (40, 0, 660, 200)),
        "shindageshshindot": (0xFB2C, 700, (40, 200, 660, 500)),
    }
    return font_bytes(ANY_MARKS, MARKS_GLYPHS | forms, ANY_MARKS_FEATURES, **HEBREW_BITS)


_POINTED = (".notdef", "space", "dottedcircle", "alef", "bet", "shin", "shindot", "holam", "patah")


def pointed_forms_font_bytes():
    """Without any layout, with a presentation form for vav with holam and one for bet with rafe, and none with a dagesh."""
    points = {"dagesh": (0x5BC, 120, (20, 200, 100, 300)), "rafe": (0x5BF, 220, (20, 520, 200, 580))}
    forms = {
        "vav": (0x5D5, 300, (60, 0, 240, 420)),
        "vavholam": (0xFB4B, 320, (40, 0, 160, 700)),
        "betrafe": (0xFB4C, 560, (40, 0, 560, 620)),
    }
    letters = {name: MARKS_GLYPHS[name] for name in _POINTED}
    glyphs = letters | points | forms
    return font_bytes(POINTED_FORMS, glyphs, "", **HEBREW_BITS)


def plain_marks_font_bytes():
    """Without the points, which the shaping library composes by itself in such a font."""
    glyphs = {name: shape for name, shape in MARKS_GLYPHS.items() if not 0x591 <= (shape[0] or 0) <= 0x5C7}
    return font_bytes(PLAIN_MARKS, glyphs, "", **HEBREW_BITS)


# Two letters and a ligature of them in each of three scripts, all with rules that pass over accents.
LOOSE_ACCENTS_GLYPHS = {name: MARKS_GLYPHS[name] for name in (".notdef", "space", "acute", "dottedcircle")} | {
    "A": (0x41, 620, (20, 0, 560, 600)),
    "V": (0x56, 600, (20, 100, 540, 600)),
    "Alpha": (0x391, 640, (20, 0, 560, 300)),
    "Upsilon": (0x3A5, 600, (20, 300, 540, 600)),
    "Acyrillic": (0x410, 660, (20, 0, 260, 600)),
    "Ucyrillic": (0x423, 600, (280, 0, 540, 600)),
    "f": (0x66, 520, (40, 0, 440, 100)),
    "i": (0x69, 260, (60, 0, 180, 400)),
    "fi": (None, 700, (40, 0, 640, 200)),
}
LOOSE_ACCENTS_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem grek dflt;
languagesystem cyrl dflt;
markClass acute <anchor 160 480> @ABOVE;
feature liga { lookupflag IgnoreMarks; sub f i by fi; } liga;
feature kern {
    lookupflag IgnoreMarks;
    pos A V -300;
    pos Alpha Upsilon -300;
    pos Acyrillic Ucyrillic -300;
} kern;
feature mark {
    pos base [A V Alpha Upsilon Acyrillic Ucyrillic f i] <anchor 300 620> mark @ABOVE;
    pos ligature fi <anchor 200 220> mark @ABOVE ligComponent <anchor 500 220> mark @ABOVE;
} mark;
feature mkmk { pos mark acute <anchor 130 760> mark @ABOVE; } mkmk;
"""


def loose_accents_font_bytes():
    unicode = 0b11 | 1 << 6 | 1 << 7 | 1 << 9 | 1 << 31
    return font_bytes(LOOSE_ACCENTS, LOOSE_ACCENTS_GLYPHS, LOOSE_ACCENTS_FEATURES, unicode=unicode, pages=0b1101)


def upright_font_bytes():
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240), "cells": UPRIGHT_CELLS}
    return font_bytes(UPRIGHT, UPRIGHT_GLYPHS, UPRIGHT_FEATURES, **options)


SYLLABICS_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    # Ethiopic: syllables, the combining gemination mark, wordspace, full stop and a digit.
    "eha": (0x1200, 560, (40, 0, 520, 600)),
    "ela": (0x1208, 520, (40, 0, 480, 440)),
    "ea": (0x12A0, 600, (40, 0, 560, 520)),
    "egem": (0x135F, 0, (-300, 640, -80, 860)),
    "espace": (0x1361, 260, (60, 100, 200, 400)),
    "estop": (0x1362, 300, (40, 0, 260, 300)),
    "eone": (0x1369, 440, (40, 300, 400, 560)),
    "eha_la": (None, 900, (40, 0, 860, 260)),
    # Cherokee, Canadian syllabics and Lisu, each with a ligature of two letters.
    "ca": (0x13A0, 580, (40, 0, 540, 640)),
    "ce": (0x13A1, 520, (40, 0, 480, 360)),
    "cmv": (0x13F5, 560, (40, 0, 520, 500)),
    "ca_e": (None, 880, (40, 0, 840, 220)),
    "kh": (0x1400, 300, (40, 250, 260, 330)),
    "ke": (0x1401, 540, (40, 0, 500, 560)),
    "ka": (0x140A, 560, (40, 0, 520, 420)),
    "kstop": (0x166E, 320, (40, 0, 280, 280)),
    "ke_a": (None, 900, (40, 0, 860, 300)),
    "lba": (0xA4D0, 600, (40, 0, 560, 620)),
    "lpa": (0xA4D1, 580, (40, 0, 540, 480)),
    "ltone": (0xA4F8, 240, (40, 500, 200, 700)),
    "lcomma": (0xA4FE, 260, (40, 0, 220, 200)),
    "lstop": (0xA4FF, 280, (40, 0, 240, 260)),
    "lba_pa": (None, 940, (40, 0, 900, 300)),
    # Signs at the ends of three blocks of India, and a ligature that needs the newer layout of Gujarati.
    "jabbr": (0xAF0, 360, (40, 300, 320, 640)),
    "jrupee": (0xAF1, 540, (40, 0, 500, 560)),
    "oisshar": (0xB70, 400, (40, 0, 360, 460)),
    "owa": (0xB71, 520, (40, 0, 480, 400)),
    "kjihva": (0xCF1, 420, (40, 200, 380, 600)),
    "jabbr_rupee": (None, 860, (40, 0, 820, 280)),
}
SYLLABICS_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
languagesystem ethi dflt;
languagesystem cher dflt;
languagesystem cans dflt;
languagesystem yi   dflt;
languagesystem gjr2 dflt;
languagesystem ory2 dflt;
languagesystem knd2 dflt;
markClass [egem] <anchor -190 600> @ETHIOPIC;
feature liga {
    script ethi;
    sub eha ela by eha_la;
    script cher;
    sub ca ce by ca_e;
    script cans;
    sub ke ka by ke_a;
    script yi;
    sub lba lpa by lba_pa;
} liga;
feature akhn {
    script gjr2;
    sub jabbr jrupee by jabbr_rupee;
    script ory2;
    sub owa owa by owa;
    script knd2;
    sub kjihva kjihva by kjihva;
} akhn;
feature mark { script ethi; pos base [eha ela ea eha_la] <anchor 280 600> mark @ETHIOPIC; } mark;
"""


THAANA_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "period": (0x2E, 250, (60, 0, 180, 120)),
    "circle": (0x25CC, 600, (100, 200, 500, 420)),
    # Letters of different widths and heights, the fili above and below, sukun, and Thaana's comma.
    "haa": (0x780, 560, (40, 0, 520, 420)),
    "shaviyani": (0x781, 520, (40, 0, 480, 560)),
    "noonu": (0x782, 480, (40, 0, 440, 360)),
    "raa": (0x783, 440, (40, 0, 400, 300)),
    "baa": (0x784, 600, (40, 0, 560, 480)),
    "alifu": (0x787, 300, (60, 0, 240, 640)),
    "abafili": (0x7A6, 0, (-300, 560, -80, 640)),
    "aabaafili": (0x7A7, 0, (-340, 560, -60, 680)),
    "ibifili": (0x7A8, 0, (-300, -220, -80, -140)),
    "eebeefili": (0x7A9, 0, (-340, -260, -60, -140)),
    "ubufili": (0x7AA, 0, (-260, 560, -120, 760)),
    "sukun": (0x7B0, 0, (-280, 600, -100, 780)),
    "comma": (0x60C, 240, (40, 0, 200, 260)),
    "haa_sukun": (None, 560, (40, 0, 520, 760)),
    "three": (0x33, 520, (160, 0, 360, 650)),
}
THAANA_FEATURES = """
languagesystem DFLT dflt;
languagesystem thaa dflt;
markClass [abafili aabaafili ubufili sukun] <anchor -190 520> @ABOVE;
markClass [ibifili eebeefili] <anchor -190 -100> @BELOW;
feature ccmp { script thaa; sub haa sukun by haa_sukun; } ccmp;
feature mark {
    script thaa;
    pos base [haa shaviyani noonu raa baa alifu haa_sukun circle] <anchor 280 480> mark @ABOVE;
    pos base [haa shaviyani noonu raa baa alifu haa_sukun circle] <anchor 280 -40> mark @BELOW;
} mark;
"""
THAANA_BITS = {"unicode": 0b1 | 1 << 31, "pages": 0b1000001}


def thaana_font_bytes():
    return font_bytes(THAANA, THAANA_GLYPHS, THAANA_FEATURES, **THAANA_BITS)


def plain_thaana_font_bytes():
    """The same glyphs without OpenType layout."""
    glyphs = {name: shape for name, shape in THAANA_GLYPHS.items() if shape[0] is not None or name == ".notdef"}
    return font_bytes(PLAIN_THAANA, glyphs, "", **THAANA_BITS)


def hyphens_glyphs(units, hyphen):
    """Hebrew letters as those of the controls font, and a soft hyphen of another advance, at an em of ``units``."""
    scaled = lambda values: tuple(value * units // 1000 for value in values)  # noqa: E731
    glyphs = {
        ".notdef": (None, 500, (50, 0, 400, 500)),
        "space": (0x20, 300, None),
        "alef": (0x5D0, 600, (-80, 0, 520, 600)),
        "bet": (0x5D1, 560, (40, 0, 640, 140)),
        "gimel": (0x5D2, 440, (60, 0, 360, 450)),
    }
    result = {
        name: (code, advance * units // 1000, box and scaled(box)) for name, (code, advance, box) in glyphs.items()
    }
    result["softhyphen"] = (0xAD, hyphen, (40 * units // 1000, 450 * units // 1000, hyphen - 40, 530 * units // 1000))
    return result


# A Hebrew script in GSUB, as the controls font has, with a ligature that the sheets never form.
HYPHENS_FEATURES = """
languagesystem DFLT dflt;
languagesystem hebr dflt;
feature ccmp { sub gimel gimel gimel by gimel; } ccmp;
"""


def hyphens_font_bytes():
    return font_bytes(HYPHENS, hyphens_glyphs(1000, 200), HYPHENS_FEATURES, unicode=0b11 | 1 << 11, pages=0b100001)


def hyphens_dash_font_bytes():
    """The first of them with a hyphen-minus 0.3 em wide."""
    glyphs = hyphens_glyphs(1000, 200) | {"hyphen": (0x2D, 300, (40, 250, 260, 330))}
    return font_bytes(HYPHENS_DASH, glyphs, HYPHENS_FEATURES, unicode=0b11 | 1 << 11, pages=0b100001)


def hyphens_notdef_font_bytes():
    """The first of them with a glyph 0 that is 0.3 em wide instead of half an em."""
    glyphs = hyphens_glyphs(1000, 200) | {".notdef": (None, 300, (50, 0, 250, 500))}
    return font_bytes(HYPHENS_NOTDEF, glyphs, HYPHENS_FEATURES, unicode=0b11 | 1 << 11, pages=0b100001)


def hyphens_large_font_bytes():
    options = {"unicode": 0b11 | 1 << 11, "pages": 0b100001, "units": 2048}
    options |= {"typographic": (1741, -307), "windows": (1741, 307), "underline": (-164, 102)}
    return font_bytes(HYPHENS_LARGE, hyphens_glyphs(2048, 1200), HYPHENS_FEATURES, **options)


ASTRAL_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "circle": (0x25CC, 600, (100, 200, 500, 420)),
    # Beyond U+FFFF: two Gothic letters and their ligature, a combining musical symbol, a face and two ideographs
    # of CJK Extension B.
    "ahsa": (0x10330, 560, (40, 0, 520, 600)),
    "bairkan": (0x10331, 520, (40, 0, 480, 380)),
    "ahsa_bairkan": (None, 940, (40, 0, 900, 260)),
    "tremolo": (0x1D167, 0, (-300, 640, -80, 860)),
    "face": (0x1F600, 860, (60, 100, 800, 700)),
    "ideograph": (0x20000, 1000, (80, -100, 920, 780)),
    "ideograph2": (0x20001, 1000, (80, 300, 920, 500)),
}
ASTRAL_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
markClass [tremolo] <anchor -190 600> @ABOVE;
feature liga { sub ahsa bairkan by ahsa_bairkan; } liga;
feature mark { pos base [A ahsa bairkan ahsa_bairkan circle] <anchor 280 600> mark @ABOVE; } mark;
"""


def astral_font_bytes():
    """Characters beyond U+FFFF in a format 12 character map, with the bit for them among the blocks."""
    return font_bytes(ASTRAL, ASTRAL_GLYPHS, ASTRAL_FEATURES, unicode=0b1, pages=0b1, more_unicode=1 << 25)


# Letters, digits and signs whose ink passes their advances on both sides. Windows takes signs from a font that has a b.
SIGNS_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (-90, 0, 700, 300)),
    "b": (0x62, 540, (-60, 200, 630, 700)),
    "one": (0x31, 450, (-70, 0, 510, 420)),
    "raised": (0xB2, 410, (-80, 400, 480, 760)),
    "wide": (0xFF11, 930, (-50, 100, 990, 380)),
    "dash": (0x2013, 520, (-100, 240, 610, 340)),
    "quote": (0x201C, 430, (-60, 480, 520, 740)),
    "dots": (0x2026, 870, (-110, -60, 960, 60)),
    "star": (0x2605, 780, (-80, 60, 870, 640)),
    "euro": (0x20AC, 560, (-40, 60, 640, 560)),
}
# Each kind of pair has a lookup of its own, since versions of fontTools share out the pairs of one differently.
SIGNS_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
lookup letters { pos [A b] [dash quote dots star raised wide] 210; } letters;
lookup signs { pos [dash quote dots star raised wide] [A b] 210; } signs;
lookup digits { pos one [dash quote dots star raised] -130; } digits;
feature kern { lookup letters; lookup signs; lookup digits; } kern;
"""


# Pairs of a kind: of signs, two of which also move the second one, of raised and wide digits, and of letters.
KERNED_SIGNS_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
lookup moved { pos quote <0 0 150 0> dash <90 110 60 0>; } moved;
lookup signs { pos [dash quote dots star] [dash quote dots star] 160; } signs;
lookup digits { pos [raised wide] [raised wide] 230; } digits;
lookup letters { pos [A b] [A b] 270; } letters;
feature kern { lookup moved; lookup signs; lookup digits; lookup letters; } kern;
"""


def signs_font_bytes(name=SIGNS, features=SIGNS_FEATURES, pages=0b1):
    return font_bytes(name, SIGNS_GLYPHS, features, unicode=0b11 | 1 << 31, pages=pages)


def kerned_signs_font_bytes():
    return signs_font_bytes(KERNED_SIGNS, KERNED_SIGNS_FEATURES)


def turned_signs_font_bytes():
    """The font that kerns signs, with Japanese as a code page, so that it has a form for vertical text."""
    return signs_font_bytes(TURNED_SIGNS, KERNED_SIGNS_FEATURES, pages=1 | 1 << 17)


def emoji_signs_font_bytes():
    """The font that kerns signs, with two of those that Windows has a font for emoji for."""
    glyphs = SIGNS_GLYPHS | {"sun": (0x2600, 640, (-40, 0, 600, 480)), "face": (0x1F600, 860, (60, 100, 800, 700))}
    features = KERNED_SIGNS_FEATURES.replace("dots star]", "dots star sun face]")
    return font_bytes(EMOJI_SIGNS, glyphs, features, unicode=0b11 | 1 << 31, pages=1, more_unicode=1 << 25)


def syllabics_font_bytes():
    return font_bytes(SYLLABICS, SYLLABICS_GLYPHS, SYLLABICS_FEATURES, unicode=0b1, pages=0b1)


def universal_font_bytes():
    return font_bytes(UNIVERSAL, UNIVERSAL_GLYPHS, UNIVERSAL_FEATURES)


def conjuncts_font_bytes():
    return font_bytes(CONJUNCTS, CONJUNCTS_GLYPHS, CONJUNCTS_FEATURES)


def clusters_font_bytes():
    return font_bytes(CLUSTERS, *_clusters())


def whole_clusters_font_bytes():
    return font_bytes(WHOLE_CLUSTERS, *_clusters(whole=True))


def khmer_with_gdef_font_bytes(family=KHMER_WITH_GDEF, **options):
    """``WHOLE_CLUSTERS`` with a mark for Myanmar, and so with GPOS and GDEF tables that have nothing for Khmer."""
    glyphs, features = _clusters(whole=True)
    return font_bytes(family, glyphs, features + MYANMAR_MARK, **options)


def khmer_without_gdef_font_bytes():
    return khmer_with_gdef_font_bytes(KHMER_WITHOUT_GDEF, without=("GDEF",))


def khmer_myanmar_font_bytes():
    return font_bytes(KHMER_MYANMAR, KHMER_MYANMAR_GLYPHS, KHMER_MYANMAR_FEATURES)


def upright_plain_cff_font_bytes():
    """Without the tables for vertical text."""
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240)}
    return font_bytes(UPRIGHT_PLAIN_CFF, UPRIGHT_GLYPHS, UPRIGHT_FEATURES, cff=True, **options)


def upright_cff_font_bytes():
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240), "cells": UPRIGHT_CELLS}
    return font_bytes(UPRIGHT_CFF, UPRIGHT_GLYPHS, UPRIGHT_FEATURES, cff=True, **options)


def upright_positions_font_bytes():
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240), "cells": POSITIONS_CELLS}
    return font_bytes(UPRIGHT_POSITIONS, POSITIONS_GLYPHS, POSITIONS_FEATURES, **options)


def upright_vert_font_bytes():
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240), "cells": POSITIONS_CELLS}
    return font_bytes(UPRIGHT_VERT, VERT_GLYPHS, POSITIONS_FEATURES, **options)


def vert_font_bytes(name):
    family, features, without = VERT_FONTS[name]
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240), "cells": POSITIONS_CELLS}
    return font_bytes(family, VERT_TABLES_GLYPHS, VERT_LANGUAGES + features, without=without, **options)


def upright_anchors_font_bytes():
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240), "cells": POSITIONS_CELLS}
    return font_bytes(UPRIGHT_ANCHORS, ANCHORS_GLYPHS, ANCHORS_FEATURES, **options)


def upright_joins_font_bytes():
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240), "cells": POSITIONS_CELLS}
    return font_bytes(UPRIGHT_JOINS, JOINS_GLYPHS, JOINS_FEATURES, **options)


def upright_heights_font_bytes():
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240), "cells": HEIGHTS_CELLS}
    return font_bytes(UPRIGHT_HEIGHTS, HEIGHTS_GLYPHS, HEIGHTS_FEATURES, **options)


def upright_widths_font_bytes():
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "typographic": (780, -240), "cells": WIDTHS_CELLS}
    return font_bytes(UPRIGHT_WIDTHS, WIDTHS_GLYPHS, UPRIGHT_FEATURES, **options)


def whole_font_bytes():
    return font_bytes(FAMILY_WHOLE, GLYPHS | WHOLE_GLYPHS)


# Boxes of two alphabets and the spaces that no code page has, without kerning, which draws them another way.
SPACES = "Pillow WMF Spaces"
SPACES_GLYPHS = {name: GLYPHS[name] for name in (".notdef", "space", "A", "B", "Ghe", "De")} | {
    f"uni{character:04X}": (character, width, None)
    for character, width in zip(
        (*range(0x2000, 0x200B), 0x202F, 0x205F),
        (480, 960, 500, 1000, 340, 260, 180, 560, 220, 200, 100, 210, 230),
        strict=True,
    )
}


def spaces_font_bytes():
    return font_bytes(SPACES, SPACES_GLYPHS, "", unicode=0b11 | 1 << 9 | 1 << 31, pages=0b101)


def fallback_font_bytes():
    return font_bytes(FALLBACK, FALLBACK_GLYPHS, "", unicode=0b1, pages=0b1)


def linked_font_bytes(family=LINKED, windows=(740, 220)):
    features = "feature vert { sub comma by comma.vert; } vert;"
    cells = {"comma.vert": (620, 90), "ideograph": (1000, 470)}
    options = {"unicode": 0b1 | 1 << 31, "pages": 1 | 1 << 17, "windows": windows, "cells": cells}
    return font_bytes(family, LINKED_GLYPHS, features, **options)


def fallback_link_font_bytes():
    options = {"unicode": 0b1, "pages": 1 | 1 << 17, "windows": (760, 180)}
    options |= {"underline": (-220, 110), "strikeout": (300, 90)}
    return font_bytes(FALLBACK_LINK, FALLBACK_LINK_GLYPHS, "", **options)


def controls_font_bytes():
    return font_bytes(CONTROLS, CONTROLS_GLYPHS, CONTROLS_FEATURES, unicode=0b11 | 1 << 11 | 1 << 13, pages=0b1100001)


# The Arabic letters that GDI+ reads from left to right, with a dotted circle for marks before them, kerning between
# them and a placement of the last form of noon.
TURNED_ARABIC_GLYPHS = {
    name: CONTROLS_GLYPHS[name]
    for name in (".notdef", "space", "A", "fatha", "beh", "beh.init", "beh.medi", "beh.fina")
    + ("noon", "noon.init", "noon.medi", "noon.fina")
} | {"circle": (0x25CC, 700, (100, 250, 600, 350))}
TURNED_ARABIC_FEATURES = """
languagesystem DFLT dflt;
languagesystem arab dflt;
markClass [fatha] <anchor -120 560> @ARABIC;
feature init { sub [beh noon] by [beh.init noon.init]; } init;
feature medi { sub [beh noon] by [beh.medi noon.medi]; } medi;
feature fina { sub [beh noon] by [beh.fina noon.fina]; } fina;
feature kern { pos [beh beh.init beh.medi beh.fina] [noon noon.init noon.medi noon.fina] -150; } kern;
feature dist { pos noon.fina <0 120 0 0>; } dist;
feature mark {
    pos base [beh beh.init beh.medi beh.fina noon noon.init noon.medi noon.fina circle] <anchor 260 440> mark @ARABIC;
} mark;
"""


# The same, but its composition deletes noon, or replaces it by a glyph of its own.
TURNED_DELETION_FEATURES = TURNED_ARABIC_FEATURES + "feature ccmp { sub noon by NULL; } ccmp;\n"
TURNED_ALTERNATE_GLYPHS = TURNED_ARABIC_GLYPHS | {"noon.alt": (None, 560, (40, 300, 520, 400))}
TURNED_ALTERNATE_FEATURES = TURNED_ARABIC_FEATURES + "feature ccmp { sub noon by noon.alt; } ccmp;\n"


def turned_deletion_font_bytes():
    return font_bytes(
        TURNED_DELETION, TURNED_ARABIC_GLYPHS, TURNED_DELETION_FEATURES, unicode=0b11 | 1 << 13, pages=0b1000001
    )


# Latin letters of which the composition deletes B, so that A and o could join over it.
DELETION_GLYPHS = {name: GLYPHS[name] for name in (".notdef", "space", "A", "B", "o", "ffi")}
DELETION_FEATURES = """
languagesystem DFLT dflt;
languagesystem latn dflt;
feature ccmp { sub B by NULL; } ccmp;
feature liga { sub A o by ffi; } liga;
"""


def deletion_font_bytes():
    return font_bytes(DELETION, DELETION_GLYPHS, DELETION_FEATURES, unicode=0b1, pages=0b1)


# Two letters of each script by its tag. The composition gives the first another form and deletes the second, and two of
# the first join.
VIRAMAS = {"dev2": "\u094d", "tml2": "\u0bcd"}
DELETED = {
    "latn": "ao",
    "grek": "\u03b1\u03b2",
    "cyrl": "\u0431\u0432",
    "hebr": "\u05d0\u05d1",
    "thaa": "\u0780\u0781",
    "dev2": "\u0915\u0924",
    "tml2": "\u0b95\u0ba4",
    "sinh": "\u0d9a\u0dad",
    "thai": "\u0e01\u0e02",
    "lao ": "\u0e81\u0e82",
    "tibt": "\u0f40\u0f41",
    "mym2": "\u1000\u1001",
    "hang": "\uac00\ub098",
    "khmr": "\u1780\u1781",
    "mong": "\u1820\u1821",
}
DELETIONS_GLYPHS = {name: GLYPHS[name] for name in (".notdef", "space")} | {
    name + tag.strip(): glyph
    for tag, letters in DELETED.items()
    for name, glyph in {
        "kept.": (ord(letters[0]), 400, (40, 0, 340, 200)),
        "formed.": (None, 460, (40, 300, 400, 700)),
        "gone.": (ord(letters[1]), 300, (40, 0, 220, 600)),
        "joined.": (None, 800, (40, -150, 740, 150)),
    }.items()
}
DELETIONS_GLYPHS |= {f"virama.{tag}": (ord(sign), 0, (-300, -300, -80, -80)) for tag, sign in VIRAMAS.items()}
DELETIONS_GLYPHS["half.dev2"] = None, 260, (40, 100, 220, 500)


def _deletions_features():
    """All in the scripts' own features. Without rules under GPOS and classes some engines leave a script alone."""
    tags = [tag.strip() for tag in DELETED]
    every = " ".join(f"{name}.{tag}" for name in ("kept", "formed", "gone") for tag in tags)
    joined = " ".join(f"joined.{tag}" for tag in tags)
    rules = {
        "ccmp": "sub kept.{0} by formed.{0}; }} change_{0}; lookup delete_{0} {{ sub gone.{0} by NULL; }} delete_{0};",
        "liga": "sub formed.{0} formed.{0} by joined.{0}; }} join_{0};",
        "kern": "pos gone.{0} gone.{0} 40; }} space_{0};",
    }
    lookups = {"ccmp": "change", "liga": "join", "kern": "space"}
    text = ["languagesystem DFLT dflt;", *(f"languagesystem {tag} dflt;" for tag in tags)]
    for feature, rule in rules.items():
        text.append(f"feature {feature} {{")
        for tag in tags:
            text.append(f"script {tag}; lookup {lookups[feature]}_{tag} {{ {rule.format(tag)}")
        text.append(f"}} {feature};")
    # Devanagari has a form of its engine's own too, and Tamil only the sign that would ask for one.
    text.append(
        "feature half { script dev2; sub kept.dev2 virama.dev2 by half.dev2; sub formed.dev2 virama.dev2 by half.dev2; } half;"
    )
    marks = " ".join(f"virama.{tag}" for tag in VIRAMAS)
    text.append(f"table GDEF {{ GlyphClassDef [space {every} half.dev2], [{joined}], [{marks}], ; }} GDEF;")
    return "\n".join(text)


def deletions_font_bytes():
    # Latin, Greek, Cyrillic, Hebrew, Devanagari, Tamil, Thai, Lao and Hangul, whose code pages are there too.
    unicode = sum(1 << bit for bit in (0, 7, 9, 11, 15, 20, 24, 25, 28))
    pages = sum(1 << bit for bit in (0, 2, 3, 5, 16, 19))
    return font_bytes(
        DELETIONS, DELETIONS_GLYPHS, _deletions_features(), unicode=unicode, pages=pages, more_unicode=1 << 24
    )


def turned_alternate_font_bytes():
    return font_bytes(
        TURNED_ALTERNATE, TURNED_ALTERNATE_GLYPHS, TURNED_ALTERNATE_FEATURES, unicode=0b11 | 1 << 13, pages=0b1000001
    )


def turned_arabic_font_bytes():
    return font_bytes(
        TURNED_ARABIC, TURNED_ARABIC_GLYPHS, TURNED_ARABIC_FEATURES, unicode=0b11 | 1 << 13, pages=0b1000001
    )


# Characters that GDI+ has its own classes and scripts for, and code points unassigned in its blocks: each a small box
# of its own place, by four across and rising row by row.
SPECIAL_CHARACTERS = [
    *range(0x600, 0x606),
    0x6DD,
    0x6DE,
    0x24EA,
    0x34F,
    *range(0x206A, 0x2070),
    *range(0xFFF9, 0xFFFC),
] + [*range(0x2E5, 0x2EA), 0xFDD0, 0x5EB, 0x74B, 0xE3B, 0xE83, 0xD7A4, 0xFEFD]
SPECIALS_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 600, (40, 0, 560, 700)),
    "B": (0x42, 540, (60, 0, 460, 300)),
    "one": (0x31, 450, (100, 0, 160, 600)),
    "two": (0x32, 450, (100, 0, 400, 100)),
    "arabicone": (0x661, 450, (100, 0, 160, 450)),
    "arabictwo": (0x662, 450, (100, 300, 400, 400)),
    "alef": (0x627, 300, (40, 0, 100, 650)),
    "alef.fina": (None, 320, (40, 0, 100, 550)),
    "beh": (0x628, 500, (0, 0, 500, 120)),
    "beh.init": (None, 420, (0, 120, 420, 240)),
    "beh.medi": (None, 380, (0, 240, 380, 360)),
    "beh.fina": (None, 460, (0, 360, 460, 480)),
    "he.alef": (0x5D0, 600, (40, 0, 560, 500)),
    "alaph": (0x710, 300, (40, 0, 100, 600)),
    "alaph.fina": (None, 320, (40, 0, 100, 500)),
    "kokai": (0xE01, 520, (40, 0, 480, 400)),
    "ko": (0xE81, 520, (40, 100, 480, 500)),
    "ga": (0xAC00, 900, (100, 0, 800, 650)),
    **{name: (code, 0, None) for name, code in (("zwnj", 0x200C), ("zwj", 0x200D), ("lrm", 0x200E), ("rlm", 0x200F))},
    **{
        f"u{code:04X}": (code, 400, (40 + at % 4 * 80, at // 4 * 100 - 150, 100 + at % 4 * 80, at // 4 * 100 - 50))
        for at, code in enumerate(SPECIAL_CHARACTERS)
    },
}
SPECIALS_FEATURES = """
languagesystem DFLT dflt;
languagesystem arab dflt;
languagesystem syrc dflt;
feature init { script arab; sub beh by beh.init; } init;
feature medi { script arab; sub beh by beh.medi; } medi;
feature fina { script arab; sub [alef beh] by [alef.fina beh.fina]; script syrc; sub alaph by alaph.fina; } fina;
"""


def specials_font_bytes():
    # Basic Latin, Latin-1, Hebrew, Arabic, Thai, Lao and Hangul.
    return font_bytes(
        SPECIALS, SPECIALS_GLYPHS, SPECIALS_FEATURES, unicode=0b11 | 1 << 11 | 1 << 13 | 1 << 24 | 1 << 25
    )


# Thaana's letters and the code points unassigned after them, U+0000 and U+FFFF, each with a box of its own.
GAPS_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 600, (40, 0, 560, 700)),
    "B": (0x42, 540, (60, 0, 460, 300)),
    "haa": (0x780, 520, (40, 0, 480, 400)),
    "shaviyani": (0x781, 500, (40, 100, 460, 500)),
    "naa": (0x7B1, 480, (40, 0, 440, 250)),
    "abafili": (0x7A6, 0, (-260, 620, -60, 820)),
    "u07B2": (0x7B2, 400, (40, 0, 100, 600)),
    "u07B7": (0x7B7, 400, (160, 300, 220, 600)),
    "u07BF": (0x7BF, 400, (280, -150, 340, 300)),
    "null": (0x0, 400, (40, 500, 360, 560)),
    "uFFFF": (0xFFFF, 400, (40, -150, 360, -90)),
    "shaviyani_shaviyani": (None, 900, (40, 100, 860, 200)),
}
GAPS_FEATURES = """
languagesystem DFLT dflt;
languagesystem thaa dflt;
feature rlig { script thaa; sub shaviyani shaviyani by shaviyani_shaviyani; } rlig;
"""


def gaps_font_bytes():
    # Basic Latin and Thaana.
    return font_bytes(GAPS, GAPS_GLYPHS, GAPS_FEATURES, unicode=0b1, pages=0b1)


# Spaces of many widths, each with a line at a height of its own, among letters of several scripts.
SPACED_WIDTHS = {
    "\u00a0": 570,
    "\u2002": 460,
    "\u2003": 900,
    "\u2007": 640,
    "\u2009": 210,
    "\u202f": 130,
    "\u2060": 440,
    "\u3000": 810,
}
SPACED_LETTERS = "AB12\u2011\u2013\u2014\u05d0\u05d1\u0627\u062f\u0e01\u4e00\u0e81"


def spaced_font_bytes(family):
    glyphs = {".notdef": (None, 500, (50, 0, 400, 500)), "space": (0x20, 300, None)}
    for index, (character, advance) in enumerate(SPACED_WIDTHS.items()):
        if character != "\u00a0" or family != SPACED_LACKING:
            box = None if family == SPACED_LACKING else (0, 90 * index, advance - 40, 90 * index + 60)
            glyphs[f"uni{ord(character):04X}"] = ord(character), advance, box
    for index, character in enumerate(SPACED_LETTERS):
        glyphs[f"uni{ord(character):04X}"] = ord(character), 500 + 10 * index, (40, 0, 440, 300 + 40 * index)
    glyphs["uni0EB4"] = 0xEB4, 0, (-300, 760, -80, 900)
    # Without a feature for Lao, GDI+ does not lay it out.
    lao = "feature ccmp { script lao; sub uni0EB4 uni0EB4 by uni0EB4; } ccmp;" if family == SPACED_LAO else ""
    # Basic Latin, Hebrew, Arabic, Thai and Lao.
    unicode = 0b1 | 1 << 11 | 1 << 13 | 1 << 24 | 1 << 25
    return font_bytes(family, glyphs, lao, unicode=unicode, pages=0b100001)


# Carriage returns and line feeds with boxes and advances of their own, as many fonts map them to a glyph.
RETURNS_GLYPHS = {name: CONTROLS_GLYPHS[name] for name in (".notdef", "space", "A", "B", "alef", "bet", "gimel")} | {
    "return": (0x0D, 480, (40, 300, 440, 400)),
    "linefeed": (0x0A, 460, (40, 500, 420, 600)),
}


def returns_font_bytes():
    # Basic Latin and Hebrew.
    return font_bytes(RETURNS, RETURNS_GLYPHS, "", unicode=0b1 | 1 << 11, pages=0b100001)


# Control characters that GDI may draw as nothing, each with a box and an advance of its own.
SEPARATORS_GLYPHS = {name: CONTROLS_GLYPHS[name] for name in (".notdef", "space", "A", "B", "alef", "bet", "gimel")} | {
    f"control{code:02X}": (code, 440 + 20 * index, (40, 60 * index, 300 + 20 * index, 60 * index + 200))
    for index, code in enumerate((0x09, 0x0A, 0x0D, 0x1C, 0x1D, 0x1E, 0x1F, 0x80, 0x90, 0x9F))
}


def separators_font_bytes():
    # Basic Latin and Hebrew.
    return font_bytes(SEPARATORS, SEPARATORS_GLYPHS, "", unicode=0b1 | 1 << 11, pages=0b100001)


def hangul_font_bytes():
    return font_bytes(HANGUL, HANGUL_GLYPHS, HANGUL_FEATURES, unicode=0b1 | 1 << 24 | 1 << 28, pages=1 | 1 << 19)


def hangul_more_font_bytes():
    options = {"unicode": 0b1 | 1 << 24 | 1 << 28, "pages": 1 | 1 << 19}
    return font_bytes(HANGUL_MORE, HANGUL_MORE_GLYPHS, HANGUL_MORE_FEATURES, **options)


@dataclass(frozen=True)
class Stock:
    """A font with the family name of a stock font, whose description it matches, as GDI+ asks for it.

    It is ``height`` pixels high and ``width`` wide on average, at 64 units to the pixel. ``bars`` has the advance
    and the rows from the top of the cell of each glyph's box, the whole advance wide, so that its pixels show which
    font drew it.
    """

    family: str
    height: int
    width: int
    ascent: int
    bars: dict
    weight: int = 400
    fixed: bool = False
    oem: bool = False

    def os2(self):
        from fontTools.ttLib.tables.O_S_2f_2 import Panose

        panose = Panose()
        # Latin text without serifs, its weight, and modern or monospaced proportions: FF_SWISS or FF_MODERN.
        panose.bFamilyType, panose.bSerifStyle, panose.bProportion = 2, 11, 9 if self.fixed else 3
        panose.bWeight = 8 if self.weight == 700 else 5
        return {
            "usWeightClass": self.weight,
            "fsSelection": 0x20 if self.weight == 700 else 0x40,
            "panose": panose,
            "sFamilyClass": 8 << 8,
            "xAvgCharWidth": self.width * 64,
        }

    def glyphs(self):
        def box(top, bottom):
            return (self.ascent - bottom) * 64, (self.ascent - top) * 64

        result = {
            ".notdef": (None, self.width * 64, (64, 0, self.width * 64 - 64, self.ascent * 32)),
            "space": (0x20, self.width * 64, None),
        }
        for character, (advance, top, bottom) in self.bars.items():
            low, high = box(top, bottom)
            result[character] = (ord(character), advance * 64, (0, low, advance * 64, high))
        return result

    def font_bytes(self):
        # Code pages 1252, and for OEM_CHARSET the OEM bit and 437.
        pages = 1 | (1 << 30 | 1 << 63 if self.oem else 0)
        windows = self.ascent * 64, (self.height - self.ascent) * 64
        options = {"unicode": 1, "pages": pages, "units": self.height * 64, "typographic": (windows[0], -windows[1])}
        return font_bytes(self.family, self.glyphs(), "", windows=windows, stock=self, **options)


# The stock fonts that GDI+ asks for again as TrueType ones, 10 to 16 but DEFAULT_PALETTE, as the descriptions of
# SYSTEM_FONT, ANSI_FIXED_FONT and the others ask for them.
STOCK = {
    "system.ttf": Stock("System", 16, 7, 12, {"A": (8, 2, 9), "B": (6, 6, 14)}, weight=700),
    "ms-sans-serif.ttf": Stock("MS Sans Serif", 12, 9, 10, {"A": (10, 1, 5), "B": (8, 4, 11)}),
    "courier.ttf": Stock("Courier", 12, 9, 10, {"A": (9, 3, 6), "B": (9, 7, 11)}, fixed=True),
    "terminal.ttf": Stock("Terminal", 12, 8, 10, {"A": (8, 0, 3), "B": (8, 5, 12)}, fixed=True, oem=True),
    "fixedsys.ttf": Stock("Fixedsys", 15, 8, 12, {"A": (8, 1, 13), "B": (8, 9, 12)}, fixed=True),
}


FILES = {
    "kerning.ttf": font_bytes,
    "hebrew.ttf": hebrew_font_bytes,
    "hebrew-fitted.ttf": fitted_font_bytes,
    "hebrew-instructed.ttf": lambda: fitted_font_bytes("Pillow WMF Hebrew Instructed", instructed=True),
    "marks.ttf": marks_font_bytes,
    "plain-marks.ttf": plain_marks_font_bytes,
    "loose-accents.ttf": loose_accents_font_bytes,
    "any-marks.ttf": any_marks_font_bytes,
    "pointed-forms.ttf": pointed_forms_font_bytes,
    "upright.ttf": upright_font_bytes,
    "upright-cff.otf": upright_cff_font_bytes,
    "upright-plain-cff.otf": upright_plain_cff_font_bytes,
    "upright-positions.ttf": upright_positions_font_bytes,
    "upright-anchors.ttf": upright_anchors_font_bytes,
    "upright-joins.ttf": upright_joins_font_bytes,
    "upright-vert.ttf": upright_vert_font_bytes,
    "upright-mark-heights.ttf": upright_heights_font_bytes,
    "upright-widths.ttf": upright_widths_font_bytes,
    **{name: partial(vert_font_bytes, name) for name in VERT_FONTS},
    "kerning-whole.ttf": whole_font_bytes,
    "spaces.ttf": spaces_font_bytes,
    "fallback.ttf": fallback_font_bytes,
    "fallback-link.ttf": fallback_link_font_bytes,
    "linked.ttf": linked_font_bytes,
    # Its cell is higher than the em, where that of linked.ttf is lower and that of fallback.ttf as high.
    "leaded.ttf": partial(linked_font_bytes, LEADED, (930, 270)),
    "controls.ttf": controls_font_bytes,
    "specials.ttf": specials_font_bytes,
    "gaps.ttf": gaps_font_bytes,
    **{f"{family[11:].lower().replace(' ', '-')}.ttf": partial(spaced_font_bytes, family) for family in SPACED},
    "returns.ttf": returns_font_bytes,
    "separators.ttf": separators_font_bytes,
    "hangul.ttf": hangul_font_bytes,
    "hangul-more.ttf": hangul_more_font_bytes,
    "universal.ttf": universal_font_bytes,
    "khmer-myanmar.ttf": khmer_myanmar_font_bytes,
    "conjuncts.ttf": conjuncts_font_bytes,
    "clusters.ttf": clusters_font_bytes,
    "whole-clusters.ttf": whole_clusters_font_bytes,
    "khmer-without-gdef.ttf": khmer_without_gdef_font_bytes,
    "khmer-with-gdef.ttf": khmer_with_gdef_font_bytes,
    "syllabics.ttf": syllabics_font_bytes,
    "thaana.ttf": thaana_font_bytes,
    "plain-thaana.ttf": plain_thaana_font_bytes,
    "astral.ttf": astral_font_bytes,
    "signs.ttf": signs_font_bytes,
    "kerned-signs.ttf": kerned_signs_font_bytes,
    "turned-signs.ttf": turned_signs_font_bytes,
    "emoji-signs.ttf": emoji_signs_font_bytes,
    "turned-arabic.ttf": turned_arabic_font_bytes,
    "turned-deletion.ttf": turned_deletion_font_bytes,
    "turned-alternate.ttf": turned_alternate_font_bytes,
    "deletion.ttf": deletion_font_bytes,
    "deletions.ttf": deletions_font_bytes,
    "hyphens.ttf": hyphens_font_bytes,
    "hyphens-large.ttf": hyphens_large_font_bytes,
    "hyphens-dash.ttf": hyphens_dash_font_bytes,
    "hyphens-notdef.ttf": hyphens_notdef_font_bytes,
    **{name: stock.font_bytes for name, stock in STOCK.items()},
}


if __name__ == "__main__":
    for name, data in FILES.items():
        (FONTS / name).write_bytes(data())
        print(FONTS / name)
