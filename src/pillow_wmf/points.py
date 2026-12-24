"""Points kept as one array of numbers, for shapes that may have millions of them."""

from __future__ import annotations

import sys
from array import array
from collections.abc import Sequence
from itertools import chain

from .binary import pack


class PointArray(Sequence):
    """Pairs of numbers that take only the bytes of the numbers.

    It equals the tuple of pairs that it stands for, which would take over
    100 bytes for each point. Slices, and sums with tuples, are tuples again.
    """

    __slots__ = ("_values",)

    def __init__(self, points=(), kind: str = "i"):
        """``kind`` is that of ``array``: by default the numbers have 32 bits."""
        self._values = array(kind, chain.from_iterable(points))

    @classmethod
    def of(cls, values: array) -> PointArray:
        """The points of an array that nothing else changes, x before y."""
        points = cls.__new__(cls)
        points._values = values
        return points

    @classmethod
    def from_bytes(cls, data: bytes, kind: str) -> PointArray:
        """Points as a file has them, the lowest byte first."""
        values = array(kind, data)
        if sys.byteorder == "big":
            values.byteswap()
        return cls.of(values)

    def part(self, first: int, end: int) -> PointArray:
        """The points from ``first`` up to ``end``, or these themselves if that is all of them."""
        if first == 0 and end == len(self):
            return self
        return PointArray.of(self._values[2 * first : 2 * end])

    def to_bytes(self, kind: str) -> bytes | None:
        """The points as a file has them, or None if they are kept as numbers of another kind."""
        if self._values.typecode != kind:
            return None
        values = self._values
        if sys.byteorder == "big":
            values = values[:]
            values.byteswap()
        return values.tobytes()

    def __len__(self):
        return len(self._values) // 2

    def __iter__(self):
        values = iter(self._values)
        return zip(values, values, strict=True)

    def __getitem__(self, index):
        if isinstance(index, slice):
            return tuple(self[at] for at in range(len(self))[index])
        at = range(len(self))[index]
        return self._values[2 * at], self._values[2 * at + 1]

    def __eq__(self, other):
        if isinstance(other, PointArray):
            return self._values == other._values
        return tuple(self) == other if isinstance(other, tuple) else NotImplemented

    def __hash__(self):
        return hash(tuple(self))

    def __repr__(self):
        return repr(tuple(self))

    def __add__(self, other):
        if isinstance(other, PointArray) and other._values.typecode == self._values.typecode:
            return PointArray.of(self._values + other._values)
        return tuple(self) + (tuple(other) if isinstance(other, PointArray) else other)

    def __radd__(self, other):
        return other + tuple(self) if isinstance(other, tuple) else NotImplemented


def pack_points(points, point_format: str) -> bytes:
    data = points.to_bytes(point_format[0]) if isinstance(points, PointArray) else None
    return b"".join(pack(point_format, *point) for point in points) if data is None else data
