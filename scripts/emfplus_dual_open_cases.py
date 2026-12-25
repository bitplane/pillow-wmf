"""What the other cases leave open, for probe-windows-emfplus-dual.py.

Playback that fails, clips around metafiles in metafiles, fonts after a
restore, bands of bitmaps with more lines than there are, and inset pens with
dashes. A file with a number and ``-only`` is one that the cases before it left.
"""

import struct

from emfplus_dual_cases import BEND, BLACK, BLUE, GLASS, PIXEL, POINT, case, corners, floats, styled
from emfplus_dual_metafile_cases import (
    CLIPS,
    MADE,
    SHAPES,
    SIMPLE,
    SMALL_TURN,
    UPRIGHT,
    WHOLE,
    changed_emf,
    held,
    path_of,
    rect_clip,
    run,
    stretched,
)

# Texts, with a letter for each step


def font_of(gp, size=12.0):
    return gp.make("CreateFont", gp.make("CreateFontFamilyFromName", "Liberation Sans", None), size, 0, PIXEL)


def write(gp, g, steps, top=2.0):
    """T and U write in two fonts, N in a new one like that of T. S and R save and restore, C and E do so in a container."""
    fonts, saved = {"T": font_of(gp), "U": font_of(gp, 17.0)}, []
    for step in steps:
        if step in "TUN":
            font = fonts.get(step) or font_of(gp)
            gp("DrawString", g, step, -1, font, floats((8.0, top, 0.0, 0.0)), None, gp.solid(BLACK))
            top += 14.0
        elif step in "SC":
            saved.append(gp.number("SaveGraphics" if step == "S" else "BeginContainer2", g))
        else:
            if step == "F":  # To the first of them
                del saved[1:]
            gp("EndContainer" if step == "E" else "RestoreGraphics", g, saved.pop())


STEPS = (
    *("TT", "TSTRT", "TSRT", "STRT", "TSTRTT", "TSSTRTRT", "TSURT", "TSUTRT", "TSURUT", "TSNRN", "TNSNRT"),
    *("TCTET", "TCET", "TCUET", "TSTSTFT", "TSTRSTRT", "UTSTRUT"),
)
WRITTEN = [f"fonts-{number}-only" for number in range(len(STEPS))]
case("fonts", *({"steps": steps} for steps in STEPS))(write)
case(
    "fonts-image",
    *({"name": name} for name in WRITTEN),
    *({"name": name, "times": 2} for name in WRITTEN[:4]),
    *({"name": name, "before": [(write, "T")], "after": [(write, "T", 100.0)]} for name in WRITTEN[:7]),
    *({"name": name, "before": [(write, "TS")], "after": [(write, "T", 100.0)]} for name in WRITTEN[:3]),
)(held)


# Playback that fails


def failing(gp, g, name, at=UPRIGHT, before=(), after=(), times=1):
    """Draw a metafile whose playback may fail, and go on with other drawings."""
    run(gp, g, before)
    image = gp.make("LoadImageFromFile", str(path_of(name)))
    points = floats(corners(at, *WHOLE[2:]))
    for _ in range(times):
        status = gp.attempt("DrawImagePointsRect", g, image, points, 3, *WHOLE, PIXEL, None, None, None)
        print(f"  {name}: {status}", flush=True)
    run(gp, g, after)
    gp("DisposeImage", image)


def box(gp, g, x=90.0, y=90.0, color=BLUE):
    gp("FillRectangle", g, gp.solid(color), x, y, 20.0, 12.0)


def line(gp, g, width=1.0):
    gp("DrawLines", g, styled(gp, BLACK, width), floats(BEND), 3)


def saved(gp, g, *calls):
    state = gp.number("SaveGraphics", g)
    run(gp, g, calls)
    gp("RestoreGraphics", g, state)


def good(gp, g, name=SIMPLE):
    held(gp, g, f"{name}-only" if "-ellipse" in name and not name.endswith("-only") else name)


DAMAGED = (
    "emf-state-color-match-unit",
    "damaged-dib-records",
    "dib-malformed-dib_stretch_blt-srcinvert",
    "dib-malformed-dib_stretch_blt",
    "emfplus-wmf-damaged-dibs",
)
OTHERS = [(box,), (line,), (line, 5.0), (write, "T", 60.0), rect_clip(60.0, 60.0, 50.0, 50.0), (box,)]
case(
    "failed",
    *({"name": name, "after": OTHERS} for name in DAMAGED),
    *({"name": name, "after": [(box,)]} for name in DAMAGED),
    *({"name": name, "after": [(good,), (box,)]} for name in DAMAGED),
    *({"name": name, "after": [(good, SHAPES), (box,)]} for name in DAMAGED),
    *({"name": name, "times": 2, "after": [(box,)]} for name in DAMAGED),
    *({"name": name, "before": CLIPS["inside"], "after": [(box,), ("ResetClip",), (box,)]} for name in DAMAGED),
    *({"name": name, "before": CLIPS["ellipse"], "after": [(box, 30.0, 30.0)]} for name in DAMAGED),
    *({"name": name, "before": [(box,), (write, "T")], "after": [(write, "T", 60.0), (box,)]} for name in DAMAGED),
    *({"name": name, "at": SMALL_TURN, "after": [(box,), (box, 60.0, 60.0, GLASS)]} for name in DAMAGED),
    *({"name": name, "after": [("ScaleWorldTransform", 0.5, 0.5, 0), (box,)]} for name in DAMAGED[:2]),
    *({"name": name, "after": [("SetPageUnit", POINT), (box, 60.0, 60.0)]} for name in DAMAGED[:2]),
    *({"name": name, "after": [("GraphicsClear", 0xFFFFFF00), (box,)]} for name in DAMAGED[:2]),
    *({"name": name, "after": []} for name in DAMAGED[:2]),
)(failing)
case("saved-failure", *({"name": name} for name in DAMAGED))(
    lambda gp, g, name: run(gp, g, [(saved, (failing, name), (box, 30.0, 30.0)), (box,)])
)
# A metafile that holds one that fails
case(
    "failed-inside",
    *({"name": f"failed-{number}-only", "after": [(box,)]} for number in (*range(5), *range(10, 15))),
)(failing)


