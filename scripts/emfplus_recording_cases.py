"""Further calls for probe-windows-emfplus-recording.py, chosen to tell apart what its recorder may do.

RECORDS are drawn like the scenarios of the probe itself. FRAMES give each its
own frame. BOUNDS draw one thing each, large where fractions of a pixel matter,
and only their headers count.
"""

import ctypes
import struct
from ctypes import wintypes
from functools import reduce
from operator import xor
from pathlib import Path

OUTPUT = Path("emfplus-recording")
WORLD, DISPLAY, PIXEL, POINT, INCH, DOCUMENT, MILLIMETER, GDI_UNIT = range(8)
RED, GREEN, BLUE, BLACK = 0xFFFF0000, 0xFF00A000, 0xFF0000FF, 0xFF000000


def floats(values):
    return (ctypes.c_float * len(values))(*values)


def integers(values):
    return (ctypes.c_int32 * len(values))(*values)


def colors(values):
    return (ctypes.c_uint32 * len(values))(*values)


# The parameters of each function, without the Gdip prefix, as codes of the probe's TYPES.
SIGNATURES_TEXT = """
    BeginContainerI:pppip BitmapSetPixel:piiu BitmapSetResolution:pff DeletePen:p
    DrawArcI:ppiiiiff DrawBezier:ppffffffff DrawBezierI:ppiiiiiiii DrawBeziersI:pppi DrawClosedCurve:pppi
    DrawClosedCurveI:pppi DrawCurve2:pppif DrawCurve3I:pppiiif DrawCurve:pppi DrawCurveI:pppi DrawEllipseI:ppiiii
    DrawImage:ppff DrawImageI:ppii DrawImagePointRect:ppffffffi DrawImagePoints:pppi DrawImagePointsI:pppi
    DrawImageRect:ppffff DrawImageRectI:ppiiii DrawImageRectRectI:ppiiiiiiiiippp DrawLine:ppffff DrawLineI:ppiiii
    DrawPieI:ppiiiiff DrawPolygon:pppi DrawPolygonI:pppi DrawRectangle:ppffff DrawRectangleI:ppiiii
    DrawRectanglesI:pppi FillClosedCurve:pppi FillEllipseI:ppiiii FillPieI:ppiiiiff FillPolygon2:pppi
    FillRectangles:pppi Flush:pi GetPathWorldBounds:pppp MeasureString:pwipppppp SetClipRectI:piiiii
    SetPenWidth:pf SetStringFormatLineAlign:pi TranslateClipI:pii
"""
SIGNATURES = dict(item.split(":") for item in SIGNATURES_TEXT.split())


def hatch(gp, index, background=GREEN):
    return gp.make("CreateHatchBrush", index % 53, 0xFF000000 | index, background)


def object_table(gp, g):
    """Which slot an object takes that is new, used again, changed or gone."""

    def line(pen, y):
        gp("DrawLineI", g, pen, 4, y, 100, y)

    first, second, third = gp.pen(RED), gp.pen(GREEN), gp.pen(BLUE)
    for y, pen in enumerate((first, second, third, first)):
        line(pen, y)
    gp("SetPenWidth", second, 5.0)
    line(second, 10)
    gp("SetPenWidth", second, 5.0)  # The width it has.
    line(second, 11)
    gp("SetPenWidth", second, 3.0)  # Back to what the file has already.
    line(second, 12)
    gp("DeletePen", third)
    line(gp.pen(BLUE), 13)
    line(gp.pen(BLUE), 14)  # Equal to another object.
    path = gp.path(("line", (1.0, 1.0, 9.0, 1.0, 9.0, 9.0)))
    gp("DrawPath", g, first, path)
    gp("AddPathEllipse", path, 1.0, 1.0, 5.0, 5.0)
    gp("DrawPath", g, first, path)
    bitmap = gp.bitmap(4, 4, lambda x, y: RED)
    gp("DrawImageI", g, bitmap, 1, 1)
    gp("DrawImageI", g, bitmap, 2, 1)
    gp("BitmapSetPixel", bitmap, 0, 0, BLUE)
    gp("DrawImageI", g, bitmap, 3, 1)
    gp("DisposeImage", bitmap)
    gp("DrawImageI", g, gp.bitmap(4, 4, lambda x, y: BLUE), 4, 1)
    texture = gp.make("CreateTexture", gp.bitmap(4, 4, lambda x, y: GREEN), 0)
    gp("FillRectangleI", g, texture, 4, 4, 8, 8)
    gp("SetTextureTransform", texture, gp.matrix(2.0, 0.0, 0.0, 2.0, 0.0, 0.0))
    gp("FillRectangleI", g, texture, 4, 4, 8, 8)


def object_overflow(gp, g):
    """More objects than the table has slots, some of them used again on the way."""
    brushes = [hatch(gp, index) for index in range(80)]

    def fill(index):
        gp("FillRectangleI", g, brushes[index], index, 0, 1, 1)

    for index in range(60):
        fill(index)
    fill(0)
    fill(5)
    for index in range(60, 72):
        fill(index)
    for index in (0, 5, 1, 7, 71, 8, 20):
        fill(index)
    for index in range(72, 80):
        fill(index)


def object_pairs(gp, g):
    """Two objects of one drawing where the table is full, and one deleted while it is."""
    pens = [gp.pen(0xFF000000 | index, 2.0) for index in range(40)]
    paths = [gp.path(("line", (index, 0.0, index + 5.0, 0.0, index, 9.0))) for index in range(40)]
    for pen, path in zip(pens, paths, strict=True):
        gp("DrawPath", g, pen, path)
    gp("DrawPath", g, pens[39], paths[0])
    gp("DrawPath", g, pens[8], paths[8])
    gp("SetPenWidth", pens[20], 4.0)
    gp("DrawPath", g, pens[20], paths[20])
    gp("DeletePen", pens[21])
    gp("DrawPath", g, gp.pen(GREEN), paths[21])


