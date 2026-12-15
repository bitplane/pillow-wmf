"""Which face and style GDI and GDI+ draw for a family that is missing, at each weight and slant.

Writes ``results.json`` to the output directory:

- ``requests``: for each of ``missing_style_cases.requests``, the face GDI
  realized (``GetTextFace``), its outline full and style names, the size of
  its file, its height, average and maximum width, weight and slant
  (``GetTextMetrics``), and ``drawn``: the explicit requests in the realized
  family, at 400 or 700 and upright or slanted, that draw the same pixels.
- ``metafiles``: the request of a real file in an EMF, played by GDI and by
  GDI+ at two sizes, and the explicit requests of the substitute that draw the same.
- ``emfplus``: GDI+'s generic sans-serif family, and which EMF+ pictures of
  strings in a missing family draw the same as those in the generic one.

Every system face is compared only with itself: no pixel of one is kept.
"""

import argparse
import ctypes
import hashlib
import json
import sys
from ctypes import wintypes
from pathlib import Path

import missing_style_cases as cases
import windows_wmf_render as native
from PIL import Image
from windows_wmf_render import HANDLE_OUT, bind, check, reference_surface

ROOT = Path(__file__).resolve().parents[1]
SIZE = 240, 48


class LogFont(ctypes.Structure):
    _fields_ = [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
    _fields_ += [
        (name, ctypes.c_ubyte)
        for name in (
            "italic",
            "underline",
            "strikeout",
            "charset",
            "out_precision",
            "clip_precision",
            "quality",
            "pitch_and_family",
        )
    ]
    _fields_ += [("face", wintypes.WCHAR * 32)]


class TextMetric(ctypes.Structure):
    _fields_ = [
        (name, wintypes.LONG)
        for name in (
            "height",
            "ascent",
            "descent",
            "internal_leading",
            "external_leading",
            "average_width",
            "maximum_width",
            "weight",
            "overhang",
            "aspect_x",
            "aspect_y",
        )
    ]
    _fields_ += [(name, wintypes.WCHAR) for name in ("first", "last", "default", "break_char")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underline", "strikeout", "pitch_and_family", "charset")]


class Panose(ctypes.Structure):
    _fields_ = [(f"b{index}", ctypes.c_ubyte) for index in range(10)]


class OutlineTextMetric(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.UINT),
        ("text_metric", TextMetric),
        ("filler", ctypes.c_ubyte),
        ("panose", Panose),
        ("selection", wintypes.UINT),
        ("type", wintypes.UINT),
        ("slope_rise", ctypes.c_int),
        ("slope_run", ctypes.c_int),
        ("italic_angle", ctypes.c_int),
        ("em_square", wintypes.UINT),
        ("ascent", ctypes.c_int),
        ("descent", ctypes.c_int),
        ("line_gap", wintypes.UINT),
        ("cap_height", wintypes.UINT),
        ("x_height", wintypes.UINT),
        ("font_box", wintypes.RECT),
        ("mac_ascent", ctypes.c_int),
        ("mac_descent", ctypes.c_int),
        ("mac_line_gap", wintypes.UINT),
        ("minimum_ppem", wintypes.UINT),
        ("points", wintypes.POINT * 4),
        ("strikeout_size", wintypes.UINT),
        ("strikeout_position", ctypes.c_int),
        ("underscore_size", ctypes.c_int),
        ("underscore_position", ctypes.c_int),
        ("family_name", ctypes.c_void_p),
        ("face_name", ctypes.c_void_p),
        ("style_name", ctypes.c_void_p),
        ("full_name", ctypes.c_void_p),
    ]


class XForm(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("m11", "m12", "m21", "m22", "dx", "dy")]


class Gdi:
    def __init__(self, gdi):
        ptr, integer, boolean, dword = ctypes.c_void_p, ctypes.c_int, wintypes.BOOL, wintypes.DWORD
        signatures = {
            "CreateFontIndirectW": (ptr, ctypes.POINTER(LogFont)),
            "SelectObject": (ptr, ptr, ptr),
            "DeleteObject": (boolean, ptr),
            "GetTextFaceW": (integer, ptr, integer, ctypes.c_wchar_p),
            "GetTextMetricsW": (boolean, ptr, ctypes.POINTER(TextMetric)),
            "GetOutlineTextMetricsW": (wintypes.UINT, ptr, wintypes.UINT, ptr),
            "GetFontData": (dword, ptr, dword, dword, ptr, dword),
            "SetBkMode": (integer, ptr, integer),
            "ExtTextOutW": (boolean, ptr, integer, integer, wintypes.UINT, ptr, ctypes.c_wchar_p, wintypes.UINT, ptr),
            "GdiFlush": (boolean,),
        }
        for name, (result, *arguments) in signatures.items():
            setattr(self, name, bind(gdi, name, result, *arguments))


def outline_names(api, dc):
    """The realized face's outline full and style names, or None for a raster or vector face."""
    size = api.GetOutlineTextMetricsW(dc, 0, None)
    if not size:
        return None, None
    buffer = ctypes.create_string_buffer(size)
    api.GetOutlineTextMetricsW(dc, size, buffer)
    metric = OutlineTextMetric.from_buffer_copy(buffer.raw[: ctypes.sizeof(OutlineTextMetric)])
    address = ctypes.addressof(buffer)
    return ctypes.wstring_at(address + metric.full_name), ctypes.wstring_at(address + metric.style_name)


def realize(fields, size=SIZE, text=cases.TEXT, at=(4, 4)):
    """What GDI realizes for LOGFONT ``fields`` on a fresh surface, and the surface after it draws ``text``."""
    with reference_surface(*size) as (module, dc, bits):
        api = Gdi(module)
        values = dict(fields)
        request = LogFont(face=values.pop("face"), **values)
        font = check(api.CreateFontIndirectW(ctypes.byref(request)), "CreateFontIndirectW")
        previous = check(api.SelectObject(dc, font), "SelectObject")
        try:
            name, metric = ctypes.create_unicode_buffer(64), TextMetric()
            check(api.GetTextFaceW(dc, 64, name), "GetTextFaceW")
            check(api.GetTextMetricsW(dc, ctypes.byref(metric)), "GetTextMetricsW")
            full, style = outline_names(api, dc)
            file_size = api.GetFontData(dc, 0, 0, None, 0)
            api.SetBkMode(dc, 1)
            check(api.ExtTextOutW(dc, *at, 0, None, text, len(text), None), "ExtTextOutW")
            check(api.GdiFlush(), "GdiFlush")
            image = Image.frombytes("RGB", size, ctypes.string_at(bits, size[0] * size[1] * 4), "raw", "BGRX")
        finally:
            api.SelectObject(dc, previous)
            api.DeleteObject(font)
    result = {
        "face": name.value,
        "full": full,
        "style": style,
        "file_size": None if file_size == 0xFFFFFFFF else file_size,
        "metrics": [metric.height, metric.average_width, metric.maximum_width, metric.weight, metric.italic],
    }
    return result, image


def digest(image):
    return hashlib.sha256(image.tobytes()).hexdigest()


def drawn(fields, image, references):
    """The explicit requests in the realized family that draw what ``image`` shows: "400/0" and so on."""
    same = []
    for weight in (400, 700):
        for italic in (0, 1):
            explicit = {**fields, "weight": weight, "italic": italic}
            key = tuple(sorted(explicit.items()))
            if key not in references:
                references[key] = digest(realize(explicit)[1])
            if references[key] == digest(image):
                same.append(f"{weight}/{italic}")
    return same


def probe_requests(results):
    references = {}
    with native.private_fonts([ROOT / "test/fonts/layout.ttf"]):
        for name, fields in cases.requests().items():
            result, image = realize(fields)
            result["drawn"] = drawn({**fields, "face": result["face"]}, image, references)
            results["requests"][name] = result
            print(f"request {name}: {json.dumps(result)}", flush=True)


def probe_metafiles(results):
    sources = {"request": cases.metafile(cases.METAFILE_FONT)}
    substitute = results["requests"].get(f"{cases.BOLD_NAMED}|700|0|0x22|0", {}).get("face", "Arial")
    for weight in (400, 700):
        sources[f"{substitute}/{weight}"] = cases.metafile(
            {**cases.METAFILE_FONT, "face": substitute, "weight": weight}
        )
    for player, render in (("gdi", native.render_emf), ("gdi+", native.render_emf_plus)):
        for width, height in cases.METAFILE_TARGETS:
            pictures = {name: digest(render(source, width, height).convert("RGB")) for name, source in sources.items()}
            same = [name for name in sources if name != "request" and pictures[name] == pictures["request"]]
            results["metafiles"][f"{player}|{width}x{height}"] = same
            print(f"metafile {player} {width}x{height}: request draws as {same}", flush=True)


def probe_emfplus(results):
    with (
        native.gdiplus_session(api={"GdipGetGenericFontFamilySansSerif": (HANDLE_OUT,)}) as gdiplus,
        gdiplus.created("GdipGetGenericFontFamilySansSerif", delete="GdipDeleteFontFamily") as family,
    ):
        name = ctypes.create_unicode_buffer(32)
        gdiplus("GdipGetFamilyName", family, name, 0)
    generic = name.value
    results["emfplus"]["generic"] = generic
    pictures = {}
    for family in (cases.ABSENT, f"{cases.ABSENT} Bold", cases.BOLD_NAMED, generic):
        for style, value in cases.EMFPLUS_STYLES.items():
            pictures[family, style] = digest(native.render_emf_plus(cases.emfplus(family, value), 128, 128))
    for family in (cases.ABSENT, f"{cases.ABSENT} Bold", cases.BOLD_NAMED):
        for style in cases.EMFPLUS_STYLES:
            same = [other for other in cases.EMFPLUS_STYLES if pictures[family, style] == pictures[generic, other]]
            results["emfplus"][f"{family}|{style}"] = same
            print(f"emfplus {family}|{style}: draws as {generic} {same}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.stdout.reconfigure(errors="backslashreplace")
    print(f"versions {native.module_versions()}", flush=True)
    results = {key: {} for key in ("requests", "metafiles", "emfplus")}
    failed = []
    try:
        for section in (probe_requests, probe_metafiles, probe_emfplus):
            try:
                section(results)
            except Exception as error:  # noqa: BLE001 - every section reports on its own
                failed.append(section.__name__)
                print(f"{section.__name__}: {type(error).__name__}: {error}", flush=True)
    finally:
        text = json.dumps(results, separators=(",", ":"), sort_keys=True)
        (output / "results.json").write_text(text, encoding="utf-8")
    print(f"failed sections: {failed or 'none'}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
