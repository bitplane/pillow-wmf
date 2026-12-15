"""Where lines of a paragraph end, with characters that are 10 units wide."""

import pytest

from pillow_wmf.emfplus.directions import levels
from pillow_wmf.emfplus.line_breaking import (
    ARABIC,
    BRACKETS,
    CONTROL,
    HEBREW,
    HIDDEN,
    LATIN,
    NUMBER,
    SIMPLE,
    SUPPORTED,
    SURROGATE,
    Paragraphs,
    Tabs,
    code_units,
    line_class,
    runs,
)


def lines(text, margin, *, tabs=None, anywhere=False, base=None, wide=False, dictionary=False):
    """Each line with its length. With ``base`` there is a bidirectional analysis."""
    widths = [0 if character == HIDDEN else 10 for character in text]
    directions = {} if base is None else {"levels": levels(text, right_to_left=bool(base)), "base": base}
    paragraphs, at, result = Paragraphs(text, widths, tabs or Tabs((), 40), **directions, wide=wide), 0, []
    while at < len(text):
        line = paragraphs.line(at, margin, anywhere=anywhere, dictionary=dictionary)
        assert line.start == at < line.end and line.length <= line.full
        result.append((text[at : line.end], line.length))
        at = line.end
    return result


@pytest.mark.parametrize(
    ("text", "margin", "expected"),
    [
        ("AAA BBB", 70, [("AAA BBB", 70)]),
        ("AAA BBB", 69, [("AAA ", 30), ("BBB", 30)]),
        # Blanks can cross the margin.
        ("AAA   BBB", 30, [("AAA   ", 30), ("BBB", 30)]),
        ("AAA   ", 30, [("AAA   ", 30)]),
        ("AAA  \nB", 30, [("AAA  \n", 30), ("B", 10)]),
        ("  AA", 30, [("  ", 0), ("AA", 20)]),
        # A word without any place to break is cut, after one character at least.
        ("AAAAAB C", 30, [("AAA", 30), ("AAB ", 30), ("C", 10)]),
        ("AB", 0, [("A", 10), ("B", 10)]),
        # Line ends.
        ("A\n\nB\n", 30, [("A\n", 10), ("\n", 0), ("B\n", 10)]),
        # Hyphens allow a break after them, and brackets around them.
        ("AA-BB", 40, [("AA-", 30), ("BB", 20)]),
        ("AA(BB)", 30, [("AA", 20), ("(BB", 30), (")", 10)]),
        ("A) B", 20, [("A) ", 20), ("B", 10)]),
        ("AA !B", 30, [("AA ", 20), ("!B", 20)]),
        ('AA "B"', 40, [("AA ", 20), ('"B"', 30)]),
    ],
)
def test_breaks(text, margin, expected):
    assert lines(text, margin) == expected


@pytest.mark.parametrize(
    ("text", "margin", "expected"),
    [
        # After a dash a line can always end, though not before one.
        ("AA\u2013BB", 40, [("AA\u2013", 30), ("BB", 20)]),
        ("AA\u2014!BB", 30, [("AA\u2014", 30), ("!BB", 30)]),
        ("AA\u2014\u2014B", 40, [("AA\u2014\u2014", 40), ("B", 10)]),
        ("AA\u2014\u2014B", 30, [("AA\u2014", 30), ("\u2014B", 20)]),
        ("AA\u2014 B", 30, [("AA\u2014 ", 30), ("B", 10)]),
        # What is right before a dash that does not fit is not looked at.
        ("AA-\u2014B", 30, [("AA", 20), ("-\u2014B", 30)]),
        # Nothing separates what is beside them, not even blanks.
        ("A\u00a0BA A", 20, [("A\u00a0", 20), ("BA ", 20), ("A", 10)]),
        ("AB A\u00a0B", 50, [("AB ", 20), ("A\u00a0B", 30)]),
        ("AB \u00a0B", 40, [("AB \u00a0", 40), ("B", 10)]),
        ("AB)\u2011B", 40, [("AB)\u2011", 40), ("B", 10)]),
        # Blanks of any width can cross the margin.
        ("AA\u2003\u2002BB", 20, [("AA\u2003\u2002", 20), ("BB", 20)]),
        ("AA \u2009 BB", 20, [("AA \u2009 ", 20), ("BB", 20)]),
        ("AA\u2009", 20, [("AA\u2009", 20)]),
    ],
)
def test_dashes_and_spaces(text, margin, expected):
    assert lines(text, margin) == expected


def test_tabs_after_dashes_and_spaces():
    tabs = Tabs((60,), 60)
    assert lines("AA\u2014\tBBB", 50, tabs=tabs) == [("AA\u2014", 30), ("\t", 60), ("BBB", 30)]
    assert lines("A\u00a0\tB\u00a0B", 50, tabs=tabs)[0] == ("A\u00a0\t", 60)


