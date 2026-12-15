"""Build ``test/fonts/reach.ttf``, whose bars reach past their advances by known amounts.

The em is 1024 units, so at 16 pixels to the em a pixel is 64 units. Each
letter is a bar from one pixel after its origin, 10 pixels high, whose
advance is 4 pixels and whose right edge lies ``REACH`` units past that
advance. The digits 1 to 9 are blank and advance that many pixels. The font
has no instructions. The geometry is original and dedicated to the public
domain under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FAMILY = "Pillow WMF Reach"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/reach.ttf"
PIXEL = 64
ADVANCE = 4 * PIXEL
# How far each letter's ink reaches past its advance, in units, from A on.
REACH = (-8, 0, 1, 4, 8, 11, 16, 21, 22, 24, 32, 40, 43, 44, 48, 56, 63, 64, 65, 72, 85, 86, 96, 107, 108, 128)
LETTERS = {chr(ord("A") + index): reach for index, reach in enumerate(REACH)}


def letter(reach):
    """The letter whose ink reaches ``reach`` units past its advance."""
    return next(name for name, value in LETTERS.items() if value == reach)


def font_bytes():
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    digits = {str(width): width * PIXEL for width in range(1, 10)}
    names = [".notdef", "space", *digits, *LETTERS]
    builder = FontBuilder(16 * PIXEL, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({ord(name): name for name in (*digits, *LETTERS)} | {32: "space"})
    glyphs, metrics = {}, {}
    for name in names:
        pen = TTGlyphPen(None)
        right = {".notdef": 3 * PIXEL}.get(name, ADVANCE + LETTERS.get(name, 0))
        if name == ".notdef" or name in LETTERS:
            # A clockwise bar, filled.
            pen.moveTo((PIXEL, 0))
            for point in ((PIXEL, 10 * PIXEL), (right, 10 * PIXEL), (right, 0)):
                pen.lineTo(point)
            pen.closePath()
            metrics[name] = (ADVANCE, PIXEL)
        else:
            metrics[name] = (digits.get(name, ADVANCE), 0)
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=13 * PIXEL, descent=-3 * PIXEL, lineGap=0)
    builder.setupNameTable(
        {
            "familyName": FAMILY,
            "styleName": "Regular",
            "uniqueFontIdentifier": "PillowWMFReach-Regular-1",
            "fullName": FAMILY,
            "psName": "PillowWMFReach-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=13 * PIXEL,
        sTypoDescender=-3 * PIXEL,
        sTypoLineGap=0,
        usWinAscent=13 * PIXEL,
        usWinDescent=3 * PIXEL,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    # Fixed timestamps keep the font byte-for-byte reproducible.
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
