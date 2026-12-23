"""Controlled marker faces for Syriac and N'Ko, which join as Arabic does.

They are built as ``arabic_font.py`` builds its faces: each glyph is a bar at
its origin with its own vertical span and advance, so the pixels show which
contextual form was drawn and where. The geometry is original and dedicated
to the public domain under CC0 1.0.

The Syriac face reaches its forms through ``syrc`` features, among them the
three that only Alaph takes: fin2 and fin3 at the end of a word, and med2
within one. Its rlig joins Lamadh and Alaph, and GDEF classes Pthaha as a
mark. The N'Ko face reaches its forms only through ``nko `` features, so that
they show whether its script is shaped at all.
"""

from arabic_font import _build

SYRIAC_FAMILY = "Pillow WMF Syriac"
NKO_FAMILY = "Pillow WMF NKo"
# Glyph name: (code point or None, advance, bottom of the bar). Every bar is 150 units tall.
SYRIAC_GLYPHS = {
    "space": (0x20, 300, None),
    "A": (0x41, 600, -300),
    "one": (0x31, 430, 900),
    "alaph": (0x710, 300, -250),
    "alaph.fina": (None, 320, -200),
    "alaph.fin2": (None, 340, -150),
    "alaph.fin3": (None, 360, -100),
    "alaph.med2": (None, 380, -50),
    "beth": (0x712, 500, 0),
    "beth.isol": (None, 520, 50),
    "beth.init": (None, 420, 100),
    "beth.medi": (None, 380, 150),
    "beth.fina": (None, 460, 200),
    "dalath": (0x715, 440, 250),
    "dalath.fina": (None, 400, 300),
    "rish": (0x72A, 450, 350),
    "rish.fina": (None, 410, 400),
    "lamadh": (0x720, 520, 450),
    "lamadh.init": (None, 400, 500),
    "lamadh.medi": (None, 360, 550),
    "lamadh.fina": (None, 480, 600),
    "lamadhalaph": (None, 560, 650),
    "pthaha": (0x730, 150, 700),
    "abbreviation": (0x70F, 200, 750),
    "stop": (0x700, 250, 800),
    "zwnj": (0x200C, 0, None),
    "zwj": (0x200D, 0, None),
    "waw": (0x718, 470, 850),
    "waw.fina": (None, 430, 900),
}
SYRIAC_FEATURES = """
languagesystem DFLT dflt;
languagesystem syrc dflt;
feature isol { script syrc; sub beth by beth.isol; } isol;
feature init { script syrc; sub beth by beth.init; sub lamadh by lamadh.init; } init;
feature medi { script syrc; sub beth by beth.medi; sub lamadh by lamadh.medi; } medi;
feature med2 { script syrc; sub alaph by alaph.med2; } med2;
feature fina {
    script syrc;
    sub alaph by alaph.fina; sub beth by beth.fina; sub dalath by dalath.fina; sub rish by rish.fina;
    sub lamadh by lamadh.fina; sub waw by waw.fina;
} fina;
feature fin2 { script syrc; sub alaph by alaph.fin2; } fin2;
feature fin3 { script syrc; sub alaph by alaph.fin3; } fin3;
feature rlig { script syrc; sub lamadh.init alaph.fina by lamadhalaph; } rlig;
table GDEF {
    GlyphClassDef [space A one alaph alaph.fina alaph.fin2 alaph.fin3 alaph.med2 beth beth.isol beth.init beth.medi
        beth.fina dalath dalath.fina rish rish.fina lamadh lamadh.init lamadh.medi lamadh.fina abbreviation stop zwnj
        zwj waw waw.fina], [lamadhalaph], [pthaha], ;
} GDEF;
"""
NKO_GLYPHS = {
    "space": (0x20, 300, None),
    "A": (0x41, 600, -300),
    "zero": (0x7C0, 420, 900),
    "one": (0x7C1, 440, 850),
    "a": (0x7CA, 500, -250),
    "a.isol": (None, 520, -200),
    "a.init": (None, 420, -150),
    "a.medi": (None, 380, -100),
    "a.fina": (None, 460, -50),
    "ba": (0x7D3, 540, 0),
    "ba.isol": (None, 560, 50),
    "ba.init": (None, 440, 100),
    "ba.medi": (None, 360, 150),
    "ba.fina": (None, 480, 200),
    "lajanyalan": (0x7FA, 200, 250),
    "tone": (0x7EB, 150, 700),
    "comma": (0x7F8, 250, 800),
    "zwnj": (0x200C, 0, None),
    "zwj": (0x200D, 0, None),
}
NKO_FEATURES = """
languagesystem DFLT dflt;
languagesystem nko dflt;
feature isol { script nko; sub a by a.isol; sub ba by ba.isol; } isol;
feature init { script nko; sub a by a.init; sub ba by ba.init; } init;
feature medi { script nko; sub a by a.medi; sub ba by ba.medi; } medi;
feature fina { script nko; sub a by a.fina; sub ba by ba.fina; } fina;
table GDEF {
    GlyphClassDef [space A zero one a a.isol a.init a.medi a.fina ba ba.isol ba.init ba.medi ba.fina lajanyalan comma
        zwnj zwj], , [tone], ;
} GDEF;
"""


def syriac_font_bytes():
    # Basic Latin and Syriac (bit 71 of the Unicode ranges).
    ranges = {"ulUnicodeRange1": 1 | 1 << 31, "ulUnicodeRange2": 0, "ulUnicodeRange3": 1 << 7}
    return _build(SYRIAC_FAMILY, SYRIAC_GLYPHS, SYRIAC_FEATURES, ranges=ranges, pages=1)


def nko_font_bytes():
    # Basic Latin and N'Ko (bit 14 of the Unicode ranges).
    ranges = {"ulUnicodeRange1": 1 | 1 << 14 | 1 << 31, "ulUnicodeRange2": 0, "ulUnicodeRange3": 0}
    return _build(NKO_FAMILY, NKO_GLYPHS, NKO_FEATURES, ranges=ranges, pages=1)


if __name__ == "__main__":
    from pathlib import Path

    fonts = Path(__file__).resolve().parents[1] / "test/fonts"
    (fonts / "syriac.ttf").write_bytes(syriac_font_bytes())
    (fonts / "nko.ttf").write_bytes(nko_font_bytes())
