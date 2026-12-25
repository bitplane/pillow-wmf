"""Changes to the clip region of a DC that records, which the bounds of what is drawn next show.

``clip_calls.json.gz`` holds the records Windows made of the cases in ``scripts/recorded_clip_cases.py``,
and what GetClipBox gives before anything is drawn on a DC with a bitmap of 128x128 pixels.
"""

import gzip
import json
import runpy
from contextlib import suppress
from pathlib import Path

import pytest
from test_emf_recorder import FONTS, defined_bytes, text_font
from test_state_calls import pairs, parse

from pillow_wmf import RasterContext
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.clip import RegionMask
from pillow_wmf.emf import Recorder, recorder_base
from pillow_wmf.gdi import InvalidOperation
from pillow_wmf.objects import RegionGeometry

CASES = runpy.run_path(str(Path(__file__).parents[3] / "scripts/recorded_clip_cases.py"))["CASES"]
NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("clip_calls.json.gz").read_bytes()))


def perform(dc, case):
    def combine(mode, *edges):
        rectangles = zip(*[iter(edges)] * 4, strict=True)
        bands = RegionMask.from_rectangles(rectangles).rectangles()  # As GDI keeps and records a region.
        dc.ext_select_clip_region(dc.create_region(RegionGeometry(tuple(bands))), mode)

    calls = {
        "pen": lambda width: dc.select_object(dc.create_pen(0, width, 0xFF)),
        "combine_clip": combine,
        "reset_clip": lambda mode: dc.ext_select_clip_region(None, mode),
        "polygon": lambda *edges: dc.polygon(pairs(edges)),
        "polyline": lambda *edges: dc.polyline(pairs(edges)),
        "fill_region": lambda *edges: dc.fill_region(
            dc.create_region(RegionGeometry((edges,))), dc.get_stock_object(4)
        ),
        "text": lambda x, y: (text_font(dc), dc.ext_text_out(x, y, "AB")),
    }
    for name, arguments in parse(case):
        with suppress(InvalidOperation):
            (calls.get(name) or getattr(dc, name))(*arguments)
    return dc


@pytest.mark.parametrize("case", CASES, ids=range(len(CASES)))
def test_records_are_those_of_windows(case):
    assert perform(Recorder(fonts=FONTS), case).to_bytes() == defined_bytes(bytes.fromhex(NATIVE[case]["records"]))


@pytest.mark.parametrize("case", CASES, ids=range(len(CASES)))
def test_the_clip_box_is_that_of_windows(case):
    dc = RasterContext(128, 128, fonts=FONTS)
    if before := case.partition("pen 0; polyline")[0].rstrip("; "):
        perform(dc, before)
    box = NATIVE[case]["box"]
    assert dc.get_clip_box() == (box and tuple(box))


def _comb(dc, teeth):
    return dc.create_region(RegionGeometry(tuple((0, 2 * y, 9 + y % 2, 2 * y + 1) for y in range(teeth))))


def test_the_work_on_regions_has_a_limit(monkeypatch):
    monkeypatch.setattr(recorder_base, "DEFAULT_MAX_PAINTED_PIXELS", 100_000)
    dc = Recorder()
    dc.select_clip_region(_comb(dc, 200))
    with pytest.raises(ResourceLimitError, match="Painted pixel limit"):
        for _ in range(1000):
            dc.offset_clip_region(1, 0)


def test_the_clips_of_saved_states_have_a_limit(monkeypatch):
    monkeypatch.setattr(recorder_base, "DEFAULT_MAX_GEOMETRY_POINTS", 1000)
    dc = Recorder()
    dc.select_clip_region(_comb(dc, 200))
    for _ in range(1000):  # The same region is kept once.
        dc.save_dc()
    with pytest.raises(ResourceLimitError, match="Saved clip limit"):
        for _ in range(1000):
            dc.offset_clip_region(1, 0)
            dc.save_dc()


def test_a_loop_with_a_large_turned_clip_is_within_the_limit():
    dc = Recorder()
    dc.set_graphics_mode(2)
    dc.set_world_transform(0.8, 0.6, -0.6, 0.8, 40, -10)
    for _ in range(300):
        dc.save_dc()
        dc.intersect_clip_rect(-32768, -32768, 32767, 32767)
        dc.line_to(50, 50)
        dc.restore_dc(-1)
