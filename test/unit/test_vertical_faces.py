"""Vertical faces of outline fonts: names that begin with an @.

The tables of glyphs, of characters and of boxes were read from pictures that Windows drew with fonts like these.
"""

from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import Font, FontCollection, FontFace, RasterContext
from pillow_wmf.constants import ETO_GLYPH_INDEX
from pillow_wmf.emfplus.objects import Font as PlusFont
from pillow_wmf.emfplus.text_engine import resolve
from pillow_wmf.font_tables import OutlineBoxes
from pillow_wmf.objects import GlyphIndices, UnicodeText

FONTS = Path(__file__).resolve().parents[1] / "fonts"
NAME = "Pillow WMF Vertical"
LATIN, JAPANESE, CHINESE, KOREAN, TAIWANESE, JOHAB = (1 << bit for bit in (0, 17, 18, 19, 20, 21))
IDEOGRAPH = "\u4e00"


@pytest.fixture(scope="module")
def face():
    return FontFace.from_path(FONTS / "vertical.ttf")


def select(fonts, name, **settings):
    context = RasterContext(128, 128, fonts=fonts)
    request = {"height": -20, "weight": 400, "quality": 3, "charset": 1} | settings
    context.select_object(context.create_font(Font(face_name=name.encode(), **request)))
    return context


def box(image, *, below=128):
    """The box of the dark pixels."""
    return image.convert("L").point(lambda value: 255 * (value < below)).getbbox()


def drawn(fonts, name, text, **settings):
    context = select(fonts, name, **settings)
    context.ext_text_out(
        40,
        40,
        UnicodeText(text) if isinstance(text, str) else text,
        **({} if isinstance(text, str) else {"options": ETO_GLYPH_INDEX}),
    )
    left, top, right, bottom = box(context.image)
    return left - 40, top - 40, right - 40, bottom - 40


def test_vertical_fonts_are_reproducible(load_script):
    files = load_script("vertical_font.py")["FILES"]
    assert len(files) == 13
    for name, data in files.items():
        assert data() == (FONTS / name).read_bytes()
    assert load_script("vertical_axis_font.py")["font_bytes"]() == (FONTS / "vertical-axis.ttf").read_bytes()


@pytest.fixture
def make(load_script):
    font_bytes = load_script("kerning_font.py")["font_bytes"]

    def build(glyphs, features="", *, change=None, **options):
        data = font_bytes(NAME, {".notdef": (None, 500, (50, 0, 400, 500))} | glyphs, features, **options)
        if change is not None:
            with TTFont(BytesIO(data)) as font:
                change(font)
                stream = BytesIO()
                font.save(stream)
            data = stream.getvalue()
        return FontFace(data)

    return build


def older(font):
    """An OS/2 table from before code pages."""
    font["OS/2"].version = 0


@pytest.mark.parametrize(
    "pages, change, vertical",
    [
        (JAPANESE, None, True),
        (CHINESE, None, True),
        (KOREAN, None, True),
        (LATIN | TAIWANESE, None, True),
        (JOHAB, None, False),
        (LATIN, None, False),
        (LATIN | JAPANESE, older, False),
    ],
)
def test_fonts_of_east_asia_have_vertical_faces(make, pages, change, vertical):
    # Metrics and other forms for vertical text do not count.
    level = make({"ideograph": (0x4E00, 1000, (120, 40, 620, 700))}, pages=pages, change=change)
    assert (level.vertical_face is not None) == vertical


FORMS = {
    "b": (0x62, 1000, None),
    "mark": (0x3001, 1000, None),
    "stop": (0x3002, 1000, None),
    **{f"{name}.{tag}": (None, 1000, None) for tag in ("vert", "vrt2") for name in ("stop", "mark", "b")},
}
ALL = "sub b by b.vert; sub mark by mark.vert; sub stop by stop.vert;"
KANA, HAN, DEFAULT = (f"languagesystem {script} dflt;" for script in ("kana", "hani", "DFLT"))
VERT = f"feature vert {{ {ALL} }} vert;"
VRT2 = "feature vrt2 { sub b by b.vrt2; sub mark by mark.vrt2; } vrt2;"


