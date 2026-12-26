"""Uniscribe's spacing of an item's glyphs: explicit advances, justification and kashidas.

The language pack shapes a run item by item (``shaping``) and places each
item's glyphs in visual order by their cached logical widths. When the call
gives explicit advances, each item's glyphs take them in three steps:

* ``fit_advances`` gives every cluster the sum of its characters' advances,
  spreading the difference from its glyphs' widths over the glyphs that
  Uniscribe lets stretch;
* in an Arabic item, ``justify`` discards that and shares out the item's
  whole difference again by the glyphs' justification classes: first before
  the letters where a kashida fits best, one per word; else at the spaces;
  a shortfall shrinks glyphs a unit at a time;
* ``insert_kashidas`` fills the space before each widened glyph with
  kashida glyphs, the last one overlapping to fit.

A glyph carries a justification class (``SCRIPT_JUSTIFY``) that depends on
its character and contextual form. An item whose glyphs cannot stretch keeps
its natural widths, though the run still advances by the explicit total.
"""

from dataclasses import dataclass

from .budget import charge_geometry_points
from .limits import KASHIDA_WORK

BLANK, CHARACTER = 1, 2
NORMAL, KASHIDA, ALEF, HA, RA, BA, BARA, SEEN, SEEN_M = 7, 8, 9, 10, 11, 12, 13, 14, 15
# How poorly a kashida sits beside a glyph of each class; 8 is never.
_WEIGHTS = {NORMAL: 6, KASHIDA: 0, ALEF: 3, HA: 2, RA: 5, BA: 7, BARA: 4, SEEN: 1, SEEN_M: 1}


def _letters(text):
    """The characters of a compact list of hexadecimal code points and ranges."""
    letters = set()
    for part in text.split():
        first, _, last = part.partition("-")
        letters.update(map(chr, range(int(first, 16), int(last or first, 16) + 1)))
    return frozenset(letters)


# The class of each letter's final form, by its shape.
_FINAL = {
    NORMAL: _letters(
        "621 62C-62E 633-638 645 646 681-687 690 69F 6B9-6BD 6BF 6D2 6D3 6FA 6FB 712-717 719-71F 720-72C"
        " 750-757 760-76A 76D"
    ),
    ALEF: _letters("622 623 625 627 628 62A 62B 643 644 66E 671-673 675 678-680 6A9-6B8 710"),
    HA: _letters("629 62F 630 647 688 689 68A-68F 6BE 6C0-6C3 759 75A"),
    RA: _letters("624 639 63A 641 642 648 66F 676 677 6A0-6A8 6C4-6CB 6CF 6FC 718 75B 76B 76C"),
    BARA: _letters("626 631 632 649 64A 691-699 6CC-6CE 6D0 6D1"),
}
_FINAL_CLASS = {letter: kind for kind, letters in _FINAL.items() for letter in letters}
_SEEN = _letters("633-636 69A-69E 6FA 6FB 75C 76D")
# Letters on a single tooth, whose medial form takes a kashida least readily.
_BA = _letters("626 628 62A 62B 646 64A 66E 678-680 6B9-6BD 6CC-6CE 6D0 6D1 750-756")
_MEDIAL = _letters(
    "62C-62E 637-63A 641-645 647 66F 681-687 69F-6AF 6B5-6B8 6BE 6BF 6C1 6FC 712-714 71A-71D 71F-727 729 72B"
    " 757 758 75D-76A"
)


def justification_class(character, form):
    """The justification class of ``character`` drawn in ``form`` (a joining form feature, or None)."""
    if character == " ":
        return BLANK
    if character == "ـ":
        return KASHIDA
    if form == "fina":
        return _FINAL_CLASS.get(character, 0)
    if form == "medi":
        return SEEN_M if character in _SEEN else BA if character in _BA else NORMAL if character in _MEDIAL else 0
    return SEEN if form == "init" and character in _SEEN else 0


@dataclass(frozen=True, slots=True)
class Kashida:
    """A realized font's kashida: its glyph, the least width one fills in ``justify``, and the width each is drawn at."""

    glyph: int = 0
    least: int = 0
    width: int = 0


