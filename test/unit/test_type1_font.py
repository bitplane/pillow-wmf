"""PostScript Type 1 fonts, which are drawn like an OpenType font with the same letters."""

import random
import tracemalloc
from contextlib import suppress
from io import BytesIO
from time import process_time
from types import SimpleNamespace

import pytest
from fontTools.pens.recordingPen import DecomposingRecordingPen
from fontTools.ttLib import TTFont

from pillow_wmf import FontFace, FormatError
from pillow_wmf.budget import WorkClock
from pillow_wmf.type1_font import as_opentype


@pytest.fixture
def made(load_script):
    return SimpleNamespace(**load_script("type1_font.py"))


def converted(data, metrics=b"", design=None, work=10**9):
    return as_opentype(data, metrics, design, WorkClock(work))


def charstrings(data):
    glyphs = TTFont(BytesIO(data))["CFF "].cff.topDictIndex[0].CharStrings
    return {name: glyphs[name] for name in glyphs.keys()}  # noqa: SIM118 - it is no dictionary


def outlines(data):
    """What each glyph draws, by its name in the outlines, without where the pen goes for nothing."""
    glyphs = charstrings(data)
    found = {}
    for name, glyph in glyphs.items():
        pen = DecomposingRecordingPen(glyphs)
        glyph.draw(pen)
        found[name] = pen.value
    return found


def programs(data):
    glyphs = charstrings(data)
    for glyph in glyphs.values():
        glyph.decompile()
    return {name: glyph.program for name, glyph in glyphs.items()}


@pytest.mark.parametrize("text", [False, True])
def test_a_font_is_that_of_its_opentype_twin(made, text):
    own, twin = converted(made.font_bytes(text=text), made.metrics_bytes()), made.twin_bytes()
    assert outlines(own).keys() == outlines(twin).keys()
    for name, drawn in outlines(twin).items():
        assert outlines(own)[name] == drawn, name
    one, other = FontFace(own), FontFace(twin)
    for name in ("family", "weight", "italic", "design_advances", "cmap", "symbol", "codepages"):
        assert getattr(one, name, None) == getattr(other, name, None), name
    font, expected = TTFont(BytesIO(own)), TTFont(BytesIO(twin))
    for table, names in {
        "OS/2": ("usWinAscent", "usWinDescent", "xAvgCharWidth", "yStrikeoutPosition", "yStrikeoutSize"),
        "hhea": ("ascent", "descent", "lineGap"),
        "post": ("underlinePosition", "underlineThickness", "italicAngle"),
        "head": ("unitsPerEm", "xMin", "yMin", "xMax", "yMax"),
    }.items():
        for name in names:
            assert getattr(font[table], name) == getattr(expected[table], name), name


def test_hints_are_those_of_the_twin(made):
    own, twin = programs(converted(made.font_bytes())), programs(made.twin_bytes())
    # An outline has the same stems, and the same of them where they change.
    for name in "ACD":
        stems = [step for step in ("hstem", "vstem") if step in twin[name]]
        assert [step for step in own[name] if step in ("hstem", "vstem")] == stems
        end = twin[name].index(stems[-1]) + 1 if stems else 1
        assert own[name][:end] == twin[name][:end]
    masks = [[step for step in program["E"] if isinstance(step, bytes)] for program in (own, twin)]
    assert masks[0] == masks[1]
    assert own["E"][: own["E"].index("hintmask")] == twin["E"][: twin["E"].index("hintmask")]


def test_what_a_font_has_no_metrics_file_for_comes_from_the_font(made):
    face = FontFace(converted(made.font_bytes()))
    font = TTFont(BytesIO(converted(made.font_bytes())))
    assert (face.family, font["OS/2"].usWinAscent, font["OS/2"].usWinDescent) == (made.FAMILY, 920, 10)


def test_a_symbol_font_has_its_own_codes(made):
    codes = {33: "a1", 200: "a2"}
    glyphs = {"a1": made.GLYPHS["A"], "a2": made.GLYPHS["C"]}
    for metrics in (b"", made.metrics_bytes(charset=2)):
        face = FontFace(converted(made.font_bytes(glyphs, encoding=codes), metrics))
        assert (face.symbol, face.cmap) == (True, {0xF021: 1, 0xF0C8: 2})
    # A font without .notdef gets one, which has to be the first glyph.
    assert [face.design_advances[glyph] for glyph in range(3)] == [500, 600, 640]
    # Its glyphs may well be characters, only not those of the codes.
    glyphs = {"alpha": made.GLYPHS["A"], "beta": made.GLYPHS["C"], "one": made.GLYPHS["B"]}
    greek = FontFace(converted(made.font_bytes(glyphs, encoding={49: "one", 97: "alpha", 98: "beta"})))
    assert (greek.symbol, sorted(greek.cmap)) == (True, [0xF031, 0xF061, 0xF062])


