"""Metafiles that still have around them what the clipboard, a document, a printer's queue or gzip puts there.

``Image.open``, ``render``, ``play`` and ``Metafile.from_bytes`` read files through
this module, and get the metafile inside. Most of the wrappers have no signature,
so one counts only if its values are possible and a complete metafile header
is where it says. How much is read has a limit whatever sizes a wrapper gives.
A file in which no metafile is found stays as it is, for the reader of its
format to refuse.
"""

import os
import struct
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from io import BytesIO, UnsupportedOperation
from typing import NamedTuple

from . import compressed
from .binary import FormatError, Limits
from .constants import MM_ANISOTROPIC, MM_TEXT
from .embedded_fonts import NO_FONTS, CarriedFonts
from .emf import loader as emf_loader
from .emf import spool, spool_list
from .wmf import loader as wmf_loader
from .wmf.page import MetafilePict

CF_METAFILEPICT, CF_ENHMETAFILE = 3, 14
CF_DSPMETAFILEPICT, CF_DSPENHMETAFILE = 0x83, 0x8E
# In the order of preference: an EMF says more than the WMF that Windows has made from it.
ENHANCED_FORMATS = (CF_ENHMETAFILE, CF_DSPENHMETAFILE)
CLIPBOARD_FORMATS = (*ENHANCED_FORMATS, CF_METAFILEPICT, CF_DSPMETAFILEPICT)

# METAFILEPICT in 16 and in 32 bits: the mapping mode, the width, the height and a handle, which means nothing here.
METAFILE_PICTS = (struct.Struct("<3hH"), struct.Struct("<3iI"))
MODES = range(MM_TEXT, MM_ANISOTROPIC + 1)

# The start of an entry in the directory of a clipboard file, which is the format, the size and the offset of its
# data, and the size of the whole entry with the name: of Windows 3, of Windows NT and of its ClipBook.
CLIPBOARD_FILES = {
    0xC350: (struct.Struct("<HII"), 89),
    0xC351: (struct.Struct("<III"), 172),
    0xC352: (struct.Struct("<III"), 172),
}

LENGTH = struct.Struct("<I")
OLE1_LINK, OLE1_EMBEDDING, OLE1_PRESENTATION = 1, 2, 5
OLE1_CLASS = b"METAFILEPICT\0"
# Say that the number of a standard clipboard format follows, rather than the name of another one.
OLE2_MARKERS = (0xFFFFFFFF, 0xFFFFFFFE)
OLE2_NAMES = range(1, 0x202)  # The lengths that such a name may have.
# A format with a name, which programs choose as they like, so only the data tells what it is.
NAMED = None

HEADER_BYTES = wmf_loader.PLACEABLE_SIZE + emf_loader.HEADER_BYTES


@dataclass(frozen=True)
class _Found:
    """Where the metafile is in a file, and what its wrapper says about its picture."""

    offset: int = 0
    size: int = sys.maxsize
    pict: MetafilePict | None = None


class _Source:
    def __init__(self, stream):
        self._stream = stream

    def at(self, offset: int, size: int) -> bytes:
        """The bytes at an offset, fewer or none if the file ends before."""
        if size <= 0 or offset > sys.maxsize:
            return b""
        self._stream.seek(offset)
        return self._stream.read(size)

    def fields(self, layout: struct.Struct, offset: int) -> tuple | None:
        data = self.at(offset, layout.size)
        return layout.unpack(data) if len(data) == layout.size else None


def _may_be_text(length: int, start: bytes) -> bool:
    """Whether an ANSI text of OLE, the length of which counts the zero at its end, may start with these bytes."""
    return start[:length].find(b"\0") == (length - 1 if length <= len(start) else -1)


