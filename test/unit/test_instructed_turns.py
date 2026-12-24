"""Instructions of turned text, in fonts whose letters show what they move (``scripts/moves_font.py``)."""

from io import BytesIO
from math import cos, dist, radians, sin
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont
from PIL import Image, ImageOps

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[2] / "test/fonts"
UNSMOOTHED, GRAY, CLEARTYPE, NATURAL = 3, 4, 5, 6
ACROSS, UP = cos(radians(30)), sin(radians(30))
TURNED = ACROSS, -UP, -UP, -ACROSS


def drawn(face, quality, turn=0, *, text=b"MS", height=-16, **request) -> Image.Image:
    """The ink of a text, turned back upright."""
    dc = RasterContext(120, 120, fonts=FontCollection([face]))
    request = {"face_name": face.family.encode(), **request}
    request = Font(height=height, escapement=turn, orientation=turn, quality=quality, **request)
    dc.select_object(dc.create_font(request))
    dc.set_text_alignment(24)
    dc.text_out(60, 60, text)
    ink = ImageOps.invert(dc.image.convert("RGB")).rotate(-turn / 10)
    return ink.crop(ink.getbbox())


def boxes(name, letter, quality, *matrix, **style):
    """The sides and tops of a letter's boxes in the pixels that the instructions see, 16 to the em."""
    face = FontFace.from_path(FONTS / name)
    font = face.through(tuple(value / 64 for value in matrix), quality=quality, **style)
    _, contours, _ = font._device_contours(face.cmap[ord(letter)])
    # Off the axes they see fewer pixels: those of the larger component of each axis.
    scale = max(abs(matrix[1]), abs(matrix[3])) / dist((0, 0), matrix[1::2]) / 64
    return [dist(below, above) * scale for (below, _), (above, _), *_ in contours]


# What Windows answered for the same text on a sheet; the bars of ``scripts/moves_font.py`` say it.
@pytest.mark.parametrize(
    ("name", "quality", "matrix", "answers"),
    [
        ("moves", UNSMOOTHED, (0, -1, -1, 0), (0, 0, 0, 0, 0, 2, 2)),
        ("moves", UNSMOOTHED, (-1, 0, 0, 1), (0, 0, 0, 0, 0, 2, 2)),
        ("moves", GRAY, (0, -1, -1, 0), (0, 1, 0, 0, 0, 2, 2)),
        ("moves", GRAY, (0, 1, 1, 0), (0, 1, 0, 0, 0, 2, 2)),
        # Only along the rows does ClearType have compatible widths, whichever way it runs.
        ("moves", CLEARTYPE, (0, -1, -1, 0), (0, 2, 0, 2, 0, 2, 2)),
        ("moves", CLEARTYPE, (-1, 0, 0, 1), (0, 2, 1, 2, 0, 2, 2)),
        ("moves", CLEARTYPE, (-1, 0, 0, -1), (0, 2, 1, 2, 0, 2, 2)),
        ("moves", CLEARTYPE, (1, 0, 0, 1), (0, 2, 1, 2, 0, 2, 2)),
        ("moves", NATURAL, (-1, 0, 0, 1), (0, 2, 0, 2, 0, 2, 2)),
        ("moves-native", CLEARTYPE, (0, -1, -1, 0), (0, 2, 0, 2, 0, 2, 2)),
        # One row of samples lies up the glyphs that a quarter turns.
        ("moves-east", CLEARTYPE, (-1, 0, 0, 1), (0, 2, 1, 0, 0, 2, 2)),
        ("moves-east", CLEARTYPE, (0, -1, -1, 0), (0, 2, 2, 0, 0, 2, 2)),
        # Off the axes glyphs are rotated, and stretched if they lean there; those that only lean are stretched.
        ("moves", UNSMOOTHED, TURNED, (1, 0, 0, 0, 0, 1.75, 1.75)),
        ("moves", GRAY, TURNED, (1, 1, 0, 0, 0, 1.75, 1.75)),
        ("moves", CLEARTYPE, TURNED, (1, 2, 0, 2, 0, 1.75, 1.75)),
        ("moves-east", CLEARTYPE, TURNED, (1, 2, 0, 0, 0, 1.75, 1.75)),
        ("moves", CLEARTYPE, (1, 0.5, 0, -1), (2, 2, 1, 2, 0, 2, 2)),
        ("moves", UNSMOOTHED, (0, -1.2, -1, 0), (2, 0, 0, 0, 0, 2, 2.375)),
    ],
)
def test_turned_text_tells_the_instructions_what_windows_does(name, quality, matrix, answers):
    heights = boxes(f"{name}.ttf", "S", quality, *matrix)
    # The fifth is never raised.
    assert [height - heights[4] for height in heights] == pytest.approx(answers, abs=0.02)


