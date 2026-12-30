"""Letters that need no layout beside those that do, digits of other scripts, and characters beyond U+FFFF.

``shaped_text.json.gz`` holds what Windows made of the texts of ``scripts/probe-windows-shaped-text.py`` in its fonts:
the ink of ``latin`` and ``ends``, of those that it drew in the font asked for alone, whether it took ``digits`` and
the letters of one script (``fonts``) from another, the ``widths`` that it recorded of Thai and Myanmar in fonts that it
kept, the glyphs of Thai (``forms``), the ink of ``syllables`` without and with explicit advances, which ``ordinary``
digits it took from another font, the widths and both inks of Thai, Lao and Hangul in whole fonts (``laid out``), where
each item of a text with Hangul or signs starts (``items``), the ink of wide Hangul in narrow widths (``squeezed``) and
where an alef after it ends (``squeezed before alef``), texts of ``clusters`` of several characters or glyphs, Thai and Lao with ``joiners`` as in ``laid out``, what rules
do that others call (``called rules``) in GDI and DirectWrite, the ink of ``turned hebrew``, also in a
font without rules, and the rules by which it kept a font for a script (``forms of india``). Left out are widths of Thai
with a box for a form that the font lacks, where ours has the ordinary letter or mark, and of sara am after thanthakhat,
which Windows leaves out.
"""

import gzip
import json
import runpy
from io import BytesIO
from pathlib import Path
from string import printable

import pytest
from fontTools.ttLib import TTFont
from kerning_font import font_bytes
from PIL import ImageOps

from pillow_wmf import FontCollection, FontFace, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.character_scripts import script_of
from pillow_wmf.complex_text import ComplexRun, is_one_item, lacking, text_items
from pillow_wmf.emf import Recorder
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.scripts import KHMER
from pillow_wmf.shaped_glyphs import Shaping

SCRIPT = runpy.run_path(str(Path(__file__).parents[2] / "scripts/probe-windows-shaped-text.py"))
NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("shaped_text.json.gz").read_bytes()))
FACES = {
    kind: {name: FontFace(font_bytes("Ours", *made, unicode=1, pages=1)) for name, *made in SCRIPT[fonts]()}
    for kind, fonts in (("latin", "latin_fonts"), ("ends", "end_fonts"), ("digits", "digit_fonts"))
}
FROM_THE_RIGHT = 0x80
THAI = "thai: all, variants"


def made(glyphs, features, options=()):
    """A font of the probe, with what it asks for beside its glyphs and rules."""
    options = {"unicode": 1, "pages": 1} | dict(options)
    hollow = options.pop("hollow", False)
    data = font_bytes("Ours", glyphs, features, **options)
    return FontFace(SCRIPT["without_features"](data) if hollow else data)


# Those for Devanagari are in the second.
CALLED = [font for font in SCRIPT["nested_fonts"]() if font[0][:4] != "dev2"] + [*SCRIPT["called_fonts"]()]
FIRST = {name: font for name, *font in SCRIPT["first_fonts"]()}
CLUSTERS = {
    f"{part}: {name}": font for part in ("marked", "several", "pointed") for name, *font in SCRIPT[f"{part}_fonts"]()
}
OF_SCRIPTS = {name: font for part in ("layout_fonts", "beside_fonts", "needs_fonts") for name, *font in SCRIPT[part]()}
WHOLE = {name: font for part in ("whole_scripts", "hangul_fonts") for name, *font in SCRIPT[part]()}
WHOLE["thai without rules"] = [{key: glyph for key, glyph in WHOLE["thai"][0].items() if glyph[0] != ord(".")}, ""]
THUMB, SKIN, FACE = "\U0001f44d", "\U0001f3fd", "\U0001f600"
KO, MAI_EK = "\u0e01\u0e48"


def ink(image):
    """The columns with ink, those alike together, and from where to where they have any: Windows' form of the same."""
    width, height = image.size
    data, runs = image.convert("L").transpose(5).tobytes(), []
    for x in range(width):
        dark = [y for y, value in enumerate(data[x * height : (x + 1) * height]) if value != 255]
        if not dark:
            continue
        span = (dark[0], dark[-1])
        if runs and runs[-1][1:] == [x - 1, span]:
            runs[-1][1] = x
        else:
            runs.append([x, x, span])
    return " ".join(f"{first}-{last}:{top}-{bottom}" for first, last, (top, bottom) in runs)


