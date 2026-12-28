"""EMF records of the right size that hold extreme or reflecting values, one embedded EMF per cell.

Each cell draws a red dot, the records under test under a world transform of
their own, and a blue dot: the blue dot shows that playback went on. Figures
that leave the drawing range must still cost no more than the pixels they show.
"""

import math
import runpy
import struct
from itertools import chain
from pathlib import Path

from pillow_wmf.emf import RecordType, fixed

_MALFORMED = runpy.run_path(str(Path(__file__).with_name("malformed_emf_cases.py")))
words, region, raw = (_MALFORMED[name] for name in ("words", "region", "raw"))
DIB_INFO, DIB_BITS = _MALFORMED["DIB_INFO"], _MALFORMED["DIB_BITS"]
R = RecordType
BOUNDS = (0, 0, 15, 15)
NAN, INF = float("nan"), float("inf")
LEAST, MOST = -(2**31), 2**31 - 1
RED, GREEN, GRAY = 0x0000FF, 0x00AA00, 0xAAAAAA
PATCOPY, SRCCOPY = 0xF00021, 0xCC0020
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
TURNED = (0.8, 0.6, -0.6, 0.8, 4.0, -2.0)
BRUSH = [fixed.CreateBrushIndirect(1, 0, GREEN, 0), fixed.SelectObject(1)]


