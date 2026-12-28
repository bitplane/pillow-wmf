"""Simulated bold of outlines whose contours run the usual way round, the other way, or both."""

from operator import ge, ne
from pathlib import Path
from statistics import mean

import pytest
from fontTools.pens.recordingPen import RecordingPen
from fontTools.ttLib import TTFont
from PIL import Image

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.embolden import embolden, is_clockwise, postscript_repeats, repeated, turned_contours
from pillow_wmf.emfplus.glyphs import GlyphSource, Smoothing
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[1] / "fonts"


@pytest.fixture(params=["direction.ttf", "direction.otf"])
def face(request):
    return FontFace.from_path(FONTS / request.param)


@pytest.fixture
def postscript():
    return FontFace.from_path(FONTS / "direction.otf")


def block(left, bottom, right, top, *, turned=False):
    """A rectangle in whole pixels, clockwise with y up unless ``turned``."""
    points = [(x * 64, y * 64, 1) for x, y in ((left, bottom), (left, top), (right, top), (right, bottom))]
    return points[::-1] if turned else points


def test_contours_are_turned_by_where_they_lie():
    outer, hole, island = (10, 10, 90, 90), (20, 20, 80, 80), (30, 30, 70, 70)
    # A ring with an island in it, whose contours each run both ways.
    for ways in ((0, 1, 0), (1, 0, 1), (0, 0, 0), (1, 1, 1)):
        contours = [block(*box, turned=way) for box, way in zip((outer, hole, island), ways, strict=True)]
        usual = (0, 1, 0)
        assert turned_contours(contours) == [way != other for way, other in zip(ways, usual, strict=True)]
    # What only crosses another contour is no hole.
    assert turned_contours([block(0, 0, 40, 40), block(20, 20, 60, 60, turned=True)]) == [False, True]
    # What touches the edge around it is one, even if rounding puts it a unit outside.
    ring = block(0, 0, 40, 40)
    assert turned_contours([ring, block(0, 10, 20, 30, turned=True)]) == [False, False]
    assert turned_contours([ring, [(-1, 640, 1), (1280, 640, 1), (1280, 1920, 1)]]) == [False, False]
    # So is what sticks out of it for less than half, or for half at the lower left. ``emf-direction-curves`` has more.
    kite = [(640, 1280, 1), (1280, 1920, 1), (3200, 1280, 1), (1280, 640, 1)]
    assert turned_contours([ring, kite]) == [False, True]
    assert turned_contours([ring, block(-10, 10, 20, 30, turned=True)]) == [False, False]
    assert turned_contours([ring, block(20, 10, 50, 30, turned=True)]) == [False, True]
    # Contours that coincide aren't within each other.
    assert turned_contours([ring, ring]) == [False, False]
    assert turned_contours([]) == turned_contours([[]])[1:] == []


def test_a_hole_is_one_though_its_control_points_stick_out():
    """As in the 0 and the D of common fonts."""
    corners = ((0, 1000), (1000, 1000), (1000, 0), (1000, -1000), (0, -1000), (-1000, -1000), (-1000, 0), (-1000, 1000))
    outer = [(x, y, not (x and y)) for x, y in corners]
    # It reaches 900 from the middle.
    hole = [(1200, 0, 0), (0, 1200, 0), (-1200, 0, 0), (0, -1200, 0)]
    assert turned_contours([outer, hole]) == turned_contours([hole, outer]) == [False, False]
    assert turned_contours([outer[::-1], hole[::-1]]) == [True, True]


def test_postscript_glyphs_have_one_direction():
    usual, other = (block(0, 0, 40, 40, turned=turned) for turned in (True, False))
    assert not is_clockwise([usual]) and is_clockwise([other])
    # The edges that reach the furthest decide for all, and it takes three of them to agree on clockwise.
    assert not is_clockwise([usual, block(10, 10, 30, 30)]) and is_clockwise(
        [other, block(10, 10, 30, 30, turned=True)]
    )
    assert not is_clockwise([usual, block(50, -10, 60, 10)])
    assert is_clockwise([usual, block(-10, -10, 60, 10)])
    assert not is_clockwise([]) and not is_clockwise([[]])


