"""EMF+ sheets of valid forms that hardly any program writes: files of GDI+ 1.0, modes that a terminal server sets,
and the caps and joins that a line cap has for its own stroke."""

from dataclasses import replace

from emfplus_antialias_fixtures import EIGHT_ROWS, smooth
from emfplus_cap_fixtures import capped, stroked
from emfplus_fixtures import picture
from emfplus_image_fixtures import argb, embedded, framed
from emfplus_shape_fixtures import BLACK, BLUE, CLOSE, GREEN, HALF_BLUE, HALF_RED, LINE, RED, START, Sheet, star
from test_font import FAMILY

from pillow_wmf.emfplus import Points, Writer
from pillow_wmf.emfplus.brushes import HatchBrush, LinearGradientBrush, SolidBrush
from pillow_wmf.emfplus.constants import (
    DashCap,
    DriverStringOption,
    HatchStyle,
    LineCap,
    LineJoin,
    LineStyle,
    PixelOffsetMode,
    SmoothingMode,
    TextRenderingHint,
    UnitType,
)
from pillow_wmf.emfplus.drawing import (
    DrawDriverString,
    DrawImage,
    DrawLines,
    FillEllipse,
    FillPolygon,
)
from pillow_wmf.emfplus.fixed import FillPath, Restore, Save, SetAntiAliasMode, SetPixelOffsetMode, SetTextRenderingHint
from pillow_wmf.emfplus.objects import Font, ImageAttributes
from pillow_wmf.emfplus.paths import AdjustableArrowCap, CustomLineCap, Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.system import Header, SetTSGraphics

GDIPLUS_1_0, GDIPLUS_1_1 = 0xDBC01001, 0xDBC01002
NO_OBJECT = 0xFFFFFFFF
# Records of SetAntiAliasMode whose flag and mode disagree, but for the first two: files of GDI+ 1.0 have the flag only.
FLAGS = (False, 0), (True, 4), (False, 4), (True, 0), (False, 5), (True, 3), (False, 2), (True, 1)


def of_version(writer, version):
    """The writer, with the version in its file's header."""
    writer._records[0] = writer._encode(Header(version=version, device_flags=1, dpi_x=96, dpi_y=96))
    return writer


def edges(x, y, size, color=BLUE):
    """A star and a circle, whose edges show how smooth they are."""
    middle = size / 2
    return (
        FillEllipse(HALF_RED, (x + 1.3, y + 1.4, size - 3.1, size - 2.7), color_brush=True),
        FillPolygon(color, Points.floats(star(x + middle, y + middle, middle - 1)), color_brush=True, winding=True),
    )


def old_path(points, types):
    return replace(Path.create(points, types), version=GDIPLUS_1_0)


def nested(version, *flags):
    """A picture of 32 by 16 pixels from a file of that version, with a star for each flag and mode."""
    writer = of_version(Writer(), version)
    for index, (flag, mode) in enumerate(flags):
        writer.add(SetAntiAliasMode(anti_alias=flag, mode=mode), *edges(16 * index, 0, 16, GREEN))
    return embedded(framed(writer, (0, 0)))


