"""Large bold letters of PostScript fonts, turned and slanted, as Windows draws them in ``emfplus-string-turned-bold``."""

from math import cos, radians, sin
from pathlib import Path

import pytest
from test_emfplus_strings import ink
from test_emfplus_text import CHARACTERS, draw, sheet, string

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.emfplus.constants import TextRenderingHint
from pillow_wmf.emfplus.objects import Font

BIT, CLEAR = TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT, TextRenderingHint.CLEAR_TYPE_GRID_FIT
BOLD, ITALIC = 1, 2


@pytest.fixture(scope="module")
def fonts():
    path = Path(__file__).resolve().parents[2] / "fonts/cff.otf"
    return FontCollection([FontFace.from_path(path)])


def turn(degrees):
    angle = radians(degrees)
    return cos(angle), sin(angle), -sin(angle), cos(angle), 0.0, 0.0


def letter(fonts, style, size=55, hint=BIT, matrix=None):
    writer = sheet(hint=hint)
    font = writer.define(0, Font(float(size), 0, style, "Pillow WMF CFF"))
    writer.add(string("B", (64, 64), font, options=CHARACTERS, matrix=matrix))
    return draw(writer, fonts, 128)[0]


def grown(fonts, *, style=0, **options):
    """How far each edge moves outwards in bold, from the left one clockwise."""
    plain, bold = (ink(letter(fonts, style | more, **options)) for more in (0, BOLD))
    return tuple((after - before) * way for before, after, way in zip(plain, bold, (-1, -1, 1, 1), strict=True))


@pytest.mark.parametrize("degrees", (90, 180, 270))
@pytest.mark.parametrize("style", (0, ITALIC))
def test_small_letters_are_repeated_to_the_right_of_the_picture(fonts, degrees, style):
    assert grown(fonts, size=30, style=style, matrix=turn(degrees)) == (0, 0, 1, 0)


@pytest.mark.parametrize("degrees, edges", [(90, (0, 1, 3, 1)), (180, (1, 1, 2, 1)), (270, (1, 2, 2, 0))])
def test_large_letters_grow_to_the_right_of_the_picture_and_up(fonts, degrees, edges):
    assert grown(fonts, matrix=turn(degrees)) == edges


@pytest.mark.parametrize("degrees, edges", [(90, (0, 0, 1, 0)), (270, (0, 0, 0, 0))])
def test_sideways_cleartype_letters_keep_their_height(fonts, degrees, edges):
    assert grown(fonts, hint=CLEAR, matrix=turn(degrees)) == edges


@pytest.mark.parametrize("matrix", ((-1.0, 0.0, 0.0, 1.0, 0.0, 0.0), (1.0, 0.0, 0.0, -1.0, 0.0, 0.0)))
def test_mirrored_letters_grow_too(fonts, matrix):
    edges = grown(fonts, matrix=matrix)
    assert min(edges) >= 0 and edges[1] and edges[2]
