"""The streams of a compound file, MS-CFB, which is what documents of Office 97 and OLE 2 objects are.

One that is cut off or damaged gives what can still be read of it.
"""

import struct
import sys
from array import array
from collections.abc import Callable, Iterator

SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_HEADER = struct.Struct("<8s16x3H2H6x3I2I4I")
_HEADER_SIZE = 512
_FAT_IN_HEADER = 109
_LARGEST_SECTOR = 0xFFFFFFFA
_ENTRY = struct.Struct("<64sHBx3I36xIQ")
_ENTRY_SIZE = 128
_STREAM, _ROOT = 2, 5
# The format has sectors of 512 or 4096 bytes, and small ones of 64.
_LEAST_SHIFT, _LEAST_MINI_SHIFT = 9, 6


class CompoundFile:
    """Tells ``take`` how much it unpacks before the first stream, and for the paths: a small file can name much.

    The streams are for the caller to count.
    """

    def __init__(self, data: bytes, start: int = 0, take: Callable[[int], object] = lambda size: None):
        self._data, self._take = memoryview(data)[start:], take
        header = bytes(self._data[:_HEADER_SIZE]).ljust(_HEADER_SIZE, b"\0")
        _, _, self._version, _, shift, mini_shift, _, _, directory, _, self._cutoff, mini_fat, _, more, _ = (
            _HEADER.unpack_from(header)
        )
        self._sector = 1 << min(max(shift, _LEAST_SHIFT), 20)
        self._mini_sector = 1 << min(max(mini_shift, _LEAST_MINI_SHIFT), 20)
        self._fat = self._table(self._fat_sectors(header, more), len(self._data) // self._sector)
        self._directory = self._taken(self._joined_sectors(self._chain(self._fat, directory)))
        self._count = len(self._directory) // _ENTRY_SIZE
        self._mini = b""
        if self._count and self._entry(0)[2] == _ROOT:
            self._mini = self._taken(self._stream(*self._entry(0)[6:]))
        self._mini_fat = self._table(self._chain(self._fat, mini_fat), -(-len(self._mini) // self._mini_sector))

    @property
    def size(self) -> int:
        """How many bytes it takes: up to the last sector in use."""
        used = max((place for place, following in enumerate(self._fat) if following != 0xFFFFFFFF), default=-1)
        return min(len(self._data), (used + 2) * self._sector)

    def streams(self) -> Iterator[tuple[str, bytes]]:
        """Each with the names of the storages that it is in."""
        parents = self._parents()
        for index in range(self._count):
            _, _, kind, _, _, _, first, size = self._entry(index)
            if kind != _STREAM:
                continue
            # The upper half may be anything in files of small sectors.
            size = size & 0xFFFFFFFF if self._version == 3 else size
            if size < self._cutoff:
                data = self._joined(self._mini, 0, self._mini_sector, self._chain(self._mini_fat, first), size)
            else:
                data = self._stream(first, size)
            yield self._path(parents, index), data

    def _taken(self, data):
        self._take(len(data))
        return data

    def _entry(self, index):
        return _ENTRY.unpack_from(self._directory, index * _ENTRY_SIZE)

    def _name(self, index):
        name, length, *_ = self._entry(index)
        return name[: max(0, min(length, 64) - 2)].decode("utf-16le", "replace")

    def _parents(self):
        """The storage that each entry is in, or the entry itself if it is in none."""
        parents, waiting = array("q", range(self._count)), []
        seen = bytearray(self._count)
        if self._count:
            seen[0] = 1
            waiting.append((self._entry(0)[5], 0))
        while waiting:
            index, parent = waiting.pop()
            if index >= self._count or seen[index]:
                continue
            seen[index] = 1
            parents[index] = parent or index
            _, _, _, left, right, child, _, _ = self._entry(index)
            waiting += [(child, index), (left, parent), (right, parent)]
        return parents

    def _path(self, parents, index):
        names = [self._name(index)]
        while parents[index] != index:
            index = parents[index]
            names.append(self._name(index))
            self._take(_ENTRY_SIZE)
        return "/".join(reversed(names))

    def _fat_sectors(self, header, more):
        yield from struct.unpack_from(f"<{_FAT_IN_HEADER}I", header, 76)
        seen = set()
        while more < _LARGEST_SECTOR and more not in seen:
            seen.add(more)
            sector = self._data[(more + 1) * self._sector : (more + 2) * self._sector]
            if len(sector) < max(4, self._sector):
                break
            *listed, more = struct.unpack(f"<{len(sector) // 4}I", sector[: len(sector) // 4 * 4])
            yield from listed

    def _table(self, sectors, most):
        """The numbers in some sectors, of which no more count than there are sectors for them to tell about."""
        there = (number for number in sectors if number < len(self._data) // self._sector)
        data = self._taken(self._joined_sectors(there, 4 * most))
        table = array("I", data[: len(data) // 4 * 4])
        if sys.byteorder == "big":
            table.byteswap()
        return table

    @staticmethod
    def _chain(table, first):
        """The numbers of the sectors from the first one on, up to one that is taken twice or that isn't there."""
        seen = set()
        while first < len(table) and first not in seen:
            seen.add(first)
            yield first
            first = table[first]

    def _joined_sectors(self, numbers, most=sys.maxsize):
        return self._joined(self._data, 1, self._sector, numbers, most)

    def _stream(self, first, size):
        return self._joined_sectors(self._chain(self._fat, first), size)

    @staticmethod
    def _joined(data, before, sector, numbers, size):
        parts, left = [], size
        for number in numbers:
            if left <= 0:
                break
            parts.append(data[(number + before) * sector : (number + before) * sector + min(sector, left)])
            left -= sector
        return b"".join(parts)
