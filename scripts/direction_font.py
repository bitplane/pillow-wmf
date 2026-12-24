"""Build ``test/fonts/direction*.ttf`` and ``direction*.otf``, whose letters' contours run either way round.

Simulated bold moves the edges of a contour to one side of the way they run, so
a contour that runs the other way gets thinner. TrueType contours usually run
clockwise around their ink and PostScript ones counterclockwise. Both fonts have
the same letters, each the usual way round for its format or not. A second pair
has holes in curved letters, holes that touch the edge around them, and letters
of which each rule that would fit the first pair makes something else. The geometry
is original and dedicated to the public domain under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[1] / "test/fonts"
TRUETYPE_FAMILY, POSTSCRIPT_FAMILY = "Pillow WMF Direction", "Pillow WMF Direction CFF"
CURVED_TRUETYPE_FAMILY, CURVED_POSTSCRIPT_FAMILY = "Pillow WMF Turned Curves", "Pillow WMF Turned Curves CFF"
FONTS = {
    FOLDER / "direction.ttf": TRUETYPE_FAMILY,
    FOLDER / "direction.otf": POSTSCRIPT_FAMILY,
    FOLDER / "direction-curves.ttf": CURVED_TRUETYPE_FAMILY,
    FOLDER / "direction-curves.otf": CURVED_POSTSCRIPT_FAMILY,
}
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


def _box(left, bottom, right, top):
    return (left, bottom), (left, top), (right, top), (right, bottom)


def _round(x, y, reach):
    """Clockwise. A third item marks control points."""
    return (
        (x - reach, y),
        (x - reach, y + reach, 0),
        (x, y + reach),
        (x + reach, y + reach, 0),
        (x + reach, y),
        (x + reach, y - reach, 0),
        (x, y - reach),
        (x - reach, y - reach, 0),
    )


# It reaches 90 from the middle.
_CONTROLS_ALONE = (0, 100, 0), (120, 220, 0), (240, 100, 0), (120, -20, 0)
CURVED_LETTERS = {
    # Parts beside each other. The leftmost, the lowest, the first, the largest and most of the ink disagree.
    "a": ((_box(120, 0, 160, 120), True), (_box(180, 0, 240, 200), True), (_box(20, 40, 100, 200), False)),
    "b": ((_box(150, 60, 210, 140), True), (_box(90, 40, 130, 200), False), (_box(20, 60, 70, 140), True)),
    "c": ((_box(20, 0, 70, 120), True), (_box(90, 0, 150, 60), False), (_box(170, 0, 200, 60), False)),
    "d": ((_box(20, 0, 50, 80), True), (_box(120, 20, 200, 140), False), (_box(70, 0, 100, 200), True)),
    "e": ((_box(80, 60, 140, 140), False), (_box(20, 0, 60, 200), True)),
    "f": ((_box(80, 60, 130, 120), True), (_box(150, 40, 180, 200), False), (_box(20, 40, 60, 200), True)),
    "g": (
        (_box(20, 0, 50, 60), True),
        (_box(70, 20, 120, 140), True),
        (_box(140, 20, 190, 140), False),
        (_box(210, 0, 240, 200), False),
    ),
    "h": ((_box(20, 0, 100, 80), True), (_box(120, 20, 150, 80), False), (_box(170, 40, 200, 120), False)),
    "i": ((_box(80, 60, 110, 200), True), (_box(20, 20, 60, 100), False)),
    # A ring with less ink than the part beside it, but not without its hole.
    "j": ((_box(20, 0, 120, 200), True), (_box(30, 10, 110, 190)[::-1], True), (_box(140, 0, 200, 160), False)),
    # Round rings, whose holes run the other way, the same way, or both the unusual way.
    "k": ((_round(120, 100, 100), False), (_round(120, 100, 55)[::-1], False)),
    "l": ((_round(120, 100, 100), False), (_round(120, 100, 55), False)),
    "m": ((_round(120, 100, 100), True), (_round(120, 100, 55)[::-1], True)),
    # The hole's control points lie outside the ring.
    "n": ((_round(120, 100, 100), False), (_CONTROLS_ALONE, False)),
    # Holes that touch the edge around them with a side, running either way, with a corner and with a curve.
    "o": ((_box(20, 0, 200, 200), False), (_box(20, 50, 110, 150)[::-1], False)),
    "p": ((_box(20, 0, 200, 200), False), (_box(20, 50, 110, 150), False)),
    "q": ((_box(20, 0, 200, 200), False), (((20, 100), (80, 160), (140, 100), (80, 40)), False)),
    "r": ((_round(120, 100, 100), False), (_round(80, 100, 60), False)),
    # Two parts that share a side, one that lies within the other's control points only, and a hole that sticks out.
    "s": ((_box(20, 0, 110, 200), False), (_box(110, 40, 200, 160), True)),
    "t": ((((20, 0), (20, 200, 0), (220, 200)), False), (_box(24, 165, 54, 196), True)),
    "u": ((_box(40, 0, 220, 200), False), (_box(20, 60, 120, 140), False)),
    # Holes that stick out: on the right, mostly on the left, at the top, at the bottom and the top the other way round.
    "v": ((_box(20, 0, 180, 200), False), (_box(80, 60, 220, 140), False)),
    "w": ((_box(120, 0, 240, 200), False), (_box(20, 60, 160, 140), False)),
    "x": ((_box(20, 0, 220, 160), False), (_box(80, 60, 160, 200), False)),
    "y": ((_box(20, 40, 220, 200), False), (_box(80, 0, 160, 120), False)),
    "z": ((_box(20, 0, 220, 160), False), (_box(80, 60, 160, 200), True)),
    # Most of a part lies outside, but neither its left nor its right corner; and only its right corner.
    "A": ((_box(20, 0, 230, 100), False), (((60, 90), (120, 200), (180, 90), (120, 60)), False)),
    "B": ((_box(20, 0, 180, 200), False), (((60, 100), (100, 150), (220, 100), (100, 50)), False)),
    # The larger of two reaches into the smaller on the right.
    "C": ((_box(20, 20, 160, 180), False), (_box(140, 0, 230, 200), False)),
}
CURVED_CHARACTERS = "".join(CURVED_LETTERS)


def _draw(pen, contours, *, clockwise):
    for points, unusual in contours:
        points = points if clockwise != unusual else points[::-1]
        first = next((at for at, point in enumerate(points) if len(point) == 2), None)
        if first is None:
            pen.qCurveTo(*(point[:2] for point in points), None)
            pen.closePath()
            continue
        pen.moveTo(points[first])
        controls = []
        for point in points[first + 1 :] + points[: first + 1]:
            if len(point) > 2:
                controls.append(point[:2])
            elif controls:
                pen.qCurveTo(*controls, point)
                controls = []
            elif point is not points[first]:
                pen.lineTo(point)
        pen.closePath()


def _truetype(name, letters):
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent

    if name in letters or name not in COMPOSITES:
        pen = TTGlyphPen(None)
        _draw(pen, _contours(name, letters), clockwise=True)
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


def _contours(name, letters=LETTERS):
    return HALF if name == "half" else letters.get(name, ())


def _postscript(name, letters):
    """A composite places its letters' contours, which PostScript outlines hold."""
    from fontTools.pens.t2CharStringPen import T2CharStringPen

    pen = T2CharStringPen(ADVANCE, None)
    if name in letters or name not in COMPOSITES:
        _draw(pen, _contours(name, letters), clockwise=False)
        return pen.getCharString()
    for letter, (x, y), mirrored in COMPOSITES[name]:
        sign = -1 if mirrored else 1
        placed = [(tuple((sign * u + x, v + y) for u, v in points), unusual) for points, unusual in _contours(letter)]
        _draw(pen, placed, clockwise=False)
    return pen.getCharString()


