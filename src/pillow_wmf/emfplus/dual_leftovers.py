"""What a program leaves behind on the device context on which the GDI records of a dual file draw after it."""

from collections.abc import Sequence
from dataclasses import dataclass, replace

from ..constants import ALTERNATE, LAYOUT_RTL, MM_ANISOTROPIC, MM_TEXT, R2_COPYPEN, RGN_COPY
from ..emf import RecordType
from ..emf.bitmaps import BitBlt
from ..emf.fixed import (
    AbortPath,
    ModifyWorldTransform,
    RestoreDC,
    SaveDC,
    SetBkColor,
    SetBrushOrgEx,
    SetColorAdjustment,
    SetICMMode,
    SetLayout,
    SetMapMode,
    SetROP2,
    SetTextColor,
    SetViewportOrgEx,
    SetWindowOrgEx,
)
from ..emf.records import Record, UnknownRecord
from ..emf.variable import ExtSelectClipRgn
from ..world import IDENTITY_TRANSFORM, MWT_IDENTITY, modified

ORIGIN = 0, 0
DEFAULT_MITER_LIMIT = 10
WHITE, BLACK = 0xFFFFFF, 0
NO_ADJUSTMENT = SetColorAdjustment(24, 0, 0, 10000, 10000, 10000, 0, 10000, 0, 0, 0, 0)
KEEP_DESTINATION = 0x00AA0029  # The raster operation that leaves everything as it is.
# By which GDI+ undoes what a program left, once each.
UNDOING = SetMapMode, SetViewportOrgEx, SetWindowOrgEx, SetROP2, ExtSelectClipRgn
# How many records at most make GDI find the bounds, before the last comment of a file of Windows.
CLOSING = 4 + len(UNDOING)


def closing_transfer(records: Sequence[Record]) -> BitBlt | None:
    """The transfer by which GDI finds the bounds, if the records are those of ``CLOSING`` and nothing else."""
    match records:
        case [SaveDC(), SetICMMode(), *undone, BitBlt(rop=rop) as transfer, RestoreDC()]:
            if rop == KEEP_DESTINATION and all(isinstance(record, UNDOING) for record in undone):
                return transfer
    return None


@dataclass(frozen=True, slots=True)
class Leftovers:
    mode: int = MM_TEXT
    viewport: tuple[int, int] = ORIGIN
    window: tuple[int, int] = ORIGIN
    rop: int = R2_COPYPEN
    clipped: bool = False
    # What GDI+ puts back when it has changed it.
    filling: int = ALTERNATE
    miter: int = DEFAULT_MITER_LIMIT
    text: int = BLACK
    paper: int = WHITE
    # What GDI+ does not notice, so that Windows' records after it draw something else.
    layout: int = 0
    world: tuple[float, ...] = IDENTITY_TRANSFORM
    path: bool = False
    brush_origin: tuple[int, int] = ORIGIN
    adjusted: bool = False  # The colours of bitmaps.
    confined: bool = False  # To a meta region, which only the program itself can undo.
    saved: "tuple[Leftovers, ...]" = ()

    def after(self, kind: RecordType, record: Record) -> "Leftovers":
        """What is left after one more record of the program."""
        if isinstance(record, UnknownRecord):  # Too short for what it says to be, so GDI doesn't play it.
            return self
        match kind:
            case RecordType.SAVEDC:
                return replace(self, saved=(*self.saved, self))
            case RecordType.RESTOREDC:
                level = record.saved_dc + (len(self.saved) if record.saved_dc < 0 else -1)
                return self.saved[level] if 0 <= level < len(self.saved) else self
            case RecordType.SETMAPMODE:
                return replace(self, mode=record.mode)
            case RecordType.SETVIEWPORTORGEX:
                return replace(self, viewport=(record.x, record.y))
            case RecordType.SETWINDOWORGEX:
                return replace(self, window=(record.x, record.y))
            case RecordType.SETROP2:
                return replace(self, rop=record.mode)
            case RecordType.SETPOLYFILLMODE:
                return replace(self, filling=record.mode)
            case RecordType.SETMITERLIMIT:
                return replace(self, miter=record.limit)
            case RecordType.SETTEXTCOLOR:
                return replace(self, text=record.color)
            case RecordType.SETBKCOLOR:
                return replace(self, paper=record.color)
            case RecordType.INTERSECTCLIPRECT | RecordType.EXCLUDECLIPRECT:
                return replace(self, clipped=True)
            case RecordType.EXTSELECTCLIPRGN:
                return replace(self, clipped=bool(record.region) or record.mode != RGN_COPY)
            case RecordType.SELECTCLIPPATH:
                return replace(self, clipped=True, path=False)
            case RecordType.SETMETARGN:
                return replace(self, clipped=False, confined=self.confined or self.clipped)
            case RecordType.SETLAYOUT:
                mirrored = record.layout & LAYOUT_RTL
                return replace(self, layout=record.layout, mode=MM_ANISOTROPIC if mirrored else self.mode)
            case RecordType.SETWORLDTRANSFORM:
                return replace(self, world=_transform(record))
            case RecordType.MODIFYWORLDTRANSFORM:
                return replace(self, world=modified(self.world, record.mode, _transform(record)) or self.world)
            case RecordType.BEGINPATH:
                return replace(self, path=True)
            case RecordType.ENDPATH | RecordType.ABORTPATH:
                return replace(self, path=False)
            case RecordType.SETCOLORADJUSTMENT:
                return replace(self, adjusted=True)
            case RecordType.SETBRUSHORGEX:
                return replace(self, brush_origin=(record.x, record.y))
        return self

    def undone(self, as_windows: bool, *, within: bool = False) -> list[Record]:
        """The records that undo it, which are only those of GDI+ for a file ``as_windows`` writes it.

        ``within`` a metafile that is drawn as an image, those of GDI+ leave its transform.
        """
        records: list[Record] = []
        if not as_windows:
            if self.path:
                records.append(AbortPath())
            if self.layout:
                records.append(SetLayout(0))
            if self.world != IDENTITY_TRANSFORM:
                records.append(ModifyWorldTransform(*IDENTITY_TRANSFORM, MWT_IDENTITY))
            if self.brush_origin != ORIGIN:
                records.append(SetBrushOrgEx(*ORIGIN))
            if self.adjusted:
                records.append(NO_ADJUSTMENT)
            if self.text != BLACK:
                records.append(SetTextColor(BLACK))
            if self.paper != WHITE:
                records.append(SetBkColor(WHITE))
        if self.mode != MM_TEXT and not within:
            records.append(SetMapMode(MM_TEXT))
        if self.viewport != ORIGIN and not within:
            records.append(SetViewportOrgEx(*ORIGIN))
        if self.window != ORIGIN and not within:
            records.append(SetWindowOrgEx(*ORIGIN))
        if self.rop != R2_COPYPEN:
            records.append(SetROP2(R2_COPYPEN))
        if self.clipped:
            records.append(ExtSelectClipRgn(RGN_COPY))
        return records


def _transform(record) -> tuple[float, ...]:
    return record.m11, record.m12, record.m21, record.m22, record.dx, record.dy
