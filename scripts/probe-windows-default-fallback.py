"""Measure when GDI draws a raster or vector font's default character from another face, and which face.

Loads each module of ``default_fallback_cases`` privately, one at a time, and
for each request and run logs:

- the selected face and TEXTMETRIC;
- GetTextExtentExPointW's and GetTextExtentExPointA's partial extents,
  GetCharacterPlacementW's glyphs and advances, and GetGlyphIndicesW with and
  without marking missing glyphs;
- for each output call (TextOutW, ExtTextOutA, glyph indices,
  ETO_IGNORELANGUAGE, character extra, explicit advances, ETO_PDY and a
  transparent TextOutW) the boxes of the ink's column runs and of the opaque
  cell, and the fonts and text records a metafile DC records for it;
- for each character of a TextOutW run the face does not draw itself, the
  installed faces, heights and qualities whose glyph, drawn alone on the same
  baseline, has its advance and covers its cell's pixels exactly;
- the ink and cell boxes of a WMF drawing each run, through ANSI records.

With ``--letters`` it does this for characters that outline faces lack; "own"
is then the face's glyph for them.

Only names and numbers are printed; no surface is kept.
"""

import argparse
import ctypes
import importlib.util
import struct
from ctypes import wintypes
from pathlib import Path

from default_fallback_cases import FACES, LETTER_FACES, letter_modules, letter_texts, modules, requests, texts
from windows_wmf_render import bind, check, reference_surface, render_wmf

spec = importlib.util.spec_from_file_location("raster_probe", Path(__file__).with_name("probe-windows-raster-fonts.py"))
raster_probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(raster_probe)
LogFont, TextMetric, optional_fonts = raster_probe.LogFont, raster_probe.TextMetric, raster_probe.optional_fonts

SIZE = (320, 96)
ORIGIN = (16, 24)
ETO_GLYPH_INDEX, ETO_IGNORELANGUAGE, ETO_PDY = 0x10, 0x1000, 0x2000
TA_BASELINE, TRANSPARENT, OPAQUE = 24, 1, 2
EMR_EXTCREATEFONT, EMR_EXTTEXTOUTA, EMR_EXTTEXTOUTW = 82, 83, 84
CANDIDATES = (
    "Microsoft Sans Serif",
    "Tahoma",
    "Segoe UI",
    "Arial",
    "MS Sans Serif",
    "Times New Roman",
    "Courier New",
    "Lucida Console",
    "Verdana",
    "SimSun",
    "MS Gothic",
    "Gulim",
    "PMingLiU",
    "Malgun Gothic",
    "Microsoft YaHei",
)
CANDIDATE_HEIGHTS = (*range(6, 31), *range(-5, -25, -1))
CANDIDATE_QUALITIES = (0, 3, 4, 5)
CODEPAGES = {0: "cp1252", 255: "cp437", 2: "latin-1"}
# Each candidate's advance for a character, and the candidates not installed.
ADVANCES, MISSING = {}, set()


class GcpResults(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("out", ctypes.c_void_p),
        ("order", ctypes.c_void_p),
        ("dx", ctypes.c_void_p),
        ("caret", ctypes.c_void_p),
        ("classes", ctypes.c_void_p),
        ("glyphs", ctypes.c_void_p),
        ("count", wintypes.UINT),
        ("fit", ctypes.c_int),
    ]


class Gdi:
    def __init__(self, gdi):
        ptr, integer, boolean, dword, uint = ctypes.c_void_p, ctypes.c_int, wintypes.BOOL, wintypes.DWORD, wintypes.UINT
        size = ctypes.POINTER(wintypes.SIZE)
        signatures = {
            "CreateFontIndirectW": (ptr, ctypes.POINTER(LogFont)),
            "SelectObject": (ptr, ptr, ptr),
            "DeleteObject": (boolean, ptr),
            "GetTextFaceW": (integer, ptr, integer, ctypes.c_wchar_p),
            "GetTextMetricsW": (boolean, ptr, ctypes.POINTER(TextMetric)),
            "SetBkColor": (dword, ptr, dword),
            "SetBkMode": (integer, ptr, integer),
            "SetTextAlign": (uint, ptr, uint),
            "SetTextCharacterExtra": (integer, ptr, integer),
            "ExtTextOutW": (boolean, ptr, integer, integer, uint, ptr, ptr, uint, ptr),
            "ExtTextOutA": (boolean, ptr, integer, integer, uint, ptr, ctypes.c_char_p, uint, ptr),
            "GetTextExtentExPointW": (boolean, ptr, ctypes.c_wchar_p, integer, integer, ptr, ptr, size),
            "GetTextExtentExPointA": (boolean, ptr, ctypes.c_char_p, integer, integer, ptr, ptr, size),
            "GetTextExtentPoint32W": (boolean, ptr, ctypes.c_wchar_p, integer, size),
            "GetCharacterPlacementW": (
                dword,
                ptr,
                ctypes.c_wchar_p,
                integer,
                integer,
                ctypes.POINTER(GcpResults),
                dword,
            ),
            "GetGlyphIndicesW": (dword, ptr, ctypes.c_wchar_p, integer, ptr, dword),
            "PatBlt": (boolean, ptr, integer, integer, integer, integer, dword),
            "GdiFlush": (boolean,),
            "CreateEnhMetaFileW": (ptr, ptr, ctypes.c_wchar_p, ptr, ctypes.c_wchar_p),
            "CloseEnhMetaFile": (ptr, ptr),
            "GetEnhMetaFileBits": (uint, ptr, uint, ptr),
            "DeleteEnhMetaFile": (boolean, ptr),
        }
        for name, (result, *arguments) in signatures.items():
            setattr(self, name, bind(gdi, name, result, *arguments))


