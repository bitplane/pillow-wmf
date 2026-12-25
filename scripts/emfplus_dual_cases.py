"""Drawings for probe-windows-emfplus-dual.py, a call or a few of a kind in each."""

import ctypes
import math
import struct
from ctypes import wintypes
from functools import partial
from pathlib import Path

SIGNATURES = {
    "DrawPolygon": "pppi",
    "EnumerateMetafileDestRect": "pppppp",
    "PlayMetafileRecord": "piuup",
    "SetImageAttributesColorKeys": "piiuu",
    "SetImageAttributesGamma": "piif",
    "SetImageAttributesRemapTable": "piiup",
    "StringFormatGetGenericTypographic": "p",
}
WORLD, PIXEL, POINT = 0, 2, 3
RED, GREEN, BLUE, BLACK, WHITE, GLASS = 0xFFFF0000, 0xFF00A000, 0xFF0000FF, 0xFF000000, 0xFFFFFFFF, 0x800000FF
STAR = (64.0, 8.0, 98.0, 112.0, 10.0, 48.0, 118.0, 48.0, 30.0, 112.0)
BEND = (12.0, 20.0, 100.0, 40.0, 30.0, 90.0)
CURVE = (10.5, 60.5, 30.5, 10.5, 60.5, 110.5, 90.5, 20.5)
CASES = {}


def floats(values):
    return (ctypes.c_float * len(values))(*values)


def colors(values):
    return (ctypes.c_uint32 * len(values))(*values)


def case(name, *variants):
    """Add a drawing, or one for each variant of its arguments."""

    def add(draw):
        for number, variant in enumerate(variants or ((),)):
            CASES[f"{name}-{number}" if variants else name] = partial(draw, **dict(variant))
        return draw

    return add


# Brushes and pens


def hatch(gp, style=8, front=RED, back=GREEN):
    return gp.make("CreateHatchBrush", style, front, back)


def linear(gp, first=RED, last=BLUE, line=(0.0, 0.0, 40.0, 0.0), wrap=0):
    return gp.make("CreateLineBrush", floats(line[:2]), floats(line[2:]), first, last, wrap)


def texture(gp, other=WHITE, wrap=0):
    return gp.make("CreateTexture", gp.bitmap(8, 8, lambda x, y: RED if (x ^ y) & 4 else other), wrap)


def radial(gp, middle=GREEN, edge=RED):
    path = gp.make("CreatePath", 0)
    gp("AddPathEllipse", path, 10.0, 10.0, 60.0, 40.0)
    brush = gp.make("CreatePathGradientFromPath", path)
    gp("SetPathGradientCenterColor", brush, middle)
    gp("SetPathGradientSurroundColorsWithCount", brush, colors((edge,)), ctypes.byref(ctypes.c_int(1)))
    return brush


BRUSHES = {
    "hatch": hatch,
    "hatch-glass": partial(hatch, back=GLASS),
    "hatch-clear": partial(hatch, back=0),
    "texture": texture,
    "texture-glass": partial(texture, other=GLASS),
    "linear": linear,
    "linear-upright": partial(linear, line=(0.0, 0.0, 0.0, 40.0)),
    "linear-slanted": partial(linear, line=(0.0, 0.0, 40.0, 30.0)),
    "linear-glass": partial(linear, last=GLASS),
    "radial": radial,
    "radial-glass": partial(radial, edge=GLASS),
}


def turned(gp, g):
    gp("RotateWorldTransform", g, 20.0, 0)


def shapes(gp, g, brush, which):
    if which == "rectangle":
        gp("FillRectangle", g, brush, 10.0, 12.0, 50.0, 30.0)
    elif which == "rectangles":
        gp("FillRectangleI", g, brush, 10, 12, 20, 30)
        gp("FillRectanglesI", g, brush, (ctypes.c_int32 * 8)(10, 50, 20, 30, 40, 60, 20, 30), 2)
    elif which == "fraction":
        gp("FillRectangle", g, brush, 10.5, 12.25, 50.5, 30.5)
    elif which == "ellipse":
        gp("FillEllipse", g, brush, 10.0, 12.0, 50.0, 30.0)
    elif which == "polygon":
        gp("FillPolygon", g, brush, floats(STAR), 5, 0)
    elif which == "region":
        gp("FillRegion", g, brush, gp.make("CreateRegionPath", gp.path(("line", STAR))))
    elif which == "turned":
        turned(gp, g)
        gp("FillRectangle", g, brush, 30.0, 12.0, 50.0, 30.0)
    elif which == "clipped":
        gp("SetClipRect", g, 20.0, 20.0, 30.0, 60.0, 0)
        gp("FillRectangle", g, brush, 10.0, 12.0, 50.0, 30.0)
        gp("SetClipPath", g, gp.path(("line", STAR)), 0)
        gp("FillRectangle", g, brush, 10.0, 12.0, 90.0, 80.0)
    elif which == "outside":
        gp("FillRectangle", g, brush, 100.0, 110.0, 50.0, 30.0)
        gp("FillRectangle", g, brush, 200.0, 210.0, 50.0, 30.0)


for name, make in BRUSHES.items():
    for which in (
        "rectangle",
        "rectangles",
        "fraction",
        "ellipse",
        "polygon",
        "region",
        "turned",
        "clipped",
        "outside",
    ):
        CASES[f"brush-{name}-{which}"] = lambda gp, g, make=make, which=which: shapes(gp, g, make(gp), which)
    CASES[f"pen-{name}"] = lambda gp, g, make=make: gp(
        "DrawLines", g, gp.make("CreatePen2", make(gp), 5.0, WORLD), floats(BEND), 3
    )
for color in (0x00FF0000, WHITE, BLACK, GLASS):
    for which in ("rectangle", "rectangles", "fraction", "ellipse", "region", "turned", "clipped", "outside"):
        CASES[f"solid-{color:08x}-{which}"] = lambda gp, g, color=color, which=which: shapes(
            gp, g, gp.solid(color), which
        )


@case("origin", *({"x": x, "y": y} for x, y in ((3, 5), (-1, 9))))
def origin(gp, g, x, y):
    gp("SetRenderingOrigin", g, x, y)
    gp("FillRectangleI", g, hatch(gp), 10, 12, 50, 30)


@case("brush-scaled")
def scaled_brushes(gp, g):
    gp("ScaleWorldTransform", g, 1.5, 1.5, 0)
    for number, name in enumerate(("hatch", "texture", "linear", "radial")):
        gp("FillRectangleI", g, BRUSHES[name](gp), 10, 5 + 20 * number, 50, 15)


@case("levels")
def levels(gp, g):
    """The pattern of every alpha, which GDI+ also shifts from one drawing to the next."""
    for alpha in range(256):
        gp("FillRectangleI", g, gp.solid(alpha << 24), 10, 10, 20, 20)


@case("shifts", *({"alpha": alpha} for alpha in (1, 2, 4, 32, 64)))
def shifts(gp, g, alpha):
    for _ in range(130):
        gp("FillRectangleI", g, gp.solid(alpha << 24), 10, 10, 20, 20)


def styled(gp, color=BLACK, width=6.0, unit=WORLD, join=0, caps=(0, 0, 0), dash=0, mode=0):
    pen = gp.pen(color, width, unit)
    gp("SetPenLineJoin", pen, join)
    gp("SetPenLineCap197819", pen, *caps)
    gp("SetPenDashStyle", pen, dash)
    gp("SetPenMode", pen, mode)
    return pen


@case(
    "joins",
    *({"join": join, "closed": closed} for closed in (False, True) for join in range(4)),
    {"join": 2, "caps": (2, 2, 0)},
    {"join": 2, "caps": (1, 1, 0)},
    {"join": 0, "caps": (1, 1, 0)},
    {"join": 0, "caps": (2, 2, 0)},
    {"join": 0, "caps": (2, 0, 0)},
    {"join": 0, "caps": (3, 3, 0)},
    {"join": 1, "width": 1.0},
    {"join": 2, "width": 1.0, "caps": (2, 2, 0)},
    {"join": 2, "width": 1.5, "caps": (2, 2, 0)},
    {"dash": 1, "width": 1.0},
    {"dash": 1, "width": 0.0},
    {"dash": 1, "join": 2, "caps": (2, 2, 2)},
    {"mode": 1, "closed": True},
    {"mode": 1, "closed": True, "width": 1.0},
    {"mode": 1, "closed": False},
)
def joins(gp, g, closed=False, **style):
    gp("DrawPolygon" if closed else "DrawLines", g, styled(gp, **style), floats(BEND), 3)


