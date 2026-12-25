"""Drawing records with rectangles, points or text. MS-EMFPLUS 2.3.4.

Rectangles are (x, y, width, height). ``brush`` is an object table index, or
an ARGB colour where ``color_brush`` is set.
"""

from dataclasses import KW_ONLY, dataclass
from typing import TYPE_CHECKING, ClassVar, Self

from ..binary import Reader, pack
from ..budget import hold_memory
from ..limits import PLUS_RECTANGLE_BYTES
from .constants import RecordType
from .encodings import (
    PointEncoding,
    Points,
    check_count,
    pack_padding,
    pack_text,
    read_padding,
    read_text,
)
from .records import (
    BIT13,
    COLOR_BRUSH,
    COMPRESSED,
    OBJECT_ID,
    Bits,
    FixedRecord,
    Record,
    define,
    read_fields,
    register,
)

Rect = tuple[float, float, float, float]


class RectRecord(FixedRecord):
    """Fixed fields, then one rectangle of floats or, when ``compressed``, of 16-bit integers."""

    flag_fields: ClassVar[dict[str, Bits]] = {"compressed": COMPRESSED}
    variable_fields = (("rect", Rect),)

    def payload(self) -> bytes:
        return super().payload() + pack("4h" if self.compressed else "4f", *self.rect)

    @classmethod
    def read(cls, flags: int, reader: Reader) -> Self:
        values = read_fields(reader, cls.fields)
        bits = cls.split_flags(flags)
        rect = reader.unpack("4h" if bits["compressed"] else "4f")
        return cls(**values, rect=rect, **bits, trailing=reader.rest())


class RectsRecord(FixedRecord):
    """Fixed fields, a count and that many rectangles, stored as in ``RectRecord``."""

    flag_fields: ClassVar[dict[str, Bits]] = {"compressed": COMPRESSED}
    variable_fields = (("rects", tuple[Rect, ...]),)

    def payload(self) -> bytes:
        layout = "4h" if self.compressed else "4f"
        rects = b"".join(pack(layout, *rect) for rect in self.rects)
        return super().payload() + pack("I", len(self.rects)) + rects

    @classmethod
    def read(cls, flags: int, reader: Reader) -> Self:
        values = read_fields(reader, cls.fields)
        bits = cls.split_flags(flags)
        layout, size = ("4h", 8) if bits["compressed"] else ("4f", 16)
        count = check_count(reader.unpack("I")[0], reader, size, "rectangle")
        hold_memory(PLUS_RECTANGLE_BYTES * count)
        rects = tuple(reader.unpack(layout) for _ in range(count))
        return cls(**values, rects=rects, **bits, trailing=reader.rest())


@dataclass(frozen=True, kw_only=True)
class PointsRecord(FixedRecord):
    """Fixed fields, a count and encoded points, with ``padding`` after relative ones.

    GDI+ accepts every encoding in every such record, including relative
    points in DrawCurve, which the specification does not mention.
    """

    padding: bytes | None = None
    variable_fields = (("points", Points),)

    def encoding_flags(self) -> tuple[int, int]:
        return int(self.points.encoding.value), self.points.encoding.mask

    def payload(self) -> bytes:
        points = self.points
        prefix = super().payload() + pack("I", points.count)
        return prefix + points.data + pack_padding(len(points.data), self.padding)

    @classmethod
    def read(cls, flags: int, reader: Reader) -> Self:
        values = read_fields(reader, cls.fields)
        count = reader.unpack("I")[0]
        points = Points.read(reader, count, flags)
        padding = read_padding(reader, len(points.data))
        bits = cls.split_flags(flags, points.encoding.mask)
        return cls(**values, points=points, padding=padding, **bits, trailing=reader.rest())


R = RecordType
PEN = {"pen": OBJECT_ID}
BRUSH = {"color_brush": COLOR_BRUSH}
IMAGE = {"image": OBJECT_ID}
SOURCE = "attributes:I unit:i source:4f"

