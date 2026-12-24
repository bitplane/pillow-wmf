"""Level text on stretched pages: runs of several scripts, underlined words, and lines in ordinary letters.

The language pack draws text of several scripts in a part for each, from places in whole logical units. An en space
doesn't make it take the Unicode text of an ordinary font, though no code page has one. The windows are
those on which text drawn in one piece, or lines that end by its words, would come out otherwise.
"""

from dataclasses import replace

from vertical_text_cases import BASELINE, CENTER, KERNED, LEFT, OUTLINE, RIGHT, SIDE, UPDATE, Run, emf

KERNED_WHOLE, WHOLE = "Pillow WMF Kerning Whole", "Pillow WMF Accent Whole"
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
        # Nothing stands in the eighth place.
        run = replace(WORDS[number % 3 == 2], window=window, **WORD_STYLES[number // 3])
        yield Run(" ", turn=0) if number == 7 else run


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


def _rows(runs, columns, top, height):
    """The runs in rows, each around the middle of its place."""
    for number, run in enumerate(runs):
        row, column = divmod(number, columns)
        side = {LEFT: -1, RIGHT: 1, CENTER: 0}[run.alignment & 6] * run.length // 2
        down = 4 if run.alignment & 24 == 0 else 12
        middle = round((column + 0.5) * SIDE / columns) - 2
        yield replace(run, at=(middle + side, round(top + row * height) + down))


def emf_cases():
    yield "emf-text-level-scripts", emf(_rows(_scripts(), 4, 0, 16))
    yield "emf-text-level-lines", emf(_rows(_words(), 3, 0, 18))
    yield "emf-text-level-ansi", emf(_rows(_lines(), 4, 0, 16))
