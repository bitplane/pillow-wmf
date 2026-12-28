"""Build ``test/fonts/accent.ttf`` and its kin, whose instructions move the accents of their letters.

Each letter is a composite glyph: a bar with a comb above it, four letters to a
kind, whose combs begin at other fractions of a pixel. The kinds differ in what
the letter's own instructions do to the comb and in how they place it; see
``KINDS``. The em is 1000 units, so at 20 pixels to the em a pixel is 50 units,
where the edges of the comb's teeth lie at each fifth of a pixel, across and
down: the pixels that they cover tell where the comb is.

The fonts turn their instructions off at 18 pixels to the em. ``accent-whole``
asks for whole pixels to the em in ``head``, ``accent-native`` to have its
instructions move points across in ClearType too, as newer fonts do. In
``accent-loose`` no outline begins at its side bearing, and small ones ask not to be fitted in ClearType. The
geometry and programs are original and dedicated to the public domain under
CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FAMILY = "Pillow WMF Accent"
WHOLE_FAMILY, NATIVE_FAMILY, LOOSE_FAMILY = (f"{FAMILY} {name}" for name in ("Whole", "Native", "Loose"))
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/accent.ttf"
WHOLE_PATH, NATIVE_PATH, LOOSE_PATH = (
    FONT_PATH.with_name(f"accent-{name}.ttf") for name in ("whole", "native", "loose")
)
FONTS = {FONT_PATH: FAMILY, WHOLE_PATH: WHOLE_FAMILY, NATIVE_PATH: NATIVE_FAMILY, LOOSE_PATH: LOOSE_FAMILY}
# Component flags.
ROUND, METRICS, SCALED, UNSCALED = 0x4, 0x200, 0x800, 0x1000
# Left, right, bottom and top in units. The first corner of the comb, its left bottom, is its origin.
BAR = ((0, 400, 0, 90),)
COMB = ((0, 70, 0, 140), (160, 230, 10, 130), (340, 410, 20, 150))
# Where the four letters of a kind put the comb: 0.3, 0.4, 0.6 and 0.7 pixels further than whole ones at 20
# pixels to the em, across; 0.6, 0.7, 0.3 and 0.4 up.
SPOTS = ((15, 130), (20, 135), (30, 115), (35, 120))
FAR = 850
# The size of a smaller comb, whose edges are not between two samples of smoothed text.
SMALL = 0.81
OFF = 18
# Up to this size the loose font asks not to be fitted in ClearType.
UNFITTED = 16
# A program that does nothing: a font program makes it one with instructions.
FONT_PROGRAM = "PUSH[] 0 FDEF[] ENDF[]"
PRE_PROGRAM = f"SVTCA[0] MPPEM[] PUSH[] {OFF} EQ[] IF[] PUSH[] 1 1 INSTCTRL[] EIF[]"
NATIVE_PROGRAM = f"{PRE_PROGRAM} PUSH[] 4 3 INSTCTRL[]"


def aligned(point, contours, *, grid="RTG[]"):
    """Round a point, across and down, and take the rest of these contours along."""
    along = " ".join(f"PUSH[] {contour} SHC[1]" for contour in contours)
    return f"{grid} " + " ".join(f"SVTCA[{axis}] PUSH[] {point} MDAP[1] {along}" for axis in (1, 0))


def shifted(points, distance, axes=(1, 0)):
    """Move points by a distance in 64ths of a pixel, across and up, or along one of these axes."""
    numbers = f"PUSH[] {' '.join(map(str, points))} {distance} {len(points)} SLOOP[] SHPIX[]"
    return " ".join(f"SVTCA[{axis}] {numbers}" for axis in axes)


ACCENT = range(4, 16)
# The comb's origin on a whole pixel, and on a half one; the right top of its first tooth on a whole one.
ALIGN, HALF, CORNER = (
    aligned(4, (1, 2, 3)),
    aligned(4, (1, 2, 3), grid="RTHG[]"),
    aligned(6, (1, 2, 3)),
)
QUARTER, BACK, RAISED = shifted(ACCENT, 16), shifted(ACCENT, -24), shifted(ACCENT, 16, (0,))
# Only the bar moves, up and right.
BAR_ONLY = shifted(range(4), 16)


def _letter(program=None, *, accent="comb", flags=ROUND, metrics=0):
    def components(spot, _):
        return (("bar", (0, 0), ROUND | metrics, None), (accent, spot, flags, None)), program

    return components


def _scaled(program=None):
    """The comb smaller, with what the font says of the offset's scale, then narrower than high."""
    kinds = ((0, (SMALL, SMALL)), (SCALED, (SMALL, SMALL)), (UNSCALED, (SMALL, SMALL)), (SCALED, (SMALL, 1)))

    def components(spot, number):
        says, scale = kinds[number]
        return (("bar", (0, 0), ROUND, None), ("comb", spot, ROUND | says, scale)), program

    return components


def _matched(spot, _):
    """The comb's origin on a corner of the bar that the bar's own instructions move."""
    return (("moving", (0, 0), ROUND, None), ("comb", (1, 0), ROUND, "matched")), BACK


def _far(program=None):
    """The comb alone, further across the em than its letter is wide."""

    def components(spot, _):
        return (("comb", (FAR + spot[0], spot[1]), ROUND, None),), program

    return components


