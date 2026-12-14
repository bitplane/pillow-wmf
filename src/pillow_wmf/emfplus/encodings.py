"""Point, path-type and string encodings shared by EMF+ records and objects.

``Points``, ``PathTypes`` and ``ClipRects`` keep the bytes as stored, because
one value has several encodings, and decode them on demand.
"""

import struct
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from functools import cached_property
from itertools import groupby

from .._values import freeze_fields
from ..binary import FormatError, Limits, Reader, ResourceLimitError, pack
from .constants import PathPointType, PointFlag

MAX_RUN = 0x3F


def check_count(count: int, reader: Reader, size: int, limits: Limits, what: str) -> int:
    """A count of items of at least ``size`` bytes: the data must hold them, and the limits allow them."""
    if count > reader.remaining // size:
        raise FormatError(f"Invalid {what} count")
    if count > limits.max_points:
        raise ResourceLimitError(f"{what.capitalize()} count limit exceeded")
    return count


def read_padding(reader: Reader, size: int) -> bytes | None:
    """The alignment bytes after ``size`` bytes: None for the zeros a writer would produce, else as read."""
    expected = -size % 4
    padding = reader.take(min(expected, reader.remaining))
    return None if len(padding) == expected and not any(padding) else padding


def pack_padding(size: int, padding: bytes | None) -> bytes:
    if padding is None:
        return bytes(-size % 4)
    if len(padding) > -size % 4:
        raise ValueError("Padding exceeds the alignment")
    return padding


def read_text(reader: Reader, count: int) -> str:
    """``count`` UTF-16LE code units. Unpaired surrogates stay, so every string is reproduced."""
    return reader.take(2 * count).decode("utf-16-le", "surrogatepass")


def pack_text(text: str) -> bytes:
    return text.encode("utf-16-le", "surrogatepass")


def wrap16(value: int) -> int:
    return (value + 0x8000 & 0xFFFF) - 0x8000


def read_delta(data: bytes, position: int) -> tuple[int, int]:
    """A signed 7- or 15-bit integer and the position after it.

    A set high bit marks the single-byte form. The specification's diagrams
    of EmfPlusInteger7 and EmfPlusInteger15 show the opposite, but GDI+ reads
    and writes them this way.
    """
    if position >= len(data):
        raise FormatError("Truncated relative coordinate")
    first = data[position]
    if first & 0x80:
        return (first & 0x7F ^ 0x40) - 0x40, position + 1
    if position + 1 >= len(data):
        raise FormatError("Truncated relative coordinate")
    return ((first << 8 | data[position + 1]) ^ 0x4000) - 0x4000, position + 2


def pack_delta(value: int) -> bytes:
    if -0x40 <= value < 0x40:
        return bytes((value & 0x7F | 0x80,))
    if not -0x4000 <= value < 0x4000:
        raise ValueError(f"Relative coordinate {value} exceeds 15 bits")
    return bytes((value >> 8 & 0x7F, value & 0xFF))


class PointEncoding(Enum):
    """How an array of points is stored, with the flag that selects it."""

    FLOAT = PointFlag(0)
    INTEGER = PointFlag.INTEGER
    RELATIVE = PointFlag.RELATIVE

    @classmethod
    def from_flags(cls, flags: int) -> "PointEncoding":
        if flags & PointFlag.RELATIVE:
            return cls.RELATIVE
        return cls.INTEGER if flags & PointFlag.INTEGER else cls.FLOAT

    @property
    def mask(self) -> int:
        """The flag bits this encoding determines. Relative points leave the integer bit free."""
        if self is PointEncoding.RELATIVE:
            return int(PointFlag.RELATIVE)
        return int(PointFlag.RELATIVE | PointFlag.INTEGER)


MINIMUM_POINT_SIZE = {PointEncoding.FLOAT: 8, PointEncoding.INTEGER: 4, PointEncoding.RELATIVE: 2}


@dataclass(frozen=True)
class Points:
    """Encoded points: EmfPlusPointF, EmfPlusPoint or EmfPlusPointR, 2.2.2.35 to 2.2.2.37.

    ``data`` excludes the padding that follows relative points. Build one with
    ``floats``, ``integers``, ``relative`` or, for the smallest exact
    encoding, ``compact``.
    """

    encoding: PointEncoding
    count: int
    data: bytes

    def __post_init__(self):
        freeze_fields(self)

    @classmethod
    def floats(cls, points: Iterable[tuple[float, float]]) -> "Points":
        points = tuple(points)
        return cls(PointEncoding.FLOAT, len(points), b"".join(pack("2f", *point) for point in points))

    @classmethod
    def integers(cls, points: Iterable[tuple[int, int]]) -> "Points":
        points = tuple(points)
        return cls(PointEncoding.INTEGER, len(points), b"".join(pack("2h", *point) for point in points))

    @classmethod
    def relative(cls, points: Iterable[tuple[int, int]]) -> "Points":
        """Each point as its distance from the one before, which must fit in 15 bits."""
        points = tuple(points)
        previous = ((0, 0), *points)
        return cls(
            PointEncoding.RELATIVE,
            len(points),
            b"".join(
                pack_delta(value - before)
                for point, last in zip(points, previous, strict=False)
                for value, before in zip(point, last, strict=True)
            ),
        )

    @classmethod
    def compact(cls, points: Iterable[tuple[float, float]]) -> "Points":
        points = tuple(points)
        if not all(-0x8000 <= value < 0x8000 and value == int(value) for point in points for value in point):
            return cls.floats(points)
        whole = [(int(x), int(y)) for x, y in points]
        try:
            relative = cls.relative(whole)
        except ValueError:
            return cls.integers(whole)
        return relative if len(relative.data) < 4 * len(whole) else cls.integers(whole)

    @classmethod
    def read(cls, reader: Reader, count: int, flags: int, limits: Limits) -> "Points":
        encoding = PointEncoding.from_flags(flags)
        size = MINIMUM_POINT_SIZE[encoding]
        check_count(count, reader, size, limits, "point")
        if encoding is not PointEncoding.RELATIVE:
            return cls(encoding, count, reader.take(size * count))
        end = reader.position
        for _ in range(2 * count):
            end = read_delta(reader.data, end)[1]
        return cls(encoding, count, reader.take(end - reader.position))

    @cached_property
    def coordinates(self) -> tuple[tuple[float, float], ...]:
        """Absolute (x, y) pairs as playback uses them.

        Relative coordinates add up in 16 bits, as in GDI+.
        """
        if self.encoding is PointEncoding.FLOAT:
            return tuple(struct.iter_unpack("<2f", self.data))
        if self.encoding is PointEncoding.INTEGER:
            return tuple(struct.iter_unpack("<2h", self.data))
        result = []
        x = y = position = 0
        for _ in range(self.count):
            dx, position = read_delta(self.data, position)
            dy, position = read_delta(self.data, position)
            x, y = wrap16(x + dx), wrap16(y + dy)
            result.append((x, y))
        return tuple(result)


