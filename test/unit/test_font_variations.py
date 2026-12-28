"""Named styles of variable fonts, by what GDI answered for the fonts of ``style_font.py`` (the ``font-styles`` probe)."""

import pickle
import re
import tracemalloc
from dataclasses import replace
from functools import partial
from io import BytesIO
from pathlib import Path
from struct import pack

import pytest
from fontTools.ttLib import TTCollection, TTFont
from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent
from fontTools.ttLib.tables.DefaultTable import DefaultTable
from fontTools.varLib.featureVars import addFeatureVariations

from pillow_wmf import FontCollection, FontFace, Limits
from pillow_wmf.carried_fonts import CarriedFont
from pillow_wmf.embedded_fonts import FontReader
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.text_engine import Text, resolve
from pillow_wmf.font_variations import COMPARED, compared, named_styles, styled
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
    for name in ("styles.ttf", "styles.otf", *script["WEIGHTS"], *script["DRAWN_BENT"]):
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
        # The nearest value names a place, so that several can have one name.
        (
            "range",
            [
                ("", 400, False),
                (" Middling", 500, False),
                (" Middling", 500, False),
                ("", 700, False),
                ("", 700, False),
            ],
        ),
        # A family need not have a regular style.
        ("others", [(" Light", 300, False), ("", 700, False)]),
        # Places outside of the axes are moved to their ends.
        ("far", [("", 400, False), (" Black", 900, False), (" Black", 900, False)]),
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


def test_of_two_styles_as_near_the_weight_the_first_is_chosen(build, tmp_path):
    path = tmp_path / "italic.ttf"
    path.write_bytes(build("italic"))
    for fonts in FontCollection([FontFace.from_path(path)]), SystemFontCollection(paths=[path]):
        assert [chosen(fonts, "Styles Italic", 550, italic)[:2] for italic in (0, 1)] == [(400, False), (400, True)]


@pytest.mark.parametrize("kind", ["truetype", "postscript"])
def test_a_font_of_one_weight_is_thickened_unless_it_says_it_is_bold(build, kind):
    """Whatever its weight, for a request of more than 150 above it."""
    asked = 550, 600, 700, 900, 1000
    for weight in (400, 450, 500, 550, 600, 650, 700, 800):
        face = FontFace(build(f"static-{kind}-{weight}"))
        assert [face.emboldened(each) for each in asked] == [each - weight > 150 for each in asked]
    for weight in (400, 550):
        assert not any(map(FontFace(build(f"static-{kind}-{weight}-flag")).emboldened, asked))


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


def designs(fonts, family):
    """What GDI+ draws in regular, bold, italic and bold italic: the weight of the A's design, with + where GDI+
    thickens it and ++ where that makes it wider, and / where it slants it; then the weight that its lines have. After
    it is a * where the B is not that of the default design, but of another width or slope."""
    result = []
    for style in range(4):
        font = Font(20.0, 0, style, family)
        text = Text(font, resolve(fonts, font)[1], (), None, 1.0, fonts)
        face, usual = text.drawn_face, text.drawn_face.default_design or text.drawn_face
        weight, line = 2 * face.design_advances[2] - 400, (text.face.design_metrics.ascent - 760) * 10
        drawn = f"{weight}{'*' * (face.design_advances[3] != usual.design_advances[3])}"
        result.append(f"{drawn}{'+' * (text.bold + text.wider)}{'/' * text.italic} {line}")
    return result


