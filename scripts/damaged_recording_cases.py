"""Calls that record nothing, or less than they are given: damaged bitmaps, colour usages that there are not, objects
that could not be made, parts of a source, and coordinates at the ends of their range.

* ``played``: files of a few records, for a player to play into a DC that records.
* ``CALLED``: the same bitmaps given to the functions themselves, and other objects that may not be made.
* ``FAR``: drawing calls as ``state_call_cases.parse`` reads them.

After what may make a brush or a pen come a use of it, and a second brush, whose slot shows whether the first has one.
"""

import runpy
from pathlib import Path

from pillow_wmf.constants import BS_DIBPATTERN, BS_DIBPATTERNPT, BS_PATTERN
from pillow_wmf.emf import Metafile, bitmaps, fixed
from pillow_wmf.mapping import REFERENCE_DEVICE
from pillow_wmf.objects import BitmapData
from pillow_wmf.wmf import Metafile as WmfMetafile
from pillow_wmf.wmf.bindings import BINDINGS

_SCRIPTS = Path(__file__).parent
_DIBS = runpy.run_path(str(_SCRIPTS / "dib_malformed_cases.py"))
_DDBS = runpy.run_path(str(_SCRIPTS / "bitmap16_fixtures.py"))
WIDTH, HEIGHT = _DIBS["WIDTH"], _DIBS["HEIGHT"]
SRCCOPY, PATCOPY = 0xCC0020, 0xF00021
BOUNDS = (0, 0, 127, 127)
USAGES = (1, 2, 3, 4, 255, 0x10000)
# The transforms a blit's source may have, by the width and height of the blit.
SIZES = ((18, 12), (0, 12), (18, 0), (0, 0), (-18, 12))
# Parts of a source: x, y, width and height, some of them outside its 16x12 pixels.
PARTS = (
    *((5, 4, 6, 3), (15, 11, 1, 1), (-3, -2, 8, 7), (12, 9, 9, 8), (-4, -4, 24, 20), (5, 4, 0, 0)),
    *((16, 4, 3, 3), (20, 4, 3, 3), (-9, 4, 3, 3), (5, 40, 3, 3), (5, -40, 3, 3), (11, 7, -6, -3), (30, 30, -40, 3)),
)
PART_SCALES = ((1.0, 1.0), (0.3, 0.7), (1.7, 1.3), (-0.6, 1.0))
SCALES = ((2.0, 2.0), (0.5, 0.5), (-1.0, 1.0), (1.0, 3.0), (0.0, 1.0))


def _aligned(data):
    return data + bytes(-len(data) % 4)


