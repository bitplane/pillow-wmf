"""Variable-length vector, comment, palette, font, clipping and EOF records."""

import struct
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Self

from ..binary import FormatError, Reader, pack
from ..points import PointArray, pack_points
from .constants import CommentIdentifier, RecordType
from .objects import LogFont, pack_palette_entries, read_palette_entries
from .records import ENVELOPE_SIZE, Record, register

Point = tuple[int, int]
Rect = tuple[int, int, int, int]


def read_points(reader: Reader, count: int, point_format: str) -> PointArray:
    size = struct.calcsize(point_format)
    if count > reader.remaining // size:
        raise FormatError("Invalid point count")
    return PointArray.from_bytes(reader.take(size * count), point_format[0])


def alignment_padding(size: int, padding: bytes | None) -> bytes:
    expected = -size % 4
    result = bytes(expected) if padding is None else padding
    if len(result) != expected:
        raise ValueError("Padding must align the record to a DWORD")
    return result


def default_padding(padding: bytes) -> bytes | None:
    """None for the zero padding a writer would produce, else the exact bytes."""
    return None if not any(padding) else padding


@dataclass(frozen=True)
class PointsRecord(Record):
    """Bounds, a point count and points: MS-EMF 2.3.5 poly records."""

    bounds: Rect
    points: tuple[Point, ...]
    point_format: ClassVar[str] = "ii"

    def payload(self) -> bytes:
        return pack("4iI", *self.bounds, len(self.points)) + pack_points(self.points, self.point_format)

    @classmethod
    def read(cls, reader: Reader) -> Self:
        *bounds, count = reader.unpack("4iI")
        points = read_points(reader, count, cls.point_format)
        return cls(tuple(bounds), points, trailing=reader.rest())


@dataclass(frozen=True)
class PolyPointsRecord(Record):
    """Bounds, per-figure counts and concatenated points."""

    bounds: Rect
    figures: tuple[tuple[Point, ...], ...]
    point_format: ClassVar[str] = "ii"

    def payload(self) -> bytes:
        counts = tuple(len(figure) for figure in self.figures)
        return (
            pack("4iII", *self.bounds, len(counts), sum(counts))
            + pack(f"{len(counts)}I", *counts)
            + b"".join(pack_points(figure, self.point_format) for figure in self.figures)
        )

    @classmethod
    def read(cls, reader: Reader) -> Self:
        *bounds, count, total = reader.unpack("4iII")
        if count > reader.remaining // 4:
            raise FormatError("Invalid figure count")
        counts = reader.unpack(f"{count}I")
        # The figures may leave some of the record's points unused.
        if sum(counts) > total:
            raise FormatError("Figures use more points than the total")
        if total > reader.remaining // struct.calcsize(cls.point_format):
            raise FormatError("Invalid point count")
        figures = tuple(read_points(reader, size, cls.point_format) for size in counts)
        return cls(tuple(bounds), figures, trailing=reader.rest())


@dataclass(frozen=True)
class PolyDrawRecord(Record):
    """Bounds, points and one PT_* type byte per point, padded to a DWORD."""

    bounds: Rect
    points: tuple[Point, ...]
    types: bytes
    padding: bytes | None = None
    point_format: ClassVar[str] = "ii"

    def payload(self) -> bytes:
        if len(self.types) != len(self.points):
            raise ValueError("PolyDraw needs one type byte per point")
        return (
            pack("4iI", *self.bounds, len(self.points))
            + pack_points(self.points, self.point_format)
            + self.types
            + alignment_padding(len(self.points) * struct.calcsize(self.point_format) + len(self.types), self.padding)
        )

    @classmethod
    def read(cls, reader: Reader) -> Self:
        *bounds, count = reader.unpack("4iI")
        size = struct.calcsize(cls.point_format)
        if count > reader.remaining // (size + 1):
            raise FormatError("Invalid point count")
        points = read_points(reader, count, cls.point_format)
        types = reader.take(count)
        padding = default_padding(reader.take(min(-count * (size + 1) % 4, reader.remaining)))
        return cls(tuple(bounds), points, types, padding, trailing=reader.rest())


def _poly(name, kind, base, point_format):
    cls = type(name, (base,), {"kind": kind, "point_format": point_format, "__module__": __name__})
    return register(dataclass(frozen=True)(cls))


