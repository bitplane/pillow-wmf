"""Observe which design of a variable font GDI draws, and whether an EMF font record's axis values choose it.

For each request of ``axis_cases`` it prints what GDI realizes, asked directly (``CreateFontIndirectExW``) and while it
plays an EMF with the record (``EnumEnhMetaFile``). The letters of the fonts measure their axes (see ``axis_font.py``),
so their widths at an em of 1000 pixels give the weight and width drawn:

    NAME direct|played face=F names=... bold=W ascent=N average=N A=(a,b,c) B=(a,b,c) weight=W width=W held=... ink=(...)

``held`` is the signature, count and values that GDI kept, ``ink`` the box of what the EMF draws. It also prints what
the fonts are enumerated as, and asks for that again; what GDI keeps for a font that does not exist; any signature with
which the values matter; the font records GDI itself writes for the requests; and where GDI+ draws some of the EMFs.

With ``--styles`` it instead lists the families and styles that GDI and GDI+ make of the fonts of ``style_font.py``, and
what each family gives for some weights, upright and italic:

    NAME direct WEIGHT upright|italic face=F ... (as above, B's width being another axis)
    gdiplus FAMILY STYLE available=N em=N ascent=N descent=N line=N ink=[columns with ink at 200 pixels per em]
    lines FAMILY SIZE TEXT letters=[columns with ink] line=(columns of the underline)

A font that is loaded from memory, as one that a print spool file carries, is asked the same, and drawn with by a print
job made of such a file, where there is a printer that writes PDF.
"""

import argparse
import ctypes
import hashlib
import importlib.util
import struct
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

from axis_cases import BARE, NAMED, POSTSCRIPT, extension, logfont, metafile, requests
from axis_font import BARE_PATH, FONT_PATH, variable_font
from emfplus_fonts import installed_fonts
from style_font import CURVED, DRAWN, FOLDER, FONTS, STATIC, style_font
from windows_wmf_render import (
    HANDLE,
    HANDLE_OUT,
    bind,
    check,
    gdiplus_render,
    gdiplus_session,
    reference_surface,
    render_emf,
    render_emf_plus,
)

EM, SIZE, SMALL = 1000, (1800, 1200), 100
EMR_SELECTOBJECT, EMR_EXTCREATEFONT = 37, 82
FR_PRIVATE = 0x10
WEIGHTS = (400, 550, 551, 600, 601, 625, 650, 651, 699, 700, 701, 750, 751, 800, 801, 900, 1000)

spec = importlib.util.spec_from_file_location("raster_probe", Path(__file__).with_name("probe-windows-raster-fonts.py"))
raster_probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(raster_probe)
TextMetric = raster_probe.TextMetric
PTR, INT, BOOL, DWORD, UINT = ctypes.c_void_p, ctypes.c_int, wintypes.BOOL, wintypes.DWORD, wintypes.UINT


def text_of(data):
    return data.decode("utf-16-le", "replace").split("\0")[0]


