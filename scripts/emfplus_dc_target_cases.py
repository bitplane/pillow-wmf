"""Pictures for probe-windows-emfplus-dc-target.py, as (name, EMF bytes).

``cases`` are drawings of which GDI+ might draw some part in another way on a
device context than on its own bitmap. They have smoothed text, so they are not
fixtures. ``FIXTURES`` names those of the committed ones that the probe draws too.
"""

from emfplus_fixtures import DEVICE, FRAME_UNITS_PER_PIXEL, picture
from emfplus_gdi_fixtures import (
    BOUNDS,
    COLORREF_BLUE,
    COLORREF_GREEN,
    COLORREF_ORANGE,
    COLORREF_WHITE,
    YELLOW,
    blit,
    brush,
    fill,
    rgb_dib,
)
from emfplus_text_fixtures import HALF_BLUE, HALF_RED, RED, Sheet
from emfplus_text_probe_cases import HINTS, SANS
from test_font import FAMILY

from pillow_wmf.emf import Metafile, fixed, text, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus import Points, Writer
from pillow_wmf.emfplus import fixed as state
from pillow_wmf.emfplus.brushes import LinearGradientBrush, SolidBrush
from pillow_wmf.emfplus.constants import RegionNodeType, SmoothingMode, UnitType
from pillow_wmf.emfplus.drawing import DrawEllipse, DrawLines, FillEllipse, FillPolygon, FillRects
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.regions import Region, RegionNode

PATCOPY = 0xF00021
QUALITIES = {"default": 0, "none": 3, "gray": 4, "clear-type": 5, "clear-type-natural": 6}
FIXTURES = (
    *(f"emfplus-get-dc-{name}" for name in ("regions", "destination", "pens", "rectangles", "colors", "blits")),
    *(f"emfplus-get-dc-{name}" for name in ("scales", "saved", "text", "scaled", "offset")),
    *("emfplus-plain-emf", "emfplus-dual-differing", "emfplus-coordinates-placement"),
    *("emfplus-coordinates-rotations", "emfplus-shapes-fill-records", "emfplus-shapes-draw-records"),
    *("emfplus-shapes-caps", "emfplus-shapes-hairlines", "emfplus-antialias-fill-records"),
    *("emfplus-antialias-draw-records", "emfplus-antialias-rectangles", "emfplus-clipping-region-fills"),
    *("emfplus-clipping-smooth-shapes", "emfplus-brushes-hatches", "emfplus-brushes-linear-wraps"),
    *("emfplus-brushes-path-gradients", "emfplus-brushes-textures", "emfplus-images-filters"),
    *("emfplus-images-formats", "emfplus-images-compositing", "emfplus-images-metafiles"),
    *("emfplus-effects-blurs", "emfplus-compositing-copies", "emfplus-compositing-gamma"),
    *("emfplus-compositing-translucent", "emfplus-compositing-text", "emfplus-clipping-clears"),
    *("emfplus-text-styles", "emfplus-text-matrices"),
)


class Words:
    """GDI text records, with a font slot for each style."""

    def __init__(self):
        self.slot = 10

    def font(self, family, height, quality=0, **fields):
        self.slot += 1
        face = family.encode("utf-16-le").ljust(64, b"\0")
        font = LogFont(height=-height, weight=fields.pop("weight", 400), quality=quality, face_name=face, **fields)
        extension = bytes(256) + (0x08007664).to_bytes(4, "little") + bytes(4)
        return variable.ExtCreateFontIndirectW(self.slot, font, extension), fixed.SelectObject(self.slot)

    @staticmethod
    def line(x, y, string):
        blob = string.encode("utf-16-le")
        blob += bytes(-len(blob) % 4)
        empty = (0, 0, -1, -1)
        return text.ExtTextOutW(empty, 2, 1.0, 1.0, x, y, len(string), 76, 0, empty, 0, blob)


