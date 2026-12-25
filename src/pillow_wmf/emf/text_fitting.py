"""Advances with which a text record plays the letters where the call draws them.

A recording DC measures advances in whole logical units along the page. What a
call draws goes by other rules where the page is stretched, the line is turned
or the language pack lays it out, and a replay by the advances.
"""

from collections import Counter
from dataclasses import replace
from itertools import pairwise, zip_longest
from math import ceil, hypot

PROBE = 32  # Pixels
ROUNDS = 3
# A longer text keeps its advances: each of its characters would take a layout of the whole.
MAX_CHARACTERS = 256


def fitted_advances(drawn, replay, advances, pixels, *, step=1, near=1):
    """``advances``, or others if those put a letter more than ``near`` pixels from where it is ``drawn``, and their layout.

    ``replay`` lays the text out by advances; a unit of them is about ``pixels`` long. With a ``step`` of 2 each is
    followed by its rise, which stays.
    """
    layout = replay(advances)
    drawn = _in_order(drawn, layout)
    # Where the blank ones are right as well there is no need to look which show, for which they'd have to be drawn.
    if not drawn.glyphs or any(
        _score(_misses(_places(drawn, blank=blank), _places(layout, blank=blank)))[0] <= near for blank in (True, False)
    ):
        return advances, layout
    count = len(advances) // step
    if count > MAX_CHARACTERS:
        return advances, layout

    def moved(advances, changes):
        result = list(advances)
        for index, change in changes.items():
            result[index * step] += change
        return tuple(result)

    wider = ceil(PROBE / pixels)
    all_wider = replay(moved(advances, dict.fromkeys(range(count), wider)))
    layouts = drawn, layout, all_wider
    fillings = _fillings(*layouts)
    ends = len({len(_ends(each)) for each in layouts}) == 1
    wanted = _places(drawn, fillings, ends)

    def shifts():
        for index in range(count):
            yield _misses(_places(replay(moved(advances, {index: wider})), fillings, ends), before)

    def score(layout):
        filled = [sum(glyph.index in fillings for _, _, glyph in each.glyphs) for each in (drawn, layout)]
        longest, total = _score(_misses(wanted, _places(layout, fillings, ends)))
        # Where only one has any, those are as wrong as a letter that is far away.
        return (longest, total) if all(filled) else (max(longest, *filled), total + sum(filled))

    before = _places(layout, fillings, ends)
    if not wanted or len(before) != len(wanted):
        return advances, layout
    # How far a wider advance of each character moves the letters shows which characters are between two of them.
    if len(layout.glyphs) == count > 2 and not fillings:
        ever_wider = replay(moved(advances, {index: index * wider for index in range(count)}))
        found = _in_a_row(layout, all_wider, ever_wider, wider, ends)
    else:
        found = None
    if found is None:
        rows = list(shifts())
        if None in rows or (line := _line(rows)) is None:
            return advances, layout
        moves = [[(x * line[0] + y * line[1]) / wider for x, y in row] for row in rows]
    else:
        line, moves = found
    totals = [sum(column) for column in zip(*moves, strict=True)]
    order = sorted(range(len(wanted)), key=totals.__getitem__)

    def along(point):
        return point[0] * line[0] + point[1] * line[1]

    best, kept = (score(layout), advances), layout
    for _ in range(ROUNDS):
        misses = [along(miss) for miss in _misses(wanted, _places(layout, fillings, ends))]
        fitted = moved(best[1], _changes(moves, order, misses))
        layout = replay(fitted)
        if (found := (score(layout), fitted)) >= best:
            break
        best, kept = found, layout
    return best[1], kept


def distances(drawn, layout, *, blank=True):
    """How far each letter of a layout, or each that isn't ``blank``, lies from the same one as it is ``drawn``, or None
    if they are others."""
    pair = _paired(drawn, layout)
    if pair is None:
        return None
    drawn, layout = pair
    return _misses(*(_places(each, ends=False, blank=blank) for each in (layout, drawn)))