class Gdi:
    def __init__(self, gdi):
        self.play_type = ctypes.WINFUNCTYPE(INT, PTR, PTR, PTR, INT, wintypes.LPARAM)
        self.family_type = ctypes.WINFUNCTYPE(INT, PTR, PTR, DWORD, wintypes.LPARAM)
        signatures = {
            "CreateFontIndirectExW": (PTR, PTR),
            "SelectObject": (PTR, PTR, PTR),
            "DeleteObject": (BOOL, PTR),
            "GetCurrentObject": (PTR, PTR, UINT),
            "GetObjectW": (INT, PTR, INT, PTR),
            "GetTextFaceW": (INT, PTR, INT, ctypes.c_wchar_p),
            "GetTextMetricsW": (BOOL, PTR, ctypes.POINTER(TextMetric)),
            "GetOutlineTextMetricsW": (UINT, PTR, UINT, PTR),
            "GetCharABCWidthsW": (BOOL, PTR, UINT, UINT, PTR),
            "SetEnhMetaFileBits": (PTR, UINT, PTR),
            "PlayEnhMetaFileRecord": (BOOL, PTR, PTR, PTR, UINT),
            "EnumEnhMetaFile": (BOOL, PTR, PTR, self.play_type, PTR, PTR),
            "EnumFontFamiliesExW": (INT, PTR, PTR, self.family_type, wintypes.LPARAM, DWORD),
            "CreateEnhMetaFileW": (PTR, PTR, ctypes.c_wchar_p, PTR, ctypes.c_wchar_p),
            "CloseEnhMetaFile": (PTR, PTR),
            "GetEnhMetaFileBits": (UINT, PTR, UINT, PTR),
            "DeleteEnhMetaFile": (BOOL, PTR),
            "ExtTextOutW": (BOOL, PTR, INT, INT, UINT, PTR, ctypes.c_wchar_p, UINT, PTR),
        }
        for name, (result, *arguments) in signatures.items():
            setattr(self, name, bind(gdi, name, result, *arguments))


def realized(api, dc):
    """What the selected font is, in one line."""
    name, metric = ctypes.create_unicode_buffer(64), TextMetric()
    api.GetTextFaceW(dc, 64, name)
    api.GetTextMetricsW(dc, ctypes.byref(metric))
    style = "-"
    if size := api.GetOutlineTextMetricsW(dc, 0, None):
        buffer = ctypes.create_string_buffer(size)
        api.GetOutlineTextMetricsW(dc, size, buffer)
        names = struct.unpack_from("<4Q", buffer.raw, 200)
        style = "/".join(text_of(buffer.raw[offset:]) for offset in names)
    widths = (INT * 6)()
    found = api.GetCharABCWidthsW(dc, 0x41, 0x42, widths)
    line = f"face={name.value!r} names={style!r} bold={metric.weight} ascent={metric.ascent}"
    line += f" average={metric.average_width}"
    if found:
        a, b = tuple(widths[:3]), tuple(widths[3:])
        line += f" A={a} B={b} weight={(a[1] - 20) * 5} width={b[1] / 3:g}"
        line += f" by-advance={(sum(a) - 200) * 2},{(sum(b) - 100) / 4:g}"
    held = ctypes.create_string_buffer(420)
    length = api.GetObjectW(api.GetCurrentObject(dc, 6), 420, held)
    if length >= 356:
        signature, count, *values = struct.unpack_from("<II4i", held.raw, 348)
        line += f" held={length}:{signature:#x},{count},{values}"
    else:
        line += f" held={length}"
    return line


def direct(api, dc, fields, data):
    """The font asked for by CreateFontIndirectExW, None where that refuses it."""
    request = (logfont(fields, EM).to_bytes() + data).ljust(420, b"\0")[:420]
    font = api.CreateFontIndirectExW(ctypes.create_string_buffer(request, 420))
    if not font:
        return None
    previous = api.SelectObject(dc, font)
    try:
        return realized(api, dc)
    finally:
        api.SelectObject(dc, previous)
        api.DeleteObject(font)


def played(api, dc, source):
    """What is realized after each font the EMF selects."""
    result = []

    @api.play_type
    def visit(target, table, record, count, _):
        kind, _, handle = struct.unpack("<III", ctypes.string_at(record, 12))
        done = api.PlayEnhMetaFileRecord(target, table, record, count)
        if kind == EMR_EXTCREATEFONT and not done:
            result.append("REFUSED")
        if kind == EMR_SELECTOBJECT and not handle & 0x80000000:
            result.append(realized(api, target))
        return 1

    handle = check(api.SetEnhMetaFileBits(len(source), ctypes.create_string_buffer(source)), "SetEnhMetaFileBits")
    try:
        api.EnumEnhMetaFile(dc, handle, visit, None, ctypes.byref(wintypes.RECT(0, 0, *SIZE)))
    finally:
        api.DeleteEnhMetaFile(handle)
    return result


