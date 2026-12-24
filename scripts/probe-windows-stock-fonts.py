"""Measure text in the stock fonts, and with no font selected, on pages that scale, turn, mirror and slant.

Prints numbers only: the face selected, its metrics, the extents of a run,
the boxes it draws in, and ``em``, the matrix from an em, y up, to device
pixels, y down, found by comparing an outline glyph with that of the same
face 2048 units high. It keeps no pixels of the fonts that come with Windows.

Everything is measured twice, the second time with the test fonts that bear
the names of the stock fonts installed. A picture is written only where the
font file that GDI selected is one of those, byte for byte.

``record`` lines hold whole EMF recordings of "Hello World" in each font.

``--fixed-pitch`` instead prints the widths of a run in fixed-pitch fonts, as
GDI measures and records them, and the strikes of bitmap fonts asked for by
name at up to twelve times their size.
"""

import argparse
import ctypes
import json
import struct
from contextlib import nullcontext
from ctypes import wintypes
from pathlib import Path

from PIL import Image
from windows_wmf_render import bind, check, private_fonts, reference_surface, render_emf, render_wmf

SIZE = (512, 512)
CENTRE = (256, 256)
FONTS = {**{str(index): index for index in (10, 11, 12, 13, 14, 16, 17)}, "none": None}
FONT_DIR = Path(__file__).resolve().parents[1] / "test/fonts"
NAMED = [FONT_DIR / f"{name}.ttf" for name in ("system", "ms-sans-serif", "courier", "terminal", "fixedsys")]
RUNS = ("H", "HHHHHH", "AB")
COMPATIBLE, ADVANCED = 1, 2
MM_LOMETRIC, MM_ANISOTROPIC = 2, 8
GGO_METRICS, GGO_NATIVE, GGO_UNHINTED = 0, 2, 0x100
GDI_ERROR = 0xFFFFFFFF
EMR_EXTTEXTOUTW = 84
COSINE, SINE = 0.8660254, 0.5
BYTE = ctypes.c_ubyte

ptr, integer, boolean, dword = ctypes.c_void_p, ctypes.c_int, wintypes.BOOL, wintypes.DWORD


def pages():
    """Name -> (graphics mode, page scale or map mode, world transform, whether the mode goes back afterwards)."""
    result = {}
    for mode, letter in ((COMPATIBLE, "c"), (ADVANCED, "a")):
        for scale in ((1, 1), (3, 3), (0.5, 0.5), (3, 2), (-1, 1), (1, -1), (-3, 3), (3, -3), (-3, -2)):
            result[f"{letter}-page{scale}"] = (mode, scale, None, False)
        result[f"{letter}-lometric"] = (mode, MM_LOMETRIC, None, False)
    worlds = {
        "3": (3, 0, 0, 3),
        "half": (0.5, 0, 0, 0.5),
        "3-2": (3, 0, 0, 2),
        "quarter": (0, 1, -1, 0),
        "quarter-3": (0, 3, -3, 0),
        "quarter-3-2": (0, 3, -2, 0),
        "back-quarter-3": (0, -3, 3, 0),
        "round-3": (-3, 0, 0, -3),
        "mirror": (-1, 0, 0, 1),
        "mirror-3": (-3, 0, 0, 3),
        "flip-3": (3, 0, 0, -3),
        "flip-3-2": (3, 0, 0, -2),
        "slant": (COSINE, SINE, -SINE, COSINE),
        "slant-3": (3 * COSINE, 3 * SINE, -3 * SINE, 3 * COSINE),
        "slant-half": (COSINE / 2, SINE / 2, -SINE / 2, COSINE / 2),
        "slant-3-2": (3 * COSINE, 3 * SINE, -2 * SINE, 2 * COSINE),
        "slant-mirror-3": (-3 * COSINE, 3 * SINE, 3 * SINE, 3 * COSINE),
        "shear": (1, 0, 1, 1),
        "shear-3": (3, 0, 3, 3),
        "shear-y-3": (3, 3, 0, 3),
        "general": (2, 1, -0.5, 3),
    }
    for name, world in worlds.items():
        result[f"a-world-{name}"] = (ADVANCED, (1, 1), world, False)
    for name in ("3", "quarter-3", "mirror-3", "flip-3", "slant", "slant-3", "slant-3-2", "shear-3", "general"):
        result[f"left-world-{name}"] = (ADVANCED, (1, 1), worlds[name], True)
    for scale in ((3, 3), (3, 2), (-3, 3), (0.5, 0.5)):
        for name in ("quarter", "slant", "shear", "mirror"):
            result[f"a-page{scale}-world-{name}"] = (ADVANCED, scale, worlds[name], False)
        result[f"left-page{scale}-world-slant"] = (ADVANCED, scale, worlds["slant"], True)
    return result


