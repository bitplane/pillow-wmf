"""Named styles of variable fonts, by what GDI answered for the fonts of ``style_font.py`` (the ``font-styles`` probe)."""

import pickle
import re
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTCollection, TTFont
from fontTools.ttLib.tables.DefaultTable import DefaultTable

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.embedded_fonts import _named
from pillow_wmf.font_variations import COMPARED, named_styles
from pillow_wmf.objects import FontRequest
from pillow_wmf.positioning import Positions
from pillow_wmf.system_fonts import SystemFontCollection

FONTS = Path(__file__).resolve().parents[1] / "fonts"
DRAWN = "Pillow WMF Styles"


@pytest.fixture
def build(load_script):
    return load_script("style_font.py")["style_font"]


def listed(data):
    return [(face.family, face.weight, face.italic) for face in FontFace(data).listed()]


def edited(data, change):
    with TTFont(BytesIO(data), recalcTimestamp=False) as font:
        change(font)
        stream = BytesIO()
        font.save(stream)
    return stream.getvalue()


def chosen(fonts, family, weight, italic=0):
    """The face for a request and whether it is emboldened."""
    face = fonts.resolve(request(family, weight, italic))
    return face.weight, face.italic, face.emboldened(weight)


def request(family, weight=400, italic=0):
    return FontRequest(height=-20, weight=weight, italic=italic, face_name=family)


def test_the_fonts_of_the_sheets_are_reproducible(load_script):
    script = load_script("style_font.py")
    for name in ("styles.ttf", "styles.otf"):
        assert script["style_font"](name) == (FONTS / name).read_bytes()


@pytest.mark.parametrize(
    "key, expected",
    [
        # Without STAT there is the default design alone, whatever ``fvar`` calls the others.
        ("fvar", [("", 400, False)]),
        ("stat", [("", 400, False), (" Light", 300, False), ("", 700, False)]),
        # The parts are in the order of STAT, and what is usual is left out.
        (
            "width",
            [
                ("", 400, False),
                ("", 700, False),
                (" Condensed", 400, False),
                (" Condensed", 700, False),
                (" Condensed Light", 300, False),
                (" Wide SemiBold", 600, False),
            ],
        ),
        (
            "italic",
            [("", 400, False), ("", 700, False), ("", 400, True), ("", 700, True), (" Light", 300, True)],
        ),
        ("pair-italic", [("", 400, True), ("", 700, True), (" Light", 300, True)]),
        # The nearest value names a place, and of two that are named alike the first counts.
        ("range", [("", 400, False), (" Middling", 500, False), ("", 700, False)]),
        # A family need not have a regular style.
        ("others", [(" Light", 300, False), ("", 700, False)]),
        # Places outside of the axes are moved to their ends.
        ("far", [("", 400, False), (" Black", 900, False)]),
        ("curves", [("", 400, False), (" SemiBold", 600, False), ("", 700, False)]),
    ],
)
def test_the_styles_are_those_that_windows_lists(build, key, expected):
    data = build(key)
    family = FontFace(data).family
    assert listed(data) == [(family + suffix, weight, italic) for suffix, weight, italic in expected]


def test_an_oblique_style_is_not_italic(build):
    assert {face.italic for face in FontFace(build("slant")).listed()} == {False}


def test_the_weight_chooses_a_style_and_the_rest_is_thickened(build):
    fonts = FontCollection([FontFace(build(key)) for key in ("stat", "weights", "others", "curves")])
    regular, thickened, bold = (400, False, False), (400, False, True), (700, False, False)
    for family in ("Styles Stat", "Styles Curves"):
        assert [chosen(fonts, family, weight) for weight in (400, 550, 600, 601)] == [regular] * 2 + [thickened] * 2
        assert [chosen(fonts, family, weight) for weight in (625, 650, 699, 700)] == [bold] * 4
    assert chosen(fonts, "Styles Others", 400) == bold
    # TrueType styles of 500 and more never are, those with PostScript outlines whatever their weight.
    assert chosen(fonts, "Styles Stat", 900) == bold
    assert chosen(fonts, "Styles Curves", 900) == (700, False, True)
    assert chosen(fonts, "Styles Weights Light", 700) == (300, False, True)
    assert chosen(fonts, "Styles Weights Medium", 900) == (500, False, False)
    assert chosen(fonts, "Styles Curves SemiBold", 900) == (600, False, True)


