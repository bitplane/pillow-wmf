"""What making a named style of a variable font takes, told before it is made.

A few kilobytes can say how each of thousands of glyphs changes in thousands of ways, all of them at many points. So a
font that comes from anyone is asked first how much of everything it has.
"""

import struct
from dataclasses import dataclass
from io import BytesIO
from math import prod

from .components import Composites
from .font_tables import NumberedFont, reading_font
from .font_variations import ADVANCES, compared, variation_store

# In units of about 10 nanoseconds, as a ``WorkClock`` counts, and measured on fonts that are full of nothing else: a
# style by itself, each of its glyphs, characters, bytes and points, each number that changes with the design, and what
# is looked at to name it.
STYLE_WORK, GLYPH_WORK, CHARACTER_WORK, BYTE_WORK, POINT_WORK = 1_000_000, 8000, 100, 2, 200
NUMBER_WORK, NAME_WORK = 100, 15
# As how many numbers the part of a change counts that says how far it reaches on an axis.
AXIS_NUMBERS = 4
# The bytes that it takes for each number of the largest set and each glyph while it is made, and for each point, and
# each glyph and character, as long as it is there.
NUMBER_BYTES, GLYPH_BYTES, POINT_BYTES, ENTRY_BYTES = 128, 2048, 64, 256
SHARED_POINTS = 0x8000
CHANGES = 0x0FFF


@dataclass(frozen=True)
class StyleCost:
    """What a style takes: time in units of 10 nanoseconds, and bytes of memory while it is made and afterwards."""

    work: int
    peak: int
    kept: int


def style_cost(data: bytes, index: int, characters: int) -> StyleCost:
    """About what each named style of a variable font that maps so many characters takes to make."""
    with reading_font(), NumberedFont(BytesIO(data), fontNumber=index, lazy=True) as font:
        axes, glyphs, points = len(font["fvar"].axes), font.getGlyphCount(), 0
        # Tables may share their bytes, and then each gets a copy.
        size = sum(table.length for table in font.reader.tables.values())
        sets = [0]
        for tag in ("avar", "GDEF", "MVAR", *(ADVANCES if "CFF2" in font else ())):
            table = font.getTableData(tag) if tag in font else b""
            if table and (at := variation_store(tag, table)):
                sets.append(_stored_numbers(table, at, axes))
        if "cvar" in font:
            sets.append(_numbers(font.getTableData("cvar"), 4, 0, len(font.getTableData("cvt ")) // 2, axes))
        if "gvar" in font and "glyf" in font:
            outlines, starts = font.getTableData("glyf"), font["loca"].locations
            composites = Composites(lambda glyph: outlines[starts[glyph] : starts[glyph + 1]], glyphs)
            for glyph, changes in enumerate(_changes(font.getTableData("gvar"), glyphs)):
                # Those of a composite glyph move its components. Its box is that of all their points.
                own = len(composites.components(glyph)) or composites.size(glyph)[1]
                points += own + composites.size(glyph)[1]
                size += len(changes)
                if changes:
                    sets.append(_numbers(changes, 0, 0, own + 4, axes))
        work = STYLE_WORK + GLYPH_WORK * glyphs + CHARACTER_WORK * characters + BYTE_WORK * size + POINT_WORK * points
        work += NUMBER_WORK * sum(sets) + NAME_WORK * compared(font)
        kept = size + POINT_BYTES * points + ENTRY_BYTES * (glyphs + characters)
        return StyleCost(work, kept + GLYPH_BYTES * glyphs + NUMBER_BYTES * max(sets), kept)


def _changes(table: bytes, glyphs: int):
    """What ``gvar`` has for each glyph. Glyphs may share it."""
    flags, start = struct.unpack_from(">HI", table, 14)
    kind, unit = ("I", 1) if flags & 1 else ("H", 2)
    ends = struct.unpack_from(f">{glyphs + 1}{kind}", table, 20)
    for first, last in zip(ends, ends[1:], strict=False):
        yield table[start + first * unit : start + last * unit]


def _numbers(table: bytes, at: int, start: int, points: int, axes: int) -> int:
    """How many numbers the changes of one glyph have, or those of ``cvar``: each has one for every point."""
    count, offset = struct.unpack_from(">2H", table, at)
    if count & SHARED_POINTS:
        # Unless it names the points that it has them for, which may be more than there are.
        named = table[start + offset]
        points = max(points, (named & 0x7F) << 8 | table[start + offset + 1] if named & 0x80 else named)
    return (count & CHANGES) * (points + AXIS_NUMBERS * axes)


def _stored_numbers(table: bytes, at: int, axes: int) -> int:
    """How many numbers a variation store has. Its parts may share their bytes."""
    places, count = struct.unpack_from(">IH", table, at + 2)
    total = AXIS_NUMBERS * prod(struct.unpack_from(">2H", table, at + places))
    for offset in struct.unpack_from(f">{count}I", table, at + 8):
        items, _, regions = struct.unpack_from(">3H", table, at + offset)
        total += (items + AXIS_NUMBERS * axes) * (regions + 2)
    return total
