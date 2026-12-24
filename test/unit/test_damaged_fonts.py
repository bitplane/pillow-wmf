"""Fonts with damaged files: they are refused with the package's own errors, whatever their readers trip over."""

import struct
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont

from pillow_wmf import BitmapFontFace, FontCollection, FontFace, RasterContext
from pillow_wmf.binary import FormatError
from pillow_wmf.font_queries import answering
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.objects import FontRequest, UnicodeText
from pillow_wmf.system_fonts import SystemFontCollection
from pillow_wmf.winfnt import fon_resources, read_fonts

FONTS = Path(__file__).resolve().parents[1] / "fonts"
KERNING = (FONTS / "kerning.ttf").read_bytes()
VECTOR = (FONTS / "bidi-vector.fon").read_bytes()
SHEARED = (1, 0.25, 0.5, 1, 0, 0)


def tables(data):
    """Where the entry, and the data, of each table begin, and the length of its data."""
    (count,) = struct.unpack_from(">H", data, 4)
    entries = ((at, *struct.unpack_from(">4s4xII", data, at)) for at in range(12, 12 + 16 * count, 16))
    return {tag: (at, offset, length) for at, tag, offset, length in entries}


def shortened(data, tag, length):
    result = bytearray(data)
    struct.pack_into(">I", result, tables(data)[tag][0] + 12, length)
    return bytes(result)


def patched(data, tag, at, replacement):
    start = tables(data)[tag][1] + at
    return data[:start] + replacement + data[start + len(replacement) :]


def nameless(data):
    with TTFont(BytesIO(data)) as font:
        font["name"].names = []
        output = BytesIO()
        font.save(output)
    return output.getvalue()


def draw(fonts, family, transform=None, height=-20):
    context = RasterContext(100, 60, fonts=fonts, trace_calls=False)
    context.set_graphics_mode(2)
    if transform:
        context.set_world_transform(*transform)
    context.select_object(context.create_font(FontRequest(height=height, weight=400, quality=3, face_name=family)))
    context.ext_text_out(5, 30, UnicodeText("ABA"))
    return context.image


DAMAGED = {
    "nothing": b"",
    "no font": b"no font at all, but more bytes than a header has",
    "cut in the directory": KERNING[:40],
    "cut in the tables": KERNING[: len(KERNING) // 2],
    "short head": shortened(KERNING, b"head", 20),
    "short name": shortened(KERNING, b"name", 9),
    "short hmtx": shortened(KERNING, b"hmtx", 2),
    "no OS/2": KERNING.replace(b"OS/2", b"OS/3", 1),
    "no hhea": KERNING.replace(b"hhea", b"hhex", 1),
    "unordered loca": patched(KERNING, b"loca", 0, b"\xff\xff"),
    "wrong cmap": patched(KERNING, b"cmap", 2, b"\xff\xff"),
    "no family": nameless(KERNING),
}


@pytest.mark.parametrize("name", DAMAGED)
def test_damaged_outline_fonts_are_refused_with_one_error(name, tmp_path):
    with pytest.raises(FormatError):
        FontFace(DAMAGED[name])
    path = tmp_path / "damaged.ttf"
    path.write_bytes(DAMAGED[name])
    with pytest.raises(FormatError):
        FontFace.from_path(path)


def test_a_damaged_count_of_strikes_ends_with_the_table():
    data = (FONTS / "broken/strikes-drawn.ttf").read_bytes()
    assert FontFace(patched(data, b"EBLC", 4, b"\xff\xff\xff\xff")).strike_sizes == FontFace(data).strike_sizes


def test_a_file_that_cannot_be_read_is_no_damaged_font(tmp_path):
    with pytest.raises(FileNotFoundError):
        FontFace.from_path(tmp_path / "missing.ttf")


@pytest.mark.parametrize("damage", ["no resolution", "no em"])
def test_vector_fonts_without_a_size_are_refused(damage):
    (resource,), (font,) = fon_resources(VECTOR), read_fonts(VECTOR)
    at, value = {"no resolution": (72, 0), "no em": (76, font.pixel_height)}[damage]
    damaged = resource[:at] + struct.pack("<H", value) + resource[at + 2 :]
    with pytest.raises(FormatError):
        BitmapFontFace.from_bytes(VECTOR.replace(resource, damaged))


def test_instructions_that_ask_for_the_rasterizer_beside_a_short_maxp():
    """FreeType draws the glyphs of a TrueType font whose maxp has no limits for instructions."""
    data = next(
        path.read_bytes()
        for path in sorted(FONTS.glob("*.ttf"))
        if FontFace.from_path(path).hinted and answering(path.read_bytes(), stretched=False)
    )
    face = FontFace(patched(shortened(data, b"maxp", 6), b"maxp", 0, b"\0\0\x50\0"))
    assert face.answered(stretched=False) is None
    draw(FontCollection([face]), face.family)


@pytest.mark.parametrize("transform", [None, SHEARED])
def test_fonts_that_freetype_refuses_are_not_supported(transform):
    face = FontFace(KERNING)
    face.data = KERNING.replace(b"loca", b"locb", 1)
    with pytest.raises(UnsupportedOperation):
        draw(FontCollection([face]), face.family, transform)


def test_strikes_that_freetype_refuses_are_not_supported():
    face = FontFace(patched((FONTS / "broken/strikes-drawn.ttf").read_bytes(), b"EBLC", 0, bytes(4)))
    ((_, down),) = face.strike_sizes
    with pytest.raises(UnsupportedOperation):
        draw(FontCollection([face]), face.family, height=-down)


def collection(*fonts):
    """A font collection file of some fonts, whose tables it holds one after the other."""
    header = 12 + 4 * len(fonts)
    starts, body = [], b""
    for data in fonts:
        start = header + len(body)
        moved = bytearray(data)
        for at, offset, _ in tables(data).values():
            struct.pack_into(">I", moved, at + 8, start + offset)
        starts.append(start)
        body += bytes(moved)
    return struct.pack(f">4sII{len(fonts)}I", b"ttcf", 0x10000, len(fonts), *starts) + body


@pytest.mark.parametrize("damaged", ["short head", "no OS/2", "short name"])
def test_a_damaged_member_leaves_the_others_of_its_collection(damaged, tmp_path):
    other = (FONTS / "bidi.ttf").read_bytes()
    path = tmp_path / "fonts.ttc"
    path.write_bytes(collection(DAMAGED[damaged], other))
    fonts = SystemFontCollection(paths=[path])
    draw(fonts, FontFace(other).family)
    assert not fonts.substitutions
    draw(fonts, FontFace(KERNING).family)
    assert [record.requested for record in fonts.substitutions] == [FontFace(KERNING).family]


def test_a_damaged_member_that_only_drawing_finds_has_a_stand_in(tmp_path):
    """The choice of a face reads less of it than its text needs."""
    path = tmp_path / "fonts.ttc"
    path.write_bytes(collection(DAMAGED["short hmtx"], (FONTS / "bidi.ttf").read_bytes()))
    fonts = SystemFontCollection(paths=[path])
    draw(fonts, FontFace(KERNING).family)
    assert [record.requested for record in fonts.substitutions] == [FontFace(KERNING).family]
