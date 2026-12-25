"""Metafiles as images, and images at more places, for probe-windows-emfplus-dual.py.

The metafiles are files of the compatibility tests that together hold every
kind of record several times, the EMF+-only files that the probe has just
recorded, and a few made here. All of them are drawn at half their size, so a
file is seen upright, and in some cases also turned, clipped or changed.
"""

import ctypes
import struct
from collections import defaultdict
from pathlib import Path

from emfplus_dual_cases import (
    ADJUSTMENTS,
    BLUR,
    CLIP,
    EFFECTS,
    GRAY,
    GREEN,
    LEFT,
    OUTSIDE,
    PIXEL,
    POINT,
    RED,
    REFERENCES,
    TILT,
    case,
    corners,
    drawn,
    floats,
    picture,
    turn,
)

from pillow_wmf import emf, wmf
from pillow_wmf.binary import FormatError
from pillow_wmf.emf.records import record_type
from pillow_wmf.emfplus import constants, payloads
from pillow_wmf.emfplus.validation import file_header
from pillow_wmf.wmf.objects import Region, Scan

RECORDED = Path("emfplus-dual")
IMAGES = RECORDED / "images"
UPRIGHT = 0.5, 0.0, 0.0, 0.5, 10.0, 12.0
WHOLE = 0.0, 0.0, 128.0, 128.0
REMAINS = (
    *("map-8-far", "window", "clip", "clip-meta", "rop", "modes", "filling", "origin", "layout", "advanced", "world"),
    *("saved", "path", "all", "adjusted"),
)
LARGEST = 30000


# Files of the compatibility tests


def kinds(path):
    """The group of a file and the kinds of its records."""
    source = path.read_bytes()
    if path.suffix == ".wmf":
        return "wmf", {getattr(record, "kind", None) for record in wmf.Metafile.from_bytes(source).records}
    metafile = emf.Metafile.from_bytes(source)
    if file_header(metafile) is None:
        return "emf", {record_type(record) for record in metafile.records}
    return "emfplus", {getattr(part, "kind", None) for _, payload in payloads(metafile) for part in payload.records}


MANY = {constants.RecordType[name] for name in ("GETDC", "CLEAR", "DRAWDRIVERSTRING", "SERIALIZABLEOBJECT", "COMMENT")}


def sheets(each=10, many=40):
    """The smallest files with a record of each kind, at one scale only."""
    found = defaultdict(list)
    for path in sorted(REFERENCES.glob("*mf/*.*mf")):
        size = path.stat().st_size
        if size > LARGEST or "-up-2-5" in path.stem or path.stem.endswith("-down"):
            continue
        try:
            group, present = kinds(path)
        except (FormatError, ValueError):
            continue
        for kind in present:
            found[group, kind].append((size, path))
    chosen = set()
    for (group, kind), files in found.items():
        chosen.update(path for _, path in sorted(files)[: many if group == "emfplus" and kind in MANY else each])
    return sorted(chosen)


SHEETS = {path.stem: path for path in sheets()}


def texts():
    """All other files with strings, at one scale only."""
    for path in sorted(REFERENCES.glob("emf/emfplus-*.emf")):
        if path.stem in SHEETS or "-up-2-5" in path.stem or path.stem.endswith("-down"):
            continue
        if constants.RecordType.DRAWSTRING in kinds(path)[1]:
            yield path


TEXTS = {path.stem: path for path in texts()}


def placeable(source, box=(0, 0, 128, 128), inch=96):
    """A WMF with a header that gives it a size, if it has none."""
    if source.startswith(b"\xd7\xcd\xc6\x9a"):
        return source
    header = struct.pack("<IHhhhhHI", 0x9AC6CDD7, 0, *box, inch, 0)
    checksum = 0
    for word in struct.unpack("<10H", header):
        checksum ^= word
    return header + struct.pack("<H", checksum) + source


# Files made here


def wmf_file(draw):
    recorder = wmf.Recorder()
    draw(recorder)
    return placeable(recorder.to_bytes())


