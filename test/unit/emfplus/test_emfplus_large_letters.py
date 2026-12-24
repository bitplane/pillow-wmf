"""Large PostScript letters, gray and unsmoothed, by the ink of Windows' pictures: its box and the sum of its channels."""

from math import cos, radians, sin
from pathlib import Path

import pytest
from PIL import ImageChops, ImageStat
from test_emfplus_text import CHARACTERS, draw, sheet, string

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.emfplus.constants import TextRenderingHint
from pillow_wmf.emfplus.objects import Font

ITALIC = 2
STEMS, UPRIGHT = "Pillow WMF CFF Stems", "Pillow WMF Upright CFF"
GRAY, PLAIN = TextRenderingHint.ANTIALIAS, TextRenderingHint.SINGLE_BIT_PER_PIXEL
FITTED = TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT


@pytest.fixture(scope="module")
def fonts():
    folder = Path(__file__).resolve().parents[2] / "fonts"
    return FontCollection([FontFace.from_path(folder / name) for name in ("cff-stems.otf", "upright-cff.otf")])


@pytest.mark.parametrize(
    "family, text, style, hint, size, angle, box, darkness",
    [
        # Level letters are as smaller ones up to 400 samples an em.
        (STEMS, "E", 0, GRAY, 100, 0, (215, 231, 266, 292), 385191),
        (STEMS, "E", 0, GRAY, 100, 90, (221, 215, 282, 266), 385761),
        (STEMS, "E", 0, GRAY, 101, 0, (214, 231, 266, 292), 429525),
        (STEMS, "E", 0, PLAIN, 400, 0, (92, 156, 292, 396), 6426000),
        (STEMS, "E", 0, FITTED, 400, 0, (92, 156, 292, 396), 6426000),
        (STEMS, "E", 0, PLAIN, 401, 0, (92, 156, 293, 397), 7068600),
        # Without a fit to the grid nothing rounds the outline.
        (STEMS, "A", 0, PLAIN, 398, 0, (97, 117, 296, 396), 24205365),
        # A slant counts to the size.
        (STEMS, "E", ITALIC, GRAY, 60, 0, (231, 241, 274, 278), 136245),
        (STEMS, "E", ITALIC, GRAY, 98, 0, (216, 231, 286, 291), 410220),
        (STEMS, "E", ITALIC, PLAIN, 398, 0, (92, 157, 374, 396), 6982920),
        (STEMS, "E", ITALIC, GRAY, 113, 90, (216, 210, 285, 290), 550833),
        # Its top is at 420 samples, and with the matrix rounded to 16.16 a little above.
        (UPRIGHT, "B", ITALIC, GRAY, 150, 0, (197, 203, 294, 309), 4848519),
        (UPRIGHT, "B", ITALIC, PLAIN, 592, 0, (25, 49, 404, 464), 75602655),
    ],
)
def test_large_letters_paint_what_they_touch(fonts, family, text, style, hint, size, angle, box, darkness):
    c, s = round(cos(radians(angle))), round(sin(radians(angle)))
    at = 256.3 - (0.45 * c + 0.35 * s) * size, 256.4 - (0.45 * s - 0.35 * c) * size
    writer = sheet(hint=hint)
    font = writer.define(0, Font(float(size), 0, style, family))
    matrix = tuple(map(float, (c, s, -s, c, 0, 0)))
    writer.add(string(text, at, font, options=CHARACTERS, matrix=matrix))
    negative = ImageChops.invert(draw(writer, fonts, 512)[0].convert("RGB"))
    assert (negative.getbbox(), sum(ImageStat.Stat(negative).sum)) == (box, darkness)