# Simulated italic counts as stretched off the axes only.
@pytest.mark.parametrize(("matrix", "ratio"), [((0, -1, -1, 0), 0), (TURNED, 3 / 1.75)])
def test_simulated_italic_stretches_only_glyphs_off_the_axes(matrix, ratio):
    heights = boxes("moves.ttf", "S", UNSMOOTHED, *matrix, synthetic_bold=True, synthetic_italic=True)
    # The slant makes every bar longer: compare with the one for the pixels per em.
    assert (heights[0] - heights[4]) / (heights[5] - heights[4]) == pytest.approx(ratio, abs=0.02)


@pytest.mark.parametrize(
    ("name", "quality", "turned", "top"),
    [("moves", CLEARTYPE, True, 3), ("moves-east", CLEARTYPE, False, 3), ("moves-east", CLEARTYPE, True, 2.625)]
    + [("moves-east", quality, True, 3) for quality in (UNSMOOTHED, GRAY)],
)
def test_a_point_goes_to_whole_pixels_but_across_the_stripes_of_cleartype_to_sixteenths(name, quality, turned, top):
    *_, last = boxes(f"{name}.ttf", "M", quality, *((0, -1, -1, 0) if turned else (-1, 0, 0, 1)))
    assert last == pytest.approx(top, abs=0.02)


@pytest.mark.parametrize("quality", [UNSMOOTHED, GRAY, CLEARTYPE])
def test_ideographs_on_their_side_are_text_turned_by_a_quarter(quality):
    face = FontFace.from_path(FONTS / "moves-east.ttf")
    for letter, ideograph in (b"M", "\u4e00"), (b"S", "\u4e01"):
        name = b"@" + face.family.encode()
        beside = drawn(face, quality, text=ideograph.encode("cp932"), charset=128, face_name=name)
        turned = drawn(face, quality, 900, text=letter).rotate(90, expand=True)
        assert beside.size == turned.size
        assert beside.tobytes() == turned.tobytes()


# Gray has other samples down than across.
@pytest.mark.parametrize(("quality", "turn"), [(UNSMOOTHED, 900), (UNSMOOTHED, 1800), (UNSMOOTHED, 2700), (GRAY, 1800)])
def test_text_turned_by_quarters_is_upright_text_turned(quality, turn):
    face = FontFace.from_path(FONTS / "moves.ttf")
    turned, upright = drawn(face, quality, turn), drawn(face, quality)
    assert turned.size == upright.size
    assert turned.tobytes() == upright.tobytes()


@pytest.mark.parametrize("quality", [UNSMOOTHED, GRAY])
@pytest.mark.parametrize("turn", [0, 900, 1800])
def test_instructions_need_no_control_value_program(quality, turn):
    font = TTFont(FONTS / "moves.ttf")
    del font["prep"]
    stream = BytesIO()
    font.save(stream)
    # One of the boxes goes up by two pixels.
    assert drawn(FontFace(stream.getvalue()), quality, turn, text=b"M").height == 4


@pytest.mark.parametrize("quality", [UNSMOOTHED, GRAY, CLEARTYPE])
@pytest.mark.parametrize("height", [-1, -2, -70])
def test_turned_text_of_any_size_is_drawn(quality, height):
    assert drawn(FontFace.from_path(FONTS / "moves.ttf"), quality, 300, height=height)
