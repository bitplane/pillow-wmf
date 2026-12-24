"""Named styles of variable fonts, by what GDI answered for the fonts of ``style_font.py`` (the ``font-styles`` probe)."""

import pickle
import re
import tracemalloc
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
from pillow_wmf.embedded_fonts import CarriedFont, FontReader
from pillow_wmf.font_variations import COMPARED, compared, named_styles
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
    for name in ("styles.ttf", "styles.otf", *script["WEIGHTS"]):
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


@pytest.mark.parametrize("name", ["weights.ttf", "weights.otf"])
def test_gdi_plus_thickens_the_default_design_in_place_of_a_style(name):
    """The A of 400 is as wide as 400, that of Light as 350. A TrueType style of that design is thickened itself."""
    faces = {entry.weight: entry.face for entry in FontFace.from_path(FONTS / name).listed()}
    assert (faces[300].design_advances[2], faces[300].thickened.design_advances[2]) == (350, 400)
    assert (faces[400].thickened is faces[400]) == name.endswith("ttf")
    static = FontFace.from_path(FONTS / "weight-500.ttf")
    assert static.thickened is static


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


@pytest.mark.parametrize("key, tag", [("stat", "gvar"), ("curves", "HVAR"), ("curves", "MVAR")])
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