@pytest.mark.parametrize(
    ("design", "bar", "advance"),
    [
        (None, 100, 500),
        ((200, 300), 100, 500),
        ((800, 300), 300, 700),
        ((800, 700), 300, 1100),
        ((500, 300), 150, 550),  # A quarter of the way, by the map of the axis.
        ((650, 500), 225, 825),
        ((0, 9999), 100, 900),  # No further than the masters.
    ],
)
def test_a_design_of_a_font_with_masters(made, design, bar, advance):
    data = converted(made.masters_bytes(), design=design)
    face = FontFace(data)
    glyph = outlines(data)["A"]
    across = [x for _, points in glyph for x, _ in points]
    assert (min(across), max(across), face.design_advances[face.cmap[65]]) == (50, 50 + bar, advance)
    private = TTFont(BytesIO(data))["CFF "].cff.topDictIndex[0].Private
    assert private.StdVW == bar
    assert bool(private.ForceBold) == (bar >= 200)


def test_masters_of_a_grid_and_others(made):
    # Masters on one axis are a grid as well, however many there are.
    grid = {"places": "[[0] [0.5] [0.75] [1]]", "steps": "[[[0 0] [100 1]]]"}
    for value, bar in ((0, 100), (50, 300), (75, 100), (100, 300), (25, 200)):
        across = [
            x for _, points in outlines(converted(made.masters_bytes(**grid), design=(value,)))["A"] for x, _ in points
        ]
        assert max(across) - min(across) == bar
    with pytest.raises(FormatError, match="between the others"):
        converted(made.masters_bytes(places="[[0 0] [1 0] [0.5 0.5] [1 1]]"), design=(200, 300))
    with pytest.raises(FormatError, match="a value for each axis"):
        converted(made.masters_bytes(), design=(200,))
    with pytest.raises(FormatError, match="no axes"):
        converted(made.font_bytes(), design=(200,))


def damaged(made, glyph, **options):
    return made.font_bytes(made.GLYPHS | {"A": glyph}, **options)


@pytest.mark.parametrize(
    "glyph",
    [
        b"\xff\1",
        "0 600 hsbw 99 callsubr endchar",
        "0 600 hsbw return",
        "0 600 hsbw 5 rlineto endchar",
        "0 600 hsbw 1 0 div 0 rlineto endchar",
        "0 600 hsbw 1 callsubr 0 0 0 0 callsubr endchar",
        "0 600 hsbw 0 0 0 65 3 seac",
        "0 600 hsbw 99999 0 rlineto endchar",
        "0 600 hsbw 0 0 rmoveto 1 2 3 4 5 6 1 14 callothersubr endchar",
        "0 600 hsbw " + "1 " * 300 + "endchar",
        "0 600 hsbw " + "".join(f"{place} 1 hstem " for place in range(100)) + "endchar",
    ],
)
def test_damaged_glyphs(made, glyph):
    with pytest.raises(FormatError):
        converted(damaged(made, glyph))


def test_what_is_cut_off_or_changed_ends_soon(made):
    whole = made.font_bytes(), made.masters_bytes()
    values = random.Random(692)
    clock = process_time()
    for count in range(1200):
        data = bytearray(whole[count % 2])
        if count % 3:
            for _ in range(values.randrange(1, 6)):
                data[values.randrange(len(data))] = values.randrange(256)
        else:
            del data[values.randrange(len(data)) :]
        design = (500, 500) if count % 2 else None
        with suppress(FormatError):
            FontFace(converted(bytes(data), made.metrics_bytes()[: values.randrange(300)], design))
    # What is encrypted hides from that. Here it is changed first.
    for _ in range(1200):
        clear, secret = made.program()
        secret = bytearray(secret)
        for _ in range(values.randrange(1, 4)):
            secret[values.randrange(len(secret))] = values.randrange(256)
        with suppress(FormatError):
            FontFace(converted(clear + made.encrypt(b"wmf\xff" + bytes(secret), 55665)[0]))
    assert process_time() - clock < 60


def test_a_font_that_says_much_with_few_bytes(made):
    nested = ("return", *(f"{number} callsubr " * 50 + "return" for number in range(8)))
    lines = ("1 1 rlineto " * 100 + "return", *nested[1:])
    squares = "2 0 24 callothersubr " + "0 1 25 callothersubr pop 0 1 25 callothersubr pop 2 22 callothersubr pop " * 40
    bombs = [
        damaged(made, "0 600 hsbw 8 callsubr endchar", subroutines=nested),
        damaged(made, "0 600 hsbw 8 callsubr endchar", subroutines=lines),
        damaged(made, squares + "0 hsbw endchar"),
        made.font_bytes(info="/BlueValues [" + "0 " * 2_000_000 + "] def"),
        made.font_bytes(info="/BlueValues " + "[" * 100_000),
        made.font_bytes(info="(" * 1_000_000),
        made.font_bytes(info="%" * 100 + "\n%" * 1_000_000),
    ]
    for bomb in bombs:
        tracemalloc.start()
        clock = process_time()
        with pytest.raises(FormatError):
            converted(bomb, work=8 * 10**7)
        assert process_time() - clock < 8
        assert tracemalloc.get_traced_memory()[1] < 100 << 20
        tracemalloc.stop()
