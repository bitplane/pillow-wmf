"""Measure native selection, metrics and drawing of controlled vector fonts.

The controlled faces of ``vector_font.py`` are loaded one module at a time
and their results logged. Cases draw with the first face of ``VARIANTS``
preferring ANSI that loads (the log names it), and a few with every loaded
face; text is given as byte codes, decoded through the face's charset. Each
case records the selected face, TEXTMETRIC, character widths, logical extents of
each prefix, the drawn pixels and the points of the path the same call adds
to a path bracket.

Windows' own vector faces (Modern, Roman, Script) are described only by
their FNT headers, stroke statistics and metrics; nothing of their glyphs is
saved.
"""

import argparse
import ctypes
import importlib.util
import math
import os
import tempfile
from ctypes import wintypes
from pathlib import Path
from struct import pack, unpack_from

from raster_font import fon_bytes
from vector_font import FAMILY, VARIANTS, vector_fnt_bytes, vector_modules
from windows_wmf_render import bind, check, reference_surface

from pillow_wmf.winfnt import HEADER, HEADER_FIELDS, fon_resources, read_fnt

_spec = importlib.util.spec_from_file_location(
    "raster_probe", Path(__file__).with_name("probe-windows-raster-fonts.py")
)
raster_probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(raster_probe)
LogFont, TextMetric, XForm = raster_probe.LogFont, raster_probe.TextMetric, raster_probe.XForm
capture, optional_fonts, enumerate_strikes = (
    raster_probe.capture,
    raster_probe.optional_fonts,
    raster_probe.enumerate_strikes,
)

SIZE = (640, 240)
ORIGIN = (16, 24)
CENTRE = (320, 120)
TEXT = b"AB|C \xc0Z"
CHARACTERS = (0x01, 0x20, 0x41, 0x42, 0x43, 0x5A, 0x7C, 0x7F, 0xC0, 0xFF)
SYSTEM_FACES = ("Modern", "Roman", "Script")
ETO_OPAQUE, ETO_CLIPPED, TA_UPDATECP = 2, 4, 1
MAX_PATH_POINTS = 160
# Proportional faces first: the first that loads draws the cases.
PREFERENCE = (
    "Pillow WMF Vector Unique",
    "Pillow WMF Vector Padded",
    "Pillow WMF Vector Tail",
    "Pillow WMF Vector Nonzero",
    FAMILY,
    "Pillow WMF Vector Covering",
    "Pillow WMF Vector Sentinel",
    "Pillow WMF Vector Average",
    "Pillow WMF Vector Modern",
    "Pillow WMF Vector Ended",
    "Pillow WMF Vector Equal",
    "Pillow WMF Vector Fixed",
)
PRIMARY = None  # Replaced by the first controlled face that loads.
LOADED = ()