@pytest.mark.parametrize(
    "name, style, expected",
    [
        # No style is bold. The heaviest is thickened as any font is, the default design in place of the others.
        ("weights.ttf", "", ["400 400", "400++ 400", "400/ 400", "400++/ 400"]),
        ("weights.ttf", " Light", ["300 300", "400+ 300", "300/ 300", "400+ 300"]),
        # Here one is, so the default design is in place of all.
        ("weights.otf", "", ["400 400", "400+ 400", "400/ 400", "400+ 400"]),
        ("weights.otf", " Medium", ["500 500", "400+ 500", "500/ 500", "400+ 500"]),
        # The default design stands in for the italic one of a style that is bold.
        ("weights.otf", " SemiBold", ["600 600", "600 600", "400/ 600", "600/ 600"]),
        ("styles.ttf", " SemiBold", ["600 600", "600 600", "400/ 600", "600/ 600"]),
        ("styles.ttf", "", ["400 400", "700 700", "400/ 400", "700/ 700"]),
        # The default design is Light, and some styles have an italic one.
        ("italics.ttf", "", ["400 400", "300+ 400", "400* 400", "300+ 400"]),
        ("italics.ttf", " Medium", ["500 500", "300+ 500", "500/ 500", "300+ 500"]),
        ("italics.ttf", " SemiBold", ["600 600", "600 600", "300/ 600", "600* 600"]),
    ],
)
def test_the_designs_of_gdi_plus(name, style, expected):
    font = FontFace.from_path(FONTS / name)
    family = min((face.family for face in font.listed()), key=len)
    assert designs(FontCollection([font]), family + style) == expected


@pytest.mark.parametrize(
    "key, style, expected",
    [
        # The bold style is of another width.
        ("narrow", " Condensed", ["400* 400", "400*++ 400", "400*/ 400", "400*++/ 400"]),
        ("narrow", " Condensed Light", ["300* 300", "400+ 300", "300*/ 300", "400+ 300"]),
        # The medium one is heavier than the regular one, but not than the italic one.
        ("upright-medium", "", ["400 400", "400+ 400", "400* 400", "400*++ 400"]),
        ("upright-medium", " Medium", ["500 500", "500++ 500", "500/ 500", "500++/ 500"]),
        ("no-bold-italic", "", ["400 400", "700 700", "400* 400", "400*++ 400"]),
        ("no-italic", "", ["400 400", "700 700", "400/ 400", "700* 700"]),
        # Oblique styles are upright to GDI+, and slanted again.
        ("oblique", "", ["400 400", "400++ 400", "400/ 400", "400++/ 400"]),
        ("oblique", " Oblique", ["400* 400", "400*++ 400", "400*/ 400", "400*++/ 400"]),
        ("oblique", " Light", ["300 300", "400+ 300", "300/ 300", "400+ 300"]),
        ("slanted", " SemiBold", ["600 600", "600 600", "400/ 600", "600/ 600"]),
        # Bold begins above 500.
        ("step", "", ["400 400", "400+ 400", "400/ 400", "400+ 400"]),
        ("step", " Step", ["510 510", "510 510", "400/ 510", "510/ 510"]),
        # Of styles with one name it takes the lightest, and for bold the lightest that is bold, whatever their order.
        ("range", " Middling", ["500 500", "600 600", "500/ 500", "600/ 600"]),
        ("later", " Middling", ["500 500", "600 600", "500/ 500", "600/ 600"]),
        ("thrice", "", ["400 400", "700 700", "400/ 400", "700/ 700"]),
        ("thrice", " Middling", ["450 450", "600 600", "450/ 450", "600/ 600"]),
        # Both are bold, though the name stands for a weight that is not.
        ("limit", " Middling", ["540 540", "540 540", "400/ 540", "540/ 540"]),
        # The bold one is that of weight 682, whose name counts as Bold does. That of 726 does not.
        ("bent-fine", "", ["400 400", "790 790", "400/ 400", "790/ 790"]),
        ("bent-fine", " W444", ["476 480", "400+ 480", "476/ 480", "400+ 480"]),
        ("bent-fine", " W726", ["814 810", "814 810", "400/ 810", "814/ 810"]),
    ],
)
def test_the_styles_that_gdi_plus_takes_for_each_others_bold_and_italic(build, key, style, expected):
    font = FontFace(build(key))
    assert designs(FontCollection([font]), font.family + style) == expected


