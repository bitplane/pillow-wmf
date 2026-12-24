"""A small font with Devanagari, for the Indic engine that GDI+ shapes it with.

Every glyph is a box of its own height and width, so that pixels show which one
was drawn and where. The geometry is original and dedicated to the public domain
under CC0 1.0. Marks above and below have no advance and lie left of their
origin, over the letter before them. Each glyph is at least 220 units on a side,
two pixels at the sheet's size, so that no rasterizer has to decide about parts
of a pixel.

The layout is that of the newer Devanagari script ``dev2``: half forms before a
virama, a reph for ra before one, a form below for ra after one, a conjunct of
ka and ssa, a ligature of two half forms, and anchors for marks above and below.
The vowel sign i comes before the consonants it follows in the text, which only
the shaping engine moves.

A second font has Bengali, Tamil and Malayalam in their newer layouts ``bng2``,
``tml2`` and ``mlm2``: vowel signs before the consonant and vowel signs of two parts,
which have a glyph of their own that shows where the engine does not split them; reph,
ra below and ya after a consonant in Bengali; a conjunct without half forms in Tamil;
and Malayalam's ra sign before the consonant, its chillus and its dot reph.

A third font has Gurmukhi, Gujarati, Oriya, Telugu and Kannada in ``gur2``,
``gjr2``, ``ory2``, ``tel2`` and ``knd2``: vowel signs before the consonant and of
two parts, reph, half forms, forms below and after the base, conjuncts, and the
signs above of Gurmukhi.

A fourth font has the letters of Syriac, Devanagari, Bengali, Tamil and Khmer, the
same boxes for the same characters, but no OpenType layout at all: no GSUB, GPOS or
GDEF. A fifth has the Devanagari font's layout under the older script ``deva`` only.

Two more have the Devanagari font's glyphs and only its positions in ``dev2``, marks
above and below and kerning between ka and the next consonant, but none of its
substitutions: the first has no GSUB, the second one with a stylistic alternate only.

Two have the scripts of the first three in the older layouts, ``deva`` to ``knda``, and one has Devanagari in both
``dev2`` and ``deva``. There a form below, before or after the base has a glyph for each order that a consonant and
its virama can be in, as the older layouts are written for the virama after it.

Another has a letter for each feature, in ``dev2``, ``beng`` and ``sinh``, that only this feature changes. The last two
have reph, a half form and a form below in each of the nine scripts. One of them, like that one, has neither GDEF nor
GPOS, and in the other all signs are marks and keep their widths.

FontTools is a development dependency; native probes use the committed TTFs.
"""

import re

from kerning_font import FONTS, KHMER_MYANMAR_GLYPHS, font_bytes

DEVANAGARI, INDIC, INDIC_MORE = "Pillow WMF Devanagari", "Pillow WMF Indic", "Pillow WMF Indic More"
PLAIN_SCRIPTS, OLD_DEVANAGARI = "Pillow WMF Plain Scripts", "Pillow WMF Old Devanagari"
INDIC_POSITIONS, INDIC_ALTERNATES = "Pillow WMF Indic Positions", "Pillow WMF Indic Alternates"
OLD_INDIC, OLD_INDIC_MORE = "Pillow WMF Old Indic", "Pillow WMF Old Indic More"
INDIC_SIGNS, INDIC_WIDTHS = "Pillow WMF Indic Signs", "Pillow WMF Indic Widths"
BOTH_DEVANAGARI, INDIC_FEATURES_FAMILY = "Pillow WMF Both Devanagari", "Pillow WMF Indic Features"