def sheet(size, cases):
    """As for malformed records, each cell clipped to itself."""
    clip = fixed.IntersectClipRect(0, 0, size, size)
    cases = [[clip, *records] for records in cases]
    assert len(cases) <= (128 // size) ** 2
    return _MALFORMED["sheet"](size, cases)


def under(transform, records):
    """The records under a world transform, which is identity again for the blue dot."""
    return [fixed.SetWorldTransform(*map(float, transform)), *records, fixed.SetWorldTransform(*IDENTITY)]


def points(kind, *values):
    return raw(kind, words(*BOUNDS, len(values)) + b"".join(words(*point) for point in values))


def pat_blt(x, y, width, height, rop=PATCOPY):
    data = words(*BOUNDS, x, y, width, height, rop, 0, 0) + struct.pack("<6f", *IDENTITY) + bytes(24)
    return raw(R.BITBLT, data)


def stretch(kind, transform, operation):
    """A blit of the 4x4 test bitmap through a source transform."""
    base = 0x6C
    data = words(*BOUNDS, 2, 2, 10, 10, operation, 0, 0) + struct.pack("<6f", *map(float, transform))
    return raw(kind, data + words(0, 0, base, 40, base + 40, 48, 4, 4) + DIB_INFO + DIB_BITS)


def gradient(mode, vertices, meshes):
    data = words(*BOUNDS, len(vertices), len(meshes), mode)
    data += b"".join(struct.pack("<2i4H", *vertex) for vertex in vertices)
    return raw(R.GRADIENTFILL, data + b"".join(words(*mesh) + bytes(12 - 4 * len(mesh)) for mesh in meshes))


def pen(style, width, *entries, color=RED):
    return raw(R.EXTCREATEPEN, words(1, 0, 0, 0, 0, style, width, 0, color, 0, len(entries), *entries))


def transform_cases():
    """Shapes under world transforms that are not finite or whose products overflow."""
    shapes = (
        [*BRUSH, fixed.Rectangle(3, 3, 12, 11)],
        [*BRUSH, points(R.POLYGON, (3, 3), (12, 4), (4, 11))],
        [points(R.POLYLINE, (2, 2), (12, 3), (3, 12))],
        [*BRUSH, pat_blt(3, 3, 8, 8)],
        [fixed.MoveToEx(2, 3), fixed.LineTo(11, 12)],
    )
    for transform in (
        (NAN, 0, 0, 1, 2, 0),
        (1, NAN, 0, 1, 2, 2),
        (1, 0, 0, 1, NAN, 0),
        (INF, 0, 0, 1, 2, 0),
        (1, 0, 0, -INF, 0, 8),
        (1, 0, 0, 1, INF, -INF),
        (1e30, 0, 0, 1e30, 2, 3),
        (1e8, 0, 0, 1, 1, 0),
        (3e7, 1, 1, 3e7, 1, 2),
        (NAN,) * 6,
        (1e-30, 0, 0, 1e-30, 8, 8),
    ):
        for records in shapes:
            yield under(transform, records)
    for viewport in (2**27, 2**28, 2**28 + 1, 1073840127, -(2**27) - 1):
        # A page scale comes from the viewport extent's 28.4 value in 32 bits.
        extents = [fixed.SetMapMode(8), fixed.SetWindowExtEx(1, 1), fixed.SetViewportExtEx(viewport, viewport)]
        yield [*extents, points(R.POLYLINE, (0, 0), (10, 0), (10, 10)), fixed.SetMapMode(1)]


def value_cases():
    """Pens, arcs, gradients, regions and bitmaps with values at the ends of their ranges."""
    line = [fixed.SelectObject(1), fixed.MoveToEx(1, 8), fixed.LineTo(14, 8)]
    for entries in ((0, 0), (0, 3), (3, 0), (5, 2), (0x3FFF, 1), (0x3FFE, 1)):
        yield [pen(7, 1, *entries), *line]  # Cosmetic, then geometric with flat caps.
        yield [pen(0x10207, 3, *entries), *line]
    yield [pen(0x10207, 3, MOST, MOST), *line]
    for start, sweep in ((0, 1e9), (30, -3e8), (0, 1e30), (NAN, 90), (0, NAN), (0, INF), (30, 7 * 360 + 90)):
        yield [fixed.MoveToEx(8, 8), fixed.AngleArc(8, 8, 5, float(start), float(sweep))]
    dark, light = (0x2000, 0x8000, 0x4000, 0), (0xFF00, 0x4000, 0xC000, 0)
    for transform in (IDENTITY, TURNED):
        for mode in (0, 1):
            wide = [(-30000000, 3, *dark), (10000000, 12, *light)]
            tall = [(3, -30000000, *dark), (12, 10000000, *light)]
            yield under(transform, [gradient(mode, wide, [(0, 1)])])
            yield under(transform, [gradient(mode, tall, [(0, 1)])])
        corners = [(-9000, -8000, *dark), (9000, -100, *light), (100, 9000, *dark)]
        yield under(transform, [gradient(2, corners, [(0, 1, 2)])])
    for transform in (IDENTITY, TURNED):
        for rectangle, width, height in (
            ((4, 4, 11, 11), MOST, MOST),
            ((-1000000, 4, 11, 1000000), 2, 3),
            ((4, -100000000, 11, 100000000), 1, 2),
        ):
            length, block = region(rectangle)
            brush = fixed.CreateBrushIndirect(1, 0, GREEN, 0)
            yield under(transform, [brush, raw(R.FRAMERGN, words(*BOUNDS, length, 1, width, height) + block)])
            yield under(transform, [brush, raw(R.FILLRGN, words(*BOUNDS, length, 1) + block)])
        for box in ((-100000000, 4, 11, 100000000), (4, LEAST, 11, MOST)):
            clipped = [fixed.IntersectClipRect(*box), fixed.Rectangle(1, 1, 14, 14), *BRUSH]
            yield under(transform, [*clipped, fixed.OffsetClipRgn(2, 0), pat_blt(0, 0, 14, 14)])
            excluded = [fixed.ExcludeClipRect(*box), *BRUSH, pat_blt(0, 0, 14, 14)]
            yield under(transform, excluded)
    for transform in ((NAN, 0, 0, 1, 0, 0), (1, 0, 0, 1, NAN, 0), (1, 0, 0, 1, 0, INF), (1e30, 0, 0, 1, 0, 0)):
        yield [stretch(R.STRETCHBLT, transform, SRCCOPY)]
        yield [stretch(R.ALPHABLEND, transform, 0x00800000)]
    for planes, compression, size in ((65535, 0, 0), (9000, 0, 0), (1, 1, 0x10000000), (1, 1, 0xFFFFFFFF)):
        # StretchDIBits playback fills short bits out to the size the header asks for.
        depth = 8 if compression else 24
        info = struct.pack("<IiiHHIIiiII", 40, 4, 4, planes, depth, compression, size, 0, 0, 2 if compression else 0, 0)
        info += words(GRAY, GREEN) if compression else b""
        bits = bytes((4, 1, 0, 0, 2, 1, 0, 0)) if compression else DIB_BITS[:20]
        offsets = words(0x50, len(info), 0x50 + len(info), len(bits), 0, SRCCOPY, 10, 10)
        yield [raw(R.STRETCHDIBITS, words(*BOUNDS, 2, 2, 0, 0, 4, 4) + offsets + info + bits)]


TA_BASELINE = 24
FACE = "Pillow WMF Test".encode("utf-16-le").ljust(64, b"\0")
# The test face's A is an L whose inner corner lies at (250, 200) on a 1000
# unit em, which ``text`` puts in the middle of the cell.
CORNER, EM = (250, 200), 1000


def text(height, *, width=0, escapement=0, quality=3, mode=1, scales=(1.0, 1.0), opaque=False, turned=0.0):
    em = -height if height < 0 else height * EM // 1200
    across = width * EM // 600 if width else em
    font = struct.pack("<I5i8B", 1, height, width, escapement, escapement, 400, 0, 0, 0, 0, 0, 0, quality, 0) + FACE
    x, y = 8 - across * CORNER[0] // EM, 8 + em * CORNER[1] // EM
    x, y = (max(LEAST, min(MOST, value)) for value in (x, y))
    options = 2 if opaque else 0
    record = words(*BOUNDS) + struct.pack("<Iff", mode, *scales) + words(x, y, 1, 0x4C, options, 3, 3, 13, 13, 0)
    return [
        raw(R.EXTCREATEFONTINDIRECTW, font + bytes(228)),
        fixed.SelectObject(1),
        fixed.SetTextAlign(TA_BASELINE),
        fixed.SetBkMode(1),
        fixed.SetBkColor(0x00FFFF),
        raw(R.EXTTEXTOUTW, record + "A".encode("utf-16-le") + bytes(2)),
    ]


HEIGHTS = (900, 1100, 2000, 12000, 33000, 40000, 100000, 180000, 250000, 1000000, 40000000, 400000000, MOST)


def font_cases():
    """The sizes at which Windows stops caching glyph bitmaps, and at which it stops drawing text."""
    for mode in (1, 2):
        for height in HEIGHTS:
            yield text(-height, mode=mode)
    for height in (1300, 40000, 400000000, MOST, LEAST):
        yield text(height)
    for width in (2000, 100000, 100000000):
        yield text(-12, width=width)
    for scales in ((NAN, 1), (1, NAN), (INF, 1), (1, INF), (1e30, 1), (1e30, 1e30), (1, 1e30), (1e-30, 1), (-1, 1)):
        yield text(-12, scales=scales)
    yield text(-12, scales=(NAN, 1), opaque=True)
    yield text(MOST, opaque=True)
    yield text(-40000, opaque=True)
    for transform in ((NAN, 0, 0, 1, 0, 0), (1, 0, 0, INF, 0, 0), (1e8, 0, 0, 1e8, 0, 0), (1, 1e30, 0, 1, 0, 0)):
        yield under(transform, text(-12, mode=2))
        yield under(transform, text(-12))


def slanted_font_cases():
    """Turned glyphs around the sizes at which outlines, never smoothed, replace bitmaps."""
    for quality, heights in ((3, (700, 820, 900, 3000)), (4, (500, 900, 3000)), (5, (500, 900, 3000))):
        for height in heights:
            em = height
            # The origin that brings the turned inner corner into the cell.
            sine, cosine = 0.17364817766693033, 0.984807753012208
            u, v = em * CORNER[0] / EM, em * CORNER[1] / EM
            x, y = round(8 - (u * cosine - v * sine)), round(8 + (v * cosine + u * sine))
            records = text(-height, escapement=100, quality=quality)
            data = bytearray(records[-1].data)
            struct.pack_into("<2i", data, 28, x, y)
            yield [*records[:-1], raw(R.EXTTEXTOUTW, bytes(data))]


def text_run(string, x, y, height, scales, *, mode=1, advances=(), align=TA_BASELINE, escapement=0, underline=0):
    """A font, the alignment and a run of it, in that order of records."""
    data = string.encode("utf-16-le")
    data += bytes(-len(data) % 4)
    font = (1, height, 0, escapement, escapement, 400, 0, underline, 0, 0, 0, 0, 3, 0)
    record = words(*BOUNDS) + struct.pack("<Iff", mode, *scales) + words(x, y, len(string), 0x4C, 0, 0, 0, -1, -1)
    return [
        raw(R.EXTCREATEFONTINDIRECTW, struct.pack("<I5i8B", *font) + FACE + bytes(228)),
        fixed.SelectObject(1),
        fixed.SetTextAlign(align),
        raw(R.EXTTEXTOUTW, record + words(0x4C + len(data) if advances else 0) + data + words(*advances)),
    ]


def twice(string, x, first, second, height, scales, **options):
    """A run drawn plain on one baseline and opaque on another."""
    return [
        fixed.SetBkColor(0x00FFFF),
        fixed.SetBkMode(1),
        *text_run(string, x, first, height, scales, **options),
        fixed.SetBkMode(2),
        *text_run(string, x, second, height, scales, **options)[2:],
    ]


# The em, its turn and where the font driver's 16.16 em, which wraps at
# 32768 pixels, puts the inner corner of the A from its origin.
WRAPPED = (
    (33000, 0, -8134, 6507),
    (70000, 0, 1116, -893),
    (33000, 100, -6884, 7825),
    (43000, 100, -4770, 5422),
    (50000, 100, -7020, 8018),
    (33000, 900, 6507, 8134),
    (43000, 900, 4507, 5634),
    (50000, 900, 5631, 7039),
)


def wrapped_fonts(sizes):
    """Four sizes to a cell, each in a quarter of its own."""
    for index, (em, turn, dx, dy) in enumerate(sizes):
        left, top = index % 2 * 16, index // 2 * 16
        yield from (
            fixed.SaveDC(),
            fixed.IntersectClipRect(left, top, left + 15, top + 15),
            fixed.SetBkMode(1),
            *text_run("A", left + 8 - dx, top + 8 - dy, -em, (1.0, 1.0), escapement=turn),
            fixed.RestoreDC(-1),
        )


def reflected_cases():
    """Text whose font scales and mapping reflect, then what else the other sheets leave open."""
    up, across = (1, 0, 0, -1, 0, 32), (-1, 0, 0, 1, 32, 0)
    for scales in ((-1.0, 1.0), (1.0, -1.0), (-1.0, -1.0)):
        yield twice("AB", 12, 12, 26, -10, scales)
    yield under(up, twice("AB", 8, 20, 6, -10, (1.0, -1.0)))
    yield under(across, twice("AB", 24, 12, 26, -10, (-1.0, 1.0)))
    yield under(up, twice("AB", 8, 20, 6, -10, (0.0, 0.0), mode=2))
    yield twice("AB", 8, 12, 26, -10, (-1.0, -1.0), mode=2)
    yield under(up, twice("AB", 8, 18, 4, -10, (1.0, -1.0), escapement=200, underline=1))
    # As recorded in MM_LOMETRIC, MM_ANISOTROPIC and a right-to-left DC.
    metric = {"advances": (16, 11)}
    low, aniso = fixed.SetMapMode(2), [fixed.SetMapMode(8), fixed.SetWindowExtEx(100, 100)]
    low_scales = 10.003691673278809, -9.990157127380371
    yield [low, *twice("AB", 20, -32, -68, -26, low_scales, **metric)]
    yield [low, *twice("AB", 20, -4, -44, -26, low_scales, align=0, **metric)]
    aniso.append(fixed.SetViewportExtEx(50, -50))
    yield [*aniso, *twice("AB", 16, -24, -52, -20, (0.0, 0.0), mode=2, advances=(12, 8))]
    mirrored = raw(R.SETLAYOUT, words(1))
    yield [mirrored, *twice("AB", 1012, 12, 26, -10, (-26.46484375, 26.43229103088379), advances=(6, 4))]
    yield [*wrapped_fonts(WRAPPED[:4])]
    yield [*wrapped_fonts(WRAPPED[4:])]
    arcs = ((22, 5, 13, 60.0, 60.0), (7, 21, 10, 150.0, 80.0), (22, 20, 7, 330.0, 60.0), (12, 17, 4, 200.0, -89.0))
    yield [record for x, y, *arc in arcs for record in (fixed.MoveToEx(x, y), fixed.AngleArc(16, 16, *arc))]
    figure = points(R.POLYGON, (4, 2), (24, 5), (10, 22))
    near = [(0.8, 0.6, -0.601, 0.801, 11, -6), (0.8, 0.6, -0.66, 0.88, 20, 2)]
    yield [
        record for transform in near for record in under(transform, [pen(0x10000, 2), fixed.SelectObject(1), figure])
    ]


# A shear whose second row reaches float32's range, as #294 found it.
SHEAR = (-1.0, 0.0, 1.7e38, -1.00003, 12.0, 12.0)
# Off-diagonal and diagonal products that cancel in float32's range but not beyond it.
NEAR = (1.0, 1.0, 1.0, 1.0000001, 4.0, 4.0)


def face_text(
    string,
    x,
    y,
    height,
    face,
    *,
    mode=2,
    escapement=0,
    orientation=0,
    charset=0,
    options=2,
    background=2,
    scales=(1, 1),
):
    """A run in a named face on a yellow ground, by default within an opaque rectangle."""
    data = string.encode("utf-16-le")
    data += bytes(-len(data) % 4)
    font = (1, height, 0, escapement, orientation, 400, 0, 0, 0, charset, 0, 0, 3, 0)
    name = face.encode("utf-16-le").ljust(64, b"\0")
    record = words(*BOUNDS) + struct.pack("<Iff", mode, *map(float, scales))
    record += words(x, y, len(string), 0x4C, options, 3, 3, 13, 13, 0) + data
    return [
        raw(R.EXTCREATEFONTINDIRECTW, struct.pack("<I5i8B", *font) + name + bytes(228)),
        fixed.SelectObject(1),
        fixed.SetTextAlign(TA_BASELINE),
        fixed.SetBkMode(background),
        fixed.SetBkColor(0x00FFFF),
        raw(R.EXTTEXTOUTW, record),
    ]


def range_cases():
    """Transforms at the ends of float32's range, each followed by the drawing it reaches.

    Where the transform is refused the drawing keeps the identity transform.
    """
    square = [*BRUSH, fixed.Rectangle(3, 3, 12, 11)]
    doubled = fixed.ModifyWorldTransform(2.0, 0.0, 0.0, 2.0, 0.0, 0.0, 3)
    for transform in (
        IDENTITY,
        (1e-21, 1e-21, -1e-21, 1e-21, 8, 8),
        (1e-23, 1e-23, -1e-23, 1e-23, 8, 8),
        (2e19, 2e19, 2e19, 2e19, 0, 0),
        (2e19, 2e19, -2e19, 2e19, 0, 0),
        (3e38, 0, 0, 3e38, 0, 0),
        SHEAR,
        NEAR,
    ):
        yield under(transform, square)
    # A product that leaves float32's range.
    yield under((1, 0, 3e38, 1, 0, 0), [doubled, *square])
    # A sum that overflows float32 leaves every point at the translation: a
    # styled pen draws nothing there, a solid one a pixel.
    polyline = points(R.POLYLINE, (2, 2), (12, 3), (3, 12))
    yield under((1, 0, 3e38, 1, 0, 0), [doubled, pen(0x10001, 2), fixed.SelectObject(1), polyline])
    yield under(SHEAR, [pen(0x10000, 3), fixed.SelectObject(1), polyline])
    # A solid pen through a row of NaN entries converts its width in place,
    # as a pen of sixteenths: a pixel. Through (1, 1, 1, 1.0000001) a pen is
    # thickened to half a pixel across its length: a diagonal.
    yield under((1, 0, 3e38, 1, 0, 0), [doubled, pen(0x10000, 3), fixed.SelectObject(1), polyline])
    for style, width in ((0x10000, 3), (0x10001, 2)):
        yield under(NEAR, [pen(style, width), fixed.SelectObject(1), polyline])
    test = "Pillow WMF Test"
    for transform in (SHEAR, (1, 1e30, 0, 1, 0, 0), (3e38, 0, 0, 3e38, 0, 0)):
        yield under(transform, face_text("A", 4, 12, -12, test))
    # A vector glyph too large for a mask of its own, on a reflected page.
    page = [fixed.SetMapMode(8), fixed.SetWindowExtEx(1, -1), fixed.SetViewportExtEx(4000, 4000)]
    yield [*page, *face_text("A", 0, 0, 12, "Pillow WMF Several", mode=1), fixed.SetMapMode(1)]
    # Glyphs whose matrix is singular in the font driver's 16.16 still draw.
    yield under(NEAR, face_text("A", 0, 0, -12, test, options=0))
    yield under(NEAR, face_text("A", 0, 0, -12, test, escapement=300, options=0))
    # Their opaque rectangle is a parallelogram without area.
    yield under(NEAR, face_text("A", 0, 0, -12, test))
    yield under(NEAR, face_text("A", 0, 0, -12, test, escapement=300))


def dash_cases():
    """Styled lines whose lengths in world units leave float32's range."""
    for style in (0x10001, 0x10003):
        for transform in (SHEAR, (1, 1e30, 0, 1, 0, 0), (1, 0, 1e30, 1, 0, 0)):
            yield under(transform, [pen(style, 2), fixed.SelectObject(1), points(R.POLYLINE, (2, 2), (12, 3), (3, 12))])
    # Through the inverse of a nearly singular transform, dashes are long and take all the error of its float32s.
    for style, *entries in ((0x10001,), (0x11002,), (0x12103,), (0x10207, 2, 1)):
        line = points(R.POLYLINE, (2, 2), (12, 3), (3, 12))
        yield under(NEAR, [pen(style, 2, *entries), fixed.SelectObject(1), line])
    yield under(NEAR, [pen(0x10001, 2), fixed.SelectObject(1), fixed.Ellipse(1, 1, 12, 9)])


def inset_cases():
    """Figures that an inside-frame pen insets by vectors too long for 28.4, beside those of a solid pen."""
    arc = [fixed.BeginPath(), fixed.MoveToEx(0, 6), fixed.ArcTo(0, 2, 12, 12, 12, 7, 0, 3), fixed.CloseFigure()]
    for transform in ((1, 1e30, 0, 1, 0, 0), (1, 0, 1e30, 1, 0, 0)):
        for style in (6, 0):
            chosen = [fixed.CreatePen(1, style, 3, 0, RED), fixed.SelectObject(1)]
            yield under(transform, [*chosen, fixed.Ellipse(0, 2, 12, 12)])
            yield under(transform, [*chosen, fixed.Rectangle(0, 2, 12, 12)])
            yield under(transform, [*chosen, *BRUSH, fixed.Ellipse(0, 2, 12, 12)])
            yield under(transform, [*chosen, *arc, fixed.EndPath(), fixed.StrokePath(*BOUNDS)])


def budget_cases():
    """Small figures that walk far more pen vertices than reach the picture.

    A page 32767 times wider than high makes a wide pen an ellipse hundreds of
    thousands of pixels across and as high as the pen is wide; each round joint
    of a curve walks hundreds of its vertices. Styled pens under a nearly
    singular transform, which draw hundreds of dashes of no length at each
    point of a line, are left out: Windows took longer than the reference job
    allows to draw them.
    """

    def stretched(origin, width, records):
        page = [fixed.SetMapMode(8), fixed.SetWindowExtEx(1, -1), fixed.SetViewportExtEx(32767, 1)]
        page += [fixed.SetWindowOrgEx(11, 0), fixed.SetViewportOrgEx(0, origin)]
        back = [fixed.SetMapMode(1), fixed.SetWindowOrgEx(0, 0), fixed.SetViewportOrgEx(0, 0)]
        return [*page, fixed.CreatePen(1, 0, width, 0, RED), fixed.SelectObject(1), *records, *back]

    yield stretched(40, 24, [fixed.Ellipse(2, 2, 20, 20)])
    yield stretched(40, 24, [fixed.Pie(2, 2, 20, 20, 2, 2, 20, 4)])
    # A geometric pen's round caps, which Windows draws a row further (#339), are left out.
    yield stretched(24, 200, [fixed.Ellipse(2, 2, 20, 20)])


def singular_text_cases():
    """Runs along an escapement under transforms that leave the glyphs' base and side parallel, or nearly.

    Where they are parallel, nothing is drawn.
    """
    for down in (0.9990001, 0.99901, 0.9991):
        for escapement in (0, 450, 900, 2700):
            if (down, escapement) == (0.9990001, 0):
                continue
            transform = (1, 0.999, 1, down, 4, 4)
            run = face_text("A1", 0, 0, 12, "Pillow WMF Arabic Marks", escapement=escapement, options=0, background=1)
            yield under(transform, run)
    yield under((1, 0.999, 1, 0.9990001, 4, 4), face_text("A", 0, 0, 12, "Pillow WMF Test", options=0, background=1))


def oriented_text(
    transform,
    height,
    width,
    escapement,
    orientation,
    *,
    opaque=False,
    underline=0,
    at=(4, 12),
    face=FACE,
    clipped=False,
):
    """An A under a diagonal or shearing transform, its origin and any opaque box placed through the transform.

    The box is the cell's middle, where the transform keeps it a rectangle.
    """
    m11, m12, m21, m22 = transform[:4]
    determinant = m11 * m22 - m12 * m21

    def logical(x, y):
        x, y = x - transform[4], y - transform[5]
        return round((m22 * x - m21 * y) / determinant), round((m11 * y - m12 * x) / determinant)

    font = (1, height, width, escapement, orientation, 400, 0, underline, 0, 0, 0, 0, 3, 0)
    record = words(*BOUNDS) + struct.pack("<Iff", 2, 1.0, 1.0)
    box = (*logical(3, 3), *logical(13, 13)) if opaque else (0, 0, -1, -1)
    options = (2 if opaque else 0) | (4 if clipped else 0)
    record += words(*logical(*at), 1, 0x4C, options, *box, 0) + "A".encode("utf-16-le") + bytes(2)
    return under(
        transform,
        [
            raw(R.EXTCREATEFONTINDIRECTW, struct.pack("<I5i8B", *font) + face + bytes(228)),
            fixed.SelectObject(1),
            fixed.SetTextAlign(TA_BASELINE),
            fixed.SetBkMode(1),
            fixed.SetBkColor(0x00FFFF),
            raw(R.EXTTEXTOUTW, record),
        ],
    )


# Scales that a quarter turn moves from one axis of the em to the other. The
# test face's em is 1000 units and its average width 463.
FLAT, NARROW = (1.0, 0.0, 0.0, 0.001, 0.0, 0.0), (0.001, 0.0, 0.0, 1.0, 0.0, 0.0)
# A nearly singular shear that a turn of 45 degrees takes the glyphs' base out
# of, and one that leaves a little of it.
CANCELLING, SHEARED = (-10.0, 2.0, -10.0, 1.9999998, 5.8, 1.3), (-10.0, 2.0, -10.0, 1.99, 5.8, 1.3)
SMALL = (0.008, 0.0, 0.0, 0.008, 0.0, 0.0)


def turned_axis_cases():
    """Glyphs whose matrix, turned by the orientation, loses an axis in the font driver's 16.16, and neighbours.

    Each run is drawn plain, underlined, and in an opaque box.
    """
    for style in ({}, {"underline": 1}, {"opaque": True}):
        # The base, then the side, vanishes; then each is just kept, though the
        # kept base, of 1.4 16.16 units, is too short for the driver.
        yield oriented_text(FLAT, -40, 5, 900, 900, **style)
        yield oriented_text(FLAT, -40, 10, 900, 900, **style)
        yield oriented_text(NARROW, -12, 10, 900, 900, **style)
        yield oriented_text(NARROW, -40, 10, 900, 900, **style)
        # A run along an escapement apart from its glyphs.
        yield oriented_text(FLAT, -40, 5, 2700, 900, **style)
        yield oriented_text(FLAT, -40, 10, 2700, 900, **style)
        # Upright, an axis is lost that the quarter turn keeps.
        yield oriented_text(FLAT, -12, 20, 900, 900, **style)
        yield oriented_text(FLAT, -12, 600, 900, 900, **style)
        yield oriented_text(FLAT, -12, 600, 0, 0, **style)
        # A turn short of a quarter loses only the glyphs' extent down the
        # device, and one of 45 degrees only the base of an em too narrow.
        yield oriented_text(FLAT, -40, 5, 850, 850, **style)
        yield oriented_text(SMALL, -1000, 1, 450, 450, **style)
    for underline in (0, 1):
        for transform in (CANCELLING, SHEARED):
            yield oriented_text(transform, -12, 2, 450, 450, underline=underline, at=(0, 0))
            yield oriented_text(transform, -12, 2, 0, 450, underline=underline, at=(0, 0))


def narrow_glyph_cases():
    """Opaque runs whose glyphs' base is under half a pixel per em, turned and upright, and turned fonts past 16.16."""
    yield oriented_text(FLAT, -40, 20, 900, 900, opaque=True)
    upright = (0.01, 0.0, 0.0, 1.0, 0.0, 0.0)
    for width in (1, 10, 20, 25, 40):
        yield oriented_text(upright, -12, width, 0, 0, opaque=True)
    # A default height through a vanishing y scale, turned into x.
    for down in (2e-7, 1e-6):
        yield oriented_text((1.0, 0.0, 0.0, down, 0.0, 0.0), 0, 100, 450, 450, opaque=True)
    yield oriented_text((-1.65, -10000.0, -1e-38, 1e-20, 3.8, 8.4), 0, 1, 100, 100, at=(0, 0))


STATE = "Pillow WMF State".encode("utf-16-le").ljust(64, b"\0")  # A 2048 unit em, 640 units wide on average.


def threshold_cases():
    """Opaque boxes of runs in fonts either side of the least em height and matrix entry GDI realizes.

    Each run is clipped to its box from below the cell, so that only the box
    shows whether the font was realized. The test face's em is 1000 units,
    and the state face's 2048.
    """

    def boxed(transform, height, width, turn, face):
        return oriented_text(transform, height, width, turn, turn, opaque=True, clipped=True, at=(4, 60), face=face)

    for face, heights in (
        (FACE, (0.05, 0.055, 0.06, 0.065, 0.07, 0.08, 0.09, 0.1, 0.12, 0.15, 0.2, 0.25)),
        (STATE, (0.07, 0.08, 0.09, 0.1, 0.11, 0.12, 0.13, 0.14, 0.16, 0.2, 0.25, 0.3)),
    ):
        # The em asked for is so many pixels tall.
        for pixels in heights:
            yield boxed((1.0, 0.0, 0.0, pixels / 40, 0.0, 0.0), -40, 1, 0, face)
    for face, average in ((FACE, 463), (STATE, 640)):
        # Upright, the glyphs' base is so many 16.16 units per notional unit.
        for units in (1.45, 1.49, 1.52, 1.56, 1.6, 1.7, 1.8, 1.9, 1.97, 2.03, 2.1):
            yield boxed((units * average / 65536, 0.0, 0.0, 1.0, 0.0, 0.0), -12, 1, 0, face)
    # Turned, their side is a fifteenth of a unit per pixel of the em asked for.
    for height in (22, 23, 24, 26, 28, 30, 31, 32):
        yield boxed(NARROW, -height, 10, 900, FACE)
    yield boxed(IDENTITY, -12, 0, 0, FACE)
    yield boxed(IDENTITY, -12, 0, 0, STATE)


def base_threshold_cases():
    """Opaque boxes, as for ``threshold_cases``, of ems 0.041 to 0.049 pixels tall and glyph bases of 2.5 to 14 units.

    The bases sweep units per notional unit in faces whose ems and average
    widths differ, so that a threshold in units, in pixels per em or in
    pixels of the average width falls at different cells.
    """

    def boxed(transform, height, width, turn, face):
        return oriented_text(transform, height, width, turn, turn, opaque=True, clipped=True, at=(4, 60), face=face)

    for face in (FACE, STATE):
        for thousandths in range(41, 50):
            yield boxed((1.0, 0.0, 0.0, thousandths / 40000, 0.0, 0.0), -40, 1, 0, face)
    for face, average in ((FACE, 463), (STATE, 640)):
        for units in (2.5, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13):
            yield boxed((units * average / 65536, 0.0, 0.0, 1.0, 0.0, 0.0), -12, 1, 0, face)
    # Turned, the base lies down the device: 70.4 widths of the test face to a unit.
    for units in (2.5, 4, 6, 8, 11, 14):
        yield boxed((1.0, 0.0, 0.0, 0.0001, 0.0, 0.0), -1000, round(units * 70.4), 900, FACE)


def fine_threshold_cases():
    """Opaque boxes, as for ``threshold_cases``, of glyph bases of 3.1 to 3.9 units, and upright ems near 0.04
    pixels tall."""

    def boxed(transform, height, width, turn, face):
        return oriented_text(transform, height, width, turn, turn, opaque=True, clipped=True, at=(4, 60), face=face)

    for units in (3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9):
        yield boxed((units * 463 / 65536, 0.0, 0.0, 1.0, 0.0, 0.0), -12, 1, 0, FACE)
    for units in (3.25, 3.5, 3.75):
        yield boxed((units * 640 / 65536, 0.0, 0.0, 1.0, 0.0, 0.0), -12, 1, 0, STATE)
    for pixels in (0.0385, 0.039, 0.0395, 0.04, 0.0402, 0.0405, 0.0408):
        yield boxed((1.0, 0.0, 0.0, pixels / 40, 0.0, 0.0), -40, 1, 0, FACE)
    for pixels in (0.0395, 0.04, 0.0405):
        yield boxed((1.0, 0.0, 0.0, pixels / 40, 0.0, 0.0), -40, 1, 0, STATE)


# A page that stretches x 32767 times and turns y over, as a WMF's extents can.
STRETCHED = [fixed.SetMapMode(8), fixed.SetWindowExtEx(1, -1), fixed.SetViewportExtEx(32767, 1)]
CYAN, MAGENTA = 0xFFFF00, 0xFF00FF


def turned(degrees, x=8.0, y=8.0):
    """A rotation by ``degrees`` down the device from +x, about the device point (x, y)."""
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return (c, s, -s, c, x - (x * c - y * s), y - (x * s + y * c))


def opaque_box(rectangle, options=2, string=""):
    """ExtTextOutW of a string, maybe empty, in the selected font within a rectangle, with ``options``."""
    data = string.encode("utf-16-le")
    data += bytes(-len(data) % 4)
    record = words(*BOUNDS) + struct.pack("<Iff", 2, 1.0, 1.0)
    record += words(4, 12, len(string), 0x4C, options, *rectangle, 0) + data
    return [fixed.SetBkColor(0x00FFFF), raw(R.EXTTEXTOUTW, record)]


def face_font(height):
    """The test face at a height, selected, with baseline alignment."""
    font = struct.pack("<I5i8B", 1, height, 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 3, 0) + FACE
    return [raw(R.EXTCREATEFONTINDIRECTW, font + bytes(228)), fixed.SelectObject(1), fixed.SetTextAlign(TA_BASELINE)]


def pen_opaque_probe_cases():
    """Wide pens under transforms whose rows overflow on the way to 28.4, thin pens, and opaque text rectangles
    under rotating transforms.

    Tiles, in order:

    0-3. A solid geometric pen 3 wide (red) stroking the single point (0, 0),
         which the transform puts at (8, 8), under (1, 2e37, 0, 1), (1, 3e37,
         0, 1), (1, 0, 2e37, 1) and (1, 0, 3e37, 1). Sixteen times 2e37 fits
         float32 and sixteen times 3e37 does not.
    4-5. The same with a pen 5 wide under (1, 0, 2e37, 1) and (1, 0, 3e37, 1).
    6.   A geometric pen 4 wide along (2, 40) to (14, 40) under the scale (1, 0,
         0, 0.1, 0, 0.5): a pen 0.4 pixels across whose middle runs between
         pixel centres, at y 4.5.
    7.   The same under (1, 0.02, 0, 0.1, 0, 0.5), which shears it a little.
    8.   A CreatePen pen 4 wide along the same line under (1, 0.02, 0, 0.1, 0,
         0.5).
    9-10. An empty ExtTextOutW with ETO_OPAQUE (yellow) of the rectangle (3, 3,
         13, 13), turned 30 and 45 degrees about the tile's middle.
    11.  The same under the shear (1, 0, 0.5, 1, -4, 0).
    12.  The same turned 30 degrees about (8.3, 8.6), which leaves its corners
         off whole sixteenths.
    13.  The same under (0, 1.5, -1.5, 0, 20, -4): a quarter turn that scales,
         its corners on half pixels.
    14.  The same under (1, 1, 1, 1.0000001, -6, -6), which lays the rectangle
         along the diagonal.
    15.  A black A of 20 pixels from (4, 12) with ETO_OPAQUE and ETO_CLIPPED,
         turned 30 degrees.
    16.  The same with ETO_CLIPPED alone.
    17.  The same with ETO_OPAQUE alone, in OPAQUE background mode: the run's
         yellow cell and the rectangle overlap.
    """
    point = points(R.POLYLINE, (0, 0), (0, 0))
    for width, rows in (
        (3, ((1, 2e37, 0, 1), (1, 3e37, 0, 1), (1, 0, 2e37, 1), (1, 0, 3e37, 1))),
        (5, ((1, 0, 2e37, 1), (1, 0, 3e37, 1))),
    ):
        for row in rows:
            yield under((*row, 8, 8), [pen(0x10000, width), fixed.SelectObject(1), point])
    line = points(R.POLYLINE, (2, 40), (14, 40))
    yield under((1, 0, 0, 0.1, 0, 0.5), [pen(0x10000, 4), fixed.SelectObject(1), line])
    yield under((1, 0.02, 0, 0.1, 0, 0.5), [pen(0x10000, 4), fixed.SelectObject(1), line])
    yield under((1, 0.02, 0, 0.1, 0, 0.5), [fixed.CreatePen(1, 0, 4, 0, RED), fixed.SelectObject(1), line])
    box = (3, 3, 13, 13)
    for transform in (
        turned(30),
        turned(45),
        (1, 0, 0.5, 1, -4, 0),
        turned(30, 8.3, 8.6),
        (0, 1.5, -1.5, 0, 20, -4),
        (1, 1, 1, 1.0000001, -6, -6),
    ):
        yield under(transform, [fixed.SetBkMode(1), *opaque_box(box)])
    for options, background in ((6, 1), (4, 1), (2, 2)):
        yield under(turned(30), [*face_font(-20), fixed.SetBkMode(background), *opaque_box(box, options, "A")])


def raster_page_probe_cases():
    """Raster text under scales toward float32's least, and a vector face on pages that stretch an axis.

    Tiles, in order:

    0-11. "AB" in the raster test face, 11 units tall, at (0, 0) in OPAQUE
         background mode (yellow), under the scale s (s, 0, 0, s, 4, 10) for s
         of 1e-2, 1e-5, 4e-6, 1e-8, 2e-9, 1e-12, 1e-20, 1e-30, 1e-37, 4e-38,
         2e-38 and 1e-38. In 16.16, 1e-5 rounds to a unit and 4e-6 to none.
    12-13. "A(" and Hebrew alef in the bidi raster face, right to left, under s
         of 1e-20 and 1e-38.
    14-19. An A in the vector test face, 12 units tall, at (0, 0) in OPAQUE
         background mode, in GM_COMPATIBLE, on an MM_ANISOTROPIC page whose
         window extent is (1, -1) and viewport extent (N, 1), the viewport
         origin at (2, 8), for N of 1, 64, 1024, 8192, 16384 and 32767.
    20-25. The same with window extent (-1, 1) and viewport extent (1, N), the
         viewport origin at (12, 2).
    26-27. Unreflected: window extent (1, 1) and viewport extent (32767, 1),
         origin (2, 8); then viewport extent (1, 32767), origin (12, 2).
    """
    raster, bidi = "Pillow WMF Raster", "Pillow WMF Bidi Raster"
    for scale in (1e-2, 1e-5, 4e-6, 1e-8, 2e-9, 1e-12, 1e-20, 1e-30, 1e-37, 4e-38, 2e-38, 1e-38):
        yield under((scale, 0, 0, scale, 4, 10), face_text("AB", 0, 0, 11, raster, options=0))
    for scale in (1e-20, 1e-38):
        run = face_text("A(א", 0, 0, 14, bidi, charset=177, options=0x80)
        yield under((scale, 0, 0, scale, 10, 10), run)
    several = "Pillow WMF Several"
    pages = [((1, -1), (n, 1), (2, 8)) for n in (1, 64, 1024, 8192, 16384, 32767)]
    pages += [((-1, 1), (1, n), (12, 2)) for n in (1, 64, 1024, 8192, 16384, 32767)]
    pages += [((1, 1), (32767, 1), (2, 8)), ((1, 1), (1, 32767), (12, 2))]
    for window, viewport, origin in pages:
        page = [
            fixed.SetMapMode(8),
            fixed.SetWindowExtEx(*window),
            fixed.SetViewportExtEx(*viewport),
            fixed.SetViewportOrgEx(*origin),
        ]
        yield [*page, *face_text("A", 0, 0, 12, several, mode=1, options=0), fixed.SetMapMode(1)]


def reflected_scale_probe_cases():
    """Compatible text records whose font scales and page reflect, in a vector and a TrueType face.

    Tiles, in order:

    0-15.  An A in the vector test face, 10 units tall, at (0, 0) in OPAQUE
           background mode (yellow), from an EXTTEXTOUTW record in
           GM_COMPATIBLE on an MM_ANISOTROPIC page with viewport extent (1, 1)
           and origin (8, 8): the window extent (1, 1), (1, -1), (-1, 1) and
           (-1, -1), each with font scales (1, 1), (1, -1), (-1, 1) and (-1, -1).
    16-31. The same in the TrueType test face, its em 8 units.
    """
    for face, height in (("Pillow WMF Several", 10), ("Pillow WMF Test", -8)):
        for window in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            for scales in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                page = [
                    fixed.SetMapMode(8),
                    fixed.SetWindowExtEx(*window),
                    fixed.SetViewportExtEx(1, 1),
                    fixed.SetViewportOrgEx(8, 8),
                ]
                run = face_text("A", 0, 0, height, face, mode=1, options=0, scales=scales)
                yield [*page, *run, fixed.SetMapMode(1)]


# The singular text sheet's transform, whose glyph base and side cross by about 3e-8.
SINGULAR = (1, 0.999, 1, 0.9990001, 4, 4)


def turned_text_probe_cases():
    """Runs along escapements under nearly singular transforms, a collapsed glyph, and turned fonts of tiny ems.

    Tiles, in order:

    0-9.  An A in the test face, 12 units tall, at (0, 0), transparent, under
          (1, 0.999, 1, 0.9990001, 4, 4) along escapements of 0, 150, 300, 450,
          600, 750, 900, 1350, 1800 and 2700, its orientation 0.
    10.   The same along escapement 900 with orientation 900.
    11-16. As tiles 0-9 under (1, 1, 1, 1.0000001, 4, 4), along escapements of
          0, 300, 600, 900, 1800 and 2700.
    17-22. An A in the Arabic marks face, 12 units tall, at (0, 0), transparent,
          under (1, 0.999, 1, 0.9990001, dx, dy) for (dx, dy) of (4, 4), (4.25,
          4), (4.5, 4), (4, 4.25), (4, 4.5) and (4.5, 4.5).
    23-24. The same at (4, 4), 10 and 16 units tall.
    25-40. Opaque boxes of a turned A, as ``threshold_cases`` draws them:
          escapement and orientation 900, height -40 under (1, 0, 0, s), so
          that the em asked for is 0.042, 0.05, 0.055, 0.057, 0.059, 0.065,
          0.08 and 0.1 pixels tall, 2.75 to 6.55 16.16 units on the 1000 unit
          em; the width makes the turned glyph base 28 units, then 14. Below
          0.057 pixels the same font asked for without its width rounds to
          no bitmap, and GDI draws none of the stretched one either.
    41-42. The em of 0.05 pixels and the base of 28 units, along escapement 900
          with orientation 0, then along escapement 0 with orientation 900.
    """
    test = "Pillow WMF Test"
    for escapement in (0, 150, 300, 450, 600, 750, 900, 1350, 1800, 2700):
        yield under(SINGULAR, face_text("A", 0, 0, -12, test, escapement=escapement, options=0, background=1))
    yield under(SINGULAR, face_text("A", 0, 0, -12, test, escapement=900, orientation=900, options=0, background=1))
    for escapement in (0, 300, 600, 900, 1800, 2700):
        yield under(NEAR, face_text("A", 0, 0, -12, test, escapement=escapement, options=0, background=1))
    marks = "Pillow WMF Arabic Marks"
    for dx, dy in ((4, 4), (4.25, 4), (4.5, 4), (4, 4.25), (4, 4.5), (4.5, 4.5)):
        yield under((*SINGULAR[:4], dx, dy), face_text("A", 0, 0, 12, marks, options=0, background=1))
    for height in (10, 16):
        yield under(SINGULAR, face_text("A", 0, 0, height, marks, options=0, background=1))

    def boxed(transform, width, escapement, orientation):
        return oriented_text(transform, -40, width, escapement, orientation, opaque=True, clipped=True, at=(4, 60))

    for base in (28, 14):
        for pixels in (0.042, 0.05, 0.055, 0.057, 0.059, 0.065, 0.08, 0.1):
            scale = pixels / 40
            yield boxed((1.0, 0.0, 0.0, scale, 0.0, 0.0), round(base * 463 / (65536 * scale)), 900, 900)
    scale = 0.05 / 40
    for escapement, orientation in ((900, 0), (0, 900)):
        yield boxed((1.0, 0.0, 0.0, scale, 0.0, 0.0), round(28 * 463 / (65536 * scale)), escapement, orientation)


def cases():
    yield "emf-extreme-transform-realize-fine", sheet(16, fine_threshold_cases())
    yield "emf-extreme-transform-realize-bases", sheet(16, base_threshold_cases())
    yield "emf-extreme-transform-realize-thresholds", sheet(16, threshold_cases())
    yield "emf-extreme-transform-narrow-glyphs", sheet(16, narrow_glyph_cases())
    yield "emf-extreme-transform-turned-axes", sheet(16, turned_axis_cases())
    yield "emf-extreme-transform-range", sheet(16, range_cases())
    yield "emf-extreme-transform-dashes", sheet(16, chain(dash_cases(), inset_cases()))
    yield "emf-extreme-transform-budgets", sheet(32, budget_cases())
    yield "emf-extreme-transform-singular-text", sheet(16, singular_text_cases())
    yield "emf-extreme-transform-pens-opaque", sheet(16, pen_opaque_probe_cases())
    yield "emf-extreme-transform-raster-pages", sheet(16, raster_page_probe_cases())
    yield "emf-extreme-transform-turned-runs", sheet(16, turned_text_probe_cases())
    yield "emf-extreme-transform-reflected-scales", sheet(16, reflected_scale_probe_cases())
    yield "emf-extreme-transforms", sheet(16, transform_cases())
    yield "emf-extreme-values", sheet(16, value_cases())
    yield "emf-extreme-fonts", sheet(16, font_cases())
    yield "emf-extreme-fonts-turned", sheet(32, slanted_font_cases())
    yield "emf-extreme-reflected", sheet(32, reflected_cases())