def written(context, face, text, *, advances=(), options=0, height=-50):
    request = FontRequest(height=height, weight=400, charset=1, quality=3, face_name=face.family)
    context.select_object(context.create_font(request))
    context.set_text_alignment(24)
    context.set_background_mode(1)
    context.ext_text_out(60, 70, UnicodeText(text), options=options, advances=advances)
    return context


def drawn(face, text, **options):
    fonts = FontCollection([face])
    return ink(written(RasterContext(480, 96, fonts=fonts, background="white"), face, text, **options).image)


def recorded(faces, text, height=-50, **options):
    """The bounds and the widths in the record of a text in the first of the faces."""
    recorder = Recorder(fonts=FontCollection(faces), **options)
    data = written(recorder, faces[0], text, height=height).to_bytes(frame=(0, 0, 1000, 1000))
    ((bounds, _, widths),) = (record for record in SCRIPT["text_records"](data) if isinstance(record[0], list))
    return bounds, widths


@pytest.mark.parametrize("name", NATIVE["latin"])
def test_a_faces_rules_apply_beside_letters_that_need_layout(name):
    different = []
    for text, (plain, spaced) in NATIVE["latin"][name].items():
        face, advances = FACES["latin"][name], tuple(range(30, 30 + len(text)))
        if [drawn(face, text), drawn(face, text, advances=advances)] != [plain, spaced]:
            different.append(text)
    assert not different


@pytest.mark.parametrize("name", NATIVE["ends"])
def test_the_end_of_a_wide_cell_that_a_letter_lies_at(name):
    """As it stands, with four sets of widths, and read from the right with the first."""
    face, different = FACES["ends"][name], []
    for text, native in NATIVE["ends"][name].items():
        count = range(len(text))
        sets = [tuple(60 for _ in count), tuple(40 + 15 * index for index in count)]
        sets += [tuple(100 - 10 * index for index in count), tuple(9 for _ in count)]
        ours = [drawn(face, text), *(drawn(face, text, advances=advances) for advances in sets)]
        if [*ours, drawn(face, text, advances=sets[0], options=FROM_THE_RIGHT)] != native:
            different.append(text)
    assert not different


@pytest.mark.parametrize("name", NATIVE["digits"])
def test_digits_that_windows_takes_from_another_font_are_reported(name):
    different = []
    for text, taken in NATIVE["digits"][name].items():
        fonts = FontCollection([FACES["digits"][name]])
        written(RasterContext(480, 96, fonts=fonts), FACES["digits"][name], text)
        if bool(fonts.substitutions) != taken:
            different.append(text)
    assert not different


@pytest.mark.parametrize(
    "text,widths",
    [
        (FACE, [25, 26]),
        (FACE + "\ufe0f", [17, 17, 17]),
        (f"A{FACE}A", [31, 25, 26, 31]),
        (THUMB + SKIN, [12, 13, 13, 13]),
    ],
)
def test_emoji_come_from_the_font_for_them(text, widths):
    """In widths of ours for Windows' font, which it makes as small as it ever does: three quarters."""
    face = FontFace(font_bytes("Ours", SCRIPT["BASIC"], "", unicode=1, pages=1))
    glyphs = {".notdef": (None, 1000, (0, 0, 900, 900))}
    glyphs |= {f"u{ord(one):X}": (ord(one), 1373, (0, 0, 1300, 1000)) for one in (FACE, THUMB)}
    emoji = FontFace(font_bytes("Segoe UI Emoji", glyphs, "", unicode=1, pages=1, windows=(1300, 400)))
    # Windows leaves the bounds out, without which a recording can open as an empty picture.
    (left, top, right, bottom), ours = recorded([face, emoji], text)
    assert ours == widths and (left, right) == (60, 59 + sum(widths)) and top < 70 < bottom
    fonts = FontCollection([face, emoji])
    picture = written(RasterContext(480, 96, fonts=fonts, background="white"), face, text)
    assert ink(picture.image) != drawn(face, text)


