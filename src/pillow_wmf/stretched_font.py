"""TrueType fonts whose programs learn that their glyphs are stretched.

Instructions can ask for the state of the rasterizer with GETINFO. Windows says
that a glyph is stretched if the scales across and down are not the same, be the
difference ever so small, and many fonts then turn their instructions off. FreeType
never says so. ``reporting_stretch`` gives FreeType a copy of a font in which the
answer contains it: an instruction of its own takes the place of GETINFO.
"""

from io import BytesIO

from fontTools.ttLib import TTFont

GETINFO = 0x88
REPLACEMENT = 0xA0  # An opcode without a meaning, which IDEF can give one.
NPUSHB, NPUSHW, PUSHB, PUSHW = 0x40, 0x41, 0xB0, 0xB8

# GETINFO, plus 512 if the selector on the stack asks for stretching with its bit 4.
DEFINITION = bytes(
    (
        *(PUSHB, REPLACEMENT, 0x89),  # IDEF
        *(0x20, GETINFO, 0x23),  # DUP, GETINFO, SWAP: the answer and the selector
        *(0x20, PUSHW, 2, 0, 0x62, PUSHW, 2, 0, 0x63, 0x61),  # DUP, 512, DIV, 512, MUL, SUB: the selector modulo 8
        *(PUSHB, 4, 0x53, 0x58, PUSHW, 2, 0, 0x60, 0x59),  # 4, GTEQ, IF, 512, ADD, EIF
        0x2D,  # ENDF
    )
)
STACK = 4  # What that needs at most.


def _replaced(program: bytes) -> bytes:
    """A program with the other opcode for each GETINFO, but not for numbers that it pushes."""
    result, at = bytearray(program), 0
    while at < len(program):
        opcode = program[at]
        if opcode == GETINFO:
            result[at] = REPLACEMENT
        at += 1
        if opcode in (NPUSHB, NPUSHW) and at < len(program):
            at += 1 + program[at] * (1 + (opcode == NPUSHW))
        elif PUSHB <= opcode < PUSHW:
            at += opcode - PUSHB + 1
        elif PUSHW <= opcode < PUSHW + 8:
            at += 2 * (opcode - PUSHW + 1)
    return bytes(result)


def reporting_stretch(data: bytes, index: int = 0) -> bytes | None:
    """A copy of one face for stretched glyphs, or None if its programs do not ask about the rasterizer."""
    with TTFont(BytesIO(data), fontNumber=index, lazy=True, recalcBBoxes=False, recalcTimestamp=False) as font:
        programs = {tag: font[tag].program for tag in ("fpgm", "prep") if tag in font}
        codes = {tag: program.getBytecode() for tag, program in programs.items()}
        changed = {tag: _replaced(code) for tag, code in codes.items()}
        if changed == codes:
            return None
        first = next(iter(changed))
        for tag, code in changed.items():
            programs[tag].fromBytecode(DEFINITION + code if tag == first else code)
        font["maxp"].maxInstructionDefs += 1
        font["maxp"].maxStackElements += STACK
        output = BytesIO()
        font.save(output, reorderTables=False)
    return output.getvalue()