# Glyph name: code point or None, advance, and left, bottom, right and top of its box.
GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "dottedcircle": (0x25CC, 600, (100, 200, 500, 420)),
    "zwnj": (0x200C, 0, None),
    "zwj": (0x200D, 0, None),
    "danda": (0x964, 260, (40, 0, 260, 600)),
    # Consonants, of different widths and heights.
    "ka": (0x915, 600, (40, 0, 560, 600)),
    "ga": (0x917, 520, (40, 0, 480, 560)),
    "ta": (0x924, 560, (40, 0, 520, 520)),
    "na": (0x928, 540, (40, 0, 500, 580)),
    "pa": (0x92A, 580, (40, 0, 540, 540)),
    "ya": (0x92F, 620, (40, 0, 580, 500)),
    "ra": (0x930, 440, (40, 0, 400, 460)),
    "ssa": (0x937, 600, (40, 0, 560, 620)),
    "a": (0x905, 640, (40, 0, 600, 640)),
    # Signs: virama, nukta, anusvara, candrabindu and visarga.
    "virama": (0x94D, 0, (-300, -300, -80, -80)),
    "nukta": (0x93C, 0, (-320, -320, -100, -100)),
    "anusvara": (0x902, 0, (-260, 700, -40, 920)),
    "candrabindu": (0x901, 0, (-340, 700, -60, 960)),
    "visarga": (0x903, 260, (40, 100, 260, 500)),
    # Vowel signs: i before the consonant, the others after, above or below it.
    "aaMatra": (0x93E, 260, (40, 0, 260, 640)),
    "iMatra": (0x93F, 260, (40, 0, 260, 760)),
    "iiMatra": (0x940, 280, (40, 0, 280, 780)),
    "uMatra": (0x941, 0, (-320, -340, -100, -80)),
    "uuMatra": (0x942, 0, (-380, -340, -60, -80)),
    "eMatra": (0x947, 0, (-340, 700, -100, 920)),
    "aiMatra": (0x948, 0, (-380, 700, -60, 980)),
    "oMatra": (0x94B, 300, (40, 0, 280, 800)),
    # A digit of its own and a European one.
    "dev.one": (0x967, 480, (40, 0, 440, 300)),
    "three": (0x33, 520, (160, 0, 380, 650)),
}
FORMS = {
    "ka.half": (None, 380, (40, 0, 340, 400)),
    "ga.half": (None, 340, (40, 0, 300, 380)),
    "ta.half": (None, 360, (40, 0, 320, 360)),
    "na.half": (None, 340, (40, 0, 300, 420)),
    "pa.half": (None, 360, (40, 0, 320, 380)),
    "ya.half": (None, 380, (40, 0, 340, 340)),
    "ssa.half": (None, 380, (40, 0, 340, 440)),
    "reph": (None, 0, (-260, 700, -40, 960)),
    "ra.below": (None, 0, (-380, -320, -140, -80)),
    "k_ssa": (None, 760, (40, -100, 720, 640)),
    "t_ta": (None, 700, (40, 100, 660, 600)),
}
FEATURES = """
languagesystem DFLT dflt;
languagesystem dev2 dflt;
@CONSONANTS = [ka ga ta na pa ya ra ssa k_ssa t_ta dottedcircle];
markClass [anusvara candrabindu eMatra aiMatra] <anchor -160 660> @ABOVE;
markClass [reph] <anchor -110 660> @ABOVE;
markClass [uMatra uuMatra virama nukta ra.below] <anchor -220 -20> @BELOW;
feature akhn { script dev2; sub ka virama ssa by k_ssa; } akhn;
feature rphf { script dev2; sub ra virama by reph; } rphf;
feature blwf { script dev2; sub virama ra by ra.below; } blwf;
feature half {
    script dev2;
    sub ka virama by ka.half;
    sub ga virama by ga.half;
    sub ta virama by ta.half;
    sub na virama by na.half;
    sub pa virama by pa.half;
    sub ya virama by ya.half;
    sub ssa virama by ssa.half;
} half;
feature pres { script dev2; sub ta.half ta by t_ta; } pres;
feature abvm {
    script dev2;
    pos base @CONSONANTS <anchor 300 640> mark @ABOVE;
    pos base [a] <anchor 340 680> mark @ABOVE;
} abvm;
feature blwm {
    script dev2;
    pos base @CONSONANTS <anchor 280 -20> mark @BELOW;
} blwm;
"""
INDIC_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "dottedcircle": (0x25CC, 600, (100, 200, 500, 420)),
    "zwnj": (0x200C, 0, None),
    "zwj": (0x200D, 0, None),
    # Bengali: consonants, virama, anusvara, and vowel signs before, after and below the consonant.
    "bka": (0x995, 600, (40, 0, 560, 600)),
    "bta": (0x9A4, 540, (40, 0, 500, 520)),
    "bya": (0x9AF, 580, (40, 0, 540, 480)),
    "bra": (0x9B0, 460, (40, 0, 420, 440)),
    "bssa": (0x9B7, 600, (40, 0, 560, 640)),
    "bvirama": (0x9CD, 0, (-300, -300, -80, -80)),
    "banusvara": (0x982, 240, (40, 300, 240, 520)),
    "baa": (0x9BE, 260, (40, 0, 260, 620)),
    "bi": (0x9BF, 260, (40, 0, 260, 760)),
    "bu": (0x9C1, 0, (-320, -340, -100, -80)),
    "be": (0x9C7, 280, (40, 0, 260, 520)),
    "bai": (0x9C8, 300, (40, 0, 280, 700)),
    "bo": (0x9CB, 700, (40, 0, 660, 240)),
    "bau": (0x9CC, 720, (40, 0, 680, 300)),
    "bau.length": (0x9D7, 240, (40, 0, 240, 360)),
    "bka.half": (None, 380, (40, 0, 340, 400)),
    "bta.half": (None, 360, (40, 0, 320, 360)),
    "breph": (None, 0, (-260, 700, -40, 960)),
    "bra.below": (None, 0, (-380, -320, -140, -80)),
    "bya.post": (None, 260, (40, -200, 240, 400)),
    "bk_ssa": (None, 760, (40, -100, 720, 640)),
    "bt_ta": (None, 700, (40, 100, 660, 600)),
    # Tamil: consonants, pulli, and vowel signs before and after the consonant.
    "tka": (0xB95, 620, (40, 0, 580, 560)),
    "tta": (0xBA4, 560, (40, 0, 520, 600)),
    "tssa": (0xBB7, 640, (40, 0, 600, 500)),
    "tpulli": (0xBCD, 0, (-300, 640, -80, 860)),
    "taa": (0xBBE, 280, (40, 0, 260, 460)),
    "ti": (0xBBF, 240, (40, 300, 240, 760)),
    "te": (0xBC6, 300, (40, 0, 280, 560)),
    "tee": (0xBC7, 320, (40, 0, 300, 380)),
    "tau.length": (0xBD7, 260, (40, 0, 240, 640)),
    "to": (0xBCA, 740, (40, 0, 700, 260)),
    "tau": (0xBCC, 760, (40, 0, 720, 340)),
    "tk_ssa": (None, 820, (40, -80, 780, 600)),
    # Malayalam: consonants, virama, vowel signs before, after and below the consonant, and an atomic chillu.
    "mka": (0xD15, 600, (40, 0, 560, 520)),
    "mta": (0xD24, 560, (40, 0, 520, 580)),
    "mna": (0xD28, 540, (40, 0, 500, 460)),
    "mra": (0xD30, 480, (40, 0, 440, 500)),
    "mvirama": (0xD4D, 0, (-280, 640, -60, 860)),
    "maa": (0xD3E, 260, (40, 0, 240, 520)),
    "mi": (0xD3F, 260, (40, 0, 240, 700)),
    "mu": (0xD41, 0, (-320, -340, -100, -80)),
    "me": (0xD46, 300, (40, 0, 280, 600)),
    "mo": (0xD4A, 700, (40, 0, 660, 280)),
    "mchillu_n": (0xD7B, 420, (40, 200, 380, 620)),
    "mna.chillu": (None, 400, (40, 300, 360, 700)),
    "mra.chillu": (None, 380, (40, 250, 340, 650)),
    "mra.pre": (None, 280, (40, -240, 260, 560)),
    "mdotreph": (None, 0, (-240, 640, -40, 880)),
}
INDIC_FEATURES = """
languagesystem DFLT dflt;
languagesystem bng2 dflt;
languagesystem tml2 dflt;
languagesystem mlm2 dflt;
@BENGALI = [bka bta bya bra bssa bk_ssa bt_ta dottedcircle];
@TAMIL = [tka tta tssa tk_ssa dottedcircle];
@MALAYALAM = [mka mta mna mra dottedcircle];
markClass [breph] <anchor -150 660> @BENGALI_ABOVE;
markClass [bu bvirama bra.below] <anchor -220 -20> @BENGALI_BELOW;
markClass [tpulli] <anchor -190 600> @TAMIL_ABOVE;
markClass [mvirama mdotreph] <anchor -170 600> @MALAYALAM_ABOVE;
markClass [mu] <anchor -210 -20> @MALAYALAM_BELOW;
feature akhn {
    script bng2;
    sub bka bvirama bssa by bk_ssa;
    script tml2;
    sub tka tpulli tssa by tk_ssa;
} akhn;
feature rphf {
    script bng2;
    sub bra bvirama by breph;
    script mlm2;
    sub mra mvirama by mdotreph;
} rphf;
feature pref { script mlm2; sub mvirama mra by mra.pre; } pref;
feature blwf { script bng2; sub bvirama bra by bra.below; } blwf;
feature half {
    script bng2;
    sub bka bvirama by bka.half;
    sub bta bvirama by bta.half;
} half;
feature pstf { script bng2; sub bvirama bya by bya.post; } pstf;
feature cjct {
    script mlm2;
    sub mna mvirama zwj by mna.chillu;
    sub mra mvirama zwj by mra.chillu;
} cjct;
feature pres { script bng2; sub bta.half bta by bt_ta; } pres;
feature abvm {
    script bng2;
    pos base @BENGALI <anchor 300 640> mark @BENGALI_ABOVE;
    script tml2;
    pos base @TAMIL <anchor 310 580> mark @TAMIL_ABOVE;
    script mlm2;
    pos base @MALAYALAM <anchor 300 560> mark @MALAYALAM_ABOVE;
} abvm;
feature blwm {
    script bng2;
    pos base @BENGALI <anchor 280 -20> mark @BENGALI_BELOW;
    script mlm2;
    pos base @MALAYALAM <anchor 280 -20> mark @MALAYALAM_BELOW;
} blwm;
"""
MORE_GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "dottedcircle": (0x25CC, 600, (100, 200, 500, 420)),
    "zwnj": (0x200C, 0, None),
    "zwj": (0x200D, 0, None),
    # Gurmukhi: consonants, virama, the vowel sign i before the consonant, tippi and addak above.
    "gka": (0xA15, 600, (40, 0, 560, 580)),
    "gya": (0xA2F, 560, (40, 0, 520, 500)),
    "gra": (0xA30, 480, (40, 0, 440, 460)),
    "gvirama": (0xA4D, 0, (-300, -300, -80, -80)),
    "gi": (0xA3F, 260, (40, 0, 260, 760)),
    "gtippi": (0xA70, 0, (-300, 700, -80, 920)),
    "gaddak": (0xA71, 0, (-340, 660, -100, 880)),
    "gra.below": (None, 0, (-380, -320, -140, -80)),
    "gya.post": (None, 260, (40, -240, 240, 380)),
    # Gujarati: consonants, virama, the vowel sign i before the consonant.
    "jka": (0xA95, 600, (40, 0, 560, 540)),
    "jta": (0xAA4, 540, (40, 0, 500, 600)),
    "jra": (0xAB0, 460, (40, 0, 420, 420)),
    "jssa": (0xAB7, 620, (40, 0, 580, 500)),
    "jvirama": (0xACD, 0, (-300, -300, -80, -80)),
    "ji": (0xABF, 260, (40, 0, 260, 720)),
    "jka.half": (None, 380, (40, 0, 340, 380)),
    "jreph": (None, 0, (-260, 700, -40, 960)),
    "jra.below": (None, 0, (-380, -320, -140, -80)),
    "jk_ssa": (None, 780, (40, -100, 740, 600)),
    # Oriya: consonants, virama, the vowel sign e before the consonant and the second parts of others.
    "oka": (0xB15, 600, (40, 0, 560, 520)),
    "oya": (0xB2F, 560, (40, 0, 520, 460)),
    "ora": (0xB30, 480, (40, 0, 440, 560)),
    "ovirama": (0xB4D, 0, (-300, -300, -80, -80)),
    "oe": (0xB47, 280, (40, 0, 260, 640)),
    "oaa": (0xB3E, 260, (40, 0, 240, 500)),
    "oai.length": (0xB56, 0, (-300, 640, -60, 860)),
    "oau.length": (0xB57, 260, (40, 0, 240, 300)),
    "oai": (0xB48, 640, (40, 0, 600, 200)),
    "oo": (0xB4B, 660, (40, 0, 620, 260)),
    "oau": (0xB4C, 680, (40, 0, 640, 320)),
    "oreph": (None, 0, (-260, 700, -40, 960)),
    "oya.post": (None, 260, (40, -240, 240, 360)),
    # Telugu: consonants, virama, the vowel sign e and the second part of ai.
    "tka": (0xC15, 600, (40, 0, 560, 500)),
    "tra": (0xC30, 500, (40, 0, 460, 440)),
    "tssa": (0xC37, 620, (40, 0, 580, 560)),
    "tvirama": (0xC4D, 0, (-300, 640, -80, 860)),
    "te": (0xC46, 0, (-320, 620, -80, 820)),
    "tai.length": (0xC56, 0, (-300, -300, -80, -80)),
    "tai": (0xC48, 0, (-340, 600, -60, 900)),
    "tka.below": (None, 0, (-460, -340, -120, -100)),
    "treph": (None, 300, (40, 300, 260, 700)),
    "tk_ssa": (None, 800, (40, -120, 760, 560)),
    # Kannada: consonants, virama, vowel signs of two parts and their parts.
    "nka": (0xC95, 600, (40, 0, 560, 540)),
    "nra": (0xCB0, 480, (40, 0, 440, 480)),
    "nssa": (0xCB7, 640, (40, 0, 600, 600)),
    "nvirama": (0xCCD, 0, (-300, 640, -80, 860)),
    "ni": (0xCBF, 0, (-320, 620, -80, 820)),
    "ne": (0xCC6, 0, (-340, 640, -60, 860)),
    "nuu": (0xCC2, 300, (40, 0, 280, 360)),
    "nlength": (0xCD5, 260, (40, 0, 240, 700)),
    "nii": (0xCC0, 700, (40, 0, 660, 200)),
    "no": (0xCCA, 720, (40, 0, 680, 260)),
    "noo": (0xCCB, 740, (40, 0, 700, 320)),
    "nka.below": (None, 0, (-460, -340, -120, -100)),
    "nreph": (None, 280, (40, 400, 240, 800)),
    "nk_ssa": (None, 800, (40, -120, 760, 600)),
}
MORE_FEATURES = """
languagesystem DFLT dflt;
languagesystem gur2 dflt;
languagesystem gjr2 dflt;
languagesystem ory2 dflt;
languagesystem tel2 dflt;
languagesystem knd2 dflt;
@BASES = [gka gya gra jka jta jra jssa jk_ssa oka oya ora tka tra tssa tk_ssa nka nra nssa nk_ssa dottedcircle];
markClass [gtippi gaddak jreph oreph oai.length tvirama te tai nvirama ni ne] <anchor -170 600> @ABOVE;
markClass [gvirama gra.below jvirama jra.below ovirama tai.length tka.below nka.below] <anchor -220 -20> @BELOW;
feature akhn {
    script gjr2;
    sub jka jvirama jssa by jk_ssa;
    script tel2;
    sub tka tvirama tssa by tk_ssa;
    script knd2;
    sub nka nvirama nssa by nk_ssa;
} akhn;
feature rphf {
    script gjr2;
    sub jra jvirama by jreph;
    script ory2;
    sub ora ovirama by oreph;
    script tel2;
    sub tra tvirama zwj by treph;
    script knd2;
    sub nra nvirama by nreph;
} rphf;
feature blwf {
    script gur2;
    sub gvirama gra by gra.below;
    script gjr2;
    sub jvirama jra by jra.below;
    script tel2;
    sub tvirama tka by tka.below;
    script knd2;
    sub nvirama nka by nka.below;
} blwf;
feature half { script gjr2; sub jka jvirama by jka.half; } half;
feature pstf {
    script gur2;
    sub gvirama gya by gya.post;
    script ory2;
    sub ovirama oya by oya.post;
} pstf;
feature abvm { pos base @BASES <anchor 300 600> mark @ABOVE; } abvm;
feature blwm { pos base @BASES <anchor 280 -20> mark @BELOW; } blwm;
"""
POSITIONS_FEATURES = """
languagesystem DFLT dflt;
languagesystem dev2 dflt;
@CONSONANTS = [ka ga ta na pa ya ra ssa dottedcircle];
markClass [anusvara candrabindu eMatra aiMatra] <anchor -160 660> @ABOVE;
markClass [uMatra uuMatra virama nukta] <anchor -220 -20> @BELOW;
feature kern { script dev2; pos ka [ka ga ta] -160; } kern;
feature abvm { script dev2; pos base @CONSONANTS <anchor 300 640> mark @ABOVE; } abvm;
feature blwm { script dev2; pos base @CONSONANTS <anchor 280 -20> mark @BELOW; } blwm;
"""
ALTERNATES_FEATURES = POSITIONS_FEATURES + "feature salt { script dev2; sub ka by ka.half; } salt;\n"
# The newer and the older name of each script.
TAGS = {
    "dev2": "deva",
    "bng2": "beng",
    "tml2": "taml",
    "mlm2": "mlym",
    "gur2": "guru",
    "gjr2": "gujr",
    "ory2": "orya",
    "tel2": "telu",
    "knd2": "knda",
}
# Devanagari and Basic Latin; no code page has Devanagari.
BITS = {"unicode": 0b1 | 1 << 15, "pages": 0b1}


