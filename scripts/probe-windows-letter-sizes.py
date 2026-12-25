"""Ask GDI how large it draws the letters that a font lacks, and which letters let a font keep its own signs.

``sizes.json.gz`` has texts in the fonts of ``CELLS``, which differ in their cells and lack a letter or a sign of the
text: for each height the font's metrics, the extents, the boxes of the ink, and the fonts that a metafile records,
which are those that Windows draws the letters with, at their sizes. The metrics of each of these come last.

``kept.json.gz`` has whether Windows draws the signs of ``SIGNS`` in a font that has them, or in another: for a few
fonts with other bits, for fonts with one western character or with all but one, and the fewest characters that a font
has to have, first of all of them and then again without those that were found.

With ``--pages`` it asks only for ``pages.json.gz``: the same for a letter that a font lacks where the page or the
world is not in pixels, drawn directly and by the replays of a WMF and of an EMF.

Only names and numbers are kept, and none of the fonts.
"""

import argparse
import ctypes
import gzip
import json
import runpy
import tempfile
import time
import traceback
from io import BytesIO
from itertools import product
from pathlib import Path

from arabic_font import marks_font_bytes
from default_fallback_cases import SPACED_GLYPHS
from kerning_font import GLYPHS, font_bytes
from windows_wmf_render import bind, check, private_fonts, reference_surface

FOLDER = Path(__file__).parent
FALLBACK = runpy.run_path(str(FOLDER / "probe-windows-default-fallback.py"))
SHAPED = runpy.run_path(str(FOLDER / "probe-windows-shaped-text.py"))
SIZE = 512, 192
HEIGHTS = (11, 24, 40, 75, -11, -16, -24, -31, -75, -706, -1000)
# Name -> the cells of the OS/2 table that Windows measures by, of hhea and of the typographic one, and those of VDMX.
SAME = (850, 150), (850, 150), (850, 150), None
CELLS = {
    "low": ((500, 120), *SAME[1:]),
    "lower": ((300, 60), *SAME[1:]),
    "even": SAME,
    "sans": ((922, 210), *SAME[1:]),
    "symbol": ((1079, 251), *SAME[1:]),
    "tall": ((1069, 293), *SAME[1:]),
    "taller": ((1300, 350), *SAME[1:]),
    "tallest": ((2000, 500), *SAME[1:]),
    "towering": ((4000, 1000), *SAME[1:]),
    "high": ((1800, 100), *SAME[1:]),
    "deep": ((700, 900), *SAME[1:]),
    "flat": ((1000, 0), *SAME[1:]),
    "tall hhea": ((850, 150), (1800, 450), (850, 150), None),
    "tall typo": ((850, 150), (850, 150), (1800, 450), None),
    "low others": ((1800, 450), (500, 100), (400, 80), None),
    "tall device": ((850, 150), (850, 150), (850, 150), 1.6),
    "low device": ((1500, 400), (850, 150), (850, 150), 0.6),
}
LACKED = {"letter": "B!B", "sign": "B\u2190B", "alone": "\u2713", "cyrillic": "B\u0416", "arabic": "B\u0628\u0628"}
# In a font with Arabic letters.
BESIDE = {
    "percent": "%",
    "percent and bracket": "% )",
    "beh percent": "\u0628\u0628%",
    "beh bracket": "\u0628 )",
    "beh digits percent": "\u0628 \u0661\u0662%",
    "beh letter": "\u0628 B",
    "beh arrow": "\u0628\u2190",
}
# After this long no other search begins, as the workflow ends the job after twenty minutes.
SECONDS = 600
SIGNS = "\u2010\u2011\u2013\u2014\u2022\u2026\u2122\u2190\u2212\u25a0\u2713"

# The units of a page to a pixel, across and down.
PAGES = (1, 1), (2, 2), (10, 10), (32, 32), (0.5, 0.5), (1.25, 1.25), (1.25, 0.83), (2, 1), (-2, 2), (2, -2)
PAGE_CELLS = "low", "even", "sans", "tall", "high"
PAGE_HEIGHTS = 11, 24, -16, -31, -40
WAYS = "direct", "advanced", "world", "wmf", "emf"
GM_ADVANCED, MM_ANISOTROPIC = 2, 8


