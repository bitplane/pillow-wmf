"""The streams of a compound file, MS-CFB, which is what documents of Office 97 and OLE 2 objects are.

One that is cut off or damaged gives what can still be read of it.
"""

import struct
from collections.abc import Iterator

SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_HEADER = struct.Struct("<8s16x3H2H6x3I2I4I")
_HEADER_SIZE = 512
_FAT_IN_HEADER = 109
_LARGEST_SECTOR = 0xFFFFFFFA
_ENTRY = struct.Struct("<64sHBx3I36xIQ")
_ENTRY_SIZE = 128
_STORAGE, _STREAM, _ROOT = 1, 2, 5


class CompoundFile:
    def __init__(self, data: bytes, start: int = 0):
        self._data = memoryview(data)[start:]
        header = bytes(self._data[:_HEADER_SIZE]).ljust(_HEADER_SIZE, b"\0")
        _, _, self._version, _, shift, mini_shift, _, _, directory, _, self._cutoff, mini_fat, _, more, _ = (
            _HEADER.unpack_from(header)
        )
        self._sector, self._mini_sector = 1 << min(shift, 20), 1 << min(mini_shift, 20)
        self._fat = self._table(self._fat_sectors(header, more))
        self._mini_fat = self._table(self._chain(self._fat, mini_fat))
        self._entries = list(_ENTRY.iter_unpack(self._whole_entries(directory)))
        self._mini = b""
        if self._entries and self._entries[0][2] == _ROOT:
            self._mini = self._stream(self._entries[0][6], self._entries[0][7])

    @property
    def size(self) -> int:
        """How many bytes it takes: up to the last sector in use."""
        used = max((place for place, following in enumerate(self._fat) if following != 0xFFFFFFFF), default=-1)
        return min(len(self._data), (used + 2) * self._sector)

    def streams(self) -> Iterator[tuple[str, bytes]]:
        """Each with the names of the storages that it is in."""
        names = self._names()
        for index, (_, _, kind, _, _, _, first, size) in enumerate(self._entries):
            if kind != _STREAM:
                continue
            # The upper half may be anything in files of small sectors.
            size = size & 0xFFFFFFFF if self._version == 3 else size
            if size < self._cutoff:
                data = self._joined(self._mini, 0, self._mini_sector, self._chain(self._mini_fat, first), size)
            else:
                data = self._stream(first, size)
            yield names.get(index) or self._name(index), data

    def _name(self, index):
        name, length, *_ = self._entries[index]
        return name[: max(0, min(length, 64) - 2)].decode("utf-16le", "replace")

    def _names(self):
        names, seen, waiting = {}, set(), [(0, "", True)]
        while waiting:
            index, path, root = waiting.pop()
            if index in seen or index >= len(self._entries):
                continue
            seen.add(index)
            _, _, _, left, right, child, _, _ = self._entries[index]
            names[index] = path if root else path + self._name(index)
            waiting += [(child, "" if root else names[index] + "/", False)]
            if not root:
                waiting += [(left, path, False), (right, path, False)]
        return names

    def _whole_entries(self, directory):
        data = b"".join(self._sectors(self._chain(self._fat, directory)))
        return data[: len(data) // _ENTRY_SIZE * _ENTRY_SIZE]

    def _fat_sectors(self, header, more):
        listed = list(struct.unpack_from(f"<{_FAT_IN_HEADER}I", header, 76))
        seen = set()
        while more < _LARGEST_SECTOR and more not in seen:
            seen.add(more)
            (sector,) = self._sectors([more])
            if len(sector) < max(4, self._sector):
                break
            words = struct.unpack(f"<{len(sector) // 4}I", sector[: len(sector) // 4 * 4])
            listed += words[:-1]
            more = words[-1]
        return [number for number in listed if number < _LARGEST_SECTOR]

    def _table(self, sectors):
        data = b"".join(self._sectors(sectors))
        return struct.unpack(f"<{len(data) // 4}I", data[: len(data) // 4 * 4])

    @staticmethod
    def _chain(table, first):
        """The numbers of the sectors from the first one on, up to one that is taken twice or that isn't there."""
        seen = set()
        while first < len(table) and first not in seen:
            seen.add(first)
            yield first
            first = table[first]

    def _sectors(self, numbers):
        for number in numbers:
            yield bytes(self._data[(number + 1) * self._sector : (number + 2) * self._sector])

    def _stream(self, first, size):
        return self._joined(self._data, 1, self._sector, self._chain(self._fat, first), size)

    @staticmethod
    def _joined(data, before, sector, numbers, size):
        parts, left = [], size
        for number in numbers:
            if left <= 0:
                break
            parts.append(data[(number + before) * sector : (number + before) * sector + min(sector, left)])
            left -= sector
        return b"".join(parts)
