"""What GDI+ checks when it reads EMF+ records and objects.

Three things can go wrong, with different results:

* An envelope with wrong sizes ends the playback of the metafile
  (``stream.Payload.valid``).
* A record that is too short for its fields, or that ``accepted`` refuses, has
  no effect, and playback goes on.
* An object that ``object_accepted`` refuses leaves its slot empty, whatever
  the slot held before. A record that names an empty slot, or one with an
  object of another type, uses the default object of the type it needs, if the
  file has set one with ``DEFAULT_OBJECT``, and otherwise has no effect.

Too long is never wrong: GDI+ ignores bytes after the fields it knows.
Anything that depends on drawing, such as the range of a mode, belongs to the
player. These checks take the interpreted record or object, or None for data
without a typed reading.
"""

from collections.abc import Callable
from functools import reduce
from math import isfinite
from operator import xor
from struct import unpack_from

from ..emf import RecordType as EmfRecordType
from ..emf.records import record_type as emf_record_type
from ..emf.variable import Comment
from ..wmf import loader as wmf_loader
from .brushes import HatchBrush, LinearGradientBrush, PathGradientBrush, SolidBrush, TextureBrush
from .constants import (
    VERSION_SIGNATURE,
    LineJoin,
    MetafileType,
    PathPointFlag,
    PathPointType,
    PenAlignment,
    PixelFormat,
)
from .constants import RecordType as R
from .effects import (
    Blur,
    BrightnessContrast,
    ColorBalance,
    Effect,
    HueSaturationLightness,
    Levels,
    RedEyeCorrection,
    Sharpen,
    Tint,
)
from .images import INDEXED, Bitmap, MetafileImage
from .objects import GraphicsObject, StringFormat
from .paths import AdjustableArrowCap, CustomLineCap, Path
from .pens import Pen
from .records import Record
from .regions import Region
from .single import PointF, add, divide, f32, sub
from .system import Header

OBJECT_SLOTS = 64
DEFAULT_OBJECT = 0xFF  # As an object's identifier: set the default object of its type.
NO_OBJECT = 0xFFFFFFFF  # As an index in a record: no object, not even the default one.

EPSILON = 2.0**-23
MAX_DIMENSION = 0x1FFFFFF
MAX_ROW_BITS = 0x7FFFFFF8
MAX_BITMAP_SIZE = 0x7FFFF000
PIXEL_FORMATS = frozenset(PixelFormat) - {PixelFormat.UNDEFINED} | {0x00021810, 0x00000811, 0x00010212}
LINE_JOINS = frozenset(LineJoin)


def version_accepted(version: int) -> bool:
    """Every revision under the EMF+ signature will do."""
    return version & 0xFFFFF000 == VERSION_SIGNATURE


STATE_RECORDS = frozenset(
    {
        EmfRecordType.EOF,
        EmfRecordType.MODIFYWORLDTRANSFORM,
        EmfRecordType.MOVETOEX,
        EmfRecordType.RESTOREDC,
        EmfRecordType.SAVEDC,
        EmfRecordType.SELECTOBJECT,
        EmfRecordType.SELECTPALETTE,
        EmfRecordType.SETBKCOLOR,
        EmfRecordType.SETBKMODE,
        EmfRecordType.SETBRUSHORGEX,
        EmfRecordType.SETICMMODE,
        EmfRecordType.SETLAYOUT,
        EmfRecordType.SETMAPMODE,
        EmfRecordType.SETMITERLIMIT,
        EmfRecordType.SETPOLYFILLMODE,
        EmfRecordType.SETROP2,
        EmfRecordType.SETSTRETCHBLTMODE,
        EmfRecordType.SETTEXTALIGN,
        EmfRecordType.SETTEXTCOLOR,
        EmfRecordType.SETVIEWPORTEXTEX,
        EmfRecordType.SETVIEWPORTORGEX,
        EmfRecordType.SETWINDOWEXTEX,
        EmfRecordType.SETWINDOWORGEX,
        EmfRecordType.SETWORLDTRANSFORM,
    }
)


def file_header(metafile) -> Header | None:
    """The EMF+ header that makes GDI+ play an ``emf.Metafile`` as EMF+, or None.

    It must be the first record of an EMF+ comment right after the EMF header.
    """
    # GDI+ looks past the comment's own size here, so this reads the body.
    record = metafile.records[0] if metafile.records else None
    body = record.body() if getattr(record, "emf_plus", False) else b""
    if len(body) < 36:
        return None
    kind, flags, size, data_size, *fields = unpack_from("<HHII2I2i", body, 8)
    header = Header(*fields, dual=bool(flags & 1), reserved_flags=flags & ~1)
    valid = kind == R.HEADER and size >= 28 and data_size == size - 12
    valid = valid and version_accepted(header.version) and header.dpi_x > 0 and header.dpi_y > 0
    return header if valid else None


