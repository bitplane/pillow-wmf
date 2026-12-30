"""Level text on stretched pages: runs of several scripts, underlined words, and lines in ordinary letters.

The language pack draws text of several scripts in a part for each, from places in whole logical units. An en space
doesn't make it take the Unicode text of an ordinary font, though no code page has one. It parts text that is read from
the right by its scripts too, but not control characters that the font has. The windows are
those on which text drawn in one piece, or lines that end by its words, would come out otherwise.
"""

from dataclasses import replace

from vertical_text_cases import (
    BASELINE,
    CENTER,
    KERNED,
    LEFT,
    OUTLINE,
    RASTER,
    RIGHT,
    SIDE,
    UPDATE,
    VECTOR,
    Run,
    emf,
    wmf,
)

from pillow_wmf.constants import TA_RTLREADING

KERNED_WHOLE, WHOLE = "Pillow WMF Kerning Whole", "Pillow WMF Accent Whole"
SEPARATORS = "Pillow WMF Separators"
UNDERLINED, STRUCK = {"underline": 1}, {"strikeout": 1}

SCRIPTS = (
    Run("AB\u0413\u0414", turn=0, family=KERNED, length=22),
    Run("AB\u2002\u0413\u0414", turn=0, family=KERNED_WHOLE, length=26),
)
SCRIPT_STYLES = (
    {"opaque": True},
    {"alignment": RIGHT | BASELINE},
    {"alignment": CENTER | BASELINE, "font": UNDERLINED},
    {"alignment": UPDATE | BASELINE},
    {"opaque": True, "advances": (7, 5, 6, 5)},
    {"mode": 2, "opaque": True},
    {"mode": 2, "alignment": UPDATE | RIGHT | BASELINE},
    {"mode": 2, "font": STRUCK},
)
WORDS = (
    Run("A B AB", turn=0, family=OUTLINE, length=26),
    Run("il A.B", turn=0, family=WHOLE, length=22),
)
WORD_STYLES = (
    {"font": UNDERLINED},
    {"font": UNDERLINED, "alignment": RIGHT | BASELINE},
    {"font": STRUCK, "alignment": CENTER},
    {"font": UNDERLINED, "opaque": True, "alignment": UPDATE | BASELINE},
    {"font": UNDERLINED, "justification": (2, 5)},
    {"font": UNDERLINED, "mode": 2},
    {"font": STRUCK, "mode": 2, "alignment": RIGHT},
)
# Text of the ANSI code page: its size and window, on which its line or the text after it would be a pixel or more off
# by another rule. The fonts take turns, then come four texts in bytes.
LINE_FONTS = (KERNED_WHOLE, WHOLE) * 14 + (KERNED_WHOLE, WHOLE, OUTLINE, OUTLINE)
LINE_ALIGNMENTS = LEFT, RIGHT, CENTER, UPDATE, UPDATE | RIGHT, UPDATE | CENTER
LINES = (
    ("dorf", 9, (100, 110)),
    ("A nab", 11, (100, 142)),
    ("Bill", 7, (85, 85)),
    ("candy", 9, (100, 110)),
    ("rTil", 10, (100, 142)),
    ("lazy", 8, (85, 85)),
    ("Mor-", 7, (96, 110)),
    ("il A", 10, (100, 142)),
    ("A Vl", 8, (142, 85)),
    ("Hand", 11, (100, 110)),
    ("rTil", 11, (100, 142)),
    ("A nab", 10, (100, 85)),
    ("AB d", 7, (96, 110)),
    ("x yz", 8, (100, 142)),
    ("Bill", 9, (100, 85)),
    ("Ab-c", 8, (85, 110)),
    ("dorf", 9, (100, 142)),
    ("candy", 10, (100, 85)),
    ("fill", 7, (85, 110)),
    ("Hand", 11, (100, 142)),
    ("ox d", 8, (142, 85)),
    ("abc", 9, (100, 110)),
    ("VdM", 9, (96, 142)),
    ("lazy", 7, (100, 85)),
    ("Mor-", 9, (85, 110)),
    ("candy", 11, (100, 142)),
    ("rTil", 10, (100, 85)),
    ("candy", 9, (100, 110)),
    ("ox d", 10, (85, 142)),
    ("A B", 11, (100, 85)),
    ("A A B", 8, (100, 110)),
    ("B A B", 10, (85, 142)),
)
# Underlined text with room between its words or letters, in fonts that go by whole pixels: its size, window, font,
# quality, alignment, justification and character extra. The length of each is a fraction of a pixel over a whole one,
# and most lines would end a pixel off if it were always cut off or always rounded up.
SPACED = (
    ("A!iB", 7, (150, 110), KERNED_WHOLE, 3, LEFT, (0, 0), 1),
    ("A!iB", 8, (60, 130), WHOLE, 3, LEFT | BASELINE, (0, 0), 1),
    ("ABAB", 7, (60, 70), KERNED_WHOLE, 4, RIGHT | BASELINE, (0, 0), 1),
    ("! ! !", 9, (140, 150), KERNED_WHOLE, 5, LEFT | BASELINE, (0, 0), 1),
    ("i!i!", 8, (140, 70), WHOLE, 4, RIGHT | BASELINE, (0, 0), 1),
    ("ABAB", 11, (110, 130), WHOLE, 3, CENTER | BASELINE, (0, 0), 1),
    ("A!iB", 9, (60, 150), WHOLE, 3, RIGHT | BASELINE, (0, 0), 1),
    ("il A.B", 7, (120, 130), KERNED_WHOLE, 3, LEFT, (1, 2), 1),
    ("! ! !", 6, (140, 50), KERNED_WHOLE, 3, LEFT | BASELINE, (2, 3), 0),
    ("! ! !", 11, (80, 60), WHOLE, 3, RIGHT | BASELINE, (2, 1), 0),
    ("A i B", 9, (50, 60), WHOLE, 3, LEFT | BASELINE, (2, 1), 0),
    ("A i B", 9, (90, 100), KERNED_WHOLE, 3, RIGHT | BASELINE, (2, 2), 0),
    ("! ! !", 10, (50, 90), KERNED_WHOLE, 5, CENTER | BASELINE, (2, 1), 0),
    ("A!iB", 11, (140, 90), KERNED_WHOLE, 3, LEFT | BASELINE, (0, 0), 1),
    ("i!i!", 11, (80, 130), KERNED_WHOLE, 4, LEFT | BASELINE, (0, 0), 1),
    ("il A.B", 6, (80, 100), WHOLE, 3, LEFT | BASELINE, (1, 3), 0),
    ("A i B", 11, (140, 140), KERNED_WHOLE, 3, CENTER | BASELINE, (0, 0), 1),
    ("il A.B", 9, (140, 110), KERNED_WHOLE, 3, LEFT, (1, 2), 0),
    ("A B AB", 8, (100, 100), WHOLE, 3, RIGHT | BASELINE, (2, 3), 0),
    ("ABAB", 7, (110, 90), WHOLE, 3, RIGHT | BASELINE, (0, 0), 1),
    ("A i B", 11, (110, 100), KERNED_WHOLE, 4, LEFT, (0, 0), 1),
    ("i!i!", 11, (60, 70), WHOLE, 3, LEFT | BASELINE, (0, 0), 1),
    ("ABAB", 6, (70, 140), KERNED_WHOLE, 5, LEFT | BASELINE, (0, 0), 1),
    ("A!iB", 10, (120, 150), KERNED_WHOLE, 5, RIGHT | BASELINE, (0, 0), 1),
    ("A i B", 8, (150, 80), KERNED_WHOLE, 5, LEFT, (2, 1), 1),
    ("il A.B", 8, (150, 90), KERNED_WHOLE, 3, LEFT | BASELINE, (1, 4), 0),
    ("! ! !", 8, (120, 100), KERNED_WHOLE, 3, LEFT, (0, 0), 1),
    ("il A.B", 8, (110, 80), WHOLE, 5, RIGHT | BASELINE, (1, 1), 0),
    ("A i B", 11, (90, 150), KERNED_WHOLE, 3, LEFT | BASELINE, (2, 1), 0),
    ("i!i!", 6, (70, 130), WHOLE, 5, LEFT | BASELINE, (0, 0), 1),
    ("! ! !", 10, (80, 70), WHOLE, 4, LEFT, (2, 2), 0),
    ("A!iB", 10, (50, 70), KERNED_WHOLE, 5, LEFT | BASELINE, (0, 0), 1),
)
# Text in gray whose em GDI rounds to whole pixels: its size, window, font, justification, weight and italic. Letters as
# wide as the unrounded em asks for would reach other pixels.
GRAY = (
    ("A i B", 7, (50, 130), KERNED_WHOLE, (0, 0), 400, 1),
    ("lA", 6, (110, 100), KERNED_WHOLE, (0, 0), 700, 0),
    ("il A.B", 7, (90, 50), KERNED_WHOLE, (1, 3), 400, 0),
    ("il A.B", 6, (60, 50), KERNED_WHOLE, (0, 0), 400, 1),
    ("lA", 7, (140, 120), KERNED_WHOLE, (0, 0), 400, 0),
    ("A i B", 6, (80, 100), WHOLE, (0, 0), 700, 1),
    ("A B AB", 6, (130, 70), KERNED_WHOLE, (0, 0), 400, 1),
    ("il A.B", 7, (80, 90), KERNED_WHOLE, (0, 0), 400, 1),
    ("A B AB", 8, (50, 130), KERNED_WHOLE, (0, 0), 400, 1),
    ("il A.B", 7, (80, 130), WHOLE, (0, 0), 700, 1),
    ("il A.B", 6, (60, 110), KERNED_WHOLE, (0, 0), 700, 0),
    ("BA.", 7, (120, 150), WHOLE, (0, 0), 700, 1),
    ("lA", 8, (90, 110), KERNED_WHOLE, (0, 0), 700, 0),
    ("BA.", 6, (60, 90), WHOLE, (0, 0), 700, 1),
    ("BA.", 8, (50, 50), WHOLE, (0, 0), 700, 1),
    ("il A.B", 7, (80, 140), KERNED_WHOLE, (1, 3), 400, 0),
    ("il A.B", 6, (100, 130), KERNED_WHOLE, (1, 4), 700, 0),
    ("A!iB", 6, (90, 90), KERNED_WHOLE, (0, 0), 400, 0),
    ("lA", 7, (80, 150), KERNED_WHOLE, (0, 0), 700, 0),
    ("A!iB", 7, (110, 120), WHOLE, (0, 0), 700, 1),
    ("il A.B", 8, (110, 140), KERNED_WHOLE, (0, 0), 700, 0),
    ("BA.", 7, (90, 140), WHOLE, (0, 0), 700, 1),
)
# Items read from the right as those of another script or of the same, and control characters that the font has: a text,
# its size, window, font, alignment, and whether it has paper and a line. Those of a font differ in logical height, as
# Windows keeps the widths of its letters by that.
READ = TA_RTLREADING
ITEMS = (
    ("\u0413\u0414AB", 10, (50, 80), KERNED, READ | CENTER, True, True),
    ("\u0413\u0414AB", 9, (50, 140), KERNED, READ | UPDATE, True, False),
    ("A\u0414B", 7, (70, 70), KERNED, READ | CENTER, False, True),
    ("AB\u0413\u0414", 8, (50, 150), KERNED, READ | RIGHT, True, True),
    ("AB\u0413\u0414", 12, (130, 80), KERNED, READ | RIGHT, True, True),
    ("\u0413\u0414", 11, (100, 140), KERNED, READ | UPDATE, True, False),
    ("\u0413 A", 12, (90, 50), KERNED_WHOLE, READ | UPDATE, True, False),
    ("\u0413 A", 8, (70, 150), KERNED_WHOLE, READ | CENTER, False, False),
    ("\t\n\t", 10, (90, 90), SEPARATORS, UPDATE, True, True),
    ("\t\n\t", 12, (80, 130), SEPARATORS, CENTER, False, True),
    ("\t\n\t", 9, (140, 110), SEPARATORS, CENTER, False, True),
    ("\t\n\t", 8, (120, 90), SEPARATORS, UPDATE, False, True),
)
# Lines under texts with advances of their own, and under those of two scripts, that end within a sixteenth of a pixel of
# the middle of one: a text, its size, window, font, alignment, whether it has paper, and its advances in pixels.
ENDS = (
    ("ABAB", 9, (150, 110), OUTLINE, LEFT, False, (7, 5, 4, 4)),
    ("AB", 12, (110, 110), OUTLINE, CENTER, False, (4, 7)),
    ("ABAB", 8, (150, 50), OUTLINE, UPDATE, False, (4, 4, 8, 4)),
    ("AB", 10, (110, 140), OUTLINE, RIGHT, False, (4, 7)),
    ("ABAB", 7, (100, 90), OUTLINE, LEFT, False, (5, 4, 5, 7)),
    ("ABAB", 11, (150, 120), KERNED_WHOLE, UPDATE, False, (5, 4, 4, 7)),
    ("ABAB", 12, (50, 140), KERNED_WHOLE, CENTER, False, (4, 4, 6, 6)),
    ("ABAB", 8, (150, 120), KERNED_WHOLE, LEFT, False, (6, 5, 5, 4)),
    ("AB", 10, (110, 110), KERNED_WHOLE, RIGHT, False, (5, 6)),
    ("AB\u0413\u0414", 9, (110, 90), KERNED, CENTER, False, ()),
    ("\u0413\u0414AB", 10, (140, 70), KERNED, UPDATE, True, ()),
    ("A\u0414B", 9, (70, 150), KERNED, RIGHT, False, ()),
    ("AB\u0413\u0414", 8, (110, 110), KERNED, LEFT, False, ()),
    ("ABAB", 7, (100, 130), RASTER, LEFT, True, (7, 5, 5, 4)),
    ("ABAB", 9, (50, 150), RASTER, CENTER, False, (4, 6, 4, 6)),
    ("ABAB", 7, (100, 50), RASTER, RIGHT, False, (5, 5, 4, 6)),
    ("ABAB", 11, (50, 50), VECTOR, CENTER, False, (5, 6, 5, 5)),
    ("AB", 12, (110, 150), VECTOR, LEFT, True, (7, 4)),
    ("ABAB", 12, (100, 80), VECTOR, RIGHT, False, (5, 6, 5, 4)),
    ("ABAB", 12, (150, 120), VECTOR, UPDATE, True, (4, 4, 6, 6)),
    ("AB", 12, (110, 70), VECTOR, CENTER, False, (6, 5)),
    ("AB\u0413\u0414", 19, (100, 60), KERNED, LEFT, False, ()),
)
CODED_ALIGNMENTS = LEFT, UPDATE, UPDATE, UPDATE | RIGHT
SCRIPT_WINDOWS = (
    *((100, 60), (110, 150), (120, 100), (90, 150), (90, 110), (80, 110), (120, 60), (150, 70)),
    *((60, 90), (130, 140), (60, 110), (130, 140), (100, 90), (90, 70), (100, 130), (90, 120)),
    *((100, 130), (150, 100), (120, 60), (120, 60), (150, 100), (120, 130), (150, 60), (130, 120)),
    *((120, 140), (90, 100), (60, 100), (90, 140), (110, 120), (80, 80), (150, 90), (90, 110)),
)
WORD_WINDOWS = (
    *((100, 60), (140, 130), (120, 100), (90, 150), (140, 60), (80, 110), (100, 60), (80, 150)),
    *((110, 80), (140, 140), (140, 80), (130, 140), (100, 90), (140, 80), (100, 130), (90, 70)),
    *((140, 90), (150, 100), (120, 60), (110, 130), (80, 150)),
)


