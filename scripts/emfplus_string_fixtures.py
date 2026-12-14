"""EMF+ fixtures for text that GDI+ lays out, ``DrawString``, without smoothing.

The font is that of emfplus_text_fixtures.py: A is 0.6 em wide, B 0.45 and a
space 0.3. Sheets about ligatures, kerning, dashes and spaces use that of
kerning_font.py. Most cells show their layout rectangle by its corners.
"""

from emfplus_fixtures import picture
from emfplus_text_fixtures import (
    BLACK,
    BOLD,
    FITTED,
    HALF_BLUE,
    HALF_RED,
    ITALIC,
    RED,
    UNFITTED,
    Sheet,
    patterns,
    turn,
)
from kerning_font import FAMILY as KERNED
from test_font import FAMILY

from pillow_wmf.emfplus.constants import FontStyle, HotkeyPrefix, StringAlignment, StringTrimming, WrapMode
from pillow_wmf.emfplus.constants import StringFormatFlag as Flag
from pillow_wmf.emfplus.drawing import DrawString, FillRects
from pillow_wmf.emfplus.fixed import (
    Restore,
    Save,
    SetClipRect,
    SetCompositingMode,
    SetRenderingOrigin,
    SetWorldTransform,
)
from pillow_wmf.emfplus.objects import StringFormat

NEAR, CENTER, FAR = StringAlignment.NEAR, StringAlignment.CENTER, StringAlignment.FAR
HINTS = FITTED, UNFITTED
GREEN = 0xFF40C040
UNDERLINE, STRIKEOUT = FontStyle.UNDERLINE, FontStyle.STRIKEOUT
NONE = 255  # An index without an object.
FIRST_FORMAT = 32


class StringSheet(Sheet):
    """Formats are defined where they are first used, too, after the fonts."""

    def __init__(self, **options):
        super().__init__(**options)
        self.formats = {}

    def format(self, **fields):
        if not fields:
            return NONE
        key = tuple(sorted(fields.items()))
        if key not in self.formats:
            assert len(self.formats) < 31
            self.formats[key] = self.define(FIRST_FORMAT + len(self.formats), StringFormat(**fields))
        return self.formats[key]

    def string(self, text, rect, size, *, color=BLACK, corners=True, style=0, family=FAMILY, brush=None, **format):
        """Text in a rectangle. Without ``format`` there is no format object."""
        x, y, width, height = rect
        if corners:
            right, bottom = x + width, y + height
            marks = [(u, v, 1, 1) for u in (x - 1, right) for v in (y - 1, bottom)]
            self.add(FillRects(GREEN, tuple(marks), color_brush=True))
        font = self.font(size, style=style, family=family)
        paint = color if brush is None else brush
        self.add(DrawString(paint, self.format(**format), rect, text, font=font, color_brush=brush is None))


def line(sheet):
    """A line without a format: the margins, and whole pixels that add up to the unrounded length."""
    y = 0.0
    for size in (4.0, 6.3, 7.5, 9.0, 10.6, 12.0, 14.0, 17.0):
        for x, hint in enumerate(HINTS):
            sheet.hint(hint)
            sheet.string("ABBA BA A", (64 * x, y, 0, 0), size, corners=False)
        y += size * 1.35 + 2


