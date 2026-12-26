"""What Windows makes of TrueType instructions that work across ClearType's stripes, told to FreeType in IDEFs.

FreeType moves nothing across, or for a font that asks for it everything by whole pixels. Windows rounds across to
sixteenths of a pixel. For fonts that do not ask for it, it leaves out just the instructions that such fonts use for
corrections at single sizes. ``adapted`` has FreeType move everything, and gives other opcodes to the instructions that
Windows has other ways for.
"""

import re
from functools import lru_cache

from fontTools.ttLib.tables.ttProgram import Program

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
IUP, SHPIX, DELTAP, INSTCTRL = 0x30, 0x38, (0x5D, 0x71, 0x72), 0x8E
GC = 0x46  # The one for where a point is now.
# Opcodes without a meaning, but for the one that ``font_queries.answering`` gives one, and one that has a meaning in
# variable fonts. FreeType leaves another number on the stack for 0x92, whatever it does.
FREE = 0x28, 0x7B, 0x83, 0x84, 0x8F, 0x90, *range(0x93, 0xA0), *range(0xA1, 0xB0)
VARIABLE = 0x91
# Functions that Windows knows: they move points by a distance from one size to another, or at one size.
KNOWN = bytes.fromhex("4b53234b515a58381b212159"), bytes.fromhex("4b5458381b212159")

# What the replacements remember in the storage area, past the font's own: whether text is in ClearType, whether a
# glyph's program runs, whether the font asks for the native mode, whether glyphs go without what the font's own
# program set, the state that instructions cannot ask for, which every glyph starts with, how many points it has, and
# of the part that a composite glyph has its metrics from, the advance as scaled and as its instructions left it.
SLOTS = (
    *("CLEARTYPE", "GLYPH", "NATIVE", "DEFAULTS", "FIRST_LEAST", "FIRST_CUTIN", "LEAST", "CUTIN", "WHOLE"),
    *("ZONE0", "ZONE1", "ZONE2", "FREEDOM_X", "FREEDOM_Y", "POINTS", "SCALED", "FITTED"),
)
STACK = 24  # What the replacements need at most.
SIXTEENTH = "PUSHW[] 1024 MUL[] ROUND[00] PUSHW[] 1024 DIV[]"  # Round to one, where ROUND goes to whole pixels.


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
    return _joined(pieces(program), _table(tuple(others.items())))


def _joined(parts, table):
    parts = parts.copy()
    parts[::2] = (part.translate(table) for part in parts[::2])
    return b"".join(parts)


_INSTRUCTION = re.compile(r"\S+\[\S*\](?: -?\d+)*")


@lru_cache(maxsize=1024)
def _instruction(text) -> bytes:
    """One instruction, with the numbers after it if it pushes some."""
    program = Program()
    program.fromAssembly(text)
    return program.getBytecode()


def _of_pairs(text) -> str:
    """Do something with each pair of numbers under their count, which is above them then."""
    # FreeType stops programs that jump back too often, so each jump is for several pairs.
    several = f"DUP[] IF[] PUSH[] 1 SUB[] {text} EIF[] " * 8
    return f"""DEPTH[] PUSH[] 1 SUB[] PUSH[] 32 MUL[] MIN[] PUSH[] 0 MAX[]
        REPEAT {several} DUP[] WHILE POP[]"""


