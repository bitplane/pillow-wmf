"""Metafiles as gzip data, which is what .wmz and .emz files are."""

import struct
import zlib
from dataclasses import replace
from io import BytesIO

from .binary import Limits

SIGNATURE = b"\x1f\x8b\x08"  # Of gzip, with deflate as the method. There is no other.
HEADER_SIZE = 10
TRAILER_SIZE = 8  # A checksum and the size of the content.
# What a member's header says that it has besides.
CHECKSUM, EXTRA, NAME, COMMENT = 2, 4, 8, 16
# Without a time, a file name or the system it was made on.
PLAIN_HEADER = SIGNATURE + bytes(6) + b"\xff"
# How much is read at a time: little, as the file may turn out to hold something else.
PIECE = 1 << 12


def accepts(prefix: bytes) -> bool:
    """Whether bytes start with a gzip header, whatever it is that is compressed."""
    return prefix.startswith(SIGNATURE) and prefix[3:4] < b"\x20"


def inflate(inflater, piece: bytes, size: int) -> tuple[bytes, bool]:
    """Up to ``size`` bytes, which can't be 0, that a piece of a stream adds, and whether it is damaged before them.

    Of a damaged piece, the bytes before the damage count.
    """
    before = inflater.copy()
    try:
        return inflater.decompress(piece, size), False
    except zlib.error:
        pass
    out = bytearray()
    for at in range(len(piece)):
        try:
            out += before.decompress(piece[at : at + 1], size - len(out))
        except zlib.error:
            break
        if len(out) == size:
            return bytes(out), False
    return bytes(out), True


class _Source:
    """The bytes of a stream in pieces, the end of which can be given back."""

    def __init__(self, stream):
        self._stream = stream
        self._ahead = b""
        self.position = 0

    def piece(self) -> bytes:
        """The next bytes, as many as are at hand; none at the end."""
        piece = self._ahead or self._stream.read(PIECE)
        self._ahead = b""
        self.position += len(piece)
        return piece

    def give_back(self, rest: bytes) -> None:
        self._ahead = rest
        self.position -= len(rest)

    def take(self, size: int) -> bytes:
        """This many bytes, or fewer at the end."""
        out = b""
        while piece := self.piece():
            out += piece
            if len(out) >= size:
                self.give_back(out[size:])
                break
        return out[:size]

    def skip_text(self) -> None:
        """Go past the next zero."""
        while piece := self.piece():
            end = piece.find(0)
            if end >= 0:
                self.give_back(piece[end + 1 :])
                return

    def skip_zeros(self) -> None:
        while piece := self.piece():
            if rest := piece.lstrip(b"\0"):
                self.give_back(rest)
                return


def _skip_header(source: _Source) -> bool:
    """Go past the header of a member, if one begins here."""
    header = source.take(HEADER_SIZE)
    if len(header) < HEADER_SIZE or not accepts(header):
        return False
    flags = header[3]
    if flags & EXTRA:
        source.take(int.from_bytes(source.take(2), "little"))
    for text in NAME, COMMENT:
        if flags & text:
            source.skip_text()
    if flags & CHECKSUM:
        source.take(2)
    return True


def _unpack(stream, size: int) -> tuple[bytes, int]:
    """Up to ``size`` bytes of what gzip data holds, and how many bytes that was stored in.

    Members follow one another, with or without zeros between them, up to the
    end or to something else. Checksums are not compared, and data that is cut
    off or damaged ends there: as in a file that isn't compressed, it is for
    the records to show whether enough is left for a picture.
    """
    source = _Source(stream)
    out, stored = [], 0
    while size and _skip_header(source):
        inflater = zlib.decompressobj(-zlib.MAX_WBITS)
        damaged = False
        while size and not damaged and not inflater.eof and (piece := source.piece()):
            content, damaged = inflate(inflater, piece, size)
            out.append(content)
            size -= len(content)
        if not inflater.eof:
            stored = source.position
            break
        source.give_back(inflater.unused_data)
        source.take(TRAILER_SIZE)
        stored = source.position
        source.skip_zeros()
    return b"".join(out), stored


def read(stream, size: int) -> tuple[bytes, int | None]:
    """Up to ``size`` bytes of a metafile from the start of a stream, and how many they are stored in if compressed."""
    stream.seek(0)
    prefix = stream.read(HEADER_SIZE)
    stream.seek(0)
    return _unpack(stream, size) if accepts(prefix) else (stream.read(size), None)


def read_file(stream, limits: Limits) -> tuple[bytes, Limits]:
    """A metafile from the start of a stream, and the limits to read and draw it with.

    If it is longer than they allow, that is a byte more, for reading to refuse.
    """
    data, stored = read(stream, limits.max_bytes + 1)
    return data, limits if stored is None else replace(limits, stored_bytes=stored)


def unpacked(data: bytes, limits: Limits) -> tuple[bytes, Limits]:
    """The same for the bytes of a file, which are returned as they are if they aren't compressed."""
    if isinstance(data, bytes) and accepts(data):
        return read_file(BytesIO(data), limits)
    return data, limits


def packed(data: bytes) -> bytes:
    """Compress a file, the same one always to the same bytes."""
    trailer = struct.pack("<II", zlib.crc32(data), len(data) & 0xFFFFFFFF)
    return PLAIN_HEADER + zlib.compress(data, wbits=-zlib.MAX_WBITS) + trailer
