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
colour; elsewhere white. Runs that Windows drew partly in a system fallback face
have no image.
``position`` is the logical current position a TA_UPDATECP run left.

``recordings`` holds runs drawn instead into an enhanced metafile on an
MM_ANISOTROPIC reference DC of the same mapping, with ``setup`` steps as
above (``record`` marks such a case): the header's ``bounds`` and each
EMR_EXTTEXTOUTW record's bounds, reference point, options and advances,
and the current position. A recording made with a picture frame equal to
the surface also holds the native metafile (``emf``, hex) and ``played``,
the image entry of what PlayEnhMetaFile draws of it onto the whole surface.
``compatible`` requests GM_COMPATIBLE where a world transform is set.
"""

import hashlib
import json
import struct
from fractions import Fraction
from pathlib import Path

import pytest
import vector_font

from pillow_wmf import FontCollection, FontRequest, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.constants import ETO_IGNORELANGUAGE
from pillow_wmf.emf import Recorder
from pillow_wmf.objects import EncodedText, GlyphIndices, UnicodeText
from pillow_wmf.rendering import render
from pillow_wmf.text_layout import TextAlignment
from pillow_wmf.vector_font import VectorFontFace
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("vector_font_layout.json").read_text())
SIZE = 640, 240
ORIGIN, CENTRE = (16, 24), (320, 120)
aligned = TextAlignment.read
TEXT = b"AB|C \xc0Z"
WHITE, GREY = (255, 255, 255), (192, 192, 192)


def undrawn(case):
    """Whether native GDI drew part of a run in a system fallback face, which its data then leaves out."""
    setup = case["setup"]
    return any(kind == "text" and any(c < " " or "\x7f" <= c < "\xa0" for c in value) for kind, value in setup)


@pytest.fixture(scope="module")
def fonts():
    modules = vector_font.vector_modules()
    faces = ()
    for name, digest in NATIVE["modules_sha256"].items():
        assert hashlib.sha256(modules[name]).hexdigest() == digest
        faces += BitmapFontFace.from_bytes(modules[name])
    assert all(isinstance(face, VectorFontFace) for face in faces)
    return FontCollection(faces)


@pytest.mark.parametrize("part", ["cases", "recordings"])
def test_the_probe_has_the_recorded_cases(load_script, part):
    """What GDI drew can be asked for again: the probe has each case under the same name, with the same setup."""

    def comparable(fields, setup):
        fields = {name: value for name, value in fields.items() if name != "face"}
        return json.loads(json.dumps((fields, setup), default=lambda text: text.decode("latin-1")))

    cases = load_script("probe-windows-vector-fonts.py")["cases"]()
    for name, case in NATIVE[part].items():
        assert comparable(*cases[name.removeprefix("fixed/")]) == comparable(case["font"], case["setup"]), name


def draw(fonts, case):
    return play(fonts, case).image.convert("RGB")


def play(fonts, case, dc=None):
    """The context after drawing a case: a raster surface unless ``dc`` is given."""
    width, height = SIZE
    dc = RasterContext(width, height, fonts=fonts) if dc is None else dc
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
        elif kind == "record":
            pass
        elif kind == "compatible":
            dc.set_graphics_mode(1)
        elif kind == "align":
            alignment = value
        elif kind == "update":
            update = True
        elif kind == "advances":
            advances = tuple(value)
        elif kind == "pdy":
            advances = tuple(step for pair in value for step in pair)
            options |= 0x2000
        elif kind == "options":
            options |= value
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


@pytest.mark.parametrize("name", sorted(NATIVE["cases"]))
def test_drawn_surface_matches_native(fonts, name):
    case = NATIVE["cases"][name]
    if undrawn(case):
        assert case["image"] is None
        draw(fonts, case)
        return
    native = expected(NATIVE["images"][case["image"]])
    pixels = draw(fonts, case).load()
    differences = [(x, y) for y in range(SIZE[1]) for x in range(SIZE[0]) if pixels[x, y] != native.get((x, y), WHITE)]
    assert not differences


@pytest.mark.parametrize("name", sorted(name for name, case in NATIVE["cases"].items() if "position" in case))
def test_current_position_matches_native(fonts, name):
    """TA_UPDATECP runs leave the native logical current position."""
    case = NATIVE["cases"][name]
    if undrawn(case):
        case = {**case, "setup": [*case["setup"], ["transparent", 0]]}
    assert play(fonts, case)._state.position == tuple(case["position"])


def recorded(data):
    """The header's bounds, and each text record's bounds, reference, options and advances."""
    header, texts, offset = list(struct.unpack_from("<4i", data, 8)), [], 0
    while offset < len(data):
        kind, size = struct.unpack_from("<II", data, offset)
        if kind == 84:  # EMR_EXTTEXTOUTW
            bounds = list(struct.unpack_from("<4i", data, offset + 8))
            x, y, count, _, flags = struct.unpack_from("<2i3I", data, offset + 36)
            dx_offset = struct.unpack_from("<I", data, offset + 72)[0]
            pairs = 2 if flags & 0x2000 else 1
            dx = list(struct.unpack_from(f"<{count * pairs}i", data, offset + dx_offset)) if dx_offset else []
            texts.append([bounds, [x, y], flags, dx])
        offset += size
    return header, texts


@pytest.mark.parametrize("name", sorted(NATIVE["recordings"]))
def test_recording_matches_native(fonts, name):
    """A metafile DC records the run's bounds, advances and current position as native GDI does."""
    case = NATIVE["recordings"][name]
    recorder = play(fonts, case, Recorder(fonts=fonts))
    header, records = recorded(recorder.to_bytes())
    assert records == case["records"]
    assert header == case["header"]
    if "position" in case:
        assert recorder._state.position == tuple(case["position"])


