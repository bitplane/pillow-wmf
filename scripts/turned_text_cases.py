"""Turned text: runs of glyph indexes, raster letters that both the page and their font turn, and text on mirrored and
sheared pages, in GM_COMPATIBLE under a world transform too. Then the paper of spaced, of smoothed and of upward runs,
and of a face that goes by whole pixels.

Programs record rotated labels as glyph indexes. The language pack leaves such runs alone, so without advances they
don't go by whole logical units as characters do. The windows are those on which the two ways differ.
"""

from dataclasses import replace
from itertools import product
from math import cos, radians, sin

from vertical_text_cases import (
    BASELINE,
    BOTTOM,
    CENTER,
    DOWN,
    LEFT,
    OUTLINE,
    OVER,
    RASTER,
    RIGHT,
    UP,
    UPDATE,
    VECTOR,
    Run,
    emf,
    wmf,
)

ETO_GLYPH_INDEX, DEVICE = 0x10, "Pillow WMF Device Metrics"
# A face that is placed by whole pixels (``FontFace.whole_advances``).
WHOLE = "Pillow WMF Accent Whole"
COMPATIBLE, ADVANCED = 1, 2
INDICES, WORDS = "\2\3\2\3", "\2\1\3"  # "ABAB" and "A B".
RULED, CROSSED = {"underline": 1}, {"strikeout": 1}
STEPS, RISES = (6, 3, 5, 4), (2, -3, 1, 2)


def turned(angle):
    """The world transform that turns text as an escapement of so many tenths of a degree does."""
    c, s = cos(radians(angle / 10)), sin(radians(angle / 10))
    return tuple(round(value, 6) + 0.0 for value in (c, -s, s, c))


def _axes(run):
    """Which way a run reads on the device, and which way is down in its letters."""
    angle, (across, down), (a, b, c, d) = radians(run.fields["escapement"] / 10), run.signs, run.world
    vectors = (cos(angle), -sin(angle)), (sin(angle), cos(angle))
    return tuple((across * (a * x + c * y), down * (b * x + d * y)) for x, y in vectors)


def _rows(runs, columns, left, top, width, height):
    """The runs in rows of so many, each in the middle of a cell of a width and a height."""
    for number, run in enumerate(runs):
        row, column = divmod(number, columns)
        side = {LEFT: 0.5, RIGHT: -0.5, CENTER: 0}[run.alignment & 6] * run.length
        rise = {0: 0.5, BOTTOM: -0.5, BASELINE: -0.35}[run.alignment & 24] * run.size
        (ax, ay), (dx, dy) = _axes(run)
        x, y = left + width * (column + 0.5), top + height * (row + 0.5)
        yield replace(run, at=(round(x - side * ax - rise * dx), round(y - side * ay - rise * dy)))


JUSTIFIED = {"text": WORDS, "justification": (1, 5), "length": 14}
MARKED = {"text": INDICES[:2], "length": 14}
# What runs up, down and against the reading direction have besides their letters, and the windows of their pages: in
# GM_COMPATIBLE, and in GM_ADVANCED, which stretches the letters too.
UPRIGHT = (
    ((90, 100), (70, 100), {"opaque": True}),
    ((110, 100), (100, 150), {"font": RULED, "alignment": RIGHT | BASELINE}),
    ((100, 110), (80, 100), {"font": CROSSED, "opaque": True, "alignment": CENTER | BASELINE}),
    ((110, 90), (60, 90), {"opaque": True, **JUSTIFIED}),
    ((150, 100), (90, 100), {"alignment": UPDATE | BASELINE, **MARKED}),
    ((150, 90), (90, 80), {"advances": STEPS, "opaque": True}),
    ((60, 90), (80, 110), {"advances": STEPS, "opaque": True, "alignment": RIGHT, "font": RULED}),
    ((90, 60), (90, 80), {"advances": STEPS, "rises": RISES, "opaque": True}),
    ((80, 100), (110, 150), {"alignment": UPDATE | RIGHT, **MARKED}),
    ((120, 90), (100, 150), {"font": RULED, "alignment": RIGHT | BASELINE, **JUSTIFIED}),
)
LEVEL = (
    ((90, 120), (90, 80), {"opaque": True}),
    ((90, 100), (80, 60), {"font": RULED, "alignment": RIGHT | BASELINE}),
    ((60, 80), (70, 60), {"font": CROSSED, "opaque": True, "alignment": CENTER | BASELINE}),
    ((60, 100), (60, 90), {"alignment": UPDATE | BASELINE, **MARKED}),
    ((90, 90), (110, 90), {"advances": STEPS, "rises": RISES, "opaque": True}),
    ((70, 90), (90, 90), {"font": RULED, "alignment": RIGHT | BASELINE, **JUSTIFIED, "length": 20}),
)
# By the font in either mode, and by the page.
WAYS = (COMPATIBLE, False), (ADVANCED, False), (ADVANCED, True)