# What makes the components and the program of a kind's letters.
KINDS = {
    "none": _letter(),
    "still": _letter(BAR_ONLY),
    "whole": _letter(ALIGN),
    "corner": _letter(CORNER),
    "quarter": _letter(QUARTER),
    "back": _letter(BACK),
    "half": _letter(HALF),
    "unrounded": _letter(QUARTER, flags=0),
    "nested": _letter(accent="inner"),
    "nested-quarter": _letter(QUARTER, accent="inner"),
    "nested-inside": _letter(accent="moved"),
    "scaled": _scaled(),
    "scaled-whole": _scaled(ALIGN),
    "scaled-quarter": _scaled(QUARTER),
    "metrics": _letter(metrics=METRICS),
    "metrics-whole": _letter(ALIGN, metrics=METRICS),
    "metrics-quarter": _letter(QUARTER, metrics=METRICS),
    "matched": _matched,
    "far": _far(),
    "far-whole": _far(aligned(0, (0, 1, 2))),
    "far-quarter": _far(shifted(range(12), 16)),
    "raised": _letter(RAISED),
    "far-raised": _far(shifted(range(12), 16, (0,))),
}
FIRST = 0x21
LETTERS = {kind: "".join(chr(FIRST + 4 * row + number) for number in range(4)) for row, kind in enumerate(KINDS)}
# The bar and the comb by themselves, in the loose font.
SIMPLE = {"}": "bar", "~": "comb"}
ADVANCE = 500
# An average character 8 or 9 pixels wide makes an em of 17.4 or 19.6 pixels.
AVERAGE = 460
# Composites that letters place: the comb 0.4 pixels across and up, left there or moved on.
INNER = {
    "inner": ((("comb", (20, 20), ROUND, None),), None),
    "moved": ((("comb", (20, 20), ROUND, None),), shifted(range(12), 16)),
}


def _assembled(text):
    from fontTools.ttLib.tables.ttProgram import Program

    program = Program()
    program.fromAssembly(text.split())
    return program


def _simple(bars, program=None):
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    pen = TTGlyphPen(None)
    for left, right, bottom, top in bars:
        pen.moveTo((left, bottom))
        for point in ((left, top), (right, top), (right, bottom)):
            pen.lineTo(point)
        pen.closePath()
    glyph = pen.glyph()
    if program is not None:
        glyph.program = _assembled(program)
    return glyph


def _composite(components, program):
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent

    glyph = Glyph()
    glyph.numberOfContours = -1
    glyph.components = []
    for name, (first, second), flags, scale in components:
        component = GlyphComponent()
        component.glyphName, component.flags = name, flags
        if scale == "matched":
            # Point numbers: the composite's, then the component's.
            component.firstPt, component.secondPt = first, second
        else:
            component.x, component.y = first, second
            if scale is not None:
                component.transform = [[scale[0], 0], [0, scale[1]]]
        glyph.components.append(component)
    if program is not None:
        glyph.program = _assembled(program)
    return glyph


def font_bytes(family=FAMILY):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib import newTable

    simple = {
        ".notdef": _simple(((0, 400, 0, 400),)),
        "space": _simple(()),
        "bar": _simple(BAR),
        "comb": _simple(COMB),
        "moving": _simple(BAR, shifted(range(4), 16)),
    }
    letters = {
        f"{kind}-{number}": components(spot, number)
        for kind, components in KINDS.items()
        for number, spot in enumerate(SPOTS)
    }
    names = [*simple, *INNER, *letters]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(names)
    characters = dict(zip("".join(LETTERS.values()), letters, strict=True))
    if family == LOOSE_FAMILY:
        characters |= SIMPLE
    builder.setupCharacterMap({32: "space"} | {ord(character): name for character, name in characters.items()})
    builder.setupGlyf(simple | {name: _composite(*parts) for name, parts in (INNER | letters).items()})
    # The left bearing is the ink's start, so that no phantom point moves a glyph. That of a letter with the metrics of
    # its bar is another, by 0.3 pixels, which would move the letter if it did not take the bar's. In the loose font all
    # are others.
    metrics = {
        name: (
            ADVANCE,
            getattr(builder.font["glyf"][name], "xMin", 0)
            + 15 * (name.startswith("metrics") or family == LOOSE_FAMILY),
        )
        for name in names
    }
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=500, descent=-100, lineGap=0)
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
        sTypoAscender=500,
        sTypoDescender=-100,
        sTypoLineGap=0,
        usWinAscent=500,
        usWinDescent=100,
        xAvgCharWidth=AVERAGE,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    font = builder.font
    for tag, text in (("fpgm", FONT_PROGRAM), ("prep", NATIVE_PROGRAM if family == NATIVE_FAMILY else PRE_PROGRAM)):
        font[tag] = newTable(tag)
        font[tag].program = _assembled(text)
    if family == LOOSE_FAMILY:
        font["gasp"] = newTable("gasp")
        font["gasp"].version, font["gasp"].gaspRange = 1, {UNFITTED: 0x0A, 0xFFFF: 0x0F}
    maxp = font["maxp"]
    maxp.maxFunctionDefs, maxp.maxStackElements, maxp.maxZones = 1, 16, 2
    maxp.maxStorage = maxp.maxTwilightPoints = maxp.maxInstructionDefs = 0
    programs = [parts[1] for parts in (INNER | letters).values() if parts[1]]
    maxp.maxSizeOfInstructions = max(len(_assembled(text).getBytecode()) for text in programs)
    # Fixed timestamps keep the font byte-for-byte reproducible.
    font["head"].created = font["head"].modified = 3786912000
    font["head"].flags |= 8 if family == WHOLE_FAMILY else 0
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    for path, family in FONTS.items():
        path.write_bytes(font_bytes(family))
        print(path)