def bitmaps_given():
    """(name, header and colour table, bits, usage) of every bitmap."""
    for name, head, bits in (*_DIBS["sources"](), *_DIBS["extra_sources"]()):
        yield name, head, bits, 0
    _, head, bits = next(_DIBS["sources"]())
    for usage in USAGES:
        yield f"usage-{usage}", head, bits, usage
    for depth in (8, 16, 24, 32):  # The other way up.
        pixels = bytes(range(1, 1 + (WIDTH * depth + 31) // 32 * 4 * HEIGHT)) if depth > 8 else bits
        colors = head[40:] if depth == 8 else b""
        top = _DIBS["info"](width=WIDTH, height=-HEIGHT, depth=depth, used=len(colors) // 4)
        yield f"top-depth{depth}", top + colors, pixels, 0


# Enhanced metafiles


def _emf_record(cls, values, *blocks):
    """A record whose bitmaps, each a header and bits, follow its fixed fields."""
    names = ("bitmap_offset", "bitmap_size", "bits_offset", "bits_size")
    names += ("mask_offset", "mask_size", "mask_bits_offset", "mask_bits_size")
    offset, data = len(cls(**dict.fromkeys(cls.fields, 0), data=b"").to_bytes()), b""
    values = dict.fromkeys(cls.fields, 0) | values
    for index, part in enumerate(part for block in blocks for part in block):
        values |= {names[2 * index]: offset, names[2 * index + 1]: len(part)} if part else {}
        offset += len(_aligned(part))
        data += _aligned(part)
    return cls(**values, data=data)


def _mono(width=WIDTH, height=HEIGHT):
    return _DIBS["info"](width=width, height=height, depth=1, used=2) + b"\0\0\0\0\xff\xff\xff\0", b"\xa8\0\0\0" * 4


def _emf_blits(head, bits, usage, scale=(1.0, 1.0), size=(18, 12)):
    place = dict(zip(bitmaps.BOUNDS, BOUNDS, strict=True)) | {"x": 10, "y": 20, "width": size[0], "height": size[1]}
    place |= {"src_m11": scale[0], "src_m22": scale[1], "background": 0xFFFFFF, "usage": usage}
    whole = {"src_width": WIDTH, "src_height": HEIGHT}
    corners = {"x0": 10, "y0": 20, "x1": 10 + size[0], "y1": 20, "x2": 10, "y2": 20 + size[1]}
    source, valid = (head, bits), next(_DIBS["sources"]())[1:]
    records = {
        "bit_blt": (bitmaps.BitBlt, {"rop": SRCCOPY}, source),
        "bit_blt-patcopy": (bitmaps.BitBlt, {"rop": PATCOPY}, source),
        "stretch_blt": (bitmaps.StretchBlt, whole | {"rop": SRCCOPY}, source),
        "stretch_blt-patcopy": (bitmaps.StretchBlt, whole | {"rop": PATCOPY}, source),
        "alpha_blend": (bitmaps.AlphaBlend, whole | {"blend": 0xFF0000}, source),
        "transparent_blt": (bitmaps.TransparentBlt, whole | {"transparent": 0xFF}, source),
        "mask_blt": (bitmaps.MaskBlt, {"rop": SRCCOPY}, source),
        "mask_blt-patcopy": (bitmaps.MaskBlt, {"rop": PATCOPY}, source),
        "mask_blt-mask": (
            bitmaps.MaskBlt,
            {"rop": 0xAA000000 | SRCCOPY, "usage": 0, "mask_usage": usage},
            valid,
            source,
        ),
        "mask_blt-masked": (bitmaps.MaskBlt, {"rop": 0xAA000000 | SRCCOPY}, source, _mono()),
        "plg_blt": (bitmaps.PlgBlt, whole | corners, source),
        "plg_blt-mask": (bitmaps.PlgBlt, whole | corners | {"usage": 0, "mask_usage": usage}, valid, source),
        "plg_blt-masked": (bitmaps.PlgBlt, whole | corners, source, _mono()),
    }
    for name, (cls, values, *blocks) in records.items():
        fields = {key: value for key, value in (place | values).items() if key in cls.fields}
        yield name, [_emf_record(cls, fields, *blocks)]


def _emf_parts():
    """(name, records) of blits of a part of a bitmap that has a colour of its own for each pixel."""
    pixels = b"".join(bytes((16 * x, 16 * y, 8 * (x + y))) for y in range(12) for x in range(16))
    source = _DIBS["info"](width=16, height=12, depth=24, used=0), pixels
    for scale in PART_SCALES:
        for part in PARTS:
            place = dict(zip(bitmaps.BOUNDS, BOUNDS, strict=True)) | {"x": 10, "y": 20, "width": 18, "height": 12}
            place |= dict(zip(("src_x", "src_y", "src_width", "src_height"), part, strict=True))
            place |= {"src_m11": scale[0], "src_m22": scale[1], "background": 0xFFFFFF}
            stretch = place | {"rop": SRCCOPY}
            whole = stretch | {"width": part[2], "height": part[3]}
            blend = place | {"blend": 0xFF0000}
            for name, cls, values in (
                (
                    "bit_blt",
                    bitmaps.BitBlt,
                    {key: whole[key] for key in whole if key[:7] not in ("src_wid", "src_hei")},
                ),
                ("stretch_blt", bitmaps.StretchBlt, stretch),
                ("alpha_blend", bitmaps.AlphaBlend, blend),
            ):
                yield f"{name} part {scale} {part}", [_emf_record(cls, values, source)]


def _emf_transfers(head, bits, usage):
    place = dict(zip(bitmaps.BOUNDS, BOUNDS, strict=True)) | {"x": 10, "y": 20, "usage": usage}
    place |= {"src_width": WIDTH, "src_height": HEIGHT}
    for name, rop in (("stretch_dib", SRCCOPY), ("stretch_dib-patcopy", PATCOPY)):
        values = place | {"width": 18, "height": 12, "rop": rop}
        yield name, [_emf_record(bitmaps.StretchDIBits, values, (head, bits))]
    for name, first, count in (("set_dib_to_device", 0, HEIGHT), ("set_dib_to_device-band", 1, 2)):
        values = place | {"start_scan": first, "scan_count": count}
        yield name, [_emf_record(bitmaps.SetDIBitsToDevice, values, (head, bits))]


def _emf_use():
    """The use of object 2, and a brush after it."""
    shape = fixed.Rectangle(10, 20, 40, 50)
    yield from (fixed.SelectObject(2), shape, fixed.DeleteObject(2))
    yield from (fixed.CreateBrushIndirect(3, 0, 0x00FF00, 0), fixed.SelectObject(3), shape, fixed.DeleteObject(3))


def _emf_objects(head, bits, usage):
    after = tuple(_emf_use())
    for name, cls in (("brush", bitmaps.CreateDIBPatternBrushPt), ("mono_brush", bitmaps.CreateMonoBrush)):
        yield name, [_emf_record(cls, {"object_index": 2, "usage": usage}, (head, bits)), *after]
    values = {"object_index": 2, "style": 0x10000, "width": 5, "color": usage}
    for name, style in (("pen", BS_DIBPATTERN), ("pen-pt", BS_DIBPATTERNPT)):
        yield name, [_emf_record(bitmaps.ExtCreatePen, values | {"brush_style": style}, (head, bits)), *after]


def _emf(records):
    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, round(128 * mm_x * 100 / pixels_x), round(128 * mm_y * 100 / pixels_y))
    first = [fixed.CreateBrushIndirect(1, 0, 0x0000FF, 0), fixed.SelectObject(1)]
    return Metafile.build([*first, *records], frame=frame, bounds=BOUNDS).to_bytes()


# Windows metafiles


def _wmf(*calls):
    """A WMF of (method, arguments with handles as slots) calls, over a red brush in slot 0."""
    first = ("create_brush", {"style": 0, "color": 0x0000FF, "hatch": 0}), ("select_object", {"handle": 0})
    records = []
    for name, arguments in (*first, *calls):
        binding = BINDINGS[name]
        fields = dict(binding.references)
        records.append(binding.record(**{fields.get(key, key): value for key, value in arguments.items()}))
    return WmfMetafile.build(records).to_bytes()


_SHAPE = ("rectangle", {"left": 10, "top": 20, "right": 40, "bottom": 50})


def _wmf_object(name, arguments):
    """What makes an object in slot 1, its use, and a brush after it, which takes the same slot if that one is free."""
    second = ("create_brush", {"style": 0, "color": 0x00FF00, "hatch": 0})
    yield from ((name, arguments), ("select_object", {"handle": 1}), _SHAPE, second)
    for slot in (1, 2):
        yield from (("select_object", {"handle": slot}), _SHAPE)
    yield from (("delete_object", {"handle": 1}), second, ("select_object", {"handle": 1}), _SHAPE)


def _wmf_files(head, bits, usage):
    if usage > 0xFFFF:
        return  # A WMF has 16 bits for it.
    data = head + bits
    bitmap = BitmapData("dib", data + bytes(len(data) % 2))
    place = {"x": 10, "y": 20, "width": 18, "height": 12, "src_x": 0, "src_y": 0}
    whole = {"src_width": WIDTH, "src_height": HEIGHT}
    for suffix, rop in (("", SRCCOPY), ("-patcopy", PATCOPY)):
        operation = place | {"rop": rop, "source": bitmap}
        yield "stretch_dib" + suffix, _wmf(("stretch_dib", operation | whole | {"color_usage": usage}))
        if not usage:
            yield "dib_bit_blt" + suffix, _wmf(("dib_bit_blt", operation))
            yield "dib_stretch_blt" + suffix, _wmf(("dib_stretch_blt", operation | whole))
    for name, first, count in (("set_dib_to_device", 0, HEIGHT), ("set_dib_to_device-band", 1, 2)):
        values = place | {"width": WIDTH, "height": HEIGHT, "start_scan": first, "scan_count": count}
        yield name, _wmf(("set_dib_to_device", values | {"color_usage": usage, "source": bitmap}))
    for name, style in (("brush", BS_DIBPATTERN), ("mono_brush", BS_PATTERN)):
        values = {"style": style, "color_usage": usage, "bitmap": bitmap}
        yield name, _wmf(*_wmf_object("create_dib_pattern_brush", values))


def _wmf_legacy():
    raw = _DDBS["raw16"]
    for name, width, height, planes, depth, size in _DDBS["TRANSFER_CASES"]:
        bitmap = raw(width, height, planes, depth, size=size)
        place = {"x": 10, "y": 20, "width": 12, "height": 12, "src_x": 0, "src_y": 0, "source": bitmap}
        whole = {"src_width": 5, "src_height": 3}
        for suffix, rop in (("", SRCCOPY), ("-patcopy", PATCOPY)):
            yield f"bit_blt{suffix} {name}", _wmf(("bit_blt", place | {"rop": rop}))
            yield f"stretch_blt{suffix} {name}", _wmf(("stretch_blt", place | whole | {"rop": rop}))
    for name, width, height, planes, depth, pitch, size in _DDBS["PATTERN_CASES"]:
        size = pitch * max(height, 0) if size is None else size
        bitmap = raw(width, height, planes, depth, width_bytes=pitch, size=size, pattern=True, fill=_DDBS["INDEXES"])
        yield f"pattern_brush {name}", _wmf(*_wmf_object("create_pattern_brush", {"bitmap": bitmap}))
    for style in range(12):
        for hatch in (0, 6, 12):
            values = {"style": style, "color": 0xFF0000, "hatch": hatch}
            yield f"brush_style {style}-{hatch}", _wmf(*_wmf_object("create_brush", values))


# Files of the tests with bitmaps and objects that are not usable.
SHEETS = (
    *("emf-dib-usages-unit", "emf-malformed-contents", "emf-malformed-sizes-exact"),
    *("bitmap16-malformed-bit_blt", "bitmap16-malformed-pattern", "bitmap16-malformed-stretch_blt"),
    *("core-dib-pattern-brushes", "core-dib-pattern-brushes-legacy", "damaged-dib-records", "dib-malformed-brush"),
    *("dib-malformed-extra-stretch_dib", "dib-malformed-stretch_dib", "emfplus-wmf-conversion-edges"),
    *("emfplus-wmf-damaged-dibs", "emfplus-wmf-record-edges"),
    *("emf-far-frames", "emf-transfer-refused-blends", "emf-transfer-refused-sources", "emf-turned-refused"),
)

# Files of the tests in which all is sound.
SOUND = (
    *("usage-rop2", "usage-background-modes", "usage-records", "usage-extents", "usage-blits", "rare-forms"),
    *("state-review-unknown-modes", "state-review-lines-after-text", "state-review-null-frame_region-core-dib"),
    *("palette-state-1-device", "palette-state-1-brush", "palette-entry-flags-1", "palette-colorref-mutation"),
    *("cp932-pdy", "dbcs-pdy", "text-layout-and-clip", "text-scaled-spacing", "region-clip-restore", "layout-clip-1"),
    *("mirrored-shapes", "poly-polygon-nested-winding-same", "flood-topology-0-diagonal"),
    *("dib-brush-state-restore", "escape-rgb-device", "saved-image-rgb"),
)


def sheets():
    """(name, file) of the test files, with the damaged WMFs."""
    folder = _SCRIPTS.parent / "test/compatibility"
    for name in (*SHEETS, *SOUND):
        kind = "emf" if name.startswith("emf-") else "wmf"
        yield f"{kind} sheet {name}", (folder / kind / f"{name}.{kind}").read_bytes()
    for path in sorted((folder / "wmf/malformed-records").glob("*.wmf")):
        yield f"wmf sheet {path.stem}", path.read_bytes()


def played():
    """(name, file) of every case to play."""
    yield from sheets()
    for name, head, bits, usage in bitmaps_given():
        for operation, records in (
            *_emf_blits(head, bits, usage),
            *_emf_transfers(head, bits, usage),
            *_emf_objects(head, bits, usage),
        ):
            yield f"emf {operation} {name}", _emf(records)
        for operation, data in _wmf_files(head, bits, usage):
            yield f"wmf {operation} {name}", data
    _, head, bits = next(_DIBS["sources"]())
    for scale in SCALES:
        for size in SIZES:
            for operation, records in _emf_blits(head, bits, 0, scale, size):
                if not operation.endswith("-patcopy"):
                    yield f"emf {operation} scale {scale} {size}", _emf(records)
    for name, records in _emf_parts():
        yield f"emf {name}", _emf(records)
    for style in range(12):
        for hatch in (0, 6, 12):
            yield (
                f"emf brush_style {style}-{hatch}",
                _emf([fixed.CreateBrushIndirect(2, style, 0xFF0000, hatch), *_emf_use()]),
            )
    for name, data in _wmf_legacy():
        yield f"wmf {name}", data


# (name, function, header and colour table, bits, usage). The objects are used as in the played files.
CALLED = tuple(
    (f"{function} {name}", function, head, bits, usage)
    for name, head, bits, usage in bitmaps_given()
    for function in (
        *("stretch_dib", "stretch_dib-patcopy", "set_dib_to_device", "set_dib_to_device-band"),
        *("create_dib_pattern_brush", "ext_create_pen"),
    )
)

_MOST, _LEAST = 2**31 - 1, -(2**31)
_BEFORE = (
    "",
    "pen 10; ",
    "set_graphics_mode 2; ",
    "set_graphics_mode 2; pen 10; ",
    "set_window_origin 100 100; ",
    "set_viewport_origin 100 100; ",
    "set_map_mode 8; set_window_extent 1 1; set_viewport_extent 2 2; ",
)
_BOXES = (
    (10, 20, _MOST, 40),
    (_LEAST, 20, 30, 40),
    (_LEAST, _LEAST, _MOST, _MOST),
    (_MOST - 5, 20, _MOST, 40),
    (_LEAST, 20, _LEAST + 5, 40),
    (10, 20, 30, 2**30),
    *((10, 20, 2**27 + step, 40) for step in (-20, -1, 0, 20)),
    *((-(2**27) + step, 20, 30, 40) for step in (-20, -1, 0, 20)),
)
_PLACES = (  # x, y, width and height.
    (_MOST, 20, 10, 5),
    (_MOST - 4, 20, 10, 5),
    (_LEAST, 20, 10, 5),
    (10, 20, _MOST, 5),
    (10, 20, _LEAST, 5),
    (10, _LEAST, 5, _MOST),
    (2**27 - 5, 20, 10, 5),
    (2**27, 20, 10, 5),
    (-(2**27) - 5, 20, 10, 5),
    (2**30, 20, 10, 5),
)
_ARCS = (  # The centre and the radius.
    (100, 0, _MOST),
    (0, 0, _MOST),
    (-100, 20, 2**31),
    (0, 0, 2**32 - 1),
    (_MOST, 20, 10),
    (_LEAST, 20, 10),
    (10, 20, 2**27),
    (10, 20, 2**27 - 50),
    (10, 20, 2**30),
)


def _far_calls():
    for left, top, right, bottom in _BOXES:
        box = f"{left} {top} {right} {bottom}"
        yield from (f"{name} {box}" for name in ("rectangle", "ellipse", "fill_region", "gradient"))
        yield f"round_rect {box} 8 6"
        yield from (f"{name} {box} 30 20 20 40" for name in ("arc", "chord", "pie", "arc_to"))
        yield f"move_to {left} {top}; line_to {right} {bottom}"
        yield f"polyline_to {box}"
        yield f"polygon {box} 30 60"
        yield f"poly_bezier {box} 30 60 10 90"
    for place in _PLACES:
        box = " ".join(map(str, place))
        yield f"pat_blt {box} {PATCOPY}"
        yield f"set_pixel {place[0]} {place[1]} 0"
        yield f"text {place[0]} {place[1]}"
        yield from (f"{name} {box}" for name in ("stretch_dib", "set_dib_to_device", "bit_blt", "stretch_blt"))
        yield from (f"{name} {box}" for name in ("alpha_blend", "transparent_blt", "mask_blt", "plg_blt"))
    for arc in _ARCS:
        for angles in ("0.0 90.0", "0.0 360.0", "30.0 -200.0"):
            yield f"angle_arc {' '.join(map(str, arc))} {angles}"


FAR = tuple(dict.fromkeys(before + call for call in _far_calls() for before in _BEFORE))
