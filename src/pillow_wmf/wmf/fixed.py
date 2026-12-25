"""Fixed-field records. Field order follows MS-WMF, not the GDI argument order."""

from dataclasses import dataclass
from typing import ClassVar, Self

from .binary import Reader, pack
from .constants import RecordType
from .records import FixedRecord, fixed_record, register


@fixed_record(RecordType.EOF)
class Eof(FixedRecord): ...


@fixed_record(RecordType.SAVEDC)
class SaveDC(FixedRecord): ...


@fixed_record(RecordType.REALIZEPALETTE)
class RealizePalette(FixedRecord): ...


@fixed_record(RecordType.SETRELABS)
class SetRelAbs(FixedRecord): ...


@fixed_record(RecordType.SETBKMODE, "H")
class SetBkMode(FixedRecord):
    mode: int


@fixed_record(RecordType.SETMAPMODE, "H")
class SetMapMode(FixedRecord):
    mode: int


@fixed_record(RecordType.SETROP2, "H")
class SetROP2(FixedRecord):
    mode: int


@fixed_record(RecordType.SETPOLYFILLMODE, "H")
class SetPolyFillMode(FixedRecord):
    mode: int


@fixed_record(RecordType.SETSTRETCHBLTMODE, "H")
class SetStretchBltMode(FixedRecord):
    mode: int


@fixed_record(RecordType.SETTEXTCHAREXTRA, "H")
class SetTextCharExtra(FixedRecord):
    extra: int


@fixed_record(RecordType.RESTOREDC, "h")
class RestoreDC(FixedRecord):
    saved_dc: int


@fixed_record(RecordType.RESIZEPALETTE, "H")
class ResizePalette(FixedRecord):
    count: int


@fixed_record(RecordType.DELETEOBJECT, "H")
class DeleteObject(FixedRecord):
    object_index: int


@fixed_record(RecordType.SELECTOBJECT, "H")
class SelectObject(FixedRecord):
    object_index: int


@fixed_record(RecordType.SELECTPALETTE, "H")
class SelectPalette(FixedRecord):
    palette: int


@fixed_record(RecordType.SELECTCLIPREGION, "H")
class SelectClipRegion(FixedRecord):
    region: int


@fixed_record(RecordType.PAINTREGION, "H")
class PaintRegion(FixedRecord):
    region: int


@fixed_record(RecordType.INVERTREGION, "H")
class InvertRegion(FixedRecord):
    region: int


@fixed_record(RecordType.SETTEXTALIGN, "H")
class SetTextAlign(FixedRecord):
    alignment: int


@fixed_record(RecordType.SETBKCOLOR, "I")
class SetBkColor(FixedRecord):
    color: int


@fixed_record(RecordType.SETTEXTCOLOR, "I")
class SetTextColor(FixedRecord):
    color: int


@fixed_record(RecordType.SETMAPPERFLAGS, "I")
class SetMapperFlags(FixedRecord):
    flags: int


@fixed_record(RecordType.LINETO, "hh")
class LineTo(FixedRecord):
    y: int
    x: int


@fixed_record(RecordType.MOVETO, "hh")
class MoveTo(FixedRecord):
    y: int
    x: int


@fixed_record(RecordType.SETWINDOWORG, "hh")
class SetWindowOrg(FixedRecord):
    y: int
    x: int


@fixed_record(RecordType.SETWINDOWEXT, "hh")
class SetWindowExt(FixedRecord):
    y: int
    x: int


@fixed_record(RecordType.SETVIEWPORTORG, "hh")
class SetViewportOrg(FixedRecord):
    y: int
    x: int


@fixed_record(RecordType.SETVIEWPORTEXT, "hh")
class SetViewportExt(FixedRecord):
    y: int
    x: int


@fixed_record(RecordType.OFFSETWINDOWORG, "hh")
class OffsetWindowOrg(FixedRecord):
    y: int
    x: int


@fixed_record(RecordType.OFFSETVIEWPORTORG, "hh")
class OffsetViewportOrg(FixedRecord):
    y: int
    x: int


@fixed_record(RecordType.OFFSETCLIPRGN, "hh")
class OffsetClipRgn(FixedRecord):
    y: int
    x: int


