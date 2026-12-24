"""Build ``test/fonts/samples*.ttf``, whose letters show how GDI rounds an outline before it samples it for ClearType.

The em is 16384 units, so at 16 pixels to the em a unit is a 16th of a 64th of
a pixel. ``A`` to ``J`` have bars whose tops lie at and around the height of a
row of samples, five to a pixel, and ``K`` to ``V`` bars whose right edges lie
at and around a column of them, six to a pixel; ``F`` to ``J`` and ``Q`` to
``V`` do so below the baseline and left of the origin. ``a`` to ``n`` are
blobs of curves whose ends are mostly implied.

One face has no instructions; the program of one fits nothing; that of one
moves every point up by a whole pixel, and its letters lie a pixel lower. None
has a ``gasp`` table, so ClearType takes five rows of samples a pixel, but one
without instructions whose table does not ask for symmetric smoothing. The
geometry and programs are original and dedicated to the public domain under
CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FONT_DIRECTORY = Path(__file__).resolve().parents[1] / "test/fonts"
FACES = {
    "samples.ttf": "Pillow WMF Samples",
    "samples-still.ttf": "Pillow WMF Samples Still",
    "samples-moved.ttf": "Pillow WMF Samples Moved",
    "samples-row.ttf": "Pillow WMF Samples Row",
}
PIXEL = 1024
EM = 16 * PIXEL
# Around each row's height above a pixel's bottom, in units: 6.4, 19.2, 32, 44.8 and 57.6 64ths of a pixel.
TOPS = (
    (99, 101, 103, 104, 105),
    (305, 306, 308, 312, 313),
    (503, 504, 505, 511, 513),
    (711, 712, 713, 716, 717),
    (919, 920, 921, 922, 923),
)
# Around each column's place right of a pixel's left edge: 5 1/3, 16, 26 2/3, 37 1/3, 48 and 58 2/3.
ENDS = (
    (83, 85, 87, 88, 89),
    (247, 248, 249, 255, 257),
    (423, 424, 425, 426, 428),
    (595, 597, 598, 600, 601),
    (759, 760, 761, 767, 769),
    (935, 936, 937, 938, 939),
)
# Contours of (x, y, on-curve) points, clockwise round the ink.
BLOBS = {
    "a": (
        (
            (7866, 2260, 0),
            (7165, 786, 0),
            (3927, 542, 0),
            (2665, 455, 0),
            (805, 3542, 0),
            (2304, 6105, 0),
            (4196, 5233, 0),
            (5647, 5346, 0),
        ),
        (
            (4857, 3991, 0),
            (4145, 4289, 0),
            (3217, 4645, 0),
            (2481, 3343, 0),
            (3394, 1822, 0),
            (4013, 2026, 0),
            (5602, 2074, 0),
            (5946, 2690, 0),
        ),
    ),
    "b": (
        ((8390, 3560, 0), (4564, 568, 0), (797, 765, 0), (525, 5065, 0), (4334, 5366, 0)),
        ((4173, 3809, 0), (2946, 3654, 0), (3034, 2231, 0), (4247, 2394, 0), (5478, 3242, 0)),
    ),
    "c": (
        (
            (7577, 3389, 1),
            (5374, 976, 0),
            (2645, -493, 0),
            (645, 1974, 0),
            (2214, 4796, 0),
            (3467, 6069, 0),
            (6668, 5906, 0),
        ),
        (
            (5345, 4473, 0),
            (3790, 4523, 0),
            (3182, 4005, 0),
            (2419, 2462, 0),
            (3391, 1653, 0),
            (4717, 1869, 0),
            (5787, 3201, 0),
        ),
    ),
    "d": (
        (
            (6529, 3409, 0),
            (6580, 1227, 0),
            (3100, 792, 0),
            (1318, 1585, 0),
            (1840, 4226, 0),
            (2493, 5960, 1),
            (6218, 4765, 0),
        ),
    ),
    "e": (
        ((7903, 3297, 0), (5948, 726, 0), (1236, 588, 0), (1387, 2500, 0), (2756, 6191, 0), (6021, 6127, 0)),
        ((4887, 4163, 0), (3545, 4271, 0), (2983, 2800, 0), (2921, 2094, 0), (4857, 2246, 0), (5660, 3183, 0)),
    ),
    "f": (
        (
            (8112, 3335, 0),
            (6081, 660, 0),
            (3594, 814, 0),
            (2326, 119, 0),
            (611, 2393, 0),
            (2889, 6181, 0),
            (3707, 6287, 0),
            (6247, 4765, 0),
        ),
    ),
    "g": (
        ((7886, 3274, 0), (4787, 216, 0), (2702, 1231, 0), (-156, 3190, 0), (2596, 6051, 0), (5813, 5593, 0)),
        ((4952, 4453, 0), (3348, 4628, 0), (1977, 3123, 0), (3401, 1986, 0), (4440, 1932, 0), (5985, 3167, 0)),
    ),
    "h": (
        (
            (6530, 3597, 0),
            (6676, 1336, 0),
            (3946, -566, 0),
            (1958, 91, 0),
            (670, 3002, 0),
            (1175, 4776, 0),
            (4220, 5268, 0),
            (5842, 5983, 0),
        ),
        (
            (4962, 4482, 0),
            (4157, 4108, 0),
            (2648, 3821, 0),
            (2397, 3033, 0),
            (3036, 1642, 0),
            (4022, 1371, 0),
            (5375, 2154, 0),
            (5303, 3294, 0),
        ),
    ),
    "i": (
        ((7591, 3349, 0), (5527, 767, 0), (2345, 1360, 0), (679, 3093, 0), (3209, 5589, 0), (5947, 5383, 1)),
        ((4709, 3720, 0), (3802, 3800, 0), (2965, 3079, 0), (3517, 2614, 0), (4570, 2292, 0), (5253, 3148, 0)),
    ),
    "j": (
        (
            (6969, 3363, 0),
            (6141, 541, 1),
            (4180, 542, 1),
            (1585, 522, 0),
            (1205, 2382, 1),
            (2754, 6063, 0),
            (3772, 5262, 0),
            (6772, 5178, 0),
        ),
        (
            (5297, 3939, 0),
            (3951, 3954, 0),
            (3494, 4147, 0),
            (2798, 2738, 0),
            (2969, 2002, 0),
            (4134, 2108, 0),
            (5014, 1739, 0),
            (5386, 3214, 0),
        ),
    ),
    "k": (
        ((6442, 3667, 0), (5833, 680, 1), (2467, 309, 0), (1602, 5011, 0), (5369, 5495, 0)),
        ((4563, 4121, 0), (3181, 3825, 0), (3498, 1922, 0), (4733, 2327, 0), (4957, 3281, 0)),
    ),
    "l": (
        (
            (6488, 2695, 0),
            (7030, 1837, 0),
            (4916, 621, 0),
            (2773, -134, 0),
            (905, 3368, 0),
            (2232, 4994, 0),
            (4140, 5371, 0),
            (6622, 5014, 0),
        ),
        (
            (4895, 3740, 0),
            (4110, 3875, 0),
            (3507, 3658, 0),
            (3087, 3165, 0),
            (3678, 2186, 0),
            (4355, 2309, 0),
            (5024, 2617, 0),
            (4852, 2938, 0),
        ),
    ),
    "m": (
        ((7318, 2717, 0), (5509, -449, 0), (2074, 1853, 0), (1911, 5649, 0), (4715, 5386, 1)),
        ((4371, 4236, 0), (3124, 4358, 0), (3196, 2582, 0), (4725, 1532, 0), (5529, 2945, 0)),
    ),
    "n": (
        ((8060, 2121, 0), (4860, 62, 0), (1730, 968, 0), (2129, 4783, 0), (6018, 6594, 0)),
        ((4907, 4807, 0), (3266, 3846, 0), (3098, 2269, 0), (4418, 1702, 0), (5768, 2703, 0)),
    ),
}


def _box(left, bottom, right, top):
    return ((left, bottom, 1), (left, top, 1), (right, top, 1), (right, bottom, 1))


def letters():
    """Each letter's advance and contours."""
    found = {}
    for i, tops in enumerate(TOPS):
        for first, down in (("A", 0), ("F", PIXEL)):
            found[chr(ord(first) + i)] = (
                16 * PIXEL,
                [_box(3 * j * PIXEL, -PIXEL - down, (3 * j + 2) * PIXEL, top - down) for j, top in enumerate(tops)],
            )
    for i, ends in enumerate(ENDS):
        for first, back in (("K", 0), ("Q", 3 * PIXEL)):
            found[chr(ord(first) + i)] = (
                4 * PIXEL,
                [_box(-back, 2 * j * PIXEL, PIXEL - back + end, (2 * j + 1) * PIXEL) for j, end in enumerate(ends)],
            )
    return found | {letter: (9 * PIXEL, contours) for letter, contours in BLOBS.items()}