def test_gdi_plus_has_styles_near_regular_and_bold_in_the_family_of_these(build, tmp_path):
    """The rest have families of their own, even one that is called Bold."""

    def rename(font):
        for name in font["name"].names:
            if name.toUnicode() == "W842":
                name.string = "Bold"

    font = FontFace(edited(build("bent-fine"), rename))
    family, listed = font.family, {style.weight: style.listed_family("") for style in font.styles}
    assert [weight for weight, name in listed.items() if not name] == [400, 420, 682]
    assert (listed[373], listed[444], listed[726], listed[842]) == (" W373", " W444", " W726", " Bold")
    (tmp_path / "fine.ttf").write_bytes(font.data)
    for fonts in FontCollection([font]), SystemFontCollection(paths=[tmp_path / "fine.ttf"]):
        assert designs(fonts, family)[1] == "790 790"
        assert designs(fonts, f"{family} Bold")[0] == "872 870"
    # GDI+ knows no family of this name, though GDI does.
    assert resolve(fonts, Font(20.0, 0, 0, f"{family} W682"))[1].family != f"{family} W682"
    assert fonts.resolve(request(f"{family} W682")).weight == 682


@pytest.mark.parametrize(
    "key, family, expected",
    [
        # The names of a font without styles would say that these are the heavier and narrower ones of a family Styles.
        ("thin", "styles thin", {(100, 100.0, 0), (400, 100.0, 0), (700, 100.0, 0)}),
        (
            "italic",
            "styles italic",
            {(400, 100.0, 0), (700, 100.0, 0), (300, 100.0, 2), (400, 100.0, 2), (700, 100.0, 2)},
        ),
        # The place on the axis tells the weight, whatever has the name, and the nearest class the width.
        ("range", "styles range", {(weight, 100.0, 0) for weight in (400, 500, 600, 650, 700)}),
        ("others", "styles others", {(300, 100.0, 0), (700, 100.0, 0)}),
        (
            "width",
            "styles width",
            {(400, 100.0, 0), (700, 100.0, 0), (600, 200.0, 0), (300, 62.5, 0), (400, 62.5, 0), (700, 62.5, 0)},
        ),
    ],
)
def test_the_styles_are_in_the_family_that_directwrite_has_them_in(build, tmp_path, key, family, expected):
    path = tmp_path / "styles.ttf"
    path.write_bytes(build(key))
    installed = [entry.member for entry in SystemFontCollection(paths=[path]).inventory if entry.style]
    for members in [face.member for face in FontFace.from_path(path).listed()], installed:
        assert {member.family for member in members} == {family}
        assert {(member.weight, member.width, member.slope) for member in members} == expected


def test_the_host_has_the_same_designs_for_gdi_plus():
    fonts = SystemFontCollection(paths=[FONTS / "weights.otf"])
    family = "Pillow WMF Curved SemiBold"
    assert designs(fonts, family) == ["600 600", "600 600", "400/ 600", "600/ 600"]


@pytest.mark.parametrize(
    "weights, expected",
    [
        # Upright bold text has the default design, though a style is bold already.
        ((300, 500, 600), ["300* 300", "400+ 300", "300* 300", "600* 600"]),
        ((400, 700), ["400* 400", "400+ 400", "400* 400", "700* 700"]),
    ],
)
def test_a_variable_font_with_only_italic_styles(load_script, weights, expected):
    script = load_script("style_font.py")
    axes = script["WEIGHT"], script["ITALIC"]
    places = {"wght": [{"nominalValue": 400, "rangeMinValue": 100, "rangeMaxValue": 900, "name": "Regular"}]}
    places["ital"] = [script["plain"](0, "Roman"), {"value": 1, "name": "Italic"}]
    instances = {f"W{weight}": (weight, 1) for weight in weights}
    script["FONTS"]["sloped"] = script["Styled"]("Styles Sloped", instances, places, axes)
    assert designs(FontCollection([FontFace(script["style_font"]("sloped"))]), "Styles Sloped") == expected


