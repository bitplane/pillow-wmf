"""Fixed-field records. Field order follows MS-EMF 2.3."""

from .constants import RecordType
from .records import FixedRecord, fixed_record


@fixed_record(RecordType.SETWINDOWEXTEX, "ii")
class SetWindowExtEx(FixedRecord):
    cx: int
    cy: int


@fixed_record(RecordType.SETWINDOWORGEX, "ii")
class SetWindowOrgEx(FixedRecord):
    x: int
    y: int


@fixed_record(RecordType.SETVIEWPORTEXTEX, "ii")
class SetViewportExtEx(FixedRecord):
    cx: int
    cy: int


@fixed_record(RecordType.SETVIEWPORTORGEX, "ii")
class SetViewportOrgEx(FixedRecord):
    x: int
    y: int


@fixed_record(RecordType.SETBRUSHORGEX, "ii")
class SetBrushOrgEx(FixedRecord):
    x: int
    y: int


@fixed_record(RecordType.SETPIXELV, "iiI")
class SetPixelV(FixedRecord):
    x: int
    y: int
    color: int


@fixed_record(RecordType.SETMAPPERFLAGS, "I")
class SetMapperFlags(FixedRecord):
    flags: int


@fixed_record(RecordType.SETMAPMODE, "I")
class SetMapMode(FixedRecord):
    mode: int


@fixed_record(RecordType.SETBKMODE, "I")
class SetBkMode(FixedRecord):
    mode: int


@fixed_record(RecordType.SETPOLYFILLMODE, "I")
class SetPolyFillMode(FixedRecord):
    mode: int


@fixed_record(RecordType.SETROP2, "I")
class SetROP2(FixedRecord):
    mode: int


@fixed_record(RecordType.SETSTRETCHBLTMODE, "I")
class SetStretchBltMode(FixedRecord):
    mode: int


@fixed_record(RecordType.SETTEXTALIGN, "I")
class SetTextAlign(FixedRecord):
    alignment: int


@fixed_record(RecordType.SETCOLORADJUSTMENT, "8H4h")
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


@fixed_record(RecordType.SETTEXTCOLOR, "I")
class SetTextColor(FixedRecord):
    color: int


@fixed_record(RecordType.SETBKCOLOR, "I")
class SetBkColor(FixedRecord):
    color: int


@fixed_record(RecordType.OFFSETCLIPRGN, "ii")
class OffsetClipRgn(FixedRecord):
    x: int
    y: int


@fixed_record(RecordType.MOVETOEX, "ii")
class MoveToEx(FixedRecord):
    x: int
    y: int


@fixed_record(RecordType.SETMETARGN)
class SetMetaRgn(FixedRecord): ...