def _turned(run, angle, by_page):
    return replace(run, turn=0, world=turned(angle)) if by_page else replace(run, turn=angle)


def _upright_indices(base):
    for mode, by_page in WAYS:
        for number, (*windows, style) in enumerate(UPRIGHT):
            yield _turned(replace(base, mode=mode, window=windows[mode - 1], **style), (UP, DOWN)[number % 2], by_page)


def _level_indices(base):
    for mode in (COMPATIBLE, ADVANCED):
        for *windows, style in LEVEL:
            yield replace(base, mode=mode, turn=OVER, window=windows[mode - 1], **style)
    base = replace(base, turn=0, mode=ADVANCED, opaque=True)
    yield replace(base, window=(60, 60), world=turned(OVER))
    yield replace(base, window=(100, 90), world=turned(OVER), alignment=RIGHT | BASELINE, font=RULED)
    # On pages that only mirror.
    yield replace(base, window=(80, 60), signs=(1, -1), alignment=BOTTOM)
    yield replace(base, window=(80, 80), signs=(-1, 1), alignment=RIGHT, font=RULED)
    yield replace(base, window=(80, 120), signs=(-1, -1))
    yield replace(base, window=(60, 90), signs=(-1, 1), mode=COMPATIBLE)


SLANTED = (
    (300, (80, 105), (100, 150), (90, 110), {"opaque": True}),
    (3300, (60, 60), (90, 120), (80, 90), {"font": RULED, "alignment": RIGHT | BASELINE}),
    (2000, (60, 90), (80, 90), (60, 90), {**MARKED, "alignment": UPDATE | BASELINE, "length": 12}),
    (300, (80, 140), (80, 120), (60, 90), {"text": WORDS, "justification": (1, 3), "length": 17}),
)


def _slanted_indices(base):
    base = replace(base, text=INDICES[:3], length=13)
    for way, (mode, by_page) in enumerate(WAYS):
        for angle, *windows, style in SLANTED:
            yield _turned(replace(base, mode=mode, window=windows[way], **style), angle, by_page)
    sheared = replace(base, opaque=True, mode=ADVANCED, turn=0, world=(1, 0, -0.4, 1))
    yield replace(sheared, window=(60, 80))
    yield replace(sheared, window=(110, 80), alignment=RIGHT)
    # Letters that lean another way than their line, and strokes.
    yield replace(base, opaque=True, mode=ADVANCED, turn=300, window=(80, 110), font={"orientation": 0})
    yield replace(base, opaque=True, turn=UP, window=(80, 100), family=VECTOR, length=12, size=7)


def _indices():
    base = Run(INDICES, options=ETO_GLYPH_INDEX, length=17)
    yield from _rows(_upright_indices(base), 10, 0, 0, 12.8, 21)
    yield from _rows(_level_indices(base), 6, 0, 63, 64 / 3, 11)
    yield from _rows(_slanted_indices(base), 8, 0, 96, 16, 16)


