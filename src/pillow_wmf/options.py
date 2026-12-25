"""Checks of the options that recorders and conversions have in common."""

from .arguments import instance, integer, located, optional
from .limits import Limits
from .mapping import ReferenceDevice


def _fonts(value: object) -> None:
    if value is not None:  # Else what has no text would load the font libraries.
        from .text import FontCollection

        instance({FontCollection: {}})(value)


CHECKS = {
    "device": instance({ReferenceDevice: {}}),
    "fonts": _fonts,
    "limits": optional(instance({Limits: {}})),
    "omissions": optional(instance({list: {}})),
    "page_width": optional(integer(32, signed=True)),
}


def check_options(**options: object) -> None:
    for name, value in options.items():
        try:
            CHECKS[name](value)
        except (TypeError, ValueError) as error:
            raise located(error, name) from None


def check_metafile(metafile: object, kind: type) -> None:
    """The formats have a ``Metafile`` each, which are easily mistaken for each other."""
    if not isinstance(metafile, kind):
        given = _name(type(metafile))
        raise TypeError(f"metafile must be what {_name(kind)}.from_bytes reads, not {given}")


def _name(kind: type) -> str:
    package = kind.__module__.split(".")[1:2] if kind.__name__ == "Metafile" else []
    return ".".join((*package, kind.__name__))
