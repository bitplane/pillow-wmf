"""Bounded little-endian IO and errors shared by graphics codecs."""

import struct
from typing import Any

from .limits import Limits as Limits


class FormatError(ValueError):
    """The input cannot be interpreted safely as a graphics structure."""


class DamagedEndError(FormatError):
    """The records end without an EOF; what is left of them, if anything, starts at ``offset``."""

    def __init__(self, message: str, offset: int):
        super().__init__(message)
        self.offset = offset


def invalid_size(offset: int, size: int, left: int, *, cut: bool = False) -> str:
    """What is wrong with a record of ``size`` bytes at ``offset``, where ``left`` are still to come."""
    return f"Invalid record size at byte {offset}" + (": the file is truncated" if cut or size > left else "")


class ResourceLimitError(FormatError):
    """A configured safety limit was exceeded; never a recoverable omission."""


def check_size(data: bytes, limits: Limits) -> None:
    """Refuse a file of more bytes than the caller allows, before anything of it is read."""
    if len(data) > limits.max_bytes:
        raise ResourceLimitError(
            f"File byte limit exceeded: it has more than {limits.max_bytes}, which Limits(max_bytes=...) can raise"
        )


class Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.position: int = 0

    @property
    def remaining(self) -> int:
        return len(self.data) - self.position

    def take(self, size: int) -> bytes:
        if size < 0 or size > self.remaining:
            raise FormatError(f"Truncated structure at byte {self.position}: need {size}, have {self.remaining}")
        start = self.position
        self.position += size
        return self.data[start : self.position]

    def unpack(self, fmt: str) -> tuple[Any, ...]:
        return struct.unpack("<" + fmt, self.take(struct.calcsize("<" + fmt)))

    def rest(self) -> bytes:
        return self.take(self.remaining)


class FieldError(ValueError):
    """A number doesn't fit the field that a file has for it."""


def pack(fmt: str, *values: Any) -> bytes:
    try:
        return struct.pack("<" + fmt, *values)
    except (struct.error, OverflowError) as error:
        raise FieldError(f"Invalid {fmt} field values: {values!r}") from error
