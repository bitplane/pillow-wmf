"""Regions: a tree of combined rectangles and paths. MS-EMFPLUS 2.2.1.8 and 2.2.2.40."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar, TypeVar

from .._values import freeze_fields
from ..binary import FormatError, Limits, Reader, ResourceLimitError, pack
from .constants import REGION_LEAF, CombineMode, ObjectType, RegionNodeType
from .objects import GraphicsObject, pack_sized_object, read_sized_object, register
from .paths import Path

T = TypeVar("T")


@dataclass(frozen=True)
class RegionNode:
    """One node: a ``RegionNodeType`` with an (x, y, width, height) rectangle or a path, where it has one.

    GDI+ takes every type with the ``REGION_LEAF`` bit as a leaf, though it
    draws only the published ones, and every other as a combination.
    """

    type: int
    value: tuple[float, float, float, float] | Path | None = None

    def __post_init__(self):
        freeze_fields(self)

    @property
    def leaf(self) -> bool:
        return bool(self.type & REGION_LEAF)

    def to_bytes(self) -> bytes:
        prefix = pack("I", self.type)
        if self.type == RegionNodeType.RECT:
            return prefix + pack("4f", *self.value)
        if self.type == RegionNodeType.PATH:
            return prefix + pack_sized_object(self.value)
        if self.value is not None:
            raise ValueError("Only rectangle and path nodes have a value")
        return prefix

    @classmethod
    def read(cls, reader: Reader, limits: Limits) -> "RegionNode":
        kind = reader.unpack("I")[0]
        if kind == RegionNodeType.RECT:
            return cls(kind, reader.unpack("4f"))
        if kind == RegionNodeType.PATH:
            return cls(kind, read_sized_object(ObjectType.PATH, reader, limits))
        return cls(kind)


@register
@dataclass(frozen=True)
class Region(GraphicsObject):
    """EmfPlusRegion. ``nodes`` is the tree in file order: a combination, its left side, then its right.

    The flat form holds trees of any depth, which repeated clipping makes
    deep. Build one with ``rect``, ``path``, ``empty``, ``infinite`` and
    ``combined``, and walk it with ``evaluate``.
    """

    object_type: ClassVar[ObjectType] = ObjectType.REGION
    nodes: tuple[RegionNode, ...]

    @classmethod
    def rect(cls, x: float, y: float, width: float, height: float) -> "Region":
        return cls((RegionNode(RegionNodeType.RECT, (x, y, width, height)),))

    @classmethod
    def path(cls, path: Path) -> "Region":
        return cls((RegionNode(RegionNodeType.PATH, path),))

    @classmethod
    def empty(cls) -> "Region":
        return cls((RegionNode(RegionNodeType.EMPTY),))

    @classmethod
    def infinite(cls) -> "Region":
        return cls((RegionNode(RegionNodeType.INFINITE),))

    @classmethod
    def combined(cls, mode: CombineMode | RegionNodeType, left: "Region", right: "Region") -> "Region":
        """``mode`` is a ``CombineMode`` other than REPLACE; region nodes use the same numbers."""
        if mode & REGION_LEAF or not mode:
            raise ValueError("A combination needs a combining mode")
        return cls((RegionNode(int(mode)), *left.nodes, *right.nodes))

    def evaluate(self, leaf: Callable[[RegionNode], T], combine: Callable[[int, T, T], T]) -> T:
        """Fold the tree without recursion: ``leaf`` per leaf, then ``combine(mode, left, right)``."""
        stack = []
        for node in reversed(self.nodes):
            if node.leaf:
                stack.append(leaf(node))
            else:
                left = stack.pop()
                stack.append(combine(node.type, left, stack.pop()))
        return stack.pop()

    def payload(self) -> bytes:
        missing = 1
        for node in self.nodes:
            if not missing:
                break
            missing += -1 if node.leaf else 1
        else:
            if not missing:
                return pack("I", len(self.nodes) - 1) + b"".join(node.to_bytes() for node in self.nodes)
        raise ValueError("Region nodes do not form one tree")

    @classmethod
    def read_payload(cls, reader: Reader, limits: Limits) -> dict:
        children = reader.unpack("I")[0]
        if children >= reader.remaining // 4:
            raise FormatError("Invalid region node count")
        if children >= limits.max_points:
            raise ResourceLimitError("Region node count limit exceeded")
        nodes = []
        missing = 1
        while missing:
            if len(nodes) > children:
                raise FormatError("Region tree exceeds its node count")
            node = RegionNode.read(reader, limits)
            nodes.append(node)
            missing += -1 if node.leaf else 1
        if len(nodes) != children + 1:
            raise FormatError("Region tree falls short of its node count")
        return {"nodes": tuple(nodes)}
