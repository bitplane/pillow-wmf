"""Build ``test/fonts/across*.ttf``, whose letters show in numbers what their instructions did to a point.

At 16 pixels to the em a unit is a 64th of a pixel. A letter is a slab with a
number of columns above it, three to a number: how many 64ths of a pixel a
point lies past a whole one after an instruction, in base four, each digit a
pixel higher than itself. So a letter whose instructions do not run has no
columns. The points lie in the slab, where they do not show. ``MEASURES`` says
where each starts, and what is done to it.

``H`` has six posts that move for all to see: one stays, one is rounded across,
one moves by half a pixel, and after both IUP one moves right, one up and one is
set up. ``W`` and ``X`` have no ink, and move the end of their advance.

``across-native.ttf`` asks for ClearType's native mode, ``across-row.ttf`` for
no smoothing down the rows. The geometry and programs are original and dedicated
to the public domain under CC0 1.0.
"""

import re
from io import BytesIO
from math import isqrt
from pathlib import Path

from moves_font import EM, PIXEL, program

FONT_DIRECTORY = Path(__file__).resolve().parents[1] / "test/fonts"
FACES = {
    "across.ttf": "Pillow WMF Across",
    "across-native.ttf": "Pillow WMF Across Native",
    "across-row.ttf": "Pillow WMF Across Row",
}
# Raises a point; two points from the first by a digit and one; three columns by the digits of a number. Then
# functions that move a point: always, up to a size as many fonts do, and at a size.
FONT_PROGRAM = """
PUSH[] 0 FDEF[] SWAP[] DUP[] GC[0] PUSH[] 3 MINDEX[] ADD[] SCFS[] ENDF[]
PUSH[] 1 FDEF[] PUSH[] 1 ADD[] PUSH[] 4096 MUL[] PUSH[] 2 CINDEX[] PUSH[] 2 CINDEX[] PUSH[] 0 CALL[]
    SWAP[] PUSH[] 1 ADD[] SWAP[] PUSH[] 0 CALL[] ENDF[]
PUSH[] 2 FDEF[] SVTCA[0] PUSH[] 0 MAX[] PUSH[] 79 MIN[]
    DUP[] PUSH[] 1024 DIV[] PUSH[] 3 CINDEX[] PUSH[] 2 CINDEX[] PUSH[] 1 CALL[] PUSH[] 1024 MUL[] SUB[]
    SWAP[] PUSH[] 4 ADD[] SWAP[]
    DUP[] PUSH[] 256 DIV[] PUSH[] 3 CINDEX[] PUSH[] 2 CINDEX[] PUSH[] 1 CALL[] PUSH[] 256 MUL[] SUB[]
    SWAP[] PUSH[] 4 ADD[] SWAP[] PUSH[] 1 CALL[] ENDF[]
PUSH[] 3 FDEF[] SHPIX[] ENDF[]
PUSH[] 4 FDEF[] MPPEM[] GTEQ[] SWAP[] MPPEM[] LTEQ[] AND[] IF[] SHPIX[] ELSE[] POP[] POP[] EIF[] ENDF[]
PUSH[] 5 FDEF[] MPPEM[] EQ[] IF[] SHPIX[] ELSE[] POP[] POP[] EIF[] ENDF[]
"""
# What is done to a point of the twilight zone that lies at the first control value, 27.
TWILIGHT = {
    "rounded": "PUSH[] 1 MDAP[1]",
    "set": "PUSH[] 0 SRP0[] PUSH[] 1 35 MSIRP[0]",
    "delta": "PUSH[] 121 1 1 DELTAP1[]",
    "known": "PUSH[] 1 16 12 20 4 CALL[]",
    "far": "PUSH[] 0 SRP0[] PUSH[] 1 1 MIRP[01100]",
}
PLACED = "PUSH[] 0 SZPS[] PUSH[] 1 0 MIAP[0] {} PUSH[] {} 1 GC[0] {} PUSH[] 1 SZPS[]"
# Does each of those, and keeps where the point ends up. Then rounds the first control value.
PRE_PROGRAM = " ".join(
    (
        "PUSH[] 511 SCANCTRL[] PUSH[] 1 SCANTYPE[]",
        *(PLACED.format(does, i, "WS[]") for i, does in enumerate(TWILIGHT.values())),
        "PUSH[] 0 PUSH[] 0 RCVT[] ROUND[00] WCVTP[]",
    )
)
NATIVE = " PUSH[] 4 3 INSTCTRL[]"
REFERENCE = "PUSH[] {a} SRP0[]"
UP, ACROSS = "SVTCA[0]", "SVTCA[1]"
READ = "PUSH[] {b} GC[0] PUSH[] {at} SUB[]"


