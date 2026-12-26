"""Ask which fonts Windows makes to measure a character that a font lacks, for all characters and three kinds of fonts.

``helper-fonts.json.gz`` has under "characters", for an outline, a bitmap and a vector font, alone and between two
letters, runs of characters with the fonts that a metafile's DC records for them: the first and last character and a
number in "lists". "turned" has the fonts for one character of each list at other sizes and angles, and "families" the
numbers that the cells of those fonts are made of, and the cells. "steps" has what is recorded in full for each of
``helper_font_cases.cases``: ["font", the handle, name, height, width, weight, character set], ["select", the handle]
and ["delete", the handle]. Only names and numbers are kept.
"""

import argparse
import ast
import ctypes
import importlib.util
import struct
import tempfile
import time
from pathlib import Path

import helper_font_cases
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
# Beyond these planes nothing is assigned; every so many characters are asked about there.
ASSIGNED = *range(0x40000), *range(0xE0000, 0xE1000)
STEP = 997
EMR_SELECTOBJECT, EMR_DELETEOBJECT = 37, 40
SECONDS = 900
# Between two letters, by itself, and before and between letters of other scripts.
PLACES = {"between": "BB", "alone": ("", ""), "first": ("", "\u03b1"), "inside": "\u03b1\u0416"}
HEIGHTS = 400
SIZES = {"em 40": (-40, 0), "em 9": (-9, 0), "cell 70": (70, 0), "font 30": (-40, 300), "font 90": (-40, 900)}


def characters(last):
    """The characters asked about."""
    others = (*range(0x40000, 0xE0000, STEP), *range(0xE1000, 0x110000, STEP))
    return (code for code in sorted((*ASSIGNED, *others)) if 0x20 <= code < last and not 0xD800 <= code < 0xE000)


def steps(data):
    """The fonts that an EMF makes, selects and deletes."""
    result, position = [], 0
    while position + 8 <= len(data):
        kind, size = struct.unpack_from("<II", data, position)
        if kind in (EMR_SELECTOBJECT, EMR_DELETEOBJECT):
            handle = struct.unpack_from("<I", data, position + 8)[0]
            result.append(["select" if kind == EMR_SELECTOBJECT else "delete", handle])
        elif kind == fallback.EMR_EXTCREATEFONT:
            handle = struct.unpack_from("<I", data, position + 8)[0]
            [(_, *numbers, _)] = fallback.records(data[position : position + size])
            result.append(["font", handle, *numbers])
        position += max(size, 8)
    return result


class Asking:
    def __init__(self, gdi, dc):
        self.dc, self.api, self.lists = dc, fallback.Gdi(gdi), {}
        self.fonts = faces.Fonts(gdi, dc)

    def made(self, family, height, angle, text):
        """The fonts recorded after the text's own."""
        fields = {"face": family, "height": height, "escapement": angle, "orientation": angle, "quality": 3}
        records = fallback.records(self.recorded(fields, text))
        return [record[1:6] for record in records if record[0] == "font"][1:]

    def recorded(self, fields, text):
        """The bytes of the metafile that a text makes."""
        return fallback.recorded(self.api, self.dc, fields, "text", text, None, bytes)

    def check(self, name, vertical):
        """Fail unless Windows has a font, and doesn't take another for it."""
        fields = {"face": name, "charset": 128 if vertical else 0}
        font, previous = fallback.select_font(self.api, self.dc, fields)
        selected = ctypes.create_unicode_buffer(64)
        self.api.GetTextFaceW(self.dc, 64, selected)
        self.api.SelectObject(self.dc, previous)
        self.api.DeleteObject(font)
        if selected.value != name:
            raise ValueError(f"Windows took {selected.value!r} for {name!r}")

    def steps(self, family, vertical, turn, text):
        angle, height = helper_font_cases.TURNS[turn], helper_font_cases.height(family)
        fields = {"face": "@" * vertical + family, "charset": 128 if vertical else 0, "quality": 3}
        return steps(self.recorded(fields | {"height": height, "escapement": angle, "orientation": angle}, text))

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

    def cell(self, name, charset, height):
        """The ascent and descent of a font of a height."""
        fields = {"face": name, "height": height, "charset": charset}
        font, previous = fallback.select_font(self.api, self.dc, fields)
        try:
            metric = fallback.TextMetric()
            self.api.GetTextMetricsW(self.dc, ctypes.byref(metric))
            return metric.ascent, metric.descent
        finally:
            self.api.SelectObject(self.dc, previous)
            self.api.DeleteObject(font)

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
        heights = {}
        for sign in (-1, 1):
            heights[sign] = [self.cell(name, charset, sign * height) for height in range(1, HEIGHTS)]
        return {
            "heights": heights,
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
    fonts = [*helper_font_cases.fonts().values(), letter_modules()["letters-bare.ttf"]]
    started, answers, turned = time.monotonic(), {}, {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, reference_surface(64, 64) as (gdi, dc, _):
        paths = []
        for number, content in enumerate(fonts):
            paths.append(Path(folder) / f"{number}.{'fon' if content[:2] == b'MZ' else 'ttf'}")
            paths[-1].write_bytes(content)
        with private_fonts(paths):
            asking = Asking(gdi, dc)
            for family, vertical in dict.fromkeys(case[:2] for case in helper_font_cases.cases()):
                asking.check("@" * vertical + family, vertical)
            answered = [[*case, asking.steps(*case)] for case in helper_font_cases.cases()]
            print(f"{len(answered)} texts, {time.monotonic() - started:.0f} s", flush=True)
            for kind, (family, height) in KINDS.items():
                for place, (before, after) in PLACES.items():
                    if kind != "outline" and place in ("first", "inside"):
                        continue
                    last = 0x110000 if kind == "outline" and place == "between" else 0x10000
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
        print(name, {what: value for what, value in numbers.items() if what != "heights"})
    faces.save(
        output / "helper-fonts.json.gz",
        {"characters": answers, "lists": lists, "turned": turned, "families": families, "steps": answered},
    )


if __name__ == "__main__":
    main()
