"""Images with several colour adjustments, and calls whose records are open, for probe-windows-emfplus-dual.py.

GDI+ stores the pixels it has recoloured. Those of ``CHART`` tell which
adjustment came first: the table of ``remap`` has an entry for a colour as it
is, and others for the same colour after each of the other adjustments.
"""

import ctypes
from ctypes import wintypes
from itertools import combinations, permutations
from pathlib import Path

from emfplus_dual_cases import (
    BLACK,
    BLUE,
    CASES,
    GLASS,
    GRAY,
    GREEN,
    PIXEL,
    POINT,
    RED,
    SIGNATURES,
    WHITE,
    case,
    colors,
    floats,
    grid,
    hatch,
    linear,
    placed,
    radial,
    shapes,
    texture,
)
from emfplus_dual_metafile_cases import IMAGES, REFERENCES, placeable
from emfplus_refused_jpeg_fixtures import rgb_profile

from pillow_wmf.emfplus import Recoloring

SIGNATURES |= {
    "CreateTextureIA": "ppffffp",
    "ResetImageAttributes": "pi",
    "ResetPageTransform": "p",
    "SetClipGraphics": "ppi",
    "SetClipHrgn": "ppi",
    "SetImageAttributesNoOp": "pii",
    "SetImageAttributesOutputChannel": "piii",
    "SetImageAttributesOutputChannelColorProfile": "piiw",
    "SetImageAttributesThreshold": "piif",
    "SetImageAttributesToIdentity": "pi",
    "SetMetafileDownLevelRasterizationLimit": "pu",
}
KEPT = set(CASES)

# The adjustments

MIX = (0.5, 0.1, 0.2, 0, 0, 0.2, 0.6, 0.1, 0, 0, 0.1, 0.2, 0.4, 0, 0, 0, 0, 0, 0.8, 0, 0.1, 0.05, 0.15, 0, 1)
MATRICES = {
    "mix": MIX,
    "gray": GRAY,
    "wide": (3, 0, 0, 0, 0, 0, -2, 0, 0, 0, 0, 0, 1.5, 0, 0, 0, 0, 0, 1, 0, -0.7, 1.4, -0.2, 0, 1),
    "to-alpha": (1, 0, 0, 0.5, 0, 0, 1, 0, 0.3, 0, 0, 0, 1, 0, 0, 0.2, 0.1, 0, 0, 0, 0, 0, 0, 0.1, 1),
    "last": (1, 0, 0, 0, 0.5, 0, 1, 0, 0, 0.3, 0, 0, 1, 0, 0.2, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0.5),
    "identity": (1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1),
}
MATRICES["sevenths"] = (
    *(1 / 7, 2 / 7, 3 / 7, 0, 0),
    *(3 / 7, 1 / 7, 2 / 7, 0, 0),
    *(2 / 7, 2 / 7, 2 / 7, 0, 0),
    *(0, 0, 0, 6 / 7, 0),
    *(0, 0, 0, 0, 1),
)
KEY = 0xFF302010, 0xFF90A0B0
SEEDS = 0xFF20A0E0, 0xFFC05070, 0xFF606060, 0x80406080, 0xFF405060


def table():
    """An entry for each seed, and for what the matrix, the gamma and the key make of it in any order."""
    steps = Recoloring(matrix=MIX), Recoloring(gamma=2.0), Recoloring(color_key=KEY)
    found = {}
    for seed in SEEDS:
        for count in range(len(steps) + 1):
            for order in permutations(steps, count):
                color = seed
                for step in order:
                    color = step.color(color)
                if color not in found:
                    number = len(found)
                    found[color] = 0xFF000000 | (number * 37 & 255) << 16 | (number * 91 & 255) << 8 | 255 - number * 3
    return tuple(found.items())


REMAP = table()
CHAIN = (SEEDS[0], SEEDS[1]), (SEEDS[1], SEEDS[2]), (SEEDS[2], 0x40FF8000), (SEEDS[2], GREEN), (SEEDS[3], BLUE)


def shade(x, y):
    """The grays, many colours, some of them glass, and the seeds."""
    if y < 8:
        return 0xFF000000 | (32 * y + x) * 0x010101
    if y == 31:
        return SEEDS[x % len(SEEDS)]
    alpha = 255 if y < 20 else 37 * x + 11 * y & 255
    red, green, blue = 83 * x + 29 * y & 255, 41 * x + 137 * y & 255, 199 * x + 53 * y & 255
    if y >= 28:
        green = blue = red
    return alpha << 24 | red << 16 | green << 8 | blue


