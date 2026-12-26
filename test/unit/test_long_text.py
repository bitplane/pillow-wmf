"""The work that long text takes grows as the text does. Work is counted in lines of code and numbers added up."""

import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pillow_wmf import FontCollection, FontFace, Limits, RasterContext, play, positioning
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.complex_text import ITEM_WORK, _joined_glyphs
from pillow_wmf.components import DEPTH, Component, Composites
from pillow_wmf.emfplus import Graphics, Writer, fixed, line_breaking, shaped_lines, sized_face, strings
from pillow_wmf.emfplus.constants import FontStyle, HotkeyPrefix
from pillow_wmf.emfplus.constants import StringFormatFlag as Flag
from pillow_wmf.emfplus.drawing import DrawString
from pillow_wmf.emfplus.line_breaking import Paragraphs, Tabs
from pillow_wmf.emfplus.objects import Font, StringFormat
from pillow_wmf.gdi_indic import placed_glyphs
from pillow_wmf.indic import _next
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.opentype import MARK, Entry, _Lookup
from pillow_wmf.playback import PlaybackError
from pillow_wmf.positioning import Positions, _Run, _UprightRun
from pillow_wmf.substitution import Substitutions
from pillow_wmf.text_preparation import CHARACTER_WORK
from pillow_wmf.uniscribe import Item, Kashida, insert_kashidas, justify

FONTS = Path(__file__).parents[1] / "fonts"
SOURCE = str(Path(positioning.__file__).parent)
SHORT, LONG = 150, 600
# What grows as the text does takes 4 times as much for the long one, and what grows as its square up to 16 times.
MOST = 4.5
COMBINING, FATHA = "\u0301", "\u064e"


def work(function):
    """The lines of the package that run, and the numbers that ``sum`` adds up in those of its modules that place text."""
    done = 0

    def trace(frame, event, _):
        nonlocal done
        if not frame.f_code.co_filename.startswith(SOURCE):
            return None
        done += event == "line"
        return trace

    def add_up(numbers, start=0):
        nonlocal done
        numbers = list(numbers)
        done += len(numbers)
        return sum(numbers, start)

    before = sys.gettrace()
    with pytest.MonkeyPatch.context() as patch:
        for module in (positioning, sized_face, strings):
            patch.setattr(module, "sum", add_up, raising=False)
        sys.settrace(trace)
        try:
            function()
        finally:
            sys.settrace(before)
    return done


def growth(function):
    """How much more work a function does for a long text than for a short one, once it has read the font."""
    function(SHORT)
    return work(lambda: function(LONG)) / work(lambda: function(SHORT))


# Text of GDI