def ink(image):
    return image.convert("L").point(lambda value: 255 if value < 128 else 0).getbbox()


def written(api, dc, fields, data):
    """The bytes after the LOGFONT that GDI writes to an EMF."""
    meta = check(api.CreateEnhMetaFileW(dc, None, None, None), "CreateEnhMetaFileW")
    request = (logfont(fields, EM).to_bytes() + data).ljust(420, b"\0")[:420]
    font = api.CreateFontIndirectExW(ctypes.create_string_buffer(request, 420))
    previous = api.SelectObject(meta, font) if font else None
    api.ExtTextOutW(meta, 0, 0, 0, None, "AB", 2, None)
    if previous:
        api.SelectObject(meta, previous)
    handle = check(api.CloseEnhMetaFile(meta), "CloseEnhMetaFile")
    if font:
        api.DeleteObject(font)
    size = api.GetEnhMetaFileBits(handle, 0, None)
    buffer = ctypes.create_string_buffer(size)
    api.GetEnhMetaFileBits(handle, size, buffer)
    api.DeleteEnhMetaFile(handle)
    result, position = [], 0
    while position + 8 <= size:
        kind, length = struct.unpack_from("<II", buffer.raw, position)
        if kind == EMR_EXTCREATEFONT:
            body = buffer.raw[position + 104 : position + length]
            result.append((length, text_of(body[:128]), text_of(body[128:192]), body[256:].hex()))
        position += max(length, 8)
    return result


def families(api, dc, chosen=lambda name: name.startswith("Pillow WMF") and "Axes" in name):
    """The families of the test fonts: GDI makes some of the instances' names."""
    found = set()

    @api.family_type
    def visit(font, metric, kind, _):
        found.add(text_of(ctypes.string_at(font, 420)[28:92]))
        return 1

    api.EnumFontFamiliesExW(
        dc, ctypes.create_string_buffer(logfont({"face": "", "charset": 1}, 0).to_bytes()), visit, 0, 0
    )
    return sorted(filter(chosen, found))


def enumerated(api, dc, face):
    """Print the faces of a family, and return them as requests like those of ``axis_cases``."""
    requests = []

    @api.family_type
    def visit(font, metric, kind, _):
        data, metrics = ctypes.string_at(font, 420), ctypes.string_at(metric, 748)
        weight = struct.unpack_from("<i", data, 16)[0]
        names = [text_of(data[start:end]) for start, end in ((28, 92), (92, 220), (220, 284), (284, 348))]
        vector = struct.unpack_from("<II4i", data, 348)
        flags = struct.unpack_from("<I", metrics, 60)[0]
        reserved, count = struct.unpack_from("<II", metrics, 100)
        axes = []
        for index in range(min(count, 16) if reserved == 0x08007664 or count <= 16 else 0):
            minimum, maximum = struct.unpack_from("<ii", metrics, 108 + 40 * index)
            axes.append((minimum, maximum, text_of(metrics[116 + 40 * index : 148 + 40 * index])))
        print(
            f"enumerated {face!r}: {names} weight={weight} kind={kind} flags={flags:#x} vector={vector}"
            f" axes={reserved:#x},{count},{axes}",
            flush=True,
        )
        requests.append(
            ({"face": names[0], "weight": weight, "italic": data[20]}, data[92 : 356 + 4 * min(vector[1], 16)])
        )
        return 1

    api.EnumFontFamiliesExW(
        dc, ctypes.create_string_buffer(logfont({"face": face, "charset": 1}, 0).to_bytes()), visit, 0, 0
    )
    return requests