def text_records(quality):
    """Text without a background, small and large, in three colours and two fonts, and one line with a background."""
    words = Words()
    return (
        fixed.SetBkMode(1),
        fixed.SetTextColor(0),
        *words.font(SANS, 11, quality),
        words.line(4, 2, "Hamburg 123"),
        words.line(68, 2, "Hamburg 123"),
        *words.font(SANS, 16, quality),
        fixed.SetTextColor(COLORREF_WHITE),
        words.line(4, 18, "White on"),
        words.line(68, 18, "White on"),
        fixed.SetTextColor(COLORREF_BLUE),
        words.line(4, 38, "Blue text"),
        words.line(68, 38, "Blue text"),
        *words.font(FAMILY, 24, quality),
        fixed.SetTextColor(COLORREF_ORANGE),
        words.line(4, 58, "ABBA"),
        words.line(68, 58, "ABBA"),
        *words.font(SANS, 14, quality, escapement=200, orientation=200),
        words.line(8, 108, "turned"),
        words.line(70, 108, "turned"),
        *words.font(SANS, 13, quality, weight=700),
        fixed.SetBkMode(2),
        fixed.SetBkColor(0xC0FFFF),
        words.line(40, 108, "Background"),
    )


def ground(writer):
    """White on the left. On the right a dark gradient, whose colours smoothed text has to mix with."""
    gradient = writer.define(0, LinearGradientBrush.create((64, 0, 64, 128), 0xFF103070, 0xFFE0A020))
    writer.add(FillRects(gradient, ((64, 0, 64, 128),)))


def lent_text(quality, *, dual):
    """As most files of office programs: shapes in EMF+, and text of GDI after ``GetDC``."""
    writer = Writer(dual=dual)
    ground(writer)
    writer.get_dc(*text_records(quality))
    # What follows covers the end of the text, if it is there already.
    writer.add(fill(0xFF808080, (96, 112, 24, 8)))
    return picture(writer)


def plain_text(quality):
    """A file without EMF+, whose GDI records all play."""
    edge = 127 * FRAME_UNITS_PER_PIXEL
    records = *brush(1, 0x705030), blit(64, 0, 64, 128, PATCOPY), *text_records(quality)
    return Metafile.build(records, bounds=BOUNDS, frame=(0, 0, edge, edge), device=DEVICE)


def order():
    """GDI may hold back small operations. Each is covered at once by EMF+, or the other way round."""
    writer, words = Writer(), Words()
    writer.get_dc(*words.font(SANS, 14, 4), fixed.SetBkMode(1), *brush(1, COLORREF_BLUE))
    for row in range(4):
        y = 4 + 30 * row
        writer.get_dc(words.line(4, y, "covered"))
        writer.add(fill(YELLOW, (20, y, 20, 20)))
        writer.get_dc(blit(64, y, 24, 20, PATCOPY))
        writer.add(fill(RED, (76, y + 4, 24, 20)))
        writer.get_dc(blit(90, y + 8, 24, 8, PATCOPY))
        writer.add(FillEllipse(HALF_RED, (100, y, 24, 24), color_brush=True))
    # Last of all an operation that nothing follows.
    writer.get_dc(words.line(40, 108, "last"))
    return picture(writer)


def combined():
    """GDI operations that read what is there: XOR, NOT, AND with a bitmap, and pixels of the colour (13, 11, 12)."""
    writer = Writer()
    ground(writer)
    writer.add(fill(YELLOW, (4, 4, 60, 40)), FillEllipse(HALF_BLUE, (20, 20, 80, 80), color_brush=True))
    writer.get_dc(
        *brush(1, COLORREF_GREEN),
        blit(8, 8, 40, 20, 0x550009),  # DSTINVERT
        blit(70, 8, 24, 20, 0x8800C6, rgb_dib(24, 20)),  # SRCAND
        blit(98, 8, 24, 20, 0xEE0086, rgb_dib(24, 20)),  # SRCPAINT
        fixed.SetROP2(7),
        fixed.Ellipse(30, 40, 90, 80),
        fixed.SetROP2(13),
        *brush(2, 0x0C0B0D),
        fixed.Ellipse(40, 90, 110, 120),
    )
    return picture(writer)


