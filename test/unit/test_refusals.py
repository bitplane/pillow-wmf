"""Every place the library refuses a picture with ``UnsupportedOperation``.

A refusal stops a file from passing silently, and each one is decided before a
release. Each entry in ``REFUSALS`` names the open issue that decides it, or
says why it is not a gap: a choice the caller makes, or a structural raise that
is not a refusal of its own. A new refusal needs a deliberate entry here, and
one that is gone must be taken out, so the list only shrinks with review.

A refusal is keyed by its file, the function that raises it and its message; an
f-string keeps its literal parts with ``{}`` for each value, and a message that
is not a string literal is ``{}``.
"""

import ast
import re
from pathlib import Path

import pillow_wmf

SOURCE = Path(pillow_wmf.__file__).parent

BASE = "UnsupportedOperation"

MISSING_GLYPH = 'caller choice: missing_glyph="error"'
ABSTRACT = "structural: a backend that does not override it cannot answer"
UNKNOWN_CALL = "structural: a call name that no backend handles"
WRAPPED = "structural: wraps a refusal raised beneath it"

REFUSALS = {
    ("bitmap16.py", "Bitmap16Layout.decode", "16-bit Bitmap16 requires device channel masks"): "#284",
    ("bitmap16.py", "Bitmap16Layout.decode", "Indexed Bitmap16 requires a device colour table"): "#284",
    ("bitmap16.py", "read_bitmap16", "Expected a Bitmap16 or legacy pattern"): "#284",
    (
        "bitmap_font.py",
        "BitmapFontFace.realize",
        "Font face unavailable: no strike of raster face {} suits the request; Windows substitutes another face",
    ): "#276",
    ("bitmap_font.py", "CodedGlyphs.glyph", "Missing glyph for U+{}"): MISSING_GLYPH,
    ("emfplus/glyphs.py", "GlyphSource._render_outline", "Glyph {}: {}"): "#285",
    ("emfplus/hangul.py", "clusters", "tone marks of Hangul are not yet supported"): "#275",
    (
        "emfplus/image_files.py",
        "_convertible",
        "{} images in {} without Pillow's ImageCms to convert them",
    ): "caller choice: Pillow without ImageCms cannot convert CMYK or CIELab colours",
    ("emfplus/image_files.py", "_decoded", "a damaged {} image: {}"): "#287",
    ("emfplus/image_files.py", "_load_gif", "a damaged GIF image: {}"): "#287",
    ("emfplus/image_files.py", "_load_jpeg", "JPEG images in mode {}"): "#287",
    ("emfplus/image_files.py", "_load_tiff", "TIFF images in mode {}"): "#287",
    ("emfplus/image_files.py", "_load_tiff", "TIFF images in {} with compression {}"): "#287",
    ("emfplus/image_files.py", "_load_tiff", "TIFF images with compression {}"): "#287",
    (
        "emfplus/image_files.py",
        "_tiff_samples",
        "TIFF images whose planes have different numbers of strips or tiles",
    ): "#287",
    # The refusal an image's first decoding gave, kept with the image and raised again.
    ("emfplus/image_records.py", "ImagePainter.pixels", "{}"): WRAPPED,
    ("emfplus/inks.py", "Ink._image", "Texture brushes with {}"): WRAPPED,
    (
        "emfplus/tiff_files.py",
        "old_jpeg",
        "TIFF images in JPEG of the old kind without a table for each sample",
    ): "#287",
    ("execution.py", "ExecutionContext._prepare", "{}"): UNKNOWN_CALL,
    ("font.py", "FontFace.at_size", "Cannot realize font {} at {} pixels: {}"): "#285",
    ("font.py", "RasterFont.glyph", "Missing glyph for U+{}"): MISSING_GLYPH,
    ("font.py", "RasterFont.glyph_index", "Cannot realize glyph {}: {}"): "#285",
    ("gdi.py", "GDI.apply", "Staged execution"): ABSTRACT,
    ("gdi.py", "GDI.get_clip_box", "get_clip_box"): ABSTRACT,
    ("gdi.py", "GDI.invoke", "{}"): ABSTRACT,
    ("gdi.py", "GDI.prepare", "Staged execution"): ABSTRACT,
    ("playback.py", "Omissions.omit", "Record {}: {}"): "caller choice: strict=True",
    ("raster.py", "RasterContext._prepare_ext_text_out", "ext_text_out: {}"): WRAPPED,
    ("raster.py", "RasterContext._prepare_text_out", "text_out: {}"): WRAPPED,
    ("raster.py", "RasterContext._transformed_text", "Missing glyph for U+{}"): MISSING_GLYPH,
    # Every call that execution.SIGNATURES admits has an _apply_ handler.
    ("raster.py", "RasterContext.prepare", "{}"): UNKNOWN_CALL,
    ("raster.py", "RasterContext.prepare", "{}: malformed input: {}"): "#286",
    ("text_transform.py", "TransformedFont._device_contours", "Cannot realize glyph {}: {}"): "#285",
    ("text_transform.py", "TransformedFont._render", "Cannot realize glyph {}: {}"): "#285",
    (
        "vector_font.py",
        "VectorFontFace.realize",
        "A requested width over a vector font's zero average width",
    ): "structural: UnrealizedFont, which RasterContext._prepare_text catches; GDI draws no text in the font",
    (
        "winfnt.py",
        "FntFont.glyph",
        "{}",
    ): "structural: fonts that Windows does not load, which read_fonts leaves out",
}

DECIDED = re.compile(r"#\d+|(caller choice|structural): \S.*")


def _name(node: ast.expr) -> str | None:
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)


def _message(call: ast.Call) -> str:
    if not call.args:
        return ""
    message = call.args[0]
    if isinstance(message, ast.Constant) and isinstance(message.value, str):
        return message.value
    if isinstance(message, ast.JoinedStr):
        return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in message.values)
    return "{}"


def _refusals() -> set[tuple[str, str, str]]:
    """Each construction of ``UnsupportedOperation``, or of a class derived from it, in the source."""
    trees = {path: ast.parse(path.read_text(encoding="utf-8")) for path in sorted(SOURCE.rglob("*.py"))}
    classes = [node for tree in trees.values() for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]
    kinds = {BASE}
    while derived := {node.name for node in classes if any(_name(base) in kinds for base in node.bases)} - kinds:
        kinds |= derived

    found = set()

    def visit(node: ast.AST, path: str, scope: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                visit(child, path, (*scope, child.name))
                continue
            if isinstance(child, ast.Call) and _name(child.func) in kinds:
                found.add((path, ".".join(scope), _message(child)))
            visit(child, path, scope)

    for path, tree in trees.items():
        visit(tree, path.relative_to(SOURCE).as_posix(), ())
    return found


def test_every_refusal_is_listed():
    found = _refusals()
    assert found - REFUSALS.keys() == set(), "Refusals not listed in REFUSALS"
    assert REFUSALS.keys() - found == set(), "Listed refusals that are no longer raised"


def test_every_listed_refusal_names_an_issue_or_a_reason():
    undecided = {key: value for key, value in REFUSALS.items() if not DECIDED.fullmatch(value)}
    assert undecided == {}, "Refusals with neither an issue nor a reason"
