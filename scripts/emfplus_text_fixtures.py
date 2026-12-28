"""EMF+ fixtures for text at given positions, ``DrawDriverString``, without smoothing.

The font is test/fonts/layout.ttf, which has no instructions. GDI+ finds it
only where emfplus_fonts.py has installed it. Its glyphs are the space (1), A (2)
and B (3); every other character is the rectangle of glyph 0. Smoothed
text is for probe-windows-emfplus-text.py, as its edges are reviewed by eye.
Only ``brushes`` has some, clipped to the insides of strokes.
"""

from math import cos, radians, sin

from emfplus_fixtures import picture
from test_font import FAMILY

from pillow_wmf.emfplus import Points, Writer
from pillow_wmf.emfplus.brushes import BlendColors, HatchBrush, LinearGradientBrush, PathGradientBrush, TextureBrush
from pillow_wmf.emfplus.constants import (
    DriverStringOption,
    FontStyle,
    HatchStyle,
    PixelFormat,
    RegionNodeType,
    StringFormatFlag,
    TextRenderingHint,
    UnitType,
    WrapMode,
)
from pillow_wmf.emfplus.drawing import DrawDriverString, DrawImage, DrawString, FillRects
from pillow_wmf.emfplus.fixed import (
    Restore,
    Save,
    SetClipRect,
    SetClipRegion,
    SetCompositingMode,
    SetCompositingQuality,
    SetRenderingOrigin,
    SetTextContrast,
    SetTextRenderingHint,
    SetWorldTransform,
)
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.objects import Font, StringFormat
from pillow_wmf.emfplus.regions import Region, RegionNode
from pillow_wmf.emfplus.system import SetTSGraphics

BLACK, RED, HALF_BLUE, HALF_RED = 0xFF000000, 0xFFFF0000, 0x800000FF, 0x80FF0000
CHARACTERS, VERTICAL, ADVANCE = (
    DriverStringOption.CMAP_LOOKUP,
    DriverStringOption.VERTICAL,
    DriverStringOption.REALIZED_ADVANCE,
)
FITTED, UNFITTED = TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, TextRenderingHint.SINGLE_BIT_PER_PIXEL
SMOOTH, CLEAR = TextRenderingHint.ANTIALIAS, TextRenderingHint.CLEAR_TYPE_GRID_FIT
BOLD, ITALIC = FontStyle.BOLD, FontStyle.ITALIC


class Sheet(Writer):
    """A drawing whose fonts are defined where they are first used."""

    def __init__(self, hint=FITTED, **options):
        super().__init__(**options)
        self.fonts = {}
        self.hint(hint)

    def hint(self, hint):
        self.add(SetTextRenderingHint(hint=hint))

    def font(self, size, unit=UnitType.WORLD, style=0, family=FAMILY):
        key = size, unit, style, family
        if key not in self.fonts:
            self.fonts[key] = self.define(len(self.fonts), Font(size, unit, style, family))
        return self.fonts[key]

    def text(
        self, text, at, size, *, options=CHARACTERS | ADVANCE, color=BLACK, matrix=None, step=(0, 0), brush=None, **font
    ):
        """Characters, or glyph indices, each ``step`` further if the options do not set the advance."""
        if isinstance(text, str):
            data = text.encode("utf-16-le", "surrogatepass")
            text = memoryview(data).cast("H")
        glyphs = tuple(text)
        (x, y), (dx, dy) = at, step
        positions = Points.floats([(x + index * dx, y + index * dy) for index in range(len(glyphs))])
        fields = {"font": self.font(size, **font), "color_brush": brush is None}
        self.add(DrawDriverString(color if brush is None else brush, options, glyphs, positions, matrix, **fields))


def sizes(sheet):
    """Grid fitting rounds the em to whole pixels, and the advances with it. Fonts below 2 pixels are enlarged."""
    y = 0.0
    for size in (0.4, 1.3, 2.5, 4.0, 5.49, 5.5, 7.25, 9.5, 10.51, 12.0, 14.75):
        y += 4 + size * 0.75
        for x, hint in ((2, FITTED), (66, UNFITTED)):
            sheet.hint(hint)
            sheet.text("ABBA A", (x, y), size)