def _definitions(vertical, corrected) -> dict[int, str]:
    """The replacement of each opcode, with the storage slots by name. The one of SHPIX is for the known functions."""
    # Any slant counts, so the part of the direction across is the condition.
    across = "GPV[] SWAP[] POP[]" if vertical else "GPV[] POP[]"
    fine = f"PUSH[] GLYPH RS[] {across} AND[] PUSH[] WHOLE RS[] NOT[] AND[]"
    rounds = f"PUSH[] GLYPH RS[] PUSH[] WHOLE RS[] NOT[] AND[] IF[] {SIXTEENTH} ELSE[] ROUND[00] EIF[]"
    # A point goes to a place, or in the twilight zone, where that would change its original place, by the difference.
    settles = """PUSH[] ZONE0 RS[] SZP2[] {} PUSH[] ZONE0 RS[]
        IF[] SCFS[] ELSE[] PUSH[] 2 CINDEX[] GC[0] SUB[] SHPIX[] EIF[] PUSH[] ZONE2 RS[] SZP2[]""".format
    settle = settles(f"DUP[] GC[0] {SIXTEENTH}")
    # The control value above the point on the stack, or the point's own place if that is too far from it.
    near = f"""PUSH[] 2 CINDEX[] GC[0] DUP[] PUSH[] 3 CINDEX[] SUB[] ABS[] PUSH[] CUTIN RS[] GT[]
        IF[] SWAP[] EIF[] POP[] {SIXTEENTH}"""
    # A point's distance from reference point 0, by one of the twilight zone that is put there.
    measure = """PUSH[] 0 SZP1[] PUSH[] SCRATCH 0 MSIRP[0] PUSH[] 1 SZP0[] PUSH[] SCRATCH MD[0]
        PUSH[] ZONE0 RS[] SZP0[] PUSH[] 1 SZP1[]"""
    least = "PUSH[] LEAST RS[] PUSH[] 32 MUL[]"
    apiece = f"DUP[] ABS[] {least} LT[] IF[] PUSH[] 0 LT[] {least} SWAP[] IF[] NEG[] EIF[] EIF[]"
    measured = f"PUSH[] CLEARTYPE RS[] {across} AND[]"
    compatible = "PUSH[] 0 3 INSTCTRL[] {} PUSH[] 4 3 INSTCTRL[]".format
    obeyed = "PUSH[] NATIVE RS[] PUSH[] CLEARTYPE RS[] NOT[] OR[]"

    def leaves(instruction):
        if not vertical:
            return compatible(instruction)
        return f"""GFV[] PUSH[] FREEDOM_Y SWAP[] WS[] PUSH[] FREEDOM_X SWAP[] WS[] SFVTCA[1] {compatible(instruction)}
            PUSH[] FREEDOM_X RS[] PUSH[] FREEDOM_Y RS[] SFVFS[]"""

    def corrects(instruction, zone, dropped, left):
        """As FreeType does it for fonts that do not ask for the native mode: up, and just for some points. The font's
        own program has nothing left out but across."""
        always = obeyed + f" PUSH[] {zone} RS[] {across} OR[] NOT[] OR[]" * vertical
        return f"""{always} IF[] {instruction} ELSE[] PUSH[] GLYPH RS[] IF[] {left}
            ELSE[] {across} IF[] {dropped} ELSE[] {instruction} EIF[] EIF[] EIF[]"""

    def keeps(slot, name):
        return f"DUP[] PUSH[] {slot} SWAP[] WS[] {name}[]"

    drops = _of_pairs("SWAP[] POP[] SWAP[] POP[]")

    def deltas(instruction):
        """The points after the glyph's own are its origin and its advance."""
        if not corrected:
            return corrects(instruction, "ZONE0", drops, leaves(instruction))
        one = f"PUSH[] 1 {instruction}"
        pair = f"ROLL[] ROLL[] DUP[] PUSH[] POINTS RS[] LT[] IF[] {leaves(one)} ELSE[] {one} EIF[]"
        left = f"PUSH[] ZONE0 RS[] {across} AND[] IF[] {_of_pairs(pair)} ELSE[] {leaves(instruction)} EIF[]"
        return corrects(instruction, "ZONE0", drops, left)

    others = {
        0x2F: f"{fine} IF[] DUP[] MDAP[0] {settle} ELSE[] MDAP[1] EIF[]",
        0x3F: f"""{fine} IF[] PUSH[] ZONE0 RS[] IF[]
            RCVT[] SWAP[] DUP[] MDAP[0] SWAP[] {settles(near)}
            ELSE[] PUSH[] 2 CINDEX[] SWAP[] MIAP[0] {settle} EIF[] ELSE[] MIAP[1] EIF[]""",
        0x68: f"{fine} IF[] {SIXTEENTH} ELSE[] ROUND[00] EIF[]",
        IUP: f"{obeyed} IF[] IUP[0] ELSE[] {compatible('IUP[0]')} EIF[]",
        IUP + 1: f"{obeyed} IF[] IUP[1] ELSE[] {compatible('IUP[1]')} EIF[]",
        SHPIX: corrects("SHPIX[]", "ZONE2", "POP[] POP[]", leaves("SHPIX[]")),
        **{code: deltas(f"DELTAP{i}[]") for i, code in enumerate(DELTAP, 1)},
    }
    for sets in range(2):
        others[0x3A + sets] = f"""PUSH[] NATIVE RS[] NOT[] {measured} AND[] PUSH[] ZONE1 RS[] AND[]
            IF[] POP[] DUP[] {measure} EIF[] MSIRP[{sets}]"""
        for kept, near in ((0, 1), (1, 0), (1, 1)):
            code = 16 * sets + 8 * kept + 4 * near
            how, end = f"[{sets}{kept}{near}00]", f"{rounds * near} {apiece * kept}"
            others[0xC0 + code] = f"""{measured} PUSH[] ZONE1 RS[] AND[]
                IF[] DUP[] MDRP[00000] DUP[] {measure} {end} MSIRP[{sets}] ELSE[] MDRP{how} EIF[]"""
            original = f"""PUSH[] 2 CINDEX[] MDRP[00000] PUSH[] 2 CINDEX[] {measure}
                DUP[] PUSH[] 3 CINDEX[] SUB[] ABS[] PUSH[] CUTIN RS[] PUSH[] 4 MUL[] GT[] IF[] SWAP[] EIF[] POP[]"""
            # In the twilight zone the point starts from the control value itself.
            others[0xE0 + code] = f"""{measured} IF[] PUSH[] ZONE1 RS[]
                IF[] PUSH[] 2 CINDEX[] SWAP[] MIRP[00000] DUP[] {measure} {original * near} {end} MSIRP[{sets}]
                ELSE[] PUSH[] 2 CINDEX[] PUSH[] 2 CINDEX[] MIRP[{sets}0000] RCVT[] DUP[] {end} SWAP[] SUB[]
                    PUSH[] 0 SZP2[] SHPIX[] PUSH[] ZONE2 RS[] SZP2[] EIF[]
                ELSE[] MIRP{how} EIF[]"""
    return others | {
        INSTCTRL: """DUP[] PUSH[] 3 EQ[] IF[] POP[] PUSH[] 4 EQ[] PUSH[] NATIVE SWAP[] WS[]
            ELSE[] DUP[] PUSH[] 2 EQ[] IF[] PUSH[] DEFAULTS PUSH[] 3 CINDEX[] WS[] EIF[] INSTCTRL[] EIF[]""",
        0x1A: keeps("LEAST", "SMD"),
        0x1D: keeps("CUTIN", "SCVTCI"),
        **{0x13 + zone: keeps(f"ZONE{zone}", f"SZP{zone}") for zone in range(3)},
        0x16: "".join(f"DUP[] PUSH[] ZONE{zone} SWAP[] WS[] " for zone in range(3)) + "SZPS[]",
        # Without rounding, ROFF, both ways are the same.
        **{
            code: f"PUSH[] WHOLE 0 WS[] {name}[]"
            for code, name in ((0x18, "RTG"), (0x19, "RTHG"), (0x3D, "RTDG"), (0x7D, "RDTG"), (0x7C, "RUTG"))
        },
        **{code: f"PUSH[] WHOLE 1 WS[] {name}[]" for code, name in ((0x76, "SROUND"), (0x77, "S45ROUND"))},
    }