def rare_wmf(recorder):
    """The records that no file of the tests has."""
    recorder.set_mapper_flags(1)
    brush = recorder.create_brush(0, 0xFF, 0)
    recorder.select_object(brush)
    recorder.rectangle(10, 10, 100, 100)
    recorder.flood_fill(50, 50, 0)
    region = recorder.create_region(Region((20, 20, 60, 60), (Scan(20, 60, (20, 60)),)))
    recorder.invert_region(region)
    recorder.paint_region(region)
    recorder.fill_region(region, brush)
    recorder.frame_region(region, brush, 3, 2)


def open_wmf(recorder):
    recorder.save_dc()
    recorder.set_text_color(0xFF)
    recorder.save_dc()
    recorder.rectangle(10, 10, 100, 100)


def changed_emf(records):
    """An EMF of a rectangle, with other records before and after it."""

    def make():
        recorder = emf.Recorder()
        recorder.rectangle(10, 10, 100, 100)
        source = recorder.to_bytes()
        start, end = struct.unpack_from("<I", source, 4)[0], len(source) - 20
        before, after = records
        source = b"".join([source[:start], *before, source[start:end], *after, source[end:]])
        # The header counts the bytes and the records.
        size, count = struct.unpack_from("<2I", source, 48)
        size += sum(map(len, [*before, *after]))
        return source[:48] + struct.pack("<2I", size, count + len(before) + len(after)) + source[56:]

    return make


def raw(kind, *values):
    return struct.pack(f"<2I{len(values)}i", kind, 8 + 4 * len(values), *values)


SAVE, RESTORE, COLOR = raw(33), raw(34, -1), raw(24, 0xFF)
MADE = {
    "rare": ("wmf", lambda: wmf_file(rare_wmf)),
    "open": ("wmf", lambda: wmf_file(open_wmf)),
    "saves": ("emf", changed_emf(([SAVE, COLOR, SAVE], []))),
    "restores": ("emf", changed_emf(([COLOR], [RESTORE, RESTORE]))),
    "restores-first": ("emf", changed_emf(([SAVE], [raw(34, 1), RESTORE]))),
    "over": ("emf", changed_emf(([raw(43, -20, -20, 200, 60)], []))),
}


@case(
    "over",
    {"rect": (-20.0, 30.0, 200.0, 40.0)},
    {"rect": (100.0, 100.0, 60.0, 60.0)},
    {"rect": (-20.0, 30.0, 200.0, 40.0), "round": True},
    {"rect": (200.0, 30.0, 20.0, 40.0)},
)
def over(gp, g, rect, round=False):
    """A drawing that reaches over the edge of the file, or lies outside it."""
    gp("FillEllipse" if round else "FillRectangle", g, gp.solid(RED), *rect)


def path_of(name):
    """Where an image is, by its name; a WMF gets its header now."""
    IMAGES.mkdir(parents=True, exist_ok=True)
    if name in MADE:
        suffix, make = MADE[name]
        path = IMAGES / f"{name}.{suffix}"
        path.write_bytes(make())
    elif name in SHEETS:
        path = SHEETS[name]
        if path.suffix == ".wmf":
            path = IMAGES / path.name
            path.write_bytes(placeable(SHEETS[name].read_bytes()))
    elif name in TEXTS:
        path = TEXTS[name]
    elif name.startswith("plain:"):
        path = SHEETS[name[6:]]
    else:
        path = RECORDED / f"{name}.emf"
    return path


def run(gp, g, calls):
    for call, *values in calls:
        if callable(call):
            call(gp, g, *values)
        else:
            gp(call, g, *values)


