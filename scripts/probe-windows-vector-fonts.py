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
    for face in LOADED:
        key = face.removeprefix("Pillow WMF Vector").strip().lower() or "ansi"
        for height in (0, 40, 57):
            add(f"{key}-height-{height}", {"face": face, "height": height})
        add(f"{key}-width-13", {"face": face, "width": 13})
    for face in SYSTEM_FACES:
        for height in (0, 40, -32):
            add(f"system-{face.lower()}-height-{height}", {"face": face, "height": height})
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
            first_moves = []
            base = header["bits_offset"]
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


TRANSPLANT_FAMILY = "Pillow WMF Vector Transplant"


def resource_entries(data):
    """(type, offset, length, flags, id) of each resource of an NE module."""
    ne = int.from_bytes(data[0x3C:0x40], "little")
    position = ne + int.from_bytes(data[ne + 0x24 : ne + 0x26], "little")
    shift = int.from_bytes(data[position : position + 2], "little")
    position += 2
    entries = []
    while kind := int.from_bytes(data[position : position + 2], "little"):
        count = int.from_bytes(data[position + 2 : position + 4], "little")
        for index in range(count):
            offset, length, flags, ident = unpack_from("<HHHH", data, position + 8 + 12 * index)
            entries.append((kind, offset << shift, length << shift, flags, ident))
        position += 8 + 12 * count
    return entries


def transplant(module, font):
    """``module`` with its one font resource, and its FONTDIR entry, replaced by ``font``."""
    data = bytearray(module)
    entries = {kind: entry for kind, *entry in resource_entries(module)}
    offset, length, _, ident = entries[0x8008]
    if len(font) > length:
        raise ValueError("Font larger than the resource slot")
    data[offset : offset + length] = font.ljust(length, b"\0")
    face = font[int.from_bytes(font[105:109], "little") :].split(b"\0", 1)[0]
    fontdir = pack("<HH", 1, ident & 0x7FFF) + font[:109] + bytes(4) + b"\0" + face + b"\0"
    offset, length, _, _ = entries[0x8007]
    if len(fontdir) > length:
        raise ValueError("Font directory larger than the resource slot")
    data[offset : offset + length] = fontdir.ljust(length, b"\0")
    return bytes(data)


def load_experiments(directory):
    """Log how many fonts native GDI loads from containers mixing Windows' and ours.

    The modules are built here from Windows' own files and removed after;
    they are not saved with the observations.
    """
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    add = bind(gdi, "AddFontResourceExW", ctypes.c_int, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    remove = bind(gdi, "RemoveFontResourceExW", wintypes.BOOL, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    real = (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/modern.fon").read_bytes()
    real_font = fon_resources(real)[0]
    ours = vector_fnt_bytes(face=TRANSPLANT_FAMILY)
    experiments = {
        "copy-private": (real, 0x10),
        "ours-public": (vector_modules()["pillow-wmf-vector.fon"], 0),
        "their-container-our-font": (transplant(real, ours), 0x10),
        "our-container-their-font": (fon_bytes([real_font[: int.from_bytes(real_font[2:6], "little")]]), 0x10),
    }
    loaded = []
    for label, (data, flags) in experiments.items():
        path = directory / f"{label}.fon"
        path.write_bytes(data)
        count = add(str(path), flags, None)
        print(f"experiment {label}: fonts={count} error={ctypes.get_last_error() if not count else 0}", flush=True)
        if count and label == "their-container-our-font":
            loaded.append((path, flags))
        elif count:
            remove(str(path), flags, None)
    return loaded, lambda: [remove(str(path), flags, None) for path, flags in loaded]


def main():
    global PRIMARY, LOADED
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    describe_system_fonts()
    modules = []
    for name, data in vector_modules().items():
        path = args.output / name
        path.write_bytes(data)
        modules.append(path)
    scratch = tempfile.TemporaryDirectory()
    transplanted, release = load_experiments(Path(scratch.name))
    with optional_fonts(modules) as fonts:
        loaded = {Path(path).name for path in fonts.loaded}
        LOADED = tuple(face for face, name in zip(VARIANTS, vector_modules(), strict=True) if name in loaded)
        if transplanted:
            LOADED += (TRANSPLANT_FAMILY,)
        preferred = sorted(LOADED, key=lambda face: (VARIANTS.get(face, {}).get("charset", 0) != 0, face != FAMILY))
        PRIMARY = preferred[0] if preferred else FAMILY
        print(f"primary face={PRIMARY!a} loaded={LOADED!a}", flush=True)
        with reference_surface(*SIZE) as (gdi, dc, _):
            for family in (*VARIANTS, TRANSPLANT_FAMILY, *SYSTEM_FACES):
                enumerate_strikes(gdi, dc, family)
        try:
            for name, (fields, setup) in cases().items():
                with reference_surface(*SIZE) as (gdi, dc, bits):
                    measure(gdi, dc, bits, name, fields, setup, args.output)
        finally:
            release()
            scratch.cleanup()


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
    origin, advances, codes, indices = ORIGIN, None, TEXT, None
    alignment, update, options, rectangle = 0, False, 0, None
    spacing, objects = [], []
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
        elif kind == "flip":
            sx, sy = value
            check(set_window(dc, SIZE[0], SIZE[1], None), "SetWindowExtEx")
            check(set_viewport(dc, sx * SIZE[0], sy * SIZE[1], None), "SetViewportExtEx")
            check(set_viewport_origin(dc, SIZE[0] if sx < 0 else 0, SIZE[1] if sy < 0 else 0, None), "SetViewportOrgEx")
            origin = CENTRE
        elif kind == "centre":
            origin = CENTRE
        elif kind == "align":
            alignment = value
        elif kind == "update":
            update = True
        elif kind == "advances":
            advances = value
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
        spaced = (integer * len(drawn))(*advances) if advances else None

        def draw():
            ok = True
            for _ in range(2 if update else 1):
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
        image = capture(bits, *SIZE)
        expected = fields.get("face", PRIMARY)
        substituted = "" if expected == selected.value else " SUBSTITUTED"
        system = expected in SYSTEM_FACES
        if not system:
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
                shown = [(p.x, p.y, t) for p, t in zip(points, types, strict=True)][: 0 if system else MAX_PATH_POINTS]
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
        select(dc, previous)
        delete_object(font)
        for handle in objects:
            delete_object(handle)


if __name__ == "__main__":
    main()
