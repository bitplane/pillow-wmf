"""What is recorded of calls with damaged bitmaps, objects that could not be made and coordinates at the ends of their
range: of ``scripts/damaged_recording_cases.py``.

``damaged_calls.json.gz`` holds the records that Windows made of them, by the kind of the recording and the case. Those
of which ours differ on purpose are not in it.
"""

import gzip
import json
import runpy
import struct
from pathlib import Path

import pytest
from PIL import ImageChops
from test_emf_recorder import FONTS, defined_bytes, text_font, without_frame
from test_state_calls import pairs, parse

from pillow_wmf import RasterContext, RecordingContext, play
from pillow_wmf.emf import Metafile, Recorder
from pillow_wmf.emf.player import Playback
from pillow_wmf.objects import BitmapData, RegionGeometry
from pillow_wmf.wmf import Metafile as WmfMetafile
from pillow_wmf.wmf import Recorder as WmfRecorder

SCRIPT = runpy.run_path(str(Path(__file__).parents[3] / "scripts/damaged_recording_cases.py"))
PLAYED = dict(SCRIPT["played"]())
NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("damaged_calls.json.gz").read_bytes()))
RECORDERS = {"emf": lambda: Recorder(fonts=FONTS), "wmf": lambda: WmfRecorder()}
# Bitmaps that are no valid DIBs or have a core header, of which some calls are recorded otherwise than by Windows, and
# on purpose.
UNSOUND = {
    *("header-0", "header-8", "header-16", "header-41", "header-249", "header-truncated"),
    *("table-truncated", "bits-truncated", "width-negative", "planes-2", "planes-3", "compression-7"),
    *("depth-2", "depth-3", "depth-5", "depth-48", "rgb-depth0", "rle8-depth4", "rle4-depth8"),
    *("core-depth4", "core-depth8", "core-depth16"),
    *("bitfields-24", "bitfields-44", "alphabitfields-40", "alphabitfields-56"),
}
DIB = BitmapData("dib", struct.pack("<IiiHHIIiiII", 40, 4, 3, 1, 24, *[0] * 6) + bytes(36))
DC = BitmapData("dib", struct.pack("<IiiHHIIiiII", 40, 4, -3, 1, 32, *[0] * 6) + bytes(7 * i % 256 for i in range(48)))


def defined(kind, records):
    return defined_bytes(records) if kind == "emf" else records


def play_records(data, target):
    """Play a file's own records, as the probe does: without fitting an EMF's frame to a rectangle."""
    if data[:4] != b"\1\0\0\0":
        play(WmfMetafile.from_bytes(data), target)
        return target
    playback = Playback(Metafile.from_bytes(data), target)
    for index, record in enumerate(playback.metafile.records):
        if not playback.play_record(index, record):
            break
    return target


def call(dc, function, head, bits, usage):
    """Give a bitmap to a function, and use the object that it may make."""
    name, _, variant = function.partition("-")
    if usage in (1, 2) and head[0] == 40 and name in ("stretch_dib", "set_dib_to_device"):
        # Its colours are words, or it has none.
        head = head[: 40 + (2 * struct.unpack_from("<I", head, 32)[0] if usage == 1 else 0)]
    bitmap = BitmapData("dib", head + bits)
    dc.select_object(dc.create_brush(0, 0xFF, 0))
    if name == "stretch_dib":
        dc.stretch_dib(10, 20, 18, 12, 0, 0, 6, 4, 0xF00021 if variant else 0xCC0020, usage, bitmap)
    elif name == "set_dib_to_device":
        dc.set_dib_to_device(10, 20, 6, 4, 0, 0, *((1, 2) if variant else (0, 4)), usage, bitmap)
    else:
        if name == "ext_create_pen":
            made = dc.ext_create_pen(0x10000, 5, usage, 6, 0, (), bitmap)
        else:
            made = dc.create_dib_pattern_brush(6, usage, bitmap)
        for handle in (made, dc.create_brush(0, 0xFF00, 0)):
            dc.select_object(handle)
            dc.rectangle(10, 20, 40, 50)
        dc.delete_object(made)
        dc.select_object(dc.create_brush(0, 0xFF00, 0))
        dc.rectangle(10, 20, 40, 50)
    return dc


