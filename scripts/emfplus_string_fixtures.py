"""EMF+ fixtures for text that GDI+ lays out, ``DrawString``, without smoothing.

The font is that of emfplus_text_fixtures.py: A is 0.6 em wide, B 0.45 and a
space 0.3. Sheets about ligatures, kerning, dashes and spaces use that of
kerning_font.py, and those about right-to-left text the fonts for GDI's and one
more of kerning_font.py. Most cells show their layout rectangle by its corners.
"""

from functools import partial
from itertools import product

from across_font import FACES
from arabic_font import FAMILY as ARABIC
from arabic_font import LEGACY_FAMILY as LEGACY
from arabic_font import MARKS_FAMILY as JOINED
from arabic_font import NUMBERS_FAMILY
from bidi_font import FAMILY as BIDI
from cff_font import FAMILY as CFF
from cff_font import HALVES_FAMILY as CFF_HALVES
from cff_font import STEMS_FAMILY as CFF_STEMS
from dbcs_cases import EXTENDED_FAMILY as EASTERN
from direction_font import CURVED_POSTSCRIPT_FAMILY
from emfplus_fixtures import picture
from emfplus_text_fixtures import (
    ADVANCE,
    BLACK,
    BOLD,
    CHARACTERS,
    CLEAR,
    FITTED,
    HALF_BLUE,
    HALF_RED,
    ITALIC,
    RED,
    SMOOTH,
    SMOOTH_FITTED,
    UNFITTED,
    Sheet,
    patterns,
    turn,
)
from indic_font import (
    DEVANAGARI,
    INDIC,
    INDIC_ALTERNATES,
    INDIC_MORE,
    INDIC_POSITIONS,
    INDIC_SIGNS,
    INDIC_WIDTHS,
    OLD_DEVANAGARI,
    PLAIN_SCRIPTS,
    SIGNS,
    sign_texts,
)
from joining_fonts import NKO_FAMILY, SYRIAC_ARABIC_FAMILY, SYRIAC_FAMILY
from kerning_font import (
    ASTRAL,
    CLUSTERS,
    CLUSTERS_LETTERS,
    CLUSTERS_PAIRS,
    CONJUNCTS,
    CONTROLS,
    DELETED,
    DELETION,
    DELETIONS,
    FALLBACK,
    GAPS,
    HANGUL_MORE,
    HEBREW,
    HYPHENS,
    HYPHENS_DASH,
    HYPHENS_LARGE,
    HYPHENS_NOTDEF,
    KHMER_MYANMAR,
    KHMER_WITH_GDEF,
    KHMER_WITHOUT_GDEF,
    MARKS,
    PLAIN_MARKS,
    PLAIN_THAANA,
    RETURNS,
    SPACED_INKED,
    SPECIALS,
    SYLLABICS,
    THAANA,
    TURNED_ALTERNATE,
    TURNED_ARABIC,
    TURNED_DELETION,
    UNIVERSAL,
    UPRIGHT,
    UPRIGHT_ANCHORS,
    UPRIGHT_CFF,
    UPRIGHT_HEIGHTS,
    UPRIGHT_JOINS,
    UPRIGHT_PLAIN_CFF,
    UPRIGHT_POSITIONS,
    UPRIGHT_VERT,
    UPRIGHT_WIDTHS,
    VERT_FONTS,
    WHOLE_CLUSTERS,
)
from kerning_font import FAMILY as KERNED
from kerning_font import HANGUL as HANGUL_FAMILY
from letters_font import FAMILY as LETTERS
from letters_font import LETTERS as ALL
from stem_font import FAMILY as BARS
from stem_font import FORCED_FAMILY as FORCED
from stem_font import LETTERS_FAMILY as HINTED
from stem_font import STROKES_FAMILY as STROKES
from style_font import CURVED, DRAWN, DRAWN_BENT, GROUPED, MADE, PAIRED, WEIGHTS
from test_font import FAMILY
from thai_font import LAO, PLAIN_THAI, THAI
from vertical_font import LARGE as LARGE_BOX

from pillow_wmf.emfplus.constants import (
    DriverStringOption,
    FontStyle,
    HotkeyPrefix,
    StringAlignment,
    StringTrimming,
    WrapMode,
)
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
SMOOTHED = SMOOTH, SMOOTH_FITTED, CLEAR
GREEN = 0xFF40C040
# Text without margins, on the pixels of its place.
TIGHT = {"leading_margin": 0.0, "trailing_margin": 0.0, "tracking": 1.0, "trimming": 0, "corners": False}
UNDERLINE, STRIKEOUT = FontStyle.UNDERLINE, FontStyle.STRIKEOUT
NONE = 255  # An index without an object.
FIRST_FORMAT = 32
LEFTWARD, VERTICAL = Flag.DIRECTION_RIGHT_TO_LEFT, Flag.DIRECTION_VERTICAL
# The letters that the fonts have: in Hebrew alef, bet, gimel, vav and lamed, in Arabic alef, beh, heh and lam.
READ = str.maketrans("abgvlxyhm", "\u05d0\u05d1\u05d2\u05d5\u05dc\u0627\u0628\u0647\u0644")
ZWSP, ZWNJ, ZWJ, LRM, RLM, LRE, PDF, NO_BREAK = "\u200b\u200c\u200d\u200e\u200f\u202a\u202c\ufeff"
GRAVE, ACUTE, DOT_BELOW, RING = "\u0300\u0301\u0323\u20dd"
SHIN, SHIN_DOT, DAGESH, HOLAM, QAMATS, PATAH = "\u05e9\u05c1\u05bc\u05b9\u05b8\u05b7"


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


def directions(sheet):
    """Hebrew, Latin, numbers and brackets on one line that is read from the left, and from the right."""
    texts = (
        ("ab (ba) 12, AB", 7.3),
        ("AB ab ba 1.2 BA", 6.8),
        ("12 ab,AB (a)", 8.4),
        ("ba 3+4 |a(AB)b|", 6.3),
        ("A (b) B", 9.4),
        ("((b) 1(2) a)", 7.1),
    )
    for row, (text, size) in enumerate(texts):
        for column, flags in enumerate((0, LEFTWARD)):
            for line, hint in enumerate(HINTS):
                sheet.hint(hint)
                rect = (2 + 64 * column, 2 + 21 * row + 10 * line, 59, 8)
                options = {"flags": flags | Flag.NO_WRAP | Flag.NO_CLIP, "trimming": 0} if flags or row % 2 else {}
                sheet.string(text.translate(READ), rect, size, family=BIDI, corners=not line, **options)


def reading_alignment(sheet):
    """Near is where the reading begins, though the margins stay where they are."""
    for column, flags in enumerate((0, LEFTWARD)):
        for row, across in enumerate((NEAR, CENTER, FAR)):
            for line, text in enumerate(("ab A", "AB", "a 12.")):
                sheet.hint(HINTS[(line + row) % 2])
                rect = (2 + 64 * column, 2 + 30 * row + 10 * line, 59, 8)
                sheet.string(text.translate(READ), rect, 7.3 + 0.4 * line, family=BIDI, alignment=across, flags=flags)
        for row, (leading, trailing) in enumerate(((0.0, 1.1), (0.9, 0.0), (0.3, 0.3))):
            for index, across in enumerate((NEAR, FAR)):
                rect = (2 + 64 * column + 31 * index, 93 + 11 * row, 28, 9)
                margins = {"leading_margin": leading, "trailing_margin": trailing}
                sheet.string("bA".translate(READ), rect, 7.7, family=BIDI, alignment=across, flags=flags, **margins)


