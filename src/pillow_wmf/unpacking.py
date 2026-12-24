"""Reading a packed file as if it were what it holds."""

import os

from . import compress_exe, compressed
from .binary import Limits, check_size

PREFIX = 16  # The bytes that tell a packed file.
PACKERS = compressed, compress_exe


def accepts(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file are those of a packed one, whatever is in it."""
    return any(packer.accepts(prefix) for packer in PACKERS)


class Unpacked:
    """A stream of what is in a packed file, which is unpacked as far as it is read.

    Raises ``ResourceLimitError`` on reading past the size that the limits allow, if there is anything.
    """

    def __init__(self, source: compressed.Source, packer, limits: Limits):
        self._source = source
        self._pieces = packer.unpack(source)
        self._content = bytearray()
        self._at = 0
        self.limits = limits
        self.gzip = packer is compressed

    @property
    def stored(self) -> int:
        """How many bytes of the packed file have been read, without what comes after its content."""
        return self._source.stored

    def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
        if whence != os.SEEK_SET:
            raise ValueError("Only a position from the start can be sought")
        self._at = offset
        return offset

    def read(self, size: int) -> bytes:
        end = self._at + size
        while len(self._content) < min(end, self.limits.max_bytes + 1):
            piece = next(self._pieces, None)
            if piece is None:
                break
            self._content += piece
        if end > self.limits.max_bytes:
            check_size(self._content, self.limits)
        data = bytes(memoryview(self._content)[self._at : end])
        self._at += len(data)
        return data


def unpacked(stream, limits: Limits):
    """The stream itself, or if it is packed, one of what it holds."""
    stream.seek(0)
    prefix = b""
    while len(prefix) < PREFIX and (more := stream.read(PREFIX - len(prefix))):
        prefix += more
    stream.seek(0)
    for packer in PACKERS:
        if packer.accepts(prefix):
            return Unpacked(compressed.Source(stream), packer, limits)
    return stream