def held(
    gp,
    g,
    name,
    at=UPRIGHT,
    source=WHOLE,
    before=(),
    after=(),
    times=1,
    adjust=None,
    wrap=None,
    effect=None,
):
    """Draw a metafile, and something after it to see the state that is left."""
    run(gp, g, before)
    image = gp.make("LoadImageFromFile", str(path_of(name)))
    attributes = None
    if adjust or wrap is not None:
        attributes = gp.make("CreateImageAttributes")
    if wrap is not None:
        gp("SetImageAttributesWrapMode", attributes, wrap, GREEN, 0)
    if adjust:
        ADJUSTMENTS[adjust](gp, attributes)
    for _ in range(times):
        if effect:
            identifier, parameters = ALL_EFFECTS[effect]
            matrix = gp.matrix(*at)
            gp("DrawImageFX", g, image, floats(source), matrix, gp.effect(identifier, parameters), attributes, PIXEL)
        else:
            gp(
                "DrawImagePointsRect",
                g,
                image,
                floats(corners(at, *source[2:])),
                3,
                *source,
                PIXEL,
                attributes,
                None,
                None,
            )
    run(gp, g, after)
    gp("FillRectangle", g, gp.solid(RED), 100.0, 100.0, 10.0, 10.0)
    gp("DisposeImage", image)


# What the clip may be: calls as in ``run``


def path_clip(gp, g, kind, mode=0):
    path = gp.make("CreatePath", 0)
    if kind == "ellipse":
        gp("AddPathEllipse", path, 20.0, 20.0, 40.0, 30.0)
    else:
        gp("AddPathLine2", path, floats((20.0, 15.0, 70.0, 30.0, 30.0, 70.0)), 3)
    gp("SetClipPath", g, path, mode)


def region_clip(gp, g, *rects):
    region = gp.make("CreateRegionRect", floats(rects[0]))
    for rect in rects[1:]:
        gp("CombineRegionRect", region, floats(rect), 2)
    gp("SetClipRegion", g, region, 0)


def container(gp, g, rect=None, source=None):
    if rect is None:
        gp.number("BeginContainer2", g)
    else:
        gp.number("BeginContainer", g, floats(rect), floats(source), PIXEL)


def rect_clip(*rect, mode=0):
    return "SetClipRect", *rect, mode


CLIPS = {
    "encloses": [rect_clip(0.0, 0.0, 120.0, 120.0)],
    "equals": [rect_clip(10.0, 12.0, 64.0, 64.0)],
    "inside": [rect_clip(20.0, 20.0, 30.0, 30.0)],
    "cuts": [rect_clip(40.0, 40.0, 80.0, 80.0)],
    "fraction": [rect_clip(20.5, 20.25, 30.25, 30.75)],
    "misses": [rect_clip(90.0, 90.0, 20.0, 20.0)],
    "touches": [rect_clip(74.0, 12.0, 20.0, 20.0)],
    "empty": [rect_clip(20.0, 20.0, 10.0, 10.0), rect_clip(60.0, 60.0, 10.0, 10.0, mode=1)],
    "two": [(region_clip, (15.0, 15.0, 10.0, 10.0), (40.0, 40.0, 20.0, 15.0))],
    "two-miss": [(region_clip, (0.0, 0.0, 5.0, 5.0), (100.0, 90.0, 20.0, 15.0))],
    "three": [(region_clip, (15.0, 15.0, 20.0, 10.0), (25.0, 20.0, 20.0, 15.0), (30.0, 50.0, 5.0, 50.0))],
    "corner": [rect_clip(0.0, 0.0, 120.0, 120.0), rect_clip(20.0, 20.0, 20.0, 20.0, mode=4)],
    "hole-only": [rect_clip(20.0, 20.0, 20.0, 20.0, mode=4)],
    "hole-outside": [rect_clip(90.0, 20.0, 20.0, 20.0, mode=4)],
    "around": [rect_clip(5.0, 5.0, 80.0, 80.0, mode=4)],
    "ellipse": [(path_clip, "ellipse")],
    "polygon": [(path_clip, "polygon")],
    "ellipse-out": [(path_clip, "ellipse", 4)],
    "turned": [("RotateWorldTransform", 10.0, 0), rect_clip(20.0, 20.0, 30.0, 30.0), ("ResetWorldTransform",)],
    "twice": [rect_clip(20.0, 20.0, 40.0, 30.0), rect_clip(30.0, 25.0, 60.0, 60.0, mode=1)],
    "container": [rect_clip(20.0, 20.0, 40.0, 30.0), (container,)],
    "container-again": [rect_clip(20.0, 20.0, 40.0, 30.0), (container,), rect_clip(30.0, 25.0, 60.0, 60.0)],
}
SIMPLE = "solid-ff000000-ellipse-only"
SHAPES, CLIPPED, BITMAPS, WINDOWS = "emf-shapes-unit", "emf-clip-regions-unit", "emf-dib-unit", "pie-wide-collapsed"