def _paired(drawn, layout):
    """Both with the same letters in the same order, without those that don't show if need be, or None."""
    drawn = _in_order(drawn, layout)
    if [glyph.index for *_, glyph in drawn.glyphs] != [glyph.index for *_, glyph in layout.glyphs]:
        drawn, layout = (
            replace(each, glyphs=tuple(entry for entry in each.glyphs if _shows(entry[2]))) for each in (drawn, layout)
        )
        drawn = _in_order(drawn, layout)
    for (*_, one), (*_, other) in zip_longest(drawn.glyphs, layout.glyphs, fillvalue=(None,)):
        # The first glyph stands for what a font lacks, and is a box or nothing.
        if one is None or other is None or one.index != other.index or not one.index and _shows(one) != _shows(other):
            return None
    return drawn, layout


def strays(drawn, layout, *, ends=True):
    """How many pixels away from where they are ``drawn`` a layout has its letters and, if asked, its ``ends``, at most."""
    if layout is None:
        return 0
    pair = _paired(drawn, layout)
    if pair is None or any(
        _turned(one, other) for (*_, one), (*_, other) in zip(*(each.glyphs for each in pair), strict=True)
    ):
        return float("inf")
    missed = _score(distances(drawn, layout))[0]
    if missed > 1:  # Which ones are blank takes drawing them.
        missed = min(missed, _score(distances(drawn, layout, blank=False))[0])
    return max(missed, _score(_misses(_ends(drawn), _ends(layout)))[0]) if ends else missed


def resized(drawn, layout):
    """How many letters of a layout have another size than as they are ``drawn``."""
    pair = _paired(drawn, layout)
    if pair is None:
        return len(drawn.glyphs)
    return sum(one.size != other.size for (*_, one), (*_, other) in zip(*(each.glyphs for each in pair), strict=True))


def _turned(one, other):
    """Whether two boxes of the same letter differ by more than hints make up. One that is empty has no direction."""
    if not (any(one.size) and any(other.size)):
        return False
    ours, theirs = ((*glyph.bearing, *glyph.size) for glyph in (one, other))
    most = max(3, *(size / 8 for size in (*one.size, *other.size)))
    return any(abs(first - second) > most for first, second in zip(ours, theirs, strict=True))


def _in_order(drawn, layout):
    """What is ``drawn`` with its glyphs in the order in which a ``layout`` has the same ones, if it does."""
    order, wanted = ([glyph.index for *_, glyph in each.glyphs] for each in (drawn, layout))
    if order == wanted or Counter(order) != Counter(wanted):
        return drawn
    # The same letter comes as often in both, one after the other along the line.
    ours, theirs = (
        sorted(range(len(order)), key=lambda place: (each.glyphs[place][2].index, *each.glyphs[place][:2]))
        for each in (drawn, layout)
    )
    placed = dict(zip(theirs, ours, strict=True))
    return replace(drawn, glyphs=tuple(drawn.glyphs[placed[place]] for place in range(len(order))))


def _in_a_row(layout, all_wider, ever_wider, wider, ends):
    """The line of a text, and how far each character moves the letters, if each has a glyph with its advance.

    That needs two layouts and not one for each character: with all as much ``wider``, and with each by as much again as
    the one before it. ``None`` for another text.
    """
    before, *after = (_places(each, ends=False, blank=True) for each in (layout, all_wider, ever_wider))
    if any(len(places) != len(before) for places in after):
        return None
    same, more = (_misses(places, before) for places in after)
    if (line := _line([same])) is None:
        return None
    same, more = ([x * line[0] + y * line[1] for x, y in shifts] for shifts in (same, more))
    last = len(before) - 1
    order = sorted(range(last + 1), key=same.__getitem__)
    unit = (same[order[-1]] - same[order[0]]) / last
    if unit < PROBE / 4:
        return None
    characters = []
    for first, second in pairwise(order):
        index = (more[second] - more[first]) / unit
        if abs(same[second] - same[first] - unit) > 2 or abs(index - round(index)) > 1 / 4:
            return None
        characters.append(round(index))
    beside = set(range(last + 1)) - set(characters)
    if len(beside) != 1:
        return None
    characters += beside  # Its advance comes after the last glyph, and counts only for the alignment.
    shown = [index for index, (_, _, glyph) in enumerate(layout.glyphs) if _shows(glyph)]
    rank = {glyph: place for place, glyph in enumerate(order)}
    ahead = same[order[0]] / (last + 1)
    moves = [[]] * (last + 1)
    for place, character in enumerate(characters):
        moves[character] = [(ahead + unit * (rank[glyph] > place)) / wider for glyph in shown]
    # A background and rules begin and end where the text does.
    for x, y in _misses(_ends(all_wider), _ends(layout)) if ends else ():
        follows = (x * line[0] + y * line[1] - same[order[0]]) / unit / (last + 1)
        if abs(follows - round(follows)) > 1 / 4:
            return None
        for row in moves:
            row.append((ahead + unit * round(follows)) / wider)
    return line, moves


