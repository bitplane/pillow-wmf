"""Snapshot sequence inputs so recorded commands cannot change underneath us."""


def freeze(value):
    if isinstance(value, (list, tuple)):
        return tuple(freeze(item) for item in value)
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    return value


def freeze_fields(instance):
    for name, value in vars(instance).items():
        if isinstance(value, (list, tuple, bytearray, memoryview)):
            object.__setattr__(instance, name, freeze(value))
