"""How GDI's driver for PostScript outlines finds the pixels of a glyph.

It goes by where outlines cross the centre lines of rows, and keeps each
contour's crossings and corners in their order along it. So it knows which
runs of pixels belong together, and mends the glyph by that: parts that a
pixel grid would tear apart are joined, and in small text white gaps that it
would close are opened again.

Coordinates are 16.16 pixels. Rows count upwards here, but GDI hands glyphs
over upside down and GDI+ doesn't, and which row comes first matters.
"""

from itertools import pairwise
from math import floor, pi, tan
from typing import NamedTuple

from .budget import charge_painting
from .font_scaler import lines_per_em, stem_scales

FORWARD, BACK = 1, 2
HALF, ONE = 0x8000, 0x10000
# Ems in pixels between which white gaps are opened, and from which only corners where a contour turns are kept.
WHITE_SIZES = 6.5, 17.5
FEW_CORNERS = 34


def _slope(degrees):
    return round(tan(degrees * pi / 180) * ONE)


def _taken(degrees):
    """What a line that leans by ``degrees`` takes from thin letters: at 45 a circle's distance from its corner."""
    return round((1 - tan((90 - degrees) * pi / 360)) * HALF)


# How much of a pixel lines take from each side of letters with thin stems, by how far they go across for a pixel down.
TAKEN = ((_slope(7.5), ONE // 16), (_slope(52.5), _taken(45)), (_slope(67.5), _taken(60)), (_slope(82.5), _taken(75)))


def _times(a, b):
    """A product of 16.16 numbers, halves up."""
    return (a * b + HALF) >> 16


def _over(a, b):
    """A quotient of 16.16 numbers, halves away from zero, the largest number instead of one beyond it."""
    if not b:
        return -0x80000000 if a < 0 else 0x7FFFFFFF
    whole = ((abs(a) << 17) // abs(b) + 1) >> 1
    return max(-0x7FFFFFFF, min(0x7FFFFFFF, whole if (a < 0) == (b < 0) else -whole))


class _Cross:
    """A place on a contour: where it crosses the centre line of a row, or a ``corner`` between such.

    ``run`` is the first pixel of the run of which it is the left end, or the one after the run of which it is the
    right end, and ``right`` the next crossing in its row. ``below`` says which ways along the contour the next
    crossing is in the row below, ``beside`` in which it is in the same row and further right, as bits, and ``above``
    whether one is in the row above.
    """

    __slots__ = (
        "above",
        "added",
        "after",
        "before",
        "below",
        "beside",
        "corner",
        "cut",
        "gone",
        "left",
        "right",
        "run",
        "taken",
        "x",
        "y",
    )

    def __init__(self, x, y, corner=False):
        self.x, self.y, self.corner = x, y, corner
        self.before = self.after = self.right = None
        self.below = self.beside = self.run = self.taken = 0
        self.above = self.left = self.gone = self.cut = self.added = False

    @property
    def row(self):
        return self.y >> 16

    @property
    def under(self):
        """The next crossing in the row below."""
        return self.crossing(self.down) if self.below else None

    @property
    def down(self):
        return FORWARD if self.below == FORWARD else BACK

    @property
    def over(self):
        """The next crossing in the row above."""
        return self.crossing(FORWARD if self.after.y > self.y else BACK) if self.above else None

    def next(self, way):
        """The next place on the contour."""
        return self.after if way == FORWARD else self.before

    def crossing(self, way):
        """The next crossing on the contour."""
        place = self.next(way)
        while place.corner:
            place = place.next(way)
        return place

    def original(self, way):
        """The next place on the contour that wasn't added to mend it."""
        place = self.next(way)
        while place.added:
            place = place.next(way)
        return place


def _link(before, after):
    before.after, after.before = after, before


def _flag(first, last):
    """Sets anew what ``below``, ``beside`` and ``above`` say, from one crossing on a contour to another."""
    place = first
    while True:
        place.below = place.beside = 0
        place.above = False
        for way in (BACK, FORWARD):
            other = place.crossing(way)
            if other.y < place.y:
                place.below |= way
            elif other.y > place.y:
                place.above = True
            elif place.x < other.x or (place.x == other.x and way == FORWARD):
                place.beside |= way
        if place is last:
            return
        place = place.crossing(FORWARD)


def _height(one, other, line):
    """Where the line between two places meets the centre ``line`` of a column, if it does."""
    if one.x == other.x or not min(one.x, other.x) <= line <= max(one.x, other.x):
        return None
    return one.y + _times(line - one.x, _over(other.y - one.y, other.x - one.x))


class _Glyph:
    """The runs of pixels of a glyph, by the crossings that begin and end them: see ``scan`` for the options."""

    def __init__(self, contours, *, every_corner, nonzero, shift, white, turn):
        self.every_corner, self.nonzero, self.turn = every_corner, nonzero, turn
        self.shift = max(ONE, 2 * shift - ONE) if shift else 0
        self.rows, self.leftmost, self.rightmost = {}, [], []
        crossings = []
        for contour in contours:
            crossings += self._contour(contour)
        if not crossings:
            return
        rows = {}
        for place in crossings:
            rows.setdefault(place.row, []).append(place)
        # Runs are looked for in their rows, and columns are filled by the lines between two rows.
        charge_painting(sum(len(places) ** 2 for places in rows.values()) // 4)
        self.work = 1 + sum(map(len, contours)) // len(rows)
        for row, places in rows.items():
            places.sort(key=lambda place: place.x)
            for left, right in pairwise(places):
                left.right = right
            self.rows[row] = places[0]
        self.bottom, self.top = min(rows), max(rows)
        self.first, self.last = 0x7FFF, -0x8000
        for row in sorted(rows):
            self._runs(row)
        self._join()
        if white:
            self._open()

    # From outlines to runs of pixels.

    def _contour(self, points):
        """The crossings of a closed contour, whose corners that are furthest left or right are noted."""
        points = [(x, y + 1 if y & 0xFFFF == HALF else y) for x, y in points]
        if len(points) < 3:
            return []
        places, crossings, mostly_left, mostly_right = [], [], [], []
        sideways = level = 0
        for (x, y), (to_x, to_y) in pairwise([*points, points[0]] if points[-1] != points[0] else points):
            slope = _over(to_x - x, to_y - y)
            corner = _Cross(x, y, corner=True)
            keep = self.every_corner or not places
            heading = -1 if to_x < x else to_x > x
            if heading != sideways or not places:
                if places:
                    keep = True
                    (mostly_left if heading == 1 or not heading and sideways == -1 else mostly_right).append(corner)
                sideways = heading
            rising = -1 if to_y < y else to_y > y
            if keep or rising != level:
                places.append(corner)
            level = rising
            if not rising:
                continue
            charge_painting(abs(to_y - y) // ONE + 1)
            line = ((y - HALF) & -HALF | HALF) if rising < 0 else ((y + HALF) & -HALF | HALF)
            across = x + _times(slope, line - y)
            while (line >= to_y) if rising < 0 else (line <= to_y):
                place = _Cross(across, line)
                if self.shift:
                    lean = abs(slope)
                    place.taken = next((taken for limit, taken in TAKEN if lean <= limit), HALF)
                places.append(place)
                crossings.append(place)
                across, line = across + rising * slope, line + rising * ONE
        if not crossings:
            return []
        for before, after in zip(places, [*places[1:], places[0]], strict=True):
            _link(before, after)
        start, second = places[0], places[1]
        heading = -1 if second.x < start.x else second.x > start.x
        if heading != sideways:
            (mostly_left if heading == 1 or not heading and sideways == -1 else mostly_right).append(start)
        self.leftmost[:0], self.rightmost[:0] = mostly_left[::-1], mostly_right[::-1]
        _flag(crossings[0], crossings[-1])
        return crossings

    def _runs(self, row):
        left, before = self.rows[row], -0x80000000
        while left:
            left.left = True
            right = left.right
            if self.nonzero:
                turns = -1 if left.after.y >= left.y else 1
                while right:
                    turns += -1 if right.after.y >= right.y else 1
                    if not turns:
                        break
                    right.gone, right = True, right.right
                left.right = right
            if self.shift:
                left_takes, right_takes = (min(_times(place.taken, self.shift), ONE) for place in (left, right))
                left.x, right.x = left.x + left_takes, right.x - right_takes
                if right.x <= left.x:
                    left.x = (left.x + right_takes + right.x - left_takes) >> 1
                    right.x = left.x + 1
            if left.x <= before:
                left.x = before + 1
                right.x = max(right.x, before + 2)
            left.run, right.run = (left.x + HALF) >> 16, (right.x + HALF) >> 16
            if left.run == right.run:
                left.run = (left.x + right.x) >> 17
                right.run = left.run + 1
            self.first, self.last = min(self.first, left.run), max(self.last, right.run - 1)
            before, left = max(before, right.x), right.right

    def _pairs(self, row):
        """The runs of a row, by both their ends."""
        left = self.rows.get(row)
        while left:
            yield left, left.right
            left = left.right.right

    def _run_of(self, place):
        """The left end of the run that has a crossing at either end."""
        if place.left:
            return place
        return next(left for left, right in self._pairs(place.row) if right is place)

    def _black(self, column, row):
        return any(left.run <= column < right.run for left, right in self._pairs(row))

    def _reach(self, column, row):
        self.first, self.last = min(self.first, column), max(self.last, column)
        self.bottom, self.top = min(self.bottom, row), max(self.top, row)

    # What is torn apart is joined.

    def _join(self):
        """Joins runs that hang together along a contour, but don't touch."""
        for row in range(self.top, self.bottom - 1, -1):
            left = self.rows.get(row)
            while left:
                right = left.right
                under_left, under_right = left.under, right.under
                if under_left and under_left.left and under_left.right is under_right:
                    if under_right.run < left.run or right.run < under_left.run:
                        self._fill_between(left, under_left, left, left.down, True)
                else:
                    if under_left:
                        self._join_down(left, under_left)
                    if under_right:
                        self._join_down(right, under_right)
                for place in (left, right):
                    for way in (FORWARD, BACK):
                        if place.beside & way:
                            self._join_across(place, way)
                left = right.right
        for corners, most in ((self.leftmost, -1), (self.rightmost, 1)):
            for corner in corners:
                self._reach_corner(corner, most)

    def _join_down(self, place, under):
        if place.gone or under.gone:
            return
        run, lower = self._run_of(place), self._run_of(under)
        if lower.right.run < run.run or run.right.run < lower.run:
            self._fill_between(run, lower, place, place.down, place is run)

    def _fill_between(self, run, lower, place, way, left):
        if run.run < lower.run:
            self._fill(place, way, run.right.run, lower.run - 1, left)
        else:
            self._fill(place, way, lower.right.run, run.run - 1, not left)

    def _join_across(self, place, way):
        """Joins two runs of a row that a contour goes between without crossing another row."""
        other = place.crossing(way)
        if place.gone or other.gone or place.left and not other.left:
            return
        run, further = self._run_of(place), self._run_of(other)
        if run.right.run >= further.run:
            return
        start, end = run.right.run, further.run - 1
        rises = place.y <= place.next(way).y
        # What is black in the row on the other side joins them as well.
        beyond = [self._run_beyond(run, not rises), self._run_beyond(further.right, not rises)]
        if None not in beyond and beyond[1].run < beyond[0].run:
            beyond.reverse()
        for black in filter(None, beyond):
            if end < start:
                return
            if start < black.run:
                self._fill(place, way, start, min(black.run - 1, end), rises)
            start = max(start, black.right.run)
        if start <= end:
            self._fill(place, way, start, end, rises)

    def _run_beyond(self, place, down):
        other = place.under if down else place.over
        if other is None or other.gone:
            return None
        run = self._run_of(other)
        return run if run.run < run.right.run else None

    def _fill(self, place, way, start, end, above):
        """Fills columns between two runs: from the first on while they make them longer, then from the last back."""
        charge_painting((end - start + 1) * self.work)
        for column in range(start, end + 1):
            if not self._fill_column(place, way, column, above, force=False):
                for last in range(end, column - 1, -1):
                    self._fill_column(place, way, last, above, force=True)
                return

    def _hits(self, place, way, line, *, own):
        """Where the contour meets the centre ``line`` of a column up to its next crossing: (height, place, way)."""
        while True:
            following = place.original(way)
            if following.gone and not own:
                return
            if (height := _height(place, following, line)) is not None:
                yield height, place, way
            if not following.corner:
                return
            place = following

    def _fill_column(self, place, way, column, above, *, force):
        """Puts a pixel in ``column`` between a contour and what is opposite, which is ``above`` it or not. False if
        that makes no run longer and isn't ``force``d."""
        line, sign = column << 16 | HALF, 1 if above else -1
        own = sorted(self._hits(place, way, line, own=True), key=lambda hit: -sign * hit[0])
        if not own:
            return True
        top = place.row + (place.next(way).y > place.y)
        others = []
        for row, down in ((top, True), (top - 1, False)):
            other = self.rows.get(row)
            while other:
                if other is not place and (start := self._towards(other, down)):
                    others += self._hits(*start, line, own=False)
                other = other.right
        if others:
            opposite = min(others, key=lambda hit: sign * hit[0])
        elif len(own) > 1:
            opposite = own[1]
        else:
            return True
        return self._put(column, own[0], opposite, force=force)

    def _towards(self, place, down):
        """Where and which way to follow the contour of a crossing into the space below its row, or above it."""
        if down and place.below:
            way = place.down
        else:
            ways = [way for way in (FORWARD, BACK) if place.beside & way]
            if not down:
                way = next((way for way in ways if place.original(way).y > place.y or len(ways) == 1), BACK)
                wrong = place.original(way).y < place.y
            else:
                way = next((way for way in ways if place.original(way).y < place.y or len(ways) == 1), BACK)
                wrong = place.original(way).y > place.y
            if not ways or len(ways) == 1 and wrong:
                return None
        if place.added:
            place = place.crossing(way)
            if place.gone or place.added:
                return None
            way = FORWARD + BACK - way
        return place, way

    def _put(self, column, one, other, *, force=True):
        """Blackens the pixel in ``column`` in the middle between two places on contours."""
        row = ((one[0] >> 1) + (other[0] >> 1)) >> 16
        if self._lengthen(column, row, one):
            return True
        if not force:
            return False
        if not self._lengthen(column, row, other):
            low, high = (one, other) if one[0] < other[0] else (other, one)
            if one[0] == other[0]:
                low = high = one
            self._splice(column, row, *(high if one[0] < (row << 16 | HALF) else low)[1:])
        return True

    def _lengthen(self, column, row, hit):
        """Whether a run beside the pixel, of the contour that was ``hit``, takes it in."""
        _, place, way = hit
        following = place.crossing(way)
        if following.gone:
            return False
        if following.row == row and self._take_in(column, row, following):
            return True
        if place.corner:
            place = place.crossing(FORWARD + BACK - way)
        return not place.gone and place.row == row and self._take_in(column, row, place)

    def _take_in(self, column, row, place):
        run = self._run_of(place)
        if column == run.run - 1:
            run.run = column
        elif column == run.right.run:
            run.right.run = column + 1
        else:
            return False
        self._reach(column, row)
        return True

    def _splice(self, column, row, place, way):
        """Leads a contour round the centre of a pixel that no run is beside, from the line that begins at ``place``."""
        before, after = (place, place.next(way)) if way == FORWARD else (place.next(way), place)
        if before.x == after.x:
            return
        ends = before.crossing(BACK) if before.corner else before, after.crossing(FORWARD) if after.corner else after
        for end in ends:
            if end.gone:
                return
            if end.row == row:
                run = self._run_of(end)
                if run.run <= column < run.right.run:
                    return
        self._reach(column, row)
        across, line = column << 16 | HALF, row << 16 | HALF
        across, inside = self._room(row, across)
        over = 1 if before.y <= line and after.y <= line else -1
        side = -1 if before.x <= across else 1
        first, tip, second = _Cross(across + side, line), _Cross(across, line + over, True), _Cross(across - side, line)
        added = [first, tip, second]
        if not before.corner:
            added.insert(0, _Cross(across + side, line - over, True))
        if not after.corner:
            added.append(_Cross(across - side, line - over, True))
        for one, two in pairwise([before, *added, after]):
            _link(one, two)
        for one in added:
            one.added = True
        for one in (first, second):
            self._insert(row, one)
        left, right = sorted((first, second), key=lambda one: one.x)
        left.run, right.run = column, column + (not inside)
        for run, _ in self._pairs(row):
            if run in (left, right):
                run.left = True
        _flag(*ends)

    def _room(self, row, across):
        """A place for two crossings near ``across`` in a row, and whether it is inside a run."""
        for left, right in self._pairs(row):
            if across + 1 < left.x:
                break
            if across - 1 > right.x:
                continue
            if across + 1 < right.x and left.x < across - 1:
                return across, True
            while True:
                left = right.right
                if left is None or right.x + 4 < left.x:
                    return right.x + 2, False
                right = left.right
                if left.x + 4 < right.x:
                    return left.x + 2, True
        return across, False

    def _insert(self, row, place):
        before, other = None, self.rows.get(row)
        while other and other.x <= place.x:
            before, other = other, other.right
        place.right = other
        if before:
            before.right = place
        else:
            self.rows[row] = place

    def _reach_corner(self, corner, most):
        """Has the pixels out to where a contour is furthest left (``most`` -1) or right (1)."""
        x = corner.x - most if corner.x & 0xFFFF == HALF else corner.x
        before, after = corner.crossing(BACK), corner.crossing(FORWARD)
        if before.gone or after.gone:
            return
        runs, edge = [self._run_of(place) for place in (before, after)], (x + HALF) >> 16
        if most < 0:
            columns = range(min(run.run for run in runs) - 1, edge - 1, -1)
        else:
            columns = range(max(run.right.run for run in runs), edge)
        for column in columns:
            place, line, hits = before, column << 16 | HALF, []
            while len(hits) < 2:
                following = place.original(FORWARD)
                if (height := _height(place, following, line)) is not None:
                    hits.append((height, place, FORWARD))
                    if len(hits) < 2 and not following.corner:
                        hits.pop()
                place = following
                if place is before:
                    break
            if len(hits) == 2:
                self._put(column, *hits)

    # White gaps that closed are opened.

    def _open(self):
        for row in range(self.top, self.bottom - 1, -1):
            for (left, right), (other, _) in pairwise(list(self._pairs(row))):
                if other.run <= right.run and not right.beside:
                    self._part(left, other)
        for row in range(self.top, self.bottom - 1, -1):
            left = self.rows.get(row)
            while left:
                for way in (FORWARD, BACK):
                    if left.beside & way:
                        self._open_across(left, way)
                right = left.right
                other = right.right
                if other is None:
                    break
                self._open_down(row, right, other)
                left = other

    def _open_down(self, row, right, other):
        """Opens the gap between two runs, from ``right`` to ``other``, that goes on in the row below."""
        under, under_other = right.under, other.under
        if under is not None:
            following = under.right
            if not under.left:
                if following and (following.run <= right.run or other.run <= under.run):
                    self._connect(right, under)
            elif following is under_other:
                if under_other and (under_other.run < right.run or other.run < under.run):
                    self._connect(right, under)
                return
        if under_other is not None and under_other.left:
            before = self.rows.get(row - 1)
            if before is under_other:
                return
            while before.right is not under_other:
                before = before.right
            if under_other.run <= right.run or other.run <= before.run:
                self._connect(right, before)

    def _connect(self, right, under):
        """Opens the gap to the right of two runs, one below the other, that meet at a corner."""
        if under.gone or not (right.run < right.right.run and under.run < under.right.run):
            return
        if under.run < right.run:
            right, under = under, right
        if right.right.run == under.run:
            self._part(self._run_of(under), right.right)

    def _open_across(self, left, way):
        """Opens the gap between a run and those in the next row, where a contour goes from it to a run beside it."""
        if left.crossing(way).left:
            return
        row = left.row + (1 if left.next(way).y > left.y else -1)
        start, end = left.run, left.right.run
        for other, right in list(self._pairs(row)):
            if other.run > end:
                return
            if start <= right.run:
                self._part(left, other)
                start, end = left.run, left.right.run

    def _part(self, one, other):
        """Opens a gap between two runs that touch."""
        if one.right.run <= one.run or other.right.run <= other.run:
            return
        if other.run < one.run:
            one, other = other, one
        last, first = one.right.run - 1, other.run
        if last + 1 != first:
            if one.y == other.y:
                return
            if last != first:
                if one.run == last:
                    first = last
                elif first == other.right.run - 1:
                    last = first
                else:
                    return
        self._part_pixels((one, last), (other, first))

    def _part_pixels(self, one, other):
        """Takes away or moves one of two pixels at the ends of runs, that which the glyph needs less."""
        sides = [self._around(*one, *other), self._around(*other, *one)]
        ways = [_remedies(black, towards) for black, towards in sides]
        # Of two that are needed as much, that goes which is further up in the letter, or else further right.
        along, up = zip(*(self._in_letter(column, run.row) for run, column in (one, other)), strict=True)
        first = int(up[0] < up[1] or up[0] == up[1] and along[0] <= along[1])
        while any(ways):
            weights = [way[0][0] if way else 0 for way in ways]
            if weights[0] == weights[1]:
                ways[first] = [(weight + 1, to) for weight, to in ways[first]]
                weights[first] += 1
            side = int(weights[1] > weights[0])
            (run, column), (_, to) = (one, other)[side], ways[side].pop(0)
            if self._remedy(sides[side][0], run, column, to):
                return

    def _in_letter(self, column, row):
        """How far a pixel is along the line and up in the letter as it was before it was turned."""
        a, b, c, d = self.turn
        return a * column + b * row, c * column + d * row

    def _around(self, run, column, other, other_column):
        """Which neighbours of a pixel hang together with it, and where the other pixel is from it."""
        step = other_column - column, other.row - run.row
        # Of two runs that share a pixel, the other one counts as the first neighbour.
        towards = NEIGHBOURS.index(step) if any(step) else 0
        black = self._neighbours(run, column, cut=True)
        if black is not None and len(black) == 1 and self._neighbours(run, column, cut=False) == frozenset():
            black = frozenset()
        return black, towards

    def _neighbours(self, run, column, *, cut):
        """The black neighbours of a pixel that contours lead to from its run, as places in ``NEIGHBOURS``. None if
        they lead elsewhere."""
        end = run.right
        if run.x == end.x:
            return None
        rows = {-1: True, 1: True}
        place = self.rows[run.row]
        while place is not end:
            for way in (FORWARD, BACK):
                if place.beside & way and run.x < (other := place.crossing(way)).x:
                    if place.left == other.left:
                        return None
                    rows[1 if run.y < place.next(way).y else -1] = False
            place = place.right
        found, spans = set(), []
        for step in (-1, 1):
            if not rows[step]:
                if (run.below or end.below) if step < 0 else (run.above or end.above):
                    return None
                continue
            span = self._span(run, end, step)
            if span is None:
                return None
            start, stop, first, last = span
            if not first.left or last.left or last.x <= first.x:
                return None
            found |= self._row_neighbours(first, last, column, step, cut)
            spans.append((start, stop))
        if spans:
            start = min((span[0] for span in spans), key=lambda place: place.x)
            stop = max((span[1] for span in spans), key=lambda place: place.x)
        else:
            start = self.rows[run.row]
            stop = start
            while stop.right:
                stop = stop.right
        if not start.left or stop.left:
            return None
        return frozenset(found | self._row_neighbours(start, stop, column, 0, cut))

    def _span(self, run, end, step):
        """The crossings of the row that lead to the next one ``step`` away furthest right up to the run and furthest
        left after it, and where they lead."""

        start = stop = first = last = None
        place = self.rows[run.row]
        while place is not end:
            if (to := place.under if step < 0 else place.over) and (first is None or first.x < to.x):
                start, first = place, to
            place = place.right
        if start is None:
            return None
        place = start.right
        while place:
            if (to := place.under if step < 0 else place.over) and (last is None or to.x < last.x):
                stop, last = place, to
            place = place.right
        return None if stop is None else (start, stop, first, last)

    @staticmethod
    def _row_neighbours(first, last, column, step, cut):
        """The neighbours of a pixel in a row, from the runs between two crossings. With ``cut`` those count that
        were taken away."""
        found, seen, done, left = set(), False, False, first
        while left:
            right = left.right
            start = left.run - column - (cut and left.cut)
            stop = right.run - column - (not (cut and right.cut))
            stop, start = min(stop, 1), max(start, -1)
            if not right.beside and stop == -1:
                seen = True
                if not step:
                    if right is last:
                        break
                    left = right.right
                    continue
            elif not right.beside and not stop and (seen or not step):
                done = True
            found |= {NEIGHBOURS.index((across, step)) for across in range(start, stop + 1) if across or step}
            if done or right is last:
                break
            left = right.right
        return found

    def _remedy(self, black, run, column, to):
        """Takes a pixel away, or moves it to a neighbour. False if that would do harm."""
        row = run.row
        if to is None:
            if not self._may_cut(run, column):
                return False
            self._cut(run, column)
            return True
        across, up = NEIGHBOURS[to]
        if up:
            if row == (self.top if up > 0 else self.bottom) or self._may_not_fill(column, row + up, 0, up):
                return False
            if not self._may_cut(run, column):
                return False
            left, right = (NEIGHBOURS.index((side, up)) in black for side in (-1, 1))
            if left and self._grow_right(column, row + up) or right and self._grow_left(column, row + up):
                self._cut(run, column)
                return True
            return False
        if run.run != run.right.run - 1 or column == (self.last if across > 0 else self.first):
            return False
        if self._may_not_fill(column + across, row, across, 0):
            return False
        run.run += across
        run.right.run += across
        return True

    def _may_not_fill(self, column, row, across, up):
        """Whether a pixel is black or touches black ones further that way."""
        beyond = [(column + across + up * side, row + up + across * side) for side in (-1, 0, 1)]
        return self._black(column, row) or any(self._black(*pixel) for pixel in beyond)

    @staticmethod
    def _may_cut(run, column):
        if column == run.run:
            return not run.cut
        return column == run.right.run - 1 and not run.right.cut

    @staticmethod
    def _cut(run, column):
        if column == run.run:
            run.run, run.cut = run.run + 1, True
        else:
            run.right.run, run.right.cut = run.right.run - 1, True

    def _grow_right(self, column, row):
        for left, right in self._pairs(row):
            if right.run == column:
                right.run = column + 1
                return True
            if right.cut and right.run == column - 1 and right.run <= left.run:
                left.run, left.cut, right.run, right.cut = column, True, column + 1, False
                return True
        return False

    def _grow_left(self, column, row):
        for left, right in self._pairs(row):
            if left.run == column + 1:
                left.run = column
                return True
            if left.cut and left.run == column + 2 and right.run <= left.run:
                right.run, right.cut, left.run, left.cut = column + 1, True, column, False
                return True
        return False


# The neighbours of a pixel in turn, as columns to the right and rows up: those with odd numbers share a side with it.
NEIGHBOURS = (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0)
# Neighbours that Windows does nothing about, although a pixel beside them could be moved.
LEFT_ALONE = frozenset(
    frozenset((place + turn) % 8 for place in black)
    for black in ((0, 2, 3), (1, 2, 4), (0, 2, 3, 4))
    for turn in (0, 2, 4, 6)
)


def _apart(one, other):
    return min((one - other) % 8, (other - one) % 8)


def _touch(one, other):
    """Whether two neighbours of a pixel touch each other."""
    return _apart(one, other) < 2 or _apart(one, other) == 2 and one % 2 == 1


def _hang_together(black):
    found, rest = set(), set(black)
    while rest and (more := {one for one in rest if not found or any(_touch(one, other) for other in found)}):
        more = more if found else {min(rest)}
        found |= more
        rest -= more
    return not rest


def _remedies(black, towards):
    """What can be done about a pixel, the best first, whose neighbours ``black`` hang together with it and which
    touches another part of the glyph ``towards`` one of its neighbours: (weight, where to move it or None to take it
    away). The heavier of two pixels is dealt with."""
    if not black or any(_apart(place, towards) < 2 for place in black) or black in LEFT_ALONE:
        return []
    sides = [place for place in black if place % 2]
    beside = [place for place in sides if towards % 2 and _apart(place, towards) == 2]
    if len(beside) > 1:
        return []
    if len(black) == 1 and not sides:
        (place,) = black
        turned = (towards - place) % 8
        return [
            *([(40, (place - 1) % 8)] if turned <= 4 else []),
            *([(40, (place + 1) % 8)] if turned >= 4 else []),
            (24, None),
        ]
    if _hang_together(black):
        if len(sides) == 1:
            weight = (24, 20, 18)[len(black) - 1]
        else:
            weight = (
                18
                if len(black) > 3 or any(_apart(place, sides[0]) == _apart(place, sides[1]) for place in black)
                else 22
            )
        return [(weight - 14 * len(beside), None)]
    weight = 14 if beside else 36 if sides else 32
    for place in (1, 3, 5, 7):
        if place not in black and _hang_together(black | {place}):
            return [(weight, place)]
    return []


class ScanRules(NamedTuple):
    """What the driver goes by besides the outline: the matrix from font units to pixels, as in ``OutlineFont``, the
    units an em, and the widths in units of the font's standard upright and level stems, or None.

    GDI+ (``plus``) scans letters from their other end. With ``holes`` letters are empty where their parts overlap.
    Windows does that to all fonts but those with a CFF2 table, in GDI too, where we fill them on purpose. White gaps
    are opened in letters that are ``fitted`` to the pixels."""

    matrix: tuple
    units_per_em: int
    stems: tuple[float | None, float | None]
    plus: bool = False
    holes: bool = False
    fitted: bool = True

    @property
    def aligned(self) -> bool:
        """Whether upright or level lines of the letters still are such lines."""
        return not all(self.matrix)

    @property
    def turn(self) -> tuple[float, float, float, float]:
        """By which a pixel's column and row, counted downwards, become places along the line and up in the letter.

        The driver has all letters stand upright for that: it swaps columns and rows for those on their side, and
        leaves out that one is upside down or mirrored."""
        a, b, c, d = map(float, self.matrix)
        sideways = not (a and d)
        if sideways:
            a, b, c, d = c, d, a, b
        a, b = (-a, -b) if a < 0 else (a, b)
        c, d = (-c, -d) if d < 0 else (c, d)
        return (-b, d, -a, c) if sideways else (d, -b, c, -a)


def scan_letters(contours, scale, rules: ScanRules) -> dict[int, set[int]]:
    """The columns of the pixels in each row, of contours of 64ths of a pixel, y down. ``scale`` is how many samples
    a pixel are scanned across and down instead of pixels."""
    across, down = scale
    a, b, c, d = map(float, rules.matrix)
    sampled = a * across, b * across, c * down, d * down
    em = lines_per_em(sampled, rules.units_per_em, plus=rules.plus)
    scales = stem_scales(sampled, rules.units_per_em, plus=rules.plus, fitted=rules.fitted)
    stems = [w * scale for w, scale in zip(rules.stems, scales, strict=True) if w]
    # Where standard stems are a pixel wide, lines go by more than the centres of pixels.
    thin = stems and sum(max(1, floor(width + 0.5)) for width in stems) <= len(stems)
    up = -1 if rules.plus else 1
    found = scan(
        [[(round(x * across * 1024), up * round(y * down * 1024)) for x, y in contour] for contour in contours],
        every_corner=em < FEW_CORNERS,
        nonzero=not rules.holes,
        shift=round(sum(stems) / len(stems) * ONE) if thin else 0,
        white=rules.fitted and rules.aligned and WHITE_SIZES[0] < em <= WHITE_SIZES[1],
        turn=rules.turn,
    )
    return {-row - 1: columns for row, columns in found.items()} if up < 0 else found


def scan(contours, *, every_corner=True, nonzero=True, shift=0, white=False, turn=(1, 0, 0, -1)) -> dict[int, set[int]]:
    """The columns of the pixels in each row, of contours whose points are 16.16 pixels, y up.

    ``every_corner`` is for ems of less than ``FEW_CORNERS`` pixels, ``shift`` the width of standard stems, in 16.16,
    if they are too thin for lines to go by the centres of pixels, and ``white`` whether white gaps are opened. By
    ``turn`` columns and rows become places along the line and up in the letter.
    """
    glyph = _Glyph(contours, every_corner=every_corner, nonzero=nonzero, shift=shift, white=white, turn=turn)
    found = {}
    for row in glyph.rows:
        columns = {column for left, right in glyph._pairs(row) for column in range(left.run, right.run)}
        if columns:
            found[row] = columns
    return found
