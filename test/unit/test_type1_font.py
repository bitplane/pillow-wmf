"""PostScript Type 1 fonts, which are drawn like an OpenType font with the same letters."""

import math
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
from pillow_wmf.type1_design import master_shares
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
    # A grid says how its masters are mixed, whatever the font does besides.
    same = "/NormalizeDesignVector {pop pop} def /ConvertDesignVector {0 0 0 1} def"
    assert converted(made.masters_bytes(procedures=same), design=(500, 300)) == converted(
        made.masters_bytes(), design=(500, 300)
    )
    with pytest.raises(FormatError, match="a value for each axis"):
        converted(made.masters_bytes(), design=(200,))
    with pytest.raises(FormatError, match="no axes"):
        converted(made.font_bytes(), design=(200,))


@pytest.mark.parametrize(
    ("design", "bar", "advance"),
    [
        (None, 100, 500),
        ((200, 300), 100, 500),
        ((800, 700), 300, 1100),
        # Three quarters of the fifth, whose bar is 160, and the rest of what the others are there without it.
        ((650, 500), 0.75 * 160 + 0.25 * 225, 956),
        ((500, 300), 150, 550),  # At a side, where there is none of it.
        ((500, 500), 0.5 * 160 + 0.5 * 150, 875),
        ((0, 9999), 100, 900),
    ],
)
def test_a_design_of_a_font_with_a_master_between_the_others(made, design, bar, advance):
    data = converted(made.between_bytes(), design=design)
    glyph = outlines(data)["A"]
    across = [x for _, points in glyph for x, _ in points]
    assert (min(across), max(across)) == pytest.approx((50, 50 + bar), abs=0.001)
    face = FontFace(data)
    assert face.design_advances[face.cmap[65]] == advance


def shares(normalize, convert="", design=(3, 4), masters=2, work=10**8):
    """What two procedures leave, whose words are apart by spaces."""

    def read(words):
        for word in words:
            if word == "}":
                return
            try:
                yield list(read(words)) if word == "{" else float(word) if "." in word else int(word)
            except ValueError:
                yield word.encode()

    return master_shares(
        *(list(read(iter(words.split()))) for words in (normalize, convert)), design, masters, WorkClock(work)
    )


@pytest.mark.parametrize(
    ("words", "first"),
    [
        ("add", 7),
        ("sub", -1),
        ("mul", 12),
        ("div", 0.75),
        ("neg 5 mod mul", -12),
        ("pop pop -7 2 idiv", -3),
        ("pop pop -7 2 mod", -1),
        ("pop pop -2.5 round", -2),
        ("pop pop -2.5 truncate", -2),
        ("pop pop -2.5 floor", -3),
        ("pop pop -2.5 ceiling", -2),
        ("pop pop -2.5 abs cvi", 2),
        ("exch sub", 1),
        ("1 index sub mul", 3),
        ("7 3 1 roll sub add", 6),
        ("7 3 -1 roll sub mul", 16),
        ("2 copy add mul add", 31),
        ("lt { 5 } { 6 } ifelse", 5),
        ("eq { 5 } { 6 } ifelse", 6),
        ("gt not true and { 5 } if", None),
        ("ge not { 5 } if", 5),
        ("2 copy le 3 1 roll ne xor not { 5 } if", 5),
        ("and", 0),
        ("or", 7),
        ("pop not", -4),
        ("1 index 3 eq { exch pop dup 4 eq { 2 mul } if } { pop } ifelse", 8),
    ],
)
def test_what_a_procedure_for_a_design_works_out(words, first):
    # Whatever is left counts as a share, and another makes one of both.
    if first is None:
        with pytest.raises(FormatError, match="mixed"):
            shares(words, "dup 1 exch sub")
        return
    assert shares(words, "dup 1 exch sub") == [first, 1 - first]


@pytest.mark.parametrize(
    "words",
    [
        "",
        "pop",
        "pop pop 1",
        "pop pop 0.5 0.498",
        "pop pop 0.25 0.25 0.5",
        "pop pop true false",
        "pop pop { 1 } { 0 }",
        "pop pop 1 0 /name",
        "pop pop 1 0 (text)",
        "pop pop 1 0 exec",
        "pop pop 1 0 2 { } repeat",
        "pop pop 1 0 currentfile closefile",
        "pop pop 1 0 count pop",
        "pop pop pop 1 0",
        "0 div 1",
        "0 idiv 1",
        "pop pop 1 0 -1 index pop",
        "pop pop 1 0 3 1 roll",
        "pop pop 1 0 -1 0 roll",
        "pop pop 1 0 -1 copy",
        "pop pop 1 0 1 { } if",
        "pop pop 1 0 true 1 if",
        "pop 1.5 1 and",
        "pop 1.5 2 mod 1",
        "pop 10.5 " + "dup mul " * 40 + "dup sub 1",
        "dup " * 600,
        "pop pop 0 1 " + "300 copy " * 3,
    ],
)
def test_a_procedure_that_does_not_mix_the_masters(words):
    with pytest.raises(FormatError):
        shares(words)


