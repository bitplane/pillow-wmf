"""What type checkers read, which nothing else runs: ``py.typed`` has them believe it."""

import ast
import inspect
import re
from dataclasses import MISSING, fields
from functools import cached_property
from importlib import import_module
from pathlib import Path

import pytest

import pillow_wmf
from pillow_wmf import emf, emfplus, wmf
from pillow_wmf.emfplus.effects import EFFECT_CLASSES

SOURCE = Path(pillow_wmf.__file__).parent
PACKAGES = (pillow_wmf, wmf, emf, emfplus)
RECORDS = [cls for package in (wmf, emf, emfplus) for cls in package.RECORD_CLASSES.values()]
# Users pass these on: the methods are for the text engines.
FONTS = {"FontCollection", "SystemFontCollection", "FontFace", "BitmapFontFace", "StyledFace"}


def typing_blocks(path):
    """The statements that only type checkers see."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    if path.suffix == ".pyi":
        return tree.body
    blocks = [node for node in tree.body if isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING"]
    return [statement for block in blocks for statement in block.body]


@pytest.mark.parametrize("package", PACKAGES[:3], ids=lambda package: package.__name__)
def test_names_that_load_on_demand_are_the_ones_type_checkers_see(package):
    imports = [node for node in typing_blocks(Path(package.__file__)) if isinstance(node, ast.ImportFrom)]
    seen = {alias.asname or alias.name for node in imports for alias in node.names}
    loaded = {name for names in package._SOURCES.values() for name in names}
    assert loaded <= seen
    assert loaded <= set(package.__all__)
    assert all(hasattr(package, name) for name in package.__all__)


def declared():
    paths = [*SOURCE.rglob("fixed.pyi"), *SOURCE.glob("*/*.py")]
    return {
        (".".join(("pillow_wmf", *path.relative_to(SOURCE).with_suffix("").parts)), node.name): node
        for path in paths
        for node in typing_blocks(path)
        if isinstance(node, ast.ClassDef)
    }


def shown(field):
    kind = field.type if isinstance(field.type, str) else inspect.formatannotation(field.type)
    return (
        field.name,
        re.sub(r"(\w+\.)+", "", kind),
        "" if field.default is MISSING else repr(field.default),
        field.kw_only,
    )


def shown_in(node):
    keyword = False
    for item in node.body:
        if isinstance(item, ast.AnnAssign):
            if ast.unparse(item.annotation) == "KW_ONLY":
                keyword = True
            else:
                default = "" if item.value is None else ast.unparse(item.value)
                yield item.target.id, ast.unparse(item.annotation), default, keyword


def test_classes_made_from_tables_are_declared_as_they_are():
    declarations, checked = declared(), set()
    for cls in (*RECORDS, *EFFECT_CLASSES.values()):
        written = f"class {cls.__name__}(" in (SOURCE.parent / Path(*cls.__module__.split("."))).with_suffix(
            ".py"
        ).read_text(encoding="utf-8")
        key = cls.__module__, cls.__name__
        assert written or key in declarations, f"Type checkers can't see {'.'.join(key)}: declare it beside its table"
        if key in declarations:
            own, node = inspect.get_annotations(cls), declarations[key]
            assert list(shown_in(node)) == [shown(field) for field in fields(cls) if field.name in own], cls
            assert [ast.unparse(base) for base in node.bases] == [base.__name__ for base in cls.__bases__], cls
            checked.add(key)
    assert checked == set(declarations)


def functions(cls):
    """The public methods of a class with those that it inherits here."""
    for base in cls.__mro__:
        if base.__module__.startswith("pillow_wmf"):
            for name, value in vars(base).items():
                value = getattr(value, "fget", None) or getattr(value, "__func__", value)
                value = value.func if isinstance(value, cached_property) else inspect.unwrap(value)
                public = name == "__init__" or not name.startswith("_")
                if public and inspect.isfunction(value) and value.__module__.startswith("pillow_wmf"):
                    yield value


def untyped(function):
    parameters = list(inspect.signature(function).parameters.values())
    if "." in function.__qualname__ and parameters and parameters[0].name in ("self", "cls"):
        del parameters[0]
    missing = [parameter.name for parameter in parameters if parameter.annotation is parameter.empty]
    return missing + ["return"] * ("return" not in function.__annotations__)


@pytest.mark.parametrize("package", PACKAGES, ids=lambda package: package.__name__)
def test_public_names_have_types(package):
    found = {}
    for name in package.__all__:
        value = getattr(package, name)
        if inspect.isclass(value) and name not in FONTS:
            called = functions(value)
        else:
            called = (value,) if inspect.isfunction(value) else ()
        for function in called:
            if missing := untyped(function):
                found[f"{function.__module__}.{function.__qualname__}"] = missing
    assert not found


def test_opening_and_drawing_has_types():
    plugin = import_module("pillow_wmf.plugin")
    assert not untyped(plugin.WmfImageFile.load)
