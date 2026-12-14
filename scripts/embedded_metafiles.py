"""Find the EMFs inside a file: bare, compressed, or embedded in an Office document.

Nothing here opens a document as its application would. The readers follow the
containers just far enough to reach the metafiles, bound what they expand, and
skip what does not parse, since real files are often damaged.
"""

import io
import re
import struct
import zipfile
import zlib
from base64 import b64decode
from binascii import Error as Base64Error
from binascii import unhexlify
from collections.abc import Iterator
from lzma import LZMAError

from pillow_wmf import emf, wmf
from pillow_wmf.binary import FormatError, Limits
from pillow_wmf.emfplus.stream import IDENTIFIER

MAX_SIZE = 64 * 1024 * 1024  # Of one member, stream or expanded metafile.
MAX_DEPTH = 4  # Containers within containers.
# The size of a file bounds the work here, so no real file may fail for its counts.
LIMITS = Limits(max_bytes=1 << 31, max_records=1 << 31, max_points=1 << 31)

# What the zip module raises for encrypted, damaged or unknown archives and members.
ZIP_ERRORS = (zipfile.BadZipFile, zlib.error, LZMAError, struct.error, RuntimeError, EOFError, ValueError, OSError)

CFB_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
END_OF_CHAIN = 0xFFFFFFFA  # Sector numbers from here on are markers.
STREAM_ENTRY = 2
ROOT_ENTRY = 5

# An OfficeArtBlip record of an EMF or WMF (MS-ODRAW 2.2.24 and 2.2.25): its
# instance says whether it has one identifier or two.
BLIP = re.compile(rb"[\x40\x50]\x3d\x1a\xf0|[\x60\x70]\x21\x1b\xf0", re.DOTALL)
BLIP_METAFILE_HEADER = struct.Struct("<I4i2iIBB")

WMF_HEADER = re.compile(rb"[\x01\x02]\0\x09\0[\0\x01]\x03")  # A METAHEADER in memory or on disk.

BIFF_DRAWING_GROUP = 0x00EB
BIFF_CONTINUE = 0x003C

RTF_METAFILE = re.compile(rb"\\(?:emfblip|wmetafile)[^{}]*?(?:\{[^{}]*\}[^{}]*?)*[\s}]([0-9A-Fa-f\s]{200,})")
FLAT_ODF_BINARY = re.compile(rb"<office:binary-data>([A-Za-z0-9+/=\s]+)</office:binary-data>")


def parse(data: bytes) -> emf.Metafile:
    """An EMF as far as its records go. Without an EOF record it ends at an invalid size instead."""
    return emf.loader.read(data + b"\xff" * 8, LIMITS)


def has_emf_plus(data: bytes) -> bool:
    """Whether an EMF has an EMF+ comment."""
    if IDENTIFIER not in data:
        return False
    try:
        return any(getattr(record, "emf_plus", False) for record in parse(data).records)
    except FormatError:
        return False


