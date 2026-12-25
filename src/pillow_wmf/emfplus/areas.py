"""Sets of whole pixels, which are what GDI+ clips with and what it makes of a region.

An ``Area`` is a rectangle, or bands of rows that have the same spans. It has
only one form: spans that touch are one span, and so are bands with the same
spans. The form shows, because GDI+ treats a box that lies within one span of
one band unlike others, and takes each part of a row on its own.
"""

from array import array
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property
from itertools import chain

from ..budget import charge_painting
from ..numeric import int32
from .constants import CombineMode

type Box = tuple[int, int, int, int]  # Left, top, right, bottom in pixels, the last two exclusive.

REACH = 0x400000  # Twice this is the size from which a rectangle has no limits at all.
BAND_WORK = 16  # What making or visiting a band counts as, in painted pixels.
END_WORK = 6  # The same for combining an end of a span with another area.

# Whether a pixel stays that is in neither, only the first, only the second, or both.
KEEPS = {
    CombineMode.INTERSECT: (False, False, False, True),
    CombineMode.UNION: (False, True, True, True),
    CombineMode.XOR: (False, True, True, False),
    CombineMode.EXCLUDE: (False, True, False, False),
    CombineMode.COMPLEMENT: (False, False, True, False),
}


class Bands:
    """Rows ``tops[i]`` to ``bottoms[i]`` contain the pixels between each pair of ``spans(i)``.

    Arrays keep the bands of a tall and ragged area small.
    """

    def __init__(self):
        self.tops, self.bottoms = array("i"), array("i")
        self.starts, self.ends = array("i", (0,)), array("i")

    def __len__(self) -> int:
        return len(self.tops)

    def __eq__(self, other) -> bool:
        return isinstance(other, Bands) and vars(self) == vars(other)

    def spans(self, index: int) -> array:
        return self.ends[self.starts[index] : self.starts[index + 1]]

    def add(self, top: int, bottom: int, spans: array) -> None:
        """Append rows below those there are."""
        if not spans or top >= bottom:
            return
        charge_painting(BAND_WORK + len(spans))
        if self.bottoms and self.bottoms[-1] == top and self.spans(len(self) - 1) == spans:
            self.bottoms[-1] = bottom
            return
        self.tops.append(top)
        self.bottoms.append(bottom)
        self.ends.extend(spans)
        self.starts.append(len(self.ends))

    def extend(self, other: "Bands", first: int, end: int) -> None:
        """Append some bands of another area, all below those there are."""
        self.add(other.tops[first], other.bottoms[first], other.spans(first))
        first += 1
        if first < end:
            charge_painting(end - first)
            shift = len(self.ends) - other.starts[first]
            self.tops.extend(other.tops[first:end])
            self.bottoms.extend(other.bottoms[first:end])
            self.ends.extend(other.ends[other.starts[first] : other.starts[end]])
            self.starts.extend(array("i", [start + shift for start in other.starts[first + 1 : end + 1]]))

    def find(self, y: int) -> int:
        """The first band that ends below a row, or the last one."""
        return min(bisect_right(self.bottoms, y), len(self) - 1)


