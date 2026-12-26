"""Metafiles that still have around them what the clipboard, a document, a printer's queue or a packer puts there.

``Image.open``, ``render``, ``play`` and ``Metafile.from_bytes`` read files through
this module, and get the metafile inside. Most of the wrappers have no signature,
so one counts only if its values are possible and a complete metafile header
is where it says. How much is read has a limit whatever sizes a wrapper gives.
A file with any of them may be packed, by gzip or COMPRESS.EXE, once.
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

from . import unpacking
from .binary import FormatError, Limits
from .carried_fonts import NO_FONTS, CarriedFonts
from .constants import MM_ANISOTROPIC
from .emf import loader as emf_loader
from .emf import spool, spool_list
from .limits import DEFAULT_LIMITS
from .signatures import (
    CF_ENHMETAFILE,
    CF_METAFILEPICT,
    CLIPBOARD_FILES,
    MODES,
    OLE1_EMBEDDING,
    OLE1_LINK,
    OLE1_PRESENTATION,
    OLE1_STATIC,
    OLE2_MARKERS,
    OLE2_NAMES,
    is_ole_data,
    may_be_text,
)
from .wmf import loader as wmf_loader
from .wmf.page import MetafilePict

CF_DSPMETAFILEPICT, CF_DSPENHMETAFILE = 0x83, 0x8E
# In the order of preference: an EMF says more than the WMF that Windows has made from it.
ENHANCED_FORMATS = (CF_ENHMETAFILE, CF_DSPENHMETAFILE)
CLIPBOARD_FORMATS = (*ENHANCED_FORMATS, CF_METAFILEPICT, CF_DSPMETAFILEPICT)
# Those that a program numbers itself, or gives a name and gets a number for: CF_PRIVATEFIRST to CF_PRIVATELAST, and
# what RegisterClipboardFormat returns.
OWN_FORMATS = (range(0x200, 0x300), range(0xC000, 0x10000))

# METAFILEPICT in 16 and in 32 bits: the mapping mode, the width, the height and a handle, which means nothing here.
METAFILE_PICTS = (struct.Struct("<3hH"), struct.Struct("<3iI"))
LENGTH = struct.Struct("<I")
OLE1_CLASS = b"METAFILEPICT\0"
OLE1_ENHANCED_CLASS = b"ENHMETAFILE\0"
PACKAGE_CLASS = b"Package\0"
LONGEST_NAME = 260  # MAX_PATH, that of the file in a package.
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
    entries, own = [], []
    for index in range(count):
        entry = source.fields(layout, 4 + index * step)
        if entry is None:
            break
        if entry[0] in CLIPBOARD_FORMATS:
            entries.append(entry)
        elif any(entry[0] in formats for formats in OWN_FORMATS):
            own.append(entry[1:])
    for format, size, offset in sorted(entries, key=lambda entry: CLIPBOARD_FORMATS.index(entry[0])):
        find = _emf if format in ENHANCED_FORMATS else _wmf_with_pict
        if found := find(source, offset, size):
            return found
    # Only the data tells what the others are.
    for find in _emf, _wmf_with_pict:
        for size, offset in own:
            if found := find(source, offset, size):
                return found
    return None


def _presented(source: _Source, format: int | None, offset: int, size: int, extent=(0, 0)) -> _Found | None:
    """The data of an OLE presentation of a clipboard format. Its extent is in 0.01 mm, and upside down in OLE 1."""
    pict = MetafilePict(MM_ANISOTROPIC, *map(abs, extent))
    if format == CF_ENHMETAFILE:
        # Excel also keeps the WMF there that Windows makes of an EMF.
        return _emf(source, offset, size) or _wmf(source, offset, size, pict)
    if format == CF_METAFILEPICT:
        return _wmf(source, offset, size, pict)
    if format is NAMED:
        return _emf(source, offset, size) or _wmf(source, offset, size, pict) or _wmf_with_pict(source, offset, size)
    return None


def _in_ole1(source: _Source) -> _Found | None:
    """A linked, embedded or static object, MS-OLEDS 2.2.4 to 2.2.6, or its presentation alone."""
    _, kind = source.fields(struct.Struct("<II"), 0) or (0, 0)
    if kind in (OLE1_PRESENTATION, OLE1_STATIC):
        return _in_ole1_presentation(source, 0)
    if kind not in (OLE1_LINK, OLE1_EMBEDDING):
        return None
    offset, names = 8, []
    # The names of the class, the topic and the item, then that on the network or the data of the document.
    for _ in range(4):
        (length,) = source.fields(LENGTH, offset) or (0,)
        offset += LENGTH.size
        names.append((offset, length))
        offset += length
    # A link also has a reserved field and says when to update it.
    if kind == OLE1_LINK:
        return _in_ole1_presentation(source, offset + 8)
    name, length = names[0]
    packed = length == len(PACKAGE_CLASS) and source.at(name, length) == PACKAGE_CLASS
    return _in_ole1_presentation(source, offset) or (_in_package if packed else _in_data)(source, *names[-1])


def _in_data(source: _Source, offset: int, size: int) -> _Found | None:
    """The data of an object without a presentation, which is a metafile itself."""
    return _emf(source, offset, size) or _wmf_with_pict(source, offset, size)


def _in_package(source: _Source, offset: int, size: int) -> _Found | None:
    """The file in a package of Windows, after its label, the path of its icon and the path that it had."""
    end, at = offset + size, offset + 2
    for _ in range(2):
        text = source.at(at, min(LONGEST_NAME, end - at)).find(b"\0")
        if text < 0:
            return None
        at += text + 1
    # The number of the icon and what is packed come before the length of the path.
    (length,) = source.fields(LENGTH, at + 4) or (0,)
    at += 8 + length
    (size,) = source.fields(LENGTH, at) or (0,)
    return _in_data(source, at + 4, min(size, end - at - 4))


def _in_ole1_data(source: _Source) -> _Found | None:
    """The stream that keeps the data of an OLE 1 object in OLE 2, MS-OLEDS 2.3.6."""
    if not is_ole_data(source.at(0, 16)):
        return None
    (size,) = source.fields(LENGTH, 0) or (0,)
    return _in_data(source, 4, size) or _in_package(source, 4, size)


def _in_ole1_presentation(source: _Source, offset: int) -> _Found | None:
    """MS-OLEDS 2.2.2.1, 2.2.3.2 and 2.2.3.3."""
    _, kind, length = source.fields(struct.Struct("<III"), offset) or (0, 0, 0)
    if kind not in (OLE1_PRESENTATION, OLE1_STATIC):
        return None
    name, offset = offset + 12, offset + 12 + length
    if length == len(OLE1_ENHANCED_CLASS) and source.at(name, length) == OLE1_ENHANCED_CLASS:
        *_, size = source.fields(struct.Struct("<iiI"), offset) or (0,)
        return _presented(source, CF_ENHMETAFILE, offset + 12, size)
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
    if marker in OLE2_NAMES and may_be_text(marker, source.at(4, marker)):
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


def _find(stream) -> _Found | None:
    source = _Source(stream)
    whole = 0, sys.maxsize
    return (
        _emf(source, *whole)
        or _wmf_with_pict(source, *whole)
        or _in_clipboard_file(source)
        or _in_ole1(source)
        or _in_ole2(source)
        or _in_ole1_data(source)
    )


def inside(data: bytes) -> tuple[int, int, MetafilePict | None] | None:
    """Where bytes that aren't packed have a metafile, at their start or in a wrapper there: from, up to, and its size."""
    found = _find(BytesIO(data))
    if found is None:
        return None
    return found.offset, min(len(data), found.offset + found.size), found.pict


