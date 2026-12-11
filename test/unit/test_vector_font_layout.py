"""Whole-surface vector-font runs against native GDI.

``vector_font_layout.json`` holds what native GDI drew with the controlled
vector faces of ``scripts/vector_font.py``: a proportional face (Padded),
the same glyphs with data padded only after the last (Tail), and a fixed-pitch
face (Fixed). ``modules_sha256`` pins the module bytes the native runs loaded.
Cases named ``fixed/...`` were drawn with the fixed face as the default.

Each run draws ``"AB|C \\xc0Z"`` with TextOutW on a 640x240 MM_ANISOTROPIC
DIB with a white background, black text and an opaque 0xC0C0C0 text
background. A case names its face, the LOGFONT fields set on top of weight
400 and height 40, and ``setup`` steps applied in order:

- ``zoom [n, d]``: viewport over window extent; the origin maps back to
  device (16, 24).
- ``aniso [x, y]``: viewport extents scaled by these factors.
- ``world [m11, m12, m21, m22]`` and ``advanced``: GM_ADVANCED, with a
  transform about (320, 120).
- ``flip [sx, sy]``: viewport extents of the given signs.
- ``centre``: draw at (320, 120) instead of (16, 24).
- ``fine n``: a window ``n`` times the viewport, drawing at the device
  centre, so that native path points read back in 28.4 device units.
- ``page [n, x, y]``: as ``fine``, with viewport extents scaled or
  reflected by ``x`` and ``y``.
- ``nudge [dx, dy]``: move the reference point by logical units.
- ``rtl``: SetLayout with these flags.
- ``align``: SetTextAlign flags; ``update``: TA_UPDATECP from MoveToEx to
  the origin, drawing the run twice; ``once``: the same, drawing it once.
- ``advances``: ExtTextOutW with these advances; ``glyphs``: with
  ETO_GLYPH_INDEX and these indices; ``text``: draw these bytes instead.
- ``extra`` and ``justify [extra, count]``: SetTextCharacterExtra and
  SetTextJustification after selecting the font.
- ``transparent``, ``colour``, ``rop2``, ``pen [style, width, colour]`` and
  ``brush [hatch, colour]``: background mode, text colour, mix mode and
  selected objects.
- ``clip`` and ``opaque``: ExtTextOutW with ETO_CLIPPED or ETO_OPAQUE and
  this rectangle.

``image`` names an entry of ``images``: the opaque ``cell`` rectangle, or
``grey`` runs ``[y, x0, x1]`` where it is not one, and runs of each ``ink``
colour; elsewhere white. Runs this renderer refuses have no image, except
some whose glyphs turn apart from their escapement: their image holds only
the ink, which this renderer draws over a transparent background.
``position`` is the logical current position a TA_UPDATECP run left.
"""

import hashlib
import json
import runpy
import sys
from fractions import Fraction
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, RasterContext, UnsupportedOperation
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.objects import GlyphIndices, UnicodeText
from pillow_wmf.vector_font import VectorFontFace
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("vector_font_layout.json").read_text())
SIZE = 640, 240
ORIGIN, CENTRE = (16, 24), (320, 120)
TEXT = b"AB|C \xc0Z"
WHITE, GREY = (255, 255, 255), (192, 192, 192)
# Where a scaled horizontal offset lands exactly on a 28.4 boundary, GDI
# sometimes places it 1/16 pixel left; that precision is not modelled.
UNMODELLED = {"zoom-5-4", "height-9", "fixed/zoom-5-4", "fixed/height-9"}
# A turned GM_ADVANCED run under a stretching transform, or its aligned box
# under a turning one: the box and some ink differ by a fraction of a pixel.
SCALED = {
    "world-scale-2-1-escapement-300",
    "advanced-aniso-2-1-escapement-300",
    "fine-world-rotate-30-ruled-align-6",
    "fine-world-rotate-45-escapement-300",
    "fine-world-turn-200-escapement-700-align-6",
    "fine-world-turn-200-escapement-700-plain",
    "fine-world-turn-450-escapement-1200-align-6",
    "fine-world-turn-450-escapement-1200-italic",
    "fine-world-turn-450-escapement-1200-plain",
    "fine-world-turn-450-escapement-300-align-6",
    "fine-world-turn-450-escapement-300-plain",
    "fine-world-turn-minus-300-escapement-300-align-6",
    "fine-world-turn-minus-300-escapement-300-plain",
    "fine-world-stretch-2-1-escapement-300-ruled-align-2",
    "fine-world-stretch-2-1-escapement-300-ruled-align-6",
    "fine-world-stretch-2-1-escapement-300-ruled-bold",
    "fine-world-stretch-2-1-escapement-300-ruled-extra",
    "fine-world-stretch-2-1-escapement-300-ruled-justify",
    "fine-world-stretch-2-1-orientation-300",
}