def repeated_states(gp, g):
    """Calls that set what is set, or that have no effect."""

    def mark():
        gp("FillRectangleI", g, brush, 0, 0, 1, 1)

    brush = gp.solid(RED)
    for calls in (
        (("ResetWorldTransform",),),
        (("SetWorldTransform", gp.matrix(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)),),
        (("TranslateWorldTransform", 0.0, 0.0, 0),),
        (("ScaleWorldTransform", 1.0, 1.0, 0),),
        (("RotateWorldTransform", 0.0, 0),),
        (("RotateWorldTransform", 360.0, 0),),
        (("MultiplyWorldTransform", gp.matrix(1.0, 0.0, 0.0, 1.0, 0.0, 0.0), 0),),
        (("SetPageUnit", DISPLAY), ("SetPageScale", 1.0)),
        (("SetPageUnit", PIXEL), ("SetPageUnit", PIXEL), ("SetPageScale", 2.0), ("SetPageScale", 2.0)),
        (("SetPageUnit", POINT),),
        (("ResetClip",), ("TranslateClipI", 3, 4), ("SetClipRectI", 1, 2, 3, 4, 0), ("ResetClip",), ("ResetClip",)),
        (("SetRenderingOrigin", 0, 0), ("SetRenderingOrigin", 1, 1), ("SetRenderingOrigin", 1, 1)),
        (("SetSmoothingMode", 4), ("SetSmoothingMode", 4), ("SetTextContrast", 4), ("SetTextContrast", 5)),
        (("SetInterpolationMode", 3), ("SetInterpolationMode", 0), ("SetCompositingMode", 0)),
        (("SetPixelOffsetMode", 2), ("SetPixelOffsetMode", 2), ("SetCompositingQuality", 3)),
        (("Flush", 0), ("Flush", 1)),
    ):
        for name, *arguments in calls:
            gp(name, g, *arguments)
        mark()


def saved_states(gp, g):
    """Saves and containers that are left out of order, or never."""
    source, destination = integers((0, 0, 100, 100)), integers((10, 10, 50, 50))
    outer = gp.number("SaveGraphics", g)
    gp("SetSmoothingMode", g, 4)
    middle = gp.number("SaveGraphics", g)
    gp("SetSmoothingMode", g, 3)
    gp.number("SaveGraphics", g)
    gp("RestoreGraphics", g, outer)
    gp("SetSmoothingMode", g, 4)
    print("restored", gp.attempt("RestoreGraphics", g, middle), gp.attempt("RestoreGraphics", g, outer))
    first = gp.number("SaveGraphics", g)
    container = gp.number("BeginContainerI", g, destination, source, PIXEL)
    print("numbers", outer, middle, first, container)
    gp("SetSmoothingMode", g, 4)
    print("restored as a container", gp.attempt("EndContainer", g, first))
    print("ended as a save", gp.attempt("RestoreGraphics", g, container))
    gp("SetSmoothingMode", g, 4)
    container = gp.number("BeginContainer2", g)
    gp("SetSmoothingMode", g, 4)
    gp("SetInterpolationMode", g, 7)
    gp("SetCompositingMode", g, 1)
    gp("SetTextContrast", g, 7)
    gp("SetRenderingOrigin", g, 7, 7)
    gp("SetPixelOffsetMode", g, 4)
    gp("SetTextRenderingHint", g, 4)
    gp("SetCompositingQuality", g, 2)
    gp("EndContainer", g, container)
    gp("SetTextContrast", g, 7)
    gp("SetRenderingOrigin", g, 7, 7)
    gp.number("SaveGraphics", g)
    gp.number("BeginContainer2", g)
    gp("SetTextContrast", g, 7)
    gp("FillRectangleI", g, gp.solid(RED), 0, 0, 10, 10)


def shape_calls(gp, g):
    """The calls beside those of the other scenarios, and coordinates at the edges of the short forms."""
    pen, brush = gp.pen(), gp.solid(RED)
    points = integers((10, 10, 30, 20, 50, 10, 70, 40))
    exact = floats((10.0, 10.0, 30.5, 20.0, 50.0, 10.0, 70.0, 40.0))
    gp("DrawLine", g, pen, 1.0, 2.0, 3.0, 4.0)
    gp("DrawLine", g, pen, 1.0, 2.0, 3.0, 4.5)
    gp("DrawLineI", g, pen, -32768, 0, 32767, 0)
    gp("DrawLineI", g, pen, -32769, 0, 0, 0)
    gp("DrawLineI", g, pen, 0, 0, 32768, 0)
    gp("DrawLine", g, pen, -0.0, 0.0, 5.0, 5.0)
    gp("DrawLine", g, pen, 1.0000001, 2.0, 3.0, 4.0)
    gp("DrawBezier", g, pen, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0)
    gp("DrawBezierI", g, pen, 1, 2, 3, 4, 5, 6, 7, 8)
    gp("DrawBeziersI", g, pen, points, 4)
    gp("DrawArcI", g, pen, 1, 2, 30, 40, 5.0, 60.0)
    gp("DrawArc", g, pen, 1.0, 2.0, 30.5, 40.0, -725.0, 400.0)
    gp("DrawPieI", g, pen, 1, 2, 30, 40, 5.0, -60.0)
    gp("DrawPie", g, pen, 1.0, 2.0, 30.0, 40.0, 5.0, 400.0)
    gp("DrawRectangle", g, pen, 1.0, 2.0, 3.0, 4.0)
    gp("DrawRectangle", g, pen, 1.0, 2.0, 3.0, 4.5)
    gp("DrawRectangleI", g, pen, 1, 2, 40000, 4)
    gp("DrawRectanglesI", g, pen, integers((1, 2, 3, 4, 5, 6, 7, 8)), 2)
    gp("DrawEllipseI", g, pen, 1, 2, 3, 4)
    gp("DrawEllipse", g, pen, 1.0, 2.0, 3.0, 4.5)
    gp("DrawPolygon", g, pen, exact, 4)
    gp("DrawPolygonI", g, pen, points, 4)
    gp("DrawCurve", g, pen, exact, 4)
    gp("DrawCurveI", g, pen, points, 4)
    gp("DrawCurve2", g, pen, exact, 4, 0.0)
    gp("DrawCurve3I", g, pen, points, 4, 1, 2, 0.25)
    gp("DrawClosedCurve", g, pen, exact, 4)
    gp("DrawClosedCurveI", g, pen, points, 4)
    gp("FillClosedCurve", g, brush, exact, 4)
    gp("FillPolygon2", g, brush, exact, 4)
    gp("FillEllipseI", g, brush, 1, 2, 3, 4)
    gp("FillEllipse", g, brush, 1.0, 2.0, 3.5, 4.0)
    gp("FillPieI", g, brush, 1, 2, 30, 40, 5.0, 60.0)
    gp("FillRectangles", g, brush, floats((1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.5)), 2)


