"""Record the cases of ``damaged_recording_cases.py`` natively, into an EMF and a WMF.

The files are played record by record into the DC that records, so that nothing but their own records is written.
``cases.json.gz`` has, for each case and each kind of recording, what the calls returned and the file.

One process makes the recordings until one of them ends it. The next goes on after that one.
"""

import argparse
import ctypes
import gzip
import json
import platform
import runpy
import struct
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

from windows_wmf_render import bind, module_versions, private_fonts, reference_surface

SCRIPTS = Path(__file__).parent
SLACK = 4096  # Zeros after a bitmap given to a function, which may read more than there is of a damaged one.


def cases():
    """(kind of case, name, what it is) in the order that they are made."""
    script = runpy.run_path(str(SCRIPTS / "damaged_recording_cases.py"))
    yield from (("played", name, data) for name, data in script["played"]())
    yield from (("called", name, rest) for name, *rest in script["CALLED"])
    yield from (("far", name, name) for name in script["FAR"])


class Native:
    def __init__(self):
        self.recording = recording = runpy.run_path(str(SCRIPTS / "probe-windows-emf-recording.py"))
        self.parse = runpy.run_path(str(SCRIPTS / "state_call_cases.py"))["parse"]
        gdi = self.gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        ptr, integer, uint, boolean = ctypes.c_void_p, ctypes.c_int, wintypes.UINT, wintypes.BOOL
        self.visitor = ctypes.WINFUNCTYPE(integer, ptr, ptr, ptr, integer, wintypes.LPARAM)
        for name, result, *arguments in (
            ("CreateMetaFileW", ptr, ctypes.c_wchar_p),
            ("CloseMetaFile", ptr, ptr),
            ("DeleteMetaFile", boolean, ptr),
            ("GetMetaFileBitsEx", uint, ptr, uint, ptr),
            ("SetMetaFileBitsEx", ptr, uint, ptr),
            ("EnumMetaFile", boolean, ptr, ptr, self.visitor, wintypes.LPARAM),
            ("PlayMetaFileRecord", boolean, ptr, ptr, ptr, uint),
            ("SetEnhMetaFileBits", ptr, uint, ptr),
            ("EnumEnhMetaFile", boolean, ptr, ptr, self.visitor, ptr, ctypes.POINTER(wintypes.RECT)),
            ("PlayEnhMetaFileRecord", boolean, ptr, ptr, ptr, uint),
        ):
            bind(gdi, name, result, *arguments)
        self.calls = recording["native_calls"]() | self.transfers()

    def transfers(self):
        """Transfers of a bitmap of 4x3 pixels to a place given by its corner, width and height."""
        r = self.recording
        info, bits = r["dib_info"](4, 3, 24), bytes(36)

        def of_dc(function, *source):
            def call(dc, *place):
                memory, bitmap = r["source_dc"](32)
                result = function(dc, *place, memory, *source)
                r["delete_dc"](memory)
                r["delete"](bitmap)
                return result

            return call

        def plg_blt(dc, x, y, width, height, memory, *source):
            return r["plg_blt"](
                dc, r["points"]((x, y), (_dword(x + width), y), (x, _dword(y + height)))[0], memory, *source
            )

        def gradient(dc, left, top, right, bottom):
            vertices = struct.pack("<2i4H2i4H", left, top, 0, 0, 0, 0, right, bottom, 0xFF00, 0xFF00, 0xFF00, 0)
            return r["gradient"](dc, vertices, 2, struct.pack("<2I", 0, 1), 1, 0)

        return {
            "stretch_dib": lambda dc, *place: r["stretch_dib"](dc, *place, 0, 0, 4, 3, bits, info, 0, 0xCC0020),
            "set_dib_to_device": lambda dc, x, y, width, height: r["set_dib_to_device"](
                dc, x, y, width & 0xFFFFFFFF, height & 0xFFFFFFFF, 0, 0, 0, 3, bits, info, 0
            ),
            "bit_blt": of_dc(r["bit_blt"], 0, 0, 0xCC0020),
            "stretch_blt": of_dc(r["stretch_blt"], 0, 0, 4, 3, 0xCC0020),
            "alpha_blend": of_dc(r["alpha_blend"], 0, 0, 4, 3, 0xFF0000),
            "transparent_blt": of_dc(r["transparent_blt"], 0, 0, 4, 3, 0xFF),
            "mask_blt": of_dc(r["mask_blt"], 0, 0, None, 0, 0, 0xCC0020),
            "plg_blt": of_dc(plg_blt, 0, 0, 4, 3, None, 0, 0),
            "gradient": gradient,
        }

    def open(self, kind, reference):
        return (
            self.recording["create_emf"](reference, None, None, None)
            if kind == "emf"
            else self.gdi.CreateMetaFileW(None)
        )

    def close(self, kind, dc):
        names = ("close_emf", "get_bits", "delete_emf")
        close, read, delete = (
            (self.recording[name] for name in names)
            if kind == "emf"
            else (self.gdi.CloseMetaFile, self.gdi.GetMetaFileBitsEx, self.gdi.DeleteMetaFile)
        )
        metafile = close(dc)
        data = ctypes.create_string_buffer(read(metafile, 0, None))
        read(metafile, len(data), data)
        delete(metafile)
        return data.raw.hex()

    def played(self, kind, reference, data):
        """Play a file's own records. The DC is closed before the player deletes the objects that it has left."""
        gdi, enhanced = self.gdi, data[:4] == b"\1\0\0\0"
        buffer = ctypes.create_string_buffer(data, len(data))
        results, found = [], []
        dc = self.open(kind, reference)
        if enhanced:
            count = struct.unpack_from("<I", data, 52)[0] - 1  # Without the end record.
            metafile = gdi.SetEnhMetaFileBits(len(data), buffer)
        else:
            count, offset = 0, 40 if data[:4] == b"\xd7\xcd\xc6\x9a" else 18
            buffer = ctypes.create_string_buffer(data[offset - 18 :], len(data) - offset + 18)
            while offset + 6 <= len(data) and all(size := struct.unpack_from("<IH", data, offset)):
                count, offset = count + 1, offset + 2 * size[0]
            metafile = gdi.SetMetaFileBitsEx(len(buffer), buffer)
        if not metafile:
            return {"refused": ctypes.get_last_error(), "records": self.close(kind, dc)}
        seen = 0

        def visit(_, table, record, handles, __):
            nonlocal seen
            seen += 1
            if seen <= count and not (enhanced and seen == 1):
                play = gdi.PlayEnhMetaFileRecord if enhanced else gdi.PlayMetaFileRecord
                try:
                    results.append(play(dc, table, record, handles))
                except OSError as error:
                    results.append(str(error))
            if seen == count:
                found.append(self.close(kind, dc))
            return 1

        callback = self.visitor(visit)
        if enhanced:
            gdi.EnumEnhMetaFile(reference, metafile, callback, None, ctypes.byref(wintypes.RECT(0, 0, 128, 128)))
            self.recording["delete_emf"](metafile)
        else:
            gdi.EnumMetaFile(reference, metafile, callback, 0)
            gdi.DeleteMetaFile(metafile)
        if not found:
            found.append(self.close(kind, dc))
        return {"results": results, "seen": seen, "records": found[0]}

    def called(self, kind, reference, case):
        r = self.recording
        function, head, bits, usage = case
        info = ctypes.create_string_buffer(head, len(head) + SLACK)
        samples = ctypes.create_string_buffer(bits, len(bits) + SLACK)
        packed = ctypes.create_string_buffer(head + bits, len(head) + len(bits) + SLACK)
        dc = self.open(kind, reference)
        select, brush, rectangle = r["select"], r["solid_brush"], r["rectangle"]
        select(dc, brush(0x0000FF))
        name, _, variant = function.partition("-")
        try:
            if name == "stretch_dib":
                rop = 0xF00021 if variant else 0xCC0020
                results = [r[name](dc, 10, 20, 18, 12, 0, 0, 6, 4, samples, info, usage, rop)]
            elif name == "set_dib_to_device":
                scans = (1, 2) if variant else (0, 4)
                results = [r[name](dc, 10, 20, 6, 4, 0, 0, *scans, samples, info, usage)]
            else:
                if name == "ext_create_pen":
                    logbrush = r["LogBrush"](6, usage, ctypes.cast(packed, ctypes.c_void_p).value)
                    made = r[name](0x10000, 5, ctypes.byref(logbrush), 0, None)
                else:
                    made = r["dib_pattern_brush"](packed, usage)
                results = [bool(made), bool(select(dc, made)), rectangle(dc, 10, 20, 40, 50)]
                results += [bool(select(dc, brush(0x00FF00))), rectangle(dc, 10, 20, 40, 50), r["delete"](made)]
                results += [bool(select(dc, brush(0x00FF00))), rectangle(dc, 10, 20, 40, 50)]
        except OSError as error:
            results = [str(error)]
        return {"results": results, "records": self.close(kind, dc)}

    def far(self, kind, reference, case):
        if kind == "wmf":
            return None
        dc = self.open(kind, reference)
        results = [self.calls[name](dc, *arguments) for name, arguments in self.parse(case)]
        results = [result if isinstance(result, int) else None for result in results]
        return {"results": results, "records": self.close(kind, dc)}