SYRIAC_BOXES = {
    "alaph": (0x710, 300, (40, 0, 100, 600)),
    "beth": (0x712, 500, (0, 0, 500, 160)),
    "dalath": (0x715, 440, (40, 0, 400, 300)),
    "rish": (0x72A, 450, (40, 100, 410, 400)),
    "lamadh": (0x720, 520, (40, 0, 100, 700)),
    "pthaha": (0x730, 0, (-260, 620, -60, 820)),
}


def _plain_glyphs():
    """The glyphs of characters in those fonts, named by their code points, with only the space and A of their own."""
    kept = {".notdef": (None, 500, (50, 0, 400, 500))}
    blocks = (0, 0x100), (0x700, 0x750), (0x900, 0xA00), (0x980, 0xA00), (0xB80, 0xC00), (0x1780, 0x1800)
    for glyphs in (GLYPHS, INDIC_GLYPHS, KHMER_MYANMAR_GLYPHS, SYRIAC_BOXES):
        for code, advance, box in glyphs.values():
            if code in (0x25CC, 0x200C, 0x200D) or code is not None and any(a <= code < b for a, b in blocks):
                kept[f"u{code:04X}"] = (code, advance, box)
    return kept


def plain_scripts_font_bytes():
    """Syriac, Devanagari, Bengali, Tamil, Khmer and Basic Latin, without OpenType layout."""
    bits = 0b1 | 1 << 15 | 1 << 16 | 1 << 20
    return font_bytes(PLAIN_SCRIPTS, _plain_glyphs(), "", unicode=bits, pages=0b1)


