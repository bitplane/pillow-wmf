"""Fixtures of GDI records after GetDC as real EMF+ files have them.

Office, LibreOffice and others draw text, mappings and clips in GDI after a
GetDC record. These sheets repeat what the files of the corpus use there, with
the values they use, in cells of their own. Text is in the controlled faces of
``test/fonts`` only.
"""

import struct
from math import cos, pi, sin

from emf_feature_fixtures import region_data
from emfplus_fixtures import picture
from emfplus_gdi_fixtures import COLORREF_GREEN, COLORREF_ORANGE, COLORREF_WHITE, YELLOW, brush, fill, header

from pillow_wmf.emf import bitmaps, fixed, text, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus import Writer

COLORREF_BLUE, COLORREF_RED, COLORREF_PALE = 0xC04000, 0x2020D0, 0xC0F0FF
# Colours whose channels are 0 or 255, which smoothed text in them keeps exactly.
FULL_CYAN, FULL_BLUE, FULL_MAGENTA, FULL_GREEN = 0xFFFF00, 0xFF0000, 0xFF00FF, 0x00FF00
PALETTERGB = 0x02000000  # A COLORREF that GDI+ takes as RGB.
WHITE_BRUSH, BLACK_BRUSH, NULL_PEN, BLACK_PEN = 0x80000000, 0x80000004, 0x80000008, 0x80000007
TA_UPDATECP, TA_BASELINE, TA_RTLREADING = 1, 24, 256
ETO_OPAQUE, ETO_CLIPPED, ETO_GLYPH_INDEX, ETO_NUMERICSLATIN = 2, 4, 16, 0x800
MWT_IDENTITY, MWT_LEFTMULTIPLY, MWT_SET = 1, 2, 4
MM_TEXT, MM_ANISOTROPIC = 1, 8
RGN_AND, RGN_COPY = 1, 5
ALTERNATE, WINDING = 1, 2
BLACKONWHITE, HALFTONE = 1, 4
ICM_OFF = 1
AD_COUNTERCLOCKWISE, AD_CLOCKWISE = 1, 2
PS_GEOMETRIC, PS_JOIN_MITER = 0x10000, 0x2000
SRCAND, SRCPAINT, PATCOPY = 0x8800C6, 0xEE0086, 0xF00021
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
NONANTIALIASED, ANTIALIASED, CLEARTYPE, CLEARTYPE_NATURAL = 3, 4, 5, 6

FACE = "Pillow WMF Test"  # test/fonts/layout.ttf: a space, A and B.
ADVANCES = {" ": 300, "A": 600, "B": 450}  # In units of its em of 1000.
GLYPHS = {" ": 1, "A": 2, "B": 3}
# What GDI records for a GM_COMPATIBLE text record on the fixtures' device in MM_TEXT.
SCALE = 25.0


def font(slot, height=-12, *, weight=400, italic=0, escapement=0, quality=NONANTIALIASED, charset=0, face=FACE):
    """A font as Office records it, with an extension of a LogFontExDv without axes."""
    name = face.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(
        height=height,
        weight=weight,
        italic=italic,
        escapement=escapement,
        orientation=escapement,
        charset=charset,
        out_precision=4,
        quality=quality,
        pitch_and_family=34,
        face_name=name,
    )
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)


