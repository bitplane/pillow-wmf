"""Ask which fonts Windows makes to measure a character that a font lacks, for all characters and three kinds of fonts.

``helper-fonts.json.gz`` has under "characters", for an outline, a bitmap and a vector font, alone and between two
letters, runs of characters with the fonts that a metafile's DC records for them: the first and last character and a
number in "lists". "turned" has the fonts for one character of each list at other sizes and angles, and "families" the
numbers that the cells of those fonts are made of, and the cells. Only names and numbers are kept.
"""

import argparse
import ast
import ctypes
import importlib.util
import struct
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

import missing_control_cases
from default_fallback_cases import letter_modules
from windows_wmf_render import private_fonts, reference_surface


def _script(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


faces, fallback = _script("probe-windows-vertical-faces"), _script("probe-windows-default-fallback")
KINDS = {
    "outline": ("Pillow WMF Letters Bare", 24),
    "bitmap": (f"{missing_control_cases.NAME} Bitmap Space", 14),
    "vector": (f"{missing_control_cases.NAME} Vector Space", 24),
}
# Where neighbours are alike, one of this many is asked about.
ALIKE = (
    (0x3400, 0x4DC0),
    (0x4E00, 0xA000),
    (0xAC00, 0xD7A4),
    (0xE000, 0xF900),
    (0x20000, 0x40000),
    (0xF0000, 0x110000),
)
STEP = 101
SECONDS = 900
SIZES = {"em 40": (-40, 0), "em 9": (-9, 0), "cell 70": (70, 0), "font 30": (-40, 300), "font 90": (-40, 900)}


def characters(last):
    """The characters asked about: all that have a name, and the first and last of each row of others."""
    code = 0x20
    while code < last:
        alike = next((end for start, end in ALIKE if start <= code < end), None)
        if not 0xD800 <= code < 0xE000 and (
            alike or unicodedata.category(chr(code)) != "Cn" or not code & 0xF or code & 0xF == 0xF
        ):
            yield code
        code = min(code + STEP, alike) if alike else code + 1


class Asking:
    def __init__(self, gdi, dc):
        self.dc, self.api, self.lists = dc, fallback.Gdi(gdi), {}
        self.fonts = faces.Fonts(gdi, dc)

    def made(self, family, height, angle, text):
        """The fonts recorded after the text's own."""
        fields = {"face": family, "height": height, "escapement": angle, "orientation": angle, "quality": 3}
        records = fallback.recorded(self.api, self.dc, fields, "text", text, None)
        return [record[1:6] for record in records if record[0] == "font"][1:]

    def number(self, made):
        return self.lists.setdefault(repr(made), len(self.lists))

    def runs(self, family, height, texts):
        """The runs of characters that get the same fonts: the first, the last, and the number of the list."""
        runs = []
        for code, text in texts:
            number = self.number(self.made(family, height, 0, text))
            if runs and runs[-1][2] == number:
                runs[-1][1] = code
            else:
                runs.append([code, code, number])
        return runs

    def table(self, tag, size):
        data = ctypes.create_string_buffer(size)
        name = int.from_bytes(tag.encode(), "little")
        return data.raw if self.fonts.data(self.dc, name, 0, data, size) == size else None

    def family(self, name, charset):
        """What a font's cells are made of, and the cells at some heights and angles."""
        cells = {}
        for size, (height, angle) in SIZES.items():
            fields = {"face": name, "height": height, "charset": charset, "escapement": angle, "orientation": angle}
            font, previous = fallback.select_font(self.api, self.dc, fields)
            try:
                selected, metric = ctypes.create_unicode_buffer(64), fallback.TextMetric()
                self.api.GetTextFaceW(self.dc, 64, selected)
                self.api.GetTextMetricsW(self.dc, ctypes.byref(metric))
                cells[size] = metric.ascent, metric.descent, metric.internal_leading
                head, windows = self.table("head", 54), self.table("OS/2", 78)
            finally:
                self.api.SelectObject(self.dc, previous)
                self.api.DeleteObject(font)
        return {
            "selected": selected.value,
            "em": head and struct.unpack_from(">H", head, 18)[0],
            "box": head and struct.unpack_from(">4h", head, 36),
            "windows": windows and struct.unpack_from(">HH", windows, 74),
            "cells": cells,
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    data = missing_control_cases.fonts()
    fonts = [letter_modules()["letters-bare.ttf"], *(data[KINDS[kind][0]] for kind in ("bitmap", "vector"))]
    started, answers, turned = time.monotonic(), {}, {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, reference_surface(64, 64) as (gdi, dc, _):
        paths = []
        for number, content in enumerate(fonts):
            paths.append(Path(folder) / f"{number}.{'fon' if content[:2] == b'MZ' else 'ttf'}")
            paths[-1].write_bytes(content)
        with private_fonts(paths):
            asking = Asking(gdi, dc)
            for kind, (family, height) in KINDS.items():
                for place, before, after in (("between", "B", "B"), ("alone", "", "")):
                    last = 0x110000 if kind == "outline" else 0x10000
                    texts = ((code, f"{before}{chr(code)}{after}") for code in characters(last))
                    texts = (text for text in texts if time.monotonic() - started < SECONDS)
                    answers[f"{kind} {place}"] = runs = asking.runs(family, height, texts)
                    print(
                        kind,
                        place,
                        f"{len(runs)} runs to {runs[-1][1]:X}, {time.monotonic() - started:.0f} s",
                        flush=True,
                    )
                first = {number: code for code, _, number in reversed(answers[f"{kind} between"])}
                turned[kind] = [
                    [code, size, asking.made(family, height, angle, f"B{chr(code)}B")]
                    for code in sorted(first.values())
                    for size, (height, angle) in SIZES.items()
                ]
            lists = [ast.literal_eval(made) for made in asking.lists]
            made = {(font[0], font[4]) for one in lists for font in one}
            families = {f"{name} {charset}": asking.family(name, charset) for name, charset in sorted(made)}
    for name, numbers in families.items():
        print(name, numbers)
    faces.save(
        output / "helper-fonts.json.gz",
        {"characters": answers, "lists": lists, "turned": turned, "families": families, "python": sys.version},
    )


if __name__ == "__main__":
    main()
