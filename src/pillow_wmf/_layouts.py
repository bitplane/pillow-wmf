"""Dataclasses whose fields a struct layout reads, compared with it when they are declared."""

from collections.abc import Iterable
from dataclasses import fields


def layout_codes(layout: str) -> list[str]:
    codes = []
    count = ""
    for char in layout:
        if char.isdigit():
            count += char
        else:
            codes.extend(char * int(count or 1))
            count = ""
    return codes


def code_type(code: str) -> type:
    return float if code == "f" else int


def checked_names(cls: type, kinds: Iterable[object], rest: dict[str, object]) -> tuple[str, ...]:
    """The names of the fields that a class adds to its base, which have to be of these ``kinds``,
    less the ``rest``, which have to follow them.
    """
    found = [(field.name, field.type) for field in fields(cls)[len(fields(cls.__base__)) :]]
    split = len(found) - len(rest)
    if [kind for _, kind in found[:split]] != list(kinds) or found[split:] != list(rest.items()):
        raise TypeError(f"The fields of {cls.__name__} do not fit its layout")
    return tuple(name for name, _ in found[:split])