@pytest.mark.parametrize(
    "features, truetype, postscript",
    [
        (DEFAULT + VERT, "vert vert vert", None),
        (KANA + VERT, "vert vert vert", None),
        (HAN + VERT, "vert vert vert", None),
        (
            f"{KANA} lookup all useExtension {{ {ALL} }} all; feature vert {{ lookup all; }} vert;",
            "vert vert vert",
            None,
        ),
        # A single substitution is written as a difference, format 1, which counts in PostScript outlines only.
        (KANA + "feature vert { sub mark by mark.vert; } vert;", "- - -", None),
        (KANA + "feature vrt2 { sub mark by mark.vrt2; } vrt2;", "- - -", "- vrt2 -"),
        (KANA + VERT + VRT2, "vert vert vert", "vrt2 vrt2 -"),
        (KANA + VRT2, "- - -", "vrt2 vrt2 -"),
        ("", "- - -", None),
    ],
)
@pytest.mark.parametrize("cff", [False, True])
def test_vertical_faces_take_other_forms(make, features, truetype, postscript, cff):
    # PostScript outlines without vrt2 have no vertical face at all.
    vertical = make(FORMS, features, pages=JAPANESE, cff=cff).vertical_face
    if cff and postscript is None:
        assert vertical is None
        return
    names = "b", "mark", "stop"
    expected = [
        name if tag == "-" else f"{name}.{tag}"
        for name, tag in zip(names, (postscript if cff else truetype).split(), strict=True)
    ]
    order = [".notdef", *FORMS]
    assert [order[vertical.cmap[FORMS[name][0]]] for name in names] == expected


def test_a_form_before_its_glyph_is_drawn(make):
    """In a font with PostScript outlines Windows draws the glyph for missing characters."""
    glyphs = {name: FORMS[name] for name in ("mark.vrt2", "mark")}
    features = KANA + "feature vrt2 { sub mark by mark.vrt2; } vrt2;"
    assert make(glyphs, features, pages=JAPANESE, cff=True).vertical_face.cmap[0x3001] == 1


def test_only_the_first_feature_for_vertical_text_counts(face):
    # The font's first one is for Hangul and lists the glyph of one mark, as a difference; later ones list the comma.
    assert face.vertical_face.cmap == face.cmap


# Characters that are in some of the code pages of East Asia, those of a page on their side, and of all pages.
LATIN_1 = [chr(code) for code in range(0xA1, 0x100) if code != 0xAD]
OTHERS = "\u0391\u0401\u0411\u2010\u2015\u2018\u2026\u2030\u203b\u20b0\u2102\u2116\u2160\u2170\u2190\u2200\u2312"
OTHERS += "\u2460\u2500\u2550\u3000\u3400\ue000\uff01\uac00"
SIDEWAYS = {
    CHINESE: "\xa2\xa3\xa4\xa5\xa7\xa8\xaf\xb0\xb1\xb4\xb5\xb7\xc0\xc1\xc8\xc9\xca\xcc\xcd\xd2\xd3\xd7\xd9\xda"
    "\xdc\xe0\xe1\xe8\xe9\xea\xec\xed\xf2\xf3\xf7\xf9\xfa\xfc\u0391\u0401\u0411\u2010\u2015\u2018\u2026\u2030\u203b"
    "\u2102\u2116\u2160\u2170\u2190\u2312\u2460\u2500\u2550\u3000\u3400\ue000\uff01\uac00",
    KOREAN: "\xa1\xa2\xa3\xa4\xa5\xa7\xa8\xa9\xaa\xab\xac\xae\xb0\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xba\xbb\xbc\xbd\xbe"
    "\xbf\xc6\xd0\xd7\xd8\xde\xdf\xe6\xf0\xf7\xf8\xfe\u0391\u0401\u0411\u2010\u2015\u2018\u2026\u2030\u203b\u2102\u2116"
    "\u2160\u2170\u2190\u2200\u2312\u2460\u2500\u3000\u3400\ue000\uff01\uac00",
    TAIWANESE: "\xa2\xa3\xa5\xa7\xa8\xaf\xb0\xb1\xb4\xb5\xb7\xb8\xd7\xf7\u0391\u2010\u2015\u2018\u2026\u2030"
    "\u203b\u2102\u2116\u2160\u2190\u2460\u2500\u2550\u3000\u3400\ue000\uff01\uac00",
}