def records(data):
    """The fonts and strings of an EMF: ["font", face, height, width, weight, charset, quality] and
    ["text", kind, x, y, options, codes, advances]."""
    result, position = [], 0
    while position + 8 <= len(data):
        kind, size = struct.unpack_from("<II", data, position)
        body = data[position : position + size]
        if kind == EMR_EXTCREATEFONT:
            height, width, _, _, weight = struct.unpack_from("<5i", body, 12)
            face = body[40:104].decode("utf-16-le").split("\0")[0]
            result.append(["font", face, height, width, weight, body[35], body[38]])
        elif kind in (EMR_EXTTEXTOUTA, EMR_EXTTEXTOUTW):
            x, y, count, string, options = struct.unpack_from("<iiIII", body, 36)
            offset = struct.unpack_from("<I", body, 72)[0]
            if kind == EMR_EXTTEXTOUTW:
                codes = list(struct.unpack_from(f"<{count}H", body, string)) if count else []
            else:
                codes = list(body[string : string + count])
            pairs = 2 if options & ETO_PDY else 1
            advances = list(struct.unpack_from(f"<{count * pairs}i", body, offset)) if count and offset else []
            result.append(["text", "W" if kind == EMR_EXTTEXTOUTW else "A", x, y, options, codes, advances])
        position += max(size, 8)
    return result


def capture(bits, width, height):
    return ctypes.string_at(bits, width * height * 4)


def ink_runs(pixels, width, height):
    """Boxes of the column runs holding dark pixels, and the box of every pixel not white."""
    dark_columns, box = {}, None
    for y in range(height):
        row = pixels[y * width * 4 : (y + 1) * width * 4]
        for x in range(width):
            b, g, r = row[x * 4], row[x * 4 + 1], row[x * 4 + 2]
            if (b, g, r) != (255, 255, 255):
                box = (
                    (x, y, x + 1, y + 1)
                    if box is None
                    else (min(box[0], x), min(box[1], y), max(box[2], x + 1), max(box[3], y + 1))
                )
            if r + g + b < 384:
                top, bottom = dark_columns.get(x, (y, y))
                dark_columns[x] = (min(top, y), max(bottom, y + 1))
    runs, current = [], None
    for x in sorted(dark_columns):
        top, bottom = dark_columns[x]
        if current and current[2] == x:
            current = [current[0], min(current[1], top), x + 1, max(current[3], bottom)]
            runs[-1] = current
        else:
            current = [x, top, x + 1, bottom]
            runs.append(current)
    return [tuple(run) for run in runs], box


def logfont(fields):
    request = LogFont(weight=400)
    for field, value in fields.items():
        setattr(request, field, value)
    return request


def select_font(api, dc, fields):
    font = check(api.CreateFontIndirectW(ctypes.byref(logfont(fields))), "CreateFontIndirectW")
    return font, check(api.SelectObject(dc, font), "SelectObject")


def encoded(text, charset):
    try:
        return text.encode(CODEPAGES[charset])
    except UnicodeEncodeError:
        return None


def output(api, dc, variant, text, data):
    """Draw a run as the variant says; ExtTextOut's result."""
    x, y = ORIGIN
    count = len(text.encode("utf-16-le")) // 2
    api.SetBkMode(dc, TRANSPARENT if variant == "transparent" else OPAQUE)
    api.SetBkColor(dc, 0xC0C0C0)
    api.SetTextCharacterExtra(dc, 1 if variant == "extra" else 0)
    if variant == "ansi":
        return api.ExtTextOutA(dc, x, y, 0, None, data, len(data), None)
    options, advances = 0, None
    string = ctypes.create_unicode_buffer(text, count + 1)
    if variant == "indices":
        options = ETO_GLYPH_INDEX
        string = (wintypes.WORD * count)(*(ord(c) for c in text))
    elif variant == "ignore":
        options = ETO_IGNORELANGUAGE
    elif variant == "advances":
        advances = (ctypes.c_int * count)(*([16] * count))
    elif variant == "pdy":
        options = ETO_PDY
        advances = (ctypes.c_int * (2 * count))(*([16, 0] * count))
    return api.ExtTextOutW(dc, x, y, options, None, string, count, advances)