def handed_back(faces):
    """Requests with what GDI enumerated: as it was, with other values, and with the values but no names."""
    result = {}
    for index, (fields, data) in enumerate(faces):
        signature, count, *values = struct.unpack(f"<II{len(data) // 4 - 66}i", data[256:])
        key = f"back-{index}-{fields['face'].removeprefix('Pillow WMF ')}-{'-'.join(str(v >> 16) for v in values)}"
        result[key] = fields, data
        if not count:
            continue
        for name, others in (
            ("moved", (650 << 16, 130 << 16)),
            ("whole", (700, 100)),
            ("far", (1000 << 16, 300 << 16)),
            ("one", (700 << 16,)),
        ):
            result[f"{key}-{name}"] = (
                fields,
                data[:256] + struct.pack(f"<II{len(others)}i", signature, len(others), *others),
            )
        result[f"{key}-unnamed"] = fields, bytes(256) + data[256:]
        result[f"{key}-bold"] = fields | {"weight": 700}, data
        result[f"{key}-plain-signature"] = fields, data[:256] + struct.pack("<I", 0x08007664) + data[260:]
    return result


def signatures(api, dc):
    """The signatures with which the values choose the design, and with which GDI keeps them."""
    for face in NAMED, POSTSCRIPT, BARE:
        plain = direct(api, dc, {"face": face, "weight": 400}, extension())
        for signature in range(0x08007600, 0x08007700):
            for values in ((700 << 16, 100 << 16), (650 << 16, 130 << 16), (700, 100)):
                line = direct(api, dc, {"face": face, "weight": 400}, extension(*values, signature=signature))
                if (
                    line is None
                    or line.split(" held=")[0] != plain.split(" held=")[0]
                    or f"{signature:#x},0," not in line
                ):
                    print(f"signature {signature:#x} {face} {values} {line}", flush=True)


def kept(api):
    """What GDI keeps of the values before any font is chosen."""
    for face in "No Such Font", "Arial", NAMED:
        for signature in 0x08007664, 0x08007674, 0x08007663:
            request = logfont({"face": face}, EM).to_bytes() + extension(700, 100, signature=signature)
            font = api.CreateFontIndirectExW(ctypes.create_string_buffer(request.ljust(420, b"\0"), 420))
            held = ctypes.create_string_buffer(420)
            length = api.GetObjectW(font, 420, held)
            print(f"kept {face!r} {signature:#x}: {length} {struct.unpack_from('<II2i', held.raw, 348)}", flush=True)
            api.DeleteObject(font)


class RectF(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("x", "y", "width", "height")]


REAL, SHORT_OUT = ctypes.c_float, ctypes.POINTER(ctypes.c_ushort)
METRICS = {"em": "GdipGetEmHeight", "ascent": "GdipGetCellAscent", "descent": "GdipGetCellDescent"}
METRICS |= {"line": "GdipGetLineSpacing"}
GDIPLUS_API = dict.fromkeys(METRICS.values(), (HANDLE, INT, SHORT_OUT)) | {
    "GdipNewInstalledFontCollection": (HANDLE_OUT,),
    "GdipGetFontCollectionFamilyCount": (HANDLE, ctypes.POINTER(INT)),
    "GdipGetFontCollectionFamilyList": (HANDLE, INT, ctypes.POINTER(HANDLE), ctypes.POINTER(INT)),
    "GdipIsStyleAvailable": (HANDLE, INT, ctypes.POINTER(INT)),
    "GdipCreateFont": (HANDLE, REAL, INT, INT, HANDLE_OUT),
    "GdipDeleteFont": (HANDLE,),
    "GdipCreateSolidFill": (UINT, HANDLE_OUT),
    "GdipDeleteBrush": (HANDLE,),
    "GdipDrawString": (HANDLE, ctypes.c_wchar_p, INT, HANDLE, ctypes.POINTER(RectF), HANDLE, HANDLE),
    "GdipSetTextRenderingHint": (HANDLE, INT),
    "GdipStringFormatGetGenericTypographic": (HANDLE_OUT,),
}


