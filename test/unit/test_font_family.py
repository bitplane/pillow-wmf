"""Families whose fonts are files of their own, by what Windows answered for such files (the ``font-styles`` probe)."""

from dataclasses import replace

import pytest

from pillow_wmf import FontCollection, FontFace, Limits
from pillow_wmf.embedded_fonts import CarriedFont, FontReader
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.text_engine import Text, resolve
from pillow_wmf.font_family import FontNames
from pillow_wmf.system_fonts import SystemFontCollection

NAME = "Styles Made"


@pytest.fixture
def script(load_script):
    return load_script("style_font.py")


@pytest.fixture
def files(script):
    """Makes the files of a family from their weights, which are negative for italic ones, or names and weights."""

    def make(*weights, name=NAME, **more):
        made = []
        for weight in weights:
            own = script["member"](name, abs(weight), italic=weight < 0, **more)
            made.append(script["_bytes"](script["_master"](own, ())))
        return made

    return make


@pytest.fixture
def alike(script):
    """Makes files that have one name, whatever their weights."""

    def make(*weights, name=NAME):
        plain = script["member"](name, 400)
        return [script["_bytes"](script["_master"](replace(plain, weight=weight), ())) for weight in weights]

    return make


def collected(data):
    return FontCollection([FontFace(each) for each in data])


def designs(fonts, family):
    """What GDI+ draws in regular, bold, italic and bold italic: the weight of the design, with + where it is thickened
    and ++ where that makes it wider, and / where it is slanted."""
    result = []
    for style in range(4):
        font = Font(20.0, 0, style, family)
        text = Text(font, resolve(fonts, font)[1], (), None, 1.0, fonts)
        slope = "i" * text.drawn_face.italic
        weight = 2 * text.drawn_face.design_advances[2] - 400
        result.append(f"{weight}{slope}{'+' * (text.bold + text.wider)}{'/' * text.italic}")
    return result


@pytest.mark.parametrize(
    "weights, style, expected",
    [
        # The heaviest is thickened as a font of its own is, unless it is bold. The others are never wider or slanted.
        ((300, 400), "", ["400", "400++", "400/", "400++/"]),
        ((300, 400), " Light", ["300", "300+", "300/", "300+"]),
        ((400, 500), " Medium", ["500", "500++", "500/", "500++/"]),
        ((400, 600), "", ["400", "400+", "400/", "400+"]),
        ((400, 600), " SemiBold", ["600", "600", "600/", "600/"]),
        ((300, 400, 600, 700, 900), "", ["400", "700", "400/", "700/"]),
        ((300, 400, 600, 700, 900), " Light", ["300", "300+", "300/", "300+"]),
        ((300, 400, 600, 700, 900), " Black", ["900", "900", "900/", "900/"]),
        # A light font has no bold one made of it, though it be the only one.
        ((300,), " Light", ["300", "300+", "300/", "300+"]),
        # Italic files are each other's bold.
        ((400, -400, 600), "", ["400", "400+", "400i", "400i++"]),
        ((400, -400, 300, -300), " Light", ["300", "300+", "300i", "300i+"]),
        # Without a regular italic one the upright one is slanted, not the bold italic one.
        ((400, -700), "", ["400", "400++", "400/", "700i"]),
        ((400, -600), "", ["400", "400++", "400/", "400++/"]),
    ],
)
@pytest.mark.parametrize("postscript", [False, True])
def test_files_of_a_family_are_each_others_bold(files, weights, style, expected, postscript):
    assert designs(collected(files(*weights, postscript=postscript)), NAME + style) == expected


def test_all_collections_know_the_files_of_a_family(files, tmp_path):
    data = files(300, 400, 600)
    paths = [tmp_path / f"{number}.ttf" for number in range(3)]
    for path, each in zip(paths, data, strict=True):
        path.write_bytes(each)
    carried = FontReader().read(tuple(map(CarriedFont, data)), Limits()).faces
    host = SystemFontCollection(paths=paths)
    alone = SystemFontCollection(paths=paths[:2])
    for fonts in (
        collected(data),
        host,
        SystemFontCollection(paths=[]).carrying(carried),
        FontCollection([]).carrying(carried),
        alone.carrying(carried[2:]),
        collected(data[:2]).carrying(carried[2:]),
    ):
        assert designs(fonts, NAME) == ["400", "400+", "400/", "400+"]
        assert designs(fonts, NAME + " Light") == ["300", "300+", "300/", "300+"]
    # What a page carries changes no other's.
    assert designs(alone, NAME) == ["400", "400++", "400/", "400++/"]


def test_a_carried_font_adds_to_a_family_that_has_been_drawn(files):
    regular, bold = files(400, 600)
    fonts = collected([regular])
    assert designs(fonts, NAME)[1] == "400++"
    carried = FontReader().read((CarriedFont(bold),), Limits()).faces
    assert designs(fonts.carrying(carried), NAME)[1] == "400+"