def alignment(sheet):
    """Both alignments of one line, with and without a rectangle, and with unequal margins."""
    for index in range(9):
        across, down = (NEAR, CENTER, FAR)[index % 3], (NEAR, CENTER, FAR)[index // 3]
        rect = (2 + 42 * index % 126, 2 + index // 3 * 22, 39, 19)
        sheet.hint(HINTS[index % 2])
        sheet.string("AB A", rect, 10.3, alignment=across, line_alignment=down)
    for index, across in enumerate((NEAR, CENTER, FAR)):
        for row, hint in enumerate(HINTS):
            sheet.hint(hint)
            margins = {"leading_margin": (0.0, 0.5, 0.1)[index], "trailing_margin": (0.4, 0.2, 0.0)[index]}
            sheet.string("BABA", (2 + 42 * index, 70 + 15 * row, 39, 12), 9.7, alignment=across, **margins)
            sheet.string("BA", (64, 100 + 14 * row, 0, 0), 11.2, alignment=across, line_alignment=across)


def fitting(sheet):
    """Lines whose hinted length is far from the unrounded one, at sizes where advances round up or down."""
    texts = "BBBBBBBB", "AAAAAA", "B B B B B", "A A A A"
    for row, size in enumerate((5.6, 6.6, 7.8, 8.8)):
        for column, text in enumerate(texts):
            rect = (1 + 32 * column, 1 + 15 * row, 30, 12)
            sheet.string(text, rect, size, corners=False, flags=Flag.NO_WRAP | Flag.NO_CLIP, trimming=0)
    for row, (across, tracking) in enumerate(((CENTER, 1.0), (FAR, 1.0), (NEAR, 1.2), (CENTER, 0.8), (FAR, 1.5))):
        sheet.string("BAB BAB", (4, 62 + 13 * row, 52, 11), 8.6, alignment=across, tracking=tracking)
        if row % 2 == 0:
            sheet.string("BBBB\nAAA", (70, 62 + 13 * row, 52, 24), 6.6, alignment=across, tracking=tracking)


def breaking(sheet):
    """Lines that end at blanks, hyphens and line ends, or within a word without any."""
    cells = (
        ("AB BA AB BA", 34, 0),
        ("AB-BA-AB", 30, 0),
        ("ABABABAB", 28, 0),
        ("AB\nBA\r\n\nB", 38, 0),
        ("A  B   A    B", 22, 0),
        ("  AB   \n A", 24, 0),
        ("A(B) B/A", 24, 0),
        ("BBB A", 22, Flag.MEASURE_TRAILING_SPACES),
    )
    for index, (text, width, flags) in enumerate(cells):
        flags |= Flag.NO_FONT_FALLBACK  # The font has none of the other characters.
        for row, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + index % 4 * 32, 2 + 64 * row + index // 4 * 32, width - 4, 28)
            sheet.string(text, rect, 6.4, alignment=(NEAR, CENTER, FAR)[index % 3], flags=flags)


def spacing(sheet):
    """The height of lines at fractions of pixels, and their place under each line alignment."""
    for index, size in enumerate((5.3, 6.1, 7.25, 8.9)):
        for row, down in enumerate((NEAR, CENTER, FAR)):
            sheet.hint(HINTS[(index + row) % 2])
            rect = (2 + 32 * index, 2 + 42 * row, 27, 37)
            sheet.string("AB\nB\nA", rect, size, line_alignment=down, flags=Flag.NO_CLIP)


def limits(sheet):
    """What becomes of text that is too long or too high."""
    flags = 0, Flag.LINE_LIMIT, Flag.NO_CLIP, Flag.NO_WRAP, Flag.NO_WRAP | Flag.NO_CLIP, Flag.NO_FIT_BLACK_BOX
    for index, flag in enumerate(flags):
        for row, trimming in enumerate((StringTrimming.NONE, StringTrimming.CHARACTER, StringTrimming.WORD)):
            rect = (2 + 21 * index, 4 + 42 * row, 17, 22)
            sheet.string("BAB AB BABA", rect, 8.0, flags=flag, trimming=trimming)


def trimming(sheet):
    """The ellipsis is three dots, as the font has no character for it, and these the glyph for missing ones."""
    ways = StringTrimming.ELLIPSIS_CHARACTER, StringTrimming.ELLIPSIS_WORD, StringTrimming.CHARACTER
    for index, way in enumerate(ways):
        for row, (width, flags) in enumerate(((37, 0), (37, Flag.NO_WRAP), (20, 0), (12, Flag.NO_WRAP))):
            # Without font fallback GDI+ draws what is missing as glyph 0.
            flags |= Flag.NO_FONT_FALLBACK
            sheet.hint(HINTS[row // 2])
            rect = (2 + 42 * index, 2 + 31 * row, width, 24)
            sheet.string("AB BAB ABAB A", rect, 7.5, trimming=way, flags=flags, alignment=index)


def tabs(sheet):
    """Tab stops, and what repeats after them. The last rows have one beyond the rectangle, and none at all."""
    rows = (
        {},
        {"tab_stops": (14.0, 20.5), "first_tab_offset": 0.0},
        {"tab_stops": (9.0,), "first_tab_offset": 6.5},
        {"first_tab_offset": 17.0},
        {"tab_stops": (10.0, 100.0), "first_tab_offset": 0.0},
        {"first_tab_offset": 0.0},
    )
    for row, fields in enumerate(rows):
        sheet.hint(HINTS[row % 2])
        sheet.string("A\tB\tA\t\tB", (3, 2 + 21 * row, 70, 18), 6.0, **fields)
        sheet.string("AB\tBA B\nB\tA", (82, 2 + 21 * row, 42, 18), 5.2, **fields)


def styles(sheet):
    """Underlines and strikeouts run from the first character to the last one that is not blank."""
    for index, style in enumerate((UNDERLINE, STRIKEOUT, UNDERLINE | STRIKEOUT, UNDERLINE | BOLD, UNDERLINE | ITALIC)):
        for x, hint in enumerate(HINTS):
            sheet.hint(hint)
            sheet.string(
                "AB BA  ", (2 + 64 * x, 1 + 13 * index, 60, 12), 8.5, style=style, color=HALF_BLUE, corners=False
            )
    for index, flags in enumerate((0, Flag.MEASURE_TRAILING_SPACES)):
        sheet.string("BA AB \tB\nA  B ", (2 + 64 * index, 70, 55, 28), 8.2, style=UNDERLINE, flags=flags)
    for index, prefix in enumerate((HotkeyPrefix.NONE, HotkeyPrefix.SHOW, HotkeyPrefix.HIDE, HotkeyPrefix.SHOW)):
        flags = Flag.NO_FONT_FALLBACK
        text = ("A&BA", "A&BA", "A&BA", "B&AB&&A &B")[index]
        sheet.string(text, (1 + 32 * index, 102, 30, 24), 7.6, hotkey_prefix=prefix, flags=flags, corners=False)


def vertical(sheet):
    """Vertical lines go from the left to the right."""
    for index, (across, down) in enumerate(((NEAR, NEAR), (CENTER, CENTER), (FAR, FAR), (NEAR, FAR))):
        for row, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + 32 * index, 2 + 64 * row, 27, 56)
            style = UNDERLINE if row else 0
            flags = Flag.DIRECTION_VERTICAL
            sheet.string("AB BA ABB", rect, 8.4, alignment=across, line_alignment=down, flags=flags, style=style)


def transforms(sheet):
    """One line under an upright transform takes the short way, all others are blocks."""
    matrices = (
        (1.5, 0.0, 0.0, 1.0, 0.0, 0.0),
        (1.0, 0.0, 0.0, 1.7, 0.0, 0.0),
        (1.0, 0.0, 0.0, -1.0, 0.0, 14.0),
        (-1.0, 0.0, 0.0, 1.0, 26.0, 0.0),
        turn(90)[:4] + (30.0, 0.0),
        turn(30)[:4] + (14.0, 0.0),
        turn(-90)[:4] + (0.0, 28.0),
        (1.0, 0.0, 0.5, 1.0, 0.0, 0.0),
    )
    for index, matrix in enumerate(matrices):
        x, y = 2 + index % 4 * 32, 2 + index // 4 * 64
        *linear, dx, dy = matrix
        for row in range(2):
            sheet.hint(HINTS[row])
            sheet.add(Save(0), SetWorldTransform((*linear, x + dx, y + dy + 32 * row)))
            text = ("ABA", "AB\nB A")[index % 2]
            sheet.string(text, (0, 0, 0, 0), 7.3, corners=False, color=(BLACK, RED)[row], flags=Flag.NO_CLIP)
            sheet.add(Restore(0))


def large(sheet):
    """Glyphs too large for bitmaps become paths, with lines of their own."""
    sheet.string("B", (-350, -690, 0, 0), 900.0, corners=False, color=HALF_RED, style=UNDERLINE)
    for index, (text, flags) in enumerate((("AB", 0), ("A\nB", Flag.NO_CLIP))):
        sheet.add(Save(0), SetWorldTransform((0.02, 0.0, 0.0, 0.02, 4 + 60 * index, 4)))
        sheet.string(text, (0, 0, 2600, 1400), 1100.0, corners=False, flags=flags, color=HALF_BLUE, style=STRIKEOUT)
        sheet.add(Restore(0))


def ranges(sheet):
    """Measurable ranges cut a line into parts that are adjusted to the unrounded length one by one."""
    for row, size in enumerate((5.6, 6.6, 7.8, 8.8, 9.6)):
        for column, parts in enumerate(((), ((0, 3), (5, 4)), ((2, 5),))):
            rect = (2 + 42 * column, 2 + 25 * row, 38, 22)
            sheet.string("BAB ABBA AB", rect, size, ranges=parts, alignment=column)


def kerning(sheet):
    """Kerning counts at every size, for whole pixels by itself, and with the offsets of some glyphs.

    Without it, or with that of the ``kern`` table, A and B would be further apart or overlap.
    """
    texts = "TAToA\nVAVA B", "AVA\nlll BoB", "To AB\n\u0413\u0414 TA"
    for row, size in enumerate((6.3, 7.5, 8.6, 10.4)):
        for column, text in enumerate(texts):
            sheet.hint(HINTS[(row + column) % 2])
            rect = (2 + 42 * column, 2 + 30 * row, 39, 27)
            sheet.string(text, rect, size, family=KERNED, alignment=column, corners=False)


def ligatures(sheet):
    """One glyph for several characters, several for one, and others in some places."""
    for row, hint in enumerate(HINTS):
        sheet.hint(hint)
        for index, text in enumerate(
            ("affi fi ff\nfif", "oxxxo\nxx x", "\u00e6\u00e6 o\u00e6\nVo\u00e6", "ooffio\nAfi")
        ):
            rect = (2 + 64 * (index % 2), 2 + 64 * row + 31 * (index // 2), 59, 28)
            text = text.replace("a", "A")
            style = UNDERLINE if index % 2 else 0
            sheet.string(text, rect, 9.3, family=KERNED, alignment=index % 3, style=style)


def dashes(sheet):
    """Lines end after dashes, never beside no-break spaces and hyphens, and at spaces of any width."""
    cells = (
        "AB\u2013BA\u2014AB",
        "AB\u2014\u2014\u2014BA",
        "AB \u2013 BA \u2014",
        "A B\u00a0A\u00a0B A",
        "A\u2011B A\u2011B",
        "AB\u2003BA\u2002AB",
        "AB\u2009\u2009BA\u2009 AB",
        "ToV\u00a0V\u2014B\u2014VA",
    )
    for index, text in enumerate(cells):
        for row, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + index % 4 * 32, 2 + 64 * row + index // 4 * 32, 27, 29)
            sheet.string(text, rect, 6.7, family=KERNED, alignment=(NEAR, FAR, CENTER)[index % 3])


def shaped_lines(sheet):
    """Kerned words that just fit or do not, ligatures at the end of a line, and an ellipsis within them."""
    flags = Flag.NO_FONT_FALLBACK
    for index in range(6):
        sheet.hint(HINTS[index % 2])
        sheet.string("VAVAV AVAVA Vo", (2 + 21 * index, 2, 33 + 1.2 * index - 16, 30), 6.1, family=KERNED, flags=flags)
        sheet.string("ofofifofi", (2 + 21 * index, 35, 11.5 + 1.3 * index, 30), 7.2, family=KERNED, flags=flags)
    for index, trimming in enumerate((StringTrimming.CHARACTER, StringTrimming.ELLIPSIS_CHARACTER)):
        for column in range(4):
            sheet.hint(HINTS[column % 2])
            rect = (2 + 32 * column, 69 + 16 * index, 20 + 2.5 * column, 10)
            sheet.string("TAffiVAToB", rect, 7.0, family=KERNED, flags=flags | Flag.NO_WRAP, trimming=trimming)
    for index, text in enumerate(("T&AB&A V", "o&ffi&fi", "VA&&VAV&", "T&o\u2014&B")):
        sheet.hint(HINTS[index % 2])
        options = {"hotkey_prefix": HotkeyPrefix.SHOW, "ranges": ((0, 2), (3, 2)) if index > 1 else ()}
        sheet.string(text + "\nA", (2 + 32 * index, 102, 29, 24), 7.8, family=KERNED, flags=flags, **options)


def brushes(sheet):
    """Glyphs in other brushes than solid ones. The lines are strokes, which tell the brush their bounds."""
    for row in range(4):
        sheet.hint(HINTS[row % 2])
        for column in range(4):
            x, y = 32.0 * column, 32.0 * row
            index = sheet.define(FIRST_FORMAT - 1, patterns(x, y, wrap=WrapMode.TILE)[column])
            sheet.add(Save(0), SetRenderingOrigin(row, column), SetCompositingMode(mode=column % 2 if row == 2 else 0))
            rect = (x + 3, y + 2, 25, 27)
            if row == 0:  # One line, which overlaps itself.
                options = {"style": UNDERLINE | STRIKEOUT | BOLD, "tracking": 0.6}
                sheet.string("ABB", (x - 1, y + 2, 0, 0), 18.0, corners=False, brush=index, **options)
            elif row == 1:  # Two lines, cut by the rectangle.
                sheet.string("BA\nAB", rect, 16.5, style=UNDERLINE | STRIKEOUT, brush=index)
            elif row == 2:
                flags = Flag.NO_FONT_FALLBACK
                sheet.string("&BA\n&AB", rect, 12.0, style=BOLD, brush=index, flags=flags, hotkey_prefix=1)
            else:  # A path, which is a fill, and its thick line.
                sheet.add(SetClipRect((x + 1, y + 1, 30, 30), combine=0))
                sheet.string("B", (x - 395, y - 732, 0, 0), 880.0, corners=False, style=UNDERLINE, brush=index)
            sheet.add(Restore(0))


SHEETS = {
    "line": line,
    "alignment": alignment,
    "fitting": fitting,
    "breaking": breaking,
    "spacing": spacing,
    "limits": limits,
    "trimming": trimming,
    "tabs": tabs,
    "styles": styles,
    "vertical": vertical,
    "transforms": transforms,
    "large": large,
    "ranges": ranges,
    "kerning": kerning,
    "ligatures": ligatures,
    "dashes": dashes,
    "shaped-lines": shaped_lines,
    "brushes": brushes,
}


def cases():
    for name, draw in SHEETS.items():
        sheet = StringSheet()
        draw(sheet)
        yield f"emfplus-string-{name}", picture(sheet)
