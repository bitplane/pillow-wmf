#!/usr/bin/env python3
"""Write ``helper_fonts.zlib`` from what the probe helper-fonts was told by Windows.

    python scripts/build-helper-fonts.py helper-fonts.json.gz

It is JSON, compressed. "families" has the fonts in the order in which Uniscribe deletes them: the name, the units of
an em, the ascent and descent, the bottom and top of the font's box, what the cells of ems of whole pixels are off from
rounding, and the cells of heights of whole pixels where these aren't those of the largest em that fits. "classes" has
what ``characters`` get, by the first of each run: the number of the family, the character set, 1 where that family
lacks them too and 2 where it can't be used at all, and whether Uniscribe draws them in a bitmap font as well.
"""

import gzip
import json
import sys
import zlib
from itertools import groupby
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from pillow_wmf.borrowed_fonts import FITTED_EMS, SystemFont

OUTPUT = Path(__file__).parents[1] / "src" / "pillow_wmf" / "helper_fonts.zlib"
FALLBACK, EM = "Microsoft Sans Serif", "em 40"
# These come after the font as high as the text's cell; the place of the last one before it isn't known.
LAST = "SimSun-ExtB", "SimSun-ExtG"
UNPLACED = "Sans Serif Collection"


def order(steps):
    """The families, the first deleted first."""
    later = {}
    for *_, taken in steps:
        names, deleted = {}, []
        for step in taken[:-1]:
            if step[0] == "font":
                names[step[1]] = None if step[3] > 0 else step[2]
            deleted = [*deleted, names[step[1]]] if step[0] == "delete" else []
        if taken[0][3] < 0:
            for place, name in enumerate(deleted):
                later.setdefault(name, set()).update(deleted[place + 1 :])
    found = sorted(later, key=lambda name: len(later[name]), reverse=True)
    if any(first in later[second] for place, first in enumerate(found) for second in found[place + 1 :]):
        raise ValueError("Windows has no single order")
    return [name for name in found if name and name not in LAST]


def family(name, numbers):
    """What ``families`` has of one."""
    (ascent, descent), (_, bottom, _, top), units = numbers["windows"], numbers["box"], numbers["em"]
    plain = SystemFont(name, units, (ascent, descent), (bottom, top))
    ems, heights = numbers["heights"]["-1"], numbers["heights"]["1"]
    off = [[above - x, below - y] for em, (above, below) in enumerate(ems, 1) for x, y in [plain.whole(em)]]
    if any(map(any, off[FITTED_EMS:])):
        raise ValueError(f"{name} has cells of its own beyond {FITTED_EMS} pixels")
    while off and not any(off[-1]):
        off.pop()
    known = SystemFont(name, units, (ascent, descent), (bottom, top), off)
    fitted = {height: cell for height, cell in enumerate(heights, 1) if tuple(cell) != known.cell(height)}
    return [name, units, [ascent, descent], [bottom, top], off, fitted]


def classes(answer, names):
    """The first character of each run and the number of its class, and the classes."""

    def fonts(place):
        found = {}
        for first, last, number in answer["characters"][place]:
            found |= dict.fromkeys(range(first, last + 1), number)
        return found

    lists, outline, bitmap = answer["lists"], fonts("outline between"), fonts("bitmap between")
    # The fonts of the probe have these letters.
    outline |= dict.fromkeys(map(ord, "AB"), outline[ord("C")])
    lacking = {
        outline[code]: 2 if made[0] == made[1] else 1
        for code, size, made in answer["turned"]["outline"]
        if size == EM and len(made) == 3
    }

    def kind(code):
        made = lists[outline[code]]
        if not made:
            return None
        drawn = code > 0xFFFF or bool(lists[bitmap[code]])
        return names.index(made[0][0]), made[0][4], lacking.get(outline[code], 0), drawn

    runs = [(next(codes), one) for one, codes in groupby(sorted(outline), kind)]
    found = [None, *sorted({one for _, one in runs if one})]
    return [[code, found.index(one)] for code, one in runs], found


def main():
    answer = json.loads(gzip.decompress(Path(sys.argv[1]).read_bytes()))
    numbers = {name.rsplit(" ", 1)[0]: value for name, value in answer["families"].items()}
    names = [*order(answer["steps"]), UNPLACED, *LAST]
    if set(names) != set(numbers):
        raise ValueError(f"{set(names) ^ set(numbers)} are not in both")
    characters, found = classes(answer, names)
    families = [family(name, numbers[name]) for name in names]
    data = {"families": families, "last": len(LAST), "classes": found, "characters": characters}
    OUTPUT.write_bytes(zlib.compress(json.dumps(data, separators=(",", ":")).encode(), 9))
    print(f"{len(names)} families, {len(found)} classes, {len(characters)} runs, {OUTPUT.stat().st_size} bytes")


if __name__ == "__main__":
    main()
