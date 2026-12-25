"""What Windows makes of EMFs converted to WMF by GetWinMetaFileBits.

Converts the compact EMFs of ``wmf_conversion_cases.py`` and the EMF sheets of
``test/compatibility/emf``. One zip per kind of conversion holds the WMFs:

* ``screen-MODE``: with the screen as reference device, for each mapping mode;
* ``memory``, ``printer``: MM_ANISOTROPIC with another reference device;
* ``flag-BIT``: with one more bit set in the argument of the mapping mode;
* ``plus-FLAGS``: GDI+'s EmfToWmfBits, by its flags;
* ``limits``: like ``screen-8``, with the cases of ``wmf_conversion_limits.py`` instead.

The comments that hold the EMF itself are taken out of all but ``screen-8`` of
the compact cases, once they are found to hold it unchanged. ``index.json`` has
the devices, and for each conversion [size, GetLastError, comments].

With ``--limits`` only that kind runs, and the pictures of the texts that go with it are drawn.

Each kind runs in its own process, begun again after an EMF that ends it.
"""

import argparse
import ctypes
import json
import platform
import struct
import subprocess
import sys
import zipfile
from ctypes import wintypes
from pathlib import Path

from windows_wmf_render import bind, check, module_versions, private_fonts, render_emf, render_wmf
from wmf_conversion_cases import cases
from wmf_conversion_limits import SIZE, limits, played

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "test" / "fonts"
CAPS = {
    "technology": 2,
    "millimetres": (4, 6),
    "pixels": (8, 10),
    "bits": 12,
    "planes": 14,
    "dpi": (88, 90),
    "size": (118, 117),
}
FLAG_BITS = [1 << bit for bit in (4, 5, 6, 7, 8, 12, 15, 16, 24, 31)]
SHEET_KINDS = ["screen-8", "screen-1", "screen-7"]
KINDS = [
    *SHEET_KINDS, *(f"screen-{mode}" for mode in (0, 2, 3, 4, 5, 6, 9)), "memory", "printer",
    *(f"flag-{bit}" for bit in FLAG_BITS), *(f"plus-{flags}" for flags in range(5)),
]  # fmt: skip


def split_comments(wmf):
    """(the WMF without the comments of an embedded EMF, that EMF, how many)."""
    position, pieces, kept, count = 18, [], [wmf[:18]], 0
    while position + 6 <= len(wmf):
        size = struct.unpack_from("<I", wmf, position)[0] * 2
        record = wmf[position : position + size]
        if record[4:8] == b"\x26\x06\x0f\x00" and record[10:14] == b"WMFC":
            pieces.append(record[44 : 44 + struct.unpack_from("<I", record, 32)[0]])
            count += 1
        else:
            kept.append(record)
        if size < 6:
            break
        position += size
    kept.append(wmf[position:])
    return b"".join(kept), b"".join(pieces), count


def sources(kind):
    if kind == "limits":
        yield from limits()
        return
    yield from cases()
    if kind in SHEET_KINDS:
        for path in sorted((ROOT / "test" / "compatibility" / "emf").glob("*.emf")):
            yield f"sheets/{path.stem}", path.read_bytes()


