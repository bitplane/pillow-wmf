"""Text of letters beside signs that belong to no script, which the language pack lays out in items of their own.

The items show in what the paper of slanted letters covers and in how breaks and given advances are rounded.
"""

from emf_feature_fixtures import ext_text_w
from vertical_face_cases import FRAME, PAPER, _font

from pillow_wmf.emf import Metafile, fixed

SIDE, PAGE = 32, 128
# The place, family, height, turn, text, quality, weight and slant of each run, its breaks and advances.
RUNS = (
    (15, 2, "Signs", 12, 150, "\u00b2A\u2026\uff11", 5, 400, 0, (0, 0), ()),
    (10, 12, "Signs", 11, 3300, "\u2013\uff11", 3, 700, 1, (0, 0), ()),
    (25, 15, "Signs", 11, 1950, "\u201cA\u2605b", 5, 400, 1, (0, 0), ()),
    (25, 9, "Signs", 12, 1950, "\u2605\u00b2\u201c", 3, 700, 0, (0, 0), ()),
    (26, 15, "Signs", 13, 1950, "\u2605\u2026A", 5, 400, 0, (0, 0), ()),
    (5, 21, "Signs", 12, 150, "\u00b2\u201c\uff11", 3, 700, 1, (0, 0), ()),
    (15, 2, "Signs", 13, 300, "\u2013\u00b2\uff11", 5, 400, 0, (0, 0), ()),
    (4, 20, "Signs", 13, 0, "\u2605b", 5, 400, 0, (0, 0), ()),
    (23, 5, "Signs", 12, 2700, "\u20ac\u2013\uff11", 5, 400, 1, (0, 0), ()),
    (3, 8, "Signs", 13, 3300, "\u2026\u2605A", 3, 400, 1, (0, 0), ()),
    (2, 4, "Signs", 13, 150, "A\u2605", 5, 700, 0, (0, 0), ()),
    (5, 9, "Signs", 14, 900, "\u2026\uff11\u00b2b", 3, 400, 1, (0, 0), ()),
    (3, 9, "Signs", 9, 900, "\u20ac\u2605A\u2605", 4, 400, 0, (0, 0), ()),
    (17, 17, "Signs", 11, 0, "A\u2026", 3, 400, 1, (0, 0), ()),
    (14, 20, "Signs", 9, 300, "  \u2013A", 5, 400, 0, (0, 0), ()),
    (21, 6, "Signs", 14, 150, "AA\u00b2\u201c", 5, 400, 0, (0, 0), ()),
    (16, 9, "Signs", 9, 2700, "A\u201c", 3, 400, 0, (0, 0), ()),
    (21, 6, "Signs", 12, 0, "b\u201cA1", 3, 400, 1, (0, 0), ()),
    (9, 22, "Signs", 12, 0, "\u00b2\u2026A", 5, 400, 1, (0, 0), ()),
    (24, 24, "Signs", 13, 1950, "\u2026\uff11bA", 5, 700, 1, (2, 3), ()),
    (24, 20, "Signs", 13, 1950, "\u20ac\u2605", 5, 700, 1, (3, 2), ()),
    (8, 21, "Signs", 10, 300, "\uff11bbA", 5, 700, 0, (3, 4), ()),
    (3, 9, "Signs", 13, 150, "\uff11\u2013", 4, 400, 1, (2, 6), ()),
    (12, 4, "Signs", 9, 3300, "\u2605\u2013A\u20ac", 5, 400, 1, (2, 2), ()),
    (4, 13, "Signs", 13, 150, "\u20ac\uff11", 3, 400, 1, (2, 4), ()),
    (12, 17, "Signs", 14, 900, "\u00b2\u201c\u2605\u2026", 5, 700, 0, (2, 3), ()),
    (14, 9, "Signs", 9, 3300, "\u2013\uff11b", 5, 400, 1, (2, 8), ()),
    (9, 8, "Signs", 13, 150, "b\u2605", 3, 400, 1, (2, 8), ()),
    (11, 21, "Signs", 9, 1950, "1\uff11\uff11", 5, 700, 0, (2, 2), ()),
    (9, 17, "Signs", 13, 300, "A\u20ac\u2605\u201c", 5, 400, 1, (2, 3), ()),
    (23, 10, "Signs", 14, 3300, "A\u201c", 5, 400, 0, (3, 4), ()),
    (4, 8, "Signs", 12, 900, "\u20ac\u201cA", 3, 400, 0, (1, 2), ()),
    (24, 7, "Signs", 13, 1950, "A\uff11\u00b2", 5, 400, 0, (0, 0), (9, 8, 7)),
    (4, 12, "Signs", 14, 0, "\u2605\u00b2\u2026", 3, 400, 0, (0, 0), (7, 5, 6)),
    (5, 24, "Signs", 13, 900, "\u2026\u2026\uff11", 3, 400, 0, (0, 0), (6, 6, 6)),
    (21, 16, "Signs", 12, 1950, "\u2605\uff11", 3, 400, 0, (0, 0), (9, 5)),
    (2, 5, "Signs", 14, 150, "\u20ac\u20ac\u2605", 3, 700, 0, (0, 0), (6, 10, 5)),
    (5, 18, "Signs", 9, 300, "b\uff11\uff11", 5, 700, 0, (0, 0), (7, 9, 10)),
    (18, 6, "Signs", 14, 1950, "\uff11\u2605", 5, 400, 0, (0, 0), (6, 9)),
    (7, 6, "Signs", 11, 0, "\u2026\uff11", 4, 700, 1, (0, 0), (5, 9)),
    (5, 11, "Signs", 10, 3300, "\uff11\u20ac\u2605", 4, 700, 1, (0, 0), (8, 10, 9)),
    (10, 16, "Signs", 11, 150, "\u2605A\u00b2\u20ac", 5, 400, 0, (0, 0), (6, 8, 9, 11)),
    (9, 12, "Signs", 11, 3300, "A\u201c\u2605", 3, 700, 0, (0, 0), (8, 5, 7)),
    (9, 7, "Signs", 13, 300, "\uff11\u2026b", 3, 400, 1, (0, 0), (9, 9, 11)),
    (17, 24, "Signs", 14, 0, "\uff11\u2026AA", 3, 700, 1, (0, 0), (10, 9, 10, 11)),
    (21, 20, "Signs", 11, 900, "Ab\u201c", 3, 400, 1, (0, 0), (8, 8, 8)),
    (4, 23, "Signs", 10, 1950, "A\u201c\u2026", 3, 400, 1, (0, 0), (11, 5, 11)),
    (13, 10, "Signs", 11, 0, "1\u00b2A", 4, 700, 1, (0, 0), (7, 7, 5)),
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