@pytest.mark.parametrize("name", sorted(name for name, case in NATIVE["recordings"].items() if "emf" in case))
def test_playback_matches_native(fonts, name):
    """The native metafile played back one to one draws as PlayEnhMetaFile does."""
    case = NATIVE["recordings"][name]
    native = expected(NATIVE["images"][case["played"]])
    pixels = render(bytes.fromhex(case["emf"]), SIZE, fonts=fonts).load()
    differences = [(x, y) for y in range(SIZE[1]) for x in range(SIZE[0]) if pixels[x, y] != native.get((x, y), WHITE)]
    assert not differences


def test_vector_fonts_of_one_face_go_by_pitch_family_and_order():
    fonts = [
        vector_font.vector_fnt_bytes(),
        vector_font.vector_fnt_bytes(fixed=True),
        vector_font.vector_fnt_bytes(wide=False),
    ]
    (face,) = BitmapFontFace.from_bytes(vector_font.fon_bytes(fonts))
    proportional, fixed, _ = face.strikes
    assert face.font_for() is face.font_for(0x20) is face.font_for(2) is proportional
    assert face.font_for(0x31) is face.font_for(0x30) is fixed
    (reversed_face,) = BitmapFontFace.from_bytes(vector_font.fon_bytes(fonts[::-1]))
    assert reversed_face.font_for() is reversed_face.strikes[0]
    (face, italic) = BitmapFontFace.from_bytes(
        vector_font.fon_bytes([fonts[0], vector_font.vector_fnt_bytes(italic=True)])
    )
    assert isinstance(face, VectorFontFace) and isinstance(italic, VectorFontFace) and italic.italic


def test_a_width_over_a_zero_average_width_draws_nothing():
    (face,) = BitmapFontFace.from_bytes(vector_font.vector_fnt_bytes(average=0))
    for width, drawn in ((0, True), (9, False)):
        dc = RasterContext(120, 60, fonts=FontCollection([face]))
        dc.select_object(dc.create_font(Font(height=40, width=width, face_name=face.family.encode())))
        dc.text_out(4, 4, b"A|")
        assert (dc.image.convert("L").getextrema() != (255, 255)) is drawn


