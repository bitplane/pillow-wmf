"""Arabic calls drawn and recorded by Windows, from the probe's sequence in ``arabic_layout_cases.py``.

Each row of ``arabic_layout.json`` holds a call's fields where they differ
from the defaults of ``Case``, the current position it leaves, the run's
partial extents, its 128x128 surface (0 the page, 1 the opaque cell, 2 ink)
and the records it leaves in a metafile, the last two compressed. Some rows
end with the levels Uniscribe gives the characters, read left to right and
right to left, for sequences ``bidi`` does not resolve.
"""

import json
import runpy
import struct
import zlib
from base64 import b64decode
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, SystemFontCollection, bidi
from pillow_wmf.arabic_text import ARABIC, COMMON, NEUTRAL, NUMBER, ArabicRun, itemize
from pillow_wmf.emf import Recorder
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.raster import RasterContext

ROOT = Path(__file__).resolve().parents[2]
FONTS = FontCollection(FontFace.from_path(path) for path in sorted((ROOT / "test/fonts").glob("arabic*.ttf")))
CASES = runpy.run_path(str(ROOT / "scripts/arabic_layout_cases.py"))
Case, SIZE = CASES["Case"], CASES["SIZE"]
NATIVE = json.loads(Path(__file__).with_name("arabic_layout.json").read_text())
BACKGROUND = 0xFFCC99


def prepare(dc, case):
    if case.layout:
        dc.set_layout(case.layout)
    if case.page:
        window, viewport = case.page
        dc.set_map_mode(8)
        dc.set_window_extent(*window)
        dc.set_viewport_extent(*viewport)
    if case.world:
        dc.set_graphics_mode(2)
        dc.set_world_transform(*case.world)
    font = FontRequest(
        height=case.height,
        width=case.width,
        escapement=case.escapement,
        orientation=case.escapement,
        weight=case.weight,
        underline=case.underline,
        charset=1,
        quality=3,
        face_name=case.face,
    )
    dc.select_object(dc.create_font(font))
    dc.set_text_alignment(case.alignment)
    dc.set_background_mode(2 if case.opaque else 1)
    dc.set_background_color(BACKGROUND)
    extra, count = case.justification
    dc.set_text_justification(count, extra)
    dc.set_text_character_extra(case.extra)
    dc.move_to(case.x, case.y)


def draw(dc, case):
    prepare(dc, case)
    dc.ext_text_out(case.x, case.y, UnicodeText(case.text), options=case.options, advances=case.advances)


def surface(image):
    codes = {(255, 255, 255): 0, (0x99, 0xCC, 0xFF): 1}
    data = image.convert("RGB").tobytes()
    return bytes(codes.get(tuple(data[index : index + 3]), 2) for index in range(0, len(data), 3))


def current_position(dc):
    """What GetCurrentPositionEx gives: the pixel a run ends in, mapped back, or a logical point as it is."""
    position, continued = dc._state.position, dc._state.text_position
    if continued is not None and any(value != int(value) for value in position):
        return dc.mapping.device_logical_point(*(value >> 4 for value in continued[1]))
    return tuple(map(int, position))


def text_records(data):
    """The EMR_EXTTEXTOUTW payloads, without the bytes Windows leaves undefined after an odd string."""
    offset, found = 0, []
    while offset < len(data):
        kind, size = struct.unpack_from("<II", data, offset)
        if kind == 84:
            payload = bytearray(data[offset + 8 : offset + size])
            count, start = struct.unpack_from("<II", payload, 36)
            if count % 2:
                payload[start - 8 + 2 * count : start - 6 + 2 * count] = bytes(2)
            found.append(bytes(payload))
        offset += size
    return found


def label(row):
    fields = {key: value for key, value in row[0].items() if key != "text"}
    return "-".join([f"{ord(c):x}" for c in row[0]["text"]] + [f"{key}={value}" for key, value in fields.items()])


@pytest.mark.parametrize("row", NATIVE, ids=label)
def test_calls_match_windows(row, monkeypatch):
    fields, position, extents, pixels, records, *levels = row
    case = Case(**{key: tuple(value) if isinstance(value, list) else value for key, value in fields.items()})
    if levels:
        monkeypatch.setattr(bidi, "resolved_levels", lambda _, reading=True: levels[0][bool(reading)])
    measuring = RasterContext(SIZE, SIZE, fonts=FONTS)
    prepare(measuring, case)
    advances = measuring.measure_text({"x": 0, "y": 0, "text": UnicodeText(case.text)})[1]
    assert [sum(advances[: index + 1]) for index in range(len(advances))] == extents
    dc = RasterContext(SIZE, SIZE, fonts=FONTS)
    draw(dc, case)
    assert surface(dc.image) == zlib.decompress(b64decode(pixels))
    assert current_position(dc) == tuple(position)
    recorder = Recorder(fonts=FONTS)
    draw(recorder, case)
    assert text_records(recorder.to_bytes()) == [zlib.decompress(b64decode(record)) for record in records]


