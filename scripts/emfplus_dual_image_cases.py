"""Images whose GDI records have rules of their own, for probe-windows-emfplus-dual.py.

These come last, as they take files that the other cases left. What counts on
through a process is the pattern of transparent colours, so a rectangle in such
a colour before and after an image shows how far it has counted.
"""

import random
from math import gcd

from emfplus_dual_cases import ADJUSTMENTS, EFFECTS, OUTSIDE, PIXEL, TILT, case, corners, drawn, floats, picture, turn
from emfplus_dual_metafile_cases import (
    ALL_EFFECTS,
    BITMAPS,
    CLIPS,
    FEW,
    HALF_TURN,
    MIRRORED,
    QUARTER,
    SHAPES,
    SMALL_TURN,
    STEEP,
    UPRIGHT,
    WINDOWS,
    WORLDS,
    held,
    red_eyes,
    run,
    stretched,
)

# Adjustments that make every pixel a little transparent
HALF = (1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0.5, 0, 0, 0, 0, 0, 1)
ADJUSTMENTS["half"] = lambda gp, to: gp("SetImageAttributesColorMatrix", to, 0, 1, floats(HALF), None, 0)
EFFECTS.update(ALL_EFFECTS)


def veil(gp, g, x=2.0, color=0x800000FF):
    gp("FillRectangle", g, gp.solid(color), x, 2.0, 9.0, 9.0)


VEIL, LAST = (veil,), (veil, 14.0)


# Where a cut image starts: the columns and the rows of each case are two questions.


def spans(size, seed, count, whole_start=True, ends=(0,), sign=1):
    """Sources as (first, whole) with a length, that begin before an image and end around its last pixel."""
    rng, found = random.Random(seed), []
    while len(found) < count:
        before = rng.randint(1, 40)
        whole = before + size + rng.choice(ends)
        length = rng.randint(3, 100)
        if whole < 1 or (length * before % whole == 0) != whole_start:
            continue
        parts = whole // gcd(length, whole)
        if whole_start and parts & (parts - 1) == 0:
            continue
        found.append((float(-before), float(whole), float(sign * length)))
    return found


def cuts(seed, count, x=20.0, y=20.0, shift=0.0, **more):
    for (left, width, across), (top, height, down) in zip(
        spans(10, seed, count, **more), spans(12, seed + 1, count, **more), strict=True
    ):
        source = left + shift, top + shift, width, height
        yield {
            "at": stretched(source, (across, down), x if across > 0 else 110.0, y if down > 0 else 110.0),
            "source": source,
        }


AFTER_START = (3.0, 5.0, 12.0, 12.0), (1.0, 2.0, 9.0, 13.0), (2.0, 1.0, 13.0, 14.0), (7.0, 7.0, 11.0, 7.0)
case(
    "cut",
    *cuts(1, 40),
    *cuts(3, 25, ends=(-1, -2, -3, -5)),
    *cuts(5, 25, ends=(1, 2, 4, 9)),
    *cuts(7, 20, whole_start=False),
    *cuts(9, 20, sign=-1),
    *cuts(11, 10, sign=-1, ends=(1, 3)),
    # Other places, and places and sources between the pixels
    *cuts(1, 10, 0.0, 0.0),
    *cuts(1, 10, 33.0, 7.0),
    *cuts(1, 10, 20.25, 20.75),
    *cuts(1, 10, 20.5, 20.5),
    *(variant for shift in (0.25, 0.5, 0.75) for variant in cuts(1, 8, shift=shift)),
    # That begin on the image and end on or behind its last pixel
    *({"at": stretched(source, size), "source": source} for source in AFTER_START for size in ((40, 50), (33, 77))),
    # The other ways to the same records
    *({**variant, "glass": True} for variant in cuts(1, 6)),
    *({**variant, "effect": "contrast"} for variant in cuts(1, 6)),
    *({**variant, "adjust": "gray"} for variant in cuts(1, 6)),
    *({**variant, "wrap": wrap} for wrap in (0, 4) for variant in cuts(1, 6)),
    *({**variant, "before": [("SetInterpolationMode", mode)]} for mode in (5, 7) for variant in cuts(1, 4)),
    *({**variant, "before": [("SetPixelOffsetMode", mode)]} for mode in (2, 4) for variant in cuts(1, 4)),
)(drawn)


# Images that are transparent all over


def tinted(gp, alphas, kind="varied"):
    """Any pixel (x, y) in a colour of its own, or all in one, with the alphas by turns."""
    return gp.bitmap(
        10,
        12,
        lambda x, y: (
            alphas[(x + y) % len(alphas)] << 24 | (0x3C78B4 if kind == "same" else 20 * x << 16 | 20 * y << 8 | 64)
        ),
    )


