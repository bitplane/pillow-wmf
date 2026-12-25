"""What ``fixed.py`` makes from its table, which type checkers can't see. ``test_public_types`` compares the two."""

from dataclasses import KW_ONLY, dataclass

from .records import FixedRecord

@dataclass(frozen=True)
class EndOfFile(FixedRecord): ...

@dataclass(frozen=True)
class GetDC(FixedRecord): ...

@dataclass(frozen=True)
class MultiFormatSection(FixedRecord): ...

@dataclass(frozen=True)
class MultiFormatEnd(FixedRecord): ...

@dataclass(frozen=True)
class Clear(FixedRecord):
    color: int

@dataclass(frozen=True)
class FillRegion(FixedRecord):
    brush: int
    _: KW_ONLY
    region: int
    color_brush: bool = False

@dataclass(frozen=True)
class FillPath(FixedRecord):
    brush: int
    _: KW_ONLY
    path: int
    color_brush: bool = False

@dataclass(frozen=True)
class DrawPath(FixedRecord):
    pen: int
    _: KW_ONLY
    path: int

@dataclass(frozen=True)
class StrokeFillPath(FixedRecord):
    pen: int
    brush: int
    effect: int
    _: KW_ONLY
    path: int

@dataclass(frozen=True)
class SetRenderingOrigin(FixedRecord):
    x: int
    y: int

@dataclass(frozen=True)
class SetAntiAliasMode(FixedRecord):
    _: KW_ONLY
    anti_alias: bool = False
    mode: int

@dataclass(frozen=True)
class SetTextRenderingHint(FixedRecord):
    _: KW_ONLY
    hint: int

@dataclass(frozen=True)
class SetTextContrast(FixedRecord):
    _: KW_ONLY
    contrast: int

@dataclass(frozen=True)
class SetInterpolationMode(FixedRecord):
    _: KW_ONLY
    mode: int

@dataclass(frozen=True)
class SetPixelOffsetMode(FixedRecord):
    _: KW_ONLY
    mode: int

@dataclass(frozen=True)
class SetCompositingMode(FixedRecord):
    _: KW_ONLY
    mode: int

@dataclass(frozen=True)
class SetCompositingQuality(FixedRecord):
    _: KW_ONLY
    quality: int

@dataclass(frozen=True)
class Save(FixedRecord):
    stack_index: int

@dataclass(frozen=True)
class Restore(FixedRecord):
    stack_index: int

@dataclass(frozen=True)
class BeginContainer(FixedRecord):
    destination: tuple
    source: tuple
    stack_index: int
    _: KW_ONLY
    unit: int

@dataclass(frozen=True)
class BeginContainerNoParams(FixedRecord):
    stack_index: int

@dataclass(frozen=True)
class EndContainer(FixedRecord):
    stack_index: int

@dataclass(frozen=True)
class SetWorldTransform(FixedRecord):
    matrix: tuple

@dataclass(frozen=True)
class ResetWorldTransform(FixedRecord): ...

@dataclass(frozen=True)
class MultiplyWorldTransform(FixedRecord):
    matrix: tuple
    _: KW_ONLY
    append: bool = False

@dataclass(frozen=True)
class TranslateWorldTransform(FixedRecord):
    dx: float
    dy: float
    _: KW_ONLY
    append: bool = False

@dataclass(frozen=True)
class ScaleWorldTransform(FixedRecord):
    sx: float
    sy: float
    _: KW_ONLY
    append: bool = False

@dataclass(frozen=True)
class RotateWorldTransform(FixedRecord):
    angle: float
    _: KW_ONLY
    append: bool = False

@dataclass(frozen=True)
class SetPageTransform(FixedRecord):
    scale: float
    _: KW_ONLY
    unit: int

@dataclass(frozen=True)
class ResetClip(FixedRecord): ...

@dataclass(frozen=True)
class SetClipRect(FixedRecord):
    rect: tuple
    _: KW_ONLY
    combine: int

@dataclass(frozen=True)
class SetClipPath(FixedRecord):
    _: KW_ONLY
    path: int
    combine: int
    device_units: bool = False

@dataclass(frozen=True)
class SetClipRegion(FixedRecord):
    _: KW_ONLY
    region: int
    combine: int

@dataclass(frozen=True)
class OffsetClip(FixedRecord):
    dx: float
    dy: float
