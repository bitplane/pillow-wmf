"""Record a varied set of drawings with GDI+'s own metafile recorder.

Each scenario is drawn into a 128x128 metafile twice, as a dual file and as an
EMF+-only one, and kept as SCENARIO-dual.emf and SCENARIO-only.emf in the
output directory. The cases of emfplus_recording_cases.py follow, those for the
frame and the bounds as EMF+-only files alone, and then some scenarios in a
second process with version 1 of GDI+. Nothing is rendered and no reference
image is written. Read the files with scripts/survey-emfplus.py, which lists every record and object
that the record layer does not read in full:

    python -I scripts/survey-emfplus.py emfplus-recording
"""

import ctypes
import platform
import struct
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from uuid import UUID

from emfplus_recording_cases import BOUNDS, FRAMES, RECORDS, colors, floats, integers
from emfplus_recording_cases import SIGNATURES as MORE_SIGNATURES
from PIL import Image
from windows_wmf_render import bind, module_versions

OUTPUT = Path("emfplus-recording")
SIZE = 128
WORLD, PIXEL, POINT, MILLIMETER = 0, 2, 3, 6
ARGB_32BPP, INDEXED_8BPP = 0x0026200A, 0x00030803
KINDS = {"dual": 5, "only": 4}  # EmfTypeEmfPlusDual and EmfTypeEmfPlusOnly
RED, GREEN, BLUE, BLACK, GLASS = 0xFFFF0000, 0xFF00A000, 0xFF0000FF, 0xFF000000, 0x800000FF
STATUS_NAMES = (
    "Ok GenericError InvalidParameter OutOfMemory ObjectBusy InsufficientBuffer NotImplemented Win32Error WrongState "
    "Aborted FileNotFound ValueOverflow AccessDenied UnknownImageFormat FontFamilyNotFound FontStyleNotFound "
    "NotTrueTypeFont UnsupportedGdiplusVersion GdiplusNotInitialized PropertyNotFound PropertyNotSupported "
    "ProfileNotFound"
)


class Guid(ctypes.Structure):
    _fields_ = [("data", ctypes.c_byte * 16)]


class StartupInput(ctypes.Structure):
    _fields_ = [
        ("version", ctypes.c_uint32),
        ("callback", ctypes.c_void_p),
        ("suppress_thread", wintypes.BOOL),
        ("suppress_codecs", wintypes.BOOL),
    ]


