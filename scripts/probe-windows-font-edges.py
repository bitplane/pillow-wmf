"""Observe raster and vector fonts at the edges of GDI's mapper, loader and text output.

Draws the cases of ``font_edge_cases`` with the controlled modules built
there and writes ``results.json``: how each module loaded, the face and
metrics each case realized, what each output call returned, the current
position and the pixels. Control characters may be drawn in a system face;
for those cases a metafile DC also records the output, and the fonts and
strings of its records name that face. Last, GDI is asked to link faces
(``EudcLoadLinkW``), and runs with characters the base faces lack show which
links it honours. Links last until the session ends.

With ``--large-links`` it links the faces and then only measures runs with a
character only a symbol link has, in the base face at ems up to where GDI
draws glyphs from their outlines rather than caching bitmaps. For each em,
the current position each run leaves from x = 0 and GetTextExtentExPointW:

    large height=H codes=C moved=R position=X,Y measured=R extent=CX,CY extents=E,...
"""

import argparse
import ctypes
import hashlib
import importlib.util
import json
import os
import shutil
import struct
import sys
from ctypes import wintypes
from pathlib import Path

from font_edge_cases import (
    AVERAGELESS_FACES,
    LINKS,
    OUTLINE_FACE,
    SIZE,
    cases,
    link_cases,
    link_modules,
    metafiles,
    modules,
)
from windows_wmf_render import bind, check, reference_surface, render_emf

FONTS = Path(__file__).resolve().parents[1] / "test/fonts"
FR_PRIVATE, TA_UPDATECP, ETO_GLYPH_INDEX = 0x10, 1, 0x10
EMR_EXTTEXTOUTW, EMR_EXTCREATEFONT = 84, 82

spec = importlib.util.spec_from_file_location("raster_probe", Path(__file__).with_name("probe-windows-raster-fonts.py"))
raster_probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(raster_probe)
LogFont, TextMetric, XForm = raster_probe.LogFont, raster_probe.TextMetric, raster_probe.XForm


def rectangles(image):
    """The surface as colour -> rectangles [x0, y0, x1, y1], white left out."""
    width, height = image.size
    data = image.tobytes()
    result, open_runs = {}, {}
    for y in range(height + 1):
        runs = {}
        if y < height:
            x, row = 0, data[y * width * 3 : (y + 1) * width * 3]
            while x < width:
                pixel = row[x * 3 : x * 3 + 3]
                end = x + 1
                while end < width and row[end * 3 : end * 3 + 3] == pixel:
                    end += 1
                if pixel != b"\xff\xff\xff":
                    runs[x, end, pixel.hex()] = open_runs.pop((x, end, pixel.hex()), y)
                x = end
        for (x0, x1, colour), top in open_runs.items():
            result.setdefault(colour, []).append([x0, top, x1, y])
        open_runs = runs
    return result


def records(data):
    """The fonts and strings of an EMF: ["font", face, height, width, charset, weight] and
    ["text", x, y, options, characters or glyph indices, advances]."""
    result, position = [], 0
    while position + 8 <= len(data):
        kind, size = struct.unpack_from("<II", data, position)
        body = data[position : position + size]
        if kind == EMR_EXTCREATEFONT:
            height, width, escapement, orientation, weight = struct.unpack_from("<5i", body, 12)
            face = body[40:104].decode("utf-16-le").split("\0")[0]
            result.append(["font", face, height, width, body[35], weight])
        elif kind == EMR_EXTTEXTOUTW:
            x, y, count, string, options = struct.unpack_from("<iiIII", body, 36)
            offset = struct.unpack_from("<I", body, 72)[0]
            codes = list(struct.unpack_from(f"<{count}H", body, string)) if count else []
            advances = list(struct.unpack_from(f"<{count}i", body, offset)) if count and offset else []
            result.append(["text", x, y, options, codes, advances])
        position += max(size, 8)
    return result