def perform(dc, case):
    def gradient(left, top, right, bottom):
        dc.gradient_fill(0, ((left, top, 0, 0, 0, 0), (right, bottom, 0xFF00, 0xFF00, 0xFF00, 0)), ((0, 1),))

    def plg_blt(x, y, width, height):
        across, down = ((value + 2**31) % 2**32 - 2**31 for value in (x + width, y + height))
        dc.plg_blt(((x, y), (across, y), (x, down)), 0, 0, 4, 3, DC)

    calls = {
        "pen": lambda width: dc.select_object(dc.create_pen(0, width, 0xFF)),
        "polygon": lambda *edges: dc.polygon(pairs(edges)),
        "polyline_to": lambda *edges: dc.polyline_to(pairs(edges)),
        "poly_bezier": lambda *edges: dc.poly_bezier(pairs(edges)),
        "fill_region": lambda *box: dc.fill_region(dc.create_region(RegionGeometry((box,))), dc.get_stock_object(4)),
        "gradient": gradient,
        "text": lambda x, y: (text_font(dc), dc.ext_text_out(x, y, "AB")),
        "stretch_dib": lambda *box: dc.stretch_dib(*box, 0, 0, 4, 3, 0xCC0020, 0, DIB),
        "set_dib_to_device": lambda *box: dc.set_dib_to_device(*box, 0, 0, 0, 3, 0, DIB),
        "bit_blt": lambda *box: dc.dib_bit_blt(*box, 0, 0, 0xCC0020, DC),
        "stretch_blt": lambda *box: dc.dib_stretch_blt(*box, 0, 0, 4, 3, 0xCC0020, DC),
        "alpha_blend": lambda *box: dc.alpha_blend(*box, 0, 0, 4, 3, 0xFF0000, DC),
        "transparent_blt": lambda *box: dc.transparent_blt(*box, 0, 0, 4, 3, 0xFF, DC),
        "mask_blt": lambda *box: dc.mask_blt(*box, 0, 0, 0xCC0020, DC),
        "plg_blt": plg_blt,
    }
    for name, arguments in parse(case):
        (calls.get(name) or getattr(dc, name))(*arguments)
    return dc


@pytest.mark.parametrize("kind", RECORDERS)
def test_playing_damaged_records_records_what_windows_records(kind):
    different = [
        name
        for name, records in NATIVE[kind].items()
        if defined(kind, play_records(PLAYED[name], RECORDERS[kind]()).to_bytes()) != bytes.fromhex(records)
    ]
    assert not different


def test_a_recording_far_out_is_that_of_windows_with_a_frame_that_plays():
    """Windows' wraps from 21,474,837 pixels on, which can turn it over. Nothing else differs."""
    reversed_on_windows = 0
    for name, records in NATIVE["far"].items():
        ours, native = perform(Recorder(fonts=FONTS), name).to_bytes(), bytes.fromhex(records)
        assert without_frame(defined("emf", ours)) == without_frame(native), name
        if struct.unpack_from("<4i", native, 8) == (0, 0, -1, -1):
            continue  # Nothing is drawn, for which a frame is turned over on purpose.
        (left, top, right, bottom), theirs = (struct.unpack_from("<4i", data, 24) for data in (ours, native))
        assert left <= right and top <= bottom, name
        reversed_on_windows += theirs[0] > theirs[2] or theirs[1] > theirs[3]
    assert reversed_on_windows


def test_round_shapes_far_out_are_drawn_within_the_bounds_that_windows_records():
    outside = []
    for name, records in NATIVE["far"].items():
        if name.split("; ")[-1].split()[0] not in ("ellipse", "round_rect", "pie", "chord", "arc"):
            continue
        left, top, right, bottom = struct.unpack_from("<4i", bytes.fromhex(records), 8)
        image = perform(RasterContext(128, 128, fonts=FONTS), name).image.convert("RGB")
        drawn = ImageChops.invert(image).getbbox()
        if drawn and not (left <= drawn[0] and top <= drawn[1] and drawn[2] <= right + 1 and drawn[3] <= bottom + 1):
            outside.append(name)
    assert not outside