def test_large_whole_numbers_in_a_procedure_do_not_grow_without_end():
    clock = process_time()
    with pytest.raises(FormatError):
        shares("pop pop 3 " + "dup mul " * 4000 + "dup sub 1")
    assert process_time() - clock < 1
    with pytest.raises(FormatError):  # No time is left.
        shares("dup pop " * 2000 + "pop pop 0 1", work=10**4)


def test_procedures_that_are_no_use(made):
    within = "{ 1 0 gt " * 40 + "} if " * 40
    for procedures in (
        "",
        made.PROCEDURES.replace("/Convert", "/Other"),
        made.PROCEDURES.replace("2 copy gt", "2 copy greater"),
        made.PROCEDURES.replace("1 1 index sub", "1 0 index sub"),
        f"/NormalizeDesignVector {{ {within} }} def\n" + made.PROCEDURES[made.PROCEDURES.index("/Convert") :],
        made.PROCEDURES.replace("2 mul", "2 mul " + "1 mul " * 5000),
    ):
        data = made.between_bytes(procedures)
        with pytest.raises(FormatError):
            converted(data, design=(650, 500))
        # The font is as good as without them besides.
        assert outlines(converted(data)) == outlines(converted(made.between_bytes()))


# Where a line 40 wide along each outline has its corners.
BOX = "100 100 rmoveto 400 hlineto 300 vlineto -400 hlineto"
AROUND = {(80, 80), (520, 80), (520, 420), (80, 420)}
WITHIN = {(120, 120), (480, 120), (480, 380), (120, 380)}


def corners(contours):
    return [{point for _, points in contour for point in points} for contour in contours]


def contours_of(data, name="A"):
    found = []
    for kind, points in outlines(data)[name]:
        if kind == "moveTo":
            found.append([])
        found[-1].append((kind, points))
    return found


def area(contour):
    points = [points[-1] for _, points in contour if points]
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, points[1:] + points[:1], strict=True)) / 2


def lines(made, glyph, width=40, **options):
    return contours_of(converted(damaged(made, f"0 600 hsbw {glyph} endchar", stroke=width, **options)))


def test_a_closed_outline_that_is_stroked(made):
    for glyph in (f"{BOX} closepath", f"{BOX} -300 vlineto closepath"):
        drawn = lines(made, glyph)
        assert sorted(corners(drawn), key=min) == [AROUND, WITHIN]
        # One is within the other the other way round, so that what is within stays empty.
        assert sorted(map(area, drawn)) == [-360 * 260, 440 * 340]


def test_an_open_outline_that_is_stroked(made):
    # Three sides of the box, with ends that are cut off where they are.
    (drawn,) = lines(made, BOX)
    assert corners([drawn]) == [
        {(100, 80), (520, 80), (520, 420), (100, 420), (100, 380), (480, 380), (480, 120), (100, 120)}
    ]
    assert area(drawn) == 400 * 40 * 2 + 300 * 40 + 2 * 20 * 20 - 2 * 20 * 20
    # With all four sides but no end to them, the first corner stays open.
    (drawn,) = lines(made, f"{BOX} -300 vlineto")
    assert {(100, 80), (100, 120), (80, 100), (120, 100)} <= corners([drawn])[0]


@pytest.mark.parametrize("closed", ["closepath", ""])
def test_a_corner_has_a_point_until_it_is_ten_times_as_long(made, closed):
    # The angle has a sine of just above or below a tenth for its half.
    for half, sharp in ((61, True), (59, False)):
        drawn = lines(made, f"600 {half} rmoveto 600 {-half} rlineto -600 {-half} rlineto {closed}")
        sine = half / math.hypot(600, half)
        most = max(x for x, _ in set().union(*corners(drawn)))
        assert most == pytest.approx(1200 + (20 / sine if sharp else 20 * sine), abs=0.05)


def test_curves_that_are_stroked(made):
    ring = (
        "500 300 rmoveto 0 110 -90 90 -110 0 rrcurveto -110 0 -90 -90 0 -110 rrcurveto 0 -110 90 -90 110 0 rrcurveto "
    )
    drawn = lines(made, ring + "110 0 90 90 0 110 rrcurveto closepath")
    assert len(drawn) == 2

    def places(start, *curve):
        for step in range(9):
            t = step / 8
            shares = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t**3
            yield [
                sum(share * point[way] for share, point in zip(shares, (start, *curve), strict=True)) for way in (0, 1)
            ]

    radii = []
    for contour in drawn:
        far, here = [], None
        for _, points in contour:
            if len(points) == 3:
                far += [math.dist(place, (300, 300)) for place in places(here, *points)]
            here = points[-1] if points else here
        radii.append((min(far), max(far)))
    # The curve is a circle to a unit.
    assert sorted(radii) == [pytest.approx((180, 180), abs=1), pytest.approx((220, 220), abs=1)]