def across(start, does, read=READ):
    return start, 0, f"{ACROSS} RTG[] {does} {ACROSS} {read}"


def up(start, does):
    return 32, start, f"{UP} RTG[] {does} {UP} PUSH[] {{c}} GC[0]"


def ratio(number):
    """The state of the projection vector whose part across is a share of it."""
    x = round(number * 0x4000)
    return f"PUSH[] {x} {isqrt(0x4000**2 - x * x)} SPVFS[]"


# Letters' numbers: how far a point starts right of a whole pixel or above it, in 64ths, and what is done to it and
# read. The points are a, on the whole pixel, b, right of it, and c, above a. ``cvt`` and a number is an entry of
# the control value table that has it, ``cvt+`` one that has it past the whole pixel.
MEASURES = {
    # Moves: by a pixel, a half, 5/64 and 1/64, to a distance, by a delta of a pixel and of an eighth, to a place.
    "A": (
        *(across(3, f"PUSH[] {{b}} {by} SHPIX[]") for by in (64, 32, 5, 1)),
        across(3, f"{REFERENCE} PUSH[] {{b}} 35 MSIRP[0]"),
        *(across(3, f"PUSH[] {step} {{b}} 1 DELTAP1[]") for step in (127, 120)),
        across(3, "PUSH[] {b} {at} 37 ADD[] SCFS[]"),
    ),
    # Rounding, by every state.
    "B": tuple(
        across(start, f"{state} PUSH[] {{b}} MDAP[1]")
        for start, state in (
            *((27, "RTG[]"), (26, "RTG[]"), (45, "RTG[]"), (27, "RTHG[]"), (19, "RTDG[]")),
            *((27, "RDTG[]"), (25, "RUTG[]"), (45, "PUSH[] 72 SROUND[]")),
        )
    ),
    # From the control value table, near and far, and by distances, with and without a least one.
    "C": (
        across(19, "PUSH[] {b} {cvt+45} MIAP[1]"),
        across(19, "PUSH[] {b} {cvt+45} MIAP[0]"),
        across(1, "PUSH[] {b} {cvt+71} MIAP[1]"),
        across(19, f"{REFERENCE} PUSH[] {{b}} {{cvt45}} MIRP[00100]"),
        across(5, f"{REFERENCE} PUSH[] {{b}} {{cvt9}} MIRP[01100]"),
        *(across(27, f"{REFERENCE} PUSH[] {{b}} MDRP[{how}]") for how in ("00100", "01100", "01000")),
    ),
    # Numbers rounded across and up, a distance, points that follow others, and moves after IUP across.
    "D": (
        across(1, "", "PUSH[] 27 ROUND[00]"),
        across(1, "", f"{UP} PUSH[] 27 ROUND[00]"),
        across(27, "", "PUSH[] {b} {a} MD[0]"),
        across(27, f"{REFERENCE} PUSH[] {{b}} ALIGNRP[]"),
        across(27, "PUSH[] {a} SRP2[] PUSH[] {a} 16 SHPIX[] PUSH[] {b} SHP[0]"),
        across(3, "PUSH[] {a} 16 SHPIX[] IUP[1]", "PUSH[] {c} GC[0] PUSH[] {at} SUB[]"),
        across(3, "PUSH[] {b} 32 SHPIX[]"),
        across(27, "PUSH[] {b} MDAP[1]"),
    ),
    # Moves up: of points that no instruction moved before and of others; to a distance; rounded; after IUP across.
    "E": (
        up(3, "PUSH[] {c} 16 SHPIX[]"),
        up(3, "PUSH[] {c} MDAP[0] PUSH[] {c} 16 SHPIX[]"),
        up(3, "PUSH[] 121 {c} 1 DELTAP1[]"),
        up(3, "PUSH[] {c} MDAP[0] PUSH[] 121 {c} 1 DELTAP1[]"),
        up(3, f"{REFERENCE} PUSH[] {{c}} 35 MSIRP[0]"),
        up(27, "PUSH[] {c} MDAP[1]"),
        up(3, "IUP[1] PUSH[] {c} MDAP[0] PUSH[] {c} 16 SHPIX[]"),
        up(3, "PUSH[] {c} 16 SHPIX[]"),
    ),
    # Along a slant, by functions, and a control value across.
    "F": (
        (24, 0, f"RTG[] {ratio(0.6)} SFVTPV[] PUSH[] {{b}} MDAP[1] PUSH[] {{b}} GC[0]"),
        across(3, "PUSH[] {b} 32 3 CALL[]"),
        across(3, "PUSH[] {b} 32 12 20 4 CALL[]"),
        across(3, "PUSH[] {b} 32 16 5 CALL[]"),
        across(1, "", "PUSH[] {cvt45} RCVT[]"),
        across(1, "", "MPPEM[]"),
    ),
    # After both IUP, where the columns may not rise.
    "G": (across(3, "IUP[0] IUP[1] PUSH[] {b} 32 SHPIX[]"), across(27, "PUSH[] {b} MDAP[1]")),
    # How far a control value may be from a distance.
    "J": tuple(
        across(16, f"{REFERENCE} PUSH[] {{b}} {{cvt{16 + far}}} MIRP[00100]") for far in (3, 4, 5, 6, 8, 12, 16, 20)
    ),
    "K": (
        *(
            across(16, f"{REFERENCE} PUSH[] {cutin} SCVTCI[] PUSH[] {{b}} {{cvt{value}}} MIRP[00100]")
            for cutin, value in ((0, 20), (34, 18), (34, 19), (136, 21), (136, 24), (136, 28))
        ),
        *(across(16, f"PUSH[] 20 SCVTCI[] PUSH[] {{b}} {{cvt+{value}}} MIAP[1]") for value in (32, 40)),
    ),
    # Least distances, and one along a slant.
    "L": (
        *(across(5, f"{REFERENCE} PUSH[] {least} SMD[] PUSH[] {{b}} MDRP[01000]") for least in (0, 32, 96, 128)),
        across(27, f"{REFERENCE} {ratio(0.956)} PUSH[] {{b}} MDRP[00100]"),
        across(5, f"{REFERENCE} PUSH[] 64 SMD[] PUSH[] {{b}} {{cvt9}} MIRP[01000]"),
        across(40, f"{REFERENCE} PUSH[] {{b}} MDRP[01000]"),
        up(5, f"{REFERENCE} PUSH[] {{c}} MDRP[01000]"),
    ),
    # What moves that are left out leave behind, functions that move up, and control values changed at a size.
    "M": (
        across(3, f"{REFERENCE} PUSH[] {{b}} 35 MSIRP[0] PUSH[] {{a}} 16 SHPIX[]"),
        across(3, "PUSH[] 127 {b} 1 DELTAP1[] PUSH[] {a} 16 SHPIX[] IUP[1]"),
        across(3, f"{REFERENCE} PUSH[] {{b}} 35 MSIRP[1] PUSH[] {{c}} ALIGNRP[]", "PUSH[] {c} GC[0] PUSH[] {at} SUB[]"),
        up(3, "PUSH[] {c} 16 12 20 4 CALL[]"),
        up(3, "PUSH[] {c} MDAP[0] PUSH[] {c} 16 12 20 4 CALL[]"),
        across(1, "PUSH[] 121 {cvt46} 1 DELTAC1[]", "PUSH[] {cvt46} RCVT[]"),
        across(1, f"{UP} PUSH[] 121 {{cvt47}} 1 DELTAC1[]", "PUSH[] {cvt47} RCVT[]"),
        across(1, "", "PUSH[] 0 RCVT[]"),
    ),
    # How steep across is.
    "N": (
        *(across(1, "", f"{ratio(part)} PUSH[] 27 ROUND[00]") for part in (0.33, 0.4, 0.45, 0.48, 0.52, 0.56)),
        across(1, "", "SFVTCA[0] PUSH[] 27 ROUND[00]"),
        across(1, "", "SPVTCA[0] PUSH[] 27 ROUND[00]"),
    ),
    # Moves up after both IUP, and points and distances of the twilight zone.
    "O": (
        up(3, "IUP[0] IUP[1] PUSH[] {c} MDAP[0] PUSH[] 121 {c} 1 DELTAP1[]"),
        up(3, "PUSH[] 121 {c} 1 DELTAP1[]"),
        up(3, f"{REFERENCE} PUSH[] {{c}} 35 MSIRP[0]"),
        up(3, "PUSH[] {c} MDAP[0] PUSH[] {c} 16 12 20 4 CALL[]"),
        across(
            1,
            "PUSH[] 0 SZP0[] PUSH[] 1 {cvt+27} MIAP[1] PUSH[] 1 SZP0[] PUSH[] 0 SZP2[]",
            "PUSH[] 1 GC[0] PUSH[] {at} SUB[] PUSH[] 1 SZP2[]",
        ),
        across(19, "PUSH[] 0 SZP0[] PUSH[] 1 {cvt+0} MIAP[0] PUSH[] {b} {cvt45} MIRP[00100] PUSH[] 1 SZP0[]"),
        across(27, f"{REFERENCE} PUSH[] 72 SROUND[] PUSH[] {{b}} MDRP[00100]"),
        across(27, f"{REFERENCE} PUSH[] {{b}} MDRP[00100]"),
    ),
    # Points of the twilight zone, moved by a glyph and by the font.
    "P": (
        *(
            across(1, "", f"PUSH[] 0 SZPS[] PUSH[] 1 {{cvt28}} MIAP[0] {TWILIGHT[how]} PUSH[] 1 GC[0] PUSH[] 1 SZPS[]")
            for how in ("rounded", "set", "delta")
        ),
        *(across(1, "", f"PUSH[] {i} RS[]") for i in range(len(TWILIGHT))),
    ),
}
POSTS = 27, 27 + 4 * PIXEL, 27 + 8 * PIXEL, 12 * PIXEL, 16 * PIXEL, 20 * PIXEL


