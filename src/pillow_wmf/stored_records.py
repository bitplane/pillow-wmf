"""The records of a file, which are only read from its bytes when they are asked for."""

from array import array
from bisect import bisect_left
from collections.abc import Callable, Iterator, Sequence
from functools import partial
from itertools import zip_longest
from operator import eq
from typing import Any

# To read some records and then use them all is up to a tenth faster than to change between the two for each.
# Most files are smaller than this. A larger record comes alone.
BATCH_BYTES = 1 << 16


class StoredRecords(Sequence):
    """What a tuple of the records would be, in little more memory than their bytes: objects take many times as much.

    Each use reads a record anew. To go through them often, make a tuple. Slices
    and sums are tuples already, and it equals the tuple of its records.
    """

    __slots__ = ("_data", "_offsets", "read")

    def __init__(self, data: bytes, offsets: array, read: Callable[[bytes, int], Any]):
        """``read`` gives the record at an offset. The caller has checked that there is a whole one at each."""
        self._data = data
        self._offsets = offsets
        self.read = read

    def __len__(self) -> int:
        return len(self._offsets)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return tuple(map(partial(self.read, self._data), self._offsets[index]))
        return self.read(self._data, self._offsets[index])

    def __iter__(self) -> Iterator:
        read, offsets, start = partial(self.read, self._data), self._offsets, 0
        while start < len(offsets):
            end = bisect_left(offsets, offsets[start] + BATCH_BYTES, start + 1)
            yield from tuple(map(read, offsets[start:end]))
            start = end

    def unless(self, skipped: Callable[[bytes, int], bool]) -> Iterator:
        """Each record when it is asked for, or None if ``skipped`` then says so of its bytes at an offset."""
        data, read = self._data, self.read
        return (None if skipped(data, offset) else read(data, offset) for offset in self._offsets)

    def __eq__(self, other) -> bool:
        if not isinstance(other, StoredRecords | tuple):
            return NotImplemented
        return self is other or len(self) == len(other) and all(map(eq, self, other))

    def __hash__(self) -> int:
        return hash(tuple(self))

    def __repr__(self) -> str:
        return repr(tuple(self))

    def __add__(self, other) -> tuple:
        return tuple(self) + (tuple(other) if isinstance(other, StoredRecords) else other)

    def __radd__(self, other) -> tuple:
        return other + tuple(self)

    def pieces(self) -> Iterator[bytes]:
        """The bytes of each record, for which ``read`` gives it at offset 0."""
        return (self._data[start:end] for start, end in zip_longest(self._offsets, self._offsets[1:]))