def test_strokes_that_are_wider_than_the_steps_of_an_outline(made):
    # The line goes on 10 higher: two long parts, a short one across between them, and the points of two corners.
    (drawn,) = lines(made, "100 100 rmoveto 200 hlineto 10 vlineto 200 hlineto", 100)
    points = [points[-1] for _, points in drawn if points]

    def inked(x, y):
        turns = 0
        for (ax, ay), (bx, by) in zip(points, points[1:] + points[:1], strict=True):
            if (ay <= y) != (by <= y) and ax + (y - ay) * (bx - ax) / (by - ay) > x:
                turns += 1 if by > ay else -1
        return turns != 0

    parts = (
        ((100, 300), (50, 150)),
        ((300, 500), (60, 160)),
        ((250, 350), (100, 110)),
        ((300, 350), (50, 100)),
        ((250, 300), (110, 160)),
    )
    for x in range(85, 520, 10):
        for y in range(35, 170, 2):
            within = any(left < x < right and low < y + 0.5 < high for (left, right), (low, high) in parts)
            assert inked(x, y + 0.5) == within, (x, y)


def test_a_font_that_is_stroked_has_its_advances_and_accents(made):
    data, filled = converted(made.font_bytes(stroke=30)), converted(made.font_bytes())
    one, other = FontFace(data), FontFace(filled)
    assert (one.design_advances, one.cmap, one.family) == (other.design_advances, other.cmap, other.family)
    accented = [name for name, code in made.GLYPHS.items() if "seac" in str(code)]
    assert accented
    letter, whole = corners(contours_of(data)), corners(contours_of(data, accented[0]))
    assert all(contour in whole for contour in letter)
    assert len(whole) > len(letter)
    # The font's zones and stems are of its outlines, not of the lines.
    private = TTFont(BytesIO(data))["CFF "].cff.topDictIndex[0].Private
    assert not hasattr(private, "BlueValues")
    assert not {"hstem", "vstem", "hstemhm", "vstemhm"} & {word for code in programs(data).values() for word in code}


def test_a_line_is_of_the_width_of_the_design(made):
    widths = "\n/StrokeWidth [20 60 20 60 100] def"
    data = made.between_bytes(made.PROCEDURES + widths, stroke=20)
    for design, width in ((None, 20), ((200, 300), 20), ((800, 700), 60), ((500, 300), 30)):
        across = [x for contour in corners(contours_of(converted(data, design=design))) for x, _ in contour]
        assert min(across) == 50 - width / 2


def test_a_line_without_a_width_is_of_no_size(made):
    """It depends on the pixels, so a font for no size has it as thin as can be."""
    thinnest = converted(made.font_bytes(stroke=0))
    assert converted(made.font_bytes(stroke="")) == thinnest
    units = TTFont(BytesIO(thinnest))["head"].unitsPerEm
    assert units > 1000 and FontFace(thinnest).design_advances[1] == 0.3 * units
    assert min(x for contour in corners(contours_of(thinnest)) for x, _ in contour) == 0.05 * units - 0.5
    with pytest.raises(FormatError, match="less than no width"):
        converted(made.font_bytes(stroke=-5))


@pytest.mark.parametrize(
    "outline",
    [
        "100 100 rmoveto",
        "100 100 rmoveto closepath",
        "100 100 rmoveto 0 hlineto",
        "100 100 rmoveto 0 hlineto closepath",
        "100 100 rmoveto 0 0 0 0 0 0 rrcurveto",
        "2 256 div vmoveto 1 256 div 1 256 div 0 -1 256 div -2 256 div 0 rrcurveto closepath",
        "100 100 rmoveto 1 1000 div hlineto 0 0 0 0 1 1000 div 0 rrcurveto closepath",
    ],
)
def test_what_goes_nowhere_has_no_line(made, outline):
    assert lines(made, outline) == []
    assert corners(lines(made, f"{outline} 100 100 rmoveto 50 hlineto"))[0] != set()


def test_lines_of_any_outline(made):
    values = random.Random(706)
    steps = 0, 0, 1, -1, 3, -200, 200, 900, -900, "1 256 div", "-2 256 div", "1 99 div"
    for _ in range(400):
        words = []
        for _ in range(values.randrange(1, 12)):
            count, operator = values.choice(((2, "rmoveto"), (2, "rlineto"), (6, "rrcurveto"), (0, "closepath")))
            words += [*(str(values.choice(steps)) for _ in range(count)), operator]
        with suppress(FormatError):
            FontFace(
                converted(damaged(made, f"0 600 hsbw {' '.join(words)} endchar", stroke=values.choice((1, 90, 3000))))
            )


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
    whole = made.font_bytes(), made.masters_bytes(), made.font_bytes(stroke=30), made.between_bytes()
    values = random.Random(692)
    clock = process_time()
    for count in range(1200):
        data = bytearray(whole[count % 4])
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
        damaged(made, "0 600 hsbw 8 callsubr endchar", subroutines=lines, stroke=30),
        damaged(made, "0 600 hsbw " + "99 -99 99 99 -99 9 rrcurveto " * 9000 + "endchar", stroke=900),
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
