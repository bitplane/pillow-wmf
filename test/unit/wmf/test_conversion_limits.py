"""What an EMF draws beyond the numbers of GDI or without a record of a WMF, held in a WMF all the same."""

import struct
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, FontRequest, RasterContext, emf, play, wmf
from pillow_wmf.bitmap import RGBBitmap, encode_dib24
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.emf import variable
from pillow_wmf.mapping import ReferenceDevice

FONTS = Path(__file__).parents[3] / "test/fonts"
DEVICE = ReferenceDevice((1024, 768), (271, 203), (270936, 203200))
FRAME = 0, 0, 3388, 3383  # 128 pixels of that device.
BLACKNESS, PATCOPY, SRCCOPY = 0x000042, 0xF00021, 0xCC0020
FAR = 1 << 28


def recorded(draw, *, fonts=None):
    recorder = emf.Recorder(device=DEVICE, fonts=fonts)
    recorder.select_object(recorder.create_brush(0, 0xFF8000, 0))
    draw(recorder)
    return emf.Metafile.from_bytes(recorder.metafile(frame=FRAME).to_bytes())


def drawn(metafile, fonts=None):
    context = RasterContext(128, 128, fonts=fonts)
    play(metafile, context, rect=(0, 0, 128, 128))
    return context.image.convert("RGB").tobytes()


def held(metafile, fonts=None):
    """The WMF, which draws the same, with nothing left out."""
    found = wmf.from_emf(metafile, embed=False, fonts=fonts)
    assert drawn(found, fonts) == drawn(metafile, fonts)
    return found


def path(draw, name):
    def calls(dc):
        dc.begin_path()
        draw(dc)
        dc.end_path()
        getattr(dc, name)()

    return calls


