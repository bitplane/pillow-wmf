"""How the characters that stand upright in vertical text slant in a simulated italic."""

from dataclasses import replace
from pathlib import Path

import pytest
from PIL import ImageChops

from pillow_wmf import FontCollection, FontFace, play
from pillow_wmf.emfplus import Graphics, Points, Writer, fixed
from pillow_wmf.emfplus.constants import DriverStringOption, FontStyle, TextRenderingHint
from pillow_wmf.emfplus.constants import StringFormatFlag as Flag
from pillow_wmf.emfplus.drawing import DrawDriverString, DrawString
from pillow_wmf.emfplus.objects import Font, StringFormat
from pillow_wmf.mapping import ReferenceDevice

FONTS = Path(__file__).resolve().parents[2] / "fonts"
TRUETYPE, POSTSCRIPT = "upright.ttf", "upright-cff.otf"
BOLD, ITALIC = FontStyle.BOLD, FontStyle.ITALIC
UNFITTED, FITTED = TextRenderingHint.SINGLE_BIT_PER_PIXEL, TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT
SMOOTH, SMOOTH_FITTED = TextRenderingHint.ANTIALIAS, TextRenderingHint.ANTIALIAS_GRID_FIT
CLEAR = TextRenderingHint.CLEAR_TYPE_GRID_FIT
HINTS = (UNFITTED, FITTED, SMOOTH, SMOOTH_FITTED, CLEAR)
SYLLABLE, KANA, IDEOGRAPH = "\uac00", "\u3042", "\u4e00"
RIGHTWARD, LEFTWARD = Flag.DIRECTION_VERTICAL, Flag.DIRECTION_VERTICAL | Flag.DIRECTION_RIGHT_TO_LEFT
DRIVER = None  # In the place of the format's flags: by DrawDriverString.


def drawn(name, character, at, em, hint, style=0, flags=RIGHTWARD, *, size=64, records=(), italic=False):
    """The picture of a character in a font, whose cell begins at a point, or around whose baseline it hangs."""
    face = FontFace.from_path(FONTS / name)
    if italic:
        face.italic, face.member = True, replace(face.member, slope=2)
    writer = Writer()
    writer.add(fixed.SetTextRenderingHint(hint=hint), *records)
    font = writer.define(0, Font(em, 0, style, face.family))
    options = {"font": font, "color_brush": True}
    if flags is DRIVER:
        flags = DriverStringOption.CMAP_LOOKUP | DriverStringOption.VERTICAL
        writer.add(DrawDriverString(0xFF000000, flags, (ord(character),), Points.floats([at]), None, **options))
    else:
        layout = writer.define(1, StringFormat(flags=flags))
        writer.add(DrawString(0xFF000000, layout, (*at, em, 0), character, **options))
    far, device = size - 1, ReferenceDevice((1280, 1024), (320, 256))
    metafile = writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, 25 * far, 25 * far), device=device)
    graphics = Graphics(size, size, fonts=FontCollection([face]))
    assert play(metafile, graphics) == ()
    return graphics.image


def ink(image):
    return ImageChops.invert(image.convert("RGB")).getbbox()


def edges(image, x, y):
    """The edges of a shape around a point, by how much of the pixels it covers: its left and right in the row
    through the point, then its top and bottom four pixels before the point and three after it."""

    def reach(points):
        return sum(1 - sum(image.getpixel(point)) / 765 for point in points)

    row = -reach((at, y) for at in range(x)), reach((at, y) for at in range(x, image.width))
    columns = [
        (-reach((at, down) for down in range(y)), reach((at, down) for down in range(y, image.height)))
        for at in (x - 4, x + 3)
    ]
    return (*row, *columns[0], *columns[1])