def solids(smoothing):
    """Solid shapes of the kinds that GDI+ can hand to GDI: large rectangles on whole and other pixels, and regions."""
    writer = Writer()
    writer.add(state.SetAntiAliasMode(anti_alias=smoothing != SmoothingMode.NONE, mode=smoothing))
    region = Region(
        (
            RegionNode(RegionNodeType.XOR),
            RegionNode(RegionNodeType.RECT, (84.5, 4.25, 30.0, 40.5)),
            RegionNode(RegionNodeType.RECT, (94.0, 20.5, 33.5, 40.0)),
        )
    )
    writer.add(
        fill(0xFF206020, (2, 2, 78, 60)),
        FillRects(0xFFC04000, ((4.5, 66.5, 80.0, 58.0),), color_brush=True),
        FillRects(0x8000A0FF, ((20.25, 10.75, 70.5, 60.5),), color_brush=True),
        state.FillRegion(writer.define(0, SolidBrush(0xFF4000A0)), region=writer.define(1, region)),
        FillPolygon(0xFF0090A0, Points.floats([(70, 70), (126, 70), (126, 126), (70, 126)]), color_brush=True),
        state.SetWorldTransform((0.0, 1.0, -1.0, 0.0, 127.5, 0.5)),
        FillRects(0xFFE0C000, ((72.0, 4.0, 52.0, 81.0),), color_brush=True),
        state.ResetWorldTransform(),
    )
    thin, wide = writer.define(2, Pen(1.0, SolidBrush(0xFF000000))), writer.define(3, Pen(4.5, SolidBrush(HALF_RED)))
    writer.add(
        DrawEllipse((6.0, 6.0, 110.0, 70.0), pen=thin),
        DrawLines(Points.floats([(3.0, 120.0), (60.5, 8.0), (124.0, 121.5)]), pen=wide),
    )
    return picture(writer)


def clipped_solids():
    """Solid fills and GDI text in a clip of several rectangles."""
    writer = Sheet(HINTS["gray"])
    region = Region(
        (
            RegionNode(RegionNodeType.XOR),
            RegionNode(RegionNodeType.RECT, (4.0, 4.0, 90.0, 90.0)),
            RegionNode(RegionNodeType.RECT, (40.0, 40.0, 80.0, 80.0)),
        )
    )
    writer.add(state.SetClipRegion(region=writer.define(60, region), combine=0))
    writer.add(fill(0xFF306090, (0, 0, 128, 128)))
    writer.text("Hamburg", (6, 30), 22.0, family=SANS, color=YELLOW)
    writer.get_dc(*text_records(QUALITIES["gray"]))
    return picture(writer)


def emf_plus_text(hint):
    """EMF+ text over the same ground."""
    writer = Sheet(hint)
    ground(writer)
    for x in (3.3, 67.3):
        for row, (size, color) in enumerate(((9.5, 0xFF000000), (14.0, 0xFFFFFFFF), (17.25, HALF_BLUE), (24.0, RED))):
            writer.text("Hamburg", (x, 16 + 28.4 * row), size, family=SANS, color=color)
    return picture(writer)


def pages():
    """Page units, whose size follows the resolution of the file and not that of the target."""
    writer = Writer()
    writer.add(state.SetPageTransform(1.0, unit=UnitType.POINT), fill(RED, (10, 10, 40, 30)))
    writer.get_dc(*brush(1, COLORREF_BLUE), fixed.Rectangle(20, 60, 100, 110))
    return picture(writer)


def cases():
    for name, quality in QUALITIES.items():
        yield f"gdi-text-{name}", lent_text(quality, dual=True).to_bytes()
    yield "gdi-text-not-dual", lent_text(0, dual=False).to_bytes()
    yield "gdi-text-plain", plain_text(0).to_bytes()
    yield "gdi-text-clipped", clipped_solids().to_bytes()
    yield "gdi-combined", combined().to_bytes()
    yield "gdi-order", order().to_bytes()
    for name, mode in (("aliased", SmoothingMode.NONE), ("smooth", SmoothingMode.ANTI_ALIAS_8X4)):
        yield f"solids-{name}", solids(mode).to_bytes()
    for name, hint in HINTS.items():
        yield f"text-{name}", emf_plus_text(hint).to_bytes()
    yield "page-units", pages().to_bytes()
