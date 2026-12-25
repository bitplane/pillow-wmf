"""Records whose data has fixed fields. MS-EMFPLUS 2.3."""

from dataclasses import KW_ONLY

from .constants import RecordType
from .records import BIT13, COLOR_BRUSH, MODE, OBJECT_ID, Bits, FixedRecord, fixed_record

Rect = tuple[float, float, float, float]
Matrix = tuple[float, float, float, float, float, float]
COMBINE = Bits(8, 4)


@fixed_record(RecordType.ENDOFFILE)
class EndOfFile(FixedRecord): ...


@fixed_record(RecordType.GETDC)
class GetDC(FixedRecord): ...


@fixed_record(RecordType.MULTIFORMATSECTION)
class MultiFormatSection(FixedRecord): ...


@fixed_record(RecordType.MULTIFORMATEND)
class MultiFormatEnd(FixedRecord): ...


@fixed_record(RecordType.CLEAR, "I")
class Clear(FixedRecord):
    color: int


@fixed_record(RecordType.FILLREGION, "I", region=OBJECT_ID, color_brush=COLOR_BRUSH)
class FillRegion(FixedRecord):
    brush: int
    _: KW_ONLY
    region: int
    color_brush: bool = False


@fixed_record(RecordType.FILLPATH, "I", path=OBJECT_ID, color_brush=COLOR_BRUSH)
class FillPath(FixedRecord):
    brush: int
    _: KW_ONLY
    path: int
    color_brush: bool = False


@fixed_record(RecordType.DRAWPATH, "I", path=OBJECT_ID)
class DrawPath(FixedRecord):
    pen: int
    _: KW_ONLY
    path: int


# The specification names this record without defining it. GDI+ reads these
# indexes, of which 0xFFFFFFFF leaves one out, and never writes the record.
@fixed_record(RecordType.STROKEFILLPATH, "I I I", path=OBJECT_ID)
class StrokeFillPath(FixedRecord):
    pen: int
    brush: int
    effect: int
    _: KW_ONLY
    path: int


@fixed_record(RecordType.SETRENDERINGORIGIN, "i i")
class SetRenderingOrigin(FixedRecord):
    x: int
    y: int


# Metafiles of GDI+ 1.0 use the bit alone, later ones the mode alone.
@fixed_record(RecordType.SETANTIALIASMODE, anti_alias=Bits(0), mode=Bits(1, 4))
class SetAntiAliasMode(FixedRecord):
    _: KW_ONLY
    anti_alias: bool = False
    mode: int


@fixed_record(RecordType.SETTEXTRENDERINGHINT, hint=MODE)
class SetTextRenderingHint(FixedRecord):
    _: KW_ONLY
    hint: int


@fixed_record(RecordType.SETTEXTCONTRAST, contrast=Bits(0, 12))
class SetTextContrast(FixedRecord):
    _: KW_ONLY
    contrast: int


@fixed_record(RecordType.SETINTERPOLATIONMODE, mode=MODE)
class SetInterpolationMode(FixedRecord):
    _: KW_ONLY
    mode: int


@fixed_record(RecordType.SETPIXELOFFSETMODE, mode=MODE)
class SetPixelOffsetMode(FixedRecord):
    _: KW_ONLY
    mode: int


@fixed_record(RecordType.SETCOMPOSITINGMODE, mode=MODE)
class SetCompositingMode(FixedRecord):
    _: KW_ONLY
    mode: int


@fixed_record(RecordType.SETCOMPOSITINGQUALITY, quality=MODE)
class SetCompositingQuality(FixedRecord):
    _: KW_ONLY
    quality: int


@fixed_record(RecordType.SAVE, "I")
class Save(FixedRecord):
    stack_index: int


@fixed_record(RecordType.RESTORE, "I")
class Restore(FixedRecord):
    stack_index: int


# GDI+ keeps the unit in the low byte; the specification draws it in the high one.
@fixed_record(RecordType.BEGINCONTAINER, "4f 4f I", unit=MODE)
class BeginContainer(FixedRecord):
    destination: Rect
    source: Rect
    stack_index: int
    _: KW_ONLY
    unit: int


@fixed_record(RecordType.BEGINCONTAINERNOPARAMS, "I")
class BeginContainerNoParams(FixedRecord):
    stack_index: int


@fixed_record(RecordType.ENDCONTAINER, "I")
class EndContainer(FixedRecord):
    stack_index: int


@fixed_record(RecordType.SETWORLDTRANSFORM, "6f")
class SetWorldTransform(FixedRecord):
    matrix: Matrix


@fixed_record(RecordType.RESETWORLDTRANSFORM)
class ResetWorldTransform(FixedRecord): ...


@fixed_record(RecordType.MULTIPLYWORLDTRANSFORM, "6f", append=BIT13)
class MultiplyWorldTransform(FixedRecord):
    matrix: Matrix
    _: KW_ONLY
    append: bool = False


@fixed_record(RecordType.TRANSLATEWORLDTRANSFORM, "f f", append=BIT13)
class TranslateWorldTransform(FixedRecord):
    dx: float
    dy: float
    _: KW_ONLY
    append: bool = False


@fixed_record(RecordType.SCALEWORLDTRANSFORM, "f f", append=BIT13)
class ScaleWorldTransform(FixedRecord):
    sx: float
    sy: float
    _: KW_ONLY
    append: bool = False


@fixed_record(RecordType.ROTATEWORLDTRANSFORM, "f", append=BIT13)
class RotateWorldTransform(FixedRecord):
    angle: float
    _: KW_ONLY
    append: bool = False


@fixed_record(RecordType.SETPAGETRANSFORM, "f", unit=MODE)
class SetPageTransform(FixedRecord):
    scale: float
    _: KW_ONLY
    unit: int


@fixed_record(RecordType.RESETCLIP)
class ResetClip(FixedRecord): ...


@fixed_record(RecordType.SETCLIPRECT, "4f", combine=COMBINE)
class SetClipRect(FixedRecord):
    rect: Rect
    _: KW_ONLY
    combine: int


# The specification reserves bit 13. GDI+ then takes the path in device units.
@fixed_record(RecordType.SETCLIPPATH, path=OBJECT_ID, combine=COMBINE, device_units=BIT13)
class SetClipPath(FixedRecord):
    _: KW_ONLY
    path: int
    combine: int
    device_units: bool = False


@fixed_record(RecordType.SETCLIPREGION, region=OBJECT_ID, combine=COMBINE)
class SetClipRegion(FixedRecord):
    _: KW_ONLY
    region: int
    combine: int


@fixed_record(RecordType.OFFSETCLIP, "f f")
class OffsetClip(FixedRecord):
    dx: float
    dy: float
