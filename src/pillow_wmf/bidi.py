"""Visual order of a run the language pack lays out.

GDI hands the language pack a run that holds right-to-left or other complex
characters, or neutrals read against the DC's mirroring. Uniscribe lays the
run out as one paragraph, right to left exactly when the reading order
differs from the mirroring: the Unicode bidirectional algorithm resolves each
character's level and the run is drawn in visual order. Right-to-left
letters read right to left; numbers, and in a right-to-left paragraph
left-to-right letters, rise a level; neutrals take the direction of the
characters around them, else the paragraph's.

Uniscribe resolves levels by the language pack's analysis (legacy bidi
classes, neutral items merged), which departs from the Unicode algorithm:

* A combining mark takes its script's letters' class: Hebrew and Thaana
  marks are right to left, Arabic and Syriac ones Arabic letters.
* A run of one repeated European separator joins numbers as one separator.
* A European number W7 makes left to right still counts as left to right
  for neutrals, but rises to level 2 in a left-to-right paragraph when the
  run holds a right-to-left letter, a joiner or a tab, so it reads with a
  right-to-left letter it touches.
* An Arabic number directly before a European one counts as European. Other
  neutrals pass over Arabic numbers before them to the letter before those.
* The joiners ZWJ and ZWNJ take the level of the letter or number before
  them. Tabs (segment separators) take the paragraph level and are passed
  over by the weak rules; neutrals after a tab resolve as at the start of
  the paragraph, while neutrals before one look past it.

Strong letters of either direction, Arabic letters, European numbers (an
Arabic number after an Arabic letter) and Arabic ones with their separators
and terminators, those combining marks, tabs and neutrals are resolved.
Other combining marks, joiners at the start of a run
or after a neutral, explicit embeddings, other boundary neutrals and
mirrored characters without a partner in the single-byte code pages at a
right-to-left level are refused; the paired ones take their partner's glyph.

One sequence is known to differ: between an Arabic number and a terminator
before a European number, with no right-to-left letter before them, Uniscribe
raises a common separator to level 2 with its neighbours. Here it keeps the
paragraph's level.
"""

import unicodedata

from .gdi import UnsupportedOperation

_RESOLVED = frozenset(("L", "R", "AL", "EN", "AN", "ES", "ET", "CS", "ON", "WS", "S"))
_STRONG_OR_NUMBER = frozenset(("L", "R", "AL", "EN", "AN"))
JOINERS = frozenset("\u200c\u200d")
# The paired mirrored characters of the single-byte code pages: one read
# right to left takes its partner's glyph.
MIRRORS = {a: b for pair in ("()", "<>", "[]", "{}", "\xab\xbb", "\u2039\u203a") for a, b in (pair, pair[::-1])}


_BRACKETS = {"(": ")", "[": "]", "{": "}"}


def _strong(kind):
    """The direction a resolved class counts as for bracket pairs: numbers as right to left."""
    return "R" if kind in ("R", "EN", "AN") else "L" if kind == "L" else None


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
    levels = resolved_levels(characters, reversed_reading)
    count = len(levels)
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


def _uniscribe_class(character):
    """The bidirectional class Uniscribe gives a character: a combining mark takes its script's letters' class."""
    kind = unicodedata.bidirectional(character)
    if kind != "NSM":
        return kind
    code = ord(character)
    if 0x0590 <= code < 0x0600 or 0x0780 <= code < 0x07C0 or code == 0xFB1E:
        return "R"
    if 0x0600 <= code < 0x0750 or 0x0870 <= code < 0x0900:
        return "AL"
    raise UnsupportedOperation("Combining marks outside the Hebrew, Thaana, Arabic and Syriac scripts")