TYPES = {
    "p": ctypes.c_void_p,
    "f": ctypes.c_float,
    "i": ctypes.c_int,
    "u": ctypes.c_uint32,
    "w": ctypes.c_wchar_p,
    "g": Guid,
}
# The parameters of each function, without the Gdip prefix, as codes of TYPES.
SIGNATURES_TEXT = """
    AddPathBeziers:ppi AddPathEllipse:pffff AddPathLine2:ppi AddPathRectangle:pffff BeginContainer2:pp
    BeginContainer:pppip ClosePathFigure:p CombineRegionPath:ppi CombineRegionRect:ppi CombineRegionRegion:ppi
    Comment:pup CreateAdjustableArrowCap:ffip CreateBitmapFromScan0:iiiipp
    CreateCustomLineCap:ppifp CreateEffect:gp CreateFont:pfiip CreateFontFamilyFromName:wpp CreateHatchBrush:iuup
    CreateImageAttributes:p CreateLineBrush:ppuuip CreateMatrix2:ffffffp CreatePath:ip CreatePathGradient:piip
    CreatePathGradientFromPath:pp CreatePen1:ufip CreatePen2:pfip CreateRegion:p CreateRegionPath:pp
    CreateRegionRect:pp CreateSolidFill:up CreateStringFormat:iip CreateTexture:pip DeleteGraphics:p DisposeImage:p
    DrawArc:ppffffff DrawBeziers:pppi DrawClosedCurve2:pppif DrawCurve3:pppiiif DrawDriverString:ppipppip
    DrawEllipse:ppffff DrawImageFX:ppppppi DrawImagePointsRect:pppiffffippp DrawImageRectRect:ppffffffffippp
    DrawLines:pppi DrawLinesI:pppi DrawPath:ppp DrawPie:ppffffff DrawRectangles:pppi DrawString:pwipppp
    EndContainer:pu FillClosedCurve2:pppifi FillEllipse:ppffff FillPath:ppp FillPie:ppffffff FillPolygon:pppii
    FillPolygonI:pppii FillRectangle:ppffff FillRectangleI:ppiiii FillRectanglesI:pppi FillRegion:ppp GetDC:pp
    GetImageGraphicsContext:pp GraphicsClear:pu LoadImageFromFile:wp MultiplyWorldTransform:ppi
    RecordMetafileFileName:wpipiwp ReleaseDC:pp ResetClip:p ResetWorldTransform:p RestoreGraphics:pu
    RotateWorldTransform:pfi SaveGraphics:pp ScaleWorldTransform:pffi SetClipPath:ppi SetClipRect:pffffi
    SetClipRegion:ppi SetCompositingMode:pi SetCompositingQuality:pi SetEffectParameters:ppu SetImagePalette:pp
    SetImageAttributesColorMatrix:piippi SetImageAttributesWrapMode:piui SetInterpolationMode:pi SetLineBlend:pppi
    SetLineGammaCorrection:pi SetLinePresetBlend:pppi SetLineTransform:pp SetPageScale:pf SetPageUnit:pi
    SetPathGradientBlend:pppi SetPathGradientCenterColor:pu SetPathGradientFocusScales:pff
    SetPathGradientSurroundColorsWithCount:ppp SetPathMarker:p SetPenCompoundArray:ppi SetPenCustomEndCap:pp
    SetPenCustomStartCap:pp SetPenDashArray:ppi SetPenDashOffset:pf SetPenDashStyle:pi SetPenLineCap197819:piii
    SetPenLineJoin:pi SetPenMiterLimit:pf SetPenMode:pi SetPenTransform:pp SetPixelOffsetMode:pi
    SetRenderingOrigin:pii SetSmoothingMode:pi SetStringFormatAlign:pi SetStringFormatTabStops:pfip
    SetStringFormatTrimming:pi SetTextContrast:pu SetTextRenderingHint:pi SetTextureTransform:pp
    SetWorldTransform:pp StartPathFigure:p TranslateClip:pff TranslateWorldTransform:pffi
"""
SIGNATURES = dict(item.split(":") for item in SIGNATURES_TEXT.split()) | MORE_SIGNATURES


def status_name(status):
    names = STATUS_NAMES.split()
    return names[status] if status < len(names) else str(status)