def _raster():
    """Raster letters that the page turns, and that their font turns once more."""
    base = Run("AB", turn=0, mode=ADVANCED, family=RASTER, window=(128, 128), size=11, length=14, opaque=True)
    for number, (page, angle) in enumerate(product((UP, OVER, DOWN), repeat=2)):
        run = replace(base, world=turned(page), font={"escapement": angle, "orientation": angle})
        yield replace(run, alignment=UPDATE | BASELINE, length=20)
        # Pages stretched one way ask for other letters by which way is taken for up.
        window = (128, 88) if number % 2 else (88, 128)
        yield replace(run, alignment=RIGHT, font=run.font | RULED, window=window, size=8)
        if number % 2:
            style = {"alignment": CENTER | BASELINE, "font": run.font | CROSSED}
        else:
            style = {"alignment": RIGHT | BOTTOM, "rises": (2, -3)}
        yield replace(run, advances=(7, 9), **style)
        yield replace(run, text="A B", options=ETO_GLYPH_INDEX, justification=(1, 3), window=(88, 88), size=8)


# A world transform and the signs of a viewport, which mirror a page.
MIRRORS = ((1, 0, 0, 1), (1, -1)), ((1, 0, 0, 1), (-1, 1)), ((1, 0, 0, 1), (-1, -1))
WORLD_MIRRORS = ((1, 0, 0, -1), (1, 1)), ((-1, 0, 0, 1), (1, 1)), ((-1, 0, 0, -1), (1, 1))


def _on_mirrors(base):
    for mode, pages in ((COMPATIBLE, MIRRORS), (ADVANCED, MIRRORS), (ADVANCED, WORLD_MIRRORS)):
        for world, signs in pages:
            yield replace(base, mode=mode, world=world, signs=signs)


def _heights():
    """Cells of heights for which the face's table (VDMX) asks another em than its proportions."""
    for height, width in ((20, 0), (23, 0)):
        font = {"height": height, "width": width}
        base = Run("B", turn=0, family=DEVICE, window=(128, 128), size=height, font=font, opaque=True, length=8)
        yield from _on_mirrors(base)
        yield replace(base, mode=ADVANCED, signs=(-1, 1), font=font | {"width": 13})


def _ties():
    """Letters that a mirrored page or their font stretches, with each edge in the middle of a pixel."""
    base = Run("AB", turn=0, size=15, length=10)
    # An em of 10 pixels across and 15 down, by the font and by the page, and of 10 both ways.
    yield from _on_mirrors(replace(base, window=(12800, 12800), font={"height": -1500, "width": 463}))
    stretched = replace(base, window=(9600, 6400), font={"height": -750})
    yield from tuple(_on_mirrors(stretched))[3:]
    yield from tuple(_on_mirrors(replace(base, window=(12800, 12800), size=10, font={"height": -1000})))[3:6]


# World transforms that shear, and the window, family's em, alignment and style of a run.
SHEARED = (
    ((1, 0, -0.4, 1), (128, 128), 10, LEFT, {}),
    ((1, 0, -0.4, 1), (128, 128), 8, RIGHT, {}),
    ((1, 0, 0.5, 1), (128, 128), 9, LEFT, {}),
    ((1, 0, 0.5, 1), (100, 128), 8, LEFT, {"font": RULED}),
    ((1, 0.3, 0, 1), (128, 128), 9, LEFT, {}),
    ((1, -0.5, 0, 1), (128, 128), 8, RIGHT, {}),
    ((1, -0.2, 0.5, 1), (128, 128), 9, LEFT, {}),
    ((1, -0.2, 0.5, 1), (128, 90), 8, CENTER | BASELINE, {}),
    ((1.5, 0, -0.6, 1), (128, 128), 7, LEFT, {}),
    ((1, 0, -0.4, 1), (128, 128), 9, LEFT, {"advances": (8, 7)}),
    ((1, 0, -0.4, 1), (128, 128), 8, LEFT, {"font": {"escapement": UP, "orientation": UP}}),
    ((-1, 0, 0.4, 1), (128, 128), 10, LEFT, {}),
)


