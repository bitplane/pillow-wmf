"""The metafiles that a document has inside, whatever format it is of.

Documents keep pictures in many ways, not all of which are described anywhere,
but few that hide them: each is all in one piece once the containers around it
are undone. So this undoes those, one within another, and looks through what is
left for the headers of metafiles. One counts only if it is complete. That also
finds those which a program has left in a file though its document no longer
shows them.
"""

import base64
import binascii
import os
import re
import struct
import warnings
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from io import BytesIO
from typing import TYPE_CHECKING, BinaryIO

from . import compound_file, compressed, document_pictures, unpacking, visio, wrapped
from .binary import Limits, ResourceLimitError
from .constants import MM_ANISOTROPIC
from .emf import loader as emf_loader
from .limits import DEFAULT_LIMITS
from .signatures import MODES
from .wmf import loader as wmf_loader
from .wmf.page import MetafilePict

if TYPE_CHECKING:
    from .plugin import WmfImageFile

# How far containers may be within each other. A zip file can be made to hold itself.
_DEEPEST = 16
_BIFF = re.compile(rb"\x09[\0\x02\x04\x08][\x04-\x10]\0")
_STARTS = re.compile(
    rb"(?P<wmf>(?:\xd7\xcd\xc6\x9a.{18})?[\x01\x02]\0\x09\0\0[\x01\x03])"
    rb"|(?P<emf>\x01\0\0\0.{36} EMF)"
    rb"|(?P<picture>[\x60\x70]\x21\x1b\xf0|[\x40\x50]\x3d\x1a\xf0|l[pP][\x01-\x20]\0)"
    rb"|(?P<compound>\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1)"
    rb"|(?P<zipped>PK\x03\x04)"
    rb"|(?P<deflated>\x10\0\x11\x10)"
    rb"|(?P<mail>LZFu)"
    rb"|(?P<rtf>\{\\(?:rtf|object|pict))"
    # What the start of a metafile, or of one of the containers, is in base64.
    rb"|(?P<base64>(?<![A-Za-z0-9+/])(?:183G|AQAAA|AQAJA|H4sI|0M8R4KGx|UEsDB|e1xyd)[A-Za-z0-9+/\s]{40,}=*)",
    re.DOTALL,
)
# What the window has before the RTF of a mail is unpacked, MS-OXRTFCP 2.1.2.1.
_MAIL_WINDOW = (
    rb"{\rtf1\ansi\mac\deff0\deftab720{\fonttbl;}{\f0\fnil \froman \fswiss \fmodern \fscript \fdecor MS Sans SerifSymbolArial"
    rb"Times New RomanCourier{\colortbl\red0\green0\blue0" + b"\r\n" + rb"\par \pard\plain\f0\fs20\b\i\u\tab\tx"
)
_ZIP_END = struct.Struct("<4s4xHHIIH")
_RTF = re.compile(
    rb"\\(?P<word>[a-z]+)(?P<number>-?\d+)? ?|\\'..|\\\*|\\.|(?P<open>\{)|(?P<close>\})|(?P<digits>[0-9A-Fa-f\s]+)",
    re.DOTALL | re.IGNORECASE,
)
_RTF_DATA = re.compile(rb"\\(?:pict|objdata|themedata|datastore)(?![a-z])")


@dataclass(frozen=True)
class ContainedMetafile:
    """A metafile in a document. ``data`` is its bytes as in a file of its own.

    ``place`` tells where it was: the names of the files, storages and streams
    around it, with slashes between them, or nothing if there are none. ``pict``
    is the size that the document gives a WMF which has none itself.
    """

    place: str
    data: bytes
    pict: MetafilePict | None = None

    def open(self) -> "WmfImageFile":
        """It as an image, of the size that the document gives if the metafile itself has none."""
        from PIL import Image

        return Image.open(BytesIO(_with_pict(self.data, self.pict)), formats=("WMF", "EMF"))


