"""Every reason the library can give in ``info["wmf_approximations"]``.

A picture that is drawn other than as Windows draws it says so. Each reason here
was accepted with evidence that Windows' own pixels cannot be reproduced, or, if
only ``transparent=True`` gives it, that no RGBA image holds what is drawn on
every page; a new one needs a deliberate change to ``ACCEPTED``.
"""

import ast
import importlib
from pathlib import Path

import pillow_wmf

SOURCE = Path(pillow_wmf.__file__).parent

ACCEPTED = {
    # Windows converts these colours by its own colour management.
    "CMYK image colours converted by the FOGRA39L profile, not by Windows' own",
    "CIELab image colours converted by LittleCMS, not by Windows' colour management",
    # Windows draws something unexplained for old-style JPEG in TIFF with its tables in tags, the same in two runs
    # of the same file; the picture the tables describe is drawn instead. With two tables of each kind for three
    # samples it draws nearly the same, yet 63 of 1920 pixels differ by up to 127 from three tables of the very same
    # bytes, which its decoder takes alike: so those are rebuilt as well.
    "JPEG of the old kind in TIFF rebuilt from the tables in its tags, where Windows draws something else",
    # Windows wraps Thai and Lao by a dictionary of its own.
    "Thai or Lao text wrapped between words that ICU's dictionary finds, not Windows'",
    # GDI+ allocates each red-eye correction without clearing it, and never sets two of its levels over
    # mostly black areas. Windows drew cells of identical bytes in four ways, each as the correction
    # before had left the levels; test_emfplus_effects keeps what it drew.
    "Red eyes on black corrected by the levels the correction before left in GDI+'s memory",
    # An RGBA pixel has one opacity, of 8 bits, and shows the page through it: test_transparency has pixels of each
    # kind that need another opacity in each channel, or a colour that depends on the page.
    "On another background, partly transparent pixels can be up to 2 levels off by rounding",
    "ClearType text and what is blended in a gamma cover the background unevenly, which one opacity cannot hold",
    "Part of the drawing depends on the background, as raster operations do, and looks as it does on white",
}


def _module_name(path: Path) -> str:
    parts = path.relative_to(SOURCE.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _passed_on(node: ast.expr) -> bool:
    """An image's reason that is handed on as it is, from where it was given."""
    return isinstance(node, ast.Attribute) and node.attr == "approximation"


def _reasons(node: ast.expr, namespace: dict) -> set[str]:
    """The strings that an expression can be, from the names of its module."""
    if isinstance(node, ast.Subscript):
        table = eval(compile(ast.Expression(node.value), "<reason>", "eval"), namespace)
        return set(table.values())
    value = eval(compile(ast.Expression(node), "<reason>", "eval"), namespace)
    return {value} if value is not None else set()


def _given_reasons() -> tuple[set[str], list[str]]:
    """Reasons passed to ``approximate`` or set as an image's ``approximation``, and places with others."""
    reasons, unknown = set(), []
    for path in sorted(SOURCE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        given = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                function = node.func
                name = function.attr if isinstance(function, ast.Attribute) else getattr(function, "id", None)
                if name == "approximate" and node.args:
                    given.append(node.args[0])
            elif isinstance(node, ast.Assign):
                if any(isinstance(target, ast.Attribute) and target.attr == "approximation" for target in node.targets):
                    given.append(node.value)
        if not given:
            continue
        namespace = vars(importlib.import_module(_module_name(path)))
        for node in given:
            if _passed_on(node):
                continue
            try:
                reasons |= _reasons(node, namespace)
            except Exception:
                unknown.append(f"{path.relative_to(SOURCE)}:{node.lineno}")
    return reasons, unknown


def test_every_approximation_is_one_that_was_accepted():
    reasons, unknown = _given_reasons()
    assert unknown == [], "Approximations whose reason is not a constant"
    assert reasons <= ACCEPTED, f"Approximations not accepted: {sorted(reasons - ACCEPTED)}"
    assert reasons == ACCEPTED, f"Accepted approximations that are no longer given: {sorted(ACCEPTED - reasons)}"