@pytest.mark.parametrize(
    ("text", "items"),
    [
        # Spaces and punctuation join the letters or digits before them, else those after.
        ("ب ب+", [(ARABIC, "ب ب+")]),
        (" +ب", [(ARABIC, " +ب")]),
        ("+ 1", [(NUMBER, "+ 1")]),
        ("+ ", [(NEUTRAL, "+ ")]),
        # Between two scripts they divide after the last space.
        ("א +ب", [("HEBREW", "א "), (ARABIC, "+ب")]),
        ("א + ب", [("HEBREW", "א + "), (ARABIC, "ب")]),
        ("A + Б", [("LATIN", "A + "), ("CYRILLIC", "Б")]),
        # Digits keep apart from those of another script, but count with Arabic-Indic ones before them.
        ("١2", [(NUMBER, "١2")]),
        ("2١", [(NUMBER, "2"), ("arabic-indic", "١")]),
        # A mark stays with its script; on another's letters the two are common text.
        ("بَ", [(ARABIC, "بَ")]),
        ("١َ", [("arabic-indic", "١َ")]),
        ("Aَ", [(COMMON, "Aَ")]),
        ("א1َ", [("HEBREW", "א"), (COMMON, "1َ")]),
        # An Arabic comma after digits at their level separates them.
        ("1،2", [(NUMBER, "1،2")]),
    ],
)
def test_items_divide_by_script(text, items):
    found = itemize(text, range(len(text)))
    assert [(script, "".join(text[index] for index in members)) for script, members in found] == items


@pytest.mark.parametrize(
    ("text", "glyphs", "advances"),
    [
        # A mark comes before the comma it sits on; a joiner blanks the character as far from the other end.
        ("،َ", ("َ", "،"), (0, 5)),
        ("،،َ", ("،", "َ", "،"), (5, 0, 5)),
        ("،‌", (" ", " "), (0, 0)),
        ("،‌ ", ("،", " ", " "), (5, 0, 6)),
    ],
)
def test_punctuation_read_left_to_right_is_shaped_reversed(text, glyphs, advances):
    dc = RasterContext(1, 1, fonts=FONTS)
    request = FontRequest(height=-20, charset=1, quality=3, face_name=CASES["FACE"])
    face = FONTS.resolve(request)
    run = ArabicRun(dc, request, face, "ب", False, (0, 0), 24, 0, ())
    item = run._shape_arabic(run.strike, text, list(range(len(text))), False)
    assert item.glyphs == [face.cmap[ord(character)] for character in glyphs]
    assert tuple(item.advances) == advances


@pytest.mark.parametrize(
    ("world", "height", "escapement", "advances", "width"),
    [
        # The whole advance vector rounds once, the partial extents glyph by glyph.
        ((2.5092592, 0.0, 1.1291666, 2.509891, 0.0, 0.0), -5, 0, [3, 1], 5),
        # Along an escapement apart from the glyphs the width is their ink's.
        ((0.9, 0.4, -0.4, 0.9, 0.0, 0.0), -13, 300, [6, 3], 6),
        ((1.0, 0.0, 0.45, 1.0, 0.0, 0.0), -12, 300, [5, 3], 6),
    ],
)
def test_an_item_gdi_measures_takes_the_whole_extent(world, height, escapement, advances, width):
    dc = RasterContext(1, 1, fonts=FONTS)
    dc.set_graphics_mode(2)
    dc.set_world_transform(*world)
    request = FontRequest(height=height, escapement=escapement, charset=1, quality=3, face_name=CASES["MARKS_FACE"])
    run = ArabicRun(dc, request, FONTS.resolve(request), "A ب", False, (0, 0), 24, 0, ())
    assert (run.items[0].advances, run.items[0].width) == (advances, width)


@pytest.mark.parametrize("text", ["بلا", "A ب ١٢", "ب،", "۱۲ب", "éب"])
@pytest.mark.parametrize("advances", [False, True])
def test_a_host_without_arabic_faces_draws_nominal_glyphs(text, advances):
    """A system collection never refuses for want of the face Uniscribe falls back to."""
    fonts = SystemFontCollection(paths=[ROOT / "test/fonts/layout.ttf"])
    dc = RasterContext(96, 48, fonts=fonts)
    dc.select_object(dc.create_font(FontRequest(height=-20, charset=178, face_name="Tahoma")))
    dc.ext_text_out(10, 10, UnicodeText(text), advances=(15,) * len(text) if advances else ())
    assert dc.image.convert("L").getextrema()[0] == 0