def with_cells(data, family, windows, horizontal, typographic, device):
    from fontTools.ttLib import TTFont, newTable

    with TTFont(BytesIO(data), recalcTimestamp=False) as font:
        for record in font["name"].names:
            if record.nameID in (1, 3, 4, 6):
                record.string = family
        font["OS/2"].usWinAscent, font["OS/2"].usWinDescent = windows
        font["OS/2"].sTypoAscender, font["OS/2"].sTypoDescender = typographic[0], -typographic[1]
        font["hhea"].ascent, font["hhea"].descent = horizontal[0], -horizontal[1]
        if device:
            font["VDMX"] = table = newTable("VDMX")
            table.version, table.numRecs, table.numRatios = 0, 1, 1
            table.ratRanges = [dict(bCharSet=1, xRatio=1, yStartRatio=1, yEndRatio=1, groupIndex=0)]
            sizes = range(5, 101)
            table.groups = [
                {em: (round(em * windows[0] * device / 1000), -round(em * windows[1] * device / 1000)) for em in sizes}
            ]
        # The Arabic font lacks these as well.
        for table in font["cmap"].tables:
            for sign in "%)":
                table.cmap.pop(ord(sign), None)
        stream = BytesIO()
        font.save(stream)
    return stream.getvalue()


def metrics(api, dc, fields):
    font, previous = FALLBACK["select_font"](api, dc, fields)
    name, metric = ctypes.create_unicode_buffer(64), FALLBACK["TextMetric"]()
    api.GetTextFaceW(dc, 64, name)
    api.GetTextMetricsW(dc, ctypes.byref(metric))
    api.SelectObject(dc, previous)
    api.DeleteObject(font)
    return [name.value, metric.height, metric.ascent, metric.descent, metric.internal_leading]


def ask_sizes(native, folder):
    gdi, dc, bits = native
    api, result, others = FALLBACK["Gdi"](gdi), [], {}
    plain = {name: GLYPHS[name] for name in (".notdef", "space", "A", "B")}
    fonts = {False: font_bytes("Plain", plain, ""), True: marks_font_bytes()}
    for number, ((name, cells), arabic) in enumerate(product(CELLS.items(), (False, True))):
        family, path = f"Pillow WMF Cell {number}", Path(folder) / f"cell{number}.ttf"
        path.write_bytes(with_cells(fonts[arabic], family, *cells))
        with private_fonts([path]):
            for height in HEIGHTS:
                fields = {"face": family, "height": height, "quality": 3, "charset": 178 if arabic else 0}
                own = metrics(api, dc, fields)
                for text in (BESIDE if arabic else LACKED).values():
                    records = FALLBACK["recorded"](api, dc, fields, "text", text, None)
                    runs = None
                    font, previous = FALLBACK["select_font"](api, dc, fields)
                    measured = FALLBACK["measure"](api, dc, fields, text, None)
                    extents = [measured["partial"], measured["extent"]]
                    if abs(height) <= 40:
                        api.PatBlt(dc, 0, 0, *SIZE, 0x00FF0062)
                        FALLBACK["output"](api, dc, "transparent", text, None)
                        api.GdiFlush()
                        runs, _ = FALLBACK["ink_runs"](FALLBACK["capture"](bits, *SIZE), *SIZE)
                    api.SelectObject(dc, previous)
                    api.DeleteObject(font)
                    result.append([name, height, text, own, extents, runs, records])
                    for _, face, size, width, weight, charset, quality in (r for r in records if r[0] == "font"):
                        if face != family:
                            asked = dict(face=face, height=size, width=width, weight=weight, charset=charset)
                            others[face, size, charset] = metrics(api, dc, asked | {"quality": quality})
        print(name, arabic, own, flush=True)
    return {"cells": CELLS, "texts": result, "others": [[*key, value] for key, value in others.items()]}


class Keeps:
    """Which signs Windows draws in a font with some characters and all the signs, each font made once."""

    def __init__(self, native, folder):
        self.api, self.dc, self.folder = FALLBACK["Gdi"](native[0]), native[1], folder
        self.count, self.known = 0, {}

    def __call__(self, characters, texts, *, charset=0, height=-1000, more=None, **bits):
        self.count += 1
        family, path = f"Pillow WMF Keeps {self.count}", Path(self.folder) / f"keeps{self.count}.ttf"
        glyphs = SHAPED["signs_font"]([*characters, *SIGNS]) if more is None else more
        path.write_bytes(font_bytes(family, glyphs, "", **({"unicode": 1, "pages": 1} | bits)))
        fields = {"face": family, "height": height, "quality": 3, "charset": charset}
        found = []
        with private_fonts([path]):
            for text in texts:
                records = FALLBACK["recorded"](self.api, self.dc, fields, "text", text, None)
                found.append(next((r[1] for r in records if r[0] == "font" and r[1] != family), ""))
        return found


