"""Checks for the arguments of GDI calls, from which ``gdi`` puts together those its signatures name.

A check returns the value as the backends expect it: plain integers, tuples
and bytes. What is wrong is a TypeError or a ValueError, whose message goes
on where the name of the argument ends.
"""

from collections.abc import Callable
from dataclasses import replace
from operator import index, is_

from .constants import MM_ANISOTROPIC, MM_TEXT

type Check = Callable[[object], object]

# The widths GDI gives to integers, for signatures: any other is a signed one of 32 bits.
SHORT = WORD = DWORD = int
Octets = bytes | bytearray | memoryview


def _named(value: object) -> str:
    return "None" if value is None else type(value).__name__


def located(error: Exception, place: str) -> Exception:
    """The error of a check with the place it was found in."""
    return (TypeError if isinstance(error, TypeError) else ValueError)(f"{place}{error}")


def integer(bits: int, *, signed: bool = False) -> Check:
    """What Python takes as an integer, so also those of numpy, but no float: it would have to be rounded."""
    low = -(1 << bits - 1) if signed else 0
    high = low + (1 << bits) - 1

    def check(value):
        if type(value) is not int:
            try:
                value = int(index(value))
            except TypeError:
                raise TypeError(f" must be an integer, not {_named(value)}") from None
        if not low <= value <= high:
            raise ValueError(f" must be from {low} to {high}")
        return value

    return check


def mapping_mode(mode) -> int:
    """The mode of a page in which a picture is to be, of those that a DC can be put into."""
    try:
        mode = integer(32, signed=True)(mode)
    except (TypeError, ValueError) as error:
        raise located(error, "mode") from None
    if not MM_TEXT <= mode <= MM_ANISOTROPIC:
        raise ValueError(f"Unknown mapping mode: {mode}")
    return mode


def number(value):
    """What Python takes as a real number."""
    kind = type(value)
    if not hasattr(kind, "__float__") and not hasattr(kind, "__index__"):
        raise TypeError(f" must be a number, not {_named(value)}")
    try:
        converted = float(value)
    except TypeError:
        raise TypeError(f" must be a number, not {_named(value)}") from None
    except OverflowError:
        raise ValueError(" is too large") from None
    return value if kind is int else converted


def octets(value):
    if not isinstance(value, (bytes, bytearray, memoryview)):
        raise TypeError(f" must be bytes, not {_named(value)}")
    return bytes(value)


def _items(value) -> tuple:
    if not isinstance(value, (str, bytes, bytearray)):
        try:
            return tuple(value)
        except TypeError:
            pass
    raise TypeError(f" must be a sequence, not {_named(value)}")


def _checked(value, items: tuple, checks) -> tuple:
    """The items after their checks: ``value`` itself, which others may share, if that is what they make."""
    done = []
    try:
        for item, check in zip(items, checks, strict=False):
            done.append(check(item))
    except (TypeError, ValueError) as error:
        raise located(error, f"[{len(done)}]") from None
    if type(value) is tuple and all(map(is_, done, items)):
        return value
    return tuple(done)


def several(check: Check) -> Check:
    """Any number of items."""

    def check_all(value):
        items = _items(value)
        return _checked(value, items, (check for _ in items))

    return check_all


def group(*checks: Check) -> Check:
    """As many items as there are checks."""

    def check_each(value):
        items = _items(value)
        if len(items) != len(checks):
            raise ValueError(f" must have {len(checks)} items, not {len(items)}")
        return _checked(value, items, checks)

    return check_each


def optional(check: Check) -> Check:
    return lambda value: None if value is None else check(value)


def instance(kinds: dict[type, dict[str, Check]]) -> Check:
    """An object of one of the types, and the checks of the fields that its constructor leaves to the call."""

    def check(value):
        fields = next((fields for kind, fields in kinds.items() if isinstance(value, kind)), None)
        if fields is None:
            raise TypeError(f" must be {' or '.join(kind.__name__ for kind in kinds)}, not {_named(value)}")
        changed = {}
        for name, check_field in fields.items():
            before = getattr(value, name)
            try:
                after = check_field(before)
            except (TypeError, ValueError) as error:
                raise located(error, f".{name}") from None
            if after is not before:
                changed[name] = after
        return replace(value, **changed) if changed else value

    return check
