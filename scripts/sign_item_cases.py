"""Text of letters beside signs that belong to no script, which the language pack lays out in items of their own.

The items show in what the paper of slanted letters covers, in how breaks and given advances are rounded, and in what
is kerned. With them are the rules that came up beside: what widens the breaks of runs placed glyph by glyph, and how
far the paper of ClearType text on its side reaches.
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
# Signs side by side in a font that kerns them and has no substitutions, and digits and letters that it kerns too.
KERNED = (
    (4, 8, "Kerned Signs", 9, 0, "\u2605\u2026", 5, 400, 0, (0, 0), ()),
    (4, 8, "Kerned Signs", 10, 0, "\u201c\u2605", 3, 400, 0, (0, 0), ()),
    (3, 8, "Kerned Signs", 11, 0, "\u2605\u201c\u2026", 5, 400, 1, (0, 0), ()),
    (6, 6, "Kerned Signs", 12, 0, "\u201c\u2013", 3, 400, 0, (0, 0), ()),
    (4, 8, "Kerned Signs", 13, 0, "\u00b2\u00b2", 5, 400, 0, (0, 0), ()),
    (3, 8, "Kerned Signs", 14, 0, "\uff11\uff11", 3, 400, 0, (0, 0), ()),
    (2, 8, "Kerned Signs", 8, 0, "Ab\u2605\u2026", 5, 400, 0, (0, 0), ()),
    (2, 8, "Kerned Signs", 15, 0, "\u201c \u2013", 5, 400, 0, (1, 5), ()),
    (3, 20, "Kerned Signs", 16, 300, "\u2013\u2605", 3, 700, 0, (0, 0), ()),
    (6, 28, "Kerned Signs", 17, 900, "\u201c\u2013", 5, 400, 1, (0, 0), ()),
    (28, 26, "Kerned Signs", 18, 1950, "\u201c\u201c", 5, 400, 0, (0, 0), ()),
    (4, 5, "Kerned Signs", 19, 3300, "\u201c\u2026", 4, 400, 0, (0, 0), ()),
    (2, 4, "Kerned Signs", 20, 0, "\u201c\u2605", 3, 400, 0, (0, 0), (12, 14)),
    (2, 4, "Kerned Signs", 21, 0, "\u2013\u00b2", 5, 400, 1, (0, 0), ()),
    (4, 8, "Kerned Signs", 7, 0, "\u20ac\u2605\u2605", 5, 700, 0, (0, 0), ()),
    (2, 8, "Kerned Signs", 22, 0, "A\u2605", 3, 400, 0, (0, 0), ()),
)
# Justified runs that the language pack places glyph by glyph: signs with spaces, tabs and joiners. "Kerning" has
# substitutions. ``after`` is a text from the current position that a run leaves.
BREAKS = (
    (20, 2, "Kerned Signs", 12, 2700, "\u2026 \u2013", 5, 400, 0, (1, 4), ()),
    (2, 8, "Kerned Signs", 11, 0, "\u201c \u2605", 5, 400, 0, (2, 3), (), {"after": "A"}),
    (2, 8, "Kerned Signs", 7, 0, "1\tAb", 5, 400, 0, (3, 7), ()),
    (8, 26, "Signs", 7, 900, "b\tA b", 3, 400, 0, (2, 5), (), {"after": "A"}),
    (8, 29, "Signs", 13, 900, "A \u2605", 5, 400, 0, (2, 5), ()),
    (2, 8, "Signs", 8, 0, "\u2026 \u201c \u2605", 3, 700, 0, (3, 7), ()),
    (28, 26, "Signs", 9, 1800, "A\t1 1", 5, 400, 0, (1, 4), ()),
    (29, 26, "Kerned Signs", 10, 1800, "b \u201c \u2605", 5, 400, 0, (2, 5), ()),
    (20, 2, "Upright", 9, 2700, "A\u200d A", 3, 400, 0, (1, 4), (), {"after": "A"}),
    (2, 8, "Kerning", 8, 0, "A\tA A", 3, 400, 1, (1, 4), ()),
    (20, 2, "Signs", 11, 2700, "b \u201c \u2605", 5, 400, 0, (2, 3), ()),
    (2, 8, "Upright", 10, 0, "A\u200d A", 5, 400, 1, (1, 4), ()),
    (2, 2, "Samples Row", 8, 0, "A\tb\tA", 4, 400, 0, (1, 4), ()),
)
# Justified runs of letters: beside signs, where the last letter's end is cut to a whole pixel but the run's is rounded,
# and with joiners, which GDI measures like spaces.
BREAKS_BESIDE = (
    (3, 8, "Kerned Signs", 8, 0, "A \u201c \u2026A", 3, 400, 0, (2, 5), ()),
    (12, 26, "Upright", 8, 900, "A\u200d A", 5, 700, 0, (3, 7), ()),
    (2, 8, "Upright", 7, 0, "A \u200c", 5, 400, 0, (2, 5), ()),
    (29, 26, "Signs", 9, 1800, "b\u200c A", 3, 700, 1, (2, 3), ()),
    (20, 2, "Signs", 8, 2700, "\u200cA A", 3, 400, 1, (2, 5), ()),
    (2, 8, "Kerned Signs", 9, 0, "\u2013A \u2605", 3, 400, 1, (2, 5), ()),
    (8, 29, "Kerned Signs", 9, 900, "A\u200c \u2605\u200c", 5, 400, 0, (2, 5), ()),
    (29, 26, "Upright", 10, 1800, "A\u200d  \u200c", 3, 700, 1, (1, 5), ()),
    (2, 8, "Kerned Signs", 7, 0, "\u200cAA A", 5, 700, 1, (2, 3), ()),
    (29, 26, "Kerning", 10, 1800, "AA \u200d", 3, 400, 1, (1, 5), ()),
    (2, 8, "Signs", 7, 0, "A \u201c A\u200d", 5, 400, 0, (2, 5), ()),
    (8, 29, "Upright", 9, 900, "A \u200d\u200c", 5, 700, 0, (3, 7), ()),
    (29, 26, "Signs", 7, 1800, "b\u200c A", 3, 400, 1, (2, 5), ()),
    (20, 2, "Signs", 10, 2700, "\u200d A", 3, 400, 0, (2, 5), ()),
    (20, 4, "Kerned Signs", 10, 2700, "\u2026 \u2013", 5, 400, 0, (1, 4), ()),
    (8, 27, "Kerned Signs", 11, 900, "\u2026 A", 5, 400, 0, (2, 3), ()),
)
PAIRED = {"options": 0x2000}
# ClearType text on its side: by paired advances, and along another direction than its own. Then signs that read from
# right to left, and in a font for vertical text that kerns them.
SIDEWAYS = (
    (21, 15, "Styles", 9, 2700, "AA", 5, 400, 1, (0, 0), (8, -1, 10, 1), PAIRED),
    (20, 12, "Kerned Signs", 10, 2700, "AA", 5, 700, 0, (0, 0), (10, -4, 6, 4), PAIRED),
    (17, 8, "Signs", 12, 2700, "AA", 5, 700, 1, (0, 0), (10, 2, 11, -1), PAIRED),
    (11, 21, "Styles", 12, 900, "AA", 5, 400, 1, (0, 0), (11, -1, 11, -3), PAIRED),
    (16, 24, "Signs", 11, 900, "b1", 5, 700, 0, (0, 0), (8, 3, 10, -3), PAIRED),
    (15, 10, "Signs", 9, 0, "bA1", 5, 400, 1, (0, 0), (), {"orientation": 2700}),
    (13, 11, "Bidi", 9, 0, "AAA", 5, 700, 0, (0, 0), (), {"orientation": 2700}),
    (22, 18, "Signs", 13, 1200, "A1", 5, 700, 1, (0, 0), (8, 9), {"orientation": 2700}),
    (12, 11, "Kerned Signs", 13, 1800, "bb", 5, 400, 1, (0, 0), (7, 6), {"orientation": 900}),
    (15, 9, "Kerned Signs", 8, 2700, "1A", 5, 700, 1, (0, 0), (), {"orientation": 900}),
    (3, 8, "Kerned Signs", 12, 0, "\u2605\u2026", 5, 400, 0, (0, 0), (), {"options": 0x80}),
    (3, 8, "Kerned Signs", 11, 0, "\u201c\u2605\u2013", 3, 400, 0, (0, 0), (), {"options": 0x80}),
    (3, 8, "Kerned Signs", 9, 0, "A\u2605\u2605", 5, 400, 0, (0, 0), (), {"options": 0x80}),
    (8, 30, "Turned Signs", 8, 900, "\u2013\u2605\u2026", 3, 400, 0, (0, 0), (), {"vertical": True}),
    (3, 8, "Turned Signs", 12, 0, "\u201c\u2605", 3, 400, 0, (0, 0), (), {"vertical": True}),
    (24, 2, "Turned Signs", 9, 2700, "\u2013\u2605\u2605", 5, 400, 0, (0, 0), (), {"vertical": True}),
)


def _text(left, top, text, advances, *, orientation=None, options=0, after="", world=None):
    if world is not None:
        place = fixed.SetWorldTransform(*map(float, world), float(left), float(top))
        return [place, ext_text_w(None, 0, 0, text, mode=2, scales=(0.0, 0.0))]
    if orientation is not None:
        # Windows heeds an orientation of its own only in GM_ADVANCED.
        return [ext_text_w(None, left, top, text, advances=advances, mode=2, scales=(0.0, 0.0))]
    if after:
        move = [fixed.SetTextAlign(1), fixed.MoveToEx(left, top)]
        return [*move, ext_text_w(None, 0, 0, text), ext_text_w(None, 0, 0, after)]
    return [ext_text_w(None, left, top, text, options=options, advances=advances)]


def sheet(runs):
    records = [fixed.SetBkMode(2), fixed.SetTextAlign(0)]
    for number, (x, y, family, em, turn, text, quality, weight, italic, breaks, advances, *more) in enumerate(runs):
        row, column = divmod(number, PAGE // SIDE)
        left, top = SIDE * column, SIDE * row
        more = dict(*more)
        style = {"escapement": turn, "orientation": more.get("orientation", turn), "quality": quality}
        style |= {"weight": weight, "italic": italic, "vertical": more.pop("vertical", False)}
        count, whole = breaks
        records += [
            fixed.SaveDC(),
            fixed.IntersectClipRect(left, top, left + SIDE, top + SIDE),
            *_font(1, f"Pillow WMF {family}", -em, **style),
            fixed.SetBkColor(PAPER[(row + column) % 2]),
            fixed.SetTextJustification(whole, count),
            *_text(left + x, top + y, text, advances, **more),
            fixed.RestoreDC(-1),
            fixed.DeleteObject(1),
        ]
    return Metafile.build(records, frame=FRAME)


def emf_cases():
    whole = (PAGE // SIDE) ** 2
    for start in range(0, len(RUNS), whole):
        yield f"emf-sign-items-{start // whole + 1}", sheet(RUNS[start : start + whole])
    yield "emf-sign-kerning", sheet(KERNED)
    yield "emf-sign-breaks", sheet(BREAKS)
    yield "emf-sign-breaks-beside", sheet(BREAKS_BESIDE)
    yield "emf-text-sideways-paper", sheet(SIDEWAYS)
