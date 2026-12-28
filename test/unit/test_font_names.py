"""How GDI and GDI+ find fonts by names, as Windows chose from the fonts of ``named_fonts.py``."""

import importlib
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont, newTable

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.font_family import _alias, _primary
from pillow_wmf.objects import FontRequest
from pillow_wmf.system_fonts import FontFiles, SystemFontCollection

ROMAN, SWISS, FIXED = 0x10, 0x20, 0x01


@pytest.fixture(scope="module")
def named():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(Path(__file__).parents[2] / "scripts"))
        yield importlib.import_module("named_fonts")


@pytest.fixture(scope="module")
def collections(named, tmp_path_factory):
    folder, data = tmp_path_factory.mktemp("fonts"), named.fonts()
    paths = [folder / f"{number:02}.ttf" for number in range(len(data))]
    for path, each in zip(paths, data, strict=True):
        path.write_bytes(each)
    return FontCollection(map(FontFace, data)), SystemFontCollection(paths=paths)


def width(face):
    return face.design_advances[face.cmap[ord("A")]]


@pytest.mark.parametrize(
    "name, weight, italic, classes, expected",
    [
        ("Nm One", 700, False, 0, 150),
        ("nm one bold", 700, False, 0, 150),
        # A font with this name of its own comes nearer to the weight.
        ("Nm One Bold", 400, False, 0, 600),
        # Nobody asked for an italic, but the name does.
        ("Nm One Italic", 400, False, 0, 200),
        ("Nm One Regular", 400, False, FIXED, 100),
        # A request without a class counts as one for a font without serifs, which the italic isn't.
        ("Nm Half", 400, True, 0, 250),
        ("Nm Half", 400, True, ROMAN, 300),
        ("Nm Half", 400, False, ROMAN, 300),
        ("Nm Mixed", 400, False, 0, 400),
        ("Nm Mixed", 700, False, ROMAN, 350),
        ("Nm Pitch", 400, False, 0, 500),
        ("Nm Pitch", 700, False, FIXED, 450),
        ("Nm Script", 400, False, SWISS, 850),
        # Of two fonts with one name, the nearer.
        ("Nm Shared", 300, False, 0, 650),
        ("Nm Shared", 700, False, 0, 700),
        ("Nm Long With A Name Of Forty Ch", 400, False, 0, 750),
        ("Nm Andere", 400, False, 0, 800),
        ("Styles Weights Black", 400, False, 0, 650),
    ],
)
def test_the_font_that_gdi_chooses(collections, name, weight, italic, classes, expected):
    request = FontRequest(height=-20, weight=weight, italic=italic, charset=1, pitch_and_family=classes, face_name=name)
    assert [width(fonts.resolve(request)) for fonts in collections] == [expected] * 2
    assert width(collections[0].supplied_face(request)) == expected


def test_names_that_gdi_finds_no_font_by(collections):
    """The whole of a font's name in another language."""
    assert collections[0].supplied_face(FontRequest(charset=1, face_name="Nm Andere Normal")) is None


@pytest.mark.parametrize(
    "name, found", [("Nm One", True), ("Nm Andere", True), ("Nm One Bold", False), ("Nm Shared", False)]
)
def test_gdi_plus_finds_families_alone(collections, name, found):
    request = FontRequest(charset=1, face_name=name)
    assert [fonts.supplied_face(request, own_names=False) is not None for fonts in collections] == [found] * 2


def test_the_fonts_differ_in_their_names(named):
    for number, font in enumerate(named.FONTS):
        names = TTFont(BytesIO(named.font_bytes(number)))["name"]
        assert (names.getDebugName(1), names.getDebugName(4)) == (font.family, font.own_name)


def test_fontconfig_tells_which_file_has_a_font_of_a_name():
    files = FontFiles.listed(b"/a.ttf\x1fFalse\x1fNm One\x1fNm One Bold\x1e/b.ttf\x1fFalse\x1fNm Two\x1fNm Two\x1e")
    assert [str(path) for path in files.named("nm one bold")] == ["/a.ttf"]


@pytest.mark.parametrize(
    "names, alias",
    [
        ({0x409: "En"}, ""),
        ({0x409: "En", 0x407: "De", 0x411: "Ja"}, "De"),
        # British English is only taken where there is nothing else.
        ({0x407: "De", 0x409: "En", 0x809: "Gb"}, "De"),
        ({0x409: "En", 0x809: "Gb"}, "Gb"),
        ({0x407: "De", 0x411: "Ja"}, "Ja"),
    ],
)
def test_the_names_that_a_family_keeps(names, alias):
    """One in English, or else the first, and one in another language."""
    table = newTable("name")
    table.names = []
    for language, name in names.items():
        table.setName(name, 1, 3, 1, language)
    assert (_primary(table)[1], _alias(table)) == (names.get(0x409, "De"), alias)