def chart(gp):
    return gp.bitmap(32, 32, shade)


def matrix(gp, to, kind, on, name="mix", flags=0, gray=None):
    values = floats(MATRICES[name]), floats(MATRICES[gray]) if gray else None
    gp("SetImageAttributesColorMatrix", to, kind, on, *values, flags)


def remap(gp, to, kind, on, pairs=REMAP):
    gp("SetImageAttributesRemapTable", to, kind, on, len(pairs), colors([color for pair in pairs for color in pair]))


def own_profile(gp, to, kind, on):
    IMAGES.mkdir(parents=True, exist_ok=True)
    path = IMAGES / "own.icc"
    path.write_bytes(rgb_profile("own", 1.8))
    gp("SetImageAttributesOutputChannelColorProfile", to, kind, on, str(path.resolve()))


def setter(name, *standard):
    def change(gp, to, kind, on, *values):
        gp("SetImageAttributes" + name, to, kind, on, *(values or standard))

    return change


CHANGES = {
    "matrix": matrix,
    "gamma": setter("Gamma", 2.0),
    "key": setter("ColorKeys", *KEY),
    "remap": remap,
    "threshold": setter("Threshold", 0.4),
    "channel": setter("OutputChannel", 1),
    "profile": own_profile,
    "noop": setter("NoOp"),
    "identity": lambda gp, to, kind, on: gp("SetImageAttributesToIdentity", to, kind),
    "reset": lambda gp, to, kind, on: gp("ResetImageAttributes", to, kind),
    "wrap": lambda gp, to, kind, on: gp("SetImageAttributesWrapMode", to, 0, GREEN, 0),
}
DEFAULT, BITMAP, BRUSH, PEN, TEXT = range(5)


def adjusted(gp, changes):
    """Image attributes. Each change is a name, or a name with its category, whether it is on, and its values."""
    attributes = gp.make("CreateImageAttributes")
    for change in changes:
        name, kind, on, *values = (change, BITMAP, 1) if isinstance(change, str) else change
        CHANGES[name](gp, attributes, kind, on, *values)
    return attributes


ORDERED = "matrix", "gamma", "key", "remap"
ALL = *ORDERED, "threshold", "channel"


def one(name, *values):
    return [(name, BITMAP, 1, *values)]


@case(
    "adjust",
    # Each by itself
    *({"changes": one("matrix", name)} for name in MATRICES),
    *({"changes": one("gamma", value)} for value in (0.1, 0.45, 1.0, 2.0, 3.3, 10.0)),
    *({"changes": one("key", *keys)} for keys in (KEY, (0x80302010, 0x2090A0B0), (0xFF606060, 0xFF606060))),
    {"changes": one("key", 0xFF902010, 0xFF30A0B0)},
    *({"changes": one("remap", *pairs)} for pairs in ((), (CHAIN,))),
    *({"changes": one("threshold", value)} for value in (0.0, 0.25, 0.4, 0.5, 0.501, 0.75, 1.0, 1.5, -1.0)),
    *({"changes": one("channel", value)} for value in range(5)),
    *({"changes": changes} for changes in (["profile"], ["channel", "profile"], ["profile", "channel"])),
    # The matrix for grays
    *({"changes": one("matrix", name, 1)} for name in ("mix", "gray")),
    *({"changes": one("matrix", "mix", flags, "wide")} for flags in range(3)),
    {"changes": one("matrix", "mix", 2)},
    *({"changes": [("matrix", BITMAP, 1, "mix", flags, "wide"), "gamma"]} for flags in (1, 2)),
    # Several
    *({"changes": pair} for pair in combinations(ALL, 2)),
    *({"changes": triple} for triple in combinations(ORDERED, 3)),
    *({"changes": changes} for changes in (ORDERED, ORDERED[::-1], ALL, ALL[::-1])),
    # For other categories, or off
    *({"changes": [("matrix", kind, 1)]} for kind in (DEFAULT, BRUSH, PEN, TEXT)),
    *({"changes": [(first, DEFAULT, 1), second]} for first, second in (("gamma", "matrix"), ("matrix", "gamma"))),
    {"changes": [("matrix", DEFAULT, 1, "gray"), "matrix"]},
    {"changes": ["matrix", ("matrix", DEFAULT, 1, "gray")]},
    *({"changes": [(first, DEFAULT, 1), ("matrix", BRUSH, 1)]} for first in ("gamma", "key")),
    *({"changes": [("gamma", DEFAULT, 1), (name, BITMAP, on)]} for name in ("noop", "matrix") for on in (0, 1)),
    *({"changes": ["gamma", ("noop", BITMAP, on)]} for on in (0, 1)),
    {"changes": ["gamma", "noop", ("noop", BITMAP, 0)]},
    {"changes": ["gamma", ("noop", DEFAULT, 1)]},
    {"changes": ["noop", "gamma"]},
    *({"changes": ["gamma", "matrix", (name, BITMAP, 0)]} for name in ("gamma", "matrix")),
    *({"changes": [("gamma", DEFAULT, 1), "matrix", name]} for name in ("identity", "reset")),
    *({"changes": ["matrix", (name, DEFAULT, 1)]} for name in ("identity", "reset")),
    {"changes": [("gamma", DEFAULT, 1), "identity"]},
    {"changes": ["wrap", *ORDERED]},
)
def adjust(gp, g, changes):
    placed(gp, g, chart(gp), (8.0, 8.0, 32.0, 32.0), (0.0, 0.0, 32.0, 32.0), adjusted(gp, changes))


