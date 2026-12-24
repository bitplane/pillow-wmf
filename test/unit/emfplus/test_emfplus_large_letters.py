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
CURVES, CROSSED = "Pillow WMF Turned Curves CFF", "Pillow WMF Direction CFF"
GRAY, PLAIN = TextRenderingHint.ANTIALIAS, TextRenderingHint.SINGLE_BIT_PER_PIXEL
FITTED = TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT
SMOOTH, CLEAR = TextRenderingHint.ANTIALIAS_GRID_FIT, TextRenderingHint.CLEAR_TYPE_GRID_FIT


@pytest.fixture(scope="module")
def fonts():
    folder = Path(__file__).resolve().parents[2] / "fonts"
    names = "cff-stems.otf", "upright-cff.otf", "direction-curves.otf", "direction.otf"
    return FontCollection([FontFace.from_path(folder / name) for name in names])


def ink(fonts, family, text, style, hint, size, angle=0, middle=(0.45, 0.35)):
    """The box of a letter's ink in the middle of a picture and the sum of its channels."""
    c, s = round(cos(radians(angle))), round(sin(radians(angle)))
    x, y = middle
    at = 256.3 - (x * c + y * s) * size, 256.4 - (x * s - y * c) * size
    writer = sheet(hint=hint)
    font = writer.define(0, Font(float(size), 0, style, family))
    matrix = tuple(map(float, (c, s, -s, c, 0, 0)))
    writer.add(string(text, at, font, options=CHARACTERS, matrix=matrix))
    negative = ImageChops.invert(draw(writer, fonts, 512)[0].convert("RGB"))
    return negative.getbbox(), sum(ImageStat.Stat(negative).sum)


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
        # Edges on the centres of samples.
        (STEMS, "A", 0, PLAIN, 250, 0, (157, 169, 282, 344), 9562500),
        (STEMS, "A", 0, PLAIN, 250, 90, (169, 156, 344, 281), 9562500),
        # Round strokes, by lines.
        (STEMS, "C", 0, GRAY, 113, 0, (207, 224, 276, 293), 2393724),
        (STEMS, "C", ITALIC, PLAIN, 401, 0, (122, 144, 377, 385), 30375090),
        (STEMS, "C", ITALIC, GRAY, 137, 90, (212, 210, 295, 298), 3523182),
        # Two shapes that run the same way leave a hole where they overlap, up to 400 samples.
        (CURVES, "B", 0, GRAY, 100, 0, (213, 271, 234, 292), 188982),
        (CURVES, "B", 0, GRAY, 100, 90, (221, 213, 242, 234), 188976),
        (CURVES, "B", 0, PLAIN, 400, 90, (116, 84, 196, 164), 3102075),
    ],
)
def test_large_letters(fonts, family, text, style, hint, size, angle, box, darkness):
    assert ink(fonts, family, text, style, hint, size, angle) == (box, darkness)


@pytest.mark.parametrize(
    "family, text, hint, size, box, darkness",
    [
        # Crossing bars, one block that begins within another, and one of each that runs the other way.
        (CROSSED, "n", CLEAR, 60, (250, 250, 264, 262), 44971),
        (CROSSED, "q", FITTED, 250, (231, 231, 286, 281), 1306620),
        (CROSSED, "s", FITTED, 250, (231, 231, 286, 281), 1306620),
        (CURVES, "p", SMOOTH, 60, (250, 250, 261, 263), 72975),
        (CURVES, "v", CLEAR, 24, (253, 254, 260, 259), 11737),
        (CURVES, "q", FITTED, 250, (231, 231, 276, 281), 1377000),
        (CROSSED, "q", FITTED, 500, (206, 206, 316, 306), 5908095),
    ],
)
def test_overlapping_parts_leave_holes_up_to_400_samples(fonts, family, text, hint, size, box, darkness):
    assert ink(fonts, family, text, 0, hint, size, middle=(0.12, 0.1)) == (box, darkness)
