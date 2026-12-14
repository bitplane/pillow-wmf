"""The width of smoothed text, seen without any smoothed pixel.

Text in the colour of its opaque background shows only its cells, whose edges are
whole pixels, so that the pictures compare exactly. Liberation Sans has instructions
that change advances; the font of test_font.py has none. Black text is of
ANTIALIASED_QUALITY at sizes where neither font is smoothed.
"""

from emf_feature_fixtures import ext_text_w
from font_edge_fixtures import font
from test_font import FAMILY

from pillow_wmf.emf import fixed

SANS = "Liberation Sans"
DEFAULT, GRAY, CLEAR_TYPE, NATURAL = 0, 4, 5, 6
COLORS = 0x4080FF, 0x60C040, 0xE08040, 0x40C0E0
BLACK = 0x000000


def words(d, x, y, parts, *, color=None, **options):
    """Text whose parts follow each other, each in a cell of another colour."""
    d.add(fixed.SetTextAlign(1), fixed.MoveToEx(x, y))  # TA_UPDATECP
    for number, part in enumerate(parts):
        paper = COLORS[number % len(COLORS)]
        d.add(fixed.SetBkColor(paper), fixed.SetTextColor(paper if color is None else color))
        d.add(ext_text_w(d, 0, 0, part, **options))
    d.add(fixed.SetTextAlign(0))


def qualities(d):
    """Words at several sizes by quality: only CLEARTYPE_NATURAL_QUALITY has widths of its own."""
    d.add(fixed.SetBkMode(2))
    y = 2
    for height in (9, 11, 13, 14, 16, 18, 22):
        for column, quality in enumerate((DEFAULT, GRAY, NATURAL)):
            font(d, SANS, -height, quality=quality)
            words(d, 2 + 42 * column, y, ("Hm", "u"))
        y += height + 3


def styles(d):
    """Simulated bold from 151 above the face's weight, slant, advances, turns and unequal scales."""
    d.add(fixed.SetBkMode(2))
    for row, weight in enumerate((500, 550, 560, 600, 700, 900)):
        font(d, SANS, -11, quality=CLEAR_TYPE, weight=weight)
        words(d, 3, 2 + 14 * row, ("Hmx", "W"))
    font(d, SANS, -14, quality=CLEAR_TYPE, italic=1)
    words(d, 52, 2, ("fH", "m"))
    for column, quality in enumerate((CLEAR_TYPE, GRAY)):
        # The second cell begins left of its origin, with the ink of the j.
        font(d, SANS, -20, quality=quality)
        paper = COLORS[column]
        d.add(fixed.SetBkColor(paper), fixed.SetTextColor(paper))
        d.add(ext_text_w(d, 54 + 38 * column, 22, "jH", advances=(6, 11)))
    for column, angle in enumerate((900, 2700)):
        font(d, SANS, -13, quality=CLEAR_TYPE, escapement=angle, orientation=angle)
        words(d, 56 + 34 * column, 84 if column == 0 else 48, ("Hm", "x"))
    for column, (family, quality) in enumerate(((SANS, GRAY), (FAMILY, GRAY))):
        font(d, family, -13, quality=quality)
        words(d, 4 + 50 * column, 88, ("ABm" if family == SANS else "ABA",), color=BLACK)
    d.add(fixed.SetWorldTransform(1.5, 0.0, 0.0, 0.75, 4.0, 106.0))
    font(d, SANS, -15, quality=CLEAR_TYPE)
    words(d, 0, 0, ("Hm", "ux"), mode=2)


def cases(drawing_class):
    for name, draw in (("qualities", qualities), ("styles", styles)):
        drawing = drawing_class(128)
        draw(drawing)
        yield f"emf-text-widths-{name}", drawing.metafile()