def old_devanagari_font_bytes():
    """The Devanagari font with its layout under ``deva``, the script of the older layout, instead of ``dev2``."""
    return font_bytes(OLD_DEVANAGARI, GLYPHS | FORMS, FEATURES.replace("dev2", "deva"), **BITS)


def indic_positions_font_bytes():
    """Devanagari with positions but no substitutions."""
    return font_bytes(INDIC_POSITIONS, GLYPHS, POSITIONS_FEATURES, **BITS)


def indic_alternates_font_bytes():
    """The same with a GSUB that has a stylistic alternate only, which GDI+ does not ask for."""
    return font_bytes(INDIC_ALTERNATES, GLYPHS | {"ka.half": FORMS["ka.half"]}, ALTERNATES_FEATURES, **BITS)


def _turned(glyphs, features):
    """The glyphs and features with a glyph for each form that a virama makes with the consonant after it, for the
    virama after the consonant."""
    more = {}

    def rule(match):
        virama, consonant, form = match.groups()
        code, advance, (left, bottom, right, top) = glyphs[form]
        more[f"{form}.old"] = code, advance, (left, bottom - 240, right, top - 240)
        return f"{match[0]} sub {consonant} {virama} by {form}.old;"

    features = re.sub(r"sub (\w*virama) (\w+) by ([\w.]+);", rule, features)
    anchored = "".join(f" {name}" for name, (_, advance, _) in more.items() if not advance)
    names = "|".join(re.escape(name[:-4]) for name in more)
    features = re.sub(rf"(?<=[\[ ])({names})(?=[\] ][^;]*> @)", r"\1 \1.old", features)
    assert all(name in features for name in anchored.split())
    return glyphs | more, features