def shape_oddities(gp, g):
    """Shapes without points or area, by the status of the call and by what the file has of them."""
    pen, brush = gp.pen(), gp.solid(RED)
    two = floats((1.0, 2.0, 3.0, 4.0))
    nan, infinity = float("nan"), float("inf")
    for index, (name, *arguments) in enumerate(
        (
            ("DrawLines", pen, two, 1),
            ("DrawLines", pen, two, 0),
            ("DrawPolygon", pen, two, 1),
            ("DrawPolygon", pen, two, 2),
            ("DrawBeziers", pen, two, 2),
            ("DrawBeziers", pen, two, 1),
            ("DrawCurve", pen, two, 1),
            ("DrawCurve", pen, two, 2),
            ("DrawCurve3", pen, floats((1.0, 2.0, 3.0, 4.0, 5.0, 6.0)), 3, 1, 2, 0.5),
            ("DrawClosedCurve", pen, two, 2),
            ("FillClosedCurve", brush, two, 2),
            ("FillPolygon", brush, two, 2, 0),
            ("FillPolygon", brush, two, 1, 0),
            ("FillPolygon", brush, two, 2, 2),
            ("FillRectangles", brush, two, 0),
            ("DrawRectangles", pen, two, 0),
            ("FillRectangle", brush, 5.0, 5.0, 0.0, 4.0),
            ("FillRectangle", brush, 5.0, 5.0, -3.0, 4.0),
            ("DrawRectangle", pen, 5.0, 5.0, -3.0, 4.0),
            ("DrawRectangle", pen, 5.0, 5.0, 0.0, 0.0),
            ("FillEllipse", brush, 5.0, 5.0, -3.0, 4.0),
            ("DrawEllipse", pen, 5.0, 5.0, 0.0, 4.0),
            ("DrawArc", pen, 5.0, 5.0, 0.0, 4.0, 0.0, 90.0),
            ("DrawArc", pen, 5.0, 5.0, 4.0, 4.0, 0.0, 0.0),
            ("DrawPie", pen, 5.0, 5.0, -4.0, 4.0, 0.0, 90.0),
            ("FillPie", brush, 5.0, 5.0, 0.0, 4.0, 0.0, 90.0),
            ("FillPie", brush, 5.0, 5.0, 4.0, 4.0, 0.0, 0.0),
            ("DrawPath", pen, gp.path()),
            ("FillPath", brush, gp.path()),
            ("FillRectangle", brush, nan, 5.0, 3.0, 4.0),
            ("FillRectangle", brush, infinity, 5.0, 3.0, 4.0),
            ("FillRectangle", brush, 1e20, 5.0, 3.0, 4.0),
            ("DrawLine", pen, nan, 5.0, 3.0, 4.0),
        ),
        1,
    ):
        gp("SetRenderingOrigin", g, index, 0)
        print(f"oddity {index} {name}: {gp.attempt(name, g, *arguments)}")
    gp("SetRenderingOrigin", g, 99, 0)
    for name, *arguments in (
        ("ScaleWorldTransform", 0.0, 1.0, 0),
        ("SetWorldTransform", gp.matrix(1.0, 1.0, 1.0, 1.0, 0.0, 0.0)),
        ("SetPageScale", 0.0),
        ("SetPageScale", -1.0),
        ("SetPageUnit", WORLD),
        ("SetPageUnit", 7),
        ("SetSmoothingMode", 6),
        ("SetSmoothingMode", -1),
        ("SetTextContrast", 13),
        ("SetInterpolationMode", 8),
        ("SetPixelOffsetMode", 5),
        ("SetTextRenderingHint", 6),
        ("SetCompositingMode", 2),
        ("SetCompositingQuality", 5),
        ("SetClipRect", 0.0, 0.0, 5.0, 5.0, 6),
        ("SetClipRect", 5.0, 5.0, -3.0, 0.0, 0),
        ("BeginContainer", floats((0.0, 0.0, 5.0, 5.0)), floats((0.0, 0.0, 0.0, 5.0)), PIXEL, integers((0,))),
        ("BeginContainer", floats((0.0, 0.0, 5.0, 5.0)), floats((0.0, 0.0, 5.0, 5.0)), WORLD, integers((0,))),
        ("BeginContainer", floats((0.0, 0.0, 5.0, 5.0)), floats((0.0, 0.0, 5.0, 5.0)), DISPLAY, integers((0,))),
        ("Comment", 0, None),
    ):
        print(f"state {name}: {gp.attempt(name, g, *arguments)}")