def box(left, bottom, right, top):
    """The points: left below, left above, right above, right below."""
    return (left, bottom), (left, top), (right, top), (right, bottom)


def posts():
    contours = [box(left, 0, left + 2 * PIXEL, 3 * PIXEL) for left in POSTS]
    points = [" ".join(str(4 * post + corner) for corner in range(4)) for post in range(len(POSTS))]

    def moved(post, by):
        return f"PUSH[] {points[post]} {by} PUSH[] 4 SLOOP[] SHPIX[]"

    does = f"""{ACROSS} PUSH[] 4 MDAP[1] PUSH[] 5 6 7 PUSH[] 3 SLOOP[] SHP[1] {moved(2, 32)}
        {UP} PUSH[] 17 MDAP[0] PUSH[] 18 MDAP[0] IUP[0] IUP[1] {ACROSS} {moved(3, 64)}
        {UP} PUSH[] 17 18 64 PUSH[] 2 SLOOP[] SHPIX[]
        PUSH[] 21 64 0 CALL[] PUSH[] 22 64 0 CALL[]"""
    return 24 * PIXEL, contours, does


def measured(measures, cvt):
    contours, text = [box(0, 0, 4 * PIXEL * len(measures), PIXEL)], ""
    for number, (right, above, does) in enumerate(measures):
        at, first = 4 * PIXEL * number, 4 + 16 * number
        contours.append(box(at, 0 if above else 16, at + right, above or 48))
        contours += (box(at + PIXEL * column, 0, at + PIXEL * (column + 1), PIXEL) for column in range(3))
        names = {"a": first, "b": first + 3, "c": first + 1, "at": at}
        for name in set(re.findall(r"{(cvt[+\d]+)}", does)):
            value = int(name[3:]) + at * ("+" in name)
            if value not in cvt:
                cvt.append(value)
            does = does.replace(f"{{{name}}}", str(cvt.index(value)))
        text += f" PUSH[] {first + 5} {does.format(**names)} PUSH[] 2 CALL[]"
    return 4 * PIXEL * len(measures), contours, text


