"""Calls that set, use and move the current position, with changes to the transform between them.

``position_calls.json.gz`` holds what Windows made of the cases in ``scripts/current_position_cases.py``: where the
position ends and what the last call adds to a path on a DC that draws, the position and the records of one that
records, the path when they are played at 128 and at 90 by 77 pixels, and a checksum of the pictures drawn and played.
Where a case leaves a SaveDC open there is no played path: playback undoes the save, and the path with it.
"""

import gzip
import json
import runpy
import zlib
from contextlib import suppress
from functools import partial
from pathlib import Path

import pytest
from test_emf_recorder import FONTS, defined_bytes, text_font
from test_state_calls import pairs, parse, rows

from pillow_wmf import play
from pillow_wmf.emf import Metafile, Recorder
from pillow_wmf.emf.player import Playback
from pillow_wmf.gdi import InvalidOperation
from pillow_wmf.objects import RegionGeometry
from pillow_wmf.raster import RasterContext

SCRIPT = runpy.run_path(str(Path(__file__).parents[3] / "scripts/current_position_cases.py"))
CASES, SHAPED, bracketed = (SCRIPT[name] for name in ("CASES", "SHAPED", "bracketed"))
NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("position_calls.json.gz").read_bytes()))
SIZES = ((128, 128), (90, 77))
FRAME = (0, 0, 3388, 3383)  # 128 pixels of the display Windows had.

FIELDS = (
    "position",
    "drawn",
    "path",
    "recording position",
    "records",
    "played",
    "played path 128",
    "played path 90",
)


class Drawing(RasterContext):
    """Keeps the path that is ended, which playback takes away again."""

    ended = None

    def _apply_end_path(self, *arguments):
        super()._apply_end_path(*arguments)
        self.ended = self._state.path


def perform(dc, calls):
    def advance(x, y, *advances):
        text_font(dc)
        dc.set_background_mode(1)
        dc.ext_text_out(x, y, " " * len(advances), advances=advances)

    def text(x, y):
        text_font(dc)
        dc.ext_text_out(x, y, "AB")

    def shaped(characters, face, height, x, y, options=0):
        text_font(dc, height, face)
        dc.ext_text_out(x, y, characters, options=options)

    special = {
        **{name: partial(shaped, *drawn) for name, drawn in SHAPED.items()},
        "pen": lambda width: dc.select_object(dc.create_pen(0, width, 0xFF)),
        "advance": advance,
        "text": text,
        "set_text_justification": lambda extra, count: dc.set_text_justification(count, extra),
        "fill_region": lambda *box: dc.fill_region(dc.create_region(RegionGeometry((box,))), dc.get_stock_object(4)),
        "poly_draw": lambda types, *points: dc.poly_draw(pairs(points), bytes(map(int, str(types)))),
    }
    for name in ("polygon", "polyline", "poly_bezier", "polyline_to", "poly_bezier_to"):
        special[name] = lambda *points, name=name: getattr(dc, name)(pairs(points))
    dc.set_map_mode(1)
    for name, arguments in calls:
        with suppress(InvalidOperation):  # Such a call fails on Windows too, and the case goes on.
            (special.get(name) or getattr(dc, name))(*arguments)
    return dc


def checksum(dc):
    return zlib.crc32(rows(dc.image).encode())


def points(path, *, text):
    """A path as GetPath gives it: the type of each point, and where it is.

    There the contours of ``text`` end in a line to their first point, and other closed figures don't.
    """
    result = []
    for commands, closed in path or ():
        figure = [[6, *commands[0][0]]]
        for command in commands:
            figure += [[2 if len(command) == 2 else 4, *point] for point in command[1:]]
        if closed:
            if len(commands) > 1 and len(commands[-1]) == 2 and commands[-1][1] == commands[0][0]:
                figure.pop()
            elif text:
                figure.append([2, *figure[0][1:]])
            figure[-1][0] |= 1
        result += figure
    return result


@pytest.fixture(scope="module")
def results():
    """Our side of every case. Windows ran them in one process, which keeps the fonts it has realized."""
    fonts = set(), set()

    def new(context):
        dc = context(fonts=FONTS) if context is Recorder else context(128, 128, fonts=FONTS)
        dc._state.realized_fonts = fonts[context is Recorder]
        return dc

    result = {}
    for case, native in NATIVE.items():
        calls = list(parse(case))
        text = calls[-1][0] == "text" or calls[-1][0] in SHAPED
        drawing, recorder = perform(new(Drawing), calls), perform(new(Recorder), calls)
        ours = {"position": list(drawing._state.position), "drawn": checksum(drawing)}
        ours["path"] = points(perform(new(Drawing), bracketed(calls))._state.path, text=text)
        ours |= {"recording position": list(recorder._state.position), "records": recorder.to_bytes(frame=FRAME).hex()}
        played = new(Drawing)
        play(Metafile.from_bytes(bytes.fromhex(native["records"])), played, rect=(0, 0, 128, 128))
        ours["played"] = checksum(played)
        records = Metafile.from_bytes(perform(new(Recorder), bracketed(calls)).to_bytes(frame=FRAME))
        layout = 0  # Windows played one handle twice, and its hidden page has the layout of the first time still.
        for width, height in SIZES:
            dc = new(Drawing)
            playback = Playback(records, dc, rect=(0, 0, width, height))
            playback.transform.page.set_layout(layout)
            playback.run()
            layout = playback.transform.page.layout
            ours[f"played path {width}"] = points(dc.ended, text=text)
        result[case] = ours
    return result


def test_the_cases_are_those_windows_ran():
    assert list(NATIVE) == CASES


@pytest.mark.parametrize("field", FIELDS)
def test_the_position_is_where_windows_has_it(results, field):
    different = set()
    for number, case in enumerate(CASES):
        native, ours = NATIVE[case][field], results[case][field]
        if field == "records":
            native, ours = defined_bytes(bytes.fromhex(native)), bytes.fromhex(ours)
        if native is not None and ours != native:
            different.add(number)
    assert not different