PolyBezier = _poly("PolyBezier", RecordType.POLYBEZIER, PointsRecord, "ii")
Polygon = _poly("Polygon", RecordType.POLYGON, PointsRecord, "ii")
Polyline = _poly("Polyline", RecordType.POLYLINE, PointsRecord, "ii")
PolyBezierTo = _poly("PolyBezierTo", RecordType.POLYBEZIERTO, PointsRecord, "ii")
PolylineTo = _poly("PolylineTo", RecordType.POLYLINETO, PointsRecord, "ii")
PolyPolyline = _poly("PolyPolyline", RecordType.POLYPOLYLINE, PolyPointsRecord, "ii")
PolyPolygon = _poly("PolyPolygon", RecordType.POLYPOLYGON, PolyPointsRecord, "ii")
PolyDraw = _poly("PolyDraw", RecordType.POLYDRAW, PolyDrawRecord, "ii")
PolyBezier16 = _poly("PolyBezier16", RecordType.POLYBEZIER16, PointsRecord, "hh")
Polygon16 = _poly("Polygon16", RecordType.POLYGON16, PointsRecord, "hh")
Polyline16 = _poly("Polyline16", RecordType.POLYLINE16, PointsRecord, "hh")
PolyBezierTo16 = _poly("PolyBezierTo16", RecordType.POLYBEZIERTO16, PointsRecord, "hh")
PolylineTo16 = _poly("PolylineTo16", RecordType.POLYLINETO16, PointsRecord, "hh")
PolyPolyline16 = _poly("PolyPolyline16", RecordType.POLYPOLYLINE16, PolyPointsRecord, "hh")
PolyPolygon16 = _poly("PolyPolygon16", RecordType.POLYPOLYGON16, PolyPointsRecord, "hh")
PolyDraw16 = _poly("PolyDraw16", RecordType.POLYDRAW16, PolyDrawRecord, "hh")


# As type checkers see what is made above. ``test_public_types`` compares the two.
if TYPE_CHECKING:

    @dataclass(frozen=True)
    class PolyBezier(PointsRecord): ...

    @dataclass(frozen=True)
    class Polygon(PointsRecord): ...

    @dataclass(frozen=True)
    class Polyline(PointsRecord): ...

    @dataclass(frozen=True)
    class PolyBezierTo(PointsRecord): ...

    @dataclass(frozen=True)
    class PolylineTo(PointsRecord): ...

    @dataclass(frozen=True)
    class PolyPolyline(PolyPointsRecord): ...

    @dataclass(frozen=True)
    class PolyPolygon(PolyPointsRecord): ...

    @dataclass(frozen=True)
    class PolyDraw(PolyDrawRecord): ...

    @dataclass(frozen=True)
    class PolyBezier16(PointsRecord): ...

    @dataclass(frozen=True)
    class Polygon16(PointsRecord): ...

    @dataclass(frozen=True)
    class Polyline16(PointsRecord): ...

    @dataclass(frozen=True)
    class PolyBezierTo16(PointsRecord): ...

    @dataclass(frozen=True)
    class PolylineTo16(PointsRecord): ...

    @dataclass(frozen=True)
    class PolyPolyline16(PolyPointsRecord): ...

    @dataclass(frozen=True)
    class PolyPolygon16(PolyPointsRecord): ...

    @dataclass(frozen=True)
    class PolyDraw16(PolyDrawRecord): ...


@register
@dataclass(frozen=True)
class Comment(Record):
    """EMR_COMMENT. The payload stays opaque; ``emfplus.Payload`` decodes EMF+ records in it."""

    kind: ClassVar[RecordType] = RecordType.COMMENT
    data: bytes
    padding: bytes | None = None

    @property
    def identifier(self) -> int | None:
        return struct.unpack_from("<I", self.data)[0] if len(self.data) >= 4 else None

    @property
    def emf_plus(self) -> bool:
        return self.identifier == CommentIdentifier.EMFPLUS

    def payload(self) -> bytes:
        return pack("I", len(self.data)) + self.data + alignment_padding(len(self.data), self.padding)

    @classmethod
    def read(cls, reader: Reader) -> Self:
        size = reader.unpack("I")[0]
        data = reader.take(size)
        padding = default_padding(reader.take(min(-size % 4, reader.remaining)))
        return cls(data, padding, trailing=reader.rest())


