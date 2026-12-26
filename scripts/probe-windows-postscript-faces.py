"""Draw free fonts with PostScript outlines, letter by letter and as a line, to compare real letters with.

``cells.zip`` has the pictures of ``postscript_faces.cells``, black on white. ``faces.json`` has, for each, the face that
Windows chose, the SHA-256 of its file as Windows has it, and the advances of the letters.
"""

import argparse
import ctypes
import hashlib
import json
import tempfile
import zipfile
from ctypes import wintypes
from io import BytesIO
from pathlib import Path

import postscript_faces
from PIL import Image
from windows_wmf_render import bind, private_fonts, reference_surface

ERROR = 0xFFFFFFFF


def draw(native, output):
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
    width, height = postscript_faces.SIZE
    faces, letters = [], postscript_faces.LETTERS
    with zipfile.ZipFile(output / "cells.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for number, (name, em, quality) in enumerate(postscript_faces.cells()):
            ctypes.memset(bits, 255, width * height * 4)
            family, weight, italic = postscript_faces.asked(name)
            handle = create(-em, 0, 0, 0, weight, italic, 0, 0, 1, 0, 0, quality, 0, family)
            previous, got = select(dc, handle), ctypes.create_unicode_buffer(64)
            face(dc, 64, got)
            size = font_data(dc, 0, 0, None, 0)
            digest = None
            if size != ERROR:
                data = ctypes.create_string_buffer(size)
                font_data(dc, 0, 0, data, size)
                digest = hashlib.sha256(data.raw).hexdigest()
            widths = (integer * len(letters))()
            advance(dc, ord(letters[0]), ord(letters[-1]), widths)
            faces.append([name, em, quality, got.value, digest, list(widths)])
            for x, y, text in postscript_faces.places(em):
                text_out(dc, x, y, text, len(text))
            flush()
            select(dc, previous)
            delete(handle)
            stream = BytesIO()
            pixels = ctypes.string_at(bits, width * height * 4)
            Image.frombytes("RGB", (width, height), pixels, "raw", "BGRX").save(stream, "PNG")
            archive.writestr(f"{number}.png", stream.getvalue())
    (output / "faces.json").write_text(json.dumps(faces))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        files, sums = [], {}
        for number, (name, data) in enumerate(postscript_faces.fonts(folder).items()):
            files.append(Path(folder) / f"face{number}.otf")
            files[-1].write_bytes(data)
            sums[name] = hashlib.sha256(data).hexdigest()
        (output / "fonts.json").write_text(json.dumps(sums))
        with private_fonts((), refusable=files), reference_surface(*postscript_faces.SIZE) as native:
            draw(native, output)


if __name__ == "__main__":
    main()
