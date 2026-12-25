"""Families whose fonts are files of their own, by what Windows answered for such files (the ``font-styles`` probe)."""

from dataclasses import replace

import pytest

from pillow_wmf import FontCollection, FontFace, Limits
from pillow_wmf.carried_fonts import CarriedFont
from pillow_wmf.embedded_fonts import FontReader
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.text_engine import Text, resolve
from pillow_wmf.font_family import FontNames
from pillow_wmf.objects import FontRequest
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
    """Makes files that have one name, whatever their weights, which are negative for italic ones."""

    def make(*weights, name=NAME):
        plain = [script["member"](name, 400, italic=weight < 0) for weight in weights]
        fonts = [replace(each, weight=abs(weight)) for each, weight in zip(plain, weights, strict=True)]
        return [script["_bytes"](script["_master"](font, ())) for font in fonts]

    return make


@pytest.fixture
def stretched(script):
    """Makes files that have one name from weights, negative for sloped ones, and width classes. A B is as wide as its
    font."""

    def make(*members, selection=1, name=NAME):
        result = []
        for each in members:
            weight, width = each if isinstance(each, tuple) else (each, 5)
            own = script["member"](name, 400, italic=weight < 0)
            own = replace(own, weight=abs(weight), width=width, selection=selection if weight < 0 else 0x40)
            font = script["_master"](own, ())
            font["hmtx"]["B"] = 100 * width, 50
            result.append(script["_bytes"](font))
        return result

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
        result.append(f"{weight}{slope}{'+' * text.bold * (1 + text.wider)}{'/' * text.italic}")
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
        # Bold is made of the heaviest, with the widths of the lightest, unless both are too light.
        ((300, 400), ["300", "400++", "300/", "400++/"]),
        ((350, 400, 500), ["350", "500++", "350/", "500++/"]),
        ((100, 200), ["100", "100+", "100/", "100+"]),
        ((100, 900), ["100", "900", "100/", "900/"]),
        ((900, 950), ["900", "900", "900/", "900/"]),
        ((500, 510), ["500", "510", "500/", "510/"]),
        ((540, 560), ["540", "540", "540/", "540/"]),
        # The slant comes before the weight.
        ((100, 900, -130, -930), ["100", "900", "130i", "930i"]),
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