def font_bytes(family=TRUETYPE_FAMILY):
    from fontTools.fontBuilder import FontBuilder

    truetype = family in (TRUETYPE_FAMILY, CURVED_TRUETYPE_FAMILY)
    curved = family in (CURVED_TRUETYPE_FAMILY, CURVED_POSTSCRIPT_FAMILY)
    letters, characters = (CURVED_LETTERS, CURVED_CHARACTERS) if curved else (LETTERS, CHARACTERS)
    names = [".notdef", "space", *([] if curved else ["half"]), *characters]
    builder = FontBuilder(1000, isTTF=truetype)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({32: "space"} | {ord(character): character for character in characters})
    compact = family.replace(" ", "")
    if truetype:
        builder.setupGlyf({name: _truetype(name, letters) for name in names})
    else:
        glyphs = {name: _postscript(name, letters) for name in names}
        builder.setupCFF(f"{compact}-Regular", {"FullName": family, "FamilyName": family}, glyphs, {})
    # Every letter's ink begins at 20, but its box counts control points.
    lefts = {name: min(x for points, _ in contours for x, *_ in points) for name, contours in letters.items()}
    builder.setupHorizontalMetrics({name: (ADVANCE, 0 if name in names[:2] else lefts.get(name, 20)) for name in names})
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