def accepts(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file may be those of a wrapper; only ``read`` finds out what is inside."""
    if compressed.accepts(prefix) or prefix.startswith(wmf_loader.PLACEABLE_KEY):
        return True
    if spool.accepts(prefix) or spool_list.accepts(prefix):
        return True
    if len(prefix) < 16:
        return False
    first, second, third = struct.unpack_from("<III", prefix)
    return (
        first & 0xFFFF in CLIPBOARD_FILES
        or first in MODES
        or (first & 0xFFFF in MODES and wmf_loader.accepts(prefix[8:]))
        or second == OLE1_PRESENTATION
        or (second in (OLE1_LINK, OLE1_EMBEDDING) and _may_be_text(third, prefix[12:]))
        or (first in OLE2_MARKERS and second in (CF_METAFILEPICT, CF_ENHMETAFILE))
        or (first in OLE2_NAMES and _may_be_text(first, prefix[4:]))
    )


def _complete(loader, header: bytes) -> bool:
    """Whether bytes start with all of a valid header of the format of ``loader``."""
    if not loader.accepts(header):
        return False
    try:
        loader.placement(header)
    except FormatError:
        return False
    return True


def _wmf(source: _Source, offset: int, size: int, pict: MetafilePict | None = None) -> _Found | None:
    header = source.at(offset, min(size, wmf_loader.HEADER_BYTES))
    if not _complete(wmf_loader, header):
        return None
    # Usable placeable bounds say what the clipboard would, and how the picture lies in them.
    return _Found(offset, size, None if wmf_loader.placement(header) else pict)


def _emf(source: _Source, offset: int, size: int) -> _Found | None:
    """An EMF, also one with the placeable header of a WMF, which has no meaning for it."""
    header = source.at(offset, min(size, HEADER_BYTES))
    if _complete(emf_loader, header):
        return _Found(offset, size)
    skipped = wmf_loader.PLACEABLE_SIZE
    if header.startswith(wmf_loader.PLACEABLE_KEY) and _complete(emf_loader, header[skipped:]):
        return _Found(offset + skipped, size - skipped)
    return None


def _wmf_with_pict(source: _Source, offset: int, size: int) -> _Found | None:
    """A WMF, with or without METAFILEPICT before it."""
    if found := _wmf(source, offset, size):
        return found
    for layout in METAFILE_PICTS:
        mode, width, height, _ = source.fields(layout, offset) or (0, 0, 0, 0)
        if mode in MODES:
            pict = MetafilePict(mode, width, height)
            if found := _wmf(source, offset + layout.size, size - layout.size, pict):
                return found
    return None


def _in_clipboard_file(source: _Source) -> _Found | None:
    kind, count = source.fields(struct.Struct("<HH"), 0) or (0, 0)
    if kind not in CLIPBOARD_FILES:
        return None
    layout, step = CLIPBOARD_FILES[kind]
    entries = []
    for index in range(count):
        entry = source.fields(layout, 4 + index * step)
        if entry is None:
            break
        if entry[0] in CLIPBOARD_FORMATS:
            entries.append(entry)
    for format, size, offset in sorted(entries, key=lambda entry: CLIPBOARD_FORMATS.index(entry[0])):
        find = _emf if format in ENHANCED_FORMATS else _wmf_with_pict
        if found := find(source, offset, size):
            return found
    return None


def _presented(source: _Source, format: int | None, offset: int, size: int, extent=(0, 0)) -> _Found | None:
    """The data of an OLE presentation of a clipboard format. Its extent is in 0.01 mm, and upside down in OLE 1."""
    pict = MetafilePict(MM_ANISOTROPIC, *map(abs, extent))
    if format == CF_ENHMETAFILE:
        return _emf(source, offset, size)
    if format == CF_METAFILEPICT:
        return _wmf(source, offset, size, pict)
    if format is NAMED:
        return _emf(source, offset, size) or _wmf(source, offset, size, pict) or _wmf_with_pict(source, offset, size)
    return None


def _in_ole1(source: _Source) -> _Found | None:
    """A linked or embedded object, MS-OLEDS 2.2.4 to 2.2.6, or its presentation alone."""
    _, kind = source.fields(struct.Struct("<II"), 0) or (0, 0)
    if kind == OLE1_PRESENTATION:
        return _in_ole1_presentation(source, 0)
    if kind not in (OLE1_LINK, OLE1_EMBEDDING):
        return None
    offset = 8
    # The names of the class, the topic and the item, then that on the network or the data of the document.
    for _ in range(4):
        (length,) = source.fields(LENGTH, offset) or (0,)
        offset += LENGTH.size + length
    # A link also has a reserved field and says when to update it.
    return _in_ole1_presentation(source, offset + 8 if kind == OLE1_LINK else offset)


def _in_ole1_presentation(source: _Source, offset: int) -> _Found | None:
    """MS-OLEDS 2.2.2.1, 2.2.3.2 and 2.2.3.3."""
    _, kind, length = source.fields(struct.Struct("<III"), offset) or (0, 0, 0)
    if kind != OLE1_PRESENTATION:
        return None
    name, offset = offset + 12, offset + 12 + length
    if length == len(OLE1_CLASS) and source.at(name, length) == OLE1_CLASS:
        width, height, size = source.fields(struct.Struct("<iiI"), offset) or (0, 0, 0)
        # The size counts METAFILEPICT, the values of which are to be ignored.
        return _presented(source, CF_METAFILEPICT, offset + 20, size - 8, (width, height))
    format, size = source.fields(struct.Struct("<II"), offset) or (0, 0)
    if format:
        return _presented(source, format, offset + 8, size)
    # That was the size of the name of the format instead or, as that may be left out, the length which the name
    # starts with. The two end at the same place, unless the length is that of a Unicode name, in characters.
    named = size
    for start in (offset + 8 + named, offset + 8 + 2 * named):
        (size,) = source.fields(LENGTH, start) or (0,)
        if found := _presented(source, NAMED, start + LENGTH.size, size):
            return found
    return None


def _in_ole2(source: _Source) -> _Found | None:
    """A presentation stream, MS-OLEDS 2.3.4."""
    marker, format = source.fields(struct.Struct("<II"), 0) or (0, 0)
    offset = 8
    if marker in OLE2_NAMES and _may_be_text(marker, source.at(4, marker)):
        format, offset = NAMED, 4 + marker
    elif marker not in OLE2_MARKERS:
        return None
    (device,) = source.fields(LENGTH, offset) or (0,)
    if device < 4:
        return None
    # The size is 4 without a device, so it counts itself, but with one it is said to be that of the device alone.
    for start in (offset + device, offset + 4 + device):
        *_, width, height, size = source.fields(struct.Struct("<4I2iI"), start) or (0, 0, 0)
        if found := _presented(source, format, start + 28, size, (width, height)):
            return found
    return None


def _find(stream) -> _Found:
    source = _Source(stream)
    whole = 0, sys.maxsize
    return (
        _emf(source, *whole)
        or _wmf_with_pict(source, *whole)
        or _in_clipboard_file(source)
        or _in_ole1(source)
        or _in_ole2(source)
        or _Found()
    )


def read(stream, size: int) -> tuple[bytes, int | None, MetafilePict | None]:
    """Up to ``size`` bytes of a metafile that a stream has at its start or in a wrapper there.

    Then how many bytes it is stored in if it is compressed, and METAFILEPICT
    if it has one that counts.
    """
    stream.seek(0)
    if compressed.accepts(stream.read(compressed.HEADER_SIZE)):
        return *compressed.read(stream, size), None
    found = _find(stream)
    stream.seek(found.offset)
    return stream.read(min(size, found.size)), None, found.pict


class File(NamedTuple):
    """A metafile, the limits to read and draw it with, and what is around it that counts for drawing."""

    data: bytes
    limits: Limits
    pict: MetafilePict | None = None
    fonts: CarriedFonts = NO_FONTS
    # What is to be said about it.
    warning: str | None = None


Pages = spool.SpoolFile | spool_list.SpoolList


def spooled(stream) -> Pages | None:
    """The pages of a spool file of any Windows, or None if a stream is none."""
    pages = spool.SpoolFile.opened(stream)
    return spool_list.SpoolList.opened(stream) if pages is None else pages


def read_file(stream, limits: Limits, page: int = 0) -> File:
    """A metafile that a stream has, or one of the pages of a spool file, from 0.

    If it is longer than the limits allow, that is a byte more, for reading to
    refuse. Raises ``EOFError`` without such a page.
    """
    if pages := spooled(stream):
        return read_page(pages, limits, page)
    only_page(page)
    data, stored, pict = read(stream, limits.max_bytes + 1)
    return File(data, limits if stored is None else limits.compressed(stored), pict)


def read_page(pages: Pages, limits: Limits, page: int) -> File:
    data = pages.read(page, limits.max_bytes + 1)
    return File(data, limits, fonts=pages.fonts(page, limits), warning=pages.warning(page))


def only_page(page: int) -> None:
    """Refuse every page but the first, of what has no other."""
    if page != 0:
        raise EOFError("attempt to seek outside sequence")


@contextmanager
def opened(file):
    """A stream of a file that is given as its path, open for reading as binary, or as its bytes."""
    if isinstance(file, str | os.PathLike):
        with open(file, "rb") as stream:
            yield stream
    elif isinstance(file, bytes):
        yield BytesIO(file)
    elif hasattr(file, "read"):
        try:
            file.seek(0)
        except (AttributeError, UnsupportedOperation):
            # As Pillow does with what cannot go back.
            file = BytesIO(file.read())
        yield file
    else:
        raise TypeError(f"Expected the path of a file, an open file or its bytes, not {type(file).__name__}")


def unwrapped(data: bytes, limits: Limits) -> tuple[bytes, Limits]:
    """The metafile in the bytes of a file, of the first page if it has several, and the limits to read it with."""
    if not isinstance(data, bytes):
        # For the reader of the format to refuse.
        return data, limits
    stream = BytesIO(data)
    if pages := spooled(stream):
        return pages.read(0, limits.max_bytes + 1), limits
    return read_file(stream, limits)[:2]