def _kind(opcode):
    """The opcode that has the same replacement: those of MDRP, MIRP and ROUND tell apart kinds of distances, which
    mean nothing on screens."""
    if opcode >= 0xC0:
        return opcode & 0xFC
    return 0x68 if 0x68 <= opcode < 0x6C else opcode


def _rounding(offset, steps, contours, control):
    """The program of a glyph that holds a part of another: it rounds the part's offset, in font units, to so many
    64ths of a pixel across and up, or to whole ones without smoothing. ``control`` is the number of a control value that is free for that.

    Shifting contours by how far a point of the twilight zone has moved takes no more than one number for each.
    """
    text = ""
    for axis, units, step in zip((1, 0), offset, steps, strict=True):
        finer = f"PUSH[] CLEARTYPE RS[] IF[] PUSH[] {64 * 64 // step} ELSE[] PUSH[] 64 EIF[]"
        text += f"""SVTCA[{axis}] PUSH[] {control} {units} WCVTF[] PUSH[] {control} RCVT[] DUP[]
            {finer} MUL[] PUSH[] 32 ADD[] FLOOR[] {finer} DIV[] SWAP[] SUB[]
            PUSH[] 0 SZP2[] PUSH[] SCRATCH 0 SCFS[] PUSH[] SCRATCH SWAP[] SHPIX[]
            PUSH[] 0 SZP0[] PUSH[] SCRATCH SRP1[] PUSH[] 1 SZP2[] """
        text += "".join(f"PUSH[] {contour} SHC[1] " for contour in range(contours))
    return text


