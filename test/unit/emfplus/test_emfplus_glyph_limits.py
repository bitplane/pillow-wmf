"""How large letters may be before GDI+ draws them as paths."""

from math import cos, radians, sin
from pathlib import Path

import pytest

from pillow_wmf import FontFace
from pillow_wmf.emfplus.glyphs import Smoothing, realize
from pillow_wmf.emfplus.single import Matrix

FONTS = Path(__file__).resolve().parents[2] / "fonts"


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
@pytest.mark.parametrize(
    "name, smoothing, glyphs, paths",
    [
        ("across.ttf", Smoothing.GRAY, 90, 96),
        ("across.ttf", Smoothing.NONE, 362, 376),
        ("devanagari.ttf", Smoothing.GRAY, 126, 131),
        ("devanagari.ttf", Smoothing.NONE, 512, 525),
        ("vertical-large-box.otf", Smoothing.GRAY, 39, 43),
        ("vertical-large-box.otf", Smoothing.NONE, 160, 168),
        ("upright-cff.otf", Smoothing.GRAY, 151, 157),
        ("upright-cff.otf", Smoothing.NONE, 612, 622),
    ],
)
def test_oblique_letters_become_paths_by_the_slanted_bounds_of_the_outlines(name, smoothing, glyphs, paths, angle):
    """Windows drew text of both sizes so. The ascent and descent, slanted, give other limits."""
    face = FontFace.from_path(FONTS / name)
    across, down = round(cos(radians(angle))), round(sin(radians(angle)))
    for size, path in (glyphs, False), (paths, True):
        unit = size / face.units_per_em
        matrix = Matrix(across * unit, down * unit, -down * unit, across * unit)
        for fitted in (False, True):
            realized = realize(face, size, matrix, smoothing, fitted, bold=False, italic=True)
            assert (realized.source is None) == path