@pytest.mark.parametrize("name", NATIVE["fonts"])
def test_what_a_font_needs_for_a_script_is_what_windows_asks_for(name):
    face, different = made(*OF_SCRIPTS[name]), []
    for text, taken in NATIVE["fonts"][name].items():
        fonts = FontCollection([face])
        written(RasterContext(9, 9, fonts=fonts), face, text)
        if any("layout" in one.reason for one in fonts.substitutions) != taken:
            different.append(text)
    assert not different


@pytest.mark.parametrize("name", NATIVE["widths"])
def test_thai_and_myanmar_have_their_widths_in_a_font_without_layout(name):
    face = made(*OF_SCRIPTS[name])
    native = NATIVE["widths"][name]
    assert {text: recorded([face], text, -1000)[1] for text in native} == native


@pytest.mark.parametrize("name", NATIVE["syllables"])
def test_explicit_advances_go_where_windows_adds_them_in_a_font_without_rules(name):
    face, native = made(*OF_SCRIPTS[name]), NATIVE["syllables"][name]
    ours = {text: [drawn(face, text), drawn(face, text, advances=(*range(30, 30 + len(text)),))] for text in native}
    assert ours == native


@pytest.mark.parametrize("name", NATIVE["laid out"])
def test_thai_lao_and_hangul_lie_where_windows_has_them(name):
    face, native, ours = made(*WHOLE[name]), NATIVE["laid out"][name], {}
    for text in native:
        _, widths = recorded([face], text, -1000)
        ours[text] = [widths, drawn(face, text), drawn(face, text, advances=tuple(range(30, 30 + len(text))))]
    assert ours == native


def test_hangul_keeps_the_spaces_beside_it_and_leaves_signs_to_items_of_their_own():
    native = NATIVE["items"]
    assert {text: sorted(members[0] for _, members, _ in text_items(text)) for text in native} == native


@pytest.mark.parametrize(
    "text, items",
    [
        ("\uff0c\u4e00", [0, 1]),
        ("\u4e00\uff0c", [0, 1]),
        ("\uff0c\u3001", [0]),
        # The sign of the euro is as Latin as the letter, and that of the sheqel is apart from all others.
        ("A\u20ac", [0]),
        ("\u20ac\u4e00", [0, 1]),
        ("\u20aa\u4e00", [0, 1]),
        # A digit joins what is before it, or what follows where it is first, unless it is raised or wide.
        ("A\u2026", [0, 1]),
        ("1\u2026A", [0, 2]),
        ("\u2026\u2605\u201c", [0]),
        ("1\xb2\uff11", [0, 1]),
    ],
)
def test_signs_as_wide_as_ideographs_are_items_apart_from_letters(text, items):
    assert [members[0] for _, members, _ in text_items(text)] == items
    assert is_one_item(text) == (len(items) == 1)


def test_the_last_glyph_of_an_item_of_hangul_keeps_its_width_when_squeezed():
    face, native = made(*OF_SCRIPTS["latn, without ''"]), NATIVE["squeezed"]
    assert {text: drawn(face, text, advances=tuple(range(30, 30 + len(text)))) for text in native} == native


@pytest.mark.parametrize("tag", NATIVE["forms of india"])
def test_windows_keeps_a_font_for_a_script_of_india_by_its_forms_of_a_letter_with_a_virama(tag):
    kept = []
    for rule in SCRIPT["ONE_RULE"]:
        for older in ([], ["older"]):
            glyphs, features, bits = SCRIPT["indian_font"](
                tag, ["ka", "ya", "ra", "virama", "classes", "kern", rule, *older]
            )
            letter = chr(SCRIPT["OLDER"][tag][0] + 0x15)
            if not lacking(letter, script_of(letter), made(glyphs, features, bits)):
                kept.append(", ".join([rule, *older]))
    assert kept == NATIVE["forms of india"][tag]


