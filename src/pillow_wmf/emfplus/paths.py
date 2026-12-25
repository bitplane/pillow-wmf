"""Paths, and the custom line caps made of them. MS-EMFPLUS 2.2.1.2 and 2.2.1.6."""

from collections.abc import Iterable
from dataclasses import KW_ONLY, dataclass
from typing import Any, ClassVar

from ..binary import Reader, pack
from .constants import CustomLineCapFlag, CustomLineCapType, ObjectType, PathFlag
from .encodings import PathTypes, Points, pack_padding, read_padding
from .objects import GraphicsObject, pack_sized_object, read_sized_object, register


@register
@dataclass(frozen=True)
class Path(GraphicsObject):
    """EmfPlusPath: points and their types, each in one of several encodings.

    ``points.coordinates`` and ``types.values`` are the decoded views.
    Relative points are padded to a DWORD before the types.
    """

    object_type: ClassVar[ObjectType] = ObjectType.PATH
    points: Points
    types: PathTypes
    _: KW_ONLY
    winding: bool = False
    reserved_flags: int = 0
    points_padding: bytes | None = None
    padding: bytes | None = None

    @classmethod
    def create(cls, points: Iterable[tuple[float, float]], types: Iterable[int], *, winding: bool = False) -> "Path":
        """A path from absolute points and one type byte per point, stored as floats and plain types."""
        return cls(Points.floats(points), PathTypes.plain(types), winding=winding)

    @property
    def flags(self) -> int:
        encoding = self.points.encoding
        known = encoding.mask | PathFlag.RUN_LENGTH_TYPES | PathFlag.WINDING
        if self.reserved_flags & known:
            raise ValueError("Reserved flags overlap the path's own")
        flags = self.reserved_flags | encoding.value
        if self.types.run_length:
            flags |= PathFlag.RUN_LENGTH_TYPES
        if self.winding:
            flags |= PathFlag.WINDING
        return int(flags)

    def payload(self) -> bytes:
        if self.types.count != self.points.count:
            raise ValueError("A path needs one type per point")
        return (
            pack("II", self.points.count, self.flags)
            + self.points.data
            + pack_padding(len(self.points.data), self.points_padding)
            + self.types.data
            + pack_padding(len(self.types.data), self.padding)
        )

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        count, flags = reader.unpack("II")
        points = Points.read(reader, count, flags)
        points_padding = read_padding(reader, len(points.data))
        types = PathTypes.read(reader, count, bool(flags & PathFlag.RUN_LENGTH_TYPES))
        return {
            "points": points,
            "types": types,
            "winding": bool(flags & PathFlag.WINDING),
            "reserved_flags": flags & ~int(points.encoding.mask | PathFlag.RUN_LENGTH_TYPES | PathFlag.WINDING),
            "points_padding": points_padding,
            "padding": read_padding(reader, len(types.data)),
        }


@register
@dataclass(frozen=True)
class CustomLineCap(GraphicsObject):
    """EmfPlusCustomLineCapData, 2.2.2.13: a filled path, an outline, or both."""

    object_type: ClassVar[ObjectType] = ObjectType.CUSTOM_LINE_CAP
    variant: ClassVar[int] = CustomLineCapType.DEFAULT
    base_cap: int
    base_inset: float
    fill_path: Path | None = None
    line_path: Path | None = None
    _: KW_ONLY
    start_cap: int = 0
    end_cap: int = 0
    join: int = 0
    miter_limit: float = 10.0
    width_scale: float = 1.0
    fill_hot_spot: tuple[float, float] = (0.0, 0.0)
    line_hot_spot: tuple[float, float] = (0.0, 0.0)
    reserved_flags: int = 0

    def payload(self) -> bytes:
        if self.reserved_flags & (CustomLineCapFlag.FILL_PATH | CustomLineCapFlag.LINE_PATH):
            raise ValueError("Reserved flags overlap the line cap's own")
        flags = self.reserved_flags
        paths = b""
        for path, flag in (self.fill_path, CustomLineCapFlag.FILL_PATH), (self.line_path, CustomLineCapFlag.LINE_PATH):
            if path is not None:
                flags |= flag
                paths += pack_sized_object(path)
        return (
            pack(
                "IIfIIIff2f2f",
                flags,
                self.base_cap,
                self.base_inset,
                self.start_cap,
                self.end_cap,
                self.join,
                self.miter_limit,
                self.width_scale,
                *self.fill_hot_spot,
                *self.line_hot_spot,
            )
            + paths
        )

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        flags, base_cap, base_inset, start_cap, end_cap, join, miter, scale, *spots = reader.unpack("IIfIIIff2f2f")
        paths = {}
        for name, flag in ("fill_path", CustomLineCapFlag.FILL_PATH), ("line_path", CustomLineCapFlag.LINE_PATH):
            if flags & flag:
                paths[name] = read_sized_object(ObjectType.PATH, reader)
        return {
            "base_cap": base_cap,
            "base_inset": base_inset,
            **paths,
            "start_cap": start_cap,
            "end_cap": end_cap,
            "join": join,
            "miter_limit": miter,
            "width_scale": scale,
            "fill_hot_spot": tuple(spots[:2]),
            "line_hot_spot": tuple(spots[2:]),
            "reserved_flags": flags & ~int(CustomLineCapFlag.FILL_PATH | CustomLineCapFlag.LINE_PATH),
        }


@register
@dataclass(frozen=True)
class AdjustableArrowCap(GraphicsObject):
    """EmfPlusCustomLineCapArrowData, 2.2.2.12."""

    object_type: ClassVar[ObjectType] = ObjectType.CUSTOM_LINE_CAP
    variant: ClassVar[int] = CustomLineCapType.ADJUSTABLE_ARROW
    width: float
    height: float
    middle_inset: float = 0.0
    filled: int = 1
    _: KW_ONLY
    start_cap: int = 0
    end_cap: int = 0
    join: int = 0
    miter_limit: float = 10.0
    width_scale: float = 1.0
    fill_hot_spot: tuple[float, float] = (0.0, 0.0)
    line_hot_spot: tuple[float, float] = (0.0, 0.0)

    def payload(self) -> bytes:
        return pack(
            "3fi3Iff2f2f",
            self.width,
            self.height,
            self.middle_inset,
            self.filled,
            self.start_cap,
            self.end_cap,
            self.join,
            self.miter_limit,
            self.width_scale,
            *self.fill_hot_spot,
            *self.line_hot_spot,
        )

    @classmethod
    def read_payload(cls, reader: Reader) -> dict[str, Any]:
        names = (
            "width",
            "height",
            "middle_inset",
            "filled",
            "start_cap",
            "end_cap",
            "join",
            "miter_limit",
            "width_scale",
        )
        *values, fill_x, fill_y, line_x, line_y = reader.unpack("3fi3Iff2f2f")
        return dict(zip(names, values, strict=True)) | {
            "fill_hot_spot": (fill_x, fill_y),
            "line_hot_spot": (line_x, line_y),
        }
