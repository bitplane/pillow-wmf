"""The streams in a drawing of Visio 5 to 2010, which pointers in others lead to.

The format isn't published. What is known of it is from Apache POI and libvisio,
https://poi.apache.org/components/diagram/.
"""

import struct
from collections.abc import Iterator
from io import BytesIO

from .binary import ResourceLimitError
from .compress_exe import SZ_START, WINDOW, lzss
from .compressed import Source

SIGNATURE = b"Visio (TM) Drawing\r\n"
_VERSION, _FIRST = 26, 36  # Where the version is, and the pointer to the stream of all pointers.
# The type, an address, the offset, the length and the format: from Visio 2000 on, and before, where the format is second.
_POINTER, _OLD_POINTER = struct.Struct("<IIIIH"), struct.Struct("<HHIII")
_COMPRESSED = 2
# The type and the number of a chunk, and one more, before its length, and how much of its header is left from there.
_CHUNK, _OLD_CHUNK = struct.Struct("<III"), struct.Struct("<HHI")
_CHUNK_REST = {False: 7, True: 4}
_OBJECT = 0x1F
_TRAILER = 0x14
# Where a stream of an old drawing has the number of its pointers, by its type.
_OLD_COUNTS = {0x1D: 30, 0x4E: 30, 0x1E: 54, _TRAILER: 130}


def streams(data: bytes, most: int) -> Iterator[bytes]:
    """All that can be read of a drawing. Raises ``ResourceLimitError`` if one takes more than so many bytes."""
    old = data[_VERSION : _VERSION + 2] < b"\6"
    waiting, seen = [[_pointer(data, _FIRST, old)]], set()
    while waiting:
        whole, size = [], 0
        for pointer in waiting.pop():
            kind, offset, length, format = pointer or (0, 0, 0, 0)
            if not offset or not length or (offset, length) in seen:
                continue
            seen.add((offset, length))
            content = data[offset : offset + length]
            if format & _COMPRESSED:
                content = _unpacked(content, most)[4:]  # After what is said to be its header.
            whole.append(content)
            size += len(content)
            if size > most:
                raise ResourceLimitError(f"A stream of a drawing takes more than {most} bytes")
            if kind == _TRAILER or format in range(0x1D, 0x1F) or format in range(0x50, 0x60):
                waiting += reversed(_groups(_pointers(content, kind, old)))
        if whole:
            yield _joined(b"".join(whole), old)


def _groups(pointers):
    """Each pointer alone, but those to the pieces of an object together."""
    groups, pieces = [], False
    for pointer in pointers:
        piece = pointer is not None and pointer[0] == _OBJECT
        if piece and pieces:
            groups[-1].append(pointer)
        else:
            groups.append([pointer])
        pieces = piece
    return groups


def _joined(content, old):
    """What a stream has, without the headers between the pieces of an object, which are numbered from 0."""
    layout = _OLD_CHUNK if old else _CHUNK
    parts, done, at = [], 0, -1
    while (at := content.find(layout.pack(_OBJECT, 0, 0)[:8], at + 1)) >= 0:
        number = 0
        while at + layout.size + 4 <= len(content) and layout.unpack_from(content, at)[:2] == (_OBJECT, number):
            if number:
                parts.append(content[done:at])
                done = at + layout.size + _CHUNK_REST[old]
            size = int.from_bytes(content[at + layout.size : at + layout.size + 4], "little")
            at += layout.size + _CHUNK_REST[old] + size
            number += 1
    return b"".join((*parts, content[done:]))


def _pointer(data, at, old):
    layout = _OLD_POINTER if old else _POINTER
    if at + layout.size > len(data):
        return None
    if old:
        kind, format, _, offset, length = layout.unpack_from(data, at)
    else:
        kind, _, offset, length, format = layout.unpack_from(data, at)
    return kind, offset, length, format


def _pointers(content, kind, old):
    if old:
        at = _OLD_COUNTS.get(kind, 10)
        count, at = int.from_bytes(content[at : at + 2], "little"), at + 2
    else:
        at = int.from_bytes(content[:4], "little")
        count, at = int.from_bytes(content[at : at + 4], "little"), at + 8
    size = (_OLD_POINTER if old else _POINTER).size
    for index in range(min(count, max(0, len(content) - at) // size)):
        yield _pointer(content, at + index * size, old)


def _unpacked(content, most):
    out = bytearray()
    for piece in lzss(Source(BytesIO(content)), SZ_START, bytes(WINDOW)):
        out += piece
        if len(out) > most:
            break
    return bytes(out)
