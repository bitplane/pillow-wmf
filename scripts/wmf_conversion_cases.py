"""Compact EMFs for converting to WMF: each shows what becomes of one kind of record.

``cases()`` gives (name, EMF bytes). ``probe-windows-wmf-conversion.py`` has
GetWinMetaFileBits convert them, and the unit tests hold some of the answers.
"""

import struct

from pillow_wmf.emf import Metafile, bitmaps, fixed, text, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emf.records import UnknownRecord
from pillow_wmf.mapping import REFERENCE_DEVICE, ReferenceDevice

F, V, B = fixed, variable, bitmaps
NONE = (0, 0, -1, -1)
RED, GREEN, BLUE = 0x0000FF, 0x00FF00, 0xFF0000
WIDE_SCREEN = ReferenceDevice((1920, 1080), (508, 286), None, (508000, 285750))
PRINTER = ReferenceDevice((4800, 6600), (203, 279), None, (203200, 279400))
STOCK = 0x80000000


def padded(data):
    return data + bytes(-len(data) % 4)


def frame_of(left, top, right, bottom, device=REFERENCE_DEVICE):
    """The frame of a rectangle of pixels."""
    (pixels_x, pixels_y), (mm_x, mm_y) = device.pixels, device.millimetres
    return tuple(
        round(value * mm * 100 / pixels)
        for value, mm, pixels in (
            (left, mm_x, pixels_x),
            (top, mm_y, pixels_y),
            (right, mm_x, pixels_x),
            (bottom, mm_y, pixels_y),
        )
    )


def emf(*records, box=(0, 0, 200, 150), bounds=None, frame=None, device=REFERENCE_DEVICE, description=None):
    left, top, right, bottom = box
    return Metafile.build(
        records,
        frame=frame_of(*box, device) if frame is None else frame,
        bounds=(left, top, right - 1, bottom - 1) if bounds is None else bounds,
        device=device,
        description=description,
    ).to_bytes()


def line(x=10, y=20, right=110, bottom=70):
    return F.MoveToEx(x, y), F.LineTo(right, bottom)


def pen(index=1, style=0, width=1, color=RED):
    return F.CreatePen(index, style, width, 0, color), F.SelectObject(index)


def brush(index=2, color=BLUE, style=0, hatch=0):
    return F.CreateBrushIndirect(index, style, color, hatch), F.SelectObject(index)


def ext_pen(index=1, style=0x10000, width=5, brush_style=0, color=RED, hatch=0, entries=(), dib=b"", bits=b""):
    start = 56 + 4 * len(entries) if dib else 0
    return (
        B.ExtCreatePen(
            index, start, len(dib), start + len(dib) if dib else 0, len(bits),
            style, width, brush_style, color, hatch, tuple(entries), padded(dib + bits),
        ),
        F.SelectObject(index),
    )  # fmt: skip


def dib(depth, width=8, height=6, *, top_down=False, compression=0, masks=(), bits=None):
    """(BitmapInfo, bits) of a small bitmap whose pixels all differ in some way."""
    colours = 0
    table = b""
    if depth <= 8:
        colours = 1 << depth
        table = b"".join(
            struct.pack("4B", index * 37 % 256, index * 91 % 256, 255 - index % 256, 0) for index in range(colours)
        )
    stride = (width * depth + 31) // 32 * 4
    if bits is None:
        bits = bytes((position * 29 + 7) % 256 for position in range(stride * height))
    header = struct.pack(
        "<IiiHHIIiiII", 40, width, -height if top_down else height, 1, depth, compression, len(bits), 0, 0, 0, 0
    )
    return header + b"".join(struct.pack("<I", mask) for mask in masks) + table, bits


def blit(
    name, *middle, info=b"", bits=b"", tail=(), xform=(1.0, 0.0, 0.0, 1.0, 0.0, 0.0), background=0xFFFFFF, usage=0
):
    """BitBlt and its like: ``middle`` is from the destination to the source's origin."""
    cls = getattr(B, name)
    start = 8 + struct.calcsize("<" + cls.wire_layout) if info else 0
    return cls(
        *NONE, *middle, *xform, background, usage, start, len(info), start + len(info) if info else 0, len(bits), *tail,
        data=padded(info + bits),
    )  # fmt: skip


def stretch_dib(x, y, width, height, source, info, bits, rop=0xCC0020, usage=0):
    return B.StretchDIBits(
        *NONE,
        x,
        y,
        *source,
        80,
        len(info),
        80 + len(info),
        len(bits),
        usage,
        rop,
        width,
        height,
        data=padded(info + bits),
    )


def dib_to_device(x, y, source, info, bits, start_scan, scan_count, usage=0):
    return B.SetDIBitsToDevice(
        *NONE,
        x,
        y,
        *source,
        76,
        len(info),
        76 + len(info),
        len(bits),
        usage,
        start_scan,
        scan_count,
        data=padded(info + bits),
    )


def region(*rectangles):
    bounds = [side(values) for side, values in zip((min, min, max, max), zip(*rectangles, strict=True), strict=True)]
    return struct.pack("<4I4i", 32, 1, len(rectangles), 16 * len(rectangles), *bounds) + b"".join(
        struct.pack("<4i", *rectangle) for rectangle in rectangles
    )


def font(index=3, height=-20, face="Pillow WMF Test", **fields):
    name = face.encode("utf-16-le").ljust(64, b"\0")
    log_font = LogFont(height=height, weight=400, **fields, face_name=name)
    return V.ExtCreateFontIndirectW(index, log_font), F.SelectObject(index)


def words(
    string, x=20, y=30, *, options=0, advances=None, mode=2, scale=(1.0, 1.0), rectangle=(0, 0, -1, -1), wide=True
):
    """An ExtTextOut; ``string`` may be glyph indices."""
    if isinstance(string, str):
        data = string.encode("utf-16-le" if wide else "cp1252")
    else:
        data = struct.pack(f"<{len(string)}H", *string)
    count = len(data) // (2 if wide else 1)
    data += bytes(-len(data) % 4)
    if advances is None:
        advances = (12,) * count
    cls = text.ExtTextOutW if wide else text.ExtTextOutA
    offset = 76 + len(data) if advances else 0
    return cls(
        NONE, mode, *scale, x, y, count, 76, options, rectangle, offset, data + struct.pack(f"<{len(advances)}i", *advances)
    )  # fmt: skip


