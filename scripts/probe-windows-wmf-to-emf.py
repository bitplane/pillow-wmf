"""What SetWinMetaFileBits makes of WMFs: the whole EMF of every case in ``wmf_to_emf_cases.py``.

The output directory gets ``cases.json``, which has for each case the error
code where Windows refuses it or the SHA-256 of the EMF, and ``emfs.zip`` with
the EMFs by that hash. ``device NAME ...`` lines give the capabilities of the
reference devices, and ``cells.json`` the ascents and descents of Microsoft
Sans Serif by its em in pixels. A case that ends the process is lost with those after it.
"""

import argparse
import ctypes
import hashlib
import json
import platform
import zipfile
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

from windows_wmf_render import bind, module_versions, private_fonts, reference_surface
from wmf_to_emf_cases import cases

ROOT = Path(__file__).resolve().parents[1]
CAPABILITIES = {
    "HORZSIZE": 4, "VERTSIZE": 6, "HORZRES": 8, "VERTRES": 10, "BITSPIXEL": 12, "LOGPIXELSX": 88, "LOGPIXELSY": 90,
    "PHYSICALWIDTH": 110, "PHYSICALHEIGHT": 111, "DESKTOPVERTRES": 117, "DESKTOPHORZRES": 118,
}  # fmt: skip
PRINTERS = "Microsoft Print to PDF", "Microsoft XPS Document Writer"


class MetafilePict(ctypes.Structure):
    _fields_ = [
        ("mode", wintypes.LONG),
        ("width", wintypes.LONG),
        ("height", wintypes.LONG),
        ("handle", ctypes.c_void_p),
    ]


def cells(gdi):
    """The ascent and descent of the language pack's fallback font at each em, and at some cell heights."""
    ptr, integer = ctypes.c_void_p, ctypes.c_int
    create = bind(gdi, "CreateFontW", ptr, *(integer,) * 5, *(wintypes.DWORD,) * 8, ctypes.c_wchar_p)
    select = bind(gdi, "SelectObject", ptr, ptr, ptr)
    delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
    metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, ptr, ptr)
    found = {}
    with reference_surface(128, 128) as (_, dc, _):
        for height in (*range(-300, 301), -500, -1000, -2048):
            font = create(height, 0, 0, 0, 400, 0, 0, 0, 0, 0, 0, 3, 0, "Microsoft Sans Serif")
            old, metric = select(dc, font), (integer * 16)()  # A TEXTMETRICW, which is shorter.
            metrics(dc, metric)
            found[height] = list(metric[1:4])
            select(dc, old)
            delete(font)
    return found


@contextmanager
def devices(gdi):
    """The reference devices by name. Of the printers, the first that there is."""
    ptr = ctypes.c_void_p
    user = ctypes.WinDLL("user32", use_last_error=True)
    get_dc = bind(user, "GetDC", ptr, ptr)
    release_dc = bind(user, "ReleaseDC", ctypes.c_int, ptr, ptr)
    create = bind(gdi, "CreateDCW", ptr, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ptr)
    delete = bind(gdi, "DeleteDC", wintypes.BOOL, ptr)
    caps = bind(gdi, "GetDeviceCaps", ctypes.c_int, ptr, ctypes.c_int)
    screen = get_dc(None)
    printer = next(filter(None, (create("WINSPOOL", name, None, None) for name in PRINTERS)), None)
    with reference_surface(128, 128) as (_, memory, _):
        found = {"none": None, "screen": screen, "memory": memory}
        if printer:
            found["printer"] = printer
        for name, dc in found.items():
            if dc:
                print("device", name, {key: caps(dc, index) for key, index in CAPABILITIES.items()})
        yield found
    if printer:
        delete(printer)
    release_dc(None, screen)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("wmf-to-emf"))
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    print(f"Windows WMF to EMF probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    ptr, uint = ctypes.c_void_p, wintypes.UINT
    convert = bind(gdi, "SetWinMetaFileBits", ptr, uint, ptr, ptr, ctypes.POINTER(MetafilePict))
    get_bits = bind(gdi, "GetEnhMetaFileBits", uint, ptr, uint, ptr)
    delete = bind(gdi, "DeleteEnhMetaFile", wintypes.BOOL, ptr)
    fonts = [path for suffix in ("ttf", "otf", "fon") for path in sorted((ROOT / "test/fonts").glob(f"*.{suffix}"))]
    fonts.append(ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf")
    broken = sorted((ROOT / "test/fonts/broken").glob("*.ttf"))
    (output / "cells.json").write_text(json.dumps(cells(gdi)), encoding="utf-8")
    results, written = {}, set()
    try:
        with (
            zipfile.ZipFile(output / "emfs.zip", "w", zipfile.ZIP_DEFLATED) as archive,
            private_fonts(fonts, broken),
            devices(gdi) as found,
        ):
            for name, data, pict, device in cases():
                if device not in found:
                    continue
                source = ctypes.create_string_buffer(data, len(data) or 1)
                argument = ctypes.byref(MetafilePict(*pict, None)) if pict else None
                ctypes.set_last_error(0)
                handle = convert(len(data), source, found[device], argument)
                if not handle:
                    results[name] = {"error": ctypes.get_last_error()}
                    continue
                size = get_bits(handle, 0, None)
                buffer = ctypes.create_string_buffer(size)
                get_bits(handle, size, buffer)
                delete(handle)
                digest = hashlib.sha256(buffer.raw).hexdigest()
                results[name] = {"emf": digest}
                if digest not in written:
                    written.add(digest)
                    archive.writestr(f"{digest}.emf", buffer.raw)
    finally:
        (output / "cases.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
        print(len(results), "cases,", sum("error" in result for result in results.values()), "refused")


if __name__ == "__main__":
    main()