def program(text):
    from fontTools.ttLib.tables.ttProgram import Program

    result = Program()
    result.fromAssembly(text.split())
    return result


def font_bytes(name):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.ttLib import newTable
    from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphCoordinates

    family, moved, instructed = FACES[name], "moved" in name, name in ("samples-still.ttf", "samples-moved.ttf")
    outlines = {".notdef": (8 * PIXEL, [_box(PIXEL, 0, 7 * PIXEL, 7 * PIXEL)]), "space": (4 * PIXEL, [])} | letters()
    builder = FontBuilder(EM, isTTF=True)
    builder.setupGlyphOrder(list(outlines))
    builder.setupCharacterMap({32: "space"} | {ord(letter): letter for letter in outlines if len(letter) == 1})
    glyphs, metrics = {}, {}
    for letter, (advance, contours) in outlines.items():
        glyphs[letter] = glyph = Glyph()
        points = [(x, y - PIXEL * moved, on) for contour in contours for x, y, on in contour]
        metrics[letter] = advance, min((x for x, _, _ in points), default=0)
        if not contours:
            continue
        glyph.numberOfContours = len(contours)
        glyph.coordinates = GlyphCoordinates([(x, y) for x, y, _ in points])
        glyph.flags = bytearray(on for _, _, on in points)
        ends, end = [], -1
        for contour in contours:
            end += len(contour)
            ends.append(end)
        glyph.endPtsOfContours = ends
        count = len(points)
        text = f"SVTCA[0] PUSHB[] {count - 1} {count} 0 LOOPCALL[] POP[]" if moved else "SVTCA[0] PUSHB[] 0 MDAP[0]"
        glyph.program = program(text if instructed else "")
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=12 * PIXEL, descent=-4 * PIXEL, lineGap=0)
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
        sTypoAscender=12 * PIXEL,
        sTypoDescender=-4 * PIXEL,
        sTypoLineGap=0,
        usWinAscent=12 * PIXEL,
        usWinDescent=4 * PIXEL,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    font = builder.font
    # Fixed timestamps keep the font byte-for-byte reproducible.
    font["head"].created = font["head"].modified = 3786912000
    if instructed:
        font["fpgm"], font["prep"] = newTable("fpgm"), newTable("prep")
        # Moves the point on the stack up by a pixel, and leaves the one before it there.
        font["fpgm"].program = program(
            "PUSHB[] 0 FDEF[] DUP[] DUP[] GC[0] PUSHB[] 64 ADD[] SCFS[] PUSHB[] 1 SUB[] ENDF[]"
        )
        font["prep"].program = program("PUSHW[] 511 SCANCTRL[] PUSHB[] 1 SCANTYPE[]")
        maxp = font["maxp"]
        maxp.maxFunctionDefs, maxp.maxStackElements, maxp.maxSizeOfInstructions = 1, 8, 32
        maxp.maxZones = 2
    if name == "samples-row.ttf":
        font["gasp"] = newTable("gasp")
        font["gasp"].version, font["gasp"].gaspRange = 1, {0xFFFF: 0x07}
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    for name in FACES:
        (FONT_DIRECTORY / name).write_bytes(font_bytes(name))
    print(*FACES)
