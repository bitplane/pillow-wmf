"""TrueType fonts whose programs tell FreeType whether glyphs have dropout control.

SCANCTRL says up to which size glyphs have it, and whether they have it where they are rotated or stretched, which
FreeType never says of them. ``deciding`` makes a copy where another instruction tells FreeType only yes or no.
"""

import re
import struct
from functools import lru_cache
from io import BytesIO
from itertools import pairwise

from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables.DefaultTable import DefaultTable
from fontTools.ttLib.tables.ttProgram import Program

from .components import glyph_program
from .font_tables import NumberedFont

SCANCTRL = 0x85
MPPEM = 0x4B
DECISION, UNSIZED = 0xA1, 0xA2  # Opcodes without a meaning, which IDEF can give one.

NPUSHB, NPUSHW, PUSHB, PUSHW = 0x40, 0x41, 0xB0, 0xB8
# An instruction that pushes numbers with those that it has room for. The two that say how many are found by that byte.
_PUSHES = re.compile(
    b"|".join(
        (
            *(b"%c.{0,%d}" % (PUSHB + more, 1 + more) for more in range(8)),
            *(b"%c.{0,%d}" % (PUSHW + more, 2 + 2 * more) for more in range(8)),
            rb"[\x40\x41].?",
        )
    ),
    re.DOTALL,
)


@lru_cache(maxsize=4)
def _table(others) -> bytes:
    """What ``bytes.translate`` needs, which is the same for all glyphs of a font."""
    table = bytearray(range(256))
    for opcode, other in others:
        table[opcode] = other
    return bytes(table)


def pieces(program: bytes) -> list[bytes]:
    """A program in turns: opcodes without numbers, of which there may be none, and an instruction that pushes some."""
    parts, at, search = [], 0, _PUSHES.search
    while push := search(program, at):
        start, end = push.span()
        if (opcode := program[start]) <= NPUSHW and end - start == 2:
            end += program[start + 1] << opcode - NPUSHB
        parts += program[at:start], program[start:end]
        at = end
    parts.append(program[at:])
    return parts


def opcodes(program: bytes) -> frozenset[int]:
    """The opcodes in a program but for those that push numbers."""
    return frozenset(b"".join(pieces(program)[::2]))


def replaced(program: bytes, others: dict[int, int]) -> bytes:
    """A program with the other opcode for each that has one."""
    parts, table = pieces(program), _table(tuple(others.items()))
    parts[::2] = (part.translate(table) for part in parts[::2])
    return b"".join(parts)


def _file(font: NumberedFont) -> bytes:
    """A font with what changed of it, without the checksums, which take long and FreeType does not look at."""
    # The others follow from ``loca`` when it is made.
    tables = {
        tag: font.getTableData(tag) for tag in sorted(font.keys(), key=lambda tag: tag != "loca") if tag != "GlyphOrder"
    }
    directory = [struct.pack(">4s4H", font.sfntVersion.encode("latin-1"), len(tables), 0, 0, 0)]
    offset = 12 + 16 * len(tables)
    parts = []
    for tag, data in sorted(tables.items()):
        directory.append(struct.pack(">4s3L", tag.encode("latin-1"), 0, offset, len(data)))
        parts.append(data + bytes(-len(data) % 4))
        offset += len(parts[-1])
    return b"".join(directory + parts)


def controls_scan(data: bytes, index: int = 0) -> bool:
    """Whether the programs that a face runs for all its glyphs turn dropout control on or off."""
    with TTFont(BytesIO(data), fontNumber=index, lazy=True) as font:
        programs = [font[tag].program.getBytecode() for tag in ("fpgm", "prep") if tag in font]
    return any(SCANCTRL in opcodes(program) for program in programs)


def _decision(*, rotated: bool, stretched: bool) -> str:
    """An IDEF of SCANCTRL for glyphs of a kind, which turns dropout control on for every size or off."""
    remainder = "DUP[] PUSHW[] {0} DIV[] PUSHW[] {0} MUL[] SUB[]".format
    # Whether the bits above the threshold ask for glyphs of the kind, and whether it did before.
    asks = "SWAP[] DUP[] {} PUSHB[] {} GTEQ[] PUSHB[] 3 MINDEX[] OR[]".format
    return " ".join(
        (
            f"PUSHB[] {DECISION} IDEF[]",
            "DUP[] PUSHB[] 0 LT[] IF[] PUSHW[] 16384 DUP[] ADD[] DUP[] ADD[] ADD[] EIF[]",  # It has 16 bits, no sign.
            f"DUP[] {remainder(64 * 256)} DUP[] PUSHB[] 255 EQ[] SWAP[]",
            # The pixels per em down, whatever way the program measures.
            "GPV[] SPVTCA[0] MPPEM[] PUSHB[] 3 MINDEX[] PUSHB[] 3 MINDEX[] SPVFS[] GTEQ[] OR[]",
            f"SWAP[] PUSHW[] {64 * 256} DIV[] DUP[] {remainder(64 * 2)} PUSHB[] 3 MINDEX[] AND[]",
            asks(remainder(64 * 4), 2) if rotated else "",
            asks(remainder(64 * 8), 4) if stretched else "",
            "SWAP[] POP[] IF[] PUSHW[] 511 SCANCTRL[] ELSE[] PUSHB[] 0 SCANCTRL[] EIF[] ENDF[]",
        )
    )


DECISION_STACK = 8  # What ``_decision`` needs at most.


def deciding(data: bytes, index: int = 0, *, rotated: bool, stretched: bool, sized: bool) -> bytes | None:
    """A copy of one face that turns dropout control on or off for glyphs of a kind, or None if no program does.

    Without a size, the programs see that of the em in font units. Dropout control goes by the glyphs' own all the same.
    """
    others = {SCANCTRL: DECISION} if sized else {SCANCTRL: DECISION, MPPEM: UNSIZED}
    with NumberedFont(BytesIO(data), fontNumber=index, lazy=True, recalcBBoxes=False, recalcTimestamp=False) as font:
        if "glyf" not in font:
            return None
        programs = {tag: font[tag].program.getBytecode() for tag in ("fpgm", "prep") if tag in font}
        asked = any(SCANCTRL in opcodes(code) for code in programs.values())
        glyphs = bytearray(font.reader["glyf"])
        for start, end in pairwise(font["loca"].locations):
            if SCANCTRL in glyphs[start:end] or not sized:
                first, last = (start + at for at in glyph_program(glyphs[start:end]))
                code = bytes(glyphs[first:last])
                glyphs[first:last] = changed = replaced(code, others)
                asked |= DECISION in changed and changed != code
        if not asked:
            return None
        definitions = _decision(rotated=rotated, stretched=stretched).split()
        definitions += f"PUSHB[] {UNSIZED} IDEF[] PUSHW[] {font['head'].unitsPerEm} ENDF[]".split()
        program = Program()
        program.fromAssembly(definitions)
        code = program.getBytecode()
        for tag in programs or ("prep",):
            table = font[tag] = newTable(tag)
            table.program = Program()
            table.program.fromBytecode(code + replaced(programs.get(tag, b""), others))
            code = b""
        font["glyf"] = table = DefaultTable("glyf")
        table.data = bytes(glyphs)
        font["maxp"].maxInstructionDefs += 2
        font["maxp"].maxStackElements += DECISION_STACK
        return _file(font)