def _sheared():
    """Strokes on sheared pages, which show how far the background of such a run reaches."""
    for world, window, size, alignment, style in SHEARED:
        run = Run("AB", turn=0, mode=ADVANCED, family=VECTOR, opaque=True, length=1.4 * size, size=size)
        yield replace(run, world=world, window=window, alignment=alignment, **style)


def _mirrored():
    yield from _rows(_heights(), 10, 0, 0, 12.8, 25)
    yield from _rows(_ties(), 9, 0, 50, 128 / 9, 18)
    yield from _rows(_sheared(), 6, 0, 86, 64 / 3, 21)


# What slanted runs with character extra have besides their letters.
SPACED_STYLES = (
    {"opaque": True},
    {"font": RULED, "alignment": RIGHT | BASELINE},
    {"opaque": True, "alignment": CENTER | BASELINE},
    {"alignment": UPDATE | BASELINE, "opaque": True},
    {"font": CROSSED, "alignment": RIGHT},
    {"text": "A B", "justification": (1, 3), "opaque": True},
    {"alignment": UPDATE | RIGHT},
)
# Their angles, their character extra, and the window and signs of their pages. The paper of most ends elsewhere if the
# letters go by whole logical units.
SPACED = (
    (300, 1, (100, 110), (-1, -1)),
    (3300, 2, (60, 90), (1, 1)),
    (2000, -1, (80, 80), (1, 1)),
    (1500, 3, (110, 120), (-1, 1)),
    (600, 2, (150, 60), (1, -1)),
    (2450, -2, (120, 80), (1, -1)),
    (300, 2, (110, 80), (-1, -1)),
    (3300, -1, (120, 150), (-1, -1)),
    (2000, 3, (100, 60), (1, 1)),
    (1500, 2, (110, 150), (1, -1)),
    (600, -2, (70, 150), (1, 1)),
    (2450, 1, (150, 150), (1, -1)),
    (300, -1, (70, 60), (1, -1)),
    (3300, 3, (150, 100), (1, 1)),
    (2000, 2, (80, 100), (-1, 1)),
    (1500, -2, (100, 120), (-1, 1)),
    (600, 1, (150, 100), (1, 1)),
    (2450, 2, (150, 80), (1, 1)),
    (300, 3, (110, 90), (-1, 1)),
    (3300, 2, (80, 120), (-1, -1)),
    (2000, -2, (150, 150), (1, 1)),
    (1500, 1, (90, 80), (-1, -1)),
    (600, 2, (100, 120), (1, 1)),
    (2450, -1, (150, 80), (1, 1)),
    (300, 2, (80, 110), (1, 1)),
    (3300, -2, (60, 80), (1, 1)),
    (2000, 1, (100, 150), (1, 1)),
    (1500, 2, (110, 90), (1, -1)),
    (600, -1, (80, 80), (1, 1)),
    (2450, 3, (150, 60), (-1, -1)),
    (300, -2, (80, 110), (-1, 1)),
    (3300, 1, (120, 100), (-1, -1)),
    (2000, 2, (60, 120), (1, 1)),
    (1500, -1, (80, 110), (1, 1)),
    (600, 3, (60, 60), (-1, -1)),
    (2450, 2, (150, 100), (-1, 1)),
)
# Upward characters on paper: their window and strokes, by turns in either mode.
UPWARD_ALIGNMENTS = LEFT, RIGHT | BASELINE, CENTER | BOTTOM, BASELINE
UPWARD = (
    ((120, 110), CROSSED),
    ((120, 150), {}),
    ((150, 80), RULED),
    ((60, 110), RULED),
    ((120, 80), {}),
    ((60, 100), CROSSED),
    ((150, 110), CROSSED),
    ((90, 100), RULED),
    ((120, 80), RULED),
    ((80, 90), {}),
    ((100, 100), CROSSED),
    ((150, 120), {}),
    ((70, 110), RULED),
    ((120, 100), {}),
    ((120, 120), CROSSED),
    ((100, 110), CROSSED),
    ((150, 150), {}),
    ((120, 60), CROSSED),
    ((150, 110), CROSSED),
    ((90, 100), CROSSED),
)