def shapes(cvt):
    """Each letter's advance, its contours, and its program; the control values that it needs go to ``cvt``."""
    letters = {letter: measured(measures, cvt) for letter, measures in MEASURES.items()} | {"H": posts()}
    # The end of the advance is the second point after a glyph's own, of which these have none that show.
    ends = {"W": (4 * PIXEL, f"PUSH[] 5 {2 * PIXEL} SHPIX[]"), "X": (4 * PIXEL + 19, "RUTG[] PUSH[] 5 MDAP[1]")}
    for letter, (advance, does) in ends.items():
        letters[letter] = advance, [box(0, 0, 1, 1)], f"{ACROSS} {does}"
    return letters | {"I": (2 * PIXEL, [box(0, 0, PIXEL, 5 * PIXEL)], "")}


def font_bytes(name):
    cvt = [27, 5]
    drawn = {".notdef": (8 * PIXEL, [box(PIXEL, 0, 7 * PIXEL, 7 * PIXEL)], ""), "space": (4 * PIXEL, [], "")}
    drawn |= shapes(cvt)
    prep = PRE_PROGRAM + NATIVE * ("native" in name)
    return built(FACES[name], drawn, cvt, prep, storage=len(TWILIGHT), smoothing=0x07 if "row" in name else 0x0F)


