"""Where lines of a paragraph end, with characters that are 10 units wide."""

import pytest

from pillow_wmf.emfplus.line_breaking import CONTROL, HIDDEN, LATIN, SIMPLE, SUPPORTED, Paragraphs, Tabs, runs


def lines(text, margin, *, tabs=None, anywhere=False):
    widths = [0 if character == HIDDEN else 10 for character in text]
    paragraphs, at, result = Paragraphs(text, widths, tabs or Tabs((), 40)), 0, []
    while at < len(text):
        line = paragraphs.line(at, margin, anywhere=anywhere)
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


def test_supported_characters():
    assert SUPPORTED.fullmatch("Grüße, Жук: 12 €")
    for character in "́אا一­​\t":
        assert SIMPLE.fullmatch(character) is None
    # Others can be drawn on a single line only.
    for character in "\f\u2028":
        assert SIMPLE.fullmatch(character) and SUPPORTED.fullmatch(character) is None
