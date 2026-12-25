"""Whole-surface raster-font runs against native GDI.

``raster_font_layout.json`` holds what native GDI drew with
``test/fonts/raster.fon`` and the probe-only faces of ``scripts/raster_font.py``:
strike ladders, tall strikes and a light face (``ladder_bytes``), and the
modules of ``variant_modules``: fixed pitch, version 3.0, resolutions other
than 96 dpi and another break character. ``ladder_sha256`` and
``modules_sha256`` pin the bytes the native runs loaded.

Each run draws ``"AB| \\xc0B"`` with TextOutW on a 640x240 MM_ANISOTROPIC DIB
with a white background, black text and an opaque 0xC0C0C0 text background.
A case names the LOGFONT fields set on top of weight 400 and the test face,
and ``setup`` steps applied in order:

- ``zoom [n, d]``: viewport over window extent; the origin maps back to
  device (16, 24).
- ``world [m11, m12, m21, m22]``: a GM_ADVANCED transform about (320, 120).
- ``flip [sx, sy]`` and ``advanced-flip``: viewport extents of the given
  signs, the latter under GM_ADVANCED.
- ``align``: SetTextAlign flags.
- ``advances``: ExtTextOutW with these advances.
- ``text``: draw this text instead.
- ``glyphs``: ExtTextOutW with ETO_GLYPH_INDEX and these indices.
- ``extra`` and ``justify [extra, count]``: SetTextCharacterExtra and
  SetTextJustification after selecting the font.
- ``update``: TA_UPDATECP from MoveToEx to the origin, drawing the run twice.

Without a world transform, flip or alignment the run starts at (16, 24);
otherwise at (320, 120). A ``metafile`` case instead plays the EMF that
``raster_font.metafile_cases`` builds, fitting its frame to the surface.
``image`` names an entry of ``images``: the opaque ``cell`` rectangle (or
null), black ``ink`` runs ``[y, x0, x1]`` and, elsewhere, white. Cases without
an image were drawn by an outline substitute.
"""

import hashlib
import json
from pathlib import Path

import pytest
import raster_font

from pillow_wmf import FontCollection, RasterContext, render
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.font_requests import substitutions_drawn
from pillow_wmf.objects import GlyphIndices, UnicodeText
from pillow_wmf.winfnt import fon_resources, read_fnt
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("raster_font_layout.json").read_text())
FAMILY = "Pillow WMF Raster"
SIZE = 640, 240
ORIGIN, CENTRE = (16, 24), (320, 120)
TEXT = "AB| \xc0B"
WHITE, GREY, BLACK = (255, 255, 255), (192, 192, 192), (0, 0, 0)

# Native runs in an outline substitute, for which a bundled face stands in.
OUTLINE = "raster face; Windows substitutes 'Arial'"
SUBSTITUTED = {
    "advanced-flip-y": OUTLINE,
    "advanced-mirror-x": OUTLINE,
    "advanced-mirror-y": OUTLINE,
    "advanced-rotate-30": OUTLINE,
    "advanced-shear": OUTLINE,
}
# Modules native GDI loads no font from: version 1.0 raster fonts and version 3.0 colour fonts.
UNLOADED = {"v1.fon", "v1fixed.fon", "colour.fon"}


@pytest.fixture(scope="module")
def fonts():
    ladder = raster_font.ladder_bytes()
    assert hashlib.sha256(ladder).hexdigest() == NATIVE["ladder_sha256"]
    faces = BitmapFontFace.from_path(ROOT / "test/fonts/raster.fon") + BitmapFontFace.from_bytes(ladder)
    for name, data in raster_font.variant_modules().items():
        assert hashlib.sha256(data).hexdigest() == NATIVE["modules_sha256"][name]
        faces += BitmapFontFace.from_bytes(data)
    return FontCollection(faces)


