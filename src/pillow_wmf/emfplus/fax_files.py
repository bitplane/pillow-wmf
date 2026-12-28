"""Strips of fax codes in TIFF files, as Windows' decoder reads them.

Modified Huffman, Group 3 in one or two dimensions, and Group 4: the codes of
ITU-T T.4 and T.6, with the long makeup codes in both colours.

- Each row is decoded into runs of white and black, beginning with white,
  until they reach the width. Runs that go past it are cut at the width.
- A Modified Huffman row begins at a byte. A Group 3 row may follow an EOL of
  eleven zeros or more and a one; without one it is read where the previous
  row ended. In two dimensions the bit after the EOL is zero for a row of
  modes; a row without an EOL is read in one dimension. Group 4 rows are all
  modes, each referring to the row before, and the first to a white row.
- A code beginning with eight zeros is damage, so an EOL inside a row is
  damage, as are the extension codes of rows of modes.
- A vertical mode puts a1 no further than the ends of the row; where a1 lies
  left of a0, the run is their distance. A pass adds its length to the next
  run.
- The decoder looks eight bits ahead for each step of a code, and finds a byte
  of zeros after the strip; a row that needs more is damaged. So is a Modified
  Huffman row whose end lies past the strip.
- A row holds at most four runs for each pixel and one more, or it is damaged.
- The runs of a row take the place of those of the row two before it, which
  stay where a row has fewer: a row of modes that ends in a pass writes no run
  for it, and the next row then refers to a run from two rows before.
- The decoder writes fax white as 1 and leaves 0 after the runs; Windows reads
  the opposite, fax black as 1, in the colour space of the file.
- The row where the decoder finds damage, and all rows after it in its strip
  or tile, are 1. Rows decode in the same way at any place of their strip,
  and each strip or tile begins again with a white row to refer to.

Pillow is much faster, but does not tell of damage and reads it otherwise. Its
picture of a strip is taken only if it encodes to the same codes again.
"""

import struct
from io import BytesIO

from PIL import Image

from ..binary import ResourceLimitError
from .decoding import DAMAGED, open_image
from .decoding import decoded as picture
from .pixels import UnreadableImage

MODIFIED_HUFFMAN, GROUP_3, GROUP_4 = 2, 3, 4
TWO_DIMENSIONS, UNCOMPRESSED, FILLED = 1, 2, 4  # Of the options of Group 3 and Group 4.