case("held", *({"name": name} for name in SHEETS))(held)
case("texts", *({"name": name} for name in TEXTS))(held)
case(
    "made",
    *({"name": name} for name in MADE),
    *({"name": f"over-{number}-only"} for number in range(4)),
    {"name": "plain:pie-wide-collapsed"},
    # Metafiles in a metafile
    *({"name": f"metafile-{number}-only"} for number in (0, 1, 3, 5, 6, 7, 8, 9, 11, 12, 14)),
)(held)
case(
    "again",
    # The drawings of this probe, now at half their size
    *({"name": f"clear-{number}-only"} for number in range(11)),
    *({"name": f"clip-{number}-only"} for number in range(12)),
    *({"name": f"text-{number}-only"} for number in range(42)),
    *({"name": f"glyphs-{number}-only"} for number in range(14)),
    *({"name": f"joins-{number}-only"} for number in range(0, 23, 4)),
    *({"name": f"image-{number}-only"} for number in range(0, 55, 5)),
    *({"name": f"drawn-{number}-only"} for number in (0, 2, 30, 45, 60, 80, *range(100, 113))),
)(held)
case(
    "within",
    *({"name": name, "before": before} for name in (SIMPLE, SHAPES, CLIPPED, WINDOWS) for before in CLIPS.values()),
    *({"name": "over-0-only", "before": CLIPS[clip]} for clip in ("encloses", "inside", "two", "polygon")),
    *({"name": name, "before": CLIPS["two"], "times": 2} for name in (SIMPLE, SHAPES, WINDOWS)),
    *({"name": name, "before": CLIPS["inside"], "source": (20.0, 10.0, 50.0, 60.0)} for name in (SIMPLE, SHAPES)),
    *({"name": name, "before": CLIPS["inside"]} for name in ("clear-0-only", "emfplus-get-dc-offset", BITMAPS)),
    *({"name": name, "before": CLIPS["two"]} for name in ("clear-0-only", "emfplus-get-dc-offset", BITMAPS)),
)(held)