@pytest.mark.parametrize(
    ("height", "weight", "width", "spans"),
    (
        # What Windows fills of each column of pixels, as its first and last row from the baseline.
        (10, 400, 4, ((-7, 0), (-6, 0))),
        (11, 700, 4, ((-7, 0), (-7, 0), (-9, 0), (-9, 0))),
        (14, 700, 6, ((-9, 0), (-9, 0), (-11, 1), (-11, 1))),
    ),
)
def test_a_width_is_scaled_by_the_page_without_rounding(height, weight, width, spans):
    fonts = FontCollection(BitmapFontFace.from_bytes((Path(__file__).parents[1] / "fonts/vector.fon").read_bytes()))
    dc = RasterContext(32, 32, fonts=fonts)
    dc.set_map_mode(8)
    dc.set_window_extent(1000, 100)
    dc.set_viewport_extent(100, 100)
    dc.set_viewport_origin(5, 20)
    dc.set_text_alignment(25)
    dc.select_object(dc.create_font(FontRequest(height, width, weight=weight, face_name="Pillow WMF Several")))
    for text in "AB", "|":
        dc.text_out(0, 0, text.encode())
    image = dc.image.convert("L")
    ink = {(x - 5, y - 20) for y in range(32) for x in range(32) if image.getpixel((x, y)) < 128}
    assert ink == {(x, y) for x, (top, bottom) in enumerate(spans) for y in range(top, bottom + 1)}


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
        first = [(value + 8) // 16 * 16 for value in strike.slanted_layout(widths, escapement, aligned(0))[0][0]]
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
    origins, box, _ = strike.slanted_layout(widths, 450, aligned(0))
    windows = [(1447, 1447), (2231, 663), (2955, -61), (3257, -363), None, (4343, -1449), (5188, -2294)]
    for origin, window in zip(origins, windows, strict=True):
        assert window is None or origin == window
    # TA_BASELINE leaves the lift out.
    strike = face.realize(Font(height=2560, escapement=300, orientation=300, face_name=b""), (Fraction(1, 16),) * 2)
    origins = strike.slanted_layout(widths, 300, aligned(24))[0]
    windows = [(0, 0), (960, -555), (1847, -1066), (2216, -1280), None, (3546, -2047), (4581, -2645)]
    for origin, window in zip(origins, windows, strict=True):
        assert window is None or origin == window
    face = fonts.resolve(Font(height=1600, face_name=b"Pillow WMF Vector Padded"))
    strike = face.realize(Font(height=1600, escapement=300, orientation=300, face_name=b""), (Fraction(1, 16),) * 2)
    widths = strike.design_widths(TEXT.decode("cp1252"))
    assert strike.slanted_layout(widths, 300, aligned(0))[1] == ((0, 0), (3325, -1920), (4125, -536), (800, 1384))
    assert strike.slanted_layout(widths, 300, aligned(24))[1][0] == (-640, -1108)
    assert strike.slanted_layout(widths, 300, aligned(8))[1][3] == (0, 0)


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
    # GM_ADVANCED lays the run out in logical units, without the font's aspect,
    logical = face.realize(Font(height=40, face_name=b""), (1, 1), advanced=(2.0, 0.0, 0.5, 1.0))
    assert (logical.horizontal, logical.placement, logical.fractional_advances) == (1, (2.0, 0.0, 0.5, 1.0), True)
    # but along an axis in device pixels, whole ones where that is the device's x axis.
    level = face.realize(Font(height=40, face_name=b""), (1, 1), advanced=(2.0, 0.0, 0.0, -1.0))
    assert (level.horizontal, level.placement, level.fractional_advances) == (2, (1, 0, 0, -1), False)
    steep = face.realize(Font(height=40, face_name=b""), (1, 1), advanced=(0.0, 2.0, -1.0, 0.0))
    assert (steep.horizontal, steep.placement, steep.fractional_advances) == (2, (0, 1, -1, 0), True)
    turned = face.realize(Font(height=40, escapement=900, orientation=900, face_name=b""), (1, 1))
    assert (turned.matrix, turned.placement, turned.advance(26)) == ((0, -1, 1, 0), None, Fraction(277, 16))
    apart = face.realize(Font(height=40, escapement=900, face_name=b""), (1, 1))
    assert (apart.oriented, apart.matrix, apart.placement) == ((900, 0, (1, 0, 0, 1)), (1, 0, 0, 1), None)
    # Each rule's height above the baseline, in pixels: the underline two design units below it.
    underlined = face.realize(Font(height=40, escapement=900, underline=1, strikeout=1, face_name=b""), (1, 1))
    assert underlined.rules == (-2, 8)
    # On an anisotropic page the run is laid out at the smaller axis's scale, then stretched.
    stretched = face.realize(Font(height=40, escapement=900, face_name=b""), (2, 1))
    assert (stretched.vertical, stretched.oriented[2]) == (1, (2, 0, 0, 1))
    assert face.realize(Font(height=40, escapement=900, underline=1, face_name=b""), (2, 1)).rules == (-2,)
    bold = face.realize(Font(height=40, escapement=900, weight=700, strikeout=1, face_name=b""), (1, 1))
    assert bold.rules == (8,)
    slanted = Font(height=40, escapement=300, orientation=300, underline=1, face_name=b"")
    assert face.realize(slanted, (1, 1)).rules == (-2,)
    assert face.realize(slanted, (1, 1), advanced=(0.5, 0.0, 0.0, 0.5)).rules == (-2,)
    # On an anisotropic page the run is laid out at the smaller axis's scale.
    assert face.realize(slanted, (2, 1)).slant == (2, 1)
    ruled = face.realize(Font(height=40, escapement=900, orientation=900, underline=1, face_name=b""), (1, 1))
    assert ruled.decorations == ((-2, 1),)


def test_reflected_strokes_negate_and_hold_within_the_reflected_cell(fonts):
    # The driver truncates each point toward zero, so a reflected stroke is
    # the upright one negated, then held one pixel inside the reflected cell:
    # no further right than one pixel left of the origin where x reflects,
    # and no lower than one pixel above the ascent where y reflects.
    face = fonts.resolve(Font(height=40, face_name=b"Pillow WMF Vector Padded"))
    request = Font(height=40, face_name=b"")
    upright = face.realize(request, (1, 1))
    source = upright.font.glyph(ord("A"))
    plain = [point for stroke in upright.strokes(source) for point in stroke]
    for signs in ((-1, 1), (1, -1), (-1, -1)):
        strike = face.realize(request, (1, 1), reflect=signs)
        right = -16 if signs[0] < 0 else (upright.advance(source.width) - 1) * 16
        bottom = ((strike.font.ascent if signs[1] < 0 else strike.font.pixel_height - strike.font.ascent) - 1) * 16
        points = [point for stroke in strike.strokes(source) for point in stroke]
        assert points == [(min(x * signs[0], right), min(y * signs[1], bottom)) for x, y in plain]


@pytest.mark.parametrize("scales", ((Fraction(8, 5), Fraction(64, 75)), (Fraction(64, 75), Fraction(8, 5)), (2, 1)))
@pytest.mark.parametrize("escapement", (900, 2700))
def test_upright_letters_of_a_turned_run_are_those_of_level_text(scales, escapement):
    # The page stretches the cell that holds the strokes only once.
    fonts = FontCollection(BitmapFontFace.from_path(Path(__file__).resolve().parents[1] / "fonts/vector.fon"))
    face = fonts.resolve(Font(height=-6, face_name=b"Pillow WMF Several"))
    level, turned = (face.realize(Font(height=-6, escapement=turn, face_name=b""), scales) for turn in (0, escapement))
    for letter in "AB":
        assert _ink(turned.glyph(letter, 1 << 20)) == _ink(level.glyph(letter, 1 << 20))


@pytest.mark.parametrize("signs", ((-1, 1), (-1, -1), (1, -1)))
@pytest.mark.parametrize(("escapement", "orientation"), ((1800, 0), (0, 1800), (2100, 300)))
def test_runs_against_their_glyphs_measure_alike_on_mirrored_pages(signs, escapement, orientation):
    faces = BitmapFontFace.from_path(Path(__file__).resolve().parents[1] / "fonts/vector.fon")

    def measured(sx, sy):
        dc = RasterContext(64, 64, fonts=FontCollection(faces))
        dc.set_map_mode(8)
        dc.set_window_extent(64, 64)
        dc.set_viewport_extent(64 * sx, 64 * sy)
        font = FontRequest(height=20, escapement=escapement, orientation=orientation, face_name="Pillow WMF Several")
        dc.select_object(dc.create_font(font))
        return dc.measure_text({"x": 0, "y": 0, "text": EncodedText(b"AB")})[1]

    assert len(measured(1, 1)) == 2
    assert measured(*signs) == measured(1, 1)


@pytest.mark.parametrize("quality", (0, 5))
@pytest.mark.parametrize("escapement", (0, 900, 1800, 2700))
def test_strokes_are_placed_alike_in_text_that_skips_the_language_pack(fonts, escapement, quality):
    # Strokes go by their own widths in either.
    font = FontRequest(
        20, escapement=escapement, orientation=escapement, quality=quality, face_name="Pillow WMF Vector Tail"
    )
    pictures, records = [], []
    for options in (0, ETO_IGNORELANGUAGE):
        for dc in (RasterContext(96, 96, fonts=fonts), Recorder(fonts=fonts)):
            dc.select_object(dc.create_font(font))
            dc.ext_text_out(48, 48, UnicodeText("AB A"), options, None, ())
            if isinstance(dc, RasterContext):
                pictures.append(dc.image.tobytes())
            else:
                records.append(dc.metafile().header.bounds)
    assert pictures[0] == pictures[1]
    assert records[0] == records[1]


def _runs(fonts, *steps):
    """Each run drawn on its own surface, all with the same faces."""
    return [draw(fonts, {"face": "Pillow WMF Vector Padded", "font": font, "setup": setup}) for font, setup in steps]


def _forget(fonts):
    for face in fonts._faces.values():
        face._sizes.clear()


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (({"height": 12}, []), ({"height": 9}, [("zoom", (4, 3))])),
        (
            ({"height": -33, "escapement": 900, "orientation": 900}, [("advanced", 0), ("centre", 0)]),
            ({"height": -33}, [("world", (0, -1, 1, 0))]),
        ),
    ],
)
def test_a_run_does_not_depend_on_the_one_drawn_before_it(fonts, first, second):
    alone = []
    for step in (first, second):
        _forget(fonts)
        alone += _runs(fonts, step)
    for order in ((0, 1), (1, 0)):
        _forget(fonts)
        for index, image in zip(order, _runs(fonts, *((first, second)[index] for index in order)), strict=True):
            assert image.tobytes() == alone[index].tobytes()


def test_a_glyph_kept_as_strokes_is_cut_like_one_kept_as_pixels(fonts, monkeypatch):
    step = {"height": 40, "escapement": 0, "orientation": 900}, [("centre", 0)]
    _forget(fonts)
    (pixels,) = _runs(fonts, step)
    monkeypatch.setattr("pillow_wmf.vector_font.MAX_STROKE_PIXELS", 0)
    _forget(fonts)
    (strokes,) = _runs(fonts, step)
    _forget(fonts)
    assert strokes.tobytes() == pixels.tobytes()