@pytest.mark.parametrize("postscript", [False, True])
@pytest.mark.parametrize("weight, advance, ink", [(549, 475, (50, 180)), (599, 499, (50, 190))])
def test_places_on_an_axis_have_16_bits(load_script, postscript, weight, advance, ink):
    """Windows has these widths for the A. Rounded to 14 bits, as places are in the font, they are 474 and 500."""
    script = load_script("style_font.py")
    script["FONTS"]["fine"] = script["Styled"](
        "Styles Fine", {"Fine": (weight,)}, {"wght": script["weights"](300, 400, 700)}, postscript=postscript
    )
    face = FontCollection([FontFace(script["style_font"]("fine"))]).resolve(request("Styles Fine"))
    glyph = face.cmap[ord("A")]
    assert (face.design_advances[glyph], face.ink_spans[glyph]) == (advance, ink)


def test_points_that_a_font_leaves_out_move_by_whole_units(load_script):
    """The B's right corners, one named and one not, move by -59.999 and by 117.87. Windows cuts it for the other."""
    script = load_script("style_font.py")
    script["FONTS"]["cut"] = script["Styled"](
        "Styles Cut",
        {"Narrow": (80,), "Wide": (139.29,)},
        {"wdth": [{"value": 80, "name": "Narrow"}, {"value": 139.29, "name": "Wide"}]},
        axes=(script["WIDTH"],),
    )
    data = script["style_font"]("cut")
    corners = []
    for number in (1, 2):
        with TTFont(BytesIO(styled(data, number << 16)[0])) as font:
            corners.append([x for x, _ in font["glyf"][font.getBestCmap()[ord("B")]].coordinates][2:])
    assert corners == [[291, 290], [467, 468]]


def drawn(face):
    """The weights that the A has by its advance and by its ink, which in the fonts of the probe are the same."""
    glyph = face.cmap[ord("A")]
    left, right = face.ink_spans[glyph]
    return 2 * face.design_advances[glyph] - 400, 5 * (right - left) - 100


@pytest.mark.parametrize(
    "key, expected",
    [
        ("bent", {100: 100, 200: 300, 300: 366, 400: 400, 450: 488, 500: 574, 600: 750, 700: 800, 800: 850, 900: 900}),
        # Before the first place it goes on as after it, and beyond the last nothing is bent.
        (
            "bent-inner",
            {100: 300, 200: 334, 300: 366, 400: 400, 450: 488, 500: 574, 600: 750, 700: 700, 800: 800, 900: 900},
        ),
        (
            "bent-low",
            {100: 100, 200: 134, 300: 266, 400: 400, 450: 426, 500: 450, 600: 500, 700: 700, 800: 800, 900: 900},
        ),
        # The regular design is moved, by a map that says so or by one that does not say where it stays.
        (
            "bent-default",
            {100: 100, 200: 300, 300: 420, 400: 570, 450: 614, 500: 660, 600: 750, 700: 800, 800: 850, 900: 900},
        ),
        (
            "bent-moved",
            {100: 100, 200: 220, 300: 340, 400: 500, 450: 540, 500: 580, 600: 660, 700: 740, 800: 820, 900: 900},
        ),
        (
            "bent-short",
            {100: 250, 200: 300, 300: 350, 400: 400, 450: 430, 500: 460, 600: 520, 700: 580, 800: 640, 900: 700},
        ),
        (
            "bent-back",
            {100: 100, 200: 120, 300: 290, 400: 400, 450: 500, 500: 600, 600: 800, 700: 674, 800: 550, 900: 900},
        ),
    ],
)
@pytest.mark.parametrize("postscript", [False, True])
def test_the_places_of_styles_are_bent(load_script, key, expected, postscript):
    script = load_script("style_font.py")
    script["FONTS"]["test"] = replace(script["FONTS"][key], postscript=postscript)
    faces = {face.weight: face.face for face in FontFace(script["style_font"]("test")).listed()}
    for weight, bent in expected.items():
        assert drawn(faces[weight]) == (bent, pytest.approx(bent, abs=5)), weight
    # GDI+ thickens or slants this one where there is no other font for a style. It goes through the map as well.
    assert drawn(faces[900].default_design) == (expected[400], pytest.approx(expected[400], abs=5))