def reading_breaks(sheet):
    """Parts that are read the other way go on in the next line, and end before what does not fit."""
    cells = (
        ("ab ba ab ba", 27, 0),
        ("AB ab ba AB b", 27, 0),
        ("ab AB BA 12 a", 27, 0),
        ("b 12 34 56 a", 22, 0),
        ("A abababa", 25, 0),
        ("ABbabababAB", 25, 0),
        ("ab  ba   A  b ", 20, Flag.MEASURE_TRAILING_SPACES),
        ("a(ab) (A)b\nA b", 22, 0),
    )
    for index, (text, width, flags) in enumerate(cells):
        for row, leftward in enumerate((0, LEFTWARD)):
            sheet.hint(HINTS[(index + row) % 2])
            rect = (2 + index % 4 * 32, 2 + 64 * row + index // 4 * 32, width, 29)
            options = {"alignment": (NEAR, FAR, CENTER)[index % 3], "flags": flags | leftward}
            sheet.string(text.translate(READ), rect, 5.9, family=BIDI, **options)


def reading_details(sheet):
    """Tabs, an ellipsis, lines under and through text, hotkeys, and measurable ranges."""
    for column, flags in enumerate((0, LEFTWARD)):
        x = 2 + 64 * column
        stops = {"tab_stops": (15.0, 10.0), "first_tab_offset": 2.0}
        sheet.hint(HINTS[column])
        sheet.string("a\tAB\tb\tba".translate(READ), (x, 2, 59, 9), 6.4, family=BIDI, flags=flags, **stops)
        for index, trimming in enumerate((StringTrimming.ELLIPSIS_CHARACTER, StringTrimming.ELLIPSIS_WORD)):
            for row, text in enumerate(("ab A ab ba", "AB ab 12 B")):
                rect = (x + 31 * index, 14 + 11 * row, 27, 9)
                options = {"trimming": trimming, "flags": flags | Flag.NO_WRAP, "family": BIDI}
                sheet.string(text.translate(READ), rect, 6.3, **options)
        for row, style in enumerate((UNDERLINE, STRIKEOUT, UNDERLINE)):
            text = ("ab A 12 ", "AB  ba", "ab ab ab b")[row].translate(READ)
            rect = (x, 37 + 11 * row, 59 - 30 * (row // 2), 9 + 9 * (row // 2))
            sheet.string(text, rect, 7.1, family=BIDI, style=style, color=HALF_BLUE, flags=flags)
        for row, text in enumerate(("a&b A&B", "A&1 &a&&b")):
            options = {"hotkey_prefix": HotkeyPrefix.SHOW, "flags": flags | Flag.NO_FONT_FALLBACK}
            sheet.string(text.translate(READ), (x, 82 + 11 * row, 59, 9), 7.4, family=BIDI, **options)
        for row, parts in enumerate((((0, 2), (4, 3)), ((1, 4),))):
            rect = (x, 104 + 11 * row, 59, 9)
            sheet.string("aba bba AB".translate(READ), rect, 7.6, family=BIDI, ranges=parts, flags=flags)


def reading_transforms(sheet):
    """Vertical lines, the first one of them on the right, turned and mirrored text, and paths."""
    for index, flags in enumerate((VERTICAL, VERTICAL | LEFTWARD)):
        for row, (across, down) in enumerate(((NEAR, NEAR), (FAR, CENTER))):
            sheet.hint(HINTS[row])
            rect = (2 + 32 * index, 2 + 64 * row, 27, 58)
            options = {"alignment": across, "line_alignment": down, "flags": flags, "family": BIDI}
            sheet.string("ab AB (b)\nA ab".translate(READ), rect, 8.3, style=UNDERLINE, **options)
    matrices = turn(90)[:4] + (30.0, 2.0), (-1.0, 0.0, 0.0, 1.0, 30.0, 2.0), turn(30)[:4] + (16.0, 2.0)
    for index, matrix in enumerate(matrices):
        x, y = 64 + index % 2 * 32, index // 2 * 40
        *linear, dx, dy = matrix
        sheet.hint(HINTS[index % 2])
        sheet.add(Save(0), SetWorldTransform((*linear, x + dx, y + dy)))
        options = {"flags": Flag.NO_CLIP | (LEFTWARD if index == 1 else 0), "family": BIDI, "corners": False}
        sheet.string("ab A1".translate(READ), (0, 0, (34, 26, 0)[index], 0), 7.5, **options)
        sheet.add(Restore(0))
    for index, flags in enumerate((0, LEFTWARD)):
        sheet.add(Save(0), SetWorldTransform((0.02, 0.0, 0.0, 0.02, 66, 82 + 22 * index)))
        options = {"style": UNDERLINE, "color": HALF_BLUE, "flags": flags, "tracking": 1.0 + 0.2 * index}
        sheet.string("ab A".translate(READ), (0, 0, 2900, 1000), 1000.0, family=HEBREW, corners=False, **options)
        sheet.add(Restore(0))


def hebrew(sheet):
    """Ink beside the glyphs, which the margins have to make room for, a ligature, and kerning."""
    texts = "abg gva", "alal bg", "A gv vb", "a(vb)\u2013B"
    for row, text in enumerate(texts):
        for column, size in enumerate((6.4, 7.7, 9.2)):
            for line, flags in enumerate((0, LEFTWARD)):
                sheet.hint(HINTS[(row + column) % 2])
                rect = (2 + 42 * column, 2 + 22 * row + 10 * line, 38, 9)
                options = {"alignment": (NEAR, CENTER, FAR)[column], "flags": flags | Flag.NO_WRAP | Flag.NO_CLIP}
                sheet.string(text.translate(READ), rect, size, family=HEBREW, corners=not line, trimming=0, **options)
    for index, (leading, trailing) in enumerate(((0.0, 0.0), (0.05, 0.3), (0.3, 0.02))):
        rect = (2 + 42 * index, 92, 38, 34)
        options = {"leading_margin": leading, "trailing_margin": trailing, "flags": LEFTWARD * (index % 2)}
        options["trimming"] = StringTrimming.ELLIPSIS_CHARACTER
        text = "abal bgbg alb\u2013ab (ab) gvgvgv bab a"
        sheet.string(text.translate(READ), rect, 8.3, family=HEBREW, alignment=index, **options)


def arabic(sheet):
    """Letters that join, also where a line ends between them, and do not come apart to fill a line."""
    texts = "yhyy mxy", "hhh yx 12", "A yhm\u060c mx", "\u0661\u0662 yy\u0640y"
    for row, text in enumerate(texts):
        for column, family in enumerate((ARABIC, JOINED)):
            for line, flags in enumerate((0, LEFTWARD)):
                sheet.hint(HINTS[line])
                rect = (2 + 64 * column, 1 + 22 * row + 11 * line, 59, 10)
                options = {"flags": flags, "alignment": (NEAR, FAR, CENTER)[row % 3], "family": family}
                sheet.string(text.translate(READ), rect, 7.2 + 0.35 * row, corners=not line, **options)
    for index, (text, width) in enumerate(
        (("yhyhyhyhy", 15), ("yh A hy mxmx", 22), ("hhyyhhy yhh", 17), ("mxyhmx", 10))
    ):
        for row, flags in enumerate((0, LEFTWARD)):
            sheet.hint(HINTS[(index + row) % 2])
            rect = (2 + 32 * index, 91 + 19 * row, width, 17)
            sheet.string(text.translate(READ), rect, 5.2, family=(ARABIC, JOINED)[index // 2], flags=flags)


def legacy(sheet):
    """Arabic letters and Hebrew points in a font without OpenType layout. Each presentation form has a bar of its own.

    Arabic is written with its letters, with marks, and with presentation forms themselves; Hebrew with points
    that the font has, and with letters and points that it also has in one character.
    """
    beh, lam, alef, heh, tatweel, fatha, kasra = "\u0628\u0644\u0627\u0647\u0640\u064e\u0650"
    arabic = (
        beh + lam + beh,
        lam + alef + " " + beh + lam + alef,
        heh + heh + heh + " " + heh,
        beh + fatha + beh + kasra + " " + beh + tatweel + beh,
        "\ufe91\ufee0\ufe90 \ufefb",
        alef + heh + lam + alef,
    )
    bet, vav, lamed, final_mem = "\u05d1\u05d5\u05dc\u05dd"
    hebrew = (
        bet + QAMATS + DAGESH,
        SHIN + SHIN_DOT + lamed + vav + HOLAM + final_mem,
        bet + DAGESH + " " + SHIN + SHIN_DOT,
        "\u05d0" + PATAH + bet + QAMATS,
    )
    for row, text in enumerate((*arabic, *hebrew)):
        for column, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + 64 * column, 1 + 12.6 * row, 60, 11)
            sheet.string(text, rect, 9.5, family=LEGACY, corners=False, flags=LEFTWARD * (row % 2))


def formatting(sheet):
    """Direction marks, joiners and others have no width, though the font has boxes for them, but change what is beside.

    Only U+202A shows its box, or all if the format asks for it.
    """
    alef, bet = "\u05d0\u05d1"
    texts = (
        f"A {alef}(1){RLM} {bet}.",
        f"{alef}{bet}.{LRM} A",
        f"a{alef}){LRM}({bet}a",
        f"fi f{ZWNJ}i f{ZWJ}i",
        f"A{LRE}a{alef}{PDF}{bet}a",
    )
    for row, text in enumerate(texts):
        for column, flags in enumerate((0, LEFTWARD)):
            for line, hint in enumerate(HINTS):
                sheet.hint(hint)
                rect = (2 + 64 * column, 2 + 18 * row + 9 * line, 59, 8)
                sheet.string(text, rect, 7.6 + 0.3 * row, family=MARKS, corners=not line, flags=flags | Flag.NO_CLIP)
    show = Flag.DISPLAY_FORMAT_CONTROL
    cells = (
        (f"aAa{ZWSP}aAa{ZWSP}a", MARKS, 0),
        (f"aA {NO_BREAK}aA{NO_BREAK} aA", MARKS, 0),
        (f"a{LRM}A{ZWNJ}a {RLM}a", MARKS, show),
        (f"yy{ZWNJ}yy{ZWJ} hy".translate(READ), ARABIC, LEFTWARD),
    )
    for index, (text, family, flags) in enumerate(cells):
        sheet.hint(HINTS[index % 2])
        sheet.string(text, (2 + 32 * index, 94, 26, 31), 7.3, family=family, flags=flags, alignment=index % 3)


def marks(sheet):
    """Marks above and below letters, or with them as one character of the font, and without OpenType layout."""
    texts = (
        f"a{GRAVE}a{DOT_BELOW}A{ACUTE}a",
        f"a{ACUTE} A{GRAVE}{ACUTE}{DOT_BELOW}f",
        f"a{ACUTE}{DOT_BELOW}a{GRAVE}{GRAVE}A{RING}a",
        f"(A{ACUTE}) f{GRAVE}i a{RING}{ACUTE}",
    )
    for row, text in enumerate(texts):
        for column, family in enumerate((MARKS, PLAIN_MARKS)):
            for line, hint in enumerate(HINTS):
                sheet.hint(hint)
                flags = Flag.NO_WRAP | Flag.NO_CLIP
                rect = (2 + 64 * column, 1 + 22 * row + 11 * line, 59, 10)
                options = {"alignment": (NEAR, CENTER, FAR)[row % 3], "flags": flags, "trimming": 0}
                sheet.string(text, rect, 8.2 + 0.7 * row, family=family, corners=not line, **options)
    cells = (
        (f"A{ACUTE}a{GRAVE} A{DOT_BELOW}a{ACUTE}a", MARKS, {}),
        (f"A{ACUTE}A{ACUTE}A{ACUTE}A", PLAIN_MARKS, {}),
        (f"a&A{ACUTE}{GRAVE}a A", MARKS, {"hotkey_prefix": HotkeyPrefix.SHOW}),
        (f"aA{ACUTE}a{GRAVE}a", MARKS, {"trimming": StringTrimming.ELLIPSIS_CHARACTER, "flags": Flag.NO_WRAP}),
    )
    for index, (text, family, options) in enumerate(cells):
        sheet.hint(HINTS[index % 2])
        style = UNDERLINE if index == 1 else 0
        sheet.string(text, (2 + 32 * index, 92, 22, 33), 8.6, family=family, style=style, **options)


def points(sheet):
    """Hebrew points in any order, those that cannot be where they are, and the marks of Arabic."""
    alef, bet = "\u05d0\u05d1"
    texts = (
        f"{SHIN}{QAMATS}{DAGESH}{SHIN_DOT}{bet}{DAGESH} {alef}{HOLAM}",
        f"{alef}{SHIN_DOT}{bet} {QAMATS}A{PATAH}",
        f"{bet}{PATAH}{QAMATS}{PATAH}{alef}({SHIN}{SHIN_DOT})",
        f"{alef}{ACUTE}{DAGESH} {SHIN}{ZWJ}{QAMATS}",
    )
    for row, text in enumerate(texts):
        for column, flags in enumerate((0, LEFTWARD)):
            for line, hint in enumerate(HINTS):
                sheet.hint(hint)
                flags |= Flag.NO_WRAP | Flag.NO_CLIP
                rect = (2 + 64 * column, 1 + 20 * row + 10 * line, 59, 9)
                sheet.string(text, rect, 8.1 + 0.6 * row, family=MARKS, corners=not line, flags=flags, trimming=0)
    sheet.hint(FITTED)
    text = f"{bet}{DAGESH}{bet}{QAMATS} {SHIN}{SHIN_DOT}{alef}{PATAH} {alef}{alef}{HOLAM}{alef}"
    sheet.string(text, (2, 84, 22, 41), 8.4, family=MARKS, flags=LEFTWARD)
    # Alef, beh, heh and lam with fatha, kasra and shadda.
    text = "y\u0651\u064e\u0628\u0650 m\u064ex\u0650 h\u064eh\u0651 y\u0650\u0651\u064eA".translate(READ)
    for index, hint in enumerate(HINTS):
        sheet.hint(hint)
        sheet.string(text, (32 + 48 * index, 84, 42, 41), 9.7, family=JOINED, flags=LEFTWARD * index)


def paths(sheet):
    """An ellipsis before the last backslash or in the middle, and numbers for which a format asks for other digits.

    The fonts have no backslash and show glyph 0 for it.
    """
    flags = Flag.NO_FONT_FALLBACK
    texts = "AB\\BABA\\BA", "ABABBABAB", "AB\\BABABABB", "B A\\B\nAA\\BABAAB\\A"
    for row, text in enumerate(texts):
        for column, (width, options) in enumerate(((37, {}), (30, {"alignment": FAR}), (24, {"style": UNDERLINE}))):
            for line, wrap in enumerate((Flag.NO_WRAP, 0)):
                if row == 3 and line:
                    continue  # Two lines take the room of both.
                sheet.hint(HINTS[(row + column + line) % 2])
                rect = (2 + 42 * column, 1 + 21 * row + 10 * line, width, 18 if row == 3 else 8)
                options = {"trimming": StringTrimming.ELLIPSIS_PATH, "flags": flags | wrap, **options}
                sheet.string(text, rect, 6.1 + 0.4 * row, family=BIDI if row == 1 else FAMILY, **options)
    for index, (kind, language) in enumerate(((2, 0x0401), (3, 0x041E), (2, 0x0439), (1, 0x0401))):
        options = {"digit_substitution": kind, "digit_language": language, "flags": LEFTWARD * (index % 2)}
        for line, text in enumerate(("A12+3.4 B", "(+1,2, \u05d0 5)\nB")):
            sheet.hint(HINTS[line])
            rect = (2 + 64 * (index % 2), 86 + 20 * (index // 2) + 9 * line, 59, 8)
            sheet.string(text, rect, 7.3, family=BIDI, **options)


def east_asia(sheet):
    """Where lines end beside ideographs, kana, Hangul, brackets and signs, in two fonts.

    That of DBCS text has code pages of East Asia, where more characters have the rules of ideographs. Both show glyph
    0 for what they do not have.
    """
    texts = (
        "\u4e00\u3042A\uac00\u4e00\u3002\u3042\u300c\u4e00\u300d\u4e00",
        "A\u00d7A\u4e00\u201cAB\u201d\u3042",
        "\u3042\u3000\u3000\u4e00\u3063\u30fcA\u3042\uff5e\uac00\uac00",
        "\uff04A\uff05\u4e00\u2026A\u3042\uff01",
    )
    for row, text in enumerate(texts):
        for column, (width, family) in enumerate(((36, EASTERN), (24, EASTERN), (34, FAMILY))):
            sheet.hint(HINTS[(row + column) % 2])
            options = {"family": family, "flags": Flag.NO_FONT_FALLBACK, "trimming": StringTrimming.CHARACTER}
            sheet.string(text, (2 + 42 * column, 1 + 32 * row, width, 29), 6.2 + 0.3 * row, **options)


def upright(sheet):
    """Characters of East Asia stand upright in vertical text, in their cells and in the forms for it.

    The font of the first columns has vertical metrics and forms of its own, that of DBCS text has neither.
    ``DrawDriverString`` comes last.
    """
    text = "A\u4e00\u3042\u3001B\u300c\u30fc&\u4e00\u3000\u3042\uac00 B\uff21\u3001"
    for column, (family, style) in enumerate(((UPRIGHT, 0), (UPRIGHT, BOLD | UNDERLINE), (EASTERN, 0))):
        for row, hint in enumerate(HINTS):
            sheet.hint(hint)
            options = {"flags": VERTICAL | Flag.NO_FONT_FALLBACK, "hotkey_prefix": HotkeyPrefix.SHOW}
            if column == 1:
                options |= {"line_alignment": CENTER, "alignment": FAR}
            rect = (2 + 20 * column + 62 * row, 2, 18, 98)
            sheet.string(text, rect, 7.2 + 0.4 * column, family=family, style=style, **options)
    for row, hint in enumerate(HINTS):
        sheet.hint(hint)
        x, glyphs = 10 + 62 * row, CHARACTERS | DriverStringOption.VERTICAL
        sheet.text("A\u4e00\u3001\u3042B", (x, 104), 6.3, options=glyphs | ADVANCE, family=UPRIGHT)
        sheet.text("\u4e00\u3001\u30fc", (x + 30, 104), 6.3, options=glyphs, family=UPRIGHT, step=(0, 7))


def upright_rest(sheet):
    """Upright characters in vertical text that reads from right to left, in a simulated italic, in a font with
    PostScript outlines, and in a font that positions them in GPOS: vertical kerning, vpal and a mark.

    Simulated bold in italic is only drawn without fitting to the grid. The font with PostScript outlines leaves out
    the B, as its rasterizer draws the edges of that letter turned sideways differently.
    """
    text = "A\u4e00\u3042\u3001B\u300c\u30fc\u4e00\u3042\u3042"
    marked = "\u3042\u3042\u3099\u4e00\u3042\u3099\u3042A\u4e00\u3042"
    # An override makes them read from right to left, where a letter of Hebrew, which the font lacks, has GDI+
    # analyse the text. The direction of the format only moves the lines.
    backward = "\u202e" + text + "\u202c\u05d0"
    columns = (
        (UPRIGHT, 0, backward, 0),
        (UPRIGHT, ITALIC, text, 0),
        (UPRIGHT, BOLD | ITALIC, text, 0),
        (UPRIGHT_CFF, 0, text.replace("B", ""), 0),
        (UPRIGHT, 0, backward, LEFTWARD),
        (UPRIGHT_POSITIONS, 0, marked, 0),
    )
    for column, (family, style, string, flags) in enumerate(columns):
        for row, hint in enumerate(HINTS):
            if style == BOLD | ITALIC and hint == FITTED:
                continue
            sheet.hint(hint)
            rect = (2 + 21 * column, 2 + 63 * row, 18, 60)
            options = {"flags": VERTICAL | Flag.NO_FONT_FALLBACK | flags}
            sheet.string(string, rect, 7.6, family=family, style=style, **options)


def upright_bold_italic(sheet):
    """Upright characters in a simulated bold italic, fitted to the grid: in vertical blocks at three sizes, the
    second one underlined, in a font without vertical metrics, and in ``DrawDriverString`` last.

    Each glyph slants about the middle of its own advance, so the ideograph, which is wider than the em, moves
    further down the column than the others.
    """
    text = "A\u4e00\u3042B\u300c\u30fc\u4e00\u3042\u3042"
    sheet.hint(FITTED)
    columns = ((BOLD | ITALIC, text, 7.6), (BOLD | ITALIC | UNDERLINE, text, 9.1), (BOLD | ITALIC, text, 10.3))
    for column, (style, string, size) in enumerate(columns):
        rect = (2 + 22 * column, 2, 19, 96)
        sheet.string(string, rect, size, family=UPRIGHT, style=style, flags=VERTICAL | Flag.NO_FONT_FALLBACK)
    rect, string = (68, 2, 19, 96), "A\u4e00\u3042B\u30fc\u3042"
    sheet.string(string, rect, 8.2, family=EASTERN, style=BOLD | ITALIC, flags=VERTICAL | Flag.NO_FONT_FALLBACK)
    glyphs = CHARACTERS | DriverStringOption.VERTICAL
    for row, size in enumerate((6.3, 8.9)):
        x = 10 + 26 * row
        sheet.text(
            "A\u4e00\u3042B\u30fc", (x, 102), size, options=glyphs | ADVANCE, family=UPRIGHT, style=BOLD | ITALIC
        )
        sheet.text(
            "\u4e00\u30fc\u3042", (x + 60, 102), size, options=glyphs, family=UPRIGHT, style=BOLD | ITALIC, step=(0, 8)
        )


def upright_slants(sheet):
    """Upright text in italic and in bold alone, fitted, and in both unfitted, at two sizes."""
    text = "A\u4e00\u3042B\u300c\u30fc\u4e00\u3042\u3042"
    cells = [
        (style, hint, size)
        for style, hint in ((ITALIC, FITTED), (BOLD, FITTED), (BOLD | ITALIC, UNFITTED))
        for size in (9.1, 10.3)
    ]
    for column, (style, hint, size) in enumerate(cells):
        sheet.hint(hint)
        rect = (2 + 15.5 * column, 2, 14, 120)
        sheet.string(text, rect, size, family=UPRIGHT, style=style, flags=VERTICAL | Flag.NO_FONT_FALLBACK)


def upright_cff(sheet):
    """Upright text in the font with PostScript outlines: across the top in italic fitted to the grid at three sizes
    and unfitted, then in the TrueType font; across the bottom in bold italic and bold fitted, the font unstyled, and
    ``DrawDriverString`` in italic last.

    Windows measures these glyphs as the simulated styles draw them if they are fitted to the grid, and they lose
    their hints. The cells leave out what Windows' rasterizer for PostScript outlines draws by its own rules: glyphs
    thinner than a pixel at 8 pixels per em, edges on the middle of a pixel, and simulated bold without italic below
    12 pixels per em, unfitted, and on Latin letters turned sideways.
    """
    text = "\u4e00\u3042\u30fc\uac00"
    flags = VERTICAL | Flag.NO_FONT_FALLBACK
    cells = (
        (UPRIGHT_CFF, ITALIC, FITTED, 9.6, (15, 2, 12), text),
        (UPRIGHT_CFF, ITALIC, FITTED, 12.4, (30, 2, 14), text),
        (UPRIGHT_CFF, ITALIC, FITTED, 14.6, (47, 2, 17), text[:3]),
        (UPRIGHT_CFF, ITALIC, UNFITTED, 12.4, (82, 2, 14), text),
        (UPRIGHT, ITALIC, FITTED, 12.4, (99, 2, 14), text),
        (UPRIGHT_CFF, BOLD | ITALIC, FITTED, 9.6, (17, 66, 12), text),
        (UPRIGHT_CFF, 0, FITTED, 12.4, (47, 66, 14), text),
        (UPRIGHT_CFF, BOLD, FITTED, 12.4, (64, 66, 14), text),
        (UPRIGHT_CFF, BOLD | ITALIC, FITTED, 12.4, (81, 66, 14), text),
    )
    for family, style, hint, size, (x, y, width), string in cells:
        sheet.hint(hint)
        sheet.string(string, (x, y, width, 60), size, family=family, style=style, flags=flags)
    sheet.hint(FITTED)
    glyphs = CHARACTERS | DriverStringOption.VERTICAL | ADVANCE
    sheet.text("\u4e00\u3042\u30fc", (100, 70), 9.6, options=glyphs, family=UPRIGHT_CFF, style=ITALIC)


def upright_untabled_cff(sheet):
    """The font with PostScript outlines and no table for vertical text, in each style: across the top fitted to the
    grid and unfitted, across the bottom smoothed and in lines from right to left."""
    text, flags = "\u4e00\u3042\u30fc\uac00", VERTICAL | Flag.NO_FONT_FALLBACK
    styles = 0, ITALIC, BOLD, BOLD | ITALIC
    cells = [(FITTED, style, 12.4, 0) for style in styles] + [(UNFITTED, style, 12.4, 0) for style in styles]
    cells += [(CLEAR, style, 11.3, 0) for style in styles] + [(SMOOTH_FITTED, ITALIC, 11.3, 0)]
    cells += [(FITTED, style, 9.6, LEFTWARD) for style in styles[1:]]
    for index, (hint, style, size, more) in enumerate(cells):
        sheet.hint(hint)
        rect = 1 + 16 * (index % 8), 2 + 63 * (index // 8), 14, 60
        sheet.string(text, rect, size, family=UPRIGHT_PLAIN_CFF, style=style, flags=flags | more)


def upright_lean(sheet):
    """An upright character in a simulated italic, which slants it down the column, or across it in a path.

    First are cells for the hints that smooth, where the character is plain, and for the single-bit one: plain, in
    italic and in bold italic, in the font with TrueType outlines and in that with PostScript outlines, then in italic
    in ``DrawDriverString`` and in lines from right to left, in both fonts. ``upright_lean_smooth`` has the smoothed
    italics.

    Glyphs that are paths follow. Three are 210 pixels wide to the em but low, in gray, the second by
    ``DrawDriverString`` and the third in a line from right to left. The last row has narrow and high ones in ClearType:
    plain, in italic, in italic by ``DrawDriverString`` and in a line from right to left.
    """
    flags, glyphs = VERTICAL | Flag.NO_FONT_FALLBACK | Flag.NO_CLIP, CHARACTERS | DriverStringOption.VERTICAL
    fonts = UPRIGHT, UPRIGHT_CFF
    cells = [(SMOOTH, UPRIGHT, 0, flags), (SMOOTH_FITTED, UPRIGHT, 0, flags)]
    cells += [(CLEAR, family, 0, flags) for family in fonts]
    cells += [(FITTED, family, style, flags) for family in fonts for style in (0, ITALIC, BOLD | ITALIC)]
    cells += [(FITTED, family, ITALIC, None) for family in fonts]
    cells += [(FITTED, family, ITALIC, flags | LEFTWARD) for family in fonts]
    for index, (hint, family, style, format_flags) in enumerate(cells):
        x, y = 16 * (index % 8), 18 * (index // 8)
        sheet.hint(hint)
        # At 18 pixels per em each hint for smoothing has the fonts smoothed.
        if format_flags is None:
            sheet.text("\uac00", (x + 8, y - 1), 18.0, options=glyphs, family=family, style=style)
        else:
            rect = (x - 2, y - 4, 18, 0)
            sheet.string("\uac00", rect, 18.0, family=family, style=style, flags=format_flags, corners=False)
    wide = (SMOOTH, 0, -20, 37), (SMOOTH_FITTED, None, -20, 61), (SMOOTH, LEFTWARD, 0, 77)
    slanted_paths(sheet, [(hint, UPRIGHT, ITALIC, *cell) for hint, *cell in wide])
    high = (0, 0, 4, 44), (ITALIC, 0, 34, 64), (ITALIC, None, 64, 82), (ITALIC, LEFTWARD, 94, 64)
    slanted_paths(sheet, [(CLEAR, UPRIGHT, *cell) for cell in high])


def upright_lean_smooth(sheet):
    """Smoothed upright characters in a simulated italic: a row for each hint, and in it each font in italic, in bold
    italic, by ``DrawDriverString`` and in a line from right to left."""
    flags, glyphs = VERTICAL | Flag.NO_FONT_FALLBACK | Flag.NO_CLIP, CHARACTERS | DriverStringOption.VERTICAL
    cells = (ITALIC, flags), (BOLD | ITALIC, flags), (ITALIC, None), (ITALIC, flags | LEFTWARD)
    for row, (hint, size) in enumerate(zip(SMOOTHED, (18.0, 19.0, 20.0), strict=True)):
        sheet.hint(hint)
        for column, (family, (style, format_flags)) in enumerate(product((UPRIGHT, UPRIGHT_CFF), cells)):
            x, y = 16 * column, 2 + 42 * row
            if format_flags is None:
                sheet.text("\uac00", (x + 8, y + 5), size, options=glyphs, family=family, style=style)
            else:
                rect = (x - 2, y, 18, 0)
                sheet.string("\uac00", rect, size, family=family, style=style, flags=format_flags, corners=False)


def upright_smooth(sheet):
    """Upright characters in a simulated italic and in a bold one, with each hint that smooths, at two sizes. Below, in
    italic, those with PostScript outlines that Windows doesn't draw by its own rules."""
    text, flags = "A\u4e00\u3042\uac00B", VERTICAL | Flag.NO_FONT_FALLBACK
    for column, (hint, style) in enumerate((hint, style) for style in (ITALIC, BOLD | ITALIC) for hint in SMOOTHED):
        sheet.hint(hint)
        for y, string, size in (1, text, 9.1), (45, text[1:], 12.4):
            sheet.string(string, (2 + 21 * column, y, 19, 80), size, family=UPRIGHT, style=style, flags=flags)
    sheet.hint(SMOOTH_FITTED)
    sheet.string(text[:3], (23, 92, 19, 80), 9.6, family=UPRIGHT_CFF, style=ITALIC, flags=flags)


def slanted_paths(sheet, cells):
    """Upright characters in glyphs that are paths, wide and low ones for gray, and narrow and high ones for ClearType.
    Each is a hint, a family, a style, flags for the format or None for ``DrawDriverString``, and a place."""
    flags, glyphs = VERTICAL | Flag.NO_FONT_FALLBACK | Flag.NO_CLIP, CHARACTERS | DriverStringOption.VERTICAL
    for hint, family, style, more, x, y in cells:
        text, across, down = ("\u4e00", 0.14, 1.1) if hint == CLEAR else ("\u3042", 2.1, 0.24)
        sheet.hint(hint)
        sheet.add(Save(0), SetWorldTransform((across, 0.0, 0.0, down, x, y)))
        if more is None:
            sheet.text(text, (60, 0), 100.0, options=glyphs, family=family, style=style)
        else:
            sheet.string(text, (0, 0, 100, 0), 100.0, family=family, style=style, flags=flags | more, corners=False)
        sheet.add(Restore(0))


def upright_cff_origins(sheet):
    """Single upright glyphs fitted to the grid, at sizes that put their origins across the column at 0.49, 0.5,
    0.505, 0.512, 0.52, 0.53, 0.55 and 0.6 of a pixel: in the font with PostScript outlines a Hangul syllable, an
    ideograph and kana in bold italic, the syllable in italic and in bold, then the ideograph and kana in the TrueType
    font in bold italic.

    The cells leave out the syllable at 13 pixels per em, whose corner Windows' rasterizer for PostScript outlines
    keeps by its own rules, and the syllable in the TrueType font in bold italic, which Windows rounds further back.
    """
    rows = (
        (UPRIGHT_CFF, BOLD | ITALIC, "\uac00", (None, 12.496, 12.456, 12.396, 12.33, 12.246, 12.08, 11.67)),
        (UPRIGHT_CFF, BOLD | ITALIC, "\u4e00", (11.954, 11.906, 11.882, 11.85, 11.81, 11.764, 11.668, 11.43)),
        (UPRIGHT_CFF, BOLD | ITALIC, "\u3042", (9.44, 9.378, 9.346, 9.302, 9.252, 9.19, 9.064, 8.752)),
        (UPRIGHT_CFF, ITALIC, "\uac00", (13.724, 13.632, 13.588, 13.524, None, None, None, None)),
        (UPRIGHT_CFF, BOLD, "\uac00", (12.58, 12.496, 12.456, 12.396, 12.33, 12.246, 12.08, 11.67)),
        None,
        (UPRIGHT, BOLD | ITALIC, "\u4e00", (10.04, 10, 9.982, 9.954, 9.922, 9.882, 9.802, 9.602)),
        (UPRIGHT, BOLD | ITALIC, "\u3042", (13.314, 13.26, 13.234, 13.198, 13.154, 13.102, 12.996, 12.73)),
    )
    sheet.hint(FITTED)
    flags = VERTICAL | Flag.NO_FONT_FALLBACK | Flag.NO_CLIP
    for row, cells in enumerate(rows):
        if cells is None:
            continue
        family, style, text, sizes = cells
        # Each row defines its fonts again in the same objects, below the formats.
        sheet.fonts.clear()
        for column, size in enumerate(sizes):
            if size is None:
                continue
            rect = (1 + 16 * column, 1 + 16 * row, 15, 16)
            sheet.string(text, rect, size, family=family, style=style, flags=flags, corners=False)


def upright_cff_turned(sheet):
    """Upright glyphs with PostScript outlines, in ClearType, in bold italic and in bold, by ``DrawDriverString``: on
    level baselines, on ones at an angle, and last on one turned by 90 degrees, whose matrix has what is left of the
    angle's cosine.

    Windows takes that rest for zero, and measures the glyph as it does on a level baseline.
    """
    cells = (
        ("\u3042", (23, -6), 52.0, BOLD | ITALIC, 0),
        ("\u30fc", (56, 0), 54.0, BOLD | ITALIC, 30),
        ("\u4e00", (95, -11), 54.0, BOLD, 20),
        ("\u3042", (14, 45), 30.0, BOLD | ITALIC, 0),
        ("\u4e00", (44, 25), 52.0, BOLD | ITALIC, 0),
        ("\u4e00", (87, 35), 30.0, BOLD | ITALIC, 0),
        ("\u30fc", (51, 82), 52.0, BOLD | ITALIC, 90),
    )
    sheet.hint(CLEAR)
    options = CHARACTERS | DriverStringOption.VERTICAL | ADVANCE
    for text, at, size, style, angle in cells:
        sheet.text(text, at, size, options=options, family=UPRIGHT_CFF, style=style, matrix=turn(angle))


def upright_origins(sheet):
    """Single upright glyphs, moved across the column so that by the cell of the realized font fitted to the grid
    their origins lie 0.45 to 1.35 of a pixel past a pixel's edge, a tenth further in each column. By rows: the
    Hangul syllable in bold italic, italic, bold and unstyled; in bold italic an ideograph with the syllable's advance
    and ink, syllables of an em and wider, the syllable unfitted, in ``DrawDriverString``, and larger.
    """
    rows = (
        (UPRIGHT, BOLD | ITALIC, FITTED, "\uac00", 10, 0.5),
        (UPRIGHT, ITALIC, FITTED, "\uac00", 10, 0.0),
        (UPRIGHT, BOLD, FITTED, "\uac00", 10, 0.5),
        (UPRIGHT, 0, FITTED, "\uac00", 10, 0.0),
        (UPRIGHT_WIDTHS, BOLD | ITALIC, FITTED, "\u4e00", 10, 0.5),
        (UPRIGHT_WIDTHS, BOLD | ITALIC, FITTED, "\uac01", 10, 0.0),
        (UPRIGHT_WIDTHS, BOLD | ITALIC, FITTED, "\uac02", 10, 0.5),
        (UPRIGHT, BOLD | ITALIC, UNFITTED, "\uac00", 10, 0.549),
        (UPRIGHT, BOLD | ITALIC, FITTED, None, 10, 0.0),
        (UPRIGHT, BOLD | ITALIC, FITTED, "\uac00", 11, 0.35),
    )
    flags = VERTICAL | Flag.NO_FONT_FALLBACK | Flag.NO_CLIP
    for row, (family, style, hint, text, size, start) in enumerate(rows):
        sheet.hint(hint)
        for column in range(10):
            # ``start`` is where the origin lies without a move.
            move = 12 * column + 0.45 + 0.1 * column - start
            sheet.add(Save(0), SetWorldTransform((1.0, 0.0, 0.0, 1.0, move, 12 * row)))
            if text is None:
                options = CHARACTERS | DriverStringOption.VERTICAL
                sheet.text("\uac00", (5, 1), size, options=options, family=family, style=style)
            else:
                rect = (0, -1, 15, 16)
                sheet.string(text, rect, size, family=family, style=style, flags=flags, corners=False)
            sheet.add(Restore(0))


def upright_vert_marks(sheet):
    """Dakuten without an anchor after the long vowel mark, whose forms show whether it stands upright or is turned and
    whether ``vert`` replaced it: after it alone, between kana, and the same without the dakuten. The first three
    columns are fitted to the grid, the last three are not.
    """
    texts = "\u30fc\u3099", "\u3042\u30fc\u3099\u3042", "\u3042\u30fc\u3042"
    flags = VERTICAL | Flag.NO_FONT_FALLBACK
    for column, (hint, text) in enumerate((hint, text) for hint in HINTS for text in texts):
        sheet.hint(hint)
        sheet.string(text, (2 + 20 * column, 2, 16, 60), 12, family=UPRIGHT_VERT, flags=flags)


def _vert_columns(sheet, families, spacing=20):
    """In each font, down its column: the long vowel mark between kana, the same with dakuten without an anchor after
    it, the mark alone, and the mark alone in ``DrawDriverString``. Its form low in the em is that of ``vrt2``, the one
    high in it that of ``vert``, the one across the column its own.
    """
    flags = VERTICAL | Flag.NO_FONT_FALLBACK
    sheet.hint(FITTED)
    for column, family in enumerate(families):
        x = 2 + spacing * column
        sheet.string("\u3042\u30fc\u3042", (x, 2, 16, 34), 9, family=family, flags=flags)
        sheet.string("\u3042\u30fc\u3099\u3042", (x, 41, 16, 34), 9, family=family, flags=flags)
        sheet.string("\u30fc", (x, 80, 16, 14), 9, family=family, flags=flags)
        sheet.text("\u30fc", (x + 8, 104), 9, options=CHARACTERS | DriverStringOption.VERTICAL, family=family)


def upright_vert_tables(sheet):
    """When GDI+ applies ``vert``, by the tables beside GSUB: in fonts without others, with GDEF, with GPOS, with both,
    and with GPOS whose only feature is kerning for Latin."""
    names = "upright-vert-gsub.ttf", "upright-vert-gdef.ttf", "upright-vert-gpos.ttf", None, "upright-vert-kern.ttf"
    _vert_columns(sheet, [UPRIGHT_VERT if name is None else VERT_FONTS[name][0] for name in names])


def upright_vert_features(sheet):
    """When GDI+ applies ``vrt2`` and ``vert``, by the features and the scripts they are under: ``vrt2`` alone in a
    font with only GSUB and in one with GPOS and GDEF too, both features in the same two kinds of fonts, and ``vert``
    only for Kana and only for the default script."""
    names = (
        "upright-vrt2-gsub.ttf",
        "upright-vrt2.ttf",
        "upright-vert-vrt2.ttf",
        "upright-vert-vrt2-gpos.ttf",
        "upright-vert-kana.ttf",
        "upright-vert-dflt.ttf",
    )
    _vert_columns(sheet, [VERT_FONTS[name][0] for name in names])


def upright_vert_lookups(sheet):
    """When GDI+ applies ``vert`` in fonts with GDEF, by where its lookups lie: first, before ``vrt2``, after it, after
    ``ccmp``, before it, after a lookup that no feature has, with a GDEF table that has only the mark's class, and in two
    lookups, the long vowel mark in the second."""
    names = (
        "upright-vert-first.ttf",
        "upright-vrt2-first.ttf",
        "upright-vert-ccmp-first.ttf",
        "upright-vert-ccmp-last.ttf",
        "upright-vert-unused.ttf",
        "upright-vert-mark-class.ttf",
        "upright-vert-split.ttf",
    )
    _vert_columns(sheet, [VERT_FONTS[name][0] for name in names], 18)


def upright_marks(sheet):
    """Dakuten in vertical text after upright glyphs that have no anchor for it, in runs where GPOS attaches marks to
    others: after ki, which lacks the anchor that ka has, once and twice, and after a Hangul syllable, where the mark
    begins a run. The first four columns are fitted to the grid, the last four are not.
    """
    texts = (
        (UPRIGHT_ANCHORS, "\u30ad\u3099\u30ab"),
        (UPRIGHT_ANCHORS, "\u30ab\u3099\u30ad\u3099\u30ab"),
        (UPRIGHT_ANCHORS, "\u30ad\u3099\u3099\u30ab\u30ad"),
        (UPRIGHT_POSITIONS, "\uac00\u3099\u3042\u3099"),
    )
    flags = VERTICAL | Flag.NO_FONT_FALLBACK
    for column, (hint, (family, text)) in enumerate((hint, text) for hint in HINTS for text in texts):
        sheet.hint(hint)
        sheet.string(text, (2 + 16 * column, 2, 13, 70), 9, family=family, flags=flags)


def upright_anchors(sheet):
    """Upright Katakana in vertical text that GPOS positions: a mark on its base in the same run, a placement and an
    advance across the column, and a cursive join. Each column has plain ka beside the positioned glyphs."""
    texts = "\u30ab\u30ab\u3099\u30ab\u30ab\u3099", "\u30ab\u30ad\u30ab\u30ad", "\u30ab\u30af\u30ab\u30af\u30ab"
    for column, string in enumerate((*texts, "\u30b1\u30b1\u30b1\u30ab")):
        for row, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + 31 * column, 2 + 63 * row, 28, 60)
            options = {"flags": VERTICAL | Flag.NO_FONT_FALLBACK}
            sheet.string(string, rect, 9, family=UPRIGHT_ANCHORS, **options)


def upright_joins(sheet):
    """Upright Katakana that GPOS joins cursively and marks, in vertical text that reads from right to left: ke joined
    without the RightToLeft flag, ko joined with it, also from left to right, and ka with the mark once and twice.
    Each column has plain ka beside the positioned glyphs, fitted to the grid in the first row and not in the second.
    """
    joined, flagged = "\u30b1\u30b1\u30b1\u30ab", "\u30b3\u30b3\u30b3\u30ab"
    marked, twice = "\u30ab\u30ab\u3099\u30ab\u30ab\u3099", "\u30ab\u3099\u3099\u30ab"
    # An override makes them read from right to left, where a letter of Hebrew, which the font lacks, has GDI+
    # analyse the text.
    # From left to right the first ko moves up the column, after a plain kana that leaves room for it.
    texts = "\u3042" + flagged, *("\u202e" + text + "\u202c\u05d0" for text in (joined, flagged, marked, twice))
    for column, string in enumerate(texts):
        for row, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + 25 * column, 2 + 63 * row, 23, 60)
            sheet.string(string, rect, 9, family=UPRIGHT_JOINS, flags=VERTICAL | Flag.NO_FONT_FALLBACK)


KA = "\u30ab"


def upright_mark_heights(sheet):
    """Marks with heights of their own in vertical text, on upright kana that have an anchor for them, ka, and that
    have none, ki: dakuten shorter than the kana's cells, handakuten taller, and both. Plain kana follows each
    cluster. In the top band the first six columns are fitted to the grid and the last six are not, and the text
    reads from left to right; the middle band reads from right to left, with ka alone. The bottom band has dakuten
    without a height in another font, fitted and not, and read from right to left on ka.
    """
    texts = [base + marks + "\u3042" for marks in ("\u3099", "\u309a", "\u3099\u309a") for base in (KA, "\u30ad")]
    plain = KA + "\u3099\u3042", "\u30ad\u3099\u3042"
    cells = [
        (UPRIGHT_HEIGHTS, backward, hint, text, (1 + 10.5 * column, top, 14, 40))
        for backward, top in ((False, 2), (True, 42))
        for column, (hint, text) in enumerate((hint, text) for hint in HINTS for text in texts)
        if not backward or KA in text
    ]
    cells += [
        (UPRIGHT_ANCHORS, backward, hint, text, (1 + 16 * column, 88, 14, 38))
        for column, (backward, hint, text) in enumerate(
            (backward, hint, text) for backward in (False, True) for hint in HINTS for text in plain
        )
        if not backward or KA in text
    ]
    flags = VERTICAL | Flag.NO_FONT_FALLBACK
    for family, backward, hint, text, rect in cells:
        sheet.hint(hint)
        if backward:
            # An override makes them read from right to left, where a letter of Hebrew, which the font lacks, has
            # GDI+ analyse the text.
            text = "\u202e" + text + "\u202c\u05d0"
        sheet.string(text, rect, 8, family=family, flags=flags, corners=False)


def fallback(sheet):
    """Characters that the font lacks come from the fonts that it links to, larger where they are smaller in their
    cells. Kana come from the first link, the ideograph from the second. A character for private use comes from the
    first link, one of the range for end-user defined characters is glyph 0. The last cell is vertical.
    """
    texts = "A\u3042\u4e00B.", "A\ue000B\ue800.", "\u3042\u4e00\u3042 A\u3042\u3042\u4e00"
    for column, hint in enumerate(HINTS):
        sheet.hint(hint)
        x = 2 + 64 * column
        for row, text in enumerate(texts):
            sheet.string(text, (x, 2 + 18 * row, 58 - 24 * (row == 2), 16), 9.3, family=FALLBACK)
        sheet.string("A\u3042B\u4e00", (x, 58, 58, 16), 10.1, family=FALLBACK, style=BOLD)
        sheet.string("A\u3042\u4e00B", (x, 78, 14, 46), 8.6, family=FALLBACK, flags=VERTICAL)
        sheet.string("\u3042A", (x + 20, 78, 30, 16), 12.7, family=FALLBACK, style=ITALIC)


def universal(sheet):
    """Scripts of the universal engine: Tibetan, Sinhala and Mongolian, which GDI+ knows, and Balinese, which it
    takes for Latin.

    Tibetan has a subjoined letter and vowel signs above and below. Sinhala's pre-base vowel sign moves before its
    letter, where a ligature with it shows the move; the vowel sign of two parts may split. Mongolian letters take
    joining forms. Vowel signs without a letter stand on a dotted circle. A narrow box breaks Tibetan after the tsheg.
    """
    flags = Flag.NO_FONT_FALLBACK
    texts = (
        "\u0f40\u0f72\u0f0b\u0f41\u0f90\u0f74\u0f0bA",
        "\u0d9a\u0dd9\u0d9a\u0dca \u0d9a\u0ddc\u0d9a\u0dcf",
        "\u1820\u1821\u1820 \u1821 \u1820\u1820",
        "\u0f72\u0f40 \u0dd9A \u0dca",
        "\u1b13\u1b38\u1b13\u1b13 A",
    )
    for column, hint in enumerate(HINTS):
        sheet.hint(hint)
        x = 2 + 64 * column
        for row, text in enumerate(texts):
            sheet.string(text, (x, 2 + 18 * row, 60, 16), 8.2, family=UNIVERSAL, flags=flags)
        sheet.string("\u0f40\u0f72\u0f0b\u0f41\u0f74\u0f0b\u0f40", (x, 94, 20, 32), 7.6, family=UNIVERSAL, flags=flags)


def conjuncts(sheet):
    """Sinhala letters that a zero width joiner joins, where a line ends or is cut within them.

    Ra becomes a mark below the letter before it, ya a glyph after it, and ssa one glyph with it. The boxes are as
    wide as two letters, a little wider than one and a little narrower than one. Above, lines break; below, they are
    cut, without and with an ellipsis.
    """
    ka, pa, ra, ya, ssa = "\u0d9a\u0db4\u0dbb\u0dba\u0dc2"
    join, flags = "\u0dca" + ZWJ, Flag.NO_FONT_FALLBACK
    texts = pa + ka + join + ya + pa, pa + ka + join + ra + pa, ka + join + ya + ka, pa + ka + join + ssa + pa
    margins = {"family": CONJUNCTS, "leading_margin": 0.0, "trailing_margin": 0.0, "tracking": 1.0}
    for row, hint in enumerate(HINTS):
        sheet.hint(hint)
        x = 2
        for text in texts:
            for width in (10, 6, 4):
                sheet.string(text, (x, 2 + 41 * row, width, 38), 8.3, flags=flags, trimming=0, **margins)
                x += width + 3.7
        for line, trimming in enumerate((StringTrimming.CHARACTER, StringTrimming.ELLIPSIS_CHARACTER)):
            x = 2
            for text in texts:
                for width in (13, 9, 6) if line else (10, 6, 4):
                    rect = (x, 85 + 22 * row + 11 * line, width, 9)
                    sheet.string(text, rect, 8.3, flags=flags | Flag.NO_WRAP, trimming=trimming, **margins)
                    x += width + (1 if line else 3.7)


def _cells(sheet, cells, across, down, top=1):
    """Texts beside one another in rows of ``across``, each of a font, without margins."""
    for at, (text, family) in enumerate(cells):
        x, y = 1 + 128 // across * (at % across), top + down * (at // across)
        sheet.string(text, (x, y, 0, 0), 8.0, family=family, flags=Flag.NO_FONT_FALLBACK, **TIGHT)


def _broken(sheet, cells, top):
    """Lines that break in boxes of some widths."""
    for at, (text, width, family) in enumerate(cells):
        rect = 1 + 18 * at, top, width, 128 - top
        sheet.string(text, rect, 8.0, family=family, flags=Flag.NO_FONT_FALLBACK, **TIGHT)


def clusters(sheet):
    """What engines for clusters of letters do within them, and across.

    Sinhala conjuncts with a vowel sign that goes before the letter, which goes before what the font has joined and
    after a lakuna that it has not. Myanmar's kinzi with letters after its own, and medial ra without a letter. Khmer
    and Tibetan letters below others. Then two letters that the font would join, in a feature for clusters and in a
    later one, in each of the four scripts. Below, lines that break.
    """
    sheet.hint(UNFITTED)
    ka, pa, ya, ra, ssa, e, o = "\u0d9a\u0db4\u0dba\u0dbb\u0dc2\u0dd9\u0ddc"
    lakuna = "\u0dca"
    join = lakuna + ZWJ
    sinhala = (
        ka + join + ra + e,
        ka + join + ya + e,
        pa + ka + join + ra + e + pa,
        ka + join + ssa + e,
        ka + lakuna + ra + e,
        ka + join + pa + e,
        ka + join + ra + o,
        ka + lakuna + "\u200c" + ra + e,
    )
    letter, kinzi, medial, stacked = "\u1000", "\u1004\u103a\u1039", "\u103c", "\u1039\u1000"
    myanmar = (
        kinzi + letter + letter,
        kinzi + letter,
        letter + kinzi + letter + "\u102d" + letter,
        kinzi + letter + "\u1031" + letter,
        kinzi + letter + medial + letter,
        kinzi + letter + stacked + letter,
        letter + stacked + letter,
        medial + medial + letter + letter,
        letter + medial + medial + letter + letter,
    )
    khmer = (
        "\u1780\u17d2\u179a\u17c1",
        "\u1780\u17d2\u1780\u17c1",
        "\u1780\u17d2\u179a\u1780",
        "\u1780\u17d2\u1780\u1780",
        "\u1780\u17d2\u179a\u17c4",
    )
    tibetan = "\u0f40\u0f90\u0f72\u0f41", "\u0f41\u0f90\u0f41"
    pairs = [pair for x, y in CLUSTERS_LETTERS.values() for pair in (x + y, y + x)]
    cells = (sinhala, CLUSTERS), (myanmar + khmer, KHMER_MYANMAR), (tibetan, UNIVERSAL), (pairs, CLUSTERS)
    _cells(sheet, [(text, family) for texts, family in cells for text in texts], 4, 11)
    lines = (
        (ka + join + pa, 6, CLUSTERS),
        (pa + ka + join + pa, 10, CLUSTERS),
        (ka + join + ra + e, 6, CLUSTERS),
        (pa + ka + join + ra + e, 10, CLUSTERS),
        (kinzi + letter + letter, 6, KHMER_MYANMAR),
        (medial + medial + letter + letter, 6, KHMER_MYANMAR),
        ("\u1780\u17d2\u1780\u1780", 6, KHMER_MYANMAR),
    )
    _broken(sheet, lines, 90)


def cluster_rules(sheet):
    """Which features of the font reach across clusters, in Sinhala and Myanmar, and more of what moves.

    Khmer is not shaped in this font. Each row has pairs of letters that one feature joins, and then two of which one
    changes beside the other. Below, Sinhala's repaya and conjuncts that the font joins in part, a letter that becomes
    one glyph with a vowel sign before or after it, letters below others and kinzi that the font does not join, and
    medials twice. Then Sinhala letters with a joiner before the lakuna, a letter that is one glyph with its lakuna,
    and the vowel sign ee. At last lines that break, or not, at letters without a joiner and with others.
    """
    sheet.hint(UNFITTED)
    rows = []
    for (first, *letters), features in CLUSTERS_PAIRS.values():
        *pairs, early, late, _ = (letter + first for letter in letters)
        count = features.split().index("pres")
        rows += ["".join(pairs[:count]) + early, "".join(pairs[count:]) + late]
    _cells(sheet, [(text, CLUSTERS) for text in rows], 1, 11)
    ka, pa, ya, ra, ssa, e, ee, aa = "\u0d9a\u0db4\u0dba\u0dbb\u0dc2\u0dd9\u0dda\u0dcf"
    join = "\u0dca" + ZWJ
    signed = [letters[-1] for letters, _ in CLUSTERS_PAIRS.values()]
    texts = (
        ra + join + ka,
        pa + ra + join + ka + e,
        ra + join + ka + aa,
        ra + join + ka + join + ya,
        ka + join + ra + join + ya,
        ka + join + pa + join + ra + e,
        ka + join + ra + join + pa + e,
        signed[0] + e + pa + signed[1] + "\u17c1\u1783" + signed[2] + "\u1031",
        "\u1783\u17d2\u1784\u17c1",
        "\u1005\u1039\u1006\u1031",
        "\u1004\u103a\u1039\u1005\u1031",
        "\u1005\u103b\u103b\u1005\u103d\u103d",
        ka + ZWJ + "\u0dca" + ssa + e,
        ssa + join + ka + e,
        pa + join + ra + ee + pa,
        ra + join + ka + join + ra + e,
    )
    _cells(sheet, [(text, CLUSTERS) for text in texts], 4, 11, 67)
    lines = (
        ka + "\u0dca" + pa,
        ka + "\u0dca\u200c" + pa,
        ra + join + ka,
        "\u0f42\u0f84\u0f44",
        "\u1783\u17d2\u1784",
        "\u1005\u1039\u1006",
        "\u1005\u103e\u103e",
    )
    _broken(sheet, [(text, 6, CLUSTERS) for text in lines], 111)


def cluster_features(sheet):
    """Which features apply within clusters, and Khmer, which is not shaped in this font.

    The first two rows are pairs of Khmer letters, and the next three a letter and its vowel sign for each feature: the
    early ones of Sinhala, all of Khmer and the early ones of Myanmar. Then Khmer clusters with signs that could move,
    repaya and kinzi before a letter that the font does not join, before two of them and before a vowel sign, and
    Myanmar medials in other orders than their own. Below, two letters with a joining sign and with a joiner after it.
    """
    sheet.hint(UNFITTED)
    (sinhala, _), (khmer, features), (myanmar, _) = CLUSTERS_PAIRS.values()
    first, *pairs, early, late, signed = khmer
    count = features.split().index("pres")
    rows = [
        "".join(letter + first for letter in pairs[:count] + [early]),
        "".join(letter + first for letter in pairs[count:] + [late]),
        "".join(letter + "\u0dcf" for letter in sinhala[1:14]),
        "".join(letter + "\u17b6" for letter in pairs),
        "".join(letter + "\u102c" for letter in myanmar[1 : count + 1]),
    ]
    _cells(sheet, [(text, WHOLE_CLUSTERS) for text in rows], 1, 11)
    ka, pa, ra, aa = "\u0d9a\u0db4\u0dbb\u0dcf"
    join = "\u0dca" + ZWJ
    kinzi, letter, sign = "\u1004\u103a\u1039", "\u1005", "\u102c"
    ya, medial, wa, ha = "\u103b\u103c\u103d\u103e"
    texts = (
        signed + "\u17c1\u1783",
        "\u1783\u17d2\u1784\u17c1",
        "\u1783\u17c1\u1784",
        "\u1782\u1781\u1781\u1782",
        ra + join + ka,
        ra + join + ka + join + pa,
        ra + join + aa,
        kinzi + sign,
        letter + wa + ya + letter,
        letter + ha + wa + letter,
        letter + wa + medial + letter,
        letter + medial + ya + letter,
        letter + "\u1031\u1031" + letter,
        letter + sign + sign + letter,
        letter + sign + wa + letter,
        "\u0f42\u0f84\u0f44\u0f42\u0f84" + ZWJ + "\u0f44",
    )
    _cells(sheet, [(text, WHOLE_CLUSTERS) for text in texts], 4, 11, 56)
    lines = (
        "\u1783\u17d2\u1784",
        f"\u1783\u17d2{ZWJ}\u1784",
        "\u0f42\u0f84\u0f44",
        f"\u0f42\u0f84{ZWJ}\u0f44",
        f"\u1005\u1039{ZWJ}\u1006",
        ka + "\u0dca" + ra,
        letter + "\u1031\u1031",
    )
    _broken(sheet, [(text, 6, WHOLE_CLUSTERS) for text in lines], 104)


def khmer_clusters(family, sheet):
    """Khmer, which is shaped only in a font with GPOS and GDEF tables, even if these have nothing for it.

    After words with signs that move or need a dotted circle come a pair of letters for each feature and then a letter
    and a vowel sign for each. The features that join a pair apply across clusters. Below, boxes break some clusters.
    """
    sheet.hint(UNFITTED)
    khmer, features = CLUSTERS_PAIRS["khmr"]
    first, *pairs, early, late, signed = khmer
    count = features.split().index("pres")
    words = (
        "\u1780\u17c1",
        "\u1780\u17d2\u1780\u17c1",
        "\u1780\u17b6\u17b6",
        "\u17b6",
        signed + "\u17c1",
        "\u1783\u17d2\u1784\u17c1",
        "\u1783\u17c1\u1784",
        "\u1782\u1781\u1781\u1782",
    )
    _cells(sheet, [(text, family) for text in words], 4, 11)
    rows = [
        "".join(letter + first for letter in pairs[:count] + [early]),
        "".join(letter + first for letter in pairs[count:] + [late]),
        "".join(letter + "\u17b6" for letter in pairs),
    ]
    _cells(sheet, [(text, family) for text in rows], 1, 11, 34)
    lines = "\u1783\u17d2\u1784", f"\u1783\u17d2{ZWJ}\u1784", signed + "\u17c1\u1783"
    _broken(sheet, [(text, 6, family) for text in lines], 104)


def cluster_signs(sheet):
    """Which signs need a dotted circle after others.

    Sinhala's signs do after a lakuna, also without a joiner or with a non-joiner. Myanmar's medials do after vowel
    signs, but for ha after aa, and ha does after asat.
    """
    sheet.hint(UNFITTED)
    ka, lakuna, e, aa = "\u0d9a\u0dca\u0dd9\u0dcf"
    sinhala = [
        ka + lakuna + between + sign for between in ("", "\u200c", ZWJ) for sign in (e, aa, lakuna, "\u0ddc")
    ] + ["\u0dc2" + lakuna + e]
    letter, asat = "\u1005", "\u103a"
    ya, _, wa, ha = "\u103b\u103c\u103d\u103e"
    myanmar = [letter + sign + medial for sign in ("\u1031", "\u102c", asat) for medial in (ya, wa, ha)]
    others = ["\u1000" + sign + medial for sign in ("\u1031", "\u102d") for medial in "\u103b\u103c"]
    cells = (sinhala, CLUSTERS), (myanmar, WHOLE_CLUSTERS), (others, KHMER_MYANMAR)
    _cells(sheet, [(text, family) for texts, family in cells for text in texts], 4, 11)


def cluster_signs_missing(sheet):
    """Myanmar's medials after vowel signs that the font lacks. Such signs are left out, not drawn as boxes."""
    sheet.hint(UNFITTED)
    signs = "\u102b\u102e\u102f\u1030\u1032\u1033\u1034\u1035\u1036\u1037\u1038"
    _cells(sheet, [("\u1005" + sign + medial, WHOLE_CLUSTERS) for sign in signs for medial in "\u103d\u103e"], 4, 11)


def khmer_myanmar(sheet):
    """Khmer and Myanmar, each in an engine of its own.

    Khmer's vowel sign e moves before its letter, where a ligature with it shows the move, and a letter after coeng
    becomes subscript, or pre-base for ro. A vowel sign of two parts splits. Myanmar's vowel sign e and medial ra move
    before the letter, a letter after virama stacks, and nga with asat and virama becomes kinzi above the next
    letter. Vowel signs without a letter stand on a dotted circle. Narrow boxes show where lines end.
    """
    flags = Flag.NO_FONT_FALLBACK
    texts = (
        "\u1780\u17c1 \u1780\u17d2\u1780\u17b6 \u1780\u17d2\u179a\u17b6",
        "\u1780\u17c4 \u1780\u17b7\u17bb A\u17c1",
        "\u1000\u1031 \u1000\u103c \u1000\u1039\u1000\u102c",
        "\u1004\u103a\u1039\u1000\u102d \u1000\u103b\u102c A\u1031",
    )
    for column, hint in enumerate(HINTS):
        sheet.hint(hint)
        x = 2 + 64 * column
        for row, text in enumerate(texts):
            sheet.string(text, (x, 2 + 18 * row, 60, 16), 8.2, family=KHMER_MYANMAR, flags=flags)
        sheet.string(
            "\u1780\u17c1\u1780\u17b6\u1780\u17c4 \u1780", (x, 76, 22, 48), 7.6, family=KHMER_MYANMAR, flags=flags
        )
        sheet.string(
            "\u1000\u1031\u1000\u102c\u1000\u103c \u1000", (x + 30, 76, 22, 48), 7.6, family=KHMER_MYANMAR, flags=flags
        )


def overflow(sheet):
    """Lines too long for their box, which GDI+ still aligns, and right-to-left glyphs too large for bitmaps.

    Each row has near, centre and far alignment: lines of one line with and
    without spaces, from the left and from the right, then boxes that wrap but
    are narrower than any glyph, so that each line is too long.
    """
    rows = (
        ("AB BA AB BA", Flag.NO_WRAP, 0, 20, 7),
        ("ABBABABBAB", Flag.NO_WRAP, 0, 20, 7),
        ("ab ba ab ba".translate(READ), Flag.NO_WRAP, LEFTWARD, 20, 7),
        ("AB BA", 0, 0, 3, 26),
        ("ab ba".translate(READ), 0, LEFTWARD, 3, 26),
    )
    y = 2
    for row, (text, wrap, direction, width, height) in enumerate(rows):
        family = BIDI if direction else FAMILY
        for column, across in enumerate((NEAR, CENTER, FAR)):
            sheet.hint(HINTS[(row + column) % 2])
            rect = (21 - width // 2 + 42 * column, y, width, height)
            flags = wrap | direction | Flag.NO_CLIP
            sheet.string(text, rect, 5.5, family=family, alignment=across, flags=flags, trimming=0)
        y += height + 4
    # Paths: a box too narrow for the line, and one that it fits, each way.
    cells = ((NEAR, LEFTWARD, 600), (FAR, LEFTWARD, 1400), (CENTER, 0, 600), (FAR, 0, 1400))
    for index, (across, direction, width) in enumerate(cells):
        sheet.add(Save(0), SetWorldTransform((0.02, 0.0, 0.0, 0.02, 6 + 32 * index, 108.0)))
        options = {"alignment": across, "flags": direction | Flag.NO_WRAP | Flag.NO_CLIP, "color": HALF_BLUE}
        sheet.string("ab 12".translate(READ), (0, 0, width, 700), 700.0, family=BIDI, trimming=0, **options)
        sheet.add(Restore(0))


def embeddings(sheet):
    """Embeddings and overrides, nested, unclosed and closed too often, and numbers between strong letters.

    The face has no terminators: a percent or dollar sign is its missing glyph.
    """
    lre, rle, pdf, lro, rlo = "\u202a\u202b\u202c\u202d\u202e"
    texts = (
        f"A {rle}ab 12{pdf} B",
        f"a {lre}AB 12{pdf} b",
        f"A {rlo}AB 12{pdf} B",
        f"a {lro}ab 12{pdf} b",
        f"A {rle}b {lre}AB{pdf} a{pdf} B",
        f"a {rlo}A {lre}B1{pdf} 2{pdf} b",
        f"A {rle}ab 12 B",
        f"a {rlo}AB, 12",
        f"A {pdf}ab{pdf} B",
        "a 1,2.3 b  A 1.2, a",
        "b 1+2+ A  a +12 B",
        "a 12% b  A $1,2 a",
    )
    for row, text in enumerate(texts):
        for column, flags in enumerate((0, LEFTWARD)):
            sheet.hint(HINTS[(row + column) % 2])
            rect = (2 + 64 * column, 2 + 10.5 * row, 59, 8)
            options = {"flags": flags | Flag.NO_WRAP | Flag.NO_CLIP | Flag.NO_FONT_FALLBACK, "trimming": 0}
            sheet.string(text.translate(READ), rect, 6.6, family=BIDI, **options)


def controls(sheet):
    """Separators of lines and paragraphs, form feeds, soft hyphens and other control characters in blocks.

    The font of the first columns has boxes for them, which show where its own glyphs are drawn. That of the last
    one lacks them.
    """
    flags = Flag.NO_FONT_FALLBACK
    texts = (
        "AB\u2028BA",
        "AB\u2029BA",
        "AB\x0cBA",
        "A\x01B\x0bA\x1fB",
        "A\x7fB\x85A\x1cB",
        "AAA\u00adBBB",
    )
    for row, text in enumerate(texts):
        for column, (width, family, more) in enumerate(
            ((40, CONTROLS, 0), (26, CONTROLS, Flag.DISPLAY_FORMAT_CONTROL), (26, KERNED, 0))
        ):
            sheet.hint(HINTS[(row + column) % 2])
            rect = (2 + 42 * column, 2 + 20 * row, width, 18)
            sheet.string(text, rect, 7.4, family=family, flags=flags | more)
    # A soft hyphen where the line ends, in text from right to left too.
    sheet.hint(FITTED)
    sheet.string("AA\u00adB\u00adA\u00adBB", (2, 122, 20, 0), 6.0, family=CONTROLS, flags=flags)
    sheet.string("\u05d0\u05d1\u00ad\u05d2\u05d0", (44, 122, 14, 0), 6.0, family=CONTROLS, flags=flags)


def lacked_controls(sheet):
    """Control characters that the font lacks: GDI+ leaves an em for U+0001, and nothing for the others.

    From U+0082 on only those that have no sign in code page 1252 or none in Windows' fonts are here, as GDI+ draws
    the signs of the others.
    """
    codes = *range(0x20), 0x7F, 0x80, 0x81, 0x85, 0x8D, 0x8F, 0x90, 0x95, 0x9D
    codes = [chr(code) for code in codes if code not in (0x09, 0x0A, 0x0D, 0x01)]
    plain = {"corners": False}
    for row in range(5):
        sheet.hint(HINTS[row % 2])
        texts = codes[row * 8 : row * 8 + 8]
        sheet.string("".join(f"A{one}" for one in texts) + "A", (0, 9 * row, 0, 0), 5.0 + 0.3 * row, **plain)
    for row, size in enumerate((5.2, 7.4, 9.1, 11.0)):
        sheet.hint(HINTS[row % 2])
        sheet.string("A\x01A", (72, (0, 8, 18, 30)[row], 0, 0), size, **plain)
        sheet.string("B\x01\x01\x07B", (0, (45, 54, 65, 78)[row], 0, 0), size * 0.95, family=KERNED, **plain)
    sheet.string("A\x01A", (100, 0, 0, 0), 8.3, style=FontStyle.BOLD, **plain)
    sheet.string("\x01A", (100, 12, 0, 0), 8.7, style=FontStyle.ITALIC, **plain)
    # Tabs, tracking, both ends of a line, and where a line breaks.
    sheet.string("A\x01\tA\x07\tA", (48, 45, 0, 0), 6.1, tracking=1.0, trimming=0, corners=False)
    sheet.string("A\x01A", (48, 55, 0, 0), 6.3, tracking=1.4, trimming=0, corners=False)
    sheet.string("\x01A\x01", (52, 66, 40, 10), 6.6, alignment=CENTER)
    sheet.string("\x02A\x03", (52, 80, 40, 10), 6.8, alignment=FAR)
    sheet.string("A\x01 A\x07A A\x01A", (100, 46, 26, 44), 7.0)
    # Turned, down the page and as paths.
    sheet.string("A\x01A\x07A", (3, 96, 12, 30), 7.7, flags=VERTICAL)
    sheet.add(Save(0), SetWorldTransform((0.9, 0.4, -0.4, 0.9, 26, 94)))
    sheet.string("A\x01A\x07A", (0, 0, 0, 0), 8.0, **plain)
    sheet.add(Restore(0), Save(0), SetWorldTransform((0.02, 0.0, 0.0, 0.02, 72, 94)))
    sheet.string("A\x01A\x07A", (0, 0, 0, 0), 600.0, **plain)
    sheet.add(Restore(0))


def returns(sheet):
    """Carriage returns without a line feed after them, in a font whose glyphs for them and for line feeds have boxes
    and advances, with and without the flag that shows formatting characters, and in a font without such glyphs.
    The fourth row is aligned far, the fifth has no rectangle, and the last one is Hebrew.
    """
    texts = (
        "AB\rBA",
        "AB\r\rBA",
        "AB\n\rBA",
        "\rBA\r",
        "A\rB\r\nA",
        "AAA\rBBB",
        "\u05d0\u05d1\r\u05d2\u05d0",
    )
    for row, text in enumerate(texts):
        for column, (width, family, more) in enumerate(
            ((40, RETURNS, 0), (26, RETURNS, Flag.DISPLAY_FORMAT_CONTROL), (26, CONTROLS, 0))
        ):
            sheet.hint(HINTS[(row + column) % 2])
            rect = (2 + 42 * column, 2 + 18 * row, width, 16) if row != 4 else (2 + 42 * column, 74, 0, 0)
            options = {"alignment": FAR} if row == 3 else {}
            flags = Flag.NO_FONT_FALLBACK | more
            sheet.string(text, rect, 7.4, family=family, flags=flags, corners=row != 4, **options)


def marked(sheet):
    """Marks on Arabic letters that read from left to right."""
    flags = Flag.NO_FONT_FALLBACK
    for row, text in enumerate(("\u0750\u064e\u0751\u0750\u064e", "\u0751\u064e\u0750 \u0750\u064e")):
        for column, hint in enumerate(HINTS):
            sheet.hint(hint)
            options = {"flags": flags | LEFTWARD * (row == column == 1)}
            sheet.string(text, (2 + 64 * column, 2 + 20 * row, 60, 18), 8.3, family=CONTROLS, **options)


def turned_arabic(sheet):
    """Arabic letters that GDI+ reads from left to right: marks before the first of a run, in a font with a dotted
    circle and in one without, and runs without marks whose glyphs GPOS moves, by kerning and a placement."""
    leading = (
        "\u064e\u0750\u064e\u0751",
        "\u064e\u064e\u0751\u0750\u064e",
        "\u064e\u0750\u0751",
        "A \u064e\u0750\u064e",
    )
    rows = [(text, family) for family in (TURNED_ARABIC, CONTROLS) for text in leading]
    rows += [("\u0750\u0751\u0750\u0751", TURNED_ARABIC), ("\u0751\u0750 \u0750\u0751", TURNED_ARABIC)]
    for row, (text, family) in enumerate(rows):
        for column, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + 64 * column, 2 + 12.5 * row, 60, 12)
            sheet.string(text, rect, 8.3, family=family, flags=Flag.NO_FONT_FALLBACK)


TURNED_TEXTS = (
    "\u0750\u064e\u0751",
    "\u0751\u0750\u064e",
    "\u0750\u0751\u064e\u0750",
    "\u0750\u064e\u0751\u0750\u064e",
    "A\u0750\u0751\u0750",
)


def turned_deletion(sheet):
    """Arabic letters that GDI+ reads from left to right, in a font whose composition deletes noon: with marks, where
    noon is a letter of its own or carries the mark, and without marks. GDI+ keeps noon.
    """
    for row, text in enumerate(TURNED_TEXTS):
        for column, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + 64 * column, 2 + 14 * row, 60, 12)
            sheet.string(text, rect, 8.3, family=TURNED_DELETION, flags=Flag.NO_FONT_FALLBACK)


def leftward_deletion(sheet):
    """Text from right to left with runs of Arabic whose every letter the font deletes, alone and beside others, then
    with lines. GDI+ keeps them.
    """
    texts = (
        ("\u0751", 0),
        ("A\u0751", 0),
        ("\u0751A", 0),
        ("A\u0751A", 0),
        ("\u0750A\u0751", 0),
        ("\u0750\u0751\u0750", 0),
        ("\u0751", UNDERLINE | STRIKEOUT),
        ("A\u0751A", UNDERLINE | STRIKEOUT),
    )
    flags = Flag.NO_FONT_FALLBACK | LEFTWARD
    for row, (text, style) in enumerate(texts):
        for column, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + 64 * column, 2 + 15 * row, 60, 13)
            sheet.string(text, rect, 9.3, family=TURNED_DELETION, style=style, flags=flags)


def deletion(sheet):
    """Latin letters of which the font deletes B: alone, between and beside others, and where A and o would join without
    it. Then with lines, and from right to left. GDI+ keeps B.
    """
    texts = (("B", 0), ("ABA", 0), ("BA", 0), ("AB", 0), ("ABo Ao", 0), ("B", UNDERLINE), ("ABA", STRIKEOUT), ("B", 0))
    for row, (text, style) in enumerate(texts):
        flags = Flag.NO_FONT_FALLBACK | (LEFTWARD if row == len(texts) - 1 else 0)
        for column, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + 64 * column, 2 + 15 * row, 60, 13)
            sheet.string(text, rect, 9.3, family=DELETION, style=style, flags=flags)


def letter_forms(sheet):
    """Letters that the font deletes in 15 scripts, and Syriac and Arabic in one font.

    Of each script the first letter takes another form, and two of them join. The Syriac has Alaph after two letters
    that do not join it and by itself, the abbreviation mark first, marks and letters of either script beside the
    other's, and letters of the Syriac Supplement.
    """
    alaph, beth, dalath, waw, abbreviation = "\u0710\u0712\u0715\u0718\u070f"
    beh, alef, tatweel, fatha = "\u0628\u0627\u0640\u064e"
    nya, ja, ra = "\u0860\u0861\u0867"
    texts = [(DELETIONS, first + second + first * 2 + second) for first, second in DELETED.values()]
    texts += [
        (SYRIAC_ARABIC_FAMILY, text)
        for text in (
            waw + alaph * 2 + " " + dalath + alaph * 2,
            alaph * 2,
            abbreviation + beth + alaph,
            beth + beh + beth + beh * 2 + beth,
            beth + fatha + beth + tatweel + beth,
            nya * 3 + ra + ja,
            beth + nya * 2 + beth,
            beh + nya * 2 + alef,
            abbreviation + alaph,
        )
    ]
    flags = Flag.NO_FONT_FALLBACK | Flag.NO_WRAP | Flag.NO_CLIP
    for index, (family, text) in enumerate(texts):
        sheet.hint(HINTS[index % 2])
        rect = (2 + 42 * (index % 3), 2 + 11 * (index // 3), 39, 9)
        sheet.string(text, rect, 8.3 if family == DELETIONS else 10.0, family=family, flags=flags, trimming=0)


def turned_alternate(sheet):
    """The same in a font whose composition replaces noon by a glyph of its own, which takes no joining forms."""
    for row, text in enumerate(TURNED_TEXTS):
        for column, hint in enumerate(HINTS):
            sheet.hint(hint)
            rect = (2 + 64 * column, 2 + 14 * row, 60, 12)
            sheet.string(text, rect, 8.3, family=TURNED_ALTERNATE, flags=Flag.NO_FONT_FALLBACK)


def backward_paths(sheet):
    """The ellipsis for paths in text with a bidirectional analysis: Hebrew, from either side."""
    texts = (
        "\u05d0\u05d1\\\u05d2\u05d0\u05d1\u05d2\\\u05d1\u05d0",
        "AB\\\u05d0\u05d1\u05d2\u05d0\\BA",
        "\u05d0\u05d1\u05d2\u05d0\u05d1\u05d2\u05d0\u05d1",
        "\u05d0\\AB\\\u05d1\u05d2\u05d0\u05d2\u05d1",
    )
    for row, text in enumerate(texts):
        for column, leftward in enumerate((False, True)):
            for line, hint in enumerate(HINTS):
                sheet.hint(hint)
                options = {"trimming": StringTrimming.ELLIPSIS_PATH, "flags": Flag.NO_WRAP | LEFTWARD * leftward}
                rect = (2 + 64 * column, 2 + 30 * row + 12 * line, 40 + 10 * line, 10)
                sheet.string(text, rect, 7.1, family=CONTROLS, **options)


def hangul(sheet):
    """Hangul in the engine for it, with Korean features: syllables, modern jamo as glyphs of their own, and old
    ones in clusters with the forms of ljmo, vjmo and tjmo. A mark after a syllable stands on a dotted circle, and
    one after a hyphen on that. Lines end between modern jamo too.
    """
    texts = (
        "\uac00\ub098 \u1100\u1161\u11a8",
        "\u1113\u1176\u11c3\u1100\u1176\u11a8A",
        "\uac00\u0301 \u1161\u1100-\u0301",
    )
    for column, hint in enumerate(HINTS):
        sheet.hint(hint)
        x = 2 + 64 * column
        for row, text in enumerate(texts):
            sheet.string(text, (x, 2 + 18 * row, 58, 16), 9.5, family=HANGUL_FAMILY)
        sheet.string("\u1100\u1161\u11a8\u1113\u1176\u11c3", (x, 58, 18, 30), 8.7, family=HANGUL_FAMILY)
        sheet.string("\uac00\u1113\u1176A", (x + 24, 58, 30, 16), 10.4, family=HANGUL_FAMILY, style=BOLD)
        sheet.string("\uac00\u1100\u1176\u11a8\u1161", (x, 94, 14, 32), 7.9, family=HANGUL_FAMILY, flags=VERTICAL)


def hangul_tones(sheet):
    """Hangul's tone marks, the first without an advance and the second with one: after syllables, without a
    syllable, after clusters of modern and old jamo, twice, and after a hyphen. DrawString keeps them in runs of their
    own. The last row has marks on a hyphen that more Hangul follows in the same run.
    """
    texts = (
        "\uac00\u302e\ub098\u302f",
        "\u302eA \u302f\uac00",
        "\u1100\u1161\u302e\u1100\u1161\u11a8\u302f",
        "\u1113\u1176\u302f\uac00\u302e\u302e",
        "-\u302eA -\u302f\ub098",
        "\uac00-\u0301\uac00 \u1100-\u0301\u0301\u1161",
    )
    for column, hint in enumerate(HINTS):
        sheet.hint(hint)
        for row, text in enumerate(texts):
            sheet.string(text, (2 + 64 * column, 2 + 18 * row, 58, 16), 9.5, family=HANGUL_MORE)


def hangul_positions(sheet):
    """Upright Hangul in vertical text, in a font that positions it in ``vpal`` and ``vkrn``: ga moves up and
    advances less, na moves across the column, and ga before na kerns. The first form of an old jamo moves too.
    Each text is fitted to the grid in the first four columns and not in the last four.
    """
    texts = (
        "\uac00\ub098\uac00\uac00",
        "\ub098\uac00\ub098A",
        "\u1100\u1161\u11a8\uac00\ub098",
        "\u1113\u1176\uac00\u1113\u1176\u11a8",
    )
    flags = VERTICAL | Flag.NO_FONT_FALLBACK
    for column, (hint, text) in enumerate((hint, text) for hint in HINTS for text in texts):
        sheet.hint(hint)
        rect = (2 + 16 * column, 2, 13, 60)
        sheet.string(text, rect, 8.3, family=HANGUL_MORE, flags=flags)
    # The same in a font without positions.
    for column, (hint, text) in enumerate((hint, text) for hint in HINTS for text in texts):
        sheet.hint(hint)
        rect = (2 + 16 * column, 66, 13, 60)
        sheet.string(text, rect, 8.3, family=HANGUL_FAMILY, flags=flags)


HANGUL_CLUSTERS = (
    ("\u1113\u1176", 10.2),
    ("\u1113\u1161\u11a8", 11.1),
    ("\u1113\u1161\u11c3", 10.6),
    ("\u1100\u1176\u11a8", 7.0),
    ("\u1113\u1176\u11a8", 9.7),
    ("\u1113\u1161", 9.3),
    ("\u1100\u1176\u11c3", 7.9),
    ("\u1113\u1176", 12.0),
    ("\u1100\u1176", 8.4),
    ("\u1113\u1176\u11c3", 10.6),
    ("\u1113\u1161\u11c3", 10.2),
    ("\u1100\u1176\u11a8", 7.5),
    ("\u1113\u1161\u11a8", 11.5),
    ("\u1100\u1176\u11c3", 8.8),
    ("\u1113\u1176\u11a8", 8.4),
    ("\u1113\u1161", 9.7),
    ("\u1113\u1176\u11c3", 11.1),
    ("\u1113\u1176", 7.9),
    ("\u1100\u1176", 11.5),
    ("\u1113\u1161\u11a8", 7.0),
    ("\u1113\u1176\u11a8", 10.6),
    ("\u1100\u1176\u11c3", 7.5),
    ("\u1113\u1161\u11c3", 9.3),
    ("\u1113\u1176\u11c3", 12.0),
)


def hangul_clusters(sheet):
    """Upright clusters of two and three old jamo in vertical text, one in each column, whose glyphs stand side by
    side across it. Their widths and sizes vary, so that where grid fitting puts each glyph shows how it divides
    the cluster. The first three rows are fitted to the grid, the last one is not.
    """
    flags = VERTICAL | Flag.NO_CLIP | Flag.NO_FONT_FALLBACK
    cells = [(text, size, FITTED) for text, size in HANGUL_CLUSTERS]
    cells += [(text, size, UNFITTED) for text, size in HANGUL_CLUSTERS[::3]]
    for at, (text, size, hint) in enumerate(cells):
        sheet.hint(hint)
        rect = (2 + 15 * (at % 8), 2 + 31 * (at // 8), 15, 28)
        sheet.string(text, rect, size, family=HANGUL_FAMILY, corners=False, flags=flags)


def syriac_nko(sheet):
    """Syriac and N'Ko, which join as Arabic does: every form of the faces' letters, Alaph after each kind of
    letter, a ligature, marks, digits and Latin, each read from the left and from the right.
    """
    alaph, beth, dalath, rish, lamadh, pthaha, sam, stop = "\u0710\u0712\u0715\u072a\u0720\u0730\u070f\u0700"
    a, ba, joiner, tone, zero, one, comma = "\u07ca\u07d3\u07fa\u07eb\u07c0\u07c1\u07f8"
    syriac = (
        beth * 3 + " " + beth,
        alaph + " " + beth + alaph + " " + dalath + alaph + " " + rish + alaph,
        alaph + beth + " " + beth + alaph + beth + " " + dalath + alaph + beth,
        lamadh + alaph + " " + lamadh * 3 + " " + beth + pthaha + beth,
        beth + sam + beth + " " + stop + "A " + beth + beth + " 11",
    )
    nko = (
        ba * 3 + " " + a + " " + ba + a,
        ba + joiner + ba + " " + a + tone + ba,
        zero + one + comma + " A " + ba + ba + " 1",
    )
    for row, (text, family) in enumerate(
        [(text, SYRIAC_FAMILY) for text in syriac] + [(text, NKO_FAMILY) for text in nko]
    ):
        for column, flags in enumerate((0, LEFTWARD)):
            sheet.hint(HINTS[(row + column) % 2])
            rect = (2 + 64 * column, 2 + 15.5 * row, 59, 13)
            options = {"flags": flags | Flag.NO_WRAP | Flag.NO_CLIP | Flag.NO_FONT_FALLBACK, "trimming": 0}
            sheet.string(text, rect, 11.0, family=family, **options)


def thai(sheet):
    """Thai and Lao: sara am that comes apart, marks on letters and on vowels, and letters losing a descender.

    Each line has one font: on the left the one with OpenType layout, on the
    right the one with Windows' glyphs for private use instead. The last cells
    break lines at spaces only, as no dictionary is needed there.
    """
    ko, yo, do, po = "\u0e01\u0e0d\u0e0e\u0e1b"
    am, ek, tho, i, u, uu, phinthu = "\u0e33\u0e48\u0e49\u0e34\u0e38\u0e39\u0e3a"
    e, ai, hanakat, thanthakhat = "\u0e40\u0e44\u0e31\u0e4c"
    lao_ko, lao_kho, lao_am, lao_ek, lao_i, lao_u, lao_e, lao_kan = "\u0e81\u0e82\u0eb3\u0ec8\u0eb4\u0eb8\u0ec0\u0eb1"
    texts = (
        f"{ko}{am} {ko}{ek}{am} A{ko}{tho}{am}",
        f"{po}{i}{ek} {po}{ek} {po}{thanthakhat}",
        f"{yo}{u} {do}{uu} {yo}{phinthu} {yo}{ek}",
        f"{e}{ko}{i}{tho} {ai}{ko}{ek} {ko}{hanakat}{ek}",
        f"{ek}{ko} {ko}{ek}{ek} {po}{u}{tho}",
        f"{lao_ko}{lao_am} {lao_ko}{lao_ek}{lao_am}",
        f"{lao_ko}{lao_i}{lao_ek} {lao_e}{lao_kho} {lao_ko}{lao_kan}",
        f"{lao_kho}{lao_u} A{lao_ko}{lao_u}{lao_ek}",
    )
    for row, text in enumerate(texts):
        for column, family in enumerate((THAI, PLAIN_THAI)):
            sheet.hint(HINTS[row % 2])
            rect = (2 + 64 * column, 3 + 12 * row, 60, 11)
            options = {"alignment": (NEAR, CENTER, FAR)[row % 3], "flags": Flag.NO_WRAP}
            sheet.string(text, rect, 9.0, family=family, corners=False, **options)
    for column, family in enumerate((THAI, PLAIN_THAI)):
        sheet.hint(FITTED)
        text = f"{ko}{ek}{am} {po}{i} {yo}{u}{ek} {lao_ko}{lao_am}"
        sheet.string(text, (2 + 64 * column, 101, 24, 26), 9.0, family=family)
        sheet.string(text, (30 + 64 * column, 101, 32, 26), 7.5, family=family, alignment=CENTER)


def lao(sheet):
    """Lao in a font with substitutions for it: the order of its marks, and those that stand on a dotted circle."""
    ko, kho, nyo, aa, am, e = "\u0e81\u0e82\u0e8d\u0eb2\u0eb3\u0ec0"
    i, u, virama, lo, ek, tho, kan = "\u0eb4\u0eb8\u0eba\u0ebc\u0ec8\u0ec9\u0eb1"
    texts = (
        (ko + am, ko + ek + am, ko + i + tho + am, ko + u + am, am, am + ek),
        (kho + u + ek, kho + lo + aa, kho + virama + ko, ko + i + ek, ko + ek + i, ko + kan + ek),
        (i, ek, u + ek, "A" + i, "A" + u, virama),
        (e + i, e + ko + i + tho, ko + aa + ek, ko + " " + i, ko + i + i, ko + ek + tho),
        (ko + i + u, ko + ek + u, ko + virama + u, ko + i + virama, e + virama, aa + virama),
        (nyo + tho + am + ko, kho + am + i, ko + lo + virama + ek, ko + am + am, i + ek + nyo, e + am),
    )
    for row, line in enumerate(texts):
        for column, text in enumerate(line):
            sheet.string(text, (2 + 21 * column, 1 + 21 * row, 0, 0), 10.0, family=LAO, **TIGHT)


def postscript_smooth(sheet):
    """Smoothed letters with PostScript outlines, plain and bold, which Windows makes wider at small sizes.

    The lower lines have a font that gives the width of its stems. The last letters are bold in ClearType.
    """
    lines = (
        (CFF, SMOOTH, (7, 8, 10, 12), (0, FontStyle.BOLD)),
        (CFF, SMOOTH, (18, 22, 14), (0, FontStyle.BOLD)),
        (CFF_STEMS, SMOOTH_FITTED, (7, 9, 11, 13), (0, FontStyle.BOLD)),
        (CFF_STEMS, SMOOTH_FITTED, (17, 20, 15), (0, FontStyle.BOLD)),
        (CFF, CLEAR, (8, 11, 13, 16, 19, 26), (FontStyle.BOLD,)),
    )
    y = 1
    for family, hint, sizes, styles in lines:
        sheet.hint(hint)
        x = 1
        for size, style in product(sizes, styles):
            sheet.string("BA", (x + size // 20 + 1, y, 0, 0), float(size), style=style, family=family, **TIGHT)
            x += size * 21 // 20 + 4
        y += max(sizes) * 6 // 5 + 1


def postscript_smooth_worlds(sheet):
    """Gray letters with PostScript outlines, which Windows makes wider by the length of their font's standard stem.

    The upper row is level, in a font that states no stem and in the same with twice the units to the em. The other
    letters are in worlds that stretch or slant them, and in italic, in these fonts and in two that state their stem.
    """
    sheet.hint(SMOOTH)
    x = 1
    for family, size in ((CFF, 15), (CFF_HALVES, 12), (CFF, 44), (CFF_HALVES, 20)):
        sheet.string("A", (x, 0, 0, 0), float(size), family=family, **TIGHT)
        x += size * 3 // 4 + 4
    wide, high, right, down = (1.5, 0.0, 0.0, 1.0), (1.0, 0.0, 0.0, 1.6), (1.0, 0.0, 0.5, 1.0), (1.0, 0.5, 0.0, 1.0)
    lines = (
        (82, 4, ((CFF_HALVES, down, 17), (LETTERS, down, 9))),
        (2, 44, ((CFF, wide, 13), (CFF_STEMS, wide, 11), (LETTERS, wide, 17), (CFF_HALVES, wide, 10))),
        (2, 68, ((CFF, high, 17), (CFF_STEMS, high, 9), (LETTERS, high, 15), (CFF_HALVES, high, 14))),
        (2, 100, ((CFF, right, 11), (CFF_STEMS, right, 13), (LETTERS, right, 22))),
    )
    for x, y, cells in lines:
        for family, matrix, size in cells:
            for style in (0, ITALIC):
                sheet.add(Save(0), SetWorldTransform((*matrix, x, y)))
                sheet.string("A", (0, 0, 0, 0), float(size), style=style, family=family, **TIGHT)
                sheet.add(Restore(0))
                x += int(size * (matrix[0] + matrix[2]) * 0.7) + 3


def postscript_letters(sheet):
    """Small letters with PostScript outlines, whose gaps Windows opens where they aren't smoothed."""
    sheet.hint(UNFITTED)
    y = 1
    for size, text in ((7, ALL), (8, ALL), (9, ALL), (10, ALL), (12, ALL[:12]), (12, ALL[12:]), (15, ALL[4:14])):
        sheet.string(text, (1, y, 0, 0), float(size), family=LETTERS, **TIGHT)
        y += size * 5 // 4 + 1
    sheet.hint(SMOOTH)
    sheet.string(ALL, (1, y, 0, 0), 9.0, family=LETTERS, **TIGHT)


def postscript_hints(sheet):
    """Letters with PostScript outlines whose stems have hints, and round ones, in each kind of smoothing."""
    lines = (
        (BARS, "H6", SMOOTH, (12, 17, 21, 25), 0),
        (BARS, "H6", CLEAR, (13, 18, 22, 24), 0),
        (BARS, "D4", SMOOTH, (15, 20), FontStyle.BOLD),
        (CFF, "C", SMOOTH, (9, 12, 14, 22, 32), 0),
        (CFF, "C", CLEAR, (11, 16, 23, 30), 0),
    )
    y = 1
    for family, text, hint, sizes, style in lines:
        sheet.hint(hint)
        x = 1
        for size in sizes:
            sheet.string(text, (x, y, 0, 0), float(size), style=style, family=family, **TIGHT)
            x += size * len(text) * 3 // 4 + 4
        y += max(sizes)


def postscript_forced_bold(sheet):
    """Letters of a font that asks for bold small letters, which GDI+ doesn't do."""
    every = "omEsgd"
    lines = (
        (FITTED, ((8, every, 0), (11, every, 0)), 13),
        (FITTED, ((14, every, 0), (16, "oEs", 0)), 20),
        (CLEAR, ((9, every, 0), (12, every, 0)), 15),
        (CLEAR, ((15, every, 0), (10, "omEs", FontStyle.BOLD)), 19),
        (SMOOTH, ((13, every, 0), (17, "omE", 0)), 20),
    )
    _hinted_lines(sheet, FORCED, lines)


def _hinted_lines(sheet, family, lines, y=0):
    """Lines of texts, each as (size, text, style), with how they are smoothed and how high they are."""
    for hint, texts, high in lines:
        sheet.hint(hint)
        x = 1
        for size, text, style in texts:
            sheet.string(text, (x, y, 0, 0), float(size), style=style, family=family, **TIGHT)
            x += size * len(text) * 7 // 10 + 3
        y += high


def postscript_curves(sheet):
    """Letters with curves and hints of all kinds, in each kind of smoothing, slanted and bold."""
    every = "omEsgdtzwx"
    lines = (
        (SMOOTH, ((9, every, 0), (8, "omEgdtz", 0)), 11),
        (SMOOTH, ((13, every, 0), (12, every[6:], 0)), 15),
        (CLEAR, ((10, every, 0), (11, every[1:7], 0)), 13),
        (CLEAR, ((14, every, 0), (15, "sg", 0)), 17),
        (FITTED, ((9, every, 0), (11, every[:7], 0)), 13),
        (FITTED, ((14, every, 0), (12, every[2:5], 0)), 17),
        (SMOOTH, ((16, "omEs", FontStyle.ITALIC), (17, "Etwx", FontStyle.BOLD)), 20),
        (CLEAR, ((17, "omEg", FontStyle.BOLD), (19, "Esm", FontStyle.ITALIC)), 21),
    )
    _hinted_lines(sheet, HINTED, lines)


def postscript_strokes(sheet):
    """Letters of many strokes in a font that says it is for Japanese, in each kind of smoothing, slanted and bold."""
    every = "abcdefghij"
    lines = (
        (FITTED, ((9, every, 0), (8, "abdefg", 0)), 11),
        (FITTED, ((12, every, 0), (11, "cdg", 0)), 14),
        (FITTED, ((15, every, 0),), 17),
        (CLEAR, ((10, every, 0), (13, "abch", 0)), 15),
        (CLEAR, ((14, every, 0), (11, "de", 0)), 16),
        (CLEAR, ((17, every, 0),), 19),
        (SMOOTH, ((10, every, 0), (12, "abcd", 0)), 14),
        (CLEAR, ((16, "acd", FontStyle.BOLD), (18, "acdg", FontStyle.ITALIC)), 20),
    )
    _hinted_lines(sheet, STROKES, lines)


def postscript_counters(sheet):
    """Tips within thin stems that a counter mask spaces, or not, in each kind of smoothing, and slanted."""
    every = "klmn"
    lines = (
        (FITTED, ((8, every, 0), (9, every, 0), (10, every, 0)), 12),
        (FITTED, ((11, every, 0), (12, every, 0), (13, every, 0)), 15),
        (CLEAR, ((14, every, 0), (15, every, 0)), 17),
        (CLEAR, ((16, every, 0), (17, every, 0)), 19),
        (CLEAR, ((18, "kn", FontStyle.ITALIC), (19, "kln", 0)), 21),
        (SMOOTH, ((20, every, 0), (21, "kn", 0)), 23),
    )
    _hinted_lines(sheet, STROKES, lines)


def postscript_turned(sheet):
    """Letters of many strokes and ones with arches, very small or slanted, and turned, mirrored and stretched."""
    italic, bold = FontStyle.ITALIC, FontStyle.BOLD
    lines = (
        (FITTED, ((8, "c", 0), (6, "abcefghij", 0), (7, "abcdefghi", 0)), 10),
        (FITTED, ((13, "dijm", 0), (14, "abcg", italic)), 17),
    )
    _hinted_lines(sheet, STROKES, lines)
    _hinted_lines(sheet, HINTED, ((FITTED, ((16, "mo", italic), (13, "mE", italic), (18, "msw", italic)), 20),), 27)
    up, over, down = (0.0, -1.0, 1.0, 0.0), (-1.0, 0.0, 0.0, -1.0), (0.0, 1.0, -1.0, 0.0)
    cells = (
        (2, 126, up, FITTED, 12, "abcdg", 0, STROKES),
        (18, 126, up, CLEAR, 15, "acdh", 0, STROKES),
        (38, 126, up, FITTED, 10, "mEsg", 0, HINTED),
        (126, 64, over, FITTED, 11, "abdg", 0, STROKES),
        (126, 82, over, CLEAR, 14, "mEsg", 0, HINTED),
        (4, 72, (1.0, 0.0, 0.0, -1.0), FITTED, 9, "dg", 0, STROKES),
        (126, 86, down, FITTED, 17, "mEg", 0, HINTED),
        (104, 86, down, CLEAR, 16, "cdh", 0, STROKES),
        (52, 84, (1.0, 0.0, 0.0, 1.5), FITTED, 10, "abcd", 0, STROKES),
        (56, 106, (0.7, 0.0, 0.0, 1.0), CLEAR, 17, "cdg", bold, STROKES),
    )
    for x, y, matrix, hint, size, text, style, family in cells:
        sheet.hint(hint)
        sheet.add(Save(0), SetWorldTransform((*matrix, float(x), float(y))))
        sheet.string(text, (0, 0, 0, 0), float(size), style=style, family=family, **TIGHT)
        sheet.add(Restore(0))


def postscript_flex(sheet):
    """Letters with pairs of shallow curves, which are drawn straight in small letters, in each kind of smoothing."""
    every = "IluH"
    lines = (
        (FITTED, ((9, every, 0), (11, every, 0), (13, every, 0)), 14),
        (FITTED, ((15, every, 0), (17, every, 0)), 18),
        (FITTED, ((21, "IlH", 0), (24, "IlH", 0)), 25),
        (CLEAR, ((10, every, 0), (12, every, 0), (14, every, 0)), 16),
        (CLEAR, ((16, every, 0), (19, every, 0)), 20),
        (SMOOTH, ((18, every, 0), (22, "IlH", 0)), 23),
    )
    _hinted_lines(sheet, HINTED, lines)


def postscript_arches(sheet):
    """Unsmoothed letters whose arches cross themselves between their stems, a hundredth of a pixel apart at 16."""
    lines = (
        (FITTED, ((16, "mm", 0), (16, "omE", BOLD), (16, "mE", ITALIC), (10, "m", 0)), 21),
        (FITTED, ((15, "msm", 0), (17, "mE", 0), (18, "mg", BOLD)), 24),
        (FITTED, ((19, "msm", 0), (20, "mE", 0), (12, "mm", 0)), 26),
        (FITTED, ((22, "mgm", 0), (23, "ms", 0)), 28),
        (FITTED, ((26, "mEm", 0), (24, "mm", 0)), 29),
    )
    _hinted_lines(sheet, HINTED, lines)


def smoothed_as_whole(sheet):
    """Upright characters in a simulated italic that are paths, in columns whose own letters aren't.

    The font of the column decides for all of its characters whether they are smoothed. With the hint that also fits
    letters to the grid, only turned columns are.
    """
    flags = VERTICAL | Flag.NO_FONT_FALLBACK | Flag.NO_CLIP
    wide, turned = (1.4, 0.0, 0.0, 1.0), (1.38, 0.2, -0.2, 1.0)
    cells = (
        (SMOOTH_FITTED, UPRIGHT_CFF, ITALIC, wide, "\u3001", -153, -9),
        (SMOOTH, UPRIGHT_CFF, ITALIC, wide, "\u3001", -110, -9),
        (SMOOTH_FITTED, UPRIGHT, BOLD | ITALIC, wide, "\u3001", -69, -9),
        (SMOOTH_FITTED, UPRIGHT, ITALIC, wide, "\u3042", -36, 14),
        (SMOOTH_FITTED, UPRIGHT_CFF, ITALIC, turned, "\u3001", -66, 38),
    )
    for hint, family, style, world, text, x, y in cells:
        sheet.hint(hint)
        sheet.add(Save(0), SetWorldTransform((*world, float(x), float(y))))
        sheet.string(text, (0, 0, 110, 0), 110.0, family=family, style=style, flags=flags, corners=False)
        sheet.add(Restore(0))


def devanagari(sheet):
    """Devanagari: the vowel sign i moved before its consonants, half forms, reph, ra below, conjuncts and marks.

    Each string is a line of its own in the font of indic_font.py, with
    joiners that keep a half form or a virama, and signs without a consonant,
    which get a dotted circle. The last cells break lines at spaces only.
    """
    ka, ga, ta, na, pa, ya, ra, ssa, a = "\u0915\u0917\u0924\u0928\u092a\u092f\u0930\u0937\u0905"
    virama, nukta, anusvara, candrabindu, visarga = "\u094d\u093c\u0902\u0901\u0903"
    aa, i, ii, u, uu, e, ai, o = "\u093e\u093f\u0940\u0941\u0942\u0947\u0948\u094b"
    zwnj, zwj, danda = "\u200c\u200d\u0964"
    texts = (
        f"{ka} {ka}{i} {ka}{ii} {ka}{u} {ka}{uu}",
        f"{ka}{virama}{ta} {ka}{virama}{ta}{i} {ga}{virama}{na}{virama}{ya}{i}",
        f"{ra}{virama}{ka} {ra}{virama}{ka}{i} {ra}{virama}{ka}{anusvara} {ra}{virama}{ka}{virama}{ya}",
        f"{ka}{virama}{ra} {pa}{virama}{ra}{i} {ta}{virama}{ra}{u} {ra}{virama}{ra}",
        f"{ka}{virama}{ssa} {ka}{virama}{zwj}{ssa} {ka}{virama}{zwnj}{ssa} {ta}{virama}{ta}",
        f"{ka}{e}{anusvara} {ka}{ai} {ka}{o} {ka}{aa}{candrabindu} {pa}{visarga}",
        f"{virama}{ka} {i} {ka}{nukta}{i} {a}{anusvara}{danda}",
        f"A{ka}{i}A {ka}{virama} {ya}{virama}{ka}{i}{e}",
    )
    for row, text in enumerate(texts):
        sheet.hint(HINTS[row % 2])
        rect = (2, 3 + 12 * row, 124, 11)
        options = {"alignment": (NEAR, CENTER, FAR)[row % 3], "flags": Flag.NO_WRAP}
        sheet.string(text, rect, 9.0, family=DEVANAGARI, corners=False, **options)
    sheet.hint(FITTED)
    text = f"{ka}{i} {ra}{virama}{ka}{i} {ka}{virama}{ta}{i} {pa}{virama}{ra}"
    for column, (width, size) in enumerate(((28, 9.0), (36, 7.5), (54, 9.0))):
        x = (2, 34, 72)[column]
        sheet.string(text, (x, 101, width, 26), size, family=DEVANAGARI, alignment=column % 3)


def indic(sheet):
    """Bengali, Tamil and Malayalam in the Indic engine, in the second font of indic_font.py.

    Each row has vowel signs before the consonant and vowel signs of two parts, then the forms of each script:
    Bengali's reph, ra below, ya after the consonant, a conjunct and two half forms in a ligature; Tamil's conjunct
    and a pulli that stays; Malayalam's ra sign before the consonant, chillus with a joiner and of their own, and dot
    reph. Signs without a consonant get a dotted circle. The last cells break lines at spaces only.
    """
    bka, bta, bya, bra, bssa, bv = "\u0995\u09a4\u09af\u09b0\u09b7\u09cd"
    baa, bi, bu, be, bo, bau = "\u09be\u09bf\u09c1\u09c7\u09cb\u09cc"
    tka, tta, tssa, tv, ti, te, to, tau = "\u0b95\u0ba4\u0bb7\u0bcd\u0bbf\u0bc6\u0bca\u0bcc"
    mka, mta, mna, mra, mv, me, mo, mu = "\u0d15\u0d24\u0d28\u0d30\u0d4d\u0d46\u0d4a\u0d41"
    zwj = "\u200d"
    texts = (
        f"{bka} {bka}{bi} {bka}{be} {bka}{bo} {bka}{bau} {bka}{bu}\u0982",
        f"{bra}{bv}{bka} {bka}{bv}{bya} {bka}{bv}{bra}{bi} {bka}{bv}{bssa} {bta}{bv}{bta}",
        f"{bra}{bv}{bka}{bv}{bya}{bi} {bi} {bka}{bv} A{be}",
        f"{tka} {tka}{ti} {tka}{te} {tka}{to} {tka}{tau} {tta}{te}{tta}",
        f"{tka}{tv}{tssa} {tka}{tv}{tka} {tka}{tv}{tssa}{te} {te}",
        f"{mka} {mka}{me} {mka}{mo} {mka}{mv}{mra} {mka}{mv}{mra}{me} {mka}{mu}",
        f"{mna}{mv}{zwj} {mra}{mv}{zwj} {mra}{mv}{mka} \u0d7b{mta} {mta}{mv}{mta}",
    )
    for row, text in enumerate(texts):
        sheet.hint(HINTS[row % 2])
        rect = (2, 3 + 12 * row, 124, 11)
        options = {"alignment": (NEAR, CENTER, FAR)[row % 3], "flags": Flag.NO_WRAP}
        sheet.string(text, rect, 9.0, family=INDIC, corners=False, **options)
    sheet.hint(FITTED)
    texts = (
        f"{bka}{bi} {bra}{bv}{bka}{bi} {bka}{bo}",
        f"{tka}{te} {tka}{tv}{tssa} {tka}{to}",
        f"{mka}{mv}{mra}{me} {mka}{mo}",
    )
    for column, text in enumerate(texts):
        sheet.string(text, (2 + 42 * column, 89, 30, 38), 8.0, family=INDIC, alignment=column % 3)


def indic_more(sheet):
    """Gurmukhi, Gujarati, Oriya, Telugu and Kannada in the Indic engine, in the third font of indic_font.py.

    A row for each script: the vowel signs before the consonant and of two parts, reph, half forms, forms below and
    after the base, conjuncts, Gurmukhi's tippi and addak, and Telugu's reph with a joiner. Signs without a consonant
    get a dotted circle. The last cells break lines at spaces only.
    """
    texts = (
        "\u0a15 \u0a15\u0a3f \u0a15\u0a4d\u0a30 \u0a15\u0a4d\u0a2f\u0a3f \u0a15\u0a71\u0a15 \u0a15\u0a70 \u0a3f",
        "\u0a95\u0abf \u0ab0\u0acd\u0a95 \u0a95\u0acd\u0ab0 \u0a95\u0acd\u0aa4 \u0a95\u0acd\u0ab7\u0abf \u0ab0\u0acd\u0a95\u0abf",
        "\u0b15\u0b47 \u0b15\u0b48 \u0b15\u0b4b \u0b15\u0b4c \u0b30\u0b4d\u0b15 \u0b15\u0b4d\u0b2f\u0b47 \u0b47",
        "\u0c15\u0c46 \u0c15\u0c48 \u0c15\u0c4d\u0c15 \u0c30\u0c4d\u0c15 \u0c30\u0c4d\u200d\u0c15 \u0c15\u0c4d\u0c37",
        "\u0c95\u0cbf \u0c95\u0cc0 \u0c95\u0cca \u0c95\u0ccb \u0cb0\u0ccd\u0c95 \u0c95\u0ccd\u0c95 \u0c95\u0ccd\u0cb7",
        "\u0cb0\u0ccd\u0c95\u0ccd\u0c95\u0cca A\u0cc6 \u0c95\u0ccd \u0b30\u0b4d\u0b15\u0b4d\u0b2f",
    )
    for row, text in enumerate(texts):
        sheet.hint(HINTS[row % 2])
        rect = (2, 3 + 12 * row, 124, 11)
        options = {"alignment": (NEAR, CENTER, FAR)[row % 3], "flags": Flag.NO_WRAP}
        sheet.string(text, rect, 9.0, family=INDIC_MORE, corners=False, **options)
    sheet.hint(FITTED)
    texts = (
        "\u0a15\u0a3f \u0a95\u0acd\u0ab0 \u0ab0\u0acd\u0a95\u0abf",
        "\u0b15\u0b4b \u0c15\u0c4d\u0c15 \u0c15\u0c48",
        "\u0cb0\u0ccd\u0c95 \u0c95\u0cca \u0c95\u0ccd\u0c95",
    )
    for column, text in enumerate(texts):
        sheet.string(text, (2 + 42 * column, 78, 30, 48), 8.0, family=INDIC_MORE, alignment=column % 3)


def indic_positions(sheet):
    """Devanagari in fonts that position marks and kern in ``dev2`` but substitute nothing: one without GSUB and one
    whose GSUB has only a stylistic alternate. Whether the vowel sign i moves before its consonant, signs without a
    consonant stand on a dotted circle, and marks and kerning are positioned. The last cells break lines at spaces.
    """
    ka, ga, ta, pa, ra, ssa, a = "\u0915\u0917\u0924\u092a\u0930\u0937\u0905"
    virama, nukta, anusvara, visarga = "\u094d\u093c\u0902\u0903"
    i, ii, u, uu, e, ai, o = "\u093f\u0940\u0941\u0942\u0947\u0948\u094b"
    texts = (
        f"{ka} {ka}{i} {ka}{ii} {ka}{u} {ka}{uu}",
        f"{ka}{ka}{ga} {ka}{ta} {ra}{virama}{ka} {ka}{virama}{ssa}",
        f"{ka}{e}{anusvara} {ka}{ai} {ka}{o} {pa}{visarga} {ka}{nukta}{i}",
        f"{virama}{ka} {i} {u} {a}{anusvara}\u0964 A{ka}{i}A",
    )
    for row, (family, text) in enumerate(
        (family, text) for family in (INDIC_POSITIONS, INDIC_ALTERNATES) for text in texts
    ):
        sheet.hint(HINTS[row % 2])
        rect = (2, 3 + 12 * row, 124, 11)
        options = {"alignment": (NEAR, CENTER, FAR)[row % 3], "flags": Flag.NO_WRAP | Flag.NO_FONT_FALLBACK}
        sheet.string(text, rect, 9.0, family=family, corners=False, **options)
    sheet.hint(FITTED)
    for column, family in enumerate((INDIC_POSITIONS, INDIC_ALTERNATES)):
        text = f"{ka}{i} {ka}{ka} {ka}{u}{anusvara}"
        sheet.string(text, (2 + 64 * column, 101, 30, 26), 9.0, family=family, flags=Flag.NO_FONT_FALLBACK)


def arabic_numbers(sheet):
    """Numbers among Arabic letters, from either side: European, Arabic-Indic and Extended Arabic-Indic digits, with
    the separators, signs and terminators of numbers between and beside them, European and Arabic ones.
    """
    arabic = str.maketrans(
        "0123456789bax", "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669\u0628\u0627\u066a"
    )
    persian = str.maketrans("0123456789", "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9")

    def a(text):
        return text.translate(arabic)

    def b(text):
        return text.translate(persian)

    decimal, thousands, comma, nbsp = "\u066b\u066c\u060c\u00a0"
    texts = (
        f"{a('bb')} 12 {a('bb')} 3",
        f"{a('bb')} {a('12')} {a('bb')} {a('3')}",
        f"{a('bb')} 1,2.3 {a('ba')} 4.",
        f"{a('bb')} {a('1')}{decimal}{a('2')}{thousands}{a('3')} 4{decimal}5",
        f"{a('bb')} 12% $3 {a('b')} #4\u00b0",
        f"{a('bb')} {a('12x')} %{a('3')} {a('4')}%",
        f"{a('bb')} 1+2-3 {a('b')} -4 5+",
        f"{a('bb')} 1/2:3 4{comma}5 6{nbsp}7",
        f"{a('bb')} {b('12')} {b('3')},{b('4')} {b('5')}{a('6')}",
        f"12 {a('bb')} 34 A 56 {a('b')}",
        f"A 12 {a('bb')}, 3 A {a('45')}",
        f"{a('bb')} 1,,2 3! 4 5 ,6 {a('b')}",
    )
    flags = Flag.NO_WRAP | Flag.NO_CLIP | Flag.NO_FONT_FALLBACK
    for row, text in enumerate(texts):
        for column, direction in enumerate((0, LEFTWARD)):
            sheet.hint(HINTS[(row + column) % 2])
            rect = (2 + 64 * column, 2 + 10.5 * row, 59, 8)
            sheet.string(text, rect, 6.6, family=NUMBERS_FAMILY, flags=flags | direction, trimming=0)


def syllabics(sheet):
    """Ethiopic, Cherokee and Canadian syllabics in the generic engine, Lisu, which GDI+ takes for Yi radicals, and
    signs at the ends of three blocks of India.

    Each script's ligature is for its own tag only. Ethiopic's gemination mark is a mark to the font but a letter to
    GDI+, and lines can end after its wordspace and full stop. The narrow cells break lines.
    """
    texts = (
        "\u1200\u1208 \u12a0\u135f\u1361\u1208\u1362 \u1369\u1200",
        "\u13a0\u13a1 \u13f5\u13a0 \u1401\u140a \u1400\u1401\u166e",
        "\ua4d0\ua4d1\ua4f8 \ua4fe\ua4d0\ua4ff A\ua4d1",
        "\u0af0\u0af1 \u0b70\u0b71 \u0cf1 A",
    )
    for row, text in enumerate(texts):
        sheet.hint(HINTS[row % 2])
        rect = (2, 3 + 14 * row, 124, 13)
        options = {"alignment": (NEAR, CENTER, FAR)[row % 3], "flags": Flag.NO_WRAP | Flag.NO_FONT_FALLBACK}
        sheet.string(text, rect, 9.0, family=SYLLABICS, corners=False, **options)
    sheet.hint(FITTED)
    texts = (
        "\u1200\u1208\u1361\u12a0\u1200\u1362\u1208\u12a0\u1361\u1200",
        "\u1401\u140a\u1401 \u13a0\u13a1\u13f5",
        "\ua4d0\ua4d1\ua4d0\ua4fe\ua4d1\ua4d0\ua4ff",
    )
    for column, text in enumerate(texts):
        sheet.string(text, (2 + 42 * column, 62, 30, 64), 8.0, family=SYLLABICS, flags=Flag.NO_FONT_FALLBACK)


def thaana(sheet):
    """Thaana from right to left: letters with the fili above and below, sukun and a ligature with it, a fili without
    a letter, Thaana's comma, digits and Latin among it. The upper rows have a font with `thaa` layout, the lower ones
    the same glyphs without OpenType layout. Each half has a row from the right, one in a paragraph from the left,
    and a narrow box that breaks lines.
    """
    haa, shaviyani, noonu, raa, baa, alifu = "\u0780\u0781\u0782\u0783\u0784\u0787"
    aba, aabaa, ibi, eebee, ubu, sukun = "\u07a6\u07a7\u07a8\u07a9\u07aa\u07b0"
    texts = (
        f"{haa}{aba}{noonu}{sukun} {raa}{ibi}{baa}{aabaa} {haa}{sukun}{alifu}{eebee}",
        f"{shaviyani}{ubu}{noonu}{aba}\u060c {aba}{raa} 12 A{baa}{ibi}.",
    )
    for half, family in enumerate((THAANA, PLAIN_THAANA)):
        y = 2 + 62 * half
        for row, text in enumerate(texts):
            sheet.hint(HINTS[(row + half) % 2])
            flags = Flag.NO_WRAP | Flag.NO_FONT_FALLBACK | LEFTWARD * (row == 0)
            sheet.string(text, (2, y + 13 * row, 124, 12), 9.0, family=family, corners=False, flags=flags)
        sheet.hint(FITTED)
        text = f"{haa}{aba}{noonu} {raa}{ibi}{baa} {shaviyani}{ubu}"
        for column, flags in enumerate((LEFTWARD, 0)):
            options = {"flags": flags | Flag.NO_FONT_FALLBACK}
            sheet.string(text, (2 + 64 * column, y + 28, 22, 30), 8.0, family=family, **options)


def specials(sheet):
    """Characters of GDI+'s own classes and scripts, and code points unassigned in its blocks, each between others,
    from either side: the Arabic signs that span digits, a circled zero, formatting and annotation characters, tone
    letters, a noncharacter, and a gap in Hebrew, Syriac, Thai, Lao, Hangul and the Arabic presentation forms.
    """
    digits, beh, alef = "\u0661\u0662", "\u0628", "\u0627"
    texts = (
        f"\u0600{digits} \u0601{digits[0]}",
        f"\u0602{digits} \u0603{digits[0]}",
        f"\u0604{digits} \u0605{digits[0]}",
        f"\u06dd{digits} \u06de{beh}",
        f"\u060012 {beh}{beh}",
        f"{beh}{alef} \u06dd{digits}",
        "A\u24ea1",
        f"\u24ea {beh}{beh}",
        "A\u034fB",
        "A\u206aB\u206fA",
        "A\u206b\u206c\u206d\u206eB",
        "A\ufff9B\ufffaA\ufffbB",
        "A\u02e5\u02e6\u02e7\u02e8\u02e9B",
        "A\ufdd0B",
        "\u05d0\u05eb\u05d0",
        "\u0710\u074b\u0710",
        "\u0e01\u0e3b\u0e01",
        "\u0e81\u0e83\u0e81",
        "\uac00\ud7a4\uac00",
        f"{beh}\ufefd{beh}",
    )
    flags = Flag.NO_WRAP | Flag.NO_CLIP | Flag.NO_FONT_FALLBACK
    for index, text in enumerate(texts):
        for direction, more in enumerate((0, LEFTWARD)):
            column, row = 2 * (index % 2) + direction, index // 2
            sheet.hint(HINTS[(row + direction) % 2])
            rect = (2 + 32 * column, 2 + 12.5 * row, 29, 11)
            sheet.string(text, rect, 7.0, family=SPECIALS, flags=flags | more, trimming=0)


def astral(sheet):
    """Characters beyond U+FFFF, each a pair of surrogates: Gothic letters with a ligature for no script, a combining
    musical symbol, a face and ideographs of CJK Extension B, and surrogates without their other half.

    Single lines come first, the last two without a format. Narrow boxes break lines, and ``DrawDriverString`` has
    characters with an advance and with a position for each code unit.
    """
    ahsa, bairkan, tremolo, face, ideograph, ideograph2 = "\U00010330\U00010331\U0001d167\U0001f600\U00020000\U00020001"
    high, low = "\ud800", "\udc00"
    texts = (
        f"A{ahsa}{bairkan} {bairkan}{ahsa}A {ahsa}",
        f"{ahsa}{tremolo}{bairkan}{tremolo} {tremolo}A",
        f"{face}A{face} {ideograph}{ideograph2}{ideograph}A",
        f"A{high}A {low}A {low}{high}A",
        f"{ideograph}{face}{ahsa}{bairkan}{tremolo}{ideograph2}",
    )
    for row, text in enumerate(texts):
        sheet.hint(HINTS[row % 2])
        rect = (2, 2 + 13 * row, 124, 12)
        options = {"alignment": (NEAR, CENTER, FAR)[row % 3], "flags": Flag.NO_WRAP | Flag.NO_FONT_FALLBACK}
        sheet.string(text, rect, 8.6, family=ASTRAL, corners=False, **options)
    for column, hint in enumerate(HINTS):
        sheet.hint(hint)
        sheet.string(f"A{ideograph}{ahsa}A{face}", (2 + 64 * column, 68, 60, 12), 8.3, family=ASTRAL, corners=False)
    sheet.hint(FITTED)
    texts = (
        f"{ideograph}{ideograph2}{ideograph}{ideograph2}{ideograph}{ideograph2}A",
        f"{ahsa}{bairkan} {ahsa}{tremolo}{bairkan} {face}{face}{face}",
        f"A{face}{face}A{ideograph}{high}{ideograph2}{ideograph}",
    )
    for column, text in enumerate(texts):
        sheet.string(text, (2 + 30 * column, 84, 24, 40), 7.4, family=ASTRAL, flags=Flag.NO_FONT_FALLBACK)
    text = f"A{ahsa}{tremolo}{face}{ideograph}B"
    for row, hint in enumerate(HINTS):
        sheet.hint(hint)
        sheet.text(text, (94, 92 + 10 * row), 6.8, family=ASTRAL)
        sheet.text(text, (94, 114 + 10 * row), 4.4, options=CHARACTERS, step=(3, 0), family=ASTRAL)


def scripts_without_layout(sheet):
    """Syriac, Devanagari, Bengali, Tamil and Khmer in a font without OpenType layout, and Devanagari in one of the
    older layout ``deva`` only: whether vowel signs move before their consonant or split, a reph moves, and a sign
    without a consonant stands on a dotted circle.
    """
    ka, ga, ta, ra, ssa, a = "\u0915\u0917\u0924\u0930\u0937\u0905"
    virama, nukta, anusvara, i, o = "\u094d\u093c\u0902\u093f\u094b"
    devanagari = (
        f"{ka}{i} {ra}{virama}{ka} {ka}{virama}{ssa}",
        f"{i} {ka}{virama} {ga}{nukta}{i}{ka}{o}",
        f"{ka}{virama}{ta} {a}{anusvara}\u0964",
    )
    bka, bra, bssa, bv, bi, bo, bau = "\u0995\u09b0\u09b7\u09cd\u09bf\u09cb\u09cc"
    tka, tssa, tv, te, to, tau = "\u0b95\u0bb7\u0bcd\u0bc6\u0bca\u0bcc"
    kka, kro, coeng, ke, kaa, koo, ki, ku = "\u1780\u179a\u17d2\u17c1\u17b6\u17c4\u17b7\u17bb"
    alaph, beth, dalath, lamadh, pthaha = "\u0710\u0712\u0715\u0720\u0730"
    cells = [
        *((text, column) for text in devanagari for column in (0, 1)),
        (f"{bka}{bi} {bka}{bo} {bka}{bau}", 0),
        (f"{bra}{bv}{bka} {bi} {bka}{bv}{bssa}", 0),
        (f"{tka}{te} {tka}{to} {tka}{tau}", 0),
        (f"{te} {tka}{tv}{tssa}{te}", 0),
        (f"{kka}{ke} {kka}{koo} {kka}{kaa}", 0),
        (f"{kka}{coeng}{kro} {ke} {kka}{ki}{ku}", 0),
        (f"{alaph}{beth}{dalath} {beth}{pthaha}{alaph}", 0),
        (f"{lamadh}{alaph} {pthaha} {beth}{beth}", 0),
    ]
    flags = Flag.NO_WRAP | Flag.NO_CLIP | Flag.NO_FONT_FALLBACK
    for index, (text, old) in enumerate(cells):
        column, row = index % 2, index // 2
        family = OLD_DEVANAGARI if old else PLAIN_SCRIPTS
        # Syriac reads from right to left also in a paragraph from the left; the second column is one from the right.
        more = LEFTWARD if index >= 12 and column else 0
        sheet.hint(HINTS[(row + column) % 2])
        rect = (2 + 64 * column, 2 + 14 * row, 60, 13)
        sheet.string(text, rect, 8.5, family=family, flags=flags | more, trimming=0)


def edges_2(sheet):
    """Adjustments that end in the blanks or need none, and text from right to left in glyphs drawn as paths.

    The upper rows have lines and blocks with so much tracking that only the blanks can take the difference to the
    rounded advances, and a block whose advances are whole pixels already. The lower rows show a band of glyphs that
    are so high that they are paths, but narrow: each glyph of the font is a bar at its origin, and the band crosses
    them all.
    """
    for column, across in enumerate((NEAR, FAR)):
        x = 2 + 64 * column
        sheet.hint(FITTED)
        sheet.string("A B", (x, 2, 60, 9), 8.0, tracking=2.6, alignment=across)
        sheet.string("A B\nB A", (x, 15, 60, 20), 7.0, tracking=2.6, alignment=across)
        sheet.hint(HINTS[column])
        sheet.string("AB BA", (x, 40, 60, 24), 20.0, tracking=1.0, flags=LEFTWARD, corners=False)
    # The em is 700 pixels high and 25 wide, which leaves bars of a pixel. Each row is a band of the bars, from 200 to
    # 250 units above the baseline.
    alef, bet = "אב"
    rows = (
        (f"{alef}{bet} {bet}{alef}", LEFTWARD, NEAR, 1.03),
        (f"{alef}{bet} {bet}{alef}", LEFTWARD, FAR, 1.03),
        (f"{alef}{bet} {bet}{alef}", LEFTWARD, NEAR, 1.5),
        (f"A {alef}{bet}{alef} B", 0, NEAR, 1.03),
        (f"{alef} 1+1 {bet}", LEFTWARD, CENTER, 1.03),
        (f"B{alef}{bet}{bet}A", 0, FAR, 1.2),
    )
    for row, (text, flags, across, tracking) in enumerate(rows):
        sheet.hint(HINTS[row % 2])
        top = 66 + 10 * row
        sheet.add(Save(0), SetClipRect((0, top, 128, 7), combine=0))
        # 7 pixels to a unit down and a quarter across: the baseline is 175 pixels below the top of the band.
        sheet.add(SetWorldTransform((0.25, 0.0, 0.0, 7.0, 4.0, top + 172.0 - 7.0 * 90.0 - 0.875 * 100.0 / 8)))
        options = {"alignment": across, "flags": flags | Flag.NO_WRAP | Flag.NO_CLIP, "tracking": tracking}
        sheet.string(text, (0, 0, 480, 100), 100.0, family=BIDI, corners=False, trimming=0, **options)
        sheet.add(Restore(0))


def upright_paths(sheet):
    """Upright characters in vertical text, in glyphs so wide that they are paths, but low.

    Each band shows the left ends of the glyphs, which stand in their cells one under the other: a string, the
    same in a ``DrawDriverString`` with the advances of the font, and a string that an override reads from right to
    left. Its Hebrew letter, which the font lacks, is glyph 0, turned.
    """
    text = "あ一가あ"
    bands = (
        ("string", text, FITTED, 0),
        ("string", "‮" + text + "‬א", UNFITTED, 0),
        ("driver", text, FITTED, 0),
    )
    for band, (kind, string, hint, flags) in enumerate(bands):
        top = 2 + 42 * band
        sheet.hint(hint)
        sheet.add(Save(0), SetClipRect((0, top, 128, 40), combine=0))
        # 8.2 pixels to a unit across, 0.09 down.
        sheet.add(SetWorldTransform((8.2, 0.0, 0.0, 0.09, -115.0, top)))
        if kind == "string":
            options = {"flags": VERTICAL | Flag.NO_FONT_FALLBACK | Flag.NO_CLIP | flags}
            sheet.string(string, (0, 0, 100, 600), 100.0, family=UPRIGHT, corners=False, **options)
        else:
            # Without the advances of the font, which a transform with unequal axes would scale otherwise.
            glyphs = CHARACTERS | DriverStringOption.VERTICAL
            sheet.text(string, (64, 0), 100.0, options=glyphs, family=UPRIGHT, step=(0, 97))
        sheet.add(Restore(0))


def fallback_lines(sheet):
    """Font fallback beside characters of the font in one run, under lines and hotkeys, and in numbers.

    The kana and the full-width digits and plus come from the first link, the ideograph from the second. The first
    link has its underline and strikeout lower and higher than the font. The numbers are among letters for which
    a format asks for Arabic or Thai digits, and for none in the last row.
    """
    kana, ideograph, one, two, plus = "\u3042\u4e00\uff11\uff12\uff0b"
    rows = (
        (f"{kana} {kana}.{kana} A", 0, 0, {}),
        (f"A{kana}B {kana}", UNDERLINE, 0, {}),
        (f"A{kana}{ideograph}B", STRIKEOUT, 0, {}),
        (f"{kana}A{kana}", UNDERLINE | STRIKEOUT, 0, {}),
        (f"A&{kana}B {kana}&A", 0, HotkeyPrefix.SHOW, {}),
    )
    for row, (text, style, prefix, _) in enumerate(rows):
        for column, hint in enumerate(HINTS):
            sheet.hint(hint)
            options = {"hotkey_prefix": prefix} if prefix else {"flags": 0}
            sheet.string(text, (2 + 64 * column, 2 + 14 * row, 60, 13), 11.0, family=FALLBACK, style=style, **options)
    numbers = (
        (f"A{one}.{two}B", 2, 0x0401),
        (f"{plus}{one} A{two}{one}", 2, 0x041E),
        (f"A{one}.{two}B", 1, 0x0401),
    )
    for row, (text, kind, language) in enumerate(numbers):
        for column, hint in enumerate(HINTS):
            sheet.hint(hint)
            options = {"digit_substitution": kind, "digit_language": language}
            sheet.string(text, (2 + 64 * column, 74 + 17 * row, 60, 15), 11.0, family=FALLBACK, **options)


def named_styles(sheet):
    """Styles of variable fonts, with the line's height and, in Arabic, letters that GPOS brings nearer by weight.

    The bold one with lines has no Arabic, whose lines Windows draws a pixel longer than the letters' widths tell.
    """
    lines = UNDERLINE | STRIKEOUT
    cells = (
        *((DRAWN, style) for style in (0, BOLD, ITALIC, BOLD | ITALIC, lines, BOLD | lines)),
        *((f"{DRAWN} {name}", style) for name, style in (("Light", 0), ("Light", BOLD), ("Medium", BOLD))),
        *((f"{DRAWN} {name}", style) for name, style in (("SemiBold", BOLD), ("Condensed", 0), ("Condensed", BOLD))),
        *((CURVED, style) for style in (0, BOLD, BOLD | ITALIC, BOLD | lines)),
        *((f"{CURVED} SemiBold", style) for style in (0, BOLD)),
    )
    for index, (family, style) in enumerate(cells):
        rect = (1 + 21 * (index % 6), 1 + 42 * (index // 6), 0, 0)
        text = "BA" if (family, style) == (DRAWN, BOLD | lines) else "BA\n\u0627\u062f"
        sheet.string(text, rect, 19.0, style=style, family=family, **TIGHT)


def styled_pairs(sheet):
    """Lines under pairs that a style brings nearer to each other."""
    semibold, x, y, row = f"{DRAWN} SemiBold", 1, 1, 0
    for family, em in (
        *((family, 35) for family in (DRAWN, CURVED)),
        (DRAWN, 38),
        (semibold, 31),
        *((family, 12) for family in (DRAWN, CURVED)),
        *((semibold, em) for em in (14, 15, 19)),
    ):
        wide = round(1.3 * em) + 4
        if x + wide > 128:
            x, y, row = 1, y + row, 0
        style = UNDERLINE | BOLD * (family != semibold)
        sheet.hint(1)
        sheet.string("\u0627\u062f", (x, y, 90, 90), float(em), style=style, family=family, **TIGHT)
        x, row = x + wide, max(row, round(1.3 * em) + 2)


def lines_both_ways(sheet):
    """Lines along text within text of the other direction, in lines of either direction."""
    sheet.hint(1)
    for row, text in enumerate(("\u05d0\u05d1", "A\u05d0", "\u05d0A", "\u05d01", "A\u05d01\u05d1A")):
        for column, flags in enumerate((0, Flag.DIRECTION_RIGHT_TO_LEFT)):
            sheet.string(
                text,
                (1 + 63 * column, 1 + 25 * row, 61, 24),
                19.0 + row,
                style=UNDERLINE | STRIKEOUT * (row % 2),
                family=BIDI,
                flags=flags | Flag.NO_CLIP,
                **TIGHT,
            )


def bent_axes(sheet):
    """Styles of fonts whose weight and width axes ``avar`` bends: not smoothed, in gray and in colour."""
    drawn, curved = (font.family for font in DRAWN_BENT.values())
    cells = (
        (drawn, BOLD),
        *((f"{drawn} {name}", 0) for name in ("Light", "SemiBold", "Condensed")),
        (f"{drawn} Condensed", BOLD),
        (curved, BOLD | UNDERLINE),
    )
    for row, hint in enumerate((UNFITTED, SMOOTH, CLEAR)):
        sheet.hint(hint)
        for column, (family, style) in enumerate(cells):
            rect = (1 + 21 * column, 1 + 42 * row, 0, 0)
            sheet.string("BA\n\u0627\u062f", rect, 19.0, style=style, family=family, **TIGHT)


def static_weights(sheet):
    """Which fonts of one weight are thickened for bold text, and the styles of variable ones without a bold style."""
    varied, curved = (WEIGHTS[name].family for name in ("weights.ttf", "weights.otf"))
    cells = (
        *((font.family, style) for font in WEIGHTS.values() if not font.axes for style in (0, BOLD)),
        *((f"{curved}{name}", style) for name in (" Light", " Medium", " SemiBold", "") for style in (0, BOLD)),
        (varied, BOLD),
        (f"{curved} Light", BOLD | UNDERLINE | STRIKEOUT),
    )
    for index, (family, style) in enumerate(cells):
        rect = (1 + 32 * (index % 4), 1 + 25 * (index // 4), 0, 0)
        sheet.string("AB", rect, 19.0, style=style, family=family, **TIGHT)


def slanted_ink(sheet):
    """Tight text in a simulated italic, whose slanted letters reach past the ends of the line: in italic and in bold
    italic, and with letters that reach furthest at their feet, their middle and their tops.

    The first rows have fonts with TrueType outlines, one of them in whole pixels, and one line in a font with
    PostScript ones. Then come lines about their middle and before their end, one with margins and one not fitted to the
    grid. Last are letters of more than 50 pixels per em, which bold thickens by outline, and ``DrawDriverString``.
    """
    italic, both, rounded = ITALIC, BOLD | ITALIC, f"{FAMILY} Rounded"
    rows = (
        (1, 9.6, ((FAMILY, italic, "BAA"), (FAMILY, both, "BAA"), (rounded, italic, "ABA"), (rounded, both, "BAB"))),
        (13, 13.0, ((FAMILY, both, "BAA"), (rounded, italic, "BAB"), (rounded, both, "ABA"))),
        (28, 19.0, ((FAMILY, both, "ABA"), (CFF, italic, "BAA"), (rounded, both, "BAA"))),
    )
    for y, size, cells in rows:
        for column, (family, style, text) in enumerate(cells):
            sheet.string(text, (2 + 2.15 * size * column, y, 0, 0), size, style=style, family=family, **TIGHT)
    sheet.string("BAA", (20, 47, 0, 0), 18.7, style=both, alignment=CENTER, **TIGHT)
    sheet.string("BAB", (79, 47, 0, 0), 18.7, style=both, alignment=FAR, **TIGHT)
    sheet.string("BAA", (84, 47, 0, 0), 18.7, style=both, corners=False)
    sheet.string("BAB", (2, 66, 0, 0), 14.6, style=italic, corners=False)
    sheet.hint(UNFITTED)
    sheet.string("BAA", (92, 67, 0, 0), 17.0, style=both, **TIGHT)
    sheet.hint(FITTED)
    sheet.string("AB", (2, 84, 0, 0), 55.0, style=both, **TIGHT)
    sheet.text("BAA", (86, 124), 19.0, options=CHARACTERS | ADVANCE, style=both)


def slanted_ink_turned(sheet):
    """Tight text in a simulated italic under transforms, in columns with letters on their side and upright, and with the
    hints that smooth it."""
    italic, both = ITALIC, BOLD | ITALIC
    cells = (
        ((2.0, 0.0, 0.0, 1.0, 3, 2), 9.6, italic, "BAA"),
        ((2.0, 0.0, 0.0, 1.0, 47, 2), 12.4, both, "BAA"),
        ((0.5, 0.0, 0.0, 1.0, 104, 2), 19.0, both, "BAA"),
        ((1.0, 0.0, 0.0, 2.0, 3, 16), 12.4, italic, "BAA"),
        ((1.0, 0.0, 0.0, 2.0, 32, 16), 9.6, both, "ABA"),
        ((-1.0, 0.0, 0.0, 1.0, 84, 18), 14.6, both, "BAA"),
        ((-1.0, 0.0, 0.0, -1.0, 122, 42), 14.6, italic, "BAA"),
        ((0.0, 1.0, -1.0, 0.0, 20, 46), 14.6, italic, "BAA"),
        ((0.0, 1.0, -1.0, 0.0, 40, 46), 14.6, both, "BAA"),
        ((0.0, -1.0, 1.0, 0.0, 42, 76), 14.6, both, "BAB"),
    )
    for matrix, size, style, text in cells:
        sheet.add(Save(0), SetWorldTransform(matrix))
        sheet.string(text, (0, 0, 0, 0), size, style=style, **TIGHT)
        sheet.add(Restore(0))
    columns = (
        (UPRIGHT, italic, "BAB", 14.6),
        (UPRIGHT, both, "BAB", 12.4),
        (UPRIGHT, italic, "\uac00\uac00", 11.0),
        (UPRIGHT, both, "\uac00\uac00", 14.6),
        (UPRIGHT, both, "\u4e00\u4e00", 9.6),
        (UPRIGHT_CFF, italic, "\uac00\uac00", 12.4),
        (UPRIGHT_CFF, both, "\uac00\uac00", 12.4),
    )
    for index, (family, style, text, size) in enumerate(columns):
        rect = (65 + 16 * (index % 4), 46 + 40 * (index // 4), 0, 0)
        flags = VERTICAL | Flag.NO_FONT_FALLBACK
        sheet.string(text, rect, size, style=style, family=family, flags=flags, **TIGHT)
    for row, hint in enumerate((SMOOTH_FITTED, CLEAR)):
        sheet.hint(hint)
        for column, style in enumerate((italic, both)):
            sheet.string("BA", (4 + 30 * column, 82 + 20 * row, 0, 0), 18.0, style=style, **TIGHT)


def _curved_ink(sheet, rows):
    for y, step, style, sizes in rows:
        for column, size in enumerate(sizes):
            sheet.string("BA", (4 + step * column, y, 0, 0), size, style=style, family=CFF, **TIGHT)


def slanted_ink_curved(sheet):
    """Tight text in a simulated bold, italic and bold italic of a font with PostScript outlines, at sizes that round
    each sixth of a pixel by which the letters reach out differently."""
    _curved_ink(
        sheet,
        (
            (1, 31, BOLD | ITALIC, (12.2, 12.4, 11.6, 11.75)),
            (15, 31, BOLD | ITALIC, (11.9, 12.1)),
            (29, 41, BOLD | ITALIC, (15.8, 15.95, 16.15)),
            (47, 41, BOLD | ITALIC, (16.3, 15.55, 15.65)),
            (65, 31, BOLD, (11.9, 12.05, 11.75, 11.6)),
            (79, 41, BOLD, (16.0, 16.15, 15.85)),
            (97, 31, ITALIC, (12.4, 11.6, 11.75)),
            (111, 41, ITALIC, (16.15, 16.25)),
        ),
    )


def slanted_ink_large(sheet):
    """The same at larger sizes."""
    _curved_ink(
        sheet,
        (
            (1, 62, BOLD | ITALIC, (24.25, 24.4)),
            (26, 62, BOLD | ITALIC, (23.6, 23.7)),
            (51, 62, BOLD | ITALIC, (23.85, 24.05)),
            (76, 62, BOLD, (24.1, 24.2)),
            (101, 62, ITALIC, (23.6, 23.8)),
        ),
    )


def _curved_rows(sheet, text, sizes, draw):
    """A text at each of some sizes, in as many rows as they need."""
    x, y, high = 0, 0, 0
    for size in sizes:
        wide, tall = int(len(text) * size * 0.68 + size * 0.5 + 8), int(size * 1.35 + 3)
        if x + wide > 128:
            x, y, high = 0, y + high, 0
        draw(sheet, text, x + 4, y + 1, size)
        x, high = x + wide, max(high, tall)


def _curved(style, **options):
    def draw(sheet, text, x, y, size):
        sheet.hint(FITTED)
        sheet.string(text, (x, y, 0, 0), size, style=style, family=CFF, **TIGHT, **options)

    return draw


def slanted_limits(sheet):
    """Simulated italics in gray about the size from which they are drawn as paths, in one font whose letters stay in its
    ascent and descent, and in one whose outlines go far beyond those."""
    letters = [
        (SMOOTH_FITTED if at % 2 else SMOOTH, 0, ITALIC, LARGE_BOX, letter, size, (1 + 32 * at, 30))
        for at, (letter, size) in enumerate((("A", 40), ("\u4e00", 41), ("A", 43), ("\u4e00", 45)))
    ]
    letters += [
        (SMOOTH if row % 2 else SMOOTH_FITTED, 0, ITALIC, FACES["across.ttf"], "L", size, (2, 50 + 18 * row))
        for row, size in enumerate((84, 88, 91, 92, 94))
    ]
    _place(sheet, letters)


def slanted_limits_unsmoothed(sheet):
    """The same without smoothing, in letters of which the sheet has room for a part."""
    letters = [
        (hint, 0, ITALIC, FACES["across.ttf"], "L", size, (2, 28 + 32 * row))
        for row, (hint, size) in enumerate(((UNFITTED, 342), (FITTED, 356), (FITTED, 370), (FITTED, 372)))
    ]
    _place(sheet, letters)


def slanted_limits_corners(sheet):
    """The corners of large letters in the other font."""
    letters = (
        (FITTED, 0, ITALIC, LARGE_BOX, "\u4e00", 162, (-67, 52)),
        (FITTED, 0, ITALIC, LARGE_BOX, "\u4e00", 163, (50, 52)),
        (UNFITTED, 0, ITALIC, LARGE_BOX, "\u4e00", 172, (-100, 194)),
        (UNFITTED, 0, ITALIC, LARGE_BOX, "\u4e00", 180, (50, 194)),
    )
    _place(sheet, letters)


def curved_advances(sheet):
    """Text in a font with PostScript outlines, whose advances are not rounded to pixels at any size."""
    sizes = (7.21, 7.42, 7.63, 7.84, 8.05, 8.26, 8.47, 8.68, 8.89, 9.1, 9.31, 9.52, 9.73, 9.94, 10.0)
    sizes += (10.23, 10.46, 10.69, 10.92, 11.15, 11.38, 11.61, 11.84, 12.07, 12.3, 12.53, 12.76, 12.99, 13.22, 13.45)
    _curved_rows(sheet, "BA", sizes, _curved(0))


def curved_beyond_box(sheet):
    """The same in a simulated bold italic that may reach out of its box."""
    _curved_rows(
        sheet,
        "BBA",
        (14.83, 15.75, 16.67, 17.59, 18.51, 19.43, 20.35, 21.27),
        _curved(BOLD | ITALIC, flags=Flag.NO_FIT_BLACK_BOX),
    )


def curved_driver_text(sheet):
    """The same in text of advances by characters, in a simulated bold italic."""

    def draw(sheet, text, x, y, size):
        sheet.hint(FITTED)
        sheet.text(text, (x, y + int(size)), size, options=CHARACTERS | ADVANCE, style=BOLD | ITALIC, family=CFF)

    sizes = (7.0, 7.63, 8.26, 8.89, 9.52, 10.0, 10.69, 11.38, 12.07, 12.76, 13.45, 14.14, 14.83, 15.52)
    _curved_rows(sheet, "BABA", sizes, draw)


def light_styles(sheet):
    """Bold text in Light and in the default style, fitted to the grid and not, whose advances differ."""
    families = (WEIGHTS[name].family for name in ("weights.ttf", "weights.otf"))
    for row, family in enumerate(f"{family}{style}" for family in families for style in (" Light", "")):
        for column, hint in enumerate((1, 4, 5)):
            sheet.hint(hint)
            sheet.string("AB", (1 + 42 * column, 1 + 32 * row, 0, 0), 28.0, style=BOLD, family=family, **TIGHT)


def slanted_styles(sheet):
    """Named styles of variable fonts in italic and in bold italic."""
    varied, curved = (WEIGHTS[name].family for name in ("weights.ttf", "weights.otf"))
    families = (
        *(f"{varied}{name}" for name in (" Light", "")),
        *(f"{curved}{name}" for name in (" Light", " Medium", " SemiBold", "")),
        *(f"{DRAWN}{name}" for name in (" Light", " Medium", " SemiBold")),
        f"{CURVED} SemiBold",
    )
    for index, family in enumerate(families):
        for column, style in enumerate((ITALIC, BOLD | ITALIC)):
            rect = (2 + 31 * (2 * (index % 2) + column), 1 + 25 * (index // 2), 0, 0)
            sheet.string("A", rect, 24.0, style=style, family=family, **TIGHT)


def italic_styles(sheet):
    """The styles of a variable font of which some have an italic one, a column for each, in the four styles."""
    names = "", " Light", " Medium", " SemiBold"
    _styles(sheet, [f"{WEIGHTS['italics.ttf'].family}{name}" for name in names], range(4))


def separate_files(sheet):
    """Families of one file for each weight, one with a bold file and one without, in the four styles."""
    _styles(sheet, (f"{GROUPED} Light", GROUPED, f"{GROUPED} SemiBold", f"{PAIRED} Light", PAIRED), range(4))


def contrary_names(sheet):
    """Families of files whose names say another weight, width or slope than their tables, a row for each."""
    names = "Slope", "Words", "Near", "Near Medium", "Width", "Lean", "Both", "Tilt"
    for row, name in enumerate(names):
        for style in range(4):
            rect = (3 + 32 * style, 1 + 16 * row, 0, 0)
            sheet.string("AB", rect, 13.0, style=style, family=f"Pillow WMF {name}", **TIGHT)


def contrary_lines(sheet):
    """Lines of a font whose bold italic is slanted alone, though whole pixels leave room for its thickening."""
    look = {"family": "Pillow WMF Slope", "style": BOLD | ITALIC}
    for row, (text, size) in enumerate((("ABA BAB", 7.3), ("BABAAB", 9.4), ("AAB ABB", 11.6))):
        for column, options in enumerate(({}, {"alignment": FAR}, {"flags": LEFTWARD})):
            for line, hint in enumerate(HINTS):
                sheet.hint(hint)
                rect = (2 + 42 * column, 1 + 26 * row + 12 * line, 39, 12)
                sheet.string(text, rect, size, corners=False, trimming=0, **look, **options)
    sheet.hint(FITTED)
    sheet.string("ABBA", (2, 80, 0, 0), 10.3, **TIGHT, **look)
    sheet.string("ABBA", (44, 80, 0, 0), 10.3, **TIGHT, **look | {"style": BOLD | ITALIC | UNDERLINE})
    sheet.string("ABA", (100, 80, 24, 46), 9.4, flags=VERTICAL, **look)
    for row, size in enumerate((8.3, 11.6)):
        sheet.text("ABAB", (4, 108 + 15 * row), size, options=CHARACTERS | ADVANCE, **look)
        sheet.text("ABA", (50, 108 + 15 * row), size, options=CHARACTERS, step=(9, 0), **look)


def contrary_ways(sheet):
    """The same down the page, from right to left, with an ellipsis and by driver strings, at 1000 and 2048 units."""
    look, hebrew, matrix = {"style": BOLD | ITALIC}, "\u05d0\u05d1\u05d0 \u05d1\u05d1\u05d0", turn(30)
    for half, family in enumerate(MADE):
        look["family"], y = family, 64 * half
        for index, (hint, size) in enumerate(((FITTED, 7.4), (UNFITTED, 7.4), (UNFITTED, 9.7))):
            sheet.hint(hint)
            sheet.string(
                "AB BA", (1 + 12 * index, y + 1, 11, 60), size, flags=VERTICAL, trimming=0, corners=False, **look
            )
            rect = (38, y + 1 + 12 * index, 46, 11)
            sheet.string(hebrew, rect, size, flags=LEFTWARD, trimming=0, corners=False, **look)
            for column, (text, flags) in enumerate((("ABBABAAB", 0), (hebrew.replace(" ", "") * 2, LEFTWARD))):
                rect = (86 + 21 * column, y + 1 + 12 * index, 20, 11)
                flags |= Flag.NO_WRAP
                trimming = StringTrimming.ELLIPSIS_CHARACTER
                sheet.string(text, rect, size - 1, flags=flags, trimming=trimming, corners=False, **look)
        for index, (hint, size) in enumerate(((UNFITTED, 8.3), (UNFITTED, 11.6))):
            sheet.hint(hint)
            sheet.text("ABAB", (40, y + 47 + 13 * index), size, **look)
            sheet.text("ABA", (82, y + 47 + 13 * index), size, options=CHARACTERS, step=(9, 0), **look)
        sheet.text("AB", (113, y + 42), 8.3, options=CHARACTERS | ADVANCE | DriverStringOption.VERTICAL, **look)
        sheet.text("AB", (117, y + 52), 9.6, matrix=matrix, **look)


def turned_bold(sheet):
    """Large bold letters of PostScript fonts, turned and slanted."""
    letters = (
        (FITTED, 45, BOLD, "B", 64, (13, 28)),
        (FITTED, 0, BOLD | ITALIC, "B", 64, (51, 34)),
        (FITTED, 180, BOLD | ITALIC, "B", 55, (99, 13)),
        (SMOOTH_FITTED, 90, BOLD, "B", 64, (75, 47)),
        (CLEAR, 180, BOLD, "B", 55, (24, 55)),
        (FITTED, 90, BOLD, "B", 55, (41, 62)),
        (FITTED, 270, BOLD, "B", 55, (100, 86)),
        (FITTED, 180, BOLD, "B", 51, (121, 14)),
        (CLEAR, 90, BOLD, "B", 55, (42, 83)),
        (SMOOTH_FITTED, 180, BOLD, "B", 51, (122, 91)),
        (SMOOTH_FITTED, 270, BOLD, "B", 51, (27, 101)),
        (CLEAR, 270, BOLD, "B", 55, (68, 116)),
        (CLEAR, 45, BOLD, "B", 30, (85, 102)),
        (FITTED, 200, BOLD | ITALIC, "B", 30, (19, 7)),
        (CLEAR, 180, BOLD | ITALIC, "B", 30, (16, 111)),
        (SMOOTH_FITTED, 180, BOLD | ITALIC, "B", 30, (30, 111)),
        (FITTED, 10, BOLD, "B", 30, (113, 56)),
        (FITTED, 100, BOLD, "B", 30, (88, 113)),
        (FITTED, 100, BOLD | ITALIC, "b", 55, (31, 35)),
        (CLEAR, 180, BOLD, "b", 55, (54, 0)),
        (FITTED, 180, BOLD, "b", 55, (127, 61)),
        (FITTED, 30, BOLD | ITALIC, "a", 30, (0, 46)),
        (SMOOTH_FITTED, 200, BOLD, "a", 30, (50, 51)),
        (SMOOTH_FITTED, 270, BOLD, "a", 30, (57, 56)),
    )
    for hint, degrees, style, text, size, at in letters:
        sheet.hint(hint)
        family = CFF if text == "B" else CURVED_POSTSCRIPT_FAMILY
        sheet.text(text, at, float(size), matrix=turn(degrees) if degrees else None, style=style, family=family)


def curved_bold(sheet):
    """Bold letters of PostScript fonts with curves, some of them repeated and most moved by their edges."""
    letters = (
        # A letter's parts run differently, so which way it runs decides which of them get bold.
        (FITTED, 0, BOLD, STROKES, "j", 53, (38, 40)),
        (SMOOTH_FITTED, 0, BOLD, HINTED, "g", 53, (72, 69)),
        (CLEAR, 0, BOLD, HINTED, "g", 54, (72, 28)),
        (FITTED, 90, BOLD, HINTED, "g", 52, (12, 43)),
        (SMOOTH, 0, BOLD | ITALIC, LETTERS, "R", 61, (-3, 44)),
        (UNFITTED, 0, BOLD, LETTERS, "e", 53, (-2, 103)),
        (SMOOTH_FITTED, 0, BOLD, HINTED, "g", 30, (105, 15)),
        (FITTED, 0, BOLD, HINTED, "g", 31, (103, 79)),
        (UNFITTED, 0, BOLD, LETTERS, "5", 30, (24, 95)),
        (UNFITTED, 0, BOLD | ITALIC, HINTED, "g", 29, (104, 56)),
        (CLEAR, 0, BOLD, LETTERS, "5", 51, (40, 80)),
        (SMOOTH, 0, BOLD, LETTERS, "e", 25, (105, 35)),
    )
    _place(sheet, letters)


def _small_letters(sheet, style):
    """Letters of Liberation Sans, whose instructions fit them to the pixels, at 9 to 12 pixels per em: in two
    columns, the left one in ClearType and the right one in gray."""
    for row, size in enumerate((9, 9.75, 10, 10.5, 11, 11.5, 11.75, 12)):
        text = "Hamburg 12" if size < 11 else "Hamb 12"
        for column, hint in enumerate((CLEAR, SMOOTH_FITTED)):
            sheet.hint(hint)
            place = 64 * column - 2, 16 * row, 0, 0
            sheet.string(text, place, size, family="Liberation Sans", style=style, corners=False)


def small_letters(sheet):
    _small_letters(sheet, 0)


def small_bold(sheet):
    _small_letters(sheet, BOLD)


def small_italic(sheet):
    _small_letters(sheet, ITALIC)


def small_bold_italic(sheet):
    _small_letters(sheet, BOLD | ITALIC)


def small_turned_bold(sheet):
    """Small bold ClearType letters that do not stand level: on their side, upside down, mirrored and at an angle."""
    ways = (turn(90), turn(270), turn(180), (-1.0, 0.0, 0.0, 1.0, 0.0, 0.0), (1.0, 0.0, 0.0, -1.0, 0.0, 0.0))
    ways += ((0.0, 1.0, 1.0, 0.0, 0.0, 0.0), turn(10), (1.0, 0.0, 0.0, 1.6, 0.0, 0.0), (1.7, 0.0, 0.0, 1.0, 0.0, 0.0))
    letters = (
        # The way, the text, its size and place, and the style.
        (0, "Hamg", 9, (4, 2), BOLD),
        (0, "Ram", 13, (20, 2), BOLD),
        (0, "eR8", 19, (38, 2), BOLD | ITALIC),
        (0, "ga", 24, (62, 2), BOLD),
        (1, "Ramg", 10, (90, 40), BOLD),
        (1, "8am", 15, (104, 40), BOLD),
        (1, "Rg", 22, (126, 40), BOLD),
        (2, "Hamg", 11, (34, 46), BOLD),
        (2, "Rae", 17, (36, 61), BOLD | ITALIC),
        (2, "gR", 23, (38, 82), BOLD),
        (3, "Hamg", 12, (80, 58), BOLD),
        (3, "Rae", 18, (80, 74), BOLD),
        (4, "8amg", 14, (44, 86), BOLD),
        (4, "Reg", 20, (84, 82), BOLD),
        (5, "Rag", 16, (122, 45), BOLD),
        (5, "8a", 21, (106, 48), BOLD),
        (6, "Hamg", 8, (2, 112), BOLD),
        (7, "Ra", 9.75, (36, 122), BOLD),
        (8, "Rg", 11.75, (64, 122), BOLD),
    )
    sheet.hint(CLEAR)
    for way, text, size, at, style in letters:
        sheet.text(text, at, float(size), matrix=ways[way], style=style, family="Liberation Sans")


def turned_bold_letters(sheet):
    """The same in letters of 25 to 50 pixels per em."""
    mirrored, flipped, swapped = (-1.0, 0.0, 0.0, 1.0), (1.0, 0.0, 0.0, -1.0), (0.0, 1.0, 1.0, 0.0)
    letters = (
        (turn(90), "g", 25, (6, 2), BOLD),
        (turn(270), "R", 26, (44, 22), BOLD),
        (turn(180), "a", 27, (64, 4), BOLD),
        (mirrored, "e", 28, (84, 18), BOLD),
        (flipped, "g", 30, (86, 8), BOLD),
        (swapped, "R", 31, (128, 2), BOLD),
        (turn(90), "a", 36, (4, 28), BOLD | ITALIC),
        (turn(180), "R", 33, (62, 27), BOLD | ITALIC),
        (turn(10), "8", 34, (64, 50), BOLD),
        (turn(270), "g", 48, (118, 58), BOLD),
        (turn(90), "8", 49, (6, 58), BOLD),
        (turn(180), "e", 50, (76, 62), BOLD),
        (mirrored, "R", 47, (116, 96), BOLD),
        (flipped, "a", 45, (2, 94), BOLD),
        (swapped, "g", 44, (62, 92), BOLD),
        (turn(270), "a", 51, (120, 126), BOLD),
    )
    sheet.hint(CLEAR)
    for way, text, size, at, style in letters:
        way = (*way, 0.0, 0.0)[:6]
        sheet.text(text, at, float(size), matrix=way, style=style, family="Liberation Sans")


def touched_samples(sheet):
    """Bold letters so large that they paint every sample they touch, with flat tips that stick out of a stem."""
    sheet.hint(CLEAR)
    letters = (("B", 82, 0, 2), ("B", 80, 30, 2), ("B", 72, 58, 2), ("B", 56, 84, 2), ("B", 64, 102, 2))
    letters += (("A", 82, 0, 34), ("A", 76, 32, 34), ("A", 60, 60, 34), ("q", 82, 82, 34), ("o", 68, 106, 34))
    letters += (("k", 78, 0, 66), ("q", 74, 30, 66), ("A", 79, 56, 66), ("n", 82, 86, 66))
    letters += (("B", 78, 0, 98), ("k", 66, 30, 98), ("q", 60, 54, 98), ("A", 68, 76, 98), ("B", 76, 100, 98))
    for letter, size, x, y in letters:
        sheet.text(letter, (x, y + 24), size, family=CURVED_POSTSCRIPT_FAMILY, style=BOLD, options=CHARACTERS)


def turned_curved_bold(sheet):
    """The same fonts at angles, on their side and in large letters."""
    letters = (
        (FITTED, 30, BOLD, STROKES, "j", 55, (37, 84)),
        (SMOOTH_FITTED, 30, BOLD, HINTED, "g", 57, (0, 71)),
        (CLEAR, 90, BOLD, HINTED, "s", 68, (86, 83)),
        (SMOOTH_FITTED, 90, BOLD, STROKES, "j", 52, (88, 53)),
        (FITTED, 30, BOLD | ITALIC, HINTED, "s", 56, (-7, 111)),
        (SMOOTH, 30, BOLD, HINTED, "s", 28, (102, 37)),
        (UNFITTED, 30, BOLD, LETTERS, "R", 32, (103, 18)),
        (CLEAR, 30, BOLD | ITALIC, LETTERS, "5", 69, (-8, 37)),
        # So large that it is drawn as a path.
        (CLEAR, 0, BOLD, LETTERS, "e", 99, (55, 52)),
    )
    _place(sheet, letters)


def stems_on_side(sheet):
    """Letters with hints on their side, whose stems go to the samples of the way that they then lie."""
    letters = (
        (FITTED, 90, 0, HINTED, "g", 19, (116, -1)),
        (FITTED, 270, 0, HINTED, "s", 27, (126, 24)),
        (FITTED, 90, ITALIC, HINTED, "g", 33, (89, 27)),
        (FITTED, 90, BOLD, STROKES, "j", 23, (49, 51)),
        (SMOOTH_FITTED, 90, 0, HINTED, "g", 21, (92, 52)),
        (SMOOTH_FITTED, 270, 0, STROKES, "j", 31, (71, 53)),
        (SMOOTH_FITTED, 90, ITALIC, HINTED, "s", 35, (108, 24)),
        (SMOOTH_FITTED, 270, BOLD, HINTED, "g", 25, (120, 62)),
        (SMOOTH, 90, 0, HINTED, "s", 23, (1, 60)),
        (CLEAR, 90, 0, HINTED, "g", 29, (7, 44)),
        (CLEAR, 270, 0, STROKES, "j", 27, (45, 63)),
        (CLEAR, 90, ITALIC, HINTED, "g", 37, (91, -1)),
        (CLEAR, 270, BOLD, HINTED, "s", 31, (84, 69)),
        (CLEAR, 270, BOLD | ITALIC, HINTED, "g", 62, (32, 47)),
        (SMOOTH_FITTED, 270, BOLD | ITALIC, HINTED, "s", 60, (79, 39)),
    )
    _place(sheet, letters)


def _place(sheet, letters):
    for hint, degrees, style, family, text, size, at in letters:
        sheet.hint(hint)
        sheet.text(text, at, float(size), matrix=turn(degrees) if degrees else None, style=style, family=family)


def varied_driver_text(sheet):
    """Simulated styles in driver strings of variable fonts, not fitted to the grid, by the advances of characters."""
    sheet.hint(UNFITTED)
    families = [WEIGHTS[name].family for name in ("weights.ttf", "weights.otf")]
    for row, family in enumerate(f"{family}{name}" for family in families for name in (" Light", "")):
        for column, style in enumerate((BOLD, ITALIC, BOLD | ITALIC)):
            for line, size in enumerate((9.7, 13.3)):
                sheet.text("ABA", (2 + 42 * column, 13 + 32 * row + 16 * line), size, style=style, family=family)


KO = "\u0e81"


def wide_spaces(sheet):
    """Other spaces and dashes between such letters, along lines and down them."""
    look = {"trimming": 0, "corners": False, "family": SPACED_INKED}
    flags = Flag.NO_WRAP | Flag.NO_CLIP
    others = "\u2002\u2003\u2007\u202f\u2011\u2013\u2014"
    for row, (before, after) in enumerate((("\u05d0", "\u05d1"), (KO, KO), ("\u4e00", "\u4e00"))):
        for column, other in enumerate(others):
            sheet.string(before + other + after, (18 * column, 12 * row, 18, 12), 7.3, flags=flags, **look)
    for row, letters in enumerate(("AB", "\u4e00\u4e00", KO * 2)):
        for column, other in enumerate(others):
            rect = (18 * column + 2, 37 + 30 * row, 12, 30)
            sheet.string(letters[0] + other + letters[1], rect, 7.3, flags=flags | VERTICAL, **look)


def _styles(sheet, families, styles):
    """Families in columns, styles in rows."""
    for column, family in enumerate(families):
        for row, style in enumerate(styles):
            sheet.string("AB", (1 + 25 * column, 2 + 32 * row, 0, 0), 15.0, style=style, family=family, **TIGHT)


def gaps(sheet):
    """Code points unassigned after Thaana's letters, U+0000 and U+FFFF, between letters, from either side."""
    haa, naa, abafili = "\u0780\u07b1\u07a6"
    texts = (
        f"{haa}\u07b2{haa}",
        f"\u07b7{abafili}{haa} \u07bf",
        "A\u07b2B",
        f"{naa}\u07bf{naa}",
        "A\u0000B",
        f"{haa}\u0000{haa}",
        "A\uffffB",
        f"{haa}\uffff{haa}",
    )
    flags = Flag.NO_WRAP | Flag.NO_CLIP | Flag.NO_FONT_FALLBACK
    for index, text in enumerate(texts):
        for direction, more in enumerate((0, LEFTWARD)):
            column, row = 2 * (index % 2) + direction, index // 2
            sheet.hint(HINTS[(row + direction) % 2])
            rect = (2 + 32 * column, 2 + 16 * row, 29, 14)
            sheet.string(text, rect, 8.0, family=GAPS, flags=flags | more, trimming=0)


def soft_hyphens(sheet):
    """Lines of Hebrew that end after a soft hyphen, at sizes where the letters and the hyphen round differently.

    Each row has one size. Its columns: the soft hyphen fitted to the grid and not, the same letters before a line
    feed, and those letters alone. The box ends within the gimel that follows the hyphen.
    """
    alef, bet, gimel = "\u05d0\u05d1\u05d2"
    texts = (
        f"{alef}{bet}\u00ad{gimel}{alef}",
        f"{alef}{bet}\u00ad{gimel}{alef}",
        f"{alef}{bet}\n{gimel}{alef}",
        f"{alef}{bet}",
    )
    for row, size in enumerate((5.2, 5.7, 6.0, 6.6, 7.3, 8.1, 9.0)):
        # The margins, the letters and the hyphen, and half of the gimel.
        width = round(size * (1 / 3 + 1.03 * (0.6 + 0.56 + 0.36 + 0.22)), 1)
        for column, text in enumerate(texts):
            sheet.hint(HINTS[column == 1])
            rect = (2 + 32 * column, 2 + 18 * row, width, 0)
            sheet.string(text, rect, size, family=CONTROLS, flags=Flag.NO_FONT_FALLBACK)


def soft_hyphens_2(sheet):
    """More lines of Hebrew that end after a soft hyphen: two or four letters before it, at trackings of 1.0, 1.03 and
    1.2.

    Rows go through three sizes, fitted to the grid and not. The box ends within the gimel that follows the hyphen.
    """
    alef, bet, gimel = "\u05d0\u05d1\u05d2"
    cells = ((2, 1.0), (2, 1.2), (4, 1.0), (4, 1.03), (4, 1.2))
    for row, (size, hint) in enumerate((size, hint) for size in (5.7, 6.6, 7.3) for hint in HINTS):
        sheet.hint(hint)
        x = 2.0
        for letters, tracking in cells:
            text = (alef + bet) * (letters // 2) + "\u00ad" + gimel + alef
            # The margins, the letters and the hyphen, and half of the gimel.
            width = round(size * (1 / 3 + tracking * (0.58 * letters + 0.36 + 0.22)), 1)
            options = {"family": CONTROLS, "flags": Flag.NO_FONT_FALLBACK, "tracking": tracking}
            sheet.string(text, (x, 2 + 20 * row, width, 0), size, **options)
            x = round(x + width + 3)


def soft_hyphens_3(sheet):
    """Lines of Hebrew that end after a soft hyphen, in faces whose soft hyphens are 0.2 em wide at an em of 1000
    units, and 1200 units at an em of 2048, at trackings of 1.0 and 1.2.

    Rows go through three sizes, fitted to the grid and not. The last two cells of a row have a line feed for the
    soft hyphen. The box ends within the gimel that follows the hyphen.
    """
    alef, bet, gimel = "\u05d0\u05d1\u05d2"
    cells = (
        (HYPHENS, 0.2, 1.0),
        (HYPHENS, 0.2, 1.2),
        (HYPHENS_LARGE, 1200 / 2048, 1.0),
        (HYPHENS_LARGE, 1200 / 2048, 1.2),
    )
    cells += ((HYPHENS, None, 1.0), (HYPHENS_LARGE, None, 1.0))
    for row, (size, hint) in enumerate((size, hint) for size in (5.7, 6.6, 7.3) for hint in HINTS):
        sheet.hint(hint)
        x = 2.0
        for family, hyphen, tracking in cells:
            ending = "\n" if hyphen is None else "\u00ad"
            # The margins, the letters and the hyphen, and half of the gimel.
            width = round(size * (1 / 3 + tracking * (0.6 + 0.56 + (hyphen or 0.0) + 0.22)), 1)
            options = {"family": family, "flags": Flag.NO_FONT_FALLBACK, "tracking": tracking}
            sheet.string(f"{alef}{bet}{ending}{gimel}{alef}", (x, 2 + 20 * row, width, 0), size, **options)
            x = round(x + width + 3)


def soft_hyphens_4(sheet):
    """Lines of Hebrew that end after a narrow soft hyphen, where the letters and half an em do not fit: in a face
    without a hyphen-minus whose glyph 0 is half an em wide, in one with a hyphen-minus 0.3 em wide, and in one whose
    glyph 0 is 0.3 em wide.

    Rows go through three sizes, fitted to the grid and not; each face is at trackings of 1.0 and 1.2.
    """
    alef, bet, gimel = "\u05d0\u05d1\u05d2"
    cells = [(family, tracking) for family in (HYPHENS, HYPHENS_DASH, HYPHENS_NOTDEF) for tracking in (1.0, 1.2)]
    for row, (size, hint) in enumerate((size, hint) for size in (5.7, 6.6, 7.3) for hint in HINTS):
        sheet.hint(hint)
        x = 2.0
        for family, tracking in cells:
            # The margins, the letters and the hyphen, and half of the gimel.
            width = round(size * (1 / 3 + tracking * (0.6 + 0.56 + 0.2 + 0.22)), 1)
            options = {"family": family, "flags": Flag.NO_FONT_FALLBACK, "tracking": tracking}
            sheet.string(f"{alef}{bet}\u00ad{gimel}{alef}", (x, 2 + 20 * row, width, 0), size, **options)
            x = round(x + width + 3)


def indic_gsub_only(sheet):
    """The nine scripts of India in a font with their substitutions but without GDEF and GPOS, where GDI+ shapes nothing:
    no half form, form below or dotted circle. The font has glyphs for the joiners, which are not drawn."""
    options = {"family": INDIC_SIGNS, "flags": Flag.NO_WRAP | Flag.NO_CLIP, **TIGHT}
    for row, tag in enumerate(SIGNS):
        text = sign_texts("kvJ kvj kvJk kvjk kJ kaj kvrvJ", tag)
        sheet.string(text, (2, 1 + 14 * row, 0, 0), 10.0, **options)


def indic_widths(sheet):
    """The nine scripts of India in a font whose vowel signs, rephs and forms of consonants are marks with widths.

    A row for each script: vowel signs after and before the consonant, a form below it (in Malayalam before it) and
    one after it with a vowel sign, a reph, an avagraha (where there is one) with a vowel sign, and joiner and non-joiner
    after the letter and before a vowel sign. Oriya's row starts with its wa.
    """
    for row, tag in enumerate(SIGNS):
        text = sign_texts("wak kik kvrak kvyik rvkak kgak kJk kjak", tag)
        sheet.hint(HINTS[row % 2])
        options = {"alignment": (NEAR, CENTER, FAR)[row % 3], "flags": Flag.NO_WRAP}
        sheet.string(text, (1, 1 + 14 * row, 126, 13), 9.0, family=INDIC_WIDTHS, corners=False, **options)


SHEETS = {
    "soft-hyphens": soft_hyphens,
    "soft-hyphens-4": soft_hyphens_4,
    "soft-hyphens-2": soft_hyphens_2,
    "soft-hyphens-3": soft_hyphens_3,
    "edges-2": edges_2,
    "fallback-lines": fallback_lines,
    "upright-paths": upright_paths,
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
    "directions": directions,
    "reading-alignment": reading_alignment,
    "reading-breaks": reading_breaks,
    "reading-details": reading_details,
    "reading-transforms": reading_transforms,
    "hebrew": hebrew,
    "legacy": legacy,
    "upright-rest": upright_rest,
    "upright-anchors": upright_anchors,
    "upright-joins": upright_joins,
    "upright-mark-heights": upright_mark_heights,
    "upright-bold-italic": upright_bold_italic,
    "upright-slants": upright_slants,
    "upright-cff": upright_cff,
    "upright-untabled-cff": upright_untabled_cff,
    "upright-lean": upright_lean,
    "upright-lean-smooth": upright_lean_smooth,
    "upright-smooth": upright_smooth,
    "upright-cff-origins": upright_cff_origins,
    "upright-cff-turned": upright_cff_turned,
    "upright-origins": upright_origins,
    "upright-marks": upright_marks,
    "upright-vert-marks": upright_vert_marks,
    "upright-vert-tables": upright_vert_tables,
    "upright-vert-features": upright_vert_features,
    "upright-vert-lookups": upright_vert_lookups,
    "arabic": arabic,
    "formatting": formatting,
    "marks": marks,
    "points": points,
    "paths": paths,
    "east-asia": east_asia,
    "upright": upright,
    "fallback": fallback,
    "universal": universal,
    "khmer-myanmar": khmer_myanmar,
    "conjuncts": conjuncts,
    "clusters": clusters,
    "cluster-rules": cluster_rules,
    "cluster-features": cluster_features,
    "cluster-signs": cluster_signs,
    "cluster-signs-missing": cluster_signs_missing,
    "khmer-without-gdef": partial(khmer_clusters, KHMER_WITHOUT_GDEF),
    "khmer-with-gdef": partial(khmer_clusters, KHMER_WITH_GDEF),
    "syllabics": syllabics,
    "thaana": thaana,
    "astral": astral,
    "overflow": overflow,
    "embeddings": embeddings,
    "controls": controls,
    "lacked-controls": lacked_controls,
    "returns": returns,
    "marked": marked,
    "turned-arabic": turned_arabic,
    "turned-deletion": turned_deletion,
    "leftward-deletion": leftward_deletion,
    "deletion": deletion,
    "letter-forms": letter_forms,
    "turned-alternate": turned_alternate,
    "backward-paths": backward_paths,
    "hangul": hangul,
    "hangul-clusters": hangul_clusters,
    "hangul-positions": hangul_positions,
    "hangul-tones": hangul_tones,
    "syriac-nko": syriac_nko,
    "arabic-numbers": arabic_numbers,
    "thai": thai,
    "lao": lao,
    "postscript-hints": postscript_hints,
    "postscript-curves": postscript_curves,
    "postscript-strokes": postscript_strokes,
    "postscript-counters": postscript_counters,
    "postscript-flex": postscript_flex,
    "postscript-arches": postscript_arches,
    "smoothed-as-whole": smoothed_as_whole,
    "postscript-turned": postscript_turned,
    "postscript-forced-bold": postscript_forced_bold,
    "postscript-letters": postscript_letters,
    "postscript-smooth": postscript_smooth,
    "postscript-smooth-worlds": postscript_smooth_worlds,
    "devanagari": devanagari,
    "indic": indic,
    "indic-more": indic_more,
    "indic-gsub-only": indic_gsub_only,
    "indic-widths": indic_widths,
    "indic-positions": indic_positions,
    "specials": specials,
    "scripts-without-layout": scripts_without_layout,
    "gaps": gaps,
    "named-styles": named_styles,
    "styled-pairs": styled_pairs,
    "lines-both-ways": lines_both_ways,
    "bent-axes": bent_axes,
    "static-weights": static_weights,
    "slanted-ink": slanted_ink,
    "slanted-ink-turned": slanted_ink_turned,
    "slanted-ink-curved": slanted_ink_curved,
    "slanted-ink-large": slanted_ink_large,
    "slanted-limits": slanted_limits,
    "slanted-limits-unsmoothed": slanted_limits_unsmoothed,
    "slanted-limits-corners": slanted_limits_corners,
    "curved-advances": curved_advances,
    "curved-beyond-box": curved_beyond_box,
    "curved-driver-text": curved_driver_text,
    "light-styles": light_styles,
    "slanted-styles": slanted_styles,
    "italic-styles": italic_styles,
    "separate-files": separate_files,
    "contrary-lines": contrary_lines,
    "contrary-names": contrary_names,
    "contrary-ways": contrary_ways,
    "turned-bold": turned_bold,
    "curved-bold": curved_bold,
    "turned-curved-bold": turned_curved_bold,
    "stems-on-side": stems_on_side,
    "small-letters": small_letters,
    "small-bold": small_bold,
    "small-italic": small_italic,
    "small-bold-italic": small_bold_italic,
    "small-turned-bold": small_turned_bold,
    "turned-bold-letters": turned_bold_letters,
    "touched-samples": touched_samples,
    "varied-driver-text": varied_driver_text,
    "wide-spaces": wide_spaces,
}


def cases():
    for name, draw in SHEETS.items():
        sheet = StringSheet()
        draw(sheet)
        yield f"emfplus-string-{name}", picture(sheet)