def refusal(case):
    """The refusal this renderer gives a native run, or None."""
    font, setup = case["font"], case["setup"]
    escapement = font.get("escapement", 0)
    oriented = (escapement - font.get("orientation", 0)) % 3600
    if oriented:
        kinds = {kind for kind, _ in setup}
        reflected = any(value[0] < 0 for kind, value in setup if kind == "flip") or any(
            value[1] < 0 for kind, value in setup if kind == "page"
        )
        world = next((value for kind, value in setup if kind == "world"), (1, 0, 0, 1))
        stretched = any(abs(value[1]) != abs(value[2]) for kind, value in setup if kind == "page")
        # Rules are drawn under a transform that scales equally, perhaps turning.
        similar = world[0] == world[3] and world[1] == -world[2] and (world[1] or world[0] > 0)
        transformed = "aniso" in kinds or stretched or not similar
        ruled = font.get("underline") or font.get("strikeout")
        if reflected or "rtl" in kinds or (ruled and transformed):
            # Refused for this state, whatever the background.
            return "turned apart from its escapement"
        if not any(kind == "transparent" for kind, _ in setup):
            return "Opaque vector text turned apart from its escapement"
    if any(kind == "text" and any(c < " " or "\x7f" <= c < "\xa0" for c in value) for kind, value in setup):
        return "Control characters"
    if oriented:
        return None
    kinds = {kind for kind, _ in setup}
    world = next((value for kind, value in setup if kind == "world"), (1, 0, 0, 1))
    if escapement % 900 and world[0] and world[1] and (font.get("underline") or font.get("strikeout")):
        return "under a rotating transform"
    if escapement % 3600 and world[0] and world[1] and font.get("weight", 400) > 550:
        return "Bold vector text turned by its escapement under a rotating transform"
    if escapement % 900 and "pdy" in kinds:
        # A slanted run laid out on the device: GM_COMPATIBLE or an equal scale.
        laid_out = world[0] == world[3] > 0 and not world[1] and not world[2]
        compatible = not kinds & {"world", "advanced"}
        stretched = compatible and (
            "aniso" in kinds or any(abs(value[1]) != abs(value[2]) for kind, value in setup if kind == "page")
        )
        if laid_out and (stretched or font.get("underline") or font.get("strikeout")):
            return "Paired advances for slanted vector text"
    return None


@pytest.fixture(scope="module")
def fonts():
    scripts = str(ROOT / "scripts")
    sys.path.insert(0, scripts)
    try:
        modules = runpy.run_path(str(ROOT / "scripts/vector_font.py"))["vector_modules"]()
    finally:
        sys.path.remove(scripts)
    faces = ()
    for name, digest in NATIVE["modules_sha256"].items():
        assert hashlib.sha256(modules[name]).hexdigest() == digest
        faces += BitmapFontFace.from_bytes(modules[name])
    assert all(isinstance(face, VectorFontFace) for face in faces)
    return FontCollection(faces)


def draw(fonts, case):
    return play(fonts, case).image.convert("RGB")