def draw(fonts, fields, setup):
    width, height = SIZE
    dc = RasterContext(width, height, fonts=fonts)
    dc.set_map_mode(8)
    dc.set_background_color(0xC0C0C0)
    origin, advances, text, alignment, update, spacing = ORIGIN, None, UnicodeText(TEXT), 0, False, []
    for kind, value in setup:
        if kind == "zoom":
            numerator, denominator = value
            dc.set_window_extent(width * denominator, height * denominator)
            dc.set_viewport_extent(width * numerator, height * numerator)
            origin = tuple(v * denominator // numerator for v in ORIGIN)
        elif kind == "world":
            m11, m12, m21, m22 = value
            x, y = CENTRE
            dc.set_graphics_mode(2)
            dc.set_world_transform(m11, m12, m21, m22, x - (m11 * x + m21 * y), y - (m12 * x + m22 * y))
            origin = CENTRE
        elif kind in ("flip", "advanced-flip"):
            if kind == "advanced-flip":
                dc.set_graphics_mode(2)
            sx, sy = value
            dc.set_window_extent(width, height)
            dc.set_viewport_extent(sx * width, sy * height)
            dc.set_viewport_origin(width if sx < 0 else 0, height if sy < 0 else 0)
            origin = CENTRE
        elif kind == "align":
            alignment = value
            origin = CENTRE
        elif kind == "text":
            text = UnicodeText(value)
        elif kind == "glyphs":
            text = GlyphIndices(tuple(value))
        elif kind == "update":
            update = True
        elif kind in ("extra", "justify"):
            spacing.append((kind, value))
        else:
            assert kind == "advances"
            advances = tuple(value)
    request = {"weight": 400, "face": FAMILY, **fields}
    request["face_name"] = request.pop("face").encode()
    dc.select_object(dc.create_font(Font(**request)))
    for kind, value in spacing:
        if kind == "extra":
            dc.set_text_character_extra(value)
        else:
            extra, count = value
            dc.set_text_justification(count, extra)
    if alignment or update:
        dc.set_text_alignment(alignment | update)
    if update:
        dc.move_to(*origin)
    for _ in range(2 if update else 1):
        if advances or isinstance(text, GlyphIndices):
            dc.ext_text_out(*origin, text, advances=advances or ())
        else:
            dc.text_out(*origin, text)
    return dc.image.convert("RGB")


def play(fonts, name):
    kind, data = raster_font.metafile_cases()[name]
    assert hashlib.sha256(data).hexdigest() == NATIVE["metafiles_sha256"][name]
    return render(data, SIZE, fonts=fonts).convert("RGB")


@pytest.mark.parametrize("name", sorted(NATIVE["cases"]))
def test_drawn_surface_matches_native(fonts, name):
    case = NATIVE["cases"][name]
    if "metafile" in case:
        image = play(fonts, case["metafile"])
    else:
        reason = SUBSTITUTED.get(name)
        if reason:
            with substitutions_drawn() as substitutions:
                draw(fonts, case["font"], case["setup"])
            assert [substitution.reason for substitution in substitutions] == [reason]
            return
        image = draw(fonts, case["font"], case["setup"])
    native = NATIVE["images"][case["image"]]
    left, top, right, bottom = native["cell"] or (0, 0, 0, 0)
    ink = {(x, y) for y, x0, x1 in native["ink"] for x in range(x0, x1)}
    pixels = image.load()
    differences = [
        (x, y)
        for y in range(SIZE[1])
        for x in range(SIZE[0])
        if pixels[x, y] != (BLACK if (x, y) in ink else GREY if left <= x < right and top <= y < bottom else WHITE)
    ]
    assert not differences


def test_the_probe_can_draw_the_recorded_cases_again(load_script):
    probe = load_script("probe-windows-raster-fonts.py")
    cases = probe["recorded_cases"]()
    left_out = {name for name, case in NATIVE["cases"].items() if "metafile" not in case} - set(cases)
    assert left_out == set(SUBSTITUTED)
    fields, setup, runs = cases["advances"]
    assert (fields, setup) == (NATIVE["cases"]["advances"]["font"], NATIVE["cases"]["advances"]["setup"])
    surface = probe["recorded_surface"](runs)
    assert surface.size == SIZE and {colour for _, colour in surface.getcolors()} == {WHITE, GREY, BLACK}


def test_modules_native_gdi_does_not_load_have_no_faces():
    """Text in their faces' names takes another face, as natively."""
    modules = raster_font.variant_modules()
    for name in sorted(UNLOADED):
        assert not BitmapFontFace.from_bytes(modules[name])
        # Their fonts parse: version 1.0 raster fonts and version 3.0 colour fonts.
        assert all(read_fnt(font).glyphs is None for font in fon_resources(modules[name]))
    family = read_fnt(fon_resources(modules["v1.fon"])[0]).face.decode()
    fonts = FontCollection(BitmapFontFace.from_bytes(modules["v1.fon"]))
    assert fonts.resolve(Font(height=14, face_name=family.encode())).family == "Liberation Sans"
    assert [s.requested for s in fonts.substitutions] == [family]