@fixed_record(RecordType.SCALEWINDOWEXT, "hhhh")
class ScaleWindowExt(FixedRecord):
    y_denominator: int
    y_numerator: int
    x_denominator: int
    x_numerator: int


@fixed_record(RecordType.SCALEVIEWPORTEXT, "hhhh")
class ScaleViewportExt(FixedRecord):
    y_denominator: int
    y_numerator: int
    x_denominator: int
    x_numerator: int


@fixed_record(RecordType.EXCLUDECLIPRECT, "hhhh")
class ExcludeClipRect(FixedRecord):
    bottom: int
    right: int
    top: int
    left: int


@fixed_record(RecordType.INTERSECTCLIPRECT, "hhhh")
class IntersectClipRect(FixedRecord):
    bottom: int
    right: int
    top: int
    left: int


@fixed_record(RecordType.RECTANGLE, "hhhh")
class Rectangle(FixedRecord):
    bottom: int
    right: int
    top: int
    left: int


@fixed_record(RecordType.ELLIPSE, "hhhh")
class Ellipse(FixedRecord):
    bottom: int
    right: int
    top: int
    left: int


@fixed_record(RecordType.ARC, "hhhhhhhh")
class Arc(FixedRecord):
    end_y: int
    end_x: int
    start_y: int
    start_x: int
    bottom: int
    right: int
    top: int
    left: int


@fixed_record(RecordType.CHORD, "hhhhhhhh")
class Chord(FixedRecord):
    end_y: int
    end_x: int
    start_y: int
    start_x: int
    bottom: int
    right: int
    top: int
    left: int


@fixed_record(RecordType.PIE, "hhhhhhhh")
class Pie(FixedRecord):
    end_y: int
    end_x: int
    start_y: int
    start_x: int
    bottom: int
    right: int
    top: int
    left: int


@fixed_record(RecordType.ROUNDRECT, "hhhhhh")
class RoundRect(FixedRecord):
    ellipse_height: int
    ellipse_width: int
    bottom: int
    right: int
    top: int
    left: int


@fixed_record(RecordType.SETPIXEL, "Ihh")
class SetPixel(FixedRecord):
    color: int
    y: int
    x: int


@fixed_record(RecordType.FLOODFILL, "Ihh")
class FloodFill(FixedRecord):
    color: int
    y: int
    x: int


@fixed_record(RecordType.EXTFLOODFILL, "HIhh")
class ExtFloodFill(FixedRecord):
    mode: int
    color: int
    y: int
    x: int


@fixed_record(RecordType.PATBLT, "Ihhhh")
class PatBlt(FixedRecord):
    rop: int
    height: int
    width: int
    y: int
    x: int


@fixed_record(RecordType.FILLREGION, "HH")
class FillRegion(FixedRecord):
    region: int
    brush: int


@fixed_record(RecordType.FRAMEREGION, "HHhh")
class FrameRegion(FixedRecord):
    region: int
    brush: int
    height: int
    width: int


@fixed_record(RecordType.SETTEXTJUSTIFICATION, "HH")
class SetTextJustification(FixedRecord):
    break_count: int
    break_extra: int


@fixed_record(RecordType.CREATEPENINDIRECT, "HhhI")
class CreatePenIndirect(FixedRecord):
    style: int
    width: int
    unused_y: int
    color: int


@fixed_record(RecordType.CREATEBRUSHINDIRECT, "HIH")
class CreateBrushIndirect(FixedRecord):
    style: int
    color: int
    hatch: int


@register
@dataclass(frozen=True)
class SetLayout(FixedRecord):
    kind: ClassVar[RecordType] = RecordType.SETLAYOUT
    wire_layout: ClassVar[str] = "HH"
    fields: ClassVar[tuple[str, ...]] = (
        "layout",
        "reserved",
    )
    layout: int
    reserved: int | None = 0  # None when absent: playback needs only the layout.

    def payload(self) -> bytes:
        return super().payload() if self.reserved is not None else pack("H", self.layout)

    @classmethod
    def read(cls, reader: Reader, function: int) -> Self:
        if reader.remaining == 2:
            return cls(reader.unpack("H")[0], None, wire_function=function)
        return super().read(reader, function)
