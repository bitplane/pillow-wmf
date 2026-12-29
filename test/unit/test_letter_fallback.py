"""Letters that an outline face lacks, against native GDI.

``letter_fallback.json`` holds what ``probe-windows-default-fallback.py --letters``
observed for the faces of ``default_fallback_cases.LETTER_FACES``, by font height,
face and text: the family of the other font a metafile DC recorded for the text,
if any, and its GetTextExtentExPointW extents. The pixels of Windows' fonts are
not kept: made-up faces with wide letters stand for them here.
"""

import json
from pathlib import Path

import default_fallback_cases
import pytest
from kerning_font import font_bytes

from pillow_wmf import FontCollection, FontFace, FontSubstitution, RasterContext, UnsupportedOperation
from pillow_wmf.constants import ETO_IGNORELANGUAGE, ETO_PDY
from pillow_wmf.emf import Recorder
from pillow_wmf.font_requests import substitutions_drawn
from pillow_wmf.objects import GlyphIndices, PolyText, UnicodeText
from pillow_wmf.wmf.objects import Font

NATIVE = json.loads(Path(__file__).with_name("letter_fallback.json").read_text())
TEXT, SIGNS = "Microsoft Sans Serif", "Segoe UI Symbol"
# Kanji come from a font linked to Windows' own, others from its fonts of emoji and of Hebrew.
FURTHER = {"\u3000", "\u4e00", "\u263a", "\u05d0"}
CASES = {
    f"{face} {height} {text.encode('unicode_escape').decode()}": (int(height), face, text, *found)
    for height, faces in NATIVE.items()
    for face, texts in faces.items()
    for text, found in texts.items()
    if not FURTHER & set(text)
}
PRIVATE = "\ue000\uf0b7"
LACKING = {".notdef": (None, 1000, (0, 0, 900, 900)), "space": (0x20, 1000, None)}
EMS = {TEXT: 2, SIGNS: 3}


@pytest.fixture(scope="module")
def faces():
    modules = default_fallback_cases.letter_modules().items()
    return {name.removeprefix("letters-").removesuffix(".ttf"): FontFace(data) for name, data in modules}


@pytest.fixture(scope="module")
def system():
    """Faces for Windows' own, whose letters are all two and three times as wide as the em, the missing glyph too."""
    made = []
    for family, ems in EMS.items():
        wide = 1000 * ems
        texts = [text for _, _, text, found, *_ in CASES.values() if found == family]
        has = sorted({one for text in texts for one in text} - {*"AB", "\u0378"})
        glyphs = {".notdef": (None, wide, (0, 0, wide - 100, 100)), "space": (0x20, wide, None)}
        glyphs |= {f"uni{ord(one):04X}": (ord(one), wide, (0, 0, wide - 100, 700)) for one in has}
        made.append(FontFace(font_bytes(family, glyphs, "")))
    return made


def context(face, *others, height=24, **options):
    dc = RasterContext(160, 48, fonts=FontCollection([face, *others], **options))
    dc.select_object(dc.create_font(Font(face_name=face.family.encode(), height=height, weight=400, quality=3)))
    return dc


def advances(dc, text):
    return list(dc.measure_text({"x": 0, "y": 0, "text": text})[1])


@pytest.mark.parametrize("name", CASES)
def test_the_letters_come_from_another_face_where_they_do_natively(faces, system, name):
    """A private character has the face's own missing glyph, whatever a metafile records."""
    height, face, text, family, *partial = CASES[name]
    face = faces[face]
    with substitutions_drawn() as substitutions:
        ours = advances(context(face, *system, height=height), UnicodeText(text))
    steps = [after - before for before, after in zip((0, *partial), partial, strict=False)]
    given = "" if ord("b") in face.cmap else "\u2010\u2013\u2022\u2190\u2713"
    taken = [bool(family) and one not in PRIVATE and (one in given or ord(one) not in face.cmap) for one in text]
    wide = [EMS[family] * abs(height) if other else step for step, other in zip(steps, taken, strict=True)]
    assert ours == wide
    assert not substitutions


def picture(dc, text, options=0, advances=()):
    dc.ext_text_out(4, 4, text, options=options, advances=advances)
    return dc.image.convert("RGB").tobytes()


@pytest.mark.parametrize(
    ("options", "advances", "extra"),
    [(ETO_IGNORELANGUAGE, (), 0), (ETO_PDY, (13, 0) * 3, 0), (0, (), 1)],
    ids=["language ignored", "offsets down", "character extra"],
)
def test_a_text_that_skips_the_language_pack_shows_the_missing_glyph(faces, system, options, advances, extra):
    pictures = []
    for others in (system, [FontFace(font_bytes(TEXT, LACKING, ""))]):
        dc = context(faces["bare"], *others)
        dc.set_text_character_extra(extra)
        pictures.append(picture(dc, UnicodeText("B!B"), options, advances))
    assert pictures[0] == pictures[1]


def test_another_font_that_stands_in_for_windows_is_reported(faces):
    with substitutions_drawn() as substitutions:
        dc = context(faces["bare"])
        assert advances(dc, UnicodeText("B!B")) != advances(dc, GlyphIndices((3, 0, 3)))
    assert set(substitutions) == {FontSubstitution(TEXT, "Liberation Sans", "bundled font")}


