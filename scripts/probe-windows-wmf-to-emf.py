"""What SetWinMetaFileBits makes of WMFs: the whole EMF of every case in ``wmf_to_emf_cases.py``.

The output directory gets ``cases.json``, which has for each case the error
code where Windows refuses it or the SHA-256 of the EMF, and ``emfs.zip`` with
the EMFs by that hash. ``device NAME ...`` lines give the capabilities of the
reference devices, and ``cells.json`` the ascents and descents of Microsoft
Sans Serif by its em in pixels. A case that ends the process or never ends is
reported as lost, and another process goes on after it. For the damaged WMFs
there is also what other calls make of them.
"""

import argparse
import ctypes
import faulthandler
import hashlib
import json
import platform
import subprocess
import sys
import time
import zipfile
from contextlib import contextmanager
from ctypes import wintypes
from functools import partial
from pathlib import Path

from PIL import Image
from windows_wmf_render import bind, module_versions, private_fonts, reference_surface, render_wmf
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


def damaged_wmfs(gdi, name, data, output):
    """What the other calls that take a WMF make of a damaged one, each by itself, and with ``render_wmf`` the picture."""
    ptr, uint, integer = ctypes.c_void_p, wintypes.UINT, ctypes.c_int
    buffer = ctypes.create_string_buffer(data, len(data))
    delete = bind(gdi, "DeleteMetaFile", wintypes.BOOL, ptr)
    get_bits = bind(gdi, "GetMetaFileBitsEx", uint, ptr, uint, ptr)
    listed = ctypes.WINFUNCTYPE(integer, ptr, ptr, ptr, integer, ctypes.c_ssize_t)
    enumerate_records = bind(gdi, "EnumMetaFile", wintypes.BOOL, ptr, ptr, listed, ctypes.c_ssize_t)
    play = bind(gdi, "PlayMetaFile", wintypes.BOOL, ptr, ptr)

    def from_bits():
        return bind(gdi, "SetMetaFileBitsEx", ptr, uint, ptr)(len(data), buffer)

    def from_file():
        path = output / "current.wmf"
        path.write_bytes(data)
        return bind(gdi, "GetMetaFileW", ptr, ctypes.c_wchar_p)(str(path.resolve()))

    def bits(handle):
        size = get_bits(handle, 0, None)
        kept = ctypes.create_string_buffer(max(size, 1))
        get_bits(handle, size, kept)
        return {"size": size, "same": kept.raw[:size] == data, "start": kept.raw[:18].hex()}

    def records(handle):
        found = []

        @listed
        def note(_dc, _table, record, _objects, _data):
            found.append([ctypes.c_uint32.from_address(record).value, ctypes.c_uint16.from_address(record + 4).value])
            return len(found) < 50

        with reference_surface(128, 128) as (_, dc, _):
            return {"done": enumerate_records(dc, handle, note, 0), "records": found}

    def playback(handle):
        with reference_surface(128, 128) as (_, dc, pixels):
            done = play(dc, handle)
            bind(gdi, "GdiFlush", wintypes.BOOL)()
            image = Image.frombytes("RGB", (128, 128), ctypes.string_at(pixels, 128 * 128 * 4), "raw", "BGRX")
        return {"done": done, "boxes": [image.getpixel((20 + 40 * index, 50)) for index in range(3)]}

    for origin, load in (("bits", from_bits), ("file", from_file)):
        for use in (bits, records, playback):

            def one(load=load, use=use):
                ctypes.set_last_error(0)
                handle = load()
                if not handle:
                    return {"error": ctypes.get_last_error()}
                try:
                    return use(handle)
                finally:
                    delete(handle)

            yield f"{origin}-{use.__name__}/{name}", one

    def picture():
        path = output / "pictures" / f"{name}.png"
        path.parent.mkdir(exist_ok=True)
        render_wmf(data, 128, 128, require_success=False).save(path)
        return {"picture": path.name}

    yield f"picture-of/{name}", picture


