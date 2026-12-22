"""Native ExtTextOutW runs of the controlled font under GM_ADVANCED world transforms.

``transformed_runs.json`` holds the pixels the ``glyph-transforms`` probe read
back for each run: text drawn at the device point (40, 48), or ``origin``, with the given
world transform, font height, escapement (and orientation, when it differs),
simulated style, explicit advances and alignment. Opaque runs draw white
text on a black background at a sub-pixel ``shift``, so only the cell shows.
"""

import json
from pathlib import Path

import pytest

from pillow_wmf import BitmapFontFace, FontCollection, FontFace, RasterContext
from pillow_wmf.font_scaler import scaler
from pillow_wmf.glyph import Glyph
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.text_layout import TextLayout
from pillow_wmf.turned_runs import _box, reflected_run, transformed_run

ROOT = Path(__file__).parents[1]
RUNS = json.loads((Path(__file__).with_name("transformed_runs.json")).read_text())
FONTS = FontCollection([FontFace.from_path(ROOT / "fonts/layout.ttf")])


@pytest.mark.parametrize(
    "run",
    RUNS,
    ids=[
        f"{r['case']}{r['height']}-{r['text']}-{r['align']}{'-dx' if r.get('advances') else ''}{'-opaque-' + str(r['shift']) if r.get('opaque') else ''}"
        for r in RUNS
    ],
)
def test_runs_match_native_pixels(run):
    dc = RasterContext(96, 96, fonts=FONTS, trace_calls=False)
    dc.set_graphics_mode(2)
    dc.set_background_mode(2 if run.get("opaque") else 1)
    if run.get("opaque"):
        dc.set_text_color(0xFFFFFF)
        dc.set_background_color(0)
    dc.set_text_alignment(run["align"])
    shift = run.get("shift", (0.0, 0.0))
    origin = run.get("origin", (40.0, 48.0))
    dc.set_world_transform(*run["transform"], origin[0] + shift[0], origin[1] + shift[1])
    escapement = run["escapement"]
    font = FontRequest(
        height=run["height"],
        escapement=escapement,
        orientation=run.get("orientation", escapement),
        weight=run.get("weight", 400),
        italic=run.get("italic", 0),
        quality=3,
        face_name="Pillow WMF Test",
    )
    dc.select_object(dc.create_font(font))
    dc.ext_text_out(0, 0, run["text"], advances=tuple(run.get("advances", ())))
    native = {(x0 + i, y) for y, x0, mask in run["rows"] for i, c in enumerate(mask) if c == "#"}
    image = dc.image
    ours = {(x, y) for y in range(96) for x in range(96) if image.getpixel((x, y)) != (255, 255, 255)}
    assert ours == native


def top_of_text(matrix):
    """The baseline's distance from the reference point of top-aligned text, along the ascender."""
    context = RasterContext(128, 128, fonts=FONTS, trace_calls=False)
    context.set_graphics_mode(2)
    context.set_world_transform(*matrix, 64.0, 64.0)
    context.select_object(context.create_font(FontRequest(height=-20, weight=400, quality=3, face_name=FACE)))
    context.set_background_mode(1)
    context.text_out(0, 0, "A")
    box = context.image.convert("L").point(lambda value: 255 - value).getbbox()
    return tuple(value - 64 for value in box)


FACE = "Pillow WMF Test"


def test_a_quarter_turn_takes_the_windows_cell_and_others_the_outlines():
    """The cell's ascent is 900, and the highest outline 700."""
    left, top, right, bottom = top_of_text((1.0, 0.0, 0.0, 1.0))
    assert bottom == 18 and top == 4
    left, top, right, bottom = top_of_text((0.0, 1.0, -1.0, 0.0))
    assert -left in (18, 19)
    # A rest that vanishes in 16.16 pixels per unit is none.
    assert top_of_text((-1e-7, 1.0, -1.0, 2e-7)) == (left, top, right, bottom)
    assert -top_of_text((0.02, 1.0, -1.0, 0.02))[0] < -left


def test_an_outline_at_45_degrees_moves_off_the_pixel_centres():
    diagonal, near = scaler((0.01, 0.01, 0.01, -0.01), 1000), scaler((0.01, 0.0099, 0.01, -0.0099), 1000)
    assert diagonal.diagonal and not scaler((0.01, 0.006, 0.006, -0.01), 1000).diagonal
    assert near.diagonal  # Each axis by itself: the rows, not the columns, are compared.
    assert not scaler((0.01, 0.0, 0.0, -0.01), 1000).diagonal


