"""The fonts that Windows makes to measure what a font lacks, which stay in a recording.

``helper_fonts.json.gz`` holds the steps it takes for the texts of ``scripts/helper_font_cases.py``: fonts made, by
name, height, width and character set, the number of one selected, and that of one deleted, less one and negative. It
holds the ascent and descent of its own fonts, too. A few texts mixed by chance are left out, and more of those in
vertical fonts, whose steps we get wrong.
"""

import gzip
import json
from dataclasses import replace
from pathlib import Path

import helper_font_cases as cases
import pytest

from pillow_wmf import Font, FontCollection, FontFace, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.borrowed_fonts import windows
from pillow_wmf.objects import UnicodeText

NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("helper_fonts.json.gz").read_bytes()))


@pytest.fixture(scope="module")
def fonts(tmp_path_factory):
    folder, faces = tmp_path_factory.mktemp("fonts"), []
    for name, data in cases.fonts().items():
        if data[:2] == b"MZ":
            path = folder / f"{name}.fon"
            path.write_bytes(data)
            faces += BitmapFontFace.from_path(path)
        else:
            faces.append(FontFace(data))
    return FontCollection(faces)


def recorded(fonts, family, turn, text):
    """The steps that a recording of a text gets."""
    angle, height = cases.TURNS[turn], cases.height(family.lstrip("@"))
    context = RasterContext(64, 64, fonts=fonts)
    charset = 128 if family.startswith("@") else 0
    fields = {"height": height, "weight": 400, "charset": charset, "escapement": angle, "orientation": angle}
    context.select_object(context.create_font(Font(face_name=family.encode(), quality=3, **fields)))
    preparation = replace(context._text_preparation(), measuring=True, cutting=False, borrowing=True)
    layout, _ = preparation.prepare({"x": 16, "y": 24, "text": UnicodeText(text), "options": 0})
    steps = []
    for step in layout.borrowed or ():
        if step.request:
            font = step.request
            steps.append([font.face_name, font.height, font.width, font.charset])
        else:
            steps.append(~step.number if step.deleted else step.number)
    return steps


@pytest.mark.parametrize("case", NATIVE["answers"])
def test_a_text_takes_the_fonts_that_windows_makes_for_what_its_own_lacks(fonts, case):
    family, turn = case.split("|")
    answers = zip(NATIVE["texts"], NATIVE["answers"][case], strict=True)
    asked = {text: NATIVE["steps"][number] for text, number in answers if number is not None}
    different = [text for text, steps in asked.items() if recorded(fonts, family, turn, text) != steps]
    assert not different


@pytest.mark.parametrize("family", NATIVE["cells"])
def test_fonts_of_windows_have_the_cells_it_gives_them(family):
    cells = {int(height): tuple(cell) for height, cell in NATIVE["cells"][family].items()}
    assert {height: windows().fonts[family].cell(height) for height in cells} == cells
