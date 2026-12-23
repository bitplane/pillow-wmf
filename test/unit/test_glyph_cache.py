"""Glyph masks are unpacked exactly and cached within a byte budget."""

from ctypes import byref
from dataclasses import replace
from pathlib import Path

import freetype as ft
import pytest

from pillow_wmf.font import FontFace
from pillow_wmf.freetype_face import draw_outline, unpack_bitmap
from pillow_wmf.glyph import GLYPH_CACHE_BYTES, Glyph, GlyphCache
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[1] / "fonts"


def _per_sample(bitmap):
    packed = bitmap.buffer
    return bytes(
        255 if packed[y * bitmap.pitch + x // 8] & (128 >> (x % 8)) else 0
        for y in range(bitmap.rows)
        for x in range(bitmap.width)
    )


@pytest.mark.parametrize("name", ("curves.ttf", "symbols.ttf", "arabic-marks.ttf"))
def test_outlines_are_drawn_as_in_a_glyph_slot(name):
    """Also those between pixel centres, whose bitmap FreeType puts on the side that has more of them."""
    face = ft.Face(str(FONTS / name))
    face.set_char_size(3000 * 64)  # FreeType 2.14 refuses more than ten times this in the slot.
    thin = 0
    for across, down in ((900, 900), (9000, -700), (40, 3000), (3000, 40)):
        for index in range(1, min(40, face.num_glyphs)):
            drawn = []
            for draw in (_in_slot, draw_outline):
                face.load_glyph(index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
                outline = face.glyph.outline
                if not outline.n_contours:
                    break
                matrix = ft.Matrix(across * 65536 // 1000, 9000, 0, down * 65536 // 1000)
                ft.FT_Outline_Transform(byref(outline._FT_Outline), byref(matrix))
                drawn.append(draw(face.glyph if draw is _in_slot else outline))
            if drawn:
                assert drawn[0] == drawn[1]
                thin += 1 in drawn[0][1]
    assert thin


def _in_slot(slot):
    slot.render(ft.FT_RENDER_MODE_MONO)
    bitmap = slot.bitmap
    return (slot.bitmap_left, slot.bitmap_top), (bitmap.width, bitmap.rows), unpack_bitmap(bitmap)


@pytest.mark.parametrize("name", ("layout.ttf", "symbols.ttf", "encoding.ttf"))
def test_unpacked_masks_match_per_sample_reference(name):
    face = ft.Face(str(FONTS / name))
    padded = 0
    for size in (3, 7, 13, 21, 40):
        face.set_char_size(size * 64, size * 64, 72, 72)
        for index in range(min(face.num_glyphs, 40)):
            face.load_glyph(index, ft.FT_LOAD_TARGET_MONO | ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP)
            face.glyph.render(ft.FT_RENDER_MODE_MONO)
            bitmap = face.glyph.bitmap
            padded += bitmap.rows > 0 and bitmap.pitch != (bitmap.width + 7) // 8
            assert unpack_bitmap(bitmap) == _per_sample(bitmap)
    assert padded  # Rows wider than their samples must be among them.


def _glyph(index, size):
    return Glyph((size, 1), (0, 0), bytes(size), 1, index)


def test_cache_evicts_least_recently_used_within_budget():
    cache = GlyphCache(limit=10)
    for index in range(3):
        cache.store(index, _glyph(index, 4))
    assert list(cache) == [1, 2] and cache.size == 8
    assert cache.lookup(1).index == 1
    cache.store(3, _glyph(3, 4))
    assert list(cache) == [1, 3] and cache.size == 8
    assert cache.lookup(2) is None
    # A single glyph above the budget is still retained.
    cache.store(4, _glyph(4, 50))
    assert list(cache) == [4] and cache.size == 50
    cache.store(4, _glyph(4, 2))
    assert cache.size == 2


def test_evicted_glyphs_are_rerendered_identically(face):
    font = face.realize(Font(height=-40, quality=4, face_name=b"Pillow WMF Test"), (1, 1))
    font = replace(font, _glyphs=GlyphCache(limit=1))
    first = font.glyph("A", 100000)
    font.glyph("B", 100000)
    assert list(font._glyphs) == [face.cmap[ord("B")]]
    assert font.glyph("A", 100000) == first


def test_replaced_fonts_adopt_a_bounded_cache(face):
    font = face.realize(Font(height=-12, face_name=b"Pillow WMF Test"), (1, 1))
    assert isinstance(replace(font, _glyphs={})._glyphs, GlyphCache)


@pytest.mark.parametrize("copied", ("itself", "reflected", "unstyled"))
def test_turned_glyphs_are_cached_within_the_same_budget(copied):
    face = FontFace.bundled_sans()
    font = face.at_size(390, escapement=300, synthetic_bold=True).outlines
    font = {"itself": font, "reflected": font.reflected(True, False), "unstyled": font._unstyled()}[copied]
    indices = [face.cmap[code] for code in range(0x30, 0x7F) if code in face.cmap]
    first = font.glyph(indices[0], 1 << 20)
    drawn = [font.glyph(index, 1 << 20) for index in indices]
    held = sum(glyph.cost for glyph in font._glyphs.values())
    assert held <= GLYPH_CACHE_BYTES < sum(glyph.cost for glyph in drawn)
    assert indices[0] not in font._glyphs and font.glyph(indices[0], 1 << 20) == first