def versions(sheet):
    """A file of GDI+ 1.0, and its objects; below, pictures in it from files of that and other versions."""
    of_version(sheet, GDIPLUS_1_0)
    for index, (flag, mode) in enumerate(FLAGS):
        sheet.add(SetAntiAliasMode(anti_alias=flag, mode=mode), *edges(16 * index, 0, 16))
    old = {"version": GDIPLUS_1_0}
    outline = old_path([(-2.0, -3.0), (0.0, 0.0), (2.0, -3.0)], (START, LINE, LINE))
    caps = (
        AdjustableArrowCap(3, 4, 1, **old),
        CustomLineCap(LineCap.FLAT, 1.0, line_path=outline, end_cap=LineCap.ROUND, **old),
    )
    brushes = (
        SolidBrush(BLUE, **old),
        HatchBrush(HatchStyle.DIAGONAL_BRICK, RED, 0xFFFFFF80, **old),
        LinearGradientBrush.create((0.0, 0.0, 30.0, 14.0), RED, BLUE, wrap_mode=0, **old),
    )
    figure = [(3.3, 2.2), (28.6, 5.1), (17.2, 28.8), (9.4, 14.6)]
    font = Font(13.0, UnitType.WORLD, 0, FAMILY, **old)
    for row, (flag, mode) in enumerate(((False, 4), (True, 0))):
        y = 16 + 24 * row
        sheet.add(SetAntiAliasMode(anti_alias=flag, mode=mode))
        for column, brush in enumerate(brushes):
            points = [(24 * column + 0.8 * u, y + 0.75 * v) for u, v in figure]
            path = sheet.define(10, old_path(points, (START, LINE, LINE, LINE | CLOSE)))
            sheet.add(FillPath(sheet.define(11 + column, brush), path=path))
        for index, cap in enumerate(caps):
            fields = {"end_cap": LineCap.CUSTOM, "custom_end_cap": cap, "line_style": LineStyle.DASH}
            pen = Pen(1.8, brushes[0], UnitType.WORLD, dash_cap=DashCap.ROUND, **fields, **old)
            line = Points.floats([(76.3, y + 3.2 + 11 * index), (95.1, y + 9.7 + 11 * index)])
            sheet.add(DrawLines(line, pen=sheet.define(20 + index, pen)))
        image = sheet.define(30, argb(5, 4))
        attributes = sheet.define(31, ImageAttributes(4, **old))
        place = 100.4, y + 1.3, 11.2, 20.1
        sheet.add(DrawImage(attributes, UnitType.PIXEL, (0.0, 0.0, 5.0, 4.0), place, image=image))
        hint = TextRenderingHint.ANTIALIAS if row else TextRenderingHint.SINGLE_BIT_PER_PIXEL
        sheet.add(SetTextRenderingHint(hint=hint))
        sheet.define(32, font)
        places = Points.floats([(113, y + 11), (113, y + 22)])
        glyphs = tuple(b"AB")
        text = DrawDriverString(BLACK, DriverStringOption.CMAP_LOOKUP, glyphs, places, font=32, color_brush=True)
        sheet.add(text)
    sheet.add(SetAntiAliasMode(anti_alias=False, mode=0))
    files = 0xDBC01000, GDIPLUS_1_0, GDIPLUS_1_1, 0xDBC01003, 0xDBC01FFF
    for index, version in enumerate(files):
        for half in range(2):
            image = sheet.define(33, nested(version, *FLAGS[2 + 2 * half : 4 + 2 * half]))
            place = float(index % 4 * 32), 66.0 + 32 * (index // 4) + 16 * half, 32.0, 16.0
            sheet.add(DrawImage(NO_OBJECT, UnitType.PIXEL, (0.0, 0.0, 32.0, 16.0), place, image=image))


def modes(sheet):
    """The modes 1 to 3 of smoothing, text and pixel offset from ``SetTSGraphics``, each after a smooth mode and after
    one that is not, or after two others."""
    small = sheet.define(41, argb(4, 4))
    font = sheet.define(43, Font(16.0, UnitType.WORLD, 0, FAMILY))
    whole = 0.0, 0.0, 4.0, 4.0
    places = Points.floats([(1.3, 15.2), (11.3, 16.7)])
    text = DrawDriverString(BLACK, DriverStringOption.CMAP_LOOKUP, tuple(b"AB"), places, font=font, color_brush=True)
    enlarged = DrawImage(NO_OBJECT, UnitType.PIXEL, whole, (1.0, 1.0, 11.0, 17.0), image=small)
    slope = FillPolygon(BLUE, Points.floats([(13, 1), (20, 5), (13, 19)]), color_brush=True)
    rows = [
        (smooth(EIGHT_ROWS), smooth(SmoothingMode.NONE), edges(0, 0, 21)),
        (SetTextRenderingHint(hint=TextRenderingHint.ANTIALIAS), SetTextRenderingHint(hint=0), [text]),
        (SetPixelOffsetMode(mode=PixelOffsetMode.HALF), SetPixelOffsetMode(mode=0), [enlarged, slope]),
    ]
    columns = [(number, before) for number in (1, 2, 3) for before in (0, 1)]
    for x, y, (number, before), (row, (*others, shapes)) in sheet.cells(columns, list(enumerate(rows))):
        chosen = [number if row == mode else 0 for mode in range(3)]
        sheet.add(Save(1), others[before])
        x, y = float(int(x)), float(int(y))
        sheet.add(SetTSGraphics(chosen[0], chosen[1], 0, 0, (0, 0), 4, 5, chosen[2], (1.0, 0.0, 0.0, 1.0, x, y)))
        sheet.add(*shapes, Restore(1))


ANCHORS = LineCap.NO_ANCHOR, LineCap.SQUARE_ANCHOR, LineCap.ROUND_ANCHOR, LineCap.DIAMOND_ANCHOR, LineCap.CUSTOM


def caps(sheet):
    """Caps of a stroke whose own ends are anchors, of pens with flat and with round dash caps. Below, open and filled
    arrows with every join, blunt and too sharp for a mitre."""
    angle = [(-1.6, -2.0), (0.0, 1.2), (1.6, -2.0)]
    for smoothing, left in (SmoothingMode.NONE, 0), (EIGHT_ROWS, 64):
        sheet.add(smooth(smoothing))
        for index, anchor in enumerate(ANCHORS):
            first = stroked(angle, start_cap=anchor, inset=1.0)
            last = stroked(angle, end_cap=anchor, inset=1.0)
            for column, dashes in enumerate((DashCap.FLAT, DashCap.ROUND)):
                pen = capped(sheet, 3.4, HALF_BLUE, start=first, end=last, dash_cap=dashes)
                x, y = left + 32 * column, 13 * index
                sheet.lines([(7.3, 7.1), (25.2, 7.6)], pen, at=(x, y))
        kinds = [(size, fill) for size in (((4.0, 3.0), 2.7), ((1.0, 6.0), 2.2)) for fill in (0, 1)]
        for column, join in enumerate(LineJoin):
            for row, ((size, width), fill) in enumerate(kinds):
                pen = capped(
                    sheet, width, (HALF_BLUE, HALF_RED)[fill], end=AdjustableArrowCap(*size, 0, fill, join=join)
                )
                sheet.lines([(8.3, 13.2), (8.3, 3.2)], pen, at=(left + 16 * column, 67 + 15 * row))


SHEETS = {"versions": (versions, (8, 8)), "modes": (modes, (6, 6)), "caps": (caps, (4, 4))}


def cases():
    for name, (draw, grid) in SHEETS.items():
        sheet = Sheet(*grid)
        draw(sheet)
        yield f"emfplus-rare-{name}", picture(sheet)