@fixed_record(RecordType.EXCLUDECLIPRECT, "4i")
class ExcludeClipRect(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int


@fixed_record(RecordType.INTERSECTCLIPRECT, "4i")
class IntersectClipRect(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int


@fixed_record(RecordType.SCALEVIEWPORTEXTEX, "4i")
class ScaleViewportExtEx(FixedRecord):
    x_num: int
    x_denom: int
    y_num: int
    y_denom: int


@fixed_record(RecordType.SCALEWINDOWEXTEX, "4i")
class ScaleWindowExtEx(FixedRecord):
    x_num: int
    x_denom: int
    y_num: int
    y_denom: int


@fixed_record(RecordType.SAVEDC)
class SaveDC(FixedRecord): ...


@fixed_record(RecordType.RESTOREDC, "i")
class RestoreDC(FixedRecord):
    saved_dc: int


@fixed_record(RecordType.SETWORLDTRANSFORM, "6f")
class SetWorldTransform(FixedRecord):
    m11: float
    m12: float
    m21: float
    m22: float
    dx: float
    dy: float


@fixed_record(RecordType.MODIFYWORLDTRANSFORM, "6fI")
class ModifyWorldTransform(FixedRecord):
    m11: float
    m12: float
    m21: float
    m22: float
    dx: float
    dy: float
    mode: int


@fixed_record(RecordType.SELECTOBJECT, "I")
class SelectObject(FixedRecord):
    object_index: int


@fixed_record(RecordType.CREATEPEN, "IIiiI")
class CreatePen(FixedRecord):
    object_index: int
    style: int
    width: int
    width_y: int
    color: int


@fixed_record(RecordType.CREATEBRUSHINDIRECT, "IIII")
class CreateBrushIndirect(FixedRecord):
    object_index: int
    style: int
    color: int
    hatch: int


@fixed_record(RecordType.DELETEOBJECT, "I")
class DeleteObject(FixedRecord):
    object_index: int


@fixed_record(RecordType.ANGLEARC, "iiIff")
class AngleArc(FixedRecord):
    x: int
    y: int
    radius: int
    start_angle: float
    sweep_angle: float


@fixed_record(RecordType.ELLIPSE, "4i")
class Ellipse(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int


@fixed_record(RecordType.RECTANGLE, "4i")
class Rectangle(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int


@fixed_record(RecordType.ROUNDRECT, "6i")
class RoundRect(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    corner_width: int
    corner_height: int


@fixed_record(RecordType.ARC, "8i")
class Arc(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int


@fixed_record(RecordType.CHORD, "8i")
class Chord(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int


@fixed_record(RecordType.PIE, "8i")
class Pie(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int


@fixed_record(RecordType.SELECTPALETTE, "I")
class SelectPalette(FixedRecord):
    object_index: int


@fixed_record(RecordType.RESIZEPALETTE, "II")
class ResizePalette(FixedRecord):
    object_index: int
    count: int


@fixed_record(RecordType.REALIZEPALETTE)
class RealizePalette(FixedRecord): ...


@fixed_record(RecordType.EXTFLOODFILL, "iiII")
class ExtFloodFill(FixedRecord):
    x: int
    y: int
    color: int
    mode: int


@fixed_record(RecordType.LINETO, "ii")
class LineTo(FixedRecord):
    x: int
    y: int


@fixed_record(RecordType.ARCTO, "8i")
class ArcTo(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int
    start_x: int
    start_y: int
    end_x: int
    end_y: int


@fixed_record(RecordType.SETARCDIRECTION, "I")
class SetArcDirection(FixedRecord):
    direction: int


@fixed_record(RecordType.SETMITERLIMIT, "I")
class SetMiterLimit(FixedRecord):
    limit: int


@fixed_record(RecordType.BEGINPATH)
class BeginPath(FixedRecord): ...


@fixed_record(RecordType.ENDPATH)
class EndPath(FixedRecord): ...


@fixed_record(RecordType.CLOSEFIGURE)
class CloseFigure(FixedRecord): ...


@fixed_record(RecordType.FILLPATH, "4i")
class FillPath(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int


@fixed_record(RecordType.STROKEANDFILLPATH, "4i")
class StrokeAndFillPath(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int


@fixed_record(RecordType.STROKEPATH, "4i")
class StrokePath(FixedRecord):
    left: int
    top: int
    right: int
    bottom: int


@fixed_record(RecordType.FLATTENPATH)
class FlattenPath(FixedRecord): ...


@fixed_record(RecordType.WIDENPATH)
class WidenPath(FixedRecord): ...


@fixed_record(RecordType.SELECTCLIPPATH, "I")
class SelectClipPath(FixedRecord):
    mode: int


@fixed_record(RecordType.ABORTPATH)
class AbortPath(FixedRecord): ...


@fixed_record(RecordType.SETICMMODE, "I")
class SetICMMode(FixedRecord):
    mode: int


@fixed_record(RecordType.SETCOLORSPACE, "I")
class SetColorSpace(FixedRecord):
    object_index: int


@fixed_record(RecordType.DELETECOLORSPACE, "I")
class DeleteColorSpace(FixedRecord):
    object_index: int


@fixed_record(RecordType.FORCEUFIMAPPING, "II")
class ForceUFIMapping(FixedRecord):
    checksum: int
    index: int


@fixed_record(RecordType.COLORCORRECTPALETTE, "IIII")
class ColorCorrectPalette(FixedRecord):
    object_index: int
    first: int
    count: int
    reserved: int


@fixed_record(RecordType.SETLAYOUT, "I")
class SetLayout(FixedRecord):
    layout: int


@fixed_record(RecordType.SETTEXTJUSTIFICATION, "ii")
class SetTextJustification(FixedRecord):
    break_extra: int
    break_count: int