def resolved_levels(characters, reversed_reading=True):
    """Each character's resolved embedding level, in a right-to-left paragraph or a left-to-right one."""
    every = [_uniscribe_class(character) for character in characters]
    unresolved = {kind for kind, c in zip(every, characters, strict=True) if c not in JOINERS} - _RESOLVED
    if unresolved:
        raise UnsupportedOperation(f"Right-to-left reading of bidirectional classes {sorted(unresolved)}")
    paragraph = 1 if reversed_reading else 0
    edge = "R" if paragraph else "L"
    # X9: the joiners are removed, and take a neighbour's level afterwards.
    # Uniscribe passes over segment separators too, which then take the
    # paragraph level.
    kept = [index for index, kind in enumerate(every) if characters[index] not in JOINERS and kind != "S"]
    for index, character in enumerate(characters):
        if character in JOINERS:
            before = next((every[o] for o in reversed(range(index)) if characters[o] not in JOINERS), None)
            if before not in _STRONG_OR_NUMBER:
                raise UnsupportedOperation("Joiners at the start of a run or after a neutral")
    full_count = len(characters)
    # Where a segment separator lay before each remaining character.
    boundary = [
        any(every[o] == "S" for o in range(previous + 1, index))
        for previous, index in zip((-1, *kept), kept, strict=False)
    ]
    characters = [characters[index] for index in kept]
    original = [every[index] for index in kept]
    count = len(original)
    types = list(original)
    # W2: a European number after an Arabic letter is an Arabic number.
    strong = edge
    for index, kind in enumerate(types):
        if kind in ("L", "R", "AL"):
            strong = kind
        elif kind == "EN" and strong == "AL":
            types[index] = "AN"
    # Uniscribe takes an Arabic number a European one directly follows as European.
    for index in reversed(range(count - 1)):
        if types[index] == "AN" and types[index + 1] == "EN" and kept[index + 1] == kept[index] + 1:
            types[index] = "EN"
    # W3: Arabic letters are right to left.
    types = ["R" if kind == "AL" else kind for kind in types]
    # W4: a single separator between European numbers, or a common one
    # between Arabic numbers, joins them. Uniscribe takes a run of one
    # repeated European separator as a single separator.
    index = 1
    while index < count - 1:
        end = index + 1
        if types[index] == "ES":
            while end < count and characters[end] == characters[index]:
                end += 1
        if end < count:
            before, after = types[index - 1], types[end]
            kind = types[index]
            if before == after == "EN" and kind in ("ES", "CS") or before == after == "AN" and kind == "CS":
                types[index:end] = [before] * (end - index)
        index = end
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
    strong, left_numbers = edge, set()
    for index, kind in enumerate(types):
        if kind in ("L", "R"):
            strong = kind
        elif kind == "EN" and strong == "L":
            types[index] = "L"
            left_numbers.add(index)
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
    # count as right to left); others take the paragraph's. After a segment
    # separator, neutrals start as at the paragraph's start; before one,
    # they look past it.
    index = 0
    while index < count:
        if types[index] not in ("ON", "WS"):
            index += 1
            continue
        end = index + 1
        while end < count and types[end] in ("ON", "WS") and not boundary[end]:
            end += 1
        before = edge if index == 0 or boundary[index] else types[index - 1]
        following = next((kind for kind in types[end:] if kind not in ("ON", "WS")), None)
        after = edge if following is None else following
        if before == "AN":
            # An Arabic number passes on the direction of the letter before it.
            before = next((kind for kind in reversed(types[:index]) if kind in ("L", "R")), edge)
        before = "R" if before == "EN" else before
        after = "R" if after in ("EN", "AN") else after
        direction = before if before == after else edge
        for position in range(index, end):
            types[position] = direction
        index = end
    # I1/I2: right-to-left letters rise to an odd level, numbers and
    # left-to-right letters to the even level above.
    if paragraph:
        levels = [1 if kind == "R" else 2 for kind in types]
    else:
        levels = [1 if kind == "R" else 2 if kind in ("EN", "AN") else 0 for kind in types]
        # Uniscribe resolves levels only for a run holding a right-to-left
        # letter or an Arabic number; there a number W7 made left to right
        # still rises to level 2.
        if any(kind in ("R", "AL", "AN") for kind in original) or len(kept) < len(every):
            for index in left_numbers:
                levels[index] = 2
    # L1: trailing whitespace returns to the paragraph level.
    for index in reversed(range(count)):
        if original[index] != "WS":
            break
        levels[index] = paragraph
    for index, level in enumerate(levels):
        if level % 2 and unicodedata.mirrored(characters[index]) and characters[index] not in MIRRORS:
            raise UnsupportedOperation("Mirrored characters read right to left")
    if len(kept) < full_count:
        # A joiner takes the level of the letter or number before it, a
        # segment separator the paragraph's.
        full = [None] * full_count
        for position, index in enumerate(kept):
            full[index] = levels[position]
        for index in range(full_count):
            if full[index] is None:
                full[index] = paragraph if every[index] == "S" else full[index - 1]
        levels, count = full, full_count
    return levels
