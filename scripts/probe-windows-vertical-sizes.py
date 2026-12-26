"""Ask where the baseline and the cells of vertical faces, whose names begin with an @, round to at each size.

``sizes.json.gz`` has the metrics of each font at each em, how far its ideograph advances, and the first and past-last
columns and rows of the ink and the paper of a picture of it. ``paper.zip`` has pictures, as ``cells`` lists them, of
letters that begin before the text does, to see which runs have paper there.
"""

import argparse
import ctypes
import importlib.util
import struct
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

from PIL import Image
from windows_wmf_render import private_fonts, reference_surface

ROOT = Path(__file__).resolve().parents[1]


def sibling(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"probe-windows-vertical-{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


faces, boxes = sibling("faces"), sibling("boxes")
SIDE, CENTER, MARGIN = 1000, 500, 40
IDEOGRAPH, COMMA = "\u4e00", "\uff0c"
SIZED = (
    "@Pillow WMF Curved All",
    "@Pillow WMF Curved Whole",
    "@Pillow WMF Curved Low",
    f"@{boxes.NAME} Right Less",
    "@Pillow WMF Vertical",
)
EMS = range(1, 401)


def cells():
    """The font, angle and text of each picture of ``paper.zip``, at an em of 40."""
    texts = IDEOGRAPH, IDEOGRAPH * 2, COMMA * 2, COMMA + IDEOGRAPH, IDEOGRAPH + " ", "AA", IDEOGRAPH + "A"
    turns = 0, 900, 1800, 2700, 300, 3300
    return [(family, turn, text) for family in faces.OVERHANGING for turn in turns for text in texts]


def files():
    """The fonts, by family."""
    found = dict([*faces.outline_fonts(), *faces.overhanging_fonts()])
    (name, *rest) = next(font for font in boxes.fonts() if font[0] == "Right Less")
    found[f"{boxes.NAME} {name}"] = boxes.font_bytes(name, *rest)
    return {family: found[family] for family in dict.fromkeys((*faces.OVERHANGING, *(f[1:] for f in SIZED[:-1])))}


def picture(bits):
    return Image.frombytes("L", (SIDE, SIDE), ctypes.string_at(bits, SIDE * SIDE * 4)[::4])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    sizes, missing = [], []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        paths = [ROOT / "test/fonts/vertical.ttf"]
        for number, data in enumerate(files().values()):
            paths.append(Path(folder) / f"{number}.{'ttf' if data[:4] == bytes((0, 1, 0, 0)) else 'otf'}")
            paths[-1].write_bytes(data)
        with (
            reference_surface(SIDE, SIDE) as (gdi, dc, bits),
            private_fonts(paths),
            zipfile.ZipFile(output / "paper.zip", "w", zipfile.ZIP_DEFLATED) as archive,
        ):
            device = faces.Fonts(gdi, dc)
            device.mode(dc, 2)
            device.paper(dc, 0x808080)
            for family in SIZED:
                for weight in (400, 700):
                    for em in EMS:
                        ctypes.memset(bits, 255, SIDE * SIDE * 4)
                        with device.chosen(family, em, weight=weight) as face:
                            if face != family:
                                missing.append([family, em, face])
                                continue
                            values = ctypes.create_string_buffer(60)
                            device.metrics(dc, values)
                            extents = [device.extent(text) for text in (IDEOGRAPH, IDEOGRAPH * 2, "A")]
                            device.draw(dc, MARGIN, MARGIN, 0, None, IDEOGRAPH, 1, None)
                        device.flush()
                        drawn = picture(bits)
                        spans = [
                            box and [edge - MARGIN for edge in box]
                            for box in (
                                drawn.point([255 * (value < 0x80) for value in range(256)]).getbbox(),
                                drawn.point([255 * (value < 255) for value in range(256)]).getbbox(),
                            )
                        ]
                        sizes.append([family, weight, em, struct.unpack("<11i", values.raw[:44]), extents, spans])
            for number, (family, turn, text) in enumerate(cells()):
                ctypes.memset(bits, 255, SIDE * SIDE * 4)
                with device.chosen(family, 40, angle=turn) as face:
                    if face != family:
                        missing.append([number, family, face])
                        continue
                    device.draw(dc, CENTER, CENTER, 0, None, text, len(text), None)
                device.flush()
                stream = BytesIO()
                picture(bits).crop((CENTER - 150, CENTER - 150, CENTER + 150, CENTER + 150)).save(stream, "PNG")
                archive.writestr(f"{number}.png", stream.getvalue())
    faces.save(output / "sizes.json.gz", sizes)
    print(f"{len(sizes)} sizes and {len(cells())} pictures, without their face: {missing}", flush=True)


if __name__ == "__main__":
    main()
