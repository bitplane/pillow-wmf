"""An accent that a font lacks comes from another font together with its letter, as Windows drew it with these fonts."""

import gzip
import json
from itertools import groupby
from pathlib import Path
from re import findall

import missing_accent_cases as cases
import pytest
from PIL import Image

from pillow_wmf import Font, FontCollection, FontFace, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.constants import OPAQUE
from pillow_wmf.objects import UnicodeText

NATIVE = json.loads(gzip.decompress((Path(__file__).parent / "missing_accents.json.gz").read_bytes()))
LEVELS = {"#": b"\0", ".": b"\x80", " ": b"\xff"}
SIDE, CENTER = 320, 160


@pytest.fixture(scope="module")
def fonts(tmp_path_factory):
    faces = [FontFace(cases.stand_ins()["wide"])]
    for name, data in cases.fonts().items():
        if name in (cases.BITMAP, cases.VECTOR):
            path = tmp_path_factory.mktemp("fonts") / f"{name}.fon"
            path.write_bytes(data)
            faces += BitmapFontFace.from_path(path)
        else:
            faces.append(FontFace(data))
    return FontCollection(faces)


def _draw(fonts, family, vertical, turn, name, alignment):
    mode, world, angle = cases.TURNS[turn]
    text, widths = cases.TEXTS[name]
    context = RasterContext(SIDE, SIDE, fonts=fonts)
    context.set_graphics_mode(mode)
    if world:
        context.set_graphics_mode(2)
        context.set_world_transform(*world, CENTER, CENTER)
    context.set_text_alignment(alignment)
    context.set_background_mode(OPAQUE)
    context.set_background_color(0x808080)
    font = Font(
        face_name=("@" * vertical + family).encode(),
        height=14 if family == cases.BITMAP else -40,
        weight=400,
        quality=3,
        charset=128 if vertical else 0,
        escapement=angle,
        orientation=angle,
    )
    context.select_object(context.create_font(font))
    at = 0 if world else CENTER
    context.ext_text_out(at, at, UnicodeText(text), options=0, **({"advances": widths} if widths else {}))
    return context.image.convert("L")


@pytest.mark.parametrize(
    "native", [pytest.param([*rows], id=" ".join(key)) for key, rows in groupby(NATIVE, lambda row: [row[0], row[2]])]
)
def test_an_accent_that_the_font_lacks_comes_from_another_with_its_letter(native, fonts):
    wrong = []
    for *case, box, runs in native:
        expected = Image.new("L", (SIDE, SIDE), 255)
        pixels = b"".join(LEVELS[level] * int(count) for level, count in findall(r"(.)(\d+)", runs))
        expected.paste(Image.frombytes("L", (box[2] - box[0], box[3] - box[1]), pixels), box[:2])
        if _draw(fonts, *case).tobytes() != expected.tobytes():
            wrong.append(case)
    assert not wrong


@pytest.mark.parametrize(
    ("name", "native"),
    [("inside", [22, 10, 10, 22]), ("two", [22, 12, 12, 12, 22]), ("twice", [25, 10, 10, 22, 14, 14, 22])],
)
def test_the_letter_and_its_accents_share_their_advance(name, native, fonts):
    context = RasterContext(SIDE, SIDE, fonts=fonts)
    font = Font(face_name=f"{cases.NAME} Bare".encode(), height=-40, weight=400, quality=3)
    context.select_object(context.create_font(font))
    extents = context.measure_text({"x": 0, "y": 0, "text": UnicodeText(cases.TEXTS[name][0])})[1]
    assert list(extents) == native
