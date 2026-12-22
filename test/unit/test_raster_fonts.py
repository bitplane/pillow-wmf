"""Realizing and drawing Windows raster fonts against native GDI.

``raster_fonts.json`` holds what native GDI drew with ``test/fonts/raster.fon``
(strikes with 11, 14 and 19 pixel cells; see ``scripts/raster_font.py``) on
an MM_ANISOTROPIC 320x112 DIB with a white background, black text and an
opaque 0xC0C0C0 text background. Each case names the LOGFONT fields set on
top of weight 400 and the face, and an optional ``zoom`` (viewport over
window extent) or GM_ADVANCED ``world`` transform about (160, 56). The text
starts at (16, 24), or at (120, 56) under a world transform; a zoom maps
the origin back to device (16, 24).

The native run continued past ``"AB| "`` with characters that are not
evidence about the raster font, so each image is the ``columns`` left of
that run's final column: the opaque ``cell`` rectangle, black ``ink`` runs
``[y, x0, x1]`` and, elsewhere, white. ``masked`` runs hold pixels another
face drew there. A character drawn by a fallback face also moves the run's
other glyphs under a fractional scale, so these cases use whole scales;
``raster_font_layout.json`` holds runs without one.
"""

import json
import pickle
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import ImageChops

from pillow_wmf import FontCollection, FontFace, FontSubstitution, RasterContext, UnsupportedOperation, render
from pillow_wmf.binary import FormatError
from pillow_wmf.bitmap_font import BitmapFontFace, font_codepage
from pillow_wmf.glyph import Glyph
from pillow_wmf.text import default_face
from pillow_wmf.text_encoding import UNMAPPED, glyph_code_character
from pillow_wmf.winfnt import fon_resources
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("raster_fonts.json").read_text())
FAMILY = b"Pillow WMF Raster"
SIZE = 320, 112


@pytest.fixture(scope="module")
def raster():
    (face,) = BitmapFontFace.from_path(ROOT / "test/fonts/raster.fon")
    return face