def far_curve(dc):
    dc.poly_bezier(((10, 10), (FAR // 2, 40), (30, 60), (50, 50)))


def with_pen(width, draw):
    def calls(dc):
        dc.select_object(dc.create_pen(0, width, 0x8000))
        draw(dc)

    return calls


@pytest.mark.parametrize(
    "draw",
    [
        lambda dc: dc.rectangle(10, 10, FAR + 90, 60),
        lambda dc: dc.ellipse(-FAR, 10, 90, 60),
        lambda dc: dc.pat_blt(10, 10, 2**31 - 1, 30, PATCOPY),
        lambda dc: dc.pat_blt(FAR, 10, 40 - FAR, 30, BLACKNESS),
        lambda dc: dc.stretch_dib(
            10, 10, FAR, 30, 0, 0, 4, 4, SRCCOPY, 0, encode_dib24(RGBBitmap(4, 4, bytes(range(48))))
        ),
        lambda dc: dc.gradient_fill(0, ((10, 10, 0, 0, 0, 0), (FAR, 60, 65280, 0, 0, 0)), ((0, 1),)),
        with_pen(5, far_curve),
        with_pen(5, path(far_curve, "stroke_path")),
        with_pen(5, path(far_curve, "stroke_and_fill_path")),
        with_pen(FAR + 9, lambda dc: dc.rectangle(10, 10, 60, 60)),
    ],
    ids=["rectangle", "ellipse", "fill", "backwards", "bitmap", "gradient", "curve", "path", "filled-path", "pen"],
)
def test_what_overflows_in_gdi_is_held_as_it_draws_it(draw):
    held(recorded(draw))


def test_a_far_curve_doesnt_matter_to_the_next_path():
    def draw(dc):
        path(far_curve, "stroke_path")(dc)
        path(lambda dc: dc.rectangle(10, 10, 60, 60), "stroke_path")(dc)

    kinds = [type(record).__name__ for record in held(recorded(draw)).records]
    assert "Polyline" in kinds or "PolyPolygon" in kinds


@pytest.mark.parametrize("corner", (3000, 40000, -FAR))
def test_corners_larger_than_their_box_are_as_large_as_it(corner):
    found = held(recorded(lambda dc: dc.round_rect(10, 10, 60, 50, corner, corner)))
    (record,) = [record for record in found.records if type(record) is wmf.fixed.RoundRect]
    assert record.ellipse_width == record.right - record.left
    assert record.ellipse_height == record.bottom - record.top


def test_a_hatch_without_a_background_starts_at_the_origin_of_the_brush():
    def draw(dc):
        dc.pat_blt(30, 0, 9, 99, BLACKNESS)
        dc.select_object(dc.create_brush(2, 0x0000FF, 3))
        dc.set_background_mode(1)
        dc.set_brush_origin(3, 2)
        dc.rectangle(10, 10, 60, 60)

    held(recorded(draw))


@pytest.mark.parametrize(
    "figure",
    [
        lambda dc: dc.rectangle(10, 10, 3000, 60),
        lambda dc: dc.polygon(tuple((x % 100 + 10, 20 + x % 2) for x in range(40000))),
    ],
    ids=["far", "many points"],
)
def test_a_path_that_is_only_filled_has_no_outline(figure):
    def draw(dc):
        dc.select_object(dc.create_brush(0, 0xFFFFFF, 0))
        path(figure, "fill_path")(dc)

    metafile = recorded(draw)
    assert set(drawn(metafile)) == {255}
    held(metafile)


def test_a_miter_that_could_reach_too_far_draws_nothing():
    def draw(dc):
        dc.set_miter_limit(2.0**25)
        with_pen(8, lambda dc: dc.rectangle(10, 10, 60, 60))(dc)

    metafile = recorded(draw)
    assert set(drawn(metafile)) == {255}
    held(metafile)


def test_what_shines_through_in_an_embedded_metafile_knows_what_is_below():
    pixels = encode_dib24(RGBBitmap(8, 8, bytes((250, 10, 90)) * 64))

    def draw(dc):
        dc.pat_blt(0, 0, 40, 99, PATCOPY)
        dc.alpha_blend(20, 20, 50, 50, 0, 0, 8, 8, 0x00800000, pixels)

    inner = recorded(draw).to_bytes()
    comment = struct.pack("<II4iI", 0x43494447, 0x40000004, 0, 0, 128, 128, 1)
    comment += struct.pack("<4I", 0x464D4520, 0x10000, len(inner), len(comment) + 16) + inner
    held(emf.Metafile.build([variable.Comment(comment)], frame=(0, 0, 3387, 3387)))


def test_shaped_letters_that_a_larger_font_joins_are_outlines_of_their_own_size():
    fonts = FontCollection([FontFace.from_path(FONTS / "arabic.ttf")])

    def draw(dc):
        font = FontRequest(height=-12, escapement=300, orientation=300, charset=178, face_name="Pillow WMF Arabic")
        dc.set_graphics_mode(2)
        dc.set_world_transform(1.5, 0.0, 0.5, 1.0, 0.0, 0.0)
        dc.select_object(dc.create_font(font))
        dc.text_out(20, 60, "\u0628\u0628 A")

    metafile = recorded(draw, fonts=fonts)
    found = wmf.from_emf(metafile, embed=False, fonts=fonts)
    assert any(type(record).__name__ == "PolyPolygon" for record in found.records)


@pytest.mark.parametrize("text", ["Abc", "A\u4e00\u0416c"])
@pytest.mark.parametrize("turn", [(-1.0, 0.0, 0.0, 1.0, 100.0, 0.0), (1.0, 0.0, 0.7, 1.0, 0.0, 0.0)])
def test_a_font_of_lines_is_held_where_a_wmf_cant_write_it(text, turn):
    (face,) = BitmapFontFace.from_path(FONTS / "vector.fon")
    fonts = FontCollection([face])

    def draw(dc):
        dc.select_object(dc.create_font(FontRequest(height=16, face_name=face.family, charset=1)))
        dc.set_graphics_mode(2)
        dc.set_world_transform(*turn)
        dc.text_out(10, 20, text)

    metafile = recorded(draw, fonts=fonts)
    assert len(set(drawn(metafile, fonts))) > 1
    held(metafile, fonts)