@dataclass(slots=True)
class Item:
    """One item of a run: its glyphs in visual order, and the glyph each of its characters starts at.

    ``kinds`` holds the glyphs' justification classes and ``marks`` whether
    each is a mark, which never stretches. ``advances`` are the widths the
    glyphs draw at, ``justified`` those explicit advances give them and
    ``width`` the item's logical width. ``offsets`` move glyphs right and up.
    An item GDI draws as characters holds its ``text``; ``strike`` is the
    realized face it draws in. ``trailing`` glyphs lie at the far ends of
    their cells, as those read right to left do. An item ``alone`` is drawn
    in a call of its own whatever lies beside it. One is ``ruled`` whose
    letters need no layout but have rules in the face. Those of ``openings``
    are glyphs that open a cluster again, as a rule made them of its first.
    The glyphs of a ``rigid`` item, Hangul of a vertical font, keep their
    widths under explicit advances, and what follows stands after ``reach``.
    """

    backward: bool
    characters: list
    glyphs: list
    advances: list
    kinds: list
    marks: list
    clusters: list
    offsets: list | None = None
    justified: list | None = None
    arabic: bool = False
    text: str | None = None
    strike: object = None
    kashida: Kashida = Kashida()
    width: int = 0
    trailing: bool | None = None
    alone: bool = False
    ruled: bool = False
    openings: list = ()
    rigid: bool = False
    reach: int | None = None

    def __post_init__(self):
        if self.trailing is None:
            self.trailing = self.backward

    @property
    def drawn(self):
        return self.advances if self.justified is None else self.justified


def fit_advances(explicit, item):
    """Each glyph's advance when the characters of ``item`` take ``explicit`` advances.

    Every cluster's glyphs take its characters' total: the difference from
    their widths is shared, truncated, among the glyphs of a stretching
    class, the remainder going to the cluster's last glyph. A cluster whose
    last glyph does not stretch passes the remainder on.
    """
    count, step = len(item.glyphs), -1 if item.backward else 1
    result, carried = list(item.advances), 0
    index, last = 0, count if item.backward else -1
    while index < len(explicit):
        first, total = last + step, 0
        if not 0 <= first < count:
            break
        while index < len(explicit) and (item.clusters[index] - first) * step <= 0:
            total += explicit[index]
            index += 1
        last = item.clusters[index] - step if index < len(explicit) else 0 if item.backward else count - 1
        if not 0 <= last < count:
            last = 0 if item.backward else count - 1
        members = range(first, last + step, step)
        spare = total - sum(item.advances[glyph] for glyph in members)
        stretching = sum(bool(item.kinds[glyph]) for glyph in members)
        share = int(spare / stretching) if stretching else spare
        for glyph in members:
            if glyph != last and item.kinds[glyph]:
                result[glyph] = item.advances[glyph] + share
                spare -= share
        if item.kinds[last]:
            result[last] = item.advances[last] + carried + spare
            carried = 0
        else:
            carried += spare
    if carried > 0:
        result[last] += carried
    return result


def _expansion_places(item):
    """What each glyph of an Arabic item offers ``justify``: 1 a kashida before it, 2 a space to widen."""
    kinds, count = item.kinds, len(item.glyphs)
    places, best, weight = [0] * count, None, 8
    for index, kind in enumerate(kinds):
        final = index == count - 1
        if kind == BLANK:
            # A space ends the word: its best place is settled.
            if not final:
                if best is not None:
                    places[best] = 1
                    best, weight = None, 8
                places[index] = 2
            continue
        cost = _WEIGHTS.get(kind, 8)
        if cost >= weight:
            continue
        if kind in (KASHIDA, SEEN, SEEN_M):
            # A kashida extends the letter itself, not the marks over it.
            best, weight = index, cost
            while best and item.marks[best - 1]:
                best -= 1
        elif final:
            weight = cost
        elif kind == BARA:
            after = kinds[index + 1] == BA
            best, weight = index + 1 + after, cost if after else 5
        else:
            best, weight = index + 1, cost
        if best is not None and best >= count:
            best = None
    if best is not None:
        places[best] = 1
    return places


