"""The enhanced metafile that GetWinMetaFileBits embeds in WMF comments.

GetWinMetaFileBits writes the source EMF into META_ESCAPE_ENHANCED_METAFILE
records (MS-WMF 2.3.6.4) before the converted drawing records, and
SetWinMetaFileBits returns that EMF unchanged instead of converting the WMF
records when the wrapper is intact:

* the comments are the first records and follow each other directly;
* every one has the WMFC identifier and comment type 1, the same record count
  and total size, at most 8,192 data bytes, and a remaining byte count that
  matches the bytes still to come; the data adds up to the total;
* the 16-bit sum of every WORD of the WMF, after any placeable header, is
  zero. The first comment's Checksum field is set so that it is, which makes
  the check fail when any record changed after conversion.

Any other wrapper, or drawing before it, leaves the WMF records as the picture.
PlayMetaFile always plays the records and ignores the comments.
"""

import struct
from dataclasses import replace
from itertools import islice

from ..constants import MFCOMMENT
from .constants import RecordType
from .file import Metafile
from .variable import Escape

IDENTIFIER = b"WMFC"
ENHANCED_METAFILE = 1
HEADER = struct.Struct("<4sIIHIIIII")
MAX_CHUNK = 8192


def enhanced_metafile(source: bytes | memoryview, metafile: Metafile) -> bytes | None:
    """The embedded EMF bytes SetWinMetaFileBits would use, or None.

    ``source`` is the WMF that ``metafile`` was read from, without a
    placeable header. The EMF itself is not validated here.
    """
    records = metafile.records
    first = records[0] if records else None
    if not is_chunk(first):
        return None
    count, total = HEADER.unpack_from(first.data)[5::3]
    if not count or count > len(records) or total > len(source):
        return None
    pieces, remaining = [], total
    for record in islice(records, count):
        if not is_chunk(record):
            return None
        *_, chunk_count, size, left, chunk_total = HEADER.unpack_from(record.data)
        data = memoryview(record.data)[HEADER.size : HEADER.size + size]
        if (chunk_count, chunk_total) != (count, total) or size > MAX_CHUNK or len(data) != size:
            return None
        remaining -= size
        if remaining < 0 or left != remaining:
            return None
        pieces.append(data)
    if remaining or word_sum(source):
        return None
    return b"".join(pieces)


def comments(source: bytes, records) -> Metafile:
    """A WMF of these records after comments that hold an EMF, as GetWinMetaFileBits writes them."""
    pieces = [source[start : start + MAX_CHUNK] for start in range(0, len(source), MAX_CHUNK)]

    def chunks(checksum):
        left = len(source)
        for index, piece in enumerate(pieces):
            left -= len(piece)
            check = 0 if index else checksum
            fields = ENHANCED_METAFILE, 0x10000, check, 0, len(pieces), len(piece), left, len(source)
            yield Escape(MFCOMMENT, HEADER.pack(IDENTIFIER, *fields) + piece)

    metafile = Metafile.build((*chunks(0), *records))
    return replace(
        metafile, records=(*chunks(-word_sum(metafile.to_bytes()) & 0xFFFF), *metafile.records[len(pieces) :])
    )


def word_sum(source: bytes | memoryview) -> int:
    """The 16-bit sum of all complete words."""
    # The low and the high bytes separately: such views need no Python integer for every word.
    words = memoryview(source)[: len(source) // 2 * 2]
    return (sum(words[::2]) + (sum(words[1::2]) << 8)) & 0xFFFF


def first_chunk(record) -> bytes | None:
    """The data of a WMF's first record if it starts an embedded EMF: enough for the header of the EMF.

    Whether the wrapper is intact takes the whole file to tell.
    """
    if not is_chunk(record):
        return None
    *_, count, size, left, total = HEADER.unpack_from(record.data)
    data = record.data[HEADER.size : HEADER.size + size]
    return data if count and len(data) == size <= MAX_CHUNK and size + left == total else None


def is_chunk(record) -> bool:
    """Whether a WMF record is a comment with a part of an embedded EMF, usable or not."""
    return (
        getattr(record, "kind", None) == RecordType.ESCAPE
        and record.escape_function == MFCOMMENT
        and len(record.data) >= HEADER.size
        and record.data[:4] == IDENTIFIER
        and HEADER.unpack_from(record.data)[1] == ENHANCED_METAFILE
    )
