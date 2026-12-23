"""MM_ISOTROPIC pages against Windows.

``isotropic_extents.json`` holds what two native probes printed: where
``probe-windows-mapping.py`` found the extents of a DC after each of its
isotropic sequences, and the transform ``probe-windows-emf-transforms.py``
read at the end of each of its isotropic playback cases.
"""

import json
import random
import runpy
import struct
from pathlib import Path

import pytest

from pillow_wmf.emf.transform import PlaybackTransform
from pillow_wmf.raster import RasterContext

NATIVE = json.loads(Path(__file__).with_name("isotropic_extents.json").read_text())
SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
METHODS = {
    "SetMapMode": "set_map_mode",
    "SetWindowExtEx": "set_window_extent",
    "SetViewportExtEx": "set_viewport_extent",
    "ScaleWindowExtEx": "scale_window_extent",
    "ScaleViewportExtEx": "scale_viewport_extent",
    "SaveDC": "save_dc",
    "RestoreDC": "restore_dc",
}


def probe(monkeypatch, name):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    return runpy.run_path(str(SCRIPTS / name))


def test_extents_after_each_sequence(monkeypatch):
    sequences = probe(monkeypatch, "probe-windows-mapping.py")["isotropic_sequences"]()
    for calls, expected in zip(sequences, NATIVE["extents"], strict=True):
        context = RasterContext(8, 8)
        context.set_map_mode(7)
        for operation, *arguments in calls:
            if operation == "use":
                context.mapping.point(0, 0)
            else:
                getattr(context, METHODS[operation])(*arguments)
        window, viewport = context.mapping.extents
        assert [*window, *viewport] == expected, calls


def test_playback_transform_after_each_sequence(monkeypatch):
    cases = probe(monkeypatch, "probe-windows-emf-transforms.py")["sequence_cases"](random.Random(0xEF2))
    seen = 0
    for name, header, rect, records in cases:
        if name not in NATIVE["playback"]:
            continue
        transform = PlaybackTransform(header, rect)
        for record in records:
            transform.apply(record)
        seen += 1
        assert " ".join(struct.pack("<f", value).hex() for value in transform.device) == NATIVE["playback"][name], name
    assert seen == len(NATIVE["playback"])


@pytest.mark.parametrize("layout", (0, 1))
@pytest.mark.parametrize("window, viewport", (((1000, 10), (10, 1000)), ((10, 1000), (1000, 10))))
def test_drawing_on_a_collapsed_page(layout, window, viewport):
    context = RasterContext(32, 32)
    context.set_map_mode(7)
    context.set_window_extent(*window)
    context.set_viewport_extent(*viewport)
    assert 0 in context.mapping.extents[1]
    context.set_layout(layout)
    context.rectangle(0, 0, 90, 90)
    context.ellipse(0, 0, 90, 90)
    context.move_to(5, 5)
    context.line_to(50, 50)
    context.text_out(0, 0, b"AB")