# For later: transforms, turned and mirrored ones, attributes and effects
QUARTER, HALF_TURN = (0.0, 0.5, -0.5, 0.0, 80.0, 12.0), (-0.5, 0.0, 0.0, -0.5, 80.0, 80.0)
MIRRORED = (-0.5, 0.0, 0.0, 0.5, 80.0, 12.0), (0.5, 0.0, 0.0, -0.5, 10.0, 80.0), HALF_TURN
SKEWED = (0.5, 0.1, 0.0, 0.5, 10.0, 12.0), (0.5, 0.2, 0.2, 0.5, 10.0, 12.0), (0.3, 0.3, 0.3, -0.3, 10.0, 50.0)
STEEP = turn(60, 0.4, 60.0, 20.0), turn(100, 0.4, 70.0, 20.0), turn(-60, 0.4, 20.0, 70.0), turn(200, 0.4, 80.0, 80.0)
SMALL_TURN = turn(20, 0.4, 30.0, 20.0)
WORLDS = (
    [("ScaleWorldTransform", 1.5, 1.25, 0)],
    [("TranslateWorldTransform", 7.0, 5.0, 0)],
    [("TranslateWorldTransform", 7.4, 5.3, 0)],
    [("ScaleWorldTransform", -1.0, 1.0, 0), ("TranslateWorldTransform", -90.0, 0.0, 0)],
    [("RotateWorldTransform", 15.0, 0)],
    [("SetPageUnit", POINT)],
    [("SetPageUnit", PIXEL), ("SetPageScale", 1.5)],
    [("SetPixelOffsetMode", 2)],
    [("SetPixelOffsetMode", 4)],
    [("SetInterpolationMode", 5)],
    [("SetInterpolationMode", 7)],
    [("SetCompositingMode", 1)],
    [("SetSmoothingMode", 4)],
    [(container, (10.0, 10.0, 80.0, 80.0), (0.0, 0.0, 100.0, 100.0))],
    [(container, (10.0, 10.0, 80.0, 60.0), (5.0, 0.0, 100.0, 100.0)), CLIP],
)
FEW = SIMPLE, SHAPES, WINDOWS, BITMAPS
case(
    "placed",
    *({"name": name, "at": at} for name in FEW for at in (*MIRRORED, QUARTER, *SKEWED, *STEEP, SMALL_TURN)),
    *({"name": name, "before": world} for name in FEW for world in WORLDS),
    *({"name": name, "at": SMALL_TURN, "source": (20.0, 10.0, 50.0, 60.0)} for name in FEW),
    *({"name": name, "source": (-20.0, -10.0, 170.0, 160.0)} for name in FEW),
    *({"name": name, "at": (0.37, 0.0, 0.0, 0.83, 10.4, 12.6)} for name in FEW),
    *({"name": name, "at": SMALL_TURN, "times": 2} for name in FEW),
    *(
        {"name": name, "at": SMALL_TURN, "before": CLIPS[clip]}
        for name in FEW
        for clip in ("encloses", "inside", "misses", "two", "ellipse")
    ),
    *({"name": f"over-{number}-only", "at": at} for number in range(4) for at in (SMALL_TURN, QUARTER)),
    *({"name": "over", "at": at} for at in (SMALL_TURN, QUARTER, HALF_TURN)),
    *(
        {"name": name, "at": SMALL_TURN}
        for name in (
            "brush-linear-polygon-only",
            "brush-linear-rectangle-only",
            "brush-radial-polygon-only",
            "brush-texture-polygon-only",
            "brush-hatch-polygon-only",
            "brush-linear-slanted-polygon-only",
            "image-13-only",
            "image-27-only",
            "drawn-0-only",
            "clear-0-only",
            "text-0-only",
            "glyphs-0-only",
            "joins-0-only",
            "emfplus-get-dc-offset",
        )
    ),
)(held)

# What programs left behind within them
case(
    "remains",
    *({"name": f"left-{list(LEFT).index(what)}-only"} for what in REMAINS),
    *({"name": f"program-{number}-only"} for number in (1, 3, 5)),
)(held)


# Metafiles that hold one, each drawn in turn by "nested"
INNER = (
    *({"name": name, "before": CLIPS[clip]} for name in (SIMPLE, SHAPES, WINDOWS) for clip in ("inside", "ellipse")),
    *({"name": name, "source": (20.0, 10.0, 50.0, 60.0)} for name in (SHAPES, WINDOWS)),
    *({"name": name, "before": WORLDS[world]} for name in (SIMPLE, SHAPES, WINDOWS) for world in (0, 4, 5)),
    {"name": "metafile-1-only"},
    {"name": "metafile-7-only", "before": CLIPS["inside"]},
    *(
        {"name": name}
        for name in ("clear-0-only", "text-0-only", "emfplus-get-dc-pens", "emf-extended-pens-unit", "emf-text-path")
    ),
    {"name": SIMPLE, "adjust": "gray"},
    {"name": SHAPES, "after": [rect_clip(95.0, 95.0, 10.0, 10.0)]},
)
case("inner", *INNER)(held)
case(
    "nested",
    *({"name": f"inner-{number}-only"} for number in range(len(INNER))),
    *(
        {"name": f"metafile-{number}-only", "before": CLIPS[clip]}
        for number in (1, 3, 7)
        for clip in ("inside", "misses", "two", "ellipse")
    ),
    *({"name": f"metafile-{number}-only", "source": (20.0, 10.0, 50.0, 60.0)} for number in (1, 3, 7)),
    *({"name": f"metafile-{number}-only", "at": SMALL_TURN} for number in (1, 3, 7)),
)(held)