def built(family, drawn, cvt, prep, *, em=EM, storage=0, smoothing=0x0F, flags=0x03, widths=None, old=False):
    """A font of glyphs by name, each with an advance, contours and instructions. The names of all but the first two
    are their characters. ``widths`` are pixels of all glyphs, by pixels per em, for ``hdmx``.
    ``old`` is for a ``gasp`` table from before ClearType, as the usual fonts have."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import newTable

    pixel = em // 16
    builder = FontBuilder(em, isTTF=True)
    builder.setupGlyphOrder(list(drawn))
    builder.setupCharacterMap({32: "space"} | {ord(letter): letter for letter in drawn if len(letter) == 1})
    glyphs, metrics = {}, {}
    for letter, (advance, contours, text) in drawn.items():
        pen = TTGlyphPen(None)
        for first, *others in contours:
            pen.moveTo(first)
            for point in others:
                pen.lineTo(point)
            pen.closePath()
        glyphs[letter] = pen.glyph()
        if text:
            glyphs[letter].program = program(text)
        metrics[letter] = advance, min((x for contour in contours for x, _ in contour), default=0)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=12 * pixel, descent=-4 * pixel, lineGap=0)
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
        sTypoAscender=12 * pixel,
        sTypoDescender=-4 * pixel,
        sTypoLineGap=0,
        usWinAscent=12 * pixel,
        usWinDescent=4 * pixel,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost(keepGlyphNames=all(name.isascii() for name in drawn))
    font = builder.font
    # Fixed timestamps keep the font byte-for-byte reproducible.
    font["head"].flags = flags
    font["head"].created = font["head"].modified = 3786912000
    for tag, text in (("fpgm", FONT_PROGRAM), ("prep", prep)):
        font[tag] = newTable(tag)
        font[tag].program = program(text)
    from array import array

    font["cvt "] = newTable("cvt ")
    font["cvt "].values = array("h", cvt)
    font["gasp"] = newTable("gasp")
    font["gasp"].version, font["gasp"].gaspRange = (0, {8: 2, 17: 1, 0xFFFF: 3}) if old else (1, {0xFFFF: smoothing})
    if widths:
        font["hdmx"] = newTable("hdmx")
        font["hdmx"].hdmx = {ppem: dict.fromkeys(drawn, width) for ppem, width in widths.items()}
    maxp = font["maxp"]
    maxp.maxFunctionDefs, maxp.maxStackElements, maxp.maxSizeOfInstructions = 6, 32, 2048
    maxp.maxStorage, maxp.maxZones, maxp.maxTwilightPoints = storage, 2, 2
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    for name in FACES:
        (FONT_DIRECTORY / name).write_bytes(font_bytes(name))
    print(*FACES)
