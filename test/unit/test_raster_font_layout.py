"""Whole-surface raster-font runs against native GDI.

``raster_font_layout.json`` holds what native GDI drew with
``test/fonts/raster.fon`` and the probe-only faces of
``raster_font.ladder_bytes()`` (``scripts/raster_font.py``): strike ladders,
tall strikes and a light face. ``ladder_sha256`` pins the bytes the native
runs loaded.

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

Without a world transform, flip or alignment the run starts at (16, 24);
otherwise at (320, 120). ``image`` names an entry of ``images``: the opaque
``cell`` rectangle (or null), black ``ink`` runs ``[y, x0, x1]`` and,
elsewhere, white. Cases without an image were drawn by an outline substitute.
"""

import hashlib
import json
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, RasterContext, UnsupportedOperation
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.objects import UnicodeText
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("raster_font_layout.json").read_text())
FAMILY = "Pillow WMF Raster"
SIZE = 640, 240
ORIGIN, CENTRE = (16, 24), (320, 120)
TEXT = "AB| \xc0B"
WHITE, GREY, BLACK = (255, 255, 255), (192, 192, 192), (0, 0, 0)

# Native runs this renderer refuses.
OUTLINE = "raster face; Windows substitutes 'Arial'"
REFUSED = {
    "advanced-flip-y": OUTLINE,
    "advanced-mirror-x": OUTLINE,
    "advanced-mirror-y": OUTLINE,
    "advanced-rotate-30": OUTLINE,
    "advanced-shear": OUTLINE,
    # Native centring rounds the other way under an x reflection.
    "flip-x-align-center-styled": "horizontally reflected page",
}


@pytest.fixture(scope="module")
def fonts(load_script_module):
    ladder = load_script_module["ladder_bytes"]()
    assert hashlib.sha256(ladder).hexdigest() == NATIVE["ladder_sha256"]
    faces = BitmapFontFace.from_path(ROOT / "test/fonts/raster.fon") + BitmapFontFace.from_bytes(ladder)
    return FontCollection(faces)


@pytest.fixture(scope="module")
def load_script_module():
    import runpy
    import sys

    scripts = str(ROOT / "scripts")
    sys.path.insert(0, scripts)
    try:
        yield runpy.run_path(str(ROOT / "scripts/raster_font.py"))
    finally:
        sys.path.remove(scripts)


def draw(fonts, fields, setup):
    width, height = SIZE
    dc = RasterContext(width, height, fonts=fonts)
    dc.set_map_mode(8)
    dc.set_background_color(0xC0C0C0)
    origin, advances = ORIGIN, None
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
            dc.set_text_alignment(value)
            origin = CENTRE
        else:
            assert kind == "advances"
            advances = tuple(value)
    request = {"weight": 400, "face": FAMILY, **fields}
    request["face_name"] = request.pop("face").encode()
    dc.select_object(dc.create_font(Font(**request)))
    if advances:
        dc.ext_text_out(*origin, UnicodeText(TEXT), advances=advances)
    else:
        dc.text_out(*origin, UnicodeText(TEXT))
    return dc.image.convert("RGB")


@pytest.mark.parametrize("name", sorted(NATIVE["cases"]))
def test_drawn_surface_matches_native(fonts, name):
    case = NATIVE["cases"][name]
    if name in REFUSED:
        with pytest.raises(UnsupportedOperation, match=REFUSED[name]):
            draw(fonts, case["font"], case["setup"])
        return
    native = NATIVE["images"][case["image"]]
    image = draw(fonts, case["font"], case["setup"])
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