def _dword(value):
    """A sum of coordinates as 32 bits have it."""
    return (value + 2**31) % 2**32 - 2**31


def record(start, output):
    native = Native()
    with (
        output.open("a", encoding="utf-8") as lines,
        private_fonts(native.recording["FONTS"]),
        reference_surface(128, 128) as (_, reference, _bits),
    ):
        for index, (family, name, case) in enumerate(cases()):
            if index < start:
                continue
            lines.write(json.dumps([index, family, name]) + "\n")
            lines.flush()
            for kind in ("emf", "wmf"):
                found = getattr(native, family)(kind, reference, case)
                if found is not None:
                    lines.write(json.dumps([index, kind, found]) + "\n")
                    lines.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--start", type=int, help="Record from this case on, in this process")
    options = parser.parse_args()
    lines = options.output / "cases.jsonl"
    if options.start is not None:
        record(options.start, lines)
        return
    print(f"Windows damaged recording probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    options.output.mkdir(parents=True, exist_ok=True)
    count, start, failures = sum(1 for _ in cases()), 0, 0
    while start < count and failures < 100:
        command = [sys.executable, __file__, "--output", str(options.output), "--start", str(start)]
        try:
            ended = subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=300)
        except subprocess.TimeoutExpired as error:
            ended = subprocess.CompletedProcess(command, -1, "", str(error))
        seen = [json.loads(line) for line in lines.read_text(encoding="utf-8").splitlines()] if lines.exists() else []
        last = seen[-1][0] if seen else start
        if not ended.returncode:
            print(ended.stderr[-2000:])
            break
        failures += 1
        print(f"case {last} of {seen[-1:]!r:.200} ended with {ended.returncode:#x}: {ended.stderr[-2000:]}", flush=True)
        start = max(last, start) + 1
    result = {}
    names = {}
    for index, second, third in seen:
        if second in ("emf", "wmf"):
            result[names[index]][second] = third
        else:
            names[index] = f"{second} {third}"
            result[names[index]] = {}
    (options.output / "cases.json.gz").write_bytes(gzip.compress(json.dumps(result).encode(), mtime=0))
    lines.unlink()
    print(f"{len(result)} of {count} cases recorded, {failures} ended the process")


if __name__ == "__main__":
    main()