@pytest.mark.parametrize(
    ("hint", "name", "style", "route", "windows"),
    [
        (SMOOTH, TRUETYPE, ITALIC, RIGHTWARD, (-5.7, 6.4, -6.4, 4.3, -4.1, 6.6)),
        (SMOOTH, TRUETYPE, BOLD | ITALIC, RIGHTWARD, (-6.0, 7.2, -6.1, 4.5, -3.8, 7.0)),
        (SMOOTH, TRUETYPE, ITALIC, DRIVER, (-7.0, 5.2, -6.0, 4.6, -3.6, 7.1)),
        (SMOOTH, TRUETYPE, ITALIC, LEFTWARD, (-8.0, 4.2, -5.6, 5.0, -3.3, 7.4)),
        # Two pixels higher than with the hints that fit text to the grid.
        (SMOOTH, POSTSCRIPT, ITALIC, RIGHTWARD, (-5.7, 6.8, -6.5, 4.3, -4.2, 6.6)),
        (SMOOTH, POSTSCRIPT, BOLD | ITALIC, RIGHTWARD, (-6.0, 7.2, -6.4, 4.5, -4.1, 7.0)),
        (SMOOTH, POSTSCRIPT, ITALIC, DRIVER, (-7.0, 5.5, -6.1, 4.6, -3.8, 7.1)),
        (SMOOTH, POSTSCRIPT, ITALIC, LEFTWARD, (-8.0, 4.5, -5.8, 5.0, -3.4, 7.4)),
        (SMOOTH_FITTED, TRUETYPE, ITALIC, RIGHTWARD, (-5.7, 6.4, -6.6, 4.0, -4.3, 6.4)),
        (SMOOTH_FITTED, TRUETYPE, BOLD | ITALIC, RIGHTWARD, (-6.2, 7.0, -6.5, 4.1, -4.1, 6.5)),
        (SMOOTH_FITTED, TRUETYPE, ITALIC, DRIVER, (-7.0, 5.2, -6.3, 4.4, -4.0, 6.9)),
        (SMOOTH_FITTED, TRUETYPE, ITALIC, LEFTWARD, (-7.7, 4.4, -6.0, 4.6, -3.6, 7.1)),
        (SMOOTH_FITTED, POSTSCRIPT, ITALIC, RIGHTWARD, (-5.7, 6.8, -4.5, 6.3, -2.2, 8.6)),
        (SMOOTH_FITTED, POSTSCRIPT, BOLD | ITALIC, RIGHTWARD, (-6.0, 7.0, -4.4, 6.5, -2.1, 9.0)),
        (SMOOTH_FITTED, POSTSCRIPT, ITALIC, DRIVER, (-7.0, 5.5, -4.1, 6.6, -1.8, 9.1)),
        (SMOOTH_FITTED, POSTSCRIPT, ITALIC, LEFTWARD, (-7.7, 4.8, -3.9, 7.0, -1.5, 9.3)),
        (CLEAR, TRUETYPE, ITALIC, RIGHTWARD, (-5.7, 6.3, -7.0, 4.0, -4.7, 6.0)),
        (CLEAR, TRUETYPE, BOLD | ITALIC, RIGHTWARD, (-6.3, 6.7, -7.0, 4.0, -5.0, 6.1)),
        (CLEAR, TRUETYPE, ITALIC, DRIVER, (-7.1, 4.9, -6.6, 4.0, -4.0, 6.7)),
        (CLEAR, TRUETYPE, ITALIC, LEFTWARD, (-7.7, 4.3, -6.1, 4.4, -4.0, 7.0)),
        (CLEAR, POSTSCRIPT, ITALIC, RIGHTWARD, (-5.7, 6.3, -5.0, 6.0, -2.7, 8.0)),
        (CLEAR, POSTSCRIPT, BOLD | ITALIC, RIGHTWARD, (-5.9, 7.1, -4.0, 7.0, -2.0, 9.0)),
        (CLEAR, POSTSCRIPT, ITALIC, DRIVER, (-7.1, 4.9, -4.6, 6.0, -2.0, 8.8)),
        (CLEAR, POSTSCRIPT, ITALIC, LEFTWARD, (-7.7, 4.3, -4.1, 6.4, -2.0, 9.0)),
    ],
)
def test_smoothed_characters_slant_down_the_column(hint, name, style, route, windows):
    """The edges are those of Windows, to which they are near but not equal."""
    at = (28, 19) if route is DRIVER else (18, 16)
    measured = edges(drawn(name, SYLLABLE, at, 18.0, hint, style, route), 29, 29)
    assert all(abs(value - other) < 0.4 for value, other in zip(measured, windows, strict=True)), measured