class Start(NamedTuple):
    """The first bytes of a metafile, and METAFILEPICT if it has one that counts."""

    data: bytes
    pict: MetafilePict | None
    # How many bytes what was read of the file takes, if it is packed.
    stored: int | None
    # Whether the metafile itself is gzip data, without anything else around it.
    gzip: bool


def read(stream, size: int, limits: Limits = DEFAULT_LIMITS) -> Start:
    """Up to ``size`` bytes of a metafile that a stream has at its start or in a wrapper there.

    Raises ``ResourceLimitError`` if more of a packed file has to be unpacked for them than the limits allow.
    """
    source = unpacking.unpacked(stream, limits)
    found = _find(source) or _Found()
    source.seek(found.offset)
    data = source.read(min(size, found.size))
    if isinstance(source, unpacking.Unpacked):
        return Start(data, found.pict, source.stored, source.gzip and found.offset == 0)
    return Start(data, found.pict, None, False)


class File(NamedTuple):
    """A metafile, the limits to read and draw it with, and what is around it that counts for drawing."""

    data: bytes
    limits: Limits
    pict: MetafilePict | None = None
    fonts: CarriedFonts = NO_FONTS
    # What is to be said about it.
    warning: str | None = None


Pages = spool.SpoolFile | spool_list.SpoolList


def spooled(stream, limits: Limits = DEFAULT_LIMITS) -> Pages | None:
    """The pages of a spool file of any Windows, or None if a stream is none.

    If it is packed, the limits are for all that is unpacked of it, until ``read_page`` gets others.
    """
    source = unpacking.unpacked(stream, limits)
    pages = spool.SpoolFile.opened(source)
    # The files that a list names are beside it, also if it is packed.
    return spool_list.SpoolList.opened(source, stream) if pages is None else pages


def read_file(stream, limits: Limits, page: int = 0) -> File:
    """A metafile that a stream has, or one of the pages of a spool file, from 0.

    If it is longer than the limits allow, that is a byte more, for reading to
    refuse. Raises ``EOFError`` without such a page.
    """
    if pages := spooled(stream, limits):
        return read_page(pages, limits, page)
    only_page(page)
    data, pict, stored, _ = read(stream, limits.max_bytes + 1, limits)
    return File(data, limits if stored is None else limits.compressed(stored), pict)


def read_page(pages: Pages, limits: Limits, page: int) -> File:
    data, drawing = _page_data(pages, limits, page)
    return File(data, drawing, fonts=pages.fonts(page, limits), warning=pages.warning(page))


def _page_data(pages: Pages, limits: Limits, page: int) -> tuple[bytes, Limits]:
    """The bytes of a page, and the limits to draw it with."""
    source = pages.stream
    if not isinstance(source, unpacking.Unpacked):
        return pages.read(page, limits.max_bytes + 1), limits
    source.limits = limits
    data = pages.read(page, limits.max_bytes + 1)
    return data, limits.compressed(source.stored)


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
    if pages := spooled(stream, limits):
        return _page_data(pages, limits, 0)
    return read_file(stream, limits)[:2]