def ask_kept(native, folder):
    keeps, result, started = Keeps(native, folder), {"signs": SIGNS}, time.monotonic()
    everything = "".join(one for one in SHAPED["western_characters"]() if one not in SIGNS)
    alone, between = list(SIGNS), [f"B{sign}B" for sign in SIGNS]
    texts = alone + between
    # What the fonts asked about before differ in, one after the other.
    before = {name: GLYPHS[name] for name in (".notdef", "space", "A", "B", "f", "i", "l", "fi")} | SPACED_GLYPHS
    result["bits"] = [
        [name, bits, charset, height, keeps(characters, texts, charset=charset, height=height, more=more, **bits)]
        for (name, characters, more), bits, charset, height in product(
            (
                ("spaced", "", before),
                ("few", " ABfil", None),
                ("western", everything, None),
                ("without b", everything.replace("b", ""), None),
            ),
            ({"unicode": 1, "pages": 1}, {"unicode": 0b11 | 1 << 9 | 1 << 31, "pages": 0b101}),
            (0, 1),
            (24, -1000),
        )
    ]
    print("bits", flush=True)
    result["with one"] = [[one, keeps(dict.fromkeys(["B", one]), texts)] for one in everything]
    result["without one"] = [[one, keeps(everything.replace(one, ""), texts)] for one in everything]
    print("one", flush=True)
    result["fewest"] = []
    for sign, text in [*zip(SIGNS, alone, strict=True), *zip(SIGNS, between, strict=True)]:
        rest, found = [one for one in everything if one != "B"], []

        def keeps_it(characters, text=text):
            return keeps(["B", *characters], [text]) == [""]

        if keeps_it([]):
            found.append("")
        else:
            while len(found) < 3 and time.monotonic() - started < SECONDS and keeps_it(rest):
                found.append("".join(SHAPED["fewest"](keeps_it, rest)))
                rest = [one for one in rest if one not in found[-1]]
        result["fewest"].append([sign, text, found])
        print(ascii(result["fewest"][-1]), keeps.count, flush=True)
    return result