@pytest.mark.parametrize("before", ["\u2014", "\u00a0"])
def test_tabs_before_dashes_and_spaces(before):
    """GDI+ does not look right before such a character, but a line can end before the tab there."""
    assert lines(f"A\t{before}B", 45)[0] == ("A", 10)
    assert lines(f"\t{before}{before}B", 45)[0][0] == "\t"


# Alef, bet, gimel, dalet, he and vav stand for themselves, and 0 is the level of the paragraph.
@pytest.mark.parametrize(
    ("text", "margin", "base", "expected"),
    [
        # What goes on in the next line keeps its blank, unless all of the line is read that way.
        ("AA אב גד", 55, 0, [("AA אב ", 60), ("גד", 20)]),
        ("אב גד AA", 25, 0, [("אב ", 20), ("גד ", 20), ("AA", 20)]),
        ("אב AA BB", 65, 1, [("אב AA ", 60), ("BB", 20)]),
        ("AA BB אב", 25, 1, [("AA ", 20), ("BB ", 20), ("אב", 20)]),
        # Without a place to break a line ends before text of another direction, but not at its own begin.
        ("AAאבגד", 45, 0, [("AA", 20), ("אבגד", 40)]),
        ("אבAABB", 45, 1, [("אב", 20), ("AABB", 40)]),
        ("אבגדהו", 45, 0, [("אבגד", 40), ("הו", 20)]),
        # An opening bracket and a digit have a say about what is before and after the other text.
        ("AA (אב", 45, 0, [("AA ", 20), ("(אב", 30)]),
        ("A A/אב", 45, 0, [("A A/", 40), ("אב", 20)]),
        ("A אA,אB", 35, 0, [("A ", 10), ("אA,", 30), ("אB", 20)]),
        # Numbers in Hebrew in Latin text.
        ("A אב 12 34 B", 85, 0, [("A אב 12 ", 80), ("34 B", 40)]),
        ("12 34 אב", 25, 1, [("12 ", 20), ("34 ", 20), ("אב", 20)]),
    ],
)
def test_directions(text, margin, base, expected):
    assert lines(text, margin, base=base) == expected


def test_marks_and_formatting_characters_at_the_end_of_a_line():
    assert lines("AA\u200bBB", 45) == [("AA\u200b", 30), ("BB", 20)]
    assert lines("AA \ufeffBB", 45) == [("AA \ufeff", 40), ("BB", 20)]
    assert lines("AA\u0301 B", 45) == [("AA\u0301 ", 30), ("B", 10)]


@pytest.mark.parametrize(
    ("text", "margin", "expected"),
    [
        # Between ideographs and kana a line can end anywhere.
        ("\u4e00\u3042\u4e00", 20, ["\u4e00\u3042", "\u4e00"]),
        ("AA\u4e00A", 30, ["AA\u4e00", "A"]),
        # It does not begin with a full stop, a small kana or a closing bracket, and does not end with an opening one.
        ("\u4e00\u4e00\u3002\u4e00", 20, ["\u4e00", "\u4e00\u3002", "\u4e00"]),
        ("\u4e00\u4e00\u3063", 20, ["\u4e00", "\u4e00\u3063"]),
        ("\u4e00\u300c\u4e00\u300d", 20, ["\u4e00", "\u300c\u4e00", "\u300d"]),
        # Words of Hangul do not stay together either.
        ("\uac00\uac00 \uac00\uac00", 40, ["\uac00\uac00 \uac00", "\uac00"]),
        # Wide blanks can cross the margin.
        ("\u4e00\u4e00\u3000\u4e00", 20, ["\u4e00\u4e00\u3000", "\u4e00"]),
    ],
)
def test_east_asia(text, margin, expected):
    for wide in (False, True):
        assert [line for line, _ in lines(text, margin, wide=wide)] == expected


def test_fonts_of_east_asia():
    """Some signs and quotation marks are as wide as ideographs there, and have their rules."""
    for text, narrow, wide in (
        ("AA\u00d7A", ["AA\u00d7", "A"], ["AA\u00d7", "A"]),
        ("A\u00d7AA", ["A\u00d7A", "A"], ["A\u00d7", "AA"]),
        ("\u4e00\u201cAA", ["\u4e00\u201cA", "A"], ["\u4e00", "\u201cAA"]),
    ):
        assert [line for line, _ in lines(text, 30)] == narrow
        assert [line for line, _ in lines(text, 30, wide=True)] == wide


