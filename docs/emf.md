# EMF support

`pillow_wmf.emf` reads and writes EMF files, and plays them as
`PlayEnhMetaFile` does on a Windows bitmap: this is `playback="gdi"`. EMF+
records in comments are ignored here; [emfplus.md](emfplus.md) covers the GDI+
modes.

The picture frame is fitted to the requested size on the reference device, a
display of 1024 × 768 pixels on 271 × 203 mm. What can't be drawn exactly
raises `UnsupportedOperation` with the reason.

## Fonts

`render()` and the Pillow plugin use a `SystemFontCollection` unless given other
`fonts`. A face the file asks for but the host lacks is replaced as Windows'
font mapper would, then by Liberation or DejaVu faces, then by the bundled
Liberation Sans. Each replacement is listed in `info["wmf_font_substitutions"]`
and logged as a warning. Text in a substitute isn't what Windows draws with the
original font.

A plain `FontCollection` draws only with the faces it was given and refuses
other text. The tests use one, with the fonts in
[`test/fonts`](../test/fonts/README.md).

## Recording

`emf.Recorder` takes the same GDI calls as the renderer and writes the records
that a Windows enhanced-metafile DC would write. The tests compare its output
with files that Windows recorded.

## Records

*Codec*: `typed` records decode into fields; `opaque` ones round-trip as bytes.
*Playback*: `full`, `partial` (see notes) or `no`. *References*: whether the
EMF compatibility fixtures exercise the record. `test_emf_coverage.py` checks
the codec and reference columns against the code and fixtures.

