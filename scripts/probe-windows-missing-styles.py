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

and ``mapper.json``, which draws nothing:

- ``tables``: the registry's FontMapper and FontSubstitutes tables.
- ``strikes``: every raster and vector font installed, as EnumFontFamiliesEx
  lists it, with the file GDI realizes it from.
- ``named``: what each raster and vector family realizes when requested
  by name at each of the grid's heights, at weight 0 with DEFAULT and PROOF
  quality: "family|quality" -> indices in ``realized``.
- ``faces``: the faces realized: face name, outline full and style
  names (empty for a raster or vector face), file name and size.
- ``realized``: what each request realized: the index of its face, then
  ``GetTextMetrics``' height, internal leading, average width, weight,
  slant and charset, and the simulations ``GetFontRealizationInfo`` reports (0xFFFF
  where it fails).
- ``grid`` and ``sweep``: for ``missing_style_cases.mapper_grid`` and
  ``weight_sweep``, the index in ``realized`` of each request's.

and ``follow-ups.json``, in the same form, for requests with a width, in
every charset, in named faces under OUT_PS_ONLY_PRECIS, and under the raster
defaults' names with controlled strikes a few pixels high (``probe_follow_ups``),
and ``public-small.json``: those strikes installed for the session, beside the
system's modules and in their place (``probe_public_small``).

Every system face is compared only with itself: no pixel of one is kept.
"""

import argparse
import contextlib
import ctypes
import hashlib
import json
import sys
import time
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


class RealizationInfo(ctypes.Structure):
    _fields_ = [(name, wintypes.DWORD) for name in ("size", "flags", "cache", "instance", "files")]
    _fields_ += [("face_index", wintypes.WORD), ("simulations", wintypes.WORD)]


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
            "GetFontRealizationInfo": (boolean, ptr, ctypes.POINTER(RealizationInfo)),
            "GetFontFileInfo": (boolean, dword, dword, ptr, ctypes.c_size_t, ptr),
            "EnumFontFamiliesExW": (integer, ptr, ctypes.POINTER(LogFont), ptr, wintypes.LPARAM, dword),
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


VERSION_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"
FONT_TABLES = ("FontMapper", "FontSubstitutes")
ENUMERATE = ctypes.WINFUNCTYPE(
    ctypes.c_int, ctypes.POINTER(LogFont), ctypes.POINTER(TextMetric), wintypes.DWORD, wintypes.LPARAM
)


class Mapper:
    """What GDI's mapper realizes for requests on one DC, with no drawing."""

    def __init__(self, module, dc):
        self.api, self.dc = Gdi(module), dc
        self.faces, self.realized = [], []
        self._faces, self._realized = {}, {}

    def use(self, module, dc):
        """Realize on another DC, as after installing fonts."""
        self.api, self.dc = Gdi(module), dc

    def realize(self, fields):
        """The index in ``realized`` of what LOGFONT ``fields`` realize."""
        api, dc = self.api, self.dc
        values = dict(fields)
        request = LogFont(face=values.pop("face"), **values)
        font = check(api.CreateFontIndirectW(ctypes.byref(request)), "CreateFontIndirectW")
        previous = check(api.SelectObject(dc, font), "SelectObject")
        try:
            name, metric = ctypes.create_unicode_buffer(64), TextMetric()
            check(api.GetTextFaceW(dc, 64, name), "GetTextFaceW")
            check(api.GetTextMetricsW(dc, ctypes.byref(metric)), "GetTextMetricsW")
            info = RealizationInfo(size=ctypes.sizeof(RealizationInfo))
            if not api.GetFontRealizationInfo(dc, ctypes.byref(info)):
                info.simulations = 0xFFFF
            path, size = self.file(info.instance) if info.simulations != 0xFFFF else (None, None)
            # Without the file, the face is told by its names and the size of its data.
            key = (name.value, path, size, info.face_index) if path else None
            face = self._faces.get(key)
            if face is None:
                full, style = outline_names(api, dc)
                if key is None:
                    size = api.GetFontData(dc, 0, 0, None, 0)
                    key = name.value, full, style, None if size == 0xFFFFFFFF else size
                    face = self._faces.get(key)
                if face is None:
                    face = self._faces[key] = len(self.faces)
                    self.faces.append([name.value, full or "", style or "", *key[1:3]])
        finally:
            api.SelectObject(dc, previous)
            api.DeleteObject(font)
        result = (face, metric.height, metric.internal_leading, metric.average_width, metric.weight)
        result += (metric.italic, metric.charset, info.simulations)
        index = self._realized.get(result)
        if index is None:
            index = self._realized[result] = len(self.realized)
            self.realized.append(list(result))
        return index

    def file(self, instance):
        """The name and size of the font file of a realization, or None and None."""
        buffer = ctypes.create_string_buffer(16 + 2 * 1024)
        needed = ctypes.c_size_t()
        if not self.api.GetFontFileInfo(instance, 0, buffer, len(buffer), ctypes.byref(needed)):
            return None, None
        size = int.from_bytes(buffer.raw[8:16], "little")
        path = buffer.raw[16:].decode("utf-16-le", "replace").split("\0", 1)[0]
        return path.replace("/", "\\").rsplit("\\", 1)[-1], size

    def families(self):
        """The raster and vector families installed."""
        families = []

        def add(font, _metric, font_type, _parameter):
            if not font_type & 4 and font.contents.face not in families:  # Not TRUETYPE_FONTTYPE.
                families.append(font.contents.face)
            return 1

        callback = ENUMERATE(add)
        self.api.EnumFontFamiliesExW(self.dc, ctypes.byref(LogFont(charset=1)), callback, 0, 0)
        return families

    def strikes(self, families):
        """The fonts of raster and vector families, as EnumFontFamiliesEx lists them, and what requesting each realizes."""
        fonts = []

        def add(font, metric, font_type, _parameter):
            font, metric = font.contents, metric.contents
            fonts.append(
                {
                    "face": font.face,
                    "type": font_type,
                    "charset": font.charset,
                    "pitch_and_family": metric.pitch_and_family,
                    "metrics": [
                        metric.height,
                        metric.ascent,
                        metric.internal_leading,
                        metric.external_leading,
                        metric.average_width,
                        metric.maximum_width,
                        metric.weight,
                        metric.italic,
                        metric.aspect_x,
                        metric.aspect_y,
                    ],
                }
            )
            return 1

        callback = ENUMERATE(add)
        for family in families:
            self.api.EnumFontFamiliesExW(self.dc, ctypes.byref(LogFont(charset=1, face=family)), callback, 0, 0)
        for font in fonts:
            request = {
                "height": font["metrics"][0],
                "weight": font["metrics"][6],
                "italic": font["metrics"][7],
                "charset": font["charset"],
                "out_precision": 6 if font["type"] & 1 else 3,  # OUT_RASTER_PRECIS or OUT_STROKE_PRECIS
                "pitch_and_family": font["pitch_and_family"] & 0xF0,
                "face": font["face"],
            }
            font["realized"] = self.realize(request)
        return fonts


