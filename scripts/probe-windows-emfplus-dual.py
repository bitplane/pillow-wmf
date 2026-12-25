"""Which GDI records GDI+ writes beside its own in a dual file, for the drawings of emfplus_dual_cases.py.

The drawings of emfplus_dual_metafile_cases.py come after them, and take files that those left.
Those of emfplus_adjustment_cases.py are next. The last are those of emfplus_empty_cases.py, which have no frame of
the program and draw nothing or hardly anything. That module also chooses the ones to record.

Each is recorded into a 128x128 metafile twice, as a dual file and as an
EMF+-only one, and kept as CASE-dual.emf and CASE-only.emf in the output
directory. Those in ALONE are also recorded for GDI alone, as CASE-gdi.emf.
All text is in the project's own fonts, where a file of the tests names no
other. Nothing is rendered, and no reference image is written.
"""

import ctypes
import importlib.util
import platform
import struct
import sys
from ctypes import wintypes
from pathlib import Path

from emfplus_dual_cases import CASES, SIGNATURES, floats
from emfplus_dual_metafile_cases import SHEETS, TEXTS
from emfplus_empty_cases import ALONE, CHOSEN, FRAMES
from emfplus_fonts import FOLDER, STRING_FONTS, fonts_for, installed_fonts
from windows_wmf_render import bind, module_versions, private_fonts

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = Path("emfplus-dual")
FONTS = [ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf", *STRING_FONTS]
WHOLE = (0.0, 0.0, 128.0, 128.0), 2
KINDS = {"dual": 5, "only": 4, "gdi": 3}


def recording_probe():
    path = Path(__file__).with_name("probe-windows-emfplus-recording.py")
    spec = importlib.util.spec_from_file_location("emfplus_recording", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record(gp, dc, path, kind, draw, frame, unit):
    metafile = gp.make("RecordMetafileFileName", str(path), dc, kind, frame and floats(frame), unit, None)
    gp.metafile, graphics = metafile, None
    try:
        graphics = gp.make("GetImageGraphicsContext", metafile)
        draw(gp, graphics)
    finally:
        # The file is complete once both are gone.
        if graphics is not None:
            gp("DeleteGraphics", graphics)
        gp("DisposeImage", metafile)


def record_all(recording):
    library = ctypes.WinDLL("gdiplus", use_last_error=True)
    start = bind(library, "GdiplusStartup", ctypes.c_int, *(ctypes.c_void_p,) * 3)
    stop = bind(library, "GdiplusShutdown", None, ctypes.c_size_t)
    token = ctypes.c_size_t()
    status = start(ctypes.byref(token), ctypes.byref(recording.StartupInput(2, None, False, False)), None)
    if status:
        raise OSError(f"GdiplusStartup: {recording.status_name(status)}")
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    dc = bind(gdi, "CreateCompatibleDC", ctypes.c_void_p, ctypes.c_void_p)(None)
    recording.SIGNATURES.update(SIGNATURES)
    gp = recording.Gdiplus(library)
    failed = 0
    for name, draw in CASES.items():
        if name not in CHOSEN:
            continue
        for suffix, kind in KINDS.items():
            if suffix == "gdi" and name not in ALONE:
                continue
            path = OUTPUT / f"{name}-{suffix}.emf"
            try:
                record(gp, dc, path, kind, draw, *FRAMES.get(name, WHOLE))
                box = struct.unpack_from("<8i", path.read_bytes(), 8)
                keywords = getattr(draw, "keywords", "")
                print(f"{path.name}: {path.stat().st_size} bytes {box[:4]} {box[4:]} {keywords!a}", flush=True)
            except Exception as error:  # One bad case must not cost the answers to the others.
                failed += 1
                print(f"{path.name}: FAILED {error!a}")
    bind(gdi, "DeleteDC", wintypes.BOOL, ctypes.c_void_p)(dc)
    stop(token)
    return failed


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    print(f"GDI+ dual file probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}")
    fonts = [*(path for suffix in ("ttf", "otf", "fon") for path in sorted(FOLDER.glob(f"*.{suffix}"))), FONTS[0]]
    needed = fonts_for((path.read_bytes() for path in (*SHEETS.values(), *TEXTS.values())), fonts)
    with installed_fonts([*FONTS, *(path for path in needed if path not in FONTS)]) as families, private_fonts(fonts):
        print(f"Families: {sorted(families)!a}")
        failed = record_all(recording_probe())
    print(f"{failed} failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
