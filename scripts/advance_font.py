"""Build ``test/fonts/advance*.ttf``, whose letters show in numbers where instructions put a letter's end.

As in ``across_font``, three columns are a number in base four, each digit a
pixel higher than itself. The columns are two pixels apart, so that simulated
bold leaves them legible. A letter has one number: how far a point is past
where the font has it, plus a quarter of a pixel, in 32nds of a pixel. It is
the end of the advance in the letters of ``ENDS``, and a point of the letter in
those of ``POINTS``. ``P`` has posts, which move for all to see.

Every letter is there once for each of ``SIZES`` in pixels to the em, which all
divide the em. ``characters`` says where. ``advance-native.ttf`` asks for
ClearType's native mode. The flagged ones say in ``head`` that instructions
change advances, and one of them has a table of other advances than those. The
sized one says that instructions depend on the size. The geometry and programs are original and dedicated
to the public domain under CC0 1.0.
"""

from pathlib import Path

from across_font import ACROSS, NATIVE, box, built

FONT_DIRECTORY = Path(__file__).resolve().parents[1] / "test/fonts"
FACES = {
    "advance.ttf": "Pillow WMF Advance",
    "advance-native.ttf": "Pillow WMF Advance Native",
    "advance-flagged.ttf": "Pillow WMF Flagged",
    "advance-flagged-native.ttf": "Pillow WMF Flagged Native",
    "advance-flagged-widths.ttf": "Pillow WMF Flagged Widths",
    "advance-sized.ttf": "Pillow WMF Sized",
}
# Fonts of few letters that say more in head, and some in gasp and hdmx, as the usual fonts do: the flags for
# instructions that depend on the size, 4, for whole ems, 8, and for instructions that change advances, 16.
SAYING = {
    "advance-8.ttf": ("Pillow WMF Says 8", 0x08),
    "advance-4-8.ttf": ("Pillow WMF Says 4 8", 0x0C),
    "advance-8-16.ttf": ("Pillow WMF Says 8 16", 0x18),
    "advance-4-16.ttf": ("Pillow WMF Says 4 16", 0x14),
    "advance-4-8-16.ttf": ("Pillow WMF Says 4 8 16", 0x1C),
    "advance-16-old.ttf": ("Pillow WMF Says 16 Old", 0x10),
    "advance-8-16-old.ttf": ("Pillow WMF Says 8 16 Old", 0x18),
    "advance-4-8-16-old.ttf": ("Pillow WMF Says 4 8 16 Old", 0x1C),
}
EM = 15840
SIZES = 16, 11, 8, 24, 48
WIDTH = 8  # The advance in pixels.
COLUMN = 9  # The first point at the top of a column, after the slab's and those of the box with the point.
BEGIN, END = 20, 21  # The points after a glyph's own.
SMOOTHED = "PUSH[] 64 GETINFO[] PUSH[] 0 NEQ[] IF[] {} EIF[]".format
UNSMOOTHED = "PUSH[] 64 GETINFO[] PUSH[] 0 EQ[] IF[] {} EIF[]".format
DELTA = "PUSH[] {ppem} SDB[] PUSH[] 12 {p} 1 DELTAP1[]"  # By five eighths of a pixel at the size.
KNOWN = "PUSH[] {p} 40 {ppem} {ppem} 4 CALL[]"
# What is done to the end, p. It lies a whole number of pixels from the start, a, but where a fraction is given.
ENDS = {
    "a": (40, ""),
    "b": (0, DELTA),
    "c": (0, "PUSH[] {ppem} 1 SUB[] SDB[] PUSH[] 12 {p} 1 DELTAP1[] PUSH[] {p} 40 SHPIX[]"),
    "d": (0, SMOOTHED(DELTA)),
    "e": (0, UNSMOOTHED("PUSH[] {p} 64 SHPIX[]")),
    "f": (0, "PUSH[] {p} 40 SHPIX[]"),
    "g": (0, "PUSH[] {p} 40 SHPIX[] PUSH[] {p} MDAP[1]"),
    "h": (0, KNOWN),
    "i": (0, "PUSH[] {a} SRP0[] PUSH[] {p} 0 MIRP[00100]"),
    "j": (19, UNSMOOTHED("PUSH[] {p} 64 SHPIX[]") + " PUSH[] {a} SRP0[] PUSH[] {p} MDRP[00100]"),
    "k": (0, f"PUSH[] {{a}} SRP0[] PUSH[] {{p}} {64 * WIDTH + 40} MSIRP[0]"),
    "l": (0, "PUSH[] {a} -64 SHPIX[]"),
}
# How far a point is past a whole pixel, and what is done to it. a is a point on the whole pixel.
POINTS = {
    "R": (27, "PUSH[] {p} MDAP[1]"),
    "C": (19, "PUSH[] {a} SRP0[] PUSH[] {p} 1 MIRP[00100]"),
    "G": (27, "PUSH[] {a} SRP0[] PUSH[] {p} MDRP[00100]"),
    "H": (3, "PUSH[] {p} 32 SHPIX[]"),
    "D": (3, DELTA),
    "K": (3, KNOWN),
    "N": (3, "PUSH[] {a} SRP0[] PUSH[] {p} 35 MSIRP[0]"),
}
# An end between pixels that a correction moves by a whole one, which only the fonts of few letters have.
WHOLE = {"m": (40, "PUSH[] {ppem} SDB[] PUSH[] 0 {p} 1 DELTAP1[]")}
FEW, FEW_SIZES = "abmefD", (16, 8)
LETTERS = (*ENDS, *POINTS, "P", "I")