def kinds(fonts, family=NAME):
    """What GDI+ draws in the four styles: as in ``designs``, with the width class of the font after an @ unless that is
    the normal one, and in brackets the font that lines are measured with where that is another."""
    result = []
    for style, design in enumerate(designs(fonts, family)):
        font = Font(20.0, 0, style, family)
        text = Text(font, resolve(fonts, font)[1], (), None, 1.0, fonts)
        weight, width = (
            [value(face) for face in (text.drawn_face, text.face)]
            for value in (lambda face: face.member.weight, lambda face: face.design_advances[3] // 100)
        )
        result.append(design + f"@{width[0]}" * (width[0] != 5))
        if (weight[0], width[0]) != (weight[1], width[1]):
            result[-1] += f" ({weight[1]}" + f"@{width[1]}" * (width[1] != 5) + ")"
    return result


@pytest.mark.parametrize(
    "members, expected",
    [
        # The lightest and the lightest bold one, whatever their widths.
        ((400, 500, (800, 3)), ["400", "800@3", "400/", "800/@3"]),
        ((400, 600, (550, 3)), ["400", "550@3", "400/", "550/@3"]),
        ((400, (700, 1), (600, 9)), ["400", "600@9", "400/", "600/@9"]),
        # Of one weight the normal width comes first, then a narrower one.
        ((400, (600, 3), (600, 7)), ["400", "600@3", "400/", "600/@3"]),
        ((400, (400, 3), (400, 7)), ["400", "400++", "400/", "400++/"]),
        (((400, 3), (400, 7)), ["400@3", "400++@3", "400/@3", "400++/@3"]),
        # So it is with those that are made bold, of which there is one for each width that is not too light.
        (((300, 3), 400), ["300@3", "400++ (300@3)", "300/@3", "400++/ (300@3)"]),
        (((400, 7), 300), ["300", "400++@7 (300)", "300/", "400++/@7 (300)"]),
        (((500, 3), 400), ["400", "400++", "400/", "400++/"]),
        # Italic ones of another width are as good.
        ((400, (-400, 3)), ["400", "400++", "400i@3", "400i++@3"]),
        ((400, (-300, 3), -400), ["400", "400++", "300i@3", "400i++ (300@3)"]),
        ((400, -400, (600, 3)), ["400", "600@3", "400i", "400i++"]),
        ((400, (700, 3), -700), ["400", "700@3", "400/", "700i"]),
        ((400, (600, 3), -400, (-700, 3)), ["400", "600@3", "400i", "700i@3"]),
    ],
)
def test_fonts_of_one_name_in_several_widths(stretched, tmp_path, members, expected):
    data = stretched(*members)
    paths = [tmp_path / f"{number}.ttf" for number in range(len(data))]
    for path, each in zip(paths, data, strict=True):
        path.write_bytes(each)
    carried = FontReader().read(tuple(map(CarriedFont, data)), Limits()).faces
    for fonts in (
        collected(data),
        collected(data[::-1]),
        SystemFontCollection(paths=paths),
        FontCollection([]).carrying(carried),
    ):
        assert kinds(fonts) == expected


@pytest.mark.parametrize(
    "members, expected",
    [
        # Bold text has the lightest one, thickened though another is bold already.
        ((-300, -600), ["300i", "300i+", "300i", "600i"]),
        ((-400, -500), ["400i", "400i+", "400i", "500i++ (400)"]),
        ((-500, -550), ["500i", "500i+", "500i", "550i"]),
        ((-300,), ["300i", "300i+", "300i", "300i+"]),
        ((-600, -800), ["600i"] * 4),
        # A regular one is italic rather than bold, a bold one upright, and an italic one regular rather than bold.
        ((500, -300, -600), ["500", "500++", "300i", "600i"]),
        ((700, -300), ["300i", "700", "300i", "700/"]),
        ((700, -300, -600), ["300i", "700", "300i", "600i"]),
        ((300, -700), ["300", "300+", "300/", "700i"]),
        ((600, 800, -400), ["400i", "600", "400i", "400i++"]),
        ((400, 600, -700), ["400", "600", "400/", "700i"]),
    ],
)
def test_fonts_of_one_name_that_are_italic(stretched, tmp_path, members, expected):
    data = stretched(*members)
    paths = [tmp_path / f"{number}.ttf" for number in range(len(data))]
    for path, each in zip(paths, data, strict=True):
        path.write_bytes(each)
    for fonts in collected(data), collected(data[::-1]), SystemFontCollection(paths=paths):
        assert kinds(fonts) == expected


def test_oblique_fonts_of_one_name_are_as_italic_ones(stretched):
    assert kinds(collected(stretched(-300, -600, selection=0x200))) == ["300", "300+", "300", "600"]


def test_gdi_takes_the_first_width_of_a_weight(stretched, tmp_path):
    data = stretched((400, 7), (400, 3), 400)
    for order in (0, 1, 2), (1, 2, 0), (2, 0, 1):
        face = collected([data[number] for number in order]).resolve(FontRequest(height=-20, face_name=NAME))
        assert face.design_advances[3] == 100 * (7, 3, 5)[order[0]]
    # Which of the host's fonts was installed first is unknown. The normal width is taken, then a narrower one.
    paths = [tmp_path / f"{number}.ttf" for number in range(3)]
    for path, each in zip(paths, data, strict=True):
        path.write_bytes(each)
    for count, width in (3, 5), (2, 3):
        fonts = SystemFontCollection(paths=paths[:count])
        assert fonts.resolve(FontRequest(height=-20, face_name=NAME)).design_advances[3] == 100 * width
    with pytest.raises(ValueError, match="Ambiguous"):
        collected([data[0], *stretched((400, 7))])


@pytest.mark.parametrize(
    "weights, asked",
    [
        # Those as far from the weight, or as far but for a fraction of the mapper's units.
        ((-600, -800), 700),
        ((600, 800), 700),
        ((300, 500), 400),
        ((-300, -500, -700), 400),
        ((300, 500, 700), 600),
        ((599, 800), 700),
    ],
)
def test_gdi_takes_the_first_of_fonts_as_near(stretched, weights, asked):
    near = sorted(weights, key=lambda weight: abs(abs(weight) - asked))[:2]
    for order in weights, weights[::-1]:
        fonts = collected(stretched(*order))
        first = next(weight for weight in order if weight in near)
        for italic in False, True:
            face = fonts.resolve(FontRequest(height=-20, weight=asked, italic=italic, face_name=NAME))
            assert (face.weight, face.italic) == (abs(first), first < 0)


def test_gdi_lists_the_usual_fonts_in_one_order(files, tmp_path):
    """At 550 a regular and a bold font are as near. Windows' own fonts are listed as regular, bold, bold italic and
    italic ones."""
    data = files(400, 700, -400, -700)
    names = "d", "c", "a", "b"
    paths = [tmp_path / f"{name}.ttf" for name in names]
    for path, each in zip(paths, data, strict=True):
        path.write_bytes(each)
    for fonts in collected(data), collected(data[::-1]), SystemFontCollection(paths=paths):
        drawn = [
            fonts.resolve(FontRequest(height=-20, weight=550, italic=italic, face_name=NAME))
            for italic in (False, True)
        ]
        assert [(face.weight, face.italic) for face in drawn] == [(400, False), (700, True)]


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
        (("Styles Medium", "Regular", 325), ("styles", 500, 100, 0)),
        # That of the tables is near enough, or not one that fonts have for want of a better.
        (("Styles Medium", "Regular", 350), ("styles", 350, 100, 0)),
        (("Styles Medium", "Regular", 399), ("styles", 399, 100, 0)),
        (("Styles Bold", "Regular", 549), ("styles", 549, 100, 0)),
        (("Styles Bold", "Regular", 500), ("styles", 700, 100, 0)),
        (("Styles Black", "Regular", 700), ("styles", 900, 100, 0)),
        (("Styles SemiBold", "Regular", 800), ("styles", 800, 100, 0)),
        (("Styles Narrow", "Regular", 400, 3), ("styles", 400, 75, 0)),
        (("Styles Condensed", "Regular", 400, 6), ("styles", 400, 75, 0)),
        (("Styles", "Regular", 7), ("styles", 700, 100, 0)),
        (("Styles", "Regular", 1000), ("styles", 999, 100, 0)),
        # Of slopes the last word counts, of weights and widths the one that is looked for first.
        (("Styles Italic Oblique",), ("styles italic", 400, 100, 1)),
        (("Styles Oblique Italic",), ("styles oblique", 400, 100, 2)),
        (("Styles Light Bold",), ("styles light", 700, 100, 0)),
        (("Styles Extra Light Bold",), ("styles bold", 200, 100, 0)),
        (("Styles Heavy Black",), ("styles heavy", 900, 100, 0)),
        (("Styles Black Heavy",), ("styles black", 900, 100, 0)),
        (("Styles Wide Condensed",), ("styles condensed", 400, 112.5, 0)),
        (("Styles Semi--Bold",), ("styles", 600, 100, 0)),
        (("Styles Boldface",), ("styles", 700, 100, 0)),
        # Numbers of styles that fit.
        (("Styles", "46 Light Italic", 300, 5, 1), ("styles", 300, 100, 2)),
        (("Styles", "45 Bold", 700), ("styles 45", 700, 100, 0)),
        (("Styles", "57 Condensed"), ("styles", 400, 75, 0)),
        (("Styles", "431 Basic Italic", 400, 5, 1), ("styles basic", 400, 100, 2)),
        # Words that say nothing, in the name of the style alone.
        (("Styles", "Book"), ("styles", 400, 100, 0)),
        (("Styles Book",), ("styles book", 400, 100, 0)),
        (("Styles", "Text"), ("styles text", 400, 100, 0)),
        (("Styles SemiLight",), ("styles semilight", 400, 100, 0)),
        (("Styles", "Regular", 450, 3, 0x41), ("styles", 450, 75, 2)),
        (("Styles", "Regular", 450, 10, 0x240), ("styles", 450, 200, 1)),
    ],
)
def test_what_names_say_of_a_font(names, expected):
    assert member(*names) == expected


