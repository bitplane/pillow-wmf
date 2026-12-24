"""Whether what a table of PostScript outlines lists is there, asked before anything is made of it.

A list begins with how many entries it has, in up to 32 bits. Whoever makes room for as many as a damaged one says may
fill the memory with them.
"""

from collections.abc import Iterator

from .binary import FormatError
from .style_cost import stored_numbers

# The operators in the dictionaries of a font. Those of two bytes begin with ESCAPE.
CHARACTERS, PRIVATE, SUBROUTINES, VARIATIONS, ESCAPE = 17, 18, 19, 24, 12
DICTIONARIES = ESCAPE << 8 | 36
OPERATORS, SHORT, LONG, REAL = 28, 28, 29, 30
# The most that the parts of a table may add up to. They may share their bytes, and then each gets a copy.
COPIED = 1 << 24
# About what a dictionary of a part of the font takes besides its bytes.
ENTRY = 64


class _List:
    """A list of a table, ``wide`` where its count has 32 bits. Only a count that would fill the memory is refused."""

    def __init__(self, table: memoryview, at: int, wide: bool):
        width = 4 if wide else 2
        self._table, self._first = table, at + width + 1
        self._count = int.from_bytes(table[at : at + width])
        if self._count > COPIED:
            raise FormatError("Its outlines list more than they have")
        self._size = int.from_bytes(table[at + width : at + width + 1])
        # Places count from the byte before the entries.
        self._base = self._first + (self._count + 1) * self._size - 1
        self.end = self._place(self._count) if self._count else at + width

    def __len__(self) -> int:
        return self._count

    def _place(self, number: int) -> int:
        at = self._first + number * self._size
        return self._base + int.from_bytes(self._table[at : at + self._size])

    def __iter__(self) -> Iterator[memoryview]:
        # A damaged one may have more entries than there are bytes.
        numbers = range(min(self._count, len(self._table)))
        return (self._table[self._place(number) : self._place(number + 1)] for number in numbers)


def _operands(dictionary: memoryview) -> dict[int, list[int]]:
    """The numbers of each entry of a dictionary, by its operator. Fractions, which place nothing, are 0."""
    found, numbers, at = {}, [], 0
    while at < len(dictionary):
        first, size = dictionary[at], 0
        at += 1
        if first < OPERATORS:
            if first == ESCAPE:
                first, size = first << 8 | int.from_bytes(dictionary[at : at + 1]), 1
            found[first], numbers = numbers, []
        elif first in (SHORT, LONG):
            size = 2 if first == SHORT else 4
            numbers.append(int.from_bytes(dictionary[at : at + size], signed=True))
        elif first == REAL:
            ends = (n for n, pair in enumerate(dictionary[at:], 1) if pair >> 4 == 15 or pair & 15 == 15)
            size = next(ends, len(dictionary))
            numbers.append(0)
        elif first < 247:
            numbers.append(first - 139)
        else:
            size = 1
            number = (first - 247 & 3) * 256 + int.from_bytes(dictionary[at : at + 1]) + 108
            numbers.append(number if first < 251 else -number)
        at += size
    return found


def _place(operands: dict[int, list[int]], operator: int) -> int:
    """Where an entry of a dictionary says that something is, 0 without it."""
    numbers = operands.get(operator)
    return max(numbers[-1], 0) if numbers else 0


def check_lists(table: memoryview, *, wide: bool) -> None:
    """Refuse a ``CFF`` table, or ``wide`` a ``CFF2`` one, that lists far more than it can have. The rest of the file
    follows it, as FreeType reads on there."""
    at = table[2]
    if wide:
        size = int.from_bytes(table[3:5])
        top, at = table[at : at + size], at + size
    else:
        fonts = _List(table, _List(table, at, wide).end, wide)
        strings = _List(table, fonts.end, wide)
        if sum(map(len, strings)) > COPIED:
            raise FormatError("The names in its outlines are too long")
        top, at = next(iter(fonts), table[:0]), strings.end
    _List(table, at, wide)  # The subroutines of all glyphs.
    dictionaries, places = [top], _operands(top)
    if characters := _place(places, CHARACTERS):
        _List(table, characters, wide)
    if (varied := _place(places, VARIATIONS)) and wide and stored_numbers(table, varied + 2, 0) > COPIED:
        raise FormatError("Its outlines vary in too many ways")
    if start := _place(places, DICTIONARIES):
        parts = _List(table, start, wide)
        if len(parts) * ENTRY > COPIED or sum(map(len, parts)) > COPIED:
            raise FormatError("Its outlines have too many parts")
        dictionaries += parts
    # Each part has a dictionary for its private values, and that a list of the subroutines of its own glyphs.
    found = (_operands(dictionary).get(PRIVATE) for dictionary in dictionaries)
    private = [[0, *numbers][-2:] for numbers in found if numbers]
    if sum(max(length, 0) for length, _ in private) > COPIED:
        raise FormatError("Its outlines have too many parts")
    entries = 0
    for length, start in private:
        if length > 0 < start and (offset := _place(_operands(table[start : start + length]), SUBROUTINES)):
            entries += len(_List(table, start + offset, wide))
    if entries > COPIED:
        raise FormatError("Its outlines have too many subroutines")
