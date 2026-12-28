"""Text of letters beside signs that belong to no script, which the language pack lays out in items of their own.

The items show in what the paper of slanted letters covers and in how breaks and given advances are rounded.
"""

from emf_feature_fixtures import ext_text_w
from vertical_face_cases import FRAME, PAPER, _font

from pillow_wmf.emf import Metafile, fixed

SIDE, PAGE = 32, 128
# The place, family, height, turn, text, quality, weight and slant of each run, its breaks and advances.
RUNS = (
    (13, 10, "UTF8", 14, 150, "\u201dA\u20ac\u00bd", 5, 400, 0, (0, 0), ()),
    (23, 9, "UTF8", 13, 1950, "A\u201c\u2026", 5, 700, 1, (0, 0), ()),
    (7, 23, "Spaced Inked", 12, 900, "\u20111\u2013", 5, 700, 0, (0, 0), ()),
    (10, 16, "Made", 12, 150, "A\u2026AA", 4, 400, 1, (0, 0), ()),
    (7, 14, "Fine", 12, 3300, "A\u2026 A", 3, 700, 1, (0, 0), ()),
    (19, 9, "Fine", 13, 1950, "A\u2026A ", 3, 400, 0, (0, 0), ()),
    (12, 18, "Controls", 10, 300, "A\u2013\u2013", 3, 400, 1, (0, 0), ()),
    (9, 4, "Controls", 11, 300, "\u2013\u2011\u2013", 3, 400, 0, (0, 0), ()),
    (20, 10, "Spaced Inked", 11, 2700, "\u2013\u2011", 3, 400, 1, (0, 0), ()),
    (19, 10, "Hebrew", 11, 3300, "\u2026 A", 3, 700, 0, (0, 0), ()),
    (11, 8, "Hebrew", 11, 3300, "A\u2026\u20131", 4, 700, 1, (0, 0), ()),
    (6, 3, "Made", 11, 3300, "  A\u2026", 4, 400, 1, (0, 0), ()),
    (8, 16, "Hebrew", 10, 0, "\u2013A1", 4, 700, 0, (0, 0), ()),
    (14, 2, "Controls", 11, 150, "A\u2014", 3, 400, 0, (0, 0), ()),
    (22, 2, "Fine", 14, 2700, "\u2026A\u2026\u2026", 5, 400, 0, (0, 0), ()),
    (8, 8, "UTF8", 12, 300, "A\u00b2A", 5, 400, 0, (0, 0), ()),
    (20, 8, "UTF8", 12, 1950, "A\u00b2\u2026", 4, 400, 1, (0, 0), ()),
    (25, 19, "UTF8", 9, 1950, "\u00bd\u2014\u201d", 5, 400, 1, (3, 6), ()),
    (9, 6, "Spaced Inked", 13, 300, "\u2013\u2011\u2011", 5, 400, 1, (1, 2), ()),
    (6, 8, "UTF8", 9, 300, "\u201c\u20ac", 5, 400, 0, (3, 2), ()),
    (4, 7, "Made", 9, 3300, "\u2026A\u2026 ", 5, 400, 0, (1, 3), ()),
    (13, 3, "Spaced Inked", 14, 3300, "1\u2011\u2013", 3, 400, 1, (1, 8), ()),
    (10, 2, "Controls", 11, 3300, "A\u2013\u2014", 3, 400, 0, (3, 8), ()),
    (12, 4, "Made", 9, 3300, " \u2026A ", 5, 400, 1, (2, 2), ()),
    (11, 6, "Controls", 9, 3300, "\u2013A\u2013\u2011", 5, 700, 0, (1, 5), ()),
    (7, 7, "Fine", 9, 300, "AA\u2026", 5, 700, 1, (3, 8), ()),
    (12, 4, "Hebrew", 11, 2700, "A\u2013", 3, 400, 1, (1, 8), ()),
    (8, 2, "Hebrew", 14, 150, "A\u2013\u2026", 4, 700, 1, (1, 2), ()),
    (9, 17, "Fine", 10, 150, "\u2026AA ", 3, 400, 0, (3, 8), ()),
    (13, 5, "Hebrew", 13, 0, "\u2026 1A", 3, 700, 0, (2, 8), ()),
    (7, 12, "Vertical Latin", 10, 3300, "\u201cAA", 5, 400, 0, (0, 0), ()),
    (16, 14, "Fine", 14, 0, " \u2026A", 3, 400, 0, (0, 0), ()),
    (24, 12, "Controls", 9, 150, "A\u2011\u2011", 3, 700, 0, (0, 0), ()),
    (4, 17, "Made", 11, 2700, "AA\u2026", 3, 700, 0, (0, 0), ()),
    (14, 20, "UTF8", 9, 300, "\u201d\u201d\u00b2A", 5, 400, 0, (0, 0), ()),
    (6, 6, "UTF8", 11, 3300, "\u00b2A", 3, 700, 0, (1, 3), (7, 8)),
    (24, 21, "Controls", 14, 1950, "\u2014\u2011", 5, 400, 1, (0, 0), (5, 8)),
    (11, 13, "UTF8", 10, 3300, "\u2014A\u201d\u2014", 4, 400, 0, (0, 0), (10, 7, 7, 9)),
    (5, 14, "Hebrew", 12, 0, " A\u2026", 5, 700, 0, (0, 0), (7, 6, 7)),
    (25, 14, "UTF8", 13, 1950, "A\u201d", 4, 400, 0, (0, 0), (9, 6)),
    (6, 11, "Spaced Inked", 11, 3300, "A\u20131", 5, 400, 1, (0, 0), (10, 9, 5)),
    (2, 18, "Controls", 14, 300, "\u2013AA", 3, 400, 1, (0, 0), (11, 6, 11)),
    (10, 2, "Made", 10, 3300, "A\u2026A", 5, 400, 0, (0, 0), (7, 8, 11)),
    (21, 10, "Spaced Inked", 12, 3300, "A\u20131A", 5, 400, 1, (0, 0), (11, 11, 10, 8)),
    (23, 8, "Fine", 14, 1950, "\u2026\u2026A ", 3, 400, 0, (0, 0), (9, 7, 5, 11)),
    (19, 5, "Made", 11, 1950, "\u2026A", 5, 400, 1, (0, 0), (5, 6)),
    (12, 11, "Fine", 12, 3300, "\u2026A ", 4, 400, 0, (0, 0), (5, 7, 6)),
    (13, 24, "Hebrew", 14, 1950, "A\u2026\u2013", 3, 400, 0, (0, 0), (5, 11, 11)),
)


def _sheet(runs):
    records = [fixed.SetBkMode(2), fixed.SetTextAlign(0)]
    for number, (x, y, family, em, turn, text, quality, weight, italic, breaks, advances) in enumerate(runs):
        row, column = divmod(number, PAGE // SIDE)
        left, top = SIDE * column, SIDE * row
        style = {"escapement": turn, "orientation": turn, "quality": quality, "weight": weight, "italic": italic}
        count, whole = breaks
        records += [
            fixed.SaveDC(),
            fixed.IntersectClipRect(left, top, left + SIDE, top + SIDE),
            *_font(1, f"Pillow WMF {family}", -em, vertical=False, **style),
            fixed.SetBkColor(PAPER[(row + column) % 2]),
            fixed.SetTextJustification(whole, count),
            ext_text_w(None, left + x, top + y, text, advances=advances),
            fixed.RestoreDC(-1),
            fixed.DeleteObject(1),
        ]
    return Metafile.build(records, frame=FRAME)


def emf_cases():
    whole = (PAGE // SIDE) ** 2
    for start in range(0, len(RUNS), whole):
        yield f"emf-sign-items-{start // whole + 1}", _sheet(RUNS[start : start + whole])