@case(
    "glass-pen",
    {"width": 6.0},
    {"width": 1.0},
    {"width": 0.0},
    {"width": 3.0, "dash": 1},
    {"width": 6.0, "mode": 1},
    {"width": 6.0, "color": 0x00FF0000},
    {"width": 6.0, "join": 2},
)
def glass_pens(gp, g, color=GLASS, **style):
    pen = styled(gp, color, **style)
    gp("DrawLines", g, pen, floats(BEND), 3)
    gp("DrawRectangles", g, pen, floats((60.0, 60.0, 40.0, 30.0)), 1)
    gp("DrawEllipse", g, pen, 50.5, 20.0, 30.0, 20.0)
    gp("DrawBeziers", g, pen, floats(CURVE), 4)


@case("pen-scaled", *({"scale": scale} for scale in ((2.0, 2.0), (2.0, 1.0), (0.1, 0.1), (-1.0, 1.0))))
def scaled_pens(gp, g, scale):
    gp("TranslateWorldTransform", g, 60.0, 0.0, 0)
    gp("ScaleWorldTransform", g, *scale, 0)
    for pen in (gp.pen(), gp.pen(GLASS), gp.pen(RED, 2.0, POINT), gp.pen(RED, 0.3), gp.pen(RED, 1.4), gp.pen(RED, 1.6)):
        gp("DrawLines", g, pen, floats((1.0, 2.0, 20.0, 30.0, 40.0, 10.0)), 3)


# Clearing and clipping


@case(
    "clear",
    *({"color": color} for color in (RED, GLASS, 0, 0x00FF0000, WHITE)),
    {"color": RED, "before": "turned"},
    {"color": RED, "before": "clipped"},
    {"color": GLASS, "before": "clipped"},
    {"color": RED, "before": "star"},
    {"color": RED, "before": "drawn"},
    {"color": GLASS, "before": "drawn"},
)
def clear(gp, g, color, before=None):
    if before == "turned":
        turned(gp, g)
    elif before == "clipped":
        gp("SetClipRect", g, 20.0, 20.0, 30.0, 60.0, 0)
    elif before == "star":
        gp("SetClipPath", g, gp.path(("line", STAR)), 0)
    elif before == "drawn":
        gp("FillRectangleI", g, gp.solid(GREEN), 30, 30, 50, 50)
    gp("GraphicsClear", g, color)
    gp("FillRectangleI", g, gp.solid(BLUE), 10, 10, 20, 20)


@case(
    "clip",
    {"rect": (20.4, 20.6, 30.3, 30.2)},
    {"rect": (200.0, 200.0, 10.0, 10.0)},
    {"rect": (20.0, 20.0, 0.0, 10.0)},
    {"rect": (-50.0, -50.0, 100.0, 100.0)},
    {"rect": (50.0, 50.0, 1000.0, 1000.0)},
    {"rect": (20.0, 20.0, 10.0, 10.0), "mode": 4},
    {"rect": (20.0, 20.0, 60.0, 60.0), "smooth": 4},
    {"star": 0},
    {"star": 4},
    {"star": 0, "smooth": 4},
    {"star": 0, "turn": True},
    {"rect": (20.0, 20.0, 60.0, 60.0), "turn": True},
)
def clipped(gp, g, rect=None, star=None, mode=0, smooth=0, turn=False):
    """Several drawings, small and big ones, of two colours, one of them transparent."""
    gp("SetSmoothingMode", g, smooth)
    if turn:
        turned(gp, g)
    if rect:
        gp("SetClipRect", g, *rect, mode)
    else:
        gp("SetClipPath", g, gp.path(("line", STAR)), star)
    gp("FillRectangleI", g, gp.solid(RED), 10, 10, 20, 20)
    gp("FillRectangleI", g, gp.solid(GLASS), 0, 0, 128, 128)
    gp("DrawLines", g, gp.pen(BLUE, 1.0), floats(BEND), 3)
    gp("FillEllipse", g, gp.solid(GREEN), -20.0, 30.0, 200.0, 60.0)


@case("far")
def far(gp, g):
    """Where sixteenths of a pixel no longer fit, and where whole pixels don't."""
    for x in (2046.0, 2050.0, 40000.0):
        gp("FillRectangle", g, gp.solid(RED), 0.0, 0.0, x, 5.0)
        gp("FillRectangle", g, gp.solid(GLASS), 0.0, 10.0, x, 5.0)
        gp("FillEllipse", g, gp.solid(RED), 0.0, 0.0, x, 50.0)
        gp("DrawLines", g, gp.pen(), floats((0.0, 0.0, x, 10.0)), 2)
        gp("DrawLines", g, gp.pen(GLASS), floats((0.0, 0.0, x, 10.0)), 2)


# Clips of one path


