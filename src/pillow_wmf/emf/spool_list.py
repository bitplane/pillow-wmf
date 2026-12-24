"""Print spool files, .spl, of Windows 95 and 98: a list of records that names an EMF file for each page.

The bytes are as somebody who had worked them out wrote in 1998, in the
newsgroup microsoft.public.win32.programmer.kernel ("Where do EMF format spool
files go in NT 4?"), and have not been compared with a real file. Microsoft's
Windows 95 DDK says that the file has the full path of an EMF for each page,
which are printed in the order of its records. What the first 8 bytes are is
not known, nor is how the paths are encoded.

The paths are those of the computer that printed, and whoever made the file
chose them. So only the name at the end of one counts, and only for a file
right beside the spool file.
"""

import os
import re
import stat
import struct
from functools import cached_property

from ..binary import FormatError, Limits
from ..embedded_fonts import NO_FONTS, CarriedFonts
from ..placement import Placement
from . import loader

HEADER_SIZE = 8
# What the record is, a byte that is said to be always 2, and the size of the whole record.
RECORD = struct.Struct("<3sBI")
DEVMODE, START_DOCUMENT, START_PAGE, METAFILE, END_PAGE, END = b"\5\0\0", b"STD", b"STP", b"FTM", b"ENP", b"END"
KINDS = frozenset((DEVMODE, START_DOCUMENT, START_PAGE, METAFILE, END_PAGE, END))
# The number of a page has 16 bits, and a page takes four records or so.
MOST_RECORDS = 8 << 16
LONGEST_PATH = 1024  # Windows allows 260 characters.


def accepts(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file may be those of a list. Only its first record shows that."""
    if len(prefix) < HEADER_SIZE + RECORD.size:
        return False
    kind, _, size = RECORD.unpack_from(prefix, HEADER_SIZE)
    return kind in KINDS and size >= RECORD.size


class SpoolList:
    """The pages that a list names, with the interface of ``SpoolFile``. A page is only looked for as it is read."""

    ended = True  # All of the pages are known.
    stream = None  # They are in other files.

    def __init__(self, paths: list[bytes], directory: str | None):
        self._paths = paths
        self._directory = directory

    @classmethod
    def opened(cls, stream, file=None) -> "SpoolList | None":
        """The pages of a stream, or None if it is no list with a page. That takes records up to the end of the file.

        ``file`` is what the stream comes out of if it is packed.
        """
        stream.seek(0)
        start = stream.read(loader.HEADER_BYTES)
        # An EMF has the left edge of its bounds where the kind of the first record would be.
        if not accepts(start) or loader.accepts(start):
            return None
        paths, at = [], HEADER_SIZE
        for _ in range(MOST_RECORDS):
            stream.seek(at)
            record = stream.read(RECORD.size)
            if len(record) < RECORD.size:
                return None
            kind, _, size = RECORD.unpack(record)
            if size < RECORD.size:
                return None
            if kind == METAFILE:
                paths.append(stream.read(min(size - RECORD.size, LONGEST_PATH)))
            at += size
            if kind == END:
                stream.seek(at - 1)
                ends = len(stream.read(2)) == 1
                return cls(paths, _directory(stream if file is None else file)) if paths and ends else None
        return None

    def has(self, page: int) -> bool:
        return 0 <= page < len(self._paths)

    def __len__(self) -> int:
        return len(self._paths)

    def warning(self, page: int) -> str | None:
        return None

    def fonts(self, page: int, limits: Limits) -> CarriedFonts:
        return NO_FONTS

    def read(self, page: int, size: int) -> bytes:
        """Up to ``size`` bytes of the EMF of a page. Raises ``FormatError`` if its file is not there."""
        if not self.has(page):
            raise EOFError("attempt to seek outside sequence")
        name = _name(self._paths[page])
        if self._directory is None:
            raise FormatError(f"The page is in another file, {name!r}, which only a file on disk has beside it")
        found = self._names_beside.get(name.lower())
        if not found:
            raise FormatError(f"The page is in another file, {name!r}, which is not beside this one")
        data = _start_of(os.path.join(self._directory, name if name in found else min(found)), size)
        if not loader.accepts(data[: loader.HEADER_BYTES]):
            raise FormatError(f"The file of the page, {name!r}, is no EMF")
        return data

    def placement(self, page: int) -> Placement:
        """The frame of a page. Raises ``FormatError`` without a file with a whole header."""
        return loader.placement(self.read(page, loader.HEADER_BYTES))

    @cached_property
    def _names_beside(self) -> dict[str, list[str]]:
        """The names in the directory by what they are in lower case, as Windows doesn't tell them apart."""
        names: dict[str, list[str]] = {}
        for name in os.listdir(self._directory):
            names.setdefault(name.lower(), []).append(name)
        return names


def _directory(stream) -> str | None:
    """Where a stream is a file. Its name alone doesn't tell: one in an archive or an upload may have any."""
    try:
        name = os.fsdecode(stream.name)
        if os.path.samestat(os.fstat(stream.fileno()), os.stat(name)):
            return os.path.dirname(os.path.abspath(name))
    except (AttributeError, TypeError, ValueError, OSError):
        pass
    return None


def _name(path: bytes) -> str:
    """The last part of a path of Windows."""
    text = path.split(b"\0", 1)[0].decode("cp1252", "replace")
    name = re.split(r"[\\/:]", text)[-1]
    if name in ("", ".", ".."):
        raise FormatError("The page is in another file, for which there is no name")
    return name


def _start_of(path: str, size: int) -> bytes:
    """Up to ``size`` bytes of a plain file. Links could lead elsewhere, and a pipe or a device never answer."""
    flags = sum(getattr(os, name, 0) for name in ("O_BINARY", "O_NOFOLLOW", "O_NONBLOCK", "O_NOCTTY"))
    if stat.S_ISREG(os.lstat(path).st_mode):
        with open(os.open(path, os.O_RDONLY | flags), "rb") as file:
            status = os.fstat(file.fileno())
            if stat.S_ISREG(status.st_mode):
                return file.read(min(size, status.st_size))
    raise FormatError(f"The file of the page, {os.path.basename(path)!r}, is a link or no plain file")
