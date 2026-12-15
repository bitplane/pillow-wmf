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


def build(family, outlines):
    """A font of ``family`` whose letters are drawn by ``outlines``, from name to a pen's moves.

    Each letter advances 4 pixels. The digits 1 to 9 are blank and advance
    that many pixels.
    """
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    digits = {str(width): width * PIXEL for width in range(1, 10)}
    outlines = {".notdef": bar(3 * PIXEL), **outlines}
    names = [".notdef", "space", *digits, *(name for name in outlines if name != ".notdef")]
    builder = FontBuilder(16 * PIXEL, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({ord(name): name for name in names[2:]} | {32: "space"})
    glyphs, metrics = {}, {}
    for name in names:
        pen = TTGlyphPen(None)
        if name in outlines:
            outlines[name](pen)
        glyphs[name] = pen.glyph()
        # The left bearing is the ink's start.
        bearing = min((x for x, _ in glyphs[name].coordinates), default=0) if name in outlines else 0
        metrics[name] = (digits.get(name, ADVANCE), bearing)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=13 * PIXEL, descent=-3 * PIXEL, lineGap=0)
    compact = family.replace(" ", "")
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "uniqueFontIdentifier": f"{compact}-Regular-1",
            "fullName": family,
            "psName": f"{compact}-Regular",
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


def polygon(*points):
    """A pen's moves for a clockwise polygon, filled."""

    def draw(pen):
        pen.moveTo(points[0])
        for point in points[1:]:
            pen.lineTo(point)
        pen.closePath()

    return draw


def bar(right, left=PIXEL):
    """A bar from ``left``, one pixel after the origin, to ``right``, 10 pixels high."""
    return polygon((left, 0), (left, 10 * PIXEL), (right, 10 * PIXEL), (right, 0))


def font_bytes():
    return build(FAMILY, {name: bar(ADVANCE + reach) for name, reach in LETTERS.items()})


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