@pytest.fixture
def named(script):
    """What the entries of a ``name`` table and the classes make of a font."""

    def read(entries, weight=400, selection=0x40, language=0x409):
        own = script["Styled"](entries[1], {}, axes=(), names=entries, weight=weight, selection=selection)
        font = script["_master"](own, ())
        for entry in font["name"].names:
            if entry.platformID == 3:
                entry.langID = language
        found = FontNames.read(font).member()
        return found.family, found.weight, found.slope

    return read


@pytest.mark.parametrize(
    "style, weight, expected",
    [
        ("L", 400, ("styles", 300, 0)),
        ("l", 300, ("styles", 300, 0)),
        ("L", 450, ("styles l", 450, 0)),
        ("W3", 400, ("styles", 300, 0)),
        ("W3", 500, ("styles w3", 500, 0)),
        ("W45", 45, ("styles", 45, 0)),
        ("Pro W3", 300, ("styles pro", 300, 0)),
        ("L Italic", 300, ("styles", 300, 2)),
        ("DB", 600, ("styles db", 600, 0)),
    ],
)
def test_letters_of_a_weight(named, style, weight, expected):
    assert named({1: f"Styles {style}", 2: "Regular", 16: "Styles", 17: style}, weight) == expected


def test_letters_count_where_all_names_agree(named):
    assert named({1: "Styles L", 2: "Regular"}, 300) == ("styles l", 300, 0)
    assert named({1: "Styles Pro W3", 2: "Regular", 16: "Styles", 17: "W3"}, 300) == ("styles w3", 300, 0)