# (class name, record type, data fields before the shape, flag fields, shape)
TABLE = (
    ("FillRects", R.FILLRECTS, "brush:I", BRUSH, RectsRecord),
    ("DrawRects", R.DRAWRECTS, "", PEN, RectsRecord),
    ("FillPolygon", R.FILLPOLYGON, "brush:I", BRUSH | {"winding": BIT13}, PointsRecord),
    ("DrawLines", R.DRAWLINES, "", PEN | {"closed": BIT13}, PointsRecord),
    ("FillEllipse", R.FILLELLIPSE, "brush:I", BRUSH, RectRecord),
    ("DrawEllipse", R.DRAWELLIPSE, "", PEN, RectRecord),
    ("FillPie", R.FILLPIE, "brush:I start:f sweep:f", BRUSH, RectRecord),
    ("DrawPie", R.DRAWPIE, "start:f sweep:f", PEN, RectRecord),
    ("DrawArc", R.DRAWARC, "start:f sweep:f", PEN, RectRecord),
    ("FillClosedCurve", R.FILLCLOSEDCURVE, "brush:I tension:f", BRUSH | {"winding": BIT13}, PointsRecord),
    ("DrawClosedCurve", R.DRAWCLOSEDCURVE, "tension:f", PEN, PointsRecord),
    ("DrawCurve", R.DRAWCURVE, "tension:f offset:i segments:i", PEN, PointsRecord),
    ("DrawBeziers", R.DRAWBEZIERS, "", PEN, PointsRecord),
    ("DrawImage", R.DRAWIMAGE, SOURCE, IMAGE, RectRecord),
    ("DrawImagePoints", R.DRAWIMAGEPOINTS, SOURCE, IMAGE | {"effect": BIT13}, PointsRecord),
)

for _row in TABLE:
    globals()[_row[0]] = define(__name__, *_row)


# As type checkers see what is made above. ``test_public_types`` compares the two.
if TYPE_CHECKING:

    @dataclass(frozen=True)
    class FillRects(RectsRecord):
        brush: int
        rects: tuple[tuple[float, float, float, float], ...]
        _: KW_ONLY
        compressed: bool = False
        color_brush: bool = False

    @dataclass(frozen=True)
    class DrawRects(RectsRecord):
        rects: tuple[tuple[float, float, float, float], ...]
        _: KW_ONLY
        compressed: bool = False
        pen: int

    @dataclass(frozen=True)
    class FillPolygon(PointsRecord):
        brush: int
        points: Points
        _: KW_ONLY
        color_brush: bool = False
        winding: bool = False

    @dataclass(frozen=True)
    class DrawLines(PointsRecord):
        points: Points
        _: KW_ONLY
        pen: int
        closed: bool = False

    @dataclass(frozen=True)
    class FillEllipse(RectRecord):
        brush: int
        rect: tuple[float, float, float, float]
        _: KW_ONLY
        compressed: bool = False
        color_brush: bool = False

    @dataclass(frozen=True)
    class DrawEllipse(RectRecord):
        rect: tuple[float, float, float, float]
        _: KW_ONLY
        compressed: bool = False
        pen: int

    @dataclass(frozen=True)
    class FillPie(RectRecord):
        brush: int
        start: float
        sweep: float
        rect: tuple[float, float, float, float]
        _: KW_ONLY
        compressed: bool = False
        color_brush: bool = False

    @dataclass(frozen=True)
    class DrawPie(RectRecord):
        start: float
        sweep: float
        rect: tuple[float, float, float, float]
        _: KW_ONLY
        compressed: bool = False
        pen: int

    @dataclass(frozen=True)
    class DrawArc(RectRecord):
        start: float
        sweep: float
        rect: tuple[float, float, float, float]
        _: KW_ONLY
        compressed: bool = False
        pen: int

    @dataclass(frozen=True)
    class FillClosedCurve(PointsRecord):
        brush: int
        tension: float
        points: Points
        _: KW_ONLY
        color_brush: bool = False
        winding: bool = False

    @dataclass(frozen=True)
    class DrawClosedCurve(PointsRecord):
        tension: float
        points: Points
        _: KW_ONLY
        pen: int

    @dataclass(frozen=True)
    class DrawCurve(PointsRecord):
        tension: float
        offset: int
        segments: int
        points: Points
        _: KW_ONLY
        pen: int

    @dataclass(frozen=True)
    class DrawBeziers(PointsRecord):
        points: Points
        _: KW_ONLY
        pen: int

    @dataclass(frozen=True)
    class DrawImage(RectRecord):
        attributes: int
        unit: int
        source: tuple
        rect: tuple[float, float, float, float]
        _: KW_ONLY
        compressed: bool = False
        image: int

    @dataclass(frozen=True)
    class DrawImagePoints(PointsRecord):
        attributes: int
        unit: int
        source: tuple
        points: Points
        _: KW_ONLY
        image: int
        effect: bool = False


