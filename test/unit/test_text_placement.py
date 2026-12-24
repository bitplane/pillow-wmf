"""Physical glyph indices and two-dimensional text placement."""

from pathlib import Path
from struct import pack

import pytest

from pillow_wmf import BitmapFontFace, FontCollection, FontFace, RasterContext
from pillow_wmf.gdi import InvalidOperation
from pillow_wmf.objects import EncodedText, GlyphIndices
from pillow_wmf.wmf.objects import Font


def context():
    face = FontFace.from_path(Path(__file__).parents[1] / "fonts/layout.ttf")
    dc = RasterContext(192, 128, fonts=FontCollection([face]))
    dc.select_object(dc.create_font(Font(height=-24, quality=3, face_name=face.family.encode())))
    dc.set_background_mode(1)
    dc.set_text_alignment(25)
    dc.move_to(80, 80)
    return dc


@pytest.mark.parametrize("suffix", [b"", b"Z"])
def test_glyph_ids_bypass_character_decoding_and_ignore_odd_tail(suffix):
    indexed, ordinary = context(), context()
    indexed.ext_text_out(0, 0, pack("<3H", 2, 3, 2) + suffix, options=0x10)
    ordinary.ext_text_out(0, 0, b"ABA")
    assert indexed.image.tobytes() == ordinary.image.tobytes()
    assert indexed._state.position == ordinary._state.position == (119, 80)


def test_glyph_ids_use_first_spacing_entries_not_byte_pair_sums():
    indexed, ordinary = context(), context()
    indexed.ext_text_out(0, 0, pack("<3H", 2, 3, 2), options=0x10, advances=(19, 23, 17, 31, 37, 41))
    ordinary.ext_text_out(0, 0, b"ABA", advances=(19, 23, 17))
    assert indexed.image.tobytes() == ordinary.image.tobytes()
    assert indexed._state.position == ordinary._state.position == (139, 80)


def test_invalid_glyph_ids_use_notdef_without_unicode_fallback():
    invalid, notdef = context(), context()
    invalid.ext_text_out(0, 0, pack("<3H", 0, 0xFFFF, 2), options=0x10)
    notdef.ext_text_out(0, 0, pack("<3H", 0, 0, 2), options=0x10)
    assert invalid.image.tobytes() == notdef.image.tobytes()
    assert invalid._state.position == (118, 80)


@pytest.mark.parametrize("name", ["layout.ttf", "raster.fon", "vector.fon"])
@pytest.mark.parametrize("angle,world", [(0, None), (300, None), (900, None), (0, (0.8, 0.6, -0.6, 0.8, 0, 0))])
@pytest.mark.parametrize("options,advances", [(0, (6, 6)), (0, (6,) * 4), (0x2000, (6,) * 4), (0x2000, (6,) * 7)])
def test_glyph_ids_need_an_advance_each_however_they_are_drawn(name, angle, world, options, advances):
    path = Path(__file__).parents[1] / "fonts" / name
    face = FontFace.from_path(path) if path.suffix == ".ttf" else BitmapFontFace.from_path(path)[0]
    dc = RasterContext(64, 64, fonts=FontCollection([face]))
    if world:
        dc.set_graphics_mode(2)
        dc.set_world_transform(*world)
    dc.select_object(dc.create_font(Font(height=-9, quality=3, escapement=angle, face_name=face.family.encode())))
    with pytest.raises(InvalidOperation, match="advance count"):
        dc.ext_text_out(30, 30, GlyphIndices((2, 3, 2)), options=options, advances=advances)


@pytest.mark.parametrize("alignment,position", [(25, (139, 67)), (27, (21, 67)), (31, (80, 80))])
def test_paired_advance_current_position(alignment, position):
    dc = context()
    dc.set_text_alignment(alignment)
    dc.ext_text_out(0, 0, b"ABA", options=0x2000, advances=(19, 7, 23, -5, 17, 11))
    assert dc._state.position == position


