"""What COMPRESS.EXE of MS-DOS and Windows 3 packs, as on their setup disks: one file, named LOGO.WM_ or so.

The formats are as Stuart Caie describes them at
https://www.cabextract.org.uk/libmspack/doc/szdd_kwaj_format.html. Sizes in
the headers are not compared with what there is, as for gzip.
"""

import struct
import zlib
from collections.abc import Iterator

from .compressed import Source, inflated

SZDD = b"SZDD\x88\xf0\x27\x33A"  # The last letter is the method, of which there is no other.
SZDD_HEADER = 14
# Of an older one, on the disks of QuickBASIC.
SZ = b"SZ \x88\xf0\x27\x33\xd1"
SZ_HEADER = 12
KWAJ = b"KWAJ\x88\xf0\x27\xd1"
# The signature, the method, the offset of the data, and which optional fields come before that.
KWAJ_HEADER = struct.Struct("<8s3H")
STORED, INVERTED, LZSS, HUFFMAN, MSZIP = range(5)

WINDOW = 1 << 12
SPACES = b" " * WINDOW  # What the window has before anything is unpacked.
# Where in the window the first byte goes, which matters as matches give their place in it.
SZDD_START, SZ_START = WINDOW - 16, WINDOW - 18
GROUP = 17  # The most bytes of eight literals or matches, with the byte that tells them apart.

# How many symbols the Huffman codes have: for the length of a match, of one after a short run of literals and of such
# a run, for the upper bits of the distance of a match, and for a literal.
SYMBOLS = (16, 16, 32, 64, 256)
LONGEST_RUN = 31
MSZIP_SIGNATURE = b"CK"
MSZIP_WINDOW = 1 << 15


def accepts(prefix: bytes) -> bool:
    """Whether the first 16 bytes of a file are those of a packed one."""
    if len(prefix) < KWAJ_HEADER.size:
        return False
    _, method, offset, _ = KWAJ_HEADER.unpack_from(prefix)
    return prefix.startswith((SZDD, SZ)) or (prefix.startswith(KWAJ) and method <= MSZIP and offset >= KWAJ_HEADER.size)


def unpack(source: Source) -> Iterator[bytes]:
    """What a file that ``accepts`` takes holds, piece by piece, up to where it is cut off or damaged."""
    header = source.take(KWAJ_HEADER.size)
    if not header.startswith(KWAJ):
        old = header.startswith(SZ)
        source.give_back(header[SZ_HEADER if old else SZDD_HEADER :] + source.piece())
        return lzss(source, SZ_START if old else SZDD_START)
    _, method, offset, _ = KWAJ_HEADER.unpack(header)
    source.take(offset - len(header))
    if method == LZSS:
        return lzss(source, SZ_START)
    if method == HUFFMAN:
        return _huffman(source)
    if method == MSZIP:
        return _mszip(source)
    return source.pieces() if method == STORED else map(_inverted, source.pieces())


def _inverted(piece: bytes) -> bytes:
    return piece.translate(bytes(range(255, -1, -1)))


def lzss(source: Source, start: int, window: bytes = SPACES) -> Iterator[bytes]:
    """Undo LZSS, with what the window of 4096 bytes has at first and where in it the first byte goes."""
    out, data = bytearray(window), b""
    pieces = source.pieces()
    place = start  # Of the start of ``out`` in the window.
    more = True
    while more:
        piece = next(pieces, b"")
        more = bool(piece)
        data += piece
        # A group may be cut off only at the end of the file.
        end, at = len(data) - GROUP + 1 if more else len(data), 0
        try:
            while at < end:
                flags = data[at]
                at += 1
                if flags == 0xFF:
                    out += data[at : at + 8]
                    at += 8
                    continue
                for bit in 1, 2, 4, 8, 16, 32, 64, 128:
                    if flags & bit:
                        out.append(data[at])
                        at += 1
                        continue
                    low, high = data[at], data[at + 1]
                    at += 2
                    length = (high & 15) + 3
                    # The place that is written next has the oldest byte.
                    distance = (place + len(out) - (low | (high & 0xF0) << 4)) % WINDOW or WINDOW
                    if distance < length:
                        _repeat(out, distance, length)
                    else:
                        first = len(out) - distance
                        out += out[first : first + length]
        except IndexError:
            pass
        data = data[at:]
        yield bytes(out[WINDOW:])
        place += len(out) - WINDOW
        del out[:-WINDOW]