@pytest.mark.parametrize("pages", SIDEWAYS)
def test_characters_on_their_side_are_those_of_the_code_page(make, pages):
    characters = [*LATIN_1, *OTHERS]
    vertical = make({f"u{ord(c):04X}": (ord(c), 1000, None) for c in characters}, pages=pages).vertical_face
    assert "".join(c for c in characters if vertical.cmap[ord(c)] in vertical.turned) == SIDEWAYS[pages]


@pytest.mark.parametrize(
    "pages, decides",
    [
        (LATIN | JAPANESE, None),
        (LATIN | JAPANESE | CHINESE | KOREAN | TAIWANESE, None),
        (JAPANESE | CHINESE | KOREAN | TAIWANESE, JAPANESE),
        (CHINESE | KOREAN | TAIWANESE, TAIWANESE),
        (CHINESE | TAIWANESE, TAIWANESE),
        (KOREAN | TAIWANESE, TAIWANESE),
        (CHINESE | KOREAN, CHINESE),
        # Others than these do not count: Latin 2, Cyrillic, Johab and the symbols.
        (1 << 1 | JAPANESE, JAPANESE),
        (1 << 2 | JAPANESE, JAPANESE),
        (KOREAN | JOHAB, KOREAN),
        (JAPANESE | 1 << 31, JAPANESE),
    ],
)
def test_one_code_page_of_a_font_decides(make, pages, decides):
    # Under a Latin one only those that lie on their side in every font: not the number, the letters or the arrow.
    characters = "\xb1\u0391\u0411\u2190\u2200\uffa1\u2010\u2460\u3000\u4e00\uac00\uff01"
    glyphs = {f"u{ord(c):04X}": (ord(c), 1000, None) for c in characters}
    turned = []
    for listed in (pages, decides):
        if listed is not None:
            vertical = make(glyphs, pages=listed).vertical_face
            turned.append("".join(c for c in characters if vertical.cmap[ord(c)] in vertical.turned))
    always = "\u2010\u2460\u4e00\uac00\uff01"
    assert turned[0] == (always if decides is None else turned[1])
    assert decides is None or set(always) < set(turned[0])


def test_letters_and_glyphs_by_number(face):
    fonts, upright, turned = FontCollection([face]), (1, 4, 10, 18), (4, 11, 17, 21)
    assert drawn(fonts, NAME, "A") == drawn(fonts, f"@{NAME}", "A") == upright
    assert drawn(fonts, f"@{NAME}", IDEOGRAPH) == turned
    assert drawn(fonts, f"@{NAME}", GlyphIndices((face.cmap[0x4E00],))) == turned


def test_runs_are_measured_by_the_heights_of_cells(face):
    context = select(FontCollection([face]), f"@{NAME}")
    text, advances, (left, top, right, bottom), *_ = context.measure_text(
        {"x": 0, "y": 0, "text": UnicodeText(f"{IDEOGRAPH}A"), "options": 0, "advances": ()}
    )
    # A cell of .94 em for the ideograph and the letter's advance of .6; the cell of the run is that of the level font.
    assert (text, tuple(advances)) == (f"{IDEOGRAPH}A", (19, 12))
    assert (left, top, right, bottom) == (0, 0, 31, 22)


@pytest.fixture(scope="module")
def outlines():
    return FontCollection([FontFace.from_path(FONTS / "vertical-outlines.otf")])