def test_a_file_is_found_by_the_name_that_gdi_has_for_it(files, tmp_path):
    path = tmp_path / "light.ttf"
    path.write_bytes(files(300)[0])
    assert [face.family for face in SystemFontCollection(paths=[path]).inventory] == [f"{NAME} Light"]
    assert FontFace.from_path(path).family == f"{NAME} Light"
    carried = FontReader().read((CarriedFont(path.read_bytes()),), Limits()).faces
    assert [face.family for face in carried] == [f"{NAME} Light"]


@pytest.mark.parametrize(
    "weights, expected",
    [
        # The lightest that is not bold and the lightest that is.
        ((400, 600, 700), ["400", "600", "400/", "600/"]),
        ((700, 900), ["700", "700", "700/", "700/"]),
        # Bold is made of the heaviest, with the widths of the lightest.
        ((300, 400), ["300", "400++", "300/", "400++/"]),
        ((350, 400, 500), ["350", "500++", "350/", "500++/"]),
    ],
)
def test_fonts_of_one_name(alike, tmp_path, weights, expected):
    data = alike(*weights)
    paths = [tmp_path / f"{weight}.ttf" for weight in weights]
    for path, each in zip(paths, data, strict=True):
        path.write_bytes(each)
    for fonts in collected(data), collected(data[::-1]), SystemFontCollection(paths=paths):
        assert designs(fonts, NAME) == expected
        font = Font(20.0, 0, 1, NAME)
        face = Text(font, resolve(fonts, font)[1], (), None, 1.0, fonts).face
        heavy = int(expected[1].strip("+"))
        assert face.design_metrics.ascent == 760 + heavy // 10
        assert face.design_advances[2] == 200 + (weights[0] if "+" in expected[1] else heavy) // 2


@pytest.mark.parametrize("weight, wider", [(349, False), (350, True)])
def test_the_lightest_font_that_a_bold_one_is_made_of(alike, weight, wider):
    assert designs(collected(alike(weight)), NAME)[1].endswith("++") == wider


def test_a_default_design_that_no_style_stands_for_is_drawn_as_it_is(script, tmp_path):
    path = tmp_path / "others.ttf"
    path.write_bytes(script["style_font"]("others"))
    fonts = SystemFontCollection(paths=[path])
    assert designs(fonts, "Styles Others") == ["400", "700", "400/", "700/"]


def member(family, style="Regular", weight=400, width=5, selection=0x40):
    found = FontNames(family, style, weight, width, selection).member()
    return found.family, found.weight, found.width, found.slope


@pytest.mark.parametrize(
    "names, expected",
    [
        (("Styles", "Light"), ("styles", 300, 100, 0)),
        (("Styles", "Extra Light Italic"), ("styles", 200, 100, 2)),
        (("Styles", "Semi-Bold Oblique"), ("styles", 600, 100, 1)),
        (("Styles Condensed Black",), ("styles", 900, 75, 0)),
        (("Styles Light Caption",), ("styles caption", 300, 100, 0)),
        (("Styles", "Caption SemiBold"), ("styles caption", 600, 100, 0)),
        # Only the last of a kind, and never the word that a name begins with.
        (("Styles Light", "Bold"), ("styles light", 700, 100, 0)),
        (("Wide Styles",), ("wide styles", 400, 100, 0)),
        (("Black",), ("black", 400, 100, 0)),
        # What the name says comes before what the tables do.
        (("Styles SemiBold", "Regular", 400), ("styles", 600, 100, 0)),
        (("Styles Medium", "Regular", 400), ("styles", 400, 100, 0)),
        (("Styles Medium", "Regular", 600), ("styles", 600, 100, 0)),
        (("Styles Medium", "Regular", 300), ("styles", 500, 100, 0)),
        # Words that say nothing, in the name of the style alone.
        (("Styles", "Book"), ("styles", 400, 100, 0)),
        (("Styles Book",), ("styles book", 400, 100, 0)),
        (("Styles", "Text"), ("styles text", 400, 100, 0)),
        (("Styles SemiLight",), ("styles semilight", 400, 100, 0)),
        (("Styles", "Regular", 450, 3, 0x41), ("styles", 450, 75, 2)),
        (("Styles", "Regular", 450, 12, 0x240), ("styles", 450, 100, 1)),
    ],
)
def test_what_names_say_of_a_font(names, expected):
    assert member(*names) == expected


def test_the_typographic_names_come_before_those_of_gdi(script):
    make, build = script["member"], lambda styled: script["_bytes"](script["_master"](styled, ()))
    optic = make(NAME, 400)
    optic = replace(optic, names=optic.names | {21: f"{NAME} Caption", 22: "Regular"})
    apart = collected([build(optic), build(make(NAME, 600))])
    assert designs(apart, NAME)[1] == "400++"
    loose = [build(replace(make(NAME, weight), names={})) for weight in (400, 600)]
    assert designs(collected(loose), NAME)[1] == "400+"
