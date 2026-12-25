"""What ``fixed.py`` makes from its table, which type checkers can't see. ``test_public_types`` compares the two."""

from dataclasses import dataclass

from .records import FixedRecord

@dataclass(frozen=True)
class Eof(FixedRecord): ...

@dataclass(frozen=True)
class SaveDC(FixedRecord): ...

@dataclass(frozen=True)
class RealizePalette(FixedRecord): ...

@dataclass(frozen=True)
class SetRelAbs(FixedRecord): ...

@dataclass(frozen=True)
class SetBkMode(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetMapMode(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetROP2(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetPolyFillMode(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetStretchBltMode(FixedRecord):
    mode: int

@dataclass(frozen=True)
class SetTextCharExtra(FixedRecord):
    extra: int

@dataclass(frozen=True)
class RestoreDC(FixedRecord):
    saved_dc: int

@dataclass(frozen=True)
class ResizePalette(FixedRecord):
    count: int

@dataclass(frozen=True)
class DeleteObject(FixedRecord):
    object_index: int

@dataclass(frozen=True)
class SelectObject(FixedRecord):
    object_index: int

@dataclass(frozen=True)
class SelectPalette(FixedRecord):
    palette: int

@dataclass(frozen=True)
class SelectClipRegion(FixedRecord):
    region: int

@dataclass(frozen=True)
class PaintRegion(FixedRecord):
    region: int

@dataclass(frozen=True)
class InvertRegion(FixedRecord):
    region: int

@dataclass(frozen=True)
class SetTextAlign(FixedRecord):
    alignment: int

@dataclass(frozen=True)
class SetBkColor(FixedRecord):
    color: int

@dataclass(frozen=True)
class SetTextColor(FixedRecord):
    color: int

@dataclass(frozen=True)
class SetMapperFlags(FixedRecord):
    flags: int

@dataclass(frozen=True)
class LineTo(FixedRecord):
    y: int
    x: int

@dataclass(frozen=True)
class MoveTo(FixedRecord):
    y: int
    x: int

@dataclass(frozen=True)
class SetWindowOrg(FixedRecord):
    y: int
    x: int

@dataclass(frozen=True)
class SetWindowExt(FixedRecord):
    y: int
    x: int

@dataclass(frozen=True)
class SetViewportOrg(FixedRecord):
    y: int
    x: int

@dataclass(frozen=True)
class SetViewportExt(FixedRecord):
    y: int
    x: int

@dataclass(frozen=True)
class OffsetWindowOrg(FixedRecord):
    y: int
    x: int

@dataclass(frozen=True)
class OffsetViewportOrg(FixedRecord):
    y: int
    x: int

@dataclass(frozen=True)
class OffsetClipRgn(FixedRecord):
    y: int
    x: int

@dataclass(frozen=True)
class ScaleWindowExt(FixedRecord):
    y_denominator: int
    y_numerator: int
    x_denominator: int
    x_numerator: int

@dataclass(frozen=True)
class ScaleViewportExt(FixedRecord):
    y_denominator: int
    y_numerator: int
    x_denominator: int
    x_numerator: int

@dataclass(frozen=True)
class ExcludeClipRect(FixedRecord):
    bottom: int
    right: int
    top: int
    left: int

@dataclass(frozen=True)
class IntersectClipRect(FixedRecord):
    bottom: int
    right: int
    top: int
    left: int

@dataclass(frozen=True)
class Rectangle(FixedRecord):
    bottom: int
    right: int
    top: int
    left: int

@dataclass(frozen=True)
class Ellipse(FixedRecord):
    bottom: int
    right: int
    top: int
    left: int

@dataclass(frozen=True)
class Arc(FixedRecord):
    end_y: int
    end_x: int
    start_y: int
    start_x: int
    bottom: int
    right: int
    top: int
    left: int

@dataclass(frozen=True)
class Chord(FixedRecord):
    end_y: int
    end_x: int
    start_y: int
    start_x: int
    bottom: int
    right: int
    top: int
    left: int

@dataclass(frozen=True)
class Pie(FixedRecord):
    end_y: int
    end_x: int
    start_y: int
    start_x: int
    bottom: int
    right: int
    top: int
    left: int

@dataclass(frozen=True)
class RoundRect(FixedRecord):
    ellipse_height: int
    ellipse_width: int
    bottom: int
    right: int
    top: int
    left: int

@dataclass(frozen=True)
class SetPixel(FixedRecord):
    color: int
    y: int
    x: int

@dataclass(frozen=True)
class FloodFill(FixedRecord):
    color: int
    y: int
    x: int

@dataclass(frozen=True)
class ExtFloodFill(FixedRecord):
    mode: int
    color: int
    y: int
    x: int

@dataclass(frozen=True)
class PatBlt(FixedRecord):
    rop: int
    height: int
    width: int
    y: int
    x: int

@dataclass(frozen=True)
class FillRegion(FixedRecord):
    region: int
    brush: int

@dataclass(frozen=True)
class FrameRegion(FixedRecord):
    region: int
    brush: int
    height: int
    width: int

@dataclass(frozen=True)
class SetTextJustification(FixedRecord):
    break_count: int
    break_extra: int

@dataclass(frozen=True)
class CreatePenIndirect(FixedRecord):
    style: int
    width: int
    unused_y: int
    color: int

@dataclass(frozen=True)
class CreateBrushIndirect(FixedRecord):
    style: int
    color: int
    hatch: int

@dataclass(frozen=True)
class SetLayout(FixedRecord):
    layout: int
    reserved: int | None = 0