# Codes of runs in order of their length: 0 to 63, then the makeup codes of 64 to 1728, then 1792 to 2560.
WHITE_CODES = (
    "00110101 000111 0111 1000 1011 1100 1110 1111 10011 10100 00111 01000 001000 000011 110100 110101 101010 101011 "
    "0100111 0001100 0001000 0010111 0000011 0000100 0101000 0101011 0010011 0100100 0011000 00000010 00000011 "
    "00011010 00011011 00010010 00010011 00010100 00010101 00010110 00010111 00101000 00101001 00101010 00101011 "
    "00101100 00101101 00000100 00000101 00001010 00001011 01010010 01010011 01010100 01010101 00100100 00100101 "
    "01011000 01011001 01011010 01011011 01001010 01001011 00110010 00110011 00110100 "
    "11011 10010 010111 0110111 00110110 00110111 01100100 01100101 01101000 01100111 011001100 011001101 "
    "011010010 011010011 011010100 011010101 011010110 011010111 011011000 011011001 011011010 011011011 "
    "010011000 010011001 010011010 011000 010011011"
)
BLACK_CODES = (
    "0000110111 010 11 10 011 0011 0010 00011 000101 000100 0000100 0000101 0000111 00000100 00000111 000011000 "
    "0000010111 0000011000 0000001000 00001100111 00001101000 00001101100 00000110111 00000101000 00000010111 "
    "00000011000 000011001010 000011001011 000011001100 000011001101 000001101000 000001101001 000001101010 "
    "000001101011 000011010010 000011010011 000011010100 000011010101 000011010110 000011010111 000001101100 "
    "000001101101 000011011010 000011011011 000001010100 000001010101 000001010110 000001010111 000001100100 "
    "000001100101 000001010010 000001010011 000000100100 000000110111 000000111000 000000100111 000000101000 "
    "000001011000 000001011001 000000101011 000000101100 000001011010 000001100110 000001100111 "
    "0000001111 000011001000 000011001001 000001011011 000000110011 000000110100 000000110101 0000001101100 "
    "0000001101101 0000001001010 0000001001011 0000001001100 0000001001101 0000001110010 0000001110011 "
    "0000001110100 0000001110101 0000001110110 0000001110111 0000001010010 0000001010011 0000001010100 "
    "0000001010101 0000001011010 0000001011011 0000001100100 0000001100101"
)
LONG_MAKEUP_CODES = (
    "00000001000 00000001100 00000001101 000000010010 000000010011 000000010100 000000010101 000000010110 "
    "000000010111 000000011100 000000011101 000000011110 000000011111"
)
PASS, HORIZONTAL = "pass", "horizontal"
MODE_CODES = {"0001": PASS, "001": HORIZONTAL, "1": 0, "011": 1, "000011": 2, "0000011": 3, "010": -1}
MODE_CODES |= {"000010": -2, "0000010": -3}
CODE_BITS, MODE_BITS, AHEAD = 13, 7, 8
WHITE, BLACK = 1, 0
INVERTED = bytes(range(255, -1, -1))
NAMES = {MODIFIED_HUFFMAN: "tiff_ccitt", GROUP_3: "group3", GROUP_4: "group4"}
END_OF_BLOCK = 0x001001  # The 24 bits after the last row of Group 4.
SHORT = 500  # Bytes of a strip that is read here before Pillow has opened it.
MOST_COUNTED = 0xFFFF  # Pixels of a row whose runs are counted in 16 bits.


class _Damaged(Exception):
    """Damage in the codes of a row."""


def _ahead(code: str, white: bool) -> int:
    """The bits a code needs ahead of where it begins: eight for each step of the decoder's tables.

    Codes longer than a byte take two steps; the first reads 8 bits of the long makeup codes, and else 2 of
    white codes, 6 of black codes that begin with six zeros and 4 of the others.
    """
    if len(code) <= AHEAD:
        return AHEAD
    if white:
        return AHEAD + (8 if code.startswith("00000001") else 2)
    return AHEAD + (6 if code.startswith("000000") else 4)


def _run_table(codes: str, white: bool) -> list:
    """For each value of the next 13 bits, the code's length, run and the bits it needs ahead; or None."""
    table: list = [None] * (1 << CODE_BITS)
    runs = [*range(64), *range(64, 1729, 64)]
    for run, code in zip([*runs, *range(1792, 2561, 64)], [*codes.split(), *LONG_MAKEUP_CODES.split()], strict=True):
        start = int(code, 2) << (CODE_BITS - len(code))
        for index in range(start, start + (1 << (CODE_BITS - len(code)))):
            table[index] = (len(code), run, _ahead(code, white))
    return table


def _mode_table() -> list:
    table: list = [None] * (1 << MODE_BITS)
    for code, mode in MODE_CODES.items():
        start = int(code, 2) << (MODE_BITS - len(code))
        table[start : start + (1 << (MODE_BITS - len(code)))] = [(len(code), mode)] * (1 << (MODE_BITS - len(code)))
    return table


RUN_TABLES = {WHITE: _run_table(WHITE_CODES, True), BLACK: _run_table(BLACK_CODES, False)}
MODE_TABLE = _mode_table()