def columns(image):
    """The runs of columns with ink."""
    ink = image.convert("L").point(lambda value: 255 if value < 128 else 0)
    filled = [bool(ink.crop((x, 0, x + 1, ink.height)).getbbox()) for x in range(ink.width)]
    edges = [x for x in range(ink.width) if filled[x] != (x > 0 and filled[x - 1])]
    return list(zip(edges[::2], edges[1::2], strict=False))


def listed_families(gdiplus):
    """GDI+'s families by name."""
    collection, count = HANDLE(), INT()
    gdiplus("GdipNewInstalledFontCollection", ctypes.byref(collection))
    gdiplus("GdipGetFontCollectionFamilyCount", collection, ctypes.byref(count))
    handles = (HANDLE * count.value)()
    gdiplus("GdipGetFontCollectionFamilyList", collection, count, handles, ctypes.byref(count))
    result = {}
    for handle in map(HANDLE, handles):
        name = ctypes.create_unicode_buffer(32)
        gdiplus("GdipGetFamilyName", handle, name, 0)
        result[name.value] = handle
    return result


def drawn_text(gdiplus, family, text, size, style, hint=0):
    """A picture of text by GDI+, from the left edge on."""
    layout, typographic = RectF(0, 0, 900, 300), HANDLE()
    gdiplus("GdipStringFormatGetGenericTypographic", ctypes.byref(typographic))
    with (
        gdiplus.created("GdipCreateFont", family, size, style, 2, delete="GdipDeleteFont") as font,
        gdiplus.created("GdipCreateSolidFill", 0xFF000000, delete="GdipDeleteBrush") as brush,
    ):

        def draw(graphics):
            gdiplus("GdipSetTextRenderingHint", graphics, hint)
            gdiplus("GdipDrawString", graphics, text, len(text), font, ctypes.byref(layout), typographic, brush)

        return gdiplus_render(gdiplus, 900, 300, draw)


def gdiplus_styles():
    """What GDI+ lists of the fonts and draws for each of the four styles, and how long its lines are."""
    with gdiplus_session(api=GDIPLUS_API) as gdiplus:
        families = listed_families(gdiplus)
        for name, handle in families.items():
            if not name.startswith("Styles"):
                continue
            for style in range(4):
                available, line = INT(), f"gdiplus {name!r} {style}"
                try:
                    gdiplus("GdipIsStyleAvailable", handle, style, ctypes.byref(available))
                    line += f" available={available.value}"
                    for key, function in METRICS.items():
                        value = ctypes.c_ushort()
                        gdiplus(function, handle, style, ctypes.byref(value))
                        line += f" {key}={value.value}"
                    line += f" ink={columns(drawn_text(gdiplus, handle, 'AB', 200, style))}"
                except OSError as error:
                    line += f" {error}"
                print(line, flush=True)
        for family in DRAWN, f"{DRAWN} SemiBold", f"{DRAWN} Light", CURVED, f"{CURVED} SemiBold":
            for text in "AB", "BA", "\u0627\u062f", "\u062f\u0627":
                for size in range(10, 41):
                    drawn_line(gdiplus, families[family], f"{family!r} {size} {ascii(text)}", text, size)


def drawn_line(gdiplus, family, name, text, size):
    """Print where letters are, and where the line under them, which is the lowest ink there is."""
    letters, both = (drawn_text(gdiplus, family, text, size, style, 1) for style in (1, 5))
    left, _, right, bottom = ink(both)
    found = ink(both.crop((0, bottom - 1, both.width, bottom)))
    print(f"lines {name} letters={columns(letters)} line={found[0], found[2]} all={left, right}", flush=True)


CARRIED = "Styles Carried"


def carried_requests():
    names = [CARRIED, *(f"{CARRIED} {style}" for style in FONTS["carried"].instances)]
    return [{"face": name, "weight": weight} for name in names for weight in (300, 400, 600, 700, 900)]


def aligned(data):
    return data + bytes(-len(data) % 4)


