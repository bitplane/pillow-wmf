"""Build ``test/fonts/curves.ttf``, whose glyphs are quadratic TrueType curves.

The em is 1024 units, so at 16 pixels to the em a pixel is 64 units. ``O``
is a ring: its outer contour has only off-curve points, so every on-curve
point is implied, and its counter alternates on- and off-curve points.
``D`` is a stem whose bowl is one curve with two off-curve points in a row.
The font has no instructions. The geometry is original and dedicated to the
public domain under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FAMILY = "Pillow WMF Curves"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/curves.ttf"
PIXEL = 64
# Contours as (x, y, on-curve) points, clockwise round the ink.
OUTLINES = {
    ".notdef": (((64, 0, True), (64, 640, True), (448, 640, True), (448, 0, True)),),
    "space": (),
    "O": (
        ((64, 320, False), (320, 640, False), (576, 320, False), (320, 0, False)),
        (
            (320, 192, True),
            (448, 192, False),
            (448, 320, True),
            (448, 448, False),
            (320, 448, True),
            (192, 448, False),
            (192, 320, True),
            (192, 192, False),
        ),
    ),
    "D": (((64, 0, True), (64, 640, True), (256, 640, True), (512, 640, False), (512, 0, False), (256, 0, True)),),
}
ADVANCES = {".notdef": 512, "space": 256, "O": 640, "D": 576}


def font_bytes():
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphCoordinates
    from fontTools.ttLib.tables.ttProgram import Program

    builder = FontBuilder(16 * PIXEL, isTTF=True)
    builder.setupGlyphOrder(list(OUTLINES))
    builder.setupCharacterMap({32: "space", ord("O"): "O", ord("D"): "D"})
    glyphs = {}
    for name, contours in OUTLINES.items():
        glyph = Glyph()
        if not contours:
            glyphs[name] = glyph
            continue
        glyph.numberOfContours = len(contours)
        points = [point for contour in contours for point in contour]
        glyph.coordinates = GlyphCoordinates([(x, y) for x, y, _ in points])
        glyph.flags = bytearray(int(on) for _, _, on in points)
        ends, end = [], -1
        for contour in contours:
            end += len(contour)
            ends.append(end)
        glyph.endPtsOfContours = ends
        glyph.program = Program()
        glyph.program.fromBytecode(b"")
        glyphs[name] = glyph
    builder.setupGlyf(glyphs)
    lsb = {
        name: min((x for contour in contours for x, _, _ in contour), default=0) for name, contours in OUTLINES.items()
    }
    builder.setupHorizontalMetrics({name: (ADVANCES[name], lsb[name]) for name in OUTLINES})
    builder.setupHorizontalHeader(ascent=13 * PIXEL, descent=-3 * PIXEL, lineGap=0)
    builder.setupNameTable(
        {
            "familyName": FAMILY,
            "styleName": "Regular",
            "uniqueFontIdentifier": "PillowWMFCurves-Regular-1",
            "fullName": FAMILY,
            "psName": "PillowWMFCurves-Regular",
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