@register
@dataclass(frozen=True)
class ExtSelectClipRgn(Record):
    """Region mode and RegionData bytes (MS-EMF 2.2.24), kept undecoded."""

    kind: ClassVar[RecordType] = RecordType.EXTSELECTCLIPRGN
    mode: int
    region: bytes = b""

    def payload(self) -> bytes:
        return pack("II", len(self.region), self.mode) + self.region

    @classmethod
    def read(cls, reader: Reader) -> Self:
        size, mode = reader.unpack("II")
        return cls(mode, reader.take(size), trailing=reader.rest())


@register
@dataclass(frozen=True)
class CreatePalette(Record):
    kind: ClassVar[RecordType] = RecordType.CREATEPALETTE
    object_index: int
    entries: tuple[tuple[int, int, int, int], ...] = ()
    version: int = 0x0300

    def payload(self) -> bytes:
        return pack("IHH", self.object_index, self.version, len(self.entries)) + pack_palette_entries(self.entries)

    @classmethod
    def read(cls, reader: Reader) -> Self:
        object_index, version, count = reader.unpack("IHH")
        return cls(object_index, read_palette_entries(reader, count), version, trailing=reader.rest())


@register
@dataclass(frozen=True)
class SetPaletteEntries(Record):
    kind: ClassVar[RecordType] = RecordType.SETPALETTEENTRIES
    object_index: int
    start: int
    entries: tuple[tuple[int, int, int, int], ...] = ()

    def payload(self) -> bytes:
        return pack("III", self.object_index, self.start, len(self.entries)) + pack_palette_entries(self.entries)

    @classmethod
    def read(cls, reader: Reader) -> Self:
        object_index, start, count = reader.unpack("III")
        return cls(object_index, start, read_palette_entries(reader, count), trailing=reader.rest())


@register
@dataclass(frozen=True)
class ExtCreateFontIndirectW(Record):
    """A LogFont followed by any LogFontEx, Panose or design-vector extension.

    The extension is kept as bytes: its layout depends on the record size and
    on a signature that only design-vector fonts carry (MS-EMF 2.3.7.8).
    """

    kind: ClassVar[RecordType] = RecordType.EXTCREATEFONTINDIRECTW
    object_index: int
    font: LogFont
    extension: bytes = b""

    def payload(self) -> bytes:
        return pack("I", self.object_index) + self.font.to_bytes() + self.extension

    @classmethod
    def read(cls, reader: Reader) -> Self:
        object_index = reader.unpack("I")[0]
        font = LogFont.read(reader)
        return cls(object_index, font, reader.rest())


EOF_PALETTE_OFFSET = 16