def test_a_reflected_run_reflects_its_origins_and_box_about_the_reference_point():
    # GDI's general box takes the reference pixel and one past the run's end:
    # along x it reflects about that pixel's centre, across y about the point.
    # Each glyph's strokes are already reflected about its pen, one pixel
    # left and two up from its mask: only the pens move.
    glyph = Glyph((2, 3), (1, -2), b"\xff" * 6, 4)
    layout = TextLayout(((11, 6, glyph), (15, 6, glyph)), background=_box(10, 0, 19, 10))
    reflected = reflected_run(layout, (-1, -1), 10, 8)
    assert [(left, top) for left, top, _ in reflected.glyphs] == [(11, 6), (7, 6)]
    assert reflected.background == _box(2, 6, 11, 16)


def test_a_turned_run_keeps_every_sample_of_a_smoothed_glyph():
    """A character that a raster face lacks comes from an outline face, as a ClearType mask of three samples a pixel."""
    # Two pixels across and one down.
    glyph = Glyph((2, 1), (0, 0), b"\1\2\3\4\5\6", 2, channels=3)
    layout = TextLayout(((10, 20, glyph),))
    turned = [transformed_run(layout, False, turns, 10, 20).glyphs[0] for turns in range(4)]
    assert [(left, top, *g.size) for left, top, g in turned] == [
        (10, 20, 2, 1),
        (10, 18, 1, 2),
        (8, 19, 2, 1),
        (9, 20, 1, 2),
    ]
    assert [g.pixels for _, _, g in turned] == [b"\1\2\3\4\5\6", b"\4\5\6\1\2\3", b"\6\5\4\3\2\1", b"\1\2\3\4\5\6"]


@pytest.mark.parametrize("world", ((-1, 0, 0, -1), (0, 1, -1, 0), (0, -1, 1, 0)))
def test_a_turned_raster_run_draws_the_characters_its_face_lacks(world):
    (raster,) = BitmapFontFace.from_path(ROOT / "fonts/bidi-raster.fon")
    dc = RasterContext(96, 96, fonts=FontCollection([raster]), trace_calls=False)
    dc.set_graphics_mode(2)
    dc.set_world_transform(*world, 48, 48)
    dc.select_object(dc.create_font(FontRequest(height=16, charset=177, face_name=raster.family)))
    dc.ext_text_out(0, 0, "\u0e01")
    assert dc.image.convert("L").getextrema()[0] < 255


@pytest.mark.parametrize(("escapement", "orientation"), ((300, 0), (0, 900), (200, 1100), (0, 450)))
def test_the_box_of_a_run_apart_from_its_glyphs_holds_their_ink(escapement, orientation):
    def bounds(background, text_color):
        dc = RasterContext(96, 96, fonts=FONTS, trace_calls=False)
        dc.set_graphics_mode(2)
        dc.set_background_mode(background)
        dc.set_background_color(0)
        dc.set_text_color(text_color)
        dc.set_text_alignment(24)
        font = FontRequest(
            height=-20, escapement=escapement, orientation=orientation, weight=400, quality=3, face_name=FACE
        )
        dc.select_object(dc.create_font(font))
        dc.ext_text_out(48, 48, "AB")
        return dc.image.convert("L").point(lambda value: 255 - value).getbbox()

    # White text leaves only the box to see.
    ink, box = bounds(1, 0), bounds(2, 0xFFFFFF)
    assert box[0] <= ink[0] and box[1] <= ink[1] and ink[2] <= box[2] and ink[3] <= box[3]


def test_an_orientation_alone_turns_the_glyphs():
    def ink(escapement, orientation):
        dc = RasterContext(96, 96, fonts=FONTS, trace_calls=False)
        dc.set_graphics_mode(2)
        dc.set_background_mode(1)
        dc.set_text_alignment(24)
        font = FontRequest(
            height=-20, escapement=escapement, orientation=orientation, weight=400, quality=3, face_name=FACE
        )
        dc.select_object(dc.create_font(font))
        dc.ext_text_out(48, 48, "A")
        image = dc.image.convert("L").point(lambda value: 255 - value)
        return image.crop(image.getbbox())

    turned = ink(0, 900)
    assert turned.size == ink(900, 900).size != ink(0, 0).size
    assert turned.tobytes() == ink(900, 900).tobytes()


@pytest.mark.parametrize("orientation", (0, 900, 1100))
def test_simulated_bold_widens_a_glyph_apart_from_its_escapement_once(orientation):
    def extents(weight):
        dc = RasterContext(96, 96, fonts=FONTS, trace_calls=False)
        dc.set_graphics_mode(2)
        font = FontRequest(
            height=-20, escapement=300, orientation=orientation, weight=weight, quality=3, face_name=FACE
        )
        dc.select_object(dc.create_font(font))
        return dc.measure_text({"x": 0, "y": 0, "text": UnicodeText("AAAAAAAA")})[1]

    # A pixel along the glyph's own baseline reaches no more than one along the escapement.
    assert 0 < sum(extents(700)) - sum(extents(400)) <= 8