def words(x, y, string, *, options=0, rect=(0, 0, -1, -1), em=12, dx=None, compatible=True, scales=None):
    """ExtTextOutW with advances, as GDI records them: whole pixels of the font's em.

    A record of GM_COMPATIBLE has the scales of the page that it was recorded in.
    """
    if options & ETO_GLYPH_INDEX:
        data = struct.pack(f"<{len(string)}H", *(GLYPHS[character] for character in string))
    else:
        data = string.encode("utf-16-le")
    data = data.ljust(len(data) + 3 & ~3, b"\0")
    dx = dx or [(ADVANCES[character] * em + 500) // 1000 for character in string]
    mode, (ex, ey) = (1, scales or (SCALE, SCALE)) if compatible else (2, (0.0, 0.0))
    fields = (0, 0, -1, -1), mode, ex, ey, x, y, len(string), 76, options, rect, 76 + len(data)
    return text.ExtTextOutW(*fields, data + struct.pack(f"<{len(dx)}i", *dx))


def text_sheet(writer):
    """Six rows of four cells of 32 by 21 pixels: alignments, options, fonts, mappings, qualities and clips."""
    # Opaque cells of smoothed text over a picture of EMF+, beside the same over nothing.
    writer.add(fill(YELLOW, (32, 85, 32, 21), (96, 85, 32, 21)))
    # Alignment, with the current position as SetTextAlign and MoveToEx move it.
    writer.get_dc(
        *font(1),
        fixed.SetBkMode(1),
        fixed.SetTextColor(0),
        fixed.SetTextAlign(0),
        words(2, 3, "ABA"),
        fixed.SetTextAlign(TA_BASELINE),
        fixed.SetBkMode(2),
        fixed.SetBkColor(COLORREF_PALE),
        words(34, 15, "ABA"),
        fixed.SetBkMode(1),
        fixed.SetTextAlign(TA_UPDATECP),
        fixed.MoveToEx(66, 3),
        words(0, 0, "A"),
        words(90, 9, "BA"),
        fixed.SetTextAlign(0),
        fixed.MoveToEx(0, 0),
        # Glyph indices read from the right, as a Hebrew font of LibreOffice's records them.
        fixed.SetTextAlign(TA_RTLREADING | TA_BASELINE | TA_UPDATECP),
        fixed.MoveToEx(0, 0),
        fixed.SetTextAlign(TA_RTLREADING | TA_BASELINE),
        words(98, 15, "AB", options=ETO_GLYPH_INDEX),
        fixed.SetTextAlign(0),
    )
    # Clipped and opaque text, which charts and tables have.
    writer.get_dc(
        fixed.SetBkColor(COLORREF_PALE),
        words(2, 24, "ABA", options=ETO_CLIPPED, rect=(4, 26, 14, 34)),
        fixed.SetTextColor(COLORREF_BLUE),
        words(35, 24, "AB", options=ETO_OPAQUE, rect=(33, 23, 62, 41)),
        fixed.SetTextAlign(TA_BASELINE),
        fixed.SetTextColor(0),
        words(66, 36, "BA", options=ETO_OPAQUE, rect=(0, 0, 0, 0)),
        words(98, 36, "ABA", options=ETO_NUMERICSLATIN | ETO_CLIPPED, rect=(96, 30, 120, 40)),
    )
    # Bold, italic and turned fonts.
    writer.get_dc(
        *font(2, weight=700),
        words(2, 57, "AB", dx=[8, 6]),
        *font(3, italic=1),
        words(34, 57, "AB"),
        *font(4, escapement=900, weight=700),
        words(80, 62, "AB", dx=[8, 6]),
        *font(5, escapement=450),
        words(100, 62, "AB"),
        fixed.SetTextAlign(0),
        *(fixed.DeleteObject(slot) for slot in (2, 3, 4)),
    )
    # Office's text in a state of its own: a clip region in pixels and a world transform for each run.
    turn = (6.123234262925839e-17, -1.0, 1.0, 6.123234262925839e-17)  # As Office records a quarter turn.
    for origin, transform, string, region in (
        ((2.4, 78.7), IDENTITY[:4], "ABAB", (0, 66, 18, 84)),
        ((52.6, 82.7), turn, "AB", (40, 66, 60, 80)),
    ):
        moved = (*transform, *origin)
        writer.get_dc(
            fixed.SaveDC(),
            fixed.SetMetaRgn(),
            variable.ExtSelectClipRgn(RGN_COPY, region_data([region])),
            fixed.ModifyWorldTransform(*moved, MWT_LEFTMULTIPLY),
            fixed.SetWorldTransform(*moved),
            fixed.ModifyWorldTransform(*moved, MWT_SET),
            fixed.SetViewportOrgEx(0, 0),
            fixed.SetWindowOrgEx(0, 0),
            *font(6),
            fixed.SetTextAlign(TA_BASELINE),
            fixed.SetBkMode(1),
            fixed.SetTextColor(PALETTERGB | 0x595959),
            words(0, 0, string, compatible=False),
            fixed.RestoreDC(-1),
        )
    # An anisotropic page whose y axis points up, as in LibreOffice's files, with the scales it records.
    writer.get_dc(
        fixed.SetWindowOrgEx(0, 0),
        fixed.SetViewportOrgEx(0, 0),
        fixed.SetMapMode(MM_ANISOTROPIC),
        fixed.SetWindowExtEx(795, 1138),
        fixed.SetWindowExtEx(96, 96),
        fixed.SetViewportExtEx(96, -96),
        fixed.ScaleViewportExtEx(100, 100, 100, 100),
        fixed.SetViewportOrgEx(64, 64),
        fixed.SetBkMode(2),
        fixed.SetBkColor(COLORREF_WHITE),
        *font(7, -10, quality=NONANTIALIASED, charset=1),
        fixed.SetTextColor(0),
        words(2, -2, "AB", em=10, scales=(SCALE, -SCALE)),
        fixed.SetTextAlign(TA_UPDATECP),
        fixed.SetBkMode(1),
        fixed.MoveToEx(16, -2),
        words(0, 0, "BA", em=10, scales=(SCALE, -SCALE)),
        fixed.SetTextAlign(0),
        fixed.SetWindowOrgEx(0, 0),
        fixed.SetMapMode(MM_TEXT),
        fixed.SetViewportOrgEx(0, 0),
    )
    # Colours as palette RGB, with any character set, and scales that differ a little across and down.
    writer.get_dc(
        *font(8, charset=1),
        fixed.SetBkMode(2),
        fixed.SetBkColor(PALETTERGB | COLORREF_PALE),
        fixed.SetTextColor(PALETTERGB | COLORREF_RED),
        words(98, 66, "AB"),
        fixed.SetBkMode(1),
        words(110, 66, "BA", scales=(4.235, 4.227)),
    )
    # The qualities that real files ask for. Gray text is not smoothed at this size. The edges of
    # smoothed glyphs only need to look right, so those have the colour of their background, and
    # their opaque cells, which ClearType widens, show where they are. Smoothing keeps a channel
    # unchanged only if it is 0 or 255.
    writer.get_dc(
        *font(9, quality=ANTIALIASED),
        fixed.SetTextColor(0),
        words(2, 89, "ABA"),
        fixed.SetBkMode(2),
        fixed.SetBkColor(FULL_CYAN),
        fixed.SetTextColor(FULL_CYAN),
        *font(10, quality=CLEARTYPE),
        words(34, 89, "ABA"),
        fixed.SetBkColor(FULL_BLUE),
        fixed.SetTextColor(FULL_BLUE),
        *font(11, quality=0),
        words(66, 89, "ABA"),
        fixed.SetBkColor(FULL_MAGENTA),
        fixed.SetTextColor(FULL_MAGENTA),
        *font(12, quality=CLEARTYPE_NATURAL, weight=700),
        words(98, 89, "ABA", dx=[8, 6, 8]),
        fixed.SetBkMode(1),
    )
    # Excel's cells: a clip for each, with text that reaches beyond it, and runs spaced out.
    writer.get_dc(
        fixed.SaveDC(),
        fixed.IntersectClipRect(1, 107, 21, 126),
        fixed.SetBkMode(1),
        fixed.SelectObject(1),
        fixed.SetTextColor(COLORREF_BLUE),
        words(4, 110, "ABAB"),
        fixed.RestoreDC(-1),
        fixed.SaveDC(),
        fixed.IntersectClipRect(34, 108, 62, 126),
        fixed.SetTextAlign(TA_BASELINE),
        fixed.SetBkMode(2),
        fixed.SetBkColor(COLORREF_PALE),
        fixed.SelectObject(1),
        words(30, 122, "BAB", options=ETO_OPAQUE, rect=(32, 112, 60, 125)),
        fixed.RestoreDC(-1),
        *font(13, quality=0, escapement=900, weight=700),
        fixed.SetTextAlign(TA_BASELINE),
        fixed.SetBkMode(2),
        fixed.SetBkColor(FULL_GREEN),
        fixed.SetTextColor(FULL_GREEN),
        words(80, 126, "AB", dx=[8, 6]),
        fixed.SetBkMode(1),
        fixed.SetTextAlign(0),
        fixed.SelectObject(8),
        words(98, 110, "A B", dx=[11, 5, 7]),
    )


def dib32(width, height):
    """A bitmap with opacity rising across and colours premultiplied, as AlphaBlend takes it, bottom row first."""
    rows = []
    for y in reversed(range(height)):
        row = b""
        for x in range(width):
            alpha = x * 255 // (width - 1)
            red, green, blue = 40 + y * 6, 200 - y * 4, 230
            row += bytes((blue * alpha // 255, green * alpha // 255, red * alpha // 255, alpha))
        rows.append(row)
    return header(width, height, 32), b"".join(rows)


def dib24(width, height, color=None):
    """A bitmap of one colour, or of colours that change across and down."""
    rows = []
    for y in reversed(range(height)):
        row = b"".join(bytes(color or (x * 20 & 255, 255 - y * 20 & 255, 120)) for x in range(width))
        rows.append(row.ljust((width * 3 + 3) // 4 * 4, b"\0"))
    return header(width, height, 24), b"".join(rows)


def alpha_blend(x, y, source):
    """AlphaBlend at 1:1 with opacity in the pixels, as Office records it."""
    info, bits = source
    width, height = struct.unpack_from("<ii", info, 4)
    offset = 8 + struct.calcsize("<" + bitmaps.AlphaBlend.wire_layout)
    fields = dict.fromkeys(bitmaps.AlphaBlend.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0}
    fields |= dict(zip(bitmaps.BOUNDS, (x, y, x + width - 1, y + height - 1), strict=True))
    fields |= {"x": x, "y": y, "width": width, "height": height, "src_width": width, "src_height": height}
    fields |= {"blend": 0x01FF0000, "background": COLORREF_WHITE, "bitmap_offset": offset, "bitmap_size": len(info)}
    fields |= {"bits_offset": offset + len(info), "bits_size": len(bits)}
    return bitmaps.AlphaBlend(**fields, data=info + bits)


def dib_bits(x, y, width, height, source, rop):
    info, bits = source
    src_width, src_height = struct.unpack_from("<ii", info, 4)
    placement = (x, y, 0, 0, src_width, src_height, 80, len(info), 80 + len(info), len(bits), 0, rop, width, height)
    return bitmaps.StretchDIBits(0, 0, -1, -1, *placement, info + bits)


def points16(*points):
    return variable.Polygon16((0, 0, -1, -1), points)


def star(x, y, radius):
    """A pentagram, whose middle only WINDING fills."""
    corners = [(x + radius * sin(4 * pi * k / 5), y - radius * cos(4 * pi * k / 5)) for k in range(5)]
    return tuple((round(u), round(v)) for u, v in corners)


def drawing_sheet(writer):
    """Sixteen cells of 32 pixels: mappings, transforms, clips, paths, modes and transfers."""
    writer.add(fill(YELLOW, (0, 96, 16, 32)))
    # The state that Office sets first, and leaves saved for the GetDC records that follow.
    writer.get_dc(
        fixed.SaveDC(),
        fixed.RestoreDC(-1),
        fixed.SaveDC(),
        fixed.SaveDC(),
        fixed.SetLayout(0),
        fixed.SetMetaRgn(),
        fixed.SelectObject(WHITE_BRUSH),
        fixed.SelectObject(BLACK_PEN),
        fixed.SetBkColor(COLORREF_WHITE),
        fixed.SetTextColor(0),
        fixed.SetBkMode(2),
        fixed.SetPolyFillMode(ALTERNATE),
        fixed.SetROP2(13),
        fixed.SetStretchBltMode(BLACKONWHITE),
        fixed.SetTextAlign(0),
        fixed.SetBrushOrgEx(0, 0),
        fixed.SetMiterLimit(10),
        fixed.MoveToEx(0, 0),
        fixed.SetWorldTransform(*IDENTITY),
        fixed.ModifyWorldTransform(*IDENTITY, MWT_SET),
        fixed.SetLayout(0),
        fixed.Rectangle(98, 98, 126, 112),
        fixed.MoveToEx(98, 116),
        fixed.LineTo(126, 124),
        # Excel's grid: lines, and PATCOPY of one pixel with the brush, after the stock pen.
        *brush(1, COLORREF_GREEN),
        fixed.SelectObject(BLACK_PEN),
        *(blit(100 + 6 * k, 100, 1, 26, PATCOPY) for k in range(4)),
    )
    # A page whose y axis points up, as in LibreOffice's files, and one in other proportions.
    writer.get_dc(
        *brush(2, COLORREF_BLUE),
        fixed.SetWindowOrgEx(0, 0),
        fixed.SetViewportOrgEx(0, 0),
        fixed.SetMapMode(MM_ANISOTROPIC),
        fixed.SetWindowExtEx(795, 1138),
        fixed.SetWindowExtEx(96, 96),
        fixed.SetViewportExtEx(96, -96),
        fixed.ScaleViewportExtEx(100, 100, 100, 100),
        fixed.SetViewportOrgEx(2, 30),
        points16((0, 0), (27, 0), (20, 12), (6, 26)),
        fixed.SetWindowOrgEx(-4, -2),
        fixed.SetWindowExtEx(40, 40),
        fixed.SetViewportExtEx(30, 20),
        fixed.SetViewportOrgEx(32, 0),
        fixed.Ellipse(0, 0, 36, 24),
        fixed.ScaleViewportExtEx(1, 2, 3, 2),
        points16((4, 26), (36, 26), (20, 34)),
        fixed.SetWindowOrgEx(0, 0),
        fixed.SetMapMode(MM_TEXT),
        fixed.SetViewportOrgEx(0, 0),
    )
    # World transforms: multiplied on the left, and set by ModifyWorldTransform.
    writer.get_dc(
        *brush(3, COLORREF_ORANGE),
        fixed.SetWorldTransform(0.5, 0.0, 0.0, 0.75, 64.0, 0.0),
        fixed.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 8.0, 4.0, MWT_LEFTMULTIPLY),
        points16((0, 0), (44, 0), (36, 20), (0, 30)),
        fixed.SetWorldTransform(2.0, 0.0, 0.0, 2.0, 0.0, 0.0),
        fixed.ModifyWorldTransform(6.123234262925839e-17, -1.0, 1.0, 6.123234262925839e-17, 98.0, 30.0, MWT_SET),
        points16((0, 0), (26, 0), (20, 10), (0, 20)),
        fixed.ModifyWorldTransform(*IDENTITY, MWT_IDENTITY),
    )
    # Clips: Office's region after SetMetaRgn, the meta region, and a rectangle cut out.
    writer.get_dc(
        *brush(4, COLORREF_RED),
        fixed.SaveDC(),
        fixed.SetMetaRgn(),
        variable.ExtSelectClipRgn(RGN_COPY, region_data([(2, 34, 20, 48), (8, 48, 30, 62)])),
        fixed.Ellipse(0, 32, 32, 64),
        fixed.RestoreDC(-1),
        fixed.SelectObject(BLACK_BRUSH),
        fixed.Rectangle(4, 60, 28, 63),
        fixed.SaveDC(),
        fixed.IntersectClipRect(34, 34, 56, 56),
        fixed.SetMetaRgn(),
        variable.ExtSelectClipRgn(RGN_COPY),
        fixed.IntersectClipRect(44, 44, 64, 64),
        fixed.SelectObject(2),
        fixed.Rectangle(32, 32, 64, 64),
        variable.ExtSelectClipRgn(RGN_COPY),
        fixed.SelectObject(3),
        fixed.Ellipse(38, 30, 52, 48),
        fixed.RestoreDC(-1),
        fixed.SaveDC(),
        fixed.IntersectClipRect(66, 34, 94, 62),
        fixed.ExcludeClipRect(72, 40, 84, 50),
        fixed.Rectangle(64, 32, 96, 64),
        fixed.RestoreDC(-1),
        fixed.IntersectClipRect(66, 34, 70, 38),
        variable.ExtSelectClipRgn(RGN_COPY),
        fixed.SelectObject(4),
        fixed.Rectangle(86, 52, 95, 63),
    )
    # Excel's clip to a path in 1/16 of a unit.
    writer.get_dc(
        fixed.SaveDC(),
        fixed.SetICMMode(ICM_OFF),
        variable.ExtSelectClipRgn(RGN_COPY),
        fixed.SaveDC(),
        fixed.BeginPath(),
        fixed.SetPolyFillMode(ALTERNATE),
        fixed.ModifyWorldTransform(0.0625, 0.0, 0.0, 0.0625, 0.0, 0.0, MWT_LEFTMULTIPLY),
        points16((1600, 544), (2016, 1008), (1568, 992)),
        fixed.ModifyWorldTransform(16.0, 0.0, 0.0, 16.0, 0.0, 0.0, MWT_LEFTMULTIPLY),
        fixed.EndPath(),
        fixed.SelectClipPath(RGN_AND),
        fixed.SelectObject(NULL_PEN),
        fixed.SelectObject(2),
        points16((96, 32), (128, 32), (128, 64), (96, 64), (96, 32)),
        fixed.RestoreDC(-1),
        fixed.RestoreDC(-1),
    )
    # A path of curves and lines, filled; arcs in both directions; miters of two limits; both fill modes.
    writer.get_dc(
        fixed.CreatePen(5, 5, 0, 0, COLORREF_WHITE),
        fixed.SelectObject(5),
        fixed.SelectObject(3),
        fixed.BeginPath(),
        fixed.MoveToEx(4, 92),
        variable.PolyBezierTo((0, 0, -1, -1), ((10, 66), (20, 64), (28, 70), (30, 76), (24, 86), (14, 92))),
        variable.PolylineTo((0, 0, -1, -1), ((10, 80), (4, 92))),
        fixed.CloseFigure(),
        fixed.EndPath(),
        fixed.FillPath(0, 0, -1, -1),
        fixed.SelectObject(BLACK_PEN),
        fixed.SelectObject(2),
        fixed.SetArcDirection(AD_CLOCKWISE),
        fixed.Pie(34, 66, 62, 94, 62, 70, 34, 70),
        fixed.SetArcDirection(AD_COUNTERCLOCKWISE),
        fixed.Arc(38, 70, 58, 90, 58, 86, 38, 86),
        bitmaps.ExtCreatePen(6, 0, 0, 0, 0, PS_GEOMETRIC | PS_JOIN_MITER, 4, 0, COLORREF_RED, 0),
        fixed.SelectObject(6),
        fixed.SetMiterLimit(1),
        variable.Polyline((0, 0, -1, -1), ((68, 70), (78, 92), (82, 70))),
        fixed.SetMiterLimit(10),
        variable.Polyline((0, 0, -1, -1), ((84, 70), (88, 80), (94, 72))),
        fixed.SelectObject(BLACK_PEN),
        fixed.SelectObject(4),
        fixed.SetPolyFillMode(ALTERNATE),
        variable.Polygon((0, 0, -1, -1), star(104, 74, 8)),
        fixed.SetPolyFillMode(WINDING),
        variable.Polygon16((0, 0, -1, -1), star(119, 86, 8)),
        fixed.SetPolyFillMode(ALTERNATE),
    )
    # AlphaBlend over the picture and beside it; brush origins; transfers that mask.
    pattern = dib24(8, 8)
    writer.get_dc(
        alpha_blend(2, 98, dib32(28, 28)),
        fixed.CreateBrushIndirect(7, 2, COLORREF_BLUE, 5),
        fixed.SelectObject(7),
        fixed.SelectObject(NULL_PEN),
        fixed.Rectangle(32, 96, 48, 112),
        fixed.SetBrushOrgEx(3, 2),
        fixed.Rectangle(48, 96, 64, 112),
        fixed.SetBrushOrgEx(0, 0),
        bitmaps.CreateDIBPatternBrushPt(
            8, 0, 32, len(pattern[0]), 32 + len(pattern[0]), len(pattern[1]), b"".join(pattern)
        ),
        fixed.SelectObject(8),
        fixed.Rectangle(32, 112, 48, 128),
        fixed.SetBrushOrgEx(5, 3),
        fixed.Rectangle(48, 112, 64, 128),
        fixed.SetBrushOrgEx(0, 0),
        fixed.SelectObject(3),
        fixed.Rectangle(64, 96, 96, 128),
        fixed.SetStretchBltMode(HALFTONE),
        dib_bits(66, 98, 12, 28, dib24(1, 1, (255, 128, 0)), SRCAND),
        fixed.SetStretchBltMode(BLACKONWHITE),
        dib_bits(80, 100, 14, 12, dib24(14, 12), SRCPAINT),
        fixed.SelectObject(BLACK_PEN),
        fixed.SelectObject(WHITE_BRUSH),
        *(fixed.DeleteObject(slot) for slot in range(1, 9)),
    )


def blit(x, y, width, height, rop):
    """A transfer without a source, which the brush fills."""
    fields = (x, y, x + width - 1, y + height - 1, x, y, width, height, rop, 0, 0, *IDENTITY, 0, 0, 0, 0, 0, 0)
    return bitmaps.BitBlt(*fields, b"")


def cases():
    for name, draw in (("text", text_sheet), ("drawing", drawing_sheet)):
        writer = Writer()
        draw(writer)
        yield f"emfplus-get-dc-corpus-{name}", picture(writer)