@register
@dataclass(frozen=True)
class Eof(Record):
    """EMR_EOF: an optional final palette and a copy of the record size.

    ``size_last`` of None means the actual record size; canonical output
    always writes the actual size.
    """

    kind: ClassVar[RecordType] = RecordType.EOF
    entries: tuple[tuple[int, int, int, int], ...] = ()
    palette_offset: int = EOF_PALETTE_OFFSET
    size_last: int | None = None

    def payload(self) -> bytes:
        return pack("II", len(self.entries), self.palette_offset) + pack_palette_entries(self.entries)

    def body(self, canonical: bool = False) -> bytes:
        body = self.payload() + self.trailing
        size_last = ENVELOPE_SIZE + len(body) + 4
        if not canonical and self.size_last is not None:
            size_last = self.size_last
        return body + pack("I", size_last)

    @classmethod
    def read(cls, reader: Reader) -> Self:
        count, offset = reader.unpack("II")
        rest = reader.rest()
        if len(rest) < 4:
            raise FormatError("Missing final size field")
        middle, size_last = rest[:-4], struct.unpack("<I", rest[-4:])[0]
        start = offset - EOF_PALETTE_OFFSET
        if count and (start < 0 or count > (len(middle) - start) // 4):
            raise FormatError("Palette entries exceed record")
        entries = read_palette_entries(Reader(middle[start : start + 4 * count]), count) if count else ()
        if size_last == ENVELOPE_SIZE + 8 + len(middle) + 4:
            size_last = None
        # Entries away from their usual offset decode here, but the record
        # does not re-encode identically and therefore stays opaque.
        return cls(entries, offset, size_last, trailing=middle[4 * count :])


@dataclass(frozen=True)
class RegionRecord(Record):
    """Bounds, optional fixed fields, then RegionData bytes (MS-EMF 2.2.24)."""

    region_layout: ClassVar[str] = ""
    region_fields: ClassVar[tuple[str, ...]] = ()

    def payload(self) -> bytes:
        values = (getattr(self, name) for name in self.region_fields)
        prefix = pack("4iI", *self.bounds, len(self.region))
        return prefix + pack(self.region_layout, *values) + self.region

    @classmethod
    def read(cls, reader: Reader) -> Self:
        *bounds, size = reader.unpack("4iI")
        values = dict(zip(cls.region_fields, reader.unpack(cls.region_layout), strict=True))
        return cls(bounds=tuple(bounds), region=reader.take(size), **values, trailing=reader.rest())


@register
@dataclass(frozen=True, kw_only=True)
class FillRgn(RegionRecord):
    kind: ClassVar[RecordType] = RecordType.FILLRGN
    region_layout: ClassVar[str] = "I"
    region_fields: ClassVar[tuple[str, ...]] = ("brush",)
    bounds: Rect
    brush: int
    region: bytes


@register
@dataclass(frozen=True, kw_only=True)
class FrameRgn(RegionRecord):
    kind: ClassVar[RecordType] = RecordType.FRAMERGN
    region_layout: ClassVar[str] = "Iii"
    region_fields: ClassVar[tuple[str, ...]] = ("brush", "width", "height")
    bounds: Rect
    brush: int
    width: int
    height: int
    region: bytes


@register
@dataclass(frozen=True, kw_only=True)
class InvertRgn(RegionRecord):
    kind: ClassVar[RecordType] = RecordType.INVERTRGN
    bounds: Rect
    region: bytes


@register
@dataclass(frozen=True, kw_only=True)
class PaintRgn(RegionRecord):
    kind: ClassVar[RecordType] = RecordType.PAINTRGN
    bounds: Rect
    region: bytes


GRADIENT_FILL_RECT_H, GRADIENT_FILL_RECT_V, GRADIENT_FILL_TRIANGLE = 0, 1, 2


@register
@dataclass(frozen=True)
class GradientFill(Record):
    """TriVertex objects (x, y, red, green, blue, alpha) and rectangle or triangle indexes.

    Native recording reserves twelve bytes per mesh in every mode: rectangle
    index pairs are packed, followed by four unused bytes per rectangle.
    Native playback rejects a rectangle record without that space.
    """

    kind: ClassVar[RecordType] = RecordType.GRADIENTFILL
    bounds: Rect
    mode: int
    vertices: tuple[tuple[int, int, int, int, int, int], ...]
    shapes: tuple[tuple[int, ...], ...]
    padding: bytes | None = None

    @property
    def shape_layout(self) -> str:
        return "3I" if self.mode == GRADIENT_FILL_TRIANGLE else "2I"

    @property
    def reserved(self) -> int:
        """Unused bytes after rectangle indexes; explicit ``padding`` may differ, as read."""
        return 0 if self.mode == GRADIENT_FILL_TRIANGLE else 4 * len(self.shapes)

    def payload(self) -> bytes:
        padding = bytes(self.reserved) if self.padding is None else self.padding
        return (
            pack("4iIII", *self.bounds, len(self.vertices), len(self.shapes), self.mode)
            + b"".join(pack("2i4H", *vertex) for vertex in self.vertices)
            + b"".join(pack(self.shape_layout, *shape) for shape in self.shapes)
            + padding
        )

    @classmethod
    def read(cls, reader: Reader) -> Self:
        *bounds, vertex_count, shape_count, mode = reader.unpack("4iIII")
        if vertex_count > reader.remaining // 16:
            raise FormatError("Invalid vertex count")
        vertices = tuple(reader.unpack("2i4H") for _ in range(vertex_count))
        size = 12 if mode == GRADIENT_FILL_TRIANGLE else 8
        if shape_count > reader.remaining // size:
            raise FormatError("Invalid gradient shape count")
        shapes = tuple(reader.unpack("3I" if size == 12 else "2I") for _ in range(shape_count))
        # Keep a short reservation as read, so playback can refuse it as native does.
        reserved = 0 if size == 12 else 4 * shape_count
        padding = reader.take(min(reserved, reader.remaining))
        padding = None if len(padding) == reserved and not any(padding) else padding
        return cls(tuple(bounds), mode, vertices, shapes, padding, trailing=reader.rest())
