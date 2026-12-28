"""Draw free fonts letter by letter and as a line, to compare real letters with: those of the module given.

``cells.zip`` has the pictures of its ``cells``, black on white. ``faces.json`` has, for each, the face that
Windows chose, the SHA-256 of its file as Windows has it, and the advances of the letters.
"""

import argparse
import ctypes
import hashlib
import importlib
import json
import tempfile
import zipfile
from ctypes import wintypes
from io import BytesIO
from pathlib import Path

from PIL import Image
from windows_wmf_render import bind, private_fonts, reference_surface

ERROR = 0xFFFFFFFF


def draw(module, native, output, sums):
    gdi, dc, bits = native
    integer, pointer, dword, uint = ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, wintypes.UINT
    create = bind(gdi, "CreateFontW", pointer, *(integer,) * 5, *(dword,) * 8, ctypes.c_wchar_p)
    select = bind(gdi, "SelectObject", pointer, pointer, pointer)
    delete = bind(gdi, "DeleteObject", wintypes.BOOL, pointer)
    face = bind(gdi, "GetTextFaceW", integer, pointer, integer, ctypes.c_wchar_p)
    font_data = bind(gdi, "GetFontData", dword, pointer, dword, dword, pointer, dword)
    advance = bind(gdi, "GetCharWidth32W", wintypes.BOOL, pointer, uint, uint, pointer)
    text_out = bind(gdi, "TextOutW", wintypes.BOOL, pointer, integer, integer, ctypes.c_wchar_p, integer)
    flush = bind(gdi, "GdiFlush", wintypes.BOOL)
    bind(gdi, "SetTextAlign", uint, pointer, uint)(dc, 24)
    bind(gdi, "SetBkMode", integer, pointer, integer)(dc, 1)
    width, height = module.SIZE
    faces, others = [], set()
    with zipfile.ZipFile(output / "cells.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for number, (name, em, quality, *kind) in enumerate(module.cells()):
            ctypes.memset(bits, 255, width * height * 4)
            family, weight, italic = module.asked(name)
            handle = create(-em, 0, 0, 0, weight, italic, 0, 0, 1, 0, 0, quality, 0, family)
            previous, got = select(dc, handle), ctypes.create_unicode_buffer(64)
            face(dc, 64, got)
            size = font_data(dc, 0, 0, None, 0)
            digest = None
            if size != ERROR:
                data = ctypes.create_string_buffer(size)
                font_data(dc, 0, 0, data, size)
                digest = hashlib.sha256(data.raw).hexdigest()
            if digest != sums[name]:
                others.add(name)
            letters = module.LETTERS[kind[0]] if kind else module.LETTERS
            widths = (integer * len(letters))()
            advance(dc, ord(letters[0]), ord(letters[-1]), widths)
            faces.append([name, em, quality, *kind, got.value, digest, list(widths)])
            for x, y, text in module.places(em, *kind):
                text_out(dc, x, y, text, len(text))
            flush()
            select(dc, previous)
            delete(handle)
            stream = BytesIO()
            pixels = ctypes.string_at(bits, width * height * 4)
            Image.frombytes("RGB", (width, height), pixels, "raw", "BGRX").save(stream, "PNG")
            archive.writestr(f"{number}.png", stream.getvalue())
    (output / "faces.json").write_text(json.dumps(faces))
    if others:
        raise RuntimeError(f"Windows chose other files for {sorted(others)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", choices=("postscript_faces", "truetype_faces"))
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    module, output = importlib.import_module(arguments.module), arguments.output
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        files, sums = [], {}
        for number, (name, data) in enumerate(module.fonts(folder).items()):
            files.append(Path(folder) / f"face{number}.otf")
            files[-1].write_bytes(data)
            sums[name] = hashlib.sha256(data).hexdigest()
        (output / "fonts.json").write_text(json.dumps(sums))
        with private_fonts((), refusable=files), reference_surface(*module.SIZE) as native:
            draw(module, native, output, sums)


if __name__ == "__main__":
    main()