@pytest.mark.parametrize("tag", ["tml2", "mlm2"])
def test_a_font_for_tamil_or_malayalam_needs_three_tables_and_no_rules(tag):
    letter, parts = chr(SCRIPT["OLDER"][tag][0] + 0x15), ["ka", "classes", "kern", "liga", "ya"]
    without = [[part for part in parts if part != left_out] for left_out in ("classes", "kern", "liga")]
    faces = [made(*SCRIPT["indian_font"](tag, some)) for some in (parts, *without)]
    glyphs, features, bits = SCRIPT["indian_font"](tag, parts)
    faces.append(made(glyphs, features, {**bits, "hollow": True}))
    assert [bool(lacking(letter, script_of(letter), face)) for face in faces] == [False, True, True, True, False]
    assert drawn(faces[-1], letter) == drawn(faces[0], letter)


def thai_item(monkeypatch, face, text):
    """The glyphs of a text of one item, as the characters that the font has them for, and their widths."""
    runs, start = [], ComplexRun.__init__
    with monkeypatch.context() as patch:
        patch.setattr(ComplexRun, "__init__", lambda run, *args: runs.append(run) or start(run, *args))
        recorded([face], text, -1000)
    (item,) = runs[-1].items
    characters = {glyph: chr(code) for code, glyph in face.cmap.items()}
    return "".join(characters[glyph] for glyph in item.glyphs), item.advances


def test_older_fonts_have_other_forms_of_thai_marks_by_the_letters_that_they_are_on(monkeypatch):
    face = made(*OF_SCRIPTS[THAI])
    items = {text: thai_item(monkeypatch, face, text) for text in NATIVE["forms"]}
    assert {text: glyphs for text, (glyphs, _) in items.items()} == NATIVE["forms"]
    assert items[KO + MAI_EK][1] == [600, 0]


def test_a_form_of_a_thai_mark_that_a_font_lacks_is_the_ordinary_one(monkeypatch):
    """Windows shows a box for it."""
    assert thai_item(monkeypatch, made(*OF_SCRIPTS["thai: all"]), KO + MAI_EK)[0] == KO + MAI_EK


@pytest.mark.parametrize("name", NATIVE["ordinary"])
def test_ordinary_digits_come_from_another_font_where_one_with_rules_for_latin_lacks_some(name):
    glyphs = {f"u{ord(one):X}": (ord(one), 4321, (0, 0, 900, 900)) for one in " .,0123456789"}
    face, other = made(*OF_SCRIPTS[name]), FontFace(font_bytes("Microsoft Sans Serif", glyphs, "", unicode=1, pages=1))
    own, taken = face.advances(), {}
    for text in NATIVE["ordinary"][name]:
        _, widths = recorded([face, other], text, -1000)
        places = [at for at, one in enumerate(text) if one in "0123456789" and widths[at] != own[face.cmap[ord(one)]]]
        taken[text] = " ".join(map(str, places))
    assert taken == NATIVE["ordinary"][name]


def test_digits_that_no_font_has_all_of_are_drawn_as_they_are_and_reported():
    face = made(*OF_SCRIPTS["latn, without '9'"])
    fonts = FontCollection([face])
    dc = written(RasterContext(480, 96, fonts=fonts, background="white"), face, "\u05d012")
    assert "not all ordinary digits; Windows draws another font" in [one.reason for one in fonts.substitutions]
    assert ink(dc.image)


@pytest.mark.parametrize("beside", ["", "\u05d0\u05b8"])
@pytest.mark.parametrize(("letters", "taken"), [(printable[:95].replace("b", ""), True), ("b", False)])
def test_a_font_with_the_letter_b_keeps_its_own_symbols(letters, taken, beside):
    heart = {"heart": (0x2764, 700, (40, 0, 600, 600))}
    glyphs = {".notdef": (None, 1000, (0, 0, 900, 900))}
    glyphs |= {f"u{ord(one):X}": (ord(one), 620, (40, 0, 500, 700)) for one in letters}
    face = FontFace(font_bytes("Ours", glyphs | heart, "", unicode=1, pages=1))
    emoji = {".notdef": glyphs[".notdef"], "heart": (0x2764, 1373, (0, 0, 1300, 1000))}
    emoji = FontFace(font_bytes("Segoe UI Emoji", emoji, "", unicode=1, pages=1))
    fonts = FontCollection([face, emoji])
    picture = written(RasterContext(480, 96, fonts=fonts, background="white"), face, beside + "\u2764").image
    assert (ink(picture) != drawn(face, beside + "\u2764")) == taken


