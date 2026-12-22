"""Fixed-field records, declared as a table. Field order follows MS-WMF, not the GDI argument order."""

from dataclasses import dataclass
from typing import ClassVar

from .binary import Limits, Reader, pack
from .constants import RecordType
from .records import FixedRecord, define, register

POINT = ("y", "x")
RECT = ("bottom", "right", "top", "left")

# (class name, record type, struct layout, field names)
TABLE = (
    ("Eof", RecordType.EOF, "", ()),
    ("SaveDC", RecordType.SAVEDC, "", ()),
    ("RealizePalette", RecordType.REALIZEPALETTE, "", ()),
    ("SetRelAbs", RecordType.SETRELABS, "", ()),
    ("SetBkMode", RecordType.SETBKMODE, "H", ("mode",)),
    ("SetMapMode", RecordType.SETMAPMODE, "H", ("mode",)),
    ("SetROP2", RecordType.SETROP2, "H", ("mode",)),
    ("SetPolyFillMode", RecordType.SETPOLYFILLMODE, "H", ("mode",)),
    ("SetStretchBltMode", RecordType.SETSTRETCHBLTMODE, "H", ("mode",)),
    ("SetTextCharExtra", RecordType.SETTEXTCHAREXTRA, "H", ("extra",)),
    ("RestoreDC", RecordType.RESTOREDC, "h", ("saved_dc",)),
    ("ResizePalette", RecordType.RESIZEPALETTE, "H", ("count",)),
    ("DeleteObject", RecordType.DELETEOBJECT, "H", ("object_index",)),
    ("SelectObject", RecordType.SELECTOBJECT, "H", ("object_index",)),
    ("SelectPalette", RecordType.SELECTPALETTE, "H", ("palette",)),
    ("SelectClipRegion", RecordType.SELECTCLIPREGION, "H", ("region",)),
    ("PaintRegion", RecordType.PAINTREGION, "H", ("region",)),
    ("InvertRegion", RecordType.INVERTREGION, "H", ("region",)),
    ("SetTextAlign", RecordType.SETTEXTALIGN, "H", ("alignment",)),
    ("SetBkColor", RecordType.SETBKCOLOR, "I", ("color",)),
    ("SetTextColor", RecordType.SETTEXTCOLOR, "I", ("color",)),
    ("SetMapperFlags", RecordType.SETMAPPERFLAGS, "I", ("flags",)),
    ("LineTo", RecordType.LINETO, "hh", POINT),
    ("MoveTo", RecordType.MOVETO, "hh", POINT),
    ("SetWindowOrg", RecordType.SETWINDOWORG, "hh", POINT),
    ("SetWindowExt", RecordType.SETWINDOWEXT, "hh", POINT),
    ("SetViewportOrg", RecordType.SETVIEWPORTORG, "hh", POINT),
    ("SetViewportExt", RecordType.SETVIEWPORTEXT, "hh", POINT),
    ("OffsetWindowOrg", RecordType.OFFSETWINDOWORG, "hh", POINT),
    ("OffsetViewportOrg", RecordType.OFFSETVIEWPORTORG, "hh", POINT),
    ("OffsetClipRgn", RecordType.OFFSETCLIPRGN, "hh", POINT),
    (
        "ScaleWindowExt",
        RecordType.SCALEWINDOWEXT,
        "hhhh",
        ("y_denominator", "y_numerator", "x_denominator", "x_numerator"),
    ),
    (
        "ScaleViewportExt",
        RecordType.SCALEVIEWPORTEXT,
        "hhhh",
        ("y_denominator", "y_numerator", "x_denominator", "x_numerator"),
    ),
    ("ExcludeClipRect", RecordType.EXCLUDECLIPRECT, "hhhh", RECT),
    ("IntersectClipRect", RecordType.INTERSECTCLIPRECT, "hhhh", RECT),
    ("Rectangle", RecordType.RECTANGLE, "hhhh", RECT),
    ("Ellipse", RecordType.ELLIPSE, "hhhh", RECT),
    ("Arc", RecordType.ARC, "hhhhhhhh", ("end_y", "end_x", "start_y", "start_x", *RECT)),
    ("Chord", RecordType.CHORD, "hhhhhhhh", ("end_y", "end_x", "start_y", "start_x", *RECT)),
    ("Pie", RecordType.PIE, "hhhhhhhh", ("end_y", "end_x", "start_y", "start_x", *RECT)),
    ("RoundRect", RecordType.ROUNDRECT, "hhhhhh", ("ellipse_height", "ellipse_width", *RECT)),
    ("SetPixel", RecordType.SETPIXEL, "Ihh", ("color", *POINT)),
    ("FloodFill", RecordType.FLOODFILL, "Ihh", ("color", *POINT)),
    ("ExtFloodFill", RecordType.EXTFLOODFILL, "HIhh", ("mode", "color", *POINT)),
    ("PatBlt", RecordType.PATBLT, "Ihhhh", ("rop", "height", "width", *POINT)),
    ("FillRegion", RecordType.FILLREGION, "HH", ("region", "brush")),
    ("FrameRegion", RecordType.FRAMEREGION, "HHhh", ("region", "brush", "height", "width")),
    ("SetTextJustification", RecordType.SETTEXTJUSTIFICATION, "HH", ("break_count", "break_extra")),
    ("CreatePenIndirect", RecordType.CREATEPENINDIRECT, "HhhI", ("style", "width", "unused_y", "color")),
    ("CreateBrushIndirect", RecordType.CREATEBRUSHINDIRECT, "HIH", ("style", "color", "hatch")),
)

for _row in TABLE:
    globals()[_row[0]] = define(__name__, *_row)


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
    def read(cls, reader: Reader, function: int, limits: Limits):
        if reader.remaining == 2:
            return cls(reader.unpack("H")[0], None, wire_function=function)
        return super().read(reader, function, limits)