def path_of(gp, *parts, winding=False):
    """A path of the calls that add to one, without the path in their arguments."""
    path = gp.make("CreatePath", int(winding))
    for call, *values in parts:
        points = [(floats(value), len(value) // 2) if isinstance(value, tuple) else (value,) for value in values]
        gp(call, path, *(part for value in points for part in value))
    return path


OVAL = "AddPathEllipse", 20.0, 25.5, 80.0, 60.25
SMALL_OVAL = "AddPathEllipse", 50.0, 40.0, 70.0, 70.0
WAVES = "AddPathBeziers", (10.5, 60.5, 30.5, 10.5, 60.5, 110.5, 90.5, 20.5, 110.5, 70.5, 100.5, 100.5, 20.5, 100.5)
FIVE = "AddPathLine2", STAR
CORNER = "AddPathLine2", (15.0, 10.0, 100.0, 20.0, 90.0, 70.0)
NEW, CLOSE = ("StartPathFigure",), ("ClosePathFigure",)


@case(
    "path-clip",
    {"parts": [OVAL]},
    {"parts": [OVAL], "winding": True},
    {"parts": [FIVE], "winding": True},
    {"parts": [FIVE, CLOSE], "winding": True},
    {"parts": [OVAL, SMALL_OVAL]},
    {"parts": [OVAL, SMALL_OVAL], "winding": True},
    {"parts": [WAVES]},
    {"parts": [WAVES, CLOSE]},
    {"parts": [CORNER, WAVES]},
    {"parts": [WAVES, CORNER, CLOSE]},
    {"parts": [CORNER, NEW, WAVES, CLOSE, NEW, FIVE]},
    {"parts": [CORNER, NEW, FIVE], "winding": True},
    {"parts": [("AddPathLine2", (10.0, 10.0, 90.0, 80.0))]},
    {"parts": [("AddPathLine2", (10.0, 10.0, 90.0, 80.0)), NEW, OVAL]},
    {"parts": [("AddPathRectangle", 20.0, 25.5, 60.0, 50.0)]},
    {"parts": [("AddPathRectangle", 20.0, 25.5, 60.0, 50.0)], "winding": True},
    {"parts": [("AddPathRectangle", 20.0, 25.0, 60.0, 50.0), SMALL_OVAL]},
    {"parts": []},
    {"parts": [("AddPathEllipse", 200.0, 200.0, 50.0, 50.0)]},
    {"parts": [("AddPathEllipse", 40.0, 40.0, 0.5, 0.5)]},
    {"parts": [("AddPathEllipse", -3000.0, -2000.0, 3100.0, 2100.0)]},
    {"parts": [("AddPathEllipse", -90000.0, -90000.0, 90100.0, 90100.0)]},
    {"parts": [OVAL], "before": [("SetSmoothingMode", 4)]},
    {"parts": [OVAL], "before": [("SetPixelOffsetMode", 4)]},
    {"parts": [OVAL], "before": [("RotateWorldTransform", 20.0, 0)]},
    {"parts": [FIVE], "winding": True, "before": [("RotateWorldTransform", 20.0, 0)]},
    {"parts": [OVAL], "before": [("ScaleWorldTransform", 1.3, 0.7, 0)]},
    {"parts": [OVAL], "before": [("ScaleWorldTransform", 1.3, 0.7, 0)], "after": [("ResetWorldTransform",)]},
    {"parts": [("AddPathEllipse", 20.0, 15.5, 50.0, 40.25)], "before": [("SetPageUnit", POINT)]},
    {"parts": [OVAL], "after": [("TranslateClip", 5.5, 7.25)]},
    {"parts": [OVAL], "after": [("RotateWorldTransform", 20.0, 0), ("TranslateClip", 5.5, 7.25)]},
    {"parts": [FIVE], "winding": True, "after": [("TranslateClip", 5.5, 7.25), ("TranslateClip", -3.3, 1.1)]},
    {"parts": [OVAL], "mode": 1},
    {"parts": [OVAL], "mode": 2},
    {"parts": [OVAL], "mode": 4},
    {"parts": [OVAL], "mode": 5},
    {"parts": [OVAL], "mode": 1, "before": [("SetClipRect", 30.0, 30.0, 60.0, 40.0, 0)]},
    {"parts": [OVAL], "after": [("SetClipRect", 30.0, 30.0, 60.0, 40.0, 1)]},
    {"parts": [OVAL], "after": [("SetClipRect", -1e7, -1e7, 2e7, 2e7, 1)]},
)
def clipped_to_path(gp, g, parts, winding=False, mode=0, before=(), after=()):
    for call, *values in before:
        gp(call, g, *values)
    gp("SetClipPath", g, path_of(gp, *parts, winding=winding), mode)
    for call, *values in after:
        gp(call, g, *values)
    gp("FillRectangleI", g, gp.solid(RED), 45, 40, 20, 20)
    gp("FillRectangleI", g, gp.solid(GREEN), 10, 10, 20, 20)
    gp("FillRectangleI", g, gp.solid(GLASS), 0, 0, 128, 128)
    gp("DrawLines", g, gp.pen(BLUE, 1.0), floats(BEND), 3)
    gp("DrawLines", g, gp.pen(GLASS, 5.0), floats(BEND), 3)
    gp("FillEllipse", g, gp.solid(GREEN), -20.0, 30.0, 200.0, 60.0)
    gp("FillEllipse", g, hatch(gp), 30.0, 30.0, 30.0, 60.0)
    gp("FillRectangleI", g, linear(gp), 30, 30, 30, 60)
    gp("FillRegion", g, gp.solid(BLUE), gp.make("CreateRegionPath", gp.path(("line", STAR))))
    gp("DrawImagePointsRect", g, grid(gp), floats((40, 40, 60, 40, 40, 64)), 3, 0, 0, 10, 12, PIXEL, None, None, None)
    gp("GraphicsClear", g, RED)


# Pens and regions that are rare


@case(
    "pen",
    *(
        {"mode": 1, "width": width, "color": color, **more}
        for color in (BLACK, GLASS)
        for width in (1.0, 5.0)
        for more in ({"dash": 1}, {"dash": 1, "caps": (0, 0, 2)}, {"compound": (0.0, 0.4, 0.6, 1.0)}, {"join": 2})
    ),
    {"mode": 1, "width": 6.0, "dash": 1, "compound": (0.0, 0.4, 0.6, 1.0)},
    {"mode": 1, "width": 6.0, "dash": 1, "before": [("RotateWorldTransform", 20.0, 0)]},
    {"mode": 1, "width": 6.0, "dash": 1, "caps": (2, 2, 0)},
    {"mode": 1, "width": 60.0, "dash": 1},
    {"mode": 1, "width": 60.0},
    {"mode": 1, "width": 6.0, "style": "hatch"},
    {"mode": 1, "width": 6.0, "dash": 1, "style": "hatch"},
    {"mode": 1, "width": 6.0, "dash": 1, "style": "linear"},
    {"width": 6.0, "transform": (1.0, 0.0, 0.0, 0.3, 0.0, 0.0)},
    {"width": 6.0, "transform": (1.0, 0.5, 0.0, 0.3, 0.0, 0.0), "color": GLASS},
    {"width": 6.0, "transform": (1.0, 0.0, 0.0, 0.001, 0.0, 0.0)},
    {"width": 6.0, "dash": 1, "before": [("ScaleWorldTransform", 1.0, 0.0001, 0)]},
    {"width": 6.0, "before": [("ScaleWorldTransform", 1.0, 0.0001, 0)]},
    {"width": 6.0, "color": GLASS, "before": [("ScaleWorldTransform", 1.0, 0.0001, 0)]},
    {"width": 6.0, "compound": (0.0, 0.3, 0.6, 1.0)},
    {"width": 6.0, "dash": 1, "color": GLASS, "before": [("SetClipRect", 500.0, 500.0, 10.0, 10.0, 0)]},
    {"width": 2.0, "dash": 3, "before": [("TranslateWorldTransform", 500.0, 0.0, 0)]},
    {"width": 6.0, "caps": (0x14, 0x12, 0)},
    {"width": 6.0, "caps": (0x14, 0x12, 0), "color": GLASS},
)
def rare_pens(gp, g, color=BLACK, compound=None, transform=None, style=None, before=(), **rest):
    for call, *values in before:
        gp(call, g, *values)
    pen = styled(gp, color, **rest)
    if style:
        pen = gp.make("CreatePen2", BRUSHES[style](gp), rest["width"], WORLD)
        gp("SetPenMode", pen, rest.get("mode", 0))
        gp("SetPenDashStyle", pen, rest.get("dash", 0))
    if compound:
        gp("SetPenCompoundArray", pen, floats(compound), len(compound))
    if transform:
        gp("SetPenTransform", pen, gp.matrix(*transform))
    gp("DrawPolygon", g, pen, floats(BEND), 3)
    gp("DrawRectangles", g, pen, floats((60.0, 60.0, 40.5, 30.0, 20.0, 70.0, 8.0, 40.0)), 2)
    gp("DrawEllipse", g, pen, 50.5, 20.0, 30.0, 20.0)
    gp("DrawPath", g, pen, path_of(gp, FIVE, NEW, ("AddPathEllipse", 70.0, 90.0, 20.0, 20.0), WAVES))
    gp("DrawLines", g, pen, floats(BEND), 3)


@case("points", *({"width": width, "color": color} for color in (BLACK, GLASS) for width in (1.0, 6.0)))
def points(gp, g, color, width):
    """Lines without a length."""
    for number, (caps, dash) in enumerate(
        (((0, 0, 0), 0), ((1, 1, 0), 0), ((2, 2, 0), 0), ((0x14, 0x14, 0), 0), ((0, 0, 0), 1), ((2, 2, 2), 1))
    ):
        pen, x = styled(gp, color, width, caps=caps, dash=dash), 10.0 + 18 * number
        gp("DrawLines", g, pen, floats((x, 10.0, x, 10.0)), 2)
        gp("DrawLines", g, pen, floats((x, 25.0, x, 25.0, x, 25.0)), 3)
        gp("DrawBeziers", g, pen, floats((x, 40.0) * 4), 4)
        gp("DrawPath", g, pen, path_of(gp, ("AddPathLine2", (x, 55.0, x, 55.0)), CLOSE))
        gp("DrawPath", g, pen, path_of(gp, ("AddPathLine2", (x, 70.0, x, 70.0)), CLOSE, NEW, CORNER))
        gp("DrawEllipse", g, pen, x, 85.0, 0.001, 10.0)


def region_of(gp, parts):
    region = gp.make("CreateRegion")
    for call, *values in parts:
        if call == "path":
            gp("CombineRegionPath", region, path_of(gp, *values[0]), values[1])
        else:
            gp(call, region, floats(values[0]), values[1])
    return region


BOX, FAR = (20.0, 25.5, 40.0, 30.0), (300.0, 300.0, 40.0, 30.0)


@case(
    "area",
    {"parts": []},
    {"parts": [("CombineRegionRect", (0.0, 0.0, 0.0, 0.0), 0)]},
    {"parts": [("CombineRegionRect", BOX, 0), ("CombineRegionRect", FAR, 1)]},
    {"parts": [("CombineRegionRect", BOX, 0), ("CombineRegionRect", BOX, 4)]},
    {"parts": [("CombineRegionRect", FAR, 0)]},
    {"parts": [("CombineRegionRect", FAR, 0), ("CombineRegionRect", (400.0, 10.0, 5.0, 5.0), 2)]},
    {"parts": [("CombineRegionRect", (-50.0, -50.0, 90.0, 80.0), 0)]},
    {"parts": [("CombineRegionRect", (-50.0, -50.0, 90.0, 80.0), 0), ("CombineRegionRect", (0.0, 0.0, 9.0, 9.0), 4)]},
    {"parts": [("CombineRegionRect", BOX, 0)], "before": [("RotateWorldTransform", 20.0, 0)]},
    {"parts": [("path", [OVAL], 0)]},
    {"parts": [("path", [("AddPathEllipse", 40.0, 40.0, 0.2, 0.2)], 0)]},
    {"parts": [("CombineRegionRect", BOX, 4)]},
    {"parts": [("CombineRegionRect", BOX, 4)], "before": [("SetClipRect", 10.0, 10.0, 40.0, 40.0, 0)]},
    {"parts": [], "before": [("SetClipRect", 10.0, 10.0, 40.0, 40.0, 0)]},
    {"parts": [("CombineRegionRect", BOX, 0)], "before": [("SetClipRect", 500.0, 10.0, 40.0, 40.0, 0)]},
    {"parts": [("CombineRegionRect", (0.0, 0.0, 0.0, 0.0), 0)], "before": [("SetClipRect", 5.0, 10.0, 40.0, 40.0, 0)]},
)
def areas(gp, g, parts, before=()):
    for call, *values in before:
        gp(call, g, *values)
    region = region_of(gp, parts)
    for brush in (gp.solid(RED), gp.solid(GLASS), hatch(gp), linear(gp), texture(gp)):
        gp("FillRegion", g, brush, region)
    gp("FillRectangleI", g, gp.solid(BLUE), 100, 100, 10, 10)


@case(
    "program",
    *({"kinds": kinds, "delete": delete} for kinds in ("pen", "brush", "both") for delete in (False, True)),
    {"kinds": "both", "delete": True, "saved": True},
)
def program(gp, g, kinds, delete, saved=False):
    """A program that leaves its pen and brush selected, or deletes them while they are."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    word, handle = ctypes.c_int, ctypes.c_void_p

    def call(name, result, *arguments):
        function = getattr(gdi, name)
        function.restype, function.argtypes = result, [kind for kind, _ in arguments]
        return function(*(value for _, value in arguments))

    gp("FillRectangleI", g, gp.solid(RED), 4, 4, 60, 60)
    dc = gp.make("GetDC", g)
    if saved:
        call("SaveDC", word, (handle, dc))
    objects = []
    if kinds != "brush":
        objects.append(call("CreatePen", handle, (word, 0), (word, 3), (wintypes.DWORD, 0xFF)))
    if kinds != "pen":
        objects.append(call("CreateSolidBrush", handle, (wintypes.DWORD, 0xFF00)))
    for item in objects:
        call("SelectObject", handle, (handle, dc), (handle, item))
    call("Rectangle", word, (handle, dc), (word, 20), (word, 20), (word, 80), (word, 80))
    if delete:
        for item in objects:
            call("DeleteObject", word, (handle, item))
    call("Rectangle", word, (handle, dc), (word, 50), (word, 50), (word, 90), (word, 90))
    if saved:
        call("RestoreDC", word, (handle, dc), (word, -1))
    gp("ReleaseDC", g, dc)
    gp("FillRectangleI", g, gp.solid(GLASS), 60, 60, 60, 60)
    gp("FillEllipse", g, gp.solid(GREEN), 30.0, 30.0, 30.0, 60.0)
    gp("DrawLines", g, gp.pen(), floats(BEND), 3)
    dc = gp.make("GetDC", g)
    call("Rectangle", word, (handle, dc), (word, 70), (word, 10), (word, 110), (word, 40))
    gp("ReleaseDC", g, dc)
    gp("FillRectangleI", g, gp.solid(BLUE), 90, 90, 10, 10)


# What a program can leave behind on the device context, by the functions of GDI that do so
LEFT = {
    "map": (("SetMapMode", 7),),
    "map-8": (("SetMapMode", 8), ("SetWindowExtEx", 128, 128, None), ("SetViewportExtEx", 64, 64, None)),
    "map-8-far": (
        ("SetMapMode", 8),
        ("SetWindowExtEx", 128, 128, None),
        ("SetWindowOrgEx", 20, 10, None),
        ("SetViewportExtEx", 64, 64, None),
        ("SetViewportOrgEx", 10, 20, None),
    ),
    "map-2": (("SetMapMode", 2),),
    "window": (("SetWindowOrgEx", 20, 10, None),),
    "viewport": (("SetViewportOrgEx", 20, 10, None),),
    "extents": (("SetWindowExtEx", 128, 128, None), ("SetViewportExtEx", 64, 64, None)),
    "clip": (("IntersectClipRect", 10, 10, 70, 70),),
    "clip-out": (("ExcludeClipRect", 10, 10, 70, 70),),
    "clip-none": (("IntersectClipRect", 10, 10, 70, 70), ("SelectClipRgn", None)),
    "clip-meta": (("IntersectClipRect", 10, 10, 70, 70), ("SetMetaRgn",)),
    "clip-map": (("IntersectClipRect", 10, 10, 70, 70), ("SetMapMode", 7), ("SetWindowOrgEx", 20, 10, None)),
    "rop": (("SetROP2", 7),),
    "modes": (("SetBkMode", 1), ("SetBkColor", 0xFF), ("SetTextColor", 0xFF00), ("SetStretchBltMode", 3)),
    "filling": (("SetPolyFillMode", 2),),
    "text": (("SetTextAlign", 24), ("SetTextCharacterExtra", 3), ("SetTextJustification", 5, 1)),
    "miter": (("SetMiterLimit", ctypes.c_float(3.0), None),),
    "origin": (("SetBrushOrgEx", 3, 5, None),),
    "arcs": (("SetArcDirection", 2),),
    "layout": (("SetLayout", 1),),
    "advanced": (("SetGraphicsMode", 2),),
    "world": (("SetGraphicsMode", 2), ("SetWorldTransform", floats((0.5, 0.0, 0.0, 0.5, 10.0, 20.0)))),
    "saved": (("SaveDC",), ("SetMapMode", 7), ("SetWindowOrgEx", 20, 10, None), ("SetROP2", 7)),
    "path": (("BeginPath",),),
    "all": (
        ("SetROP2", 7),
        ("SetPolyFillMode", 2),
        ("SetBkMode", 1),
        ("SetLayout", 1),
        ("SetGraphicsMode", 2),
        ("SetWorldTransform", floats((0.5, 0.0, 0.0, 0.5, 10.0, 20.0))),
        ("SetMapMode", 7),
        ("SetWindowOrgEx", 20, 10, None),
        ("SetViewportOrgEx", 5, 3, None),
        ("IntersectClipRect", 10, 10, 70, 70),
    ),
    "adjusted": (
        ("SetColorAdjustment", struct.pack("<2H4H2H4h", 24, 0, 0, 10000, 10000, 10000, 0, 10000, 60, -50, 0, 0)),
    ),
}


@case("left", *({"what": what} for what in LEFT))
def left_behind(gp, g, what):
    """Drawings after a program that has changed the device context, and once more after it has only used it."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)

    def used(calls):
        dc = gp.make("GetDC", g)
        for name, *arguments in (*calls, ("Rectangle", 20, 20, 60, 50)):
            getattr(gdi, name)(ctypes.c_void_p(getattr(dc, "value", dc)), *arguments)
        gp("ReleaseDC", g, dc)

    gp("FillRectangleI", g, gp.solid(RED), 4, 4, 60, 60)
    used(LEFT[what])
    gp("FillRectangleI", g, gp.solid(BLUE), 60, 60, 60, 60)
    gp("DrawLines", g, gp.pen(), floats(BEND), 3)
    used(())
    gp("FillRectangleI", g, hatch(gp), 70, 4, 50, 50)
    gp("FillEllipse", g, gp.solid(GLASS), 30.0, 30.0, 60.0, 60.0)
    placed(gp, g, picture(gp, "1"), (4.0, 90.0, 40.0, 30.0))
    gp("FillRectangleI", g, gp.solid(WHITE), 80, 80, 30, 10)


@case(
    "pen-across",
    *(
        {"matrix": matrix, "width": width, "caps": caps}
        for matrix, width in (
            ((0.0001, 0.0, 0.0, 0.0001), 30000.0),
            ((3.0, 0.0, 0.0, 1.0), 2.0),
            ((1.0, 0.0, 0.0, 3.0), 2.0),
            ((2.0, 1.0, 0.5, 1.5), 2.0),
        )
        for caps in ((0, 0, 0), (1, 1, 0))
    ),
    *({"matrix": (1.0, 0.0, 0.0, 1.0), "width": 0.0, "caps": (cap, cap, 0), "join": 2} for cap in (0, 1, 2)),
)
def pens_across(gp, g, matrix, width, caps, join=0):
    """Lines and the areas of dashed ones under a transform that is tiny, or that stretches one way."""
    gp("MultiplyWorldTransform", g, gp.make("CreateMatrix2", *matrix, 0.0, 0.0), 0)
    size = 1 / math.hypot(*matrix[:2])
    bend = floats([value * size for value in BEND])
    gp("DrawLines", g, styled(gp, RED, width, join=join, caps=caps), bend, 3)
    gp("DrawLines", g, styled(gp, BLUE, width, join=join, caps=caps, dash=1), bend, 3)


# The pictures of the compatibility tests, a record at a time


def replayed(gp, g, sheet):
    size = 128.0, 128.0
    image = gp.make("LoadImageFromFile", str(sheet))

    @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p)
    def play(kind, flags, length, data, _):
        refusal = gp.attempt("PlayMetafileRecord", image, kind, flags, length, data)
        if refusal != "Ok":
            print(f"{sheet.name}: {kind & 0xFFFF:#x} {refusal}")
        return 1

    try:
        gp("EnumerateMetafileDestRect", g, image, floats((0.0, 0.0, *size)), play, None, None)
    finally:
        gp("DisposeImage", image)


# Text

TEXT = "Dual files, AVo."


@case(
    "text",
    {},
    {"size": 9.5, "unit": POINT},
    {"size": 30.25},
    {"size": 7.0},
    {"style": 1},
    {"style": 2},
    {"style": 4},
    {"style": 8},
    {"color": GLASS},
    {"color": 0x00FF0000},
    {"color": WHITE},
    *({"hint": hint} for hint in range(1, 6)),
    {"scale": (2.0, 2.0)},
    {"scale": (1.5, 1.0)},
    {"scale": (-1.0, 1.0)},
    {"turn": 30.0},
    {"turn": 90.0},
    {"align": 1},
    {"align": 2},
    {"flags": 2},
    {"flags": 1},
    {"flags": 0x1000},
    {"box": (8.0, 20.0, 50.0, 60.0)},
    {"box": (8.0, 20.0, 40.0, 14.0)},
    {"box": (8.0, 20.0, 50.0, 20.0), "hint": 3},
    {"clip": (20.0, 20.0, 20.0, 10.0)},
    {"brush": "hatch"},
    {"brush": "linear"},
    {"brush": "texture"},
    {"string": "a\tb\u00e9\u20acz"},
    {"string": "two\nlines"},
    {"string": "&Keys &a", "flags": 0},
    {"at": (8.3, 20.7, 0.0, 0.0)},
    {"at": (8.3, 20.7, 0.0, 0.0), "hint": 4},
    {"smooth": 4},
    {"family": "Pillow WMF Kerning"},
    {"typographic": True},
    {"size": 300.0},
)
def string(
    gp,
    g,
    size=14.0,
    unit=PIXEL,
    style=0,
    color=BLACK,
    hint=None,
    scale=None,
    turn=None,
    align=0,
    flags=None,
    box=None,
    clip=None,
    brush=None,
    string=TEXT,
    at=(8.0, 20.0, 0.0, 0.0),
    smooth=0,
    family="Liberation Sans",
    typographic=False,
):
    gp("SetSmoothingMode", g, smooth)
    if hint is not None:
        gp("SetTextRenderingHint", g, hint)
    if turn or scale:
        gp("TranslateWorldTransform", g, 40.0, 10.0, 0)
    if turn:
        gp("RotateWorldTransform", g, turn, 0)
    if scale:
        gp("ScaleWorldTransform", g, *scale, 0)
    if clip:
        gp("SetClipRect", g, *clip, 0)
    font = gp.make("CreateFont", gp.make("CreateFontFamilyFromName", family, None), size, style, unit)
    layout = None
    if flags is not None or align:
        layout = gp.make("CreateStringFormat", flags or 0, 0)
        gp("SetStringFormatAlign", layout, align)
    if typographic:
        layout = gp.make("StringFormatGetGenericTypographic")
    ink = BRUSHES[brush](gp) if brush else gp.solid(color)
    gp("DrawString", g, string, -1, font, floats(box or at), layout, ink)


SHAPED = {
    "Pillow WMF Devanagari": "\u0915\u0915\u094d\u0924\u093f\u0915",
    "Pillow WMF Arabic": "\u0628\u0647\u0644\u0627 A",
    "Pillow WMF Hebrew": "\u05d0(\u05d1\u05d2)B",
    "Pillow WMF Kerning": "Affi ff",
    "Pillow WMF Upright": "\u3042A\u4e00\u30fc",
}
case(
    "text-shaped",
    *(
        {"family": family, "string": string, "size": 20.0, **more}
        for family, string in SHAPED.items()
        for more in (
            {},
            {"turn": 30.0},
            {"turn": 90.0},
            {"scale": (-1.0, 1.0)},
            {"scale": (1.0, -1.0)},
            {"scale": (-1.0, 1.0), "turn": 30.0},
            {"flags": 2},
            {"flags": 3},
            {"flags": 1},
            {"flags": 2, "turn": 30.0},
            {"flags": 2, "turn": 90.0},
            {"flags": 2, "scale": (-1.0, 1.0)},
            {"flags": 2, "scale": (1.0, -1.0)},
            {"flags": 1, "scale": (-1.0, 1.0)},
            {"hint": 4},
        )
    ),
)(string)


@case(
    "glyphs",
    {"options": 1},
    {"options": 5},
    {"options": 9},
    {"options": 0},
    {"options": 1, "steps": ((10.0, 40.0), (20.5, 40.0), (31.2, 40.0), (39.7, 40.0), (52.0, 40.0))},
    {"options": 1, "steps": ((10.0, 40.0), (20.0, 42.0), (30.0, 44.0), (40.0, 46.0), (50.0, 46.0))},
    {"options": 1, "steps": ((50.0, 40.0), (40.0, 40.0), (30.0, 40.0), (35.0, 40.0), (35.0, 40.0))},
    {"options": 1, "matrix": (1.0, 0.0, 0.0, 2.0, 0.0, 0.0)},
    {"options": 1, "matrix": (0.8, 0.6, -0.6, 0.8, 0.0, 0.0)},
    {"options": 1, "color": GLASS},
    {"options": 1, "hint": 3},
    {"options": 1, "hint": 4},
    {"options": 1, "turn": True},
    {"options": 3},
)
def glyphs(gp, g, options, steps=None, matrix=None, color=BLACK, hint=0, turn=False):
    gp("SetTextRenderingHint", g, hint)
    if turn:
        turned(gp, g)
    font = gp.make("CreateFont", gp.make("CreateFontFamilyFromName", "Liberation Sans", None), 14.0, 0, PIXEL)
    steps = steps or tuple((20.0 + 11 * number, 40.0) for number in range(5))
    characters = (ctypes.c_uint16 * 5)(*map(ord, "Drive"))
    places = floats([value for step in steps for value in step])
    shape = gp.matrix(*matrix) if matrix else None
    gp("DrawDriverString", g, characters, 5, font, gp.solid(color), places, options, shape)


@case("text-many")
def texts(gp, g):
    """Which fonts are kept from one text to the next."""
    family = gp.make("CreateFontFamilyFromName", "Liberation Sans", None)
    first, second = (gp.make("CreateFont", family, size, 0, PIXEL) for size in (12.0, 18.0))
    for number, (font, color) in enumerate(
        ((first, BLACK), (first, BLACK), (second, BLACK), (first, RED), (first, BLACK))
    ):
        gp(
            "DrawString",
            g,
            f"no. {number}",
            -1,
            font,
            floats((5.0, 5.0 + 20 * number, 0.0, 0.0)),
            None,
            gp.solid(color),
        )
        if number == 3:
            gp("FillRectangleI", g, gp.solid(GREEN), 60, 60, 10, 10)


# Images

FORMATS = {
    "1": (0x30101, lambda x, y: x >> 1 & 1),
    "4": (0x30402, lambda x, y: x ^ y),
    "8": (0x30803, lambda x, y: x * 16 + y),
    "555": (0x21005, lambda x, y: x << 11 | y << 1),
    "565": (0x21006, lambda x, y: x << 12 | y << 2),
    "24": (0x21808, lambda x, y: x << 20 | y << 12 | 128),
    "32": (0x22009, lambda x, y: x << 20 | y << 12 | 128),
    "argb": (0x26200A, lambda x, y: 0xFF000000 | x << 20 | y << 12 | 128),
    "glass": (0x26200A, lambda x, y: (x * 17) << 24 | 0xFF00),
    "holes": (0x26200A, lambda x, y: (0 if (x ^ y) & 4 else 0xFF000000) | x << 20 | 0x80),
    "pargb": (0xE200B, lambda x, y: 0xFF000000 | x << 20 | y << 12 | 128),
    "two": (0x26200A, lambda x, y: RED if x & 2 else BLUE),
    "few": (0x26200A, lambda x, y: 0xFF000000 | (x & 6) << 20 | y & 4),
    "many": (0x26200A, lambda x, y: 0xFF000000 | x << 19 | y << 12 | (x * y) & 255),
}


def picture(gp, kind, width=16, height=16):
    code, pixel = FORMATS[kind]
    bits = code >> 8 & 255
    stride = (width * bits + 31) // 32 * 4
    rows = []
    for y in range(height):
        row = 0
        if bits >= 8:
            for x in reversed(range(width)):
                row = row << bits | pixel(x, y)
            rows.append(row.to_bytes(stride, "little"))
        else:
            for x in range(width):
                row = row << bits | pixel(x, y)
            rows.append((row << stride * 8 - width * bits).to_bytes(stride, "big"))
    data = b"".join(rows)
    buffer = gp.keep(ctypes.create_string_buffer(data, len(data)))
    image = gp.make("CreateBitmapFromScan0", width, height, stride, code, buffer)
    if bits <= 8:
        palette = [0xFF000000 | index * (0xFFFFFF // ((1 << bits) - 1)) for index in range(1 << bits)]
        gp("SetImagePalette", image, colors((0, len(palette), *palette)))
    return image


def placed(gp, g, image, target, source=(0.0, 0.0, 16.0, 16.0), attributes=None):
    gp("DrawImageRectRect", g, image, *target, *source, PIXEL, attributes, None, None)


@case(
    "image",
    *({"kind": kind} for kind in FORMATS),
    *({"kind": kind, "target": (10.0, 12.0, 40.0, 30.0)} for kind in FORMATS),
    *({"kind": "many", "target": (10.0, 12.0, 40.0, 30.0), "interpolation": mode} for mode in range(1, 8)),
    {"kind": "many", "target": (10.0, 12.0, 8.0, 7.0)},
    {"kind": "many", "target": (10.0, 12.0, 8.0, 7.0), "interpolation": 5},
    {"kind": "many", "target": (10.5, 12.25, 16.0, 16.0)},
    {"kind": "many", "target": (10.0, 12.0, 40.5, 30.7)},
    {"kind": "many", "target": (60.0, 12.0, -40.0, 30.0)},
    {"kind": "many", "target": (10.0, 60.0, 40.0, -30.0)},
    {"kind": "many", "source": (4.0, 2.0, 16.0, 16.0)},
    {"kind": "many", "source": (4.0, 2.0, 8.0, 8.0)},
    {"kind": "many", "source": (-0.5, -0.5, 16.0, 16.0), "target": (10.0, 12.0, 40.0, 30.0)},
    {"kind": "many", "target": (-5.0, 12.0, 16.0, 16.0)},
    {"kind": "many", "target": (200.0, 12.0, 16.0, 16.0)},
    {"kind": "many", "target": (100.0, 100.0, 60.0, 60.0)},
    {"kind": "many", "turn": True},
    {"kind": "glass", "turn": True},
    {"kind": "many", "clip": (15.0, 15.0, 5.0, 5.0)},
    {"kind": "glass", "clip": (15.0, 15.0, 5.0, 5.0)},
    {"kind": "many", "target": (10.0, 12.0, 40.0, 30.0), "clip": (15.0, 15.0, 5.0, 5.0)},
    {"kind": "many", "key": True},
    {"kind": "24", "scale": 2.0},
    {"kind": "24", "scale": 6.0},
)
def image(
    gp,
    g,
    kind,
    target=(10.0, 12.0, 16.0, 16.0),
    interpolation=None,
    turn=False,
    clip=None,
    key=False,
    scale=None,
    **more,
):
    if interpolation is not None:
        gp("SetInterpolationMode", g, interpolation)
    if turn:
        turned(gp, g)
        gp("TranslateWorldTransform", g, 20.0, 0.0, 0)
    if scale:
        gp("ScaleWorldTransform", g, scale, scale, 0)
    if clip:
        gp("SetClipRect", g, *clip, 0)
    if key:
        more["attributes"] = gp.make("CreateImageAttributes")
        gp("SetImageAttributesColorKeys", more["attributes"], 0, 1, 0xFF000000, 0xFF404040)
    placed(gp, g, picture(gp, kind), target, **more)


# A picture of the pixel (x, y) in the colour (20 x, 20 y, 64), to see which pixels are drawn where.
def grid(gp, glass=False):
    return gp.bitmap(10, 12, lambda x, y: (25 * x if glass else 255) << 24 | 20 * x << 16 | 20 * y << 8 | 64)


def corners(matrix, width=10.0, height=12.0):
    """The first three corners of a rectangle at the origin."""
    m11, m12, m21, m22, dx, dy = matrix
    return dx, dy, dx + width * m11, dy + width * m12, dx + height * m21, dy + height * m22


def turn(angle, scale=3.0, x=50.0, y=50.0):
    cosine, sine = scale * math.cos(math.radians(angle)), scale * math.sin(math.radians(angle))
    return cosine, sine, -sine, cosine, x, y


OUTSIDE = (-4.0, -5.0, 21.0, 23.0)
TILT = turn(20)
SMALL = turn(20, 1.5, 25.0, 25.0)
CLIP = "SetClipRect", 30.0, 45.0, 40.0, 30.0, 0
OFFSETS = (), [("SetPixelOffsetMode", 2)], [("SetPixelOffsetMode", 4)]


@case(
    "drawn",
    # Turned and skewed
    *({"at": turn(angle, scale)} for scale in (3.0, 1.0, 0.5) for angle in (20, 45, 90, 180, 200, 270, 330)),
    *({"at": at} for at in ((3, 0, 1.5, 3, 30, 30), (3, 1.5, 0, 3, 30, 30), (-3, 0.5, 0.5, 3, 70, 30))),
    *({"at": at} for at in ((3, 1, 3, 1, 30, 30), (0.02, 0, 0, 3, 30, 30), (3, 0.01, 0, 3, 30, 30))),
    *({"at": TILT, "glass": True, "before": [("SetInterpolationMode", mode)]} for mode in range(1, 8)),
    *({"at": TILT, "before": [("SetPixelOffsetMode", mode)]} for mode in (2, 4)),
    {"at": TILT, "glass": True, "before": [("SetCompositingMode", 1)]},
    {"at": TILT, "before": [("SetSmoothingMode", 4)]},
    {"at": turn(90), "before": [("SetInterpolationMode", 5)]},
    {"at": turn(90, 3.0, 50.4, 50.7)},
    {"before": [("TranslateWorldTransform", 50.0, 50.0, 0), ("RotateWorldTransform", 30.0, 0)]},
    {"before": [("SetPageUnit", POINT), ("RotateWorldTransform", 30.0, 0), ("TranslateWorldTransform", 40.0, 0.0, 0)]},
    {"at": TILT, "source": (2.0, 3.0, 5.0, 4.0)},
    {"at": TILT, "source": (2.25, 3.5, 5.0, 4.75)},
    {"at": TILT, "source": (-0.5, -0.5, 10.0, 12.0)},
    {"at": TILT, "source": (-3.0, -3.0, 10.0, 12.0)},
    {"at": TILT, "source": (20.0, 20.0, 10.0, 12.0)},
    {"at": TILT, "times": 2},
    {"at": TILT, "times": 2, "before": [("SetClipRect", 30.0, 45.0, 40.0, 30.0, 0)]},
    {"at": TILT, "before": [("SetClipRect", 50.0, 60.0, 5.0, 5.0, 0)]},
    {"at": TILT, "before": [("SetClipRect", 100.0, 100.0, 5.0, 5.0, 0)]},
    {"at": TILT, "ellipse": True},
    {"at": turn(20, 3.0, 5.0, 100.0)},
    {"at": turn(20, 3.0, 300.0, 100.0)},
    # From parts of pixels
    *({"source": (part, part, 8.0, 8.0)} for part in (0.25, 0.49, 0.5, 0.51, 0.75)),
    *({"source": (2.0, 2.0, size, size)} for size in (5.25, 5.5, 5.75, 0.25)),
    {"source": (1.5, 2.0, 5.0, 6.0), "at": (3, 0, 0, 3, 20, 20)},
    {"source": (1.5, 2.0, 5.5, 6.0), "at": (3, 0, 0, 3, 20, 20), "before": [("SetPixelOffsetMode", 4)]},
    {"source": (-0.5, -0.5, 5.0, 6.0), "at": (3, 0, 0, 3, 20, 20)},
    {"source": (1.5, 2.5, 5.0, 6.0), "at": (0.5, 0, 0, 0.5, 20, 20), "glass": True},
    {"source": (0.5, 0.5, 5.0, 6.0), "unit": POINT},
    {"source": (0.5, 0.5, 9.0, 11.0), "at": (3, 0, 0, 3, 20.5, 20.5)},
    {"source": (0.7, 0.7, 20.0, 20.0), "at": (2, 0, 0, 2, 20, 20)},
    # That repeat, and with attributes
    *({"source": OUTSIDE, "wrap": wrap} for wrap in range(5)),
    *({"source": OUTSIDE, "wrap": wrap, "at": (2, 0, 0, 2.5, 20, 20)} for wrap in range(5)),
    *({"source": OUTSIDE, "wrap": wrap, "at": turn(20, 2.0)} for wrap in range(5)),
    {"source": (0.0, 0.0, 14.0, 12.0), "wrap": 0},
    {"source": (12.0, 14.0, 10.0, 12.0), "wrap": 0},
    {"source": (-0.5, -0.5, 14.0, 12.0), "wrap": 0},
    {"source": OUTSIDE, "wrap": 0, "glass": True},
    {"source": OUTSIDE, "wrap": 0, "at": (2, 0, 0, 2, 20, 20), "before": [("SetClipRect", 30.0, 30.0, 9.0, 9.0, 0)]},
    {"source": OUTSIDE, "wrap": 0, "at": (-2, 0, 0, 2, 60, 20), "before": [("SetInterpolationMode", 5)]},
    {"source": OUTSIDE, "wrap": 0, "at": (0.5, 0, 0, 0.5, 60, 20)},
    *({"adjust": name, "at": at} for name in ("gray", "gamma", "key", "remap") for at in ((1, 0, 0, 1, 9, 9), TILT)),
    # With an effect
    *({"effect": name} for name in ("blur", "blur-grown", "sharpen", "contrast", "tint")),
    {"effect": "contrast", "at": TILT},
    {"effect": "blur-grown", "at": TILT},
    {"effect": "contrast", "source": (2.0, 3.0, 5.0, 4.0)},
    {"effect": "blur", "source": (2.0, 3.0, 5.0, 4.0)},
    {"effect": "contrast", "source": (1.5, 2.0, 5.0, 6.0)},
    {"effect": "contrast", "source": OUTSIDE},
    {"effect": "contrast", "adjust": "gray"},
    {"effect": "contrast", "times": 2, "glass": True, "before": [("SetClipRect", 14.0, 14.0, 6.0, 6.0, 0)]},
    # From an area of which only some lies on the image
    *({"source": (0.0, 0.0, float(size), size + 14.0)} for size in range(11, 41)),
    *({"source": (-4.0, -5.0, float(size), size + 15.0), "at": (2, 0, 0, 1.5, 20, 20)} for size in range(15, 31)),
    *({"source": (-size, -size, 21.0, 23.0), "at": (0.7, 0, 0, 1.3, 20, 20)} for size in (1.0, 2.0, 3.0, 5.0, 7.0)),
    *(
        {"source": (-3.0, -4.0, float(size), size + 2.0), "at": (across, 0, 0, down, 90, 90)}
        for size in (16, 17, 19)
        for across, down in ((-2, -1), (-1.5, -2.5), (-0.7, 1.3), (1.3, -0.7))
    ),
    *({"source": OUTSIDE, "at": (2, 0, 0, 2, 20, 20), "before": [("SetInterpolationMode", mode)]} for mode in (5, 7)),
    *({"source": OUTSIDE, "at": (2, 0, 0, 2, 20, 20), "before": [("SetPixelOffsetMode", mode)]} for mode in (2, 4)),
    {"source": (0.0, 0.0, 16.0, 32.0), "at": (-1.5, 0, 0, -1.5, 90, 90)},
    {"source": (3.0, 4.0, 14.0, 9.0), "at": (-2, 0, 0, -2, 90, 90)},
    # Turned, with a world or a page of its own, and a clip that is older than the world or is no single shape
    *({"at": SMALL, "before": [("ScaleWorldTransform", 2.0, 2.0, 0), *mode]} for mode in OFFSETS),
    *({"before": [("RotateWorldTransform", 30.0, 0), *mode]} for mode in OFFSETS),
    *({"at": SMALL, "before": [("SetPageUnit", POINT), *mode]} for mode in OFFSETS),
    *({"at": SMALL, "before": [CLIP, ("ScaleWorldTransform", 2.0, 2.0, 0), *mode]} for mode in OFFSETS),
    *({"at": SMALL, "before": [("ScaleWorldTransform", 2.0, 2.0, 0), CLIP, *mode]} for mode in OFFSETS),
    {"at": SMALL, "before": [CLIP, ("RotateWorldTransform", 10.0, 0)]},
    {"at": SMALL, "before": [("RotateWorldTransform", 10.0, 0), CLIP]},
    {"at": SMALL, "before": [("RotateWorldTransform", 10.0, 0), CLIP, ("ResetWorldTransform",)]},
    {"at": SMALL, "before": [CLIP, ("SetPageUnit", POINT)]},
    {"at": SMALL, "before": [("SetPageUnit", POINT), CLIP]},
    {"at": SMALL, "ellipse": True, "after": [("ScaleWorldTransform", 0.5, 2.0, 0)]},
    {"at": SMALL, "ellipse": True, "after": [("RotateWorldTransform", 10.0, 0)]},
    {"at": SMALL, "ellipse": True, "before": [("RotateWorldTransform", 10.0, 0)]},
    {"at": SMALL, "ellipse": True, "after": [("TranslateClip", 5.0, 7.0)]},
    {"at": TILT, "ellipse": True, "before": [("SetPixelOffsetMode", 4)]},
    *({"at": TILT, "before": [CLIP, ("SetClipRect", 40.0, 40.0, 30.0, 30.0, mode)]} for mode in range(1, 6)),
    {"at": TILT, "before": [("SetClipRect", 40.0, 40.0, 30.0, 30.0, 4)]},
    {"at": TILT, "before": [CLIP, ("SetClipRect", 40.0, 40.0, 30.0, 30.0, 3), ("ScaleWorldTransform", 1.0, 0.5, 0)]},
    {"at": TILT, "ellipse": True, "after": [("SetClipRect", 40.0, 40.0, 30.0, 30.0, 2)]},
    {"at": TILT, "times": 2, "before": [("SetClipRect", 100.0, 100.0, 5.0, 5.0, 0)], "after": [CLIP]},
    {"at": TILT, "wrap": 4, "before": [CLIP]},
)
def drawn(
    gp,
    g,
    at=(1.0, 0.0, 0.0, 1.0, 12.0, 14.0),
    source=(0.0, 0.0, 10.0, 12.0),
    unit=PIXEL,
    glass=False,
    wrap=None,
    adjust=None,
    effect=None,
    before=(),
    ellipse=False,
    after=(),
    times=1,
):
    for call, *values in before:
        gp(call, g, *values)
    if ellipse:
        path = gp.make("CreatePath", 0)
        gp("AddPathEllipse", path, 30.0, 45.0, 40.0, 30.0)
        gp("SetClipPath", g, path, 0)
    for call, *values in after:
        gp(call, g, *values)
    image = grid(gp, glass)
    attributes = None
    if wrap is not None or adjust:
        attributes = gp.make("CreateImageAttributes")
    if wrap is not None:
        gp("SetImageAttributesWrapMode", attributes, wrap, GREEN, 0)
    if adjust:
        ADJUSTMENTS[adjust](gp, attributes)
    for _ in range(times):
        if effect:
            identifier, parameters = EFFECTS[effect]
            matrix = gp.matrix(*at)
            gp("DrawImageFX", g, image, floats(source), matrix, gp.effect(identifier, parameters), attributes, unit)
        else:
            points = floats(corners(at, *source[2:]))
            gp("DrawImagePointsRect", g, image, points, 3, *source, unit, attributes, None, None)


GRAY = (0.3, 0.3, 0.3, 0, 0, 0.6, 0.6, 0.6, 0, 0, 0.1, 0.1, 0.1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)
ADJUSTMENTS = {
    "gray": lambda gp, to: gp("SetImageAttributesColorMatrix", to, 0, 1, floats(GRAY), None, 0),
    "gamma": lambda gp, to: gp("SetImageAttributesGamma", to, 0, 1, 2.0),
    "key": lambda gp, to: gp("SetImageAttributesColorKeys", to, 0, 1, 0xFF000000, 0xFF404040),
    "remap": lambda gp, to: gp("SetImageAttributesRemapTable", to, 0, 1, 1, colors((0xFF3C5040, RED))),
}
BLUR, SHARPEN = "633c80a4-1843-482b-9ef2-be2834c5fdd4", "63cbf3ee-c526-402c-8f71-62c540bf5142"
EFFECTS = {
    "blur": (BLUR, floats((2.0, 0.0))),
    "blur-grown": (BLUR, (ctypes.c_uint32 * 2)(0x40000000, 1)),  # The radius 2, and room for the edges.
    "sharpen": (SHARPEN, floats((2.0, 50.0))),
    "contrast": ("d3a1dbe1-8ec4-4c17-9f4c-ea97ad1c343d", (ctypes.c_int * 2)(40, 20)),
    "tint": ("1077af00-2848-4441-9489-44ad4c2d7a2c", (ctypes.c_int * 2)(30, 50)),
}


# Metafiles, each drawn from a file: those above, and pictures of the compatibility tests
REFERENCES = Path(__file__).resolve().parents[1] / "test/compatibility"
METAFILES = {
    "dual": "emfplus-dual/brush-texture-polygon-dual.emf",
    "only": "emfplus-dual/solid-ff000000-ellipse-only.emf",
    "turned": "emfplus-dual/drawn-0-dual.emf",
    "emf": REFERENCES / "emf/emf-shapes-unit.emf",
    "emf-brushes": REFERENCES / "emf/emf-brushes-unit.emf",
    "emf-dib": REFERENCES / "emf/emf-dib-unit.emf",
    "emf-clips": REFERENCES / "emf/emf-clips-moved-in-unit.emf",
    "wmf": REFERENCES / "wmf/emfplus-wmf-embedded-placeable.wmf",
    "empty": REFERENCES / "wmf/emfplus-placeable-empty.wmf",
}


@case(
    "metafile",
    *({"kind": kind} for kind in METAFILES),
    *({"kind": kind, "at": turn(20, 0.4, 30.0, 20.0)} for kind in ("dual", "only", "emf")),
    *({"kind": kind, "source": (20.0, 10.0, 50.0, 60.0)} for kind in ("only", "emf")),
    *({"kind": kind, "before": [("SetClipRect", 14.0, 14.0, 20.0, 20.0, 0)]} for kind in ("only", "emf")),
    {"kind": "only", "times": 2},
    {"kind": "emf", "before": [("SetSmoothingMode", 4)], "times": 2},
    {"kind": "only", "at": (0.5, 0, 0, 0.5, 300, 300)},
    {"kind": "only", "before": [("SetPageUnit", POINT)]},
)
def metafile(gp, g, kind, at=(0.5, 0.0, 0.0, 0.5, 10.0, 12.0), source=(0.0, 0.0, 128.0, 128.0), before=(), times=1):
    for call, *values in before:
        gp(call, g, *values)
    image = gp.make("LoadImageFromFile", str(METAFILES[kind]))
    points = floats(corners(at, *source[2:]))
    for _ in range(times):
        gp("DrawImagePointsRect", g, image, points, 3, *source, PIXEL, None, None, None)
    gp("FillRectangle", g, gp.solid(RED), 100.0, 100.0, 10.0, 10.0)
    gp("DisposeImage", image)


# Thin pens that show nothing: Windows keeps the pen of some and not of others

UNSEEN = {
    "open": [CORNER],
    "closed": [CORNER, CLOSE],
    "back": [("AddPathLine2", (15.0, 10.0, 100.0, 20.0, 15.0, 10.0))],
    "curve": [WAVES],
    "figures": [CORNER, NEW, OVAL, NEW, FIVE],
    "clipped": [CORNER],
}


@case(
    "unseen",
    *({"kind": kind, "width": width} for kind in UNSEEN for width in (0.0, 1.0)),
    *({"kind": kind, "width": 0.96, "color": 0, "round": True} for kind in UNSEEN),
    *({"kind": kind, "width": 0.96, "color": 0, "round": True, "times": 2} for kind in ("open", "figures")),
    {"kind": "open", "width": 0.96, "color": 0},
    {"kind": "open", "width": 1.0, "color": 0x01FF0000},
)
def unseen(gp, g, kind, width, color=0x00FF0000, round=False, times=1):
    path = path_of(gp, *UNSEEN[kind])
    if kind == "clipped":
        gp("SetClipRect", g, 20.0, 0.0, 20.0, 40.0, 0)
    look = {"join": 2, "caps": (2, 2, 0)} if round else {}
    for shade in (*(color,) * times, BLUE):
        gp("DrawPath", g, styled(gp, shade, width, **look), path)


# Last, as the most likely to stop the probe.
CASES |= {
    f"sheet-{path.stem.removeprefix('emfplus-')}": partial(replayed, sheet=path)
    for path in sorted((Path(__file__).resolve().parents[1] / "test/compatibility/emf").glob("emfplus-*.emf"))
}