@pytest.mark.parametrize(
    ("text", "advances", "native"),
    [
        ("A\u0301\u0301A", (), "60-60:64-69 61-61:58-69 62-62:61-69 63-71:64-69"),
        ("A\u0301\u0301A", (6, 8, 7, 6), "60-65:64-69 76-76:58-60 77-77:61-63 81-86:64-69"),
        ("\u0301A", (), "60-60:64-69 61-61:62-69 62-65:64-69"),
    ],
)
def test_an_accent_that_a_font_calls_a_mark_has_no_width(text, advances, native):
    """Whatever width the font gives it, which doesn't count in the places of those after it either."""
    face = FontFace.from_path(Path(__file__).parents[1] / "fonts/marks.ttf")
    assert drawn(face, text, height=-10, advances=advances) == native


def test_a_bitmap_font_draws_its_missing_character_for_an_emoji():
    (face,) = BitmapFontFace.from_path(Path(__file__).parents[1] / "fonts/raster.fon")
    context = RasterContext(480, 96, fonts=FontCollection([face]), background="white")
    context.select_object(context.create_font(FontRequest(height=16, charset=1, face_name=face.family)))
    context.ext_text_out(60, 20, UnicodeText(FACE))
    assert ink(context.image)


def test_a_symbol_alone_that_a_font_lacks_comes_from_the_font_for_symbols():
    face = FontFace(font_bytes("Ours", SCRIPT["BASIC"], "", unicode=1, pages=1))
    emoji = {".notdef": (None, 1000, (0, 0, 900, 900)), "heart": (0x2764, 1373, (0, 0, 1300, 1000))}
    emoji = FontFace(font_bytes("Segoe UI Emoji", emoji, "", unicode=1, pages=1))
    fonts = FontCollection([face, emoji])
    picture = written(RasterContext(480, 96, fonts=fonts, background="white"), face, "\u2764").image
    assert ink(picture) != drawn(face, "\u2764")


@pytest.mark.parametrize(("name", "text", "wider"), (("upright", "A\u200d A", 4), ("kerned-signs", "\u201c \u2605", 0)))
def test_a_break_widens_where_gdi_measures_it_and_not_between_glyphs(name, text, wider):
    """The only substitutions of the first font are those for vertical text, and GDI measures its letters."""
    face = FontFace.from_path(Path(__file__).parents[1] / "fonts" / f"{name}.ttf")
    ends = []
    for breaks in ((0, 0), (1, 4)):
        context = RasterContext(480, 96, fonts=FontCollection([face]), background="white")
        context.set_text_justification(*breaks)
        image = written(context, face, text, height=-9).image
        ends.append(ImageOps.invert(image.convert("L")).getbbox()[2])
    assert ends[1] - ends[0] == wider


@pytest.mark.parametrize("name", NATIVE["joiners"])
def test_joiners_have_the_place_and_the_width_that_windows_gives_them(name):
    """After digits or a space, at either end of the text and beside signs of Thai and Lao, without and with advances."""
    face, native, ours = made(*WHOLE[name]), NATIVE["joiners"][name], {}
    for text in native:
        _, widths = recorded([face], text, -1000)
        ours[text] = [widths, drawn(face, text), drawn(face, text, advances=tuple(range(30, 30 + len(text))))]
    assert ours == native


@pytest.mark.parametrize("name", NATIVE["clusters"])
def test_characters_or_glyphs_of_one_cluster_share_its_width_as_windows_has_them(name):
    """The widths of a record, and the ink without widths and with two sets of them."""
    face, native, ours = made(*CLUSTERS[name]), NATIVE["clusters"][name], {}
    for text in native:
        _, widths = recorded([face], text, -1000)
        sets = (), range(30, 30 + len(text)), range(60, 60 + 3 * len(text), 3)
        ours[text] = [widths, *(drawn(face, text, advances=tuple(advances)) for advances in sets)]
    assert ours == native


@pytest.mark.parametrize("name", NATIVE["first letters"])
def test_windows_takes_hebrew_and_thai_from_another_font_without_the_first_letters(name):
    """The widths of a record for each text of letters that the font has, or None for text of another font."""
    face, native, ours = made(*FIRST[name]), NATIVE["first letters"][name], {}
    for text in native:
        ours[text] = (
            None if any(lacking(one, script_of(one), face) for one in text) else recorded([face], text, -1000)[1]
        )
    assert ours == native


