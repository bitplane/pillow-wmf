"""Every call that changes the DC's state, valid and not, when drawing and when recording.

``state_calls.json.gz`` holds what Windows made of the cases in ``scripts/state_call_cases.py``: what each call
changed on a DC that records and on one that draws, the records, and the rows of a 128-pixel picture.
"""

import gzip
import json
import math
import runpy
import struct
from dataclasses import fields, replace
from pathlib import Path

import pytest
from test_emf_recorder import defined_bytes, text_font, without_frame

from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.constants import GM_COMPATIBLE, MM_ANISOTROPIC, MM_TEXT, PS_GEOMETRIC, R2_WHITE, WHITEONBLACK
from pillow_wmf.emf import Recorder
from pillow_wmf.font import FontFace
from pillow_wmf.gdi import InvalidOperation
from pillow_wmf.mapping import Mapping
from pillow_wmf.objects import RegionGeometry
from pillow_wmf.raster import RasterContext
from pillow_wmf.raster_state import STATE_CALLS, DrawingState
from pillow_wmf.text import FontCollection

SCRIPT = runpy.run_path(str(Path(__file__).parents[3] / "scripts/state_call_cases.py"))
CASES, TEXTS, parse, sequence = (SCRIPT[name] for name in ("CASES", "TEXTS", "parse", "sequence"))
FILES = Path(__file__).parents[2] / "fonts"
FONTS = FontCollection(
    [
        *(FontFace.from_path(FILES / f"{name}.ttf") for name in ("layout", "encoding")),
        *(face for name in ("raster", "vector") for face in BitmapFontFace.from_path(FILES / f"{name}.fon")),
    ]
)
NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("state_calls.json.gz").read_bytes()))
WRAPPING = 21474836  # Pixels, beyond which the frame of Windows is another one. Ours stays at the ends of the range.


def pairs(values):
    return list(zip(values[::2], values[1::2], strict=True))


def perform(dc, case):
    """Make the calls of a case, and yield after each."""

    def text(characters, font):
        def call(x, y):
            text_font(dc, **font)
            dc.ext_text_out(x, y, characters)

        return call

    def clip_twice(left, top, right, bottom):
        dc.begin_path()
        for _ in range(2):
            dc.polygon([(left, top), (right, top), (right, bottom), (left, bottom)])
        dc.end_path()
        dc.select_clip_path(5)

    calls = {
        "pen": lambda width: dc.select_object(dc.create_pen(0, width, 0xFF)),
        "geometric_pen": lambda width, style: dc.select_object(
            dc.ext_create_pen(style=PS_GEOMETRIC | style, width=width, color=0)
        ),
        "no_pen": lambda: dc.select_object(dc.get_stock_object(8)),
        "brush": lambda color: dc.select_object(dc.create_brush(0, color, 0)),
        **{name: text(*drawn) for name, drawn in TEXTS.items()},
        "clip_twice": clip_twice,
        "fill_region": lambda *box: dc.fill_region(dc.create_region(RegionGeometry((box,))), dc.get_stock_object(4)),
        "polygon": lambda *points: dc.polygon(pairs(points)),
        "poly_bezier": lambda *points: dc.poly_bezier(pairs(points)),
        "set_text_justification": lambda extra, count: dc.set_text_justification(count, extra),
    }
    for name, arguments in parse(case):
        try:
            (calls.get(name) or getattr(dc, name))(*arguments)
        except InvalidOperation:
            assert name == "restore_dc"  # There is no such save. Windows returns 0.
        yield name


def settings(state):
    """The state as the getters of GDI have it, but for colours and modes, which are kept as drawing uses them."""
    mapping, adjustment = state.mapping, state.color_adjustment
    window, viewport = mapping.extents
    return {
        "map_mode": mapping.mode,
        "graphics_mode": mapping.graphics_mode,
        "layout": mapping.layout & 0xFFFFFFFF,
        "window_origin": list(mapping.window_origin),
        "viewport_origin": list(mapping.viewport_origin),
        "window_extent": list(window),
        "viewport_extent": list(viewport),
        "world": list(mapping.world),
        "polygon_fill_mode": state.polygon_fill_mode,
        "rop2": state.rop2,
        "stretch_mode": state.stretch_mode,
        "background_mode": state.background_mode & 0xFFFFFFFF,
        "background_color": state.background_color,
        "text_color": state.text_color,
        "text_alignment": state.text_state.alignment & 0xFFFFFFFF,
        "text_character_extra": state.text_state.character_extra & 0xFFFFFFFF,
        "arc_direction": state.arc_direction,
        "miter_limit": state.miter_limit,
        "brush_origin": list(state.brush_origin),
        "color_adjustment": [
            24,
            adjustment.flags,
            adjustment.illuminant,
            *adjustment.gamma,
            adjustment.black,
            adjustment.white,
            adjustment.contrast,
            adjustment.brightness,
            adjustment.colorfulness,
            adjustment.tint,
        ],
    }


def as_drawn(name, value):
    """What a getter returned, as ``settings`` has it."""
    if name not in ("polygon_fill_mode", "rop2", "stretch_mode", "background_color", "text_color"):
        return value
    state = DrawingState(Mapping())
    getattr(state, f"set_{name}")(value)
    return getattr(state, name)