VARIANTS = ("text", "ansi", "indices", "ignore", "extra", "advances", "pdy", "transparent")


def measure(api, dc, fields, text, data):
    count = len(text)
    partial, whole = (ctypes.c_int * max(count, 1))(), wintypes.SIZE()
    api.GetTextExtentExPointW(dc, text, count, 0, None, partial, ctypes.byref(whole))
    result = {"partial": list(partial)[:count], "extent": (whole.cx, whole.cy)}
    if data is not None:
        partial_a, whole_a = (ctypes.c_int * max(len(data), 1))(), wintypes.SIZE()
        api.GetTextExtentExPointA(dc, data, len(data), 0, None, partial_a, ctypes.byref(whole_a))
        result["partial_a"] = list(partial_a)[: len(data)]
    glyphs, dx = (wintypes.WORD * (count * 4 + 4))(), (ctypes.c_int * (count * 4 + 4))()
    gcp = GcpResults(ctypes.sizeof(GcpResults), None, None, ctypes.addressof(dx), None, None, ctypes.addressof(glyphs))
    gcp.count = count * 4 + 4
    placed = api.GetCharacterPlacementW(dc, text, count, 0, ctypes.byref(gcp), 0)
    result["placement"] = (placed & 0xFFFF, placed >> 16, list(glyphs)[: gcp.count], list(dx)[: gcp.count])
    for flags in (0, 1):
        indices = (wintypes.WORD * max(count, 1))()
        api.GetGlyphIndicesW(dc, text, count, indices, flags)
        result[f"indices_{flags}"] = list(indices)[:count]
    return result


def recorded(api, reference, fields, variant, text, data, read=records):
    dc = check(api.CreateEnhMetaFileW(reference, None, None, None), "CreateEnhMetaFileW")
    font, previous = select_font(api, dc, fields)
    try:
        output(api, dc, variant, text, data)
    finally:
        api.SelectObject(dc, previous)
        metafile = check(api.CloseEnhMetaFile(dc), "CloseEnhMetaFile")
        api.DeleteObject(font)
    try:
        length = api.GetEnhMetaFileBits(metafile, 0, None)
        buffer = ctypes.create_string_buffer(length)
        api.GetEnhMetaFileBits(metafile, length, buffer)
        return read(buffer.raw)
    finally:
        api.DeleteEnhMetaFile(metafile)


def identify(api, dc, bits, character, left, right, baseline, target):
    """The installed faces, heights and qualities drawing ``character`` with the target's advance and pixels."""
    width, height = SIZE
    matches = []
    for face in CANDIDATES:
        if face in MISSING:
            continue
        for quality in CANDIDATE_QUALITIES:
            for cell in CANDIDATE_HEIGHTS:
                key = (face, quality, cell, character)
                if ADVANCES.get(key, right - left) != right - left:
                    continue
                font, previous = select_font(api, dc, {"height": cell, "quality": quality, "face": face})
                try:
                    named = ctypes.create_unicode_buffer(64)
                    api.GetTextFaceW(dc, 64, named)
                    if named.value.casefold() != face.casefold():
                        MISSING.add(face)
                        print(f"candidate {face!a}: realizes {named.value!a}", flush=True)
                        break
                    size = wintypes.SIZE()
                    api.GetTextExtentPoint32W(dc, character, 1, ctypes.byref(size))
                    ADVANCES[key] = size.cx
                    if size.cx != right - left:
                        continue
                    api.PatBlt(dc, 0, 0, width, height, 0x00FF0062)  # WHITENESS
                    api.SetBkMode(dc, TRANSPARENT)
                    api.SetTextAlign(dc, TA_BASELINE)
                    api.ExtTextOutW(dc, left, baseline, 0, None, character, 1, None)
                    api.SetTextAlign(dc, 0)
                    api.GdiFlush()
                    if region(capture(bits, width, height), left, right) == target:
                        matches.append((face, cell, quality))
                finally:
                    api.SelectObject(dc, previous)
                    api.DeleteObject(font)
    return matches


def region(pixels, left, right):
    width, height = SIZE
    return b"".join(pixels[(y * width + left) * 4 : (y * width + right) * 4] for y in range(height))