@pytest.mark.parametrize(
    "text, settings, ink",
    [
        (IDEOGRAPH, {"height": -48}, (2, 18, 34, 42)),
        ("\u3042", {"height": -48}, (21, 5, 40, 34)),
        ("A", {"height": -28}, (1, 14, 21, 26)),
        ("C", {"height": -30}, (24, 11, 34, 30)),
        ("\uff0c", {"height": -30}, (-1, 4, 5, 10)),
        (IDEOGRAPH, {"height": -30, "underline": 1, "strikeout": 1}, (0, 12, 28, 27)),
        (f"{IDEOGRAPH}A", {"height": -14, "weight": 700}, (1, 5, 25, 13)),
        (f"{IDEOGRAPH}A", {"height": -14, "escapement": 2700, "orientation": 2700}, (-13, 1, -5, 23)),
        (IDEOGRAPH, {"height": -14, "escapement": 3300, "orientation": 3300}, (-6, 5, 6, 16)),
    ],
)
def test_postscript_outlines_all_lie_on_their_side(outlines, text, settings, ink):
    # Windows' picture shows the right edges of the kana and the C only as far as the cells beside them, 39 and 32.
    assert drawn(outlines, f"@{NAME} Outlines", text, **settings) == ink


@pytest.mark.parametrize(
    "text, height, turn, italic, ink, paper",
    [
        # An em high, and as wide as the cells of the glyphs.
        (f"{IDEOGRAPH}A", 20, 0, 0, (1, 8, 34, 19), (0, 0, 40, 20)),
        (f"{IDEOGRAPH}A", 30, 0, 0, (1, 12, 50, 28), (0, 0, 59, 30)),
        (IDEOGRAPH, 30, 900, 0, (12, -21, 27, -1), (0, -28, 30, 1)),
        # Simulated italic leans by ten degrees.
        (IDEOGRAPH, 20, 0, 1, (0, 8, 15, 18), (0, 0, 19, 20)),
        ("\u3042", 30, 0, 1, (13, 3, 29, 21), (0, 0, 29, 30)),
        # The paper begins with ink that is before the run.
        ("\uff0c", 20, 0, 0, (-1, 3, 4, 7), (-1, 0, 14, 20)),
        ("\uff0c", 20, 0, 1, (1, 3, 6, 7), (0, 0, 14, 20)),
        ("\uff0c", 30, 900, 0, (4, -5, 10, 1), (0, -21, 30, 2)),
        ("\uff0c", 30, 2700, 0, (-10, -1, -4, 5), (-30, -1, 0, 22)),
    ],
)
def test_paper_behind_postscript_outlines(outlines, text, height, turn, italic, ink, paper):
    context = select(outlines, f"@{NAME} Outlines", height=-height, escapement=turn, orientation=turn, italic=italic)
    context.set_background_mode(2)
    context.set_background_color(0x808080)
    context.ext_text_out(64, 64, UnicodeText(text))
    for below, expected in ((64, ink), (255, paper)):
        assert tuple(edge - 64 for edge in box(context.image, below=below)) == expected


def test_simulated_italic_of_level_postscript_outlines(outlines):
    assert drawn(outlines, f"{NAME} Outlines", IDEOGRAPH, height=-30, italic=1) == (4, 7, 22, 27)


def test_a_name_with_an_at_sign_finds_the_vertical_face(face):
    fonts = FontCollection([face], aliases={"Batang": NAME})
    for name in (f"@{NAME}", f"@{NAME.lower()}", "@Batang"):
        for charset in (0, 1, 128, 129):
            chosen = fonts.resolve(Font(face_name=name.encode(), weight=400, charset=charset))
            assert chosen is face.vertical_face and chosen.family == f"@{NAME}"
    assert fonts.resolve(Font(face_name=NAME.encode(), weight=400)) is face
    assert not fonts.substitutions


def test_substitutions_name_the_vertical_face_that_was_asked_for(face):
    layout = FontFace.from_path(FONTS / "layout.ttf")
    fonts = FontCollection([layout])
    assert fonts.resolve(Font(face_name=b"@Pillow WMF Test", weight=400)).turned is None
    assert [record.requested for record in fonts.substitutions] == ["@Pillow WMF Test"]


def test_linked_fonts_lie_on_their_side_too(face):
    layout = FontFace.from_path(FONTS / "vertical-bare.ttf")
    fonts = FontCollection([layout, face], fallbacks={layout.family: [NAME]})
    request = Font(face_name=f"@{layout.family}".encode(), weight=400)
    assert fonts.fallback_faces(request, fonts.resolve(request), "\u4e8c") == [face.vertical_face]


