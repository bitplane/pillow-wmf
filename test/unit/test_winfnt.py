"""Windows bitmap font resources decode as their format and FreeType's driver read them."""

from pathlib import Path
from struct import pack

import freetype
import pytest

from pillow_wmf.binary import FormatError
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.winfnt import decode_strokes, read_fnt, read_fon, read_fonts

FONT = Path(__file__).resolve().parents[1] / "fonts/raster.fon"


@pytest.fixture
def raster(load_script):
    return load_script("raster_font.py")


def ink(glyph):
    return {(x, y) for y in range(glyph.height) for x in range(glyph.width) if glyph.pixel(x, y)}


def expected_ink(rows):
    return {(x, y) for y, row in enumerate(rows) for x, value in enumerate(row) if value == "#"}


def strike(raster, index=1, **options):
    height, ascent, leading = raster["STRIKES"][index]
    return raster["fnt_bytes"](
        raster["strike_glyphs"](height, ascent, leading), ascent=ascent, internal_leading=leading, **options
    )


def test_committed_font_is_reproducible(raster):
    assert FONT.read_bytes() == raster["font_bytes"]()


def test_module_strikes_keep_their_header_metrics(raster):
    fonts = read_fon(FONT.read_bytes())
    assert [(f.pixel_height, f.ascent, f.internal_leading) for f in fonts] == list(raster["STRIKES"])
    for font in fonts:
        assert font.face == b"Pillow WMF Raster"
        assert (font.version, font.vertical_resolution, font.horizontal_resolution) == (0x200, 96, 96)
        assert (font.first_char, font.last_char) == (0x20, 0x7F)
        assert font.first_char + font.default_char == 0x7F
        assert font.first_char + font.break_char == 0x20
        assert not font.vector


@pytest.mark.parametrize("version", (0x200, 0x300))
def test_glyphs_decode_from_column_strips(raster, version):
    height, ascent, leading = raster["STRIKES"][2]
    glyphs = raster["strike_glyphs"](height, ascent, leading)
    font = read_fnt(strike(raster, 2, version=version))
    assert font.version == version
    for code in (ord("A"), ord("B"), ord("|"), 0x7F):
        assert ink(font.glyph(code)) == expected_ink(glyphs[code])
        assert font.glyph(code).width == len(glyphs[code][0])


def test_glyphs_wider_than_one_strip(raster):
    rows = {code: ["#" + "." * 18 + "#"] * 4 for code in range(0x20, 0x80)}
    font = read_fnt(raster["fnt_bytes"](rows, ascent=3, internal_leading=0))
    assert ink(font.glyph(0x41)) == {(x, y) for y in range(4) for x in (0, 19)}