def tasks(gdi, chosen, output, found):
    """The name of every result, and what gets it."""
    ptr, uint = ctypes.c_void_p, wintypes.UINT
    convert = bind(gdi, "SetWinMetaFileBits", ptr, uint, ptr, ptr, ctypes.POINTER(MetafilePict))
    get_bits = bind(gdi, "GetEnhMetaFileBits", uint, ptr, uint, ptr)
    delete = bind(gdi, "DeleteEnhMetaFile", wintypes.BOOL, ptr)

    def conversion(data, pict, device):
        source = ctypes.create_string_buffer(data, len(data) or 1)
        argument = ctypes.byref(MetafilePict(*pict, None)) if pict else None
        ctypes.set_last_error(0)
        handle = convert(len(data), source, found[device], argument)
        if not handle:
            return {"error": ctypes.get_last_error()}
        size = get_bits(handle, 0, None)
        buffer = ctypes.create_string_buffer(size)
        get_bits(handle, size, buffer)
        delete(handle)
        digest = hashlib.sha256(buffer.raw).hexdigest()
        (output / "emfs" / f"{digest}.emf").write_bytes(buffer.raw)
        return {"emf": digest}

    for name, data, pict, device in cases():
        if chosen and not name.startswith(chosen) or device not in found:
            continue
        yield name, partial(conversion, data, pict, device)
        if name.startswith("damaged/") and pict is None:
            yield from damaged_wmfs(gdi, name.partition("/")[2], data, output)


def convert_from(start, chosen, output):
    """Append the result of each task from number ``start`` to results.jsonl.

    The number of the current one is in current.txt, and one that takes ten seconds ends the process.
    """
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    fonts = [path for suffix in ("ttf", "otf", "fon") for path in sorted((ROOT / "test/fonts").glob(f"*.{suffix}"))]
    fonts.append(ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf")
    broken = sorted((ROOT / "test/fonts/broken").glob("*.ttf"))
    with (
        open(output / "results.jsonl", "a", encoding="utf-8") as results,
        private_fonts(fonts, broken),
        devices(gdi) as found,
    ):
        for number, (name, task) in enumerate(tasks(gdi, chosen, output, found)):
            if number < start:
                continue
            (output / "current.txt").write_text(f"{number} {name}", encoding="utf-8")
            faulthandler.dump_traceback_later(10, exit=True)
            try:
                result = task()
            except Exception as error:
                result = {"failed": repr(error)}
            faulthandler.cancel_dump_traceback_later()
            print(json.dumps([name, result]), file=results, flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("wmf-to-emf"))
    parser.add_argument("--only", nargs="+", default=(), help="the beginnings of the names of cases")
    parser.add_argument("--start", type=int, help="convert from this one on, in this process")
    args = parser.parse_args()
    output, only = args.output, tuple(args.only)
    (output / "emfs").mkdir(parents=True, exist_ok=True)
    if args.start is not None:
        convert_from(args.start, only, output)
        return
    print(f"Windows WMF to EMF probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}", flush=True)
    if not only:
        gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        (output / "cells.json").write_text(json.dumps(cells(gdi)), encoding="utf-8")
    command = [sys.executable, __file__, "--output", str(output), *(("--only", *only) if only else ())]
    lost, start = {}, 0
    (output / "results.jsonl").write_bytes(b"")
    ends = time.monotonic() + 720  # The workflow's step may take a little longer.
    while time.monotonic() < ends:
        (output / "current.txt").unlink(missing_ok=True)
        code = subprocess.run([*command, "--start", str(start)], check=False).returncode
        if not code or not (output / "current.txt").exists():
            break
        number, name = (output / "current.txt").read_text(encoding="utf-8").split(" ", 1)
        lost[name], start = {"lost": code}, int(number) + 1
        print("lost", name, code, flush=True)
    lines = (output / "results.jsonl").read_text(encoding="utf-8").splitlines()
    results = dict(map(json.loads, lines)) | lost
    (output / "cases.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    with zipfile.ZipFile(output / "emfs.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted((output / "emfs").iterdir()):
            archive.write(path, path.name)
            path.unlink()
    (output / "emfs").rmdir()
    print(len(results), "results,", sum("error" in result for result in results.values()), "refused, last exit", code)


if __name__ == "__main__":
    main()