def test_gdi_plus_knows_no_vertical_faces(face):
    fonts = FontCollection([face], aliases={"Microsoft Sans Serif": NAME})
    font = PlusFont(em_size=20, unit=2, style=0, family=f"@{NAME}")
    _, chosen = resolve(fonts, font)
    assert chosen.turned is None


@pytest.mark.parametrize(
    "text, height, turn, ink",
    [
        (IDEOGRAPH, 40, 3300, (-13, 17, 20, 47)),
        (IDEOGRAPH, 40, 3500, (0, 19, 30, 43)),
        (IDEOGRAPH, 100, 2100, (-109, -70, -28, 5)),
    ],
)
@pytest.mark.parametrize("smooth", [False, True])
def test_glyphs_off_the_axes_start_no_sooner_than_the_box_of_the_font(face, text, height, turn, ink, smooth):
    fonts = FontCollection([face])
    context = RasterContext(400, 400, fonts=fonts)
    font = Font(
        height=-height,
        escapement=turn,
        orientation=turn,
        weight=400,
        quality=4 if smooth else 3,
        charset=1,
        face_name=f"@{NAME}".encode(),
    )
    context.select_object(context.create_font(font))
    context.ext_text_out(200, 200, UnicodeText(text))
    found = [edge - 200 for edge in box(context.image)]
    assert all(abs(edge - expected) <= smooth for edge, expected in zip(found, ink, strict=True))


@pytest.mark.parametrize(
    "name, text, height, turn, ink, paper",
    [
        (NAME, IDEOGRAPH, 14, 600, (6, -5, 16, 7), (0, -12, 20, 7)),
        (NAME, IDEOGRAPH, 100, 600, (41, -40, 118, 42), (0, -90, 132, 46)),
        (NAME, IDEOGRAPH, 100, 3300, (-28, 41, 54, 118), (-45, 1, 82, 127)),
        (NAME, IDEOGRAPH, 100, 1200, (2, -109, 77, -28), (-50, -133, 80, 0)),
        # A glyph goes to the box by a single pixel as well.
        (NAME, IDEOGRAPH, 14, 3300, (-6, 6, 6, 16), (-6, 1, 11, 19)),
        (NAME, IDEOGRAPH, 40, 100, (7, 13, 37, 37), (0, -6, 44, 37)),
        (NAME, IDEOGRAPH, 40, 2100, (-44, -30, -11, -1), (-51, -31, 0, 19)),
        # A font without heights for its cells has those of the Windows cell.
        (f"{NAME} Bare", IDEOGRAPH, 14, 100, (2, 6, 12, 14), (0, -2, 18, 14)),
        (f"{NAME} Bare", IDEOGRAPH, 40, 3300, (-13, 17, 20, 47), (-18, 1, 39, 54)),
        (f"{NAME} Bare", IDEOGRAPH, 40, 2100, (-44, -30, -11, -1), (-56, -31, 0, 22)),
    ],
)
def test_paper_off_the_axes_goes_as_far_as_the_bitmap(name, text, height, turn, ink, paper):
    fonts = FontCollection([FontFace.from_path(FONTS / f"vertical{kind}.ttf") for kind in ("", "-bare")])
    context = RasterContext(400, 400, fonts=fonts)
    font = Font(
        height=-height,
        escapement=turn,
        orientation=turn,
        weight=400,
        quality=3,
        charset=1,
        face_name=f"@{name}".encode(),
    )
    context.select_object(context.create_font(font))
    context.set_background_mode(2)
    context.set_background_color(0x808080)
    context.ext_text_out(200, 200, UnicodeText(text))
    for below, expected in ((64, ink), (255, paper)):
        assert tuple(edge - 200 for edge in box(context.image, below=below)) == expected