# Metafiles, whose brushes, pens and texts have categories of their own


@case("mixed")
def mixed(gp, g):
    """What each category has a part in."""
    for left, brush in enumerate((gp.solid(SEEDS[0]), hatch(gp, 8, SEEDS[1], SEEDS[4]), linear(gp, SEEDS[0], BLUE))):
        gp("FillRectangle", g, brush, 4.0 + 40 * left, 4.0, 34.0, 20.0)
    gp("FillRectangle", g, texture(gp, SEEDS[4]), 4.0, 28.0, 34.0, 20.0)
    gp("FillEllipse", g, radial(gp, SEEDS[1], SEEDS[0]), 44.0, 28.0, 34.0, 20.0)
    gp("FillEllipse", g, gp.solid(SEEDS[3]), 84.0, 28.0, 34.0, 20.0)
    gp("DrawEllipse", g, gp.pen(SEEDS[1], 3.0), 4.0, 52.0, 34.0, 20.0)
    gp("DrawEllipse", g, gp.make("CreatePen2", hatch(gp, 8, SEEDS[1], SEEDS[4]), 5.0, 0), 44.0, 52.0, 34.0, 20.0)
    font = gp.make("CreateFont", gp.make("CreateFontFamilyFromName", "Liberation Sans", None), 16.0, 0, PIXEL)
    for left, brush in ((4.0, gp.solid(SEEDS[1])), (64.0, hatch(gp, 8, SEEDS[1], SEEDS[4]))):
        gp("DrawString", g, "Text", -1, font, floats((left, 76.0, 0.0, 0.0)), None, brush)
    placed(gp, g, chart(gp), (4.0, 96.0, 32.0, 32.0), (0.0, 0.0, 32.0, 32.0))


BEFORE = Path("emfplus-dual")
MIXED = {kind: BEFORE / f"mixed-{kind}.emf" for kind in ("only", "dual", "gdi")}
# Those with records whose new colours are not known
OPEN = (
    *("emf-combined-raster-operations.emf", "emf-blend-sources-unit.emf", "emf-alphablend-flag1-fast.emf"),
    *("emf-transparentblt-unit.emf", "emf-dib-usages-unit.emf", "emf-dib-variants-unit.emf"),
    *("emf-palette-sources-unit.emf", "emf-core-dib-pattern-pens.emf", "emf-rare-compressed.emf"),
    *("emfplus-effects-color-changes.emf", "emfplus-effects-blurs.emf", "emf-nested-empty-and-deep-unit.emf"),
    *("emf-gradientfill-unit.emf", "bitmap16-bit_blt-embedded-depth-rop-atlas.wmf", "core-dib-pattern-brushes.wmf"),
    *("dib-extended-png-stretch.wmf", "combined-transfers.wmf", "dib-blt-copy-code-bits.wmf"),
)