def test_a_style_has_its_own_outlines_widths_and_metrics(build):
    """The A is as wide as 400 and what the weight adds: 50 for each 100."""
    plain, bold = (FontCollection([FontFace(build("stat"))]).resolve(request("Styles Stat", w)) for w in (400, 700))
    curves = FontCollection([FontFace(build("curves"))])
    curved = [curves.resolve(request("Styles Curves", weight)) for weight in (400, 700)]
    for regular, heavy in ((plain, bold), curved):
        assert (regular.design_advances[2], heavy.design_advances[2]) == (400, 550)
    # The cell of GDI stays that of the default design, but for PostScript outlines. GDI+ and lines follow the style.
    assert (plain.ascent, bold.ascent) == (800, 800)
    assert [face.ascent for face in curved] == [800, 830]


def test_the_ascent_of_gdi_plus_and_the_lines_are_those_of_the_style():
    with TTFont(BytesIO(FontFace.from_path(FONTS / "styles.ttf").listed()[1].face.data)) as font:
        moved = font["OS/2"].usWinAscent, font["post"].underlinePosition, font["OS/2"].yStrikeoutPosition
    with TTFont(FONTS / "styles.ttf") as font:
        usual = font["OS/2"].usWinAscent, font["post"].underlinePosition, font["OS/2"].yStrikeoutPosition
    assert all(one != other for one, other in zip(moved, usual, strict=True))


def test_gdi_plus_thickens_light_as_medium(build):
    """The A of 500 is as wide as 450, and its line keeps the widths of Light."""
    light, medium, bold = (
        next(entry.face for entry in FontFace(build("weights")).listed() if entry.weight == weight)
        for weight in (300, 500, 700)
    )
    assert (light.design_advances[2], light.thickened.design_advances[2]) == (350, 450)
    assert medium.thickened is medium and bold.thickened is bold
    curved = next(entry.face for entry in FontFace(build("curves")).listed() if entry.weight == 600)
    static = FontFace.from_path(FONTS / "layout.ttf")
    assert curved.thickened is curved and static.thickened is static


def test_a_static_font_comes_before_a_style_of_the_same_name(build):
    def rename(font):
        for name in ("fvar", "STAT", "gvar", "HVAR", "MVAR", "avar"):
            if name in font:
                del font[name]
        font["OS/2"].usWeightClass = 700

    data = build("stat")
    static = FontFace(edited(data, rename))
    for faces in ((static, FontFace(data)), (FontFace(data), static)):
        assert FontCollection(faces).resolve(request("Styles Stat", 700)) is static