def small_text(string, options=0x100, mode=2):
    data = string.encode("cp1252" if options & 0x200 else "utf-16-le")
    bounds = None if options & 0x100 else (10, 10, 90, 60)
    return text.SmallTextOut(20, 30, options, mode, 1.0, 1.0, bounds, data)


def poly_text(*strings):
    entries, data = [], b""
    start = 8 + 32 + text.EmrText.SIZE * len(strings)
    for string, x, y in strings:
        encoded = string.encode("utf-16-le")
        encoded += bytes(-len(encoded) % 4)
        entries.append(
            text.EmrText(x, y, len(string), start + len(data), 0, (0, 0, -1, -1), start + len(data) + len(encoded))
        )
        data += encoded + struct.pack(f"<{len(string)}i", *(11,) * len(string))
    return text.PolyTextOutW(NONE, 2, 1.0, 1.0, tuple(entries), data)


SHAPES = {
    "line": line(),
    "rectangle": (F.Rectangle(10, 20, 110, 70),),
    "ellipse": (F.Ellipse(10, 20, 110, 70),),
    "round-rect": (F.RoundRect(10, 20, 110, 70, 30, 20),),
    "arc": (F.Arc(10, 20, 110, 70, 110, 45, 60, 20),),
    "chord": (F.Chord(10, 20, 110, 70, 110, 45, 60, 20),),
    "pie": (F.Pie(10, 20, 110, 70, 110, 45, 60, 20),),
    "polyline": (V.Polyline16(NONE, ((10, 20), (110, 25), (60, 70))),),
    "polygon": (V.Polygon16(NONE, ((10, 20), (110, 25), (60, 70))),),
    "poly-polyline": (V.PolyPolyline16(NONE, (((10, 20), (110, 25)), ((5, 6), (60, 70), (80, 8)))),),
    "poly-polygon": (V.PolyPolygon16(NONE, (((10, 20), (110, 25), (60, 70)), ((5, 6), (60, 70), (80, 8), (7, 7)))),),
    "bezier": (V.PolyBezier16(NONE, ((10, 20), (60, 0), (110, 100), (160, 60))),),
    "arc-to": (F.MoveToEx(5, 5), F.ArcTo(10, 20, 110, 70, 110, 45, 60, 20), F.LineTo(3, 90)),
    "angle-arc": (F.MoveToEx(5, 5), F.AngleArc(70, 60, 40, 30.0, 200.0), F.LineTo(3, 90)),
    "pixel": (F.SetPixelV(30, 40, RED),),
    "flood": (F.ExtFloodFill(30, 40, RED, 0),),
    "pat-blt": (blit("BitBlt", 10, 20, 40, 30, 0xF00021, 0, 0),),
    "clip-rect": (F.IntersectClipRect(10, 20, 110, 70),),
    "exclude-rect": (F.ExcludeClipRect(10, 20, 110, 70),),
    "text": (words("Abc"),),
    "stretch-dib": (stretch_dib(10, 20, 40, 30, (0, 0, 8, 6), *dib(24)),),
    "blend": (blit("AlphaBlend", 10, 20, 40, 30, 0x00800000, 0, 0, info=dib(32)[0], bits=dib(32)[1], tail=(8, 6)),),
    "path": (F.BeginPath(), *line(), F.LineTo(20, 90), F.CloseFigure(), F.EndPath(), F.StrokeAndFillPath(*NONE)),
}

TRANSFORMS = {
    "shift": (1.0, 0.0, 0.0, 1.0, 15.0, 25.0),
    "scale": (1.5, 0.0, 0.0, 2.0, 3.0, 4.0),
    "small": (0.25, 0.0, 0.0, 0.3, 0.5, 0.5),
    "flip": (-1.0, 0.0, 0.0, 1.0, 150.0, 0.0),
    "quarter": (0.0, 1.0, -1.0, 0.0, 120.0, 0.0),
    "turn": (0.8, 0.6, -0.6, 0.8, 40.0, 0.0),
    "shear": (1.0, 0.0, 0.5, 1.0, 0.0, 0.0),
}


def header_cases():
    yield "empty", emf()
    yield "plain", emf(*line())
    yield "offset", emf(*line(), box=(5, 15, 185, 135))
    yield "negative-offset", emf(*line(), box=(-50, -40, 150, 110))
    yield "bounds-inside", emf(*line(), bounds=(10, 20, 110, 70))
    yield "tiny-frame", emf(*line(), frame=(0, 0, 1, 1))
    yield "odd-frame", emf(*line(), frame=(13, 29, 2717, 1931))
    yield "wide-frame", emf(*line(), frame=(0, 0, 100000, 2000))
    yield "huge-frame", emf(*line(), frame=(0, 0, 3000000, 2000000))
    yield "reversed-frame", emf(*line(), frame=(2000, 1500, 0, 0))
    yield "flat-frame", emf(*line(), frame=(0, 0, 2000, 0))
    yield "wide-screen", emf(*line(), device=WIDE_SCREEN)
    yield "printer", emf(*line(), box=(0, 0, 1200, 900), device=PRINTER)
    yield "printer-offset", emf(*line(1010, 2020, 1110, 2070), box=(1000, 2000, 2200, 2900), device=PRINTER)
    yield "large-printer", emf(*line(), box=(0, 0, 4800, 6600), device=PRINTER)
    yield "described", emf(*line(), description="An application\0A title\0\0")


