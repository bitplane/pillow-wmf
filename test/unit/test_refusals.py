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
    (
        "emf/recorder_bitmaps.py",
        "Bitmaps._record_self_copy",
        "An EMF cannot copy a part of its own picture",
    ): "structural: an EMF has no such record, and only the conversion of a WMF asks for one",
    ("wmf/recorder.py", "_check_binding", "A WMF has no record for {}"): NO_RECORD,
    ("wmf/recorder.py", "_too_large", "A WMF has only 16 bits for a number, and one of this {} needs more"): NO_RECORD,
    (
        "wmf/conversion_units.py",
        "Units.frame",
        "A WMF has no window as large as the frame of this EMF: {} x {}",
    ): NO_RECORD,
    ("wmf/conversion.py", "from_emf", "Record {}: {}"): WRAPPED,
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
    ("outline_font.py", "OutlineFont._loaded_outline", "Glyph {} has no outline: {}"): UNREALIZED,
    ("text_transform.py", "_escapement_split", "The glyphs' base and side are parallel"): UNREALIZED,
    ("bitmap_font.py", "CodedGlyphs.glyph", "Missing glyph for U+{}"): MISSING_GLYPH,
    (
        "emfplus/decoding.py",
        "check_convertible",
        "{} images in {} without Pillow's ImageCms to convert them",
    ): "caller choice: Pillow without ImageCms cannot convert CMYK or CIELab colours",
    # The refusal an image's first decoding gave, kept with the image and raised again.
    ("emfplus/image_records.py", "ImagePainter.pixels", "{}"): WRAPPED,
    (
        "emfplus/dual_metafiles.py",
        "unknown",
        "No GDI records for a dual file yet: a metafile {} drawn as an image",
    ): "#699",
    (
        "emfplus/dual_pictures.py",
        "Pictures.changed_image",
        "No GDI records for a dual file yet: red eyes corrected by what is in memory",
    ): "#699",
    (
        "emfplus/dual_canvas.py",
        "Canvas._stretch_pixels",
        "No GDI records for a dual file yet: the dither of a cut image that GDI+ mirrors or turns",
    ): "#699",
    (
        "emfplus/dual_objects.py",
        "ObjectPlaces.use",
        "No GDI records for a dual file yet: an object that the file lacks",
    ): "#699",
    (
        "emfplus/dual_strokes.py",
        "Strokes._stroke",
        "No GDI records for a dual file yet: a thin line that covers no area",
    ): "#699",
    (
        "emfplus/dual_program.py",
        "Program._replace",
        "No GDI records for a dual file yet: a damaged object that is deleted while it is selected",
    ): "#699",
    (
        "emfplus/dual_strokes.py",
        "Strokes._stroke_area",
        "No GDI records for a dual file yet: an inset pen with several lines",
    ): "#699",
    (
        "emfplus/dual.py",
        "_Conversion._play",
        "No GDI records for a dual file yet: an EMF+ record {} that GDI+ refuses",
    ): "#699",
    (
        "emfplus/dual_fills.py",
        "Fills._paint",
        "No GDI records for a dual file yet: a brush that paints nothing",
    ): "#699",
    (
        "emfplus/recolor.py",
        "Recoloring.__post_init__",
        "recolor: it is not known in which order GDI+ applies {}; give one of them",
    ): "#699",
    ("emfplus/recolor.py", "Recoloring._bitmap", "recolor: {}"): "#699",
    (
        "emfplus/recolor.py",
        "_Metafiles._wmf_bitmap",
        "recolor: a bitmap of a device, whose colours only that knows",
    ): "#699",
    (
        "emfplus/recolor.py",
        "_Metafiles.bitmap_record",
        "recolor: a bitmap in black and white whose colours depend on how it is turned",
    ): "#699",
    (
        "emfplus/recolor.py",
        "_Metafiles.dib",
        "recolor: a bitmap in a record of GDI that holds a JPEG or PNG file or is in CMYK",
    ): "#699",
    ("emfplus/recolor.py", "_Metafiles.dib", "recolor: a bitmap that has not all of its pixels: {}"): "#699",
    ("emfplus/recolor.py", "_Metafiles.dib", "recolor: a bitmap with a header of OS/2"): "#699",
    ("emfplus/recolor.py", "_Metafiles.dib", "recolor: a bitmap with the colours of the default palette"): "#699",
    ("emfplus/recolor.py", "_Metafiles.emf_plus", "recolor: a metafile whose own images have effects"): "#699",
    ("emfplus/recolor.py", "_Metafiles.record", "recolor: a drawing of OpenGL"): "#699",
    (
        "emfplus/recolor.py",
        "_Metafiles.record",
        "recolor: a raster operation that fills with black or white itself",
    ): "#699",
    (
        "emfplus/recolor.py",
        "_Metafiles.rgb",
        "recolor: a colour in a record of GDI, which has no transparent ones, would become transparent",
    ): "#699",
    ("emfplus/recolor.py", "_check_transfer", "recolor: a bitmap that is blended by the alpha of its pixels"): "#699",
    ("emfplus/recolor.py", "_check_transfer", "recolor: a bitmap that is transparent in one of its colours"): "#699",
    ("emfplus/recolor.py", "_mixed", "recolor: a bitmap that a raster operation mixes with what is below it"): "#699",
    ("emfplus/recolor.py", "_too_deep", "recolor: the metafiles in this one are too deep in each other"): "#699",
    (
        "emfplus/recorder.py",
        "Recorder.draw_image",
        "draw_image: recolor: Windows writes a bitmap with new colours as a PNG file of its own encoder, and records a metafile again; give an image that has them, or record without as_windows",
    ): "caller choice: recording without as_windows gives the image its new colours",
    ("emfplus/dual.py", "Fallback.draw", "No GDI records for a dual file yet: EMF+ {}"): "#699",
    (
        "emfplus/recorder.py",
        "Recorder.__init__",
        "Windows writes version 1.1 alone, also for a program that asks for 1.0",
    ): NO_RECORD,
    ("emfplus/recorder.py", "Recorder.draw_image", "draw_image: version 1.0 has no effects"): NO_RECORD,
    (
        "emfplus/recorder.py",
        "Recorder.set_smoothing_mode",
        "set_smoothing_mode: version 1.0 has only one kind of anti-aliasing",
    ): NO_RECORD,
    ("emfplus/replay.py", "Replay.draw_image", "version 1.0 has no effects"): NO_RECORD,
    ("emfplus/replay.py", "Replay.smoothing_record", "version 1.0 has only one kind of anti-aliasing"): NO_RECORD,
    (
        "emfplus/object_table.py",
        "_Form._of_windows",
        "Windows writes the pixels of a bitmap as a PNG file of its own encoder; give the file with Bitmap.from_file",
    ): "#699",
    (
        "emfplus/object_table.py",
        "_of_emf_plus_only",
        "It is not known what Windows keeps of a dual metafile as an image if a program drew with GDI in it",
    ): "#699",
    ("emfplus/inks.py", "PatternInk._image", "Texture brushes with {}"): WRAPPED,
    (
        "emfplus/jpeg_files.py",
        "read_jpeg",
        "JPEG images that Pillow reads as {}",
    ): "structural: Pillow reads JPEG as grey, RGB or CMYK",
    (
        "emfplus/tiff_pixels.py",
        "_by_pillow",
        "TIFF images that Pillow does not open: {}",
    ): "structural: what Windows does not open is refused before, and the rest is rewritten for Pillow",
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
