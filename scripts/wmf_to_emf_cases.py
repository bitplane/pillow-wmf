"""WMFs to convert as SetWinMetaFileBits does, and the METAFILEPICTs to convert them with.

Each case is a name, the WMF, a METAFILEPICT as (mode, width, height) or None,
and the reference device: "none" for a null one, "screen", "memory" for the
bitmap of the reference pictures, or "printer".
"""

import struct
from pathlib import Path

from embedded_emf_cases import cases as embedded_cases
from embedded_emf_cases import emf
from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf.objects import FontRequest, RegionGeometry
from pillow_wmf.wmf.embedded import word_sum

ROOT = Path(__file__).resolve().parents[1]
SHEETS = ROOT / "test" / "compatibility" / "wmf"
RED, BLUE = 0x0000FF, 0xFF0000


def _plain(dc):
    dc.rectangle(10, 20, 50, 40)


def _empty(dc):
    pass


def _window(dc):
    dc.set_window_origin(-5, 7)
    dc.set_window_extent(200, 100)
    dc.rectangle(10, 20, 50, 40)


def _anisotropic(dc):
    dc.set_map_mode(8)
    _window(dc)


def _isotropic(dc):
    dc.set_map_mode(7)
    _window(dc)


def _metric(dc):
    dc.set_map_mode(2)
    dc.rectangle(100, -200, 500, -400)


def _viewport(dc):
    dc.set_window_extent(200, 100)
    dc.set_viewport_origin(3, 4)
    dc.set_viewport_extent(90, 80)
    dc.scale_window_extent(3, 2, 1, 1)
    dc.offset_viewport_origin(2, 1)
    dc.rectangle(10, 20, 50, 40)


def _saved(dc):
    dc.save_dc()
    dc.set_window_extent(200, 100)
    dc.save_dc()
    dc.set_text_color(RED)
    dc.rectangle(10, 20, 50, 40)
    dc.restore_dc(-1)
    dc.rectangle(20, 30, 60, 50)


def _objects(dc):
    dc.set_window_extent(200, 100)
    unused = dc.create_brush(0, BLUE, 0)
    pen = dc.create_pen(0, 3, BLUE)
    brush = dc.create_brush(0, RED, 0)
    dc.select_object(pen)
    dc.select_object(brush)
    dc.rectangle(10, 20, 50, 40)
    dc.delete_object(brush)  # Still selected.
    dc.delete_object(unused)
    dc.rectangle(60, 20, 90, 40)


def _state(dc):
    dc.set_window_extent(200, 100)
    dc.set_background_mode(1)
    dc.set_background_color(0x123456)
    dc.set_text_color(RED)
    dc.set_text_alignment(6)
    dc.set_rop2(7)
    dc.set_polygon_fill_mode(2)
    dc.set_stretch_mode(3)
    dc.move_to(3, 4)
    dc.line_to(30, 40)
    dc.intersect_clip_rect(5, 5, 60, 60)
    dc.select_object(dc.create_region(RegionGeometry(((0, 0, 40, 40),))))
    dc.rectangle(10, 20, 50, 40)


def _text(dc):
    dc.set_window_extent(400, 300)
    dc.select_object(dc.create_font(FontRequest(height=-40, face_name="Pillow WMF Test")))
    dc.text_out(10, 20, b"AB")
    dc.ext_text_out(10, 80, b"AB", 0, None, (30, 30))
    dc.ext_text_out(10, 140, b"AB", 2, (5, 130, 200, 190), ())


def _pens(dc):
    dc.set_window_extent(400, 300)
    for index, (style, width) in enumerate(((0, 0), (0, 1), (1, 1), (5, 1), (6, 9), (0, 9))):
        pen = dc.create_pen(style, width, BLUE)
        dc.select_object(pen)
        dc.ellipse(10, 10 + 40 * index, 60, 40 + 40 * index)
        dc.polyline(((70, 10 + 40 * index), (130, 40 + 40 * index), (150, 5)))


DRAWINGS = {
    "plain": _plain,
    "empty": _empty,
    "window": _window,
    "anisotropic": _anisotropic,
    "isotropic": _isotropic,
    "metric": _metric,
    "viewport": _viewport,
    "saved": _saved,
    "objects": _objects,
    "state": _state,
    "text": _text,
    "pens": _pens,
}
SIZE = 5000, 2500
ODD_SIZES = {
    "opposite": (-5000, -2500),
    "mixed": (5000, -2500),
    "flat": (5000, 0),
    "narrow": (0, 2500),
    "one": (1, 1),
    "small": (30, 20),
    "tall": (1234, 4321),
    "large": (100000, 90000),
    "vast": (2**31 - 1, 2**31 - 1),
}