def _scripts():
    """Each style in both fonts, twice."""
    for number, window in enumerate(SCRIPT_WINDOWS):
        style = SCRIPT_STYLES[number // 2 % len(SCRIPT_STYLES)]
        run = replace(SCRIPTS[number % 2], window=window, **style)
        yield replace(run, advances=run.advances and (*run.advances, 5)[: len(run.text)])


def _words():
    """Each style twice in the font that goes by logical units, where the lines may differ, and once in the other."""
    for number, window in enumerate(WORD_WINDOWS):
        yield replace(WORDS[number % 3 == 2], window=window, **WORD_STYLES[number // 3])


def _lines():
    """Each alignment with a line under and through the text, on paper and without, in both fonts."""
    for number, (text, size, window) in enumerate(LINES):
        pair, coded = number // 2, number >= 28
        yield Run(
            text,
            turn=0,
            family=LINE_FONTS[number],
            size=size,
            window=window,
            length=22,
            alignment=BASELINE | (CODED_ALIGNMENTS[number - 28] if coded else LINE_ALIGNMENTS[pair % 6]),
            opaque=number // 4 % 2 == 0 if not coded else number % 2 == 0,
            font=STRUCK if (number % 2 if coded else (pair + number // 12) % 2) else UNDERLINED,
            coded=coded,
        )


def _spaced():
    for text, size, window, family, quality, alignment, justification, extra in SPACED:
        font = UNDERLINED | {"quality": quality}
        run = Run(text, turn=0, family=family, size=size, window=window, length=28, font=font)
        yield replace(run, alignment=alignment, justification=justification, extra=extra)


def _gray():
    for text, size, window, family, justification, weight, italic in GRAY:
        font = {"quality": 4, "weight": weight, "italic": italic}
        run = Run(text, turn=0, family=family, size=size, window=window, length=24, font=font)
        yield replace(run, justification=justification)


def _items():
    for text, size, window, family, alignment, opaque, underlined in ITEMS:
        run = Run(text, turn=0, family=family, size=size, window=window, length=32, alignment=BASELINE | alignment)
        yield replace(run, opaque=opaque, font={"charset": 1, "underline": int(underlined)})


def _ends():
    for text, size, window, family, alignment, opaque, advances in ENDS:
        run = Run(text, turn=0, family=family, size=size, window=window, length=26, alignment=BASELINE | alignment)
        yield replace(run, opaque=opaque, advances=advances, font={"charset": 1, "underline": 1})


def _rows(runs, columns, top, height):
    """The runs in rows, each around the middle of its place."""
    for number, run in enumerate(runs):
        row, column = divmod(number, columns)
        side = {LEFT: -1, RIGHT: 1, CENTER: 0}[run.alignment & 6] * run.length // 2
        down = 4 if run.alignment & 24 == 0 else 12
        middle = round((column + 0.5) * SIDE / columns) - 2
        yield replace(run, at=(middle + side, round(top + row * height) + down))


def cases():
    yield "text-gray-proportions", wmf(_rows(_gray(), 4, 1, 21))
    yield "text-spaced-lines", wmf(_rows(_spaced(), 4, 0, 16))


def emf_cases():
    yield "emf-text-level-ends", emf(_rows(_ends(), 4, 1, 21))
    yield "emf-text-level-items", emf(_rows(_items(), 3, 4, 31))
    yield "emf-text-level-scripts", emf(_rows(_scripts(), 4, 0, 16))
    yield "emf-text-level-lines", emf(_rows(_words(), 3, 0, 18))
    yield "emf-text-level-ansi", emf(_rows(_lines(), 4, 0, 16))
