"""TrueType fonts whose programs get the answers of Windows' rasterizer.

Instructions can ask for the state of the rasterizer with GETINFO. Windows says
that a glyph is stretched if the scales across and down are not the same, be the
difference ever so small, and many fonts then turn their instructions off. FreeType
never says so, and gives another version. ``answering`` makes a copy of a font for
it with the right answers: an instruction of its own takes the place of GETINFO.

SCANCTRL says up to which size glyphs have dropout control, and whether they have it
where they are rotated or stretched, which FreeType never says of them either.
``deciding`` makes a copy where another instruction tells FreeType only yes or no.
"""

from io import BytesIO
from itertools import pairwise

from fontTools.ttLib import TTFont, newTable
from fontTools.ttLib.tables.DefaultTable import DefaultTable
from fontTools.ttLib.tables.ttProgram import Program

from .components import glyph_program

GETINFO = 0x88
SCANCTRL = 0x85
MPPEM = 0x4B
VERSION = 42
REPLACEMENT, DECISION, UNSIZED = 0xA0, 0xA1, 0xA2  # Opcodes without a meaning, which IDEF can give one.
NPUSHB, NPUSHW, PUSHB, PUSHW = 0x40, 0x41, 0xB0, 0xB8

STACK = 5  # What ``_definition`` needs at most.


def _without_remainder(number: int) -> tuple[int, ...]:
    """The top of the stack less what is left of it after a division by a power of two."""
    push = PUSHW, *(64 * number).to_bytes(2, "big")
    return (*push, 0x62, *push, 0x63)  # DIV and MUL, which count in 1/64


def _definition(*, stretched: bool) -> bytes:
    """An IDEF of the replacement: GETINFO, with bits of its answer changed if those of the selector ask for them."""
    version = (
        *(0x20, 0x20, *_without_remainder(2), 0x61),  # DUP, DUP, SUB: whether bit 1 of the selector is set
        # IF, SWAP, the answer without its first 8 bits, VERSION, ADD, SWAP, EIF
        *(0x58, 0x23, *_without_remainder(256), PUSHB, VERSION, 0x60, 0x23, 0x59),
    )
    stretch = (
        *(0x20, *_without_remainder(8), 0x61),  # DUP, SUB: the selector modulo 8
        *(PUSHB, 4, 0x53, 0x58, PUSHW, 2, 0, 0x60, 0x59),  # 4, GTEQ, IF, 512, ADD, EIF
    )
    return bytes(
        (
            *(PUSHB, REPLACEMENT, 0x89),  # IDEF
            *(0x20, GETINFO, 0x23),  # DUP, GETINFO, SWAP: the answer and the selector
            *version,
            *(stretch if stretched else (0x21,)),  # POP
            0x2D,  # ENDF
        )
    )


def _opcodes(program: bytes):
    """Each opcode of a program and where it is, but not the numbers that it pushes."""
    at = 0
    while at < len(program):
        opcode = program[at]
        yield at, opcode
        at += 1
        if opcode in (NPUSHB, NPUSHW) and at < len(program):
            at += 1 + program[at] * (1 + (opcode == NPUSHW))
        elif PUSHB <= opcode < PUSHW:
            at += opcode - PUSHB + 1
        elif PUSHW <= opcode < PUSHW + 8:
            at += 2 * (opcode - PUSHW + 1)


def _replaced(program: bytes, others: dict[int, int]) -> bytes:
    """A program with the other opcode for each that has one."""
    result = bytearray(program)
    for at, opcode in _opcodes(program):
        result[at] = others.get(opcode, opcode)
    return bytes(result)


def controls_scan(data: bytes, index: int = 0) -> bool:
    """Whether the programs that a face runs for all its glyphs turn dropout control on or off."""
    with TTFont(BytesIO(data), fontNumber=index, lazy=True) as font:
        programs = [font[tag].program.getBytecode() for tag in ("fpgm", "prep") if tag in font]
    return any(opcode == SCANCTRL for program in programs for _, opcode in _opcodes(program))


def answering(data: bytes, index: int = 0, *, stretched: bool) -> bytes | None:
    """A copy of one face for glyphs of a kind, or None if its programs do not ask about the rasterizer."""
    with TTFont(BytesIO(data), fontNumber=index, lazy=True, recalcBBoxes=False, recalcTimestamp=False) as font:
        programs = {tag: font[tag].program for tag in ("fpgm", "prep") if tag in font}
        codes = {tag: program.getBytecode() for tag, program in programs.items()}
        changed = {tag: _replaced(code, {GETINFO: REPLACEMENT}) for tag, code in codes.items()}
        if changed == codes:
            return None
        first = next(iter(changed))
        for tag, code in changed.items():
            programs[tag].fromBytecode(_definition(stretched=stretched) + code if tag == first else code)
        font["maxp"].maxInstructionDefs += 1
        font["maxp"].maxStackElements += STACK
        output = BytesIO()
        font.save(output, reorderTables=False)
    return output.getvalue()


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
    with TTFont(BytesIO(data), fontNumber=index, lazy=True, recalcBBoxes=False, recalcTimestamp=False) as font:
        if "glyf" not in font:
            return None
        programs = {tag: font[tag].program.getBytecode() for tag in ("fpgm", "prep") if tag in font}
        asked = any(opcode == SCANCTRL for code in programs.values() for _, opcode in _opcodes(code))
        glyphs = bytearray(font.reader["glyf"])
        for start, end in pairwise(font["loca"].locations):
            if SCANCTRL in glyphs[start:end] or not sized:
                first, last = (start + at for at in glyph_program(glyphs[start:end]))
                code = bytes(glyphs[first:last])
                glyphs[first:last] = changed = _replaced(code, others)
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
            table.program.fromBytecode(code + _replaced(programs.get(tag, b""), others))
            code = b""
        font["glyf"] = table = DefaultTable("glyf")
        table.data = bytes(glyphs)
        font["maxp"].maxInstructionDefs += 2
        font["maxp"].maxStackElements += DECISION_STACK
        output = BytesIO()
        font.save(output, reorderTables=False)
    return output.getvalue()
