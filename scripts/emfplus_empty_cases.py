"""Drawings of nothing or hardly anything for probe-windows-emfplus-dual.py, which records them without a frame.

GDI then finds the frame from what was drawn. A few have a frame of their own, without a size or reversed.
"""

import ctypes
from functools import partial

from emfplus_adjustment_cases import gdi_call
from emfplus_dual_cases import BLACK, CASES, GLASS, PIXEL, RED, floats

MARKS = "\u200f", "\u200e", "\u200b", "\u200f\u200b", " ", "\t", "."
NO_FRAME = None, PIXEL
FRAMES = {}  # The frame and its unit, by the name of the drawing.


def case(name, draw, frame=NO_FRAME):
    CASES[name], FRAMES[name] = draw, frame


def font(gp, size=20.0):
    return gp.make("CreateFont", gp.make("CreateFontFamilyFromName", "Liberation Sans", None), size, 0, PIXEL)


def glyphs(gp, g, text, options=1, clip=None, size=20.0):
    if clip:
        gp("SetClipRect", g, *clip, 0)
    characters = (ctypes.c_uint16 * len(text))(*map(ord, text))
    places = floats([value for number in range(len(text)) for value in (20.0 + 9 * number, 40.0)])
    gp("DrawDriverString", g, characters, len(text), font(gp, size), gp.solid(BLACK), places, options, None)


def string(gp, g, text, clip=None):
    if clip:
        gp("SetClipRect", g, *clip, 0)
    gp("DrawString", g, text, -1, font(gp), floats((20.0, 20.0, 0.0, 0.0)), None, gp.solid(BLACK))


def fill(gp, g, box, clip=None, smooth=0, color=RED, call="FillRectangle", before=None):
    if before:
        before(gp, g)
    gp("SetSmoothingMode", g, smooth)
    if clip:
        gp("SetClipRect", g, *clip, 0)
    gp(call, g, gp.solid(color), *box)


def line(gp, g, *points):
    gp("DrawLines", g, gp.pen(BLACK, 1.0), floats(points), len(points) // 2)


def lent(gp, g, *box, before=None):
    """What the program draws with GDI."""
    if before:
        before(gp, g)
    dc = gp.make("GetDC", g)
    if box:
        gdi_call("Rectangle", ctypes.c_int, dc, *box)
    gp("ReleaseDC", g, dc)


AWAY, NOWHERE = (200.0, 200.0, 10.0, 10.0), (0.0, 0.0, 0.0, 0.0)
SQUARE = 10.0, 10.0, 20.0, 20.0

case("empty-nothing", lambda gp, g: None)
case("empty-clear", lambda gp, g: gp("GraphicsClear", g, RED))
for number, text in enumerate(MARKS):
    case(f"empty-glyphs-{number}", partial(glyphs, text=text))
    case(f"empty-string-{number}", partial(string, text=text))
case("empty-glyphs-realized", partial(glyphs, text="\u200f\u200b", options=5))
case("empty-glyphs-away", partial(glyphs, text="\u200f", clip=AWAY))
case("empty-glyphs-tiny", partial(glyphs, text=".", size=0.05))
case("empty-string-away", partial(string, text="Hog", clip=AWAY))
case("empty-beside", partial(fill, box=(50.0, 50.0, 5.0, 5.0), before=partial(glyphs, text="\u200f")))
for name, box in {
    "thin": (10.0, 10.0, 0.0, 9.0),
    "small": (10.1, 10.1, 0.1, 0.1),
    "small-middle": (10.45, 10.45, 0.1, 0.1),
    "small-flat": (10.1, 10.1, 9.0, 0.1),
    "negative": (30.0, 30.0, -9.0, -9.0),
}.items():
    case(f"empty-rectangle-{name}", partial(fill, box=box))
    case(f"empty-ellipse-{name}", partial(fill, box=box, call="FillEllipse"))
case("empty-smooth-small", partial(fill, box=(10.1, 10.1, 0.1, 0.1), smooth=4))
case("empty-glass-small", partial(fill, box=(10.1, 10.1, 0.1, 0.1), color=GLASS))
case("empty-unseen", partial(fill, box=SQUARE, color=0x00FF0000))
case("empty-away", partial(fill, box=SQUARE, clip=AWAY))
case("empty-nowhere", partial(fill, box=SQUARE, clip=NOWHERE))
case("empty-line", lambda gp, g: line(gp, g, 10.0, 10.0, 10.0, 10.0))
case("empty-line-short", lambda gp, g: line(gp, g, 10.1, 10.1, 10.2, 10.1))
case("empty-lent", lent)
case("empty-lent-point", lambda gp, g: lent(gp, g, 10, 10, 10, 10))
case("empty-lent-square", lambda gp, g: lent(gp, g, 10, 10, 30, 30))
case("empty-lent-beside", lambda gp, g: lent(gp, g, 50, 50, 60, 60, before=partial(glyphs, text="\u200f")))
for name, frame in {
    "zero": (0.0, 0.0, 0.0, 0.0),
    "flat": (0.0, 0.0, 60.0, 0.0),
    "reversed": (60.0, 60.0, -50.0, -50.0),
    "narrow": (60.0, 0.0, -50.0, 60.0),
}.items():
    case(f"empty-framed-{name}", partial(fill, box=SQUARE), (frame, PIXEL))

CHOSEN = ALONE = tuple(FRAMES)