@register
@dataclass(frozen=True)
class DrawString(Record):
    """Text laid out in a rectangle by an optional StringFormat object (``format``)."""

    kind: ClassVar[RecordType] = RecordType.DRAWSTRING
    flag_fields: ClassVar[dict[str, Bits]] = {"font": OBJECT_ID, "color_brush": COLOR_BRUSH}
    brush: int
    format: int
    layout: Rect
    text: str
    padding: bytes | None = None
    _: KW_ONLY
    font: int
    color_brush: bool = False

    def payload(self) -> bytes:
        text = pack_text(self.text)
        prefix = pack("III4f", self.brush, self.format, len(text) // 2, *self.layout)
        return prefix + text + pack_padding(len(text), self.padding)

    @classmethod
    def read(cls, flags: int, reader: Reader) -> Self:
        brush, format, length, *layout = reader.unpack("III4f")
        text = read_text(reader, length)
        padding = read_padding(reader, 2 * length)
        return cls(brush, format, tuple(layout), text, padding, **cls.split_flags(flags), trailing=reader.rest())


@register
@dataclass(frozen=True)
class DrawDriverString(Record):
    """Glyphs, or characters under ``DriverStringOption.CMAP_LOOKUP``, at given positions.

    There is a float position for each glyph whatever the options say, then
    the matrix, and only then the padding of an odd number of glyphs.
    ``matrix_present`` is the stored DWORD where it is neither 0 nor 1.
    """

    kind: ClassVar[RecordType] = RecordType.DRAWDRIVERSTRING
    flag_fields: ClassVar[dict[str, Bits]] = {"font": OBJECT_ID, "color_brush": COLOR_BRUSH}
    brush: int
    options: int
    glyphs: tuple[int, ...]
    positions: Points
    matrix: tuple[float, float, float, float, float, float] | None = None
    matrix_present: int | None = None
    padding: bytes | None = None
    _: KW_ONLY
    font: int
    color_brush: bool = False

    def payload(self) -> bytes:
        count = len(self.glyphs)
        if self.positions.encoding is not PointEncoding.FLOAT or self.positions.count != count:
            raise ValueError("DrawDriverString needs one float position per glyph")
        present = int(self.matrix is not None) if self.matrix_present is None else self.matrix_present
        if bool(present) != (self.matrix is not None):
            raise ValueError("matrix_present contradicts the matrix")
        data = pack("4I", self.brush, self.options, present, count) + pack(f"{count}H", *self.glyphs)
        data += self.positions.data
        if self.matrix is not None:
            data += pack("6f", *self.matrix)
        return data + pack_padding(len(data), self.padding)

    @classmethod
    def read(cls, flags: int, reader: Reader) -> Self:
        start = reader.position
        brush, options, present, count = reader.unpack("4I")
        check_count(count, reader, 10, "glyph")
        glyphs = reader.unpack(f"{count}H")
        positions = Points.read(reader, count, 0)
        matrix = reader.unpack("6f") if present else None
        padding = read_padding(reader, reader.position - start)
        return cls(
            brush,
            options,
            glyphs,
            positions,
            matrix,
            None if present in (0, 1) else present,
            padding,
            **cls.split_flags(flags),
            trailing=reader.rest(),
        )


__all__ = [row[0] for row in TABLE] + ["DrawDriverString", "DrawString"]