@pytest.mark.parametrize(
    "more, options, expected",
    [
        ({}, {}, ("styles", 300, 0)),
        # The flag for a family that differs in nothing but weight, width and slope, and the entries for one.
        ({}, {"selection": 0x140}, ("styles light", 400, 0)),
        ({21: "Styles Caption", 22: "Light"}, {}, ("styles caption", 400, 0)),
        ({21: "Styles Caption"}, {}, ("styles", 300, 0)),
        ({22: "Light"}, {}, ("styles", 300, 0)),
        # Names in Japanese say nothing.
        ({}, {"language": 0x411}, ("styles light", 400, 0)),
    ],
)
def test_names_that_are_left_alone(named, more, options, expected):
    assert named({1: "Styles Light", 2: "Regular"} | more, **options) == expected


@pytest.mark.parametrize(
    "family, expected",
    [
        # What DirectWrite made bold is nearer to bold italic than the oblique font, and GDI+ slants it alone.
        ("Slope", ["400", "400++", "400/", "400/"]),
        ("Slope Oblique", ["400", "400+", "400", "400++"]),
        ("Slope Bold Italic", ["400", "400", "400", "400"]),
        ("Words", ["400", "400+", "400/", "400+/"]),
        # DirectWrite makes a bold oblique font, though the family has one.
        ("Both", ["400", "400++", "400/", "400++/"]),
        # The one that it makes of the upright font is nearer than the italic one, which has a semibold one beside it.
        ("Tilt", ["400", "400++", "400i", "400++/"]),
        ("Lean", ["400", "400++", "400/", "400++/"]),
        ("Width Condensed", ["600", "600", "600/", "600/"]),
    ],
)
def test_families_whose_names_contradict_their_tables(script, tmp_path, family, expected):
    paths = [script["FOLDER"] / name for name in script["CONTRARY"]]
    carried = FontReader().read(tuple(CarriedFont(path.read_bytes()) for path in paths), Limits()).faces
    for fonts in (
        collected(path.read_bytes() for path in paths),
        SystemFontCollection(paths=paths),
        SystemFontCollection(paths=[]).carrying(carried),
        collected(path.read_bytes() for path in paths[::2]).carrying(carried[1::2]),
    ):
        assert designs(fonts, f"Pillow WMF {family}") == expected


