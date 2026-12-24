"""Ask where Windows puts single glyphs of vertical faces, whose names begin with an @, at many angles.

The fonts differ in one thing each: the size of a box that no text shows, which is the font's own box, or whether they
have metrics for vertical text. Their glyphs differ in where they lie in their cells and how far they reach beyond.
``places.zip`` has a picture of each cell as ``cells`` lists them, and ``boxes.json.gz`` what GDI says of the boxes.
"""

import argparse
import ctypes
import importlib.util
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

NAME = "Pillow WMF Places"
SIDE, CENTER = 640, 320
GLYPHS = {
    "middle": (0x4E00, 900, (120, 40, 620, 700)),
    "low": (0x3042, 1000, (300, -100, 900, 300)),
    "corner": (0xFF0C, 1000, (60, -60, 260, 160)),
    "corner.vert": (None, 1000, (60, -60, 260, 160)),
    "over": (0x4E05, 900, (-60, 40, 500, 500)),
}
HEIGHTS = {"middle": (940, 220), "low": (800, 100), "over": (900, -60)}
TIGHT, WIDE = (0, -100, 950, 800), (-150, -250, 1200, 1000)
CURVED = "Curved", "Curved Wide"
TEXTS = "\u4e00\u3042\uff0c\u4e05"
FONTS = {
    "Tight": (TIGHT, HEIGHTS, False),
    "Wide": (WIDE, HEIGHTS, False),
    "Bare": (TIGHT, None, False),
    CURVED[0]: (TIGHT, HEIGHTS, True),
    CURVED[1]: (WIDE, HEIGHTS, True),
}


def fonts():
    """Each font's family and bytes."""
    feature = "feature vrt2 { sub corner by corner.vert; } vrt2;"
    for name, (box, heights, curved) in FONTS.items():
        glyphs = {".notdef": (None, 1000, box), "space": (0x20, 300, None), **GLYPHS}
        family = f"{NAME} {name}"
        yield (
            family,
            kerning_font.font_bytes(
                family,
                glyphs,
                feature,
                pages=faces.LATIN | faces.JAPANESE,
                windows=(900, 200),
                typographic=(760, -260),
                cells=heights,
                cff=curved,
            ),
        )


def cells():
    """The font, em, angle, quality and character of each picture."""
    turns = sorted({*range(0, 3600, 100), 50, 250, 850, 950, 1750, 1850, 2650, 2750, 3450, 3550})
    result = []
    for name, (_, _, curved) in FONTS.items():
        if curved:
            few = 0, 100, 300, 600, 900, 1200, 1800, 2100, 2700, 3300, 3500
            result += [(name, em, turn, 3, text) for em in (30, 100) for turn in few for text in TEXTS]
            result += [(name, em, 0, 3, text) for em in (14, 20, 48, 150) for text in TEXTS]
            continue
        result += [(name, em, turn, 3, text) for em in (40, 100, 220) for turn in turns for text in TEXTS]
        level = [(em, turn) for em in (10, 14, 20, 25, 30, 48, 73, 150) for turn in (0, 900, 1800, 2700)]
        result += [(name, em, turn, 3, text) for em, turn in level for text in TEXTS]
    smooth = 0, 100, 300, 600, 900, 1200, 1500, 1800, 2100, 2400, 2700, 3300, 3500
    result += [(name, 100, turn, 4, text) for name in ("Tight", "Wide") for turn in smooth for text in TEXTS]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    boxes, missing = {}, []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        paths = []
        for number, (_, data) in enumerate(fonts()):
            paths.append(Path(folder) / f"{number}.{'otf' if data[:4] == b'OTTO' else 'ttf'}")
            paths[-1].write_bytes(data)
        with (
            reference_surface(SIDE, SIDE) as (gdi, dc, bits),
            private_fonts(paths),
            zipfile.ZipFile(output / "places.zip", "w", zipfile.ZIP_DEFLATED) as archive,
        ):
            device = faces.Fonts(gdi, dc)
            device.mode(dc, 2)
            device.paper(dc, 0x808080)
            device.align(dc, 24)
            for number, (name, em, angle, quality, text) in enumerate(cells()):
                ctypes.memset(bits, 255, SIDE * SIDE * 4)
                family = f"@{NAME} {name}"
                with device.chosen(family, em, angle=angle, quality=quality) as face:
                    if face != family:
                        missing.append([number, family, face])
                        continue
                    device.draw(dc, CENTER, CENTER, 0, None, text, 1, None)
                device.flush()
                stream = BytesIO()
                data = ctypes.string_at(bits, SIDE * SIDE * 4)[::4]
                Image.frombytes("L", (SIDE, SIDE), data).save(stream, "PNG")
                archive.writestr(f"{number}.png", stream.getvalue())
            for name in FONTS:
                for em in (100, 1000):
                    for angle in range(0, 3600, 100):
                        with device.chosen(f"@{NAME} {name}", em, angle=angle):
                            found = [device.glyph_metrics(ord(text)) for text in TEXTS]
                        boxes[f"{name} {em} {angle}"] = found
    faces.save(output / "boxes.json.gz", boxes)
    print(f"{len(cells())} cells, without their face: {missing}", flush=True)


if __name__ == "__main__":
    main()
