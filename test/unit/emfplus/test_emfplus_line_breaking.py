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
    # These have rules of their own only between lines.
    for character in " –— ":
        assert SIMPLE.fullmatch(character) and SUPPORTED.fullmatch(character) is None