def has_fallback(metafile) -> bool:
    """Whether GDI may draw something of a file with EMF+ records. The header of some says so of a file without any."""
    header = file_header(metafile)
    return header is None or (header.dual and any(_may_draw(record) for record in metafile.records))


def _may_draw(record) -> bool:
    from ..emf.player import embedded_metafile

    if isinstance(record, Comment):
        return not record.emf_plus and embedded_metafile(record) is not None
    return emf_record_type(record) not in STATE_RECORDS


def object_slot_accepted(object_id: int) -> bool:
    return object_id < OBJECT_SLOTS or object_id == DEFAULT_OBJECT


RECORD_CHECKS: dict[R, Callable[[Record], bool]] = {
    R.OBJECT: lambda r: len(r.data) >= 4 and object_slot_accepted(r.object_id) and not r.continued,
    R.DRAWIMAGEPOINTS: lambda r: r.points.count == 3,
    R.DRAWSTRING: lambda r: bool(r.text),
    R.DRAWDRIVERSTRING: lambda r: bool(r.glyphs),
    # GDI+ wants 8 bytes.
    R.MULTIFORMATSTART: lambda r: bool(r.versions) or len(r.trailing) >= 4,
}
RECORD_CHECKS.update(dict.fromkeys((R.FILLRECTS, R.DRAWRECTS), lambda r: bool(r.rects)))
RECORD_CHECKS.update(
    dict.fromkeys(
        (R.FILLPOLYGON, R.DRAWLINES, R.FILLCLOSEDCURVE, R.DRAWCLOSEDCURVE, R.DRAWCURVE, R.DRAWBEZIERS),
        lambda r: r.points.count > 0,
    )
)


def accepted(record: Record | None) -> bool:
    """Whether GDI+ acts on an interpreted record at all."""
    if not isinstance(record, Record):
        return False
    return RECORD_CHECKS.get(record.kind, lambda r: True)(record)


def path_types_accepted(types: bytes) -> bool:
    """GDI+'s check of a path's point types.

    Only the low three bits select a type. A figure has at least two points,
    unless it is the whole path; its first point may have any type but a
    Bezier one, unless the next is a Bezier point too. Bezier points come in
    threes. A start point or a closed figure begins the next figure.
    """
    kinds = [value & 7 for value in types]
    count = len(kinds)
    if count <= 1:
        return count == 1
    start = 0
    while True:
        position = start + 1
        if position == count:
            return False
        first, second = kinds[start], kinds[position]
        if second == PathPointType.START or (first == PathPointType.BEZIER and second != PathPointType.BEZIER):
            return False
        while True:
            if kinds[position] == PathPointType.LINE:
                position += 1
            elif kinds[position : position + 3] == [PathPointType.BEZIER] * 3:
                position += 3
            else:
                return False
            if position == count:
                return True
            if types[position - 1] & PathPointFlag.CLOSE or kinds[position] == PathPointType.START:
                break
        start = position


def cap_depth(points: tuple[PointF, ...], types: bytes) -> float:
    """How far the outline of a line cap reaches below the origin along the y axis."""
    if len(points) < 2:
        return 0.0
    previous = points[-1] if types[-1] & PathPointFlag.CLOSE else points[0]
    lowest = 0.0
    for x, y in points:
        run = sub(previous[0], x)
        if abs(run) >= EPSILON:
            part = divide(-x, run)
            if part >= -EPSILON and sub(part, 1) <= EPSILON:
                lowest = min(lowest, add(f32(sub(previous[1], y) * part), y))
        previous = x, y
    return -lowest


def cap_length(path: Path) -> float:
    return cap_depth(path.points.coordinates, path.types.values)


def dash_pattern_used(pen: Pen) -> bool:
    """Whether a pen's dash pattern takes effect; a bad one leaves the line style as it was."""
    return bool(pen.dash_pattern) and all(value > 0 for value in pen.dash_pattern)


def compound_used(pen: Pen) -> bool:
    """Whether a pen's compound array takes effect; a bad one is ignored."""
    values = pen.compound
    if not values or len(values) % 2 or pen.alignment == PenAlignment.INSET:
        return False
    return values[0] >= 0 and values[-1] <= 1 and all(a <= b for a, b in zip(values, values[1:], strict=False))


def _path(path: Path) -> bool:
    return path_types_accepted(path.types.values)


def _region(region: Region) -> bool:
    return all(object_accepted(node.value) for node in region.nodes if isinstance(node.value, Path))


