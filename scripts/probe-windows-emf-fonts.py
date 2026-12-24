"""Observe whether an EMF that is played by itself is drawn with the fonts in its comments, as the pages of a print
spool file are, and whether GDI takes Type 1 fonts at all.

Each EMF has text in a font of ours that nothing else has loaded under its name, and is drawn by GDI and by GDI+:

    NAME gdi|gdi+ same-as-plain=BOOL ink=(...)

``plain`` has no font with it, and ``installed`` is played with the font loaded from memory, which tells what the
others would look like. Then our Type 1 fonts are loaded, from files and from memory:

    type1 NAME from-files|from-memory count=N error=N
"""

import argparse
import ctypes
import struct
from ctypes import wintypes
from io import BytesIO
from pathlib import Path

import type1_font
from fontTools.ttLib import TTFont
from windows_wmf_render import bind, render_emf, render_emf_plus

from pillow_wmf import FontRequest, Recorder

SIZE = 160, 48
ENGINE_FONT, SUBSET_FONT = 2, 7
SOURCE = Path(__file__).resolve().parents[1] / "test/fonts/accent.ttf"
FR_PRIVATE = 0x10


def font(family):
    """A TrueType font of ours under another name."""
    with TTFont(SOURCE) as face:
        for number, name in ((1, family), (3, family), (4, family), (6, family.replace(" ", ""))):
            face["name"].setName(name, number, 3, 1, 0x409)
        stream = BytesIO()
        face.save(stream)
    return stream.getvalue()


def record(kind, data):
    return struct.pack("<2I", kind, len(data)) + data.ljust(-(-len(data) // 4) * 4, b"\0")


def page(family, *records):
    recorder = Recorder("emf")
    if records:
        recorder.gdi_comment(struct.pack("<I", 0) + b"FNOT" + b"".join(records))
    recorder.rectangle(0, 0, *SIZE)
    recorder.select_object(recorder.create_font(FontRequest(height=-32, face_name=family)))
    recorder.text_out(4, 4, "AB12")
    return recorder.to_bytes()


def ink(image):
    inner = image.convert("L").crop((2, 2, SIZE[0] - 2, SIZE[1] - 2))
    return inner.point(lambda value: 255 if value < 128 else 0).getbbox()


def compare(name, family, *records):
    for engine, draw in (("gdi", render_emf), ("gdi+", render_emf_plus)):
        try:
            image, plain = (draw(source, *SIZE) for source in (page(family, *records), page("Pillow Not There")))
        except (OSError, RuntimeError) as error:
            print(f"{name} {engine} failed: {error}", flush=True)
            continue
        print(f"{name} {engine} same-as-plain={image.tobytes() == plain.tobytes()} ink={ink(image)}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", type=Path, default=Path("emf-fonts"))
    output = parser.parse_args().output
    output.mkdir(exist_ok=True)
    data = font("Pillow Engine Font")
    compare("plain", "Pillow Plain Font")
    compare("engine", "Pillow Engine Font", record(ENGINE_FONT, struct.pack("<3I", 0, 1, len(data)) + bytes(4) + data))
    compare("engine-unpadded", "Pillow Engine Font", record(ENGINE_FONT, struct.pack("<3I", 0, 1, len(data)) + data))
    compare("subset", "Pillow Subset Font", record(SUBSET_FONT, bytes(range(1, 9)) + font("Pillow Subset Font")))

    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    from_memory = bind(
        gdi,
        "AddFontMemResourceEx",
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
    )
    from_files = bind(gdi, "AddFontResourceExW", ctypes.c_int, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)

    def load(data):
        count = wintypes.DWORD()
        ctypes.set_last_error(0)
        from_memory(ctypes.create_string_buffer(data, len(data)), len(data), None, ctypes.byref(count))
        return f"count={count.value} error={ctypes.get_last_error()}"

    print(f"installed {load(font('Pillow Installed Font'))}", flush=True)
    compare("installed", "Pillow Installed Font")

    metrics = {name: type1_font.metrics_bytes(name) for name in (type1_font.FAMILY, type1_font.MASTERS_FAMILY)}
    fonts = {type1_font.FAMILY: type1_font.font_bytes(), type1_font.MASTERS_FAMILY: type1_font.masters_bytes()}
    for number, (family, data) in enumerate(fonts.items()):
        outlines, beside = (output / f"font{number}{suffix}" for suffix in (".pfb", ".pfm"))
        outlines.write_bytes(data)
        beside.write_bytes(metrics[family])
        ctypes.set_last_error(0)
        count = from_files(f"{beside.resolve()}|{outlines.resolve()}", FR_PRIVATE, None)
        print(f"type1 {family!r} from-files count={count} error={ctypes.get_last_error()}", flush=True)
        print(f"type1 {family!r} from-memory {load(data)}", flush=True)
        print(f"type1 {family!r} both-from-memory {load(metrics[family] + data)}", flush=True)
        compare(f"type1 {family!r}", family)


if __name__ == "__main__":
    main()
