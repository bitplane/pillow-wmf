"""Type 1 fonts whose letters are the thinnest lines that a device has, at every size."""

import math
import pickle
from types import SimpleNamespace

import pytest
from PIL import ImageChops, ImageStat

from pillow_wmf import FontCollection, FontFace, RasterContext, ResourceLimitError, play
from pillow_wmf.budget import GeometryBudget, WorkClock
from pillow_wmf.emfplus import Graphics, Writer, fixed
from pillow_wmf.emfplus.drawing import DrawString
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.validation import NO_OBJECT
from pillow_wmf.gdi import FontRequest
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.type1_font import Type1Font
from pillow_wmf.type1_lines import SIZES, ThinnestLines

PLAIN, SMOOTH = 3, 4  # NONANTIALIASED_QUALITY and ANTIALIASED_QUALITY
STILL = (1, 0, 0, 1)


@pytest.fixture
def made(load_script):
    return SimpleNamespace(**load_script("type1_font.py"))


def face_of(data):
    font = Type1Font.read(data, b"", None, WorkClock(10**10))
    face = FontFace(font.as_opentype(WorkClock(10**10)))
    face.lines = ThinnestLines(font)
    return face


def turned(degrees):
    across, up = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return across, -up, up, across


def drawn(face, em, quality=PLAIN, matrix=STILL, text="B"):
    """B is two boxes, a tenth of the em wide and four tenths high, whose corners are at tenths and their halves."""
    size = 2 * round(em * max(map(abs, matrix))) + 20
    context = RasterContext(size, size, fonts=FontCollection([face]))
    context.set_background_mode(1)
    context.set_text_alignment(24)
    context.set_graphics_mode(2)
    context.set_world_transform(*matrix, size // 2, size // 2)
    context.select_object(context.create_font(FontRequest(face_name=face.family, height=-em, quality=quality)))
    context.text_out(0, 0, text)
    return ImageChops.invert(context.image.convert("L"))


def ink(image):
    """How many black pixels the image comes to."""
    return ImageStat.Stat(image).sum[0] / 255


def around(em, across=1):
    """How many pixels are on the lines of B."""
    return round(4 * em * (0.1 * across + 0.4))


def widest(image, em):
    """The most pixels that a line of B has in a row through both boxes."""
    row = image.crop((0, high := image.height // 2 - round(0.3 * em), image.width, high + 1))
    runs = bytes(bool(value) for value in row.tobytes()).split(b"\0")
    assert sum(map(bool, runs)) == 4
    return max(map(len, runs))


@pytest.mark.parametrize("width", [{"stroke": ""}, {"stroke": 0}])
@pytest.mark.parametrize("em", [30, 60, 200, 300, 410, 450, 600, 700, 900])
def test_lines_are_one_pixel_wide_at_any_size(made, em, width):
    image = drawn(face_of(made.font_bytes(**width)), em)
    assert widest(image, em) == 1
    assert ink(image) == around(em)


def test_lines_are_as_wide_where_a_font_is_stretched(made):
    face = face_of(made.font_bytes(stroke=""))
    for em, across in ((40, 3), (200, 4)):
        assert ink(drawn(face, em, matrix=(across, 0, 0, 1))) == around(em, across)


@pytest.mark.parametrize("em", [60, 90, 110, 300, 390, 450, 900])
def test_smoothed_lines_have_the_ink_of_a_pixel(made, em):
    """Of a line between two pixels each has a part, which is paler than that in Windows."""
    image = drawn(face_of(made.font_bytes(stroke="")), em, SMOOTH)
    assert widest(image, em) <= 2
    assert 0.55 < ink(image) / around(em) < 1.1


@pytest.mark.parametrize("quality", [PLAIN, SMOOTH])
def test_turned_lines_are_as_wide(made, quality):
    face = face_of(made.font_bytes(stroke=""))
    for em in (40, 110, 390, 600, 900):
        for degrees in (17, 45, 200):
            # From about 400 pixels on letters have every pixel that they touch, which is up to 1.5 for each of a line.
            assert 0.65 < ink(drawn(face, em, quality, turned(degrees))) / around(em) < 1.5, (em, degrees)


@pytest.mark.parametrize("hint", range(1, 6))
def test_lines_that_gdi_plus_draws(made, hint):
    face = face_of(made.font_bytes(stroke=""))
    for em, matrix in ((40.0, STILL), (200.0, STILL), (120.0, turned(17)), (450.0, STILL)):
        writer, size = Writer(), round(2 * em)
        writer.add(fixed.SetTextRenderingHint(hint=hint))
        font = writer.define(0, Font(em, 0, 0, face.family))
        writer.add(fixed.SetWorldTransform(matrix=(*matrix, 20, 0.4 * em)))
        writer.add(DrawString(0xFF000000, NO_OBJECT, (0.0, 0.0, 0.0, 0.0), "B", font=font, color_brush=True))
        far, device = size - 1, ReferenceDevice((1280, 1024), (320, 256))
        graphics = Graphics(size, size, fonts=FontCollection([face]))
        metafile = writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, 25 * far, 25 * far), device=device)
        assert play(metafile, graphics) == ()
        assert 0.7 < ink(ImageChops.invert(graphics.image.convert("L"))) / around(em) < 1.3, em


def test_letters_smaller_than_a_pixel(made):
    face = face_of(made.font_bytes(stroke=""))
    for em, matrix in ((1, STILL), (1, (0.01, 0, 0, 0.01)), (40, (1, 0, 0, 0.001)), (40, (0.001, 0, 0, 1))):
        drawn(face, em, matrix=matrix)


def test_accents_have_such_lines(made):
    face = face_of(made.font_bytes(stroke=""))
    letter, both = (drawn(face, 200, text=text) for text in "A\xc1")
    accent = ImageChops.subtract(both, letter)
    assert ImageChops.subtract(letter, both).getbbox() is None
    assert 0.9 < ink(accent) / (2 * 200 * (0.1 + 0.1)) < 1.1


def test_a_font_with_masters_has_such_lines(made):
    image = drawn(face_of(made.masters_bytes(stroke="")), 200, text="A")
    left, top, right, bottom = image.getbbox()
    assert ink(image) == 2 * (right - left - 1 + bottom - top - 1)


def test_the_advances_and_the_cell_are_the_same_at_every_size(made):
    face = face_of(made.font_bytes(stroke=""))
    for size in (0.01, 0.1, 1):
        sized = face.drawn_through([part * size / 8 for part in (1, 0, 0, -1)])
        assert sized is not face
        assert sized.design_advances == face.design_advances
        assert (sized.ascent, sized.descent, sized.average_width) == (face.ascent, face.descent, face.average_width)


def test_a_turn_needs_no_other_outlines_and_old_sizes_are_forgotten(made):
    lines = (face := face_of(made.font_bytes(stroke=""))).lines
    still = face.drawn_through((0.01, 0, 0, -0.01))
    assert face.drawn_through((0, 0.01, 0.01, 0)) is still
    for size in range(1, SIZES + 1):
        face.drawn_through((0.02 * size, 0, 0, -0.01))
    assert len(lines._faces) == SIZES
    assert face.drawn_through((0.01, 0, 0, -0.01)) is not still


def test_a_face_with_such_lines_can_be_sent_to_another_process(made):
    face = face_of(made.font_bytes(stroke=""))
    assert drawn(pickle.loads(pickle.dumps(face)), 40) == drawn(face, 40)


def test_other_fonts_have_one_outline_for_all_sizes(made):
    face = FontFace(made.twin_bytes())
    assert face.lines is None
    assert face.drawn_through((0.01, 0, 0, -0.01)) is face


def test_what_the_sizes_cost_counts_for_the_picture(made):
    face = face_of(made.font_bytes(stroke=""))
    with GeometryBudget(10**6, bitmap_work=10**6).activate():
        for size in range(1, 4):
            face.drawn_through((0.01 * size, 0, 0, -0.01))
        with pytest.raises(ResourceLimitError):
            for size in range(4, 40):
                face.drawn_through((0.01 * size, 0, 0, -0.01))
