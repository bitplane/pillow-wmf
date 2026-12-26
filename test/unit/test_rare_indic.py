"""Rare sequences of letters and signs of the scripts of India, against what Windows made of them.

Each row of ``rare_indic.json`` holds a font of ``probe-windows-emfplus-indic.py``, the interface, the script, the
text, the glyphs, and the glyph that the cluster of each character starts at.
"""

import json
from functools import cache
from pathlib import Path
from types import SimpleNamespace

import pytest

from pillow_wmf import FontCollection, FontFace, gdi_indic
from pillow_wmf.complex_text import ComplexRun
from pillow_wmf.objects import FontRequest
from pillow_wmf.raster import RasterContext
from pillow_wmf.shaped_glyphs import INDIC, Shaping
from pillow_wmf.text_layout import TextRun

ROWS = json.loads(Path(__file__).with_name("rare_indic.json").read_text())


@pytest.fixture
def font_of(load_script):
    """What gives a font of the script by its name, with the names of its glyphs."""
    script = load_script("probe-windows-emfplus-indic.py")
    return cache(lambda name: (FontFace(script["numbered_font_bytes"](name)), [*script["font"](name)[0]]))


@pytest.mark.parametrize("interface", ["GDI", "GDI+"])
@pytest.mark.parametrize("font", sorted({row[0] for row in ROWS}))
def test_rare_sequences(font_of, font, interface):
    face, names = font_of(font)
    scripts = {newer: script for script, (newer, _) in INDIC.items()}
    wrong = []
    for _, _, tag, text, *expected in (row for row in ROWS if row[:2] == [font, interface]):
        if interface == "GDI":
            shaped, clusters = gdi_indic.glyphs(SimpleNamespace(cmap=face.cmap), face.script_shaper(tag), text, tag)
            glyphs = [glyph.glyph for glyph in shaped]
        else:
            cmap = lambda characters: [face.cmap.get(ord(character), 0) for character in characters]  # noqa: E731
            run = Shaping().shape(face, text, scripts[tag], cmap)
            glyphs, clusters = run.glyphs, run.clusters
        if [" ".join(names[glyph] for glyph in glyphs), clusters] != expected:
            wrong.append((tag, text, clusters, *expected))
    assert not wrong


@pytest.mark.parametrize(
    "text, names",
    [
        # GDI draws the glyph of a font for a space without a width, and gives it the width that it has.
        ("\u0915\u200b", ["u0915", "u200B"]),
        # A grapheme joiner is of the script before it, whatever joiners stand between them, but alone it is hidden.
        ("\u0915\u034f", ["u0915", "u034F"]),
        ("\u0915\u200d\u034f", ["u0915", "space", "u034F"]),
        ("\u034f\u0915", ["space", "u0915"]),
        # A joiner that ends a text stands on a dotted circle after a fraction or another sign, and not after a digit.
        ("\u0970\u200d", ["u0970", "u25CC", "space"]),
        ("\u09f4\u200d", ["u09F4", "u25CC", "space"]),
        ("\u0966\u200d", ["u0966", "space"]),
        # Accents that start a text have none.
        ("\u0953", ["u0953"]),
        ("\u0954\u0953", ["u0954", "u0953"]),
    ],
)
def test_gdi_items(font_of, text, names):
    """What GDI makes of a text whose characters are not all letters: the glyphs, all with widths but the blank one."""
    face, order = font_of("real")
    fonts = FontCollection([face])
    request = FontRequest(height=-1000, charset=1, quality=3, face_name="Pillow WMF Indic Real")
    preparation = RasterContext(1, 1, fonts=fonts)._text_preparation()
    items = ComplexRun(preparation, TextRun(request, face, text), False).items
    assert [order[glyph] for item in items for glyph in item.glyphs] == names
    assert [advance for item in items for advance in item.advances] == [150 * (name != "space") for name in names]


def test_signs_before_a_late_mark_are_kept(font_of):
    """Windows loses the tippi here, and we don't."""
    face, names = font_of("every")
    text = "\u0a30\u0a3e\u0a70\u200c"
    shaped, _ = gdi_indic.glyphs(SimpleNamespace(cmap=face.cmap), face.script_shaper("gur2"), text, "gur2")
    assert {"u0A30", "u0A3E", "u0A70"} <= {names[glyph.glyph] for glyph in shaped}


@pytest.mark.parametrize("rule, sign", [("sub I' lookup NESTED M;", "I"), ("sub I' lookup NESTED M' P';", "I.wide")])
def test_nested_rules_end_with_the_glyphs_of_the_outer_one(load_script, rule, sign):
    """Noto Sans Gujarati has a wide sign for m-pi this way, which Windows doesn't draw, as the rule only takes two."""
    glyphs = {".notdef": None, "anchored": None, "u0041": 65, "M": 0xAAE, "P": 0xAAA, "H": 0xACD, "I": 0xABF}
    glyphs |= {"space": 32, "M.half": None, "I.wide": None}
    features = f"""
        languagesystem DFLT dflt;
        languagesystem gjr2 dflt;
        lookup WIDE {{ sub I by I.wide; }} WIDE;
        lookup NESTED {{ sub I' lookup WIDE M.half' P'; }} NESTED;
        feature half {{ script gjr2; sub M H by M.half; }} half;
        feature pres {{ script gjr2; {rule.replace("M", "M.half")} }} pres;
    """
    script = load_script("probe-windows-emfplus-indic.py")
    features += script["placed"](glyphs, (), None)
    face = FontFace(script["numbered"]("Pillow WMF Nested", glyphs, features))
    shaper, text = face.script_shaper("gjr2"), "\u0aae\u0acd\u0aaa\u0abf"
    shaped, _ = gdi_indic.glyphs(SimpleNamespace(cmap=face.cmap), shaper, text, "gjr2")
    assert [[*glyphs][glyph.glyph] for glyph in shaped] == [sign, "M.half", "P"]