def units(sheet):
    """A physical unit has the horizontal resolution of the file, here 120 to the inch by 60."""
    rows = (
        (UnitType.WORLD, 11.0),
        (UnitType.DISPLAY, 11.0),
        (UnitType.PIXEL, 11.0),
        (UnitType.POINT, 6.6),
        (UnitType.INCH, 0.09),
        (UnitType.DOCUMENT, 27.0),
        (UnitType.MILLIMETER, 2.3),
        (7, 11.0),
    )
    for row, (unit, size) in enumerate(rows):
        for x, hint in ((2, FITTED), (66, UNFITTED)):
            sheet.hint(hint)
            sheet.text("ABBA", (x, 12 + 15.5 * row), size, unit=unit)


def positions(sheet):
    """Each glyph goes to the pixel nearest to its position, a half one upwards and to the left last."""
    for row in range(8):
        sheet.hint((FITTED, UNFITTED)[row % 2])
        across, down = row / 8, (7 - row) / 8
        sheet.text("ABAB", (2 + across, 10 + 11 * row + down), 9.0, options=CHARACTERS, step=(12.25, 0.125))
        # The same by glyph index. 0xFFFF is no glyph, and 0 the one for missing characters.
        sheet.text((3, 0xFFFF, 2, 0), (64 + across, 10 + 11 * row + down), 9.0, options=0, step=(10.5, 0.25))
    # Glyphs of one record that overlap blend once, those of two records twice.
    for x, color in ((4, HALF_RED), (9, HALF_BLUE)):
        sheet.text("BBB", (x, 112), 22.0, options=CHARACTERS, color=color, step=(11, 3))
    # A character that the font lacks, and the halves of a pair.
    sheet.text("AЖB😀", (64, 118), 11.0)


def advances(sheet):
    """Only the first position counts. Each hint rounds the advances in its own way."""
    for row, size in enumerate((6.3, 7.0, 8.45, 9.55, 11.2)):
        for column, hint in enumerate((FITTED, UNFITTED)):
            sheet.hint(hint)
            y = 11 + 12 * row
            sheet.text("AB BAB", (2 + 63 * column, y), size, step=(50, 40))
    for row, (style, size) in enumerate(((BOLD, 7.4), (ITALIC, 9.3), (BOLD | ITALIC, 10.6))):
        for column, hint in enumerate((FITTED, UNFITTED)):
            sheet.hint(hint)
            sheet.text("BA BA", (2 + 63 * column, 76 + 14 * row), size, style=style)
    sheet.text((2, 0xFFFF, 1, 3), (8, 122), 13.0, options=ADVANCE | DriverStringOption.LIMIT_SUBPIXEL)


def turn(degrees, scale=1.0):
    cosine, sine = cos(radians(degrees)) * scale, sin(radians(degrees)) * scale
    return cosine, sine, -sine, cosine, 0.0, 0.0


