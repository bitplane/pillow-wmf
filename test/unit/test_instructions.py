"""What instructions do across ClearType's stripes, where the sheets of ``across_font.py`` and ``advance_font.py`` do
not show it."""

from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent
from fontTools.ttLib.tables.ttProgram import Program

from pillow_wmf import FontFace
from pillow_wmf.components import METRICS
from pillow_wmf.instructions import ONE, Kind, Zone, _Run
from pillow_wmf.wmf.objects import Font

FONTS = Path(__file__).resolve().parents[2] / "test/fonts"
CLEARTYPE = 5
# The left below, left above, right above and right below of a box whose sides are 20/64 and 217/64 across.
CORNERS = (20, 0), (20, 128), (217, 128), (217, 0)
# At 16 pixels to the em, by an eighth of a pixel.
DELTA = 0x78


def assembled(text):
    program = Program()
    program.fromAssembly(text.split())
    return program


def box(text):
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    pen = TTGlyphPen(None)
    pen.moveTo(CORNERS[0])
    for corner in CORNERS[1:]:
        pen.lineTo(corner)
    pen.closePath()
    glyph = pen.glyph()
    glyph.program = assembled(text)
    return glyph


def font_with(text, *, name="across"):
    """The font with a box and these instructions for its H."""
    font = TTFont(FONTS / f"{name}.ttf")
    font["glyf"]["H"] = box(text)
    for letter in "HWX":
        font["hmtx"][letter] = 256, CORNERS[0][0]
    return font


def sides(font):
    """How far each point of the H goes across, in 64ths of a pixel, at 16 pixels to the em."""
    stream = BytesIO()
    font.save(stream)
    realized = FontFace(stream.getvalue()).realize(Font(height=-16, quality=CLEARTYPE), (1, 1))
    realized.glyph("H", 10000)
    points = [x for x, _ in realized.font.glyph.outline.points]
    return [x - at for x, (at, _) in zip(points, CORNERS * 2, strict=False)]


@pytest.mark.parametrize(("name", "moved"), [("across", 0), ("across-native", 8)])
def test_corrections_are_for_fonts_that_ask(name, moved):
    font = font_with(f"SVTCA[1] PUSH[] {DELTA} 0 1 DELTAP1[]", name=name)
    assert sides(font) == [moved, 0, 0, 0]


@pytest.mark.parametrize("flags", [0b11, 0b111, 0b1011, 0b10011, 0b11011])
@pytest.mark.parametrize("count", [1, 7, 8, 9, 100])
def test_the_advance_is_corrected_without_smoothing(flags, count):
    """The box follows the advance, which is the second point after its own. The font's flags don't matter."""
    pairs = f"{DELTA} 5 " + f"{DELTA} 1 " * (count - 1)
    font = font_with(f"SVTCA[1] PUSH[] {pairs} {count} DELTAP1[] PUSH[] 5 SRP0[] PUSH[] 0 MDRP[00000]")
    font["head"].flags = flags
    font["maxp"].maxStackElements = 2 * count + 8
    assert sides(font) == [8, 0, 0, 0]


@pytest.mark.parametrize("count", [7, 8, 9, 100])
def test_a_long_correction_that_is_left_out_leaves_the_numbers_below_it(count):
    font = font_with("SVTCA[1] PUSH[] 0 1 MIAP[0]")
    pairs = f"{DELTA} 0 " * count
    text = f"SVTCA[1] PUSH[] 1 {CORNERS[0][0] + 8} {pairs} {count} DELTAP1[] WCVTP[]"
    font["prep"].program.fromBytecode(font["prep"].program.getBytecode() + assembled(text).getBytecode())
    font["maxp"].maxStackElements = 2 * count + 8
    assert sides(font) == [8, 0, 0, 0]


def test_whole_pixels_last_until_the_next_way_to_round():
    font = font_with("SVTCA[1] PUSH[] 72 SROUND[] PUSH[] 0 MDAP[1] RTG[] PUSH[] 2 MDAP[1]")
    assert sides(font) == [-20, 0, -1, 0]


def test_parts_of_a_letter_begin_anew():
    """The first part leaves whole pixels and the twilight zone behind, and the second goes to a sixteenth."""
    font = font_with("")
    glyphs = font["glyf"]
    glyphs["W"] = box("SVTCA[1] PUSH[] 72 SROUND[] PUSH[] 0 MDAP[1] PUSH[] 0 SZPS[]")
    glyphs["X"] = box("SVTCA[1] PUSH[] 2 MDAP[1]")
    glyphs["H"] = letter = Glyph()
    letter.numberOfContours, letter.components = -1, []
    for name in "WX":
        part = GlyphComponent()
        part.glyphName, part.x, part.y, part.flags = name, 0, 0, 0
        letter.components.append(part)
    font["maxp"].maxComponentElements, font["maxp"].maxComponentDepth = 2, 1
    assert sides(font) == [-20, 0, 0, 0, 0, 0, -1, 0]


