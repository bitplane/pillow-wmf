"""Where the paper of bold ClearType text ends, how dark thin stems of slanted PostScript text are, and texts that
stand on a space or in mirrored vertical faces."""

import sign_item_cases

VERTICAL = {"vertical": True}
# Bold letters whose ink begins left of where they stand, so that it ends before the letter's width does. The place,
# family, height, turn, text, quality, weight and slant of each run, its breaks and advances.
BOLD = (
    (6, 9, "Kerned Signs", 8, 0, "\u2013", 5, 700, 0, (0, 0), ()),
    (6, 9, "Kerned Signs", 9, 0, "\u2013 \u2013", 5, 700, 0, (3, 7), ()),
    (6, 9, "Kerned Signs", 13, 0, "1\u2013", 5, 700, 0, (0, 0), ()),
    (6, 9, "Signs", 11, 0, "\u00b2", 5, 700, 0, (0, 0), ()),
    (6, 9, "Signs", 8, 0, "A1", 5, 700, 1, (0, 0), ()),
    (6, 9, "Samples", 13, 0, "S", 5, 700, 1, (0, 0), ()),
    (6, 9, "Samples", 9, 0, "QR", 5, 700, 1, (0, 0), ()),
    (6, 9, "Samples Moved", 15, 0, "T", 5, 700, 1, (0, 0), ()),
    (6, 9, "Hebrew", 10, 0, "AB", 5, 700, 0, (0, 0), ()),
    (6, 9, "Hebrew", 17, 0, "\u05d0", 5, 700, 1, (0, 0), ()),
    (6, 9, "Encoding", 7, 0, "B", 5, 700, 0, (0, 0), ()),
    (6, 9, "Encoding", 15, 0, "B", 5, 700, 1, (0, 0), ()),
    (6, 9, "Legacy", 12, 0, "AB", 5, 700, 1, (0, 0), ()),
    (6, 9, "Over", 9, 0, "A", 5, 700, 0, (0, 0), ()),
    (6, 9, "Over", 17, 0, "A", 5, 700, 1, (0, 0), ()),
    (6, 9, "Device Metrics", 9, 0, "B", 5, 700, 1, (0, 0), ()),
)
# At 10 pixels the standard stem of these fonts is half a pixel wide.
STEMS = (
    (6, 23, "Curved Over", 10, 550, "\uff0cA", 5, 400, 0, (0, 0), (), VERTICAL),
    (25, 23, "Inside Box", 10, 1100, "\uff0cA", 5, 700, 0, (0, 0), (), VERTICAL),
    (6, 23, "Large Box", 10, 750, "\uff0c\u4e00", 5, 400, 0, (0, 0), (), VERTICAL),
    (25, 7, "Vertical Outlines", 10, 2500, "\uff0cA", 5, 700, 0, (0, 0), (), VERTICAL),
    (25, 23, "Vertical Back", 10, 1550, "\uff0c\u4e00", 5, 400, 0, (0, 0), (), VERTICAL),
    (6, 7, "Vertical Listed", 10, 3350, "\uff0cA", 5, 400, 0, (0, 0), (), VERTICAL),
    (6, 7, "Vertical Low", 10, 3050, "\uff0c\u4e00", 5, 700, 0, (0, 0), (), VERTICAL),
    (25, 7, "Vertical Coded", 10, 1950, "\uff0cA", 5, 400, 0, (0, 0), (), VERTICAL),
)
# Marks on a space, soft hyphens that read from right to left, signs alone, and pages that mirror vertical faces.
RARE = (
    (4, 14, "Upright Mark Heights", 14, 300, " \u3099", 3, 400, 0, (0, 0), ()),
    (4, 14, "Upright Mark Shapes", 13, 300, " \u309a", 5, 400, 0, (0, 0), (), VERTICAL),
    (4, 14, "Upright Anchors", 15, 300, "\u4e00 \u3099", 3, 400, 0, (0, 0), (), VERTICAL),
    (4, 14, "Controls", 14, 300, " \u0301", 3, 400, 0, (0, 0), ()),
    (4, 8, "Hyphens", 12, 0, "\u05d0\u00ad\u05d0", 3, 400, 0, (0, 0), ()),
    (4, 8, "Hyphens Dash", 13, 0, "\u05d0\u00ad", 5, 400, 0, (0, 0), ()),
    (4, 14, "Controls", 11, 300, "\u00ad\u05d0", 5, 400, 0, (0, 0), ()),
    (4, 8, "Turned Signs", 11, 0, "\u2605", 5, 400, 0, (0, 0), (), VERTICAL),
    (4, 8, "Turned Signs", 14, 0, "\u2026", 3, 400, 0, (0, 0), (), VERTICAL),
    (4, 14, "Turned Signs", 15, 300, "\u201c", 5, 400, 0, (0, 0), (), VERTICAL),
    (26, 8, "Vertical", 14, 0, "\u4e00A", 5, 400, 0, (0, 0), (), VERTICAL | {"world": (-1, 0, 0, 1)}),
    (4, 24, "Vertical", 15, 0, "\u4e00A", 3, 400, 0, (0, 0), (), VERTICAL | {"world": (1, 0, 0, -1)}),
    (29, 17, "Vertical", 13, 300, "\u4e00\uff0c", 5, 400, 0, (0, 0), (), VERTICAL | {"world": (-1, 0, 0, 1)}),
    (26, 8, "Vertical Low", 13, 0, "\u4e00A", 5, 400, 0, (0, 0), (), VERTICAL | {"world": (-1, 0, 0, 1)}),
    (4, 14, "Vertical Low", 14, 300, "\u4e00A", 3, 400, 0, (0, 0), (), VERTICAL | {"world": (1, 0, 0, -1)}),
    (4, 8, "Turned Signs", 10, 0, "\u2013", 5, 700, 0, (0, 0), (), VERTICAL),
)


def emf_cases():
    yield "emf-text-bold-ends", sign_item_cases.sheet(BOLD)
    yield "emf-text-slanted-stems", sign_item_cases.sheet(STEMS)
    yield "emf-text-rare-places", sign_item_cases.sheet(RARE)
