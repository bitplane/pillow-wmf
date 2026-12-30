"""Arabic runs as Uniscribe's string functions lay them out for the language pack."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, FontSubstitution, SystemFontCollection
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.complex_text import FALLBACK_FACE, Strike
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.raster import RasterContext
from pillow_wmf.text_preparation import TextPreparation

ROOT = Path(__file__).resolve().parents[1]
FONTS = FontCollection(FontFace.from_path(path) for path in sorted((ROOT / "fonts").glob("*.ttf")))
# Where no Microsoft Sans Serif is supplied, the marker face can stand in for it.
FALLING_BACK = FontCollection(
    [
        *(FontFace.from_path(path) for path in sorted((ROOT / "fonts").glob("*.ttf"))),
        *BitmapFontFace.from_path(ROOT / "fonts/raster.fon"),
    ],
    aliases={FALLBACK_FACE: "Pillow WMF Arabic Marks"},
)
FACE, MARKS_FACE = "Pillow WMF Arabic", "Pillow WMF Arabic Marks"
ALEF, BEH, LAM, HEH, FATHA, TATWEEL = "ا", "ب", "ل", "ه", "َ", "ـ"
NATIVE = json.loads(Path(__file__).with_name("arabic_runs.json").read_text())


def context(size=(480, 96), *, face=FACE, height=-50, fonts=FONTS, alignment=24, **fields):
    dc = RasterContext(*size, fonts=fonts)
    request = FontRequest(height=height, weight=400, charset=1, quality=3, face_name=face)
    dc.select_object(dc.create_font(replace(request, **fields)))
    dc.set_text_alignment(alignment)
    dc.set_background_mode(1)
    return dc


def ink(dc):
    """Column runs of drawn pixels, each with its vertical extent, as the native probe prints them."""
    image = dc.image.convert("L")
    runs = []
    for x in range(image.width):
        rows = [y for y in range(image.height) if image.getpixel((x, y)) != 255]
        span = (min(rows), max(rows)) if rows else None
        if span and runs and runs[-1][1:] == [x - 1, span]:
            runs[-1][1] = x
        elif span:
            runs.append([x, x, span])
    return " ".join(f"{first}-{last}:{top}-{bottom}" for first, last, (top, bottom) in runs)


@pytest.mark.parametrize(("text", "extent", "spaced", "inks"), [(*row[:3], row[3:]) for row in NATIVE])
def test_native_runs(text, extent, spaced, inks):
    advances = tuple(30 + 2 * index for index in range(len(text))) if spaced else ()
    for options, expected in zip((0, 0x80), inks * 2, strict=False):
        dc = context()
        dc.ext_text_out(40, 70, UnicodeText(text), options=options, advances=advances)
        assert ink(dc) == expected
    if not spaced:
        assert sum(context().measure_text({"x": 0, "y": 0, "text": UnicodeText(text)})[1]) == extent


def test_letters_that_the_bundled_font_lacks_too_stay_with_their_own():
    fonts = FontCollection(FontFace.from_path(path) for path in sorted((ROOT / "fonts").glob("*.ttf")))
    dc = context(face="Pillow WMF Test", fonts=fonts)
    dc.ext_text_out(40, 70, UnicodeText("A" + BEH))
    assert not fonts.substitutions


def refusing(monkeypatch, family):
    """GDI realizes no font in ``family``, and every other font it would."""
    realizes = TextPreparation._font_realizes
    monkeypatch.setattr(
        TextPreparation,
        "_font_realizes",
        lambda self, request, face: getattr(face, "family", None) != family and realizes(self, request, face),
    )


@pytest.mark.parametrize(
    ("text", "world", "escapement"),
    [
        (BEH * 2, None, 0),  # Its glyphs drawn.
        (BEH * 2, (0.8, 0.6, -0.6, 0.8, 30.0, -30.0), 0),  # Its widths measured by drawing.
        (BEH * 2, None, 300),  # Its cell measured by drawing.
        ("A1" + BEH, None, 0),  # A western item it draws as characters.
    ],
)
def test_a_run_whose_fallback_face_is_not_realized_draws_nothing(monkeypatch, text, world, escapement):
    """A font that cannot be realized fails the whole run, as one turned out of an axis does: not even its box is drawn.

    Windows realizes Microsoft Sans Serif wherever the controlled faces are
    realized, so only a face standing in for it can be refused alone.
    """

    def drawn():
        dc = context(face="Pillow WMF Test", fonts=FALLING_BACK, escapement=escapement)
        if world:
            dc.set_graphics_mode(2)
            dc.set_world_transform(*world)
        dc.set_background_color(0x00FFFF)
        dc.ext_text_out(40, 70, UnicodeText(text), options=2, rectangle=(10, 10, 400, 90))
        return dc.image.convert("L").getextrema() != (255, 255)

    assert drawn()
    refusing(monkeypatch, MARKS_FACE)
    assert not drawn()


@pytest.mark.parametrize(
    ("face", "text"),
    [
        # A face without Arabic layout, or without the letters at all; digits
        # missing from the face; a character only the fallback has.
        ("Pillow WMF Test", "A" + BEH * 2),
        ("Pillow WMF Raster", "A" + BEH * 2),
        (FACE, BEH + "١٣"),
        (FACE, BEH + "ِ" + BEH),
        (FACE, BEH + "é"),
    ],
)
@pytest.mark.parametrize("escapement", [0, 300])
def test_fallback_draws_what_the_face_cannot(face, text, escapement):
    dc = context(face=face, fonts=FALLING_BACK, height=-24, escapement=escapement, orientation=escapement)
    dc.ext_text_out(40, 70, UnicodeText(text))
    assert ink(dc)


LEGACY_FACE = "Pillow WMF Legacy Arabic"


@pytest.mark.parametrize("text", [BEH * 3, LAM + ALEF, HEH + BEH + HEH, BEH + FATHA + BEH])
def test_a_face_without_arabic_layout_falls_back_even_with_presentation_forms(text):
    """Windows draws such a face's Arabic in its fallback face, not the forms its character map has."""
    legacy, fallback = (context(face=face, fonts=FALLING_BACK, height=-24) for face in (LEGACY_FACE, MARKS_FACE))
    legacy.ext_text_out(40, 70, UnicodeText(text))
    fallback.ext_text_out(40, 70, UnicodeText(text))
    assert ink(legacy) == ink(fallback)