def metafiles(
    file: str | os.PathLike[str] | bytes | BinaryIO, *, limits: Limits | None = None
) -> Iterator[ContainedMetafile]:
    """The metafiles in a document, or in any other file, which is given as its path, open, or as its bytes.

    Documents may be of Office, old or new, RTF, OpenDocument, Windows Write or
    Help, or a mail with any of them, and have others inside. A picture that is
    there twice comes twice, such as an object and what is shown for it.

    A document and all that is unpacked of it may take 16 times ``limits.max_bytes``
    together, or 1 GB if that is more. One that needs more raises
    ``ResourceLimitError``. Parts that can't be read, as they are encrypted or
    damaged, give a warning.
    """
    limits = limits or DEFAULT_LIMITS
    with wrapped.opened(file) as stream:
        stream.seek(0)
        data = stream.read(limits.memory + 1)
    yield from _Search(limits).inside(data, "", 0)


def _with_pict(data, pict):
    return data if pict is None else document_pictures.PICT.pack(pict.mode, pict.width, pict.height, 0) + data


class _Search:
    def __init__(self, limits):
        self._left = self._most = limits.memory
        # Where the archives in the bytes that are looked through end, by where they start, for each depth.
        self._archives = {}
        # Which bytes have been taken for the start of a record of a WMF, likewise.
        self._records = {}

    def _take(self, data):
        self._count(len(data))
        return data

    def _count(self, size):
        self._left -= size
        if self._left < 0:
            raise ResourceLimitError(f"The parts of the document take more than {self._most} bytes")

    @property
    def _limits(self):
        """Those for what is unpacked next. How large a metafile may be is for its reader to say."""
        return Limits(max_bytes=max(0, self._left))

    def inside(self, data: bytes, place: str, depth: int) -> Iterator[ContainedMetafile]:
        """All in the bytes of a file or of a part of one."""
        self._take(data)
        if depth > _DEEPEST:
            return
        stream = unpacking.unpacked(BytesIO(data), self._limits)
        if isinstance(stream, unpacking.Unpacked):
            data = self._take(stream.read(self._left + 1))
        elif _BIFF.match(data):
            data = _records(data)
        elif data.startswith(visio.SIGNATURE):
            for content in visio.streams(data, self._left):
                yield from self.inside(content, place, depth + 1)
            return
        self._archives.pop(depth + 1, None)
        self._records[depth + 1] = bytearray(len(data))
        at = 0
        if found := wrapped.inside(data):
            at, end, pict = found
            end = _end(data, at, end) or end
            yield ContainedMetafile(place, data[at:end], pict)
            at = end
        while start := _STARTS.search(data, at):
            at = start.start()
            end = yield from getattr(self, f"_{start.lastgroup}")(data, start, place, depth + 1)
            at = max(end or 0, at + 1)  # Forward, also after a size that lies.

    def _wmf(self, data, start, place, depth):
        at = start.start()
        if end := _end(data, at, len(data), self._records[depth]):
            pict = None if data.startswith(wmf_loader.PLACEABLE_KEY, at) else _pict_before(data, at)
            yield ContainedMetafile(place, data[at:end], pict)
        return end

    def _emf(self, data, start, place, depth):
        at = start.start()
        if end := _end(data, at, len(data)):
            yield ContainedMetafile(place, data[at:end])
        return end

    def _picture(self, data, start, place, depth):
        stream = BytesIO(data)
        stream.seek(start.start())
        if not document_pictures.accepts(stream.read(unpacking.PREFIX)):
            return None
        stream.seek(start.start())
        source = unpacking.Unpacked(compressed.Source(stream), document_pictures, self._limits)
        if not wrapped.inside(source.read(document_pictures.PICT.size + wrapped.HEADER_BYTES)):
            return None
        source.seek(0)
        unpacked = self._take(source.read(self._left + 1))
        at, end, pict = wrapped.inside(unpacked)
        yield ContainedMetafile(place, unpacked[at:end], pict)
        return start.start() + source.stored

    def _compound(self, data, start, place, depth):
        try:
            compound = compound_file.CompoundFile(data, start.start(), self._count)
        except struct.error as error:
            _cannot_read(place, error)
            return None
        for name, content in compound.streams():
            yield from self.inside(content, _joined(place, name), depth)
        return start.start() + max(compound.size, len(compound_file.SIGNATURE))

    def _zipped(self, data, start, place, depth):
        if depth not in self._archives:
            self._archives[depth] = _zip_ends(data)
        end = self._archives[depth].get(start.start())
        if end is None:  # A member of an archive that isn't complete.
            return None
        try:
            archive = zipfile.ZipFile(BytesIO(data[start.start() : end]))
        except (zipfile.BadZipFile, NotImplementedError, struct.error, ValueError) as error:
            self._count(end - start.start())  # As others may cover the same bytes.
            _cannot_read(place, error)
            return None
        with archive:
            for member in archive.infolist():
                name = _joined(place, member.filename)
                try:
                    with archive.open(member) as part:
                        content = part.read(self._left + 1)
                except (RuntimeError, OSError, EOFError, ValueError, zipfile.BadZipFile, zlib.error) as error:
                    _cannot_read(name, error)
                    continue
                yield from self.inside(content, name, depth)
        return end

    def _deflated(self, data, start, place, depth):
        """An OLE object of PowerPoint, MS-PPT 2.10.35, which is a compound file."""
        size, unpacked = struct.unpack_from("<II", data.ljust(start.end() + 8, b"\0"), start.end())
        packed = memoryview(data)[start.end() + 8 : start.end() + 4 + size]
        try:
            if zlib.decompressobj().decompress(packed[:1024], len(compound_file.SIGNATURE)) != compound_file.SIGNATURE:
                return None
            content = zlib.decompressobj().decompress(packed, min(unpacked, self._left) + 1)
        except zlib.error:
            return None
        yield from self.inside(content, place, depth)
        return start.end() + 4 + size

    def _mail(self, data, start, place, depth):
        """The text of a mail of Outlook: its sizes come before the signature, and a checksum after it."""
        if start.start() < 8:
            return None
        (size, unpacked) = struct.unpack_from("<II", data, start.start() - 8)
        end = min(len(data), start.start() - 4 + size)
        yield from self.inside(_unpacked_mail(data[start.end() + 4 : end], min(unpacked, self._left + 1)), place, depth)
        return end

    def _base64(self, data, start, place, depth):
        digits = b"".join(start["base64"].rstrip(b"=").split())
        try:
            content = base64.b64decode(digits[: len(digits) // 4 * 4] + _last_digits(digits))
        except binascii.Error:
            return None
        yield from self.inside(content, place, depth)
        return start.end()

    def _rtf(self, data, start, place, depth):
        at = start.start()
        while found := _RTF_DATA.search(data, at):
            content, words, at = _rtf_group(data, found.end())
            if words.get(b"wmetafile") is not None:
                pict = MetafilePict(words[b"wmetafile"], words.get(b"picw", 0), words.get(b"pich", 0))
                if pict.mode in MODES and not content.startswith(wmf_loader.PLACEABLE_KEY):
                    content = _with_pict(content, pict)
            yield from self.inside(content, place, depth)
        return len(data)


def _cannot_read(place, error):
    warnings.warn(f"Can't look for metafiles in {place or 'a part'}: {error}", stacklevel=2)


def _joined(place, name):
    return f"{place}/{name}" if place else name


def _last_digits(digits):
    rest = digits[len(digits) // 4 * 4 :]
    return rest.ljust(4, b"=") if len(rest) > 1 else b""


def _end(data, at, most, seen=None):
    """Where the complete metafile ends that starts at a place, or None if there is none.

    ``seen`` has a mark for each byte where a record was before. From there on it would only come to no end again: what
    is within a complete metafile is not looked through.
    """
    if data.startswith(wmf_loader.PLACEABLE_KEY, at):
        at += wmf_loader.PLACEABLE_SIZE
    header = data[at : at + emf_loader.HEADER_BYTES]
    try:
        if emf_loader.accepts(header):
            emf_loader.placement(header)
            (size,) = struct.unpack_from("<I", header, 48)
            return at + size if len(header) < size <= most - at else None
        wmf_loader.placement(header[:18])
    except wrapped.FormatError:
        return None
    # The size that a WMF has in its header is often wrong.
    place = at + 18
    while place + 6 <= most and not (seen and seen[place]):
        if seen:
            seen[place] = 1
        size, function = struct.unpack_from("<IH", data, place)
        if size < 3 or place + 2 * size > most:
            return None
        place += 2 * size
        if function == 0:
            return place
    return None


def _pict_before(data, at):
    """The size that the bytes before a WMF give it, of the formats that have those in one place."""
    before = data[max(0, at - 68) : at].rjust(68, b"\0")
    if before[-33:-20] == wrapped.OLE1_CLASS:
        return MetafilePict(MM_ANISOTROPIC, *map(abs, struct.unpack_from("<ii", before, 48)))
    # Those of Word 97, of Word before it and of Write, which give their own length.
    for length, field, place in (68, 4, 6), (58, 4, 6), (40, 30, 0):
        header = before[-length:]
        if int.from_bytes(header[field : field + 2], "little") == length:
            pict = MetafilePict(*struct.unpack_from("<3h", header, place))
            if pict.mode in MODES:
                return pict
    for layout in reversed(wrapped.METAFILE_PICTS):
        mode, width, height, _ = layout.unpack(before[-layout.size :])
        if mode in MODES and width and height and (width < 0) == (height < 0):
            return MetafilePict(mode, width, height)
    return None


def _records(data):
    """What the records of an Excel file have in them, which put a long picture into several."""
    parts, at = [], 0
    while at + 4 <= len(data):
        size = int.from_bytes(data[at + 2 : at + 4], "little")
        parts.append(data[at + 4 : at + 4 + size])
        at += 4 + size
    return b"".join(parts)


def _unpacked_mail(data, size):
    """Undo the compression of MS-OXRTFCP: a byte for eight literals or matches, by their place in 4096 bytes."""
    out, codes, before = bytearray(_MAIL_WINDOW), iter(data), len(_MAIL_WINDOW)
    for flags in codes:
        for bit in range(8):
            code = next(codes, None)
            if code is None or len(out) - before >= size:
                return bytes(out[before:])
            if not flags >> bit & 1:
                out.append(code)
                continue
            code = code << 8 | next(codes, 0)
            back = (len(out) - (code >> 4)) % 4096
            if back == 0 or back > len(out):
                return bytes(out[before:])
            for _ in range((code & 15) + 2):
                out.append(out[-back])
    return bytes(out[before:])


def _zip_ends(data):
    """Where the archives that are in the data end, by where they start."""
    ends, at = {}, -1
    while (at := data.find(b"PK\x05\x06", at + 1)) >= 0 and at + _ZIP_END.size <= len(data):
        _, _, _, size, offset, comment = _ZIP_END.unpack_from(data, at)
        start = at - size - offset
        if start >= 0 and data.startswith(b"PK\x01\x02", start + offset):
            ends[start] = at + _ZIP_END.size + comment
    with suppress(ValueError):  # Of places before the start.
        if zipfile.is_zipfile(BytesIO(data)):
            # Also one with something before it, which doesn't count that, or with the larger numbers of ZIP64.
            ends.setdefault(data.find(b"PK\x03\x04"), len(data))
    return ends


def _rtf_group(data, at):
    """The bytes that the rest of a group has as digits or in binary, the numbers of its words, and where it ends."""
    content, digits, words, inner = bytearray(), bytearray(), {}, 0

    def take_digits():
        content.extend(binascii.unhexlify(digits[: len(digits) & ~1]))
        digits.clear()

    while token := _RTF.search(data, at):
        at = token.end()
        if token["open"]:
            inner += 1
        elif token["close"]:
            inner -= 1
            if inner < 0:
                break
        elif token["digits"] and inner == 0:
            digits += b"".join(token["digits"].split())
        elif token["word"]:
            word, number = token["word"].lower(), int(token["number"] or 0)
            if word == b"bin":
                number = max(0, number)
                if inner == 0:
                    take_digits()
                    content += data[at : at + number]
                at += number
            elif inner == 0:
                words[word] = number
    else:
        at = len(data)
    take_digits()
    return bytes(content), words, at