def test_decoding_matches_freetype(tmp_path):
    path = tmp_path / "raster.fon"
    path.write_bytes(FONT.read_bytes())
    for index, font in enumerate(read_fon(path.read_bytes())):
        face = freetype.Face(str(path), index)
        face.select_size(0)
        face.set_charmap(face.charmaps[0])
        for code in range(font.first_char, font.last_char + 1):
            face.load_char(chr(code), freetype.FT_LOAD_RENDER | freetype.FT_LOAD_TARGET_MONO)
            slot, bitmap = face.glyph, face.glyph.bitmap
            top = font.ascent - slot.bitmap_top
            theirs = {
                (x + slot.bitmap_left, y + top)
                for y in range(bitmap.rows)
                for x in range(bitmap.width)
                if bitmap.buffer[y * bitmap.pitch + x // 8] & (0x80 >> x % 8)
            }
            assert ink(font.glyph(code)) == theirs
            assert font.glyph(code).width == slot.advance.x >> 6


def test_codes_outside_the_font_draw_the_default_character(raster):
    font = read_fnt(strike(raster))
    assert font.glyph(0x10) == font.glyph(0xFF) == font.glyph(0x7F)


@pytest.mark.parametrize(
    ("name", "drawn"),
    (
        ("default-inside.fon", 0x7F),
        # Past the last character, Windows reads the stored offset as a code;
        ("default-past.fon", 0x60),
        ("default-shifted.fon", 0x70),
        # where that is outside the font too, it draws the first character,
        ("default-outside.fon", 0x20),
        ("default-above.fon", 0x30),
        ("default-below.fon", 0x41),
        # as it does where the sum, taken in a byte, comes before the first.
        ("default-wrap.fon", 0x20),
    ),
)
def test_default_character_outside_the_font_moves_into_it(raster, name, drawn):
    font = read_fnt(raster["default_fnt"](*raster["DEFAULT_FAMILIES"][name]))
    assert font.default_code == drawn
    assert font.glyph(font.first_char - 1) == font.glyph(0x100) == font.glyph(drawn)


def test_bare_fnt_is_one_font(raster):
    assert len(read_fonts(strike(raster))) == 1
    assert len(read_fonts(FONT.read_bytes())) == 3


def test_resource_padding_does_not_extend_the_font(raster):
    data = strike(raster)
    assert read_fnt(data + bytes(15)).glyphs == read_fnt(data).glyphs


@pytest.mark.parametrize(
    ("change", "reason"),
    ((lambda d: pack("<H", 0x100) + d[2:], "Version 1.0 raster font glyphs"),),
)
def test_undecoded_fonts_keep_their_header(raster, change, reason):
    font = read_fnt(change(strike(raster)))
    assert font.glyphs is None and font.face == b"Pillow WMF Raster"
    with pytest.raises(UnsupportedOperation, match=reason):
        font.glyph(0x41)


def test_colour_fonts_are_not_decoded(raster):
    font = read_fnt(strike(raster, version=0x300, flags=0x22))
    with pytest.raises(UnsupportedOperation, match="flags 0x00000022"):
        font.glyph(0x41)


def faceless(data):
    return data[:105] + pack("<I", 0) + data[109:]


@pytest.mark.parametrize(
    ("change", "message"),
    (
        (lambda d: d[:1], "Truncated font header"),
        (lambda d: d[:100], "Truncated font header"),
        (lambda d: pack("<H", 0x400) + d[2:], "Unknown font version"),
        (lambda d: d[:88] + pack("<H", 0) + d[90:], "Invalid font cell"),
        (lambda d: d[:95] + bytes([0x50, 0x40]) + d[97:], "Invalid font cell"),
        (lambda d: faceless(d)[:130], "Truncated character table"),
        (lambda d: faceless(d)[:600], "Glyph bits outside"),
        (lambda d: d[:105] + pack("<I", 1 << 20) + d[109:], "Font string outside"),
    ),
)
def test_malformed_fonts_are_rejected(raster, change, message):
    with pytest.raises(FormatError, match=message):
        read_fnt(change(strike(raster)))


def module(raster):
    return bytearray(raster["fon_bytes"]([strike(raster)]))


def test_malformed_pe_modules_are_rejected(raster):
    data = module(raster)
    data[64:66] = b"PE"
    with pytest.raises(FormatError, match="PE optional header"):
        read_fon(bytes(data))


def test_abc_spaced_fonts_read_as_plain_version_3_entries(raster):
    # Each 18 byte entry reads as three of six bytes: the glyph's own, an
    # empty one, and its width again over the resource's first bytes.
    glyphs = raster["strike_glyphs"](11, 9, 2)
    font = read_fnt(raster["fnt_bytes"](glyphs, ascent=9, internal_leading=2, version=0x300, flags=0x18))
    plain = read_fnt(raster["fnt_bytes"](glyphs, ascent=9, internal_leading=2, version=0x300))
    assert font.glyphs[0] == plain.glyphs[0] and font.glyphs[3] == plain.glyphs[1]
    assert font.glyphs[1].width == 0
    assert font.glyphs[2].width == plain.glyphs[0].width and font.glyphs[2].rows[0] == 0x00


@pytest.mark.parametrize(
    ("change", "message"),
    (
        (lambda d: b"ZM" + d[2:], "Not an MZ module"),
        (lambda d: d[:64] + b"LE" + d[66:], "Not an NE module"),
        (lambda d: d[:0x3C] + pack("<I", 1 << 20) + d[0x40:], "Not an NE module"),
        (lambda d: d[:100] + pack("<H", 0xFFF0) + d[102:], "Resource table outside"),
        (lambda d: d[:128] + pack("<H", 16) + d[130:], "Invalid resource alignment"),
        (lambda d: d[:152] + pack("<H", 0x7FF) + d[154:], "Truncated resource entries"),
        (lambda d: d[:158] + pack("<H", 0x7FFF) + d[160:], "Font resource outside"),
        (lambda d: d[:158] + pack("<H", 0) + d[160:], "Font resource outside"),
        (lambda d: d[:150] + pack("<H", 0x8009) + d[152:], "no font resources"),
    ),
)
def test_malformed_modules_are_rejected(raster, change, message):
    data = bytes(module(raster))
    # The resource table sits after the 64-byte stub and 64-byte NE header.
    assert data[128:130] == pack("<H", 4) and data[150:152] == pack("<H", 0x8008)
    with pytest.raises(FormatError, match=message):
        read_fon(change(data))


@pytest.mark.parametrize(("default", "loaded"), ((0x5F, 1), (0xF0, 0)))
def test_vector_fonts_whose_default_character_is_past_the_font_are_not_loaded(load_script, default, loaded):
    script = load_script("vector_font.py")
    font = bytearray(script["vector_fnt_bytes"](**script["LOADABLE"]))
    font[97] = default  # dfDefaultChar, after dfFirstChar 0x20 and dfLastChar 0xFF
    module = load_script("raster_font.py")["fon_bytes"]([bytes(font)], module="Pillow WMF Vector")
    assert len(read_fon(module)) == 1
    assert len(read_fonts(module)) == loaded


def test_vector_fonts_decode_to_strokes(load_script):
    script = load_script("vector_font.py")
    variants = script["VARIANTS"].values()
    for data, changes in zip(script["vector_modules"]().values(), variants, strict=True):
        (font,) = read_fonts(data)
        assert font.vector
        if changes.get("unique"):
            continue
        for code in range(script["FIRST"], script["LAST"] + 1):
            width, strokes = script["glyph"](
                code,
                **{key: changes[key] for key in ("wide", "inside", "zero_length", "special") if key in changes},
            )
            glyph = font.glyph(code)
            assert glyph.strokes == strokes
            if changes.get("fixed") or changes.get("widths") == "equal":
                width = script["FIXED_WIDTH"]
            elif changes.get("widths") == "covering":
                width = max(width, 1 + max((x for stroke in strokes for x, _ in stroke), default=0))
            assert glyph.width == width
        # Codes outside the font draw the default character.
        assert font.glyph(0x10) == font.glyph(0x7F)


def test_vector_moves_start_at_the_origin_and_pen_up_starts_a_stroke():
    # A line from the origin, a pen-up move, a line, and a stroke of one point.
    data = bytes([3, 4, 0x80, 1, 1, 0xFF, 0x02, 0x80, 5, 5])
    assert decode_strokes(data) == (((0, 0), (3, 4)), ((4, 5), (3, 7)))
    with pytest.raises(FormatError, match="Truncated vector glyph"):
        decode_strokes(bytes([1]))