@pytest.mark.parametrize(
    ("paths", "selected", "reason"),
    [
        (("legacy-arabic.ttf", "arabic-marks.ttf"), MARKS_FACE, "glyph coverage"),
        (("legacy-arabic.ttf",), LEGACY_FACE, "no Arabic layout; Windows draws another font"),
    ],
)
def test_installed_fonts_report_the_arabic_fallback_they_draw_instead(paths, selected, reason):
    """Without Microsoft Sans Serif, another face with Arabic layout stands in, else the face's own letters."""
    fonts = SystemFontCollection(paths=[ROOT / "fonts" / name for name in paths])
    dc = context(face=LEGACY_FACE, fonts=fonts, height=-24)
    dc.ext_text_out(40, 70, UnicodeText(BEH * 3))
    assert ink(dc)
    assert FontSubstitution(LEGACY_FACE, selected, reason) in fonts.substitutions


def test_digits_need_the_whole_set():
    """The marks face has all ten Arabic-Indic digits; the plain one lacks most, for which Windows draws another."""
    fonts = FontCollection(FontFace.from_path(path) for path in sorted((ROOT / "fonts").glob("*.ttf")))
    whole, partial = (context(face=face, fonts=fonts) for face in (MARKS_FACE, FACE))
    whole.ext_text_out(40, 70, UnicodeText("١" + BEH))
    assert ink(whole)
    assert not fonts.substitutions
    partial.ext_text_out(40, 70, UnicodeText("١" + BEH))
    assert [(s.selected, s.reason.split(";")[0]) for s in fonts.substitutions] == [
        (FACE, "not all arabic-indic digits")
    ]


def test_extents_share_a_cluster_among_its_characters():
    """A ligature's advance divides among the letters it joins; a mark has a share of its letter's."""
    measured = context().measure_text({"x": 0, "y": 0, "text": UnicodeText(LAM + ALEF + BEH + FATHA)})[1]
    assert measured == (14, 14, 12, 13)


def test_recording_bounds_the_run_by_its_width():
    """A recording DC draws only a blank glyph as wide as the run, from its reference point."""
    text = UnicodeText("A " + BEH * 2)
    _, advances, box, position, *_ = context(alignment=25).measure_text({"x": 0, "y": 0, "text": text})
    assert advances == (30, 15, 21, 23)
    assert (box[0], box[2]) == (0, 89)
    assert position == (89, 0)


def test_character_extra_keeps_a_run_from_the_language_pack():
    dc = context()
    dc.set_text_character_extra(5)
    dc.ext_text_out(40, 70, UnicodeText(BEH * 2))
    # Nominal letters, left to right.
    assert ink(dc) == "40-41:67-74 70-71:67-74"


def test_break_extra_widens_only_items_gdi_measures():
    dc = context()
    dc.set_text_justification(1, 10)
    dc.ext_text_out(40, 70, UnicodeText("A " + BEH + " " + BEH))
    assert ink(dc) == "40-41:75-82 95-96:67-74 135-136:67-74"


@pytest.mark.parametrize("alignment", [24, 25, 26, 27, 30])
@pytest.mark.parametrize("escapement", [0, 900])
def test_alignment_and_current_position(alignment, escapement):
    dc = context((200, 200), height=-20, alignment=alignment, escapement=escapement, orientation=escapement)
    dc.move_to(100, 100)
    dc.ext_text_out(100, 100, UnicodeText("A " + BEH * 2))
    length = {25: 35, 27: -35}.get(alignment, 0)
    assert dc._state.position == ((100 + length, 100) if not escapement else (100, 100 - length))


@pytest.mark.parametrize(("turn", "page", "width"), ((0, 150, 5), (900, 150, 4), (2700, 150, 4), (900, 80, 5)))
def test_a_turned_letter_that_fills_its_units_can_measure_one_less(turn, page, width):
    """A beh of 8 pixels is 5 units wide, but the inverse of an uneven page's whole matrix is just below 5/8."""
    dc = context()
    dc.set_map_mode(8)
    dc.set_window_extent(80, page)
    dc.set_viewport_extent(128, 128)
    request = FontRequest(
        height=-22 * page // 150, weight=400, quality=3, face_name=FACE, escapement=turn, orientation=turn
    )
    strike = Strike(dc._text_preparation(), request, FONTS.resolve(request))
    assert strike.width(7) == width