@pytest.mark.parametrize("name", ["styles.ttf", "styles.otf"])
def test_positions_are_those_of_the_style(name):
    """The kerning of the two letters grows from 100 at 400 to 300 at 900."""

    def kerning(face):
        with face.tables() as font:
            return re.findall(r"-\d+", str(Positions(font, ("arab",)).lookups))

    faces = FontFace.from_path(FONTS / name).listed()
    assert {face.weight: kerning(face.face) for face in faces} == {
        weight: [str(min(-100, -100 - (weight - 400) * 2 // 5))] for weight in {face.weight for face in faces}
    }


@pytest.mark.parametrize("name", ["styles.ttf", "styles.otf"])
def test_a_collection_file_has_the_styles_of_each_font(build, tmp_path, name):
    path, stream = tmp_path / "fonts.ttc", BytesIO()
    with TTCollection() as collection:
        collection.fonts = [TTFont(FONTS / "layout.ttf"), TTFont(FONTS / name)]
        collection.save(stream)
    path.write_bytes(stream.getvalue())
    alone, second = FontFace.from_path(FONTS / name), FontFace(stream.getvalue(), index=1)
    assert [vars(style) for style in second.styles] == [vars(style) for style in alone.styles]
    fonts = SystemFontCollection(paths=[path])
    face = fonts.resolve(request(alone.family, 700))
    assert (face.family, face.weight, face.design_advances[2]) == (alone.family, 700, 550)


def test_the_host_has_the_styles_as_faces_of_their_own(build, tmp_path):
    path = tmp_path / "styles.ttf"
    path.write_bytes(build("stat"))
    fonts = SystemFontCollection(paths=[path])
    assert [(entry.family, entry.weight, entry.index) for entry in fonts.inventory] == [
        ("Styles Stat", 400, 1 << 16),
        ("Styles Stat Light", 300, 2 << 16),
        ("Styles Stat", 700, 3 << 16),
    ]
    assert chosen(fonts, "Styles Stat", 700) == (700, False, False)
    assert fonts.resolve(request("Styles Stat Light")).family == "Styles Stat Light"


@pytest.mark.parametrize("tag", ["fvar", "STAT"])
@pytest.mark.parametrize("size", [0, 3, 10, 21, 40])
def test_a_damaged_table_leaves_the_default_design(build, tag, size):
    def damage(font):
        table = DefaultTable(tag)
        table.data = font.getTableData(tag)[:size]
        font[tag] = table

    data = edited(build("stat"), damage)
    (face,) = FontFace(data).listed()
    assert (face.family, face.weight) == ("Styles Stat", 400)
    # So does an index that asks for one of its styles.
    assert FontFace(data, index=3 << 16).design_advances[2] == 400


@pytest.mark.parametrize("key, tag", [("stat", "gvar"), ("stat", "HVAR"), ("curves", "MVAR")])
def test_a_design_that_cannot_be_made_is_the_default_one(build, key, tag):
    def damage(font):
        table = DefaultTable(tag)
        table.data = font.getTableData(tag)[:9]
        font[tag] = table

    default = FontFace(edited(build(key), damage))
    bold = next(face for face in default.listed() if face.weight == 700).face
    assert (bold.family, bold.weight, bold.design_advances[2]) == (default.family, 700, 400)


def test_a_font_that_cannot_be_varied_is_read_as_before(build):
    face = FontFace.from_path(FONTS / "layout.ttf")
    assert (face.styles, face.listed()) == ((), (face,))
    assert FontFace(face.data, index=5 << 16).design_advances == face.design_advances
    # A number beyond the last instance.
    assert FontFace(build("stat"), index=9 << 16).design_advances[2] == 400


def test_a_style_can_be_copied_to_another_process():
    fonts = pickle.loads(pickle.dumps(FontCollection([FontFace.from_path(FONTS / "styles.ttf")])))
    assert chosen(fonts, DRAWN, 700) == (700, False, False)
    assert chosen(pickle.loads(pickle.dumps(fonts)), f"{DRAWN} Light", 400) == (300, False, False)


def test_fonts_that_a_file_carries_have_their_default_design_alone():
    (face,) = _named((FONTS / "styles.ttf").read_bytes(), 0)
    fonts = FontCollection().carrying([face])
    assert chosen(fonts, DRAWN, 700) == (400, False, True)


def test_there_is_an_end_to_the_names_looked_at(build):
    """65535 instances and as many names would take hours, and need few bytes."""

    def multiply(font):
        font["fvar"].instances *= 5000
        font["STAT"].table.AxisValueArray.AxisValue *= 1000

    data = edited(build("stat"), multiply)
    with TTFont(BytesIO(data)) as font:
        assert len(font["fvar"].instances) * len(font["STAT"].table.AxisValueArray.AxisValue) > COMPARED
        assert named_styles(font) == ()