@pytest.mark.parametrize(
    "members, expected",
    [
        # GDI+ takes a bold font before a sloped one, however near that is.
        ([("", 500, 0x40), (" Oblique", 550, 0x40)], ["500", "500++", "500/", "500/"]),
        # Even before an italic file.
        (
            [("", 400, 0x40), ("", 400, 1), (" SemiBold Italic", 400, 0x40), (" Oblique", 400, 0x40)],
            ["400", "400++", "400i", "400/"],
        ),
        # Only an oblique font that DirectWrite made bold is in the way of a bold oblique one.
        ([("", 400, 0x40), (" Oblique", 555, 0x40)], ["400", "400++", "400/", "400++/"]),
        ([("", 400, 0x40), (" Oblique", 345, 0x40)], ["400", "400++", "400/", "400++/"]),
    ],
)
def test_what_comes_first_for_bold_italic(script, members, expected):
    data = []
    for face, weight, selection in members:
        entries = {2: "Italic" if selection & 1 else "Regular"}
        own = script["Styled"](NAME + face, {}, axes=(), names=entries, weight=weight, selection=selection)
        data.append(script["_bytes"](script["_master"](own, ())))
    assert designs(collected(data), NAME) == expected


def test_lines_are_as_wide_as_the_bold_font_that_is_slanted_alone(script):
    fonts = collected((script["FOLDER"] / name).read_bytes() for name in script["CONTRARY"])
    font = Font(20.0, 0, 3, "Pillow WMF Slope")
    text = Text(font, resolve(fonts, font)[1], (), None, 1.0, fonts)
    assert (text.bold, text.italic, text.wider, text.drawn_wider) == (False, True, True, False)


@pytest.mark.parametrize(
    "weights, expected",
    [
        # What is slanted has a /, and what is thickened a +. An italic font is taken for its weight, too.
        ((400, -400, 700), {400: "400", 700: "700", -400: "400i", -700: "700/"}),
        ((400, 700, -700), {400: "400", 700: "700", -400: "400/", -700: "700i"}),
        ((400, -700), {400: "400", 700: "700i", -400: "400/", -700: "700i"}),
        ((400, -500), {400: "400", 700: "500i+", -400: "400/", -700: "500i+"}),
        ((400, -500, 700), {400: "400", 700: "700", -400: "400/", -700: "700/"}),
        ((400, -630), {500: "400", 600: "630i", 900: "630i+", -500: "400/", -600: "630i"}),
        ((100, -130, 900, -930), {100: "100", 400: "130i+", 600: "900", -100: "100/", -400: "130i+", -700: "900/"}),
    ],
)
def test_gdi_goes_by_the_weight_before_the_slant(alike, tmp_path, weights, expected):
    data = alike(*weights)
    paths = [tmp_path / f"{weight}.ttf" for weight in weights]
    for path, each in zip(paths, data, strict=True):
        path.write_bytes(each)
    for fonts in collected(data), SystemFontCollection(paths=paths):
        for asked, drawn in expected.items():
            face = fonts.resolve(FontRequest(height=-20, weight=abs(asked), italic=asked < 0, face_name=NAME))
            made = f"{face.weight}{'i' * face.italic}{'+' * face.emboldened(abs(asked))}{'/' * (asked < 0 and not face.italic)}"
            assert made == drawn, asked