def test_blanks_that_lose_their_width():
    text = "אב גד AA"
    line = Paragraphs(text, [10] * len(text), levels=levels(text)).line(0, 25)
    assert (line.end, line.narrowed, list(line.positions)) == (3, 2, [0, 10, 20, 20])
    line = Paragraphs(text, [10] * len(text), levels=levels(text, right_to_left=True), base=1).line(0, 25)
    assert (line.end, line.narrowed, list(line.positions)) == (3, 3, [0, 10, 20, 30])


def test_measured_widths():
    """Pairs of A are 3 closer, and GDI+ measures no more than it has to."""
    text, asked = "AAAAAAAA AA", []

    def measure(start, end):
        asked.append((start, end))
        return [7 if text[at : at + 2] == "AA" and at + 1 < end else 10 for at in range(start, end)]

    line = Paragraphs(text, [10] * len(text), measure=measure).line(0, 64)
    # Seven characters are longer than the margin and a thirty-second, but not with their kerning. Twice and
    # four times as much more gives the same, and then it takes the blank and what follows.
    assert asked == [(0, 7), (0, 7), (0, 8)] + [(0, 10)] * (len(asked) - 3)
    assert (line.end, line.length, line.measured) == (9, 59, 10)


def test_characters_that_share_a_glyph():
    text, joined = "AffiB", {2, 3}
    paragraphs = Paragraphs(text, [10, 0, 0, 25, 10], joined=joined)
    assert paragraphs.line(0, 34).end == 1 and paragraphs.line(0, 35).end == 4
    assert paragraphs.line(1, 5).end == 4
    assert paragraphs.line(0, 12, anywhere=True).end == 1


def test_breaks_anywhere():
    assert lines("AB BA", 40, anywhere=True) == [("AB B", 40), ("A", 10)]
    assert lines("AB BA", 20, anywhere=True) == [("AB ", 20), ("BA", 20)]


@pytest.mark.parametrize(
    ("text", "margin", "expected"),
    [
        # Words of Thai and Lao end where ICU's dictionaries say: ไป|เก้า|ปี|ปู่ and ເກາະ|ຂາ|ກາ.
        ("ไปเก้าปีปู่", 50, [("ไป", 20), ("เก้า", 40), ("ปีปู่", 50)]),
        ("ไปเก้าปีปู่", 95, [("ไปเก้าปี", 80), ("ปู่", 30)]),
        ("ເກາະຂາກາ", 50, [("ເກາະ", 40), ("ຂາກາ", 40)]),
        # Text before can share a line with the first word.
        ("AB ไปเก้าปีปู่", 50, [("AB ไป", 50), ("เก้า", 40), ("ปีปู่", 50)]),
        # Blanks still count, and a word longer than the line is still cut.
        ("ไก่ ไปเก้าปีปู่", 30, [("ไก่ ", 30), ("ไป", 20), ("เก้", 30), ("าปี", 30), ("ปู่", 30)]),
    ],
)
def test_dictionary(text, margin, expected):
    assert lines(text, margin, dictionary=True) == expected


def test_without_a_dictionary_thai_breaks_only_at_blanks():
    assert lines("ไปเก้าปีปู่", 95) == [("ไปเก้าปีป", 90), ("ู่", 20)]


def test_hidden_characters_count_as_the_next_one():
    assert lines(f"AA{HIDDEN}BB", 30) == [(f"AA{HIDDEN}B", 30), ("B", 10)]
    assert lines(f"AA-{HIDDEN}BB", 40) == [("AA-", 30), (f"{HIDDEN}BB", 20)]


def test_tabs():
    assert lines("A\tB", 50) == [("A\tB", 50)]
    # A tab begins a new line with the word that does not fit behind it, unless it is alone.
    assert lines("A\tBB", 50) == [("A", 10), ("\tB", 50), ("B", 10)]
    assert lines("\t\tB", 60) == [("\t", 40), ("\tB", 50)]
    stops = Tabs((20, 35), 30)
    assert [stops.after(position) for position in (0, 19, 20, 35, 60)] == [
        (20, True),
        (20, True),
        (35, True),
        (60, False),
        (90, False),
    ]
    assert Tabs().after(7) == (8, False)


def test_stops_beyond_the_margin():
    """They move it. The text after them looks for a break before them."""
    assert lines("A\tB", 50, tabs=Tabs((80,), 40)) == [("A\t", 80), ("B", 10)]
    assert lines("A \tB", 50, tabs=Tabs((80,), 40)) == [("A ", 10), ("\t", 80), ("B", 10)]