# Clips around a metafile in a metafile

HOLDERS = (
    *("fraction", "inside", "ellipse", "two"),
    *([rect_clip(21.0, 23.0, 31.0, 27.0)], [rect_clip(20.5, 20.5, 30.0, 30.0)], [rect_clip(19.25, 24.75, 40.5, 33.5)]),
)
HELD = [
    {"name": name, "at": at, "before": CLIPS[clip] if isinstance(clip, str) else clip}
    for name in (SIMPLE, SHAPES)
    for at in (UPRIGHT, (0.77, 0.0, 0.0, 0.61, 5.3, 6.6))
    for clip in HOLDERS
]
case("holder", *HELD)(held)
PLACES = (
    UPRIGHT,
    stretched(WHOLE, (47.0, 106.0), 10.4, 12.6),
    stretched(WHOLE, (300.0, 210.0), -20.0, -17.0),
    SMALL_TURN,
)
case("cut-inside", *({"name": f"holder-{number}-only", "at": at} for number in range(len(HELD)) for at in PLACES))(held)


# Bands of a bitmap


def band(x, y, size, start, count, depth=24, part=None, down=False):
    """SetDIBitsToDevice with ``count`` lines of a bitmap, whether it has them or not."""
    width, height = size
    row = (width * depth + 31) // 32 * 4
    palette = b"".join(struct.pack("<I", value * 0x010305 & 0xFFFFFF) for value in range(256)) if depth == 8 else b""
    info = struct.pack("<IiiHHIIiiII", 40, width, -height if down else height, 1, depth, 0, 0, 0, 0, 0, 0) + palette
    bits = bytes((line * 11 + column * 5) & 0xFF for line in range(count) for column in range(row))
    left, bottom, across, tall = part or (0, 0, width, height)
    header = struct.pack("<2I4i", 80, 76 + len(info) + len(bits), 0, 0, 127, 127)
    values = x, y, left, bottom, across, tall, 76, len(info), 76 + len(info), len(bits), 0, start, count
    return header + struct.pack("<6i7I", *values) + info + bits


def bands(size, pairs, **more):
    places = [(x, y) for y in (4, 44, 84) for x in (4, 34, 64, 94)]
    return changed_emf(([], [band(*at, size, *pair, **more) for at, pair in zip(places, pairs, strict=False)]))


OVER = (0, 20), (3, 20), (5, 8), (10, 20), (12, 4), (15, 20), (1, 12), (1, 13), (3, 12), (3, 13), (3, 14), (0, 13)
BANDS = {
    "wide": bands((20, 12), OVER),
    "narrow": bands((9, 12), OVER),
    "square": bands((16, 12), OVER),
    "down": bands((20, 12), OVER, down=True),
    "eight": bands((10, 7), ((0, 12), (2, 12), (5, 4), (6, 9), (7, 3), (9, 12), (1, 7), (2, 7), (1, 8)), depth=8),
    "part": bands((20, 12), OVER, part=(2, 1, 9, 6)),
    "part-high": bands((20, 12), OVER, part=(2, 5, 9, 7)),
    "part-down": bands((20, 12), OVER, part=(2, 3, 9, 6), down=True),
}
MADE.update({f"bands-{name}": ("emf", make) for name, make in BANDS.items()})
case(
    "bands",
    *({"name": f"bands-{name}", "after": [(box,)]} for name in BANDS),
    # One alone, as a record that fails ends the playback
    *({"name": f"bands-{pair}", "after": [(box,)]} for pair in range(len(OVER))),
)(failing)
MADE.update({f"bands-{pair}": ("emf", bands((20, 12), OVER[pair : pair + 1])) for pair in range(len(OVER))})


# Inset pens


def insets(gp, g, dash, width, color=BLACK, compound=None):
    pen = styled(gp, color, width, dash=dash, mode=1)
    if compound:
        gp("SetPenCompoundArray", pen, floats(compound), len(compound))
    gp("DrawRectangles", g, pen, floats((6.0, 8.0, 50.0, 40.0)), 1)
    gp("DrawLines", g, pen, floats((70.0, 10.0, 118.0, 22.0, 80.0, 50.0)), 3)
    gp("DrawEllipse", g, pen, 8.5, 62.25, 46.0, 52.0)
    gp("DrawPolygon", g, pen, floats((66.0, 70.0, 120.0, 78.0, 84.0, 118.0)), 3)


case(
    "insets",
    *({"dash": dash, "width": float(width)} for dash in (1, 2) for width in range(1, 13)),
    *({"dash": dash, "width": width} for dash in (3, 4) for width in (1.0, 2.5, 5.0)),
    *({"dash": dash, "width": 5.0, "color": GLASS} for dash in (1, 2)),
    *({"dash": dash, "width": 9.0, "compound": (0.0, 0.3, 0.6, 1.0)} for dash in (0, 1)),
)(insets)