# Glyphs too large for bitmaps, in fonts stretched so that they fit the picture: across for gray, down for ClearType.
WIDE, HIGH = (2.1, 0.0, 0.0, 0.24), (0.14, 0.0, 0.0, 1.1)


@pytest.mark.parametrize(
    ("hint", "name", "style", "route", "place", "windows", "corner"),
    [
        (SMOOTH, POSTSCRIPT, ITALIC, RIGHTWARD, (-20, 1), (23, 4, 128, 23), 76),
        (SMOOTH_FITTED, POSTSCRIPT, ITALIC, RIGHTWARD, (-20, 22), (23, 25, 128, 44), 76),
        (SMOOTH_FITTED, POSTSCRIPT, ITALIC, DRIVER, (-20, 47), (19, 46, 128, 65), 72),
        (SMOOTH, TRUETYPE, BOLD | ITALIC, RIGHTWARD, (-20, 65), (21, 68, 128, 87), 75),
        (CLEAR, POSTSCRIPT, ITALIC, RIGHTWARD, (4, 63), (8, 111, 22, 126), 9),
        (CLEAR, POSTSCRIPT, ITALIC, DRIVER, (34, 81), (38, 111, 51, 126), 38),
        (CLEAR, TRUETYPE, BOLD | ITALIC, RIGHTWARD, (64, 61), (68, 109, 82, 126), 69),
    ],
)
def test_paths_slant_across_the_column(hint, name, style, route, place, windows, corner):
    """Windows' box of the ink, and where its top row begins."""
    shape, character = (HIGH, IDEOGRAPH) if hint == CLEAR else (WIDE, KANA)
    records, at = (fixed.SetWorldTransform((*shape, *place)),), (60, 0) if route is DRIVER else (0, 0)
    image = drawn(name, character, at, 100.0, hint, style, route, size=128, records=records)
    box = ink(image)
    assert box == windows
    assert ink(image.crop((0, box[1], 128, box[1] + 1)))[0] == corner


@pytest.mark.parametrize("hint", HINTS)
@pytest.mark.parametrize("em", [60.0, 240.0])
def test_characters_of_an_italic_face_keep_its_own_slant(em, hint):
    plain, italic = (drawn(TRUETYPE, KANA, (10, 10), em, hint, style, size=320, italic=True) for style in (0, ITALIC))
    assert italic == plain


@pytest.mark.parametrize("hint", HINTS)
@pytest.mark.parametrize("em", [80.0, 300.0])
def test_a_slanted_character_shows_at_the_edges_of_the_clip(em, hint):
    """Its corners are far from where the character would end without the lean."""
    options = {"em": em, "hint": hint, "style": ITALIC, "size": 480}
    whole = drawn(TRUETYPE, IDEOGRAPH, (10, 100), **options)
    left, top, right, bottom = ink(whole)
    strips = (left, top, 4, bottom - top), (left, top, right - left, 4)
    strips += (right - 4, top, 4, bottom - top), (left, bottom - 4, right - left, 4)
    for x, y, width, height in strips:
        records = (fixed.SetClipRect((x, y, width, height), combine=0),)
        image = drawn(TRUETYPE, IDEOGRAPH, (10, 100), records=records, **options)
        box = (x, y, x + width, y + height)
        assert ink(image) is not None and image.crop(box) == whole.crop(box)