def image_calls(gp, g):
    """The ways to place an image."""
    image = gp.bitmap(10, 20, lambda x, y: 0xFF000000 | x << 20 | y << 4)
    corners = floats((10.0, 10.0, 50.5, 20.0, 20.0, 60.0))
    gp("DrawImage", g, image, 3.0, 4.0)
    gp("DrawImage", g, image, 3.5, 4.0)
    gp("DrawImageI", g, image, 5, 6)
    gp("DrawImageRect", g, image, 5.0, 6.0, 30.0, 40.0)
    gp("DrawImageRect", g, image, 5.0, 6.0, 30.0, 40.25)
    gp("DrawImageRectI", g, image, 5, 6, 30, 40)
    gp("DrawImageRectI", g, image, 35, 46, -30, -40)
    gp("DrawImagePoints", g, image, corners, 3)
    gp("DrawImagePointsI", g, image, integers((10, 10, 50, 20, 20, 60)), 3)
    gp("DrawImagePointRect", g, image, 7.0, 8.0, 1.0, 2.0, 5.0, 6.0, PIXEL)
    gp("DrawImagePointRect", g, image, 7.0, 8.0, 1.5, 2.0, 5.0, 6.0, PIXEL)
    gp("DrawImageRectRectI", g, image, 1, 2, 33, 44, 1, 2, 7, 9, PIXEL, None, None, None)
    gp("DrawImageRectRect", g, image, 1.0, 2.0, 33.0, 44.0, 0.0, 0.0, 10.0, 20.0, PIXEL, None, None, None)
    gp("DrawImageRectRect", g, image, 1.25, 2.0, 33.0, 44.0, 0.0, 0.0, 10.0, 20.0, PIXEL, None, None, None)
    gp("DrawImagePointsRect", g, image, corners, 3, 1.0, 2.0, 7.0, 9.0, PIXEL, None, None, None)
    attributes = gp.make("CreateImageAttributes")
    gp("DrawImageRectRectI", g, image, 1, 2, 33, 44, 1, 2, 7, 9, PIXEL, attributes, None, None)
    gp("SetPageUnit", g, MILLIMETER)
    gp("DrawImage", g, image, 3.0, 4.0)
    gp("DrawImageRectI", g, image, 5, 6, 30, 40)
    gp("DrawImagePointRect", g, image, 7.0, 8.0, 1.0, 2.0, 5.0, 6.0, PIXEL)