def _repeat(out: bytearray, distance: int, length: int) -> None:
    """Add bytes from this far back, where those that are added count too."""
    first = len(out) - distance
    out += (out[first : first + length] * -(-length // distance))[:length]


class _Bits:
    """The bits of a stream, from the highest of each byte. Raises ``EOFError`` for those after its end."""

    def __init__(self, source: Source):
        self._pieces = source.pieces()
        self._data = b""
        self._at = 0
        self._bits = self._count = 0
        self._padding = 0  # How many of the bits come after the end.

    def _fill(self) -> None:
        if len(self._data) - self._at < 4:
            self._data = self._data[self._at :]
            self._at = 0
            while len(self._data) < 4 and (piece := next(self._pieces, b"")):
                self._data += piece
        four = self._data[self._at : self._at + 4]
        self._at += len(four)
        self._padding += 8 * (4 - len(four))
        self._bits = self._bits << 32 | int.from_bytes(four.ljust(4, b"\0"), "big")
        self._count += 32

    def read(self, size: int) -> int:
        if self._count < size:
            self._fill()
        self._count -= size
        if self._count < self._padding:
            raise EOFError
        value = self._bits >> self._count
        self._bits &= (1 << self._count) - 1
        return value

    def symbol(self, code: tuple[int, list[tuple[int, int]]]) -> int:
        """The next symbol. Bits that stand for none are damage, after which there is nothing to read either."""
        width, symbols = code
        if self._count < width:
            self._fill()
        size, symbol = symbols[self._bits >> self._count - width]
        self._count -= size
        if self._count < self._padding or not size:
            raise EOFError
        self._bits &= (1 << self._count) - 1
        return symbol


def _lengths(bits: _Bits, kind: int, count: int) -> list[int]:
    """How long the code of each symbol is, in one of four forms."""
    if kind == 0:
        return [count.bit_length() - 1] * count
    if kind == 3:
        return [bits.read(4) for _ in range(count)]
    lengths = [bits.read(4)]
    while len(lengths) < count:
        if kind == 1:
            # The same, one more, or any.
            change = 0 if not bits.read(1) else 1 if not bits.read(1) else None
        else:
            change = (-1, 0, 1, None)[bits.read(2)]
        lengths.append(bits.read(4) if change is None else lengths[-1] + change)
    return lengths


def _code(lengths: list[int]) -> tuple[int, list[tuple[int, int]]]:
    """The canonical code of symbols: how many bits its longest have, and for each value of so many the size and symbol."""
    width = max(lengths)
    if not 0 <= min(lengths) <= width <= 15:
        raise EOFError
    symbols = []
    for length, symbol in sorted((length, symbol) for symbol, length in enumerate(lengths) if length):
        symbols += [(length, symbol)] * (1 << width - length)
    missing = (1 << width) - len(symbols)
    if missing < 0:
        raise EOFError
    return width, symbols + [(0, 0)] * missing


def _huffman(source: Source) -> Iterator[bytes]:
    bits = _Bits(source)
    out = bytearray(SPACES)
    try:
        # The sixth has no meaning.
        kinds = [bits.read(4) for _ in range(6)][:5]
        if max(kinds) > 3:
            return
        any_match, match_after_run, run, distances, literals = (
            _code(_lengths(bits, kind, count)) for kind, count in zip(kinds, SYMBOLS, strict=True)
        )
        matches = any_match
        while True:
            if length := bits.symbol(matches):
                distance = bits.symbol(distances) << 6 | bits.read(6)
                _repeat(out, distance or WINDOW, length + 2)
                matches = any_match
            else:
                length = bits.symbol(run)
                matches = any_match if length == LONGEST_RUN else match_after_run
                for _ in range(length + 1):
                    out.append(bits.symbol(literals))
            if len(out) > 2 * WINDOW:
                yield bytes(out[WINDOW:])
                del out[:-WINDOW]
    except EOFError:
        yield bytes(out[WINDOW:])


def _mszip(source: Source) -> Iterator[bytes]:
    """Blocks of deflate data, each with its size, where matches go back into the block before."""
    before = b""
    while (size := int.from_bytes(source.take(2), "little")) > 2 and source.take(2) == MSZIP_SIGNATURE:
        data = source.take(size - len(MSZIP_SIGNATURE))
        source.stored = source.position
        inflater = zlib.decompressobj(-zlib.MAX_WBITS, before)
        block = bytearray(before)
        for content in inflated(inflater, data):
            block += content
            del block[:-MSZIP_WINDOW]
            yield content
        if not inflater.eof:
            return
        before = bytes(block)
