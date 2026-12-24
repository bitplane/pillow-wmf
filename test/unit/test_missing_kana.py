"""Kana with a mark that a font lacks, and letters that a bitmap or vector font has as its default, as Windows drew them.

Control characters that a bitmap or vector font lacks are here, too. Left out are texts that Windows drew in part with
fonts of its own, those turned by 30 degrees that are a pixel off, and soft hyphens from right to left or in turned
vector text.
"""

import gzip
import json
from itertools import groupby
from pathlib import Path
from re import findall

import missing_control_cases
import missing_kana_cases as cases
import pytest
from missing_accent_cases import SIDE, parts
from PIL import Image

from pillow_wmf import Font, FontCollection, FontFace, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.constants import OPAQUE
from pillow_wmf.objects import FontRequest, UnicodeText

NATIVE, CONTROLS = (
    json.loads(gzip.decompress((Path(__file__).parent / f"missing_{name}.json.gz").read_bytes()))
    for name in ("kana", "controls")
)
LEVELS = {"#": b"\0", ".": b"\x80", " ": b"\xff"}
CENTER = SIDE // 2


def _faces(asked, folder):
    faces = []
    for name, data in asked.fonts().items():
        if data[:2] == b"MZ":
            path = folder / f"{name}.fon"
            path.write_bytes(data)
            faces += BitmapFontFace.from_path(path)
        else:
            faces.append(FontFace(data))
    return faces


def _collections(asked, own, folder):
    """The fonts with each stand-in: the one that has a font linked to it, and the one of the name ``own``."""
    faces = _faces(asked, folder)
    stand_ins = {name: FontFace(asked.stand_ins()[name]) for name in ("linked", own)}
    link = {asked.WINDOWS: [f"{asked.NAME} Link"]}
    return {
        "linked": FontCollection([*faces, stand_ins["linked"], FontFace(asked.linked())], fallbacks=link),
        own: FontCollection([*faces, stand_ins[own]]),
    }


@pytest.fixture(scope="module")
def fonts(tmp_path_factory):
    return _collections(cases, "ready", tmp_path_factory.mktemp("fonts"))


@pytest.fixture(scope="module")
def control_fonts(tmp_path_factory):
    return _collections(missing_control_cases, "signs", tmp_path_factory.mktemp("fonts"))


def _context(fonts, family, vertical=False, turn="level", asked=cases):
    mode, world, angle, *orientation = asked.TURNS[turn]
    context = RasterContext(SIDE, SIDE, fonts=fonts)
    context.set_graphics_mode(mode)
    if world:
        context.set_graphics_mode(2)
        context.set_world_transform(*world, CENTER, CENTER)
    context.set_background_mode(OPAQUE)
    context.set_background_color(0x808080)
    font = Font(
        face_name=("@" * vertical + family).encode(),
        height=asked.height(family),
        weight=400,
        quality=3,
        charset=128 if vertical else 0,
        escapement=angle,
        orientation=orientation[0] if orientation else angle,
    )
    context.select_object(context.create_font(font))
    return context


def _draw(fonts, family, vertical, turn, name, alignment):
    context = _context(fonts, family, vertical, turn)
    context.set_text_alignment(alignment)
    text, widths = cases.TEXTS[name]
    at = 0 if cases.TURNS[turn][1] else CENTER
    context.ext_text_out(at, at, UnicodeText(text), options=0, **({"advances": widths} if widths else {}))
    return context.image.convert("L").tobytes()


def _agrees(data, bounds, native):
    """Whether a picture is Windows' where that was kept, or else has each piece of its ink and its paper there."""
    if not isinstance(native, str):
        found, paper = parts(data)
        return [*map(list, found)] == bounds and list(paper) == native
    expected = Image.new("L", (SIDE, SIDE), 255)
    pixels = b"".join(LEVELS[level] * int(count) for level, count in findall(r"(.)(\d+)", native))
    left, top, right, bottom = bounds
    expected.paste(Image.frombytes("L", (right - left, bottom - top), pixels), (left, top))
    return data == expected.tobytes()