def state_cases():
    shape = (F.Rectangle(10, 20, 110, 70), *line())
    for name, records in {
        "background-mode-1": (F.SetBkMode(1),),
        "background-mode-2": (F.SetBkMode(2),),
        "fill-mode-1": (F.SetPolyFillMode(1),),
        "fill-mode-2": (F.SetPolyFillMode(2),),
        "rop2": (F.SetROP2(7),),
        "stretch-modes": tuple(map(F.SetStretchBltMode, (1, 2, 3, 4))),
        "alignment": (F.SetTextAlign(24), F.SetTextAlign(1)),
        "colours": (F.SetTextColor(RED), F.SetBkColor(GREEN)),
        "colour-references": (F.SetTextColor(0x02123456), F.SetBkColor(0x01000003)),
        "mapper-flags": (F.SetMapperFlags(1),),
        "justification": (F.SetTextJustification(30, 3),),
        "brush-origin": (F.SetBrushOrgEx(3, 5), *brush(style=2, hatch=4)),
        "miter-limit": (F.SetMiterLimit(struct.unpack("<I", struct.pack("<f", 3.0))[0]),),
        "arc-direction": (F.SetArcDirection(2), *SHAPES["arc"]),
        "colour-adjustment": (F.SetColorAdjustment(24, 1, 0, 10000, 10000, 10000, 0, 10000, 50, 0, 0, 0),),
        "icm-mode": (F.SetICMMode(2),),
        "layout": (F.SetLayout(1),),
        "force-ufi": (F.ForceUFIMapping(1, 2),),
        "repeated": (F.SetBkMode(1), F.SetBkMode(1), F.SetROP2(13), F.SetROP2(13), F.SetTextColor(0)),
    }.items():
        yield name, emf(*records, *shape)


def mapping_cases():
    for mode in range(1, 9):
        yield f"map-mode-{mode}", emf(F.SetMapMode(mode), *line(), *pen(width=3), F.Rectangle(20, 30, 90, 80))
    anisotropic = F.SetMapMode(8), F.SetWindowExtEx(1000, 500), F.SetViewportExtEx(200, 150)
    many = *line(100, 200, 900, 450), F.Rectangle(100, 200, 900, 450), *pen(width=20), F.Ellipse(100, 200, 900, 450)
    yield "anisotropic", emf(*anisotropic, *many)
    yield "anisotropic-origins", emf(*anisotropic, F.SetWindowOrgEx(-100, 50), F.SetViewportOrgEx(20, 30), *many)
    yield (
        "anisotropic-flipped",
        emf(F.SetMapMode(8), F.SetWindowExtEx(200, -150), F.SetViewportExtEx(200, 150), *line(10, -20, 110, -70)),
    )
    yield (
        "anisotropic-scaled",
        emf(*anisotropic, F.ScaleWindowExtEx(1, 2, 3, 4), F.ScaleViewportExtEx(3, 2, 1, 2), *many),
    )
    yield "isotropic", emf(F.SetMapMode(7), F.SetWindowExtEx(1000, 500), F.SetViewportExtEx(200, 150), *many)
    yield "changing-mapping", emf(*anisotropic, *many, F.SetWindowExtEx(500, 500), *many, F.SetMapMode(1), *line())
    yield (
        "fine-mapping",
        emf(
            F.SetMapMode(8),
            F.SetWindowExtEx(200000, 150000),
            F.SetViewportExtEx(200, 150),
            *line(10000, 20000, 110500, 70500),
        ),
    )
    for name, matrix in TRANSFORMS.items():
        for shape, records in SHAPES.items():
            yield f"world-{name}-{shape}", emf(F.SetWorldTransform(*matrix), *records, *line(0, 0, 50, 50))
    for mode in (1, 2, 3, 4):
        both = F.SetWorldTransform(*TRANSFORMS["scale"]), F.ModifyWorldTransform(1.0, 0.0, 0.0, 1.0, 10.0, 20.0, mode)
        yield f"world-modify-{mode}", emf(*both, *line())
    yield "world-mapped", emf(*anisotropic, F.SetWorldTransform(*TRANSFORMS["scale"]), *many)
    yield (
        "world-back",
        emf(
            F.SetWorldTransform(*TRANSFORMS["turn"]),
            *line(),
            F.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
            *line(),
        ),
    )
    yield (
        "world-turn-pens",
        emf(F.SetWorldTransform(*TRANSFORMS["turn"]), *pen(width=6), *line(), *pen(3, 1, 0), *line()),
    )
    yield (
        "world-scale-pens",
        emf(F.SetWorldTransform(*TRANSFORMS["scale"]), *pen(width=6), *line(), *pen(3, 1, 1), *line()),
    )
    yield "world-scale-font", emf(F.SetWorldTransform(*TRANSFORMS["scale"]), *font(), words("Abc"))
    yield "world-turn-font", emf(F.SetWorldTransform(*TRANSFORMS["turn"]), *font(), words("Abc"))