def _older(features):
    for new, old in TAGS.items():
        features = features.replace(new, old)
    return features


def _together(*texts):
    """Features for one font, whose language systems have to come first, and what several define only once."""
    lines = dict.fromkeys(line for text in texts for line in text.split("\n") if line.startswith("languagesystem"))
    rest = [line for text in texts for line in text.split("\n") if not line.startswith("languagesystem")]
    defined = dict.fromkeys(line for line in rest if line.startswith(("@", "markClass")))
    return "\n".join([*lines, *defined, *(line for line in rest if line not in defined)])


def old_indic_font_bytes():
    """Devanagari, Bengali, Tamil and Malayalam in their older layouts."""
    glyphs, features = _turned(GLYPHS | FORMS, _older(FEATURES))
    more, others = _turned(INDIC_GLYPHS, _older(INDIC_FEATURES))
    bits = 0b1 | 1 << 15 | 1 << 16 | 1 << 20 | 1 << 23
    return font_bytes(OLD_INDIC, glyphs | more, _together(features, others), unicode=bits, pages=0b1)


def old_indic_more_font_bytes():
    """Gurmukhi, Gujarati, Oriya, Telugu and Kannada in their older layouts."""
    bits = 0b1 | 1 << 17 | 1 << 18 | 1 << 19 | 1 << 21 | 1 << 22
    return font_bytes(OLD_INDIC_MORE, *_turned(MORE_GLYPHS, _older(MORE_FEATURES)), unicode=bits, pages=0b1)