def _spaced():
    for number, (turn, extra, window, signs) in enumerate(SPACED):
        # A face that goes by whole pixels, and one that goes by logical units.
        whole = {"family": WHOLE, "text": "!!!", "size": 10} if number % 9 == 8 else {}
        base = {"text": "ABA", "size": 8, "length": 14 + 2 * extra} | SPACED_STYLES[number % 7] | whole
        yield Run(**base, turn=turn, extra=extra, window=window, signs=signs)


def _upward():
    for number, (window, font) in enumerate(UPWARD):
        text = ("ABA", "AB", "A B")[number % 3]
        base = Run(
            text, length=5 * len(text), window=window, font=font, opaque=True, mode=(COMPATIBLE, ADVANCED)[number % 2]
        )
        base = replace(base, alignment=UPWARD_ALIGNMENTS[number // 2 % 4])
        if number % 5 == 4:
            yield replace(base, family=WHOLE, text="!!!", size=10, length=15)
        else:
            yield replace(base, justification=(1, 3) if text == "A B" else (0, 0))


# What runs of a face that goes by whole pixels have besides their letters, by turns.
WHOLE_STYLES = (
    {},
    {"alignment": RIGHT | BASELINE, "font": RULED},
    {"alignment": CENTER | BOTTOM},
    {"alignment": BASELINE, "font": CROSSED},
    {"text": "! !", "justification": (1, 3)},
)
# The windows and signs of their pages: of runs downward, upside down and level, and slanted, with their angles, the
# last of which have letters that don't turn as far as the run.
WHOLE_STRAIGHT = (
    ((110, 100), (1, 1)),
    ((60, 140), (1, 1)),
    ((80, 140), (1, -1)),
    ((60, 150), (1, 1)),
    ((110, 60), (1, 1)),
    ((60, 100), (1, -1)),
    ((90, 140), (-1, -1)),
    ((80, 90), (-1, -1)),
    ((70, 100), (-1, -1)),
    ((70, 100), (1, 1)),
    ((60, 110), (-1, -1)),
    ((70, 100), (1, 1)),
    ((140, 60), (1, 1)),
    ((80, 150), (-1, -1)),
    ((60, 60), (1, -1)),
    ((60, 60), (1, -1)),
    ((60, 60), (1, -1)),
    ((70, 100), (1, 1)),
    ((60, 80), (-1, 1)),
    ((80, 80), (-1, 1)),
    ((110, 140), (1, -1)),
    ((90, 100), (1, 1)),
    ((90, 80), (1, -1)),
    ((60, 110), (1, 1)),
    ((110, 100), (1, 1)),
    ((110, 90), (1, 1)),
    ((110, 120), (-1, 1)),
    ((120, 110), (1, -1)),
)
WHOLE_SLANTED = (
    (3300, 3300, (60, 90)),
    (1500, 1500, (90, 90)),
    (3300, 3300, (70, 120)),
    (600, 600, (90, 90)),
    (2450, 2450, (60, 80)),
    (600, 600, (110, 110)),
    (300, 300, (80, 90)),
    (2000, 2000, (120, 120)),
    (2000, 2000, (60, 130)),
    (2000, 2000, (90, 90)),
    (3300, 2700, (80, 130)),
    (3300, 2700, (60, 140)),
    (2000, 2700, (80, 140)),
    (600, 2700, (60, 130)),
    (2000, 1200, (60, 120)),
    (300, 900, (110, 60)),
    (600, 1200, (70, 110)),
    (2450, 2700, (100, 130)),
)


def _whole(number, window, **fields):
    style = WHOLE_STYLES[number % 5]
    base = Run("!!!", family=WHOLE, size=10, length=15, window=window, opaque=True, mode=1 + number % 2)
    return replace(base, **fields | style | {"font": fields.get("font", {}) | style.get("font", {})})


def _whole_straight(turn, start, stop):
    for number, (window, signs) in enumerate(WHOLE_STRAIGHT[start:stop]):
        yield _whole(number, window, signs=signs, turn=turn)


def _whole_slanted():
    for number, (turn, orientation, window) in enumerate(WHOLE_SLANTED):
        # Only GM_ADVANCED has letters that turn otherwise than their run.
        apart = {"mode": ADVANCED, "font": {"orientation": orientation}} if turn != orientation else {}
        yield _whole(number, window, turn=turn, **apart)


def _whole_paper():
    yield from _rows(_whole_straight(DOWN, 0, 10), 10, 0, 0, 12.8, 64 / 3)
    yield from _rows((*_whole_straight(OVER, 10, 19), *_whole_straight(0, 19, 28)), 6, 0, 64 / 3, 64 / 3, 128 / 9)
    yield from _rows(_whole_slanted(), 6, 0, 64, 64 / 3, 64 / 3)


# What smoothed runs have besides their letters. Paired advances take the paper and the strokes from each letter.
PAIRED, GRAY, CLEARTYPE = {"advances": STEPS, "rises": RISES}, 4, 5
SMOOTHED_STYLES = (
    {"opaque": True, **PAIRED},
    {"font": RULED, "alignment": RIGHT | BASELINE, **PAIRED},
    {"opaque": True, "advances": STEPS, "alignment": RIGHT},
    {"opaque": True, "font": CROSSED | {"weight": 700}, "alignment": CENTER | BOTTOM, **PAIRED},
    {"opaque": True, "font": RULED | {"italic": 1}, "alignment": BASELINE, **PAIRED},
    {"opaque": True, "extra": 1, "alignment": CENTER | BASELINE},
)
# The windows of their pages, where paper and strokes that went by the outlines would end elsewhere.
SMOOTHED = (
    *((130, 100), (110, 150), (120, 100), (90, 150), (90, 110), (80, 60), (120, 60), (120, 80)),
    *((110, 80), (80, 60), (110, 70), (130, 140), (130, 140), (90, 70), (100, 130), (90, 120)),
    *((130, 100), (90, 80), (130, 90), (110, 130), (80, 150), (120, 130), (150, 60), (110, 120)),
    *((120, 140), (90, 100), (140, 140), (90, 140), (110, 120), (80, 80), (80, 140), (90, 110)),
    *((150, 80), (100, 110), (140, 100), (110, 70), (150, 90), (90, 140), (60, 100), (80, 110)),
    (110, 90),
)


def _smoothed():
    """Smoothed runs in either kind of face: upward and downward, upside down, and slanted."""
    turns = *(UP, DOWN, DOWN) * 7, *(OVER,) * 15, *(300, 2000, 300, 2000, 300)
    for number, turn in enumerate(turns):
        style = SMOOTHED_STYLES[number % 6]
        whole, quality = (number if turn % 900 else number // 6) % 2, (CLEARTYPE, GRAY)[(number + number // 12) % 2]
        if number // 12 == 1 and "font" in style and "opaque" in style:
            quality = 3
        text, family = ("A!iB", WHOLE) if whole else ("ABAB", OUTLINE)
        base = Run(text, family=family, length=20, turn=turn, window=SMOOTHED[number])
        yield replace(base, **style | {"font": {"quality": quality} | style.get("font", {})})


# The windows of stroke letters whose baseline moves a pixel if their point or their height is rounded first.
STROKED_WINDOWS = (
    *((90, 60), (110, 60), (80, 110), (110, 120), (50, 60), (60, 100), (140, 90), (70, 140)),
    *((60, 80), (60, 140), (70, 90), (140, 60), (100, 90), (130, 80), (80, 50), (150, 110)),
    *((70, 50), (120, 70), (50, 100), (140, 100), (110, 150), (140, 80), (60, 120), (150, 50)),
    *((150, 60), (110, 90), (130, 100), (150, 90), (50, 110), (130, 120), (80, 120), (140, 150)),
)


def _without(runs, *numbers):
    """The runs with nothing to see in the places of some."""
    return [Run(" ", turn=0) if number in numbers else run for number, run in enumerate(runs)]


def _smoothed_sheet():
    runs = tuple(_smoothed())
    yield from _rows(runs[:21], 7, 0, 0, 128 / 7, 22)
    yield from _rows(runs[21:36], 5, 0, 66, 25.6, 12)
    yield from _rows(runs[36:], 5, 0, 102, 25.6, 26)


# World transforms that stay when a program goes back to GM_COMPATIBLE, whose text they turn, shear, stretch or mirror.
LEFT_WORLDS = turned(300), (1, 0.2, -0.5, 1), turned(2700), (1.3, 0, 0, 0.8), (-1, 0, 0, 1)
LEFT_STYLES = (
    {"opaque": True, "font": RULED},
    {"opaque": True, "advances": STEPS, "alignment": RIGHT},
    {"font": RULED, "alignment": BASELINE, **PAIRED},
    {"alignment": UPDATE | BASELINE, "opaque": True},
    {"justification": (1, 4), "alignment": CENTER, "font": CROSSED},
    {"font": {"quality": CLEARTYPE}, "opaque": True, "alignment": CENTER | BOTTOM},
    {"font": {"escapement": 600, "orientation": 600, "underline": 1}, "alignment": RIGHT | BASELINE},
)
# The windows of their pages. Most tell apart text that goes by whole pixels and by logical units.
LEFT_WINDOWS = (
    *((60, 120), (90, 120), (150, 60), (130, 100), (120, 100), (140, 140), (130, 140), (80, 140)),
    *((130, 60), (120, 60), (110, 60), (150, 140), (80, 100), (80, 60), (110, 140), (80, 120)),
    *((60, 120), (60, 100), (120, 60), (110, 120), (70, 60), (130, 80), (130, 100), (110, 120)),
    *((120, 80), (110, 120), (120, 80), (120, 100), (110, 60), (110, 60)),
)


def _left():
    """GM_COMPATIBLE records under world transforms, in either kind of face."""
    for number, window in enumerate(LEFT_WINDOWS):
        whole, style = number % 2, LEFT_STYLES[number % 7]
        text, family = ("A!iB", WHOLE) if whole else ("ABAB", OUTLINE)
        if "justification" in style:
            text = "i A" if whole else "A B"
        yield replace(
            Run(text, turn=0, family=family, length=20, window=window), world=LEFT_WORLDS[number % 5], **style
        )


def _stroked():
    """Stroke letters, upright and upside down, that hang from points between pixels or stand on them."""
    for number, window in enumerate(STROKED_WINDOWS):
        row, column = divmod(number, 8)
        alignment = (0, BOTTOM)[(column + row // 2) % 2] | (LEFT, RIGHT, CENTER)[column % 3]
        turn, size = (0, OVER)[row % 2], 7 + column % 3
        yield Run("A", family=VECTOR, length=7, turn=turn, window=window, size=size, alignment=alignment)


def cases():
    yield "text-turned-smoothed", wmf(_smoothed_sheet())
    yield "vector-between-pixels", wmf(_rows(_stroked(), 8, 0, 0, 16, 32))
    yield "text-turned-spacing", wmf(_rows(_spaced(), 6, 0, 0, 64 / 3, 64 / 3))


def emf_cases():
    yield "emf-text-turned-indices", emf(_indices())
    yield "emf-text-raster-turned-twice", emf(_rows(_raster(), 6, 0, 0, 64 / 3, 64 / 3))
    yield "emf-text-mirrored-edges", emf(_mirrored())
    yield "emf-text-upward-paper", emf(_rows(_upward(), 10, 0, 0, 12.8, 64 / 3))
    yield "emf-text-whole-paper", emf(_whole_paper())
    yield "emf-text-left-worlds", emf(_rows(_without(_left(), 21), 6, 0, 0, 64 / 3, 25.6))
