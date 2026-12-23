"""Record the cases of ``recorded_clip_cases.py`` natively, and read the regions of the DC back.

``cases.json.gz`` has, for each case, the records, and what GetRandomRgn and GetClipBox gave before the drawing: on the
DC that records, on one whose reference is the display, and on the bitmap's own.
"""

import ctypes
import gzip
import json
import platform
import runpy
import struct
from ctypes import wintypes
from pathlib import Path

from windows_wmf_render import bind, module_versions

SCRIPTS = Path(__file__).parent
SCRIPT = runpy.run_path(str(SCRIPTS / "recorded_clip_cases.py"))
REGIONS = {1: "clip", 2: "meta", 3: "both"}
MARKER = "pen 0; polyline"  # Where the drawing starts.


def main():
    print(f"Windows recorded clips probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    parse = runpy.run_path(str(SCRIPTS / "state_call_cases.py"))["parse"]
    recording = runpy.run_path(str(SCRIPTS / "probe-windows-emf-recording.py"))
    calls, surface, fonts = recording["native_calls"](), recording["reference_surface"], recording["private_fonts"]
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    ptr, integer, uint, boolean = ctypes.c_void_p, ctypes.c_int, wintypes.UINT, wintypes.BOOL
    rectangle = ctypes.POINTER(wintypes.RECT)
    create = bind(gdi, "CreateEnhMetaFileW", ptr, ptr, ctypes.c_wchar_p, rectangle, ctypes.c_wchar_p)
    close = bind(gdi, "CloseEnhMetaFile", ptr, ptr)
    delete_metafile = bind(gdi, "DeleteEnhMetaFile", boolean, ptr)
    read_bits = bind(gdi, "GetEnhMetaFileBits", uint, ptr, uint, ptr)
    create_region = bind(gdi, "CreateRectRgn", ptr, *(integer,) * 4)
    combine = bind(gdi, "CombineRgn", integer, ptr, ptr, ptr, integer)
    select = bind(gdi, "ExtSelectClipRgn", integer, ptr, ptr, integer)
    delete = bind(gdi, "DeleteObject", boolean, ptr)
    random_region = bind(gdi, "GetRandomRgn", integer, ptr, ptr, integer)
    region_data = bind(gdi, "GetRegionData", wintypes.DWORD, ptr, wintypes.DWORD, ptr)
    clip_box = bind(gdi, "GetClipBox", integer, ptr, rectangle)

    def combine_clip(dc, mode, *edges):
        region = create_region(*edges[:4])
        for start in range(4, len(edges), 4):
            other = create_region(*edges[start : start + 4])
            combine(region, region, other, 2)
            delete(other)
        result = select(dc, region, mode)
        delete(region)
        return result

    lines = calls["polyline"]
    calls |= {
        "polyline": lambda dc, *values: lines(dc, list(zip(values[::2], values[1::2], strict=True))),
        "combine_clip": combine_clip,
        "reset_clip": lambda dc, mode: select(dc, None, mode),
    }

    def state(dc):
        """The box and the rectangles of each region that the DC has, and its clip box with the kind of it."""
        result = {}
        for code, name in REGIONS.items():
            region = create_region(0, 0, 0, 0)
            has = random_region(dc, region, code)
            if has == 1:
                data = ctypes.create_string_buffer(region_data(region, 0, None))
                region_data(region, len(data), data)
                _, _, count, _, *box = struct.unpack_from("<4I4i", data.raw)
                edges = struct.unpack_from(f"<{4 * count}i", data.raw, 32)
                result[name] = [box, *(edges[4 * i : 4 * i + 4] for i in range(min(count, 40)))]
            elif has:
                result[name] = has
            delete(region)
        box = wintypes.RECT()
        kind = clip_box(dc, ctypes.byref(box))
        return result | {"box": [kind, box.left, box.top, box.right, box.bottom]}

    def perform(dc, case):
        """What each call returns, and the state before the drawing or at the end."""
        before, marker, after = case.partition(MARKER)
        results = [calls[name](dc, *arguments) for name, arguments in parse(before.rstrip("; "))] if before else []
        found = state(dc)
        if marker:
            results += [calls[name](dc, *arguments) for name, arguments in parse(marker + after)]
        return [result if isinstance(result, int) else None for result in results], found

    seen = {}
    output = Path("recorded-clips")
    output.mkdir(exist_ok=True)
    try:
        with fonts(recording["FONTS"]):
            for case in SCRIPT["CASES"]:
                seen[case] = {}
                for name in ("recording", "display", "bitmap"):
                    with surface(128, 128) as (_, reference, _bits):
                        calls["set_map_mode"](reference, 1)
                        if name == "bitmap":
                            results, found = perform(reference, case)
                            seen[case][name] = {"results": results, "state": found}
                            continue
                        dc = create(reference if name == "recording" else None, None, None, None)
                        results, found = perform(dc, case)
                        metafile = close(dc)
                    data = ctypes.create_string_buffer(read_bits(metafile, 0, None))
                    read_bits(metafile, len(data), data)
                    delete_metafile(metafile)
                    seen[case][name] = {"results": results, "state": found, "records": data.raw.hex()}
    finally:
        (output / "cases.json.gz").write_bytes(gzip.compress(json.dumps(seen).encode(), mtime=0))
    print(f"{len(seen)} cases recorded")


if __name__ == "__main__":
    main()
