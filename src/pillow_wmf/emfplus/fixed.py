"""Records whose data has fixed fields, declared as a table. MS-EMFPLUS 2.3."""

from .constants import RecordType as R
from .records import BIT13, COLOR_BRUSH, MODE, OBJECT_ID, Bits, define

MATRIX = "matrix:6f"
COMBINE = Bits(8, 4)

# (class name, record type, data fields, flag fields)
TABLE = (
    ("EndOfFile", R.ENDOFFILE, ""),
    ("GetDC", R.GETDC, ""),
    ("MultiFormatSection", R.MULTIFORMATSECTION, ""),
    ("MultiFormatEnd", R.MULTIFORMATEND, ""),
    ("Clear", R.CLEAR, "color:I"),
    ("FillRegion", R.FILLREGION, "brush:I", {"region": OBJECT_ID, "color_brush": COLOR_BRUSH}),
    ("FillPath", R.FILLPATH, "brush:I", {"path": OBJECT_ID, "color_brush": COLOR_BRUSH}),
    ("DrawPath", R.DRAWPATH, "pen:I", {"path": OBJECT_ID}),
    # The specification names this record without defining it. GDI+ reads these
    # indexes, of which 0xFFFFFFFF leaves one out, and never writes the record.
    ("StrokeFillPath", R.STROKEFILLPATH, "pen:I brush:I effect:I", {"path": OBJECT_ID}),
    ("SetRenderingOrigin", R.SETRENDERINGORIGIN, "x:i y:i"),
    # Metafiles of GDI+ 1.0 use the bit alone, later ones the mode alone.
    ("SetAntiAliasMode", R.SETANTIALIASMODE, "", {"anti_alias": Bits(0), "mode": Bits(1, 4)}),
    ("SetTextRenderingHint", R.SETTEXTRENDERINGHINT, "", {"hint": MODE}),
    ("SetTextContrast", R.SETTEXTCONTRAST, "", {"contrast": Bits(0, 12)}),
    ("SetInterpolationMode", R.SETINTERPOLATIONMODE, "", {"mode": MODE}),
    ("SetPixelOffsetMode", R.SETPIXELOFFSETMODE, "", {"mode": MODE}),
    ("SetCompositingMode", R.SETCOMPOSITINGMODE, "", {"mode": MODE}),
    ("SetCompositingQuality", R.SETCOMPOSITINGQUALITY, "", {"quality": MODE}),
    ("Save", R.SAVE, "stack_index:I"),
    ("Restore", R.RESTORE, "stack_index:I"),
    # GDI+ keeps the unit in the low byte; the specification draws it in the high one.
    ("BeginContainer", R.BEGINCONTAINER, "destination:4f source:4f stack_index:I", {"unit": MODE}),
    ("BeginContainerNoParams", R.BEGINCONTAINERNOPARAMS, "stack_index:I"),
    ("EndContainer", R.ENDCONTAINER, "stack_index:I"),
    ("SetWorldTransform", R.SETWORLDTRANSFORM, MATRIX),
    ("ResetWorldTransform", R.RESETWORLDTRANSFORM, ""),
    ("MultiplyWorldTransform", R.MULTIPLYWORLDTRANSFORM, MATRIX, {"append": BIT13}),
    ("TranslateWorldTransform", R.TRANSLATEWORLDTRANSFORM, "dx:f dy:f", {"append": BIT13}),
    ("ScaleWorldTransform", R.SCALEWORLDTRANSFORM, "sx:f sy:f", {"append": BIT13}),
    ("RotateWorldTransform", R.ROTATEWORLDTRANSFORM, "angle:f", {"append": BIT13}),
    ("SetPageTransform", R.SETPAGETRANSFORM, "scale:f", {"unit": MODE}),
    ("ResetClip", R.RESETCLIP, ""),
    ("SetClipRect", R.SETCLIPRECT, "rect:4f", {"combine": COMBINE}),
    # The specification reserves bit 13. GDI+ then takes the path in device units.
    ("SetClipPath", R.SETCLIPPATH, "", {"path": OBJECT_ID, "combine": COMBINE, "device_units": BIT13}),
    ("SetClipRegion", R.SETCLIPREGION, "", {"region": OBJECT_ID, "combine": COMBINE}),
    ("OffsetClip", R.OFFSETCLIP, "dx:f dy:f"),
)

for _row in TABLE:
    globals()[_row[0]] = define(__name__, *_row)

__all__ = [row[0] for row in TABLE]
