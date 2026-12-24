"""The blocks of a JPEG scan, taken apart by their samples.

Windows' decoder of TIFF takes more blocks that are coded together than the 10 of libjpeg, and in JPEG of the old kind
goes on elsewhere after bits that are no code. The blocks of one sample make a grey picture or a scan of their own
that libjpeg reads alike, for which only the code of each mean level changes: it is of the difference from the block
before.
"""

import re
import struct
from collections.abc import Callable, Iterable, Iterator, Sequence
from itertools import batched, chain, islice
from typing import NamedTuple

from PIL import Image, ImageFilter

from ..budget import charge_bitmap_work
from .decoding import DamagedImage
from .jpeg_files import (
    JPEG_END,
    JPEG_PROGRESSIVE,
    JPEG_RESTART,
    JPEG_RESTARTS,
    JPEG_SCAN,
    JPEG_TABLES,
    components_of,
    in_one_scan,
    parts_of,
    samples_of,
    samplings,
    scan_header,
)
from .jpeg_read_ahead import LONGEST_CODE, MOST_LEVELS, Codes, huffman_codes

Block = tuple[int, str]  # Its mean level, and the codes of its slopes as digits of 0 and 1.
Steps = list[tuple[int, int]]  # The bits to pass, and a number, for each value of the next 16 bits.
STUFFED = re.compile(rb"\xff+\0")
NO_CODE = 32  # The bits that Windows' decoder passes where they are none of the codes. It goes on with symbol 0.
LONGEST_LEVEL = 15  # The bits of the largest number that a code of a mean level has.
MOST_BITS = MOST_LEVELS * 2 * LONGEST_CODE  # Of a block.
SIDE = 8  # The columns and rows of a block.
READING_WORK = 200  # Of each byte whose codes are read here, where all of them have one bit; most take a third.
BLOCK_WORK = 300  # Of each block, besides its bytes.
TABLE_WORK = 16000  # Of the steps for a table of codes.
MOST_TOGETHER, LARGEST_SAMPLING = 10, 4  # Of the blocks of a scan, and of those of a sample across or down.
JPEG_INTERVAL, HUFFMAN_FRAMES = 0xDD, (0xC0, 0xC1, JPEG_PROGRESSIVE)
# The table for the mean levels of ``with_levels``, whose codes all have five bits.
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
    charge_bitmap_work(TABLE_WORK)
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
    pixels: bytes,
    blocks: Sequence[tuple[int, Steps, Steps]],
    units: int,
    interval: int = 0,
    flat: Block = (0, NO_SLOPES),
) -> Iterator[list[Block]]:
    """The blocks of each unit, which has ``blocks``: the number of the sample of each, and the steps for its codes.

    Without more data, a decoder reads zeros to the end of the unit, and leaves those after it ``flat`` up to the next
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
                yield [flat] * len(blocks)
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


class Plane(NamedTuple):
    """How the blocks of a sample are in a unit, and how many in a line are seen."""

    across: int
    down: int
    columns: int


def read_lines(
    units: Iterator[list[Block]], in_row: int, planes: Sequence[Plane], code: Callable[[Iterable[Block]], bytes]
) -> list[list[bytes]]:
    """The data of each line of the blocks of each sample, for a scan where it is a restart interval."""
    lines: list[list[bytes]] = [[] for _ in planes]
    for row in batched(units, in_row):
        at = 0
        for found, (across, down, columns) in zip(lines, planes, strict=True):
            for _ in range(down):
                blocks = chain.from_iterable(unit[at : at + across] for unit in row)
                found.append(code(islice(blocks, columns)))
                at += across
    return lines


def with_levels(blocks: Iterable[Block]) -> bytes:
    """The data of blocks of one sample, with ``LEVEL_TABLE`` for the mean levels and the same table for the others."""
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
    return _packed("".join(digits))


def without_levels(blocks: Iterable[Block]) -> bytes:
    """The data of a scan that has none, but refines them."""
    return _packed("".join(slopes for _, slopes in blocks))


def _packed(digits: str) -> bytes:
    digits += "1" * (-len(digits) % 8)
    return int(digits, 2).to_bytes(len(digits) // 8).replace(b"\xff", b"\xff\0")


def intervals(lines: Iterable[bytes]) -> bytes:
    """The data of a scan with a restart marker between these."""
    return b"".join(line + restart(index) for index, line in enumerate(lines))[:-2]


def restart(number: int) -> bytes:
    return bytes((0xFF, JPEG_RESTART + number % 8))


def segment(marker: int, body: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(body) + 2) + body


def with_scans_apart(data: bytes, most: int = MOST_TOGETHER) -> bytes:
    """A JPEG file with a scan for each sample, in place of one that has more blocks together, which are too many for
    libjpeg."""
    out, frame, tables, interval = bytearray(data[:2]), b"", {}, 0
    for marker, start, end in parts_of(data):
        part = data[start:end]
        if marker in HUFFMAN_FRAMES:
            frame = part
        elif marker == JPEG_TABLES:
            tables |= _huffman_tables(part)
        elif marker == JPEG_INTERVAL:
            interval = int.from_bytes(part[4:6])
        elif marker == JPEG_SCAN and frame:
            part = _scans_apart(frame, part, tables, interval, most)
        out += part
    return bytes(out + JPEG_END)


def with_samples(data: bytes, chosen: Sequence[int]) -> bytes:
    """The file with only these samples, each in scans of its own, and a third one without any if they are two. The
    picture is as large as the largest of them."""
    data = with_scans_apart(data, 1)
    out, names = bytearray(data[:2]), []
    for marker, start, end in parts_of(data):
        part = data[start:end]
        if marker in HUFFMAN_FRAMES:
            every = components_of(part)
            if len(every) <= max(chosen):
                raise DamagedImage("a JPEG image with frames of other samples")
            samples = [every[index] for index in chosen]
            names = [name for name, _, _ in samples]
            if len(samples) == 2:
                samples.append(bytes((min({*range(3)} - {*names}), 0x11, samples[0][2])))
            part = _frame_of(part, samples)
        if marker != JPEG_SCAN or any(name in names for name, _ in components_of(part)):
            out += part
    return bytes(out + JPEG_END)


def reduced_samples(data: bytes) -> Sequence[Image.Image]:
    """The samples after the first in the size that they are stored in, where the first has two blocks for each of
    theirs across, down or both. libjpeg blends those, and Pillow has no switch for that."""
    sampled = samplings(data)
    if sampled[0] == (2, 2):
        return samples_of(data, converted=False, halved=True).split()[1:]
    if len(sampled) == 3 and in_one_scan(data):  # They are four with the first in two, as many as libjpeg has together.
        return samples_of(_first_in_two(data), converted=False).split()[2:]
    others = len(sampled) - 1
    return samples_of(with_samples(data, range(1, 1 + others)), converted=False).split()[:others]


def blended_down(plane: Image.Image, size: tuple[int, int]) -> Image.Image:
    """A sample that is stored in half the height, as Windows' decoder of TIFF blends it: three parts of the row and one
    of the next nearest. That of JPEG files, and libjpeg, round halves up in every other row, and this one in every
    other column."""
    width, height = size
    stride, rows = width + 2 + width % 2, 2 * plane.height
    # Each row twice, with one more of the outermost ones around them, which the filter leaves alone.
    lines = [plane.crop((0, row, width, row + 1)) for row in (0, plane.height - 1)]
    twice = Image.new("L", (stride, rows + 2))
    twice.paste(plane.resize((width, rows), Image.Resampling.NEAREST), (1, 1))
    for line, row in zip(lines, (0, rows + 1), strict=True):
        twice.paste(line, (1, row))
    down, up = (
        bytearray(twice.filter(ImageFilter.Kernel((3, 3), (0, 1, 0, 0, 2, 0, 0, 1, 0), 4, offset)).tobytes())
        for offset in (-0.25, 0)
    )
    down[::2] = up[::2]  # The first column is one of those around.
    return Image.frombytes("L", twice.size, bytes(down)).crop((1, 1, 1 + width, 1 + height))


def read_on(data: bytes, tables: bytes, size: tuple[int, int]) -> bytes:
    """A file of this ``size`` without its end, as Windows' decoder of TIFF reads it: zeros go on after the data, in a
    scan up to the next restart, where libjpeg would leave the blocks grey.

    ``tables`` is a file of those that are not in this one.
    """
    parts = parts_of(data)
    if not parts:
        return data
    marker, start, end = parts[-1]
    # Of a table or a header that is cut.
    data += bytes(max(start + 2 + int.from_bytes(data[start + 2 : start + 4].ljust(2, b"\0")) - end, 0))
    parts[-1] = marker, start, len(data)
    if marker != JPEG_SCAN:
        return data + JPEG_END
    codes, interval, factors = {}, 0, []
    for part in (tables[start:end] for _, start, end in parts_of(tables)), (data[start:end] for _, start, end in parts):
        for each in part:
            if each[1] == JPEG_TABLES:
                codes |= _huffman_tables(each)
            elif each[1] == JPEG_INTERVAL:
                interval = int.from_bytes(each[4:6])
            elif each[1] in HUFFMAN_FRAMES:
                factors = [divmod(each, 16) for _, each, _ in components_of(each)]
    if not codes or not factors or 0 in chain(*factors):
        return data  # Which no decoder reads.
    across, down = (max(found) for found in zip(*factors, strict=True))
    units = -(-size[0] // (SIDE * across)) * -(-size[1] // (SIDE * down))
    blocks = sum(across * down for across, down in factors)
    # More of them do nothing. The first code of a table is of zeros, and stands for a level at least, whose size
    # follows; in a refining scan so does a bit of each level.
    first = [
        (next(length for length, count in enumerate(table[:LONGEST_CODE], 1) if count), table[LONGEST_CODE])
        for table in codes.values()
        if any(table[:LONGEST_CODE]) and len(table) > LONGEST_CODE
    ]
    most = MOST_LEVELS * (1 + max((length + symbol % 16 for length, symbol in first), default=0))
    zeros = min(units, interval or units) * blocks * most // 8
    charge_bitmap_work(zeros)
    return data + bytes(zeros) + JPEG_END


def _first_in_two(data: bytes) -> bytes:
    """The file with the two blocks of its first sample as samples of their own, so that libjpeg finds all alike. The
    levels of these two mean nothing, as each is stored as the difference from the other."""
    out = bytearray(data[:2])
    for marker, start, end in parts_of(data):
        part = data[start:end]
        if marker in HUFFMAN_FRAMES:
            first, *others = [table for _, _, table in components_of(part)]
            part = _frame_of(part, [bytes((name, 0x11, table)) for name, table in enumerate((first, first, *others))])
        elif marker == JPEG_SCAN:
            first, *others = [tables for _, tables in components_of(part)]
            header = 7 + 2 * len(others)
            part = scan_header(enumerate((first, first, *others)), part[header : header + 3]) + part[header + 3 :]
        out += part
    return bytes(out + JPEG_END)


def _frame_of(part: bytes, samples: Sequence[bytes]) -> bytes:
    """A frame of these samples in place of its own, for a picture as large as the largest of them."""
    before, after = (
        [max(factors) for factors in zip(*(divmod(factors, 16) for _, factors, _ in found), strict=True)]
        for found in (components_of(part), samples)
    )
    height, width = struct.unpack_from(">HH", part, 5)
    width, height = (
        -(-length * new // max(old, 1)) for length, new, old in zip((width, height), after, before, strict=True)
    )
    return segment(part[1], part[4:5] + struct.pack(">HHB", height, width, len(samples)) + b"".join(samples))


def _huffman_tables(part: bytes) -> Iterator[tuple[int, bytes]]:
    """The kind and number of each table in a segment, and the table."""
    at = 4
    while at + 1 + LONGEST_CODE <= len(part):
        end = at + 1 + LONGEST_CODE + sum(part[at + 1 : at + 1 + LONGEST_CODE])
        yield part[at], part[at + 1 : end]
        at = end


def _scans_apart(frame: bytes, part: bytes, tables: dict[int, bytes], interval: int, most: int) -> bytes:
    """The scan as it is, or one for each of its samples."""
    sampling = {name: divmod(factors, 16) for name, factors, _ in components_of(frame)}
    scan = components_of(part)
    header = 5 + 2 * len(scan)
    spectrum, pixels = part[header : header + 3], part[header + 3 :]
    height, width = struct.unpack_from(">HH", frame, 5)
    if len(scan) < 2 or any(name not in sampling for name, _ in scan):
        return part
    if sum(across * down for across, down in (sampling[name] for name, _ in scan)) <= most:
        return part
    factors = [factor for found in sampling.values() for factor in found]
    progressive = frame[1] == JPEG_PROGRESSIVE
    if min(factors) < 1 or max(factors) > LARGEST_SAMPLING or not width or not height or len(spectrum) < 3:
        return part  # Which no decoder reads.
    if progressive and spectrum[1]:
        return part  # Which no decoder reads.
    refining = progressive and spectrum[2] >= 0x10
    # A progressive scan of several samples has only their levels, or another bit for each.
    flat = (0, "0" if refining else "" if progressive else NO_SLOPES)
    try:
        steps = {numbers: _steps_of_sample(tables, numbers, flat) for numbers in {numbers for _, numbers in scan}}
    except KeyError:
        raise DamagedImage("a JPEG image without the tables of a scan") from None
    most_across, most_down = (max(found) for found in zip(*sampling.values(), strict=True))
    in_row, rows = -(-width // (SIDE * most_across)), -(-height // (SIDE * most_down))
    planes, blocks = [], []
    for name, numbers in scan:
        across, down = sampling[name]
        planes.append(Plane(across, down, -(-width * across // (SIDE * most_across))))
        blocks += [(name, *steps[numbers])] * (across * down)
    charge_bitmap_work(len(pixels) * READING_WORK + in_row * rows * len(blocks) * BLOCK_WORK)
    units = read_units(pixels, blocks, in_row * rows, interval, flat)
    lines = read_lines(units, in_row, planes, without_levels if refining else with_levels)
    out = segment(JPEG_TABLES, b"\0" + LEVEL_TABLE)
    for (name, numbers), (_, down, columns), found in zip(scan, planes, lines, strict=True):
        seen = found[: -(-height * down // (SIDE * most_down))]
        out += segment(JPEG_INTERVAL, struct.pack(">H", columns))
        out += segment(JPEG_SCAN, bytes((1, name, numbers & 15)) + spectrum) + intervals(seen)
    # Further scans may count on what was there before.
    out += segment(JPEG_TABLES, b"\0" + tables[0]) if 0 in tables else b""
    return out + segment(JPEG_INTERVAL, struct.pack(">H", interval))


def _steps_of_sample(tables: dict[int, bytes], numbers: int, flat: Block) -> tuple[Steps, Steps]:
    """How the codes of a sample are read, by the numbers of its tables and what a block without data has."""
    _, slopes = flat
    levels = [(0, 0)] * (1 << LONGEST_CODE) if slopes == "0" else level_steps(huffman_codes(tables[numbers >> 4]))
    if slopes == NO_SLOPES:
        return levels, slope_steps(huffman_codes(tables[0x10 | numbers & 15]))
    return levels, [(len(slopes), MOST_LEVELS)] * (1 << LONGEST_CODE)
