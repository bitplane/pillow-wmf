"""Packages that load what their public names stand for when one is first asked for."""

from importlib import import_module


def on_demand(package: str, sources: dict[str, tuple[str, ...]], modules: tuple[str, ...]):
    """The ``__getattr__`` and the ``__dir__`` of a package with public names from its modules, and with ``modules``.

    Threads may ask for the first ones at once. Python lets each wait until another has loaded a module, unless they
    would wait for one another, so no two modules may need each other, nor may a package need its own at the top.
    """
    places = {name: module for module, names in sources.items() for name in names}

    def load(name):
        if name in modules:
            return import_module(f".{name}", package)
        if name not in places:
            raise AttributeError(f"module {package!r} has no attribute {name!r}")
        value = getattr(import_module(f".{places[name]}", package), name)
        setattr(import_module(package), name, value)
        return value

    return load, lambda: sorted([*places, *modules])
