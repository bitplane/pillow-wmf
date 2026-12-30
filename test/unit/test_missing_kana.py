"""Kana with a mark that a font lacks, and letters that a bitmap or vector font has as its default, as Windows drew them.

Control characters that a bitmap or vector font lacks are here, too, and Hangul, which Windows lays out with a shaper
of its own also in a font that has all of it. Left out are texts that Windows drew in part with fonts of its own, and
those turned by 30 degrees that are a pixel off.
"""

import gzip
import json
import unicodedata
from itertools import groupby
from pathlib import Path
from re import findall

import missing_control_cases
import missing_hangul_cases
import missing_kana_cases as cases
import outline_control_cases
import pytest
from missing_accent_cases import SIDE, parts
from PIL import Image

from pillow_wmf import Font, FontCollection, FontFace, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.complex_text import ENGINES
from pillow_wmf.constants import OPAQUE
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.system_fonts import SystemFontCollection

NATIVE, CONTROLS, HANGUL, OUTLINES = (
    json.loads(gzip.decompress((Path(__file__).parent / f"missing_{name}.json.gz").read_bytes()))
    for name in ("kana", "controls", "hangul", "outline_controls")
)
LEVELS = {"#": b"\0", ".": b"\x80", " ": b"\xff"}
CENTER = SIDE // 2
# Some characters of each script that Windows has a shaper for.
LETTERS = {
    script: [one for one in map(chr, range(0x20000)) if unicodedata.name(one, "").startswith(f"{script} ")][:40]
    for script in ENGINES
}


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


@pytest.fixture(scope="module")
def outline_fonts():
    return FontCollection(map(FontFace, outline_control_cases.fonts().values()))


@pytest.fixture(scope="module")
def hangul_fonts():
    asked = missing_hangul_cases
    own = [*asked.fonts().values(), *asked.stand_ins().values(), *asked.beside("marks").values()]
    return FontCollection(map(FontFace, own))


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


def _laid_out(asked, fonts, family, vertical, turn, name, alignment):
    """The advances and the picture of a text."""
    text, widths, *spacing = asked.TEXTS[name]
    context = _context(fonts, family, vertical, turn, asked=asked)
    context.set_text_alignment(alignment)
    if spacing:
        context.set_text_justification(*spacing[0])
        context.set_text_character_extra(*spacing[1:] or (0,))
    at = 0 if asked.TURNS[turn][1] else CENTER
    given = {"advances": widths} if widths else {}
    measured = context.measure_text({"x": at, "y": at, "text": UnicodeText(text), "options": 0, **given})[1]
    context.ext_text_out(at, at, UnicodeText(text), options=0, **given)
    return [*measured], context.image.convert("L").tobytes()


def _differing(asked, fonts, native):
    """The texts whose advances or picture are not those of Windows."""
    wrong = []
    for _, family, vertical, turn, name, alignment, bounds, rest, advances in native:
        measured, picture = _laid_out(asked, fonts, family, vertical, turn, name, alignment)
        if measured != advances or not _agrees(picture, bounds, rest):
            wrong.append((name, alignment))
    return wrong


@pytest.mark.parametrize(
    ("stand_in", "native"),
    [
        pytest.param(key[0], [*rows], id=" ".join((key[0], key[1], key[3])))
        for key, rows in groupby(CONTROLS, lambda row: row[:4])
    ],
)
def test_control_characters_that_a_bitmap_or_vector_font_lacks(stand_in, native, control_fonts):
    assert not _differing(missing_control_cases, control_fonts[stand_in], native)


@pytest.mark.parametrize(
    "native",
    [pytest.param([*rows], id=" ".join(key)) for key, rows in groupby(OUTLINES, lambda row: row[:2])],
)
def test_control_characters_that_an_outline_font_lacks(native, outline_fonts):
    """They leave the gaps of Windows' own fonts to a pixel, as those are not here, and all letters stand after them."""
    near = lambda ours, theirs, most: all(abs(a - b) <= most for a, b in zip(ours, theirs, strict=True))  # noqa: E731
    wrong = []
    for family, turn, name, alignment, advances, letters in native:
        measured, picture = _laid_out(outline_control_cases, outline_fonts, family, False, turn, name, alignment)
        found = [bounds[:4] for bounds in parts(picture)[0]]
        stand = len(found) == len(letters) and all(near(*two, 3) for two in zip(found, letters, strict=True))
        if not (near(measured, advances, 1) and stand):
            wrong.append((name, alignment))
    assert not wrong


@pytest.mark.parametrize(
    "native",
    [
        pytest.param([*rows], id="@" * key[2] + f"{key[1]} {key[3]}")
        for key, rows in groupby(HANGUL, lambda row: row[:4])
    ],
)
def test_hangul_is_laid_out_by_its_shaper(native, hangul_fonts):
    assert not _differing(missing_hangul_cases, hangul_fonts, native)


@pytest.mark.parametrize("text", ["\uac00B", "\uac00\u0301B", "\u1112\u119e\u11abB"])
def test_another_font_draws_hangul_where_that_of_windows_is_not_there(text, tmp_path):
    asked = missing_hangul_cases
    family = f"{asked.NAME} Bare Level"
    own, other = asked.fonts()[family], asked.beside("marks")[asked.HANGUL]
    windows, others = (name.encode("utf-16-be") for name in ("Malgun", "Others"))
    pictures = []
    for number, data in enumerate((own, other.replace(windows, others))):
        (tmp_path / f"{number}.ttf").write_bytes(data)
        fonts = SystemFontCollection(paths=[*tmp_path.iterdir()])
        context = _context(fonts, family, asked=asked)
        context.ext_text_out(20, 20, UnicodeText(text), options=0)
        pictures.append(context.image.tobytes())
    assert pictures[0] != pictures[1]
    assert "Others Gothic" in {one.selected for one in fonts.substitutions}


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


@pytest.mark.parametrize("family", [*missing_control_cases.BITMAPS, *missing_control_cases.VECTORS])
def test_a_font_without_layout_tables_draws_letters_of_every_script(control_fonts, family):
    for letters in LETTERS.values():
        context = RasterContext(64, 64, fonts=control_fonts["signs"])
        context.select_object(context.create_font(Font(face_name=family.encode(), height=14)))
        for text in (f"{letters[0]} ", "".join(letters)):
            context.ext_text_out(16, 24, UnicodeText(text), 0, None)