@pytest.mark.parametrize("matrix", [(1, 0, 0.5, 1), (0, 1, 1, 0.5), (0, 1, -1, 0.5), (1, 0.5, 0, 1)])
def test_glyphs_through_a_skew_have_paper(face, matrix):
    # One of the axes may take nothing from the direction of the run.
    context = RasterContext(128, 128, fonts=FontCollection([face]))
    context.set_graphics_mode(2)
    context.set_world_transform(*map(float, matrix), 50.0, 50.0)
    context.select_object(context.create_font(Font(height=-20, weight=400, charset=1, face_name=f"@{NAME}".encode())))
    context.set_background_mode(2)
    context.set_background_color(0x808080)
    context.ext_text_out(0, 0, UnicodeText(IDEOGRAPH))
    ink, paper = (box(context.image, below=below) for below in (64, 255))
    assert paper[0] <= ink[0] and paper[1] <= ink[1] and paper[2] >= ink[2] and paper[3] >= ink[3]


@pytest.fixture(scope="module")
def overhanging():
    return FontCollection([FontFace.from_path(FONTS / f"vertical-over.{kind}") for kind in ("ttf", "otf")])


@pytest.mark.parametrize(
    "name, text, height, turn, ink, paper",
    [
        # The font's box cuts them, and their paper begins with the ink before the run.
        ("Over", IDEOGRAPH, 48, 0, (-3, 20, 21, 53), (-3, 0, 45, 53)),
        ("Over", f"A{IDEOGRAPH}", 48, 0, (-3, 9, 50, 53), (-3, 0, 74, 53)),
        ("Over", "\uff0c", 48, 0, None, (0, 0, 34, 53)),
        ("Over", "\uff0c", 30, 900, None, (0, -21, 35, 1)),
        ("Over", "\uff0c", 30, 2700, None, (-35, 0, 0, 22)),
        # A cell of the others takes in what is below the em.
        ("Curved Over", IDEOGRAPH, 48, 0, (7, 15, 39, 48), (0, 0, 45, 48)),
        ("Curved Over", "\uff0c", 30, 900, (21, -27, 30, -21), (0, -27, 30, 1)),
        ("Curved Over", "\uff0c", 30, 1800, (-27, -30, -21, -21), (-27, -30, 1, 0)),
        # Edges between two pixels go to the side that a scale of 16.16 says.
        ("Over", IDEOGRAPH, 30, 0, (-2, 12, 14, 33), (-2, 0, 28, 33)),
        ("Over", IDEOGRAPH, 30, 900, (13, -18, 34, -3), (0, -28, 35, 1)),
        ("Over", IDEOGRAPH, 30, 2700, (-34, -2, -13, 13), (-35, -2, 0, 29)),
        ("Curved Over", f"{IDEOGRAPH}A", 30, 0, (4, 10, 53, 30), (0, 0, 58, 30)),
        ("Curved Over", "A", 30, 2700, (-30, 4, -14, 25), (-30, 0, 0, 31)),
        # Upside down too the box of the font has two columns to spare on the left.
        ("Over", IDEOGRAPH, 30, 1800, (-18, -33, -1, -12), (-28, -33, 1, 0)),
        ("Over", "\uff0c", 30, 1800, (-5, -33, -4, -23), (-21, -33, 1, 0)),
    ],
)
def test_glyphs_that_begin_before_their_cells(overhanging, name, text, height, turn, ink, paper):
    context = select(overhanging, f"@Pillow WMF {name}", height=-height, escapement=turn, orientation=turn)
    context.set_background_mode(2)
    context.set_background_color(0x808080)
    context.ext_text_out(50, 50, UnicodeText(text))
    for below, expected in ((64, ink), (255, paper)):
        found = box(context.image, below=below)
        assert (found and tuple(edge - 50 for edge in found)) == expected