@pytest.mark.parametrize("key", ["bent-joint", "bent-joint-curves"])
def test_places_on_one_axis_do_not_move_those_on_another(build, key):
    """Version 2 of ``avar`` can say that they do. Windows draws what version 1 would."""
    font = FontFace(build(key))
    found = {(face.family.split(" PS")[-1].split("Joint")[-1], face.weight): face.face for face in font.listed()}
    usual = font.design_advances[font.cmap[ord("B")]]
    widths = {name: face.design_advances[face.cmap[ord("B")]] - usual for name, face in found.items()}
    assert widths == {("", 400): 0, ("", 700): 0, (" Condensed", 400): -192, (" Wide", 400): 157, (" Wide", 700): 157}
    assert {name: drawn(face)[0] for name, face in found.items() if name[1] == 700} == {
        ("", 700): 800,
        (" Wide", 700): 800,
    }


def test_a_map_of_one_place_bends_nothing(build):
    """GDI makes something else of it at each weight, and GDI+ refuses the font."""
    assert [drawn(face.face)[0] for face in FontFace(build("bent-lone")).listed()] == [
        400,
        100,
        200,
        300,
        450,
        500,
        600,
        700,
        800,
        900,
    ]


def test_advances_are_those_that_the_font_says_and_not_those_of_the_outlines(build):
    faces = {face.weight: face.face for face in FontFace(build("apart")).listed()}
    assert {weight: drawn(face) for weight, face in faces.items()} == {
        400: (400, 400),
        600: (800, 600),
        700: (1000, 700),
    }


@pytest.mark.parametrize(
    "key, expected",
    [
        ("cells", {100: (770, 240), 400: (800, 200), 900: (830, 170)}),
        ("bent-curves", {100: (800, 200), 300: (800, 200), 500: (817, 200), 700: (840, 200)}),
    ],
)
def test_the_cell_of_a_postscript_style_is_no_lower_than_the_em(build, key, expected):
    faces = {face.weight: face.face for face in FontFace(build(key)).listed()}
    assert {weight: (faces[weight].ascent, faces[weight].descent) for weight in expected} == expected