class Gdiplus:
    """Calls the flat API by name, checks every status and keeps buffers alive."""

    def __init__(self, library):
        self.library = library
        self.kept = []

    def attempt(self, name, *args):
        """Call a function that may fail, and return the name of its status."""
        function = bind(self.library, "Gdip" + name, ctypes.c_int, *(TYPES[code] for code in SIGNATURES[name]))
        return status_name(function(*args))

    def __call__(self, name, *args):
        status = self.attempt(name, *args)
        if status != "Ok":
            raise OSError(f"Gdip{name}: {status}")

    def make(self, name, *args):
        """Call a function whose last parameter returns an object, and return that."""
        result = ctypes.c_void_p()
        self(name, *args, ctypes.byref(result))
        return result

    def number(self, name, *args):
        result = ctypes.c_uint32()
        self(name, *args, ctypes.byref(result))
        return result.value

    def keep(self, value):
        self.kept.append(value)
        return value

    def solid(self, color):
        return self.make("CreateSolidFill", color)

    def pen(self, color=BLACK, width=3.0, unit=WORLD):
        return self.make("CreatePen1", color, width, unit)

    def matrix(self, *values):
        return self.make("CreateMatrix2", *values)

    def path(self, *figures, winding=False):
        """A path of closed polygons, or of Bezier curves for a figure of 4, 7, ... points marked "curve"."""
        path = self.make("CreatePath", int(winding))
        for kind, values in figures:
            self("StartPathFigure", path)
            self("AddPathBeziers" if kind == "curve" else "AddPathLine2", path, floats(values), len(values) // 2)
            self("ClosePathFigure", path)
        return path

    def bitmap(self, width, height, pixel):
        data = b"".join(pixel(x, y).to_bytes(4, "little") for y in range(height) for x in range(width))
        buffer = self.keep(ctypes.create_string_buffer(data, len(data)))
        return self.make("CreateBitmapFromScan0", width, height, 4 * width, ARGB_32BPP, buffer)

    def effect(self, identifier, parameters):
        effect = self.make("CreateEffect", Guid.from_buffer_copy(UUID(identifier).bytes_le))
        self("SetEffectParameters", effect, parameters, ctypes.sizeof(parameters))
        return effect


TRIANGLE = (20.0, 20.0, 110.0, 40.0, 50.0, 100.0)
STAR = (64.0, 8.0, 98.0, 112.0, 10.0, 48.0, 118.0, 48.0, 30.0, 112.0)
WAVE = (10.5, 60.5, 30.5, 10.5, 60.5, 110.5, 90.5, 20.5, 110.5, 70.5, 100.5, 100.5, 20.5, 100.5)


def fills(gp, g):
    brush = gp.solid(RED)
    gp("FillRectangleI", g, brush, 4, 4, 30, 20)
    gp("FillRectangle", g, brush, 40.5, 4.25, 30.0, 20.0)
    gp("FillRectanglesI", g, gp.solid(GREEN), integers((80, 4, 10, 20, 100, 4, 10, 20)), 2)
    gp("FillEllipse", g, gp.solid(BLUE), 4.0, 30.0, 30.0, 20.0)
    gp("FillPie", g, brush, 40.0, 30.0, 30.0, 30.0, 30.0, 200.0)
    # The fill mode comes last: alternate, then winding.
    gp("FillPolygonI", g, brush, integers((80, 30, 120, 30, 100, 60)), 3, 0)
    gp("FillPolygon", g, gp.solid(GLASS), floats(STAR), 5, 1)
    gp("FillClosedCurve2", g, gp.solid(GREEN), floats(STAR), 5, 0.4, 1)
    gp("FillClosedCurve2", g, gp.solid(GREEN), floats(STAR), 5, 0.5, 0)


def strokes(gp, g):
    pen = gp.pen()
    gp("DrawLinesI", g, pen, integers((4, 4, 120, 10, 10, 20)), 3)
    gp("DrawLinesI", g, pen, integers((4, 4, 40000, 10)), 2)
    gp("DrawLines", g, pen, floats((4.5, 30.5, 120.5, 30.5)), 2)
    gp("DrawRectangles", g, pen, floats((10.5, 40.0, 20.0, 15.0, 40.0, 40.0, 20.0, 15.0)), 2)
    gp("DrawEllipse", g, pen, 70.0, 40.0, 20.0, 15.0)
    gp("DrawArc", g, pen, 95.0, 40.0, 25.0, 25.0, 0.0, 270.0)
    gp("DrawPie", g, pen, 4.0, 70.0, 30.0, 30.0, 45.0, 90.0)
    gp("DrawBeziers", g, pen, floats(WAVE), 7)
    gp("DrawCurve3", g, pen, floats(WAVE), 7, 1, 4, 0.7)
    gp("DrawClosedCurve2", g, pen, floats(WAVE), 7, 0.3)


def pen_styles(gp, g):
    def line(pen, y):
        gp("DrawLines", g, pen, floats((12.0, y, 60.0, y + 8.0, 110.0, y)), 3)

    pen = gp.pen(width=6.0)
    gp("SetPenLineCap197819", pen, 2, 0x14, 0)
    gp("SetPenLineJoin", pen, 2)
    line(pen, 6.0)
    pen = gp.pen(BLUE, 5.0, MILLIMETER)
    gp("SetPenMiterLimit", pen, 3.0)
    gp("SetPenLineJoin", pen, 3)
    line(pen, 24.0)
    for style, y in ((1, 40.0), (4, 48.0)):
        pen = gp.pen(RED, 2.0)
        gp("SetPenDashStyle", pen, style)
        gp("SetPenLineCap197819", pen, 1, 1, 2)
        gp("SetPenDashOffset", pen, 1.5)
        line(pen, y)
    pen = gp.pen(GREEN, 4.0)
    gp("SetPenDashArray", pen, floats((3.0, 1.0, 0.5, 1.0)), 4)
    line(pen, 60.0)
    pen = gp.pen(BLACK, 10.0)
    gp("SetPenCompoundArray", pen, floats((0.0, 0.3, 0.6, 1.0)), 4)
    line(pen, 74.0)
    pen = gp.pen(GLASS, 8.0)
    gp("SetPenMode", pen, 1)
    gp("SetPenTransform", pen, gp.matrix(1.0, 0.0, 0.0, 0.25, 0.0, 0.0))
    gp("DrawRectangles", g, pen, floats((12.0, 92.0, 90.0, 24.0)), 1)
    gp("DrawLines", g, gp.pen(width=0.0), floats((4.0, 124.0, 124.0, 120.0)), 2)
    hatch = gp.make("CreateHatchBrush", 8, RED, GREEN)
    line(gp.make("CreatePen2", hatch, 5.0, WORLD), 112.0)


def line_caps(gp, g):
    pen = gp.pen(width=4.0)
    gp("SetPenCustomEndCap", pen, gp.make("CreateAdjustableArrowCap", 4.0, 5.0, 1))
    outline = gp.make("CreatePath", 0)
    gp("AddPathLine2", outline, floats((-2.0, -3.0, 0.0, 0.0, 2.0, -3.0)), 3)
    gp("SetPenCustomStartCap", pen, gp.make("CreateCustomLineCap", None, outline, 0, 0.0))
    gp("DrawLines", g, pen, floats((20.0, 30.0, 100.0, 30.0)), 2)
    pen = gp.pen(width=4.0)
    solid = gp.path(("line", (-2.0, -2.0, 2.0, -2.0, 0.0, 2.0)))
    gp("SetPenCustomEndCap", pen, gp.make("CreateCustomLineCap", solid, None, 0, 1.0))
    gp("DrawLines", g, pen, floats((20.0, 80.0, 100.0, 90.0)), 2)


def many_paths(gp, g):
    gp("FillPath", g, gp.solid(RED), gp.path(("line", STAR), winding=True))
    mixed = gp.path(("curve", WAVE), ("line", TRIANGLE))
    gp("SetPathMarker", mixed)
    gp("AddPathEllipse", mixed, 30.0, 30.0, 40.0, 40.0)
    gp("AddPathRectangle", mixed, 10.0, 10.0, 12.0, 12.0)
    gp("DrawPath", g, gp.pen(), mixed)
    # Whole coordinates, and then so many that their encoding matters.
    gp("DrawPath", g, gp.pen(BLUE, 1.0), gp.path(("line", (1.0, 1.0, 2.0, 3.0, 5.0, 8.0, 13.0, 21.0))))
    steps = [value for x in range(300) for value in (float(x % 128), float(x * 7 % 128))]
    gp("DrawPath", g, gp.pen(GREEN, 1.0), gp.path(("line", steps)))
    gp("DrawLinesI", g, gp.pen(RED, 1.0), integers([int(value) for value in steps]), 300)


def many_regions(gp, g):
    region = gp.make("CreateRegionRect", floats((10.0, 10.0, 60.0, 60.0)))
    for mode, rect in enumerate(
        ((20.0, 20.0, 60.0, 60.0), (50.0, 5.0, 60.0, 20.0), (30.0, 30.0, 10.0, 10.0), (40.0, 40.0, 10.0, 10.0)), 1
    ):
        gp("CombineRegionRect", region, floats(rect), mode)
    gp("CombineRegionPath", region, gp.path(("line", TRIANGLE)), 2)
    gp("CombineRegionRegion", region, gp.make("CreateRegionRect", floats((0.0, 0.0, 100.0, 100.0))), 5)
    gp("FillRegion", g, gp.solid(RED), region)
    gp("FillRegion", g, gp.solid(GLASS), gp.make("CreateRegionPath", gp.path(("curve", WAVE))))
    gp("FillRegion", g, gp.solid(0x10000000), gp.make("CreateRegion"))


def clips(gp, g):
    brush = gp.solid(RED)

    def paint():
        gp("FillRectangleI", g, brush, 0, 0, SIZE, SIZE)

    gp("SetClipRect", g, 10.0, 10.0, 80.0, 80.0, 0)
    paint()
    gp("SetClipPath", g, gp.path(("line", STAR)), 1)
    paint()
    gp("SetClipRegion", g, gp.make("CreateRegionRect", floats((60.0, 60.0, 60.0, 60.0))), 2)
    gp("TranslateClip", g, 3.0, -2.0)
    paint()
    gp("SetClipRect", g, 70.0, 70.0, 20.0, 20.0, 4)
    paint()
    gp("ResetClip", g)
    gp("SetClipRect", g, 0.0, 0.0, 5.0, 5.0, 3)
    paint()


def states(gp, g):
    brush = gp.solid(BLUE)

    def paint():
        gp("FillRectangleI", g, brush, 4, 4, 20, 10)

    first = gp.number("SaveGraphics", g)
    gp("TranslateWorldTransform", g, 20.0, 10.0, 0)
    gp("RotateWorldTransform", g, 30.0, 1)
    paint()
    second = gp.number("SaveGraphics", g)
    gp("ScaleWorldTransform", g, 2.0, 1.5, 0)
    gp("MultiplyWorldTransform", g, gp.matrix(1.0, 0.2, 0.0, 1.0, 0.0, 0.0), 1)
    paint()
    gp("RestoreGraphics", g, second)
    gp("RestoreGraphics", g, first)
    container = gp.number("BeginContainer", g, floats((10.0, 10.0, 100.0, 50.0)), floats((0.0, 0.0, 50.0, 50.0)), POINT)
    paint()
    inner = gp.number("BeginContainer2", g)
    gp("SetWorldTransform", g, gp.matrix(0.5, 0.0, 0.0, 0.5, 40.0, 40.0))
    paint()
    gp("ResetWorldTransform", g)
    gp("EndContainer", g, inner)
    gp("EndContainer", g, container)
    gp("SetPageUnit", g, MILLIMETER)
    gp("SetPageScale", g, 0.5)
    paint()


def modes(gp, g):
    brush = gp.solid(GLASS)
    gp("GraphicsClear", g, 0x40FFFF00)
    gp("SetRenderingOrigin", g, 3, 5)
    for name, values in (
        ("SetSmoothingMode", range(6)),
        ("SetTextRenderingHint", range(6)),
        ("SetInterpolationMode", range(8)),
        ("SetPixelOffsetMode", range(5)),
        ("SetCompositingMode", (1, 0)),
        ("SetCompositingQuality", range(5)),
        ("SetTextContrast", (0, 4, 12)),
    ):
        for value in values:
            gp(name, g, value)
            gp("FillEllipse", g, brush, 10.0 + value, 10.0, 60.0, 40.0)


def many_brushes(gp, g):
    for index, style in enumerate((0, 5, 13, 37, 52)):
        gp("FillRectangleI", g, gp.make("CreateHatchBrush", style, RED, GLASS), 4 + 24 * index, 4, 20, 20)
    texture = gp.make("CreateTexture", gp.bitmap(8, 8, lambda x, y: RED if (x ^ y) & 4 else GLASS), 3)
    gp("SetTextureTransform", texture, gp.matrix(1.5, 0.0, 0.0, 1.5, 2.0, 2.0))
    gp("FillRectangleI", g, texture, 4, 30, 40, 30)

    def linear():
        return gp.make("CreateLineBrush", floats((0.0, 0.0)), floats((40.0, 20.0)), RED, BLUE, 1)

    gp("FillRectangleI", g, linear(), 50, 30, 30, 30)
    brush = linear()
    gp("SetLineBlend", brush, floats((0.0, 0.8, 1.0)), floats((0.0, 0.3, 1.0)), 3)
    gp("SetLineGammaCorrection", brush, 1)
    gp("SetLineTransform", brush, gp.matrix(0.0, 1.0, -1.0, 0.0, 0.0, 0.0))
    gp("FillRectangleI", g, brush, 90, 30, 30, 30)
    brush = linear()
    gp("SetLinePresetBlend", brush, colors((RED, GREEN, BLUE)), floats((0.0, 0.25, 1.0)), 3)
    gp("FillRectangleI", g, brush, 4, 70, 40, 50)
    points = floats((50.0, 70.0, 80.0, 75.0, 75.0, 120.0))
    gradient = gp.make("CreatePathGradient", points, 3, 4)
    gp("SetPathGradientCenterColor", gradient, GREEN)
    count = ctypes.c_int(3)
    gp("SetPathGradientSurroundColorsWithCount", gradient, colors((RED, BLUE, BLACK)), ctypes.byref(count))
    gp("FillPolygon", g, gradient, points, 3, 0)
    ellipse = gp.make("CreatePath", 0)
    gp("AddPathEllipse", ellipse, 86.0, 70.0, 38.0, 50.0)
    gradient = gp.make("CreatePathGradientFromPath", ellipse)
    gp("SetPathGradientFocusScales", gradient, 0.3, 0.5)
    gp("SetPathGradientBlend", gradient, floats((0.0, 0.5, 1.0)), floats((0.0, 0.4, 1.0)), 3)
    gp("FillPath", g, gradient, ellipse)


def draw_image(gp, g, image, x, y, size, attributes=None):
    gp("DrawImageRectRect", g, image, x, y, 40.0, 40.0, -0.5, -0.5, *map(float, size), PIXEL, attributes, None, None)


def images(gp, g):
    draw_image(gp, g, gp.bitmap(16, 16, lambda x, y: 0xFF000000 | x << 20 | y << 4), 4.0, 4.0, (16, 16))
    clear = gp.bitmap(16, 16, lambda x, y: 0x10101000 * (x % 8) & 0xFF000000 | 0x00FF00)
    attributes = gp.make("CreateImageAttributes")
    gp("SetImageAttributesWrapMode", attributes, 4, GLASS, 0)
    draw_image(gp, g, clear, 50.0, 4.0, (16, 16), attributes)
    gray = gp.make("CreateImageAttributes")
    rows = (0.3, 0.3, 0.3, 0, 0, 0.6, 0.6, 0.6, 0, 0, 0.1, 0.1, 0.1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)
    gp("SetImageAttributesColorMatrix", gray, 0, 1, floats(rows), None, 0)
    corners = floats((4.0, 60.0, 60.0, 50.0, 20.0, 110.0))
    gp("DrawImagePointsRect", g, clear, corners, 3, 0.0, 0.0, 16.0, 16.0, PIXEL, gray, None, None)
    for name, x in ("photo.jpg", 70.0), ("picture.gif", 100.0):
        draw_image(gp, g, gp.make("LoadImageFromFile", str(OUTPUT / name)), x, 70.0, (24, 24))


def indexed_image(gp, g):
    buffer = gp.keep(ctypes.create_string_buffer(bytes(x * y % 256 for y in range(16) for x in range(16)), 256))
    image = gp.make("CreateBitmapFromScan0", 16, 16, 16, INDEXED_8BPP, buffer)
    gp("SetImagePalette", image, colors((0, 256, *(0xFF000000 | index * 0x010203 for index in range(256)))))
    draw_image(gp, g, image, 10.0, 10.0, (16, 16))
    gp("FillRectangleI", g, gp.make("CreateTexture", image, 0), 60, 10, 50, 50)


def split_image(gp, g):
    """Noise, so that no encoder brings it below the size of one comment."""
    state = 1

    def noise(x, y):
        nonlocal state
        state = state * 1103515245 + 12345 & 0x7FFFFFFF
        return 0xFF000000 | state >> 7 & 0xFFFFFF

    draw_image(gp, g, gp.bitmap(192, 192, noise), 10.0, 10.0, (192, 192))


def nested_metafiles(gp, g):
    for name, x in ("fills-dual.emf", 4.0), ("fills-only.emf", 60.0):
        image = gp.make("LoadImageFromFile", str(OUTPUT / name))
        draw_image(gp, g, image, x, 4.0, (SIZE, SIZE))


def text(gp, g):
    family = gp.make("CreateFontFamilyFromName", "Arial", None)
    font = gp.make("CreateFont", family, 12.0, 5, PIXEL)
    brush = gp.solid(BLACK)
    gp("DrawString", g, "Plain text", -1, font, floats((4.0, 4.0, 0.0, 0.0)), None, brush)
    format = gp.make("CreateStringFormat", 0x1800, 0x0407)
    gp("SetStringFormatAlign", format, 1)
    gp("SetStringFormatTrimming", format, 3)
    gp("SetStringFormatTabStops", format, 2.0, 2, floats((20.0, 30.0)))
    gp("DrawString", g, "a\tb\tcentred &words", -1, font, floats((4.0, 30.0, 110.0, 40.0)), format, brush)
    characters = (ctypes.c_uint16 * 5)(*map(ord, "Drive"))
    positions = floats((10.0, 90.0, 22.0, 90.0, 30.0, 92.0, 36.0, 90.0, 46.0, 88.0))
    font = gp.make("CreateFont", family, 12.0, 1, PIXEL)  # DrawDriverString refuses underlined fonts.
    gp("DrawDriverString", g, characters, 5, font, brush, positions, 1, None)
    slanted = gp.matrix(1.0, 0.1, -0.2, 1.0, 0.0, 0.0)
    gp("DrawDriverString", g, characters, 5, font, gp.solid(GLASS), positions, 5, slanted)


def gdi_drawing(gp, g):
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    rectangle = bind(gdi, "Rectangle", wintypes.BOOL, ctypes.c_void_p, *(ctypes.c_int,) * 4)
    gp("FillRectangleI", g, gp.solid(RED), 4, 4, 60, 60)
    dc = gp.make("GetDC", g)
    rectangle(dc, 20, 20, 80, 80)
    gp("ReleaseDC", g, dc)
    gp("FillRectangleI", g, gp.solid(GLASS), 60, 60, 60, 60)
    for size in (4, 5, 6, 7):
        gp("Comment", g, size, ctypes.create_string_buffer(bytes(range(1, size + 1)), size))


def effects(gp, g):
    image = gp.bitmap(24, 24, lambda x, y: RED if (x ^ y) & 4 else BLUE)
    for identifier, parameters, x in (
        ("633c80a4-1843-482b-9ef2-be2834c5fdd4", floats((3.0, 0.0)), 10.0),  # Blur
        ("d3a1dbe1-8ec4-4c17-9f4c-ea97ad1c343d", integers((40, 20)), 60.0),  # Brightness and contrast
    ):
        effect = gp.effect(identifier, parameters)
        source = floats((0.0, 0.0, 24.0, 24.0))
        gp("DrawImageFX", g, image, source, gp.matrix(1.5, 0.0, 0.0, 1.5, x, 20.0), effect, None, PIXEL)


SCENARIOS = {
    "fills": fills,  # First, since nested metafiles draw its files.
    "strokes": strokes,
    "pens": pen_styles,
    "line-caps": line_caps,
    "paths": many_paths,
    "regions": many_regions,
    "clips": clips,
    "states": states,
    "modes": modes,
    "brushes": many_brushes,
    "images": images,
    "indexed-image": indexed_image,
    "split-image": split_image,
    "nested-metafiles": nested_metafiles,
    "text": text,
    "gdi": gdi_drawing,
    "effects": effects,
}
FRAME = (0.0, 0.0, float(SIZE), float(SIZE)), PIXEL, None
VERSION_1 = [
    "fills",
    "strokes",
    "pens",
    "line-caps",
    "paths",
    "regions",
    "clips",
    "states",
    "modes",
    "brushes",
    "images",
    "split-image",
    "text",
    "gdi",
    "object-table",
    "object-overflow",
    "repeated-states",
    "saved-states",
    "shape-calls",
    "image-calls",
    "clip-rects",
    "long-records",
    "nothing",
]


def recordings(version):
    """What to record: the name of each file, its kind, what to draw, and the frame, its unit and the description."""
    if version == 1:
        scenarios = SCENARIOS | RECORDS
        yield from ((f"version-1-{name}-only", KINDS["only"], scenarios[name], *FRAME) for name in VERSION_1)
        return
    for name, draw in (SCENARIOS | RECORDS).items():
        yield from ((f"{name}-{suffix}", kind, draw, *FRAME) for suffix, kind in KINDS.items())
    yield from ((name, KINDS["only"], *values) for name, values in FRAMES.items())
    yield from ((f"bounds-{name}", KINDS["only"], draw, *FRAME) for name, draw in BOUNDS.items())


def record(gp, dc, path, kind, draw, frame, unit, description):
    frame = frame and floats(frame)
    metafile = gp.make("RecordMetafileFileName", str(path), dc, kind, frame, unit, description)
    graphics = None
    try:
        graphics = gp.make("GetImageGraphicsContext", metafile)
        draw(gp, graphics)
    finally:
        # The file is complete once both are gone.
        if graphics is not None:
            gp("DeleteGraphics", graphics)
        gp("DisposeImage", metafile)


def sample_images(output):
    """Image files with fixed contents for GDI+ to load."""
    image = Image.new("RGB", (24, 24))
    image.putdata([(x * 10, y * 10, 128) for y in range(24) for x in range(24)])
    image.save(output / "photo.jpg", quality=90)
    image.quantize(16).save(output / "picture.gif")


def main(version=2):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    print(f"GDI+ recording probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    library = ctypes.WinDLL("gdiplus", use_last_error=True)
    start = bind(library, "GdiplusStartup", ctypes.c_int, *(ctypes.c_void_p,) * 3)
    stop = bind(library, "GdiplusShutdown", None, ctypes.c_size_t)
    token = ctypes.c_size_t()
    status = start(ctypes.byref(token), ctypes.byref(StartupInput(version, None, False, False)), None)
    if status:
        raise OSError(f"GdiplusStartup: {status_name(status)}")
    print(f"Started GDI+ with version {version}")

    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    dc = bind(gdi, "CreateCompatibleDC", ctypes.c_void_p, ctypes.c_void_p)(None)
    if version != 1:
        # The first process may still have loaded images open.
        sample_images(OUTPUT)
    failed = 0
    gp = Gdiplus(library)
    for name, *how in recordings(version):
        path = OUTPUT / f"{name}.emf"
        try:
            record(gp, dc, path, *how)
            header = path.read_bytes()[8:40]
            bounds, frame = (struct.unpack("<4i", header[start : start + 16]) for start in (0, 16))
            print(f"{path.name}: {path.stat().st_size} bytes, bounds {bounds}, frame {frame}")
        except (OSError, AttributeError, ctypes.ArgumentError, struct.error) as error:
            failed += 1
            print(f"{path.name}: FAILED {error}")
    bind(gdi, "DeleteDC", wintypes.BOOL, ctypes.c_void_p)(dc)
    stop(token)
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:] == ["1"]:
        sys.exit(main(1))
    failed = main()
    sys.stdout.flush()
    sys.exit(subprocess.run([sys.executable, __file__, "1"]).returncode or failed)