class _Bits:
    """The bits of a strip, read from the first bit of each byte, and where the decoder is in them."""

    def __init__(self, strip: bytes):
        self.data = strip + bytes(4)
        self.end = 8 * len(strip)  # The bits of the strip; the decoder reads a byte of zeros after them.
        self.at = 0

    def peek(self, count: int) -> int:
        at = self.at
        word = int.from_bytes(self.data[at >> 3 : (at >> 3) + 3], "big")
        return word >> (24 - (at & 7) - count) & ((1 << count) - 1)

    def run(self, colour: int) -> int:
        """A run of ``colour``: its makeup codes and the code that ends it."""
        length = 0
        table = RUN_TABLES[colour]
        while True:
            entry = table[self.peek(CODE_BITS)]
            if entry is None or self.at + entry[2] > self.end + 8:
                raise _Damaged
            self.at += entry[0]
            if entry[1] < 64:
                return length + entry[1]
            length += entry[1]

    def mode(self):
        entry = MODE_TABLE[self.peek(MODE_BITS)]
        if entry is None or self.at + AHEAD > self.end + 8:
            raise _Damaged
        self.at += entry[0]
        return entry[1]

    def end_of_line(self, two_dimensions: bool) -> bool | None:
        """After an EOL, whether a row of modes follows; None, reading nothing, where there is no EOL."""
        at = self.at
        if at >= self.end:
            return None
        one = at
        while one < self.end and not self.data[one >> 3] & 0x80 >> (one & 7):
            one += 1
        if one == self.end or one - at < 11:
            return None
        self.at = one + 1
        if not two_dimensions:
            return False
        tag = self.data[self.at >> 3] & 0x80 >> (self.at & 7)  # A zero after the strip.
        self.at += 1
        return not tag


def _row_1d(bits: _Bits, width: int, capacity: int) -> list[int]:
    runs: list[int] = []
    position, colour = 0, WHITE
    width &= 0xFFFF  # The decoder counts the runs of a row of one dimension in 16 bits.
    while position < width:
        run = bits.run(colour) & 0xFFFF
        if len(runs) >= capacity:
            raise _Damaged
        runs.append(run)
        position = (position + run) & 0xFFFF
        colour ^= 1
    return runs


def _row_2d(bits: _Bits, reference: list[int], width: int, capacity: int) -> list[int]:
    """The runs of a row of modes; ``reference`` gives those of the row before, and what lies after them."""

    def above(index: int) -> int:
        if index >= capacity:
            raise _Damaged
        return reference[index] if index < len(reference) else 0

    runs: list[int] = []
    a0, colour, index, pending = -1, WHITE, 0, 0
    b = reference[0]  # The end of the run of the row before at ``index``.
    while a0 < width:
        mode = bits.mode()
        if mode == HORIZONTAL:
            start = max(a0, 0)
            first = bits.run(colour)
            if len(runs) + 1 >= capacity:
                raise _Damaged
            runs.append((first + pending) & 0xFFFF)
            pending = 0
            second = bits.run(colour ^ 1)
            runs.append(second & 0xFFFF)
            a0 = start + first + second
            continue
        while b <= a0:
            if index >= len(reference):
                raise _Damaged  # Only zeros follow, as far as a row holds runs.
            index += 1
            b += above(index)
        if mode == PASS:
            if b < width:
                if index & 1 == colour:  # The change of the other colour, past a0.
                    index += 1
                    b += above(index)
                if b < width:
                    index += 1
                    b += above(index)
            a0 = max(a0, 0)
            pending += abs(b - a0)
            a0 = b
            continue
        if b < width and index & 1 == colour:
            index += 1
            b += above(index)
        a1 = max(min(b + mode, width), 0)
        if mode < 0:
            while b > a1:
                b -= above(index)
                index -= 1
        a0 = max(a0, 0)
        if len(runs) >= capacity:
            raise _Damaged
        runs.append((abs(a1 - a0) + pending) & 0xFFFF)
        pending = 0
        a0 = a1
        colour ^= 1
    return runs


def _row_bits(runs: list[int], width: int) -> bytes:
    """The row of ``runs`` as the decoder writes it, fax white as 1; runs past the width are cut, and pixels after
    the runs are 0."""
    out = bytearray()
    size = (width + 7) // 8
    left, free, byte = width, 8, 0  # Bits the row has left, bits free in ``byte``, and ``byte``.
    for index, run in enumerate(runs):
        if not run:
            continue
        ink = 0xFF if index % 2 == 0 else 0
        if run < free:
            byte = (byte << run | ink >> (8 - run)) & 0xFF
            free -= run
            continue
        if left < 8:
            break
        out.append((byte << free | ink >> (8 - free)) & 0xFF)
        left -= 8
        run -= free
        whole = run & ~7
        if left < whole:
            break
        left -= whole
        out += bytes((ink,)) * (run >> 3)
        run &= 7
        free, byte = 8 - run, ink >> (8 - run) if run else 0
    if free != 8 and len(out) < size:
        out.append(byte << free & 0xFF)
    return bytes(out.ljust(size, b"\0"))


