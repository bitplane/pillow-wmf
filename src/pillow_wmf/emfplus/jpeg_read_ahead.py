"""How far Windows' decoder of JPEG reads ahead, which shows in strips of JPEG of the old kind in TIFF.

It keeps the marker that it meets after the last unit of a strip, and takes it for the first of the next strip.
"""

from collections.abc import Sequence

from .jpeg_files import JPEG_END

Codes = dict[tuple[int, int], int]  # Symbols by the length and the bits of their codes.
END = JPEG_END[1]
UNKNOWN = 0
SHORT_CODE = 8  # The bits that it wants before it looks up a code.
ENOUGH = 25  # Once it has too few, it reads on until it has so many.
MOST_AHEAD = 8  # Bytes that no unit needs: four, each of which a zero may follow.
LONGEST_CODE = 16
MOST_LEVELS = 64


def huffman_codes(table: bytes) -> Codes:
    """A table as JPEG has it: how many codes there are of each length, and their symbols."""
    codes, code, symbols = {}, 0, iter(table[LONGEST_CODE:])
    for length, count in enumerate(table[:LONGEST_CODE], 1):
        for _, symbol in zip(range(count), symbols, strict=False):
            codes[length, code] = symbol
            code += 1
        code <<= 1
    return codes


class _Reader:
    def __init__(self, data: bytes, at: int, end: int):
        self.data, self.at, self.end = data, at, end
        self.bits, self.count = 0, 0
        self.marker: int | None = None

    def want(self, count: int) -> None:
        if self.count >= count:
            return
        while self.count < ENOUGH and self.marker is None:
            byte = self._next()
            if byte == 0xFF:
                while (after := self._next()) == 0xFF:
                    pass
                if after:
                    self.marker = after
                    return
            if self.marker is None:
                self.bits = (self.bits << 8 | byte) & 0xFFFFFFFF
                self.count += 8

    def _next(self) -> int:
        if self.at >= self.end:
            self.marker = END
            return 0
        self.at += 1
        return self.data[self.at - 1]

    def skip(self, count: int) -> None:
        self.want(count)
        self.count = max(self.count - count, 0)

    def symbol(self, codes: Codes) -> int | None:
        self.want(SHORT_CODE)
        for length in range(1, LONGEST_CODE + 1):
            if length > SHORT_CODE:
                self.want(length)
            if length > self.count:
                return None
            symbol = codes.get((length, self.bits >> self.count - length & (1 << length) - 1))
            if symbol is not None:
                self.count -= length
                return symbol
        return None


def marker_ahead(data: bytes, start: int, end: int, blocks: Sequence[tuple[Codes, Codes]], units: int) -> int | None:
    """The second byte of the marker that the decoder has met after so many units of ``blocks``, each with its codes.

    The end of the data counts as the marker for the end of an image. Damaged units give ``UNKNOWN``.
    """
    reader = _Reader(data, start, end)
    for _ in range(units):
        for levels, others in blocks:
            size, at = reader.symbol(levels), 1
            if size is None:
                return UNKNOWN
            reader.skip(size)
            while at < MOST_LEVELS:
                symbol = reader.symbol(others)
                if symbol is None:
                    return UNKNOWN
                run, size = divmod(symbol, 16)
                if not size and run < 15:
                    break
                reader.skip(size)
                at += run + 1
    return reader.marker