class Gdi:
    """The calls the cases make, bound once per DLL handle."""

    def __init__(self, gdi):
        ptr, integer, boolean, dword = ctypes.c_void_p, ctypes.c_int, wintypes.BOOL, wintypes.DWORD
        point = ctypes.POINTER(wintypes.POINT)
        signatures = {
            "CreateFontIndirectW": (ptr, ctypes.POINTER(LogFont)),
            "SelectObject": (ptr, ptr, ptr),
            "DeleteObject": (boolean, ptr),
            "GetTextFaceW": (integer, ptr, integer, ctypes.c_wchar_p),
            "GetTextMetricsW": (boolean, ptr, ctypes.POINTER(TextMetric)),
            "SetBkColor": (dword, ptr, dword),
            "SetBkMode": (integer, ptr, integer),
            "SetTextAlign": (wintypes.UINT, ptr, wintypes.UINT),
            "SetTextCharacterExtra": (integer, ptr, integer),
            "SetTextJustification": (boolean, ptr, integer, integer),
            "SetMapperFlags": (dword, ptr, dword),
            "SetGraphicsMode": (integer, ptr, integer),
            "SetWorldTransform": (boolean, ptr, ctypes.POINTER(XForm)),
            "SetWindowExtEx": (boolean, ptr, integer, integer, ptr),
            "SetViewportExtEx": (boolean, ptr, integer, integer, ptr),
            "SetMapMode": (integer, ptr, integer),
            "SetViewportOrgEx": (boolean, ptr, integer, integer, ptr),
            "SetWindowOrgEx": (boolean, ptr, integer, integer, ptr),
            "CreatePen": (ptr, integer, integer, dword),
            "LineTo": (boolean, ptr, integer, integer),
            "ArcTo": (boolean, ptr, *(integer,) * 8),
            "MoveToEx": (boolean, ptr, integer, integer, ptr),
            "GetCurrentPositionEx": (boolean, ptr, point),
            "ExtTextOutW": (boolean, ptr, integer, integer, wintypes.UINT, ptr, ptr, wintypes.UINT, ptr),
            "ExtTextOutA": (boolean, ptr, integer, integer, wintypes.UINT, ptr, ptr, wintypes.UINT, ptr),
            "GetTextExtentExPointW": (boolean, ptr, ptr, integer, integer, ptr, ptr, ctypes.POINTER(wintypes.SIZE)),
            "CreateEnhMetaFileW": (ptr, ptr, ctypes.c_wchar_p, ptr, ctypes.c_wchar_p),
            "CloseEnhMetaFile": (ptr, ptr),
            "GetEnhMetaFileBits": (wintypes.UINT, ptr, wintypes.UINT, ptr),
            "DeleteEnhMetaFile": (boolean, ptr),
        }
        for name, (result, *arguments) in signatures.items():
            setattr(self, name, bind(gdi, name, result, *arguments))


def select_font(api, dc, fields):
    request = LogFont(**{"weight": 400, **fields})
    font = check(api.CreateFontIndirectW(ctypes.byref(request)), "CreateFontIndirectW")
    return font, check(api.SelectObject(dc, font), "SelectObject")


