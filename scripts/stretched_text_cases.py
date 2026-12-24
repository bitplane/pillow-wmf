"""Text on pages stretched more one way than the other, where a rule for square pages would be a pixel off.

Lines through centred text whose half width is a whole and a half, a WMF's text, its paper and ClearType letters in fonts
that go by whole pixels, lines under runs of two scripts whose cells leave a gap, paper under spaces that no code page
has, and simulated italics.
"""

from dataclasses import replace
from itertools import product

from kerning_font import SPACES
from level_text_cases import _rows
from vertical_text_cases import BASELINE, CENTER, LEFT, OUTLINE, OVER, READING, RIGHT, UPDATE, Run, emf, wmf

KERNED_WHOLE, WHOLE = "Pillow WMF Kerning Whole", "Pillow WMF Accent Whole"
UNDERLINED, STRUCK, CLEARTYPE = {"underline": 1}, {"strikeout": 1}, {"quality": 5}
CYRILLIC, HEBREW = {"charset": 204}, {"charset": 177}
PAGES = (80, 150), (150, 80), (60, 90), (130, 70), (110, 120), (140, 60)
# Those as high as wide come out alike by either rule.
HALF_PAGES = (80, 150), (90, 150), (80, 130), (70, 150), (80, 80), (120, 120)
SANS = "Liberation Sans"
RARE_SPACES = "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u202f\u205f"


def _halves():
    for size, window, font in product((8, 9), HALF_PAGES, (STRUCK, UNDERLINED)):
        yield Run("A B AB", turn=0, family=OUTLINE, size=size, window=window, alignment=CENTER, length=26, font=font)


def _whole_pixels():
    """A WMF's text in letters of whole pixels: each alignment, plain, on paper, with a line and in ClearType."""
    texts = ("A iB", 9), ("ABAB", 10), ("A B", 8), ("i A", 9)
    styles = ({}, {"opaque": True}, {"font": STRUCK}, {"font": UNDERLINED}, {"font": CLEARTYPE, "opaque": True})
    for number in range(30):
        text, size = texts[number % 4]
        yield Run(
            text,
            turn=0,
            family=(WHOLE, KERNED_WHOLE)[number % 2],
            size=size,
            window=PAGES[number % 6],
            alignment=(LEFT, RIGHT, CENTER, UPDATE, UPDATE | RIGHT)[number // 6] | BASELINE,
            length=24,
            **styles[(number + number // 6) % 5],
        )


def _filtered():
    for number, (family, coded, window) in enumerate(product((WHOLE, KERNED_WHOLE), (False, True), PAGES)):
        yield Run(
            ("A iB", "ABAB", "A B")[number % 3],
            turn=0,
            family=family,
            size=9,
            window=window,
            coded=coded,
            opaque=True,
            mode=1 + number // 3 % 2,
            alignment=(LEFT, RIGHT, CENTER)[number // 2 % 3],
            length=24,
            font=CLEARTYPE,
        )


def _gaps():
    """On paper the lines run on, without it they stop with each part; upside down, too."""
    styles = product((0, OVER), (False, True), PAGES[:4])
    for number, (turn, opaque, window) in enumerate(styles):
        yield Run(
            "A\u05d0\u05d1|",
            turn=turn,
            family=READING,
            size=9,
            window=window,
            opaque=opaque,
            alignment=(LEFT, RIGHT, CENTER)[number % 3] | BASELINE,
            length=26,
            font=HEBREW | (STRUCK if number % 2 else UNDERLINED),
        )


def _spaces():
    for number, space in enumerate(RARE_SPACES):
        run = Run(turn=0, family=SPACES, size=9, window=PAGES[number % 6], opaque=True, length=24)
        yield replace(run, text=f"A{space}B", font=UNDERLINED)
        yield replace(run, text=f"\u0413{space}\u0414", font=CYRILLIC)


def _leaning():
    """Simulated italics of a font with instructions, whose letters are stretched by the page or a width of their own."""
    styles = {"quality": 3}, CLEARTYPE, {"quality": 3, "weight": 700}, {"quality": 4}
    for number, (window, style) in enumerate(product(PAGES, styles)):
        width = {"width": (4, 12)[number // 4 % 2]} if number % 2 else {}
        yield Run(
            "Hd",
            turn=0,
            family=SANS,
            size=14 if number % 4 < 3 else 22,
            window=window,
            mode=1 if width else 2,
            length=24,
            font={"italic": 1, **width, **style},
        )


def _upright(runs, columns, top, height):
    """``_rows`` for runs that upside down reach the other way from their points."""
    for run in _rows(runs, columns, top, height):
        (x, y), side = run.at, {LEFT: 1, RIGHT: -1, CENTER: 0}[run.alignment & 6]
        yield replace(run, at=(x + side * run.length, y - 8)) if run.turn == OVER else run


def emf_cases():
    yield "emf-text-stretched-halves", emf(_rows(_halves(), 4, 0, 21))
    yield "emf-text-stretched-filtered", emf(_rows(_filtered(), 4, 0, 21))
    yield "emf-text-stretched-gaps", emf(_upright(_gaps(), 4, 0, 31))
    yield "emf-text-stretched-spaces", emf(_rows(_spaces(), 4, 0, 21))
    yield "emf-text-stretched-italics", emf(_rows(_leaning(), 4, 0, 21))


def cases():
    yield "text-stretched-whole", wmf(_rows(_whole_pixels(), 4, 0, 16))