def characters(letters, ppem):
    """The text that has these letters as they are for a size."""
    # Past ASCII these are Latin letters, too, so nothing shapes them.
    first = 0x80 + 0x40 * SIZES.index(ppem) if ppem != SIZES[0] else 0
    return "".join(chr(first + ord(letter)) for letter in letters)


def shapes(ppem):
    """Each letter's advance, its contours, and its program."""
    pixel = EM // ppem
    letters = {}
    slab = box(0, 0, 6 * pixel, pixel)
    columns = [box(2 * pixel * column, 0, (2 * column + 1) * pixel, pixel) for column in range(3)]
    for letter, (past, does) in (ENDS | POINTS | WHOLE).items():
        ends = letter not in POINTS
        names = {"a": BEGIN, "p": END} if ends else {"a": 4, "p": 7}
        at = 64 * WIDTH if ends else 0
        point = box(0, pixel // 4, pixel // 2 if ends else pixel * past // 64, 3 * pixel // 4)
        read = f"{ACROSS} PUSH[] {names['p']} GC[0] PUSH[] {at - 16} SUB[] PUSH[] 32 MUL[]"
        text = f"PUSH[] {COLUMN} {ACROSS} RTG[] {does.format(ppem=ppem, **names)} {read} PUSH[] 2 CALL[]"
        letters[letter] = pixel * WIDTH + pixel * past // 64 * ends, [slab, point, *columns], text
    starts = [post * pixel + pixel * 27 // 64 for post in (0, 3)]
    # One post is rounded, and one has its right side moved.
    text = f"{ACROSS} PUSH[] 0 MDAP[1] PUSH[] 1 2 3 PUSH[] 3 SLOOP[] SHP[1] PUSH[] 6 7 32 PUSH[] 2 SLOOP[] SHPIX[]"
    letters["P"] = WIDTH * pixel, [box(start, 0, start + pixel, 4 * pixel) for start in starts], text
    letters["I"] = 2 * pixel, [box(0, 0, pixel, 5 * pixel)], ""
    return {characters(letter, ppem): shape for letter, shape in letters.items()}


def font_bytes(name):
    pixel = EM // 16
    drawn = {".notdef": (8 * pixel, [box(pixel, 0, 7 * pixel, 7 * pixel)], ""), "space": (4 * pixel, [], "")}
    few = name in SAYING
    for ppem in FEW_SIZES if few else SIZES:
        kept = characters(FEW + "I" if few else LETTERS, ppem)
        drawn |= {letter: shape for letter, shape in shapes(ppem).items() if letter in kept}
    prep = "PUSH[] 511 SCANCTRL[] PUSH[] 1 SCANTYPE[]"
    # The table has font units, but these are in 64ths of a pixel at any size.
    cvt = f" PUSH[] 0 {64 * WIDTH + 40} WCVTP[] PUSH[] 1 45 WCVTP[]"
    if few:
        family, flags = SAYING[name]
        old = "old" in name
        return built(
            family, drawn, [0, 0], prep + cvt, em=EM, flags=flags | 3, widths={16: 10} if old else None, old=old
        )
    flags = 0x03 | 0x10 * ("flagged" in name) | 0x04 * ("sized" in name)
    # Neither the scaled advance, 8, nor what the instructions make of it, 9.
    widths = {16: 10} if "widths" in name else None
    prep += cvt + NATIVE * ("native" in name)
    return built(FACES[name], drawn, [0, 0], prep, em=EM, flags=flags, widths=widths)


if __name__ == "__main__":
    for name in (*FACES, *SAYING):
        (FONT_DIRECTORY / name).write_bytes(font_bytes(name))
    print(*FACES, *SAYING)