def test_runs():
    text = f"AB \tcб-ж\n{HIDDEN}A 1"
    assert list(runs(text)) == [(0, 3, LATIN), (3, 4, CONTROL), (4, 8, LATIN), (8, 10, CONTROL), (10, 13, LATIN)]
    # The letters of old code pages of East Asia count as Latin, others of the same alphabet do not.
    assert list(runs("1αά")) == [(0, 2, LATIN), (2, 3, 3)]
    assert list(runs("")) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # Common marks stay in any run, and the others belong to a script.
        ("\u0436\u0301\u05b8\u05d0\u0301", [(0, 2, LATIN), (2, 5, HEBREW)]),
        # Joiners stay too, but at the begin they are formatting characters as the direction marks always are.
        ("A\u200dB\u200e\u200fC", [(0, 3, LATIN), (3, 5, CONTROL), (5, 6, LATIN)]),
        ("\u200dA", [(0, 1, CONTROL), (1, 2, LATIN)]),
        ("\t\u200c1", [(0, 2, CONTROL), (2, 3, LATIN)]),
        # A mark after a joiner after a sign takes all of them into its run.
        ("A \u200d\u05b8", [(0, 1, LATIN), (1, 4, HEBREW)]),
        ("A1\u200d\u05b8", [(0, 3, LATIN), (3, 4, HEBREW)]),
    ],
)
def test_runs_of_marks(text, expected):
    assert list(runs(text)) == expected


def test_runs_of_numbers():
    """Signs belong to a number, and separators only between digits."""
    text = "a -1,2.5% (3) -(-4"
    assert list(runs(text)) == [(0, len(text), LATIN)]
    expected = [(0, 2, LATIN), (2, 9, NUMBER), (9, 11, LATIN), (11, 12, NUMBER), (12, 17, LATIN), (17, 18, NUMBER)]
    assert list(runs(text, numbers=True)) == expected


def test_runs_of_directions():
    text = "א(ב)1 ab \u0628\u060c"
    analysed = [1, 1, 1, 1, 2, 0, 0, 0, 0, 1, 1]
    expected = [(0, 1, HEBREW), (1, 2, BRACKETS), (2, 3, HEBREW), (3, 4, BRACKETS), (4, 5, HEBREW), (5, 6, HEBREW)]
    assert list(runs(text, analysed)) == [*expected, (6, 9, LATIN), (9, 11, ARABIC)]
    assert list(runs("א(ב)")) == [(0, 4, HEBREW)] == list(runs("א(ב)", [2] * 4))


def test_supported_characters():
    assert SUPPORTED.fullmatch("Grüße, Жук: 12 €")
    assert SUPPORTED.fullmatch("א(ב) \u0628\u0644\u0627\u060c \u0661\u0662 \ufefb")
    for character in "́אا一­​\t":
        assert SIMPLE.fullmatch(character) is None
    # So can marks and formatting characters, though not on a line of the short way.
    for character in "\u05b0\u064e\u200f\u200d\u061c\u0750\u00ad\u2029\x01\x0b\x85\u07ca\u1b13\ua984\ufe00\u1200\u13a0\u1401\ua4d0\u0af0\u0b71\u0cf1":
        assert SUPPORTED.fullmatch(character) and SIMPLE.fullmatch(character) is None
    # Form feeds and line separators can be on either.
    for character in "\f\u2028":
        assert SIMPLE.fullmatch(character) and SUPPORTED.fullmatch(character)


def test_ethiopic_punctuation_has_a_class_of_its_own():
    assert {line_class(character) for character in "\u1361\u1362\u1368"} == {22}
    assert line_class("\u1200") == line_class("\u13a0") == 11 and line_class("\ua4d0") == 8


def test_characters_beyond_the_basic_plane():
    """GDI+ counts their surrogates, which have a script of their own, and the second of which stays with the first."""
    text = code_units("A\U00020000\U00010330 \U0001f600")
    assert text == "A\ud840\udc00\ud800\udf30 \ud83d\ude00" and code_units("A\ud800") == "A\ud800"
    assert SUPPORTED.fullmatch(text) and SIMPLE.fullmatch(text) is None
    assert list(runs(text)) == [(0, 1, LATIN), (1, 8, SURROGATE)]
    assert list(runs(text[:5] + "A" + text[6:])) == [(0, 1, LATIN), (1, 5, SURROGATE), (5, 6, LATIN), (6, 8, SURROGATE)]
    assert line_class("\ud840") == 11 and line_class("\udc00") == line_class("\udfff") == 20
    # No line ends before a second half, and one that must end in the middle of a word keeps the pair, which
    # shares a glyph.
    assert lines(code_units("A\U00020000\U00020000 A"), 50) == [(code_units("A\U00020000\U00020000 "), 50), ("A", 10)]
    paragraphs = Paragraphs(code_units("\U00020000" * 3), [0, 20] * 3, joined={1, 3, 5})
    assert paragraphs.line(0, 30).end == 2 and paragraphs.line(0, 30, anywhere=True).end == 2