def draw(raster, font, setup=None, text=b"AB| ", fonts=None):
    dc = RasterContext(*SIZE, fonts=fonts or FontCollection([raster]))
    dc.set_map_mode(8)
    dc.set_background_color(0xC0C0C0)
    origin = 16, 24
    if setup and setup[0] == "zoom":
        numerator, denominator = setup[1]
        dc.set_window_extent(SIZE[0] * denominator, SIZE[1] * denominator)
        dc.set_viewport_extent(SIZE[0] * numerator, SIZE[1] * numerator)
        origin = tuple(value * denominator // numerator for value in origin)
    elif setup:
        m11, m12, m21, m22 = setup[1]
        x, y = 160, 56
        dc.set_graphics_mode(2)
        dc.set_world_transform(m11, m12, m21, m22, x - (m11 * x + m21 * y), y - (m12 * x + m22 * y))
        origin = x - 40, y
    dc.select_object(dc.create_font(Font(**{"weight": 400, "face_name": FAMILY, **font})))
    dc.text_out(*origin, text)
    return dc.image.convert("RGB")


@pytest.mark.parametrize("name", sorted(NATIVE["cases"]))
def test_drawn_run_matches_native(raster, name):
    case = NATIVE["cases"][name]
    native = NATIVE["images"][case["image"]]
    image = draw(raster, case["font"], case.get("setup"))
    left, top, right, bottom = native["cell"]
    ink = {(x, y) for y, x0, x1 in native["ink"] for x in range(x0, x1)}
    masked = {(x, y) for y, x0, x1 in native.get("masked", ()) for x in range(x0, x1)}
    differences = [
        (x, y)
        for y in range(SIZE[1])
        for x in range(native["columns"])
        if (x, y) not in masked
        and image.getpixel((x, y))
        != ((0, 0, 0) if (x, y) in ink else (192, 192, 192) if left <= x < right and top <= y < bottom else (255,) * 3)
    ]
    assert not differences


def test_module_groups_strikes_into_one_face(raster):
    assert raster.family == "Pillow WMF Raster"
    assert (raster.weight, raster.italic, raster.charset, raster.symbol) == (400, False, 0, False)
    assert [font.pixel_height for font in raster.strikes] == [11, 14, 19]
    assert raster.codepages == 1  # Windows-1252
    copy = pickle.loads(pickle.dumps(raster))
    assert copy.realize(Font(height=14), (1, 1)).ascent == 11


@pytest.mark.parametrize(
    "height,cell,factor",
    [
        (1, 11, 1),
        (13, 11, 1),
        (14, 14, 1),
        (18, 14, 1),
        (21, 19, 1),
        (22, 11, 2),
        (27, 11, 2),
        (28, 14, 2),
        (33, 11, 3),
        (38, 19, 2),
        (42, 14, 3),
        (95, 19, 5),
        # Past five the width stops scaling, at a cost for the differing factors.
        (66, 11, 6),
        (84, 14, 6),
        (88, 14, 6),
        (112, 14, 8),
        (114, 19, 6),
        (133, 19, 7),
        (171, 19, 8),
        (190, 19, 8),
        # Character heights: the cell less internal leading.
        (-8, 11, 1),
        (-12, 14, 1),
        (-16, 19, 1),
        (-18, 11, 2),
        (-24, 14, 2),
        (-48, 19, 3),
        (-54, 19, 3),
        (-72, 14, 6),
        (-90, 19, 5),
        (-96, 19, 6),
        (-112, 19, 7),
        (-120, 19, 7),
        (-127, 19, 8),
    ],
)
def test_strike_choice_matches_native(raster, height, cell, factor):
    font, vertical, horizontal = raster.select(abs(height), character=height < 0)
    assert (font.pixel_height, vertical, horizontal) == (cell, factor, min(factor, 5))


def test_metrics_scale_with_the_strike(raster):
    realized = raster.realize(Font(height=28, weight=700, italic=1, underline=1, strikeout=1), (1, 1))
    assert (realized.ascent, realized.descent) == (22, 6)
    assert realized.decorations == ((-2, 2), (6, 2, 1))
    glyph = realized.glyph("A", 10000)
    # Twice the 10 pixel A, one pixel of bold and the 13 pixel italic overhang
    # plus the bold-italic pixel of a doubled width.
    assert glyph.advance == 21
    assert glyph.size == (21 + 14, 28)
    assert glyph.bearing == (0, -22)


def test_characters_outside_the_font_draw_the_default_character(raster):
    realized = raster.realize(Font(height=14), (1, 1))
    # The test font draws its default box for every code it leaves undefined.
    assert realized.glyph("À", 10000) == realized.glyph("~", 10000)
    assert realized.glyph("À", 10000) != realized.glyph("B", 10000)
    strict = raster.realize(Font(height=14), (1, 1), missing_glyph="error")
    with pytest.raises(UnsupportedOperation, match="Missing glyph"):
        strict.glyph("À", 10000)


@pytest.mark.parametrize(
    "height,width,chosen",
    [
        # The width cost decides between strikes as well as factors.
        (114, 6, (19, 6, 1)),
        (114, 30, (19, 6, 3)),
        (30, 40, (14, 2, 5)),
        # A width is compared in whole device pixels, and halves round up.
        (14, 8, (14, 1, 1)),
        (14, 9, (14, 1, 2)),
        # 65 pixels past eight times the tallest strike still draws.
        (217, None, (19, 8, 5)),
        (218, None, None),
    ],
)
def test_requested_widths_and_limits(raster, height, width, chosen):
    choice = raster.select(height, width)
    assert (choice and (choice[0].pixel_height, *choice[1:])) == chosen


def test_heights_no_strike_suits_take_a_substitute_face(raster, face):
    # The face alone cannot realize it; a collection draws another face.
    with pytest.raises(ValueError, match="No strike of raster face"):
        raster.realize(Font(height=219), (1, 1))
    fonts = FontCollection([raster])
    draw(raster, {"height": 219}, fonts=fonts)
    assert fonts.substitutions == [
        FontSubstitution(FAMILY.decode(), "Liberation Sans", "raster face; Windows substitutes 'Arial'")
    ]
    fonts = FontCollection([raster, face], aliases={"Arial": "Pillow WMF Test"})
    substitute = draw(raster, {"height": 219, "face_name": b"Pillow WMF Test"}, fonts=fonts)
    assert draw(raster, {"height": 219}, fonts=fonts).tobytes() == substitute.tobytes()


ASPECT = b"Pillow WMF Raster Aspect"


@pytest.mark.parametrize(
    "fields,flags,selected,box",
    [
        # SetMapperFlags(1) leaves the face whose strikes are for 72x96 pixels
        # none. Windows draws Arial: at weight 0 too, not the MS Sans Serif
        # strike 16 pixels high that a missing family takes.
        ({"face_name": ASPECT, "height": 18}, 1, "Arial", (2, 0, 27, 18)),
        ({"face_name": ASPECT, "height": 16, "weight": 0}, 1, "Arial", (2, 0, 23, 16)),
        # The request's hints name the face, not the raster face's own Swiss
        # family. Windows' boxes, 23 by 17 and 29 by 18 pixels, need its faces.
        ({"face_name": ASPECT, "height": 18, "pitch_and_family": 0x12}, 1, "Times New Roman", None),
        ({"face_name": ASPECT, "height": 18, "pitch_and_family": 0x31}, 1, "Courier New", None),
        # One pixel past the tallest strike's 66 at PROOF_QUALITY: Arial, in
        # a cell 84 pixels high that only its own tables give.
        ({"face_name": FAMILY, "height": 86, "quality": 2}, 0, "Arial", None),
    ],
)
def test_requests_no_strike_suits_draw_windows_face(fields, flags, selected, box):
    """What Windows drew on an opaque 128x128 MM_TEXT DC from (2, 0), and the box our stand-in matches.

    Liberation Sans has Arial's advances and cells at these sizes.
    """
    modules = [
        module
        for name in ("raster.fon", "edges.fon")
        for module in BitmapFontFace.from_path(ROOT / "test/fonts" / name)
    ]
    fonts = FontCollection(modules)
    dc = RasterContext(128, 128, fonts=fonts)
    dc.set_background_mode(2)
    dc.set_background_color(0x00FFFF)
    dc.set_mapper_flags(flags)
    dc.select_object(dc.create_font(Font(**{"weight": 400, "quality": 3, **fields})))
    dc.text_out(2, 0, b"AB|")
    assert [(item.selected, item.reason) for item in fonts.substitutions] == [
        ("Liberation Sans", f"raster face; Windows substitutes {selected!r}")
    ]
    if box is not None:
        assert ImageChops.invert(dc.image.convert("RGB")).getbbox() == box


def fnt(script, height, **options):
    leading = options.pop("internal_leading", 0)
    glyphs = script["strike_glyphs"](height, height, leading)
    data = script["fnt_bytes"](glyphs, face="Open", ascent=height, internal_leading=leading, **options)
    return BitmapFontFace.from_bytes(data)[0].strikes[0]


def test_uneven_scaling_is_priced_against_even_scaling(load_script):
    # 22x3 overshoots 58 by eight pixels; 8x7 falls two short but scales its
    # width only five times.
    script = load_script("raster_font.py")
    small, large = (fnt(script, height) for height in (8, 22))
    face = BitmapFontFace([small, large])
    assert face.select(57) == (large, 2, 2)
    assert face.select(62) == (large, 3, 3)
    # Seven and more times a strike of nine pixels or less are passed over.
    assert BitmapFontFace([small]).select(58) is None
    assert BitmapFontFace([fnt(script, 10)]).select(70)[1:] == (7, 5)


def test_equal_strikes_take_the_first_in_the_module(load_script):
    script = load_script("raster_font.py")
    first, second = fnt(script, 14), fnt(script, 14, internal_leading=4)
    for strikes in ((first, second), (second, first)):
        assert BitmapFontFace(strikes).select(14)[0] is strikes[0]


def test_strikes_prefer_the_requested_pitch_and_family(load_script):
    script = load_script("raster_font.py")
    swiss, roman = fnt(script, 14), fnt(script, 14, pitch_and_family=0x11)
    fixed = replace(swiss, pixel_width=8)
    face = BitmapFontFace([fixed, roman, swiss])
    assert face.select(14)[0] is swiss
    assert face.select(14, pitch_and_family=1)[0] is fixed
    assert face.select(14, pitch_and_family=0x10)[0] is roman


def test_strikes_without_an_average_width(load_script):
    script = load_script("raster_font.py")
    narrow = replace(fnt(script, 14), average_width=0)
    # Drawn unscaled unless a width is requested, which rules the strike out.
    assert BitmapFontFace([narrow]).select(14) == (narrow, 1, 1)
    assert BitmapFontFace([narrow]).select(14, 5) is None
    assert BitmapFontFace([narrow]).select(14, 0) == (narrow, 1, 1)
    wide = fnt(script, 22)
    assert BitmapFontFace([narrow, wide]).select(14, 5)[0] is wide


def test_control_characters_shape_as_the_language_pack_does(raster):
    realized = raster.realize(Font(height=14), (1, 1))
    space, default = realized.glyph(" ", 10000), realized.glyph("\xc0", 10000)
    # Separators the font lacks take no room; C1 controls draw its space, without an advance.
    assert [glyph.advance for glyph in realized.shape("\t\x1c\x81", 10000)] == [0, 0, 0]
    assert realized.shape("\x81", 10000)[0].pixels == space.pixels
    # Others take a fallback face natively; without one, the default character.
    assert realized.shape("\x01", 10000) == (default,)
    assert [realized.finds(c) for c in "\x01\x10\x81\x80A\xc0"] == [False, False, True, False, True, True]
    # Past the language pack every character is the font's to draw.
    assert realized.shape("\t\x81", 10000, raw=True) == (default, default)


def test_glyph_indices_are_byte_codes(raster):
    realized = raster.realize(Font(height=14), (1, 1))
    assert realized.glyph_index(0x41, 10000) is realized.glyph("A", 10000)
    # Indices outside the font's codes draw its default character.
    for index in (0, 0x1F, 0x80, 0xFFFF):
        assert realized.glyph_index(index, 10000) is realized.glyph("\xc0", 10000)


def test_links_fill_what_a_raster_face_lacks(raster):
    link = FontFace.from_path(ROOT / "test/fonts/dbcs.ttf")
    collection = FontCollection([raster, link], fallbacks={"Pillow WMF Raster": [link.family]})
    request = Font(height=14, face_name=FAMILY)
    run = collection.realize(request, raster, (1, 1))
    # The link's cell is as high as the strike's ascent; its control glyphs fit the strike's cell.
    assert (run.fallbacks[0].ascent + run.fallbacks[0].descent, run.ascent) == (11, 11)
    assert run.shape("\u0393", 10000, raw=True) == (run.fallbacks[0].glyph("\u0393", 10000),)
    assert run.shape("A\x01\t", 10000) == (
        run.primary.glyph("A", 10000),
        run.control_fallback.primary.glyph("\x01", 10000),
        Glyph((0, 0), (0, 0), b"", 0),
    )


def test_gdi_links_no_raster_face(raster, face):
    request = Font(height=14, face_name=b"Pillow WMF Test")
    alone = FontCollection([raster, face]).realize(request, face, (1, 1))
    linked = FontCollection([raster, face], fallbacks={"Pillow WMF Test": ["Pillow WMF Raster"]})
    run = linked.realize(request, face, (1, 1))
    assert not run.fallbacks
    assert run.shape("|\x01", 10000) == alone.shape("|\x01", 10000)


def test_symbol_and_vector_links_are_as_high_as_the_base_em(load_script):
    root = ROOT / "test/fonts"
    base, symbols = (FontFace.from_path(root / name) for name in ("encoding.ttf", "symbols.ttf"))
    (vector,) = BitmapFontFace.from_path(root / "vector.fon")
    fonts = FontCollection(
        [base, symbols, vector], fallbacks={base.family: ["Pillow WMF Symbols", "Pillow WMF Several"]}
    )
    for height, em, advances in ((24, 20, (10, 7)), (-24, 24, (12, 9))):
        run = fonts.realize(Font(height=height, quality=3, face_name=base.family.encode()), base, (1, 1))
        assert [link.ascent + link.descent for link in run.fallbacks] == [em, em]
        # What native GDI drew with symbols.ttf linked to encoding.ttf.
        assert tuple(glyph.advance for glyph in run.shape("\uf041\uf0e9", 10000)) == advances
        assert run.shape("|", 10000) == (run.fallbacks[1].glyph("|", 10000),)
        # Neither stands in for a control character.
        assert run.shape("\x01", 10000) == (run.primary.glyph("\x01", 10000),)


@pytest.mark.parametrize(
    "fields,substitute",
    [
        # OUT_TT_ONLY_PRECIS and OUT_PS_ONLY_PRECIS refuse raster faces.
        ({"out_precision": 7}, "Arial"),
        ({"out_precision": 10}, "System"),
        # Charsets the face lacks take the mapper's usual substitutes.
        ({"charset": 2}, "Wingdings"),
        ({"charset": 128}, "MS PGothic"),
        ({"charset": 204}, "Arial"),
        ({"charset": 255}, "Arial"),
        # The request's hints name another default face, whatever the face's own family.
        ({"out_precision": 7, "pitch_and_family": 0x12}, "Times New Roman"),
        ({"out_precision": 7, "pitch_and_family": 0x31}, "Courier New"),
        ({"charset": 204, "pitch_and_family": 0x12}, "Times New Roman"),
    ],
)
def test_mapper_substitutes_for_raster_faces(raster, face, fields, substitute):
    request = Font(height=14, weight=400, face_name=FAMILY, **fields)
    # Without the substitute, a bundled face stands in for it.
    fonts = FontCollection([raster])
    assert fonts.resolve(request).family == (
        "Pillow WMF Wingdings Fallback" if substitute == "Wingdings" else "Liberation Sans"
    )
    assert fonts.substitutions[0].reason.endswith(f"Windows substitutes {substitute!r}")
    fonts = FontCollection([raster, face], aliases={substitute: "Pillow WMF Test"})
    if fields.get("charset") in (2, 128, 204, 255):
        face.codepages |= 1 << 30 | 1 << 2 | 1 << 17
    assert fonts.resolve(request) is face


@pytest.mark.parametrize("fields", [{}, {"charset": 1}, {"out_precision": 4}, {"out_precision": 6}, {"quality": 3}])
def test_other_requests_keep_the_raster_face(raster, fields):
    request = Font(height=14, weight=400, face_name=FAMILY, **fields)
    assert FontCollection([raster]).resolve(request) is raster


def charset_face(script, charset, **options):
    glyphs = script["strike_glyphs"](11, 9, 2)
    fnt = script["fnt_bytes"](glyphs, face="Charset", ascent=9, internal_leading=2, charset=charset, **options)
    return BitmapFontFace.from_bytes(fnt)[0]


@pytest.mark.parametrize(
    "charset,ansi,codepage",
    [
        (0, 1250, 1252),
        (204, 1252, 1251),
        (128, 1252, 932),
        (130, 1252, 1361),
        # OEM, Macintosh, default and undefined charsets take the ANSI page.
        (255, 1252, 1252),
        (255, 1251, 1251),
        (77, 1252, 1252),
        (1, 1250, 1250),
        (5, 1252, 1252),
        # A double-byte ANSI environment takes Windows-1252 instead.
        (255, 932, 1252),
        (254, 1252, 65001),
    ],
)
def test_the_font_charset_decodes_its_codes_and_text(load_script, charset, ansi, codepage):
    assert font_codepage(charset, ansi) == codepage
    face = charset_face(load_script("raster_font.py"), charset)
    fonts = FontCollection([face], ansi_codepage=ansi)
    for requested in {charset, 1}:
        request = Font(height=11, charset=requested, face_name=b"Charset")
        assert fonts.resolve(request) is face
        realized = fonts.realize(request, face, (1, 1))
        for byte in b"AB| ":
            (character,) = fonts.decode(request, face, bytes((byte,)))
            assert realized.glyph(character, 10000) is realized.glyph_index(byte, 10000)
    other = Font(height=11, charset=0 if charset else 204, face_name=b"Charset")
    assert fonts.resolve(other).family == "Liberation Sans"
    assert fonts.substitutions == [
        FontSubstitution("Charset", "Liberation Sans", f"charset {other.charset}; Windows substitutes 'Arial'")
    ]


def test_bytes_of_an_oem_font_name_its_glyphs(load_script):
    script = load_script("raster_font.py")
    glyphs = dict.fromkeys(range(256), script["strike_glyphs"](11, 9, 2)[0x20])
    fnt = script["fnt_bytes"](
        glyphs, face="Charset", ascent=9, internal_leading=2, charset=255, first=0, last=255, default=0
    )
    (face,) = BitmapFontFace.from_bytes(fnt)
    fonts = FontCollection([face])
    request = Font(height=11, charset=255, face_name=b"Charset")
    realized = fonts.realize(request, face, (1, 1)).primary
    text = fonts.decode(request, face, bytes(range(256)))
    assert [realized.cmap[ord(character)] - 1 for character in text] == list(range(256))


def test_symbol_strikes_answer_to_codes_and_the_private_use_area(load_script):
    face = charset_face(load_script("raster_font.py"), 2)
    assert (face.symbol, face.codepages) == (True, 0)
    realized = face.realize(Font(height=11), (1, 1))
    assert realized.cmap[0xF041] == realized.cmap[0x41] == 0x41 - 0x20 + 1
    assert realized.break_character == 0xF020


def test_east_asian_strikes_draw_single_bytes_and_load_a_vertical_face(load_script):
    script = load_script("raster_font.py")
    glyphs = dict.fromkeys(range(256), script["strike_glyphs"](11, 9, 2)[0x20])
    fnt = script["fnt_bytes"](
        glyphs, face="Charset", ascent=9, internal_leading=2, charset=128, first=0, last=255, default=0
    )
    face, vertical = BitmapFontFace.from_bytes(fnt)
    assert (face.family, vertical.family) == ("Charset", "@Charset")
    cmap = face.realize(Font(height=11), (1, 1), codepage=932).cmap
    assert cmap[ord("A")] == 0x42 and cmap[0xFF71] == 0xB2
    # A lead byte alone stands for no character.
    assert not {0x82, 0xE1} & {position - 1 for position in cmap.values()}
    assert glyph_code_character(0xB1, 932) == "\uff71"
    assert glyph_code_character(0x81, 932) == UNMAPPED


@pytest.mark.parametrize("plus", [False, True])
def test_pe_modules_hold_raster_fonts(raster, load_script, plus):
    script = load_script("raster_font.py")
    fonts = fon_resources((ROOT / "test/fonts/raster.fon").read_bytes())
    (face,) = BitmapFontFace.from_bytes(script["pe_bytes"](fonts, plus=plus))
    assert face.strikes == raster.strikes
    # Resources load by ascending identifier.
    data = script["pe_bytes"](fonts, identifiers=(30, 20, 10), plus=plus)
    (face,) = BitmapFontFace.from_bytes(data)
    assert face.strikes == raster.strikes[::-1]
    for end in (0x80, 0x1F0, 0x210, len(data) - 0x400):
        with pytest.raises(FormatError):
            BitmapFontFace.from_bytes(data[:end])
    # Windows loads no font from a PE module of vector fonts, or one mixing raster and vector fonts.
    vector = load_script("vector_font.py")["vector_fnt_bytes"]()
    assert not BitmapFontFace.from_bytes(script["pe_bytes"]([vector], plus=plus))
    for module in (script["pe_bytes"], script["fon_bytes"]):
        assert not BitmapFontFace.from_bytes(module([fonts[0], vector]))


def test_mixed_strikes_are_not_one_face(load_script):
    script = load_script("raster_font.py")
    glyphs = script["strike_glyphs"](11, 9, 2)
    regular = script["fnt_bytes"](glyphs, face="Mixed", ascent=9, internal_leading=2)
    fonts = [BitmapFontFace.from_bytes(regular)[0].strikes[0]]
    with pytest.raises(ValueError, match="share"):
        BitmapFontFace([*fonts, replace(fonts[0], weight=700, pixel_height=12)])
    with pytest.raises(ValueError, match="Vector font glyphs"):
        BitmapFontFace([replace(fonts[0], type=1, glyphs=None)])


def test_stock_fonts_and_no_font_keep_their_device_size(load_script):
    # Native GDI draws text with no font selected exactly as the System stock
    # font, and stock fonts 10-16 at their LOGFONT size in device pixels under
    # any mapping or scaling world transform, in metafile playback too; a
    # quarter turn still turns them. A font created from the same LOGFONT
    # scales. Observed with Windows' own System font, whose bytes cannot be
    # shipped; a controlled face takes its name here.
    script = load_script("raster_font.py")
    strikes = [
        script["fnt_bytes"](
            script["strike_glyphs"](height, ascent, leading),
            face="System",
            weight=700,
            ascent=ascent,
            internal_leading=leading,
        )
        for height, ascent, leading in script["STRIKES"]
    ]
    (system,) = BitmapFontFace.from_bytes(script["fon_bytes"](strikes, module="System"))
    fonts = FontCollection([system])

    def ink(setup, font):
        dc = RasterContext(*SIZE, fonts=fonts)
        dc.set_map_mode(8)
        if setup and setup[0] == "zoom":
            numerator, denominator = setup[1]
            dc.set_window_extent(SIZE[0] * denominator, SIZE[1] * denominator)
            dc.set_viewport_extent(SIZE[0] * numerator, SIZE[1] * numerator)
        elif setup:
            dc.set_graphics_mode(2)
            dc.set_world_transform(*setup[1], 100, 0)
        if font == "stock":
            dc.select_object(dc.get_stock_object(13))
        elif font == "copy":
            dc.select_object(dc.create_font(Font(height=16, width=7, weight=700, quality=2, face_name=b"System")))
        dc.text_out(4, 4, b"AB|B")
        image = dc.image.convert("L")
        box = image.point(lambda value: 255 if value < 128 else 0).getbbox()
        return image.crop(box).tobytes(), (box[2] - box[0], box[3] - box[1])

    upright = ink(None, "none")
    assert ink(None, "stock") == upright
    for setup in (("zoom", (2, 1)), ("zoom", (1, 2)), ("world", (2, 0, 0, 2))):
        assert ink(setup, "stock") == ink(setup, "none") == upright
    assert ink(("zoom", (2, 1)), "copy")[1] != upright[1]
    turned = ink(("world", (0, 1, -1, 0)), "stock")[1]
    assert turned == upright[1][::-1]
    for name in ("emf-zoom-2-stock-13", "emf-zoom-2-nofont"):
        image = render(script["metafile_cases"]()[name][1], (640, 240), fonts=fonts).convert("L")
        box = image.point(lambda value: 255 if value < 128 else 0).getbbox()
        assert box[3] - box[1] == upright[1][1]


# The faces Windows realized for the controlled raster face, and for a vector
# face, asked for in each charset it lacks: one for each hint of
# CHARSET_HINTS. At every height, weight, quality and slant probed, with or
# without the reference fonts loaded, each was the face a missing family
# realizes. FF_SCRIPT and FF_DECORATIVE hints are left out: there Windows
# weighs every installed face.
CHARSET_HINTS = (0x00, 0x01, 0x02, 0x12, 0x22, 0x31, 0x32)
WESTERN = ("Arial", "Courier New", "Arial", "Times New Roman", "Arial", "Courier New", "Courier New")
WINDOWS_CHARSET_FACES = {
    2: ("Wingdings", "Webdings", "Wingdings", "Symbol", "Wingdings", "Wingdings", "Wingdings"),
    77: WESTERN,
    128: ("MS PGothic", "MS Gothic", "MS PGothic", "PMingLiU", "MS PGothic", "MS Gothic", "MS PGothic"),
    129: ("Gulim", "GulimChe", "Gulim", "PMingLiU", "Gulim", "GulimChe", "Gulim"),
    134: ("SimSun", "NSimSun", "SimSun", "PMingLiU", "SimSun", "NSimSun", "SimSun"),
    136: ("PMingLiU", "MingLiU", "PMingLiU", "PMingLiU", "PMingLiU", "MingLiU", "PMingLiU"),
    **dict.fromkeys((161, 162, 163, 177, 178, 186, 204, 238, 255), WESTERN),
    222: ("Leelawadee UI", "MingLiU", "Leelawadee UI", "PMingLiU", "Leelawadee UI", "MingLiU", "MingLiU"),
}
# Where Windows weighed every installed face for a missing family too, and
# ``default_face`` leaves the choice to the host: FF_ROMAN in the East Asian
# and Thai charsets, and fixed pitch in Thai.
WEIGHED = {(128, 0x12), (129, 0x12), (134, 0x12), (222, 0x12), (222, 0x01), (222, 0x31), (222, 0x32)}


@pytest.mark.parametrize("module", ["raster.fon", "vector.fon"])
def test_a_face_in_a_charset_it_lacks_takes_a_missing_family_s_face(module):
    face = BitmapFontFace.from_path(ROOT / "test/fonts" / module)[0]
    for charset, faces in WINDOWS_CHARSET_FACES.items():
        for hint, windows in zip(CHARSET_HINTS, faces, strict=True):
            substitute = default_face(charset, hint)
            assert (windows == substitute) == ((charset, hint) not in WEIGHED), (charset, hint)
            fonts = FontCollection([face])
            name = face.family.encode()
            fonts.resolve(Font(height=14, weight=400, charset=charset, pitch_and_family=hint, face_name=name))
            assert [record.reason for record in fonts.substitutions] == [
                f"charset {charset}; Windows substitutes {substitute!r}"
            ]


@pytest.mark.parametrize(
    "height,hint,selected,cell,stands_in",
    [
        # Issue #290's run: Arial in a 14 pixel cell, its advances 8, 7 and 2
        # from Arial's own device tables, which Liberation Sans lacks.
        (14, 0x00, "Arial", (17, 14), False),
        (18, 0x00, "Arial", (25, 18), True),
        (-14, 0x00, "Arial", (21, 16), True),
        (-24, 0x00, "Arial", (37, 27), True),
        (14, 0x12, "Times New Roman", (17, 14), False),
        (14, 0x31, "Courier New", (21, 14), False),
    ],
)
def test_a_raster_face_in_a_charset_it_lacks_draws_windows_face(raster, height, hint, selected, cell, stands_in):
    """The face and the extent of "AB|" that Windows realized, at weight 400 and NONANTIALIASED_QUALITY.

    Greek, Central European, Cyrillic and OEM requests realized the same.
    Where Liberation Sans has Arial's cell, its opaque run is that size.
    """
    for charset in (161, 204, 238, 255):
        fonts = FontCollection([raster])
        dc = RasterContext(128, 128, fonts=fonts)
        dc.set_background_mode(2)
        dc.set_background_color(0x00FFFF)
        font = Font(height=height, weight=400, quality=3, charset=charset, pitch_and_family=hint, face_name=FAMILY)
        dc.select_object(dc.create_font(font))
        dc.text_out(2, 0, b"AB|")
        assert fonts.substitutions == [
            FontSubstitution(FAMILY.decode(), "Liberation Sans", f"charset {charset}; Windows substitutes {selected!r}")
        ]
        if stands_in:
            assert ImageChops.invert(dc.image.convert("RGB")).getbbox() == (2, 0, 2 + cell[0], cell[1])