def font_tables():
    import winreg  # noqa: PLC0415 - Windows only

    tables = {}
    for table in FONT_TABLES:
        entries = tables[table] = {}
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{VERSION_KEY}\{table}") as key:
                for index in range(winreg.QueryInfoKey(key)[1]):
                    name, value, _ = winreg.EnumValue(key, index)
                    entries[name] = value
        except OSError as error:
            entries["error"] = str(error)
    return tables


def probe_mapper(output):
    """Which face and strike the mapper realizes for every request of the grid and the sweep.

    ``named`` asks for each raster and vector family by name, at every
    height of the grid, at weight 0 and with DEFAULT and PROOF quality.
    """
    results, mapper = {"tables": font_tables()}, None
    try:
        with reference_surface(16, 16) as (module, dc, _bits):
            mapper = Mapper(module, dc)
            families = mapper.families()
            results["strikes"] = mapper.strikes(families)
            for strike in results["strikes"]:
                face = mapper.faces[mapper.realized[strike["realized"]][0]]
                print(f"strike {strike['face']}: {strike['metrics']} realizes {face}", flush=True)
            named = results["named"] = {}
            for family in families:
                for quality in (0, 2):
                    fields = {"weight": 0, "italic": 0, "charset": 1, "quality": quality, "face": family}
                    named[f"{family}|{quality}"] = [
                        mapper.realize({**fields, "height": height}) for height in cases.MAPPER_HEIGHTS
                    ]
            for section, cases_of in (("grid", cases.mapper_grid), ("sweep", cases.weight_sweep)):
                started, found = time.perf_counter(), results.setdefault(section, {})
                for key, requests in cases_of():
                    found[key] = [mapper.realize(fields) for fields in requests]
                    faces = sorted({mapper.faces[mapper.realized[index][0]][0] for index in found[key]})
                    print(f"{section} {key}: {faces}", flush=True)
                print(f"{section}: {len(found)} rows in {time.perf_counter() - started:.1f}s", flush=True)
    finally:
        if mapper is not None:
            results["faces"], results["realized"] = mapper.faces, mapper.realized
        text = json.dumps(results, separators=(",", ":"), sort_keys=True)
        (output / "mapper.json").write_text(text, encoding="utf-8")