def device_contexts(gp, g):
    """GDI between the records of GDI+, with state left over from one time to the next."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)

    def call(name, result, *arguments):
        function = getattr(gdi, name)
        function.restype = result
        function.argtypes = [ctypes.c_int if isinstance(value, int) else ctypes.c_void_p for value in arguments]
        return function(*arguments)

    pen = ctypes.c_void_p(call("CreatePen", ctypes.c_void_p, 0, 3, 0xFF))
    dc = gp.make("GetDC", g)
    gp("ReleaseDC", g, dc)
    gp("SetSmoothingMode", g, 4)
    gp("TranslateWorldTransform", g, 5.0, 5.0, 0)
    dc = gp.make("GetDC", g)
    call("SelectObject", ctypes.c_void_p, dc, pen)
    call("SetBkMode", ctypes.c_int, dc, 1)
    call("MoveToEx", wintypes.BOOL, dc, 5, 5, ctypes.c_void_p())
    call("LineTo", wintypes.BOOL, dc, 50, 50)
    print("while the DC is out", gp.attempt("FillRectangleI", g, gp.solid(RED), 0, 0, 5, 5))
    print("a second DC", gp.attempt("GetDC", g, ctypes.byref(ctypes.c_void_p())))
    gp("ReleaseDC", g, dc)
    gp("FillRectangleI", g, gp.solid(RED), 0, 0, 5, 5)
    dc = gp.make("GetDC", g)
    call("LineTo", wintypes.BOOL, dc, 90, 50)
    gp("ReleaseDC", g, dc)


def strings(gp, g):
    """Strings without text, of other fonts, and glyphs placed in other ways."""
    family = gp.make("CreateFontFamilyFromName", "Times New Roman", None)
    font = gp.make("CreateFont", family, 9.5, 2, POINT)
    black = gp.solid(BLACK)
    box = floats((4.0, 4.0, 50.0, 20.0))
    print("no text", gp.attempt("DrawString", g, "", -1, font, box, None, black))
    gp("DrawString", g, "abcdef", 3, font, box, None, hatch(gp, 3))
    format = gp.make("CreateStringFormat", 0, 0)
    gp("DrawString", g, "odd", -1, font, box, format, black)
    gp("SetStringFormatAlign", format, 2)
    gp("DrawString", g, "changed", -1, font, box, format, black)
    glyphs = (ctypes.c_uint16 * 3)(36, 37, 38)
    positions = floats((10.0, 50.0, 30.0, 50.0, 50.0, 50.0))
    for options in (0, 2, 3, 8, 9):
        name = "DrawDriverString"
        print("options", options, gp.attempt(name, g, glyphs, 3, font, black, positions, options, None))


def attempt(gp, name, *arguments):
    """Go on where a call fails, and say so."""
    status = gp.attempt(name, *arguments)
    if status != "Ok":
        print("failed", name, status)


def clip_rects(gp, g):
    """Rectangles without area or with negative sizes, as a clip, among others to fill, and for a container."""
    red, pen = gp.solid(RED), gp.pen()
    for index, (width, height) in enumerate(((-3, 4), (3, -4), (-3, -4), (0, 4), (3, 0), (0, 0), (-3, 0))):
        attempt(gp, "SetRenderingOrigin", g, index + 1, 0)
        for mode in (0, 1, 2):
            attempt(gp, "SetClipRect", g, 5.0, 5.0, float(width), float(height), mode)
        attempt(gp, "SetClipRectI", g, 5, 5, width, height, 0)
        attempt(gp, "SetClipRect", g, 5.5, 5.0, float(width), float(height), 0)
    gp("ResetClip", g)
    attempt(gp, "SetClipRegion", g, gp.make("CreateRegion"), 0)
    attempt(gp, "SetClipPath", g, gp.path(), 0)
    gp("ResetClip", g)
    three = (1.0, 2.0, 3.0, 4.0, 9.0, 9.0, -5.0, 4.0, 5.0, 6.0, 7.0, 8.0)
    attempt(gp, "FillRectangles", g, red, floats(three), 3)
    attempt(gp, "DrawRectangles", g, pen, floats(three), 3)
    attempt(gp, "FillRectangles", g, red, floats(three[4:8] * 2), 2)
    for index, (destination, source) in enumerate(
        (
            ((0.0, 0.0, -5.0, 5.0), (0.0, 0.0, 5.0, 5.0)),
            ((0.0, 0.0, 5.0, 5.0), (0.0, 0.0, -5.0, 5.0)),
            ((0.0, 0.0, 0.0, 5.0), (0.0, 0.0, 5.0, 5.0)),
            ((0.0, 0.0, 5.0, 5.0), (0.0, 0.0, 5.0, 0.0)),
        )
    ):
        attempt(gp, "SetRenderingOrigin", g, index + 1, 1)
        token = ctypes.c_uint32()
        status = gp.attempt("BeginContainer", g, floats(destination), floats(source), PIXEL, ctypes.byref(token))
        print("container", index, status, bool(token.value), gp.attempt("EndContainer", g, token.value))


def long_records(gp, g):
    """Drawings that are longer than a comment, without any object that is."""
    count = 20000
    attempt(
        gp, "DrawLines", g, gp.pen(), floats([value for x in range(count) for value in (x / 200, x % 100 + 0.5)]), count
    )
    attempt(
        gp, "DrawLinesI", g, gp.pen(), integers([value for x in range(count) for value in (x // 200, x % 100)]), count
    )
    rects = [value for x in range(10000) for value in (x % 100 + 0.5, x // 100, 0.5, 0.5)]
    attempt(gp, "FillRectangles", g, gp.solid(RED), floats(rects), 10000)
    family = gp.make("CreateFontFamilyFromName", "Arial", None)
    font, box = gp.make("CreateFont", family, 2.0, 0, PIXEL), floats((0.0, 0.0, 100.0, 100.0))
    print("long text", gp.attempt("DrawString", g, "long " * 8000, -1, font, box, None, gp.solid(BLACK)))


def nothing(gp, g):
    """A file without a drawing."""


RECORDS = {
    "object-table": object_table,
    "object-overflow": object_overflow,
    "object-pairs": object_pairs,
    "repeated-states": repeated_states,
    "saved-states": saved_states,
    "shape-calls": shape_calls,
    "shape-oddities": shape_oddities,
    "image-calls": image_calls,
    "device-contexts": device_contexts,
    "strings": strings,
    "clip-rects": clip_rects,
    "long-records": long_records,
    "nothing": nothing,
}


def everything(gp, g):
    gp("FillRegion", g, gp.solid(RED), gp.make("CreateRegion"))


def some(gp, g):
    gp("FillRectangleI", g, gp.solid(RED), 10, 12, 60, 40)


def clear(gp, g):
    gp("GraphicsClear", g, RED)


# The frame, its unit, and the description to record with.
FRAMES = {
    f"frame-{name}-{what}": (draw, *frame)
    for name, frame in {
        "none": (None, GDI_UNIT, None),
        "gdi": ((100.0, 200.0, 3000.0, 2000.0), GDI_UNIT, None),
        "millimeters": ((1.0, 2.0, 30.0, 20.0), MILLIMETER, None),
        "inches": ((0.0, 0.0, 1.0, 2.0), INCH, None),
        "points": ((0.0, 0.0, 72.5, 50.25), POINT, None),
        "pixels": ((10.5, 20.25, 100.75, 50.5), PIXEL, None),
        "negative": ((-10.0, -20.0, 50.0, 60.0), PIXEL, None),
        "wide": ((0.0, 0.0, 1000.0, 1.0), PIXEL, "A name"),
    }.items()
    for what, draw in (("some", some), ("everything", everything), ("clear", clear), ("nothing", nothing))
}


def _bounds():
    """The drawings whose bounds are compared, by name."""
    cases = {}

    def add(name, *calls, **pen):
        def draw(gp, g):
            made = _pen(gp, **pen)
            for call, *arguments in calls:
                if call == "path":
                    matrix = arguments[1] and gp.matrix(*arguments[1])
                    path = gp.path(("line", arguments[0]))
                    box = floats((0.0,) * 4)
                    gp("GetPathWorldBounds", path, box, matrix, made)
                    print(name, "GetPathWorldBounds", tuple(box))
                    gp("DrawPath", g, made, path)
                elif call.startswith(("Draw", "Fill")):
                    values = [
                        (floats if isinstance(value[0], float) else integers)(value)
                        if isinstance(value, tuple)
                        else value
                        for value in arguments
                    ]
                    gp(call, g, made if call.startswith("Draw") else gp.solid(RED), *values)
                elif call == "matrix":
                    gp("SetWorldTransform", g, gp.matrix(*arguments))
                else:
                    gp(call, g, *arguments)

        cases[name] = draw

    big = (10000.0, 10000.0, 20000.0, 10000.0)
    corner = (10000.0, 10000.0, 20000.0, 10000.0, 20000.0, 20000.0)
    for number in range(17):
        near = 10 + number / 16
        add(f"rect-near-{number}", ("FillRectangle", near, near, 10.0, 10.0))
        add(f"smooth-rect-near-{number}", ("SetSmoothingMode", 4), ("FillRectangle", near, near, 10.0, 10.0))
        add(f"line-near-{number}", ("DrawLine", near, near, near + 10, near + 10), width=2.0)
    for offset in (0.001, 0.01, 0.03, 0.49, 0.51, 0.97, 0.99, 0.999):
        add(f"rect-near-{offset}", ("FillRectangle", 10 + offset, 10 + offset, 10.0, 10.0))
    for mode in (3, 4):
        add(f"offset-{mode}-rect", ("SetPixelOffsetMode", mode), ("FillRectangle", 10.25, 10.75, 10.0, 10.0))
    turned = (0.8660254, 0.5, -0.5, 0.8660254, 0.0, 0.0)
    box = (10000.0, 10000.0, 6000.0, 3000.0)
    integer_box = tuple(int(value) for value in box)
    for name, call in (
        ("rect", ("FillRectangle", *box)),
        ("rects", ("FillRectangles", (*box, 20000.0, 9000.0, 100.0, 100.0), 2)),
        ("ellipse", ("FillEllipse", *box)),
        ("pie", ("FillPie", *box, 30.0, 40.0)),
        ("polygon", ("FillPolygon", corner, 3, 0)),
        ("closed-curve", ("FillClosedCurve2", corner, 3, 0.7, 0)),
    ):
        add(f"fill-{name}", call)
        add(f"fill-{name}-turned", ("matrix", *turned), call)
        add(f"fill-{name}-slanted", ("matrix", 1.0, 0.5, 0.25, 1.0, 0.0, 0.0), call)
    for name, call in (
        ("line", ("DrawLines", big, 2)),
        ("corner", ("DrawLines", corner, 3)),
        ("polygon", ("DrawPolygon", corner, 3)),
        ("rect", ("DrawRectangle", *box)),
        ("rects", ("DrawRectanglesI", (*integer_box, 20000, 9000, 100, 100), 2)),
        ("ellipse", ("DrawEllipse", *box)),
        ("arc", ("DrawArc", *box, 30.0, 40.0)),
        ("pie", ("DrawPie", *box, 30.0, 40.0)),
        ("bezier", ("DrawBezier", 10000.0, 10000.0, 14000.0, 30000.0, 18000.0, 2000.0, 20000.0, 10000.0)),
        ("curve", ("DrawCurve2", corner, 3, 0.7)),
        ("closed-curve", ("DrawClosedCurve2", corner, 3, 0.7)),
    ):
        add(f"draw-{name}", call, width=1000.0)
        add(f"draw-{name}-turned", ("matrix", *turned), call, width=1000.0)
        add(f"draw-{name}-scaled", ("matrix", 2.0, 0.0, 0.0, 0.5, 0.0, 0.0), call, width=1000.0)
    line, bend, closed = ("path", big, None), ("path", corner, None), ("DrawPolygon", corner, 3)
    for join in range(4):
        for limit in (0.5, 1.0, 2.0, 5.0, 10.0, 50.0):
            add(f"join-{join}-{limit}", bend, width=1000.0, join=join, limit=limit)
            add(f"closed-join-{join}-{limit}", closed, width=1000.0, join=join, limit=limit)
        add(f"line-join-{join}", line, width=1000.0, join=join)
    for cap in (0, 1, 2, 3, 0x10, 0x11, 0x12, 0x13, 0x14):
        add(f"caps-{cap}", line, width=1000.0, start=cap, end=cap)
        add(f"start-cap-{cap}", line, width=1000.0, start=cap)
        add(f"end-cap-{cap}", line, width=1000.0, end=cap)
        add(f"corner-cap-{cap}", bend, width=1000.0, end=cap, limit=1.5)
        add(f"thin-cap-{cap}", ("path", (100.0, 100.0, 200.0, 100.0), None), width=1.0, start=cap, end=cap)
    for cap in (0, 2, 3):
        add(f"dash-cap-{cap}", line, width=1000.0, dash=1, dash_cap=cap)
    for style in range(1, 5):
        add(f"dash-{style}", line, width=1000.0, dash=style)
        add(f"dash-corner-{style}", bend, width=1000.0, dash=style)
    add("inset", line, width=1000.0, align=1)
    add("inset-closed", closed, width=1000.0, align=1)
    add("inset-corner", bend, width=1000.0, align=1)
    add("compound", line, width=1000.0, compound=(0.0, 0.25, 0.75, 1.0))
    add("compound-corner", bend, width=1000.0, compound=(0.0, 0.25, 0.75, 1.0))
    for name, arrow in (("narrow", (2.0, 8.0)), ("wide", (8.0, 2.0)), ("scaled", (4.0, 5.0))):
        add(f"arrow-{name}", line, width=1000.0, arrow=arrow)
    for name, outline in (("small", (-1.0, -1.0, 1.0, -1.0, 0.0, 1.0)), ("long", (-3.0, -2.0, 3.0, -2.0, 0.0, 6.0))):
        add(f"custom-{name}", line, width=1000.0, custom=outline)
    small = ("path", (100.0, 100.0, 200.0, 100.0), None)
    for width in (0.0, 0.1, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 10.0):
        add(f"width-{width}", small, width=width)
        add(f"width-{width}-corner", ("path", (100.0, 100.0, 200.0, 100.0, 200.0, 200.0), None), width=width)
        add(f"width-{width}-shrunk", ("matrix", 0.1, 0.0, 0.0, 0.1, 0.0, 0.0), small, width=width)
    for unit in range(7):
        if unit != 1:  # No pen can have the unit of the display.
            add(f"pen-unit-{unit}", line, width=100.0, unit=unit)
            add(f"pen-unit-{unit}-scaled", ("matrix", 2.0, 0.0, 0.0, 3.0, 0.0, 0.0), line, width=100.0, unit=unit)
        if unit:
            add(f"page-unit-{unit}", ("SetPageUnit", unit), line, width=100.0)
            add(f"page-unit-{unit}-scale", ("SetPageUnit", unit), ("SetPageScale", 0.5), line, width=100.0)
            add(f"page-unit-{unit}-inch-pen", ("SetPageUnit", unit), line, width=10.0, unit=INCH)
    for name, matrix in (
        ("wide", (3.0, 0.0, 0.0, 1.0, 0.0, 0.0)),
        ("high", (1.0, 0.0, 0.0, 3.0, 0.0, 0.0)),
        ("slanted", (1.0, 1.0, 0.0, 1.0, 0.0, 0.0)),
        ("turned", turned),
        ("moved", (1.0, 0.0, 0.0, 1.0, 500.0, 0.0)),
    ):
        add(f"pen-transform-{name}", line, width=1000.0, transform=matrix)
        add(f"world-{name}", ("matrix", *matrix), ("path", big, matrix), width=1000.0)
        add(f"world-{name}-corner", ("matrix", *matrix), ("path", corner, matrix), width=1000.0)
    add("smooth-line", ("SetSmoothingMode", 4), line, width=1000.0)
    add("smooth-corner", ("SetSmoothingMode", 4), bend, width=1000.0)
    add("two-lines", ("DrawLines", big, 2), ("DrawLines", (100.0, 100.0, 200.0, 100.0), 2), width=1000.0)
    fill = ("FillRectangle", 0.0, 0.0, 100.0, 100.0)
    clip = ("SetClipRect", 20.0, 25.0, 30.0, 35.0, 0)
    add("clip-rect", clip, fill)
    add("clip-fraction", ("SetClipRect", 20.25, 25.75, 30.0, 35.0, 0), fill)
    add("clip-smooth", ("SetSmoothingMode", 4), ("SetClipRect", 20.25, 25.75, 30.0, 35.0, 0), fill)
    add("clip-outside", ("SetClipRect", 200.0, 200.0, 30.0, 35.0, 0), fill)
    add("clip-excluded", ("SetClipRect", -10.0, -10.0, 60.0, 200.0, 4), fill)
    add("clip-turned", ("matrix", *turned), clip, fill)
    add("clip-line", clip, ("DrawLine", 0.0, 40.0, 100.0, 40.0), width=5.0)
    add("clip-clear", clip, ("GraphicsClear", RED))
    add("clear", ("GraphicsClear", RED))
    add("clear-turned", ("matrix", *turned), ("GraphicsClear", RED))
    add("rect-outside", ("FillRectangle", 500.0, 500.0, 10.0, 10.0))
    add("rect-negative", ("FillRectangle", -500.0, -500.0, 10.0, 10.0))
    add("rect-huge", ("FillRectangle", -1e6, -1e6, 3e6, 3e6))
    add("rect-too-large", ("FillRectangle", -1e10, -1e10, 3e10, 3e10))
    add("rect-empty", ("FillRectangle", 50.0, 50.0, 0.0, 10.0))
    add("rect-thin", ("FillRectangle", 50.25, 50.25, 0.25, 0.25))
    return cases


def _pen(gp, width=1.0, unit=WORLD, start=0, end=0, dash_cap=0, dash=0, join=0, limit=None, align=0, **more):
    pen = gp.pen(BLACK, width, unit)
    gp("SetPenLineCap197819", pen, start, end, dash_cap)
    gp("SetPenLineJoin", pen, join)
    if limit is not None:
        gp("SetPenMiterLimit", pen, limit)
    if dash:
        gp("SetPenDashStyle", pen, dash)
    if align:
        gp("SetPenMode", pen, align)
    if "compound" in more:
        gp("SetPenCompoundArray", pen, floats(more["compound"]), len(more["compound"]))
    if "transform" in more:
        gp("SetPenTransform", pen, gp.matrix(*more["transform"]))
    if "arrow" in more:
        gp("SetPenCustomEndCap", pen, gp.make("CreateAdjustableArrowCap", *more["arrow"], 1))
    if "custom" in more:
        shape = gp.path(("line", more["custom"]))
        gp("SetPenCustomEndCap", pen, gp.make("CreateCustomLineCap", shape, None, 0, 0.0))
    return pen


def region_bounds(region, *before):
    def draw(gp, g):
        for name, *arguments in before:
            gp(name, g, *arguments)
        gp("FillRegion", g, gp.solid(RED), region(gp))

    return draw


def combined(*parts):
    def make(gp):
        region = gp.make("CreateRegionRect", floats(parts[0]))
        for mode, part in zip(parts[1::2], parts[2::2], strict=True):
            gp("CombineRegionRect", region, floats(part), mode)
        return region

    return make


def image_bounds(name, *arguments, blur=None, before=()):
    def draw(gp, g):
        image = gp.bitmap(10, 20, lambda x, y: RED)
        for call, *values in before:
            gp(call, g, *values)
        if blur is not None:
            draw_blurred(gp, g, image, blur)
            return
        gp(name, g, image, *(floats(value) if isinstance(value, tuple) else value for value in arguments))

    return draw


def draw_blurred(gp, g, image, radius):
    effect = gp.effect("633c80a4-1843-482b-9ef2-be2834c5fdd4", floats((radius, 0.0)))
    gp("DrawImageFX", g, image, None, gp.matrix(1.5, 0.0, 0.0, 1.5, 100.0, 100.0), effect, None, PIXEL)


def placeable(inch, left, top, right, bottom):
    """A WMF with a rectangle over all of its window."""
    records = (
        (0x020B, top, left),
        (0x020C, bottom - top, right - left),
        (0x041B, bottom, right, top, left),
        (0,),
    )
    body = b"".join(
        struct.pack(f"<IH{len(values)}h", 3 + len(values), function, *values) for function, *values in records
    )
    longest = max(2 + len(record) for record in records)
    header = struct.pack("<3HIHIH", 1, 9, 0x300, 9 + len(body) // 2, 0, longest, 0)
    start = struct.pack("<IH4hHI", 0x9AC6CDD7, 0, left, top, right, bottom, inch, 0)
    return start + struct.pack("<H", reduce(xor, struct.unpack("<10H", start))) + header + body


def loaded(name):
    return lambda gp: gp.make("LoadImageFromFile", str(OUTPUT / name))


def written(name, data):
    def load(gp):
        (OUTPUT / name).write_bytes(data)
        return loaded(name)(gp)

    return load


def fine_bitmap(gp):
    image = gp.bitmap(10, 20, lambda x, y: RED)
    gp("BitmapSetResolution", image, 300.0, 150.0)
    return image


def own_size(load):
    """An image at a point, whole or a part in each unit, on several pages, and in place of its whole self."""

    def draw(gp, g):
        image = load(gp)
        for page, scale in (PIXEL, 1.0), (MILLIMETER, 1.0), (INCH, 0.3), (PIXEL, 1.7), (DISPLAY, 1.0):
            gp("SetPageUnit", g, page)
            gp("SetPageScale", g, scale)
            gp("DrawImage", g, image, 1.5, 2.25)
            for unit in range(GDI_UNIT):
                print(page, "part in unit", unit, gp.attempt("DrawImagePointRect", g, image, *PART, unit))
        gp("RotateWorldTransform", g, 30.0, 0)
        gp("DrawImage", g, image, 60.0, 5.0)
        gp("DrawImageRect", g, image, 5.0, 6.0, 30.0, 40.25)
        gp("DrawImagePoints", g, image, floats((10.0, 10.0, 50.5, 20.0, 20.0, 60.0)), 3)

    return draw


def at_a_point(load):
    return lambda gp, g: gp("DrawImage", g, load(gp), 3.25, 4.75)


PART = 7.0, 8.0, 0.1, 0.2, 0.3, 0.7
OWN_SIZES = {
    "bitmap": lambda gp: gp.bitmap(10, 20, lambda x, y: RED),
    "fine-bitmap": fine_bitmap,
    "emf": loaded("fills-only.emf"),
    "emf-offset": loaded("frame-gdi-some.emf"),
    "emf-points": loaded("frame-points-some.emf"),
    "wmf": written("placeable.wmf", placeable(1000, -100, 50, 900, 1250)),
    "wmf-no-inch": written("placeable-no-inch.wmf", placeable(0, 0, 0, 2000, 1000)),
}


def string_bounds(text, box, align=None, line=None, before=(), options=None):
    def draw(gp, g):
        family = gp.make("CreateFontFamilyFromName", "Arial", None)
        font = gp.make("CreateFont", family, 20.0, 0, PIXEL)
        for call, *values in before:
            gp(call, g, *values)
        if options is not None:
            glyphs = (ctypes.c_uint16 * len(text))(*map(ord, text))
            gp("DrawDriverString", g, glyphs, len(text), font, gp.solid(BLACK), floats(box), options, None)
            return
        format = None
        if align is not None:
            format = gp.make("CreateStringFormat", 0, 0)
            gp("SetStringFormatAlign", format, align)
            gp("SetStringFormatLineAlign", format, line)
        measured, characters, lines = floats((0.0,) * 4), ctypes.c_int(), ctypes.c_int()
        counts = ctypes.byref(characters), ctypes.byref(lines)
        gp("MeasureString", g, text, -1, font, floats(box), format, measured, *counts)
        print("measured", tuple(measured))
        gp("DrawString", g, text, -1, font, floats(box), format, gp.solid(BLACK))

    return draw


BOUNDS = _bounds() | {
    "region-infinite": region_bounds(lambda gp: gp.make("CreateRegion")),
    "region-infinite-clip": region_bounds(
        lambda gp: gp.make("CreateRegion"), ("SetClipRect", 20.0, 25.0, 30.0, 35.0, 0)
    ),
    "region-rect": region_bounds(combined((10.25, 10.75, 20.0, 20.0))),
    "region-union": region_bounds(combined((10.0, 10.0, 20.0, 20.0), 2, (50.0, 60.0, 20.0, 20.0))),
    "region-intersection": region_bounds(combined((10.0, 10.0, 20.0, 20.0), 1, (15.0, 17.0, 20.0, 20.0))),
    "region-exclusion": region_bounds(combined((10.0, 10.0, 20.0, 20.0), 4, (5.0, 5.0, 50.0, 10.0))),
    "region-complement": region_bounds(combined((10.0, 10.0, 20.0, 20.0), 5, (5.0, 5.0, 50.0, 50.0))),
    "region-nothing": region_bounds(combined((10.0, 10.0, 20.0, 20.0), 1, (50.0, 50.0, 10.0, 10.0))),
    "region-scaled": region_bounds(combined((10.0, 10.0, 20.0, 20.0)), ("ScaleWorldTransform", 1.3, 1.7, 0)),
    "region-turned": region_bounds(combined((40.0, 10.0, 20.0, 20.0)), ("RotateWorldTransform", 30.0, 0)),
    "region-path": region_bounds(
        lambda gp: gp.make("CreateRegionPath", gp.path(("line", (10.25, 10.75, 60.25, 20.75, 30.25, 70.75))))
    ),
    "image-at": image_bounds("DrawImage", 10.0, 20.0),
    "image-at-fraction": image_bounds("DrawImage", 10.25, 20.75),
    "image-rect": image_bounds("DrawImageRect", 10.25, 20.75, 30.0, 40.0),
    "image-flipped": image_bounds("DrawImageRect", 80.25, 80.75, -30.0, -40.0),
    "image-points": image_bounds("DrawImagePoints", (40.0, 10.0, 90.0, 30.0, 20.0, 70.0), 3),
    "image-turned": image_bounds("DrawImageRect", 40.0, 10.0, 30.0, 40.0, before=(("RotateWorldTransform", 30.0, 0),)),
    **{f"image-blur-{radius}": image_bounds("", blur=radius) for radius in (0.0, 3.0, 10.0, 40.0)},
    **{f"own-size-{name}": own_size(load) for name, load in OWN_SIZES.items()},
    **{f"at-a-point-{name}": at_a_point(load) for name, load in OWN_SIZES.items()},
    "string-point": string_bounds("Bounded text", (10.0, 20.0, 0.0, 0.0)),
    "string-box": string_bounds("Bounded text", (10.0, 20.0, 80.0, 100.0)),
    "string-centred": string_bounds("Bounded text", (10.0, 20.0, 300.0, 100.0), 1, 1),
    "string-far": string_bounds("Bounded text", (10.0, 20.0, 300.0, 100.0), 2, 2),
    "string-turned": string_bounds("Text", (50.0, 20.0, 0.0, 0.0), before=(("RotateWorldTransform", 30.0, 0),)),
    "string-smooth": string_bounds("Text", (50.0, 20.0, 0.0, 0.0), before=(("SetTextRenderingHint", 4),)),
    "glyphs": string_bounds("AV.", (50.0, 60.0, 100.0, 60.0, 150.0, 80.0), options=1),
    "glyphs-advanced": string_bounds("AV.", (50.0, 60.0), options=5),
}