def _by_pillow(strip: bytes, rows: int, width: int, compression: int, options: int) -> bytes | None:
    """The rows of a strip as ``decoded`` gives them, or None if its codes are not those that Pillow writes for them,
    which have no damage and nothing else that Windows reads in its own way."""
    chosen = {292: options & (TWO_DIMENSIONS | FILLED)} if compression == GROUP_3 else {}
    tags = {256: width, 257: rows, 258: 1, 259: compression, 262: 1, 273: 8, 277: 1, 278: rows, 279: len(strip)}
    listed = [struct.pack("<HHII", tag, 4, 1, value) for tag, value in (tags | chosen).items()]
    file = b"II*\0" + struct.pack("<I", 8 + len(strip)) + strip + struct.pack("<H", len(listed)) + b"".join(listed)
    try:
        image = picture(open_image(file + bytes(4), "TIFF")).copy()  # Without its tags.
        # Of rows in two dimensions, every second or fourth is in one, by the resolution.
        for dots in (100, 300) if options & TWO_DIMENSIONS and chosen else (100,):
            if strip.startswith(_encoded(image, compression, chosen, dots)):
                return image.tobytes("raw", "1;I").translate(INVERTED)  # With ones after the width.
    except (UnreadableImage, ResourceLimitError, *DAMAGED):
        pass  # Damage, or a Pillow without these codes.
    return None


def _encoded(image: Image.Image, compression: int, tags: dict[int, int], dots: int) -> bytes:
    """The codes of all rows as Pillow writes them, without the end of Group 4, which some files leave out."""
    file = BytesIO()
    image.save(file, "TIFF", compression=NAMES[compression], strip_size=1 << 31, dpi=(dots, dots), tiffinfo=tags)
    stored = open_image(file.getvalue(), "TIFF").tag_v2
    (start,), (count,) = stored[273], stored[279]
    codes = file.getvalue()[start : start + count]
    if compression != GROUP_4:
        return codes
    # It begins with more zeros than fill a byte.
    last = int.from_bytes(codes[-4:])
    if last // (last & -last) & 0xFFFFFF != END_OF_BLOCK:
        raise ValueError("Group 4 without its end")
    return codes[:-3]


def decoded(strips: list[bytes], rows: list[int], width: int, compression: int, options: int = 0) -> bytes:
    """The rows of ``strips`` or tiles of ``rows`` rows each and ``width`` pixels, one bit for each pixel and fax
    black as 1, as Windows reads them."""
    size = (width + 7) // 8
    capacity = 4 * (width + 1)
    two_dimensions = compression == GROUP_3 and options & TWO_DIMENSIONS
    out = bytearray()
    for strip, count in zip(strips, rows, strict=True):
        if len(strip) > SHORT and width <= MOST_COUNTED:
            read = _by_pillow(strip, count, width, compression, options)
            if read is not None:
                out += read
                continue
        bits = _Bits(strip)
        reference, older = [width & 0xFFFF, 0], [0]
        end = len(out) + size * count
        try:
            for _ in range(count):
                # Group 3 reads an EOL before each row, and the bit after it in two dimensions.
                if compression == GROUP_4 or compression == GROUP_3 and bits.end_of_line(bool(two_dimensions)):
                    runs = _row_2d(bits, reference, width, capacity)
                else:
                    runs = _row_1d(bits, width, capacity)
                    if compression == MODIFIED_HUFFMAN:
                        if bits.at > bits.end:
                            raise _Damaged
                        bits.at = -(-bits.at // 8) * 8
                out += _row_bits(runs, width).translate(INVERTED)
                reference, older = runs + older[len(runs) :], reference
        except _Damaged:
            out += b"\xff" * (end - len(out))
    return bytes(out)
