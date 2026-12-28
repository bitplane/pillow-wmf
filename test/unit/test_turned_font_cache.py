"""Turned text draws each glyph once for all the runs of one font, and never with another font's glyphs."""

import inspect
from dataclasses import fields
from itertools import combinations, product

from pillow_wmf import Font, FontCollection, FontFace, RasterContext
from pillow_wmf.constants import GM_ADVANCED
from pillow_wmf.transformed_font import TransformedFont

TURNED = (0.015, 0.004, 0.004, -0.015)
# Two values that set fonts apart for each argument of ``FontFace.through``.
ARGUMENTS = {
    "matrix": (TURNED, (0.015, 0.005, 0.005, -0.015)),
    "quality": (3, 5),
    "advance_matrix": (None, (0.02, 0, 0, -0.02)),
    "unit_matrix": (None, TURNED),
    "reversed_escapement": (False, True),
    "synthetic_bold": (False, True),
    "synthetic_italic": (False, True),
    "blank": (False, True),
    "proportional": (False, True),
}


def _context(fonts):
    context = RasterContext(120, 120, fonts=fonts)
    context.set_graphics_mode(GM_ADVANCED)
    return context


def _draw(context, transform=(1, 0.25, -0.25, 1, 20, 20), **font):
    font = Font(**{"height": -20, "quality": 5, "face_name": b"Liberation Sans"} | font)
    context.set_world_transform(*transform)
    context.select_object(context.create_font(font))
    context.text_out(0, 0, b"ABBA")
    return context.image.tobytes()


def _settings(font):
    return {field.name: getattr(font, field.name) for field in fields(font) if not field.name.startswith("_")}


def test_every_argument_sets_a_turned_font_apart():
    assert list(ARGUMENTS) == list(inspect.signature(FontFace.through).parameters)[1:]
    face = FontFace.bundled_sans()
    first = {name: values[0] for name, values in ARGUMENTS.items()}
    variants = [first] + [first | {name: values[1]} for name, values in ARGUMENTS.items()]
    fonts = [face.through(**variant) for variant in variants]
    assert all(one is not other for one, other in combinations(fonts, 2))
    for variant, font in zip(variants, fonts, strict=True):
        assert face.through(**variant) is font
        alone = _settings(FontFace.bundled_sans().through(**variant))
        # What the face reads on demand has no equality of its own.
        shared = ("ink_spans", "ink_heights", "composites", "strike", "programs", "instructions")
        assert {name: value for name, value in _settings(font).items() if name not in shared} == {
            name: value for name, value in alone.items() if name not in shared
        }


def test_turned_runs_share_their_glyphs(monkeypatch):
    drawn = []
    draw = TransformedFont._draw
    monkeypatch.setattr(TransformedFont, "_draw", lambda font, *args: drawn.append(args[0]) or draw(font, *args))
    fonts = FontCollection([FontFace.bundled_sans()])
    pictures = {_draw(_context(fonts)) for _ in range(3)}
    assert len(pictures) == 1 and len(drawn) == 2


def test_shared_turned_fonts_draw_as_fresh_ones():
    turns = ((1, 0.25, -0.25, 1, 20, 20), (0, 1, -1, 0, 60, 10), (-1, 0, 0, 1, 100, 20), (1, 0, 0.5, 1, 10, 20))
    styles = ({}, {"weight": 700}, {"italic": 1}, {"quality": 3}, {"quality": 4}, {"escapement": 300})
    shared = FontCollection([FontFace.bundled_sans()])
    jobs = list(product(turns, styles))
    fresh = [_draw(_context(FontCollection([FontFace.bundled_sans()])), turn, **style) for turn, style in jobs]
    assert len(set(fresh)) == len(jobs)
    for _ in range(2):
        assert [_draw(_context(shared), turn, **style) for turn, style in jobs] == fresh


def test_turned_fonts_are_bounded_with_the_sizes():
    face = FontFace.bundled_sans()
    size = face.at_size(20)
    for angle in range(50):
        face.through((0.015, 0.001 * angle, 0.001 * angle, -0.015))
        assert face.at_size(20) is size
    assert len(face._sizes) == 32