def spool_file(data):
    """A page with text for each request, and the font that it is in."""
    page = metafile([(fields, extension()) for fields in carried_requests()], 40, (900, 1500))
    name = "Carried\0".encode("utf-16-le")
    header = struct.pack("<4I", 0x10000, 16 + len(name), 16, 0) + name
    font = struct.pack("<3I", 0, 1, len(data))
    # The font starts at a multiple of 8 from the start of the file.
    font += bytes(-(len(header) + 8 + len(font)) % 8) + aligned(data)
    font, drawing = (struct.pack("<2I", kind, len(body)) + aligned(body) for kind, body in ((2, font), (12, page)))
    return header + font + drawing + struct.pack("<IIQ", 13, 8, len(drawing))


class DocInfo(ctypes.Structure):
    _fields_ = [(name, ctypes.c_wchar_p) for name in ("name", "output", "datatype")]


def print_job(output, data):
    """Print a spool file to PDF, whose letters tell which design was drawn."""
    listing = "Get-Printer | Format-List Name,DriverName,PortName,PrintProcessor,Datatype,PrinterStatus"
    print(subprocess.run(["powershell", "-Command", listing], capture_output=True, text=True).stdout, flush=True)
    source, target = spool_file(data), (output / "carried.pdf").resolve()
    (output / "carried.spl").write_bytes(source)
    spooler = ctypes.WinDLL("winspool.drv", use_last_error=True)
    printer, written = PTR(), DWORD()
    opened = bind(spooler, "OpenPrinterW", BOOL, ctypes.c_wchar_p, ctypes.POINTER(PTR), PTR)
    start = bind(spooler, "StartDocPrinterW", DWORD, PTR, DWORD, ctypes.POINTER(DocInfo))
    write = bind(spooler, "WritePrinter", BOOL, PTR, PTR, DWORD, ctypes.POINTER(DWORD))
    end, close = (bind(spooler, name, BOOL, PTR) for name in ("EndDocPrinter", "ClosePrinter"))
    if not opened("Microsoft Print to PDF", ctypes.byref(printer), None):
        print(f"no printer: {ctypes.WinError(ctypes.get_last_error())}", flush=True)
        return
    job = start(printer, 1, ctypes.byref(DocInfo("Carried", str(target), "NT EMF 1.008")))
    error = ctypes.get_last_error()
    done = write(printer, ctypes.create_string_buffer(source, len(source)), len(source), ctypes.byref(written))
    ended = end(printer)
    time.sleep(20)
    listing = "Get-PrintJob -PrinterName 'Microsoft Print to PDF' | Format-List *"
    print(subprocess.run(["powershell", "-Command", listing], capture_output=True, text=True).stdout, flush=True)
    size = target.stat().st_size if target.exists() else None
    print(f"job={job} error={error} written={done},{written.value} ended={ended} pdf={size}", flush=True)
    close(printer)


def carried(output, gdi):
    """What GDI gives of a font from memory, and what a print spool file draws with one that it carries."""
    data, count = style_font("carried"), DWORD()
    try:
        print_job(output, data)
    except OSError as error:
        print(f"print job: {error}", flush=True)
    add = bind(gdi, "AddFontMemResourceEx", PTR, PTR, DWORD, PTR, ctypes.POINTER(DWORD))
    font = add(ctypes.create_string_buffer(data, len(data)), len(data), None, ctypes.byref(count))
    print(f"font from memory: loaded={bool(font)} count={count.value}", flush=True)
    with reference_surface(*SIZE) as (_, dc, _):
        api = Gdi(gdi)
        print(f"listed: {families(api, dc, lambda name: name.startswith(CARRIED))}", flush=True)
        for fields in carried_requests():
            print(f"memory {fields['face']!r} {fields['weight']} {direct(api, dc, fields, extension())}", flush=True)