| Record | Codec | Playback | References | Notes |
| --- | --- | --- | --- | --- |
| `HEADER` | typed | full | yes | Frame fit, reference device and handle-table size. |
| `POLYBEZIER` | typed | full | yes |  |
| `POLYGON` | typed | full | yes |  |
| `POLYLINE` | typed | full | yes |  |
| `POLYBEZIERTO` | typed | full | yes |  |
| `POLYLINETO` | typed | full | yes |  |
| `POLYPOLYLINE` | typed | full | yes | Each figure is stroked separately. |
| `POLYPOLYGON` | typed | full | yes |  |
| `SETWINDOWEXTEX` | typed | full | yes | Folded into the playback world transform. |
| `SETWINDOWORGEX` | typed | full | yes | Folded into the playback world transform. |
| `SETVIEWPORTEXTEX` | typed | full | yes | Folded into the playback world transform. |
| `SETVIEWPORTORGEX` | typed | full | yes | Folded into the playback world transform. |
| `SETBRUSHORGEX` | typed | full | yes | Device-space origin for patterns and hatches. |
| `EOF` | typed | full | yes | Its palette is not applied. |
| `SETPIXELV` | typed | full | yes |  |
| `SETMAPPERFLAGS` | typed | full | yes | Font mapping; text is font-limited. |
| `SETMAPMODE` | typed | full | yes | Physical extents from the header millimetres. |
| `SETBKMODE` | typed | full | yes |  |
| `SETPOLYFILLMODE` | typed | full | yes | Values other than WINDING fill as ALTERNATE. |
| `SETROP2` | typed | full | yes | The low byte b selects mix ((b - 1) & 15) + 1, so 0 is R2_WHITE. |
| `SETSTRETCHBLTMODE` | typed | full | yes | Values outside 1-4 stretch as WHITEONBLACK. |
| `SETTEXTALIGN` | typed | full | yes |  |
| `SETCOLORADJUSTMENT` | typed | full | yes | Scaled HALFTONE copies; transfers under rotating transforms sample without it. |
| `SETTEXTCOLOR` | typed | full | yes |  |
| `SETBKCOLOR` | typed | full | yes |  |
| `OFFSETCLIPRGN` | typed | full | yes | Offsets scale through the world transform, ties rounding away from zero. |
| `MOVETOEX` | typed | full | yes |  |
| `SETMETARGN` | typed | full | yes |  |
| `EXCLUDECLIPRECT` | typed | full | yes |  |
| `INTERSECTCLIPRECT` | typed | full | yes |  |
| `SCALEVIEWPORTEXTEX` | typed | full | yes | 32-bit products and truncating division, as natively. |
| `SCALEWINDOWEXTEX` | typed | full | yes | As SCALEVIEWPORTEXTEX. |
| `SAVEDC` | typed | full | yes |  |
| `RESTOREDC` | typed | full | yes | Absolute levels are ignored natively. |
| `SETWORLDTRANSFORM` | typed | partial | yes | Rotations and shears cover all drawing, text included. |
| `MODIFYWORLDTRANSFORM` | typed | partial | yes | As SETWORLDTRANSFORM. |
| `SELECTOBJECT` | typed | full | yes | Stock brushes, pens, palette and fonts. |
| `CREATEPEN` | typed | full | yes |  |
| `CREATEBRUSHINDIRECT` | typed | full | yes |  |
| `DELETEOBJECT` | typed | full | yes |  |
| `ANGLEARC` | typed | full | yes | Sweeps of a full turn or more repeat the circle, eight times at most. |
| `ELLIPSE` | typed | full | yes |  |
| `RECTANGLE` | typed | full | yes |  |
| `ROUNDRECT` | typed | full | yes |  |
| `ARC` | typed | full | yes |  |
| `CHORD` | typed | full | yes |  |
| `PIE` | typed | full | yes |  |
| `SELECTPALETTE` | typed | full | yes | Including the stock default palette. |
| `CREATEPALETTE` | typed | full | yes |  |
| `SETPALETTEENTRIES` | typed | full | yes | Edits the named palette; other objects fail natively. |
| `RESIZEPALETTE` | typed | full | yes | As SETPALETTEENTRIES. |
| `REALIZEPALETTE` | typed | full | yes |  |
| `EXTFLOODFILL` | typed | full | yes |  |
| `LINETO` | typed | full | yes |  |
| `ARCTO` | typed | full | yes |  |
| `POLYDRAW` | typed | full | yes |  |
| `SETARCDIRECTION` | typed | full | yes | Clockwise figures are the y-mirror of counterclockwise ones; other values fail. |
| `SETMITERLIMIT` | typed | full | yes | Recorded as an integer; limits geometric miter joins. |
| `BEGINPATH` | typed | full | yes |  |
| `ENDPATH` | typed | full | yes |  |
| `CLOSEFIGURE` | typed | full | yes |  |
| `FILLPATH` | typed | full | yes |  |
| `STROKEANDFILLPATH` | typed | full | yes |  |
| `STROKEPATH` | typed | full | yes |  |
| `FLATTENPATH` | typed | full | yes |  |
| `WIDENPATH` | typed | full | yes | `CreatePen` styles widen as solid; cosmetic `ExtCreatePen` pens fail, keeping the path. |
| `SELECTCLIPPATH` | typed | full | yes | The path interior becomes a region by its fill coverage. |
| `ABORTPATH` | typed | full | yes |  |
| `COMMENT` | typed | partial | yes | GDIC multi-format comments play their embedded EMF; EMF+ plays only [as GDI+ draws it](emfplus.md#playback-modes). |
| `FILLRGN` | typed | full | yes | Region corners take the ceiling of their 28.4 position. |
| `FRAMERGN` | typed | full | yes | As FILLRGN. |
| `INVERTRGN` | typed | full | yes | As FILLRGN. |
| `PAINTRGN` | typed | full | yes | As FILLRGN. |
| `EXTSELECTCLIPRGN` | typed | full | yes |  |
| `BITBLT` | typed | full | yes |  |
| `STRETCHBLT` | typed | full | yes | As BITBLT. |
| `MASKBLT` | typed | full | yes | Per-pixel ROP3 from the mask; scaled transfers pad as their foreground ROP decides. |
| `PLGBLT` | typed | full | yes | A masked transfer keeps an identity source transform. |
| `SETDIBITSTODEVICE` | typed | full | yes | Scaled with the playback transform, partial and compressed bands included. |
| `STRETCHDIBITS` | typed | full | yes |  |
| `EXTCREATEFONTINDIRECTW` | typed | full | yes | Faces outside the supplied fonts are font-limited. |
| `EXTTEXTOUTA` | typed | partial | yes | The rectangle field is always read, as natively, whatever `ETO_NO_RECT` says. |
| `EXTTEXTOUTW` | typed | partial | yes | Unicode text or glyph indices; the rectangle field is always read. |
| `POLYBEZIER16` | typed | full | yes |  |
| `POLYGON16` | typed | full | yes |  |
| `POLYLINE16` | typed | full | yes |  |
| `POLYBEZIERTO16` | typed | full | yes |  |
| `POLYLINETO16` | typed | full | yes |  |
| `POLYPOLYLINE16` | typed | full | yes | As POLYPOLYLINE. |
| `POLYPOLYGON16` | typed | full | yes |  |
| `POLYDRAW16` | typed | full | yes |  |
| `CREATEMONOBRUSH` | typed | full | yes | Colours come from the text and background colours. |
| `CREATEDIBPATTERNBRUSHPT` | typed | full | yes |  |
| `EXTCREATEPEN` | typed | full | yes |  |
| `POLYTEXTOUTA` | typed | partial | yes | Each entry plays as ExtTextOut, always with its rectangle and advances. |
| `POLYTEXTOUTW` | typed | partial | yes | Each entry plays as ExtTextOut, always with its rectangle and advances. |
| `SETICMMODE` | typed | full | yes | No effect on a bitmap DC. |
| `CREATECOLORSPACE` | typed | full | yes | No effect on a bitmap DC. |
| `SETCOLORSPACE` | typed | full | yes | No effect on a bitmap DC. |
| `DELETECOLORSPACE` | typed | full | yes | No effect on a bitmap DC. |
| `GLSRECORD` | typed | full | yes | No effect on a bitmap DC. |
| `GLSBOUNDEDRECORD` | typed | full | yes | No effect on a bitmap DC. |
| `PIXELFORMAT` | typed | full | yes | No effect on a bitmap DC. |
| `DRAWESCAPE` | typed | full | yes | No effect on a bitmap DC. |
| `EXTESCAPE` | typed | full | yes | No effect on a bitmap DC. |
| `SMALLTEXTOUT` | typed | partial | yes | 8-bit characters widen to UTF-16 code units without a code page. |
| `FORCEUFIMAPPING` | typed | full | yes | No effect on shapes; font-limited. |
| `NAMEDESCAPE` | typed | full | yes | No effect on a bitmap DC. |
| `COLORCORRECTPALETTE` | typed | full | yes | No effect on a bitmap DC. |
| `SETICMPROFILEA` | typed | full | yes | No effect on a bitmap DC. |
| `SETICMPROFILEW` | typed | full | yes | No effect on a bitmap DC. |
| `ALPHABLEND` | typed | full | yes |  |
| `SETLAYOUT` | typed | full | yes |  |
| `TRANSPARENTBLT` | typed | full | yes | Stretches without combining samples, skipping the key colour. |
| `GRADIENTFILL` | typed | full | yes | Rectangle records reserve twelve bytes per mesh; without it native playback stops. |
| `SETLINKEDUFIS` | typed | full | yes | No effect on shapes; font-limited. |
| `SETTEXTJUSTIFICATION` | typed | full | yes | Spreads break extra over the run's break characters. |
| `COLORMATCHTOTARGETW` | typed | full | yes | `CS_ENABLE` without a profile name stops playback; otherwise no effect on a bitmap DC. |
| `CREATECOLORSPACEW` | typed | full | yes | No effect on a bitmap DC. |


## Gaps

Records marked `partial` above say what they lack. Other things GDI mode
refuses raise `UnsupportedOperation` with the reason; they are tracked in the
issues. A `SetDIBitsToDevice` of a zero-height DIB is drawn as nothing, where
Windows draws whatever its uninitialised buffer holds.
