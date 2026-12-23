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
    assert len(files) == 2
    for name, data in files.items():
        assert data() == (FONTS / name).read_bytes()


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
        (DEFAULT + VERT, "vert vert vert", "vert vert vert"),
        (KANA + VERT, "vert vert vert", "vert vert vert"),
        (HAN + VERT, "vert vert vert", "vert vert vert"),
        (
            f"{KANA} lookup all useExtension {{ {ALL} }} all; feature vert {{ lookup all; }} vert;",
            *["vert vert vert"] * 2,
        ),
        # A single substitution is written as a difference, format 1, which counts in PostScript outlines only.
        (KANA + "feature vert { sub mark by mark.vert; } vert;", "- - -", "- vert -"),
        (KANA + VERT + VRT2, "vert vert vert", "vrt2 vrt2 -"),
        (KANA + VRT2, "- - -", "vrt2 vrt2 -"),
        ("", "- - -", "- - -"),
    ],
)
@pytest.mark.parametrize("cff", [False, True])
def test_vertical_faces_take_other_forms(make, features, truetype, postscript, cff):
    vertical = make(FORMS, features, pages=JAPANESE, cff=cff).vertical_face
    names = "b", "mark", "stop"
    expected = [
        name if tag == "-" else f"{name}.{tag}"
        for name, tag in zip(names, (postscript if cff else truetype).split(), strict=True)
    ]
    order = [".notdef", *FORMS]
    assert [order[vertical.cmap[FORMS[name][0]]] for name in names] == expected


def test_only_the_first_feature_for_vertical_text_counts(face):
    # The font's first one is for Hangul and lists the glyph of one mark, as a difference; later ones list the comma.
    assert face.vertical_face.cmap == face.cmap


# Characters that are in some of the code pages of East Asia, those of a page on their side, and of all pages.
LATIN_1 = [chr(code) for code in range(0xA1, 0x100) if code != 0xAD]
OTHERS = "\u0391\u0401\u0411\u2010\u2015\u2018\u2026\u2030\u203b\u20b0\u2102\u2116\u2160\u2170\u2190\u2200\u2312"
OTHERS += "\u2460\u2500\u2550\u3000\u3400\ue000\uff01\uac00"
SIDEWAYS = {
    CHINESE: "\xa2\xa3\xa4\xa5\xa7\xa8\xaf\xb0\xb1\xb2\xb3\xb4\xb5\xb7\xb9\xc0\xc1\xc8\xc9\xca\xcc\xcd\xd2\xd3\xd7\xd9\xda"
    "\xdc\xe0\xe1\xe8\xe9\xea\xec\xed\xf2\xf3\xf7\xf9\xfa\xfc\u0391\u0401\u0411\u2010\u2015\u2018\u2026\u2030\u203b"
    "\u2102\u2116\u2160\u2170\u2190\u2312\u2460\u2500\u2550\u3000\u3400\ue000\uff01\uac00",
    KOREAN: "\xa1\xa2\xa3\xa4\xa5\xa7\xa8\xa9\xaa\xab\xac\xae\xb0\xb1\xb2\xb3\xb4\xb5\xb6\xb7\xb8\xb9\xba\xbb\xbc\xbd\xbe"
    "\xbf\xc6\xd0\xd7\xd8\xde\xdf\xe6\xf0\xf7\xf8\xfe\u0391\u0401\u0411\u2010\u2015\u2018\u2026\u2030\u203b\u2102\u2116"
    "\u2160\u2170\u2190\u2200\u2312\u2460\u2500\u3000\u3400\ue000\uff01\uac00",
    TAIWANESE: "\xa2\xa3\xa5\xa7\xa8\xaf\xb0\xb1\xb2\xb3\xb4\xb5\xb7\xb8\xb9\xd7\xf7\u0391\u2010\u2015\u2018\u2026\u2030"
    "\u203b\u2102\u2116\u2160\u2190\u2460\u2500\u2550\u3000\u3400\ue000\uff01\uac00",
}


@pytest.mark.parametrize("pages", SIDEWAYS)
def test_characters_on_their_side_are_those_of_the_code_page(make, pages):
    characters = [*LATIN_1, *OTHERS]
    vertical = make({f"u{ord(c):04X}": (ord(c), 1000, None) for c in characters}, pages=pages).vertical_face
    assert "".join(c for c in characters if vertical.cmap[ord(c)] in vertical.turned) == SIDEWAYS[pages]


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


POSTSCRIPT = {
    "A": (0x41, 600, (60, 0, 500, 700)),
    "C": (0x43, 600, (60, 0, 260, 700)),
    "C.side": (None, 700, (0, -400, 640, -60)),
    "ideograph": (0x4E00, 900, (120, 40, 620, 700)),
    "kana": (0x3042, 1000, (300, -100, 900, 300)),
    "comma": (0xFF0C, 1000, (60, -60, 260, 160)),
    "comma.vert": (None, 1000, (660, 560, 860, 780)),
}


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
def test_postscript_outlines_all_lie_on_their_side(make, text, settings, ink):
    # Windows' picture shows the right edges of the kana and the C only as far as the cells beside them, 39 and 32.
    face = make(
        POSTSCRIPT,
        "feature vert { sub comma by comma.vert; } vert;"
        "feature vrt2 { sub comma by comma.vert; sub C by C.side; } vrt2;",
        pages=LATIN | JAPANESE,
        windows=(930, 210),
        typographic=(740, -290),
        horizontal=(880, -130),
        strikeout=(280, 50),
        cells={"ideograph": (940, 220), "kana": (800, 640), "comma.vert": (700, 40), "C.side": (700, 100)},
        origins={None: 820, "kana": 900},
        cff=True,
    )
    assert drawn(FontCollection([face]), f"@{NAME}", text, **settings) == ink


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
