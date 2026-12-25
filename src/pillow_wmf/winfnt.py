"""Windows font resources: ``.fnt`` fonts and the NE ``.fon`` modules holding them.

The FNT layout is the Windows 3.0 font file format. Versions 2.0 and 3.0
raster fonts decode to row-major glyph bitmaps. Vector fonts decode to
strokes: each glyph is a run of signed byte pairs, each a move from the
previous point (starting at the cell's top left, y down), drawn unless the
byte 0x80 precedes it; the character table holds each glyph's data offset
(from the glyph data) and, unless the font is fixed pitch, its width. Version
1.0 raster fonts and version 3.0 colour fonts parse their header but not
their glyphs: Windows does not load them, nor ``read_fonts``. It reads a version 3.0 raster
font's character table as six-byte entries whatever the flags say, so an
ABC-spaced font's longer entries yield glyphs of odd widths and bits.

A ``.fon`` file is a 16-bit NE module, or a PE module, whose ``RT_FONT``
resources are FNT fonts; a bare ``.fnt`` file is a single font. Windows
loads a PE module's fonts only if every one is a raster font, and no module
that mixes raster and vector fonts.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from struct import calcsize, iter_unpack, unpack_from

from .binary import FormatError
from .gdi import UnsupportedOperation

FNT_V1, FNT_V2, FNT_V3 = 0x100, 0x200, 0x300
TYPE_VECTOR = 0x0001
# The version 3.0 dfFlags of 16-colour, 256-colour and true-colour glyphs.
DFF_COLOUR = 0xE0
RT_FONT = 0x8008
PE_RT_FONT = 8
MAX_FONT_RESOURCES = 256

# dfVersion through dfReserved (118 bytes); version 1.0 ends before dfReserved.
HEADER = "<HI60sHHHHHHHBBBHBHHBHHBBBBHIIIIB"
HEADER_FIELDS = (
    "version",
    "size",
    "copyright",
    "type",
    "points",
    "vertical_resolution",
    "horizontal_resolution",
    "ascent",
    "internal_leading",
    "external_leading",
    "italic",
    "underline",
    "strikeout",
    "weight",
    "charset",
    "pixel_width",
    "pixel_height",
    "pitch_and_family",
    "average_width",
    "maximum_width",
    "first_char",
    "last_char",
    "default_char",
    "break_char",
    "width_bytes",
    "device_offset",
    "face_offset",
    "bits_pointer",
    "bits_offset",
    "reserved",
)
V1_TABLE, V2_TABLE, V3_TABLE = calcsize(HEADER) - 1, calcsize(HEADER), 148


@dataclass(frozen=True)
class BitmapGlyph:
    """One cell-high glyph: ``rows`` holds ``height`` MSB-first rows of ``stride`` bytes."""

    width: int
    height: int
    rows: bytes

    @property
    def stride(self) -> int:
        return (self.width + 7) // 8

    def pixel(self, x: int, y: int) -> bool:
        return bool(self.rows[y * self.stride + x // 8] & (0x80 >> (x % 8)))


@dataclass(frozen=True)
class VectorGlyph:
    """A vector glyph: its advance and polylines of cell points (x right, y down from the top)."""

    width: int
    strokes: tuple[tuple[tuple[int, int], ...], ...]


PEN_UP = -128


def decode_strokes(data: bytes) -> tuple[tuple[tuple[int, int], ...], ...]:
    """Polylines from relative moves; a pen-up byte makes the next move start a new polyline."""
    x = y = 0
    strokes, current, pen_up = [], [(0, 0)], False
    values = [value - 256 if value > 127 else value for value in data]
    index = 0
    while index < len(values):
        if values[index] == PEN_UP:
            pen_up = True
            index += 1
            continue
        if index + 1 >= len(values):
            raise FormatError("Truncated vector glyph")
        x, y = x + values[index], y + values[index + 1]
        index += 2
        if pen_up:
            if len(current) > 1:
                strokes.append(tuple(current))
            current, pen_up = [(x, y)], False
        else:
            current.append((x, y))
    if len(current) > 1:
        strokes.append(tuple(current))
    return tuple(strokes)


@dataclass(frozen=True)
class FntFont:
    """One font resource. Byte codes ``first_char``..``last_char`` index ``glyphs``.

    ``default_char`` and ``break_char`` are relative to ``first_char``, as stored.
    """

    version: int
    type: int
    points: int
    vertical_resolution: int
    horizontal_resolution: int
    ascent: int
    internal_leading: int
    external_leading: int
    italic: bool
    underline: bool
    strikeout: bool
    weight: int
    charset: int
    pixel_width: int
    pixel_height: int
    pitch_and_family: int
    average_width: int
    maximum_width: int
    first_char: int
    last_char: int
    default_char: int
    break_char: int
    face: bytes
    device: bytes
    copyright: bytes
    flags: int = 0
    glyphs: tuple[BitmapGlyph, ...] | tuple[VectorGlyph, ...] | None = None

    @property
    def vector(self) -> bool:
        return bool(self.type & TYPE_VECTOR)

    @property
    def codes(self) -> range:
        return range(self.first_char, self.last_char + 1)

    @property
    def default_code(self) -> int:
        """The byte code of the default character, as Windows finds it for a raster font.

        Windows adds ``default_char`` to ``first_char`` in a byte. Where that
        passes the last character, it reads the stored value as a code
        itself; any code still outside the font draws the first character.
        """
        code = self.first_char + self.default_char & 0xFF
        if code > self.last_char:
            code = self.default_char
        return code if self.first_char <= code <= self.last_char else self.first_char

    def glyph(self, code: int) -> BitmapGlyph | VectorGlyph:
        """The glyph for a byte code; codes outside the font draw the default character."""
        if self.glyphs is None:
            raise UnsupportedOperation(self._undecoded_reason())
        if not self.first_char <= code <= self.last_char:
            code = self.default_code
        return self.glyphs[code - self.first_char]

    def _undecoded_reason(self) -> str:
        if self.vector:
            return "Vector font glyphs"
        if self.version == FNT_V1:
            return "Version 1.0 raster font glyphs"
        return f"Version 3.0 font flags 0x{self.flags:08X}"


def _string(data: bytes, offset: int) -> bytes:
    if not offset:
        return b""
    if offset >= len(data):
        raise FormatError("Font string outside the resource")
    end = data.find(b"\0", offset)
    return data[offset:] if end < 0 else data[offset:end]


def read_fnt(data: bytes) -> FntFont:
    """Parse one FNT resource; raster glyphs of versions 2.0 and 3.0 are decoded."""
    data = bytes(data)
    if len(data) < 2:
        raise FormatError("Truncated font header")
    (version,) = unpack_from("<H", data)
    if version not in (FNT_V1, FNT_V2, FNT_V3):
        raise FormatError(f"Unknown font version 0x{version:04X}")
    if len(data) < (V1_TABLE if version == FNT_V1 else V3_TABLE if version == FNT_V3 else V2_TABLE):
        raise FormatError("Truncated font header")
    padded = data if len(data) >= V2_TABLE else data + b"\0"
    header = dict(zip(HEADER_FIELDS, unpack_from(HEADER, padded), strict=True))
    if 0 < header["size"] < len(data):
        data = data[: header["size"]]  # A module pads each resource to its alignment.
    height = header["pixel_height"]
    first, last = header["first_char"], header["last_char"]
    if height <= 0 or last < first:
        raise FormatError("Invalid font cell or character range")
    if header["type"] & TYPE_VECTOR and not (header["horizontal_resolution"] and height != header["internal_leading"]):
        raise FormatError("Vector font without a resolution or an em")
    flags = unpack_from("<I", data, V2_TABLE)[0] if version == FNT_V3 else 0
    font = FntFont(
        version=version,
        type=header["type"],
        points=header["points"],
        vertical_resolution=header["vertical_resolution"],
        horizontal_resolution=header["horizontal_resolution"],
        ascent=header["ascent"],
        internal_leading=header["internal_leading"],
        external_leading=header["external_leading"],
        italic=bool(header["italic"]),
        underline=bool(header["underline"]),
        strikeout=bool(header["strikeout"]),
        weight=header["weight"],
        charset=header["charset"],
        pixel_width=header["pixel_width"],
        pixel_height=height,
        pitch_and_family=header["pitch_and_family"],
        average_width=header["average_width"],
        maximum_width=header["maximum_width"],
        first_char=first,
        last_char=last,
        default_char=header["default_char"],
        break_char=header["break_char"],
        face=_string(data, header["face_offset"]),
        device=_string(data, header["device_offset"]),
        copyright=header["copyright"].split(b"\0", 1)[0],
        flags=flags,
    )
    if font.vector:
        return replace(font, glyphs=_vector_glyphs(data, header, version))
    if version == FNT_V1 or flags & DFF_COLOUR:
        return font
    entry, table = ("<HI", V3_TABLE) if version == FNT_V3 else ("<HH", V2_TABLE)
    count = last - first + 1
    size = calcsize(entry)
    if table + count * size > len(data):
        raise FormatError("Truncated character table")
    glyphs = []
    for width, offset in iter_unpack(entry, data[table : table + count * size]):
        if offset > len(data):
            raise FormatError("Glyph bits outside the resource")
        columns = (width + 7) // 8
        if offset + columns * height > len(data):
            width = columns = 0  # Windows draws such a glyph empty.
        # Glyph bits are column-major strips eight pixels wide.
        rows = data[offset : offset + columns * height]
        if columns > 1:
            strips, rows = rows, bytearray(columns * height)
            for column in range(columns):
                rows[column::columns] = strips[column * height : (column + 1) * height]
        glyphs.append(BitmapGlyph(width, height, bytes(rows)))
    return replace(font, glyphs=tuple(glyphs))


def _vector_glyphs(data, header, version):
    first, last = header["first_char"], header["last_char"]
    fixed = header["pixel_width"]
    table = V1_TABLE if version == FNT_V1 else V3_TABLE if version == FNT_V3 else V2_TABLE
    # One entry past the last character ends its data.
    entry = "<H" if fixed else "<HH"
    size = calcsize(entry)
    count = last - first + 2
    if table + count * size > len(data):
        raise FormatError("Truncated character table")
    entries = [unpack_from(entry, data, table + index * size) for index in range(count)]
    base = header["bits_offset"]
    glyphs = []
    for (offset, *width), (end, *_) in zip(entries, entries[1:], strict=False):
        if not offset <= end or base + end > len(data):
            raise FormatError("Vector glyph outside the resource")
        glyphs.append(VectorGlyph(width[0] if width else fixed, decode_strokes(data[base + offset : base + end])))
    return tuple(glyphs)


def fon_resources(data: bytes) -> tuple[bytes, ...]:
    """The raw RT_FONT resources of a font module, in resource-table order."""
    data = bytes(data)
    if len(data) < 0x40 or data[:2] != b"MZ":
        raise FormatError("Not an MZ module")
    (ne,) = unpack_from("<I", data, 0x3C)
    signature = data[ne : ne + 2]
    if signature == b"PE":
        return _pe_resources(data, ne)
    if signature != b"NE" or ne + 0x40 > len(data):
        raise FormatError("Not an NE module")
    resources = ne + unpack_from("<H", data, ne + 0x24)[0]
    if resources + 2 > len(data):
        raise FormatError("Resource table outside the module")
    (shift,) = unpack_from("<H", data, resources)
    if shift > 15:
        raise FormatError("Invalid resource alignment")
    position = resources + 2
    fonts = []
    while True:
        if position + 2 > len(data):
            raise FormatError("Unterminated resource table")
        (kind,) = unpack_from("<H", data, position)
        if not kind:
            break
        if position + 8 > len(data):
            raise FormatError("Truncated resource type")
        (count,) = unpack_from("<H", data, position + 2)
        position += 8
        if position + count * 12 > len(data):
            raise FormatError("Truncated resource entries")
        for index in range(count):
            offset, length = unpack_from("<HH", data, position + index * 12)
            if kind != RT_FONT:
                continue
            if len(fonts) >= MAX_FONT_RESOURCES:
                raise FormatError("Too many font resources")
            start, end = offset << shift, (offset + length) << shift
            if not start or start >= len(data):
                raise FormatError("Font resource outside the module")
            fonts.append(data[start : min(end, len(data))])
        position += count * 12
    if not fonts:
        raise FormatError("Module has no font resources")
    return tuple(fonts)


def _pe_resources(data, pe):
    """The RT_FONT resources of a PE module by ascending identifier, the first language of each."""

    def fields(layout, offset):
        if offset < 0 or offset + calcsize(layout) > len(data):
            raise FormatError("PE header or resource outside the module")
        return unpack_from(layout, data, offset)

    sections, optional = fields("<H", pe + 6)[0], fields("<H", pe + 20)[0]
    header = pe + 24
    (magic,) = fields("<H", header)
    if magic not in (0x10B, 0x20B):
        raise FormatError("Invalid PE optional header")
    (root,) = fields("<I", header + (112 if magic == 0x20B else 96) + 2 * 8)

    def offset(address):
        for index in range(sections):
            size, start, raw, pointer = fields("<IIII", header + optional + index * 40 + 8)
            if start <= address < start + max(size, raw):
                return pointer + address - start
        raise FormatError("PE resource outside every section")

    base = offset(root)

    def entries(directory):
        named, numbered = fields("<HH", base + directory + 12)
        for index in range(named + numbered):
            yield fields("<II", base + directory + 16 + index * 8)

    def child(directory, wanted=None):
        for identifier, target in entries(directory):
            if wanted is None or identifier == wanted:
                return target
        raise FormatError("Module has no font resources")

    fonts = []
    for identifier, names in entries(child(0, PE_RT_FONT) & 0x7FFFFFFF):
        if identifier & 0x80000000:
            continue  # Windows looks fonts up by number.
        if len(fonts) >= MAX_FONT_RESOURCES:
            raise FormatError("Too many font resources")
        address, size = fields("<II", base + child(names & 0x7FFFFFFF))
        start = offset(address)
        if start + size > len(data):
            raise FormatError("Font resource outside the module")
        fonts.append(data[start : start + size])
    if not fonts:
        raise FormatError("Module has no font resources")
    return tuple(fonts)


def read_fon(data: bytes) -> tuple[FntFont, ...]:
    """Every font resource of a font module that Windows loads, in resource-table order.

    Windows loads no font from a module mixing raster and vector fonts, nor
    from a PE module of vector fonts.
    """
    fonts = tuple(read_fnt(font) for font in fon_resources(data))
    vectors = {font.vector for font in fonts}
    if len(vectors) > 1 or vectors == {True} and data[unpack_from("<I", data, 0x3C)[0] :][:2] == b"PE":
        return ()
    return fonts


def read_fonts(data: bytes) -> tuple[FntFont, ...]:
    """The fonts Windows loads from a ``.fon`` module or a bare ``.fnt`` file.

    It loads no version 1.0 raster font, no version 3.0 colour font and no
    vector font whose default character is past its last.
    """
    fonts = read_fon(data) if bytes(data[:2]) == b"MZ" else (read_fnt(data),)
    return tuple(
        font
        for font in fonts
        if font.glyphs is not None and not (font.vector and font.first_char + font.default_char > font.last_char)
    )