MATRICES = (
    (1.0, 0.0, 0.0, 1.0, 9.0, -7.0),  # A translation has no effect.
    (2.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    (0.7, 0.0, 0.0, 1.6, 0.0, 0.0),
    (1.0, 0.0, 0.6, 1.0, 0.0, 0.0),
    (1.0, 0.45, 0.0, 1.0, 0.0, 0.0),
    (-1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    (1.0, 0.0, 0.0, -1.0, 0.0, 0.0),
    turn(90),
    turn(180, 1.3),
    turn(-90, 0.8),
    turn(30),
    turn(-45, 1.2),
    turn(200),
    (0.9, 0.5, 0.4, -0.8, 0.0, 0.0),
    (1.0, 0.0, 0.0, 1.0001, 0.0, 0.0),  # Not quite equal axes keep their fractions.
)


def matrices(sheet):
    """The record's matrix turns the glyphs and their advances, but not the positions."""
    for index, matrix in enumerate(MATRICES):
        x, y = 16 + 32 * (index % 4), 18 + 32 * (index // 4)
        sheet.hint((FITTED, UNFITTED)[index % 2])
        sheet.text("AB", (x, y), 12.0, matrix=matrix)
        sheet.text("B", (x - 8, y + 10), 9.5, matrix=matrix, color=RED, options=CHARACTERS, step=(5, 5))


def turned_advances(sheet):
    """Realized advances along oblique baselines, with every style."""
    for index, degrees in enumerate((15, 75, 130, 190, 250, 300)):
        style = (0, BOLD, ITALIC, BOLD | ITALIC)[index % 4]
        sheet.hint((FITTED, UNFITTED)[index // 2 % 2])
        sheet.text("ABA", (64 + 8 * cos(radians(degrees)), 64 + 8 * sin(radians(degrees))), 17.0, style=style,
                   matrix=turn(degrees), color=(BLACK, RED)[index % 2])  # fmt: skip
    sheet.text("ABAB", (4, 14), 9.5, matrix=(1.4, 0.0, 0.5, 1.0, 0.0, 0.0))
    sheet.text("ABAB", (92, 100), 8.5, matrix=(0.8, 0.35, 0.0, 1.0, 0.0, 0.0))


def sheared_advances(sheet):
    """Realized advances along baselines that shear lifts off the device's axis, flat and steep, in each smoothing.

    The columns are regular and bold letters and a face with instructions.
    """
    shears = (1.0, 0.45, 0.0, 1.0), (0.6, -1.0, 0.0, 1.0), (1.0, -0.4, 1.0, 0.0), (0.4, 0.9, 1.0, 0.0)
    for row, hint in enumerate((FITTED, UNFITTED, SMOOTH_FITTED, CLEAR)):
        sheet.hint(hint)
        for column, (style, family) in enumerate(((0, FAMILY), (BOLD, FAMILY), (0, STATE))):
            for place, shear in enumerate(shears[2 * (column % 2) :][:2]):
                size = 7.3 + 1.1 * column + 0.7 * row + 0.45 * place
                x, y = 3 + 42 * column + 21 * place, 12 + 30 * row + 14 * (shear[1] < 0)
                sheet.text("ABBA", (x, y), size, style=style, family=family, matrix=(*shear, 0.0, 0.0))


def vertical(sheet):
    """Glyphs turn clockwise, and are centred on their positions by the ascent and descent of the font."""
    for column, hint in enumerate((FITTED, UNFITTED)):
        sheet.hint(hint)
        x = 12 + 64 * column
        sheet.text("ABBA", (x, 4), 14.0, options=CHARACTERS | VERTICAL | ADVANCE)
        sheet.text((2, 3, 2), (x + 15, 4), 11.5, options=VERTICAL, step=(0, 12.5))
        sheet.text("BAB", (x + 30.5, 4), 12.6, options=CHARACTERS | VERTICAL | ADVANCE, style=BOLD)
        sheet.text("AB", (x + 8, 62), 13.0, options=CHARACTERS | VERTICAL | ADVANCE, matrix=turn(-30))
        sheet.text("AB", (x + 34, 60), 13.0, options=CHARACTERS | VERTICAL | ADVANCE, style=ITALIC)
        sheet.text("AB", (x, 94), 13.0, options=CHARACTERS | VERTICAL, matrix=(1.5, 0, 0, 1, 0, 0), step=(9, 12))


def styles(sheet):
    """Bold and italic made from the regular face. Bold changes its way above 50 pixels per em."""
    for row, (size, text) in enumerate(((9.0, "ABBA"), (16.0, "AB"))):
        for column, style in enumerate((BOLD, ITALIC, BOLD | ITALIC)):
            for half, hint in enumerate((FITTED, UNFITTED)):
                sheet.hint(hint)
                sheet.text(text, (3 + 42 * column, 9 + 11 * half + row * (26 + 6 * half)), size, style=style)
    for column, (size, style) in enumerate(((50.0, BOLD), (51.0, BOLD), (52.0, BOLD | ITALIC))):
        sheet.hint((FITTED, UNFITTED)[column % 2])
        sheet.text("B", (6 + 40 * column, 101), size, style=style, color=(BLACK, RED)[column % 2])
    sheet.hint(UNFITTED)
    sheet.text("AB", (84, 124), 14.0, style=BOLD, matrix=(1.3, 0, 0, 0.8, 0, 0))
    sheet.hint(FITTED)
    sheet.text("AB", (4, 124), 14.0, style=BOLD, matrix=(1.3, 0, 0, 0.8, 0, 0))


def large(sheet):
    """Glyphs too large for bitmaps are paths in world units, placed and filled as other shapes are."""
    sheet.text("A", (-115.3, 200.2), 700.0, color=HALF_RED)
    sheet.text("BA", (-28.6, 30.7), 790.0, color=HALF_BLUE, style=BOLD)
    sheet.hint(UNFITTED)
    sheet.text("AA", (-237.4, 456.2), 1200.0, color=HALF_RED, matrix=turn(-20), style=ITALIC)
    sheet.text((2,), (190.2, -135.7), 900.0, options=VERTICAL, color=0x40000000)


def stroke_clip(x, y):
    """The insides of both strokes of an L that is 10 pixels wide, drawn twice."""
    return Region(
        (
            RegionNode(RegionNodeType.OR),
            RegionNode(RegionNodeType.RECT, (x + 10, y + 2, 5, 27)),
            RegionNode(RegionNodeType.RECT, (x + 10, y + 23, 16, 6)),
        )
    )


def patterns(x, y, *, wrap=WrapMode.CLAMP):
    """A hatch, a gradient, the colours of several corners in the wrap mode, and a texture for a cell."""
    stops = BlendColors((0.0, 0.4, 1.0), (RED, 0x60FFFF00, 0xFF0000A0))
    pixels = b"".join(
        bytes((40 * x, 60 * y, 250 - 20 * x * y, 255 - 45 * (x + y) % 200)) for y in range(4) for x in range(5)
    )
    image = Bitmap.create(5, 4, PixelFormat.ARGB_32BPP, pixels)
    # Several colours end within the text, where GDI+'s runs get shorter.
    corners = Points.floats([(x + 5.2, y + 1.3), (x + 23.1, y + 6.4), (x + 25.3, y + 29.1), (x + 3.4, y + 22.2)])
    return (
        HatchBrush(HatchStyle.DIAGONAL_CROSS, 0xE0C02000, 0x8000A0FF),
        LinearGradientBrush.create((0.0, 0.0, 13.0, 9.0), 0, 0, preset_colors=stops, transform=turn(35)),
        PathGradientBrush(wrap, 0xFFFFFFFF, (x + 12.0, y + 15.0), (RED, HALF_BLUE, 0xFF00A000, BLACK), corners),
        TextureBrush(1, image, (1.7, 0.2, -0.1, 1.4, x, y)),
    )


def brushes(sheet):
    """Text in each of the patterns, smoothed in each way."""
    for row, hint in enumerate((UNFITTED, SMOOTH, CLEAR, FITTED)):
        sheet.hint(hint)
        for column in range(4):
            x, y = 32.0 * column, 32.0 * row
            index = sheet.define(60, patterns(x, y)[column])
            sheet.add(Save(0), SetRenderingOrigin(row, column), SetTextContrast(contrast=(4, 4, 0, 12)[column]))
            if row == 0:
                # Overlapping glyphs blend twice, also in SourceCopy, which is not cut to pieces here.
                sheet.add(SetCompositingMode(mode=column % 2))
                sheet.text("AAB", (x + 1, y + 26), 29.0, options=CHARACTERS, step=(5, 2), brush=index)
            elif row == 3:
                sheet.add(SetClipRect((x + 1, y + 1, 30, 30), combine=0))
                sheet.text("A", (x - 215.4, y + 160.3), 880.0, brush=index)
            else:
                sheet.add(SetClipRegion(region=sheet.define(61, stroke_clip(x, y)), combine=0))
                if column == 3:
                    sheet.add(
                        SetCompositingMode(mode=1), FillRects(0x9040C080, ((x, y, 32.0, 32.0),), color_brush=True)
                    )
                    sheet.add(SetCompositingMode(mode=0))
                if column == 1:
                    sheet.add(SetCompositingQuality(quality=2))
                if hint == SMOOTH and column == 0:
                    sheet.add(SetCompositingMode(mode=1))
                sheet.text("AA", (x + 4.2, y + 31), 50.0, options=CHARACTERS, step=(2, 0), brush=index)
            sheet.add(Restore(0))


def refused(sheet):
    """GDI+ draws no text that is underlined or struck out, that is too small, or whose size is none."""
    for row, style in enumerate((FontStyle.UNDERLINE, FontStyle.STRIKEOUT, BOLD | FontStyle.UNDERLINE)):
        sheet.text("AB", (4, 20 + 20 * row), 14.0, style=style, color=RED)
    for row, size in enumerate((0.0, -14.0, 0.06)):
        sheet.text("AB", (44, 20 + 20 * row), size, color=RED)
    sheet.text("AB", (84, 20), 14.0, matrix=(0, 0, 0, 0, 0, 0), color=RED)
    # The smallest text that is drawn, and bits of the style without a meaning.
    sheet.text("AB", (84, 40), 0.08)
    sheet.text("AB", (84, 60), 14.0, style=0x40)
    # What follows still draws.
    sheet.hint(9)  # No hint at all, which counts as the first one.
    sheet.text("AB", (4, 100), 14.0)


STATE, SYMBOLS = "Pillow WMF State", "Pillow WMF Symbols"
SYSTEM, SMOOTH_FITTED = TextRenderingHint.SYSTEM_DEFAULT, TextRenderingHint.ANTIALIAS_GRID_FIT


def string(sheet, text, rect, size, flags, *, style=0):
    """``DrawString`` in a format of its own, with each glyph at a fixed place on one line."""
    index = sheet.define(50 + flags % 7, StringFormat(flags=flags))
    sheet.add(DrawString(BLACK, index, rect, text, font=sheet.font(size, style=style), color_brush=True))


def hints(sheet):
    """The system's own hint and grid-fitted smoothing, ClearType on an opaque picture, text contrasts and formats.

    Rows of text in the controlled faces: the default and grid-fitted
    smoothing, the second also turned; ClearType in solid colours and in a gradient
    and a texture; the contrasts that ``SetTextContrast`` refuses and that
    ``SetTSGraphics`` sets, with its palette and filter types under an image; a
    symbol face; and a face whose instructions show what the rasterizer tells them.
    Turned ClearType is upright here: its edges differ from GDI+'s by a fringe
    pixel, while its places do not.
    """
    for column, hint in enumerate((SYSTEM, SMOOTH_FITTED)):
        sheet.hint(hint)
        x = 2 + 64 * column
        sheet.text("ABBA", (x, 10), 9.0)
        sheet.text("BAB", (x, 26), 14.6, color=HALF_RED)
        sheet.text("AB", (x + 34, 26), 13.0, matrix=turn(20) if hint == SMOOTH_FITTED else None)
        string(sheet, "AB A", (x + 40, 2, 30, 12), 8.0, StringFormatFlag.DISPLAY_FORMAT_CONTROL)
    # Lines under laid-out text, smoothed only if the glyphs are.
    sheet.hint(SMOOTH_FITTED)
    for column, degrees in enumerate((0, -30)):
        sheet.add(Save(0), SetWorldTransform((*turn(degrees)[:4], 88.0 + 20 * column, 36.0 + 6 * column)))
        string(sheet, "AB", (0, 0, 20, 12), 9.0, 0, style=FontStyle.UNDERLINE)
        sheet.add(Restore(0))
    # Formats that GDI+ writes but may not mind.
    sheet.hint(FITTED)
    string(sheet, "ABBA", (2, 30, 60, 12), 9.0, StringFormatFlag.BYPASS_GDI)
    string(sheet, "A\u200dB\u200eA", (64, 30, 60, 12), 9.0, StringFormatFlag.DISPLAY_FORMAT_CONTROL)
    # ClearType straight onto the opaque picture, and in brushes.
    sheet.hint(CLEAR)
    gradient = sheet.define(60, LinearGradientBrush.create((0.0, 0.0, 40.0, 9.0), RED, 0xFF0000A0))
    texture = sheet.define(61, patterns(84, 44)[3])
    sheet.text("ABBA", (2, 56), 9.0)
    sheet.text("BA", (36, 56), 12.4, color=HALF_BLUE)
    sheet.text("ABBA", (62, 56), 11.0, brush=gradient)
    sheet.text("AB", (100, 56), 13.0, brush=texture)
    # Contrasts beyond 12, which only the terminal-server record can set, and its other fields.
    for column, contrast in enumerate((13, 50)):
        sheet.hint((SMOOTH, CLEAR)[column])
        sheet.add(Save(0), SetTextContrast(contrast=contrast))
        sheet.text("AB", (2 + 24 * column, 72), 11.0)
        sheet.add(Restore(0))
    sheet.define(62, Bitmap.create(4, 3, PixelFormat.ARGB_32BPP, bytes(range(0, 240, 5))))
    for column, (contrast, filter_type, palette) in enumerate(((20, 1, None), (255, 3, bytes(range(255, -1, -1))))):
        x = 50 + 40 * column
        place = (1.0, 0.0, 0.0, 1.0, float(x), 60.0)
        sheet.add(Save(0), SetTSGraphics(0, CLEAR - column, 0, 0, (0, 0), contrast, filter_type, 0, place, palette))
        sheet.text("AB", (0, 12), 11.0)
        sheet.add(DrawImage(0xFFFFFFFF, UnitType.PIXEL, (0.0, 0.0, 4.0, 3.0), (20.0, 2.0, 13.0, 10.0), image=62))
        sheet.add(Restore(0))
    # A symbol face, by characters, by those it maps to, and by glyph.
    sheet.hint(FITTED)
    sheet.text("AB A", (2, 92), 10.0, family=SYMBOLS)
    sheet.text("\uf041\uf042\uf0e9", (40, 92), 10.0, family=SYMBOLS)
    sheet.text((2, 3, 2), (84, 92), 10.0, options=ADVANCE, family=SYMBOLS, step=(7, 0))
    # A face with instructions, which lengthen advances.
    for column, hint in enumerate((FITTED, SMOOTH_FITTED, CLEAR, UNFITTED)):
        sheet.hint(hint)
        sheet.text("ABCD", (2 + 32 * column, 112), 9.0, family=STATE)
        matrix = turn(10 * column) if hint != CLEAR else None
        sheet.text("ABCD", (2 + 32 * column, 124), 11.0, family=STATE, matrix=matrix)


def synthetic(sheet):
    """Bold made from the regular face, in each smoothing, by position and laid out, and a path of bold italic.

    Smoothed italic and turned glyphs are left out: their edges differ from
    GDI+'s by a fringe pixel, while their places do not. Italic does not change
    advances, which the sheets of advances and styles check.
    """
    hints = SYSTEM, SMOOTH_FITTED, SMOOTH, CLEAR
    for row, hint in enumerate(hints):
        sheet.hint(hint)
        x, y = 2, 11 + 22 * row
        sheet.text("ABBA", (x, y), 8.5, style=BOLD)
        sheet.text("AB", (x, y + 10), 12.6, style=BOLD, color=HALF_BLUE)
        sheet.text("B", (x + 30, y + 10), 10.0, style=BOLD)
        sheet.text("BABBA", (44, y + 4), 11.3, style=BOLD, color=HALF_RED)
    sheet.hint(SMOOTH)
    string(sheet, "AB BA", (2, 92, 60, 14), 10.0, 0, style=BOLD)
    sheet.hint(SMOOTH_FITTED)
    string(sheet, "BAB", (64, 92, 60, 14), 10.0, 0, style=BOLD)
    sheet.hint(SMOOTH)
    sheet.text("A", (-160.0, 590.0), 600.0, style=BOLD | ITALIC, color=HALF_RED)


SHEETS = {
    "sizes": sizes,
    "units": units,
    "positions": positions,
    "advances": advances,
    "matrices": matrices,
    "turned-advances": turned_advances,
    "sheared-advances": sheared_advances,
    "vertical": vertical,
    "styles": styles,
    "large": large,
    "refused": refused,
    "brushes": brushes,
    "hints": hints,
    "synthetic": synthetic,
}
OPTIONS = {"units": {"dpi": (120, 60)}}


def cases():
    for name, draw in SHEETS.items():
        sheet = Sheet(**OPTIONS.get(name, {}))
        draw(sheet)
        yield f"emfplus-text-{name}", picture(sheet)