def _changes(moves, order, misses):
    """What each character's advance is to grow by to undo the ``misses``, from how far each moves the letters."""
    changes, moved = {}, [0.0] * len(order)

    def change(index, distance, letter, base=None):
        unit = moves[index][letter] - (moves[index][base] if base is not None else 0)
        if unit and (units := round(distance / unit)):
            changes[index] = changes.get(index, 0) + units
            for at, move in enumerate(moves[index]):
                moved[at] += move * units

    first = order[0]
    spacing = set()
    least = max(max(row) - min(row) for row in moves) / 2
    for before, letter in pairwise(order):
        opened = [abs(row[letter] - row[before]) for row in moves]
        index = max(range(len(moves)), key=opened.__getitem__)
        if opened[index] > least:
            spacing.update(index for index, gap in enumerate(opened) if gap > opened[index] / 2)
            distance = misses[letter] - misses[first] - moved[letter] + moved[first]
            change(index, distance, letter, first)
    # What is beside the letters moves the whole of a text that is not aligned to the left.
    beside = [index for index in range(len(moves)) if index not in spacing and moves[index][first]]
    if beside:
        rest = [miss - move for miss, move in zip(misses, moved, strict=True)]
        change(max(beside, key=lambda index: abs(moves[index][first])), sum(rest) / len(rest), first)
    return changes


def _line(shifts):
    """The direction, of length 1, that wider advances move the letters in along each other or else all."""
    apart = [(x - row[0][0], y - row[0][1]) for row in shifts for x, y in row]
    for moves in (apart, [shift for row in shifts for shift in row]):
        x, y = max(moves, key=lambda move: hypot(*move))
        if length := hypot(x, y):
            return x / length, y / length
    return None


def _fillings(drawn, *replays):
    """The glyphs that not every layout has as many of, as the kashidas are that fill wide Arabic text."""
    first, *others = (Counter(each.index for *_, each in it.glyphs if _shows(each)) for it in (drawn, *replays))
    # A replay in another font, as where a bitmap one can't be mirrored, has all others.
    counts = [first, *others] if first.keys() & others[0].keys() else others
    return {index for count in counts for index in count if index and len({count[index] for count in counts}) > 1}


def _shows(glyph):
    return bool(glyph.outline or any(glyph.pixels))


def _places(layout, fillings=(), ends=True, *, blank=False):
    """Where the origins of the letters are, of those that show unless the ``blank`` ones count too, and the ``ends``."""
    letters = [
        (float(x), float(y))
        for x, y, glyph in layout.glyphs
        if glyph.index not in fillings and (blank or _shows(glyph))
    ]
    return letters + _ends(layout) if ends else letters


def _ends(layout):
    """The corners of the background and of the rules."""
    corners = *(layout.background or ()), *(corner for rule in layout.decorations for corner in rule)
    return [(float(x), float(y)) for x, y in corners]


def _misses(wanted, places):
    if len(wanted) != len(places):
        return None
    return [(x - left, y - top) for (x, y), (left, top) in zip(wanted, places, strict=True)]


def _score(misses):
    """The longest of them and all together, to compare."""
    if misses is None:
        return float("inf"), float("inf")
    lengths = [max(map(abs, miss)) for miss in misses]
    return max(lengths, default=0), sum(lengths)