def realize_rows(mapper, found, rows, label):
    """Realize every request of ``rows`` into ``found``: key -> indices in ``realized``."""
    started, count = time.perf_counter(), 0
    for key, requests in rows:
        found[key] = [mapper.realize(fields) for fields in requests]
        count += 1
    print(f"{label}: {count} rows in {time.perf_counter() - started:.1f}s", flush=True)


def described(mapper, index):
    face, height, leading, width, weight, italic, charset, simulations = mapper.realized[index]
    name, _full, style, file, _size = mapper.faces[face]
    return f"{name}/{style or file}/{height}/{leading}/{width}/{weight}/{italic}/{charset}/{simulations}"


def probe_follow_ups(output):
    """What ``mapper_grid`` left open, into ``follow-ups.json``; nothing is drawn.

    - ``widths``, ``charsets``: ``missing_style_cases.width_grid`` and
      ``charset_grid``, with the system's fonts alone.
    - ``small``: ``small_grid`` for each of ``small_modules``, installed
      alone, privately, beside the system's fonts.
    - ``ps_only``: ``ps_only_grid`` in each of ``PS_ONLY_PHASES``, with its
      controlled fonts installed privately.
    - ``faces`` and ``realized`` as in ``mapper.json``.
    """
    results, mapper = {"ps_only": {}, "small": {}}, None
    try:
        with reference_surface(16, 16) as (module, dc, _bits):
            mapper = Mapper(module, dc)
            realize_rows(mapper, results.setdefault("widths", {}), cases.width_grid(), "widths")
            realize_rows(mapper, results.setdefault("charsets", {}), cases.charset_grid(), "charsets")
            realize_rows(mapper, results["ps_only"].setdefault("system", {}), cases.ps_only_grid(), "ps_only system")
        for (family, cell, leading), data in cases.small_modules().items():
            path = output / f"small-{family.replace(' ', '-').lower()}-{cell}-{leading}.fon"
            path.write_bytes(data)
            try:
                with native.private_fonts([path]), reference_surface(16, 16) as (module, dc, _bits):
                    mapper.use(module, dc)
                    rows = list(cases.small_grid(family, cell, leading))
                    realize_rows(mapper, results["small"], rows, f"small {family} {cell}/{leading}")
                    for key, _requests in rows:
                        print(f"small {key}: {[described(mapper, i) for i in results['small'][key]]}", flush=True)
            finally:
                with contextlib.suppress(OSError):  # Windows may hold the file a while.
                    path.unlink()
        fonts = ROOT / "test/fonts"
        for phase, names in cases.PS_ONLY_PHASES.items():
            if not names:
                continue
            with native.private_fonts([fonts / name for name in names]), reference_surface(16, 16) as (module, dc, _):
                mapper.use(module, dc)
                realize_rows(mapper, results["ps_only"].setdefault(phase, {}), cases.ps_only_grid(), f"ps_only {phase}")
        for phase, found in results["ps_only"].items():
            for key, indices in found.items():
                if key.split("|")[0] == "10" and key.split("|")[4:] == ["0x22", "0", "400"]:
                    print(f"ps_only {phase} {key}: {[described(mapper, i) for i in indices]}", flush=True)
    finally:
        if mapper is not None:
            results["faces"], results["realized"] = mapper.faces, mapper.realized
        text = json.dumps(results, separators=(",", ":"), sort_keys=True)
        (output / "follow-ups.json").write_text(text, encoding="utf-8")


