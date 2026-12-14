"""Runs the language pack reorders, drawn in every kind of controlled face.

The compatibility fixtures of ``scripts/bidi_cases.py`` compare such runs with
native pixels. These tests hold what they share: where ink lands, read from
the marker faces, whose glyphs are bars at their origins.
"""

import math
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.objects import EncodedText, UnicodeText
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[1] / "fonts"
RTL = 0x80
TRUETYPE, RASTER, VECTOR = "Pillow WMF Bidi", "Pillow WMF Bidi Raster", "Pillow WMF Bidi Vector"


@pytest.fixture(scope="module")
def fonts():
    faces = [
        FontFace.from_path(FONTS / name)
        for name in ("bidi.ttf", "cp932.ttf", "reading.ttf", "arabic.ttf", "arabic-marks.ttf")
    ]
    for name in ("bidi-raster.fon", "bidi-vector.fon"):
        faces += BitmapFontFace.from_path(FONTS / name)
    # Arabic-Indic digits the face lacks come from the fallback face.
    return FontCollection(faces, aliases={"microsoft sans serif": "pillow wmf arabic marks"})


def draw(fonts, text, *, family=TRUETYPE, options=RTL, advances=(), charset=177, height=-20, world=None, turn=(0, 0)):
    dc = RasterContext(200, 100, fonts=fonts)
    dc.set_background_mode(1)
    dc.set_text_alignment(24)
    if world is not None:
        dc.set_graphics_mode(2)
        dc.set_world_transform(*world)
    font = Font(
        face_name=family.encode().ljust(32, b"\0"),
        charset=charset,
        height=height,
        weight=400,
        quality=3,
        escapement=turn[0],
        orientation=turn[1],
    )
    dc.select_object(dc.create_font(font))
    text = EncodedText(text) if isinstance(text, bytes) else UnicodeText(text)
    dc.ext_text_out(40, 50, text, options=options, advances=advances)
    return dc.image.convert("L")


def columns(image):
    """The columns holding ink, from the reference point."""
    width, height = image.size
    pixels = image.load()
    return [x - 40 for x in range(width) if any(pixels[x, y] < 128 for y in range(height))]


TEXTS = (
    "A\n|",
    "|\x81\r\u05d0",
    "\u200f",
    "\u202eA\u202c|",
    "A\u200d|",
    "\u200d|",
    "|\u0300",
    "A\u0300",
    "\u0301",
    "(A|)",
    "\u2211\u2208",
    "\u0661\u05d0",
    "\u200d\u0628",
    "\u0628 \u200d\u0628",
    "\u0628\u200e\x01A\u0301",
    "\ud802" + "\udc00",
    "\u206a(\u206b(",
)


@pytest.mark.parametrize("advances", (False, True))
@pytest.mark.parametrize(
    ("family", "options"),
    [
        (TRUETYPE, {}),
        (TRUETYPE, {"world": (0.8, 0.3, -0.3, 0.8, 20, 0)}),
        (TRUETYPE, {"world": (-1.0, 0.0, 0.0, 1.0, 150, 0)}),
        (RASTER, {"height": 14}),
        (RASTER, {"height": 14, "world": (0.0, 1.0, -1.0, 0.0, 120, 0)}),
        (VECTOR, {"height": 32}),
        (VECTOR, {"height": 32, "turn": (300, 300)}),
        (VECTOR, {"height": 32, "turn": (300, 750)}),
        (VECTOR, {"height": 32, "world": (0.8, 0.3, -0.3, 0.8, 20, 0)}),
    ],
)
def test_no_run_is_refused(fonts, family, options, advances):
    for text in TEXTS:
        for reading in (0, RTL):
            steps = tuple(range(9, 9 + len(text))) if advances else ()
            draw(fonts, text, family=family, options=reading, advances=steps, **options)


@pytest.mark.parametrize(("family", "height"), ((TRUETYPE, -20), (RASTER, 14), (VECTOR, 32)))
def test_mirrored_characters_take_their_partner_in_every_face(fonts, family, height):
    image = draw(fonts, "(", family=family, height=height)
    assert image.tobytes() == draw(fonts, ")", family=family, height=height, options=0).tobytes()


def test_symmetric_swapping_can_be_stopped(fonts):
    assert draw(fonts, "\u206a(").tobytes() == draw(fonts, "(", options=0).tobytes()


def test_formatting_characters_have_no_width(fonts):
    for options in (0, RTL):
        plain = draw(fonts, "A|", options=options)
        assert draw(fonts, "A\u2061|", options=options).tobytes() == plain.tobytes()
        assert draw(fonts, "A\u200d|", options=options).tobytes() == plain.tobytes()


def test_formatting_characters_keep_explicit_advances(fonts):
    # A mark is a run of its own; a joiner passes its advance on.
    assert columns(draw(fonts, "A\u200e|", options=0, advances=(20, 7, 15))) == [0, 27]
    assert columns(draw(fonts, "A\u200d|", options=0, advances=(20, 7, 15))) == [0, 20]


def test_combining_marks_share_their_characters_advance(fonts):
    # The grave is 4 pixels wide at this size.
    assert columns(draw(fonts, "A\u0300|", options=0, advances=(20, 7, 15))) == [0, 23, 27]


def test_double_byte_text_advances_by_character(fonts):
    text = "A\u3042 ".encode("cp932")
    options = {"family": "Pillow WMF CP932", "charset": 128}
    image = draw(fonts, text, advances=(20, 9, 8, 12), **options)
    # The trailing space reads right to left, before the letters.
    letters = draw(fonts, text[:-1], options=0, advances=(20, 9, 8), **options)
    assert columns(image) == [x + 12 for x in columns(letters)]


def test_parts_follow_a_rotation(fonts):
    sine, cosine = math.sin(math.pi / 2), 0.0
    image = draw(fonts, "A|", advances=(30, 20), world=(cosine, sine, -sine, cosine, 100, 0))
    upright = draw(fonts, "A|", advances=(30, 20))
    rows = columns(image.transpose(2))
    assert len(rows) == len(columns(upright)) == 2
    assert rows[1] - rows[0] == columns(upright)[1] - columns(upright)[0]


def test_control_characters_in_arabic_text(fonts):
    options = {"family": "Pillow WMF Arabic", "charset": 178}
    plain = draw(fonts, "\u0628", **options)
    assert draw(fonts, "\u0628\n", **options).tobytes() == plain.tobytes()


@pytest.mark.parametrize("name", ("bidi.ttf", "bidi-raster.fon", "bidi-vector.fon"))
def test_controlled_faces_are_reproducible(load_script, name):
    assert load_script("bidi_font.py")["FILES"][name]() == (FONTS / name).read_bytes()
