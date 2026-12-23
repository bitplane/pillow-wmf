"""Changes to the clip region of a DC that records, which the bounds of what is drawn next show.

``clip_calls.json.gz`` holds the records Windows made of the cases in ``scripts/recorded_clip_cases.py``.
"""

import gzip
import json
import runpy
from contextlib import suppress
from pathlib import Path

import pytest
from test_emf_recorder import FONTS, defined_bytes, text_font
from test_state_calls import pairs, parse

from pillow_wmf.clip import RegionMask
from pillow_wmf.emf import Recorder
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
    assert perform(Recorder(fonts=FONTS), case).to_bytes() == defined_bytes(bytes.fromhex(NATIVE[case]))
