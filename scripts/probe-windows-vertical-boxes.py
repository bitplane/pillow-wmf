"""Ask which of a font's boxes counts for the cells of its vertical face, whose name begins with an @, and how.

The fonts of East Asia with PostScript outlines have boxes of about four ems by three, for a few long glyphs. These
have the same small glyphs all, and differ in the boxes that they name: in ``head``, in the outlines' own table, or in
both. ``boxes.zip`` has a picture of each cell as ``cells`` lists them, and ``metrics.json.gz`` what GDI says of the
fonts.
"""

import argparse
import ctypes
import importlib.util
import struct
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

import vertical_font
from PIL import Image
from windows_wmf_render import private_fonts, reference_surface

spec = importlib.util.spec_from_file_location("faces", Path(__file__).with_name("probe-windows-vertical-faces.py"))
faces = importlib.util.module_from_spec(spec)
spec.loader.exec_module(faces)

NAME = "Pillow WMF Boxes"
SIDE, CENTER = 900, 450
SMALL, LARGE = vertical_font.GLYPHS_BOX, vertical_font.LARGE_BOX
TYPICAL, USUAL = vertical_font.TYPICAL, vertical_font.USUAL
BOXES = {
    "Left": (-1000, *SMALL[1:]),
    "Left Less": (-300, *SMALL[1:]),
    "Right": (0, -100, 3000, 800),
    "Right Less": (0, -100, 1500, 800),
    "Bottom": (0, -1048, 900, 800),
    "Top": (0, -100, 900, 1808),
    "Inside": vertical_font.INSIDE_BOX,
}


def fonts():
    """The name of each font, whether its outlines are PostScript, the two boxes it names, whether its glyphs are
    keyed by number, and its heights."""
    yield "Small", True, SMALL, SMALL, False, USUAL
    yield "Large", True, LARGE, LARGE, False, USUAL
    for name, box in BOXES.items():
        yield name, True, box, box, False, USUAL
    yield "Large Head", True, LARGE, SMALL, False, USUAL
    yield "Large Outlines", True, SMALL, LARGE, False, USUAL
    yield "Typical Small", True, SMALL, SMALL, False, TYPICAL
    yield "Typical", True, LARGE, LARGE, False, TYPICAL
    yield "Typical Keyed", True, LARGE, LARGE, True, TYPICAL
    yield "True Small", False, SMALL, None, False, USUAL
    yield "True Large", False, LARGE, None, False, USUAL
    yield "True Left", False, BOXES["Left"], None, False, USUAL
    yield "True Right", False, BOXES["Right"], None, False, USUAL


def font_bytes(name, curved, head, outlines, keyed, heights):
    def change(font):
        if keyed:
            faces._as_cid(font)
        if curved:
            font["CFF "].cff.topDictIndex[0].FontBBox = list(outlines)

    heights = heights if curved else USUAL
    return vertical_font.boxed_font_bytes(f"{NAME} {name}", head, curved=curved, change=change, **heights)


def cells():
    """The font, em or, below zero, height of the cell, angle, alignment and text of each picture."""
    both = "\u4e00A"
    result = []
    for name, *_ in fonts():
        result += [
            (name, em, turn, align, both)
            for em in (24, 100)
            for turn in (0, 900, 1800, 2700, 3300, 100)
            for align in (0, 24, 8)
        ]
        result += [(name, em, 0, 0, both) for em in (10, 14, 17, 20, 30, 37, 48, 73, 99)]
        result += [(name, height, turn, 0, both) for height in (-24, -40, -100) for turn in (0, 2700)]
        result += [(name, 40, turn, 0, "\uff0c") for turn in (0, 900, 1800, 2700, 3300)]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    metrics, missing = [], []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        paths = []
        for number, (name, curved, *rest) in enumerate(fonts()):
            paths.append(Path(folder) / f"{number}.{'otf' if curved else 'ttf'}")
            paths[-1].write_bytes(font_bytes(name, curved, *rest))
        with (
            reference_surface(SIDE, SIDE) as (gdi, dc, bits),
            private_fonts(paths),
            zipfile.ZipFile(output / "boxes.zip", "w", zipfile.ZIP_DEFLATED) as archive,
        ):
            device = faces.Fonts(gdi, dc)
            device.mode(dc, 2)
            device.paper(dc, 0x808080)
            for number, (name, em, angle, align, text) in enumerate(cells()):
                ctypes.memset(bits, 255, SIDE * SIDE * 4)
                family = f"@{NAME} {name}"
                with device.chosen(family, em, angle=angle) as face:
                    if face != family:
                        missing.append([number, family, face])
                        continue
                    device.align(dc, align)
                    device.draw(dc, CENTER, CENTER, 0, None, text, len(text), None)
                device.flush()
                stream = BytesIO()
                data = ctypes.string_at(bits, SIDE * SIDE * 4)[::4]
                Image.frombytes("L", (SIDE, SIDE), data).save(stream, "PNG")
                archive.writestr(f"{number}.png", stream.getvalue())
            for name, *_ in fonts():
                for family in (f"@{NAME} {name}", f"{NAME} {name}"):
                    for em in (24, 100, 1000, -24, -100, -1000):
                        with device.chosen(family, em):
                            values = ctypes.create_string_buffer(60)
                            device.metrics(dc, values)
                            glyphs = [device.glyph_metrics(ord(text)) for text in "\u4e00A\uff0c"]
                            extent = device.extent("\u4e00A")
                        metrics.append([family, em, struct.unpack("<11i", values.raw[:44]), extent, glyphs])
    faces.save(output / "metrics.json.gz", metrics)
    print(f"{len(cells())} cells, without their face: {missing}", flush=True)


if __name__ == "__main__":
    main()