def justify(item, extra):
    """The advances of an Arabic item's glyphs after sharing out ``extra``, or None where nothing can take it."""
    result, count = list(item.advances), len(item.glyphs)
    if not extra or count == 1:
        return result
    if extra < 0:
        # Uniscribe tests only the first glyph's class here.
        if not item.kinds[0]:
            return None
        # A unit at a time, from the last glyph.
        share, rest = divmod(-extra, count)
        return [advance - share - (index >= count - rest) for index, advance in enumerate(result)]
    kashida = item.kashida.least
    places = _expansion_places(item)
    letters, blanks = places.count(1), places.count(2)
    if not (letters or blanks):
        return None
    if letters and 0 < kashida <= extra:
        # A kashida before one letter of each word, or of as many words as whole ones fit.
        share, rest = divmod(extra, letters)
        if share < kashida:
            share, rest = divmod(extra, extra // kashida)
        for index, place in enumerate(places):
            if place == 1 and kashida <= extra:
                step = share + (rest > 0)
                result[index] += step
                extra -= step
                rest -= rest > 0
        return result
    if blanks:
        # Each space grows by up to three average widths; what is left goes round them a unit at a time.
        spaced = [item.advances[index] for index, place in enumerate(places) if place and not item.marks[index]]
        average = sum(spaced) // len(spaced) if spaced else 5
        share, rest = average * 3, 0
        if extra < share * blanks:
            share, rest = divmod(extra, blanks)
        spaces = [index for index in reversed(range(count)) if places[index] == 2]
        for index in spaces:
            step = share + (rest > 0)
            result[index] += step
            extra -= step
            rest -= rest > 0
        share, rest = divmod(max(0, extra), len(spaces))
        for place, index in enumerate(spaces):
            result[index] += share + (place < rest)
        return result
    if extra < kashida:
        # Too little for a kashida: every glyph widens, from the last.
        share, rest = divmod(extra, count)
        for index in reversed(range(count)):
            result[index] += share + (count - 1 - index < rest)
    return result


def space_item(item, explicit):
    """Fit an item to its characters' ``explicit`` advances."""
    item.justified = fit_advances(explicit, item)
    item.width = sum(explicit)
    if not item.arabic:
        return
    extra = sum(item.justified) - sum(item.advances)
    if not extra and item.justified == item.advances:
        return
    result = justify(item, extra)
    if result is None:
        # Nothing stretches: the difference follows the last glyph.
        result = list(item.advances)
        result[-1] += extra
        item.advances = [*item.advances[:-1], result[-1]]
    item.justified = result


def insert_kashidas(item, blank):
    """The item's glyphs, advances and offsets with kashidas filling the space before its widened glyphs.

    Kashidas fill from the left; the last is drawn back to overlap where
    less than a whole one is left, and a space too narrow for one stays
    after the glyph. A widened space glyph (``blank``) takes none.
    """
    kashida, width = item.kashida.glyph, item.kashida.width
    offsets = item.offsets or [(0, 0)] * len(item.glyphs)
    if width < 1:
        return item.glyphs, item.justified, offsets
    spans = [after - before for before, after in zip(item.advances, item.justified, strict=True)]
    widened = [span for span, glyph in zip(spans, item.glyphs, strict=True) if span > 0 and glyph != blank]
    limit = len(item.glyphs) + len(widened) + sum(widened) // width
    charge_geometry_points(KASHIDA_WORK * (limit - len(item.glyphs)))
    placed, base = [], 0
    for index, (glyph, span) in enumerate(zip(item.glyphs, spans, strict=True)):
        if len(placed) >= limit:
            break
        if span < 1 or glyph == blank:
            placed.append((glyph, item.justified[index], offsets[index]))
            continue
        # Kashidas sit with the first glyph from here that advances.
        base = max(base, index)
        while base < len(spans) and not item.advances[base]:
            base += 1
        du, dv = offsets[base if base < len(spans) else index]
        while span >= width and len(placed) + 1 < limit:
            placed.append((kashida, width, (du, dv)))
            span -= width
            while span > width and len(placed) + 1 < limit:
                placed.append((kashida, width, (du, dv)))
                span -= width
            if span > 0 and len(placed) + 1 < limit:
                placed.append((kashida, span, (span - width, dv)))
                span = 0
        placed.append((glyph, item.advances[index] + span, offsets[index]))
    return tuple(list(column) for column in zip(*placed, strict=True))


def glyph_output(glyphs, widths, advances, offsets, backward, blank):
    """The glyphs and steps ExtTextOut draws for glyphs placed by Uniscribe.

    A glyph read right to left lies its width short of its cell's far end;
    offsets move a glyph without its cell. Where the first glyph moves, the
    font's blank glyph leads with the move as its advance. Returns the
    glyphs, their horizontal steps, and their vertical ones or None.
    """
    moves = [
        (du + (advance - width if backward else 0), dv)
        for (du, dv), width, advance in zip(offsets, widths, advances, strict=True)
    ]
    if any(dv for _, dv in offsets):
        first = moves[0] != (0, 0)
    else:
        first = bool(moves[0][0])
    ends = [*moves[1:], (0, moves[-1][1])]
    steps = [advance + after[0] - move[0] for advance, move, after in zip(advances, moves, ends, strict=True)]
    rises = [after[1] - move[1] for move, after in zip(moves, ends, strict=True)]
    if first:
        glyphs, steps, rises = [blank, *glyphs], [moves[0][0], *steps], [moves[0][1], *rises]
    return list(glyphs), steps, rises if any(dv for _, dv in offsets) else None