@pytest.mark.parametrize(
    "name, text, height, turn, ink, paper",
    [
        # Edges that fall between two pixels.
        ("Vertical", IDEOGRAPH, -25, 0, (5, 12, 22, 25), (0, 0, 23, 27)),
        ("Vertical", "\uff0c", -25, 900, (22, -21, 28, -15), (0, -25, 29, 1)),
        ("Vertical Outlines", IDEOGRAPH, -25, 0, (1, 9, 17, 22), (0, 0, 24, 25)),
        ("Vertical Outlines", "\uff0c", -25, 900, (3, -4, 8, 1), (0, -18, 25, 2)),
        ("Curved Over", "\u3042", -25, 1800, (-21, -22, -9, -14), (-25, -25, 1, 0)),
        ("Inside Box", IDEOGRAPH, -25, 2700, (-25, 1, -13, 18), (-25, 0, 0, 25)),
        # At a quarter turn the glyph's top is at a scale of 16.16, the font's ascent is not.
        ("Over", "\uff0c", -25, 2700, None, (-29, 0, 0, 18)),
        ("Over", IDEOGRAPH, -25, 1800, (-15, -27, 0, -10), (-23, -27, 1, 0)),
        # Fonts by the height of their cell, whose em is no whole number of pixels.
        ("Vertical", IDEOGRAPH, 25, 0, (5, 12, 20, 23), (0, 0, 22, 25)),
        ("Over", IDEOGRAPH, 30, 1800, (-16, -30, -1, -12), (-25, -30, 1, 0)),
        ("Curved Over", IDEOGRAPH, 30, 0, (4, 10, 24, 30), (0, 0, 28, 30)),
        # Paper off the axes, behind a font without heights for its cells.
        ("Vertical Bare", IDEOGRAPH, -20, 300, (6, 1, 22, 16), (0, -10, 29, 17)),
        ("Vertical Bare", IDEOGRAPH, -20, 2100, (-22, -16, -6, -1), (-28, -16, 0, 11)),
    ],
)
def test_single_glyphs_on_paper(name, text, height, turn, ink, paper):
    fonts = FontCollection([FontFace.from_path(path) for path in sorted(FONTS.glob("vertical*.[ot]tf"))])
    context = select(fonts, f"@Pillow WMF {name}", height=height, escapement=turn, orientation=turn)
    context.set_background_mode(2)
    context.set_background_color(0x808080)
    context.ext_text_out(64, 64, UnicodeText(text))
    for below, expected in ((64, ink), (255, paper)):
        found = box(context.image, below=below)
        assert (found and tuple(edge - 64 for edge in found)) == expected


@pytest.fixture(scope="module")
def boxed():
    return FontCollection([FontFace.from_path(FONTS / f"vertical-{kind}-box.otf") for kind in ("large", "inside")])


@pytest.mark.parametrize(
    "name, text, height, turn, ink, paper",
    [
        # From 1.002 em below the em's start to 2.928 above it, and with it the ink on the page.
        ("Large", f"{IDEOGRAPH}A", 24, 0, (4, 55, 44, 68), (0, 0, 47, 94)),
        # The paper of a longer run begins with a blank glyph, here a pixel before the run.
        ("Large", f"{IDEOGRAPH}A", 24, 900, (55, -44, 68, -4), (0, -47, 94, 2)),
        ("Large", f"{IDEOGRAPH}A", 24, 1800, (-44, -68, -4, -55), (-47, -94, 2, 0)),
        ("Large", f"{IDEOGRAPH}A", 24, 2700, (-68, 4, -55, 44), (-94, 0, 0, 48)),
        ("Large", "\uff0c", 40, 900, (82, -13, 90, -4), (0, -28, 157, 1)),
        # A cell of 40 pixels has an em of 10, whose cell is one pixel less.
        ("Large", f"{IDEOGRAPH}A", -40, 0, (2, 23, 18, 29), (0, 0, 19, 39)),
        # A box that begins inside the em leaves less below the baseline.
        ("Inside", f"{IDEOGRAPH}A", 24, 0, (1, 12, 41, 24), (0, 0, 47, 24)),
        ("Inside", f"{IDEOGRAPH}A", 24, 2700, (-24, 1, -12, 41), (-24, 0, 0, 48)),
        ("Inside", "\uff0c", 40, 1800, (-8, -19, 1, -11), (-28, -40, 2, 0)),
    ],
)
def test_the_box_of_the_font_makes_the_cell_of_postscript_outlines(boxed, name, text, height, turn, ink, paper):
    font = Font(
        height=-height,
        escapement=turn,
        orientation=turn,
        weight=400,
        quality=3,
        charset=1,
        face_name=f"@Pillow WMF {name} Box".encode(),
    )
    context = RasterContext(400, 400, fonts=boxed)
    context.select_object(context.create_font(font))
    context.set_background_mode(2)
    context.set_background_color(0x808080)
    context.ext_text_out(200, 200, UnicodeText(text))
    for below, expected in ((64, ink), (255, paper)):
        assert tuple(edge - 200 for edge in box(context.image, below=below)) == expected