def _bitmap(bitmap: Bitmap) -> bool:
    if bitmap.compressed:
        return True  # The image decoder decides.
    if not (1 <= bitmap.width <= MAX_DIMENSION and 1 <= bitmap.height <= MAX_DIMENSION):
        return False
    if bitmap.pixel_format & 0xFFFFFF not in PIXEL_FORMATS:
        return False
    if bitmap.pixel_format & INDEXED and not bitmap.palette.colors:
        return False
    size = bitmap.row_size * bitmap.height
    bits = bitmap.width * (bitmap.pixel_format >> 8 & 0xFF)
    return bits <= MAX_ROW_BITS and size <= MAX_BITMAP_SIZE and size <= len(bitmap.data)


def placeable_bounds(data: bytes) -> tuple[int, int, int, int] | None:
    """Left, top, width and height of valid placeable bounds. GDI+ accepts reversed ones, but not empty ones."""
    if not data.startswith(wmf_loader.PLACEABLE_KEY) or len(data) < wmf_loader.PLACEABLE_SIZE:
        return None
    if reduce(xor, unpack_from("<11H", data)):
        return None
    left, top, right, bottom = unpack_from("<4h", data, 6)
    if left == right or top == bottom:
        return None
    return min(left, right), min(top, bottom), abs(right - left), abs(bottom - top)


def _metafile(image: MetafileImage) -> bool:
    """GDI decides about an EMF itself. A WMF needs valid bounds here, though a file without them plays."""
    if image.metafile_type == MetafileType.WMF_PLACEABLE:
        return placeable_bounds(image.placeable) is not None
    return image.metafile_type != MetafileType.WMF


def _line_cap(cap: CustomLineCap) -> bool:
    if cap.join not in LINE_JOINS:
        return False
    if any(path is not None and not object_accepted(path) for path in (cap.fill_path, cap.line_path)):
        return False
    # The fill must reach into the line, unless an outline follows it.
    return cap.fill_path is None or cap.line_path is not None or cap_length(cap.fill_path) >= EPSILON


def _pen(pen: Pen) -> bool:
    caps = (cap for cap in (pen.custom_start_cap, pen.custom_end_cap) if cap is not None)
    join = pen.join is None or pen.join in LINE_JOINS
    return join and all(map(object_accepted, caps)) and object_accepted(pen.brush)


OBJECT_CHECKS: dict[type[GraphicsObject], Callable[[GraphicsObject], bool]] = {
    SolidBrush: lambda brush: True,
    HatchBrush: lambda brush: True,
    LinearGradientBrush: lambda brush: True,
    TextureBrush: lambda brush: isinstance(brush.image, Bitmap) and object_accepted(brush.image),
    PathGradientBrush: lambda brush: not isinstance(brush.boundary, Path) or object_accepted(brush.boundary),
    Pen: _pen,
    Path: _path,
    Region: _region,
    Bitmap: _bitmap,
    MetafileImage: _metafile,
    StringFormat: lambda format: isfinite(format.tracking) and format.tracking >= 0,
    CustomLineCap: _line_cap,
    AdjustableArrowCap: lambda cap: cap.join in LINE_JOINS,
}


def object_accepted(value: GraphicsObject | None) -> bool:
    """Whether GDI+ creates an interpreted object from its data."""
    if not isinstance(value, GraphicsObject) or not version_accepted(value.version):
        return False
    return OBJECT_CHECKS.get(type(value), lambda value: True)(value)


# The ranges of the parameters, in field order.
EFFECT_RANGES: dict[type[Effect], tuple[tuple[float, float] | None, ...]] = {
    Blur: ((0, 256), None),
    Sharpen: ((0, 256), (0, 100)),
    BrightnessContrast: ((-255, 255), (-100, 100)),
    HueSaturationLightness: ((-180, 180), (-100, 100), (-100, 100)),
    Levels: ((0, 100), (-100, 100), (0, 100)),
    Tint: ((-180, 180), (-100, 100)),
    ColorBalance: ((-100, 100), (-100, 100), (-100, 100)),
}


def effect_accepted(effect: Effect | None) -> bool:
    """Whether GDI+ takes all of an effect's parameters. ``waiting_effect`` has what it applies if not."""
    if effect is None:
        return False
    if isinstance(effect, RedEyeCorrection):
        return bool(effect.areas) and all(x1 < x2 and y1 < y2 for x1, y1, x2, y2 in effect.areas)
    if (ranges := EFFECT_RANGES.get(type(effect))) is None:
        return True
    return all(
        allowed is None or allowed[0] <= getattr(effect, field.name) <= allowed[1]
        for field, allowed in zip(effect.fields, ranges, strict=False)
    )
