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

FontTools is a development dependency; native probes use the committed TTFs.
"""

from kerning_font import FONTS, font_bytes

DEVANAGARI, INDIC = "Pillow WMF Devanagari", "Pillow WMF Indic"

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
# Devanagari and Basic Latin; no code page has Devanagari.
BITS = {"unicode": 0b1 | 1 << 15, "pages": 0b1}


def devanagari_font_bytes():
    return font_bytes(DEVANAGARI, GLYPHS | FORMS, FEATURES, **BITS)


def indic_font_bytes():
    """Bengali, Tamil, Malayalam and Basic Latin."""
    return font_bytes(INDIC, INDIC_GLYPHS, INDIC_FEATURES, unicode=0b1 | 1 << 16 | 1 << 20 | 1 << 23, pages=0b1)


FILES = {"devanagari.ttf": devanagari_font_bytes, "indic.ttf": indic_font_bytes}


if __name__ == "__main__":
    for name, data in FILES.items():
        (FONTS / name).write_bytes(data())
        print(FONTS / name)