def red_eyes(*areas):
    """The areas follow the count and the pointer to them, as GDI+ counts both in the size."""
    data = ctypes.create_string_buffer(16 + 16 * len(areas))
    places = b"".join(struct.pack("4i", *area) for area in areas)
    struct.pack_into(f"I4xQ{len(places)}s", data, 0, len(areas), ctypes.addressof(data) + 16, places)
    return data


def identity_table(change):
    return bytes(change(value) for value in range(256))


TABLE = (
    identity_table(lambda value: value)
    + identity_table(lambda value: 255 - value)
    + identity_table(lambda value: value // 2)
    + identity_table(lambda value: value)
)


def integers(*values):
    return (ctypes.c_int * len(values))(*values)


ALL_EFFECTS = EFFECTS | {
    "matrix": (str(constants.COLOR_MATRIX_EFFECT), floats(GRAY)),
    "hue": (str(constants.HUE_SATURATION_LIGHTNESS_EFFECT), integers(40, 20, -10)),
    "levels": (str(constants.LEVELS_EFFECT), integers(80, 10, 15)),
    "balance": (str(constants.COLOR_BALANCE_EFFECT), integers(30, -20, 40)),
    "curve": (str(constants.COLOR_CURVE_EFFECT), integers(0, 0, 40)),
    "table": (str(constants.COLOR_LOOKUP_TABLE_EFFECT), (ctypes.c_ubyte * 1024)(*TABLE)),
    "red-eye": (str(constants.RED_EYE_CORRECTION_EFFECT), red_eyes((2, 2, 8, 9))),
    "blur-large": (BLUR, (ctypes.c_uint32 * 2)(0x41200000, 1)),
}
case(
    "changed",
    *({"name": name, "adjust": adjust} for name in FEW for adjust in ADJUSTMENTS),
    *({"name": name, "wrap": wrap} for name in FEW for wrap in (0, 4)),
    *({"name": name, "effect": effect} for name in FEW for effect in ("contrast", "blur-grown", "tint")),
    *({"name": name, "adjust": "gray", "at": SMALL_TURN} for name in FEW),
    *({"name": name, "effect": "contrast", "at": SMALL_TURN} for name in FEW),
)(held)


def effects(gp, g, name, before=(), kind=None, **more):
    """The images of ``drawn`` with any effect, or a picture in another format."""
    run(gp, g, before)
    if kind is None:
        EFFECTS.update(ALL_EFFECTS)
        drawn(gp, g, effect=name, **more)
        return
    identifier, parameters = ALL_EFFECTS[name]
    matrix = gp.matrix(*more.get("at", (2.0, 0.0, 0.0, 2.0, 12.0, 14.0)))
    source = floats(more.get("source", (0.0, 0.0, 16.0, 16.0)))
    gp("DrawImageFX", g, picture(gp, kind), source, matrix, gp.effect(identifier, parameters), None, PIXEL)


case(
    "effect",
    *({"name": name} for name in ALL_EFFECTS),
    *({"name": name, "at": TILT} for name in ALL_EFFECTS),
    *({"name": name, "glass": True} for name in ALL_EFFECTS),
    *({"name": "contrast", "at": turn(angle)} for angle in (45, 60, 90, 135, 180, 270)),
    *({"name": "contrast", "before": world} for world in WORLDS),
    *({"name": "blur-grown", "before": world} for world in WORLDS[:9]),
    *({"name": "contrast", "before": CLIPS[clip]} for clip in ("inside", "misses", "two", "ellipse", "hole-only")),
    *({"name": "contrast", "wrap": wrap, "source": OUTSIDE} for wrap in range(5)),
    *({"name": "contrast", "source": source} for source in ((-1.0, -2.0, 9.0, 9.0), (4.5, 4.5, 20.0, 20.0))),
    {"name": "contrast", "source": (20.0, 20.0, 5.0, 5.0)},
    *({"name": "blur", "times": times} for times in (2, 3)),
    *({"name": "tint", "adjust": adjust} for adjust in ADJUSTMENTS),
    *({"name": name, "kind": kind} for name in ("contrast", "blur") for kind in ("1", "8", "565", "24", "pargb")),
)(effects)

# Images as such, at more places
INEXACT = (
    ((-1.0, 0.0, 3.0, 1.0), (21.0, 20.0)),
    ((-1.0, -1.0, 11.0, 13.0), (21.0, 20.0)),
    ((-1.0, -2.0, 11.0, 14.0), (32.0, 45.0)),
    ((-3.0, -3.0, 13.0, 15.0), (50.0, 40.0)),
    ((-2.0, 0.0, 7.0, 12.0), (24.0, 31.0)),
    ((0.0, -5.0, 10.0, 12.0), (17.0, 29.0)),
    ((-1.0, -1.0, 3.0, 3.0), (20.0, 22.0)),
    ((-7.0, -5.0, 17.0, 17.0), (60.0, 61.0)),
)


def stretched(source, size, x=20.0, y=20.0):
    return size[0] / source[2], 0.0, 0.0, size[1] / source[3], x, y


def place(gp, g, before=(), **more):
    run(gp, g, before)
    drawn(gp, g, **more)


FAR_PARTS = (20.0, 20.0, 5.0, 5.0), (-30.0, -30.0, 5.0, 5.0), (10.0, 0.0, 5.0, 5.0), (0.0, 12.0, 5.0, 5.0)
SKEWS = (3, 1.5, 0.5, 3), (1, 3, -3, 1), (3, 0, 2, 3), (1, 2, -1, 3), (2, 2, -0.5, 1), (0.5, 3, -2, 1), (4, 1, -1, 2)
case(
    "place",
    *({"at": turn(angle, scale)} for angle in (60, 75, -60, 50, 100, 120, 150, 240, 300) for scale in (3.0, 2.0, 0.7)),
    *({"at": (*skew, 40, 30)} for skew in SKEWS),
    *({"at": stretched(source, size), "source": source} for source, size in INEXACT),
    *({"at": stretched(source, size), "source": source, "wrap": 0} for source, size in INEXACT[:4]),
    *({"at": at, "source": source} for source in FAR_PARTS for at in ((2, 0, 0, 2, 20, 20), TILT)),
    *({"at": turn(20, 1.0, x, 50.0), "ellipse": True} for x in (18.0, 20.0, 22.0, 25.0, 66.0, 69.0, 72.0)),
    *({"at": turn(20, 1.0, 30.0, y), "ellipse": True} for y in (30.0, 34.0, 38.0, 70.0, 74.0)),
    *({"at": TILT, "before": before} for before in CLIPS.values()),
)(place)


@case(
    "opaque",
    *(
        {"kind": kind, "at": turn(angle, scale, 60.0, 50.0)}
        for kind in ("many", "24")
        for angle in (5, 20, 30, 45, 60, 90, 135, 180, 250, 300)
        for scale in (1.0, 2.0)
    ),
    *({"kind": kind, "at": turn(20, 1.5, 60.0, 50.0)} for kind in ("1", "4", "8", "555", "565", "32", "argb", "two")),
    *(
        {"kind": "many", "at": at}
        for at in ((1, 0.5, 0, 1, 20, 20), (1, 0.5, 0.2, 1, 20, 20), (0.5, 0.2, 0, 2, 20, 20))
    ),
    {"kind": "many", "at": turn(20, 1.0, 60.4, 50.7)},
    *({"kind": "many", "at": turn(20, 1.0, 60.0, 50.0), "interpolation": mode} for mode in range(1, 8)),
)
def opaque(gp, g, kind, at, interpolation=None):
    if interpolation is not None:
        gp("SetInterpolationMode", g, interpolation)
    points = floats(corners(at, 16.0, 16.0))
    gp("DrawImagePointsRect", g, picture(gp, kind), points, 3, 0.0, 0.0, 16.0, 16.0, PIXEL, None, None, None)