def play(fonts, case):
    """The context after drawing a case."""
    width, height = SIZE
    dc = RasterContext(width, height, fonts=fonts)
    dc.set_map_mode(8)
    dc.set_background_color(0xC0C0C0)
    origin, advances, text, alignment, update, draws = ORIGIN, (), UnicodeText(TEXT.decode("cp1252")), 0, False, 2
    spacing, options, rectangle = [], 0, None
    for kind, value in case["setup"]:
        if kind == "zoom":
            numerator, denominator = value
            dc.set_window_extent(width * denominator, height * denominator)
            dc.set_viewport_extent(width * numerator, height * numerator)
            origin = tuple(v * denominator // numerator for v in ORIGIN)
        elif kind == "aniso":
            ax, ay = value
            dc.set_window_extent(width, height)
            dc.set_viewport_extent(width * ax, height * ay)
            origin = (ORIGIN[0] // ax, ORIGIN[1] // ay)
        elif kind == "world":
            m11, m12, m21, m22 = value
            x, y = CENTRE
            dc.set_graphics_mode(2)
            dc.set_world_transform(m11, m12, m21, m22, x - (m11 * x + m21 * y), y - (m12 * x + m22 * y))
            origin = CENTRE
        elif kind == "advanced":
            dc.set_graphics_mode(2)
        elif kind == "flip":
            sx, sy = value
            dc.set_window_extent(width, height)
            dc.set_viewport_extent(sx * width, sy * height)
            dc.set_viewport_origin(width if sx < 0 else 0, height if sy < 0 else 0)
            origin = CENTRE
        elif kind == "centre":
            origin = CENTRE
        elif kind == "fine":
            dc.set_window_extent(width * value, height * value)
            dc.set_viewport_extent(width, height)
            origin = (CENTRE[0] * value, CENTRE[1] * value)
        elif kind == "page":
            n, px, py = value
            dc.set_window_extent(width * n, height * n)
            dc.set_viewport_extent(width * px, height * py)
            corner = (width if px < 0 else 0, height if py < 0 else 0)
            dc.set_viewport_origin(*corner)
            origin = tuple((c - o) * n // k for c, o, k in zip(CENTRE, corner, (px, py), strict=True))
        elif kind == "nudge":
            origin = (origin[0] + value[0], origin[1] + value[1])
        elif kind == "rtl":
            dc.set_layout(value)
        elif kind == "once":
            update, draws = True, 1
        elif kind == "align":
            alignment = value
        elif kind == "update":
            update = True
        elif kind == "advances":
            advances = tuple(value)
        elif kind == "pdy":
            advances = tuple(step for pair in value for step in pair)
            options |= 0x2000
        elif kind == "glyphs":
            text = GlyphIndices(tuple(value))
        elif kind == "text":
            text = UnicodeText(value.encode("latin-1").decode("cp1252"))
        elif kind == "transparent":
            dc.set_background_mode(1)
        elif kind == "colour":
            dc.set_text_color(value)
        elif kind == "rop2":
            dc.set_rop2(value)
        elif kind == "pen":
            dc.select_object(dc.create_pen(*value))
        elif kind == "brush":
            hatch, colour = value
            dc.select_object(dc.create_brush(2, colour, hatch))
        elif kind in ("clip", "opaque"):
            options |= 4 if kind == "clip" else 2
            rectangle = tuple(value)
        else:
            assert kind in ("extra", "justify"), kind
            spacing.append((kind, value))
    request = {"weight": 400, "height": 40, **case["font"], "face_name": case["face"].encode()}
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
    for _ in range(draws if update else 1):
        if advances or options or isinstance(text, GlyphIndices):
            dc.ext_text_out(*origin, text, options=options, rectangle=rectangle, advances=advances)
        else:
            dc.text_out(*origin, text)
    return dc


def expected(native):
    """The native surface as a pixel lookup."""
    pixels = {}
    if native["cell"] is not None:
        left, top, right, bottom = native["cell"]
        pixels.update(((x, y), GREY) for y in range(top, bottom) for x in range(left, right))
    for y, x0, x1 in native.get("grey", ()):
        pixels.update(((x, y), GREY) for x in range(x0, x1))
    for colour, runs in native["ink"].items():
        rgb = tuple(bytes.fromhex(colour))
        for y, x0, x1 in runs:
            pixels.update(((x, y), rgb) for x in range(x0, x1))
    return pixels


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(name, marks=pytest.mark.xfail(strict=True, reason="28.4 boundary precision"))
        if name in UNMODELLED
        else pytest.param(name, marks=pytest.mark.xfail(strict=True, reason="GM_ADVANCED box and ink precision"))
        if name in SCALED
        else name
        for name in sorted(NATIVE["cases"])
    ],
)
def test_drawn_surface_matches_native(fonts, name):
    case = NATIVE["cases"][name]
    reason = refusal(case)
    if reason:
        # Only runs drawn again transparently keep their (ink) image.
        assert case["image"] is None or reason.startswith("Opaque vector text")
        with pytest.raises(UnsupportedOperation, match=reason):
            draw(fonts, case)
        return
    native = expected(NATIVE["images"][case["image"]])
    pixels = draw(fonts, case).load()
    differences = [(x, y) for y in range(SIZE[1]) for x in range(SIZE[0]) if pixels[x, y] != native.get((x, y), WHITE)]
    assert not differences


@pytest.mark.parametrize(
    "name", sorted(name for name, case in NATIVE["cases"].items() if case["image"] and refusal(case))
)
def test_turned_apart_ink_matches_native(fonts, name):
    """Runs refused only for their opaque box, drawn transparently: the native ink, exactly."""
    case = NATIVE["cases"][name]
    image = NATIVE["images"][case["image"]]
    assert image["cell"] is None and "grey" not in image
    native = expected(image)
    pixels = draw(fonts, {**case, "setup": [*case["setup"], ["transparent", 0]]}).load()
    differences = [(x, y) for y in range(SIZE[1]) for x in range(SIZE[0]) if pixels[x, y] != native.get((x, y), WHITE)]
    assert not differences


@pytest.mark.parametrize("name", sorted(name for name, case in NATIVE["cases"].items() if "position" in case))
def test_current_position_matches_native(fonts, name):
    """TA_UPDATECP runs leave the native logical current position."""
    case = NATIVE["cases"][name]
    if refusal(case):
        case = {**case, "setup": [*case["setup"], ["transparent", 0]]}
    assert play(fonts, case)._state.position == tuple(case["position"])


@pytest.fixture(scope="module")
def script():
    scripts = str(ROOT / "scripts")
    sys.path.insert(0, scripts)
    try:
        return runpy.run_path(str(ROOT / "scripts/vector_font.py"))
    finally:
        sys.path.remove(scripts)


def test_a_module_may_hold_one_vector_font_per_face(script):
    fonts = [script["vector_fnt_bytes"](), script["vector_fnt_bytes"](fixed=True)]
    with pytest.raises(UnsupportedOperation, match="Several vector fonts of one face"):
        BitmapFontFace.from_bytes(script["fon_bytes"](fonts))
    (face, italic) = BitmapFontFace.from_bytes(script["fon_bytes"]([fonts[0], script["vector_fnt_bytes"](italic=True)]))
    assert isinstance(face, VectorFontFace) and isinstance(italic, VectorFontFace) and italic.italic


def _ink(glyph):
    width, height = glyph.size
    left, top = glyph.bearing
    return {(left + x, top + y) for y in range(height) for x in range(width) if glyph.pixels[y * width + x]}


def test_slanted_strokes_turn_through_the_table_trig(fonts):
    # Native GetPath of an "A" turned 30 degrees at 400 pixels on a page 16
    # logical units to the pixel: its stroke points from the first, in 28.4.
    # Accurate trig misses several of them by 1/16 pixel.
    face = fonts.resolve(Font(height=6400, face_name=b"Pillow WMF Vector Padded"))
    strike = face.realize(Font(height=6400, escapement=300, orientation=300, face_name=b""), (1 / 16, 1 / 16))
    points = [point for stroke in strike.strokes(strike.font.glyph(ord("A"))) for point in stroke][:5]
    offsets = [(x - points[0][0], y - points[0][1]) for x, y in points[1:]]
    assert offsets == [(-1223, -4465), (2032, -1173), (-497, -1929), (611, -2569)]


def test_slanted_bold_strikes_one_pixel_right(fonts):
    # Off the right angles GDI's second strike lies one device pixel right,
    # not along the baseline.
    face = fonts.resolve(Font(height=40, face_name=b"Pillow WMF Vector Padded"))
    plain = face.realize(Font(height=40, escapement=450, orientation=450, face_name=b""), (1, 1))
    bold = face.realize(Font(height=40, weight=700, escapement=450, orientation=450, face_name=b""), (1, 1))
    ink = _ink(plain.glyph("A", 1 << 20))
    assert _ink(bold.glyph("A", 1 << 20)) == ink | {(x + 1, y) for x, y in ink}


def test_slanted_rules_are_one_parallelogram(fonts):
    # Native 28.4 rule paths on a 1/16 page: (start from the reference
    # point, along the run, across it) for the default text. A rule starts
    # from the first glyph's pixel origin.
    face = fonts.resolve(Font(height=640, face_name=b"Pillow WMF Vector Padded"))
    for height, escapement, rule in (
        (640, 300, ((272, 480), (1330, -768), (0, 16))),
        (640, 450, ((384, 384), (1086, -1086), (16, 16))),
        (640, 3300, ((-272, 480), (1330, 768), (0, 16))),
        (1600, 300, ((672, 1168), (3325, -1919), (16, 32))),
    ):
        request = Font(height=height, escapement=escapement, orientation=escapement, underline=1, face_name=b"")
        strike = face.realize(request, (Fraction(1, 16),) * 2)
        widths = strike.design_widths(TEXT.decode("cp1252"))
        first = [(value + 8) // 16 * 16 for value in strike.slanted_layout(widths, escapement, 0)[0][0]]
        (((start_x, start_y), along, across),) = strike.slanted_rules(widths, escapement)
        assert ((first[0] + start_x, first[1] + start_y), along, across) == rule


def test_slanted_layout_matches_native_28_4(fonts):
    # A 1/16 pixel page at 160 pixels and 45 degrees: the turned ascent is
    # 2047 (TEXTMETRIC's logical ascent), its lift 1447. Each origin lies in
    # the 28.4 window a native sweep of the reference point pins it to, and
    # the box corners are GetPath's.
    face = fonts.resolve(Font(height=2560, face_name=b"Pillow WMF Vector Padded"))
    strike = face.realize(Font(height=2560, escapement=450, orientation=450, face_name=b""), (Fraction(1, 16),) * 2)
    assert strike.slanted_metrics(450) == (2047, 511)
    widths = strike.design_widths(TEXT.decode("cp1252"))
    origins, box = strike.slanted_layout(widths, 450, 0)
    windows = [(1447, 1447), (2231, 663), (2955, -61), (3257, -363), None, (4343, -1449), (5188, -2294)]
    for origin, window in zip(origins, windows, strict=True):
        assert window is None or origin == window
    # TA_BASELINE leaves the lift out.
    strike = face.realize(Font(height=2560, escapement=300, orientation=300, face_name=b""), (Fraction(1, 16),) * 2)
    origins = strike.slanted_layout(widths, 300, 24)[0]
    windows = [(0, 0), (960, -555), (1847, -1066), (2216, -1280), None, (3546, -2047), (4581, -2645)]
    for origin, window in zip(origins, windows, strict=True):
        assert window is None or origin == window
    face = fonts.resolve(Font(height=1600, face_name=b"Pillow WMF Vector Padded"))
    strike = face.realize(Font(height=1600, escapement=300, orientation=300, face_name=b""), (Fraction(1, 16),) * 2)
    widths = strike.design_widths(TEXT.decode("cp1252"))
    assert strike.slanted_layout(widths, 300, 0)[1] == ((0, 0), (3325, -1920), (4125, -536), (800, 1384))
    assert strike.slanted_layout(widths, 300, 24)[1][0] == (-640, -1108)
    assert strike.slanted_layout(widths, 300, 8)[1][3] == (0, 0)


def test_realized_metrics(fonts):
    face = fonts.resolve(Font(height=40, face_name=b"Pillow WMF Vector Padded"))
    strike = face.realize(Font(height=40, face_name=b""), (1, 1))
    assert strike.ascent + strike.descent == 40
    bold = face.realize(Font(height=40, weight=700, face_name=b""), (1, 1))
    assert (bold.overhang, bold.bold_overflow, bold.bold_shift) == (1, True, 16)
    # Above that, bold's second strike is one design unit right: 1.6 pixels, truncated to 28.4.
    tall = face.realize(Font(height=96, weight=700, face_name=b""), (1, 1))
    assert (tall.bold_shift, tall.overhang) == (25, 2)
    italic = face.realize(Font(height=40, italic=1, face_name=b""), (1, 1))
    assert italic.overhang == 19
    with pytest.raises(ValueError, match="world-to-device transform"):
        face.realize(Font(height=40, face_name=b""), (1, 1), advanced=True)
    # GM_ADVANCED lays the run out in logical units, without the font's aspect.
    logical = face.realize(Font(height=40, face_name=b""), (1, 1), advanced=(2.0, 0.0, 0.0, 1.0))
    assert (logical.horizontal, logical.placement, logical.fractional_advances) == (1, (2.0, 0.0, 0.0, 1.0), True)
    turned = face.realize(Font(height=40, escapement=900, orientation=900, face_name=b""), (1, 1))
    assert (turned.matrix, turned.placement, turned.advance(26)) == ((0, -1, 1, 0), None, Fraction(277, 16))
    apart = face.realize(Font(height=40, escapement=900, face_name=b""), (1, 1))
    assert (apart.oriented, apart.matrix, apart.placement) == ((900, 0, False), (1, 0, 0, 1), None)
    # Each rule's height above the baseline, in pixels: the underline two design units below it.
    underlined = face.realize(Font(height=40, escapement=900, underline=1, strikeout=1, face_name=b""), (1, 1))
    assert underlined.rules == (-2, 8)
    # On an anisotropic page the run is laid out at the smaller axis's scale, then stretched.
    stretched = face.realize(Font(height=40, escapement=900, face_name=b""), (2, 1))
    assert (stretched.vertical, stretched.oriented[3]) == (1, (2, 0, 0, 1))
    with pytest.raises(UnsupportedOperation, match="Underlined or struck-out vector text turned apart"):
        face.realize(Font(height=40, escapement=900, underline=1, face_name=b""), (2, 1))
    bold = face.realize(Font(height=40, escapement=900, weight=700, strikeout=1, face_name=b""), (1, 1))
    assert bold.rules == (8,)
    with pytest.raises(UnsupportedOperation, match="Underlined or struck-out vector text turned apart"):
        face.realize(Font(height=40, escapement=900, underline=1, face_name=b""), (1, 1), advanced=(1.0, 0.5, 0.0, 1.0))
    slanted = Font(height=40, escapement=300, orientation=300, underline=1, face_name=b"")
    assert face.realize(slanted, (1, 1)).rules == (-2,)
    assert face.realize(slanted, (1, 1), advanced=(0.5, 0.0, 0.0, 0.5)).rules == (-2,)
    # On an anisotropic page the run is laid out at the smaller axis's scale.
    assert face.realize(slanted, (2, 1)).slant == (2, 1)
    ruled = face.realize(Font(height=40, escapement=900, orientation=900, underline=1, face_name=b""), (1, 1))
    assert ruled.decorations == ((-2, 1),)