def shape_cases():
    for name, records in SHAPES.items():
        yield f"shape-{name}", emf(*records)
        yield f"painted-{name}", emf(*pen(width=4), *brush(), *records)
    yield "shape-reversed", emf(F.Rectangle(110, 70, 10, 20), F.Ellipse(110, 70, 10, 20))
    yield "shape-inside-frame", emf(*pen(style=6, width=8), F.Rectangle(10, 20, 110, 70), F.Ellipse(20, 30, 90, 60))
    yield (
        "shape-no-pen",
        emf(
            *pen(style=5),
            *brush(),
            F.Rectangle(10, 20, 110, 70),
            F.Ellipse(20, 30, 90, 60),
            F.RoundRect(10, 20, 110, 70, 30, 20),
        ),
    )
    for direction in (1, 2):
        for name in ("arc", "chord", "pie", "arc-to", "angle-arc"):
            yield f"direction-{direction}-{name}", emf(F.SetArcDirection(direction), *SHAPES[name])
    yield "empty-poly", emf(V.Polyline(NONE, ()), V.Polygon(NONE, ()), V.PolyPolygon(NONE, ()), *line())
    yield (
        "short-poly",
        emf(V.Polyline(NONE, ((5, 5),)), V.Polyline(NONE, ((5, 5), (9, 40))), V.Polygon(NONE, ((5, 5), (9, 40)))),
    )
    yield "polyline-to", emf(F.MoveToEx(5, 5), V.PolylineTo16(NONE, ((50, 20), (90, 80))), F.LineTo(3, 90))
    yield "polyline-to-start", emf(V.PolylineTo(NONE, ((50, 20), (90, 80))), F.LineTo(3, 90))
    yield "bezier-to", emf(F.MoveToEx(5, 5), V.PolyBezierTo16(NONE, ((60, 0), (110, 100), (160, 60))), F.LineTo(3, 90))
    yield (
        "bezier-two",
        emf(V.PolyBezier(NONE, ((10, 20), (60, 0), (110, 100), (160, 60), (170, 40), (90, 9), (10, 90)))),
    )
    yield "bezier-flat", emf(V.PolyBezier(NONE, ((10, 20), (40, 20), (70, 20), (100, 20))))
    draw = (10, 20), (110, 25), (60, 70), (5, 6), (60, 0), (110, 100), (160, 60)
    yield "poly-draw", emf(V.PolyDraw(NONE, draw, bytes((6, 2, 3, 6, 4, 4, 5))), F.LineTo(3, 90))
    yield "poly-draw-16", emf(V.PolyDraw16(NONE, draw, bytes((6, 2, 2, 6, 4, 4, 4))), F.LineTo(3, 90))
    yield (
        "moves",
        emf(F.MoveToEx(1, 2), F.MoveToEx(3, 4), *line(), *line(110, 70, 40, 40), F.LineTo(40, 40), F.MoveToEx(9, 9)),
    )
    far = 40000, 100000, 2**27, 2**31 - 1, -(2**31)
    for value in far:
        yield f"far-{value}", emf(
            F.MoveToEx(0, 0), F.LineTo(value, 50), F.Rectangle(5, 5, value, 60), F.Ellipse(5, 5, 60, value),
            V.Polyline(NONE, ((5, 5), (value, 60), (70, 70))), V.Polygon(NONE, ((5, 5), (60, value), (70, 70))),
            F.IntersectClipRect(5, 5, value, 60), F.SetPixelV(value, 5, RED), words("Abc", value, 9),
        )  # fmt: skip
    yield "many-points", emf(V.Polyline(NONE, tuple((index % 200, index // 200) for index in range(20000))))
    yield "too-many-points", emf(V.Polyline(NONE, tuple((index % 200, index // 700) for index in range(70000))))
    yield "polygon-many-points", emf(V.Polygon(NONE, tuple((index % 200, index // 700) for index in range(70000))))
    yield (
        "many-figures",
        emf(V.PolyPolyline(NONE, tuple(((index % 200, 5), (index % 200, 50)) for index in range(300)))),
    )


def pen_cases():
    for style in range(9):
        for width in (0, 1, 5):
            yield f"pen-{style}-{width}", emf(*pen(style=style, width=width), *line(), F.Rectangle(10, 20, 110, 70))
    yield "pen-negative", emf(*pen(width=-5), *line())
    yield "pen-colours", emf(*pen(color=0x02123456), *line(), *pen(3, color=0x01000003), *line())
    figure = V.Polyline16(NONE, ((10, 20), (110, 25), (60, 70))), F.Rectangle(20, 30, 120, 90)
    for style in range(9):
        entries = (3, 5) if style == 7 else ()
        yield f"ext-pen-cosmetic-{style}", emf(*ext_pen(style=style, width=1, entries=entries), *figure)
        yield f"ext-pen-geometric-{style}", emf(*ext_pen(style=0x10000 | style, entries=entries), *figure)
    for cap in (0x100, 0x200):
        yield f"ext-pen-cap-{cap:x}", emf(*ext_pen(style=0x10000 | cap), *figure)
    for join in (0x1000, 0x2000):
        yield f"ext-pen-join-{join:x}", emf(*ext_pen(style=0x10000 | join), *figure)
    yield "ext-pen-thin", emf(*ext_pen(width=1), *figure)
    yield "ext-pen-wide", emf(*ext_pen(width=30), *figure)
    yield "ext-pen-hatch", emf(*ext_pen(brush_style=2, hatch=4), *figure)
    yield "ext-pen-hollow", emf(*ext_pen(brush_style=1), *figure)
    for depth in (1, 24):
        info, bits = dib(depth, 8, 8)
        yield f"ext-pen-dib-{depth}", emf(*ext_pen(brush_style=5, dib=info, bits=bits), *figure)
    yield (
        "ext-pen-curves",
        emf(*ext_pen(width=9), *brush(), F.Ellipse(20, 30, 120, 90), *SHAPES["bezier"], *SHAPES["arc"], *line()),
    )
    yield (
        "ext-pen-dash-curves",
        emf(*ext_pen(style=0x10001, width=4), *brush(), F.Ellipse(20, 30, 120, 90), *SHAPES["pie"], *SHAPES["path"]),
    )
    yield (
        "ext-pen-turned",
        emf(
            F.SetWorldTransform(*TRANSFORMS["turn"]), *ext_pen(width=9), *brush(), F.Rectangle(20, 30, 120, 90), *line()
        ),
    )


def brush_cases():
    box = F.Rectangle(10, 20, 110, 70)
    for hatch in (*range(13), 20):
        yield f"brush-hatch-{hatch}", emf(*brush(style=2, hatch=hatch), box)
    yield "brush-null", emf(*brush(style=1), box)
    yield (
        "brush-colours",
        emf(*brush(color=0x02123456), box, *brush(3, color=0x01000003), box, *brush(4, 0x0100FFFF), box),
    )
    for index in range(20):
        yield f"stock-{index}", emf(F.SelectObject(STOCK + index), box, *line(), words("Abc"))
    for depth in (1, 4, 8, 16, 24, 32):
        for usage in (0, 1, 2):
            if usage and depth > 8:
                continue
            info, bits = dib(depth, 8, 8)
            if usage == 1:
                info = info[:40] + struct.pack(f"<{1 << depth}H", *range(1 << depth)) + bytes(2 * (depth == 0))
            info = info[:40] if usage == 2 else info
            for name, cls in (("mono", B.CreateMonoBrush), ("dib", B.CreateDIBPatternBrushPt)):
                record = cls(2, usage, 32, len(info), 32 + len(info), len(bits), data=padded(info + bits))
                yield f"brush-{name}-{depth}-{usage}", emf(*pen(), record, F.SelectObject(2), box)


def object_cases():
    yield "unused-object", emf(*pen(), F.CreateBrushIndirect(2, 0, RED, 0), F.CreatePen(3, 0, 2, 0, GREEN), *line())
    yield (
        "deleted-objects",
        emf(*pen(), *line(), F.SelectObject(STOCK + 7), F.DeleteObject(1), *pen(1, color=GREEN), *line()),
    )
    yield "deleted-selected", emf(*pen(), *line(), F.DeleteObject(1), *line(), *pen(1, color=GREEN), *line())
    yield "reselected", emf(*pen(), *line(), *pen(2, color=GREEN), *line(), F.SelectObject(1), *line())
    yield "selected-twice", emf(*pen(), F.SelectObject(1), *line(), F.SelectObject(1), *line())
    yield "missing-object", emf(F.SelectObject(5), F.DeleteObject(6), *line())
    yield "reused-slot", emf(*pen(), *line(), F.CreatePen(1, 0, 3, 0, GREEN), F.SelectObject(1), *line())
    many = [record for index in range(1, 301) for record in (*pen(index, color=index), *line())]
    yield "many-objects", emf(*many)
    colours = tuple((index * 60 % 256, index * 90 % 256, index * 5 % 256, 0) for index in range(16))
    palette = V.CreatePalette(5, colours), F.SelectPalette(5), F.RealizePalette()
    yield "palette", emf(*palette, *brush(color=0x01000003), F.Rectangle(10, 20, 110, 70))
    yield "palette-unrealized", emf(*palette[:2], *line())
    yield (
        "palette-changed",
        emf(*palette, V.SetPaletteEntries(5, 2, colours[:3]), F.RealizePalette(), F.ResizePalette(5, 8), *line()),
    )
    yield "palette-stock", emf(*palette, F.SelectPalette(STOCK + 15), F.DeleteObject(5), *line())
    info, bits = dib(4)
    yield (
        "palette-bitmap",
        emf(
            *palette,
            stretch_dib(10, 20, 40, 30, (0, 0, 8, 6), info[:40] + struct.pack("<16H", *range(16)), bits, usage=1),
        ),
    )


def saved_cases():
    save, back = F.SaveDC(), F.RestoreDC(-1)
    yield "save", emf(save, *pen(), *line(), back, *line())
    yield "save-absolute", emf(save, *pen(), save, F.SetROP2(7), *line(), F.RestoreDC(1), *line())
    yield "save-two", emf(save, save, *pen(), *line(), F.RestoreDC(-2), *line())
    yield "save-open", emf(save, *pen(), *line())
    yield "restore-alone", emf(*line(), back, *line())
    yield "restore-far", emf(save, *line(), F.RestoreDC(-3), F.RestoreDC(5), F.RestoreDC(0), *line())
    yield (
        "save-mapping",
        emf(save, F.SetMapMode(8), F.SetWindowExtEx(1000, 500), F.SetViewportExtEx(200, 150), *line(), back, *line()),
    )
    yield "save-world", emf(save, F.SetWorldTransform(*TRANSFORMS["scale"]), *line(), back, *line())
    yield "save-clip", emf(save, F.IntersectClipRect(10, 20, 60, 70), *line(), back, *line())
    yield "save-clip-region", emf(save, V.ExtSelectClipRgn(5, region((10, 20, 60, 70))), *line(), back, *line())
    yield "save-position", emf(F.MoveToEx(5, 6), save, F.MoveToEx(50, 60), F.LineTo(9, 9), back, F.LineTo(90, 90))
    yield "save-deleted", emf(*pen(), save, *pen(2, color=GREEN), F.DeleteObject(1), back, *line())


def clip_cases():
    one, two = region((10, 20, 60, 70)), region((10, 20, 60, 40), (30, 40, 90, 70))
    after = F.Rectangle(0, 0, 100, 100)
    for mode in (1, 2, 3, 4, 5):
        yield f"clip-region-{mode}", emf(V.ExtSelectClipRgn(mode, one), after)
        yield f"clip-regions-{mode}", emf(V.ExtSelectClipRgn(5, one), V.ExtSelectClipRgn(mode, two), after)
    yield "clip-reset", emf(V.ExtSelectClipRgn(5, one), after, V.ExtSelectClipRgn(5, b""), after)
    yield "clip-repeated", emf(V.ExtSelectClipRgn(5, one), after, V.ExtSelectClipRgn(5, one), after, after)
    yield (
        "clip-rects",
        emf(F.IntersectClipRect(10, 20, 90, 80), F.ExcludeClipRect(30, 40, 50, 60), F.OffsetClipRgn(5, 7), after),
    )
    yield (
        "clip-meta",
        emf(F.IntersectClipRect(10, 20, 90, 80), F.SetMetaRgn(), F.IntersectClipRect(20, 0, 50, 90), after),
    )
    yield (
        "clip-offset-frame",
        emf(V.ExtSelectClipRgn(5, one), after, F.IntersectClipRect(20, 0, 50, 90), after, box=(5, 15, 185, 135)),
    )
    yield "clip-scaled", emf(F.SetWorldTransform(*TRANSFORMS["scale"]), V.ExtSelectClipRgn(5, one), after)
    yield (
        "clip-printer",
        emf(V.ExtSelectClipRgn(5, one), after, F.IntersectClipRect(20, 0, 50, 90), after, device=PRINTER),
    )
    shape = F.BeginPath(), V.Polygon16(NONE, ((10, 20), (110, 25), (60, 70))), F.EndPath()
    for mode in (1, 2, 3, 4, 5):
        yield f"clip-path-{mode}", emf(V.ExtSelectClipRgn(5, one), *shape, F.SelectClipPath(mode), after)
    yield "clip-path-first", emf(*shape, F.SelectClipPath(1), after)
    yield (
        "clip-path-bitmap",
        emf(*shape, F.SelectClipPath(5), *SHAPES["stretch-dib"], F.SaveDC(), after, F.RestoreDC(-1), after),
    )
    yield "clip-path-saved", emf(F.SaveDC(), *shape, F.SelectClipPath(5), after, F.RestoreDC(-1), after)
    yield (
        "clip-path-rectangle",
        emf(F.BeginPath(), F.Rectangle(10, 20, 60, 70), F.EndPath(), F.SelectClipPath(5), after),
    )
    for name, records in {
        "fill": (*brush(), V.FillRgn(bounds=NONE, region=two, brush=2)),
        "frame": (*brush(), V.FrameRgn(bounds=NONE, region=two, brush=2, width=3, height=4)),
        "invert": (V.InvertRgn(bounds=NONE, region=two),),
        "paint": (*brush(), V.PaintRgn(bounds=NONE, region=two)),
        "paint-one": (*brush(), V.PaintRgn(bounds=NONE, region=one)),
        "scaled": (F.SetWorldTransform(*TRANSFORMS["scale"]), *brush(), V.PaintRgn(bounds=NONE, region=two)),
        "turned": (F.SetWorldTransform(*TRANSFORMS["turn"]), *brush(), V.PaintRgn(bounds=NONE, region=two)),
    }.items():
        yield f"region-{name}", emf(*records)


def path_cases():
    begin, end = F.BeginPath(), F.EndPath()
    figures = {
        "line": line(),
        "lines": (*line(), F.LineTo(20, 90)),
        "closed": (*line(), F.LineTo(20, 90), F.CloseFigure()),
        "two": (*line(), F.LineTo(20, 90), F.CloseFigure(), *line(50, 50, 90, 60), F.LineTo(60, 99)),
        "rectangle": (F.Rectangle(10, 20, 110, 70),),
        "ellipse": (F.Ellipse(10, 20, 110, 70),),
        "bezier": SHAPES["bezier"],
        "bezier-to": (F.MoveToEx(5, 5), V.PolyBezierTo16(NONE, ((60, 0), (110, 100), (160, 60))), F.CloseFigure()),
        "polygon": SHAPES["poly-polygon"],
        "text": (*font(), F.SetBkMode(1), words("Ab")),
        "empty": (),
        "state": (*pen(3, width=9), F.SetROP2(7), *line()),
        "turned": (F.SetWorldTransform(*TRANSFORMS["turn"]), F.Rectangle(10, 20, 110, 70)),
    }
    paints = {"stroke": F.StrokePath(*NONE), "fill": F.FillPath(*NONE), "both": F.StrokeAndFillPath(*NONE)}
    for name, records in figures.items():
        for action, paint in paints.items():
            yield f"path-{name}-{action}", emf(*pen(), *brush(), begin, *records, end, paint, *line())
    closed = figures["closed"]
    yield "path-wide", emf(*pen(width=9), *brush(), begin, *closed, end, paints["both"])
    yield "path-wide-ellipse", emf(*pen(width=9), *brush(), begin, F.Ellipse(10, 20, 110, 70), end, paints["both"])
    yield "path-ext-pen", emf(*ext_pen(style=0x12200, width=9), *brush(), begin, *figures["lines"], end, paints["both"])
    yield "path-dashed", emf(*pen(style=1), begin, *closed, end, paints["stroke"])
    yield "path-winding", emf(F.SetPolyFillMode(2), *brush(), begin, *figures["two"], end, paints["fill"])
    yield "path-hatched", emf(*brush(style=2, hatch=4), begin, *figures["two"], end, paints["fill"])
    yield "path-widened", emf(*ext_pen(width=9), *brush(), begin, *closed, end, F.WidenPath(), paints["fill"])
    yield "path-flattened", emf(*brush(), begin, *SHAPES["bezier"], end, F.FlattenPath(), paints["fill"])
    yield "path-aborted", emf(begin, *closed, F.AbortPath(), *line())
    yield "path-open", emf(begin, *closed)
    yield "path-unended", emf(*brush(), begin, *closed, paints["fill"], *line())
    yield "path-unpainted", emf(begin, *closed, end, *line(3, 3, 9, 9))
    yield "path-twice", emf(*brush(), begin, *closed, end, paints["fill"], paints["stroke"], *line())
    yield (
        "path-saved",
        emf(begin, *closed, end, F.SaveDC(), *brush(), paints["fill"], F.RestoreDC(-1), paints["stroke"]),
    )
    yield "path-no-pen", emf(*pen(style=5), *brush(), begin, *closed, end, paints["both"])
    yield (
        "path-scaled",
        emf(F.SetWorldTransform(*TRANSFORMS["scale"]), *pen(width=3), *brush(), begin, *closed, end, paints["both"]),
    )


def bitmap_cases():
    for depth in (1, 4, 8, 16, 24, 32):
        info, bits = dib(depth)
        yield f"bit-blt-{depth}", emf(blit("BitBlt", 10, 20, 8, 6, 0xCC0020, 0, 0, info=info, bits=bits))
        yield (
            f"stretch-blt-{depth}",
            emf(blit("StretchBlt", 10, 20, 40, 30, 0xCC0020, 1, 2, info=info, bits=bits, tail=(5, 4))),
        )
        yield f"stretch-dib-{depth}", emf(stretch_dib(10, 20, 40, 30, (0, 0, 8, 6), info, bits))
        yield f"dib-to-device-{depth}", emf(dib_to_device(10, 20, (1, 2, 6, 3), info, bits, 0, 6))
        yield f"stretch-dib-top-{depth}", emf(stretch_dib(10, 20, 40, 30, (0, 0, 8, 6), *dib(depth, top_down=True)))
    masked = dib(16, compression=3, masks=(0xF800, 0x7E0, 0x1F)), dib(32, compression=3, masks=(0xFF, 0xFF00, 0xFF0000))
    for info, bits in masked:
        yield f"stretch-dib-masks-{info[14]}", emf(stretch_dib(10, 20, 40, 30, (0, 0, 8, 6), info, bits))
    runs = bytes((4, 1, 4, 2, 0, 0) * 5 + (8, 3, 0, 1))
    yield "stretch-dib-rle", emf(stretch_dib(10, 20, 40, 30, (0, 0, 8, 6), *dib(8, compression=1, bits=runs)))
    info, bits = dib(24)
    for rop in (
        0xEE0086,
        0x8800C6,
        0x660046,
        0x330008,
        0xB8074A,
        0xF00021,
        0x42,
        0xFF0062,
        0x550009,
        0xAA0029,
        0x5A0049,
    ):
        yield f"stretch-dib-rop-{rop:x}", emf(*brush(), stretch_dib(10, 20, 40, 30, (0, 0, 8, 6), info, bits, rop))
        yield f"bit-blt-rop-{rop:x}", emf(*brush(), blit("BitBlt", 10, 20, 8, 6, rop, 0, 0, info=info, bits=bits))
        yield f"bit-blt-alone-rop-{rop:x}", emf(*brush(), blit("BitBlt", 10, 20, 8, 6, rop, 0, 0))
    yield "bit-blt-part", emf(blit("BitBlt", 10, 20, 5, 4, 0xCC0020, 2, 1, info=info, bits=bits))
    yield "bit-blt-outside", emf(blit("BitBlt", 10, 20, 20, 20, 0xCC0020, -3, -2, info=info, bits=bits))
    yield (
        "bit-blt-source-shift",
        emf(blit("BitBlt", 10, 20, 5, 4, 0xCC0020, 2, 1, info=info, bits=bits, xform=(1.0, 0.0, 0.0, 1.0, 1.0, 1.0))),
    )
    yield (
        "bit-blt-source-scale",
        emf(blit("BitBlt", 10, 20, 5, 4, 0xCC0020, 2, 1, info=info, bits=bits, xform=(2.0, 0.0, 0.0, 2.0, 0.0, 0.0))),
    )
    yield "bit-blt-negative", emf(blit("BitBlt", 40, 50, -8, -6, 0xCC0020, 0, 0, info=info, bits=bits))
    yield (
        "stretch-blt-mirrored",
        emf(blit("StretchBlt", 50, 20, -40, 30, 0xCC0020, 0, 0, info=info, bits=bits, tail=(8, 6))),
    )
    yield "stretch-dib-mirrored", emf(stretch_dib(50, 50, -40, -30, (0, 0, 8, 6), info, bits))
    yield "stretch-dib-part", emf(stretch_dib(10, 20, 40, 30, (1, 2, 5, 3), info, bits))
    yield "stretch-dib-outside", emf(stretch_dib(10, 20, 40, 30, (-1, -2, 12, 9), info, bits))
    yield (
        "stretch-dib-mode",
        emf(F.SetStretchBltMode(4), F.SetBrushOrgEx(0, 0), stretch_dib(10, 20, 40, 30, (0, 0, 8, 6), info, bits)),
    )
    yield "dib-to-device-band", emf(dib_to_device(10, 20, (0, 0, 8, 6), info, bits[: 24 * 3], 2, 3))
    big = dib(24, 200, 150)
    yield "stretch-dib-large", emf(stretch_dib(0, 0, 200, 150, (0, 0, 200, 150), *big))
    mono, mask = dib(1)
    start = 8 + struct.calcsize("<" + B.MaskBlt.wire_layout)
    for depth in (4, 24):
        info, bits = dib(depth)
        for rop in (0xAACC0020, 0xCCAA0029, 0x55660046):
            tail = (
                0,
                0,
                0,
                start + len(info) + len(bits),
                len(mono),
                start + len(info) + len(bits) + len(mono),
                len(mask),
            )
            record = blit("MaskBlt", 10, 20, 8, 6, rop, 0, 0, info=info, bits=bits + mono + mask, tail=tail)
            yield f"mask-blt-{depth}-{rop:x}", emf(_sized(record, len(bits)))
    yield "mask-blt-no-mask", emf(blit("MaskBlt", 10, 20, 8, 6, 0xCC0020, 0, 0, info=info, bits=bits, tail=(0,) * 7))
    start = 8 + struct.calcsize("<" + B.PlgBlt.wire_layout)
    for name, corners in {"upright": (10, 20, 50, 20, 10, 50), "turned": (30, 20, 60, 40, 10, 50)}.items():
        yield f"plg-blt-{name}", emf(blit("PlgBlt", *corners, 0, 0, 8, 6, info=info, bits=bits, tail=(0,) * 7))
        tail = 0, 0, 0, start + len(info) + len(bits), len(mono), start + len(info) + len(bits) + len(mono), len(mask)
        record = blit("PlgBlt", *corners, 0, 0, 8, 6, info=info, bits=bits + mono + mask, tail=tail)
        yield f"plg-blt-{name}-mask", emf(_sized(record, len(bits)))
    for depth in (1, 8, 24, 32):
        info, bits = dib(depth)
        for blend in (0xFF0000, 0x800000, 0x1FF0000):
            record = blit("AlphaBlend", 10, 20, 40, 30, blend, 0, 0, info=info, bits=bits, tail=(8, 6))
            yield f"alpha-blend-{depth}-{blend:x}", emf(record)
        record = blit("TransparentBlt", 10, 20, 40, 30, 0x244907, 0, 0, info=info, bits=bits, tail=(8, 6))
        yield f"transparent-blt-{depth}", emf(record)
    yield "alpha-blend-on-drawing", emf(*brush(), F.Rectangle(5, 5, 60, 60), *SHAPES["blend"])
    red, blue, green = (0xFF00, 0, 0, 0), (0, 0, 0xFF00, 0), (0, 0xFF00, 0, 0)
    corners = (10, 20, *red), (110, 70, *blue), (30, 90, *green)
    for mode in (0, 1):
        yield f"gradient-{mode}", emf(V.GradientFill(NONE, mode, corners[:2], ((0, 1),)))
    yield "gradient-2", emf(V.GradientFill(NONE, 2, corners, ((0, 1, 2),)))
    yield "gradient-small", emf(V.GradientFill(NONE, 0, ((10, 20, *red), (14, 24, *blue)), ((0, 1),)))


def _sized(record, bits):
    """The record with its colour bits only ``bits`` bytes long, for a mask follows them."""
    from dataclasses import replace

    return replace(record, bits_size=bits)


def text_cases():
    yield "text-plain", emf(*font(), words("Abc xyz"))
    yield "text-no-font", emf(words("Abc xyz"))
    yield "text-no-advances", emf(*font(), words("Abc", advances=()))
    yield "text-uneven", emf(*font(), words("Abc", advances=(5, -3, 40)))
    yield "text-ansi", emf(*font(), words("Abcd", wide=False))
    yield "text-ansi-odd", emf(*font(), words("Abc", wide=False))
    yield "text-latin", emf(*font(), words("\xe9\u20ac\u2013"))
    yield "text-greek", emf(*font(), words("\u0391\u03b2c"))
    yield "text-greek-charset", emf(*font(charset=161), words("\u0391\u03b2c"))
    yield "text-russian-charset", emf(*font(charset=204, face="Arial"), words("\u0416\u0437c"))
    yield "text-japanese", emf(*font(charset=128, face="MS Gothic"), words("\u65e5\u672cA"))
    yield "text-symbol", emf(*font(charset=2, face="Symbol"), words("\uf061b"))
    yield "text-surrogates", emf(*font(), words("a\U0001f600b"))
    yield "text-glyphs", emf(*font(), words((3, 4, 5), options=0x10))
    yield "text-empty", emf(*font(), words("", options=2, rectangle=(10, 20, 60, 50)))
    for options in (2, 4, 6, 0x80, 0x100, 0x400, 0x800, 0x1000):
        yield f"text-options-{options:x}", emf(*font(), words("Abc", options=options, rectangle=(10, 20, 60, 50)))
    yield "text-pairs", emf(*font(), words("Abc", options=0x2000, advances=(12, 1, 13, -2, 14, 3)))
    for align in (1, 2, 6, 8, 24, 0x100):
        yield f"text-align-{align}", emf(*font(), F.SetTextAlign(align), F.MoveToEx(40, 50), words("Abc"), words("def"))
    yield "text-spaced", emf(*font(), F.SetTextJustification(30, 3), words("a b c d", advances=()))
    yield "text-compatible", emf(*font(), words("Abc", mode=1, scale=(26.46, 26.43)))
    yield (
        "text-compatible-turned",
        emf(F.SetWorldTransform(*TRANSFORMS["turn"]), *font(), words("Abc", mode=1, scale=(26.46, 26.43))),
    )
    yield "text-turned", emf(*font(escapement=300, orientation=300), words("Abc"))
    yield "text-decorated", emf(*font(underline=1, strikeout=1, italic=1, width=9), words("Abc"))
    yield "text-default-height", emf(*font(height=0), words("Abc"))
    yield "text-cell-height", emf(*font(height=30), words("Abc"))
    yield "text-long-face", emf(*font(face="A face whose name is 31 letters"), words("Abc"))
    yield "text-wide-face", emf(*font(face="\uff2d\uff33 \u660e\u671d", charset=128), words("Abc"))
    yield "text-long", emf(*font(), words("abc " * 200))
    yield "text-small", emf(*font(), small_text("Abc"), small_text("Abcd", 0x300), small_text("Abc", 0x2))
    yield "text-poly", emf(*font(), poly_text(("Abc", 10, 20), ("de", 30, 50)))
    yield (
        "text-mapped",
        emf(
            F.SetMapMode(8),
            F.SetWindowExtEx(1000, 500),
            F.SetViewportExtEx(200, 150),
            *font(height=-100),
            words("Abc", 100, 150, advances=(60, 60, 60)),
        ),
    )
    yield (
        "text-printer",
        emf(*font(height=-100), words("Abc", 100, 150, advances=(60, 60, 60)), box=(0, 0, 1200, 900), device=PRINTER),
    )
    yield (
        "text-clipped",
        emf(
            F.IntersectClipRect(10, 20, 90, 80),
            *font(),
            words("Abc", options=4, rectangle=(10, 20, 40, 50)),
            words("Abc"),
        ),
    )


def comment_cases():
    yield "comment", emf(V.Comment(b"PWMF and more"), *line())
    yield (
        "comment-group",
        emf(
            V.Comment(b"GDIC" + struct.pack("<I4iI", 2, 0, 0, 90, 90, 0)),
            *line(),
            V.Comment(b"GDIC" + struct.pack("<I", 3)),
        ),
    )
    plus = struct.pack("<HHIIIIII", 0x4001, 0, 28, 16, 0xDBC01002, 1, 96, 96)
    end = struct.pack("<HHII", 0x4002, 0, 12, 0)
    yield "emf-plus-dual", emf(V.Comment(b"EMF+" + plus), *line(), V.Comment(b"EMF+" + end))
    drawing = struct.pack("<HHII", 0x4009, 0, 16, 4) + struct.pack("<I", 0xFF00FF00)
    yield "emf-plus-only", emf(V.Comment(b"EMF+" + plus), V.Comment(b"EMF+" + drawing), V.Comment(b"EMF+" + end))
    inner = bytes.fromhex("010009000003140000000000050000000000") + bytes.fromhex(
        "0500000014020200010005000000130209000800030000000000"
    )
    comment = b"GDIC" + struct.pack("<IIIII", 0x80000001, 0x300, 0, 0, len(inner)) + inner
    yield "windows-metafile", emf(V.Comment(comment), *line())
    total = -(sum(struct.unpack(f"<{len(comment) // 2}H", comment[: len(comment) // 2 * 2]))) & 0xFFFF
    summed = comment[:12] + struct.pack("<I", total) + comment[16:]
    yield "windows-metafile-summed", emf(V.Comment(summed), *line())
    yield "long-comment", emf(V.Comment(b"PWMF" + bytes(20000)), *line())
    yield "unknown-record", emf(UnknownRecord(200, bytes(8)), *line())
    yield "draw-escape", emf(system_escape("DrawEscape"), *line())
    yield "ext-escape", emf(system_escape("ExtEscape"), *line())


def system_escape(name):
    kind = {"DrawEscape": 105, "ExtEscape": 106}[name]
    return UnknownRecord(kind, struct.pack("<II", 0x1000, 4) + b"abcd")


def cases():
    for group in (
        header_cases, state_cases, mapping_cases, shape_cases, pen_cases, brush_cases, object_cases, saved_cases,
        clip_cases, path_cases, bitmap_cases, text_cases, comment_cases,
    ):  # fmt: skip
        yield from group()
