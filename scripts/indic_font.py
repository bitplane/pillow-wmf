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

FontTools is a development dependency; native probes use the committed TTFs.
"""

from kerning_font import FONTS, font_bytes

DEVANAGARI = "Pillow WMF Devanagari"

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
# Devanagari and Basic Latin; no code page has Devanagari.
BITS = {"unicode": 0b1 | 1 << 15, "pages": 0b1}


def devanagari_font_bytes():
    return font_bytes(DEVANAGARI, GLYPHS | FORMS, FEATURES, **BITS)


FILES = {"devanagari.ttf": devanagari_font_bytes}


if __name__ == "__main__":
    for name, data in FILES.items():
        (FONTS / name).write_bytes(data())
        print(FONTS / name)