class Pages:
    """A missing letter drawn in each of ``WAYS`` on a page of ``units`` to a pixel."""

    def __init__(self, native):
        gdi, self.dc, self.bits = native
        self.api = FALLBACK["Gdi"](gdi)
        ptr, integer, boolean, uint = ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint
        for name, result, *arguments in (
            ("SetGraphicsMode", integer, ptr, integer),
            ("SetWorldTransform", boolean, ptr, ptr),
            ("SetMapMode", integer, ptr, integer),
            ("SetWindowExtEx", boolean, ptr, integer, integer, ptr),
            ("SetViewportExtEx", boolean, ptr, integer, integer, ptr),
            ("SetViewportOrgEx", boolean, ptr, integer, integer, ptr),
            ("SaveDC", integer, ptr),
            ("RestoreDC", boolean, ptr, integer),
            ("GetDeviceCaps", integer, ptr, integer),
            ("SetMetaFileBitsEx", ptr, uint, ptr),
            ("PlayMetaFile", boolean, ptr, ptr),
            ("DeleteMetaFile", boolean, ptr),
            ("PlayEnhMetaFile", boolean, ptr, ptr, ptr),
        ):
            setattr(self.api, name, bind(gdi, name, result, *arguments))
        # HORZSIZE, VERTSIZE and HORZRES, VERTRES, for a frame that is the surface.
        across, down, wide, high = (self.api.GetDeviceCaps(self.dc, index) for index in (4, 6, 8, 10))
        self.frame = (ctypes.c_long * 4)(0, 0, round(SIZE[0] * across * 100 / wide), round(SIZE[1] * down * 100 / high))
        self.target = (ctypes.c_long * 4)(0, 0, *SIZE)

    def _mapped(self, dc, way, units):
        api, (across, down) = self.api, units
        origin = [size if unit < 0 else 0 for size, unit in zip(SIZE, units, strict=True)]
        if way in ("advanced", "world"):
            api.SetGraphicsMode(dc, GM_ADVANCED)
        if way == "world":
            api.SetWorldTransform(dc, (ctypes.c_float * 6)(1 / across, 0, 0, 1 / down, *origin))
            return
        api.SetMapMode(dc, MM_ANISOTROPIC)
        api.SetWindowExtEx(dc, *(round(size * abs(unit)) for size, unit in zip(SIZE, units, strict=True)), None)
        api.SetViewportExtEx(dc, *(-size if unit < 0 else size for size, unit in zip(SIZE, units, strict=True)), None)
        api.SetViewportOrgEx(dc, *origin, None)

    def _place(self, units):
        return [
            round(((size if unit < 0 else 0) + (at if unit > 0 else -at)) * abs(unit))
            for at, size, unit in zip((60, 70), SIZE, units, strict=True)
        ]

    def _text(self, dc, fields, units, text):
        font, previous = FALLBACK["select_font"](self.api, dc, fields)
        self.api.SetBkMode(dc, 1)
        self.api.ExtTextOutW(dc, *self._place(units), 0, None, text, len(text), None)
        self.api.SelectObject(dc, previous)
        self.api.DeleteObject(font)

    def _enhanced(self, draw):
        api = self.api
        dc = check(api.CreateEnhMetaFileW(self.dc, None, self.frame, None), "CreateEnhMetaFileW")
        try:
            draw(dc)
        finally:
            metafile = check(api.CloseEnhMetaFile(dc), "CloseEnhMetaFile")
        return metafile

    def _wmf(self, fields, units, text):
        from pillow_wmf import Font, Recorder

        recorder = Recorder()
        recorder.set_map_mode(MM_ANISOTROPIC)
        recorder.set_window_extent(*(round(size * abs(unit)) for size, unit in zip(SIZE, units, strict=True)))
        recorder.set_viewport_extent(*(-size if unit < 0 else size for size, unit in zip(SIZE, units, strict=True)))
        recorder.set_viewport_origin(*(size if unit < 0 else 0 for size, unit in zip(SIZE, units, strict=True)))
        recorder.set_background_mode(1)
        face = fields["face"].encode().ljust(32, b"\0")
        font = Font(face_name=face, height=fields["height"], quality=fields["quality"], weight=400)
        recorder.select_object(recorder.create_font(font))
        recorder.text_out(*self._place(units), text.encode("cp1252"))
        source = recorder.to_bytes()
        return check(self.api.SetMetaFileBitsEx(len(source), source), "SetMetaFileBitsEx")

    def __call__(self, way, fields, units, text):
        """The metrics of the font and of the one asked for in its place, the fonts and texts of a metafile, the ink."""
        api, source = self.api, None

        def draw(dc):
            if way == "wmf":
                check(api.PlayMetaFile(dc, source), "PlayMetaFile")
            elif way == "emf":
                api.PlayEnhMetaFile(dc, source, self.target)
            else:
                self._mapped(dc, way, units)
                self._text(dc, fields, units, text)

        def record(dc):
            self._mapped(dc, "direct", units)
            self._text(dc, fields, units, text)

        measured, saved = None, api.SaveDC(self.dc)
        try:
            if way == "wmf":
                source = self._wmf(fields, units, text)
            elif way == "emf":
                source = self._enhanced(record)
            copy = self._enhanced(draw)
            length = api.GetEnhMetaFileBits(copy, 0, None)
            data = ctypes.create_string_buffer(length)
            api.GetEnhMetaFileBits(copy, length, data)
            api.DeleteEnhMetaFile(copy)
            api.PatBlt(self.dc, 0, 0, *SIZE, 0x00FF0062)
            draw(self.dc)
            api.GdiFlush()
            runs, _ = FALLBACK["ink_runs"](FALLBACK["capture"](self.bits, *SIZE), *SIZE)
            if source is None:
                measured = [
                    metrics(api, self.dc, fields),
                    metrics(api, self.dc, fields | {"face": "Microsoft Sans Serif"}),
                ]
        finally:
            if way == "wmf" and source:
                api.DeleteMetaFile(source)
            elif source:
                api.DeleteEnhMetaFile(source)
            # The world goes back before the mode, which is not of the state that is restored.
            api.RestoreDC(self.dc, saved)
            api.SetGraphicsMode(self.dc, 1)
        return measured, FALLBACK["records"](data.raw), runs


def ask_pages(native, folder):
    pages, result = Pages(native), []
    plain = {name: GLYPHS[name] for name in (".notdef", "space", "A", "B")}
    for number, name in enumerate(PAGE_CELLS):
        family, path = f"Pillow WMF Cell {number}", Path(folder) / f"page{number}.ttf"
        path.write_bytes(with_cells(font_bytes("Plain", plain, ""), family, *CELLS[name]))
        with private_fonts([path]):
            for units, height, way, text in product(PAGES, PAGE_HEIGHTS, WAYS, ("B!B", "!")):
                fields = {"face": family, "height": round(height * abs(units[1])), "quality": 3}
                result.append([name, units, height, way, text, *pages(way, fields, units, text)])
        print(name, len(result), flush=True)
    return {"cells": {name: CELLS[name] for name in PAGE_CELLS}, "texts": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pages", action="store_true", help="Only letters on pages that are not in pixels")
    args = parser.parse_args()
    questions = (("pages", ask_pages),) if args.pages else (("sizes", ask_sizes), ("kept", ask_kept))
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder, reference_surface(*SIZE) as native:
        for name, ask in questions:
            try:
                text = json.dumps(ask(native, folder), separators=(",", ":"))
            except Exception:  # Reported, so the other question is still asked.
                traceback.print_exc()
                continue
            (args.output / f"{name}.json.gz").write_bytes(gzip.compress(text.encode(), mtime=0))


if __name__ == "__main__":
    main()