def find(data: bytes, depth: int = 0) -> Iterator[tuple[str, bytes]]:
    """Yield ``(location, bytes)`` for every EMF in ``data``; the location of a bare EMF is empty."""
    if len(data) >= emf.file.HEADER_SIZE and emf.loader.accepts(data[:44]):
        yield "", data
    elif depth >= MAX_DEPTH:
        return
    elif data[:2] == b"\x1f\x8b":
        yield from _below("gzip", _expand(data, 31), depth)
    elif data[:4] == b"PK\x03\x04":
        yield from _zip(data, depth)
    elif data[:8] == CFB_SIGNATURE:
        for name, stream in compound_streams(data):
            yield from _stream(name, stream, depth)
    elif data[:5] == b"{\\rtf":
        for index, match in enumerate(RTF_METAFILE.finditer(data)):
            digits = re.sub(rb"\s+", b"", match[1])
            yield from _below(f"rtf{index}", unhexlify(digits[: len(digits) // 2 * 2]), depth)
    elif b"<office:document" in data[:4096]:
        for index, match in enumerate(FLAT_ODF_BINARY.finditer(data)):
            try:
                yield from _below(f"binary{index}", b64decode(match[1]), depth)
            except Base64Error:
                continue
    else:
        yield from _wmf(data)


def _below(location: str, data: bytes, depth: int) -> Iterator[tuple[str, bytes]]:
    for inner, metafile in find(data, depth + 1):
        yield f"{location}/{inner}" if inner else location, metafile


def _expand(data: bytes, window: int = zlib.MAX_WBITS) -> bytes:
    """What the start of ``data`` expands to, as far as it is sound."""
    expander = zlib.decompressobj(window)
    try:
        return expander.decompress(data, MAX_SIZE)
    except zlib.error:
        return b""


def _zip(data: bytes, depth: int) -> Iterator[tuple[str, bytes]]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except ZIP_ERRORS:
        return
    for entry in archive.infolist():
        if entry.file_size > MAX_SIZE:
            continue
        try:
            member = archive.read(entry)
        except ZIP_ERRORS:
            continue
        yield from _below(entry.filename, member, depth)


def _wmf(data: bytes) -> Iterator[tuple[str, bytes]]:
    """The EMF that a WMF carries in its comments, if its wrapper is intact."""
    body = data[22:] if data[:4] == b"\xd7\xcd\xc6\x9a" else data
    if body[:4] not in (b"\x01\0\x09\0", b"\x02\0\x09\0"):
        return
    try:
        metafile = wmf.Metafile.from_bytes(body)
    except FormatError:
        return
    if found := wmf.embedded.enhanced_metafile(body, metafile):
        yield "enhanced-metafile", found


def _stream(name: str, stream: bytes, depth: int) -> Iterator[tuple[str, bytes]]:
    """Metafiles in one stream: pictures, presentations of OLE objects, or a whole document."""
    if stream[:4] == b"PK\x03\x04" or stream[:8] == CFB_SIGNATURE:
        yield from _below(name, stream, depth)
        return
    if name in ("Workbook", "Book"):
        stream = _drawing_group(stream)
    pictures = list(blips(stream))
    for index, picture in enumerate(pictures):
        yield from _below(f"{name}/blip{index}", picture, depth)
    for index, picture in enumerate(_bare(stream)):
        if picture not in pictures:  # An uncompressed blip is bare as well.
            yield f"{name}/emf{index}", picture
    for index, match in enumerate(WMF_HEADER.finditer(stream)):
        size = 2 * int.from_bytes(stream[match.start() + 6 : match.start() + 10], "little")
        for location, picture in _wmf(stream[match.start() : match.start() + size]):
            yield f"{name}/wmf{index}/{location}", picture


def _bare(data: bytes) -> Iterator[bytes]:
    """Uncompressed EMFs at any offset, found by the header's signature.

    One right after a WMF comment's header is only the first piece of an EMF
    that the WMF carries.
    """
    start = 0
    while (signature := data.find(b" EMF", start)) >= 0:
        start = signature + 4
        offset = signature - 40
        if offset < 0 or not emf.loader.accepts(data[offset : offset + 44]) or len(data) < offset + 52:
            continue
        if data[max(offset - wmf.embedded.HEADER.size, 0) :][:4] == wmf.embedded.IDENTIFIER:
            continue
        size = struct.unpack_from("<I", data, offset + 48)[0]
        if 88 <= size <= len(data) - offset:
            yield data[offset : offset + size]
            start = offset + size


def blips(data: bytes) -> Iterator[bytes]:
    """The EMF and WMF pictures among drawing records, which Office compresses."""
    for match in BLIP.finditer(data):
        start = match.start()
        identifiers = 2 if data[start] & 0x10 else 1
        header = start + 8 + 16 * identifiers
        if header + BLIP_METAFILE_HEADER.size > len(data):
            continue
        *_, saved, compression, _ = BLIP_METAFILE_HEADER.unpack_from(data, header)
        body = data[header + BLIP_METAFILE_HEADER.size :][:saved]
        picture = body if compression == 0xFE else _expand(body)
        if picture:
            yield picture


def _drawing_group(workbook: bytes) -> bytes:
    """The drawing group of an Excel 97 workbook, which is cut into records of 8 KB."""
    parts = []
    position = 0
    inside = False
    while position + 4 <= len(workbook):
        kind, size = struct.unpack_from("<HH", workbook, position)
        inside = kind == BIFF_DRAWING_GROUP or (inside and kind == BIFF_CONTINUE)
        if inside:
            parts.append(workbook[position + 4 : position + 4 + size])
        position += 4 + size
    return b"".join(parts)


def compound_streams(data: bytes) -> Iterator[tuple[str, bytes]]:
    """The streams of a compound file (MS-CFB), in directory order."""
    if len(data) < 512:
        return
    shift, mini_shift = struct.unpack_from("<2H", data, 30)
    if not 9 <= shift <= 12 or mini_shift > shift:
        return
    directory_start, _, cutoff, mini_start, _, difat_start = struct.unpack_from("<6I", data, 48)
    sector, words = 1 << shift, f"<{1 << shift - 2}I"

    def read(number: int) -> bytes:
        return data[number + 1 << shift : number + 2 << shift]

    def table(numbers) -> list[int]:
        entries = []
        for number in numbers:
            entries += struct.unpack(words, read(number).ljust(sector, b"\xff"))
        return entries

    def chain(start: int, links: list[int]) -> Iterator[int]:
        seen = set()
        while start < len(links) and start not in seen:
            seen.add(start)
            yield start
            start = links[start]

    tables = [number for number in struct.unpack_from("<109I", data, 76) if number < END_OF_CHAIN]
    seen = set()
    while difat_start < END_OF_CHAIN and difat_start not in seen and read(difat_start):
        seen.add(difat_start)
        *more, difat_start = table([difat_start])
        tables += [number for number in more if number < END_OF_CHAIN]
    links = table(tables[: len(data) // sector])
    mini_links = table(chain(mini_start, links))

    directory = b"".join(map(read, chain(directory_start, links)))
    mini_stream = b""
    for offset in range(0, len(directory) - 127, 128):
        entry = directory[offset : offset + 128]
        kind = entry[66]
        start, size = struct.unpack_from("<2I", entry, 116)
        if kind == ROOT_ENTRY:
            mini_stream = b"".join(map(read, chain(start, links)))[:size]
        if kind != STREAM_ENTRY or size > MAX_SIZE:
            continue
        name = entry[: max(struct.unpack_from("<H", entry, 64)[0] - 2, 0)].decode("utf-16-le", "replace")
        if size < cutoff:
            pieces = (mini_stream[n << mini_shift : n + 1 << mini_shift] for n in chain(start, mini_links))
        else:
            pieces = map(read, chain(start, links))
        yield "".join(c for c in name if c.isprintable()), b"".join(pieces)[:size]