def run_face(name, data_path):
    family, charset, default, kind = (FACES | LETTER_FACES)[name]
    letters = name in LETTER_FACES
    with reference_surface(*SIZE) as (gdi, dc, _):
        raster_probe.enumerate_strikes(gdi, dc, family)
    for request, extra in requests(kind).items():
        fields = {"face": family, "charset": charset, **extra}
        full = request == next(iter(requests(kind)))
        for key, text in (letter_texts(name) if letters else texts(default)).items():
            case = f"{data_path.stem}-{request}-{key}"
            data = encoded(text, charset)
            with reference_surface(*SIZE) as (gdi, dc, bits):
                api = Gdi(gdi)
                font, previous = select_font(api, dc, fields)
                try:
                    named = ctypes.create_unicode_buffer(64)
                    api.GetTextFaceW(dc, 64, named)
                    metric = TextMetric()
                    api.GetTextMetricsW(dc, ctypes.byref(metric))
                    substituted = "" if named.value == family else " SUBSTITUTED"
                    print(f"{case}: face={named.value!a}{substituted} text={text!a} {metric.describe()}", flush=True)
                    measured = measure(api, dc, fields, text, data)
                    print(f"{case}: measured={measured}", flush=True)
                    for variant in VARIANTS if full else ("text", "transparent"):
                        if variant == "ansi" and data is None or letters and variant == "indices":
                            continue
                        api.PatBlt(dc, 0, 0, *SIZE, 0x00FF0062)
                        returned = output(api, dc, variant, text, data)
                        api.GdiFlush()
                        pixels = capture(bits, *SIZE)
                        runs, box = ink_runs(pixels, *SIZE)
                        print(f"{case}: {variant} returned={returned} ink={runs} cells={box}", flush=True)
                        if variant == "transparent":
                            fallback(api, dc, bits, case, text, measured, metric.ascent, pixels, letters)
                        with reference_surface(*SIZE) as (_, reference, _):
                            print(
                                f"{case}: {variant} records={recorded(api, reference, fields, variant, text, data)}",
                                flush=True,
                            )
                finally:
                    api.SelectObject(dc, previous)
                    api.DeleteObject(font)


def draws_missing(api, dc, bits, left, right, target):
    """Whether the selected face's glyph 0 has a cell's advance and pixels."""
    api.PatBlt(dc, 0, 0, *SIZE, 0x00FF0062)
    api.ExtTextOutW(dc, left, ORIGIN[1], ETO_GLYPH_INDEX, None, (wintypes.WORD * 1)(0), 1, None)
    api.GdiFlush()
    return region(capture(bits, *SIZE), left, right) == target


def fallback(api, dc, bits, case, text, measured, ascent, pixels, letters):
    """Name the faces whose glyph matches each cell the face may not draw itself."""
    x, y = ORIGIN
    partial = measured["partial"]
    for index, character in enumerate(text):
        if (measured["indices_1"][index] != 0xFFFF) if letters else character in "B \x01":
            continue
        left = x + (partial[index - 1] if index else 0)
        right = x + partial[index]
        if right <= left:
            continue
        if letters and draws_missing(api, dc, bits, left, right, region(pixels, left, right)):
            print(f"{case}: cell {index} {character!a} [{left},{right}) matches=own", flush=True)
            continue
        matches = identify(api, dc, bits, character, left, right, y + ascent, region(pixels, left, right))
        print(f"{case}: cell {index} {character!a} [{left},{right}) matches={matches}", flush=True)


def metafiles(name):
    """WMF drawings (ANSI records) of each run with the face."""
    from pillow_wmf import Font, Recorder

    family, charset, default, kind = (FACES | LETTER_FACES)[name]
    height = next(iter(requests(kind).values()))["height"]
    face = family.encode("latin-1").ljust(32, b"\0")
    result = {}
    for key, text in (letter_texts(name) if name in LETTER_FACES else texts(default)).items():
        data = encoded(text, charset)
        if data is not None:
            recorder = Recorder()
            recorder.set_background_color(0xC0C0C0)
            recorder.select_object(
                recorder.create_font(Font(face_name=face, height=height, weight=400, charset=charset))
            )
            recorder.text_out(*ORIGIN, data)
            result[f"wmf-{key}"] = recorder.to_bytes()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--letters", action="store_true", help="Only characters that outline faces lack")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for name, data in (letter_modules if args.letters else modules)().items():
        path = args.output / name
        path.write_bytes(data)
        with optional_fonts([path]) as loaded:
            if not loaded.loaded:
                continue
            try:
                run_face(name, path)
                for case, source in metafiles(name).items():
                    pixels = render_wmf(source, *SIZE).convert("RGBX").tobytes("raw", "BGRX")
                    runs, box = ink_runs(pixels, *SIZE)
                    print(f"{path.stem}-{case}: wmf ink={runs} cells={box}", flush=True)
            except Exception as error:  # Reported, so the next module still runs.
                print(f"{name}: failed {error!r}", flush=True)


if __name__ == "__main__":
    main()
