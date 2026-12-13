"""Visual order of a run the language pack lays out.

GDI hands the language pack a run that holds right-to-left or other complex
characters, or neutrals read against the DC's mirroring. Uniscribe lays the
run out as one paragraph, right to left exactly when the reading order
differs from the mirroring: the Unicode bidirectional algorithm resolves each
character's level and the run is drawn in visual order. Right-to-left
letters read right to left; numbers, and in a right-to-left paragraph
left-to-right letters, rise a level; neutrals take the direction of the
characters around them, else the paragraph's.

The classes single-byte code pages produce without Arabic are resolved:
strong letters of either direction, European numbers with their separators
and terminators, combining marks, segment separators and neutrals. Arabic
letters and numbers (which need shaping), explicit embeddings, boundary
neutrals and mirrored characters without a partner in those code pages at a
right-to-left level are refused; the paired ones take their partner's glyph.
"""

import unicodedata

from .gdi import UnsupportedOperation

_RESOLVED = frozenset(("L", "R", "EN", "ES", "ET", "CS", "ON", "WS", "NSM", "S"))
# The paired mirrored characters of the single-byte code pages: one read
# right to left takes its partner's glyph.
MIRRORS = {a: b for pair in ("()", "<>", "[]", "{}", "\xab\xbb", "\u2039\u203a") for a, b in (pair, pair[::-1])}


_BRACKETS = {"(": ")", "[": "]", "{": "}"}


def _strong(kind):
    """The direction a resolved class counts as for bracket pairs: numbers as right to left."""
    return "R" if kind in ("R", "EN") else "L" if kind == "L" else None


def _bracket_pairs(characters, types):
    """The paired brackets among neutral characters, in order of their opening brackets."""
    pairs, stack = [], []
    for index, character in enumerate(characters):
        if types[index] != "ON":
            continue
        if character in _BRACKETS:
            if len(stack) == 63:
                break
            stack.append((_BRACKETS[character], index))
        else:
            for depth in range(len(stack) - 1, -1, -1):
                if stack[depth][0] == character:
                    pairs.append((stack[depth][1], index))
                    del stack[depth:]
                    break
    return sorted(pairs)


def reorders(characters, reversed_reading):
    """Whether a run can leave level zero: it reads right to left, or holds a right-to-left letter."""
    return reversed_reading or any(unicodedata.bidirectional(character) in ("R", "AL") for character in characters)


def right_to_left_runs(characters, reversed_reading=True):
    """The runs of ``characters`` at one level, left to right: whether each reads right to left, and its logical indices in visual order.

    ``reversed_reading`` lays the run out as a right-to-left paragraph,
    otherwise a left-to-right one.
    """
    original = [unicodedata.bidirectional(character) for character in characters]
    unresolved = set(original) - _RESOLVED
    if unresolved:
        raise UnsupportedOperation(f"Right-to-left reading of bidirectional classes {sorted(unresolved)}")
    paragraph = 1 if reversed_reading else 0
    edge = "R" if paragraph else "L"
    count = len(original)
    # W1: a combining mark takes the class of the character before it.
    types = list(original)
    for index, kind in enumerate(types):
        if kind == "NSM":
            types[index] = types[index - 1] if index else edge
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
    # W7: numbers after a left-to-right letter, or at the start of a
    # left-to-right paragraph, are left to right.
    strong = edge
    for index, kind in enumerate(types):
        if kind in ("L", "R"):
            strong = kind
        elif kind == "EN" and strong == "L":
            types[index] = "L"
    # N0: a bracket pair takes the paragraph's direction if a strong
    # character inside has it, else the direction inside if the strong
    # character before the pair has that too.
    for opening, closing in _bracket_pairs(characters, types):
        inside = {_strong(kind) for kind in types[opening + 1 : closing]} - {None}
        if not inside:
            continue
        direction = edge
        if edge not in inside:
            before = next((_strong(kind) for kind in reversed(types[:opening]) if _strong(kind)), edge)
            direction = before if before in inside else edge
        types[opening] = types[closing] = direction
    # N1/N2: neutrals between characters of one direction take it (numbers
    # count as right to left); others take the paragraph's.
    index = 0
    while index < count:
        if types[index] not in ("ON", "WS", "S"):
            index += 1
            continue
        end = index
        while end < count and types[end] in ("ON", "WS", "S"):
            end += 1
        before = edge if index == 0 else "R" if types[index - 1] == "EN" else types[index - 1]
        after = edge if end == count else "R" if types[end] == "EN" else types[end]
        direction = before if before == after else edge
        for position in range(index, end):
            types[position] = direction
        index = end
    # I1/I2: right-to-left letters rise to an odd level, numbers and
    # left-to-right letters to the even level above.
    if paragraph:
        levels = [1 if kind == "R" else 2 for kind in types]
    else:
        levels = [1 if kind == "R" else 2 if kind == "EN" else 0 for kind in types]
    # L1: segment separators and the whitespace before them, and trailing
    # whitespace, return to the paragraph level.
    reset = True
    for index in reversed(range(count)):
        if original[index] == "S":
            levels[index] = paragraph
            reset = True
        elif reset and original[index] == "WS":
            levels[index] = paragraph
        else:
            reset = False
    for index, level in enumerate(levels):
        if level % 2 and unicodedata.mirrored(characters[index]) and characters[index] not in MIRRORS:
            raise UnsupportedOperation("Mirrored characters read right to left")
    # L2: reverse every run at or above each level, from the highest down to the lowest odd one.
    order = list(range(count))
    for level in range(max(levels, default=0), 0, -1):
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
            runs.append((levels[index] % 2 == 1, [index]))
    return runs
