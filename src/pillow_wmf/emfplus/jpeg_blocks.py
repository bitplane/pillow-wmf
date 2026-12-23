"""The blocks of a JPEG scan, taken apart by their samples.

Windows' decoder takes more blocks that are coded together than the 10 of libjpeg, and goes on elsewhere after bits
that are no code. The blocks of one sample make a grey picture that libjpeg reads alike, for which only the code of
each mean level changes: it is of the difference from the block before.
"""

import re
from collections.abc import Callable, Iterator, Sequence

from .decoding import DamagedImage
from .jpeg_files import JPEG_RESTARTS
from .jpeg_read_ahead import LONGEST_CODE, MOST_LEVELS, Codes

Block = tuple[int, str]  # Its mean level, and the codes of its slopes as digits of 0 and 1.
Steps = list[tuple[int, int]]  # The bits to pass, and a number, for each value of the next 16 bits.
STUFFED = re.compile(rb"\xff+\0")
NO_CODE = 32  # The bits that Windows' decoder passes where they are none of the codes. It goes on with symbol 0.
LONGEST_LEVEL = 15  # The bits of the largest number that a code of a mean level has.
MOST_BITS = MOST_LEVELS * 2 * LONGEST_CODE  # Of a block.
# The table for the mean levels of ``coded``, whose codes all have five bits.
LEVEL_TABLE = bytes((0, 0, 0, 0, LONGEST_LEVEL + 1) + (0,) * 11) + bytes(range(LONGEST_LEVEL + 1))
# A block without data. No table has a code of ones only, and for want of one the block ends.
NO_SLOPES = "1" * (LONGEST_CODE + 1)


def level_steps(codes: Codes) -> Steps:
    """With the bits of the difference that follows."""
    if any(size > LONGEST_LEVEL for size in codes.values()):
        raise DamagedImage("a JPEG image with a table of too large levels")
    return _steps(codes, lambda size: (0, size))


def slope_steps(codes: Codes) -> Steps:
    """With the levels that a code and the number after it are for."""

    def meaning(symbol: int) -> tuple[int, int]:
        run, size = divmod(symbol, 16)
        return size, run + 1 if size or run == 15 else MOST_LEVELS

    return _steps(codes, meaning)


def _steps(codes: Codes, meaning: Callable[[int], tuple[int, int]]) -> Steps:
    bits, number = meaning(0)
    found = [(NO_CODE + bits, number)] * (1 << LONGEST_CODE)
    for (length, code), symbol in codes.items():
        if code + 1 >> length:
            raise DamagedImage("a JPEG image with a table of more codes than their lengths allow")
        spare = LONGEST_CODE - length
        bits, number = meaning(symbol)
        found[code << spare : code + 1 << spare] = [(length + bits, number)] * (1 << spare)
    return found


def _intervals(pixels: bytes, count: int) -> Iterator[bytes | None]:
    """The data of so many restart intervals, each after the marker that is due, or None where that is not found.

    One or two markers from before it are skipped, and one or two from after it are kept until they are due. Any other
    is taken for the one that is due.
    """
    first, *rest = JPEG_RESTARTS.split(pixels)
    yield first
    at = 0
    for due in range(count - 1):
        while at < len(rest) and (rest[at][1] - due) % 8 in (6, 7):
            at += 2
        if at < len(rest) and (rest[at][1] - due) % 8 not in (1, 2):
            yield rest[at + 1]
            at += 2
        else:
            yield None


def read_units(
    pixels: bytes, blocks: Sequence[tuple[int, Steps, Steps]], units: int, interval: int = 0
) -> Iterator[list[Block]]:
    """The blocks of each unit, which has ``blocks``: the number of the sample of each, and the steps for its codes.

    Without more data, a decoder reads zeros to the end of the unit, and leaves those after it flat up to the next
    marker.
    """
    interval, ended = interval or units, False
    for index, data in enumerate(_intervals(pixels, -(-units // interval))):
        ended = ended and data is None
        data = STUFFED.sub(b"\xff", (data or b"").rstrip(b"\xff"))
        end = 8 * len(data)
        digits = f"{int.from_bytes(b'\1' + data):b}"[1:] + "0" * (len(blocks) * MOST_BITS + LONGEST_CODE)
        at, levels = 0, dict.fromkeys((sample for sample, _, _ in blocks), 0)
        for _ in range(min(interval, units - index * interval)):
            if ended:
                yield [(0, NO_SLOPES)] * len(blocks)
                continue
            unit = []
            for sample, first, others in blocks:
                bits, size = first[int(digits[at : at + LONGEST_CODE], 2)]
                at += bits + size
                if size:
                    number = digits[at - size : at]
                    levels[sample] += int(number, 2) - (0 if number[0] == "1" else (1 << size) - 1)
                start, passed = at, 1
                while passed < MOST_LEVELS:
                    bits, more = others[int(digits[at : at + LONGEST_CODE], 2)]
                    at += bits
                    passed += more
                unit.append(
                    (levels[sample], digits[start:at] if bits < NO_CODE else digits[start : at - bits] + NO_SLOPES)
                )
            ended = at > end
            yield unit


def coded(blocks: Iterator[Block]) -> bytes:
    """The data of a scan of one sample, with ``LEVEL_TABLE`` for the mean levels and the same table for the others."""
    digits, before = [], 0
    for level, slopes in blocks:
        # Levels are kept in 16 bits. Only damaged data gets as far as that.
        change = (level - before + 0x8000) % 0x10000 - 0x8000
        change = max(change, 1 - 0x8000)
        before += change
        size = abs(change).bit_length()
        digits.append(f"{size:05b}")
        if size:
            digits.append(f"{change if change > 0 else change - 1 + (1 << size):0{size}b}")
        digits.append(slopes)
    data = "".join(digits)
    data += "1" * (-len(data) % 8)
    return int(data, 2).to_bytes(len(data) // 8).replace(b"\xff", b"\xff\0")