def adapted(programs, glyphs, *, storage, twilight, vertical, corrected, variable, widened=0, held=(), control=0):
    """The ``programs`` by table and the ``glyphs``' as they are to run, and how many IDEFs are new.

    Each of the ``glyphs`` is a program, how many points it is for, whether composite glyphs have their metrics from
    it, and whether it is a part of any that have them from another part. If ``corrected``, such a part, an accent,
    becomes as much wider or narrower as the letter did before it.

    ``vertical`` is whether the stripes lie up the glyph. ``storage`` and ``twilight`` are how many places and
    points of the twilight zone the font has. One more point is needed. ``None`` if the font leaves no room.

    ``corrected`` is whether a letter's advance is a whole number of pixels that instructions correct at single sizes.
    Letters with GC[0] are not held to have one. In one and the same font Windows corrected letters that place points from
    their advance's end, and not letters that read where it is, whatever flags and tables the font had. GC tells those
    letters apart, but they differ in more than that, and what counts for Windows may be something else in them.

    ``widened`` is by how much of the em simulated bold widens letters before their instructions run, if it does.

    ``held`` are the parts of other glyphs that need a program to round where they are: how many points each has, and
    the arguments of ``_rounding`` before ``control``. Their programs come after those of the ``glyphs``.
    """
    fpgm = programs.get("fpgm", b"")
    programs = {tag: pieces(code) for tag, code in programs.items()}
    glyphs = [(pieces(code), *kind) for code, *kind in glyphs]
    letters = [frozenset(b"".join(parts[::2])) for parts, *_ in glyphs]
    used = frozenset(b"".join(part for parts in programs.values() for part in parts[::2])).union(*letters)
    kinds = {_kind(opcode) for opcode in used}
    texts, unneeded = _definitions(vertical, corrected), {SHPIX}
    known = any(function in fpgm for function in KNOWN)
    if not known and not used.intersection(DELTAP):
        unneeded |= {IUP, IUP + 1}
    if not used & {0x76, 0x77}:
        unneeded |= {0x18, 0x19, 0x3D, 0x7D, 0x7C}
    free = [code for code in (*FREE, *([] if variable else [VARIABLE])) if code not in used]
    if len(free) < 4 or max(storage + len(SLOTS), twilight) > 0x7FFF:
        return None
    names = {name: str(storage + i) for i, name in enumerate(SLOTS)} | {"SCRATCH": str(twilight)}

    def assembled(text):
        parts = []
        for i, part in enumerate(re.split("REPEAT|WHILE", text)):
            words = " ".join([names.get(word, word) for word in part.split()])
            parts.append(b"".join(map(_instruction, _INSTRUCTION.findall(words))))
            if i % 2:
                # Back from the last of the three instructions that jump, which take 5 bytes.
                back = f"PUSHW[] {-len(parts[-1]) - 4}", "SWAP[]", "JROT[]"
                parts.extend(map(_instruction, back))
        return b"".join(parts)

    definitions = []

    def define(text):
        opcode = free.pop()
        definitions.append(assembled(f"PUSH[] {opcode} IDEF[] {text} ENDF[]"))
        return opcode

    # The second point after the glyph's own, the end of its advance, starts from a sixteenth, too. FreeType puts it on
    # a whole pixel, and there it stays where the advance is not across.
    end = SIXTEENTH
    if widened:
        # Bold adds a pixel to the whole advance. The wider letter is fitted to it, so the plain one gets its share.
        end = f"""DUP[] ROUND[00] PUSHB[] 64 ADD[] SWAP[] MPPEM[] PUSHW[] {round(4096 * widened)} MUL[]
            DUP[] ROLL[] ADD[] PUSHB[] 3 CINDEX[] ROLL[] MUL[] SWAP[] DIV[] SUB[]"""
    ends = """PUSH[] GLYPH RS[] {} IF[] PUSH[] POINTS RS[] PUSH[] 1 ADD[]
        DUP[] DUP[] GC[1] {} SWAP[] GC[0] SUB[] SHPIX[] {} EIF[]"""
    # As many points as no letter has: then no correction is one of its advance.
    uncorrected = "PUSH[] POINTS 32767 WS[]"
    share = f"PUSH[] FITTED RS[] MUL[] PUSH[] SCALED RS[] DIV[] {SIXTEENTH}"
    follows = ends.format("PUSH[] SCALED RS[] PUSH[] 0 GT[] AND[]", share, uncorrected)
    ends = ends.format("", end, "")
    begin = """PUSH[] POINTS SWAP[] WS[] {}
        PUSH[] LEAST PUSH[] FIRST_LEAST RS[] WS[] PUSH[] CUTIN PUSH[] FIRST_CUTIN RS[] WS[]
        PUSH[] WHOLE 0 WS[] PUSH[] ZONE0 1 WS[] PUSH[] ZONE1 1 WS[] PUSH[] ZONE2 1 WS[]"""
    reading = [corrected and GC in letter for letter in letters]
    ends = "" if vertical else ends
    starts = define(begin.format("" if corrected else ends))
    starts_reading = define(begin.format(ends + uncorrected)) if any(reading) else starts
    lends = b""
    starts_following = starts
    if corrected and not vertical and any(follower for *_, follower in glyphs):
        starts_following = define(begin.format(follows))
        lends = assembled("""PUSH[] CLEARTYPE RS[] IF[] SVTCA[1] PUSH[] 1 SZP2[] PUSH[] POINTS RS[] PUSH[] 1 ADD[]
            DUP[] PUSH[] FITTED SWAP[] GC[0] WS[] PUSH[] SCALED SWAP[] GC[1] WS[] EIF[]""")
    corrects = define(texts[SHPIX]) if known else SHPIX
    # A font with nearly every instruction needs more than there are. Then the last ones stay as they are.
    wanted = [code for code in texts if code in kinds - unneeded]
    others = {code: define(texts[code]) for code in wanted[: len(free)]}
    others = {code: others[_kind(code)] for code in range(256) if _kind(code) in others}
    table = _table(tuple(others.items()))
    changed = {tag: _joined(parts, table) for tag, parts in programs.items()}
    for function in KNOWN if known else ():
        changed["fpgm"] = changed["fpgm"].replace(function, function.replace(bytes((SHPIX,)), bytes((corrects,))))
    # Only text in ClearType is drawn so, not the glyphs without smoothing that text takes its widths from.
    before = """PUSH[] CLEARTYPE 64 GETINFO[] PUSH[] 0 NEQ[] WS[] PUSH[] GLYPH 0 WS[] PUSH[] NATIVE 0 WS[]
        PUSH[] SCALED 0 WS[] PUSH[] DEFAULTS 0 WS[] PUSH[] FIRST_LEAST 64 WS[] PUSH[] FIRST_CUTIN 68 WS[] PUSH[] 0"""
    after = """PUSH[] DEFAULTS RS[] NOT[] IF[]
        PUSH[] FIRST_LEAST PUSH[] LEAST RS[] WS[] PUSH[] FIRST_CUTIN PUSH[] CUTIN RS[] WS[] EIF[]
        PUSH[] GLYPH PUSH[] CLEARTYPE RS[] WS[] PUSH[] 4 3 INSTCTRL[]"""
    changed["prep"] = assembled(before) + bytes((starts,)) + changed.get("prep", b"") + assembled(after)
    changed["fpgm"] = b"".join(definitions) + changed.get("fpgm", b"")
    counts = {points: assembled(f"PUSH[] {min(points, 0x7FFF)}") for points in {points for _, points, *_ in glyphs}}
    codes = []
    for (parts, points, lender, follower), reads in zip(glyphs, reading, strict=True):
        begins = starts_reading if reads else starts_following if follower else starts
        codes.append(counts[points] + bytes((begins,)) + _joined(parts, table) + lends * lender)
    for points, *placing in held:
        codes.append(
            assembled(f"PUSH[] {min(points, 0x7FFF)}") + bytes((starts,)) + assembled(_rounding(*placing, control))
        )
    return changed, codes, len(definitions)
