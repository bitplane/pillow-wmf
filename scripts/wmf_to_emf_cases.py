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
from wmf_conversion_edge_cases import cases as edge_cases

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


def _written(face, height, *texts, setup=None, options=0, rectangle=None, advances=False, **font):
    """A WMF of strings in one font, each followed by a letter and a line from where that leaves off."""

    def draw(dc):
        dc.set_text_alignment(25)
        if setup:
            setup(dc)
        name = f"Pillow WMF {face}"
        dc.select_object(dc.create_font(FontRequest(height=height, **({"quality": 3} | font), face_name=name)))
        for row, content in enumerate(texts):
            dc.move_to(20, 40 + 30 * row)
            count = len(content) // 2 if options & 16 else len(content)
            dc.ext_text_out(0, 0, content, options, rectangle, (15,) * count if advances else ())
            dc.line_to(100, 100)
            dc.text_out(0, 0, b"A")
        dc.select_object(dc.create_pen(0, 1, BLUE))
        dc.rectangle(1, 2, 3, 4)

    return recorded(draw)


def _page(mode=8, window=(100, 100), viewport=(100, 100), layout=0):
    def setup(dc):
        dc.set_map_mode(mode)
        dc.set_window_extent(*window)
        dc.set_viewport_extent(*viewport)
        if layout:
            dc.set_layout(layout)

    return setup


PAGES = {
    "double": _page(viewport=(200, 200)),
    "half": _page(viewport=(50, 50)),
    "uneven": _page(window=(70, 90), viewport=(110, 60)),
    "upward": _page(viewport=(150, -150)),
    "metric": lambda dc: dc.set_map_mode(2),
    "leftward": _page(layout=1),
}
STYLES = {
    "bold": {"weight": 700},
    "black": {"weight": 900},
    "italic": {"italic": 1},
    "lined": {"underline": 1, "strikeout": 1},
    "narrow": {"width": 5},
    "wide": {"width": 13},
    "turned": {"escapement": 900, "orientation": 900},
    "slanted": {"escapement": 300, "orientation": 300},
    "apart": {"escapement": 900},
    "draft": {"quality": 1},
    "smooth": {"quality": 4},
    "cleartype": {"quality": 5},
    "pitch": {"pitch_and_family": 0x31, "out_precision": 4, "clip_precision": 2},
}


def fallbacks():
    """Strings with characters that the font lacks, for which another is selected."""
    faces = {"Encoding": b"A\tB", "Symbols": b"A\x01B"}
    for face, content in faces.items():
        for height in (-1, -5, -8, -10, -12, -13, -16, -20, -24, -31, -47, -90, -200, 12, 19, 30, 0):
            yield f"{face}{height}", _written(face, height, content)
        for name, style in STYLES.items():
            yield f"{face}-{name}", _written(face, -16, content, **style)
        for name, setup in PAGES.items():
            yield f"{face}-{name}", _written(face, -16, content, setup=setup)
        yield f"{face}-advances", _written(face, -16, content, advances=True)
        yield f"{face}-twice", _written(face, -16, content, content, b"AB", content)
        yield (
            f"{face}-items",
            _written(face, -16, b"A\x01B\x01A", b"\x01", b"\x01\x01A", b"A\x01 \x01B", b"\x01\x02\x81A"),
        )
        yield f"{face}-opaque", _written(face, -16, content, options=2, rectangle=(5, 5, 90, 60))
        yield f"{face}-clipped", _written(face, -16, content, options=4, rectangle=(5, 5, 90, 60))
        yield f"{face}-reversed", _written(face, -16, content, options=0x80)
        yield f"{face}-hidden", _written(face, -16, content, setup=lambda dc: dc.intersect_clip_rect(90, 90, 91, 91))
    for charset in (0, 1, 2, 77, 128, 129, 161, 177, 178, 204, 222, 238, 255):
        yield f"charset{charset}", _written("Encoding", -16, b"A\tB", b"A\xe0B", b"1", charset=charset)
    for face in ("Test", "Hebrew", "Arabic", "Digits", "Device Metrics", "Raster", "Several"):
        for height in (-13, -24):
            for name, content in {
                "control": b"A\x01B",
                "letter": b"A\xe9B",
                "sign": b"A\x95B",
                "digit": b"A7B",
            }.items():
                yield f"{face}{height}-{name}", _written(face, height, content)
    for charset, content in ((177, b"A\xe0\xe1B"), (178, b"A\xc8\xc8B"), (178, b"\xc8\x01"), (222, b"A\xa1B")):
        yield f"Test-charset{charset}-{content.hex()}", _written("Test", -16, content, content, charset=charset)


def widths():
    """Strings in fonts of a given width, for some of which no bounds are recorded."""
    for face in ("Stubs", "Stubs Sized", "Stubs Slivers", "Stubs Smart", "Test"):
        for height, width in (
            (-14, 0),
            (-14, 3),
            (-14, 5),
            (-14, 7),
            (-14, 8),
            (-14, 10),
            (-14, 11),
            (-14, 12),
            (-14, 20),
        ):
            for advances in (False, True):
                content = b"ABAB" if face == "Test" else b"ABDEF"
                name = f"{face}{height}x{width}" + "-advances" * advances
                yield name, _written(face, height, content, advances=advances, width=width)
    for content in (b"OPQ", b"ABC", b"A", b"D", b"F", b"abdef"):
        yield f"Slivers-{content.decode()}", _written("Stubs Slivers", -14, content, width=8)


def glyphs():
    """Strings of glyph indices, which are drawn but not recorded."""
    content = b"\2\0\3\0"
    for options, rectangle in ((16, None), (18, (5, 5, 90, 60)), (20, (5, 5, 90, 60)), (16 + 0x80, None)):
        for advances in (False, True):
            name = f"glyphs{options}" + "-advances" * advances
            yield name, _written("Test", -16, content, options=options, rectangle=rectangle, advances=advances)
    yield "glyphs-odd", _written("Test", -16, b"\2\0\3", options=16)
    yield "glyphs-raster", _written("Raster", -13, content, options=16)
    yield "glyphs-empty", _written("Test", -16, b"", options=18, rectangle=(5, 5, 90, 60))


def texts():
    for kind, drawn in (("fallback", fallbacks), ("width", widths), ("glyph", glyphs)):
        for name, data in drawn():
            yield f"{kind}/{name}", data, None, "none"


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
    yield from texts()
    yield from sheets()
    yield from edge_cases()