@dataclass(frozen=True)
class PathTypes:
    """The type bytes of a path's points, one each or run-length encoded.

    A run-length byte with bit 6 clear is the type of one point. Otherwise it
    stands for a run of as many points as its low six bits say, Bezier points
    if bit 7 is set and line points if not. The specification instead
    describes pairs of bytes, which GDI+ neither reads nor writes.
    """

    count: int
    data: bytes
    run_length: bool = False

    def __post_init__(self):
        freeze_fields(self)

    @classmethod
    def plain(cls, types: Iterable[int]) -> "PathTypes":
        types = bytes(types)
        return cls(len(types), types)

    @classmethod
    def runs(cls, types: Iterable[int]) -> "PathTypes":
        types = bytes(types)
        data = bytearray()
        for kind, group in groupby(types):
            length = len(tuple(group))
            if kind & 0x40:
                raise ValueError("Run-length path types cannot hold a type with bit 6")
            if kind not in (PathPointType.LINE, PathPointType.BEZIER):
                data += bytes((kind,)) * length
                continue
            marker = 0xC0 if kind == PathPointType.BEZIER else 0x40
            data += bytes((marker | MAX_RUN,)) * (length // MAX_RUN)
            if length % MAX_RUN:
                data.append(marker | length % MAX_RUN)
        return cls(len(types), bytes(data), True)

    @classmethod
    def read(cls, reader: Reader, count: int, run_length: bool) -> "PathTypes":
        """Read the types of ``count`` points, which the caller has checked against the limits."""
        if not run_length:
            return cls(count, reader.take(count))
        end = reader.position
        found = 0
        while found < count:
            if end >= len(reader.data):
                raise FormatError("Truncated path types")
            token = reader.data[end]
            found += token & MAX_RUN if token & 0x40 else 1
            end += 1
        if found > count:
            raise FormatError("Path type run exceeds the points")
        return cls(count, reader.take(end - reader.position), True)

    @cached_property
    def values(self) -> bytes:
        """One type byte per point: a ``PathPointType`` with ``PathPointFlag`` bits."""
        if not self.run_length:
            return self.data
        return b"".join(
            bytes((PathPointType.BEZIER if token & 0x80 else PathPointType.LINE,)) * (token & MAX_RUN)
            if token & 0x40
            else bytes((token,))
            for token in self.data
        )


@dataclass(frozen=True)
class ClipRects:
    """The rectangles of a SetTSClip record, as (left, top, right, bottom).

    GDI+ reads uncompressed rectangles as four 32-bit integers, where the
    specification says 8 bytes each. Compressed ones use the integers of
    relative points: left and right count from the rectangle before, top from
    the bottom of the rectangle before, and bottom from top.
    """

    count: int
    data: bytes
    compressed: bool = False

    def __post_init__(self):
        freeze_fields(self)

    @classmethod
    def integers(cls, rects: Iterable[tuple[int, int, int, int]]) -> "ClipRects":
        rects = tuple(rects)
        return cls(len(rects), b"".join(pack("4i", *rect) for rect in rects))

    @classmethod
    def relative(cls, rects: Iterable[tuple[int, int, int, int]]) -> "ClipRects":
        rects = tuple(rects)
        data = bytearray()
        left = right = bottom = 0
        for rect in rects:
            deltas = rect[0] - left, rect[1] - bottom, rect[2] - right, rect[3] - rect[1]
            data += b"".join(map(pack_delta, deltas))
            left, _, right, bottom = rect
        return cls(len(rects), bytes(data), True)

    @classmethod
    def read(cls, reader: Reader, count: int, compressed: bool, limits: Limits) -> "ClipRects":
        check_count(count, reader, 4 if compressed else 16, limits, "rectangle")
        if not compressed:
            return cls(count, reader.take(16 * count))
        end = reader.position
        for _ in range(4 * count):
            end = read_delta(reader.data, end)[1]
        return cls(count, reader.take(end - reader.position), True)

    @cached_property
    def rectangles(self) -> tuple[tuple[int, int, int, int], ...]:
        if not self.compressed:
            return tuple(struct.iter_unpack("<4i", self.data))
        result = []
        left = right = bottom = position = 0
        for _ in range(self.count):
            deltas = []
            for _ in range(4):
                delta, position = read_delta(self.data, position)
                deltas.append(delta)
            left, top = wrap16(left + deltas[0]), wrap16(bottom + deltas[1])
            right, bottom = wrap16(right + deltas[2]), wrap16(top + deltas[3])
            result.append((left, top, right, bottom))
        return tuple(result)