@case(
    "recolored",
    *(
        {"name": name, "changes": changes}
        for name in MIXED
        for changes in (
            *(
                [(change, kind, 1)]
                for kind in (DEFAULT, BITMAP, BRUSH, PEN, TEXT)
                for change in ("matrix", "threshold")
            ),
            [("gamma", DEFAULT, 1), ("matrix", BRUSH, 1)],
            [("gamma", DEFAULT, 1), ("noop", PEN, 1)],
            [("matrix", DEFAULT, 1, "mix", 2, "wide")],
            *([(change, DEFAULT, 1) for change in pair] for pair in combinations(ORDERED, 2)),
            [(change, DEFAULT, 1) for change in ALL],
            [("channel", DEFAULT, 1)],
            [("key", DEFAULT, 1)],
        )
    ),
    *({"name": name, "changes": [("matrix", DEFAULT, 1)]} for name in OPEN),
)
def recolored(gp, g, name, changes):
    path = MIXED.get(name)
    if path is None:
        path = REFERENCES / name.rsplit(".", 1)[1] / name
        if path.suffix == ".wmf":
            IMAGES.mkdir(parents=True, exist_ok=True)
            source, path = path, IMAGES / name
            path.write_bytes(placeable(source.read_bytes()))
    image = gp.make("LoadImageFromFile", str(path))
    placed(gp, g, image, (0.0, 0.0, 128.0, 128.0), (0.0, 0.0, 128.0, 128.0), adjusted(gp, changes))
    gp("DisposeImage", image)


# Texture brushes made with attributes

PART = 4.0, 2.0, 16.0, 24.0


@case(
    "texture",
    {},
    *({"changes": changes} for changes in ([], ["matrix"], [("matrix", BRUSH, 1)], [("matrix", DEFAULT, 1)])),
    *({"changes": changes} for changes in (["wrap"], ["wrap", "matrix"], ORDERED)),
    {"changes": ["wrap", ("matrix", BRUSH, 1)], "source": PART},
    {"source": PART},
    {"source": (0.5, 0.5, 9.5, 7.25)},
    {"source": (-4.0, 0.0, 16.0, 16.0)},
    *({"changes": changes, "name": "only"} for changes in (None, ["wrap"], [("matrix", DEFAULT, 1)])),
)
def textured(gp, g, changes=None, source=(0.0, 0.0, 32.0, 32.0), name=None):
    image = gp.make("LoadImageFromFile", str(MIXED[name])) if name else chart(gp)
    attributes = None if changes is None else adjusted(gp, changes)
    gp("FillRectangle", g, gp.make("CreateTextureIA", image, attributes, *source), 4.0, 4.0, 100.0, 80.0)


# The page and the clip


@case(
    "page",
    {},
    *({"before": before} for before in ([("SetPageUnit", POINT)], [("SetPageScale", 2.0)])),
    {"before": [("SetPageUnit", POINT), ("SetPageScale", 2.0)]},
    {"before": [("SetPageScale", 2.0), ("RotateWorldTransform", 10.0, 0)]},
    {"before": [("SetPageUnit", PIXEL)], "times": 2},
    {"before": [("SetPageUnit", POINT)], "fill": False},
)
def page(gp, g, before=(), times=1, fill=True):
    for call, *values in before:
        gp(call, g, *values)
    if fill:
        gp("FillRectangle", g, gp.solid(RED), 10.0, 10.0, 20.0, 15.0)
    for _ in range(times):
        gp("ResetPageTransform", g)
    gp("FillRectangle", g, gp.solid(BLUE), 30.0, 30.0, 20.0, 15.0)


def gdi_call(name, result, *arguments):
    """Call a function of GDI with handles and whole numbers."""
    function = getattr(ctypes.WinDLL("gdi32", use_last_error=True), name)
    function.restype = result
    function.argtypes = [ctypes.c_void_p if isinstance(value, ctypes.c_void_p) else ctypes.c_int for value in arguments]
    return function(*arguments)


def region_handle(which):
    def made(name, *values):
        return ctypes.c_void_p(gdi_call(name, ctypes.c_void_p, *values))

    if which == "ellipse":
        return made("CreateEllipticRgn", 20, 20, 90, 70)
    if which == "empty":
        return made("CreateRectRgn", 0, 0, 0, 0)
    region = made("CreateRectRgn", 20, 20, 60, 50)
    if which == "two":
        gdi_call("CombineRgn", ctypes.c_int, region, region, made("CreateRectRgn", 40, 60, 100, 90), 2)
    return region


CLIP = "SetClipRect", 30.0, 10.0, 40.0, 60.0, 0
WORLD = "ScaleWorldTransform", 0.5, 2.0, 0


@case(
    "clip-region",
    *({"which": which} for which in ("rect", "two", "ellipse", "empty")),
    *({"which": which, "before": [CLIP], "mode": mode} for which in ("rect", "two") for mode in range(6)),
    *({"which": which, "before": [WORLD]} for which in ("rect", "two")),
    *({"which": which, "before": [("SetPageUnit", POINT)]} for which in ("rect", "two")),
)
def clip_region(gp, g, which, before=(), mode=0):
    for call, *values in before:
        gp(call, g, *values)
    gp("SetClipHrgn", g, region_handle(which), mode)
    gp("FillRectangle", g, gp.solid(RED), 0.0, 0.0, 100.0, 100.0)


