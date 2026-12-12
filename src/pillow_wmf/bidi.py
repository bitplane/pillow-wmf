"""Visual order of a left-to-right run laid out in a right-to-left paragraph.

When GDI hands a run to the language pack with a reading order that differs
from the DC's mirroring, Uniscribe lays it out as a right-to-left paragraph:
the Unicode bidirectional algorithm resolves each character's level and the
run is drawn in visual order. Letters stay left to right, but neutrals at the
ends of the run, and between letters and leading numbers, take the
paragraph's direction and move.

Only the classes the left-to-right code pages produce are resolved here:
strong left-to-right letters, European numbers with their separators and
terminators, and neutrals. Right-to-left and Arabic letters, explicit
embeddings, boundary-neutral characters and mirrored characters at a
right-to-left level are refused.
"""

import unicodedata

from .gdi import UnsupportedOperation

_RESOLVED = frozenset(("L", "EN", "ES", "ET", "CS", "ON", "WS"))


def right_to_left_runs(characters):
    """The runs of ``characters`` at one level, left to right: whether each reads right to left, and its logical indices in visual order."""
    types = [unicodedata.bidirectional(character) for character in characters]
    unresolved = set(types) - _RESOLVED
    if unresolved:
        raise UnsupportedOperation(f"Right-to-left reading of bidirectional classes {sorted(unresolved)}")
    count = len(types)
    # W4: a single separator between numbers joins them.
    for index in range(1, count - 1):
        if types[index] in ("ES", "CS") and types[index - 1] == types[index + 1] == "EN":
            types[index] = "EN"
    # W5: terminators next to numbers become numbers.
    for index in range(count):
        if types[index] == "EN":
            for step in (-1, 1):
                other = index + step
                while 0 <= other < count and types[other] == "ET":
                    types[other] = "EN"
                    other += step
    # W6: remaining separators and terminators are neutral.
    types = ["ON" if kind in ("ES", "ET", "CS") else kind for kind in types]
    # W7: numbers after a left-to-right letter are left to right; the
    # paragraph start counts as right to left.
    strong = "R"
    for index, kind in enumerate(types):
        if kind == "L":
            strong = "L"
        elif kind == "EN" and strong == "L":
            types[index] = "L"
    # N1/N2: neutrals between characters of one direction take it (numbers
    # count as right to left); others take the paragraph's.
    index = 0
    while index < count:
        if types[index] not in ("ON", "WS"):
            index += 1
            continue
        end = index
        while end < count and types[end] in ("ON", "WS"):
            end += 1
        before = "R" if index == 0 or types[index - 1] == "EN" else types[index - 1]
        after = "R" if end == count or types[end] == "EN" else types[end]
        direction = before if before == after else "R"
        for position in range(index, end):
            types[position] = direction
        index = end
    # I2: at the paragraph's odd level, left-to-right letters and numbers
    # rise to level 2; L1: trailing whitespace returns to the paragraph level.
    levels = [1 if kind == "R" else 2 for kind in types]
    trailing = count
    while trailing and unicodedata.bidirectional(characters[trailing - 1]) == "WS":
        trailing -= 1
        levels[trailing] = 1
    for index, level in enumerate(levels):
        if level == 1 and unicodedata.mirrored(characters[index]):
            raise UnsupportedOperation("Mirrored characters read right to left")
    # L2: reverse every run at or above each level, from the highest down.
    order = list(range(count))
    for level in (2, 1):
        index = 0
        while index < count:
            if levels[order[index]] < level:
                index += 1
                continue
            end = index
            while end < count and levels[order[end]] >= level:
                end += 1
            order[index:end] = order[index:end][::-1]
            index = end
    runs = []
    for index in order:
        if runs and levels[runs[-1][1][-1]] == levels[index]:
            runs[-1][1].append(index)
        else:
            runs.append((levels[index] == 1, [index]))
    return runs
