"""Pictures as documents have them inside: those of Office, and those of Windows Help, also as .shg and .mrb files.

Both are unpacked to a metafile, before which a WMF has a METAFILEPICT with its size.
"""

import struct
import zlib
from collections.abc import Iterator
from itertools import islice

from .compressed import Source, inflated
from .constants import MM_ANISOTROPIC

PICT = struct.Struct("<3iI")

# OfficeArtBlipEMF and OfficeArtBlipWMF, MS-ODRAW 2.2.24 and 2.2.25: with one identifier and with two.
BLIPS = {b"\x40\x3d\x1a\xf0": 1, b"\x50\x3d\x1a\xf0": 2, b"\x60\x21\x1b\xf0": 1, b"\x70\x21\x1b\xf0": 2}
_WMF_BLIPS = (b"\x60\x21\x1b\xf0", b"\x70\x21\x1b\xf0")
_IDENTIFIER = 16
# The size, the bounds, the size of the picture in EMU, the size as it is stored, and how that is compressed.
_BLIP = struct.Struct("<I4i2iIBB")
_DEFLATED = 0
_EMU = 360  # In 0.01 mm.

HELP_PICTURES = (b"lP", b"lp")
_METAFILE = 8
_RUNS, _MATCHES = 1, 2


def accepts(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file may be those of one of these pictures."""
    if prefix[:4] in BLIPS:
        return True
    if len(prefix) < 8 or not prefix.startswith(HELP_PICTURES):
        return False
    count, first = struct.unpack_from("<HI", prefix, 2)
    # Two letters are little to go by, but the first picture follows their places at once.
    return count > 0 and first == 4 + 4 * count


def unpack(source: Source) -> Iterator[bytes]:
    """What a picture that ``accepts`` takes holds, up to where it is cut off or damaged; nothing if it's a bitmap."""
    start = source.take(4)
    if start in BLIPS:
        return _blip(source, start)
    return _help_picture(source, start)


def _blip(source, kind):
    source.take(4 + BLIPS[kind] * _IDENTIFIER)
    header = source.take(_BLIP.size)
    if len(header) < _BLIP.size:
        return
    _, _, _, _, _, width, height, size, compression, _ = _BLIP.unpack(header)
    if kind in _WMF_BLIPS:
        yield PICT.pack(MM_ANISOTROPIC, width // _EMU, height // _EMU, 0)
    inflater = zlib.decompressobj() if compression == _DEFLATED else None
    for piece in _bounded(source, size):
        if inflater is None:
            yield piece
        elif (yield from inflated(inflater, piece)) or inflater.eof:
            return


def _bounded(source, size):
    """The next bytes in pieces, no more than this many."""
    while size > 0 and (piece := source.piece()):
        if len(piece) > size:
            source.give_back(piece[size:])
            piece = piece[:size]
        size -= len(piece)
        source.stored = source.position
        yield piece


class _Fields:
    """The numbers of a help file, the lowest bit of which tells whether they take twice as many bytes."""

    def __init__(self, source):
        self._source = source
        self.read = 0

    def number(self, size):
        self.read += size
        return int.from_bytes(self._source.take(size), "little")

    def short(self):
        low = self.number(1)
        return (low | self.number(1) << 8 if low & 1 else low) >> 1

    def long(self):
        low = self.number(2)
        return (low | self.number(2) << 16 if low & 1 else low) >> 1


def _help_picture(source, start):
    """The first metafile of those that a help file has for screens of several kinds."""
    count = int.from_bytes(start[2:], "little")
    table = source.take(4 * count)
    at = 4 + 4 * count
    for (offset,) in struct.iter_unpack("<I", table[: len(table) // 4 * 4]):
        if offset < at:
            continue
        _skip(source, offset - at)
        fields = _Fields(source)
        kind, packing = fields.number(1), fields.number(1)
        if kind != _METAFILE:
            at = offset + fields.read
            continue
        mode, width, height = fields.short(), fields.number(2), fields.number(2)
        fields.long()
        size = fields.long()
        fields.long()
        begin = fields.number(4)
        fields.number(4)
        if begin < fields.read or packing > _RUNS | _MATCHES:
            return
        _skip(source, begin - fields.read)
        yield PICT.pack(mode, width, height, 0)
        pieces = _bounded(source, size)
        if packing & _MATCHES:
            pieces = _matched(pieces)
        yield from _runs(pieces) if packing & _RUNS else pieces
        return


def _skip(source, size):
    for _ in _bounded(source, size):
        pass


def _matched(pieces):
    """Undo the LZ77 of help files: a byte for eight literals or matches, of 3 to 18 bytes up to 4096 back."""
    codes = (byte for piece in pieces for byte in piece)
    out, given = bytearray(), 0
    for flags in codes:
        for bit in range(8):
            low = next(codes, None)
            if low is None:
                yield bytes(out[given:])
                return
            if not flags >> bit & 1:
                out.append(low)
                continue
            word = low | next(codes, 0) << 8
            back, length = (word & 0xFFF) + 1, (word >> 12) + 3
            if back > len(out):
                yield bytes(out[given:])
                return
            for _ in range(length):
                out.append(out[-back])
        if len(out) - given > 1 << 14:
            yield bytes(out[given:])
            del out[:-4096]
            given = len(out)
    yield bytes(out[given:])


def _runs(pieces):
    """Undo run lengths: a count with its upper bit set before as many bytes, or without before one to repeat."""
    codes = (byte for piece in pieces for byte in piece)
    for count in codes:
        if count & 0x80:
            yield bytes(islice(codes, count & 0x7F))
        elif (byte := next(codes, None)) is not None:
            yield bytes((byte,)) * count