def test_paired_glyph_spacing_shares_character_placement():
    indexed, ordinary = context(), context()
    advances = (19, 7, 23, -5, 17, 11)
    indexed.ext_text_out(0, 0, pack("<3H", 2, 3, 2), options=0x2010, advances=advances * 2)
    ordinary.ext_text_out(0, 0, b"ABA", options=0x2000, advances=advances)
    assert indexed.image.tobytes() == ordinary.image.tobytes()
    assert indexed._state.position == ordinary._state.position == (139, 67)


def test_paired_output_without_spacing_is_a_native_noop():
    dc = context()
    before = dc.image.tobytes()
    dc.ext_text_out(0, 0, b"ABA", options=0x2000)
    assert dc.image.tobytes() == before
    assert dc._state.position == (80, 80)


def test_rotated_opaque_paired_output_bounds_positioned_cells():
    dc = context()
    dc.select_object(dc.create_font(Font(height=-24, quality=3, escapement=900, face_name=b"Pillow WMF Test")))
    dc.set_background_mode(2)
    args = dict(x=0, y=0, text=EncodedText(b"ABA"), options=0x2000, advances=(19, 7, 23, -5, 17, 11))
    layout, _ = dc.prepare_text(args)
    assert layout.background == ((51, 24), (88, 24), (88, 81), (51, 81))
    dc.ext_text_out(**args)
    assert dc._state.position == (67, 21)


@pytest.mark.parametrize("size,angle,cell", [(24, 1800, (22, 7)), (24, 900, (22, 8))])
def test_native_rotated_cell_metrics(size, angle, cell):
    face = FontFace.from_path(Path(__file__).parents[1] / "fonts/layout.ttf")
    assert face.at_size(size, escapement=angle).background_cell == cell


@pytest.mark.parametrize("size,angle,cell", [(24, 300, (18, 6)), (31, -300, (23, 7)), (19, 1200, (14, 5))])
def test_oblique_cell_uses_outline_bounds_not_normalized_windows_metrics(size, angle, cell):
    face = FontFace.from_path(Path(__file__).parents[1] / "fonts/layout.ttf")
    # The outline box and Windows cell are independent font inputs.
    face.ascent, face.descent = 1100, 400
    frame = face.through(face.at_size(size, escapement=angle).path_outlines.matrix).frame()
    assert (frame.ascent, frame.descent) == (16 * cell[0], 16 * cell[1])


def prepared(font, alignment, text=b"AB", *, angle=0, height=-12, charset=0, layout=0, options=0):
    """How a run is laid out from (80, 40) under an alignment."""
    fonts = Path(__file__).parents[1] / "fonts"
    face = (BitmapFontFace.from_path(fonts / font)[0]) if font.endswith(".fon") else FontFace.from_path(fonts / font)
    dc = RasterContext(160, 160, fonts=FontCollection([face]))
    dc.set_layout(layout)
    logical = Font(height=height, quality=3, escapement=angle, charset=charset, face_name=face.family.encode())
    dc.select_object(dc.create_font(logical))
    dc.set_background_mode(2)
    dc.set_text_alignment(alignment)
    dc.move_to(80, 40)
    return dc.prepare_text(dict(x=80, y=40, text=EncodedText(text), options=options))[0]


@pytest.mark.parametrize("angle", [0, 900, 300])
@pytest.mark.parametrize("font", ["layout.ttf", "raster.fon", "vector.fon"])
@pytest.mark.parametrize("update", [0, 1])
def test_half_an_alignment_is_read_alike_whichever_way_text_runs(font, angle, update):
    def layout(alignment, **page):
        return prepared(font, alignment | update, angle=angle, **page)

    assert layout(0x10) == layout(0x18) != layout(0)
    assert layout(4) == layout(2) != layout(0)
    assert layout(4, layout=1) == layout(6, layout=1) != layout(2, layout=1)


@pytest.mark.parametrize("angle", [0, 900, 300])
def test_parts_of_a_half_centered_run_start_where_left_aligned_ones_do(angle):
    lone, left, right = (
        prepared("bidi.ttf", alignment | 1, b"|A||B", angle=angle, charset=177, options=0x80) for alignment in (4, 0, 2)
    )
    assert left.parts  # Drawn apart from the background.
    assert lone.glyphs == left.glyphs != right.glyphs
    assert lone.background == right.background != left.background
    assert lone.position == (left.position[0] - 80, left.position[1] - 40)