def test_khmer_has_the_clusters_of_directwrite():
    """The glyphs of an EMF+ run, and the one that each character's cluster starts at."""
    face, ours = made(*SCRIPT["stacked_font"]()), {}
    for text in NATIVE["stacked"]:
        run = Shaping().shape(face, text, KHMER, lambda characters: [face.cmap.get(ord(one), 0) for one in characters])
        ours[text] = [run.glyphs, run.clusters]
    assert ours == NATIVE["stacked"]


def test_squeezed_hangul_moves_a_letter_read_from_the_right_that_follows_it():
    """The alef is of another font on Windows, where it ends 8 pixels further to the right."""
    face, native, ours = made(*WHOLE["hangul"]), NATIVE["squeezed before alef"], {}
    for text in native:
        last = drawn(face, text, advances=tuple(22 + at % 4 for at in range(len(text)))).split()[-1]
        ours[text] = int(last.split(":")[0].split("-")[1]) + 8
    assert ours == native


@pytest.mark.parametrize("name", NATIVE["called rules"])
def test_a_rule_that_another_calls_takes_no_glyphs_behind_those_of_the_other(name):
    """What GDI draws, None if in another font, and the glyphs, clusters, advances and offsets of DirectWrite, which had
    even these texts left to right."""
    ((glyphs, features, *more),) = (font for of, *font in CALLED if of == name)
    face, shaping, native, ours = made(glyphs, features, *more), Shaping(), NATIVE["called rules"][name], {}
    widths, script = (
        [width for _, width, *_ in glyphs.values()],
        {"latn": 1, "arab": 7, "dev2": 10, "thai": 20}[name[:4]],
    )
    for text, (ink, *_) in native.items():
        run = shaping.shape(face, text, script, lambda characters: [face.cmap.get(ord(one), 0) for one in characters])
        advances, offsets = run.positioned(0, len(run.glyphs), [widths[glyph] for glyph in run.glyphs], 1000)
        placed = [run.glyphs, run.clusters, [*advances], [[*offset] for offset in offsets]]
        ours[text] = [ink and drawn(face, text), *placed]
    assert ours == native


def turned_hebrew(face, size, cells, height, advances):
    """A picture of two letters at places and turns, in a font with other widths on the device than its outlines have."""
    context = RasterContext(128, size, fonts=FontCollection([face]), background="white")
    context.set_background_mode(1)
    context.set_text_alignment(24)
    for x, y, turn in cells:
        turned = {"escapement": turn, "orientation": turn}
        request = FontRequest(height=height, weight=400, charset=1, quality=3, face_name=face.family, **turned)
        context.select_object(context.create_font(request))
        context.ext_text_out(x, y, UnicodeText("\u05d0\u05d1"), advances=advances)
    return context.image


@pytest.mark.parametrize("name", NATIVE["turned hebrew"])
def test_turned_hebrew_has_the_widths_of_its_turned_font(name):
    """At five angles in explicit advances, in a font with a table of device widths and one whose letters set them."""
    face = FontFace.from_path(Path(__file__).parents[1] / f"fonts/hebrew-{name}.ttf")
    cells = (2, 28, 300), (30, 28, 450), (54, 28, 1200), (64, 14, 3450), (100, 4, 3000)
    assert ink(turned_hebrew(face, 32, cells, -12, (17, 13))) == NATIVE["turned hebrew"][name]


def test_turned_hebrew_has_the_widths_of_its_turned_font_without_rules_too():
    with TTFont(Path(__file__).parents[1] / "fonts/hebrew-fitted.ttf") as font:
        del font["GSUB"]
        font.save(data := BytesIO())
    face = FontFace(data.getvalue())
    image = turned_hebrew(face, 40, [(4, 34, 300)], -14, (24, 20))
    # The parts of the picture without ink of other text.
    parts = (0, 20, 30, 40), (25, 0, 39, 20)
    assert [ink(image.crop(part)) for part in parts] == NATIVE["turned hebrew without rules"]
