"""Build ``test/fonts/direction.ttf`` and ``direction.otf``, whose letters' contours run either way round.

Simulated bold moves the edges of a contour to one side of the way they run, so
a contour that runs the other way gets thinner. TrueType contours usually run
clockwise around their ink and PostScript ones counterclockwise. Both fonts have
the same letters, each the usual way round for its format or not. The geometry
is original and dedicated to the public domain under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "test/fonts"
TRUETYPE_FAMILY, POSTSCRIPT_FAMILY = "Pillow WMF Direction", "Pillow WMF Direction CFF"
FONTS = {FOLDER / "direction.ttf": TRUETYPE_FAMILY, FOLDER / "direction.otf": POSTSCRIPT_FAMILY}
ADVANCE = 270


def _block(left, bottom, right, top):
    """Clockwise, with a slanted right side."""
    return (left, bottom), (left, top), (right - (right - left) // 4, top), (right, bottom)


def _hole(left, bottom, right, top):
    return (left, bottom), (right, bottom), (right, top), (left, top)


# Each letter's contours, and whether each runs the unusual way.
LETTERS = {
    # A letter of one contour.
    "a": ((_block(20, 0, 200, 200), False),),
    "b": ((_block(20, 0, 200, 200), True),),
    # A ring.
    "c": ((_block(20, 0, 220, 200), False), (_hole(70, 50, 140, 150), False)),
    "d": ((_block(20, 0, 220, 200), True), (_hole(70, 50, 140, 150), True)),
    # Two parts that disagree: the smaller first, which runs the usual way or not.
    "e": ((_block(20, 0, 90, 100), False), (_block(120, 0, 240, 200), True)),
    "f": ((_block(20, 0, 90, 100), True), (_block(120, 0, 240, 200), False)),
    # The largest part runs the usual way, but most of the ink does not.
    "g": (
        (_block(20, 0, 100, 200), False),
        (_block(120, 0, 190, 90), True),
        (_block(120, 110, 190, 200), True),
        (_block(200, 0, 250, 200), True),
    ),
    # A part within another that runs the same way, and a ring around a part.
    "k": ((_block(20, 0, 240, 200), False), (_block(70, 50, 150, 150), False)),
    "l": ((_block(20, 0, 250, 200), False), (_hole(60, 40, 180, 160), False), (_block(95, 80, 145, 130), False)),
    "m": ((_block(20, 0, 250, 200), True), (_hole(60, 40, 180, 160), True), (_block(95, 80, 145, 130), True)),
    # Crossing bars, and parts of which one begins within the other.
    "n": ((_block(80, 0, 150, 200), False), (_block(20, 70, 240, 130), False)),
    "o": ((_block(80, 0, 150, 200), True), (_block(20, 70, 240, 130), True)),
    "p": ((_block(80, 0, 150, 200), False), (_block(20, 70, 240, 130), True)),
    "q": ((_block(20, 0, 140, 200), False), (_block(90, 50, 240, 150), False)),
    "r": ((_block(20, 0, 140, 200), True), (_block(90, 50, 240, 150), True)),
    "s": ((_block(20, 0, 140, 200), False), (_block(90, 50, 240, 150), True)),
    # One part of three that runs the usual way, in the middle or at the right.
    "t": ((_block(20, 0, 90, 200), True), (_block(110, 60, 150, 140), False), (_block(170, 0, 250, 200), True)),
    "u": ((_block(20, 0, 90, 200), True), (_block(110, 0, 180, 200), True), (_block(200, 60, 250, 140), False)),
    # The first part is unusual and the largest is not, but most of the ink is unusual.
    "v": (
        (_block(20, 0, 60, 90), True),
        (_block(80, 0, 150, 200), False),
        (_block(170, 0, 210, 200), True),
        (_block(220, 0, 250, 200), True),
    ),
    # A ring whose hole comes first.
    "w": ((_hole(70, 50, 140, 150), True), (_block(20, 0, 220, 200), True)),
}
# Composites, of (letter, offset, whether it is mirrored) each.
COMPOSITES = {
    "h": (("f", (0, 0), False),),
    # Mirroring turns a component's contours around.
    "i": (("a", (220, 0), True),),
    "j": (("half", (0, 0), False), ("a", (300, 0), True)),
}
HALF = ((_block(20, 0, 80, 200), False),)
CHARACTERS = "abcdefghijklmnopqrstuvw"


def _draw(pen, contours, *, clockwise):
    for points, unusual in contours:
        points = points if clockwise != unusual else points[::-1]
        pen.moveTo(points[0])
        for point in points[1:]:
            pen.lineTo(point)
        pen.closePath()


def _truetype(name):
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent

    if name not in COMPOSITES:
        pen = TTGlyphPen(None)
        _draw(pen, _contours(name), clockwise=True)
        return pen.glyph()
    glyph = Glyph()
    glyph.numberOfContours = -1
    glyph.components = []
    for letter, (x, y), mirrored in COMPOSITES[name]:
        component = GlyphComponent()
        component.glyphName, component.flags, component.x, component.y = letter, 0x4, x, y
        if mirrored:
            component.transform = [[-1, 0], [0, 1]]
        glyph.components.append(component)
    return glyph


def _contours(name):
    return HALF if name == "half" else LETTERS.get(name, ())


def _postscript(name):
    """A composite places its letters' contours, which PostScript outlines hold."""
    from fontTools.pens.t2CharStringPen import T2CharStringPen

    pen = T2CharStringPen(ADVANCE, None)
    if name not in COMPOSITES:
        _draw(pen, _contours(name), clockwise=False)
    for letter, (x, y), mirrored in COMPOSITES.get(name, ()):
        sign = -1 if mirrored else 1
        placed = [(tuple((sign * u + x, v + y) for u, v in points), unusual) for points, unusual in _contours(letter)]
        _draw(pen, placed, clockwise=False)
    return pen.getCharString()


def font_bytes(family=TRUETYPE_FAMILY):
    from fontTools.fontBuilder import FontBuilder

    truetype = family == TRUETYPE_FAMILY
    names = [".notdef", "space", "half", *CHARACTERS]
    builder = FontBuilder(1000, isTTF=truetype)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({32: "space"} | {ord(character): character for character in CHARACTERS})
    compact = family.replace(" ", "")
    if truetype:
        builder.setupGlyf({name: _truetype(name) for name in names})
    else:
        glyphs = {name: _postscript(name) for name in names}
        builder.setupCFF(f"{compact}-Regular", {"FullName": family, "FamilyName": family}, glyphs, {})
    # Every letter's ink begins at 20.
    builder.setupHorizontalMetrics({name: (ADVANCE, 0 if name in names[:2] else 20) for name in names})
    builder.setupHorizontalHeader(ascent=900, descent=-300, lineGap=0)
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
        sTypoAscender=900,
        sTypoDescender=-300,
        sTypoLineGap=0,
        usWinAscent=900,
        usWinDescent=300,
        xAvgCharWidth=ADVANCE,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost(keepGlyphNames=truetype)
    # Fixed timestamps keep the font byte-for-byte reproducible.
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    for path, family in FONTS.items():
        path.write_bytes(font_bytes(family))
        print(path)