def test_a_font_of_one_design_is_thickened_and_slanted_as_it_is(build):
    fonts = FontCollection([FontFace(build("fvar")), FontFace.from_path(FONTS / "weight-500.ttf")])
    assert designs(fonts, "Styles Fvar") == ["400 400", "400++ 400", "400/ 400", "400++/ 400"]
    assert designs(fonts, "Pillow WMF Weight 500") == ["500 500", "500++ 500", "500/ 500", "500++/ 500"]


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
    """The kerning of the two letters grows from 100 at 400 to 300 at 900, by a change that is kept apart."""

    def kerning(face):
        with face.tables() as font:
            return re.findall(r"\((-\d+), None, (-?\d+)\)", str(Positions(font, ("arab",)).lookups))

    faces = FontFace.from_path(FONTS / name).listed()
    assert {face.weight: kerning(face.face) for face in faces} == {
        weight: [("-100", str(min(0, (400 - weight) * 2 // 5)))] for weight in {face.weight for face in faces}
    }


def test_a_cell_becomes_an_em_by_that_of_the_style():
    """The bold cell is 1030 high, not 1000. Its average width is still that of the regular design."""
    for name in ("styles.ttf", "styles.otf"):
        faces = {face.weight: face.face for face in FontFace.from_path(FONTS / name).listed()}
        assert [round(float(faces[weight].em_height(103)), 2) for weight in (400, 700)] == [103, 100]
        assert faces[700].em_height(-103) == 103
        assert faces[400].average_width == faces[700].average_width


def test_features_that_depend_on_the_design_are_those_of_the_style(build):
    """In bold the B stands for the A, and in light the C."""

    def vary(font):
        ranges = [([{"wght": (0.4, 1)}], {"A": "B"}), ([{"wght": (-1, -0.1)}], {"A": "C"})]
        addFeatureVariations(font, ranges, featureTag="rclt")

    data = edited(build("stat"), vary)
    found = {}
    for face in FontFace(data).listed():
        with TTFont(BytesIO(face.face.data)) as font:
            table = font["GSUB"].table
            lookups = {number for each in table.FeatureList.FeatureRecord for number in each.Feature.LookupListIndex}
            found[face.weight] = [table.LookupList.Lookup[number].SubTable[0].mapping for number in lookups]
    assert found == {400: [], 300: [{"A": "C"}], 700: [{"A": "B"}]}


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


@pytest.mark.parametrize(
    "key, tag", [("stat", "gvar"), ("stat", "HVAR"), ("bent", "avar"), ("curves", "HVAR"), ("curves", "MVAR")]
)
def test_a_design_that_cannot_be_made_is_the_default_one(build, key, tag):
    def damage(font):
        table = DefaultTable(tag)
        table.data = font.getTableData(tag)[:9]
        font[tag] = table

    default = FontFace(edited(build(key), damage))
    bold = next(face for face in default.listed() if face.weight == 700).face
    assert (bold.family, bold.weight, bold.design_advances[2]) == (default.family, 700, 400)


def test_a_design_that_freetype_does_not_take_is_the_default_one():
    data = bytearray((FONTS / "styles.otf").read_bytes())
    with TTFont(BytesIO(data)) as font:
        at = font.reader.tables["CFF2"].offset
    # The list of the regions that its outlines change in is past the end.
    data[at + 23] = 1
    default = FontFace(bytes(data))
    bold = next(face for face in default.listed() if face.weight == 700).face
    assert (bold.weight, bold.index, bold.data) == (700, 0, default.data)


def test_a_font_with_a_glyph_that_includes_itself_has_its_default_design(build):
    def include(font):
        glyph = font["glyf"][font.getGlyphName(3)] = Glyph()
        part = GlyphComponent()
        part.glyphName, part.x, part.y, part.flags = font.getGlyphName(3), 0, 0, 0
        glyph.numberOfContours, glyph.components = -1, [part]
        glyph.xMin = glyph.yMin = glyph.xMax = glyph.yMax = 0

    font = TTFont(BytesIO(build("stat")), recalcBBoxes=False)
    include(font)
    del font["gvar"].variations[font.getGlyphName(3)]
    stream = BytesIO()
    font.save(stream)
    default = FontFace(stream.getvalue())
    assert default.listed()[-1].face.data == default.data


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


def carried(*fonts, reader=None, unstyled=0, **limits):
    """The faces that a page has from fonts in its file, so many of them without their styles."""
    found = (reader or FontReader()).read(fonts, Limits(**limits))
    assert len(found.left_out) == unstyled
    return found


def in_file(name):
    return CarriedFont((FONTS / name).read_bytes())


def changing(data, points, changes):
    """A font whose one glyph changes so many times, each time at one of its many points."""
    outline = pack(">7H", 1, 0, 0, 0, 0, points - 1, 0)
    outline += b"".join(bytes((0x39, min(points - at, 256) - 1)) for at in range(0, points, 256))
    header = pack(">2H", changes, 4 + 6 * changes)
    variations = header + pack(">2Hh", 7, 0xA000, 0x4000) * changes + b"\1\0\1\0\1\0\1" * changes

    def change(font):
        glyphs = font.getTableData("maxp")[4:6]
        after = int.from_bytes(glyphs) - 2
        tables = {
            "glyf": outline,
            "loca": pack(f">{after + 3}I", 0, 0, 0, *[len(outline)] * after),
            "head": font.getTableData("head")[:50] + b"\0\1\0\0",
            "maxp": font.getTableData("maxp")[:6] + b"\xff" * 4 + font.getTableData("maxp")[10:],
            "gvar": pack(">4HI2sHI", 1, 0, 1, 0, 0, glyphs, 1, 20 + 4 * (after + 3))
            + pack(f">{after + 3}I", 0, 0, 0, *[len(variations)] * after)
            + variations,
        }
        for tag, table in tables.items():
            font[tag] = DefaultTable(tag)
            font[tag].data = table

    return CarriedFont(edited(data, change))


@pytest.mark.parametrize("collection", [FontCollection, partial(SystemFontCollection, paths=[])])
def test_fonts_that_a_file_carries_have_their_named_styles(collection):
    found = carried(*(in_file(name) for name in ("styles.ttf", "styles.otf")))
    fonts = found.over(collection())
    for family in (DRAWN, "Pillow WMF CFF2 Styles"):
        assert chosen(fonts, family, 700) == (700, False, False)
    assert chosen(fonts, f"{DRAWN} Light", 700) == (300, False, True)
    # From 500 on GDI does not embolden those of a TrueType font.
    assert chosen(fonts, f"{DRAWN} Medium", 700) == (500, False, False)


def test_styles_that_take_too_long_are_left_out_of_a_file(build):
    """The 56 KB would take some minutes for each style. No limit is met, as the default design can be drawn."""
    font = changing(build("stat"), 50000, 4000)
    found = carried(font, unstyled=1)
    (face,), (report,) = found.faces, found.left_out
    assert (face.styles, face.listed(), face.weight) == ((), (face,), 400)
    assert report.requested == report.selected == face.family
    assert report.reason == "styles of a font in the file left out: they would take too long to make"
    assert len(carried(font, max_geometry_points=10**8, max_bytes=1 << 31).faces[0].styles) == 3
    # Fewer changes take as little time as those of other fonts, and all of them are made.
    (face,) = carried(changing(build("stat"), 50000, 4)).faces
    assert face.design(3).data != face.data


def test_the_fonts_of_a_page_have_their_styles_in_order():
    """What is left for the later ones does not depend on the page, nor on what has been drawn."""
    first, second = in_file("styles.ttf"), in_file("styles.otf")
    limits = {"max_geometry_points": 9000}
    reader = FontReader()
    for _ in range(2):
        assert [len(face.styles) for face in carried(second, reader=reader, **limits).faces] == [3]
        found = carried(first, second, reader=reader, unstyled=1, **limits)
        assert [len(face.styles) for face in found.faces] == [7, 0]
        assert [len(face.styles) for face in carried(first, second, reader=reader).faces] == [7, 3]


def test_a_style_is_made_once_for_all_pages_and_names():
    data, other = in_file("styles.ttf"), in_file("styles.otf")
    named = CarriedFont(edited(data.data, lambda font: font["name"].setName("Another Name", 1, 3, 1, 0x40C)))
    reader = FontReader()
    faces = [*carried(named, reader=reader).faces, *carried(named, other, reader=reader).faces[:2]]
    assert [face.family for face in faces] == [DRAWN, "Another Name"] * 2
    assert len({id(face.design(2)) for face in faces}) == 1


def test_a_font_in_a_file_whose_variations_are_damaged_has_its_default_design(build):
    def damage(font):
        font["gvar"] = DefaultTable("gvar")
        font["gvar"].data = b"\0\1"

    found = carried(CarriedFont(edited(build("stat"), damage)), unstyled=1)
    (face,), (report,) = found.faces, found.left_out
    assert (face.styles, face.design_advances[2]) == ((), 400)
    assert report.reason.startswith("styles of a font in the file left out: The font cannot be read")


def test_there_is_an_end_to_the_names_looked_at(build):
    """65535 instances and as many names would take hours, and need few bytes."""

    def multiply(font):
        font["fvar"].instances *= 5000
        font["STAT"].table.AxisValueArray.AxisValue *= 1000

    data = edited(build("stat"), multiply)
    with TTFont(BytesIO(data)) as font:
        assert compared(font) > COMPARED
        assert named_styles(font) == ()


def test_there_is_an_end_to_the_places_that_names_share(build):
    """Each name may be that of thousands of places, and all of them the same ones."""

    def share(font):
        names = pack(">4H", 4, 5000, 0, 2) + pack(">Hi", 0, 0) * 5000
        axes = pack(">4s2H", b"wght", 256, 0)
        table = DefaultTable("STAT")
        table.data = pack(">4HIHIH", 1, 2, 8, 1, 20, 400, 20 + len(axes), 2) + axes + pack(">H", 800) * 400 + names
        font["STAT"] = table

    data = edited(build("stat"), share)
    tracemalloc.start()
    with TTFont(BytesIO(data)) as font:
        assert named_styles(font) == ()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 1 << 23