def cases():
    """Name -> (LOGFONT fields, setup steps of (kind, value))."""
    result = {}
    centre = ("centre", 0)

    def add(name, fields, *setup):
        result[name.replace("--", "-minus-")] = ({"height": 40, **fields}, setup)

    for height in (0, 1, 7, 10, 20, 27, 39, 40, 41, 57, 80, 120, -16, -32, -33, -45):
        add(f"height-{height}", {"height": height})
    for width in (5, 13, 26, 50):
        add(f"width-{width}", {"width": width})
    add("width-13-height-57", {"width": 13, "height": 57})
    for weight in (100, 550, 600, 700, 900):
        add(f"weight-{weight}", {"weight": weight})
    add("bold-height-80", {"weight": 700, "height": 80})
    add("italic", {"italic": 1})
    add("italic-height-80", {"italic": 1, "height": 80})
    add("underline", {"underline": 1})
    add("strikeout", {"strikeout": 1})
    add("styled-57", {"height": 57, "weight": 700, "italic": 1, "underline": 1, "strikeout": 1})
    for quality in (2, 3, 4, 5, 6):
        add(f"quality-{quality}-height-57", {"quality": quality, "height": 57})
    # GM_COMPATIBLE draws along the escapement; orientation follows it.
    for escapement in (900, 450, 300, 1800, 2700, -300, 3300):
        add(f"escapement-{escapement}", {"escapement": escapement, "orientation": escapement}, centre)
    add("escapement-450-orientation-0", {"escapement": 450}, centre)
    add("advanced-escapement-300", {"escapement": 300, "orientation": 300}, centre, ("advanced", 0))
    add("advanced-escapement-450-orientation-0", {"escapement": 450}, centre, ("advanced", 0))
    add("styled-escapement-300", {"escapement": 300, "orientation": 300, "weight": 700, "underline": 1}, centre)
    for ratio in ((2, 1), (1, 2), (3, 2), (5, 4)):
        add(f"zoom-{ratio[0]}-{ratio[1]}", {}, ("zoom", ratio))
    for ratio in ((2, 1), (1, 2), (3, 2)):
        add(f"aniso-{ratio[0]}-{ratio[1]}", {}, ("aniso", ratio))
    for sign in ((-1, 1), (1, -1), (-1, -1)):
        add(f"flip-{sign[0]}-{sign[1]}", {}, ("flip", sign))
    cosine, sine = math.cos(math.radians(30)), math.sin(math.radians(30))
    for label, matrix in (
        ("rotate-30", (cosine, sine, -sine, cosine)),
        ("scale-2-1", (2, 0, 0, 1)),
        ("scale-1-2", (1, 0, 0, 2)),
        ("shear", (1, 0, 0.5, 1)),
        ("mirror-x", (-1, 0, 0, 1)),
        ("turn-a", (0, 1, -1, 0)),
        ("turn-b", (0, -1, 1, 0)),
        ("scale-1-5", (1.5, 0, 0, 1.5)),
    ):
        add(f"world-{label}", {}, ("world", matrix))
    add("transparent", {}, ("transparent", 0))
    add("colour-red", {}, ("colour", 0x0000FF))
    add("rop2-not", {}, ("transparent", 0), ("colour", 0x0000FF), ("rop2", 6))
    add("rop2-xorpen", {}, ("transparent", 0), ("colour", 0x0000FF), ("rop2", 7))
    add("pen-wide-green", {}, ("pen", (0, 5, 0x00FF00)))
    add("pen-dash", {}, ("pen", (1, 1, 0)))
    add("brush-hatched", {"height": 57}, ("brush", (5, 0x00FF00)))
    for align in (2, 6, 8, 24):
        add(f"align-{align}", {}, centre, ("align", align))
    add("update", {}, ("update", 0))
    add("extra-3", {}, ("extra", 3))
    add("extra-minus-3", {}, ("extra", -3))
    add("extra-3-zoom-3-2", {}, ("extra", 3), ("zoom", (3, 2)))
    add("justify-12-2", {}, ("justify", (12, 2)), ("text", b"A B C"))
    add("advances", {}, ("advances", (30, 10, 12, 5, 9, 40, 20)))
    add("clipped", {}, ("clip", (30, 30, 90, 60)))
    add("opaque-rect", {}, ("opaque", (10, 10, 200, 80)))
    add("text-control", {}, ("text", b"\x01A\x7f\xff"))
    add("glyph-indices", {}, ("glyphs", (0x41, 0x42, 0x10, 0x7F, 0xC0, 0x120)))
    add("height-57-centre", {"height": 57}, centre)
    for height in (2, 3, 5, 9, 11, 13):
        add(f"height-{height}", {"height": height})
    for height in (20, 57, 120):
        add(f"italic-height-{height}", {"italic": 1, "height": height})
        add(f"bold-italic-height-{height}", {"italic": 1, "weight": 700, "height": height})
    for height in (20, 57, 80, 120, 7):
        add(f"underline-height-{height}", {"underline": 1, "height": height})
        add(f"strikeout-height-{height}", {"strikeout": 1, "height": height})
    add("underline-bold-italic", {"underline": 1, "strikeout": 1, "weight": 700, "italic": 1})
    for escapement, orientation in ((0, 900), (900, 0), (450, 900), (300, 0), (0, 450)):
        fields = {"escapement": escapement, "orientation": orientation}
        add(f"compatible-escapement-{escapement}-orientation-{orientation}", fields, centre)
        add(f"advanced-escapement-{escapement}-orientation-{orientation}", fields, centre, ("advanced", 0))
    add("italic-escapement-300", {"italic": 1, "escapement": 300, "orientation": 300}, centre)
    add("underline-escapement-300", {"underline": 1, "escapement": 300, "orientation": 300}, centre)
    add("aniso-2-1-bold", {"weight": 700}, ("aniso", (2, 1)))
    add("aniso-2-1-italic", {"italic": 1}, ("aniso", (2, 1)))
    add("aniso-2-1-underline", {"underline": 1}, ("aniso", (2, 1)))
    add("zoom-3-2-italic", {"italic": 1}, ("zoom", (3, 2)))
    add("flip-minus-1-1-align-6", {}, ("flip", (-1, 1)), ("align", 6))
    add("flip-1-minus-1-align-24", {}, ("flip", (1, -1)), ("align", 24))
    add("world-scale-2-1-italic", {"italic": 1}, ("world", (2, 0, 0, 1)))
    add("world-rotate-30-bold", {"weight": 700}, ("world", (cosine, sine, -sine, cosine)))
    # Rules on turned and transformed runs.
    for escapement in (900, 450, 1800, 2700, 3300):
        turned = {"escapement": escapement, "orientation": escapement}
        add(f"underline-escapement-{escapement}", {**turned, "underline": 1}, centre)
        add(f"strikeout-escapement-{escapement}", {**turned, "strikeout": 1}, centre)
    add("strikeout-escapement-300", {"strikeout": 1, "escapement": 300, "orientation": 300}, centre)
    add("bold-underline-escapement-450", {"weight": 700, "underline": 1, "escapement": 450, "orientation": 450}, centre)
    add(
        "advanced-underline-escapement-300",
        {"underline": 1, "escapement": 300, "orientation": 300},
        centre,
        ("advanced", 0),
    )
    for label, matrix in (
        ("rotate-30", (cosine, sine, -sine, cosine)),
        ("scale-2-1", (2, 0, 0, 1)),
        ("shear", (1, 0, 0.5, 1)),
        ("mirror-x", (-1, 0, 0, 1)),
        ("turn-b", (0, -1, 1, 0)),
    ):
        add(f"world-{label}-underline-strikeout", {"underline": 1, "strikeout": 1}, ("world", matrix))
        # GM_ADVANCED escapement that is not a right angle, under a transform.
        add(f"world-{label}-escapement-300", {"escapement": 300, "orientation": 300}, ("world", matrix))
    add("world-scale-2-1-escapement-900", {"escapement": 900, "orientation": 900}, ("world", (2, 0, 0, 1)))
    for ratio in ((3, 2), (5, 4)):
        add(
            f"advanced-zoom-{ratio[0]}-{ratio[1]}-escapement-300",
            {"escapement": 300, "orientation": 300},
            ("zoom", ratio),
            ("advanced", 0),
        )
    add(
        "advanced-aniso-2-1-escapement-300", {"escapement": 300, "orientation": 300}, ("aniso", (2, 1)), ("advanced", 0)
    )
    # Turned GM_COMPATIBLE runs on reflected pages.
    for sign in ((-1, 1), (1, -1), (-1, -1)):
        for escapement in (300, 900):
            fields = {"escapement": escapement, "orientation": escapement}
            add(f"flip-{sign[0]}-{sign[1]}-escapement-{escapement}", fields, ("flip", sign))
        add(
            f"advanced-flip-{sign[0]}-{sign[1]}-escapement-300",
            {"escapement": 300, "orientation": 300},
            ("flip", sign),
            ("advanced", 0),
        )
    # Orientation unlike escapement.
    for escapement, orientation in ((0, 300), (300, 900), (1800, 0), (2700, 900), (0, 1800), (900, 2700)):
        fields = {"escapement": escapement, "orientation": orientation}
        add(f"compatible-escapement-{escapement}-orientation-{orientation}", fields, centre)
        add(f"advanced-escapement-{escapement}-orientation-{orientation}", fields, centre, ("advanced", 0))
    add("italic-escapement-0-orientation-900", {"italic": 1, "orientation": 900}, centre)
    add("bold-escapement-0-orientation-900", {"weight": 700, "orientation": 900}, centre)
    # Large glyphs, whose path points place each glyph to a fraction of its size.
    precise = ("text", b"A|AA||Z")
    for turn in (150, 300, 450, 600, 750, 850, 900, 1050, 1200, 1500):
        for sign, label in ((1, ""), (-1, "minus-")):
            fields = {"height": 400, "orientation": sign * turn % 3600}
            add(f"precise-orientation-{label}{turn}", fields, centre, precise)
            add(f"advanced-precise-orientation-{label}{turn}", fields, centre, precise, ("advanced", 0))
    for escapement, orientation in ((300, 750), (2000, 1700)):
        fields = {"height": 400, "escapement": escapement, "orientation": orientation}
        add(f"precise-escapement-{escapement}-orientation-{orientation}", fields, centre, precise)
        add(
            f"advanced-precise-escapement-{escapement}-orientation-{orientation}",
            fields,
            centre,
            precise,
            ("advanced", 0),
        )
    for turn, label in ((450, "450"), (3150, "minus-450")):
        for align in (8, 24):
            add(
                f"precise-orientation-{label}-align-{align}",
                {"height": 400, "orientation": turn},
                centre,
                precise,
                ("align", align),
            )
    for height in (40, 200):
        for turn, label in ((450, "450"), (3150, "minus-450"), (900, "900"), (2700, "minus-900")):
            add(
                f"precise-height-{height}-orientation-{label}", {"height": height, "orientation": turn}, centre, precise
            )
    # Runs of each width, whose partial extents give each glyph's advance
    # along an escapement that differs from the orientation to a small
    # fraction of a pixel.
    runs = ("text", b"".join(code * 16 for code in (b"|", b"a", b"Z", b"B", b"A", b"W", b" ")))
    for turn in range(50, 900, 50):
        add(f"runs-orientation-{turn}", {"height": 400, "orientation": turn}, centre, runs)
        add(f"advanced-runs-orientation-{turn}", {"height": 400, "orientation": turn}, centre, runs, ("advanced", 0))
    for turn in (870, 890):
        add(f"runs-orientation-{turn}", {"height": 400, "orientation": turn}, centre, runs)
        add(f"advanced-runs-orientation-{turn}", {"height": 400, "orientation": turn}, centre, runs, ("advanced", 0))
    for turn in (150, 450, 750, 850):
        fields = {"height": 1600, "orientation": turn}
        add(f"runs-height-1600-orientation-{turn}", fields, centre, runs)
        add(f"advanced-runs-height-1600-orientation-{turn}", fields, centre, runs, ("advanced", 0))
    for height in (40, 100):
        for turn in (150, 300, 450, 600, 750, 850):
            fields = {"height": height, "orientation": turn}
            add(f"runs-height-{height}-orientation-{turn}", fields, centre, runs)
            add(f"advanced-runs-height-{height}-orientation-{turn}", fields, centre, runs, ("advanced", 0))
        for escapement, orientation in ((300, 0), (450, 0), (300, 750)):
            fields = {"height": height, "escapement": escapement, "orientation": orientation}
            add(f"runs-height-{height}-escapement-{escapement}-orientation-{orientation}", fields, centre, runs)
            add(
                f"advanced-runs-height-{height}-escapement-{escapement}-orientation-{orientation}",
                fields,
                centre,
                runs,
                ("advanced", 0),
            )
    for escapement, orientation in ((300, 750), (600, 1050), (1500, 1950), (450, 0), (1000, 1150)):
        fields = {"height": 400, "escapement": escapement, "orientation": orientation}
        add(f"runs-escapement-{escapement}-orientation-{orientation}", fields, centre, runs)
        add(f"advanced-runs-escapement-{escapement}-orientation-{orientation}", fields, centre, runs, ("advanced", 0))
    # A GM_COMPATIBLE page 16 logical units to the pixel lays text out in
    # device units as above, but its path points and current position read
    # back in logical units: the exact 28.4 device coordinates.
    fine = ("fine", 16)
    for turn in (150, 300, 450, 750, 1050, 1500, 3150, 2850):
        fields = {"height": 6400, "orientation": turn}
        add(f"fine-orientation-{turn if turn < 1800 else f'-{3600 - turn}'}", fields, fine, precise)
    for escapement, orientation in ((300, 750), (2000, 1700), (600, 1050)):
        fields = {"height": 6400, "escapement": escapement, "orientation": orientation}
        add(f"fine-escapement-{escapement}-orientation-{orientation}", fields, fine, precise)
    add("fine-height-40-orientation-450", {"height": 640, "orientation": 450}, fine, precise)
    add("fine-height-100-orientation-300", {"height": 1600, "orientation": 300}, fine, precise)
    for align in (2, 6, 8, 24):
        add(
            f"fine-orientation-450-align-{align}", {"height": 6400, "orientation": 450}, fine, precise, ("align", align)
        )
    add("fine-orientation-300-update", {"height": 6400, "orientation": 300}, fine, precise, ("update", 0))
    for turn in (300, 600):
        add(f"fine-runs-orientation-{turn}", {"height": 6400, "orientation": turn}, fine, runs)
    # Single glyphs and pairs, whose boxes and current positions separate
    # each glyph's contribution.
    for label, text in (("a", b"A"), ("bar", b"|"), ("w", b"W"), ("a-bar", b"A|"), ("bar-w", b"|W")):
        for turn in (300, 450, 750, 1050, 3150):
            fields = {"height": 6400, "orientation": turn}
            name = f"fine-{label}-orientation-{turn if turn < 1800 else f'-{3600 - turn}'}"
            add(name, fields, fine, ("text", text))
            add(f"{name}-update", fields, fine, ("text", text), ("update", 0))
    for escapement, orientation in ((300, 750), (2000, 1700)):
        fields = {"height": 6400, "escapement": escapement, "orientation": orientation}
        name = f"fine-escapement-{escapement}-orientation-{orientation}"
        add(f"{name}-update", fields, fine, precise, ("update", 0))
        for align in (2, 6):
            add(f"{name}-align-{align}", fields, fine, precise, ("align", align))
    # A reference point moved by 1/16 pixel steps shows where the background
    # box and the current position round; ``once`` draws a TA_UPDATECP run
    # a single time.
    a = ("text", b"A")
    for turn in (300, 450):
        fields = {"height": 6400, "orientation": turn}
        for step in range(1, 16):
            add(f"fine-a-orientation-{turn}-nudge-x-{step}", fields, fine, a, ("nudge", (step, 0)))
            if turn == 300:
                add(f"fine-a-orientation-{turn}-nudge-y-{step}", fields, fine, a, ("nudge", (0, step)))
                for axis, nudge in (("x", (step, 0)), ("y", (0, step))):
                    add(
                        f"fine-a-orientation-{turn}-nudge-{axis}-{step}-once",
                        fields,
                        fine,
                        a,
                        ("nudge", nudge),
                        ("once", 0),
                    )
    for label, text in (("a", b"A"), ("bar", b"|"), ("w", b"W")):
        for turn in (300, 450, 750, 1050, 3150):
            name = f"fine-{label}-orientation-{turn if turn < 1800 else f'-{3600 - turn}'}-once"
            add(name, {"height": 6400, "orientation": turn}, fine, ("text", text), ("once", 0))
    apart = (
        ("orientation-300", {"orientation": 300}),
        ("escapement-300-orientation-750", {"escapement": 300, "orientation": 750}),
    )
    for label, turn in apart:
        fields = {"height": 6400, **turn}
        add(f"fine-{label}-once", fields, fine, precise, ("once", 0))
        # The same with each style, width, spacing and mode.
        for style, value in (("bold", {"weight": 700}), ("italic", {"italic": 1}), ("underline", {"underline": 1})):
            add(f"fine-{style}-{label}", {**fields, **value}, fine, precise)
        add(f"fine-strikeout-{label}", {**fields, "strikeout": 1}, fine, precise)
        add(f"fine-width-{label}", {**fields, "width": 1600}, fine, precise)
        add(f"fine-extra-{label}", fields, fine, precise, ("extra", 80))
        add(f"fine-justify-{label}", fields, fine, ("text", b"A| AA |Z"), ("justify", (160, 2)))
        advances = [3200, 1600, 3200, 3200, 1600, 1600, 2400]
        add(f"fine-advances-{label}", fields, fine, precise, ("advances", advances))
        add(f"fine-advanced-{label}", fields, fine, precise, ("advanced", 0))
        for page, scale in (
            ("aniso-2-1", (2, 1)),
            ("aniso-1-2", (1, 2)),
            ("flip-x", (-1, 1)),
            ("flip-y", (1, -1)),
            ("flip-xy", (-1, -1)),
        ):
            add(f"fine-{page}-{label}", fields, ("page", (16, *scale)), precise)
        for world, matrix in (
            ("turn-30", (0.8660254, 0.5, -0.5, 0.8660254)),
            ("scale-2-1", (2, 0, 0, 1)),
            ("mirror-x", (-1, 0, 0, 1)),
        ):
            add(f"world-{world}-{label}", {**turn, "height": 400}, ("world", matrix), precise)
    # Single glyphs across heights and angles: each box corner is a step
    # function of both, whose steps place its rounding.
    for label, text, turn, heights in (
        ("a", b"A", 300, range(6400, 6464)),
        ("a", b"A", 450, range(6400, 6464)),
        ("bar", b"|", 750, range(6400, 6432)),
    ):
        for height in heights:
            add(
                f"fine-{label}-orientation-{turn}-height-{height}",
                {"height": height, "orientation": turn},
                fine,
                ("text", text),
            )
    for turn in range(50, 1800, 50):
        add(f"fine-a-sweep-orientation-{turn}", {"height": 6400, "orientation": turn}, fine, a)
    for label, turn in apart:
        fields = {"height": 6400, **turn}
        # The current position moved from a run's end or centre.
        for align in (2, 6):
            add(f"fine-{label}-align-{align}-update", fields, fine, precise, ("align", align), ("update", 0))
            add(f"fine-{label}-align-{align}-once", fields, fine, precise, ("align", align), ("once", 0))
        # Right-to-left layout, and the right and centre alignment it takes.
        add(f"rtl-{label}", {**turn, "height": 100}, ("rtl", 1), centre, precise)
        for align in (2, 6):
            add(f"align-{align}-{label}", {**turn, "height": 100}, centre, precise, ("align", align))
        add(f"fine-rtl-{label}", fields, ("rtl", 1), fine, precise)
        # More anisotropic pages, whose path points separate the scales.
        for page, scale in (("aniso-3-2", (3, 2)), ("aniso-2-3", (2, 3)), ("aniso-3-1", (3, 1))):
            add(f"fine-{page}-{label}", fields, ("page", (16, *scale)), precise)
        # Rules drawn where the pixels show them.
        for rule in ("underline", "strikeout"):
            add(f"{rule}-height-100-{label}", {**turn, "height": 100, rule: 1}, centre, precise)
        # GM_ADVANCED on an isotropic page.
        add(f"advanced-zoom-3-2-{label}", {**turn, "height": 100}, ("zoom", (3, 2)), ("advanced", 0), centre, precise)
    for rule in ("underline", "strikeout"):
        fields = {"height": 100, "escapement": 300, "orientation": 300, rule: 1}
        add(f"{rule}-height-100-escapement-300", fields, centre, precise)
    # The same calls recorded into an enhanced metafile: the text record's
    # bounds and advances, the header's bounds and the current position.
    record = ("record", 0)
    for label, turn in (*apart, ("escapement-300", {"escapement": 300, "orientation": 300})):
        add(f"record-{label}", {**turn, "height": 100}, record, centre, precise)
        add(f"record-transparent-{label}", {**turn, "height": 100}, record, centre, precise, ("transparent", 0))
        add(f"record-fine-{label}", {**turn, "height": 6400}, record, fine, precise)
        for align in (2, 6, 24):
            add(f"record-align-{align}-{label}", {**turn, "height": 100}, record, centre, precise, ("align", align))
        add(f"record-once-{label}", {**turn, "height": 100}, record, centre, precise, ("once", 0))
        add(f"record-extra-{label}", {**turn, "height": 100}, record, centre, precise, ("extra", 3))
        steps = ((40, -6), (30, 4), (20, 0), (40, 8), (20, -4), (40, 0), (30, 2))
        add(f"record-pdy-{label}", {**turn, "height": 100}, record, centre, precise, ("pdy", steps))
        add(
            f"record-advances-{label}",
            {**turn, "height": 100},
            record,
            centre,
            precise,
            ("advances", (40, 30, 20, 40, 20, 40, 30)),
        )
        add(f"record-aniso-{label}", {**turn, "height": 100}, record, ("aniso", (2, 1)), precise)
        add(f"record-bold-italic-{label}", {**turn, "height": 100, "weight": 700, "italic": 1}, record, centre, precise)
    for turn in (900, 1800, 2700):
        add(f"record-orientation-{turn}", {"height": 100, "orientation": turn}, record, centre, precise)
    # GM_COMPATIBLE requested after a world transform on the metafile DC.
    cosine, sine = math.cos(math.radians(30)), math.sin(math.radians(30))
    worlds = (("rotate-30", (cosine, sine, -sine, cosine)), ("scale-2-1", (2, 0, 0, 1)), ("shear", (1, 0, 0.5, 1)))
    turns = (*apart, ("escapement-300", {"escapement": 300, "orientation": 300}), ("upright", {}))
    for world, matrix in worlds:
        for label, turn in turns:
            fields = {**turn, "height": 100}
            add(f"record-compatible-{world}-{label}", fields, record, ("world", matrix), ("compatible", 0), precise)
    # Right-to-left layout is a page reflected across: the same runs on such
    # a page at pixel scale, and RTL with the glyph size and page scale apart.
    for label, turn in apart:
        add(f"page-flip-x-{label}", {**turn, "height": 100}, ("page", (1, -1, 1)), precise)
        add(f"page-flip-x-align-2-{label}", {**turn, "height": 100}, ("page", (1, -1, 1)), precise, ("align", 2))
        add(f"rtl-align-2-{label}", {**turn, "height": 100}, ("rtl", 1), centre, precise, ("align", 2))
        add(f"rtl-height-400-{label}", {**turn, "height": 400}, ("rtl", 1), centre, precise)
        add(f"fine-rtl-height-1600-{label}", {**turn, "height": 1600}, ("rtl", 1), fine, precise)
        # Spacing and the current position on a mirrored DC.
        rtl = ({**turn, "height": 100}, ("rtl", 1), centre)
        add(f"rtl-extra-{label}", *rtl, precise, ("extra", 5))
        add(f"rtl-extra-minus-3-{label}", *rtl, precise, ("extra", -3))
        add(f"rtl-justify-{label}", *rtl, ("text", b"A| AA |Z"), ("justify", (10, 2)))
        add(f"rtl-advances-{label}", *rtl, precise, ("advances", (40, 25, 50, 45, 20, 30, 35)))
        add(f"rtl-update-{label}", *rtl, precise, ("update", 0))
        add(f"record-rtl-{label}", {**turn, "height": 100}, record, ("rtl", 1), centre, precise)
        add(f"record-rtl-extra-{label}", {**turn, "height": 100}, record, ("rtl", 1), centre, precise, ("extra", 5))
        # The bounds GDI records for runs the language pack draws: single
        # glyphs and a pair, a moved reference point, letters alone (which
        # skip the language pack), and the language pack on an unmirrored DC.
        recorded = ({**turn, "height": 100}, record, ("rtl", 1), centre)
        add(f"record-rtl-bar-{label}", *recorded, ("text", b"|"))
        add(f"record-rtl-a-{label}", *recorded, ("text", b"A"))
        add(f"record-rtl-pair-{label}", *recorded, ("text", b"A|"))
        add(f"record-rtl-bar-nudge-{label}", *recorded, ("text", b"|"), ("nudge", (40, 20)))
        add(f"record-rtl-letters-{label}", *recorded, ("text", b"AZBACZA"))
        add(f"record-reading-{label}", {**turn, "height": 100}, record, centre, precise, ("options", 0x80))
        add(f"record-reading-bar-{label}", {**turn, "height": 100}, record, centre, ("text", b"|"), ("options", 0x80))
        trailing_text = ("text", b"A| Z |")
        add(
            f"record-reading-trailing-{label}",
            {**turn, "height": 100},
            record,
            centre,
            trailing_text,
            ("options", 0x80),
        )
        # The same runs recorded aligned, transparent or moving the current
        # position: the whole run, a lone glyph and RTL reading unmirrored.
        variants = (
            ("align-2", (("align", 2),)),
            ("align-6", (("align", 6),)),
            ("align-24", (("align", 24),)),
            ("transparent", (("transparent", 0),)),
            ("once", (("once", 0),)),
            ("align-2-once", (("align", 2), ("once", 0))),
            ("align-6-once", (("align", 6), ("once", 0))),
        )
        for name, extras in variants:
            add(f"record-rtl-{name}-{label}", *recorded, precise, *extras)
            add(f"record-rtl-bar-{name}-{label}", *recorded, ("text", b"|"), *extras)
            add(
                f"record-reading-{name}-{label}",
                {**turn, "height": 100},
                record,
                centre,
                precise,
                ("options", 0x80),
                *extras,
            )
        # Runs the language pack draws, and their recordings, on an
        # anisotropic page, under GM_ADVANCED and under world transforms:
        # the whole run, drawn in parts, and a lone glyph.
        pages = (
            ("aniso-2-1", (("aniso", (2, 1)),)),
            ("advanced", (("advanced", 0), centre)),
            ("advanced-zoom-3-2", (("zoom", (3, 2)), ("advanced", 0))),
            *((f"world-{world}", (("world", matrix),)) for world, matrix in worlds),
        )
        for page, steps in pages:
            for mode, reading in (("reading", (("options", 0x80),)), ("rtl", (("rtl", 1),))):
                for text, run in (("run", precise), ("bar", ("text", b"|"))):
                    fields = {**turn, "height": 100}
                    name = f"lpk-{mode}-{page}-{text}-{label}"
                    if mode == "rtl":
                        add(name, fields, *reading, *steps, run)
                        add(f"record-{name}", fields, record, *reading, *steps, run)
                    else:
                        add(name, fields, *steps, run, *reading)
                        add(f"record-{name}", fields, record, *steps, run, *reading)
        # GDI sends a run to the language pack only when a character needs
        # it: neutrals when the DC's mirroring and the reading order differ,
        # complex characters always; never with character extra or glyphs.
        add(f"rtl-letters-{label}", *rtl, ("text", b"AZBACZA"))
        add(f"rtl-reading-{label}", *rtl, precise, ("options", 0x80))
        add(f"rtl-glyphs-{label}", *rtl, ("glyphs", (0x41, 0x7C, 0x41, 0x41, 0x7C, 0x7C, 0x5A)))
        add(f"reading-{label}", {**turn, "height": 100}, centre, precise, ("options", 0x80))
        add(f"reading-align-{label}", {**turn, "height": 100}, centre, precise, ("align", 0x100))
        add(f"reading-trailing-{label}", {**turn, "height": 100}, centre, ("text", b"A| Z |"), ("options", 0x80))
        # Runs the language pack draws in parts, one per bidirectional level.
        parts = ({**turn, "height": 100}, centre, ("options", 0x80))
        trailing = ("text", b"A| Z |")
        add(f"reading-trailing-height-400-{label}", {**turn, "height": 400}, centre, trailing, ("options", 0x80))
        add(f"fine-reading-trailing-{label}", {**turn, "height": 6400}, fine, trailing, ("options", 0x80))
        for align in (2, 6):
            add(f"reading-trailing-align-{align}-{label}", *parts, trailing, ("align", align))
        add(f"reading-runs-{label}", *parts, ("text", b"|A |Z |"))
        add(f"reading-trailing-advances-{label}", *parts, trailing, ("advances", (40, 25, 50, 45, 20, 30)))
        add(f"reading-trailing-opaque-{label}", *parts, trailing, ("opaque", (300, 100, 420, 200)))
        add(f"reading-trailing-underline-{label}", {**parts[0], "underline": 1}, *parts[1:], trailing)
        add(f"reading-trailing-update-{label}", *parts, trailing, ("update", 0))
        add(f"rtl-trailing-{label}", {**turn, "height": 100}, ("rtl", 1), centre, trailing)
        # Explicit advances in a part of several glyphs read right to left,
        # and in a run of neutrals reordered whole.
        tail, tail_advances = ("text", b"AZ |||"), ("advances", (40, 35, 30, 25, 20, 15))
        add(f"reading-tail-advances-{label}", *parts, tail, tail_advances)
        add(f"reading-neutrals-advances-{label}", *parts, ("text", b"| |"), ("advances", (30, 25, 40)))
        add(f"reading-trailing-strikeout-{label}", {**parts[0], "strikeout": 1}, *parts[1:], trailing)
        add(f"rtl-trailing-update-{label}", {**turn, "height": 100}, ("rtl", 1), centre, trailing, ("update", 0))
        add(f"fine-{rule}-escapement-300", {**fields, "height": 6400}, fine, precise)
    # Reading order on upright runs: trailing neutrals take the paragraph's
    # direction when the language pack lays the run out.
    trailing = ("text", b"A| Z |")
    add("reading-trailing", {"height": 100}, centre, trailing, ("options", 0x80))
    add("reading-align-trailing", {"height": 100}, centre, trailing, ("align", 0x100))
    add("rtl-reading-trailing", {"height": 100}, ("rtl", 1), centre, trailing, ("options", 0x80))
    add("rtl-trailing", {"height": 100}, ("rtl", 1), centre, trailing)
    add("reading-runs", {"height": 100}, centre, ("text", b"|A |Z |"), ("options", 0x80))
    add("fine-reading-trailing", {"height": 6400}, fine, trailing, ("options", 0x80))
    add("reading-trailing-align-2", {"height": 100}, centre, trailing, ("options", 0x80), ("align", 2))
    reading = ({"height": 100}, centre, ("options", 0x80))
    # Upright runs the language pack draws, recorded.
    add("record-rtl-upright", {"height": 100}, ("record", 0), ("rtl", 1), centre, ("text", b"A|AA||Z"))
    add("record-reading-trailing-upright", {"height": 100}, ("record", 0), *reading[1:], trailing)
    add("reading-trailing-advances", *reading, trailing, ("advances", (40, 25, 50, 45, 20, 30)))
    add("reading-tail-advances", *reading, ("text", b"AZ |||"), ("advances", (40, 35, 30, 25, 20, 15)))
    add("reading-neutrals", *reading, ("text", b"| |"))
    add("reading-neutrals-advances", *reading, ("text", b"| |"), ("advances", (30, 25, 40)))
    # Single glyphs on pages reflected across.
    for label, text in (("a", b"A"), ("bar", b"|")):
        for turn in (300, 450, 750):
            for page, scale in (("flip-x", (-1, 1)), ("flip-xy", (-1, -1))):
                fields = {"height": 6400, "orientation": turn}
                add(f"fine-{page}-{label}-orientation-{turn}", fields, ("page", (16, *scale)), ("text", text))
    # Rules along a slanted baseline and the box behind them, read back to
    # 28.4 on the fine page at sizes from 40 pixels, in the default text.
    for height in (640, 960, 1280, 1600):
        for escapement in (300, 450, 3300):
            fields = {"height": height, "escapement": escapement, "orientation": escapement, "underline": 1}
            add(f"fine-underline-escapement-{escapement}-height-{height}", fields, fine)
    slanted = {"height": 640, "escapement": 300, "orientation": 300}
    add("fine-strikeout-escapement-300-height-640", {**slanted, "strikeout": 1}, fine)
    add("fine-styled-escapement-300-height-640", {**slanted, "weight": 700, "underline": 1}, fine)
    add("fine-underline-escapement-300-height-640-precise", {**slanted, "underline": 1}, fine, precise)
    add("fine-bold-escapement-450-height-640", {**slanted, "escapement": 450, "orientation": 450, "weight": 700}, fine)
    for face in LOADED:
        if "Fixed" in face:
            add("fine-fixed-underline-escapement-300-height-640", {**slanted, "face": face, "underline": 1}, fine)
    # Slanted opaque runs on the screen at sizes other than 40 pixels.
    for height in (60, 80, 100, 160):
        for escapement in (300, 450):
            fields = {"height": height, "escapement": escapement, "orientation": escapement}
            add(f"escapement-{escapement}-height-{height}", fields, centre)
    # Rules along a slanted baseline under GM_ADVANCED.
    for height in (40, 100):
        for escapement in (300, 450):
            fields = {"height": height, "escapement": escapement, "orientation": escapement, "underline": 1}
            add(f"advanced-underline-escapement-{escapement}-height-{height}", fields, centre, ("advanced", 0))
    add("fine-advanced-underline-escapement-300-height-640", {**slanted, "underline": 1}, fine, ("advanced", 0))
    # Slanted runs with the reference point moved by 1/16 pixel steps: where
    # each glyph's pixel changes gives its origin's 28.4 fraction. TA_BASELINE
    # leaves out the lift to the baseline.
    sweeps = [
        ("450-height-1600", {"height": 1600, "escapement": 450, "orientation": 450}, ()),
        ("450-height-1600-baseline", {"height": 1600, "escapement": 450, "orientation": 450}, (("align", 24),)),
        ("300-height-2560", {"height": 2560, "escapement": 300, "orientation": 300}, ()),
        ("450-height-2560", {"height": 2560, "escapement": 450, "orientation": 450}, ()),
        ("300-height-2560-baseline", {"height": 2560, "escapement": 300, "orientation": 300}, (("align", 24),)),
    ]
    for face in LOADED:
        if "Fixed" in face:
            sweeps.append(
                ("fixed-450-height-640", {"height": 640, "escapement": 450, "orientation": 450, "face": face}, ())
            )
    for label, fields, extra in sweeps:
        add(f"fine-sweep-{label}", fields, fine, *extra)
        for step in range(1, 16):
            for axis, nudge in (("x", (step, 0)), ("y", (0, step))):
                add(f"fine-sweep-{label}-{axis}-{step}", fields, fine, *extra, ("nudge", nudge))
    # The slanted box's ascent and descent parts apart, and its height across sizes.
    for height in (640, 960, 1280, 1600):
        for escapement in (300, 450):
            fields = {"height": height, "escapement": escapement, "orientation": escapement}
            for align in (8, 24):
                add(f"fine-box-escapement-{escapement}-height-{height}-align-{align}", fields, fine, ("align", align))
    for height in range(704, 1600, 64):
        for escapement in (300, 450):
            fields = {"height": height, "escapement": escapement, "orientation": escapement}
            add(f"fine-box-escapement-{escapement}-height-{height}", fields, fine)
    # Rules along a slanted baseline with alignment, spacing or stretching.
    for escapement in (300, 450):
        ruled = {"height": 640, "escapement": escapement, "orientation": escapement, "underline": 1, "strikeout": 1}
        label = f"escapement-{escapement}"
        for align in (2, 6, 8, 24, 26):
            add(f"fine-ruled-{label}-align-{align}", ruled, fine, ("align", align))
        add(f"fine-ruled-{label}-extra", ruled, fine, ("extra", 80))
        add(f"fine-ruled-{label}-extra-minus", ruled, fine, ("extra", -48))
        add(f"fine-ruled-{label}-justify", ruled, fine, ("text", b"A| AA |Z"), ("justify", (160, 2)))
        add(f"fine-ruled-{label}-advances", ruled, fine, ("advances", [320, 160, 320, 320, 160, 160, 240]))
        add(f"fine-ruled-{label}-width", {**ruled, "width": 200}, fine)
        for page, scale in (("aniso-2-1", (2, 1)), ("aniso-1-2", (1, 2))):
            add(f"fine-ruled-{label}-{page}", ruled, ("page", (16, *scale)))
        add(f"ruled-{label}-align-2", {**ruled, "height": 40}, centre, ("align", 2))
        add(f"ruled-{label}-extra", {**ruled, "height": 40}, centre, ("extra", 3))
    # Slanted boxes on anisotropic pages whose logical units stay finer than
    # 1/16 device pixel on both axes, so GetPath reports exact 28.4 corners.
    for escapement in (300, 450, 600, 3300):
        for ax, ay in ((2, 1), (1, 2)):
            for height in (1280, 2560):
                fields = {"height": height, "escapement": escapement, "orientation": escapement}
                name = f"fine-stretch-escapement-{escapement}-page-{ax}-{ay}-height-{height}"
                add(name, fields, ("page", (32, ax, ay)))
                if height == 1280:
                    for align in (8, 24):
                        add(f"{name}-align-{align}", fields, ("page", (32, ax, ay)), ("align", align))
    # The ascent and descent parts of those boxes apart (TA_BASELINE) across
    # heights, to place GDI's internal turned metrics.
    for escapement in (300, 450):
        for ax, ay in ((2, 1), (1, 2)):
            for height in range(1312, 1632, 32):
                fields = {"height": height, "escapement": escapement, "orientation": escapement}
                name = f"fine-stretch-escapement-{escapement}-page-{ax}-{ay}-height-{height}-align-24"
                add(name, fields, ("page", (32, ax, ay)), ("align", 24))
    # Rules under GM_ADVANCED transforms that turn or stretch the baseline,
    # and on runs turned apart from their escapement when bold or
    # transformed. A world transform scaled by 1/16 keeps GetPath's logical
    # points fine enough to recover exact 28.4 device points.
    ruled = {"height": 640, "underline": 1, "strikeout": 1}
    for label, turn in (("rotate-30", 300), ("rotate-45", 450)):
        c, s = math.cos(math.radians(turn / 10)) / 16, math.sin(math.radians(turn / 10)) / 16
        add(f"fine-world-{label}-ruled", ruled, ("world", (c, s, -s, c)))
        add(
            f"fine-world-{label}-escapement-300-ruled",
            {**ruled, "escapement": 300, "orientation": 300},
            ("world", (c, s, -s, c)),
        )
        add(
            f"fine-world-{label}-escapement-300",
            {"height": 640, "escapement": 300, "orientation": 300},
            ("world", (c, s, -s, c)),
        )
    # Escapement under turning worlds that do not cancel it: styles,
    # alignment, rules at several heights and turns.
    for turn, escapement in ((450, 300), (-300, 300), (200, 700), (450, 1200)):
        c, s = math.cos(math.radians(turn / 10)) / 16, math.sin(math.radians(turn / 10)) / 16
        name = f"fine-world-turn-{turn}-escapement-{escapement}".replace("turn--", "turn-minus-")
        fields = {"height": 640, "escapement": escapement, "orientation": escapement}
        world = ("world", (c, s, -s, c))
        add(f"{name}-plain", fields, world)
        add(f"{name}-bold", {**fields, "weight": 700}, world, ("transparent", 0))
        add(f"{name}-italic", {**fields, "italic": 1}, world, ("transparent", 0))
        add(f"{name}-align-6", fields, world, ("align", 6))
        for height in (640, 800, 1120):
            add(
                f"{name}-ruled-{height}",
                {**fields, "height": height, "underline": 1, "strikeout": 1},
                world,
                ("transparent", 0),
            )
    # Bold under turning worlds: which device pixel the second strike takes.
    for turn in (200, -300):
        c, s = math.cos(math.radians(turn / 10)) / 16, math.sin(math.radians(turn / 10)) / 16
        for net in range(300, 951, 50):
            escapement = net + turn if turn > 0 else net + turn
            label = f"turn-{turn}".replace("turn--", "turn-minus-")
            add(
                f"fine-world-{label}-bold-net-{net}",
                {"height": 640, "weight": 700, "escapement": escapement, "orientation": escapement},
                ("world", (c, s, -s, c)),
                ("transparent", 0),
            )
    for label, matrix in (("stretch-2-1", (2 / 16, 0, 0, 1 / 16)), ("shear", (1 / 16, 0, 0.5 / 16, 1 / 16))):
        add(
            f"fine-world-{label}-escapement-300-ruled",
            {**ruled, "escapement": 300, "orientation": 300},
            ("world", matrix),
        )
    add(
        "fine-advanced-width-escapement-300-ruled",
        {**ruled, "escapement": 300, "orientation": 300, "width": 200},
        fine,
        ("advanced", 0),
    )
    apart = {**ruled, "height": 6400, "orientation": 300}
    add("fine-ruled-orientation-300-bold", {**apart, "weight": 700}, fine, ("transparent", 0))
    add("fine-ruled-orientation-300-width", {**apart, "width": 1600}, fine, ("transparent", 0))
    add("fine-ruled-orientation-300-aniso-2-1", apart, ("page", (16, 2, 1)), ("transparent", 0))
    add("fine-ruled-orientation-300-advanced", apart, fine, ("advanced", 0), ("transparent", 0))
    add(
        "fine-ruled-orientation-300-world-stretch-2-1",
        {**apart, "height": 640},
        ("world", (2 / 16, 0, 0, 1 / 16)),
        ("transparent", 0),
    )
    add(
        "fine-ruled-orientation-300-world-rotate-30",
        {**apart, "height": 640},
        ("world", (0.8660254 / 16, 0.5 / 16, -0.5 / 16, 0.8660254 / 16)),
        ("transparent", 0),
    )
    # Rules along a baseline a 1/16 world transform turns, with spacing,
    # explicit advances, alignment and bold.
    turn = (0.8660254 / 16, 0.5 / 16, -0.5 / 16, 0.8660254 / 16)
    stretch = (2 / 16, 0, 0, 1 / 16)
    for label, matrix in (("rotate-30", turn), ("stretch-2-1-escapement-300", stretch)):
        fields = {**ruled, **({"escapement": 300, "orientation": 300} if "escapement" in label else {})}
        add(f"fine-world-{label}-ruled-extra", fields, ("world", matrix), ("extra", 80))
        add(
            f"fine-world-{label}-ruled-justify", fields, ("world", matrix), ("text", b"A| AA |Z"), ("justify", (160, 2))
        )
        add(
            f"fine-world-{label}-ruled-advances",
            fields,
            ("world", matrix),
            ("advances", [320, 160, 320, 320, 160, 160, 240]),
        )
        add(f"fine-world-{label}-ruled-bold", {**fields, "weight": 700}, ("world", matrix))
        for align in (2, 6):
            add(f"fine-world-{label}-ruled-align-{align}", fields, ("world", matrix), ("align", align))
    # Rules of runs turned apart from the escapement, small enough to show:
    # plain, bold, stretched by a width, under GM_ADVANCED, on stretched
    # pages, and under 1/16 world transforms with and without rules.
    for turn_apart in (300, 450):
        apart = {**ruled, "orientation": turn_apart}
        add(f"fine-ruled-visible-orientation-{turn_apart}", apart, fine, ("transparent", 0))
        add(f"fine-ruled-visible-orientation-{turn_apart}-bold", {**apart, "weight": 700}, fine, ("transparent", 0))
        add(f"fine-ruled-visible-orientation-{turn_apart}-width", {**apart, "width": 160}, fine, ("transparent", 0))
        add(f"fine-ruled-visible-orientation-{turn_apart}-advanced", apart, fine, ("advanced", 0), ("transparent", 0))
        for ax, ay in ((2, 1), (1, 2)):
            for height in (640, 800, 1120):
                add(
                    f"fine-ruled-visible-orientation-{turn_apart}-page-{ax}-{ay}-height-{height}",
                    {**apart, "height": height},
                    ("page", (32, ax, ay)),
                    ("transparent", 0),
                )
        for label, matrix in (("rotate-30", turn), ("stretch-2-1", stretch)):
            add(
                f"fine-world-{label}-orientation-{turn_apart}",
                {"height": 640, "orientation": turn_apart},
                ("world", matrix),
                ("transparent", 0),
            )
            add(f"fine-world-{label}-orientation-{turn_apart}-ruled", apart, ("world", matrix), ("transparent", 0))
    # Output precisions: the face GDI selects for each.
    for precision in range(11):
        add(f"precision-{precision}", {"out_precision": precision})
    # Paired advances (ETO_PDY) for runs turned apart from the escapement.
    pairs = [(320, -48), (240, 32), (160, 0), (320, 64), (160, -32), (320, 0), (240, 16)]
    for label, turn_fields in (
        ("orientation-300", {"orientation": 300}),
        ("orientation-900", {"orientation": 900}),
        ("escapement-300-orientation-750", {"escapement": 300, "orientation": 750}),
    ):
        add(f"fine-pdy-{label}", {"height": 640, **turn_fields}, fine, ("transparent", 0), ("pdy", pairs))
        add(
            f"fine-pdy-{label}-align-2",
            {"height": 640, **turn_fields},
            fine,
            ("transparent", 0),
            ("pdy", pairs),
            ("align", 2),
        )
    add("fine-pdy-escapement-300", {"height": 640, "escapement": 300, "orientation": 300}, fine, ("pdy", pairs))
    add("fine-pdy-plain", {"height": 640}, fine, ("pdy", pairs))
    # Their alignment, current position, rules, stretched pages and scales.
    for label, turn_fields in (
        ("orientation-300", {"orientation": 300}),
        ("escapement-300-orientation-750", {"escapement": 300, "orientation": 750}),
        ("escapement-300", {"escapement": 300, "orientation": 300}),
    ):
        fields = {"height": 640, **turn_fields}
        add(f"fine-pdy-{label}-align-6", fields, fine, ("transparent", 0), ("pdy", pairs), ("align", 6))
        add(f"fine-pdy-{label}-align-24", fields, fine, ("transparent", 0), ("pdy", pairs), ("align", 24))
        add(f"fine-pdy-{label}-update", fields, fine, ("transparent", 0), ("pdy", pairs), ("update", 0))
        add(
            f"fine-pdy-{label}-update-align-2",
            fields,
            fine,
            ("transparent", 0),
            ("pdy", pairs),
            ("update", 0),
            ("align", 2),
        )
        add(
            f"fine-pdy-{label}-ruled",
            {**fields, "underline": 1, "strikeout": 1},
            fine,
            ("transparent", 0),
            ("pdy", pairs),
        )
        add(f"fine-pdy-{label}-opaque-align-2", fields, fine, ("pdy", pairs), ("align", 2))
        add(
            f"pdy-{label}-page-2-1",
            {"height": 40, **turn_fields},
            ("page", (1, 2, 1)),
            ("transparent", 0),
            ("pdy", [(dx // 16, dy // 16) for dx, dy in pairs]),
        )
        add(
            f"pdy-{label}-advanced-1-5",
            {"height": 40, **turn_fields},
            ("world", (1.5, 0.0, 0.0, 1.5)),
            ("transparent", 0),
            ("pdy", [(dx // 16, dy // 16) for dx, dy in pairs]),
        )
    # Simulated bold above 80 pixels, where the strikes move apart.
    for height in (81, 88, 96, 100, 112, 120, 140, 160, 200, -81, -100):
        add(f"bold-height-{height}", {"weight": 700, "height": height})
    for weight in (600, 900):
        add(f"weight-{weight}-height-160", {"weight": weight, "height": 160})
    add("bold-height-160-escapement-900", {"weight": 700, "height": 160, "escapement": 900, "orientation": 900}, centre)
    for face in LOADED:
        key = face.removeprefix("Pillow WMF Vector").strip().lower() or "ansi"
        for height in (0, 40, 57):
            add(f"{key}-height-{height}", {"face": face, "height": height})
        add(f"{key}-width-13", {"face": face, "width": 13})
    for face in SYSTEM_FACES:
        for height in (0, 40, -32):
            add(f"system-{face.lower()}-height-{height}", {"face": face, "height": height, "charset": 255})
        for height in (40, 57, 120):
            decorated = {"face": face, "height": height, "charset": 255, "underline": 1, "strikeout": 1}
            add(f"system-{face.lower()}-decorated-{height}", decorated)
    return result


def describe_system_fonts():
    """Header fields and stroke statistics of Windows' own vector fonts; no glyph data."""
    root = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    for name in ("modern.fon", "roman.fon", "script.fon"):
        path = root / name
        if not path.exists():
            print(f"system {name}: missing", flush=True)
            continue
        data = path.read_bytes()
        try:
            resources = fon_resources(data)
        except Exception as error:  # noqa: BLE001 - logged for the record.
            print(f"system {name}: unreadable {error!a}", flush=True)
            continue
        ne = int.from_bytes(data[0x3C:0x40], "little")
        # The module description: the first entry of the non-resident name table.
        table = int.from_bytes(data[ne + 0x2C : ne + 0x30], "little")
        description = data[table + 1 : table + 1 + data[table]] if table < len(data) else b""
        print(f"system {name}: resources={len(resources)} description={description!a}", flush=True)
        header = unpack_from("<2sBBHHIHHHHIIHHHHHHHHIHHHBBHHHH", data, ne)
        print(f"system {name}: ne={header[1:]} length={len(data)}", flush=True)
        position = ne + header[16]
        shift = int.from_bytes(data[position : position + 2], "little")
        position += 2
        while kind := int.from_bytes(data[position : position + 2], "little"):
            count = int.from_bytes(data[position + 2 : position + 4], "little")
            entries = [unpack_from("<HHHH", data, position + 8 + 12 * i) for i in range(count)]
            print(f"system {name}: shift={shift} type=0x{kind:04X} entries={entries}", flush=True)
            position += 8 + 12 * count
        for index, resource in enumerate(resources):
            padded = resource if len(resource) >= 118 else resource + bytes(118 - len(resource))
            header = dict(zip(HEADER_FIELDS, unpack_from(HEADER, padded), strict=True))
            fields = " ".join(f"{key}={value}" for key, value in header.items() if key != "copyright")
            print(f"system {name}[{index}]: length={len(resource)} {fields}", flush=True)
            try:
                font = read_fnt(resource)
            except Exception as error:  # noqa: BLE001 - logged for the record.
                print(f"system {name}[{index}]: undecoded {error!a}", flush=True)
                continue
            glyphs = font.glyphs or ()
            points = [point for glyph in glyphs for stroke in glyph.strokes for point in stroke]
            base = header["bits_offset"]
            entries = [
                unpack_from("<HH", resource, (117 if header["version"] == 0x100 else 118) + 4 * code)
                for code in range(font.last_char - font.first_char + 2)
            ]
            beyond = [
                (font.first_char + code, max(p[0] for s in g.strokes for p in s) - g.width)
                for code, g in enumerate(glyphs)
                if g.strokes and max(p[0] for s in g.strokes for p in s) >= g.width
            ]
            starts = [base + offset for offset, _ in entries]
            pieces = [resource[a:b] for a, b in zip(starts, starts[1:], strict=False)]
            pen_ups = [piece.count(b"\x80") for piece in pieces]
            print(
                f"system {name}[{index}]: odd_offsets={sum(o % 2 for o, _ in entries)}/{len(entries)}"
                f" odd_lengths={sum(len(p) % 2 for p in pieces)} empty={sum(not p for p in pieces)}"
                f" lengths={min(map(len, pieces))}..{max(map(len, pieces))}"
                f" ends_pen_up={sum(p[-1:] == b'\x80' for p in pieces)}"
                f" double_pen_up={sum(b'\x80\x80' in p for p in pieces)}"
                f" pen_ups={min(pen_ups)}..{max(pen_ups)}"
                f" moves_per_stroke_min={min((len(s) for g in glyphs for s in g.strokes), default=0)}"
                f" between_face_and_bits={resource[header['face_offset'] : base].split(b'\0', 1)[1]!a}"
                f" after_data={resource[header['size'] :][:4]!a}",
                flush=True,
            )
            print(
                f"system {name}[{index}]: sentinel={entries[-1]}"
                f" mean_width={sum(g.width for g in glyphs) / len(glyphs):.3f} at_or_past_width={beyond}",
                flush=True,
            )
            first_moves = []
            table = 117 if header["version"] == 0x100 else 118
            step = 2 if header["pixel_width"] else 4
            for code in range(font.last_char - font.first_char + 1):
                offset = int.from_bytes(resource[table + code * step : table + code * step + 2], "little")
                first_moves.append(resource[base + offset] if base + offset < len(resource) else None)
            print(
                f"system {name}[{index}]: glyphs={len(glyphs)} strokes={sum(len(g.strokes) for g in glyphs)}"
                f" x={min(p[0] for p in points)}..{max(p[0] for p in points)}"
                f" y={min(p[1] for p in points)}..{max(p[1] for p in points)}"
                f" widths={min(g.width for g in glyphs)}..{max(g.width for g in glyphs)}"
                f" pen_up_first={sum(1 for b in first_moves if b == 0x80)}/{len(first_moves)}"
                f" beyond_advance={sum(1 for g in glyphs if any(p[0] > g.width for s in g.strokes for p in s))}",
                flush=True,
            )


def split_fnt(font):
    """A proportional version 1.0 vector FNT as (header fields, table entries, face, glyph data)."""
    header = dict(zip(HEADER_FIELDS, unpack_from(HEADER, font + b"\0"), strict=True))
    count = header["last_char"] - header["first_char"] + 2
    entries = [unpack_from("<HH", font, 117 + 4 * index) for index in range(count)]
    face = font[header["face_offset"] :].split(b"\0", 1)[0]
    data = font[header["bits_offset"] : header["bits_offset"] + entries[-1][0]]
    return header, entries, face, data


def assemble(header, entries, face, data):
    """A version 1.0 FNT laid out as Windows' vector fonts are."""
    header = dict(header)
    table = b"".join(pack("<HH", *entry) for entry in entries)
    header["face_offset"] = 117 + len(table)
    header["bits_offset"] = (header["face_offset"] + len(face) + 2) & ~1
    header["size"] = header["bits_offset"] + len(data)
    fields = pack(HEADER, *(header[field] for field in HEADER_FIELDS))[:117]
    return (fields + table + face + b"\0").ljust(header["bits_offset"], b"\0") + data


STEP_FIELDS = (
    "copyright",
    "points",
    "vertical_resolution",
    "horizontal_resolution",
    "ascent",
    "internal_leading",
    "external_leading",
    "charset",
    "pixel_height",
    "pitch_and_family",
    "default_char",
    "break_char",
)


def proportional_experiments(directory):
    """Log which steps from Windows' Modern towards our proportional font native GDI still loads.

    The fonts are assembled on the runner from Windows' file and removed
    after; they are not saved with the observations.
    """
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    add = bind(gdi, "AddFontResourceExW", ctypes.c_int, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    remove = bind(gdi, "RemoveFontResourceExW", wintypes.BOOL, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    real = (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/modern.fon").read_bytes()
    theirs = split_fnt(fon_resources(real)[0][: int.from_bytes(fon_resources(real)[0][2:6], "little")])
    ours = split_fnt(vector_fnt_bytes(empty=b""))
    header, entries, _, data = theirs
    steps = {"renamed": (dict(header), entries, data)}
    mixed = dict(header)
    for field in STEP_FIELDS:
        steps[f"field-{field}"] = ({**header, field: ours[0][field]}, entries, data)
        mixed[field] = ours[0][field]
    steps["header"] = (mixed, entries, data)
    our_widths = [(offset, width) for (offset, _), (_, width) in zip(entries, ours[1], strict=True)]
    widened = {**mixed, "maximum_width": ours[0]["maximum_width"], "average_width": ours[0]["average_width"]}
    steps["header-widths"] = (widened, our_widths, data)
    steps["header-widths-data"] = (widened, ours[1], ours[3])
    steps["their-header-our-data"] = (
        {**header, "maximum_width": ours[0]["maximum_width"], "pixel_height": ours[0]["pixel_height"]},
        ours[1],
        ours[3],
    )
    steps["ours-reassembled"] = (ours[0], ours[1], ours[3])
    # Windows' glyph data with ours for one code at a time.
    first = header["first_char"]

    def glyph_data(font, code):
        (start, _), (end, _) = font[1][code - first], font[1][code - first + 1]
        return font[3][start:end]

    for label in [label for label in steps if label == "renamed" or label.startswith("field-")]:
        del steps[label]
    for label, (fields, table, glyphs) in steps.items():
        face = b"PWV " + label.encode()[:27]
        path = directory / f"step-{label}.fon"
        path.write_bytes(fon_bytes([assemble(fields, table, face, glyphs)], module="PWV Step"))
        count = add(str(path), 0x10, None)
        print(f"step {label}: fonts={count}", flush=True)
        if count:
            remove(str(path), 0x10, None)


def main():
    global PRIMARY, LOADED
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    describe_system_fonts()
    with tempfile.TemporaryDirectory() as scratch:
        proportional_experiments(Path(scratch))
    modules = []
    for name, data in vector_modules().items():
        path = args.output / name
        path.write_bytes(data)
        modules.append(path)
    with optional_fonts(modules) as fonts:
        loaded = {Path(path).name for path in fonts.loaded}
        LOADED = tuple(face for face, name in zip(VARIANTS, vector_modules(), strict=True) if name in loaded)
        preferred = [face for face in PREFERENCE if face in LOADED]
        PRIMARY = preferred[0] if preferred else FAMILY
        print(f"primary face={PRIMARY!a} loaded={LOADED!a}", flush=True)
        with reference_surface(*SIZE) as (gdi, dc, _):
            for family in (*VARIANTS, *SYSTEM_FACES):
                enumerate_strikes(gdi, dc, family)
        for name, (fields, setup) in cases().items():
            with reference_surface(*SIZE) as (gdi, dc, bits):
                measure(gdi, dc, bits, name, fields, setup, args.output)


def measure(gdi, dc, bits, name, fields, setup, output):
    ptr = ctypes.c_void_p
    integer = ctypes.c_int
    api = lambda *signature: bind(gdi, *signature)  # noqa: E731
    create_font = api("CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
    select = api("SelectObject", ptr, ptr, ptr)
    delete_object = api("DeleteObject", wintypes.BOOL, ptr)
    face = api("GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
    metrics = api("GetTextMetricsW", wintypes.BOOL, ptr, ctypes.POINTER(TextMetric))
    char_width = api("GetCharWidth32W", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ctypes.POINTER(integer))
    char_width_float = api(
        "GetCharWidthFloatW", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_float)
    )
    extent_ex = api(
        "GetTextExtentExPointW",
        wintypes.BOOL,
        ptr,
        ctypes.c_wchar_p,
        integer,
        integer,
        ptr,
        ctypes.POINTER(integer),
        ctypes.POINTER(wintypes.SIZE),
    )
    ext_text_out = api(
        "ExtTextOutW",
        wintypes.BOOL,
        ptr,
        integer,
        integer,
        wintypes.UINT,
        ctypes.POINTER(wintypes.RECT),
        ctypes.c_wchar_p,
        wintypes.UINT,
        ctypes.POINTER(integer),
    )
    set_bk_color = api("SetBkColor", wintypes.DWORD, ptr, wintypes.DWORD)
    set_bk_mode = api("SetBkMode", integer, ptr, integer)
    set_text_color = api("SetTextColor", wintypes.DWORD, ptr, wintypes.DWORD)
    set_rop2 = api("SetROP2", integer, ptr, integer)
    create_pen = api("CreatePen", ptr, integer, integer, wintypes.DWORD)
    create_hatch = api("CreateHatchBrush", ptr, integer, wintypes.DWORD)
    set_viewport = api("SetViewportExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
    set_window = api("SetWindowExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
    set_viewport_origin = api("SetViewportOrgEx", wintypes.BOOL, ptr, integer, integer, ptr)
    graphics_mode = api("SetGraphicsMode", integer, ptr, integer)
    set_layout = api("SetLayout", wintypes.DWORD, ptr, wintypes.DWORD)
    world = api("SetWorldTransform", wintypes.BOOL, ptr, ctypes.POINTER(XForm))
    set_text_align = api("SetTextAlign", wintypes.UINT, ptr, wintypes.UINT)
    character_extra = api("SetTextCharacterExtra", integer, ptr, integer)
    justification = api("SetTextJustification", wintypes.BOOL, ptr, integer, integer)
    move_to = api("MoveToEx", wintypes.BOOL, ptr, integer, integer, ptr)
    current_position = api("GetCurrentPositionEx", wintypes.BOOL, ptr, ctypes.POINTER(wintypes.POINT))
    begin_path = api("BeginPath", wintypes.BOOL, ptr)
    end_path = api("EndPath", wintypes.BOOL, ptr)
    abort_path = api("AbortPath", wintypes.BOOL, ptr)
    get_path = api("GetPath", integer, ptr, ptr, ptr, integer)
    create_emf = api("CreateEnhMetaFileW", ptr, ptr, ctypes.c_wchar_p, ctypes.POINTER(wintypes.RECT), ctypes.c_wchar_p)
    play_emf = api("PlayEnhMetaFile", wintypes.BOOL, ptr, ptr, ctypes.POINTER(wintypes.RECT))
    close_emf = api("CloseEnhMetaFile", ptr, ptr)
    emf_bits = api("GetEnhMetaFileBits", wintypes.UINT, ptr, wintypes.UINT, ptr)
    delete_emf = api("DeleteEnhMetaFile", wintypes.BOOL, ptr)
    recording = any(kind == "record" for kind, _ in setup)
    surface = dc
    if recording:
        # The same calls on a metafile DC that refers to the probe's surface,
        # its picture frame the surface itself, so that playing it back onto
        # the whole surface maps it one to one.
        caps = api("GetDeviceCaps", integer, ptr, integer)
        frame = wintypes.RECT(
            0,
            0,
            round(SIZE[0] * caps(dc, 4) * 100 / caps(dc, 8)),  # HORZSIZE, HORZRES
            round(SIZE[1] * caps(dc, 6) * 100 / caps(dc, 10)),  # VERTSIZE, VERTRES
        )
        dc = check(create_emf(dc, None, ctypes.byref(frame), None), "CreateEnhMetaFileW")
        set_map_mode = api("SetMapMode", integer, ptr, integer)
        check(set_map_mode(dc, 8), "SetMapMode")  # MM_ANISOTROPIC, as the surface.
        check(set_window(dc, *SIZE, None), "SetWindowExtEx")
        check(set_viewport(dc, *SIZE, None), "SetViewportExtEx")
    origin, advances, codes, indices = ORIGIN, None, TEXT, None
    alignment, update, options, rectangle, draws = 0, False, 0, None, 2
    spacing, objects, notes = [], [], ""
    for kind, value in setup:
        if kind == "zoom":
            numerator, denominator = value
            check(set_window(dc, SIZE[0] * denominator, SIZE[1] * denominator, None), "SetWindowExtEx")
            check(set_viewport(dc, SIZE[0] * numerator, SIZE[1] * numerator, None), "SetViewportExtEx")
            origin = tuple(v * denominator // numerator for v in ORIGIN)
        elif kind == "aniso":
            sx, sy = value
            check(set_window(dc, SIZE[0], SIZE[1], None), "SetWindowExtEx")
            check(set_viewport(dc, SIZE[0] * sx, SIZE[1] * sy, None), "SetViewportExtEx")
            origin = (ORIGIN[0] // sx, ORIGIN[1] // sy)
        elif kind == "world":
            check(graphics_mode(dc, 2), "SetGraphicsMode")
            m11, m12, m21, m22 = value
            x, y = CENTRE
            transform = XForm(m11, m12, m21, m22, x - (m11 * x + m21 * y), y - (m12 * x + m22 * y))
            check(world(dc, ctypes.byref(transform)), "SetWorldTransform")
            origin = CENTRE
        elif kind == "advanced":
            check(graphics_mode(dc, 2), "SetGraphicsMode")
        elif kind == "compatible":
            # Whether GM_COMPATIBLE is accepted with the world transform set.
            notes += f" compatible={graphics_mode(dc, 1)}"
        elif kind == "flip":
            sx, sy = value
            check(set_window(dc, SIZE[0], SIZE[1], None), "SetWindowExtEx")
            check(set_viewport(dc, sx * SIZE[0], sy * SIZE[1], None), "SetViewportExtEx")
            check(set_viewport_origin(dc, SIZE[0] if sx < 0 else 0, SIZE[1] if sy < 0 else 0, None), "SetViewportOrgEx")
            origin = CENTRE
        elif kind == "centre":
            origin = CENTRE
        elif kind == "fine":
            check(set_window(dc, SIZE[0] * value, SIZE[1] * value, None), "SetWindowExtEx")
            check(set_viewport(dc, SIZE[0], SIZE[1], None), "SetViewportExtEx")
            origin = (CENTRE[0] * value, CENTRE[1] * value)
        elif kind == "page":
            # A window ``n`` times the viewport, which scales or reflects each
            # axis, with the device centre as the reference point.
            n, sx, sy = value
            check(set_window(dc, SIZE[0] * n, SIZE[1] * n, None), "SetWindowExtEx")
            check(set_viewport(dc, SIZE[0] * sx, SIZE[1] * sy, None), "SetViewportExtEx")
            corner = (SIZE[0] if sx < 0 else 0, SIZE[1] if sy < 0 else 0)
            check(set_viewport_origin(dc, *corner, None), "SetViewportOrgEx")
            origin = tuple((c - o) * n // k for c, o, k in zip(CENTRE, corner, (sx, sy), strict=True))
        elif kind == "nudge":
            origin = (origin[0] + value[0], origin[1] + value[1])
        elif kind == "rtl":
            check(set_layout(dc, value) != 0xFFFFFFFF, "SetLayout")
        elif kind == "once":
            update, draws = True, 1
        elif kind == "record":
            pass
        elif kind == "align":
            alignment = value
        elif kind == "update":
            update = True
        elif kind == "advances":
            advances = value
        elif kind == "pdy":
            # ETO_PDY: each glyph's advance as an (x, y) pair.
            advances = [step for pair in value for step in pair]
            options |= 0x2000
        elif kind == "options":
            options |= value
        elif kind == "text":
            codes = value
        elif kind == "glyphs":
            indices = value
        elif kind == "transparent":
            set_bk_mode(dc, 1)
        elif kind == "colour":
            set_text_color(dc, value)
        elif kind == "rop2":
            set_rop2(dc, value)
        elif kind == "pen":
            style, width, colour = value
            objects.append(check(create_pen(style, width, colour), "CreatePen"))
            select(dc, objects[-1])
        elif kind == "brush":
            hatch, colour = value
            objects.append(check(create_hatch(hatch, colour), "CreateHatchBrush"))
            select(dc, objects[-1])
        elif kind in ("clip", "opaque"):
            options |= ETO_CLIPPED if kind == "clip" else ETO_OPAQUE
            rectangle = wintypes.RECT(*value)
        else:
            spacing.append((kind, value))
    request = LogFont(weight=400, face=PRIMARY)
    for field, setting in fields.items():
        setattr(request, field, setting)
    oem = VARIANTS.get(request.face, {}).get("charset") == 255 or request.face in SYSTEM_FACES
    text = codes.decode("cp437" if oem else "cp1252", "replace")
    font = check(create_font(ctypes.byref(request)), "CreateFontIndirectW")
    previous = check(select(dc, font), "SelectObject")
    try:
        for kind, value in spacing:
            if kind == "extra":
                character_extra(dc, value)
            else:
                check(justification(dc, *value), "SetTextJustification")
        if alignment or update:
            set_text_align(dc, alignment | (TA_UPDATECP if update else 0))
        if update:
            check(move_to(dc, *origin, None), "MoveToEx")
        selected = ctypes.create_unicode_buffer(64)
        check(face(dc, len(selected), selected), "GetTextFaceW")
        metric = TextMetric()
        check(metrics(dc, ctypes.byref(metric)), "GetTextMetricsW")
        widths, float_widths = [], []
        for code in CHARACTERS:
            width = integer()
            check(char_width(dc, code, code, ctypes.byref(width)), "GetCharWidth32W")
            widths.append(width.value)
            exact = ctypes.c_float()
            float_widths.append(
                round(exact.value, 4) if char_width_float(dc, code, code, ctypes.byref(exact)) else None
            )
        partial = (integer * len(text))()
        whole = wintypes.SIZE()
        check(extent_ex(dc, text, len(text), 0, None, partial, ctypes.byref(whole)), "GetTextExtentExPointW")
        drawn = "".join(map(chr, indices)) if indices is not None else text
        if indices is not None:
            options |= 0x10  # ETO_GLYPH_INDEX
        spaced = (integer * len(advances))(*advances) if advances else None

        def draw():
            ok = True
            for _ in range(draws if update else 1):
                ok = ext_text_out(
                    dc, *origin, options, ctypes.byref(rectangle) if rectangle else None, drawn, len(drawn), spaced
                )
            return ok

        set_bk_color(dc, 0xC0C0C0)
        check(draw(), "ExtTextOutW")
        position = ""
        if update:
            point = wintypes.POINT()
            check(current_position(dc, ctypes.byref(point)), "GetCurrentPositionEx")
            position = f" position={(point.x, point.y)}"
        if recording:
            select(dc, previous)
            emf = check(close_emf(dc), "CloseEnhMetaFile")
            try:
                size = emf_bits(emf, 0, None)
                data = (ctypes.c_ubyte * size)()
                emf_bits(emf, size, data)
                # The metafile, and what PlayEnhMetaFile draws of it.
                played = play_emf(surface, emf, ctypes.byref(wintypes.RECT(0, 0, *SIZE)))
                check(api("GdiFlush", wintypes.BOOL)(), "GdiFlush")
            finally:
                delete_emf(emf)
            notes += f" played={played}"
            expected = fields.get("face", PRIMARY)
            if expected == selected.value and expected not in SYSTEM_FACES:
                (output / f"{name}.emf").write_bytes(bytes(data))
                capture(bits, *SIZE).save(output / f"{name}.png")
            print(f"{name}: face={selected.value!a} {describe_recording(bytes(data))}{position}{notes}", flush=True)
            return
        image = capture(bits, *SIZE)
        expected = fields.get("face", PRIMARY)
        substituted = "" if expected == selected.value else " SUBSTITUTED"
        system = expected in SYSTEM_FACES
        # Never keep a picture of a Windows face the run fell back to.
        if not system and not substituted:
            image.save(output / f"{name}.png")
        # The path the same call adds to a bracket, in logical coordinates.
        path = ""
        if not update:
            check(begin_path(dc), "BeginPath")
            drew = draw()
            check(end_path(dc), "EndPath")
            count = get_path(dc, None, None, 0) if drew else f"failed-{ctypes.get_last_error()}"
            if isinstance(count, int) and count > 0:
                points = (wintypes.POINT * count)()
                types = (ctypes.c_ubyte * count)()
                get_path(dc, points, types, count)
                shown = [(p.x, p.y, t) for p, t in zip(points, types, strict=True)]
                # Of Windows' faces only the decoration rules, which end the path.
                shown = shown[-8:] if system else shown[:MAX_PATH_POINTS]
                path = f" path={count}:{shown}"
            else:
                path = f" path={count}"
            abort_path(dc)
        dark = image.convert("L").point(lambda v: 255 if v < 128 else 0)
        marked = image.convert("L").point(lambda v: 255 if v < 250 else 0)
        print(
            f"{name}: face={selected.value!a}{substituted} {metric.describe()}"
            f" widths={dict(zip((f'{c:02X}' for c in CHARACTERS), widths, strict=True))}"
            f" float_widths={float_widths} extent={(whole.cx, whole.cy)} text={drawn!a}"
            f" partial={list(partial)}{position} ink={dark.getbbox()} marked={marked.getbbox()}{path}",
            flush=True,
        )
    finally:
        if not recording:
            select(dc, previous)
        delete_object(font)
        for handle in objects:
            delete_object(handle)


def describe_recording(data):
    """The header's bounds, each text record's bounds, reference, options and advances, and every record type."""
    header = unpack_from("<4i", data, 8)
    texts, kinds, offset = [], [], 0
    while offset < len(data):
        kind, size = unpack_from("<II", data, offset)
        kinds.append(kind)
        if kind == 84:  # EMR_EXTTEXTOUTW
            bounds = unpack_from("<4i", data, offset + 8)
            x, y, count, _, flags = unpack_from("<2i3I", data, offset + 36)
            dx_offset = unpack_from("<I", data, offset + 72)[0]
            pairs = 2 if flags & 0x2000 else 1
            dx = list(unpack_from(f"<{count * pairs}i", data, offset + dx_offset)) if dx_offset else []
            texts.append(f"{list(bounds)}@{(x, y)}/{flags:#x}:{dx}")
        offset += size
    return f"header={list(header)} records={texts} kinds={kinds}"


if __name__ == "__main__":
    main()