def test_a_missing_letter_is_refused_where_none_may_be_missing(faces, system):
    with pytest.raises(UnsupportedOperation):
        picture(context(faces["bare"], *system, missing_glyph="error"), UnicodeText("B\u0378B"))


def test_a_linked_font_comes_before_the_one_for_all_text(faces, system):
    glyphs = LACKING | {"!": (0x21, 700, (0, 0, 600, 700))}
    linked = FontFace(font_bytes("Linked", glyphs, ""))
    dc = context(faces["bare"], linked, *system, fallbacks={faces["bare"].family: ["Linked"]})
    assert advances(dc, UnicodeText("B!B")) == [13, 17, 13]


# The cell of a font -> the size that a metafile DC recorded for the letter that it lacks, at an em of 31 and of 1000.
SIZES = {
    (500, 120): (-23, -750),
    (850, 150): (-26, -750),
    (922, 210): (-31, -1000),
    (1079, 251): (-36, -1170),
    (1300, 350): (-43, -1410),
    (2000, 500): (-67, -2169),
    (4000, 1000): (-133, -4338),
    (700, 900): (-24, -759),
}


@pytest.mark.parametrize("cell", SIZES)
def test_the_other_font_is_smaller_and_larger_as_the_cells_are(cell):
    """That for all text has the cell of Windows' own here, which is 29 and 6 pixels at an em of 31."""
    letter = {"letter": (0x21, 1000, (0, 0, 900, 700))}
    ours = FontFace(font_bytes("Ours", LACKING, "", windows=cell))
    other = FontFace(font_bytes(TEXT, LACKING | letter, "", windows=(922, 208)))
    sizes = [-advances(context(ours, other, height=height), UnicodeText("!"))[0] for height in (-31, -1000)]
    assert sizes == list(SIZES[cell])


ALL = "\u2010\u2011\u2013\u2014\u2022\u2026\u2122\u2190\u2212\u25a0\u2713"
WESTERN = "".join(map(chr, range(0x21, 0x7F)))
SPARED = ALL.replace("\u2011", "")
ARROWS = "\u2190\u2212\u25a0\u2713"


@pytest.mark.parametrize("beside", ["", "B"])
@pytest.mark.parametrize(
    ("letters", "taken"),
    [
        ("B", SPARED),
        ("BMd", SPARED),
        ("Bb", ""),
        ('B"Mdr', ARROWS),
        (WESTERN.replace("b", ""), ARROWS),
        (WESTERN, ""),
    ],
)
def test_the_letters_of_a_font_tell_which_of_its_signs_windows_takes_from_another(letters, taken, beside):
    """As metafile DCs recorded for fonts with one more western letter, or one fewer, at a time."""
    glyphs = {f"u{ord(one):X}": (ord(one), 1000, (0, 0, 900, 700)) for one in ALL + letters}
    signs = {f"u{ord(one):X}": (ord(one), 3000, (0, 0, 900, 700)) for one in ALL}
    ours = FontFace(font_bytes("Ours", LACKING | glyphs, "", unicode=1, pages=1))
    others = [FontFace(font_bytes(SIGNS, LACKING | signs, ""))]
    found = [
        one for one in ALL if advances(context(ours, *others), UnicodeText(beside + one + beside))[len(beside)] > 48
    ]
    assert "".join(found) == taken
    # Without Windows' font nothing stands in for it, which is reported.
    with substitutions_drawn() as substitutions:
        assert advances(context(ours), UnicodeText(ALL))[-1] == advances(context(ours), UnicodeText("B" * len(ALL)))[-1]
    reason = "signs without western letters; Windows draws another font"
    assert substitutions == ([FontSubstitution("Ours", "Ours", reason)] if taken else [])


@pytest.mark.parametrize(("text", "taken"), [("B!B", False), ("B\u2010B", False), ("B\u2190B", True)])
def test_beside_an_arrow_a_font_of_whole_advances_loses_the_letters_it_lacks_too(text, taken):
    glyphs = {f"u{ord(one):X}": (ord(one), 1000, (0, 0, 900, 700)) for one in '"Mdr\u2010\u2190'}
    letter = {"letter": (ord("B"), 2000, (0, 0, 900, 700))}
    ours = FontFace(font_bytes("Ours", LACKING | glyphs, "", unicode=1, pages=1))
    other = FontFace(font_bytes(TEXT, LACKING | letter, ""))
    assert (advances(context(ours, other, height=-1000), UnicodeText(text))[0] == 2000) == taken


@pytest.mark.parametrize(("text", "options"), (("A", 0), ("b", ETO_IGNORELANGUAGE), ("\u2192", ETO_IGNORELANGUAGE)))
def test_a_replay_of_a_poly_text_takes_no_letters_from_another_face(faces, system, text, options):
    """PolyTextOut never does, but a replay draws its records as ExtTextOut."""
    face = faces["spaced"]
    recorder = Recorder(fonts=FontCollection([face, *system]))
    recorder.select_object(recorder.create_font(Font(face_name=face.family.encode(), height=24, quality=3)))
    recorder.poly_text_out([PolyText(4, 4, UnicodeText(text), 0, None, ())])
    assert [one.options for one in recorder.metafile().records if type(one).__name__ == "ExtTextOutW"] == [options]
