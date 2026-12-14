"""Pens. MS-EMFPLUS 2.2.1.7."""

from dataclasses import KW_ONLY, dataclass
from typing import ClassVar

from ..binary import Limits, Reader, pack
from .brushes import Brush, Matrix
from .constants import ObjectType, PenFlag, UnitType
from .objects import (
    GraphicsObject,
    pack_floats,
    pack_sized_object,
    read_floats,
    read_object,
    read_sized_object,
    register,
)
from .paths import AdjustableArrowCap, CustomLineCap

LineCapObject = CustomLineCap | AdjustableArrowCap

# The optional fields in wire order: name, flag and struct layout, or the
# codec of a field whose size varies.
OPTIONAL = (
    ("transform", PenFlag.TRANSFORM, "6f"),
    ("start_cap", PenFlag.START_CAP, "i"),
    ("end_cap", PenFlag.END_CAP, "i"),
    ("join", PenFlag.JOIN, "i"),
    ("miter_limit", PenFlag.MITER_LIMIT, "f"),
    ("line_style", PenFlag.LINE_STYLE, "i"),
    ("dash_cap", PenFlag.DASH_CAP, "i"),
    ("dash_offset", PenFlag.DASH_OFFSET, "f"),
    ("dash_pattern", PenFlag.DASH_PATTERN, "floats"),
    ("alignment", PenFlag.ALIGNMENT, "i"),
    ("compound", PenFlag.COMPOUND, "floats"),
    ("custom_start_cap", PenFlag.CUSTOM_START_CAP, "cap"),
    ("custom_end_cap", PenFlag.CUSTOM_END_CAP, "cap"),
)
FLAGS = PenFlag(0x1FFF)


def pack_optional(layout: str, value) -> bytes:
    if layout == "floats":
        return pack_floats(value)
    if layout == "cap":
        return pack_sized_object(value)
    return pack(layout, *value) if layout == "6f" else pack(layout, value)


def read_optional(layout: str, name: str, reader: Reader, limits: Limits):
    if layout == "floats":
        return read_floats(reader, limits, name.replace("_", " "))
    if layout == "cap":
        return read_sized_object(ObjectType.CUSTOM_LINE_CAP, reader, limits)
    values = reader.unpack(layout)
    return values if layout == "6f" else values[0]


@register
@dataclass(frozen=True)
class Pen(GraphicsObject):
    """EmfPlusPen with its brush. Optional fields are None where the data leaves them out.

    A custom cap goes with ``LineCap.CUSTOM`` in ``start_cap`` or ``end_cap``.
    GDI+ ignores ``pen_type``, and refuses a pen without a brush.
    """

    object_type: ClassVar[ObjectType] = ObjectType.PEN
    width: float
    brush: Brush
    unit: int = UnitType.WORLD
    _: KW_ONLY
    transform: Matrix | None = None
    start_cap: int | None = None
    end_cap: int | None = None
    join: int | None = None
    miter_limit: float | None = None
    line_style: int | None = None
    dash_cap: int | None = None
    dash_offset: float | None = None
    dash_pattern: tuple[float, ...] | None = None
    alignment: int | None = None
    compound: tuple[float, ...] | None = None
    custom_start_cap: LineCapObject | None = None
    custom_end_cap: LineCapObject | None = None
    pen_type: int = 0
    reserved_flags: int = 0

    @property
    def flags(self) -> int:
        if self.reserved_flags & FLAGS:
            raise ValueError("Reserved flags overlap the pen's own")
        flags = self.reserved_flags
        for name, flag, _ in OPTIONAL:
            if getattr(self, name) is not None:
                flags |= flag
        return int(flags)

    def payload(self) -> bytes:
        optional = b"".join(
            pack_optional(layout, value) for name, _, layout in OPTIONAL if (value := getattr(self, name)) is not None
        )
        return pack("IIIf", self.pen_type, self.flags, self.unit, self.width) + optional + self.brush.to_bytes()

    @classmethod
    def read_payload(cls, reader: Reader, limits: Limits) -> dict:
        pen_type, flags, unit, width = reader.unpack("IIIf")
        values = {name: read_optional(layout, name, reader, limits) for name, flag, layout in OPTIONAL if flags & flag}
        return values | {
            "width": width,
            "brush": read_object(ObjectType.BRUSH, reader.rest(), limits),
            "unit": unit,
            "pen_type": pen_type,
            "reserved_flags": flags & ~int(FLAGS),
        }