def draw(api, dc, case, size):
    """Set the DC up as the case says and draw its lines; what each call reported."""
    x, y = 24, 24
    if world := case.get("world"):
        check(api.SetGraphicsMode(dc, 2), "SetGraphicsMode")
        x, y = size[0] // 2, size[1] // 2
        m11, m12, m21, m22 = world
        transform = XForm(m11, m12, m21, m22, x - (m11 * x + m21 * y), y - (m12 * x + m22 * y))
        check(api.SetWorldTransform(dc, ctypes.byref(transform)), "SetWorldTransform")
    elif page := case.get("page"):
        x, y = size[0] // 2, size[1] // 2
        check(api.SetMapMode(dc, 8), "SetMapMode")
        check(api.SetWindowExtEx(dc, *size, None), "SetWindowExtEx")
        check(api.SetViewportExtEx(dc, int(size[0] * page[0]), int(size[1] * page[1]), None), "SetViewportExtEx")
        check(api.SetWindowOrgEx(dc, x, y, None), "SetWindowOrgEx")
        check(api.SetViewportOrgEx(dc, x, y, None), "SetViewportOrgEx")
    elif case.get("align", 0) & 6:
        x = size[0] // 2
    if zoom := case.get("zoom"):
        numerator, denominator = zoom
        check(api.SetWindowExtEx(dc, size[0] * denominator, size[1] * denominator, None), "SetWindowExtEx")
        check(api.SetViewportExtEx(dc, size[0] * numerator, size[1] * numerator, None), "SetViewportExtEx")
        x, y = x * denominator // numerator, y * denominator // numerator
    api.SetMapperFlags(dc, case.get("mapper_flags", 0))
    font, previous = select_font(api, dc, case["font"])
    try:
        result = {}
        name, metric = ctypes.create_unicode_buffer(64), TextMetric()
        check(api.GetTextFaceW(dc, 64, name), "GetTextFaceW")
        check(api.GetTextMetricsW(dc, ctypes.byref(metric)), "GetTextMetricsW")
        result["face"] = name.value
        fields = ("height", "ascent", "internal_leading", "average_width", "overhang", "weight", "charset")
        result["metrics"] = [getattr(metric, field) for field in fields]
        api.SetBkColor(dc, 0xC0C0C0)
        api.SetBkMode(dc, 2 if case.get("opaque", True) else 1)
        api.SetTextCharacterExtra(dc, case.get("extra", 0))
        if justify := case.get("justify"):
            breaks, extra = justify
            check(api.SetTextJustification(dc, extra, breaks), "SetTextJustification")
        update = case.get("update", False)
        api.SetTextAlign(dc, case.get("align", 0) | (TA_UPDATECP if update else 0))
        returned, positions, extents = [], [], []
        for index, line in enumerate(case["lines"]):
            options = case.get("options", 0)
            wide = isinstance(line, str)
            if isinstance(line, dict):
                options |= ETO_GLYPH_INDEX
                line, wide = line["glyphs"], True
                buffer = (wintypes.WORD * len(line))(*line)
            elif wide:
                codes = [ord(character) for character in line]
                buffer = (wintypes.WORD * len(codes))(*codes)
                whole, partial = wintypes.SIZE(), (ctypes.c_int * len(codes))()
                if api.GetTextExtentExPointW(dc, buffer, len(codes), 0, None, partial, ctypes.byref(whole)):
                    extents.append([list(partial), whole.cx, whole.cy])
            else:
                buffer = (ctypes.c_ubyte * len(line))(*line)
            values = case.get("advances")
            advances = (ctypes.c_int * len(values))(*values) if values else None
            top = y + index * case.get("step", 36)
            if update:
                check(api.MoveToEx(dc, x, top, None), "MoveToEx")
            if case.get("arc"):
                box = x - 21, top - 14, x + 20, top + 15
                check(api.ArcTo(dc, *box, x + 40, top, x + 40, top + 37), "ArcTo")
            output = api.ExtTextOutW if wide else api.ExtTextOutA
            for _ in range(2 if update else 1):
                returned.append(output(dc, x, top, options, None, buffer, len(buffer), advances))
                if update:
                    point = wintypes.POINT()
                    check(api.GetCurrentPositionEx(dc, ctypes.byref(point)), "GetCurrentPositionEx")
                    positions.append([point.x, point.y])
        if line := case.get("line_to"):
            pen = check(api.CreatePen(0, 0, 0x0000FF), "CreatePen")
            held = check(api.SelectObject(dc, pen), "SelectObject")
            check(api.LineTo(dc, x + line[0], y + line[1]), "LineTo")
            api.SelectObject(dc, held)
            api.DeleteObject(pen)
        result |= {"returned": returned}
        if positions:
            result["positions"] = positions
        if extents:
            result["extents"] = extents
        return result
    finally:
        api.SelectObject(dc, previous)
        api.DeleteObject(font)


def recorded(api, reference, case, size):
    dc = check(api.CreateEnhMetaFileW(reference, None, None, None), "CreateEnhMetaFileW")
    try:
        drawn = draw(api, dc, case, size)
    finally:
        metafile = check(api.CloseEnhMetaFile(dc), "CloseEnhMetaFile")
    try:
        length = api.GetEnhMetaFileBits(metafile, 0, None)
        buffer = ctypes.create_string_buffer(length)
        api.GetEnhMetaFileBits(metafile, length, buffer)
        if "line_to" in case:
            return [drawn["positions"], list(struct.unpack_from("<4i", buffer.raw, 8))]
        return records(buffer.raw)
    finally:
        api.DeleteEnhMetaFile(metafile)


class Results:
    def __init__(self, output):
        self.output = output
        self.data = {"modules": {}, "cases": {}, "metafiles": {}, "links": {}, "images": {}}

    def image(self, name, image):
        drawn = rectangles(image)
        key = hashlib.sha256(json.dumps(drawn, sort_keys=True).encode()).hexdigest()[:12]
        self.data["images"][key] = drawn
        image.save(self.output / f"{name}.png")
        return key

    def write(self):
        text = json.dumps(self.data, separators=(",", ":"), sort_keys=True)
        (self.output / "results.json").write_text(text, encoding="utf-8")


def run(results, name, case):
    size = tuple(case.get("size", SIZE))
    with reference_surface(*size) as (gdi, dc, bits):
        api = Gdi(gdi)
        result = draw(api, dc, case, size)
        result["image"] = results.image(name, raster_probe.capture(bits, *size))
    if case.get("record"):
        with reference_surface(*size) as (gdi, dc, _):
            result["recording" if "line_to" in case else "records"] = recorded(Gdi(gdi), dc, case, size)
    results.data["cases"][name] = result
    print(f"{name}: " + json.dumps({key: value for key, value in result.items() if key != "image"}), flush=True)