@pytest.mark.parametrize("name", ["Pillow WMF Large Box", "@Pillow WMF Large Box"])
def test_only_the_outlines_of_the_text_are_measured(monkeypatch, name):
    """Not those of the whole font, which may be 65,535."""
    asked, draw = [], OutlineBoxes._drawn
    monkeypatch.setattr(OutlineBoxes, "_drawn", lambda self, *asks: asked.append(asks[:2]) or draw(self, *asks))
    fonts = FontCollection([FontFace.from_path(FONTS / "vertical-large-box.otf")])
    for _ in range(2):
        context = select(fonts, name)
        context.set_background_mode(2)
        context.ext_text_out(40, 40, UnicodeText(f"{IDEOGRAPH}A"))
    face = fonts.resolve(Font(face_name=name.encode(), weight=400))
    # A space draws the paper.
    assert set(asked) <= {(face.cmap[ord(character)], 0) for character in f" A{IDEOGRAPH}"}
    assert len(asked) == len(set(asked))
    # The slant of a simulated italic takes a drawing of its own, when somebody asks.
    asked.clear()
    assert face.leaned_spans[face.cmap[ord("A")]]
    assert sum(1 for _, slant in asked if slant) == 1


def paper(name, text, weight=400):
    """The box of a run's paper, from its reference point."""
    file = "vertical-axis.ttf" if "Axis" in name else "vertical-low.otf"
    context = select(FontCollection([FontFace.from_path(FONTS / file)]), name, weight=weight)
    context.set_background_mode(2)
    context.set_background_color(0xE0E0E0)
    context.set_text_alignment(24)
    context.ext_text_out(40, 40, UnicodeText(text))
    return tuple(value - 40 for value in box(context.image, below=250))


@pytest.mark.parametrize("weight, wide", [(400, 40), (700, 48)])
def test_the_heights_of_a_variable_font_are_those_of_its_outlines(weight, wide):
    """Windows does not ask ``VVAR``, by which two bold ideographs are 60 pixels long."""
    left, _, right, _ = paper("@Pillow WMF Vertical Axis", 2 * IDEOGRAPH, weight)
    assert (left, right) == (0, wide)


@pytest.mark.parametrize("name, down", [("Pillow WMF Vertical Low", (-17, 3)), ("@Pillow WMF Vertical Low", (-15, 5))])
def test_the_cell_of_postscript_outlines_is_no_lower_than_the_em(name, down):
    """Windows' paper is as high as the em, not the font's cell, which has 13 pixels."""
    _, top, _, bottom = paper(name, "A")
    assert (top, bottom) == down


@pytest.mark.parametrize(
    "weight, height, ink, paper",
    [
        # Half a pixel of an advance is dropped, 164.5 and 211.5 here.
        (400, 175, (38, 95, 154, 183), (164, 193)),
        (400, 225, (49, 122, 198, 235), (211, 248)),
        # Simulated bold has room made for it, by a smaller em from 51 pixels.
        (700, 52, (10, 27, 45, 55), (49, 57)),
        (700, 100, (21, 53, 87, 104), (94, 110)),
        (700, 265, (52, 140, 229, 276), (245, 291)),
        (700, 400, (80, 212, 346, 417), (370, 440)),
    ],
)
def test_large_letters_on_their_side(face, weight, height, ink, paper):
    context = RasterContext(400, 460, fonts=FontCollection([face]))
    font = Font(height=-height, weight=weight, quality=3, charset=1, face_name=f"@{NAME}".encode())
    context.select_object(context.create_font(font))
    context.set_background_mode(2)
    context.set_background_color(0x808080)
    context.ext_text_out(0, 0, UnicodeText(IDEOGRAPH))
    assert box(context.image) == ink
    assert box(context.image, below=255) == (0, 0, *paper)