@pytest.mark.parametrize(
    ("name", "letters", "clockwise"),
    [
        ("direction.otf", "abcdefghijklmnopqrstuvw", "bdimortuvw"),
        # Those that Windows drew: no picture has the rest.
        ("direction-curves.otf", "abcdefghijklmnopqrstu", "acdejm"),
    ],
)
def test_postscript_letters_run_as_windows_has_them(name, letters, clockwise):
    with TTFont(FONTS / name) as font:
        glyphs, found = font.getGlyphSet(), ""
        for letter in letters:
            glyphs[letter].draw(pen := RecordingPen())
            contours = []
            for operation, points in pen.value:
                if operation == "moveTo":
                    contours.append([])
                contours[-1] += [(x, y, 1) for x, y in points]
            found += letter * is_clockwise(contours)
    assert found == clockwise


def test_a_turned_contour_gets_as_bold_and_keeps_its_direction():
    for strength in (1, 2, 3):
        [usual] = embolden([block(0, 0, 40, 40)], strength, strength - 1)
        [turned] = embolden([block(0, 0, 40, 40, turned=True)], strength, strength - 1, turned=[True])
        assert turned == usual[::-1]


def test_copies_of_a_mask_keep_the_darkest():
    image = Image.frombytes("L", (3, 1), bytes((10, 30, 20)))
    assert (repeated(image, 2).size, repeated(image, 2).tobytes()) == ((5, 1), bytes((10, 30, 30, 30, 20)))
    assert repeated(image, -2) == repeated(image, 2)
    assert repeated(image, 5).tobytes() == bytes((10, *[30] * 6, 20))
    down = repeated(image, 0, -1)
    assert (down.size, down.tobytes()) == ((3, 2), image.tobytes() * 2)


# How much wider Windows draws PostScript letters on their side.
WIDER = {1: (10, 16, 20, 24, 25, 26), 2: (27, 28, 40, 60, 61, 62), 3: (64, 66, 74, 90, 94, 98, 100), 4: (102, 110, 120)}


@pytest.mark.parametrize(("wider", "em"), [(wider, em) for wider, ems in WIDER.items() for em in ems])
def test_repeats_of_postscript_bitmaps(wider, em):
    assert postscript_repeats(em) == wider


def gdi(face, letter, *, height, escapement, weight=400, quality=3):
    dc = RasterContext(200, 200, fonts=FontCollection([face]))
    font = Font(height=-height, escapement=escapement, weight=weight, quality=quality, face_name=face.family.encode())
    dc.select_object(dc.create_font(font))
    dc.text_out(100, 100, letter)
    return dc.image.convert("L").point(lambda value: 255 - value)


@pytest.mark.parametrize("quality", [3, 4, 5])
@pytest.mark.parametrize("escapement", [100, 450, 900, 1350, 1800, 2700])
@pytest.mark.parametrize("letter", [b"a", b"b", b"e", b"f", b"h"])
def test_gdi_repeats_postscript_bitmaps_to_the_right(postscript, letter, escapement, quality):
    """At every angle, and whichever way the contours run: they are not made bold themselves."""
    options = {"height": 60, "escapement": escapement, "quality": quality}
    plain, bold = (gdi(postscript, letter, weight=weight, **options) for weight in (400, 700))
    left, top, right, bottom = plain.getbbox()
    expected = Image.new("L", plain.size)
    expected.paste(repeated(plain.crop((left, top, right, bottom)), 2), (left, top))
    if quality == 3:
        assert bold == expected
        return
    # Smoothed letters repeat their samples, which cover more of a pixel together than each copy does.
    assert bold.getbbox() == expected.getbbox()
    assert all(map(ge, bold.tobytes(), expected.tobytes()))
    outlines = [image.point(lambda value: 255 * (value > 0)) for image in (bold, expected)]
    assert outlines[0] == outlines[1]


def emfplus(face, letter, em, smoothing, *, bold=True, italic=False):
    size = em << 16
    options = {"smoothing": smoothing, "embolden": bold, "oblique": italic}
    return GlyphSource.create(face, (size, 0, 0, size), em, **options).mask(face.cmap[ord(letter)], 0, 0, 1 << 20)


def covered(glyph):
    """How many pixels each row of a glyph covers."""
    pitch = glyph.size[0] * glyph.channels
    rows = (glyph.pixels[at : at + pitch] for at in range(0, len(glyph.pixels), pitch))
    return [sum(row) / 255 / glyph.channels for row in rows]


