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

import kerning_font
from PIL import Image
from windows_wmf_render import private_fonts, reference_surface

spec = importlib.util.spec_from_file_location("faces", Path(__file__).with_name("probe-windows-vertical-faces.py"))
faces = importlib.util.module_from_spec(spec)
spec.loader.exec_module(faces)

NAME = "Pillow WMF Boxes"
SIDE, CENTER = 900, 450
GLYPHS = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "A": (0x41, 600, (60, 0, 500, 700)),
    "ideograph": (0x4E00, 900, (120, 40, 620, 700)),
    "comma": (0xFF0C, 1000, (60, -60, 260, 160)),
    "comma.vert": (None, 1000, (660, 560, 860, 780)),
}
HEIGHTS = {"ideograph": (940, 220), "comma.vert": (700, 40)}
SMALL = 0, -100, 900, 800
# Those of a font for Chinese, Japanese and Korean, and what else it says of its heights.
LARGE = -1002, -1048, 2928, 1808
TYPICAL = {"windows": (1160, 288), "typographic": (880, -120), "horizontal": (1160, -288), "origins": {None: 880}}
USUAL = {"windows": (900, 200), "typographic": (760, -260)}
BOXES = {
    "Left": (-1000, *SMALL[1:]),
    "Left Less": (-300, *SMALL[1:]),
    "Right": (0, -100, 3000, 800),
    "Right Less": (0, -100, 1500, 800),
    "Bottom": (0, -1048, 900, 800),
    "Top": (0, -100, 900, 1808),
    "Inside": (120, -100, 620, 800),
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
    from fontTools.ttLib import TTFont

    feature = "feature {0} {{ sub comma by comma.vert; }} {0};"
    data = kerning_font.font_bytes(
        f"{NAME} {name}",
        GLYPHS,
        feature.format("vert") + feature.format("vrt2"),
        pages=faces.LATIN | faces.JAPANESE,
        cells=HEIGHTS,
        cff=curved,
        **(heights if curved else USUAL),
    )
    font = TTFont(BytesIO(data), recalcBBoxes=False, recalcTimestamp=False)
    if keyed:
        faces._as_cid(font)
    for edge, value in zip(("xMin", "yMin", "xMax", "yMax"), head, strict=True):
        setattr(font["head"], edge, value)
    if curved:
        font["CFF "].cff.topDictIndex[0].FontBBox = list(outlines)
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue()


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
