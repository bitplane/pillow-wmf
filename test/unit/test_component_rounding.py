"""Accents lie where GDI puts them, whether or not FreeType rounds their offsets across: that depends on its version."""

from contextlib import contextmanager, nullcontext
from ctypes import byref, c_uint
from pathlib import Path

import freetype as ft
import pytest

from pillow_wmf import FontFace, font_queries
from pillow_wmf.components import UNROUNDED, WHOLE, shift_outline, sized_offsets
from pillow_wmf.emfplus.glyphs import GlyphSource, Smoothing
from pillow_wmf.freetype_face import FREETYPE, Face
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[2] / "test/fonts"
NAMES = "accent", "accent-whole", "accent-native"
MOST = 10**6
UNHINTED = ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_HINTING


@pytest.fixture
def kinds(load_script):
    """The letters of the accent fonts for each way of placing an accent, four of each."""
    return load_script("accent_font.py")["LETTERS"]


@contextmanager
def interpreter(version):
    """Run instructions as an older FreeType did. The older interpreter rounds offsets across in any version."""
    library, name = ft.get_handle(), (b"truetype", b"interpreter-version")
    usual = c_uint()
    with FREETYPE:
        assert not ft.FT_Property_Get(library, *name, byref(usual))
        assert not ft.FT_Property_Set(library, *name, byref(c_uint(version)))
        try:
            yield
        finally:
            ft.FT_Property_Set(library, *name, byref(usual))


def rounds_already() -> bool:
    """Whether the older interpreter is at work."""
    version = c_uint()
    assert not ft.FT_Property_Get(ft.get_handle(), b"truetype", b"interpreter-version", byref(version))
    return version.value == 35


def drawn(name, characters, qualities, smoothings) -> dict:
    """The letters through GDI and EMF+, at even and uneven sizes and at the one without instructions."""
    face, glyphs = FontFace.from_path(FONTS / f"{name}.ttf"), {}
    for quality in qualities:
        for em, width in ((20, 0), (16, 0), (18, 0), (20, 9), (20, 8)):
            font = face.at_size(em, width=width or None, quality=quality)
            glyphs |= {(quality, em, width, letter): font.glyph(letter, MOST) for letter in characters}
    for smoothing in smoothings:
        for em in (20, 16, 18, 19.6):
            scale = round(em * 0x10000)
            source = GlyphSource.create(face, (scale, 0, 0, scale), em, smoothing=smoothing)
            glyphs |= {
                (smoothing, em, letter): source.mask(face.cmap[ord(letter)], 0, 0, MOST) for letter in characters
            }
    return {key: (glyph.size, glyph.bearing, glyph.pixels) for key, glyph in glyphs.items()}


def differing(wanted, found):
    return [key for key in wanted if found[key] != wanted[key]]


@pytest.mark.parametrize("name", NAMES)
def test_unsmoothed_accents_are_the_same_where_freetype_rounds_across(kinds, name):
    arguments = name, "".join(kinds.values()), (3,), (Smoothing.NONE,)
    wanted = drawn(*arguments)
    with interpreter(35):
        found = drawn(*arguments)
    assert differing(wanted, found) == []


@pytest.mark.skipif(ft.version() >= (2, 14), reason="FreeType rounds these offsets itself")
def test_smoothed_accents_are_the_same_where_freetype_rounds_across(monkeypatch, kinds):
    """From 2.14 on it does so for a font whose instructions work across in ClearType, unless they can round offsets."""
    # As for variable fonts.
    monkeypatch.setattr(font_queries, "holding", lambda *_: ({}, [], []))
    load, composites = Face.load_glyph, FontFace.from_path(FONTS / "accent-native.ttf").composites
    rounded = []

    def loaded(self, index, flags):
        hinted = not flags & UNHINTED and self.size.y_ppem != 18
        smoothed = flags >> 16 & 15 != ft.FT_RENDER_MODE_MONO
        with interpreter(35) if hinted and not smoothed else nullcontext():
            load(self, index, flags)
        if hinted and smoothed and not rounds_already():
            scales = self.size.x_scale, self.size.y_scale
            shifts = composites.contour_shifts(
                index, sized_offsets(*scales, applied=(UNROUNDED, WHOLE), grids=(WHOLE, WHOLE))
            )
            if shifts is not None:
                rounded.append(index)
                shift_outline(self.glyph.outline, shifts)

    # Letters whose instructions leave the accent alone across.
    characters = "".join(kinds[kind] for kind in ("none", "still", "raised", "unrounded", "nested", "metrics", "far"))
    ways = (4, 5), [smoothing for smoothing in Smoothing if smoothing is not Smoothing.NONE]
    wanted = drawn("accent-native", characters, *ways)
    monkeypatch.setattr(Face, "load_glyph", loaded)
    assert differing(wanted, drawn("accent-native", characters, *ways)) == []
    assert rounded


def places(kinds, name, kind, quality, em=20):
    """Where the origins of a kind's four accents are, in 64ths of a pixel."""
    face = FontFace.from_path(FONTS / f"{name}.ttf")
    font, found = face.at_size(em, quality=quality), []
    for letter in kinds[kind]:
        font._load_placed(face.cmap[ord(letter)], font._target)
        found.append(font.font.glyph.outline.points[4])
    return found


# 0.3, 0.4, 0.6 and 0.7 pixels across, and 2.6, 2.7, 2.3 and 2.4 up.
ROUNDED = [(0, 192), (0, 192), (64, 128), (64, 128)]
SIXTEENTHS = [(20, 192), (28, 192), (40, 128), (44, 128)]


@pytest.mark.parametrize("name", NAMES)
def test_accents_are_rounded_before_the_instructions_of_their_letter_run(kinds, name):
    for kind in ("none", "still", "whole"):
        assert places(kinds, name, kind, 3) == ROUNDED
        assert places(kinds, name, kind, 5) == SIXTEENTHS
    # The letter's instructions move them on by a quarter of a pixel.
    assert places(kinds, name, "quarter", 3) == [(x + 16, y + 16) for x, y in ROUNDED]
    # At 18 pixels to the em the font turns its instructions off.
    assert places(kinds, name, "quarter", 3, em=18) == places(kinds, name, "none", 3, em=18)


@pytest.mark.parametrize("letters", ["far", "far-whole"])
def test_offsets_in_stretched_text_are_rounded_from_their_exact_place(kinds, letters):
    """FreeType's instructions see a width of whole pixels, 17 to the em here, not the 17.4 that letters are drawn at."""
    face = FontFace.from_path(FONTS / "accent.ttf")
    font = face.realize(Font(height=-20, width=8, quality=5), (1, 1))
    places = []
    for letter in kinds[letters]:
        font._load_placed(face.cmap[ord(letter)], font._target)
        places.append(font.font.glyph.outline.points[4][0])
    assert font.font.size.x_ppem == 17
    # The point is 178/64 across in the accent itself.
    assert [x - 178 for x in places] == [964, 968, 980, 984]


def test_emfplus_letters_run_their_instructions_as_cleartype_does():
    """Also in gray, and not without smoothing."""
    face, em = FontFace.from_path(FONTS / "accent.ttf"), 20 * 0x10000
    copies = {
        smoothing: GlyphSource.create(face, (em, 0, 0, em), 20, smoothing=smoothing)._instructed_as_cleartype()
        for smoothing in Smoothing
    }
    assert copies[Smoothing.NONE] is None
    assert copies[Smoothing.GRAY] == copies[Smoothing.CLEAR_TYPE] is not None
