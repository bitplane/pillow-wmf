"""Where the paper of bold ClearType text ends, how dark thin stems of slanted PostScript text are, and texts that
stand on a space or in mirrored vertical faces, or lie on their side."""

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
    (6, 7, "Vertical Listed", 10, 3350, "\uff0cA", 5, 400, 0, (0, 0), (), VERTICAL),
    (6, 7, "Vertical Low", 10, 3050, "\uff0c\u4e00", 5, 700, 0, (0, 0), (), VERTICAL),
    (25, 7, "Vertical Coded", 10, 1950, "\uff0cA", 5, 400, 0, (0, 0), (), VERTICAL),
)
# Marks on a space, soft hyphens that read from right to left, signs alone, and pages that mirror vertical faces.
RARE = (
    (4, 14, "Upright Anchors", 15, 300, "\u4e00 \u3099", 3, 400, 0, (0, 0), (), VERTICAL),
    (4, 8, "Hyphens Dash", 13, 0, "\u05d0\u00ad", 5, 400, 0, (0, 0), ()),
    (4, 14, "Controls", 11, 300, "\u00ad\u05d0", 5, 400, 0, (0, 0), ()),
    (4, 8, "Turned Signs", 11, 0, "\u2605", 5, 400, 0, (0, 0), (), VERTICAL),
    (4, 8, "Turned Signs", 14, 0, "\u2026", 3, 400, 0, (0, 0), (), VERTICAL),
    (4, 14, "Turned Signs", 15, 300, "\u201c", 5, 400, 0, (0, 0), (), VERTICAL),
    (4, 24, "Vertical", 15, 0, "\u4e00A", 3, 400, 0, (0, 0), (), VERTICAL | {"world": (1, 0, 0, -1)}),
    (29, 17, "Vertical", 13, 300, "\u4e00\uff0c", 5, 400, 0, (0, 0), (), VERTICAL | {"world": (-1, 0, 0, 1)}),
    (26, 8, "Vertical Low", 13, 0, "\u4e00A", 5, 400, 0, (0, 0), (), VERTICAL | {"world": (-1, 0, 0, 1)}),
    (4, 14, "Vertical Low", 14, 300, "\u4e00A", 3, 400, 0, (0, 0), (), VERTICAL | {"world": (1, 0, 0, -1)}),
)
# Letters on their side whose ink starts in the left or the right half of a pixel, as they stand and mirrored.
SIDEWAYS = (
    *((6, 5, "Turned Signs", em, 0, "\u2013", 5, 700, 0, (0, 0), (), VERTICAL) for em in (7, 8, 9, 12, 13, 16, 17, 18)),
    *((6, 5, "Turned Signs", em, 0, "\u2013", 5, 400, 0, (0, 0), (), VERTICAL) for em in (19, 20, 21, 22)),
    *(
        (29, 5, "Vertical", em, 0, "\u4e00A", 5, 400, 0, (0, 0), (), VERTICAL | {"world": (-1, 0, 0, 1)})
        for em in (10, 11, 12, 16)
    ),
)
# Accents on a space, whose ink ends before it does.
MARKS = (
    *(
        (4, 12, "Upright Mark Heights", em, 300, " \u3099", 3, 400, 0, (0, 0), ())
        for em in (10, 11, 12, 13, 15, 16, 17, 18)
    ),
    *((4, 12, "Controls", em, 300, " \u0301", 3, 400, 0, (0, 0), ()) for em in (10, 12, 13, 15, 16, 17, 18, 19)),
)
# Soft hyphens between Hebrew letters, and a comma that stands nearly upside down.
HYPHENS = (
    *((3, 6, "Hyphens", em, 0, "\u05d0\u00ad\u05d0", 3, 400, 0, (0, 0), ()) for em in (8, 9, 10, 11, 13, 14)),
    *((4, 6, "Hyphens Dash", em, 0, "\u05d0\u00ad\u05d0", 5, 400, 0, (0, 0), ()) for em in (8, 10)),
    *(
        (26, 24, "Vertical Back", em, 1550, "\uff0c", 5, 400, 0, (0, 0), (), VERTICAL)
        for em in (8, 9, 11, 12, 13, 14, 15, 16)
    ),
)
# Given advances that lay letters elsewhere than their widths do, with ink that starts before the letter.
ADVANCES = (
    (16, 12, "Device Metrics", 15, 750, "AB", 3, 400, 1, (0, 0), (0, -3)),
    (16, 18, "Samples", 16, 3300, "ST", 3, 400, 0, (0, 0), (-1, -3)),
    (12, 12, "Device Metrics", 14, 750, "AB", 3, 700, 1, (0, 0), (0, 7)),
    (16, 12, "Samples", 15, 1950, "ST", 4, 400, 0, (0, 0), (-1, -3)),
    (12, 16, "Legacy", 12, 1950, "ABA", 3, 400, 1, (0, 0), (0, 3, 1)),
    (16, 16, "Encoding", 16, 450, "AB", 3, 400, 1, (0, 0), (-1, 16)),
    (12, 18, "Samples Moved", 12, 2100, "QR", 3, 400, 0, (0, 0), (-3, -3)),
    (16, 12, "Signs", 14, 450, "1\u2013", 3, 700, 1, (0, 0), (-1, 2)),
    (16, 16, "Samples", 10, 750, "QR", 3, 400, 0, (0, 0), (1, -3)),
    (16, 12, "Samples", 9, 150, "QR", 3, 400, 0, (0, 0), (9, -1)),
    (12, 16, "Signs", 15, 150, "1\u2013", 3, 400, 1, (0, 0), (-1, 18)),
    (16, 18, "Samples Moved", 9, 3300, "QR", 4, 400, 0, (0, 0), (4, -3)),
    (14, 12, "Encoding", 13, 300, "ABA", 3, 700, 1, (0, 0), (0, -1, 6)),
    (14, 16, "Encoding", 15, 300, "AB", 3, 400, 1, (0, 0), (1, 1)),
    (16, 12, "Samples Moved", 17, 1950, "ST", 3, 400, 0, (0, 0), (-1, 1)),
    (14, 12, "Samples Moved", 14, 1500, "ABA", 4, 400, 1, (0, 0), (0, -3, -3)),
)
# Glyphs on their side whose top is close to half a pixel, and two parts of a turned PostScript text.
TOPS = (
    *(
        (16, 16, "Turned Signs", 10, turn, "\u2013", quality, weight, 0, (0, 0), (), VERTICAL)
        for weight in (400, 700)
        for quality in (3, 5)
        for turn in (900, 1800, 2700)
    ),
    *(
        (16, 16, "Vertical Back", 10, turn, "\uff0c\u4e00", 5, 400, 0, (0, 0), (), VERTICAL)
        for turn in (250, 1150, 1550, 2450)
    ),
)
# Accents on a turned space whose width is part of a unit over a whole one.
TURNED_SPACES = tuple(
    (4, 14, f"Upright Mark {name}", em, 300, f" {mark}", quality, 400, 0, (0, 0), (), style)
    for name, mark, quality, style, sizes in (
        ("Shapes", "\u309a", 5, VERTICAL, (9, 13, 16)),
        ("Shapes", "\u309a", 3, VERTICAL, (12, 19, 22)),
        ("Heights", "\u3099", 3, VERTICAL, (9, 13, 16)),
        ("Heights", "\u3099", 5, VERTICAL, (12, 19, 22)),
        ("Heights", "\u3099", 5, {}, (9, 12, 13, 16)),
    )
    for em in sizes
)


def emf_cases():
    yield "emf-text-bold-ends", sign_item_cases.sheet(BOLD)
    yield "emf-text-slanted-stems", sign_item_cases.sheet(STEMS)
    yield "emf-text-rare-places", sign_item_cases.sheet(RARE)
    yield "emf-text-sideways-starts", sign_item_cases.sheet(SIDEWAYS)
    yield "emf-text-marks-on-spaces", sign_item_cases.sheet(MARKS)
    yield "emf-text-soft-hyphens", sign_item_cases.sheet(HYPHENS)
    yield "emf-text-ink-before-advances", sign_item_cases.sheet(ADVANCES)
    yield "emf-text-half-tops", sign_item_cases.sheet(TOPS)
    yield "emf-text-turned-spaces", sign_item_cases.sheet(TURNED_SPACES)