def recorded(draw) -> bytes:
    dc = Recorder()
    draw(dc)
    return dc.to_bytes()


def drawings():
    for name, draw in DRAWINGS.items():
        data = recorded(draw)
        yield f"{name}/no-pict", data, None, "none"
        for mode in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, -1):
            yield f"{name}/mode{mode}", data, (mode, 0, 0), "none"
            yield f"{name}/mode{mode}-sized", data, (mode, *SIZE), "none"
    for name in ("plain", "window", "viewport"):
        for mode in (1, 5, 7, 8):
            for size, extents in ODD_SIZES.items():
                yield f"{name}/mode{mode}-{size}", recorded(DRAWINGS[name]), (mode, *extents), "none"
    for device in ("screen", "memory", "printer"):
        for name in ("plain", "window", "metric", "viewport", "text", "pens"):
            data = recorded(DRAWINGS[name])
            yield f"{device}/{name}-no-pict", data, None, device
            for mode in (1, 2, 7, 8):
                yield f"{device}/{name}-mode{mode}", data, (mode, 0, 0), device
                yield f"{device}/{name}-mode{mode}-sized", data, (mode, *SIZE), device


def headers():
    """WMFs with something odd about their framing."""
    data = recorded(_objects)

    def header(**changes):
        names = "type", "size", "version", "words", "objects", "largest", "members"
        values = dict(zip(names, struct.unpack_from("<HHHIHIH", data), strict=True)) | changes
        return struct.pack("<HHHIHIH", *values.values()) + data[18:]

    words = len(data) // 2
    placeable = struct.pack("<IH4hHI", 0x9AC6CDD7, 0, 0, 0, 200, 100, 96, 0)
    placeable += struct.pack("<H", word_xor(placeable))
    odd = {
        "good": data,
        "placeable": placeable + data,
        "type0": header(type=0),
        "type2": header(type=2),
        "type3": header(type=3),
        "version100": header(version=0x100),
        "version200": header(version=0x200),
        "header8": header(size=8),
        "header10": header(size=10),
        "short": header(words=words - 5),
        "none": header(words=0),
        "long": header(words=words + 5),
        "no-objects": header(objects=0),
        "one-object": header(objects=1),
        "many-objects": header(objects=9),
        "largest0": header(largest=0),
        "largest3": header(largest=3),
        "largest-huge": header(largest=100000),
        "members": header(members=1),
        "trailing": data + bytes(range(8)),
        "trailing-odd": data + b"abc",
        "no-end": data[:-6],
        "cut": data[:-10],
        "cut-odd": data[:-1],
        "only-header": data[:18],
        "cut-header": data[:10],
        "zero-record": data[:-6] + bytes(6) + data[-6:],
        "size2-record": data[:-6] + struct.pack("<IH", 2, 0x102) + data[-6:],
        "long-record": data[:-6] + struct.pack("<IHH", 40, 0x102, 1) + data[-6:],
        "unknown-record": data[:-6] + struct.pack("<IHH", 4, 0x7777, 1) + data[-6:],
        "after-end": data + struct.pack("<IHH", 4, 0x102, 1) + data[-6:],
        "empty": b"",
        "emf": emf(),
    }
    for name, source in odd.items():
        yield f"header/{name}", source, None, "none"
        yield f"header/{name}-sized", source, (8, *SIZE), "none"


def word_xor(data: bytes) -> int:
    result = 0
    for word in struct.unpack(f"<{len(data) // 2}H", data):
        result ^= word
    return result


def embedded():
    """WMFs with an EMF in their comments, for every kind of METAFILEPICT."""
    for name, *rest in embedded_cases():
        dc = rest[0]
        data = dc if isinstance(dc, bytes) else dc.to_bytes()
        yield f"embedded/{name}-sum{word_sum(data):x}", data, None, "none"
        yield f"embedded/{name}-mode8-sized", data, (8, *SIZE), "none"
        yield f"embedded/{name}-mode1", data, (1, 0, 0), "none"
        yield f"embedded/{name}-printer", data, None, "printer"


def sheets():
    for path in sorted(SHEETS.rglob("*.wmf")):
        data = path.read_bytes()
        if data[:4] == b"\xd7\xcd\xc6\x9a":
            data = data[22:]
        name = path.relative_to(SHEETS).with_suffix("").as_posix().replace("/", "~")
        yield f"sheet/{name}", data, None, "none"
        yield f"sheet-text/{name}", data, (1, 0, 0), "none"
        yield f"sheet-sized/{name}", data, (8, 3387, 2540), "none"


def cases():
    yield from drawings()
    yield from headers()
    yield from embedded()
    yield from sheets()
