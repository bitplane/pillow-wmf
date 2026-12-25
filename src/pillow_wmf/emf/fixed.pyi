"""What ``fixed.py`` makes from its table, which type checkers can't see. ``test_public_types`` compares the two."""

from dataclasses import dataclass

from .records import FixedRecord

@dataclass(frozen=True)
class SetWindowExtEx(FixedRecord):
    cx: int
    cy: int

@dataclass(frozen=True)
class SetWindowOrgEx(FixedRecord):
    x: int
    y: int

@dataclass(frozen=True)
class SetViewportExtEx(FixedRecord):
    cx: int
    cy: int

@dataclass(frozen=True)
class SetViewportOrgEx(FixedRecord):
    x: int
    y: int

@dataclass(frozen=True)
class SetBrushOrgEx(FixedRecord):
    x: int
    y: int

@dataclass(frozen=True)
class SetPixelV(FixedRecord):
    x: int
    y: int
    color: int

@dataclass(frozen=True)
class SetMapperFlags(FixedRecord):
    flags: int

@dataclass(frozen=True)
class SetMapMode(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetBkMode(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetPolyFillMode(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetROP2(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetStretchBltMode(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetTextAlign(FixedRecord):
    alignment: int

@dataclass(frozen=True)
class SetColorAdjustment(FixedRecord):
    size: int
    values: int
    illuminant_index: int
    red_gamma: int
    green_gamma: int
    blue_gamma: int
    reference_black: int
    reference_white: int
    contrast: int
    brightness: int
    colorfulness: int
    red_green_tint: int

@dataclass(frozen=True)
class SetTextColor(FixedRecord):
    color: int

@dataclass(frozen=True)
class SetBkColor(FixedRecord):
    color: int

@dataclass(frozen=True)
class OffsetClipRgn(FixedRecord):
    x: int
    y: int

@dataclass(frozen=True)
class MoveToEx(FixedRecord):
    x: int
    y: int

@dataclass(frozen=True)
class SetMetaRgn(FixedRecord): ...

@dataclass(frozen=True)
class ExcludeClipRect(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int

@dataclass(frozen=True)
class IntersectClipRect(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int

@dataclass(frozen=True)
class ScaleViewportExtEx(FixedRecord):
    x_num: int
    x_denom: int
    y_num: int
    y_denom: int

@dataclass(frozen=True)
class ScaleWindowExtEx(FixedRecord):
    x_num: int
    x_denom: int
    y_num: int
    y_denom: int

@dataclass(frozen=True)
class SaveDC(FixedRecord): ...

@dataclass(frozen=True)
class RestoreDC(FixedRecord):
    saved_dc: int

@dataclass(frozen=True)
class SetWorldTransform(FixedRecord):
    m11: float
    m12: float
    m21: float
    m22: float
    dx: float
    dy: float

@dataclass(frozen=True)
class ModifyWorldTransform(FixedRecord):
    m11: float
    m12: float
    m21: float
    m22: float
    dx: float
    dy: float
    mode: int

@dataclass(frozen=True)
class SelectObject(FixedRecord):
    object_index: int

@dataclass(frozen=True)
class CreatePen(FixedRecord):
    object_index: int
    style: int
    width: int
    width_y: int
    color: int

@dataclass(frozen=True)
class CreateBrushIndirect(FixedRecord):
    object_index: int
    style: int
    color: int
    hatch: int

@dataclass(frozen=True)
class DeleteObject(FixedRecord):
    object_index: int

@dataclass(frozen=True)
class AngleArc(FixedRecord):
    x: int
    y: int
    radius: int
    start_angle: float
    sweep_angle: float

@dataclass(frozen=True)
class Ellipse(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int

@dataclass(frozen=True)
class Rectangle(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int

@dataclass(frozen=True)
class RoundRect(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    corner_width: int
    corner_height: int

@dataclass(frozen=True)
class Arc(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int

@dataclass(frozen=True)
class Chord(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int

@dataclass(frozen=True)
class Pie(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int

@dataclass(frozen=True)
class SelectPalette(FixedRecord):
    object_index: int

@dataclass(frozen=True)
class ResizePalette(FixedRecord):
    object_index: int
    count: int

@dataclass(frozen=True)
class RealizePalette(FixedRecord): ...

@dataclass(frozen=True)
class ExtFloodFill(FixedRecord):
    x: int
    y: int
    color: int
    mode: int

@dataclass(frozen=True)
class LineTo(FixedRecord):
    x: int
    y: int

@dataclass(frozen=True)
class ArcTo(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int

@dataclass(frozen=True)
class SetArcDirection(FixedRecord):
    direction: int

@dataclass(frozen=True)
class SetMiterLimit(FixedRecord):
    limit: int

@dataclass(frozen=True)
class BeginPath(FixedRecord): ...

@dataclass(frozen=True)
class EndPath(FixedRecord): ...

@dataclass(frozen=True)
class CloseFigure(FixedRecord): ...

@dataclass(frozen=True)
class FillPath(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int

@dataclass(frozen=True)
class StrokeAndFillPath(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int

@dataclass(frozen=True)
class StrokePath(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int

@dataclass(frozen=True)
class FlattenPath(FixedRecord): ...

@dataclass(frozen=True)
class WidenPath(FixedRecord): ...

@dataclass(frozen=True)
class SelectClipPath(FixedRecord):
    mode: int

@dataclass(frozen=True)
class AbortPath(FixedRecord): ...

@dataclass(frozen=True)
class SetICMMode(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetColorSpace(FixedRecord):
    object_index: int

@dataclass(frozen=True)
class DeleteColorSpace(FixedRecord):
    object_index: int

@dataclass(frozen=True)
class ForceUFIMapping(FixedRecord):
    checksum: int
    index: int

@dataclass(frozen=True)
class ColorCorrectPalette(FixedRecord):
    object_index: int
    first: int
    count: int
    reserved: int

@dataclass(frozen=True)
class SetLayout(FixedRecord):
    layout: int

@dataclass(frozen=True)
class SetTextJustification(FixedRecord):
    break_extra: int
    break_count: int