def both_devanagari_font_bytes():
    """Devanagari with ``dev2`` and ``deva``, only the second of which joins ka and ssa."""
    glyphs, features = _turned(GLYPHS | FORMS, FEATURES)
    newer = features.replace("feature akhn { script dev2; sub ka virama ssa by k_ssa; } akhn;\n", "")
    return font_bytes(BOTH_DEVANAGARI, glyphs, _together(newer, _older(features)), **BITS)


# A letter of each of these scripts, the ones after it, its virama and what stands for the letter that a feature
# changes.
# fmt: off
STAGES = (
    "nukt", "akhn", "rphf", "rkrf", "pref", "blwf", "abvf", "half", "pstf", "vatu", "cjct", "init", "pres", "abvs",
    "blws", "psts", "haln", "calt", "clig", "liga", "rlig", "locl", "ccmp", "rclt", "isol", "fina", "medi", "rvrn",
    "salt",
)
# fmt: on


def indic_features_font_bytes():
    """A letter for each feature that becomes a box above the line with it, in Devanagari, Bengali and Sinhala."""
    glyphs = {
        ".notdef": (None, 500, (50, 0, 400, 500)),
        "space": (0x20, 300, None),
        "zwnj": (0x200C, 0, None),
        "zwj": (0x200D, 0, None),
        "dottedcircle": (0x25CC, 600, (100, 200, 500, 420)),
    }
    rules = {}
    for tag, first, virama, letters in (
        ("dev2", 0x915, 0x94D, [*range(0x916, 0x929), *range(0x92A, 0x930), *range(0x932, 0x934), 0x935, 0x936, 0x937]),
        ("beng", 0x995, 0x9CD, [*range(0x996, 0x9A9), *range(0x9AA, 0x9B0), 0x9B2, 0x9B6, 0x9B7, 0x9B8]),
        ("sinh", 0xD9A, 0xDCA, [*range(0xD9B, 0xDB2), *range(0xDB3, 0xDBB), 0xDBD, 0xDC0]),
    ):
        glyphs[f"{tag}.first"] = (first, 500, (40, 0, 460, 600))
        glyphs[f"{tag}.virama"] = (virama, 0, (-300, -300, -80, -80))
        for feature, letter in zip(STAGES, letters, strict=False):
            glyphs[f"{tag}.{feature}"] = (letter, 500, (40, 0, 460, 240))
            glyphs[f"{tag}.{feature}.new"] = (None, 500, (40, 360, 460, 600))
            rules.setdefault(feature, []).append(f"script {tag}; sub {tag}.{feature} by {tag}.{feature}.new;")
    features = "".join(f"languagesystem {tag} dflt;\n" for tag in ("DFLT", "dev2", "beng", "sinh"))
    features += "".join(f"feature {name} {{ {' '.join(found)} }} {name};\n" for name, found in rules.items())
    return font_bytes(INDIC_FEATURES_FAMILY, glyphs, features, unicode=0b1 | 1 << 15 | 1 << 16, pages=0b1)