@pytest.mark.parametrize("side, context", [("recording", Recorder), ("drawing", RasterContext)])
def test_each_call_changes_what_it_changes_on_windows(side, context):
    for case, native in NATIVE.items():
        dc = Recorder(fonts=FONTS) if context is Recorder else RasterContext(128, 128, fonts=FONTS)
        expected = settings(dc._state)
        for name, changes in zip(perform(dc, case), native[side], strict=True):
            if name in STATE_CALLS or name in ("save_dc", "restore_dc"):
                expected |= {key: as_drawn(key, value) for key, value in changes.items()}
                assert repr(settings(dc._state)) == repr(expected), (name, case)  # repr, for a limit that is NaN


def recorded(case, **options):
    dc = Recorder(fonts=FONTS, **options)
    for _ in perform(dc, case):
        pass
    return dc.to_bytes()


def rows(image):
    """The picture's rows, as runs of a colour that is not white."""
    image = image.convert("RGB")
    rows, pixels = [], image.load()
    for y in range(image.height):
        runs, x = [], 0
        while x < image.width:
            start, color = x, pixels[x, y]
            while x < image.width and pixels[x, y] == color:
                x += 1
            if color != (255, 255, 255):
                runs.append(f"{start}-{x}#{bytes(color).hex()}")
        if runs:
            rows.append(f"{y}:{','.join(runs)}")
    return " ".join(rows)


def drawn(case):
    dc = RasterContext(128, 128, fonts=FONTS)
    for _ in perform(dc, case):
        pass
    return rows(dc.image)


def test_the_cases_are_those_windows_ran():
    assert list(NATIVE) == [case for case in CASES if "set_icm_mode" not in case]  # We have no such call.


def test_records_are_those_windows_writes():
    different = set()
    for number, case in enumerate(CASES):
        if case not in NATIVE:
            continue
        native = defined_bytes(bytes.fromhex(NATIVE[case]["records"]))
        ours = recorded(case)
        if max(map(abs, struct.unpack_from("<4i", native, 8))) > WRAPPING:
            ours, native = without_frame(ours), without_frame(native)
        if ours != native:
            different.add(number)
    assert not different


def test_pictures_are_those_windows_draws():
    different = {number for number, case in enumerate(CASES) if case in NATIVE and drawn(case) != NATIVE[case]["drawn"]}
    assert not different


def test_every_state_call_is_in_the_random_sequences():
    assert set(SCRIPT["ARGUMENTS"]) == STATE_CALLS | {"save_dc", "restore_dc"}


def test_drawing_and_recording_keep_the_same_state():
    # How far lines have come along the pen's style only matters where they are drawn, and shapes use the transform at
    # other times: see test_position_calls.py.
    apart = {"mapping", "palette", "dash", "current", "transform_changed", "inverted", "drawn_pen", "realized_fonts"}
    names = [field.name for field in fields(DrawingState) if field.name not in apart]
    for seed in range(1000, 1060):
        case = sequence(seed, 40)
        sides = Recorder(), RasterContext(1024, 768)
        sides[1]._state = replace(sides[1]._state, mapping=replace(sides[0]._state.mapping))
        for call, name in enumerate(zip(*(perform(dc, case) for dc in sides), strict=True)):
            recording, drawing = (
                (repr(dc._state.mapping), *(repr(getattr(dc._state, name)) for name in names)) for dc in sides
            )
            assert recording == drawing, (seed, call, name)


@pytest.fixture(params=[Recorder, lambda: RasterContext(64, 64)], ids=["recording", "drawing"])
def dc(request):
    dc = request.param()
    dc.set_map_mode(MM_TEXT)
    return dc


@pytest.mark.parametrize("mode", [0, 9, 99, -1])
def test_a_map_mode_that_does_not_exist_leaves_the_page_alone(dc, mode):
    dc.set_map_mode(MM_ANISOTROPIC)
    dc.set_window_extent(30, 40)
    dc.set_map_mode(mode)
    dc.set_viewport_extent(60, 80)
    assert dc._state.mapping.mode == MM_ANISOTROPIC
    assert dc._state.mapping.extents == ((30, 40), (60, 80))


def test_modes_that_do_not_exist_draw_as_windows_has_them(dc):
    dc.set_polygon_fill_mode(3)
    dc.set_rop2(0)
    dc.set_stretch_mode(9)
    dc.set_arc_direction(7)
    state = dc._state
    assert (state.polygon_fill_mode, state.rop2, state.stretch_mode, state.arc_direction) == (
        1,
        R2_WHITE,
        WHITEONBLACK,
        1,
    )


def test_a_world_transform_outlives_gm_advanced(dc):
    dc.set_graphics_mode(2)
    dc.set_world_transform(1, 0, 0, 1, 5, 6)
    dc.set_graphics_mode(GM_COMPATIBLE)
    dc.set_world_transform(2, 0, 0, 2, 0, 0)  # Only GM_ADVANCED can change it.
    assert dc._state.mapping.world == (1, 0, 0, 1, 5, 6)


@pytest.mark.parametrize("limit", [math.nan, math.inf, 1e9])
def test_a_wide_line_whose_corners_may_go_too_far_is_not_drawn(limit):
    def drawn(limit):
        dc = RasterContext(64, 64)
        dc.select_object(dc.ext_create_pen(style=PS_GEOMETRIC | 0x2000, width=6, color=0))  # PS_JOIN_MITER
        dc.set_miter_limit(limit)
        dc.polyline([(10, 10), (50, 10), (50, 50)])
        return dc.image.convert("L").getextrema()

    assert drawn(4) == (0, 255)
    assert drawn(limit) == (255, 255)