def probe_public_small(output):
    """``small_modules`` installed publicly, one at a time, into ``public-small.json``; nothing is drawn.

    Privately installed, none was weighed. Each pass installs every module
    for the session with AddFontResource and removes it after: ``beside``
    the system's modules of the same name, and ``withdrawn``, with those
    removed first (``SYSTEM_RASTER_FILES``) and restored after. ``withdrawn``
    also realizes the grid with nothing in their place ("family|none|...").
    Keys are "pass|" and ``small_grid``'s; ``installed`` holds what each
    AddFontResource and withdrawal counted, and ``faces`` and ``realized``
    are as in ``mapper.json``.
    """
    import os  # noqa: PLC0415

    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    add = bind(gdi, "AddFontResourceW", ctypes.c_int, ctypes.c_wchar_p)
    remove = bind(gdi, "RemoveFontResourceW", wintypes.BOOL, ctypes.c_wchar_p)
    fonts = Path(os.environ["WINDIR"]) / "Fonts"
    results, installed, mapper = {"grid": {}}, {}, None

    def realize_grid(label, rows):
        nonlocal mapper
        with reference_surface(16, 16) as (module, dc, _bits):
            if mapper is None:
                mapper = Mapper(module, dc)
            mapper.use(module, dc)
            rows = [(f"{label}|{key}", requests) for key, requests in rows]
            realize_rows(mapper, results["grid"], rows, label)
            for key, _requests in rows:
                print(f"{key}: {[described(mapper, index) for index in results['grid'][key]]}", flush=True)

    def none_grid(family):
        hint = cases.SMALL_FACES[family]
        for weight in cases.SMALL_WEIGHTS:
            requests = [cases.mapper_request(height, weight, 0, hint, 4, 4, 0) for height in cases.SMALL_HEIGHTS]
            yield f"{family}|none|none|{weight}", requests

    def with_modules(pass_name, family):
        for (face, cell, leading), data in cases.small_modules().items():
            if face != family:
                continue
            path = output / f"small-{family.replace(' ', '-').lower()}-{cell}-{leading}.fon"
            path.write_bytes(data)
            count = add(str(path))
            installed[f"{pass_name}|{family}|{cell}|{leading}"] = count
            try:
                realize_grid(pass_name, cases.small_grid(family, cell, leading))
            finally:
                while count > 0 and remove(str(path)):
                    count -= 1
                with contextlib.suppress(OSError):  # Windows may hold the file a while.
                    path.unlink()

    try:
        for family in cases.SMALL_FACES:
            with_modules("beside", family)
        for family, names in cases.SYSTEM_RASTER_FILES.items():
            withdrawn = []
            try:
                for name in names:
                    path, count = str(fonts / name), 0
                    while count < 16 and remove(path):
                        count += 1
                    withdrawn += [path] * count
                    installed[f"withdrawn|{name}"] = count
                    print(f"withdraw {name}: {count} references", flush=True)
                realize_grid("withdrawn", none_grid(family))
                with_modules("withdrawn", family)
            finally:
                for path in withdrawn:
                    add(path)
    finally:
        results["installed"] = installed
        if mapper is not None:
            results["faces"], results["realized"] = mapper.faces, mapper.realized
        text = json.dumps(results, separators=(",", ":"), sort_keys=True)
        (output / "public-small.json").write_text(text, encoding="utf-8")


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
        for section in (probe_mapper, probe_follow_ups):
            try:
                section(output)
            except Exception as error:  # noqa: BLE001 - every section reports on its own
                failed.append(section.__name__)
                print(f"{section.__name__}: {type(error).__name__}: {error}", flush=True)
        for section in (probe_requests, probe_metafiles, probe_emfplus):
            try:
                section(results)
            except Exception as error:  # noqa: BLE001 - every section reports on its own
                failed.append(section.__name__)
                print(f"{section.__name__}: {type(error).__name__}: {error}", flush=True)
        # Last: it changes the session's fonts, though it restores them.
        try:
            probe_public_small(output)
        except Exception as error:  # noqa: BLE001 - every section reports on its own
            failed.append(probe_public_small.__name__)
            print(f"probe_public_small: {type(error).__name__}: {error}", flush=True)
    finally:
        text = json.dumps(results, separators=(",", ":"), sort_keys=True)
        (output / "results.json").write_text(text, encoding="utf-8")
    print(f"failed sections: {failed or 'none'}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