# The block of each script, its vowel sign before the consonant, and letters and signs outside the places that
# Devanagari has them.
SIGNS = {
    "dev2": (0x900, 0x93F, ()),
    "bng2": (0x980, 0x9BF, (0x980, 0x9CE, 0x9F2, 0x9FA, 0x9FC, 0x9FE)),
    "gur2": (0xA00, 0xA3F, (0xA74, 0xA75, 0xA76)),
    "gjr2": (0xA80, 0xABF, (0xAF0, 0xAFA, 0xAFD)),
    "ory2": (0xB00, 0xB47, (0xB71, 0xB72)),
    "tml2": (0xB80, 0xBC6, (0xB83, 0xBF2, 0xBF9)),
    "tel2": (0xC00, 0xC3F, (0xC04, 0xC78, 0xC7F)),
    "knd2": (0xC80, 0xCBF, (0xC80, 0xC84, 0xCF1)),
    "mlm2": (0xD00, 0xD46, (0xD3A, 0xD4E, 0xD4F, 0xD54, 0xD5A, 0xD70, 0xD7A)),
}


def sign_texts(texts, tag):
    """Texts of a script: k is its ka, y its ya, r its ra, v its virama, a its vowel sign aa, i the one before the
    consonant, g its avagraha or its ka, w Oriya's wa or its ka, and J and j joiner and non-joiner."""
    block, before, _ = SIGNS[tag]
    letters = {"k": 0x15, "y": 0x2F, "r": 0x30, "v": 0x4D, "a": 0x3E, "w": 0x71 if tag == "ory2" else 0x15}
    names = {name: chr(block + place) for name, place in letters.items()}
    names |= {"i": chr(before), "g": AVAGRAHAS.get(tag, names["k"])}
    return texts.translate(str.maketrans(names | {"J": "\u200d", "j": "\u200c"}))


AVAGRAHAS = {tag: chr(block + 0x3D) for tag, (block, _, _) in SIGNS.items() if tag not in ("gur2", "tml2")}


def indic_signs_font_bytes():
    """The nine scripts of India with few letters, avagraha, and joiners that would show. It has no GDEF or GPOS."""
    return _signs_font_bytes(INDIC_SIGNS)


def indic_widths_font_bytes():
    """The same with GDEF and GPOS, a ya that has a form after the base, and vowel signs, reph and forms that are marks
    with a width of their own. Malayalam's form for virama and ra stands before the base."""
    return _signs_font_bytes(INDIC_WIDTHS, wide=True)