@pytest.mark.parametrize(
    ("stand_in", "native"),
    [
        pytest.param(key[0], [*rows], id=" ".join((key[0], "@" * key[2] + key[1], key[3])))
        for key, rows in groupby(NATIVE, lambda row: row[:4])
    ],
)
def test_the_letters_of_another_font_stand_where_windows_puts_them(stand_in, native, fonts):
    wrong = [case for _, *case, bounds, rest in native if not _agrees(_draw(fonts[stand_in], *case), bounds, rest)]
    assert not wrong


@pytest.mark.parametrize(
    ("stand_in", "family", "turn", "native"),
    [
        pytest.param(key[0], key[1], key[3], [*rows], id=" ".join((key[0], key[1], key[3])))
        for key, rows in groupby(CONTROLS, lambda row: row[:4])
    ],
)
def test_control_characters_that_a_bitmap_or_vector_font_lacks(stand_in, family, turn, native, control_fonts):
    asked, wrong = missing_control_cases, []
    for *_, name, alignment, bounds, rest, advances in native:
        text, widths, *breaks = asked.TEXTS[name]
        context = _context(control_fonts[stand_in], family, turn=turn, asked=asked)
        context.set_text_alignment(alignment)
        if breaks:
            context.set_text_justification(*breaks[0])
        at = 0 if asked.TURNS[turn][1] else CENTER
        given = {"advances": widths} if widths else {}
        measured = context.measure_text({"x": at, "y": at, "text": UnicodeText(text), "options": 0, **given})[1]
        context.ext_text_out(at, at, UnicodeText(text), options=0, **given)
        if [*measured] != advances or not _agrees(context.image.convert("L").tobytes(), bounds, rest):
            wrong.append((name, alignment))
    assert not wrong


@pytest.mark.parametrize("name", ["beside", "marked"])
def test_a_bitmap_font_without_a_space_opens_with_nothing(name, fonts):
    # The pieces of ink before the last letter, which came from one of Windows' own fonts.
    native = {
        "beside": [160, 162, 167, 170, 172, 178, 183, 189, 191, 196],
        "marked": [160, 162, 167, 170, 172, 178, 182, 184, 189],
    }[name]
    found, _ = parts(_draw(fonts["linked"], f"{cases.NAME} Bitmap Late", False, "level", name, 24))
    assert [left for left, *_ in sorted(found)][: len(native)] == native


@pytest.mark.parametrize(
    ("stand_in", "family", "text", "native"),
    [
        ("ready", "Bare", "\u304b\u0301B", [32, 18, 22]),
        ("ready", "Bare", "\u4e00\u0301B", [33, 18, 22]),
        ("linked", "Bare", "\u304b\u3099B", [16, 16, 22]),
        ("linked", "Bitmap A", "BA\u200eCD", [10, 8, 0, 11, 12]),
        ("linked", "Bitmap Space", "BA\u200eCD", [10, 12, 0, 11, 12]),
    ],
)
def test_the_advances_are_those_of_the_font_that_draws_each_letter(stand_in, family, text, native, fonts):
    context = _context(fonts[stand_in], f"{cases.NAME} {family}")
    assert [*context.measure_text({"x": 0, "y": 0, "text": UnicodeText(text)})[1]] == native


@pytest.mark.parametrize(("page", "turn"), [("level", 0), ("level", 900), ("level", 1800), ("down", 0)])
def test_justification_widens_the_space_of_turned_text(fonts, page, turn):
    context = _context(fonts["linked"], f"{cases.NAME} Bare", turn=page)
    request = FontRequest(height=-40, escapement=turn, orientation=turn, face_name=f"{cases.NAME} Bare")
    context.select_object(context.create_font(request))
    widths = []
    for justification in (0, 0), (1, 5):
        context.set_text_justification(*justification)
        widths.append(context.measure_text({"x": 99, "y": 99, "text": UnicodeText("\u304b\u3099B B"), "options": 0})[1])
    assert [after - before for before, after in zip(*widths, strict=True)] == [0, 0, 0, 5, 0]
