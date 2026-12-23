"""Two small fonts with Thai and Lao letters, for the engine that GDI+ shapes them with.

Every glyph is a box of its own height and width, so that pixels show which one
was drawn and where. The geometry is original and dedicated to the public domain
under CC0 1.0. Vowels and tone marks above and below have no advance and lie left
of their origin, over the letter before them, as in Thai fonts of Windows. Each
is at least 220 units on a side, two pixels at the sheet's size, so that no
rasterizer has to decide about parts of a pixel.

The first font has OpenType layout: a short form of the letters with a descender
before a vowel below, and anchors for marks on letters and on vowels above. The
second has none, but has the glyphs for private use (U+F700 to U+F71A) that
Windows' older Thai fonts have for marks moved down or to the left and letters
without their descender. Each of those is a thin bar of its own height.

FontTools is a development dependency; native probes use the committed TTFs.
"""

from kerning_font import FONTS, font_bytes

THAI, PLAIN_THAI = "Pillow WMF Thai", "Pillow WMF Plain Thai"

# Glyph name: code point or None, advance, and left, bottom, right and top of its box.
GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 620, (20, 0, 560, 200)),
    "dottedcircle": (0x25CC, 600, (100, 200, 500, 420)),
    # Thai letters: an ordinary one, a tall one and two with a descender.
    "koKai": (0xE01, 560, (40, 0, 520, 500)),
    "yoYing": (0xE0D, 600, (40, -250, 560, 480)),
    "doChada": (0xE0E, 580, (40, -250, 540, 460)),
    "poPla": (0xE1B, 560, (40, 0, 520, 780)),
    # Vowels that follow or come first.
    "saraA": (0xE30, 300, (40, 100, 260, 450)),
    "saraAa": (0xE32, 420, (40, 0, 380, 480)),
    "saraAm": (0xE33, 520, (40, 0, 480, 700)),
    "saraE": (0xE40, 260, (40, 0, 220, 480)),
    "saraAiMaimalai": (0xE44, 300, (40, 0, 260, 760)),
    # Marks above and below.
    "maiHanakat": (0xE31, 0, (-320, 560, -100, 780)),
    "saraI": (0xE34, 0, (-420, 560, -100, 780)),
    "saraIi": (0xE35, 0, (-420, 560, -60, 800)),
    "saraU": (0xE38, 0, (-320, -320, -100, -80)),
    "saraUu": (0xE39, 0, (-380, -320, -60, -80)),
    "phinthu": (0xE3A, 0, (-280, -300, -60, -80)),
    "maiEk": (0xE48, 0, (-260, 820, -40, 1040)),
    "maiTho": (0xE49, 0, (-340, 820, -60, 1060)),
    "thanthakhat": (0xE4C, 0, (-360, 840, -80, 1060)),
    "nikhahit": (0xE4D, 0, (-280, 580, -60, 800)),
    # Lao letters, vowels and marks.
    "laoKo": (0xE81, 560, (40, 0, 520, 520)),
    "laoKho": (0xE82, 540, (40, 0, 500, 560)),
    "laoSaraA": (0xEB0, 300, (40, 100, 260, 420)),
    "laoMaiKan": (0xEB1, 0, (-320, 580, -100, 800)),
    "laoSaraAa": (0xEB2, 420, (40, 0, 380, 460)),
    "laoSaraAm": (0xEB3, 520, (40, 0, 480, 720)),
    "laoSaraI": (0xEB4, 0, (-400, 580, -100, 800)),
    "laoSaraU": (0xEB8, 0, (-300, -300, -80, -80)),
    "laoSaraE": (0xEC0, 260, (40, 0, 200, 460)),
    "laoMaiEk": (0xEC8, 0, (-280, 820, -60, 1040)),
    "laoMaiTho": (0xEC9, 0, (-340, 820, -80, 1060)),
    "laoNiggahita": (0xECD, 0, (-290, 580, -70, 800)),
}
SHORT = {"yoYing.short": (None, 600, (40, 0, 560, 480)), "doChada.short": (None, 580, (40, 0, 540, 460))}
# Windows' glyphs for private use, which older fonts have instead of OpenType positions.
LETTERS = 0x00, 0x0F  # Tho than and yo ying without their descenders; the others are marks.
PRIVATE = {
    f"uniF7{index:02X}": (
        0xF700 + index,
        560 if index in LETTERS else 0,
        (40, 0, 520, 400 + 10 * index)
        if index in LETTERS
        else (-600 + 10 * index, 260, -380 + 10 * index, 480 + 20 * index),
    )
    for index in range(0x1B)
}
DIGIT = {"three": (0x33, 520, (160, 0, 380, 650))}
FEATURES = """
languagesystem DFLT dflt;
languagesystem thai dflt;
languagesystem lao dflt;
markClass [maiHanakat saraI saraIi nikhahit] <anchor -220 540> @ABOVE;
markClass [maiEk maiTho thanthakhat] <anchor -180 820> @TONE;
markClass [saraU saraUu phinthu] <anchor -200 -40> @BELOW;
markClass [laoMaiKan laoSaraI laoNiggahita] <anchor -200 560> @LAO_ABOVE;
markClass [laoMaiEk laoMaiTho] <anchor -200 820> @LAO_TONE;
markClass [laoSaraU] <anchor -180 -40> @LAO_BELOW;
feature ccmp {
    script thai;
    sub yoYing' [saraU saraUu phinthu] by yoYing.short;
    sub doChada' [saraU saraUu phinthu] by doChada.short;
} ccmp;
feature mark {
    script thai;
    lookup thai {
        pos base [koKai yoYing yoYing.short doChada doChada.short dottedcircle]
            <anchor 300 520> mark @ABOVE <anchor 320 600> mark @TONE <anchor 300 -20> mark @BELOW;
        pos base poPla <anchor 220 520> mark @ABOVE <anchor 180 820> mark @TONE <anchor 280 -20> mark @BELOW;
    } thai;
    script lao;
    lookup lao {
        pos base [laoKo laoKho dottedcircle]
            <anchor 280 540> mark @LAO_ABOVE <anchor 300 620> mark @LAO_TONE <anchor 280 -20> mark @LAO_BELOW;
    } lao;
} mark;
feature mkmk {
    script thai;
    pos mark [maiHanakat saraI saraIi nikhahit] <anchor -220 760> mark @TONE;
    script lao;
    pos mark [laoMaiKan laoSaraI laoNiggahita] <anchor -230 780> mark @LAO_TONE;
} mkmk;
"""
# Thai, Lao and Basic Latin, and the Thai code page.
BITS = {"unicode": 0b1 | 1 << 24 | 1 << 25, "pages": 0b1 | 1 << 16}


def thai_font_bytes():
    return font_bytes(THAI, GLYPHS | SHORT | DIGIT, FEATURES, **BITS)


def plain_thai_font_bytes():
    return font_bytes(PLAIN_THAI, GLYPHS | PRIVATE | DIGIT, "", **BITS)


FILES = {"thai.ttf": thai_font_bytes, "plain-thai.ttf": plain_thai_font_bytes}


if __name__ == "__main__":
    for name, data in FILES.items():
        (FONTS / name).write_bytes(data())
        print(FONTS / name)