def _signs_font_bytes(family, *, wide=False):
    glyphs = {
        ".notdef": (None, 500, (50, 0, 400, 500)),
        "space": (0x20, 300, None),
        "zwnj": (0x200C, 160, (20, -200, 120, 100)),
        "zwj": (0x200D, 160, (20, 600, 120, 900)),
        "dottedcircle": (0x25CC, 500, (100, 200, 400, 400)),
    }
    rules = {}
    for tag, (block, before, others) in SIGNS.items():
        glyphs |= {
            f"{tag}.ka": (block + 0x15, 500, (40, 0, 440, 600)),
            f"{tag}.ra": (block + 0x30, 400, (40, 0, 340, 400)),
            f"{tag}.aa": (block + 0x3E, 240, (40, 0, 200, 800)),
            f"{tag}.before": (before, 300, (40, 500, 260, 800)),
            f"{tag}.virama": (block + 0x4D, 0, (-300, -300, -100, -100)),
            f"{tag}.half": (None, 300, (40, 0, 260, 300)),
            f"{tag}.reph": (None, 0, (-300, 700, -100, 900)),
            f"{tag}.below": (None, 0, (-440, -300, -40, -200)),
        }
        if wide:
            glyphs |= {
                f"{tag}.reph": (None, 260, (40, 640, 200, 900)),
                f"{tag}.below": (None, 320, (40, 0, 260, 160)),
                f"{tag}.ya": (block + 0x2F, 460, (40, 0, 400, 260)),
                f"{tag}.after": (None, 300, (40, -200, 240, 260)),
            }
        if tag in AVAGRAHAS:
            glyphs[f"{tag}.avagraha"] = ord(AVAGRAHAS[tag]), 400, (40, 200, 340, 500)
        for number, code in enumerate(others):
            glyphs[f"{tag}.{code:04X}"] = code, 400 + 40 * number, (40, 100, 340 + 40 * number, 300 + 100 * number)
        ka, ra, virama = f"{tag}.ka", f"{tag}.ra", f"{tag}.virama"
        for feature, rule in (
            ("rphf", f"sub {ra} {virama} by {tag}.reph;"),
            # A letter with a half form in front of a ra keeps it from going before the base.
            *([] if wide and tag == "mlm2" else [("half", f"sub {ka} {virama} by {tag}.half;")]),
            ("pref" if wide and tag == "mlm2" else "blwf", f"sub {virama} {ra} by {tag}.below;"),
            *([("pstf", f"sub {virama} {tag}.ya by {tag}.after;")] if wide else ()),
        ):
            rules.setdefault(feature, []).append(f"script {tag}; {rule}")
    features = "".join(f"languagesystem {tag} dflt;\n" for tag in ("DFLT", *SIGNS))
    features += "".join(f"feature {name} {{ {' '.join(found)} }} {name};\n" for name, found in rules.items())
    if wide:
        signs = "aa", "before", "virama", "reph", "below", "after"
        marks = " ".join(f"{tag}.{sign}" for tag in SIGNS for sign in signs)
        bases = " ".join(name for name in glyphs if name[0] != "." and name.partition(".")[2] not in signs)
        features += f"table GDEF {{ GlyphClassDef [{bases}], , [{marks}], ; }} GDEF;\n"
        # GPOS has to have something, here for a text that nobody writes.
        features += "feature kern { pos space space -100; } kern;\n"
    bits = sum(1 << bit for bit in (0, *range(15, 24)))
    return font_bytes(family, glyphs, features, unicode=bits, pages=0b1)


def devanagari_font_bytes():
    return font_bytes(DEVANAGARI, GLYPHS | FORMS, FEATURES, **BITS)


def indic_font_bytes():
    """Bengali, Tamil, Malayalam and Basic Latin."""
    return font_bytes(INDIC, INDIC_GLYPHS, INDIC_FEATURES, unicode=0b1 | 1 << 16 | 1 << 20 | 1 << 23, pages=0b1)


def indic_more_font_bytes():
    """Gurmukhi, Gujarati, Oriya, Telugu, Kannada and Basic Latin."""
    bits = 0b1 | 1 << 17 | 1 << 18 | 1 << 19 | 1 << 21 | 1 << 22
    return font_bytes(INDIC_MORE, MORE_GLYPHS, MORE_FEATURES, unicode=bits, pages=0b1)


FILES = {
    "devanagari.ttf": devanagari_font_bytes,
    "indic.ttf": indic_font_bytes,
    "indic-more.ttf": indic_more_font_bytes,
    "plain-scripts.ttf": plain_scripts_font_bytes,
    "old-devanagari.ttf": old_devanagari_font_bytes,
    "indic-positions.ttf": indic_positions_font_bytes,
    "indic-alternates.ttf": indic_alternates_font_bytes,
    "old-indic.ttf": old_indic_font_bytes,
    "old-indic-more.ttf": old_indic_more_font_bytes,
    "both-devanagari.ttf": both_devanagari_font_bytes,
    "indic-features.ttf": indic_features_font_bytes,
    "indic-signs.ttf": indic_signs_font_bytes,
    "indic-widths.ttf": indic_widths_font_bytes,
}


if __name__ == "__main__":
    for name, data in FILES.items():
        (FONTS / name).write_bytes(data())
        print(FONTS / name)
