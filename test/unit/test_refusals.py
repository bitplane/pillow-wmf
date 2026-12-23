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
NO_RECORD = "structural: the format has no such record, and only a caller that records can ask for one"
UNREALIZED = "structural: UnrealizedFont, caught where GDI realizes text; Windows draws no text there"

REFUSALS = {
    ("wmf/recorder.py", "Recorder.prepare", "A WMF has no record for {}"): NO_RECORD,
    ("text_realization.py", "TextRealization._selected", "GDI cannot realize the font"): UNREALIZED,
    (
        "text_realization.py",
        "TextRealization._selected",
        "GDI cannot realize the outline face standing in for a raster one",
    ): UNREALIZED,
    ("font.py", "FontFace.check_outline", "Glyph {} has more points or contours than maxp allows"): UNREALIZED,
    ("raster_font.py", "RasterFont._glyph_index", "Glyph {} has more points or contours than maxp allows"): UNREALIZED,
    ("raster_font.py", "RasterFont.glyph_index", "Glyph {} has no outline: {}"): UNREALIZED,
    (
        "text_runs.py",
        "TextRuns._transformed_text",
        "The driver cannot realize the turned font",
    ): UNREALIZED,
    ("outline_font.py", "OutlineFont._device_contours", "Glyph {} has no outline: {}"): UNREALIZED,
    ("text_transform.py", "_escapement_split", "The glyphs' base and side are parallel"): UNREALIZED,
    (
        "emfplus/glyphs.py",
        "_sampled",
        "Glyph {} cannot be drawn: {}",
    ): "structural: FreeType failed on an outline that it had read, for want of memory for example",
    ("bitmap_font.py", "CodedGlyphs.glyph", "Missing glyph for U+{}"): MISSING_GLYPH,
    (
        "emfplus/decoding.py",
        "check_convertible",
        "{} images in {} without Pillow's ImageCms to convert them",
    ): "caller choice: Pillow without ImageCms cannot convert CMYK or CIELab colours",
    # The refusal an image's first decoding gave, kept with the image and raised again.
    ("emfplus/image_records.py", "ImagePainter.pixels", "{}"): WRAPPED,
    ("emfplus/inks.py", "Ink._image", "Texture brushes with {}"): WRAPPED,
    (
        "emfplus/jpeg_files.py",
        "load_jpeg",
        "JPEG images that Pillow reads as {}",
    ): "structural: Pillow reads JPEG as grey, RGB or CMYK",
    (
        "emfplus/tiff_pixels.py",
        "_opened",
        "TIFF images that Pillow does not open: {}",
    ): "structural: what Windows does not open is refused before, and the rest is rewritten for Pillow",
    # Windows draws these, or it is not known whether it does.
    (
        "emfplus/tiff_pixels.py",
        "_tiff_zeros",
        "TIFF images with alpha of a compression that Windows does not know",
    ): "#504",
    (
        "emfplus/tiff_pixels.py",
        "load_tiff",
        "TIFF images of {} bits with the predictor of floating point numbers",
    ): "#504",
    (
        "emfplus/tiff_samples.py",
        "check_samples",
        "TIFF images in {}, which are not read as Windows reads them",
    ): "#504",
    (
        "emfplus/wmf_picture.py",
        "stated_window",
        "GDI+ version 2 with a damaged window record after the drawing starts",
    ): "caller choice: gdiplus_version=2, for a damaged WMF whose picture in that version is not known",
    ("execution.py", "ExecutionContext._prepare", "{}"): UNKNOWN_CALL,
    (
        "font.py",
        "FontFace._realized",
        "Cannot realize font {} at {} pixels: {}",
    ): "structural: the error of a font file that FreeType cannot open; no size of a file it opens is known to give it",
    (
        "freetype_face.py",
        "Face.from_bytes",
        "FreeType cannot read the font: {}",
    ): "structural: a damaged font file, which FreeType cannot open",
    (
        "raster_font.py",
        "Strike.__init__",
        "FreeType cannot read the font's bitmaps: {}",
    ): "structural: a damaged font file, whose bitmap strikes FreeType cannot open",
    ("gdi.py", "GDI.apply", "Staged execution"): ABSTRACT,
    ("gdi.py", "GDI.get_clip_box", "get_clip_box"): ABSTRACT,
    ("gdi.py", "GDI.invoke", "{}"): ABSTRACT,
    ("gdi.py", "GDI.prepare", "Staged execution"): ABSTRACT,
    ("playback.py", "Omissions.omit", "Record {}: {}"): "caller choice: strict=True",
    ("raster.py", "RasterContext._prepare_ext_text_out", "ext_text_out: {}"): WRAPPED,
    ("raster.py", "RasterContext._prepare_text_out", "text_out: {}"): WRAPPED,
    ("face_metrics.py", "character_glyph", "Missing glyph for U+{}"): MISSING_GLYPH,
    # Every call that execution.SIGNATURES admits has an _apply_ handler.
    ("raster.py", "RasterContext.prepare", "{}"): UNKNOWN_CALL,
    (
        "vector_font.py",
        "VectorFontFace.realize",
        "A requested width over a vector font's zero average width",
    ): "structural: UnrealizedFont, which TextPreparation.prepare catches; GDI draws no text in the font",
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
