"""Snapshot sequence inputs so recorded commands cannot change underneath us."""

from dataclasses import fields
from functools import lru_cache


def freeze(value):
    if isinstance(value, (list, tuple)):
        return tuple(freeze(item) for item in value)
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    return value


@lru_cache(maxsize=512)
def _field_names(cls):
    return tuple(field.name for field in fields(cls))


def freeze_fields(instance):
    for name in _field_names(type(instance)):
        value = getattr(instance, name)
        if isinstance(value, (list, tuple, bytearray, memoryview)):
            object.__setattr__(instance, name, freeze(value))