def add_font(path, flags):
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    add = bind(gdi, "AddFontResourceExW", ctypes.c_int, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    ctypes.set_last_error(0)
    count = add(str(path.resolve()), flags, None)
    print(f"module {path.name}: fonts={count} error={ctypes.get_last_error()}", flush=True)
    return count


def load_links(results, output):
    """Load the base fonts for every process and ask GDI for each link."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    link = bind(gdi, "EudcLoadLinkW", wintypes.BOOL, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_int)
    paths = {path.name: path for path in FONTS.iterdir() if path.suffix in (".ttf", ".fon")}
    paths |= {path.name: path for path in (FONTS / "broken").iterdir()}
    for name, data in link_modules().items():
        paths[name] = output / name
        paths[name].write_bytes(data)
    for name in ("link-raster.fon", "link-base.fon", "layout.ttf", "cp932.ttf", "encoding.ttf"):
        add_font(paths[name], 0)
    for _, name in AVERAGELESS_FACES:
        add_font(paths[name], FR_PRIVATE)
    system_fonts = Path(os.environ["SYSTEMROOT"]) / "Fonts"
    for base, linked, face in LINKS:
        installed = system_fonts / f"pwe-{linked}"
        shutil.copy(paths[linked], installed)
        attempts = {}
        for target in (installed.name, str(installed), str(paths[linked].resolve())):
            ctypes.set_last_error(0)
            value = link(base, target + (f",{face}" if face else ""), 0, 0)
            attempts[target] = [value, ctypes.get_last_error()]
            if value:
                break
        results.data["links"][f"{base} > {linked}"] = list(attempts.values())
        print(f"link {base!r} > {linked}: {attempts}", flush=True)


# A base face whose symbol link draws its missing characters, and runs measured in it.
LARGE_BASE = "Pillow WMF Encoding"
LARGE_RUNS = ("A", "\uf041", "A\uf041A")
LARGE_HEIGHTS = (-100, -300, -600, -1000, -2000)


def large_links(api):
    """The advances of runs in a linked symbol face at ems drawn from outlines."""
    for height in LARGE_HEIGHTS:
        for text in LARGE_RUNS:
            with reference_surface(*SIZE) as (_, dc, _):
                font, previous = select_font(api, dc, {"height": height, "quality": 3, "face": LARGE_BASE})
                check(api.SetTextAlign(dc, 24 | TA_UPDATECP) != 0xFFFFFFFF, "SetTextAlign")
                check(api.MoveToEx(dc, 0, SIZE[1] // 2, None), "MoveToEx")
                characters = (wintypes.WORD * len(text))(*map(ord, text))
                moved = api.ExtTextOutW(dc, 0, 0, 0, None, characters, len(text), None)
                point = wintypes.POINT()
                check(api.GetCurrentPositionEx(dc, ctypes.byref(point)), "GetCurrentPositionEx")
                partial, extent = (ctypes.c_int * len(text))(), wintypes.SIZE()
                measured = api.GetTextExtentExPointW(dc, characters, len(text), 0, None, partial, ctypes.byref(extent))
                api.SelectObject(dc, previous)
                api.DeleteObject(font)
            codes = ",".join(f"{ord(character):04X}" for character in text)
            print(
                f"large height={height} codes={codes} moved={moved} position={point.x},{point.y}"
                f" measured={measured} extent={extent.cx},{extent.cy} extents={list(partial)}",
                flush=True,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--links", action="store_true", help="Only link faces and draw the linked runs")
    parser.add_argument("--large-links", action="store_true", help="Only link faces and measure large linked runs")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    results = Results(args.output)
    if args.large_links:
        try:
            load_links(results, args.output)
            large_links(Gdi(ctypes.WinDLL("gdi32", use_last_error=True)))
        finally:
            results.write()
        return 0
    failed = False
    try:
        for name, data in () if args.links else modules().items():
            path = args.output / name
            path.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            results.data["modules"][name] = [add_font(path, FR_PRIVATE), digest]
        if not args.links:
            add_font(FONTS / OUTLINE_FACE[1], FR_PRIVATE)
        for name, case in () if args.links else cases().items():
            try:
                run(results, name, case)
            except OSError as error:
                failed = True
                print(f"{name}: {error}", flush=True)
        for name, data in () if args.links else metafiles().items():
            image = render_emf(data, *SIZE)
            results.data["metafiles"][name] = [results.image(f"emf-{name}", image), hashlib.sha256(data).hexdigest()]
            dark = image.convert("L").point(lambda v: 255 if v < 128 else 0)
            print(f"emf {name}: ink={dark.getbbox()}", flush=True)
        try:
            load_links(results, args.output)
        except OSError as error:
            print(f"links: {error}", flush=True)
        for name, case in link_cases().items():
            run(results, name, case)
    finally:
        results.write()
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