def lettered(lending=METRICS):
    """An H of a letter whose instructions make it an eighth narrower, and of an accent that follows its advance."""
    font = font_with("")
    glyphs = font["glyf"]
    glyphs["W"] = box("SVTCA[1] PUSH[] 5 PUSH[] -32 SHPIX[]")
    glyphs["X"] = box("SVTCA[1] PUSH[] 5 SRP0[] PUSH[] 0 MDRP[00000]")
    glyphs["H"] = letter = Glyph()
    letter.numberOfContours, letter.components = -1, []
    for name, flags in ("W", lending), ("X", 0):
        part = GlyphComponent()
        part.glyphName, part.x, part.y, part.flags = name, 0, 0, flags
        letter.components.append(part)
    font["maxp"].maxComponentElements, font["maxp"].maxComponentDepth = 2, 1
    return font


def test_an_accent_becomes_as_much_narrower_as_its_letter():
    assert sides(lettered()) == [0, 0, 0, 0, -32, 0, 0, 0]
    # Only that of the letter that has its metrics from a part is known.
    assert sides(lettered(0)) == [0] * 8


def test_an_accent_by_itself_keeps_its_width():
    """Also after a letter with it was loaded."""
    stream = BytesIO()
    lettered().save(stream)
    realized = FontFace(stream.getvalue()).realize(Font(height=-16, quality=CLEARTYPE), (1, 1))
    for letter, moved in ("H", -32), ("X", 0):
        realized.glyph(letter, 10000)
        assert realized.font.glyph.outline.points[-4][0] == CORNERS[0][0] + moved


ROUNDS = "SVTCA[1] PUSH[] 2 MDAP[1]"


def test_letters_need_no_other_programs():
    font = font_with(ROUNDS)
    del font["fpgm"], font["prep"]
    assert sides(font) == [0, 0, -1, 0]


def test_an_instruction_of_the_fonts_own_does_as_it_says():
    font = font_with(ROUNDS)
    font["fpgm"].program.fromBytecode(
        font["fpgm"].program.getBytecode()
        + assembled("PUSH[] 40 IDEF[] PUSH[] 0 PUSH[] 8 SHPIX[] ENDF[]").getBytecode()
    )
    font["maxp"].maxInstructionDefs = 1
    program = font["glyf"]["H"].program
    program.fromBytecode(program.getBytecode() + bytes([40]))
    assert sides(font) == [8, 0, -1, 0]


@pytest.mark.parametrize(
    "text",
    [
        "PUSH[] 0 PUSH[] -1 JMPR[]",  # Without end.
        "PUSH[] 7 CALL[]",
        "POP[]",
        "PUSH[] 99 MDAP[1]",
        "PUSH[] 1 IF[]",
        "PUSH[] 1 PUSH[] 0 DIV[]",
    ],
)
def test_a_letter_whose_instructions_fail_keeps_its_outline(text):
    """None of those that did run is left, and the letter after it is fitted."""
    font = font_with(f"SVTCA[1] PUSH[] 2 MDAP[1] {text}")
    font["glyf"]["W"] = box(ROUNDS)
    stream = BytesIO()
    font.save(stream)
    realized = FontFace(stream.getvalue()).realize(Font(height=-16, quality=CLEARTYPE), (1, 1))
    for letter, moved in ("H", 0), ("W", -1):
        realized.glyph(letter, 10000)
        assert realized.font.glyph.outline.points[2][0] == CORNERS[2][0] + moved


@pytest.mark.parametrize(
    "room, needed, text",
    [
        ("maxStackElements", 8, f"PUSHB[] {'0 ' * 8} {'POP[] ' * 8}"),
        ("maxFunctionDefs", 21, "PUSHB[] 20 FDEF[] ENDF[]"),
        ("maxInstructionDefs", 2, "PUSHB[] 170 IDEF[] ENDF[] PUSHB[] 171 IDEF[] ENDF[] PUSHB[] 171 IDEF[] ENDF[]"),
    ],
)
def test_programs_have_only_the_room_that_the_font_asks_for(room, needed, text):
    def moved(size):
        font = font_with(ROUNDS)
        font["fpgm"], font["prep"] = newTable("fpgm"), newTable("prep")
        font["fpgm"].program, font["prep"].program = assembled(text), assembled("PUSHB[] 0 POP[]")
        for name in ("maxStackElements", "maxFunctionDefs", "maxInstructionDefs"):
            setattr(font["maxp"], name, 64)
        setattr(font["maxp"], room, size)
        return any(sides(font))

    assert moved(needed)
    assert not moved(needed - 1)


def bare_run(points):
    """The state of a program that has only these points."""
    run = object.__new__(_Run)
    places = [list(axis) for axis in zip(*points, strict=True)] or [[], []]
    run.glyph = Zone(places, places)
    run.zones, run.links = [run.glyph] * 3, None
    return run


def test_a_crossing_is_rounded_along_its_first_line():
    crossings = []
    for lines in ((1, 2, 3, 4), (3, 4, 1, 2)):
        run = bare_run([(0, 0), (0, 0), (77, 54), (23, 91), (54, 18)])
        run.stack = [0, *lines]
        run.intersect(None)
        crossings.append((run.glyph.x[0], run.glyph.y[0]))
    assert crossings == [(48, 33), (47, 33)]


def test_moving_along_a_diagonal_as_it_is_measured_changes_no_distance():
    run = bare_run([])
    run.kind, run.fits = Kind(cleartype=True), True
    for vector in ((11585, 11585), (5243, 15522), (15522, -5243), (-9830, 13107)):
        run.projection, run.freedom = vector, (ONE, 0)
        run.freedom_to_projection(None)
        assert run.dot == ONE