def styles(output, add, gdi):
    carried(output, gdi)
    paths = {}
    for key, font in (FONTS | STATIC).items():
        if key != "carried":
            paths[key] = output / f"{key}.{'otf' if font.postscript else 'ttf'}"
            paths[key].write_bytes(style_font(key))
    installed = FOLDER / "styles.ttf", FOLDER / "styles.otf", *map(paths.get, (*STATIC, "curved-weights"))
    try:
        with installed_fonts(installed):
            gdiplus_styles()
    except (OSError, RuntimeError, LookupError) as error:
        print(f"GDI+ failed: {error!r}", flush=True)
    for path in paths.values():
        print(f"font {path.name}: loaded={add(str(path.resolve()), FR_PRIVATE, None)}", flush=True)
    with reference_surface(*SIZE) as (gdi, dc, _):
        api = Gdi(gdi)
        # Families by the names they are listed with, and those that would be there if every style were one.
        listed = families(api, dc, lambda name: name.startswith("Styles"))
        named = {
            f"{font.family} {style}" for key, font in FONTS.items() if key != "carried" for style in font.instances
        }
        for face in listed:
            enumerated(api, dc, face)
        for face in *listed, *sorted(named.difference(listed)):
            for italic in (0, 1):
                for weight in WEIGHTS if face in listed else (400, 700):
                    line = direct(api, dc, {"face": face, "weight": weight, "italic": italic}, extension())
                    print(f"{face!r} direct {weight} {'italic' if italic else 'upright'} {line}", flush=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--styles", action="store_true")
    options = parser.parse_args()
    output = options.output
    output.mkdir(parents=True, exist_ok=True)
    if options.styles:
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        return styles(output, bind(gdi, "AddFontResourceExW", INT, ctypes.c_wchar_p, DWORD, PTR), gdi)
    postscript = output / "axes-postscript.otf"
    postscript.write_bytes(variable_font(POSTSCRIPT, postscript=True))
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    add = bind(gdi, "AddFontResourceExW", INT, ctypes.c_wchar_p, DWORD, PTR)
    for path in FONT_PATH, BARE_PATH, postscript:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        print(f"font {path.name}: loaded={add(str(path.resolve()), FR_PRIVATE, None)} sha256={digest}", flush=True)
    print(f"windows {sys.getwindowsversion()}", flush=True)
    cases = requests()
    with reference_surface(*SIZE) as (gdi, dc, _):
        api = Gdi(gdi)
        kept(api)
        faces = [request for face in families(api, dc) for request in enumerated(api, dc, face)]
        back = handed_back(faces)
        cases |= back
        for name, (fields, data) in cases.items():
            print(f"{name} direct {direct(api, dc, fields, data) or 'REFUSED'}", flush=True)
        for name, (fields, data) in cases.items():
            source = metafile([(fields, data)], EM, SIZE)
            for line in played(api, dc, source):
                print(f"{name} played {line} ink={ink(render_emf(source, *SIZE))}", flush=True)
        twice = ["named-values-700-100", "named-values-400-150", "named-plain", "named-values-700-100"]
        source = metafile([cases[name] for name in twice], SMALL, (180, 480))
        for name, line in zip(twice, played(api, dc, source), strict=False):
            print(f"together {name} {line}", flush=True)
        for name in (
            "named-plain",
            "named-weight-700",
            "named-values-700-100",
            "named-one-value",
            "named-signature",
            *back,
        ):
            print(f"written {name} {written(api, dc, *cases[name])}", flush=True)
        signatures(api, dc)
    render_emf(source, 180, 480).save(output / "together.png")
    for name in (
        "named-plain",
        "named-weight-700",
        "bare-weight-700",
        "named-values-700-100",
        "named-values-400-150",
        *back,
    ):
        source = metafile([cases[name]], SMALL, (180, 120))
        image = render_emf_plus(source, 180, 120)
        print(f"gdiplus {name} ink={ink(image)} gdi={ink(render_emf(source, 180, 120))}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