@case(
    "clip-graphics",
    {},
    *({"other": other} for other in ([CLIP], [CLIP, ("SetClipRect", 50.0, 50.0, 60.0, 60.0, 2)], [WORLD, CLIP])),
    {"other": [CLIP, WORLD]},
    {"other": [], "star": True},
    {"other": [WORLD], "star": True},
    {"other": [CLIP], "before": [WORLD]},
    {"other": [CLIP], "before": [("SetPageUnit", POINT)]},
    *({"other": [CLIP], "before": [("SetClipRect", 50.0, 50.0, 60.0, 60.0, 0)], "mode": mode} for mode in range(1, 6)),
    {"other": [("SetClipRect", 5.0, 5.0, 0.0, 0.0, 0)]},
)
def clip_graphics(gp, g, other=(), star=False, before=(), mode=0):
    source = gp.make("GetImageGraphicsContext", gp.bitmap(128, 128, lambda x, y: WHITE))
    for target, calls in ((source, other), (g, before)):
        for call, *values in calls:
            gp(call, target, *values)
    if star:
        path = gp.make("CreatePath", 0)
        gp("AddPathEllipse", path, 30.0, 45.0, 40.0, 30.0)
        gp("SetClipPath", source, path, 0)
    gp("SetClipGraphics", g, source, mode)
    gp("FillRectangle", g, gp.solid(RED), 0.0, 0.0, 100.0, 100.0)


# The resolution of what GDI has no records for


@case("limit", *({"limit": limit} for limit in (None, 0, 9, 10, 48, 96, 300)))
def limited(gp, g, limit):
    if limit is not None:
        gp("SetMetafileDownLevelRasterizationLimit", gp.metafile, limit)
    for brush, which in ((linear(gp), "rectangle"), (radial(gp), "ellipse"), (texture(gp, GLASS), "polygon")):
        shapes(gp, g, brush, which)
    gp("FillEllipse", g, gp.solid(GLASS), 30.0, 30.0, 60.0, 40.0)
    points = floats((60.0, 60.0, 90.0, 70.0, 50.0, 90.0))
    gp("DrawImagePointsRect", g, grid(gp, True), points, 3, 0.0, 0.0, 10.0, 12.0, PIXEL, None, None, None)


# The stock brush and pen whose colour a program chooses


@case(
    "stock-colors",
    {"steps": ("select", "draw")},
    {"steps": ("select", "color", "draw")},
    {"steps": ("color", "select", "draw")},
    {"steps": ("select", "color", "draw", "other", "draw")},
    {"steps": ("color", "draw")},
    {"steps": ("select", "color", "draw", "color", "draw", "release", "select", "draw")},
)
def stock_colors(gp, g, steps):
    dc = gp.make("GetDC", g)
    top = 4
    for step in steps:
        if step == "select":
            for number in (18, 19):
                stock = ctypes.c_void_p(gdi_call("GetStockObject", ctypes.c_void_p, number))
                gdi_call("SelectObject", ctypes.c_void_p, dc, stock)
        elif step == "draw":
            gdi_call("Rectangle", ctypes.c_int, dc, 4, top, 60, top + 20)
            top += 24
        elif step == "release":
            gp("ReleaseDC", g, dc)
            dc = gp.make("GetDC", g)
        else:
            brush, pen = (0x0000FF, 0xFF0000) if step == "color" else (0x00FF00, 0x00FFFF)
            for name, color in (("SetDCBrushColor", brush), ("SetDCPenColor", pen)):
                gdi_call(name, wintypes.DWORD, dc, color)
    gp("ReleaseDC", g, dc)
    gp("FillRectangle", g, gp.solid(BLACK), 100.0, 100.0, 10.0, 10.0)


# What a file for GDI alone holds of these drawings
ALONE = (
    *("solid-ff000000-ellipse", "solid-800000ff-ellipse", "brush-hatch-rectangle", "brush-linear-polygon"),
    *("brush-texture-ellipse", "brush-radial-glass-ellipse", "pen-hatch", "pen-texture-glass", "clip-3", "path-clip-0"),
    *("pen-3", "text-0", "text-5", "glyphs-0", "image-4", "image-7", "image-54", "drawn-0", "drawn-92", "drawn-100"),
    *("metafile-1", "metafile-3", "metafile-7", "program-4", "left-0", "clear-0", "far", "mixed", "adjust-0", "page-1"),
)
CHOSEN = {name for name in CASES if name not in KEPT} | set(ALONE)