def test_a_recording_can_be_saved_whatever_was_recorded():
    """Also the cases that Windows records differently."""
    for name in SCRIPT["FAR"]:
        Metafile.from_bytes(perform(Recorder(fonts=FONTS), name).to_bytes())


@pytest.mark.parametrize("kind", RECORDERS)
def test_whatever_can_be_drawn_can_be_recorded(kind):
    for data in PLAYED.values():
        recording = RECORDERS[kind]()
        play_records(data, RecordingContext(RasterContext(64, 64, fonts=FONTS), recording))
        recording.to_bytes()


@pytest.mark.parametrize("kind", RECORDERS)
def test_calls_with_damaged_bitmaps_are_recorded_as_windows_records_them(kind):
    made = {
        name: defined(kind, call(RECORDERS[kind](), *given).to_bytes()).hex()
        for name, *given in SCRIPT["CALLED"]
        if kind == "emf" or given[0] != "ext_create_pen"  # A WMF has no such pens.
    }
    native = NATIVE[f"called {kind}"]
    assert {name: made[name] for name in native} == native


def test_sound_bitmaps_are_recorded_as_windows_records_them():
    """But for those that Windows draws and doesn't keep, or keeps as its playback refuses them."""
    given = {(kind, name) for kind in RECORDERS for name in PLAYED if " sheet " not in name and " part " not in name}
    given |= {
        (f"called {kind}", name)
        for kind in RECORDERS
        for name, function, *_ in SCRIPT["CALLED"]
        if kind == "emf" or function != "ext_create_pen"
    }
    different = {
        (kind, name) for kind, name in given if name not in NATIVE[kind] and name.rpartition(" ")[2] not in UNSOUND
    }
    calls = {(kind, name.removeprefix("emf ").partition(" ")[0]) for kind, name in different}
    assert calls == {
        ("emf", "set_dib_to_device"),
        ("emf", "set_dib_to_device-band"),
        ("emf", "pen"),
        ("emf", "pen-pt"),
        ("wmf", "bit_blt"),
        ("wmf", "stretch_blt"),
        ("wmf", "stretch_dib"),
        ("wmf", "stretch_dib-patcopy"),
        ("wmf", "set_dib_to_device"),
        ("wmf", "set_dib_to_device-band"),
        ("wmf", "wmf"),  # A pattern of a device's bitmap that no display has.
        ("called wmf", "stretch_dib"),
        ("called wmf", "stretch_dib-patcopy"),
        ("called wmf", "set_dib_to_device-band"),
    }


def test_a_played_set_dib_to_device_keeps_its_bitmap():
    """Windows records only the transform that it leaves on the page."""
    recording = Metafile.from_bytes(
        play_records(PLAYED["emf set_dib_to_device valid"], Recorder(fonts=FONTS)).to_bytes()
    )
    names = [type(record).__name__ for record in recording.records]
    assert "StretchDIBits" in names
    assert "SetWorldTransform" not in names


def test_masks_are_recorded_of_a_blit_without_a_width():
    recorder = Recorder()
    mask = BitmapData("dib", struct.pack("<IiiHHIIiiII", 40, 4, 3, 1, 1, *[0] * 6) + bytes(8 + 12))
    recorder.mask_blt(10, 20, 0, 5, 0, 0, 0xCC0020, DC, mask, src_size=(4, 3))
    assert Metafile.from_bytes(recorder.to_bytes())


@pytest.mark.parametrize("radius", [(1 << 31) - 1, 1 << 31, (1 << 32) - 1])
def test_an_arc_of_any_radius_is_recorded(radius):
    drawing, recorder = RasterContext(64, 64), Recorder()
    RecordingContext(drawing, recorder).angle_arc(0, 0, radius, 0.0, 90.0)
    assert any(type(record).__name__ == "AngleArc" for record in recorder.records)
    Metafile.from_bytes(recorder.to_bytes())
