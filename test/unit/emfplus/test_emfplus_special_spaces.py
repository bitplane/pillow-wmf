"""No-break and wide spaces in EMF+ strings.

Windows drew ``no-break-spaces.emf`` as in the PNG beside it. The font of its middle rows has no such space, so there it
took the one of Microsoft Sans Serif, which is not ours to give to the tests. An empty glyph of the same width does.
"""

from pathlib import Path

import pytest
from PIL import Image
from test_emfplus_strings import PLAIN, drawn, spans

from pillow_wmf import FontCollection, FontFace, render
from pillow_wmf.emfplus.constants import StringFormatFlag as Flag
from pillow_wmf.emfplus.fallback import Fallback
from pillow_wmf.objects import FontRequest
from pillow_wmf.scripts import LAO, LATIN
from pillow_wmf.shaped_glyphs import Shaping

BET, HAN_ONE, KO, SIGN = "\u05d1", "\u4e00", "\u0e81", "\u0eb4"
HERE = Path(__file__).resolve().parent
BOX = 100, 0, 500, 500


@pytest.fixture
def font(load_script):
    build = load_script("kerning_font.py")["font_bytes"]

    def make(family="Spaces", *, without="", space=300, script=None, hyphens=False):
        glyphs = {".notdef": (None, 900, BOX), "space": (0x20, space, None)}
        widths = {"\u00a0": 500, "\u2003": 900}
        glyphs |= {"hyphen": (0x2D, 400, None), "uni2011": (0x2011, 700, None)} if hyphens else {}
        for character in "\u00a0\u2003A" + BET + HAN_ONE + KO:
            if character not in without:
                box = BOX if character not in widths else None
                glyphs[f"uni{ord(character):04X}"] = ord(character), widths.get(character, 600), box
        glyphs["uni0EB4"] = ord(SIGN), 0, (-200, 600, -100, 700)
        feature = f"feature ccmp {{ script {script}; sub uni0EB4 uni0EB4 by uni0EB4; }} ccmp;" if script else ""
        return FontFace(build(family, glyphs, feature, unicode=1 | 1 << 5 | 1 << 25, pages=1 | 1 << 5))

    return make


def test_no_break_spaces_as_windows_draws_them(load_script):
    build = load_script("kerning_font.py")["font_bytes"]
    glyphs = {".notdef": (None, 1000, BOX), "space": (0x20, 544, None), "uni00A0": (0xA0, 544, None)}
    generic = build("Microsoft Sans Serif", glyphs, "", units=2048, typographic=(1491, -431), windows=(1888, 430))
    faces = [FontFace.from_path(path) for path in sorted((HERE.parents[1] / "fonts").glob("spaced-*.ttf"))]
    fonts = FontCollection([*faces, FontFace(generic)], aliases={"MS Shell Dlg": "Microsoft Sans Serif"})
    image = render((HERE / "no-break-spaces.emf").read_bytes(), (128, 128), fonts=fonts, playback="gdi+")
    with Image.open(HERE / "no-break-spaces.png") as expected:
        assert image.convert("RGB").tobytes() == expected.convert("RGB").tobytes()


def columns(faces, text, **options):
    faces = faces if isinstance(faces, list) else [faces]
    return [left for left, _ in spans(drawn(FontCollection(faces), text, (0, 0, 0, 0), 20.0, **options, **PLAIN))]


@pytest.mark.parametrize("letter", (HAN_ONE, KO, BET))
def test_a_no_break_space_has_the_width_of_a_space_in_a_block(font, letter):
    face = font()
    assert columns(face, "A\u00a0A", family="Spaces") == [2, 24]  # A simple line has the width of its glyph.
    assert columns(face, f"{letter}\u00a0{letter}", family="Spaces") == [2, 20]
    assert columns(face, f"{letter}\u2003{letter}", family="Spaces") == [2, 32]


@pytest.mark.parametrize("letter", (HAN_ONE, KO, BET))
def test_a_no_break_hyphen_has_the_width_of_a_hyphen_in_a_block(font, letter):
    """Windows draws ``emfplus-string-wide-spaces`` so, whose font has no hyphen: there it is that of glyph 0."""
    face = font(hyphens=True)
    assert columns(face, "A\u2011A", family="Spaces") == [2, 28]
    assert columns(face, f"{letter}\u2011{letter}", family="Spaces") == [2, 22]


@pytest.mark.parametrize("space", "\u00a0\u2003")
def test_special_spaces_have_the_height_of_a_cell_down_the_page(font, space):
    image = drawn(
        FontCollection([font()]),
        f"A{space}A",
        (0, 0, 0, 0),
        20.0,
        family="Spaces",
        **PLAIN | {"flags": Flag.DIRECTION_VERTICAL},
    )
    assert [top for top, _ in spans(image, 1)] == [2, 34]


def test_a_no_break_space_that_the_font_lacks(font):
    lacking = font(without="\u00a0")
    generic = font("Microsoft Sans Serif", space=800)
    text = KO + "\u00a0" + KO
    assert columns([lacking, generic], text, family="Spaces") == [2, 30]
    # Hebrew asks no other font, and without any other font the space is nearest.
    assert columns([lacking, generic], BET + "\u00a0" + BET, family="Spaces") == [2, 20]
    assert columns(lacking, text, family="Spaces") == columns(lacking, "A\u00a0A", family="Spaces") == [2, 20]


def test_the_generic_family_has_the_no_break_space_of_every_script(font):
    base, generic, named = font(without="\u00a0" + KO), font("Microsoft Sans Serif"), font("Leelawadee UI")
    choice = Fallback(FontCollection([base, generic, named]), base, FontRequest(face_name="Spaces"))
    assert choice.face_for(0xA0, LAO) is choice.face_for(0xA0, LATIN) is generic
    assert choice.face_for(ord(KO), LAO) is named


def test_lao_has_no_circle_that_the_font_lacks(font):
    face = font(script="lao")
    glyphs = lambda text: [face.cmap.get(ord(character), 0) for character in text]  # noqa: E731
    for text in (SIGN, KO + SIGN):
        assert Shaping().shape(face, text, LAO, glyphs).glyphs == glyphs(text)
    # A sara am that begins a run has nothing before it to look at.
    assert len(Shaping().shape(face, "\u0eb3", LAO, glyphs).glyphs) == 2