@dataclass(frozen=True)
class Area:
    """All pixels of ``box``, or only those of its ``bands``."""

    box: Box
    bands: Bands | None = None

    @classmethod
    def rectangle(cls, left: int, top: int, right: int, bottom: int) -> "Area":
        """What GDI+ makes of a rectangle: one that is too wide or too high has no limits on any side."""
        width, height = int32(right - left), int32(bottom - top)
        if left < -REACH:
            if width < 2 * REACH:
                width = int32(right + REACH)
            left = -REACH
        if top < -REACH:
            if height < 2 * REACH:
                height = int32(bottom + REACH)
            top = -REACH
        if width <= 0 or height <= 0:
            return EMPTY
        if width >= 2 * REACH or height >= 2 * REACH:
            return UNLIMITED
        return cls((left, top, left + width, top + height))

    @classmethod
    def of(cls, bands: Bands) -> "Area":
        if not len(bands):
            return EMPTY
        if len(bands) == 1 and len(bands.ends) == 2:
            return cls.rectangle(bands.ends[0], bands.tops[0], bands.ends[1], bands.bottoms[0])
        lefts = (bands.ends[start] for start in bands.starts[:-1])
        rights = (bands.ends[end - 1] for end in bands.starts[1:])
        return cls((min(lefts), bands.tops[0], max(rights), bands.bottoms[-1]), bands)

    @classmethod
    def rows(cls, spans: Iterable[tuple[int, int, int]]) -> "Area":
        """The pixels of (row, start, end) spans that are in order, without overlaps."""
        bands, row, ends = Bands(), 0, array("i")
        for y, start, end in spans:
            if y != row:
                bands.add(row, row + 1, ends)
                row, ends = y, array("i")
            if ends and ends[-1] == start:
                ends[-1] = end
            else:
                ends.extend((start, end))
        bands.add(row, row + 1, ends)
        return cls.of(bands)

    @classmethod
    def banded(cls, rows: Iterable[tuple[int, int, Iterable[tuple[int, int]]]]) -> "Area":
        """The pixels of (top, bottom, spans) that are in order, without overlaps or spans that touch."""
        bands = Bands()
        for top, bottom, spans in rows:
            bands.add(top, bottom, array("i", chain.from_iterable(spans)))
        return cls.of(bands)

    @classmethod
    def rectangles(cls, boxes: Iterable[Box]) -> "Area":
        """Rectangles in rows from top to bottom, and from left to right in each.

        GDI+ ignores one that is out of order, and gives all of a row the
        height of the first.
        """
        bands, row, right = Bands(), None, 0
        ends = array("i")
        for left, top, end, bottom in boxes:
            if left >= end or top >= bottom:
                continue
            if row is None or row[1] <= top:
                if row is not None:
                    bands.add(*row, ends)
                row, ends = (top, bottom), array("i", (left, end))
            elif top == row[0] and right <= left:
                if right == left:
                    ends[-1] = end
                else:
                    ends.extend((left, end))
            else:
                continue
            right = end
        if row is not None:
            bands.add(*row, ends)
        return cls.of(bands)

    @property
    def size(self) -> int:
        """How many bytes the bands take."""
        return 0 if self.bands is None else 12 * len(self.bands) + 4 * len(self.bands.ends)

    @property
    def empty(self) -> bool:
        return self.box[0] >= self.box[2]

    @property
    def unlimited(self) -> bool:
        return self.bands is None and self.box == UNLIMITED.box

    @cached_property
    def _bands(self) -> Bands:
        if self.bands is not None:
            return self.bands
        bands = Bands()
        left, top, right, bottom = self.box
        bands.add(top, bottom, array("i", (left, right)))
        return bands

    # Combining

    def combine(self, mode: int, other: "Area") -> "Area":
        """This area with another, by a ``CombineMode`` other than ``REPLACE``. An unknown one changes nothing."""
        match mode:
            case CombineMode.INTERSECT:
                return self & other
            case CombineMode.UNION:
                if self.unlimited or other.unlimited:
                    return UNLIMITED
            case CombineMode.XOR:
                if self.unlimited:
                    return self.combine(CombineMode.EXCLUDE, other)
                if other.unlimited:
                    return self.combine(CombineMode.COMPLEMENT, other)
            case CombineMode.EXCLUDE:
                if other.unlimited:
                    return EMPTY
            case CombineMode.COMPLEMENT:
                if self.unlimited:
                    return EMPTY
            case _:
                return self
        return self._merged(mode, other)

    def __and__(self, other: "Area") -> "Area":
        if other.unlimited or other._covers(self.box):
            return self
        if self.unlimited or self._covers(other.box):
            return other
        if not self.meets(other.box):
            return EMPTY
        if self.bands is None and other.bands is None:
            pairs = tuple(zip(self.box, other.box, strict=True))
            return Area((*map(max, pairs[:2]), *map(min, pairs[2:])))
        return self._merged(CombineMode.INTERSECT, other)

    def _covers(self, box: Box) -> bool:
        left, top, right, bottom = self.box
        return self.bands is None and left <= box[0] and top <= box[1] and box[2] <= right and box[3] <= bottom

    def meets(self, box: Box) -> bool:
        left, top, right, bottom = self.box
        return left < box[2] and box[0] < right and top < box[3] and box[1] < bottom

    def _merged(self, mode: int, other: "Area") -> "Area":
        keeps = KEEPS[mode]
        sides = (self._bands, keeps[1]), (other._bands, keeps[2])
        merged = Bands()
        at = [0, 0]  # The band of each area that is next.
        y = -(2**31)
        while any(index < len(bands) for index, (bands, _) in zip(at, sides, strict=True)):
            charge_painting(BAND_WORK)
            starts = [bands.tops[i] if i < len(bands) else 2**31 - 1 for i, (bands, _) in zip(at, sides, strict=True)]
            y = max(y, min(starts))
            if max(starts) <= y:
                (first, _), (second, _) = sides
                i, j = at
                bottom = min(first.bottoms[i], second.bottoms[j])
                merged.add(y, bottom, _merged_row(first.spans(i), second.spans(j), keeps))
                at = [i + (first.bottoms[i] == bottom), j + (second.bottoms[j] == bottom)]
            else:
                # Only one area has this row, and all rows down to where the other one goes on.
                side = starts[0] > y
                (bands, kept), index = sides[side], at[side]
                bottom = starts[1 - side]
                end = bisect_right(bands.bottoms, bottom, index)
                if bands.tops[index] == y and end > index:
                    if kept:
                        merged.extend(bands, index, end)
                    bottom = bands.bottoms[end - 1]
                    at[side] = end
                else:
                    bottom = min(bottom, bands.bottoms[index])
                    if kept:
                        merged.add(y, bottom, bands.spans(index))
                    at[side] += bands.bottoms[index] == bottom
            y = bottom
        return Area.of(merged)

    @property
    def boxes(self) -> tuple[Box, ...]:
        """The spans of each band, as GDI takes a region."""
        bands = self._bands
        rows = ((bands.tops[index], bands.bottoms[index], bands.spans(index)) for index in range(len(bands)))
        return tuple(
            (start, top, end, bottom)
            for top, bottom, spans in rows
            for start, end in zip(spans[::2], spans[1::2], strict=True)
        )

    # What drawing needs to know

    def encloses(self, box: Box) -> bool:
        """Whether GDI+ finds that a box is wholly inside: within one span of one band."""
        if self.bands is None:
            return self.unlimited or self._covers(box)
        left, top, right, bottom = box
        index = self.bands.find(top)
        if top < self.bands.tops[index] or bottom > self.bands.bottoms[index]:
            return False
        spans = self.bands.spans(index)
        after = bisect_right(spans, left)
        return after % 2 == 1 and right <= spans[after]

    def overlaps(self, box: Box) -> bool:
        """Whether any pixel of a box is inside."""
        if not self.meets(box):
            return False
        for top, _, spans in self.bands_from(max(box[1], self.box[1])):
            if top >= box[3]:
                return False
            if any(start < box[2] and box[0] < end for start, end in spans):
                return True
        return False

    def runs(self, y: int, left: int, right: int) -> Iterator[tuple[int, int]]:
        """The parts of a run of pixels that are inside, as (start, end) from left to right."""
        if self.bands is None:
            start, top, end, bottom = self.box
            if top <= y < bottom and max(start, left) < min(end, right):
                yield max(start, left), min(end, right)
            return
        index = self.bands.find(y)
        if self.bands.tops[index] <= y < self.bands.bottoms[index]:
            yield from _cut(self.bands.spans(index), left, right)

    def clip(self, spans: Iterable[tuple[int, ...]]) -> Iterator[tuple[int, ...]]:
        """The parts of (row, start, end, ...) spans that are inside. What follows the end stays with each part."""
        if self.bands is None:
            for y, start, end, *rest in spans:
                for left, right in self.runs(y, start, end):
                    yield y, left, right, *rest
            return
        bands = self.bands
        top, bottom, row = 0, 0, array("i")
        for y, start, end, *rest in spans:
            if not top <= y < bottom:
                index = bands.find(y)
                top, bottom = bands.tops[index], bands.bottoms[index]
                if y < top or y >= bottom:
                    top = bottom = 0
                    continue
                row = bands.spans(index)
            for left, right in _cut(row, start, end):
                yield y, left, right, *rest

    def __iter__(self) -> Iterator[tuple[int, int, int]]:
        """Every row's spans."""
        for top, bottom, spans in self.bands_from(self.box[1]):
            for y in range(top, bottom):
                for start, end in spans:
                    yield y, start, end

    def bands_from(
        self, y: int, *, upwards: bool = False, leftwards: bool = False
    ) -> Iterator[tuple[int, int, list[tuple[int, int]]]]:
        """(Top, bottom, spans) from the band at a row on, in the order in which a line meets them."""
        if self.empty:
            return
        bands = self._bands
        index = bands.find(y)
        if upwards:
            index -= bands.tops[index] > y
        elif y > bands.bottoms[index]:
            return
        while 0 <= index < len(bands):
            ends = bands.spans(index)
            charge_painting(BAND_WORK + len(ends))
            spans = list(zip(ends[::2], ends[1::2], strict=True))
            yield bands.tops[index], bands.bottoms[index], spans[::-1] if leftwards else spans
            index += -1 if upwards else 1


def _merged_row(first: array, second: array, keeps: tuple[bool, ...]) -> array:
    """One row of two areas combined. Every end toggles whether the pixels after it are inside."""
    charge_painting(END_WORK * (len(first) + len(second)))
    merged = array("i")
    i = j = 0
    inside = False
    while i < len(first) or j < len(second):
        if j == len(second) or (i < len(first) and first[i] <= second[j]):
            x = first[i]
        else:
            x = second[j]
        i += i < len(first) and first[i] == x
        j += j < len(second) and second[j] == x
        if keeps[i % 2 + j % 2 * 2] != inside:
            merged.append(x)
            inside = not inside
    return merged


def _cut(spans: array, left: int, right: int) -> Iterator[tuple[int, int]]:
    index = bisect_right(spans, left)
    index -= index % 2
    while index < len(spans) and spans[index] < right:
        yield max(spans[index], left), min(spans[index + 1], right)
        index += 2


EMPTY = Area((0, 0, 0, 0))
UNLIMITED = Area((-REACH, -REACH, REACH, REACH))