@pytest.mark.parametrize("smoothing", Smoothing)
@pytest.mark.parametrize("em", [20, 40, 60, 90])
@pytest.mark.parametrize("pair", ["ab", "cd", "cw"])
def test_emfplus_letters_get_as_bold_either_way_round(face, pair, em, smoothing):
    usual, other = (emfplus(face, letter, em, smoothing) for letter in pair)
    assert (usual.size, usual.bearing) == (other.size, other.bearing)
    # An edge along the centres of pixels is beside them by the way it runs, and a contour's first point can round one
    # the other way. The sheet emfplus-text-scan has such letters.
    assert sum(map(ne, usual.pixels, other.pixels)) <= 10 * usual.channels


@pytest.mark.parametrize("turn", [(1, 0, 0, 1), (0, 1, -1, 0), (-1, 0, 0, -1)])
@pytest.mark.parametrize(("em", "wider"), [(10, 1 / 16), (20, 11 / 16), (44, 1)])
def test_emfplus_small_gray_postscript_letters_get_wider_to_their_right(postscript, em, wider, turn):
    """Plain letters get wider too, by up to half a pixel, so the smallest bold ones are hardly bolder."""
    size, index = tuple(em * 65536 * part for part in turn), postscript.cmap[ord("a")]
    plain, bold = (
        GlyphSource.create(postscript, size, em, smoothing=Smoothing.GRAY, embolden=embolden).mask(index, 0, 0, 1 << 20)
        for embolden in (False, True)
    )
    assert (plain.bearing, plain.size[1]) == (bold.bearing, bold.size[1])
    full = [(old, new) for old, new in zip(covered(plain), covered(bold), strict=True)][1:-1]
    assert [new - old for old, new in full] == pytest.approx([wider] * len(full), abs=0.01)


@pytest.mark.parametrize(("em", "taller"), [(52, 1), (60, 1), (80, 1.5), (120, 2.25)])
def test_emfplus_large_gray_postscript_letters_get_bold_by_samples(postscript, em, taller):
    """Other outlines get bold by whole pixels. An edge can touch one more sample."""
    plain, bold = (emfplus(postscript, "a", em, Smoothing.GRAY, bold=bold) for bold in (False, True))
    heights = [sum(glyph.pixels[3 :: glyph.size[0]]) / 255 for glyph in (plain, bold)]
    assert heights[0] + taller <= heights[1] + 0.01 <= heights[0] + taller + 0.27


@pytest.mark.parametrize("italic", [False, True])
@pytest.mark.parametrize("smoothing", Smoothing)
@pytest.mark.parametrize("letter", "ef")
def test_small_letters_of_disagreeing_contours_get_bold(face, letter, smoothing, italic):
    """Each of the two parts gets a pixel wider, which in PostScript outlines only repeating the bitmap does.

    Smaller plain letters of theirs get wider in gray text too."""
    plain, bold = (emfplus(face, letter, 46, smoothing, bold=bold, italic=italic) for bold in (False, True))
    assert plain.size[1] == bold.size[1]
    assert covered(bold)[-3:] == pytest.approx([row + 2 for row in covered(plain)[-3:]], abs=0.1)


@pytest.mark.parametrize("smoothing", [Smoothing.GRAY, Smoothing.CLEAR_TYPE])
def test_smoothed_letters_get_as_bold_when_they_slant(face, smoothing):
    """Rows of slanted letters get no wider than those of upright ones do."""
    if smoothing is Smoothing.GRAY and not face.truetype:
        pytest.skip("In gray text PostScript letters slant first, and get wider")
    upright, slanted = (covered(emfplus(face, "a", 400, smoothing, italic=italic)) for italic in (False, True))
    assert mean(slanted) == pytest.approx(mean(upright), abs=0.05)


def test_a_font_unit_is_rounded_before_the_em_scales_it():
    """In a letter turned by 10 degrees a nearly level edge ends a sample further by it, as Windows draws it."""
    face = FontFace.from_path(FONTS / "cff-stems.otf")
    em = 4130583, -728332, 728332, 4130583
    source = GlyphSource.create(face, em, 64, smoothing=Smoothing.CLEAR_TYPE, embolden=True)
    index = face.cmap[ord("B")]
    covered_samples = source._covered(index, source._sample_contours(index, 6, 1, bold=True))
    assert max(x for x, y in covered_samples if y == -32) == 115