def drawing(name, escapement=0, spread=False, **limits):
    face = FontFace.from_path(FONTS / f"{name}.ttf")

    def draw(text):
        dc = RasterContext(64, 64, fonts=FontCollection([face]), limits=Limits(**limits))
        request = FontRequest(
            height=-12, escapement=escapement, orientation=escapement, charset=1, underline=1, face_name=face.family
        )
        dc.select_object(dc.create_font(request))
        if spread:
            dc.set_text_justification(500, len(text) // 5)
        before = dc._geometry_budget.bitmap_work
        dc.ext_text_out(5, 30, UnicodeText(text))
        return before - dc._geometry_budget.bitmap_work

    return draw


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("arabic-marks", lambda count: "\u0628" + FATHA * count),
        ("arabic-marks", lambda count: "\u0628" * count),
        ("arabic-marks", lambda count: "\u0628\u064e " * (count // 3)),
        ("devanagari", lambda count: "\u0915\u094d\u0937\u093f " * (count // 5)),
        ("universal-syllables", lambda count: "\u1a00" + "\u1a19" * count),
        ("layout", lambda count: "A B " * (count // 4)),
    ],
    ids=["marks", "letters", "Arabic words", "Devanagari", "signs before a letter", "words"],
)
@pytest.mark.parametrize("escapement", [0, 900])
def test_long_text(name, text, escapement):
    draw = drawing(name, escapement, spread=True)
    assert growth(lambda count: draw(text(count))) < MOST


@pytest.mark.parametrize(
    ("name", "text", "least"), [("layout", "A", CHARACTER_WORK), ("arabic-marks", "\u0628 A ", 2 * ITEM_WORK)]
)
def test_characters_and_items_count_as_work(name, text, least):
    """A picture may ask for the same long text again and again."""
    draw = drawing(name)
    assert draw(text * 40) - draw(text * 20) >= 20 * least
    with pytest.raises(ResourceLimitError):
        drawing(name, max_bitmap_pixels=0)(text * 1000)


def test_a_file_may_draw_all_the_text_that_it_holds():
    """Each byte of it can be a character that is an item of its own."""
    empty, full = (GeometryBudget.within(Limits(), 1, 1) for _ in range(2))
    full.grow(1 << 16)
    assert full.bitmap_work - empty.bitmap_work >= (ITEM_WORK + CHARACTER_WORK) << 16


# Glyphs in their places


def letters(count, mark_class=0):
    return [Entry(1, at, frozenset(), mark_class if at else 0, (at,)) for at in range(count)]


@pytest.mark.parametrize("kind", [_Run, _UprightRun])
def test_marks_of_one_letter(kind):
    """Each looks for its letter, and lies as far from it as all glyphs in between advance."""

    def attach(count):
        run = kind(letters(count, MARK), [1] * count, (10, 10), 1000, wide_marks=True)
        for mark in range(1, count):
            base, _ = run.base(mark)
            run.attach(mark, base, ((500, None, 0), (0, None, 0)), ((0, None, 0), (0, None, 0)))
        return run.settled()

    assert growth(attach) < MOST
    offset = (LONG - 1) * 10 // 10
    along, across = attach(LONG)[1][-1]
    assert (along if kind is _Run else across) != 0 and abs(offset) == LONG - 1


@pytest.mark.parametrize("kind", [_Run, _UprightRun])
def test_chains_of_cursive_glyphs(kind):
    """Each join moves all glyphs that are joined before it, by a pixel here."""
    leaving, entering = ((0, None, 0), (0, None, 0)), ((0, None, 0), (100, None, 0))

    def join(count):
        run = kind(letters(count), [5] * count, (10, 10), 1000)
        for later in range(1, count):
            run.join(later - 1, later, leaving, entering, later - 1)
        return [place[kind.LEVEL] for place in run.settled()[1]]

    assert growth(join) < MOST
    step = 1 if kind is _Run else -1
    assert join(LONG) == [step * (LONG - 1 - at) for at in range(LONG)]


def test_advances_are_added_up_as_they_change():
    advances = positioning._Advances(range(300))
    for at in range(0, 300, 7):
        assert advances.between(at, 300) == sum(advances[at:])
        advances.add(at, 1000 - at)
        assert advances.between(0, 299) == sum(advances[:299])


# Text of Uniscribe


def test_clusters_of_an_item_that_does_not_read_right_to_left():
    """The next one after each is looked for among all of them."""
    font = FontFace.from_path(FONTS / "arabic-marks.ttf")
    strike = SimpleNamespace(cmap=font.cmap, blank=0)

    def shape(count):
        shaped, starts = _joined_glyphs(strike, font.shaper("arab"), "\u0628" * count, False)
        assert len(shaped) == count and starts == list(range(count))

    assert growth(shape) < MOST


class Compared(int):
    """A number that counts what it is compared with."""

    count = 0
    __hash__ = int.__hash__

    def __eq__(self, other):
        Compared.count += 1
        return int(self) == int(other)


def test_characters_without_glyphs_are_told_apart_at_once():
    entries = [Entry(1, at, frozenset(), 0, (Compared(at),)) for at in range(0, LONG, 2)]
    Compared.count = 0
    placed_glyphs(entries, "a" * LONG)
    assert Compared.count < 4 * LONG


def test_signs_of_one_letter_leave_the_state_as_it_was():
    """The states are kept, and there would be one for each number of signs."""
    states = {state := "C"}
    for _ in range(LONG):
        states.add(state := _next(state, "r"))
    assert None not in states and len(states) == 2


def test_kashidas_of_marks_before_one_letter():
    """Those of each mark sit with the letter."""

    def fill(count):
        places = list(range(count))
        item = Item(True, places, places, [0] * (count - 1) + [5], [0] * count, [False] * count, places)
        item.justified, item.kashida = [5] * count, Kashida(glyph=-1, least=5, width=5)
        assert len(insert_kashidas(item, None)[0]) == 2 * count - 1

    assert growth(fill) < MOST


def test_less_room_is_shared_at_once():
    places = list(range(7))
    item = Item(False, places, places, [10] * 7, [1] * 7, [False] * 7, places)
    share = 10**6
    assert work(lambda: justify(item, -7 * share - 3)) < 200
    assert sum(justify(item, -7 * share - 3)) == 70 - 7 * share - 3


# Hostile fonts


def test_composites_that_nest_twice_at_every_depth():
    """All of 2 ** 40 segments would be put together, though none has a contour."""
    asked = []

    class Nested(Composites):
        def components(self, index):
            asked.append(index)
            return [Component(index + 1, 0x0002, (0, 0), None)] * 2 if index < min(DEPTH, 40) else []

        def size(self, index):
            return 0, 0

    assert Nested(lambda index: b"", 100).contour_offsets(0, lambda component: (0, 0, 0, 0)) == ()
    assert len(asked) < 100


def layout(kind, lookups):
    result = kind.__new__(kind)
    result.lookups, result.classes, result.attach, result._family = lookups, {}, {}, "Hostile"
    result.units_per_em = 1000
    return result


def test_lookups_that_call_the_next_one_twice():
    """The 63rd of them would be applied 2 ** 63 times."""
    rule = lambda following: ("coverage", frozenset({1}), None, (((), (), (), ((0, following), (0, following))),))  # noqa: E731
    lookups = {at: _Lookup(8, 0, None, (rule(at + 1),)) for at in range(63)}
    lookups[63] = _Lookup(1, 0, None, ({1: None},))
    with pytest.raises(PlaybackError, match="damaged GPOS"):
        layout(Positions, lookups).position(letters(1), [5], (10, 10), [0])


def test_lookups_that_each_double_the_glyphs(monkeypatch):
    substitutions = layout(Substitutions, {at: _Lookup(2, 0, None, ({1: (1, 1)},)) for at in range(20)})
    substitutions.classes = {1: 0}
    buffer = letters(1)
    buffer[0].features = every = frozenset({"ccmp"})
    monkeypatch.setattr("pillow_wmf.substitution.MOST_GLYPHS", 1 << 10)
    with pytest.raises(PlaybackError, match="damaged GSUB"):
        for index in range(20):
            substitutions.apply(buffer, index, every)
    assert len(buffer) <= 1 << 10


# Strings of EMF+


def string(name, text, rect=(0.0, 0.0, 0.0, 0.0), style=0, **format):
    face = FontFace.from_path(FONTS / f"{name}.ttf")
    writer = Writer()
    font = writer.define(0, Font(2.0, 0, style, face.family))
    index = writer.define(1, StringFormat(**format))
    writer.add(
        fixed.SetTextRenderingHint(hint=2), DrawString(0xFF000000, index, rect, text, font=font, color_brush=True)
    )
    metafile = writer.metafile(
        bounds=(0, 0, 63, 63), frame=(0, 0, 1575, 1575), device=ReferenceDevice((1280, 1024), (320, 256))
    )
    graphics = Graphics(64, 64, fonts=FontCollection([face]))
    before = graphics.geometry.bitmap_work
    assert play(metafile, graphics) == ()
    return before - graphics.geometry.bitmap_work


@pytest.mark.parametrize(
    ("name", "text", "options"),
    [
        ("marks", lambda count: "A" + COMBINING * count, {}),
        ("upright-anchors", lambda count: "\u4e00" + "\u3099" * count, {"flags": Flag.DIRECTION_VERTICAL}),
        ("kerning", lambda count: "A " * (count // 2), {"rect": (0.0, 0.0, 3.0, 1e6), "style": FontStyle.UNDERLINE}),
        (
            "kerning",
            lambda count: "&A" * (count // 2),
            {"rect": (0.0, 0.0, 3.0, 1e6), "hotkey_prefix": HotkeyPrefix.SHOW},
        ),
    ],
    ids=["marks", "upright marks", "lines", "hotkeys"],
)
def test_long_strings(name, text, options):
    assert growth(lambda count: string(name, text(count), **options)) < MOST


def test_lines_count_as_work():
    """A line of one letter takes much longer than another letter on a line."""
    text, narrow, wide = "A " * 40, (0.0, 0.0, 3.0, 1e6), (0.0, 0.0, 1e6, 1e6)
    assert string("kerning", text, narrow) - string("kerning", text, wide) >= 40 * (
        shaped_lines.LINE_WORK + strings.RUN_WORK
    )


def test_tabs_find_their_stops_at_once():
    stops = tuple(range(0, 10 * LONG, 10))
    tabs = Tabs(stops, 10)
    assert tabs.after(-1) == (0, True)
    assert work(lambda: [tabs.after(stop) for stop in stops]) < 10 * LONG
    # The first one further than the place, though a later one is nearer.
    assert Tabs((50, 20, 80, 60), 5).after(30) == (50, True)
    assert Tabs((50, 20, 80, 60), 5).after(55) == (80, True)


def test_consonants_of_thai_are_looked_for_once(monkeypatch):
    searches = []

    class Pattern:
        def finditer(self, text):
            searches.append(len(text))
            return re.finditer("[\u0e01-\u0e2e]", text)

    monkeypatch.setattr(line_breaking, "_SYLLABLES", Pattern())
    paragraphs = Paragraphs("\u0e01\u0e34" * LONG, [10] * 2 * LONG)
    assert all(paragraphs.by_dictionary(end) for end in range(1, 2 * LONG - 1))
    assert searches == [2 * LONG]