class LogFont(ctypes.Structure):
    _fields_ = (
        [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
        + [(name, BYTE) for name in ("italic", "underline", "strikeout", "charset")]
        + [(name, BYTE) for name in ("out_precision", "clip_precision", "quality", "pitch_and_family")]
        + [("face", wintypes.WCHAR * 32)]
    )


class TextMetric(ctypes.Structure):
    _fields_ = (
        [(name, wintypes.LONG) for name in ("height", "ascent", "descent", "internal", "external", "average")]
        + [(name, wintypes.LONG) for name in ("maximum", "weight", "overhang", "aspect_x", "aspect_y")]
        + [(name, wintypes.WCHAR) for name in ("first", "last", "default", "break_char")]
        + [(name, BYTE) for name in ("italic", "underline", "strikeout", "pitch_and_family", "charset")]
    )


class XForm(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("m11", "m12", "m21", "m22", "dx", "dy")]


class GlyphMetrics(ctypes.Structure):
    _fields_ = [
        ("width", wintypes.UINT),
        ("height", wintypes.UINT),
        ("x", wintypes.LONG),
        ("y", wintypes.LONG),
        ("cell_x", ctypes.c_short),
        ("cell_y", ctypes.c_short),
    ]


class Native:
    """The GDI functions the probe calls."""

    def __init__(self, gdi):
        def api(name, result, *args):
            return bind(gdi, name, result, *args)

        self.select = api("SelectObject", ptr, ptr, ptr)
        self.delete = api("DeleteObject", boolean, ptr)
        self.stock = api("GetStockObject", ptr, integer)
        self.create_font = api("CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
        self.get_object = api("GetObjectW", integer, ptr, integer, ptr)
        self.face = api("GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
        self.metrics = api("GetTextMetricsW", boolean, ptr, ctypes.POINTER(TextMetric))
        self.char_width = api("GetCharWidth32W", boolean, ptr, wintypes.UINT, wintypes.UINT, ctypes.POINTER(integer))
        self.extent = api(
            "GetTextExtentExPointW",
            boolean,
            ptr,
            ctypes.c_wchar_p,
            integer,
            integer,
            ptr,
            ctypes.POINTER(integer),
            ctypes.POINTER(wintypes.SIZE),
        )
        self.outline = api(
            "GetGlyphOutlineW",
            dword,
            ptr,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.POINTER(GlyphMetrics),
            dword,
            ptr,
            ctypes.POINTER(integer),
        )
        self.font_data = api("GetFontData", dword, ptr, dword, dword, ptr, dword)
        self.text_out = api("TextOutW", boolean, ptr, integer, integer, ctypes.c_wchar_p, integer)
        self.background = api("SetBkColor", dword, ptr, dword)
        self.map_mode = api("SetMapMode", integer, ptr, integer)
        self.window = api("SetWindowExtEx", boolean, ptr, integer, integer, ptr)
        self.viewport = api("SetViewportExtEx", boolean, ptr, integer, integer, ptr)
        self.viewport_origin = api("SetViewportOrgEx", boolean, ptr, integer, integer, ptr)
        self.graphics_mode = api("SetGraphicsMode", integer, ptr, integer)
        self.world = api("SetWorldTransform", boolean, ptr, ctypes.POINTER(XForm))
        self.create_emf = api("CreateEnhMetaFileW", ptr, ptr, ptr, ptr, ptr)
        self.close_emf = api("CloseEnhMetaFile", ptr, ptr)
        self.get_bits = api("GetEnhMetaFileBits", wintypes.UINT, ptr, wintypes.UINT, ptr)
        self.delete_emf = api("DeleteEnhMetaFile", boolean, ptr)

    def set_page(self, dc, page):
        mode, scale, world, back = page
        check(self.graphics_mode(dc, mode), "SetGraphicsMode")
        if isinstance(scale, tuple):
            check(self.map_mode(dc, MM_ANISOTROPIC), "SetMapMode")
            check(self.window(dc, 100, 100, None), "SetWindowExtEx")
            check(self.viewport(dc, *(int(100 * value) for value in scale), None), "SetViewportExtEx")
        else:
            check(self.map_mode(dc, scale), "SetMapMode")
        check(self.viewport_origin(dc, *CENTRE, None), "SetViewportOrgEx")
        if world:
            check(self.world(dc, ctypes.byref(XForm(*world, 0, 0))), "SetWorldTransform")
        if back:
            check(self.graphics_mode(dc, COMPATIBLE), "SetGraphicsMode")

    def points(self, dc, character="H"):
        """The points of an unhinted outline in device pixels, y up; None from a font without outlines."""
        metrics, identity = GlyphMetrics(), (integer * 4)(0x10000, 0, 0, 0x10000)  # MAT2, each FIXED as one integer.
        form = GGO_NATIVE | GGO_UNHINTED
        size = self.outline(dc, ord(character), form, ctypes.byref(metrics), 0, None, identity)
        if size in (0, GDI_ERROR):
            return None
        data = ctypes.create_string_buffer(size)
        self.outline(dc, ord(character), form, ctypes.byref(metrics), size, data, identity)
        found, position = [], 0
        while position < size:
            length = struct.unpack_from("<I", data.raw, position)[0]
            values = list(struct.unpack_from("<2i", data.raw, position + 8))
            at = position + 16
            while at < position + length:
                count = struct.unpack_from("<H", data.raw, at + 2)[0]
                values += struct.unpack_from(f"<{2 * count}i", data.raw, at + 4)
                at += 4 + 8 * count
            found += [(x / 65536, y / 65536) for x, y in zip(values[::2], values[1::2], strict=True)]
            position += length
        return found

    def file(self, dc):
        size = self.font_data(dc, 0, 0, None, 0)
        if size in (0, GDI_ERROR):
            return b""
        data = ctypes.create_string_buffer(size)
        self.font_data(dc, 0, 0, data, size)
        return data.raw


def fitted(source, target):
    """The matrix (xx, xy, yx, yy) that takes the source points to the target ones, by least squares."""
    if not source or not target or len(source) != len(target):
        return None
    ax, ay = (sum(point[axis] for point in source) / len(source) for axis in (0, 1))
    bx, by = (sum(point[axis] for point in target) / len(target) for axis in (0, 1))
    pairs = [((x - ax, y - ay), (u - bx, v - by)) for (x, y), (u, v) in zip(source, target, strict=True)]
    xx, xy, yy = (sum(p[i] * p[j] for p, _ in pairs) for i, j in ((0, 0), (0, 1), (1, 1)))
    determinant = xx * yy - xy * xy
    result = []
    for axis in (0, 1):
        px, py = (sum(p[i] * q[axis] for p, q in pairs) for i in (0, 1))
        result += [(px * yy - py * xy) / determinant, (py * xx - px * xy) / determinant]
    return result


def unscaled_points(face, weight, italic):
    """The points of the same face at 2048 pixels an em, on a page of its own."""
    with reference_surface(8, 8) as (gdi, dc, _):
        native = Native(gdi)
        request = LogFont(height=-2048, weight=weight, italic=italic, charset=1, face=face)
        font = check(native.create_font(ctypes.byref(request)), "CreateFontIndirectW")
        previous = native.select(dc, font)
        try:
            return native.points(dc)
        finally:
            native.select(dc, previous)
            native.delete(font)


def boxes(image):
    gray = image.convert("L")
    ink = gray.point(lambda value: 255 if value < 128 else 0).getbbox()
    return ink, gray.point(lambda value: 255 if value < 250 else 0).getbbox()


def selected(native, dc, font, copied):
    """Select a stock font, or a font created from its description, and give what is to be deleted."""
    if font is None:
        return None
    handle = check(native.stock(font), "GetStockObject")
    if copied:
        request = LogFont()
        check(native.get_object(handle, ctypes.sizeof(request), ctypes.byref(request)), "GetObjectW")
        handle = check(native.create_font(ctypes.byref(request)), "CreateFontIndirectW")
    check(native.select(dc, handle), "SelectObject")
    return handle if copied else None


def measure(name, font, page, copied, output, own):
    result = {"case": name}
    for text in RUNS:
        with reference_surface(*SIZE) as (gdi, dc, bits):
            native = Native(gdi)
            handle = selected(native, dc, font, copied)
            native.set_page(dc, page)
            ours = native.file(dc) in own
            if text == RUNS[0]:
                face, metric = ctypes.create_unicode_buffer(64), TextMetric()
                check(native.face(dc, len(face), face), "GetTextFaceW")
                check(native.metrics(dc, ctypes.byref(metric)), "GetTextMetricsW")
                result |= {"face": face.value, "test_font": ours}
                result["metrics"] = [getattr(metric, key) for key, _ in TextMetric._fields_[:9]]
                if points := native.points(dc):
                    source = unscaled_points(face.value, metric.weight, metric.italic)
                    matrix = fitted(source, points)
                    # Per em, and both y axes as the docstring has them.
                    signs = (1, 1, -1, -1)
                    result["em"] = matrix and [
                        round(2048 * sign * value, 3) for sign, value in zip(signs, matrix, strict=True)
                    ]
                glyph, identity = GlyphMetrics(), (integer * 4)(0x10000, 0, 0, 0x10000)
                if native.outline(dc, ord("H"), GGO_METRICS, ctypes.byref(glyph), 0, None, identity) != GDI_ERROR:
                    result["glyph"] = [getattr(glyph, key) for key, _ in GlyphMetrics._fields_]
            partial, size = (integer * len(text))(), wintypes.SIZE()
            check(native.extent(dc, text, len(text), 0, None, partial, ctypes.byref(size)), "GetTextExtentExPointW")
            native.background(dc, 0xC0C0C0)
            check(native.text_out(dc, 0, 0, text, len(text)), "TextOutW")
            pixels = ctypes.string_at(bits, SIZE[0] * SIZE[1] * 4)
            image = Image.frombytes("RGB", SIZE, pixels, "raw", "BGRX")
            ink, cells = boxes(image)
            result[text] = {"extent": (size.cx, size.cy), "partial": list(partial), "ink": ink, "cells": cells}
            if ours and text == RUNS[-1]:
                image.save(output / f"{name}.png")
            if handle:
                native.select(dc, native.stock(13))
                native.delete(handle)
    return result


def recording(font, page):
    """The bytes of an EMF of "Hello World" in a font."""
    with reference_surface(128, 128) as (gdi, dc, _):
        native = Native(gdi)
        recorder = check(native.create_emf(dc, None, None, None), "CreateEnhMetaFileW")
        selected(native, recorder, font, False)
        if page is not None:
            native.set_page(recorder, page)
        check(native.text_out(recorder, 0, 0, "Hello World", 11), "TextOutW")
        metafile = check(native.close_emf(recorder), "CloseEnhMetaFile")
        size = native.get_bits(metafile, 0, None)
        buffer = ctypes.create_string_buffer(size)
        native.get_bits(metafile, size, buffer)
        native.delete_emf(metafile)
        return buffer.raw


def widths(font):
    """The widths of the characters from space to tilde on a plain page."""
    with reference_surface(8, 8) as (gdi, dc, _):
        native = Native(gdi)
        selected(native, dc, font, False)
        values = (integer * 95)()
        check(native.char_width(dc, 32, 126, values), "GetCharWidth32W")
        return list(values)


def recorded_widths(data):
    """The advances of the one text record of an EMF."""
    at = 0
    while at < len(data):
        kind, size = struct.unpack_from("<2I", data, at)
        if kind == EMR_EXTTEXTOUTW:
            count = struct.unpack_from("<I", data, at + 44)[0]
            return struct.unpack_from(f"<{count}i", data, at + struct.unpack_from("<I", data, at + 72)[0])
        at += size
    raise ValueError("The recording holds no text")


def fixed_pitch(font, page, extra, justification):
    """How GDI measures "Hello World" in a font on a page, and the widths that it records."""
    text, request = "Hello World", LogFont(charset=1, **font)
    with reference_surface(128, 128) as (gdi, dc, _):
        native = Native(gdi)
        set_extra = bind(gdi, "SetTextCharacterExtra", integer, ptr, integer)
        justify = bind(gdi, "SetTextJustification", boolean, ptr, integer, integer)
        handle = check(native.create_font(ctypes.byref(request)), "CreateFontIndirectW")
        recorder = check(native.create_emf(dc, None, None, None), "CreateEnhMetaFileW")
        for target in (dc, recorder):
            check(native.select(target, handle), "SelectObject")
            native.set_page(target, page)
            set_extra(target, extra)
            check(justify(target, *justification), "SetTextJustification")
        metric, partial, size = TextMetric(), (integer * len(text))(), wintypes.SIZE()
        check(native.metrics(dc, ctypes.byref(metric)), "GetTextMetricsW")
        check(native.extent(dc, text, len(text), 0, None, partial, ctypes.byref(size)), "GetTextExtentExPointW")
        check(native.text_out(recorder, 0, 0, text, len(text)), "TextOutW")
        metafile = check(native.close_emf(recorder), "CloseEnhMetaFile")
        buffer = ctypes.create_string_buffer(native.get_bits(metafile, 0, None))
        native.get_bits(metafile, len(buffer), buffer)
        native.delete_emf(metafile)
        native.select(dc, native.stock(13))
        native.delete(handle)
    metrics = (metric.height, metric.average, metric.maximum, metric.pitch_and_family)
    return {"metrics": metrics, "extent": size.cx, "partial": list(partial), "recorded": recorded_widths(buffer.raw)}


def named_strikes(face, quality, wide, weight):
    """The face, cell height and average width of a font asked for by name, at each half of a scale up to 12."""
    found = []
    with reference_surface(8, 8) as (gdi, dc, _):
        native = Native(gdi)
        for halves in range(1, 25):
            request = LogFont(height=8 * halves, width=4 * halves if wide else 0, weight=weight, quality=quality)
            request.charset, request.face = 1, face
            handle = check(native.create_font(ctypes.byref(request)), "CreateFontIndirectW")
            previous, metric, name = native.select(dc, handle), TextMetric(), ctypes.create_unicode_buffer(64)
            check(native.metrics(dc, ctypes.byref(metric)), "GetTextMetricsW")
            check(native.face(dc, len(name), name), "GetTextFaceW")
            native.select(dc, previous)
            native.delete(handle)
            found.append((8 * halves, name.value, metric.height, metric.average))
    return found


def main_fixed_pitch(output, report):
    from raster_font import FIXED_FAMILY, STRIKES, fnt_bytes, fon_bytes, strike_glyphs, variant_modules

    for face in ("System", "Fixedsys", "Terminal", "Courier", "MS Sans Serif", "MS Serif", "Small Fonts"):
        for quality in (0, 2):
            for wide in (False, True):
                report(
                    "named", {"case": f"{face}-{quality}-{wide}", "strikes": named_strikes(face, quality, wide, 400)}
                )
    height, ascent, leading = STRIKES[0]
    glyphs = strike_glyphs(height, ascent, leading)
    paths = [output / "variants.fon", output / "system.fon"]
    paths[0].write_bytes(variant_modules()["variants.fon"])
    paths[1].write_bytes(
        fon_bytes([fnt_bytes(glyphs, face="System", ascent=ascent, internal_leading=leading)], module="System")
    )
    with private_fonts(paths[1:]):
        for quality in (0, 2):
            report("named", {"case": f"own-System-{quality}", "strikes": named_strikes("System", quality, False, 400)})
    fonts = {
        "raster": {"face": FIXED_FAMILY, "height": 14},
        "raster-bold": {"face": FIXED_FAMILY, "height": 14, "weight": 700},
        "raster-italic": {"face": FIXED_FAMILY, "height": 14, "italic": 1},
        "raster-proof": {"face": FIXED_FAMILY, "height": 14, "quality": 2},
        "outline": {"face": "Terminal", "height": -17, "out_precision": 7},
        "outline-bold": {"face": "Terminal", "height": -17, "weight": 700, "out_precision": 7},
        "courier-new": {"face": "Courier New", "height": -17},
        "consolas": {"face": "Consolas", "height": -11},
        "modern": {"face": "Modern", "height": 14},
    }
    shapes = {
        name: page
        for name, page in pages().items()
        if name.removeprefix("a-world-") in ("3", "half", "3-2", "quarter-3", "round-3", "mirror-3", "flip-3")
    }
    for mode, letter in ((COMPATIBLE, "c"), (ADVANCED, "a")):
        for scale in (1, 1.25, 1.5, 1.75, 2.5, 3, 7, 0.75, 0.5, (3, 2), (2, 3), (-3, 3), (3, -3), (-3, -3)):
            across = scale if isinstance(scale, tuple) else (scale, scale)
            shapes[f"{letter}-page{across}"] = (mode, across, None, False)
        shapes[f"{letter}-lometric"] = (mode, MM_LOMETRIC, None, False)
    with private_fonts([paths[0], FONT_DIR / "terminal.ttf"]):
        for name, font in fonts.items():
            for page, setup in shapes.items():
                spacings = ((0, (0, 0)), (1, (0, 0)), (0, (5, 1))) if name in ("raster", "outline") else ((0, (0, 0)),)
                for extra, justification in spacings:
                    case = f"{name}-{page}-{extra}-{justification[0]}"
                    report("fixed", {"case": case} | fixed_pitch(font, setup, extra, justification))


def strikes(font):
    """The cell height and average width that a stock font's copy gets at each quarter of a scale up to 8."""
    found = []
    with reference_surface(8, 8) as (gdi, dc, _):
        native = Native(gdi)
        for quarters in range(1, 33):
            request, metric = LogFont(), TextMetric()
            check(native.get_object(native.stock(font), ctypes.sizeof(request), ctypes.byref(request)), "GetObjectW")
            request.height, request.width = (value * quarters // 4 for value in (request.height, request.width))
            handle = check(native.create_font(ctypes.byref(request)), "CreateFontIndirectW")
            previous = native.select(dc, handle)
            check(native.metrics(dc, ctypes.byref(metric)), "GetTextMetricsW")
            native.select(dc, previous)
            native.delete(handle)
            found.append((quarters / 4, metric.height, metric.average))
    return found


def emf_cases():
    """Name -> an EMF whose text, recorded in either mode, plays under a world transform at once and twice its size."""
    from raster_font import RECORDED_SCALES

    from pillow_wmf.emf import Metafile, fixed, text

    worlds = {name: page[2] for name, page in pages().items() if name.startswith("a-world-")}
    for stock in (None, 11, 13):
        for name in ("mirror", "flip-3", "quarter", "slant", "slant-3", "slant-3-2", "shear", "3"):
            for mode, scales in ((ADVANCED, (0.0, 0.0)), (COMPATIBLE, RECORDED_SCALES)):
                for zoom in (1, 2):
                    string = "AB".encode("utf-16-le")
                    words = text.ExtTextOutW((0, 0, -1, -1), mode, *scales, 0, 0, 2, 76, 0, (0, 0, -1, -1), 0, string)
                    chosen = [] if stock is None else [fixed.SelectObject(0x80000000 | stock)]
                    records = [
                        *chosen,
                        fixed.SetBkColor(0xC0C0C0),
                        fixed.SetWorldTransform(*map(float, worlds[f"a-world-{name}"]), 64.0 / zoom, 64.0 / zoom),
                        words,
                    ]
                    edge = round(128 * 2540 / 96 / zoom)
                    yield (
                        f"emf-{'none' if stock is None else stock}-{name}-{'ca'[mode - 1]}-zoom-{zoom}",
                        Metafile.build(records, frame=(0, 0, edge, edge)).to_bytes(),
                    )


def wmf_cases():
    """Name -> a WMF of text with no font on pages that reflect and scale."""
    from pillow_wmf import Recorder

    for extent in ((128, 128), (64, 64), (-64, 64), (64, -64), (-128, -128), (43, 64)):
        recorder = Recorder()
        recorder.set_map_mode(MM_ANISOTROPIC)
        recorder.set_window_extent(*extent)
        recorder.set_window_origin(*(-value // 2 for value in extent))
        recorder.set_viewport_extent(128, 128)
        recorder.set_background_color(0xC0C0C0)
        recorder.text_out(0, 0, b"AB")
        yield f"wmf-none-{extent}", recorder.to_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--fixed-pitch", action="store_true", help="measure and record fixed-pitch fonts alone")
    args = parser.parse_args()
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    own = {path.read_bytes() for path in NAMED}

    def report(kind, values):
        print(f"{kind} {json.dumps(values)}", flush=True)

    if args.fixed_pitch:
        return main_fixed_pitch(output, report)
    for font in (10, 11, 12, 13, 16):
        report("strikes", {"case": f"windows-{font}", "strikes": strikes(font)})
    for fonts, context in (("windows", nullcontext()), ("named", private_fonts(NAMED))):
        with context:
            for key, font in FONTS.items():
                for page, setup in pages().items():
                    for copied in (False, True) if font in (11, 13) else (False,):
                        name = f"{fonts}-{key}{'-copy' if copied else ''}-{page}"
                        try:
                            report("draw", measure(name, font, setup, copied, output, own))
                        except OSError as error:
                            report("failed", {"case": name, "error": str(error)})
                report("widths", {"case": f"{fonts}-{key}", "widths": widths(font)})
                for page in (None, "c-page(3, 3)", "a-world-3", "a-world-quarter-3", "a-world-slant-3"):
                    data = recording(font, page and pages()[page])
                    report("record", {"case": f"{fonts}-{key}-{page}", "bytes": data.hex()})
            for cases, render in ((emf_cases(), render_emf), (wmf_cases(), render_wmf)):
                for name, data in cases:
                    ink, cells = boxes(render(data, 128, 128))
                    report("play", {"case": f"{fonts}-{name}", "ink": ink, "cells": cells})


if __name__ == "__main__":
    main()
