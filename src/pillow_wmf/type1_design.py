"""How much of each master a design of a multiple master font has, as the font's own procedures work it out.

They are PostScript, and come from whoever made the font. So nothing is run here but arithmetic, comparisons, choices
and what moves numbers on the stack, which is what "Type 1 Font Format Supplement" writes such procedures with. There
is nothing that repeats a step or that reaches anything besides the numbers.
"""

import operator
from collections.abc import Callable, Sequence
from math import ceil, floor, isfinite, trunc

from .binary import FormatError
from .budget import WorkClock

# In units of about 10 nanoseconds, as a ``WorkClock`` counts: each number or operator.
STEP_WORK = 100
STACK = 500  # As many as PostScript printers take.
# What the shares of the masters may miss a sum of 1 by.
TOLERANCE = 0.001
WHOLE = 1 << 31  # Where whole numbers end. Those beyond are real ones, which don't grow without an end.


def _numeric(*values) -> None:
    if any(type(value) not in (int, float) for value in values):
        raise TypeError("a number is missing")


def _whole(*values) -> None:
    if any(type(value) is not int for value in values):
        raise TypeError("a whole number is missing")


def _logical(*values) -> None:
    """All truth values, or all whole numbers, whose bits count then."""
    if {type(value) for value in values} not in ({bool}, {int}):
        raise TypeError("a truth value is missing")


def _simple(*values) -> None:
    if any(isinstance(value, list) for value in values):
        raise TypeError("a value is missing")


def _checked(check: Callable, function: Callable) -> Callable:
    def calculated(*values):
        check(*values)
        value = function(*values)
        return float(value) if type(value) is int and not -WHOLE <= value < WHOLE else value

    return calculated


def _quotient(one: int, other: int) -> int:
    size = abs(one) // abs(other)
    return size if (one < 0) == (other < 0) else -size


def _equal(one, other) -> bool:
    return one == other and (type(one) is bool) == (type(other) is bool)


def _rounding(function: Callable) -> Callable:
    """Of a real number as well, PostScript has a real number again."""
    return _checked(_numeric, lambda value: type(value)(function(value)))


# How many values an operator takes, and what makes of them the one that it leaves.
CALCULATIONS = {
    b"add": (2, _checked(_numeric, operator.add)),
    b"sub": (2, _checked(_numeric, operator.sub)),
    b"mul": (2, _checked(_numeric, operator.mul)),
    b"div": (2, _checked(_numeric, lambda one, other: float(one) / other)),
    b"idiv": (2, _checked(_whole, _quotient)),
    b"mod": (2, _checked(_whole, lambda one, other: one - other * _quotient(one, other))),
    b"neg": (1, _checked(_numeric, operator.neg)),
    b"abs": (1, _checked(_numeric, abs)),
    b"ceiling": (1, _rounding(ceil)),
    b"floor": (1, _rounding(floor)),
    b"round": (1, _rounding(lambda value: floor(value + 0.5))),
    b"truncate": (1, _rounding(trunc)),
    b"cvi": (1, _checked(_numeric, trunc)),
    b"cvr": (1, _checked(_numeric, float)),
    b"eq": (2, _checked(_simple, _equal)),
    b"ne": (2, _checked(_simple, lambda one, other: not _equal(one, other))),
    b"lt": (2, _checked(_numeric, operator.lt)),
    b"le": (2, _checked(_numeric, operator.le)),
    b"gt": (2, _checked(_numeric, operator.gt)),
    b"ge": (2, _checked(_numeric, operator.ge)),
    b"and": (2, _checked(_logical, operator.and_)),
    b"or": (2, _checked(_logical, operator.or_)),
    b"xor": (2, _checked(_logical, operator.xor)),
    b"not": (1, _checked(_logical, lambda value: not value if type(value) is bool else ~value)),
}


def _popped(stack: list, count: int) -> list:
    if not 0 <= count <= len(stack):
        raise IndexError("the stack is too short")
    values = stack[len(stack) - count :]
    del stack[len(stack) - count :]
    return values


def _moved(word: bytes, stack: list) -> None:
    """The operators that only move what is on the stack."""
    if word == b"pop":
        stack.pop()
    elif word == b"dup":
        stack.append(stack[-1])
    elif word == b"exch":
        stack += _popped(stack, 2)[::-1]
    elif word in (b"index", b"copy"):
        count = stack.pop()
        _whole(count)
        if not 0 <= count <= len(stack) - (word == b"index"):
            raise IndexError("the stack is too short")
        stack += [stack[-1 - count]] if word == b"index" else stack[len(stack) - count :]
    elif word == b"roll":
        count, places = _popped(stack, 2)
        _whole(count, places)
        if values := _popped(stack, count):
            places %= count
            stack += values[count - places :] + values[: count - places]
    else:
        raise ValueError(f"{word.decode('latin-1')} is no operator of such a procedure")


def _run(procedure: Sequence, stack: list, clock: WorkClock) -> None:
    """Each step of a procedure is done once at most, and the program is read with a limit to how deep they go."""
    for word in procedure:
        clock.spend(STEP_WORK)
        if word in (b"if", b"ifelse"):
            truth, *choices = _popped(stack, 2 if word == b"if" else 3)
            if type(truth) is not bool or not all(isinstance(choice, list) for choice in choices):
                raise TypeError("a choice is missing")
            if truth or word == b"ifelse":
                _run(choices[0 if truth else 1], stack, clock)
        elif not isinstance(word, bytes):
            stack.append(word)
        elif word in CALCULATIONS:
            count, function = CALCULATIONS[word]
            stack.append(function(*_popped(stack, count)))
        else:
            _moved(word, stack)
        if len(stack) > STACK:
            raise IndexError("the stack is too long")


def master_shares(
    normalize: Sequence, convert: Sequence, design: Sequence[float], masters: int, clock: WorkClock
) -> list[float]:
    """The share of each master in a design, by the procedures ``NormalizeDesignVector`` and ``ConvertDesignVector``.

    Raises ``FormatError`` if they do anything else than that, and ``ResourceLimitError`` if there is no time for it.
    """
    stack = list(design)
    try:
        _run(normalize, stack, clock)
        _run(convert, stack, clock)
        _numeric(*stack)
        valid = len(stack) == masters and all(map(isfinite, stack)) and abs(sum(stack) - 1) <= TOLERANCE
    except (IndexError, ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise FormatError(f"Its masters cannot be mixed: {error}") from error
    if not valid:
        raise FormatError("Its masters cannot be mixed: they do not add up to a font")
    return stack