def even(
    gp,
    g,
    alphas=((100,),),
    kind="varied",
    at=(1, 0, 0, 1),
    place=(12.0, 14.0),
    source=(0.0, 0.0, 10.0, 12.0),
    before=(),
    clip=(),
    wrap=None,
    adjust=None,
    times=1,
):
    """An image for each entry of ``alphas``, side by side, between two shapes."""
    run(gp, g, [VEIL, *before, *clip])
    attributes = gp.make("CreateImageAttributes") if adjust or wrap is not None else None
    if wrap is not None:
        gp("SetImageAttributesWrapMode", attributes, wrap, 0xFF00FF00, 0)
    if adjust:
        ADJUSTMENTS[adjust](gp, attributes)
    for number, values in enumerate(alphas):
        image = tinted(gp, values, kind)
        points = floats(corners((*at, place[0] + number % 8 * 14, place[1] + number // 8 * 14), *source[2:]))
        for _ in range(times):
            gp("DrawImagePointsRect", g, image, points, 3, *source, PIXEL, attributes, None, None)
    run(gp, g, [("ResetClip",), LAST])


NEARLY = (
    *((18, 19), (18, 21), (21, 22), (22, 25), (17, 18), (18, 22), (18, 20), (19, 21)),
    *((100, 101), (101, 102), (102, 105), (125, 126), (126, 129), (127, 128), (129, 130), (100, 104)),
    *((250, 251), (252, 253), (253, 254), (253, 255), (254, 255), (250, 253), (249, 250), (246, 249)),
    *((0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3), (3, 4), (3, 5)),
    *((0, 5), (1, 5), (2, 5), (5, 6), (4, 5), (2, 6), (0, 100), (1, 100)),
    *((0, 255), (1, 255), (2, 255), (3, 255), (100, 255), (127, 255), (128, 255), (0, 127)),
    *((18, 19, 20, 21), (18, 19, 20, 21, 22), (100, 100, 100, 103), (100, 101, 102, 103), (0, 0, 0, 4), (0, 0, 0, 1)),
)
WAYS = (
    *((2, 0, 0, 2), (3, 0, 0, 1.5), (0.5, 0, 0, 0.5), (0.7, 0, 0, 1.3), (-1, 0, 0, 1), (1, 0, 0, -1), (-1, 0, 0, -1)),
    *((-2, 0, 0, 2), (2, 0, 0, -2), (-2, 0, 0, -2), (0, 1, -1, 0), (0, -1, 1, 0), (0, 2, 2, 0)),
    *(turn(20)[:4], turn(20, 1.0)[:4], (1, 0.5, 0, 1), (2, 0, 1, 2)),
)
SOURCES = (
    *((2.0, 3.0, 5.0, 6.0), (0.5, 0.5, 5.0, 6.0), (-3.0, -4.0, 16.0, 20.0), (-3.0, -4.0, 9.0, 9.0)),
    *((5.0, 6.0, 12.0, 12.0), (3.0, 0.0, 1.0, 12.0), (20.0, 20.0, 5.0, 5.0)),
)
case(
    "even",
    *({"alphas": [(alpha,) for alpha in range(first, min(first + 16, 256))]} for first in range(0, 256, 16)),
    *({"alphas": NEARLY[first : first + 8]} for first in range(0, len(NEARLY), 8)),
    *({"alphas": ((alpha,),), "kind": "same"} for alpha in (1, 3, 5, 100, 253)),
    *({"alphas": ((3,), (100,)), "at": at, "place": (45.0, 45.0)} for at in WAYS),
    *({"alphas": ((100,),), "at": at, "place": (45.0, 45.0), "kind": "same"} for at in WAYS[:7]),
    *({"source": source, "at": at} for source in SOURCES for at in ((1, 0, 0, 1), (2, 0, 0, 2))),
    *({"at": (2, 0, 0, 2), "clip": clip} for clip in CLIPS.values()),
    *({"clip": CLIPS[clip]} for clip in ("inside", "misses", "two", "ellipse", "corner", "hole-only")),
    *({"at": turn(20)[:4], "place": (45.0, 45.0), "clip": CLIPS[clip]} for clip in ("inside", "two", "ellipse")),
    *({"before": world, "at": at} for world in WORLDS for at in ((1, 0, 0, 1), (2, 0, 0, 2))),
    *({"wrap": wrap, "source": OUTSIDE, "at": at} for wrap in range(5) for at in ((1, 0, 0, 1), (2, 0, 0, 2))),
    *({"adjust": name, "at": at} for name in ADJUSTMENTS for at in ((1, 0, 0, 1), (2, 0, 0, 2))),
    *({"alphas": ((255,),), "adjust": "half", "at": at} for at in WAYS[:2]),
    *(
        {"alphas": ((255,), (100, 200)), "adjust": "half", "at": at, "place": (45.0, 45.0)}
        for at in ((1, 0, 0, 1), TILT[:4])
    ),
    *({"times": 3, "at": at} for at in ((1, 0, 0, 1), (2, 0, 0, 2))),
    *({"place": place} for place in ((12.4, 14.3), (12.5, 14.5), (-4.0, -5.0), (123.0, 122.0), (200.0, 14.0))),
)(even)


# Mirrored at their own size


def facing(gp, g, kind="many", at=(1, 0, 0, 1), place=(60.0, 60.0), source=(0.0, 0.0, 16.0, 16.0), before=(), times=1):
    run(gp, g, [VEIL, *before])
    points = floats(corners((*at, *place), *source[2:]))
    image = picture(gp, kind)
    for _ in range(times):
        gp("DrawImagePointsRect", g, image, points, 3, *source, PIXEL, None, None, None)
    run(gp, g, [("ResetClip",), LAST])


FACES = (-1, 0, 0, 1), (1, 0, 0, -1), (-1, 0, 0, -1), (0, 1, 1, 0), (0, 1, -1, 0), (0, -1, 1, 0), (0, -1, -1, 0)
CROSSED = [("SetClipRect", 50.0, 50.0, 30.0, 14.0, 0)]
case(
    "facing",
    *({"kind": kind, "at": at} for kind in ("many", "glass", "holes") for at in FACES),
    *({"kind": kind, "at": at} for kind in ("8", "24", "565", "1", "32", "pargb") for at in FACES[:3]),
    *(
        {"kind": kind, "at": at, "source": source}
        for kind in ("many", "glass")
        for at in FACES[:3]
        for source in ((3.0, 5.0, 9.0, 7.0), (-3.0, -5.0, 14.0, 13.0), (4.0, 6.0, 16.0, 16.0), (-3.0, -5.0, 24.0, 25.0))
    ),
    *({"kind": kind, "at": at, "before": CROSSED} for kind in ("many", "glass") for at in FACES[:3]),
    *({"kind": kind, "at": at, "before": CLIPS["two"]} for kind in ("many", "glass") for at in FACES[:3]),
    *({"kind": kind, "at": at, "place": (60.4, 60.7)} for kind in ("many", "glass") for at in FACES[:3]),
    *({"kind": kind, "at": at, "place": (60.5, 60.5)} for kind in ("many", "glass") for at in FACES[:3]),
    *({"kind": "glass", "at": at, "times": 2} for at in FACES[:3]),
    *({"kind": "many", "at": at, "before": [("SetInterpolationMode", mode)]} for mode in (5, 7) for at in FACES[:3]),
    *({"kind": "many", "at": at, "before": [("SetCompositingMode", 1)]} for at in FACES[:3]),
    *({"kind": "glass", "at": at, "before": [("SetCompositingMode", 1)]} for at in FACES[:3]),
)(facing)


# Red eyes, and effects with other changes


def eyes(gp, kind):
    """A picture of two red discs on skin, opaque or with an alpha that falls to the right."""

    def pixel(x, y):
        near = min((x - 4) ** 2 + (y - 5) ** 2, (x - 11) ** 2 + (y - 9) ** 2)
        color = (230 - 4 * near) << 16 | 40 + 3 * y << 8 | 30 + x if near < 10 else 0xC8A08C - 0x10101 * x
        return ((255 - 15 * x) if kind == "glass" else 255) << 24 | color

    return gp.bitmap(16, 16, pixel)


def corrected(gp, g, areas, kind="opaque", at=(2.0, 0.0, 0.0, 2.0, 12.0, 14.0), source=(0.0, 0.0, 16.0, 16.0)):
    matrix, box = gp.matrix(*at), floats(source)
    identifier = ALL_EFFECTS["red-eye"][0]
    gp("DrawImageFX", g, eyes(gp, kind), box, matrix, gp.effect(identifier, red_eyes(*areas)), None, PIXEL)


BOTH = (0, 0, 16, 16)
case(
    "eyes",
    *(
        {"areas": areas}
        for areas in (
            [BOTH],
            [(1, 2, 8, 9)],
            [(1, 2, 8, 9), (8, 6, 15, 13)],
            [(1, 2, 8, 9), (1, 2, 8, 9)],
            [(3, 4, 6, 7)],
            [(-5, -5, 8, 9)],
            [(8, 6, 40, 40)],
            [(20, 20, 30, 30)],
            [(8, 9, 1, 2)],
            [(4, 4, 4, 4)],
            [(4, 4, 5, 5)],
            [(1, 2, 8, 9), (20, 20, 30, 30)],
            [],
        )
    ),
    *({"areas": [BOTH], "kind": "glass", "at": at} for at in ((1, 0, 0, 1, 12, 14), (2, 0, 0, 2, 12, 14), TILT)),
    *({"areas": [BOTH], "at": at} for at in ((1, 0, 0, 1, 12, 14), (-1, 0, 0, 1, 50, 14), TILT)),
    *(
        {"areas": [(1, 2, 8, 9), (8, 6, 15, 13)], "source": source}
        for source in ((2.0, 3.0, 12.0, 12.0), (1.5, 2.5, 9.0, 9.0), (-4.0, -5.0, 24.0, 25.0))
    ),
)(corrected)


def adjusted(gp, g, before=(), **more):
    run(gp, g, [VEIL, *before])
    drawn(gp, g, **more)
    run(gp, g, [LAST])


DOUBLE = 2, 0, 0, 2, 20, 20
case(
    "adjusted",
    *({"effect": effect, "adjust": adjust, "at": DOUBLE} for effect in ALL_EFFECTS for adjust in ADJUSTMENTS),
    *(
        {"effect": effect, "adjust": adjust, "glass": True}
        for effect in ("contrast", "blur-grown", "tint")
        for adjust in ADJUSTMENTS
    ),
    *({"effect": "contrast", "adjust": adjust, "at": TILT} for adjust in ADJUSTMENTS),
    *({"effect": "contrast", "adjust": adjust, "at": DOUBLE, "times": 2} for adjust in ADJUSTMENTS),
    *({"effect": "contrast", "adjust": adjust, "source": (2.0, 3.0, 5.0, 4.0)} for adjust in ADJUSTMENTS),
    *(
        {"effect": effect, "adjust": adjust, "wrap": wrap, "source": OUTSIDE}
        for effect in ("contrast", "blur-grown")
        for adjust in ("gray", "key")
        for wrap in (0, 4)
    ),
)(adjusted)

# Transparent colours in a metafile, with shapes around it, and metafiles that are turned or changed
VEILED = {"before": [VEIL], "after": [LAST]}
PALE = (
    "solid-800000ff-rectangle",
    "solid-800000ff-turned",
    "solid-800000ff-ellipse",
    "levels",
    "shifts-2",
    "glass-pen-0",
)
IN_PLAIN = "emf-alphablend-unit", SHAPES, WINDOWS
TILTED = "text-0-only", "glyphs-0-only", "emf-text-records-unit", "emfplus-get-dc-text", "emfplus-text-matrices"
GRADIENTS = "brush-linear-ellipse-only", "brush-linear-slanted-rectangle-only", "brush-radial-ellipse-only"
case(
    "veiled",
    *({"name": f"{name}-{kind}", **VEILED} for name in PALE for kind in ("only", "dual")),
    *({"name": f"{name}-only", "times": 2, **VEILED} for name in PALE),
    *({"name": name, **VEILED} for name in IN_PLAIN),
    *({"name": f"even-{number}-only", **VEILED} for number in (6, 24, 31, 32)),
    *({"name": f"facing-{number}-only", **VEILED} for number in (7, 8, 9, 14)),
    *({"name": f"effect-{number}-only", **VEILED} for number in (26, 30, 55, 63, 71)),
    *({"name": f"levels-{kind}", "at": at, **VEILED} for kind in ("only", "dual") for at in (*MIRRORED, SMALL_TURN)),
    *({"name": f"even-{number}-only", "at": at} for number in (6, 31) for at in (*MIRRORED, QUARTER, SMALL_TURN)),
    *({"name": "levels-only", "before": [VEIL, *CLIPS[clip]]} for clip in ("inside", "two", "ellipse", "misses")),
    *({"name": "levels-only", "adjust": adjust, **VEILED} for adjust in ADJUSTMENTS),
    *({"name": "levels-only", "effect": "contrast", "at": at, **VEILED} for at in (UPRIGHT, SMALL_TURN)),
    # Turned and mirrored
    *({"name": name, "at": at} for name in TILTED for at in (*MIRRORED, QUARTER, SMALL_TURN)),
    *({"name": name, "at": at} for name in GRADIENTS for at in (*MIRRORED, QUARTER, *STEEP, SMALL_TURN)),
    *({"name": name, "at": HALF_TURN, "before": CLIPS[clip]} for name in FEW for clip in ("encloses", "inside", "two")),
    *({"name": name, "at": at, "source": (20.0, 10.0, 50.0, 60.0)} for name in FEW for at in (*MIRRORED, QUARTER)),
    *({"name": name, "at": (-1.0, 0.0, 0.0, 1.0, 128.0, 0.0)} for name in FEW),
    *({"name": name, "effect": "red-eye", "at": at} for name in (SHAPES, BITMAPS) for at in (UPRIGHT, SMALL_TURN)),
    *({"name": name, "effect": "contrast", "adjust": "gray"} for name in FEW),
    *({"name": name, "adjust": "half", "at": at} for name in FEW for at in (UPRIGHT, SMALL_TURN)),
)(held)