def convert_all(kind, start, output):
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    user = ctypes.WinDLL("user32", use_last_error=True)
    ptr, uint = ctypes.c_void_p, wintypes.UINT
    set_enh = bind(gdi, "SetEnhMetaFileBits", ptr, uint, ptr)
    get_win = bind(gdi, "GetWinMetaFileBits", uint, ptr, uint, ptr, ctypes.c_int, ptr)
    delete_enh = bind(gdi, "DeleteEnhMetaFile", wintypes.BOOL, ptr)
    get_caps = bind(gdi, "GetDeviceCaps", ctypes.c_int, ptr, ctypes.c_int)
    way, _, number = kind.partition("-")
    number = int(number or 0)
    if way == "memory":
        dc = bind(gdi, "CreateCompatibleDC", ptr, ptr)(None)
    elif way == "printer":
        create = bind(gdi, "CreateICW", ptr, ctypes.c_wchar_p, ctypes.c_wchar_p, ptr, ptr)
        dc = create("WINSPOOL", "Microsoft Print to PDF", None, None)
    else:
        dc = bind(user, "GetDC", ptr, ptr)(None)
    check(dc, "reference device")
    if way == "plus":
        plus = ctypes.WinDLL("gdiplus")
        token = ctypes.c_size_t()
        startup = struct.pack("@IPii", 1, 0, 0, 0)  # GdiplusStartupInput
        if plus.GdiplusStartup(ctypes.byref(token), startup, None):
            raise OSError("GdiplusStartup failed")
        plus_convert = bind(plus, "GdipEmfToWmfBits", uint, ptr, uint, ptr, ctypes.c_int, ctypes.c_int)

    def call(handle, size, buffer):
        if way == "plus":
            return plus_convert(handle, size, buffer, 8, number)
        return get_win(handle, size, buffer, number if way == "screen" else 8 | number if way == "flag" else 8, dc)

    with output.open("ab") as stream:
        if start == 0:
            caps = {
                name: [get_caps(dc, item) for item in items] if isinstance(items, tuple) else get_caps(dc, items)
                for name, items in CAPS.items()
            }
            stream.write(json.dumps(["device", caps]).encode() + b"\n")
        for index, (name, source) in enumerate(sources(kind)):
            if index < start:
                continue
            stream.write(json.dumps(["begin", index, name]).encode() + b"\n")
            stream.flush()
            ctypes.set_last_error(0)
            handle = set_enh(len(source), ctypes.create_string_buffer(source, len(source)))
            if not handle:
                stream.write(json.dumps(["end", None, ctypes.get_last_error(), 0]).encode() + b"\n")
                continue
            size = call(handle, 0, None)
            data = b""
            if 0 < size < 1 << 28:
                buffer = ctypes.create_string_buffer(size)
                written = call(handle, size, buffer)
                data = buffer.raw[:written]
            error = ctypes.get_last_error()
            delete_enh(handle)
            length, count = len(data), 0
            if name.startswith("sheets/") or kind != "screen-8":
                stripped, embedded, count = split_comments(data) if data else (b"", b"", 0)
                if embedded == source:
                    data = stripped
                elif count:
                    count = -count
            stream.write(json.dumps(["end", length, error, count, data.hex()]).encode() + b"\n")


def run(kind, output, seconds):
    raw = output / f"{kind}.lines"
    start, crashes = 0, []
    while True:
        command = [sys.executable, __file__, "--output", str(output), "--worker", kind, "--start", str(start)]
        try:
            code = subprocess.run(command, timeout=seconds).returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
        if code == 0 or not raw.exists():
            break
        begun = [json.loads(line) for line in raw.read_bytes().splitlines() if line.startswith(b'["begin"')]
        if not begun or begun[-1][1] < start:
            break
        print(f"{kind}: {begun[-1][2]} ended the process with {code}")
        crashes.append(begun[-1][2])
        start = begun[-1][1] + 1
        if len(crashes) > 40:
            break
    device, results, name = None, {}, None
    with zipfile.ZipFile(output / f"{kind}.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for line in raw.read_bytes().splitlines() if raw.exists() else ():
            try:
                what, *values = json.loads(line)
            except ValueError:
                continue
            if what == "device":
                device = values[0]
            elif what == "begin":
                name = values[1]
                results[name] = "ended"
            else:
                *results[name], data = values if len(values) == 4 else (*values, "")
                if data:
                    archive.writestr(f"{name}.wmf", bytes.fromhex(data))
    if raw.exists():
        raw.unlink()
    print(
        f"{kind}: {len(results)} converted, {sum(1 for value in results.values() if not value[0])} refused, device {device}"
    )
    return {"device": device, "results": results}


def fonts():
    paths = [path for suffix in ("ttf", "otf", "fon") for path in sorted(FONTS.glob(f"*.{suffix}"))]
    return [*paths, ROOT / "src" / "pillow_wmf" / "fonts" / "liberation" / "LiberationSans-Regular.ttf"]


def draw(output):
    """Pictures of the texts as Windows plays them, from the fonts of the tests alone."""
    output.mkdir(exist_ok=True)
    with private_fonts(fonts()):
        for name, source in played():
            render = render_wmf if name.endswith(".wmf") else render_emf
            try:
                image = render(source, *SIZE)
            except OSError as error:
                print(f"{name}: refused: {error}")
                continue
            image.save(output / f"{name}.png")
            ground = image.point(lambda level: 255 * (level < 255)).convert("L").getbbox()
            print(f"{name}: {ground}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("wmf-conversion"))
    parser.add_argument("--limits", action="store_true")
    parser.add_argument("--worker")
    parser.add_argument("--start", type=int, default=0)
    options = parser.parse_args()
    if options.worker:
        with private_fonts(fonts()):
            convert_all(options.worker, options.start, options.output / f"{options.worker}.lines")
        return
    options.output.mkdir(parents=True, exist_ok=True)
    print(f"Windows WMF conversion probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    index = {}
    for kind in ["limits"] if options.limits else KINDS:
        index[kind] = run(kind, options.output, 180)
        (options.output / "index.json").write_text(json.dumps(index))
    if options.limits:
        draw(options.output / "played")


if __name__ == "__main__":
    main()
