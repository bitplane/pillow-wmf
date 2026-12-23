"""TrueType fonts whose programs get the answers of Windows' rasterizer.

Instructions can ask for the state of the rasterizer with GETINFO. Windows says
that a glyph is stretched if the scales across and down are not the same, be the
difference ever so small, and many fonts then turn their instructions off. FreeType
never says so, and gives another version. ``answering`` makes a copy of a font for
it with the right answers: an instruction of its own takes the place of GETINFO.
"""

from io import BytesIO

from fontTools.ttLib import TTFont

GETINFO = 0x88
SCANCTRL = 0x85
VERSION = 42
REPLACEMENT = 0xA0  # An opcode without a meaning, which IDEF can give one.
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


def _replaced(program: bytes) -> bytes:
    """A program with the other opcode for each GETINFO."""
    result = bytearray(program)
    for at, opcode in _opcodes(program):
        if opcode == GETINFO:
            result[at] = REPLACEMENT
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
        changed = {tag: _replaced(code) for tag, code in codes.items()}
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
