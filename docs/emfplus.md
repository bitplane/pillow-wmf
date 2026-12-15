# EMF+ records

EMF files can carry EMF+ (GDI+) records in comments. `pillow_wmf.emfplus` draws
such files as GDI+ does, and reads, builds and writes the records. GDI ignores
them; how this library draws as GDI does is in [docs/emf.md](emf.md).

- [Playback](#playback): how to draw a file, what is missing, and which records
  play.
- [Reading](#reading), [Building](#building) and [Writing files](#writing-files):
  the record layer.
- [Differences from the specification](#differences-from-the-specification) and
  [What GDI+ accepts](#what-gdi-accepts).
- How GDI+ draws: [Arithmetic](#arithmetic), [Coordinates](#coordinates),
  [Clips and regions](#clips-and-regions), [Shapes](#shapes), [Brushes](#brushes),
  [Images](#images) and [Text](#text).
- [Modules](#modules), [Limits](#limits), [Native references](#native-references)
  and [Tests](#tests).

The published format is [MS-EMFPLUS](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-emfplus/).
Where it is ambiguous, or GDI+ reads or writes something else, the package
follows GDI+. The rules of drawing are read from GDI+'s code. The fixtures check
them, so a rule counts as confirmed only where a [reference](#native-references)
shows it.

## Playback

Windows has several ways to draw a metafile, with different results. Choose the
mode by the program whose picture you want:

| Mode | The picture of a program that |
| --- | --- |
| `"gdi"` | Uses GDI alone, and so `PlayEnhMetaFile` or `PlayMetaFile` |
| `"gdi+window"` | Draws the file in a window with GDI+, as .NET's `Graphics.DrawImage` in a `Paint` event |
| `"gdi+"` | Draws the file on a bitmap with GDI+, as .NET's `Graphics.FromImage(bitmap)` to convert it |

For an EMF they differ in the records that play, and in what GDI's find:

| Mode | EMF+ records | GDI records | GDI draws on |
| --- | --- | --- | --- |
| `"gdi"` | Ignored | All | The picture |
| `"gdi+window"` | All | After `GetDC`; all in a file without EMF+ | [The picture](#gdi-records-in-a-window) |
| `"gdi+"` | All | The same | [A bitmap of its own](#gdi-records-on-a-bitmap) |

The last two mostly differ where a file leaves smoothed text to GDI, which has dark
edges with `"gdi+"`, and in raster operations.

Both match GDI+ started as version 1, which `GdiplusStartup` asks for by default
and which .NET Framework, .NET Core 3 and most other programs use. .NET 5 and later
start version 2. That version anti-aliases the edges of images in the smoothing
modes that ask for it, guesses the frame of a WMF without bounds from the window
that the file sets, and can blend and scale with [other code](#arithmetic), so the
pictures of those programs can differ. Matching version 2 would take a playback
mode of its own.

A WMF without valid placeable bounds becomes an EMF before GDI+ draws it, as on a
display of 1024 x 768 pixels on 271 x 203 mm: see [WMF files](#wmf-files). Windows
records that conversion on the display it runs on, so on another display the
picture can come out differently.

Without a mode, `render` and `load` choose one by the file:

- An EMF with an [EMF+ header](#which-records-play) plays as `"gdi+"`.
- If something in it is [missing](#what-is-missing) and it is a dual file, which
  carries a GDI drawing beside its EMF+ records, that plays as `"gdi"` instead.
  `info["wmf_fallback"]` then says what was missing, and `info["wmf_playback"]` is
  `"gdi"`. A file with EMF+ alone raises. A dual file without any GDI records
  then draws nothing, and `info["wmf_warning"]` says so, as it does whenever
  `"gdi"` plays such a file.
- Every other file plays as `"gdi"`, which places and draws it as `PlayEnhMetaFile`
  and `PlayMetaFile` do.

```python
from PIL import Image
from pillow_wmf import render

picture = render(data, (640, 480), playback="gdi+")

with Image.open("drawing.emf") as image:
    image.load(playback="gdi+window", size=(640, 480))
    print(image.info["wmf_playback"])  # "gdi+window"
```

The GDI+ modes matter even for a file without EMF+, since GDI+ changes
[GDI records](#changes-to-gdi-records) and places the picture
[differently](#placement). [WMF files](#wmf-files) play in every mode too. If the
drawing leaves a bitmap translucent, `info["wmf_alpha"]` holds its opacity; see
[Compositing](#compositing). A window has none.

Both functions raise if anything cannot be drawn exactly: `render`
`UnsupportedOperation`, and Pillow `OSError`. `emfplus.play` draws what it can and
returns an `Omission` for the rest. That of an EMF+ record has the index of the
comment that the record is in. It draws on a `Graphics` as on a bitmap, and on a
`WindowGraphics` as in a window:

```python
from pillow_wmf import SystemFontCollection, emf
from pillow_wmf.emfplus import Graphics, play

graphics = Graphics(640, 480, fonts=SystemFontCollection())
omissions = play(emf.Metafile.from_bytes(data), graphics)
graphics.image.save("drawing.png")
```

`play` takes an `emf.Metafile`, a `wmf.Metafile`, or the bytes of either kind of
file, and plays a WMF as `emfplus.play_wmf` does, which takes a WMF's bytes or its
`wmf.Metafile`. Anything else raises `TypeError`. Both take the target rectangle
in pixels as `rect`, for a metafile within a picture. For a turned or mirrored one, put the file into an
[image record](#metafiles).

### What is missing

These are omissions, each with its reason:

| Drawing | Omitted |
| --- | --- |
| [Image files](#formats), also in a texture | Kinds whose pixels are not known to be those of Windows |
| [Effects](#effects) | Red eyes in a mostly black area |
| [Text](#text) | With a font that the collection cannot supply or replace, and with upright characters in vertical text in a simulated bold italic fitted to the grid |
| [`DrawString`](#strings) | The strings listed below |
| [Metafiles](#metafiles) in an image record | Those in which something else is missing |
| GDI records | What [GDI's own playback](emf.md) omits |

A string is left out as a whole if it has any of these:

- the scripts of India in fonts with a GPOS table but no GSUB table for them;
- a line that ends inside a word of Thai or Lao, or before one of more than one
  consonant, which GDI+ breaks with Uniscribe's dictionary;
- upright characters in a simulated bold italic fitted to the grid, marks on them
  that GPOS has no anchors for, and their cursive joins and marks from right to left;
- in Hangul, tone marks, and marks on a hyphen or dash that more text follows in the
  same run.

A record that fills and strokes, such as `StrokeFillPath`, is drawn whole or not
at all. So is a metafile that an image record plays.

Smoothed text and text in fonts with instructions only look right, and are
[not exact](#text). Everything else is meant to give GDI+'s pixels.

### Which records play

- A file plays as EMF+ if `validation.file_header` finds its header, whether
  it is dual or not. Its GDI records are passed over: a dual file's are a
  second picture of the same drawing, for GDI.
- After a `GetDC` record GDI records play, until the next comment with the
  EMF+ identifier, even an empty one. Records after `GetDC` in its own comment
  still play as EMF+ first.
- Records that were passed over leave nothing behind, such as objects or
  mapping. What the records after one `GetDC` select or set is still there
  after the next.
- A file without an EMF+ header plays all its GDI records, and none of its EMF+
  comments.
- A drawing record uses the object in the slot it names. If that is empty or
  has another type, it uses the default object of the type, which an object
  record with the identifier 0xFF sets. Without one the record has no effect.
  An object that GDI+ refuses empties its slot.
- `Comment` records draw nothing, whatever is in them.
- Nothing plays after a `MultiFormatStart` with a whole list of versions but
  the GDI records after a `GetDC`. GDI+ chooses a section by its version, but
  then skips all records until that section begins, and with them the record
  that begins it. Sections without a start have no effect.
- Playback ends at an EMF+ record with wrong sizes, and at a malformed GDI
  record that GDI gets to see. What was drawn stays. Windows reports failure.

### Placement

`DrawImage` maps a source rectangle of the metafile onto the destination. Its
origin and size are those of the EMF header's frame in pixels of the header's
device, with one pixel added to the width and the height. One pixel is then
taken off the width and height of both rectangles. A frame that is *f* pixels
wide thus has the scale (*width* - 1) / *f* on a bitmap of *width* pixels, and
its left edge is at 0. GDI+ computes this transform from three corners of the
rectangles, with the sizes of both axes in every product. The rounding of one
axis therefore depends on the other. `PlayEnhMetaFile` fits the frame in another way, so GDI
and GDI+ place the same file differently.

GDI records get the same scale: GDI+ gives GDI the bitmap less one row and
column as the rectangle for the frame. With coordinates rounded by GDI, they
still need not meet EMF+ drawing at the same coordinates.

The resolution in the EMF+ header does not affect the placement. It sets the
size of [page units](#page-units), in pixels of the frame.

### GDI records on a bitmap

A bitmap of GDI+ has no device context, so GDI draws the records on a second
bitmap of the same size. That is filled with the colour (13, 11, 12) before the
first GDI record after a `GetDC`. At the next EMF+ comment, or the end, every
pixel with another colour is copied to the picture. Therefore:

- GDI does not see the picture. Raster operations, smoothed text and
  `AlphaBlend` combine with the colour (13, 11, 12) instead, so that smoothed
  text without an opaque background of its own has a dark edge. How much of an
  edge pixel a smoothed glyph covers is
  [not exact](emf.md#text), as in GDI's own playback.
- Drawing in exactly that colour is lost, and uncovers the picture.
- The EMF+ clip, transform and modes have no effect on GDI records.

GDI gets the destination less its last row and column to fit the frame to
(see [Placement](#placement)), and the whole destination as its clip. A
destination one pixel wide or high draws nothing.

### GDI records in a window

A window has a device context, and GDI+ lends that to GDI. Records therefore draw
on the picture itself: raster operations, smoothed text and `AlphaBlend` combine with
what is there, and no colour is lost. The destination, the clip, the changes to
records and all EMF+ drawing are as on a bitmap. The same holds for any device
context with 32 bits to a pixel, such as one in memory.

Such a picture has no opacity. A translucent `Clear` or `SourceCopy` stores the
colour with its opacity multiplied in, which is that colour over black; on a bitmap
it makes the [bitmap translucent](#compositing).

A metafile in an image record that GDI+ [plays on a bitmap](#metafiles), as it does
with mirrored ones, has that bitmap here too.

### Changes to GDI records

GDI+ passes most records on to GDI, which plays them as `PlayEnhMetaFile`
does. These it changes first, or carries out with other calls:

| Record | GDI+ |
| --- | --- |
| `Rectangle` | Draws the polygon of the four corners |
| `CreatePen` | Creates an extended pen, so that wide pens keep their dashes. A pen at most one pixel wide is cosmetic, any other geometric. Every pen is cosmetic under a transform that GDI cannot invert in its 28.4 units |
| `ExtCreatePen` | A pen at most one pixel wide becomes cosmetic, and keeps only its line style. With a hatch or a pattern it cannot be created |
| Fonts | Only TrueType faces, also for the stock fonts and the initial font |
| Colours | Always RGB. A palette index is looked up in the selected palette when the record plays, as are those of bitmaps and pattern brushes |
| `SelectPalette`, `RealizePalette` | Not passed on |
| `RestoreDC` | An absolute level restores the last one saved, and a level that was never saved the first |
| `BitBlt`, `StretchBlt`, `StretchDIBits` | With a source bitmap, see below. Any operation 0xAAxxxx is skipped |

Whether a pen is at most a pixel wide is measured over 128 pixels of a row,
with the transform at its creation.

A transfer with a source bitmap becomes a `StretchDIBits` in `HALFTONE` mode
for `SRCCOPY`, else in `COLORONCOLOR`; the mode stays selected. The source
rectangle is first cut to the bitmap, while the destination keeps its size, so
that a rectangle beyond the bitmap is stretched. `BitBlt` gives the row of the
source rectangle as it is, though `StretchDIBits` counts from the last row of
a bottom-up bitmap: part of a bitmap comes from the wrong rows. `StretchBlt`
does not have this error. The bitmap must have a header of at least 40 bytes
and one plane, and all its bits in the record.

If the size of the source rectangle is not that of the destination in pixels,
GDI+ draws the bitmap as an [image](#images) on one of 24 bits in the final
size, which GDI then gets (`dib_scaling`). Both edges of the source rectangle
lose a pixel for that, and what lies beyond the bitmap mirrors it. An average
of many pixels can come to slightly less than full opacity and is then darker,
since a bitmap without opacity stores colours with theirs multiplied in. The mode is
the interpolation mode that the target has before the file plays, so
`BILINEAR`; for a metafile in a file it is the mode of the outer one. GDI
scales the bitmap instead if that is `NEAREST_NEIGHBOR`, if the source has one
row or column, the result more than 0x7FFFFF pixels, or the bitmap runs of
four bits, runs of eight bits that reach beyond the last row, or unusual masks,
and if a monochrome bitmap has another operation than `SRCCOPY`. Runs of
eight bits are read from top to bottom too; what they leave out has the
index 0, and what reaches beyond a row is cut off. A `StretchDIBits` of such
runs without any bits draws nothing. `AlphaBlend`,
`TransparentBlt`, `MaskBlt`, `PlgBlt` and `SetDIBitsToDevice` are always
GDI's.

### WMF files

GDI+ draws a WMF in one of two ways, for which `emfplus.play_wmf` takes the
bytes of the whole file.

**With valid placeable bounds**, the bounds fill the destination, all of it,
and the records play one by one on what GDI draws on in the mode. Valid means a correct checksum, and neither width nor height zero; reversed bounds
are put in order. An embedded EMF is ignored. The records reach GDI with other
changes than those of an EMF:

| Record | GDI+ |
| --- | --- |
| `SetWindowExt` | Sets the window origin to zero first, unless the file has set one |
| `SetViewportOrg`, `SetViewportExt` | The first of each have no effect: the viewport they make stands for the destination. Later ones are moved and scaled with it |
| `Rectangle`, pens | Not changed, so that wide pens are solid |
| Fonts, colours, palettes, `RestoreDC` | As in an EMF |
| `CreatePatternBrush` | Solid black, unless its bitmap is monochrome |
| `DibCreatePatternBrush` | With a bitmap whose data does not fit the record there is no object, and the next one takes its number |
| `DibBitBlt`, `DibStretchBlt`, `StretchDib` | As in an EMF, but with the right rows. A black and white bitmap goes to GDI at any scale. Without a header of 40 bytes, the first two end the playback |
| `RealizePalette`, and any unusual function word | Dropped |

GDI+ takes a bitmap of 16 or 32 bits with a header of 40 bytes to have three
masks after it, even if its format has none. The bitmap then seems too long for
its record, and nothing is drawn.

**Without such bounds** the file becomes an EMF first, which then plays like
any other, pens and rectangles included:

- An EMF in the file's first comments, as `GetWinMetaFileBits` embeds it, is
  used if the words of the file add up to zero and the first comment has no
  flags.
- Otherwise GDI records the file on the display. The frame is the box of what
  is drawn, so that the drawing fills the destination. A window that the file
  sets stands for the whole display. It scales the recording, and the frame
  with it, but does not place the drawing.

The recording depends on the display. `DisplayRecorder` assumes
`REFERENCE_DEVICE`, 1024 x 768 pixels on 271 x 203 mm. Omissions in drawing the
EMF have the index of the EMF's record. An empty file without bounds is an
error, as in GDI+.

## Reading

```python
from pillow_wmf import emf, emfplus

metafile = emf.Metafile.from_bytes(data)
assembler = emfplus.ObjectAssembler()  # One for the whole file.
for index, payload in emfplus.payloads(metafile):
    for part in payload.records:
        record = assembler.add(part)  # None until a split object is whole.
        if isinstance(record, emfplus.system.Object):
            print(record.object_id, record.decode())
        elif isinstance(record, emfplus.drawing.DrawLines):
            print(record.pen, record.points.coordinates)
```

- `Payload.from_bytes` takes the data of an EMF comment, identifier included,
  and `to_bytes` returns the same bytes. The EMF codec keeps
  `variable.Comment` opaque.
- A record has its fields by name, the parts of its flags word among them.
  `flags` is the whole word and `reserved_flags` the bits without a known
  meaning. `trailing` holds bytes after the last field.
- A record of an unknown type, or whose data does not fit its fields, is an
  `UnknownRecord`. `decode_record` also leaves one opaque if its fields could
  not reproduce its bytes; `interpret_record` returns the fields that playback
  reads even then. `Object.decode` and `Object.interpret` do the same for
  objects, with `UnknownObject`.

`RECORD_CLASSES` maps every record type from 0x4001 to 0x403A to its class,
and `OBJECT_CLASSES` every object type.

Some values have several encodings, and those objects keep the one in the file:

- `Points` holds float, 16-bit or relative points; `coordinates` is the
  decoded view. `Points.floats`, `integers` and `relative` choose an encoding,
  and `compact` the smallest exact one.
- `PathTypes` holds plain or run-length point types, with the view `values`.
- `Region.nodes` is the tree in file order, each combination before its left
  and right sides. `Region.evaluate` folds it. Neither recurses, since
  repeated clipping makes trees thousands of levels deep.
- `Bitmap.data` is raw pixels or an image file, and `MetafileImage.data` a
  metafile that `metafile()` decodes, one level at a time.

## Building

```python
from pillow_wmf import emf, emfplus
from pillow_wmf.emfplus import Payload, Points, fixed, system
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import LineJoin, UnitType
from pillow_wmf.emfplus.drawing import DrawLines, FillRects
from pillow_wmf.emfplus.pens import Pen

pen = Pen(3.0, SolidBrush(0xFF000000), UnitType.PIXEL, join=LineJoin.ROUND)
drawing = Payload(
    (
        *system.Object.create(0, pen).split(),
        FillRects(0xFFFF0000, ((10, 10, 50, 40),), compressed=True, color_brush=True),
        DrawLines(Points.compact([(0, 0), (60, 60), (0, 60)]), pen=0, closed=True),
        fixed.EndOfFile(),
    )
)
header = Payload((system.Header(dual=False),))
comments = [emf.variable.Comment(payload.to_bytes()) for payload in (header, drawing)]
metafile = emf.Metafile.build(comments, bounds=(0, 0, 99, 99), frame=(0, 0, 2645, 2645))
```

Fields in flags are keyword arguments, and colours are 0xAARRGGBB integers.
Padding defaults to zeros. `Object.split` divides an object that a comment
cannot hold as GDI+ does; give each part a comment of its own.

## Writing files

`Writer` builds a whole EMF file. It writes the header and end-of-file records
and groups the others into comments as GDI+'s recorder does:

```python
from pillow_wmf import emf
from pillow_wmf.emfplus import Writer, fixed
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.drawing import FillEllipse, FillRects
from pillow_wmf.mapping import ReferenceDevice

writer = Writer(dual=True)  # Without dual, the file is EMF+ only.
brush = writer.define(0, SolidBrush(0x8000FF00))
writer.add(
    fixed.TranslateWorldTransform(5.0, 5.0),
    FillRects(0xFFFF0000, ((10, 10, 50, 40),), compressed=True, color_brush=True),
)
writer.gdi(emf.fixed.Rectangle(15, 15, 65, 55))  # What GDI draws instead.
writer.add(FillEllipse(brush, (40, 40, 60, 60)))
writer.gdi(emf.fixed.Ellipse(45, 45, 105, 105))
metafile = writer.metafile(
    bounds=(0, 0, 127, 127),
    frame=(0, 0, 3175, 3175),
    device=ReferenceDevice((1280, 1024), (320, 256)),
)
data = metafile.to_bytes()
```

- A comment holds at most 0xFDFC bytes of records. One that does not fit
  starts the next comment, and an object larger than that is split. Only
  objects can be.
- The header, a `GetDC` and the last record before the end of the file end
  their comments. In a dual file so does every drawing record, so that its GDI
  fallback follows it directly.
- `gdi` appends EMF records, which GDI+ skips. `get_dc` writes `GetDC` before
  them, and then GDI+ plays them too, up to the next EMF+ comment.
- GDI+'s recorder also writes a `BITBLT` without effect before the end of the
  file, to give GDI the bounds. The writer does not.

## Split objects

An object too large for one comment is divided over several `Object` records.
Each part has the `continued` flag and starts with the size of the whole.
`ObjectAssembler` follows GDI+:

- The object is complete when that many bytes have arrived. Whether the last
  part has the flag does not matter, and surplus bytes are lost.
- Other records between the parts play as usual. The object appears in the
  place of its last part.
- An `Object` record with another identifier or type loses itself and the
  parts before it. So does a part that holds at least as much as the size it
  declares.

## Differences from the specification

| Subject | Specification | GDI+ |
| --- | --- | --- |
| Relative coordinates | Diagrams show a clear high bit for the 7-bit form | A set high bit marks the 7-bit form. Sums wrap at 16 bits |
| Path point types | Run-length encoded with relative points, as pairs of bytes | Flag 0x1000 of their own. One byte is a type, or with bit 6 a run of up to 63 line or, with bit 7, Bezier points |
| Path flags | Two flags | 0x2000 is the winding fill mode |
| Relative points in paths | Types follow directly | Points are padded to a DWORD first |
| `FillPolygon` | No fill mode | 0x2000 is the winding fill mode, as in `FillClosedCurve` |
| `DrawCurve` | No relative points | Accepts them |
| `SetClipPath` | Bit 0x2000 reserved | The path is in device units |
| `BeginContainer` | Page unit in the high byte of the flags | In the low byte |
| `SetAntiAliasMode` | Seven bits of mode | Four bits. Files of version 1.0 use the low bit alone |
| `SetCompositingQuality` | 1 (default) to 5 | 0 (default) to 4, as in the GDI+ API |
| `Comment` flags | Arbitrary, 0 to 3 | The number of padding bytes |
| Last part of an object | Never has the continuation flag | Has it; the total size decides |
| `StrokeFillPath` | Named, not defined | Pen, brush and effect indexes; the path is in the flags |
| Multi-format records | Reserved | A list of versions starts them, and [none of the sections plays](#which-records-play) |
| `SetTSGraphics` | 36 bytes and a palette object | A DWORD of flags first, and a 256-byte palette map |
| `SetTSClip` | Uncompressed rectangles of 8 bytes; top relative to the previous top | 16 bytes; top relative to the previous bottom |
| `PixelFormat64bppPARGB` | 0x001A400E | 0x001C400E; the published value is refused |
| Bitmap stride | Bytes between rows | Ignored: rows are packed to DWORDs |
| Placeable WMF image | Size of the metafile data | Excludes the 24-byte placeable structure before the data |
| WMF image without that structure | Type 1 | Refused, as GDI+ reads every type but 2 as an EMF |
| Texture brush image | Optional | Required, and a bitmap |
| Record size | A multiple of 4 | Any size; the next record follows directly |

GDI+ never writes `StrokeFillPath`, the multi-format records or the
terminal-server records.

## What GDI+ accepts

`emfplus.validation` states GDI+'s checks for a player to apply. It does not
change what decodes.

- An envelope whose size is below 12, exceeds the comment or is not its data
  size plus 12 ends the playback of the metafile. `Payload.valid` is then
  false. Fewer than 12 bytes after the last record are ignored.
- A record that is too short, or that `accepted` refuses, has no effect.
  Surplus bytes are always ignored. Files in use have such records, for
  example `SetPageTransform` without its scale.
- An object that `object_accepted` refuses leaves its slot empty. The table
  has 64 slots. An object with identifier 0xFF instead becomes the default of
  its type, which stands in for an empty slot or one of the wrong type; without
  it the record has no effect. Index 0xFFFFFFFF means no object at all.
- An effect whose parameters `effect_accepted` refuses still applies, with
  defaults for some or all of them: see [Effects](#effects).
- `file_header` returns the header that makes GDI+ play a file as EMF+.

Pass these functions an interpreted record or object, since they take an
opaque one as malformed. Whether GDI+ can decode a compressed image, find a
font or play an embedded metafile is not checked.

## Arithmetic

GDI+ computes in single precision and rounds every operation towards minus
infinity, not to the nearest value. `single` does the same. Points that are
placed exactly between two pixels depend on it: nine steps of 7/9 come to
slightly less than 7. Signs and the order of operations therefore matter, and
a caller that builds a `Matrix` must use the functions of `single` as well.
Two images at the same place can have different pixels if their transforms were
calculated in another order.

The placement of a file follows the same rule. A frame of 127 pixels on a
bitmap of 128 has the scale 1 - 2^-23 and an offset just below 2^-17, not an
identity. That it is below shows: adding it and taking it off again loses more.

The [filters of images](#steps) have integer weights.

GDI+ also has variants of the code for images and blending for newer processors,
which round differently. It selects them only if it was started as version 2, and
then by the configuration of Windows. On the Windows that makes the references,
both versions draw the same pixels for the image fixtures. Only `codecs`,
`decoders` and `bmp-offsets` were not compared. A version of the [effects](#effects) for MMX
exists as well, but the 64-bit library never selects it.

## Coordinates

`coordinates.Coordinates` holds the transforms in force, and its `matrix` maps
the coordinates of a record to pixels of the target. It is a value: each
transform record gives a new one. A player state has it as
`State.coordinates`, and everything that depends on the transform, such as
shapes, clips and images, uses its `matrix` at that moment.

A point goes through these steps:

1. The world transform.
2. The page: the scale and unit of `SetPageTransform`, in pixels.
3. Minus half a pixel on both axes in the pixel offset modes `HIGH_QUALITY` and
   `HALF`. Every other number shifts nothing.
4. The container. Its matrix contains steps 1 to 3 of the state that it began
   in, and that state's container. The outermost container is the metafile's
   [placement](#placement).

An offset of half a pixel outside a container therefore stays within it, and one
set within it is scaled and turned with it.

### Page units

The resolution in the EMF+ header, not that of the target, gives units their
size, separately for both axes. The `DISPLAY` unit, which every file starts
with, is a pixel if the header says that the device is a display, and then the
page's scale does not apply. On another device it is 1/100 inch.

Pens in physical units use the horizontal resolution on both axes. The page and
the world transform apply only to pens in world units.

### World transform

A record applies its change before the transform there is, or with `append`
after it. If the result has no inverse, GDI+ keeps the old transform. Numbers
that are not finite count as that too. `TranslateWorldTransform` is the
exception: it is never checked, so an infinite offset makes everything
invisible until the transform is set or reset. Multiplications cannot repair
it, since their result has no inverse either.

The determinant is calculated in single precision. One too large for that
passes the check, and a matrix whose determinant comes to zero does not.

`SetPageTransform` has no effect with a unit out of its range, or with a scale
below 1e-9 or above 1e9. It accepts a scale that is not a number, with which
nothing is drawn.

Angles are in degrees, clockwise on the picture. Sines and cosines are rounded
down like everything else, so quarter turns are not exact. GDI+ takes a matrix
for the identity, or for a scale without a rotation, if it differs by less than
0.0006. Shapes then leave out the parts of the transform that this neglects, and
a container of this kind is left out altogether.

`SetTSGraphics` sets the smoothing, compositing, text, interpolation and pixel
offset modes, the rendering origin of [hatches](#hatches), and a matrix straight to
pixels of the target in place of all steps. The next record that changes the world
transform, the page or the pixel offset mode brings the others back. Its palette
is for targets that have one.

### Containers

`BeginContainerNoParams` keeps the coordinates of the page: one pixel of the
container's page is one of the outer page. `BeginContainer` fits its source
rectangle, in the unit of its flags, into its destination rectangle, in world
coordinates outside. A number that is no unit stands for 1/100 inch. Nothing
begins if the source has no width or height.

A container starts with the identity, a page in `DISPLAY` units and the default
of every mode. It keeps the rendering origin. It also keeps the
[clip](#clips-and-regions), which no record within it can extend.

### Saved states

`Save` and both kinds of container put the state on one stack. Their index
refers to it through a table:

- An index stands for the last state saved with it, by `Save` or a container.
- `Restore` finds only those of `Save`, and `EndContainer` only those of
  containers. The index stands for nothing afterwards, whether or not a state
  was found.
- Restoring a state discards all later ones, containers included.
- A container that does not begin still takes its index.
- The table has 16 entries. An index less than 16 beyond its end makes it 16
  entries longer. A state saved with a higher one cannot be restored by it.

## Clips and regions

A clip is a set of whole pixels in every smoothing mode. GDI+ finds the
coverage of each pixel first, and then leaves out the pixels outside the clip.
`State.clip` is the `clipping.Clipping` in force, a value like `Coordinates`:
each clip record gives a new one.

```python
from pillow_wmf.emfplus.areas import Area
from pillow_wmf.emfplus.clipping import Clipping, region_area
from pillow_wmf.emfplus.constants import CombineMode
from pillow_wmf.emfplus.single import Matrix

clip = Clipping.within(Area((0, 0, 128, 128)))  # The target.
clip = clip.set_rectangle((10.0, 10.0, 50.0, 40.0), CombineMode.REPLACE, matrix)
clip = clip.set_path(path, CombineMode.EXCLUDE, matrix)
left, top, right, bottom = clip.area.box
for start, end in clip.area.runs(y, left, right):
    ...  # Draw pixels start to end - 1 of row y.

pixels = region_area(region, matrix, clip.area.box)  # Of a region object.
```

`Clipping.area` is all that drawing needs, whatever it draws. `box` is the box
around the clip, and `runs` gives the parts of a row that are inside. `clip`
does the same for a sequence of spans, and keeps what follows the end of a span,
such as its coverage. Shapes get the area with their
[`Stage`](#shapes) instead, as it decides how thin lines go.

### From shapes to pixels

- A record transforms its shape to pixels with the transform at that moment.
  Later changes of the transform do not move the clip. `SetClipPath` with bit
  0x2000 takes the path in pixels of the target.
- The sides of a rectangle round to the nearest sixteenth of a pixel, and then
  up to a pixel, like those of a filled one.
- A path rounds its points to the nearest sixteenth if it has only straight
  sides. The points of a path with curves go up to the next sixteenth, as in a
  fill. Otherwise the pixels inside are those of a fill without anti-aliasing. A
  clip and a filled shape with the same corners can therefore differ by a pixel.
- A rectangle becomes a path if the transform turns or shears it.
- A rectangle that is 2^23 pixels wide or high, or more, has no limits at all:
  one that is very wide clips nothing above and below either.
- A rectangle with a negative width or height is put in order, but too late if
  it replaces the clip without any transform: nothing is visible then until the
  next change. One without a width or height is empty, as is one with a value
  that is not a number.

### Combining

`SetClipRect`, `SetClipPath` and `SetClipRegion` combine their shape with the
clip by a `CombineMode`. `COMPLEMENT` leaves what is in the new shape and not in
the old one. A mode beyond these changes nothing. Each side is turned into whole
pixels before they are combined.

`OffsetClip` moves the clip by a vector in world coordinates. It moves the shape
and finds the pixels again, so fractions add up and no pixel is lost that was
outside the target.

`SetTSClip` limits the clip to rectangles in pixels of the target, whatever the
transform, and so all clips after it, as if a container began. They must be in
rows from top to bottom, and from left to right in a row, whose height is that
of its first one. GDI+ leaves out a rectangle that is not in this order. A
record without rectangles, or without the data of all, leaves no pixels.

A container starts without a clip of its own, but nothing in it draws outside
the clip that it began with. `ResetClip`, `UNION` and the others therefore reach
no further than that. The outermost such limit is the rectangle of the picture.

### Region objects

A region object is a tree of rectangles, paths, everything and nothing, combined
by the same modes. Its leaves follow the rules above, with one difference: in
`FillRegion` a rectangle with a negative width or height is empty, while a clip
puts it in order if there is a transform.

Where a node has a number that is no mode, the left side remains. If it is the
root, `FillRegion` paints that side only if the first pixel of the target is in
the clip, because GDI+ takes the region for an empty one there when it checks
whether anything is visible. With a leaf of an unknown type, however deep,
`FillRegion` paints nothing, and `SetClipRegion` leaves no clip at all.

`FillRegion` paints whole pixels, also with anti-aliasing.

### Areas

An `Area` is a rectangle, or bands of rows with the same spans. Spans that touch
are one, and so are equal bands next to each other. GDI+ keeps regions in the
same form, and it shows in two places: a source of pixels that takes every run on
its own gets the runs of this form, and one-pixel lines find their way from band
to band.

A path is turned into pixels only within the box of what limits the clip, and a
tree of regions is walked without recursion.

## Shapes

`emfplus.aliased` computes the pixels that the shape records cover, as GDI+
draws them on a bitmap, without anti-aliasing unless the stage asks for
[it](#anti-aliasing). Playback paints them; the module can also be used alone:

```python
from pillow_wmf.emfplus import aliased
from pillow_wmf.emfplus.single import Matrix

stage = aliased.Stage(Matrix(1.0, 0.0, 0.0, 1.0, 10.0, 0.0), clip=(0, 0, 128, 128))
for y, start, end in aliased.fill(record, stage, path):
    ...  # Blend the brush into pixels start to end - 1 of row y.
for y, start, end in aliased.stroke(record, pen, stage, opaque=True, path=path):
    ...
```

- `fill` takes `FillRects`, `FillPolygon`, `FillEllipse`, `FillPie`,
  `FillClosedCurve`, `FillPath`, `StrokeFillPath` and `FillRegion`. `stroke` takes
  `DrawRects`, `DrawLines`, `DrawEllipse`, `DrawPie`, `DrawArc`,
  `DrawClosedCurve`, `DrawCurve`, `DrawBeziers`, `DrawPath` and
  `StrokeFillPath`. `path`, or `region` for `FillRegion`, is the object that the
  record names. `clear` gives the pixels that `Clear` replaces.
- The records and objects must have passed `validation`.
- `Stage.matrix` maps the record's coordinates to pixels in single precision.
  It includes the translation by -0.5 of the half-pixel offset modes, as
  `Coordinates.matrix` does.
- `Stage.grid` is the grid of the smoothing mode, from `antialias.grid_of`.
- `Stage.clip` is the box of the [clip](#clips-and-regions) within the target, and
  `Stage.region` its `Area` if that is not all of the box. The spans are clipped
  to both.
- `opaque` tells whether the pen's brush is a solid colour with an alpha of
  255. GDI+ draws thin lines differently then.
- `Stage.ink` is the [brush](#brushes) if it is not a solid one.
- Spans come in painting order. Except for `opaque` strokes they overlap only
  where GDI+ blends twice, as for the rectangles of one record.
- A custom line cap with a stroked path has no stroke on a pen without a width, as
  GDI+ leaves it out, nor where a negative width scale turns it; the line still ends
  where such a cap would begin. A pen of a negative width has caps as wide as one of
  width 1.
- Geometry is computed before `fill` or `stroke` returns, so they raise before
  anything is painted.

### Fills

Coordinates become sixteenths of a pixel: they are rounded to a 256th and then
up. Curves are flattened in that unit. A pixel is inside if its position is,
with positions on an edge belonging to the left and the upper side, and pixels
at whole coordinates.

Upright rectangles take another way, in `FillRects` and also as a polygon or
path of one figure with four points, or five with the first repeated. Their
edges are rounded to a 16th and then up to a pixel. An edge up to a 32nd of a
pixel beyond a whole coordinate is therefore on it for a rectangle, but not
for any other shape. A transform that turns the axes makes outlines of
rectangles.

### Strokes

A pen is one pixel wide if its width times the larger scale of the transform
is at most 1.5. The pen's own transform does not count. Anchors and custom
caps make any pen a wide one. For one-pixel pens,

- an `opaque` pen without dashes draws straight figures with a Bresenham walk
  from one end to the other, both included;
- an `opaque` pen with dashes first flattens and cuts the figure in world
  coordinates, with a dash unit of at least 1, and then walks each dash without
  its last pixel;
- other pens without dashes fill the area of a diamond moved along the figure,
  in runs of 32 vertices;
- other pens with dashes are widened like wide ones.

Wide strokes are the area of an outline, filled with the winding rule. It is
built in the pen's space, or in pixels where the width would be below one,
which is then the width. `widening` describes the joins and caps. Some rules
are unexpected:

- A `MITER` join beyond the limit has its tip cut off. Only `MITER_CLIPPED`
  becomes a bevel.
- Dash caps replace the pen's caps at the ends of dashes, except where the
  first or last dash of an open figure ends within half a width of the figure.
  They take their length from the dash.
- A pen with dashes so long that a figure falls into a gap draws it solid if
  it is wide and not at all if it is thin.
- A compound pen narrower than half a pixel is a single line.
- An inset pen draws the inner half of twice its width, but only along closed
  figures. GDI+ intersects whole pixels for that. The inside of `DrawLines`
  follows the winding rule, that of a path object its fill mode.
- GDI+ makes a path of those pixels again, one for all figures, and fills it
  with the winding rule. Where an open figure crosses the stroke of a closed
  one, or strokes turn in opposite ways, they can cancel each other out.
  Holes are found by the boxes around outlines, so in odd shapes some fill up.
- A line drawn as a walk stops at the row of its last point only if its record
  reaches beyond the clip. With a clip that is not a rectangle, it does unless
  the box around it is within one span of one band.
- Such a clip also affects the walk itself. GDI+ estimates where the line enters
  and leaves each band, from the line's slope and not from its pixels. At the
  sides of the clip pixels of the line can therefore be missing. If a step of a
  mostly horizontal line falls on the end of a span, it comes one pixel late in
  the next span.
- A wide pen in physical units has no width, because GDI+ widens it without
  a resolution. One-pixel pens are not affected.
- Nothing is drawn if the bounds of a shape exceed 2^30 pixels, or if they are
  empty before the pen's width is added.

### Line caps

`linecaps.CapShape` is the form of the anchors and of custom caps: a filled and a
stroked outline in units of the pen width, with the y axis along the line and
its end at the origin. `anchors` puts them on a line, and cuts the line off
where they begin. The cap and the line are one area, filled with the winding
rule. A filled cap that turns against the line therefore leaves a hole where
they overlap.

- The line ends at the base inset, along the line from where it leaves a circle
  around its end. The circle's radius is how far the cap's outline reaches down
  the y axis. The cap points from that place to the end of the line, so on
  curves it does not follow the last segment.
- A filled cap is at least as large as that of a pen two pixels wide, or one
  pixel if the file's resolution is more than 192 dpi. A stroked one has no
  least size, but its lines are at least one pixel wide.
- A cap with both outlines shows the stroked one. The line is cut off for the
  filled one first, and then for the stroked one.
- An `AdjustableArrowCap` is a triangle, whose base moves towards the tip by the
  middle inset if it is filled. The line ends where the arrow is as wide. An
  arrow that is not filled is two stroked lines.
- The stroke has the cap's joins and caps, but the miter limit is always 10. The
  pen's transform applies to it twice. Anchors as its caps are flat ones.
- A hot spot moves a cap against its direction: by its coordinates times the
  cap's size less one, and times the size again for a stroked cap or the least
  size for a filled one. The base cap has no effect.
- A pen whose transform mirrors turns its custom caps round each time that it
  strokes a figure in sight, closed ones included, and does not turn them back.
  Every other stroke can therefore have holes where the one before had none.
- Whether anything is drawn depends on an estimate of how far a stroke reaches.
  That of a stroked cap takes only the left and upper edges of its box, so a
  line outside the clip can be missing with a cap that would reach into it.

### Anti-aliasing

```python
from pillow_wmf.emfplus import antialias, blending
from pillow_wmf.emfplus.constants import SmoothingMode

grid = antialias.grid_of(SmoothingMode.ANTI_ALIAS_8X4)  # None: not anti-aliased.
stage = aliased.Stage(matrix, clip=(0, 0, 128, 128), grid=grid)
blending.paint(image, aliased.fill(record, stage, path), 0x80FF0000, grid)
```

With a `grid`, `fill` and `stroke` return runs of (row, first pixel, end,
coverage). Coverage counts samples, up to `grid.full`. Runs of one outline
never overlap, so every pixel of it blends once.

| Smoothing mode | Samples of a pixel |
| --- | --- |
| `DEFAULT`, `HIGH_SPEED`, `NONE` | No anti-aliasing |
| `HIGH_QUALITY`, `ANTI_ALIAS_8X4` | 8 across, 4 down |
| `ANTI_ALIAS_8X8` | 8 across, 8 down |
| 6 to 15, which a file can have | One, but with the first three rules below |

- Rectangles have no rounding of their own. All are filled as outlines.
- Thin lines are never walked. An opaque pen draws like a translucent one.
- A colour that is opaque still blends, as the coverage reduces its alpha.
- Samples are placed as if every coordinate were half a pixel larger. A pixel
  therefore reaches half a pixel to each side of its whole coordinate, and a
  rectangle with whole coordinates has edges of half coverage. Under the
  half-pixel offset modes both shifts cancel, and the same rectangle is sharp.
- Flattening, widening and rounding to sixteenths of a pixel are those of
  shapes without anti-aliasing, and so are the rules for what is inside.
- `Clear` always fills whole pixels.

The path of an inset pen has the corners of steps that are one pixel long cut
off, which anti-aliasing shows.

GDI+'s 32-bit error terms overflow in edges of more than a million pixels in
height, which moves them by one or two samples. The rasteriser is exact there
instead.

A colour gets its alpha multiplied in. Then all four channels are multiplied by
the coverage and divided by `grid.full`. Both round to the nearest value.
`blending.covered` is the second step, which applies to the pixels of any brush.
The result goes to the bitmap as described next.

### Compositing

`compositing.Compositing.of(mode, quality)` is what `SetCompositingMode` and
`SetCompositingQuality` come to:

| State | Pixels of the bitmap |
| --- | --- |
| `SourceCopy` | Replaced by those of the drawing, opacity included |
| `SourceOver` with `HIGH_QUALITY` or `GAMMA_CORRECTED` | Blended in linear light |
| `SourceOver` with any other quality | Blended as they are |

Any mode but `SourceCopy` counts as `SourceOver`, and any unknown quality as one
without gamma correction. `Clear` is always a copy of whole pixels.

The bitmap holds opacity, and colours without it multiplied in. It is opaque at
first. A translucent `Clear` or copy makes it translucent, as do the edges of
anti-aliased shapes in `SourceCopy`, which store colours with the opacity that
their coverage leaves. `Graphics.alpha` then holds the opacity of every pixel.
`render` still returns RGB, and has the opacity in `info["wmf_alpha"]`. What GDI
draws is opaque. A picture [in a window](#gdi-records-in-a-window) is always opaque.

GDI+ computes in these steps, each of which rounds:

1. Without gamma correction the pixel below is multiplied by its opacity. The
   drawing's pixel is added to what its opacity leaves of that, and the sum is
   divided by its own opacity.
2. With gamma correction the drawing's pixel is first divided by its opacity, in
   8 bits. Then both pixels become linear light in 13 bits, are multiplied by
   their opacity and added as above, divided, and become sRGB again.
3. A copy is only divided by its opacity. A pixel without any is stored as zero.

The bits that multiplying by a low opacity loses do not come back. A copied
colour of opacity 1 has channels of 0 or 255, and even a transparent colour
changes translucent pixels that it is drawn over. With gamma correction a
translucent pixel also loses a little opacity each time.

`Compositing.combined` does this for one pixel, and `Graphics.paint` and
`Graphics.blend` for spans of a colour and runs of any pixels.

## Brushes

A solid brush is one colour for `Graphics.paint`. Any other is an `inks.Ink`, a
source of pixels in the state of a drawing:

```python
from pillow_wmf.emfplus.inks import Ink

ink = Ink(brush, stage.matrix, origin=(0, 0))  # The rendering origin.
graphics.paint_ink(aliased.fill(record, replace(stage, ink=ink), path), ink, stage.grid, compositing)
```

A source has the method `run(y, left, right)`, which returns the first pixel
that it paints and the premultiplied pixels from there on, as bytes in the order
blue, green, red, alpha. It knows nothing of shapes, clips, coverage or blending.
`inks.paint` asks it for the runs that GDI+ asks for, reduces their pixels by
the coverage, and passes them on to `Graphics.blend`.

- A run goes from the first covered pixel to the last one, clipped. With
  anti-aliasing it ends where no row of samples reaches the edge between two
  pixels, even if both are partly covered. `coverage(..., numbered=True)` tells
  the runs apart. They matter to path gradients with several colours.
- GDI+ takes a brush for opaque if all its colours are, and it is neither in the
  `CLAMP` mode nor a path gradient whose boundary is not an upright rectangle.
  Without anti-aliasing, and in `FillRegion`, it then copies the pixels as in
  `SourceCopy`. This shows only where the brush gives other pixels than opaque
  ones.

### Hatches

A hatch is a pattern of 8 x 8 pixels on the device. No transform changes it, and
it starts at the point of `SetRenderingOrigin`. The styles `FORWARD_DIAGONAL`,
`BACKWARD_DIAGONAL` and `DIAGONAL_CROSS` are softened: their lines keep 0.914 of
the foreground, and the pixels on both sides of them have a quarter of it. A
number that is no style has the background alone.

### Linear gradients

The colours run along the horizontal axis of the brush's rectangle, under the
brush's transform and then that of the drawing.

- GDI+ looks colours up in a table of 32 entries for two repetitions, whatever
  the size on the device. With more than three factors or preset colours it has
  128 entries if the width and height of the rectangle add up to more than 128,
  and 512 above 512. Colours between two entries are mixed in 256 steps.
- The position steps in 16.16 fixed point, with the step rounded. It depends only
  on the pixel and not on its run.
- Only the flips across the gradient mirror it. `CLAMP` repeats it like `TILE`.
- With gamma correction the table is made in linear light with an exponent of
  2.2. The colours between its entries are mixed as they are.
- One blend factor alone is an exponent of the position. More than one have no
  effect unless their positions go from 0 to 1. A vertical blend has no effect.
- Factors beyond 0 and 1 give numbers that run over into other channels, opacity
  included.
- A rectangle with a negative size, or a wrap mode that does not exist, gives
  black. One without a width or height draws nothing.
- The two reserved colours are those of the lower corners. If they are not copies
  of the others GDI+ draws nothing, unless there are preset colours. If the upper
  corners are equal, and the lower ones too, the colour of the upper ones is all
  there is.

### Path gradients

Each side of the boundary makes a triangle with the centre, in painting order.
The points of all figures of a path are one boundary.

- **One colour around.** GDI+ rounds the corners and the centre to a sixteenth of
  a pixel, and solves for each pixel how far it lies between the centre and the
  side. It looks the colour up in a table as long as the two diagonals of the
  boundary's box on the device together. Focus scales move the inner end of each
  side, and what lies within has the colour of the centre.
- **Several colours.** GDI+ interpolates from the colours of the corners along
  the part of a run in each triangle, adding up steps of single precision from
  its start. Focus scales have no effect. Corners without a colour are white.
  Points that a curve gets from flattening have the colour of the last one.
- With one colour, pixels outside the boundary are transparent. With several, a
  run starts at the first triangle and ends at the last one. GDI+ applies the
  coverage from the start of the shorter run all the same, so that it is moved if
  the shape begins further left. Where a run meets no triangle, the pixels of the
  one before are reduced by its coverage.
- If one `FillRects` without anti-aliasing has several rectangles, triangles of
  several colours are not traced again from the top for each. Rows above those
  already painted have the edges of the last one.
- `FillPath`, and all shapes that GDI+ turns into a path, first apply a transform
  that makes the drawing smaller without turning it to the path and the boundary.
  The brush's own transform is not scaled, and has a larger effect therefore.
- In any mode but `CLAMP` a gradient repeats if the shape's box reaches beyond the
  rectangle around its boundary, with a pixel added on the right and below. GDI+
  then paints that rectangle on a bitmap, at its size on the device but at most
  1000 pixels wide and high, and uses that as a texture. A shape with the boundary
  itself does reach beyond it, and its gradient is a little less sharp therefore.

Blend factors and preset colours run from the boundary to the centre, and follow
the rules of linear gradients otherwise.

Where double precision is enough to tell a pixel, it is used instead of GDI+'s
single precision, which takes longer to reproduce.

### Textures

A texture is sampled in the same way whatever the interpolation mode: copied if
it is moved by whole pixels in the modes `TILE` and `CLAMP`, and otherwise from
four neighbours with weights of 1/2048. It is not filtered for reductions. Nothing
lies beyond it in the `CLAMP` mode, and in one that does not exist.

- The samples are half a pixel further in the half-pixel offset modes, unless the
  texture is copied.
- With `do_not_transform` the transform of the drawing does not apply to the
  brush. Only a scale by the resolution in the EMF+ header does, in whole steps
  of 100 pixels to the inch and rounded to the nearest one.
- GDI+ knows a bitmap to be opaque only from its palette. In the `CLAMP` mode such
  a texture stores the transparent pixels around it as well, where it is copied.
- A bitmap in a format that GDI+ does not convert draws nothing.

## Images

`emfplus.image_drawing.draw_image` draws a bitmap as GDI+'s `DrawImage` and
`DrawImagePoints` do. Playback calls it for the records of those names, and
for the bitmaps of GDI records that change their size. It can also be used
alone:

```python
from pillow_wmf.emfplus import Graphics
from pillow_wmf.emfplus.compositing import SOURCE_OVER
from pillow_wmf.emfplus.constants import InterpolationMode
from pillow_wmf.emfplus.image_drawing import draw_image
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.image_records import Target

graphics = Graphics(320, 200)
draw_image(
    Target(graphics, SOURCE_OVER),
    load_image(bitmap),  # The Bitmap object of an Object record.
    record.source,
    record.rect,  # Or the three points of DrawImagePoints.
    unit=record.unit,
    interpolation=InterpolationMode.HIGH_QUALITY_BICUBIC,
    attributes=attributes,  # An ImageAttributes object or None.
)
picture = graphics.image
```

`world_to_device` is the whole transform of the drawing, including the half
pixel that the pixel offset modes `HALF` and `HIGH_QUALITY` subtract. The mode
itself is needed too. A target has `width`, `height` and `blend`, which gets
runs of premultiplied pixels. A clip is an `areas.Area` or anything
else with its `box` and `runs`. Each run is sampled on its own from its start,
so that a row must be divided where the spans of the region end and nowhere
else.

### Steps

1. An exact quarter turn or mirroring turns the image itself.
2. A prefiltered mode with any other turn or shear first scales the image
   upright, to the lengths of its sides on the device, if both differ from the
   source by more than a pixel. The result is then drawn without prefilter.
   GDI+ scales all of it; only the pixels that show are calculated here.
3. Source lines that the edges of the clip hide are left out. This can change
   the filter's positions in the lines that remain.
4. In the modes without prefilter, an image whose source rectangle has 420
   pixels on a side is first averaged down to the size it is drawn at, or
   twice that for `BICUBIC`.
5. The filter samples the lines that are left. A tiled image repeats these
   lines, not all of its own.

| Mode | Upright | Turned or sheared |
| --- | --- | --- |
| `DEFAULT`, `LOW_QUALITY`, `BILINEAR` | Four neighbours | Same |
| `BICUBIC` | Catmull-Rom over 4x4 pixels | Same |
| `NEAREST_NEIGHBOR` | Nearest pixel | Same |
| `HIGH_QUALITY_BILINEAR` | Tent as wide as a device pixel | Step 2, then four neighbours |
| `HIGH_QUALITY_BICUBIC` | Sharper cubic, twice as wide | Step 2, then Catmull-Rom |
| `HIGH_QUALITY` | The same | Catmull-Rom without step 2 |

A movement by whole pixels copies the image in every mode. The API replaces
the first three modes by the ones that they stand for, but a record does not:
they then load fewer lines around the source rectangle.

The edges of an image are not anti-aliased, whatever the smoothing mode. Only
version 2 of GDI+ smooths them, and only in an anti-aliasing mode, which no
fixture sets. `covered_rows` is the one place that decides it.

Colours above their alpha, which premultiplied formats can hold, carry into the
next channel, and from red into the alpha. The bitmap can become translucent
there.

Images follow the [compositing](#compositing) mode and quality like shapes. Both
only decide how the samples combine with the bitmap, and not which ones there
are: no filter works in linear light. All pixels that the destination covers
take part, also where the source rectangle is larger than the image. A copy
therefore makes the bitmap transparent there.

### Attributes

Only the wrap mode and the colour beyond a clamped image reach a file. GDI+
applies colour matrices, remap tables, gamma and the other adjustments when it
records the image. It takes the clamp colour as premultiplied. The object clamp
of the attributes and the flags of a palette make no difference.

If the clip hides the left edge of a stretched image with a coloured clamp, the
colour does not reach the whole row above and below the image. What shows there
comes from lines drawn before, as in GDI+.

If a tiled image's source rectangle lies wholly beside the image, GDI+ samples
memory that it has not set. Nothing is drawn here.

### Effects

A `SerializableObject` record holds an effect for the next `DrawImagePoints`
record. That one uses it if its flag says so, and removes it in any case, even
if it draws nothing. `DrawImage` neither uses nor removes it. `draw_image` takes
the effect as `effect`.

- A later effect replaces the one that waits. An identifier that GDI+ does not
  know removes it. A record that is too short for an identifier leaves it alone.
- Parameters of a wrong size leave the defaults: a blur of 10 pixels, a
  sharpening of 10 pixels by 50%, and no change by the others. So do bad
  parameters of `Blur` and `Sharpen`. Of the other effects GDI+ keeps the
  parameters before the first bad one.
- `RedEyeCorrection` without areas, or with one beyond the part that is drawn,
  makes the record draw nothing.
- Metafiles in an image record ignore an effect.

An effect applies to the pixels of the source rectangle and one more to the
right and below, not to the whole image: a blur does not see what lies beyond.
It takes the colours without their opacity, and the result is drawn in the place
of the image, so that its edges count as the edges of an image.

| Effect | Calculation |
| --- | --- |
| `BrightnessContrast`, `Levels`, `ColorBalance`, `ColorCurve`, `ColorLookupTable` | A table for each channel |
| `ColorMatrix` | Single precision, limited to 0 to 255 |
| `HueSaturationLightness` | Tables for the three in bytes, where a turn has 255 steps. Colours change a little by the conversion alone |
| `Tint` | Adds a pure colour, then restores the brightness |
| `Blur` | A bell curve along the rows and then the columns, the opacity like a colour |
| `Sharpen` | Moves each value away from the blurred one, and raises the opacity to the largest colour |
| `RedEyeCorrection` | Finds the pupil in each area, and reduces its red by sectors |

- A blur repeats the image at its edges in mirror image, or its last pixels if
  it is smaller than the filter. With `expand_edge` 1 it is transparent beyond
  them, and the image grows by the radius if the source rectangle shows that.
- From a radius of 20 pixels on, a blur works on lines reduced by a power of
  two, and draws straight lines between the results.
- Below that radius, GDI+ stores the columns wrongly: only the first rows are
  blurred in both directions, as many as the height divided by the width, rounded
  up. The others are blurred along the row alone. `Sharpen` uses the same blur.
- The table for opacity does not apply to a bitmap of 24 bits, to a JPEG file,
  or to a BMP file of 24 bits or with masks but none for alpha. Windows decodes
  PNG, GIF and TIFF files with opacity, also
  where they have none, so it applies to them. A PNG is stored premultiplied,
  and its colours are taken apart again for an effect.
- Red eyes are an omission in an area where 30% of the pixels are black or more:
  GDI+ then uses two values that it has not set, and what it draws depends on
  what was in memory.
- Colour curves of unknown adjustments change nothing.
- The half-pixel offset modes move the source rectangle twice: once for the part
  that the effect changes, and again when the result is drawn.

### Metafiles

An image record can hold a placeable WMF, an EMF or an EMF+ file. A WMF needs
valid bounds: without them there is no image, though a file like it plays. A
texture brush of a metafile draws nothing.
GDI+ plays a metafile on the picture as it does a whole file, with state of its
own, so that the interpolation mode only matters to the bitmaps of its GDI
records. The source rectangle is in pixels of the metafile's device, or in
units of a WMF:

- EMF+ records start in a container that fits the source rectangle into the
  destination, with a pixel taken off both as in [Placement](#placement). That
  pixel is a page unit of the outer file, whatever its size in pixels, and a
  destination of one unit or less keeps its size.
- GDI records get the rectangle that the whole frame has if the source
  rectangle fills the destination.
- The window of a WMF is the source rectangle, whichever part of the bounds it
  is.
- Nothing is drawn beyond the destination or the clip that the record finds. An
  EMF+ file starts in a container with that clip. For GDI records it is the
  meta region of the device context, so that none of them can reach beyond it.

The compositing mode and quality do not reach a metafile. EMF+ records start in
a container, which resets both, and what GDI draws is copied to the bitmap as it
is. The same holds for bitmaps of GDI records that GDI+ [scales](#changes-to-gdi-records).

A half-pixel offset mode moves the metafile with everything else by half a
pixel. A bitmap gets a correction on top, which moves the samples back: its
source rectangle starts half a pixel earlier. That counts only in the state
that has the mode, and not in a container that began in it.

EMF+ records follow their transform wherever it leads. The GDI records of a
metafile play in one of three ways:

| Destination | EMF, and GDI records of an EMF+ file | WMF |
| --- | --- | --- |
| Upright | Into a rectangle of whole pixels | The same |
| Upright, but mirrored on an axis or both, as by a half turn | On a bitmap | On a bitmap |
| Turned or sheared, also by a quarter | Under a world transform of the device context | On a bitmap |

- The transform fits the frame to the source rectangle, in whole units and
  less the last one, and takes that to the target. The clip is a parallelogram.
- The bitmap is as large as the metafile on the target, but at most 1024 pixels
  on a side. The other side shrinks by the same ratio, but not below 512 pixels
  if it was larger. GDI plays upright on it. Pixels that keep the colour it is filled
  with are transparent, and all others opaque.
- The bitmap is then drawn as an image with a transparent margin of a pixel, so
  that its edges are smooth. It gets the modes and the clip in force: those of
  the outer file, or those that the EMF+ records before it have set. Only
  `NEAREST_NEIGHBOR` gives way to `BILINEAR`. An EMF+ file draws it wherever the
  next EMF+ record follows.
- The clip of a part that is turned or mirrored is wider by a pixel on each side.
  GDI+ measures that pixel by its diagonal, so that it can have no width. A whole
  metafile on a bitmap has no clip of its own, and EMF+ records in it can draw
  beyond the destination.

GDI+ also finds pixels that were drawn in the very colour of the filling, unless
the file uses raster operations. Here they stay transparent.

### Formats

All raw formats are supported but 16-bit greyscale and CMYK, which GDI+ does
not convert either; `UnreadableImage` then means that it draws nothing.

GDI+ reads files with Windows' decoders. `load_image` accepts the kinds whose
pixels are known, and raises `UnsupportedOperation` for the others:

| File | Accepted | Refused |
| --- | --- | --- |
| PNG | 1 to 16 bits per channel; files that end early, interlaced ones in their last pass | Interlaced files that end before their last pass; other damage |
| JPEG | Grey, YCbCr in any sampling, RGB; progressive files that end early | CMYK and YCCK |
| GIF | One frame, several, or an animation; indexes beyond the colour table; codes without their end | Files that end inside the data of a frame that is drawn |
| BMP | 1 to 32 bits with headers of 12, 40, 56, 108 or 124 bytes; any masks of colours; runs of 4-bit and 8-bit indexes | Masks of colours with an empty one; masks or runs with other headers |
| TIFF | Up to 8 bits per sample, 16-bit RGB and grey, lossless or in JPEG; extra samples; the first of several pages; compressions that Windows does not know | CMYK and CIELab |
| ICO | The largest picture, a DIB of 1, 4, 8, 24 or 32 bits | A PNG as the largest picture; several largest pictures; 32 bits without alpha |

- Windows converts CMYK with a colour profile of its own, through its colour
  management, and CIELab in TIFF through the same management. Neither is part
  of this library, and an approximation would not be noticed (#142).
- The higher byte of a 16-bit channel counts. Windows takes 16-bit greys
  through linear light instead, in `decoders.grey_level`, unless the file
  names a transparent one. A transparent colour in RGB is one whose 16 bits
  all match in every channel; a `tRNS` chunk of another size than 6 bytes is
  ignored.
- The rows that are missing at the end of a PNG are zeros, and its filters
  apply to them: transparent with alpha, and otherwise black or the first
  colour of the palette. The row in which the file ends counts as missing, but
  if only the compressed data ends, the rest of its last row is zeros. An
  interlaced file is read so if its data reaches the last pass, whose rows are
  whole ones. If it ends earlier, what Windows shows depends on memory, and
  the file is refused.
- JPEG has the same pixels as in Pillow, and a colour profile changes nothing.
  If a file that is not progressive ends early, the rest of it is grey. A
  progressive one shows what its scans so far make of it, as if the file had
  been closed properly there; if its decoder stops in a scan, GDI+ draws nothing.
  The resolution comes from the JFIF segment, or from the Exif one if there is
  no JFIF segment. The Exif orientation is ignored.
- The AND mask of an icon leaves pixels out, unless its picture has 32 bits,
  whose alpha counts instead.
- What the runs of a BMP leave out is black, and what reaches beyond a row is
  cut off, also literal pixels, whose bytes are skipped as they are: half a
  byte for each pixel of 4 bits. Literal pixels that the file cuts short are left
  out, and decoding stops there, as at a step without its offsets.
- A BMP with a BITMAPCOREHEADER of 12 bytes has three bytes for each colour of
  its palette. Windows does not open one with an OS/2 header of 64 bytes, with
  2 or 64 bits, with PNG or masks with alpha (compression 5 or 6), with runs
  of other indexes than its bits, cut short, or whose run-length pixels lie
  beyond the file.
- Bit fields count for 16 and 32 bits. They follow a header of 40 bytes, and
  lie in a longer one; the mask of alpha counts in headers of 108 and 124 bytes
  only, as straight alpha. A field narrower than 8 bits repeats its bits, as in
  a 16-bit BMP, and of a wider one the highest 8 count. Windows ignores the
  masks of 24 bits, and in a file of indexes the palette takes their place. It
  does not open a file whose masks are all empty.
- GIF is read in [`gif_files.py`](../src/pillow_wmf/emfplus/gif_files.py). An
  animated GIF shows its first frame. Several frames without a delay or a loop
  are no animation, and GDI+ draws all of them over each other from the
  background colour, or the transparent colour of the first frame; a frame
  disposed of by restoring the background fills its box with that colour, and
  one disposed of by restoring the previous picture, the first one included,
  puts back what lay under it.
- A GIF frame that does not fill its canvas lies on the transparent colour, or
  else on the background colour. If it is not an animation and has one frame,
  GDI+ then searches the nearest colour of the palette for every pixel, by the
  higher four bits of each channel. A transparent pixel gets the colour nearest
  to transparent black, which is opaque black if the transparent colour is
  bright.
- An index beyond the colour table is opaque black, the background index too,
  and without any table every pixel is black. Pixels that codes without their
  end code do not reach have the index 0. A block of unknown type before the
  first image, codes of 12 bits or a frame without pixels leave the image
  undrawn (`UnreadableImage`). If the file ends inside the data of a frame
  that is drawn, what Windows shows depends on memory, and the file is
  refused.
- Windows does not open TIFF files with YCbCr colours outside of JPEG, so GDI+
  draws nothing (`UnreadableImage`).
- TIFF is read in [`tiff_files.py`](../src/pillow_wmf/emfplus/tiff_files.py).
  The fourth sample of RGB is alpha, even if its meaning is not specified, and
  further samples are ignored; premultiplied colours are used as they are.
  Grey takes a second sample as alpha only if it is declared so, and alpha
  beside indexes or of 16 bits is ignored. RGB of 16 bits goes through linear
  light in steps of 1/8192, greys of 16 bits as those of PNG, and samples of 4
  bits repeat their bits.
- Only the first page of a TIFF counts, and the orientation is ignored in any
  form. Three samples without a colour space are RGB. A compression that
  Windows does not know is a black picture; old JPEG is the JPEG file that it
  points to. A strip that ends early keeps the bytes it has and is zeros
  after them; without compression it is all zeros, and PackBits stops at a run
  that lacks bytes the image needs. Windows does not open a file with a strip beyond its end,
  another number of strips than its rows need, the predictor of floating
  point numbers for whole ones, or BigTIFF's number before another header.
- Gamma, chromaticities and profiles have no effect.

The probe `emfplus-codecs` draws most of these files and compares them with
Pillow's decoding.

The [limit](#limits) of pixels is checked before an image is decoded. Drawing also
raises `ResourceLimitError` only for an
image that step 2 would scale to rows of over a million pixels outside the
range of GDI+'s fixed-point filter, because those have to be followed from
their start.

## Text

`DrawDriverString` places glyphs one by one. GDI+ itself lays out the text of a
[`DrawString`](#strings), and then draws the glyphs in the same way.

```python
from pillow_wmf import SystemFontCollection
from pillow_wmf.emfplus.driver_strings import TextEngine, TextMode

engine = TextEngine(SystemFontCollection())
layers = engine.layers(record, font, 0xFF000000, stage, TextMode(hint=4))
graphics.paint_text(layers)
```

`stage` gives the transform in force, the clip box and the resolution. Each
layer has runs of pixels in one colour, or in the pixels of an `ink`.

Layout, sizes, advances and the choice of faces follow GDI+. So do the pixels
of unsmoothed text in a font without instructions. Those of a font with
instructions come from FreeType, and smoothed edges only have to look right:
neither is compared pixel by pixel.

Not exact: the smoothed edges of synthetic italic, and of turned glyphs in
ClearType, differ from GDI+'s by a fringe pixel along slanted edges. Their
places and advances match. The reference sheets leave such cells out, and
check the same text upright instead.

### Fonts

Fonts come from the `fonts` of `Graphics`, as for GDI text, and a
`SystemFontCollection` reports substitutes in the same way. Other than for GDI
text:

- GDI+ uses outline fonts only, and takes "Microsoft Sans Serif", "Arial" or
  "Tahoma" for any family that is not installed. A `FontCollection` does that if
  it has one of them, and refuses the text otherwise.
- A character that the face lacks is its glyph 0 in a `DrawDriverString`; no
  other font is linked. Each UTF-16 code unit is looked up by itself. Glyph index
  0xFFFF is no glyph.
- A face is bold from a weight above 500. Other faces are emboldened for bold
  text: each glyph repeats its pixels once along the baseline up to 50 pixels
  per em, and has a wider outline above that or with unequal axes.
- GDI+ draws no `DrawDriverString` in an underlined or struck out font, nor
  without a font size or with an em below about a fourteenth of a pixel. None of
  this is an omission.
- The metrics are DirectWrite's, `FontFace.design_metrics`: the typographic ones
  if the font asks for them, and else those for Windows. A line gap is what the
  `hhea` table's line spacing has beyond them.

### Size and position

- The em size is in world units for the units world, display and pixel. A
  physical unit is converted with the horizontal resolution of the file, divided
  by the pixels of a page unit.
- The record's matrix applies to the glyphs and their advances, before the
  transform in force. It does not affect the positions, and its translation has
  no effect at all.
- `REALIZED_ADVANCE` uses the first position alone. The others follow from the
  advances of the font, which the hints with grid fitting round to whole pixels,
  in whole font units again. Simulated bold adds a pixel then, and a fiftieth of
  the em otherwise.
- The whole pixels come from the font's `hdmx` table if it has the size. Otherwise
  the advance is scaled, with the pixels per unit cut to a 65536th, so that exact
  halves are rounded down. Only for a font whose `head` flags say that
  instructions change advances is the glyph itself measured, below the size in
  its `LTSH` table.
- `VERTICAL` turns the glyphs clockwise, and moves them by half the difference of
  the font's ascent and descent, so that they are centred. With glyph indices
  everything is turned. Characters of East Asia stay upright, as described under
  [upright text](#upright-text).
- A glyph begins at the pixel nearest to its position, a half one to the right
  and down. Smoothed text has four positions in a pixel on both axes, and
  ClearType six across.

### Rendering hints

| `SetTextRenderingHint` | Smoothing | Advances |
| --- | --- | --- |
| 0, system default | As 5, the default of Windows | Rounded |
| 1, single bit, grid fit, and undefined values | None | Rounded |
| 2, single bit | None | The font's own |
| 3, anti-alias, grid fit | 16 samples, unless the font's `gasp` table says otherwise for the em size. Without the table, 9 to 17 units are not smoothed if the face is not bold | Rounded |
| 4, anti-alias | 16 samples | The font's own |
| 5, ClearType | 6 samples across for each channel, a third of a pixel apart | Rounded |

Every hint but 2 fits glyphs to the grid if the device axes stay axes. The em
is then rounded to whole pixels, if both axes have the same scale. A font can ask
for whole pixels in its `head` flags: then hint 2 rounds in the same way, and
grid fitting also rounds unequal axes, each by itself. An em of less than two
pixels is enlarged to two.

`SetTextContrast` sets a contrast *c* from 0 to 12, 4 by default. A higher value
has no effect. Gray text has the coverage 1 - (1 - coverage)^(1 / (1 + *c* / 10)),
for dark and light text alike. ClearType instead raises the values of the colour
and the picture to the power of 1 + *c* / 10, mixes them by coverage and alpha,
and takes the root of the result. A translucent colour is therefore lighter or
darker than elsewhere, also inside a glyph. The contrast that Windows has for GDI
plays no part. The glyphs of one record blend once where they overlap.

`SetTSGraphics` sets any contrast. Above 12, ClearType takes 12 and gray text 4.

Text follows the [compositing](#compositing) mode and quality, except where its
kind has rules of its own:

- `SourceCopy` with ClearType is an error in GDI+, and nothing is drawn. The hint
  decides that, also for a font without bitmaps.
- `SourceCopy` with gray smoothing draws one glyph after the other, each with its
  whole box: pixels in it without coverage become transparent, those of an
  earlier glyph too. If any glyph is not wholly within the clip, or a clip of
  several rectangles does not enclose the text in one of them, only pixels with
  coverage are copied.
- `SourceCopy` without smoothing draws only pieces of the glyphs. GDI+ has a bit
  for each pixel of a glyph, in rows of (*width* + 31) / 8 whole bytes. What copies
  them expects (*width* + 7) / 8 bytes to a row, and so reads the unused end of one
  row as the next.
- ClearType has no gamma correction. It mixes with the colours below multiplied by
  their opacity, as if they were on black, and makes every pixel it touches opaque.
- In `SourceOver` GDI+ blends the whole box around the text, as a transparent colour
  where there is no glyph. Over translucent pixels that can be seen.

Text in any [brush](#brushes) but a solid one has the same glyphs, but GDI+ draws
them in another way:

- Without smoothing it asks the brush for each piece of a row of a glyph, and with
  gray smoothing for each piece of equal coverage. Glyphs that overlap blend
  twice, and there is no box around them. In `SourceCopy` only covered pixels are
  copied, and unsmoothed glyphs are whole.
- The coverage of gray text has the same contrast, and the brush's pixels are
  multiplied by it.
- ClearType does not fall back to gray. It asks the brush for whole rows of the
  box around the glyphs, and takes the colours with their opacity multiplied in,
  so that translucent ones are darker than in a solid brush. It copies nothing
  either in `SourceCopy`.
- GDI+ does not tell the brush any bounds. A path gradient in another mode than
  `CLAMP` therefore always goes through a bitmap. No brush is copied as an opaque
  one, whatever its colours are.
- Glyphs that are filled as a path are a fill like any other.

A font has no bitmaps once the box around all its glyphs is larger than 800
pixels, 200 with gray smoothing, or 100 in height with ClearType. Its glyphs are
then filled as one path. Only the hints 3 and 4 anti-alias that, with 8 by 4
samples.

### Strings

`strings.string_layers` returns the layers of a `DrawString`. GDI+ has two ways of
laying out such text, and so has this module:

- A *line* is text without line ends that fits into the width of the rectangle,
  under a transform that neither turns nor mirrors it across. It has no characters
  that need shaping, tabs, vertical flag or measurable ranges. Its ink must not
  leave the margins, and the em cannot have more pixels than font units.
- All other text is a *block*, also a single line of it. Its units are 1/2048 em,
  in whole numbers.

The rules for both, without a format object as with its defaults unless told:

| Property | Rule |
| --- | --- |
| Margins | `leading_margin` and `trailing_margin` ems beside the text, a sixth each, within the rectangle |
| Advances | Those of the font, times `tracking`, 1.03 |
| Height of a line | Ascent and descent of the font, in a block also its line gap |
| Vertical alignment | Counts an eighth of the em more than the lines have, if there is a leading margin |
| Clip | The rectangle if it has both sides and not `NO_CLIP`. A line is clipped only where it reaches out of it |
| Negative sides, or a rectangle outside the clip | Nothing is drawn |
| No width or height | No limit on this side. Alignment is relative to the line through the point |
| Blanks at the end of a line | Do not count for alignment without `MEASURE_TRAILING_SPACES` |

With grid fitting each glyph has whole pixels. GDI+ still makes the line about as
long as the unrounded advances say. The difference first goes to the side that
alignment leaves free, up to an em for a line that is too short, and as far as the
margin has room for one that is too long. Then blanks become wider or narrower, at
most to double or half their width, and the rest goes between letters.
`_Line._adjusted` and `_Block._adjust` do this with slightly different results. In
a block each run of a script does it by itself, as do the parts between the ends
of measurable ranges. GDI+ takes the number of a character in the whole text for
its number in the run here, so that ends count only where the run begins the text
or is long enough. Without grid fitting, and in monospaced fonts, glyphs keep
the unrounded advances.

Both ways ask how far the first and the last glyphs reach beyond their cells. With
whole pixels DirectWrite measures this on the glyph's outline in sixths of a pixel
across and in whole pixels down, also for unsmoothed text
(`glyphs.CompatibleMeasures`). Otherwise the font's own bearings count, with those
of a simulated italic moved by its lean.

A block is shaped by DirectWrite, and a line is not, whatever the font. GDI+ asks for
no features and names no language, so that `shaped_glyphs` applies what DirectWrite
does by default:

| Table | Features |
| --- | --- |
| GSUB, once for each run | `locl`, `ccmp`, `rlig`, `rclt`, `calt`, `liga`, `clig` and `rvrn` |
| GPOS, for each part that is placed by itself | `kern`, `mark`, `mkmk` and `dist` |

They come from the default language of the run's script, or of `latn` or `DFLT` where
the font does not have it. Hangul has an [engine of its own](#hangul). A `kern` table
outside GPOS has no effect. The tables
themselves are read and applied by the code that also serves GDI's Arabic text,
`substitution` and `positioning`. Kerning is in units of the font for
the length of a line, and in whole pixels with grid fitting. It does not reach
across the begin of a line, nor across a dash or space with rules of its own.
Characters that share a glyph are never separated, and a hotkey in a ligature
underlines all of it.

How much of a line has been measured matters where kerning moves the margin: GDI+
first adds up advances without kerning until they are a thirty-second longer than
the line, and looks further only if they are too short with it. The last character
it looks at has no kerning with the next.

`line_breaking` breaks a block into lines. GDI+ has a class for each character and a
table of the pairs between which a line can end. A line that has no such place
ends before the first character that crosses the margin, but has at least one.
Blanks can cross the margin. A tab that does not fit begins a new line, and a tab
stop beyond the margin moves the margin for its line. A line can always end after an
en or em dash, and never beside a no-break space (U+00A0) or hyphen (U+2011), not
even at the blanks next to it. En, em and thin spaces (U+2002, U+2003 and U+2009) are
blanks like U+0020. All of these are placed as runs of their own. The text's last stop
distance repeats after the last stop; without stops it is the first offset, and
without a format four ems. A line feed ends a line, and a carriage return before it
has no effect.

Characters of the blocks that GDI+ has no classes for, from N'Ko, Balinese and
Javanese to the variation selectors (`line_breaking._UNKNOWN`), are Latin letters to
it: DirectWrite shapes them with the features of `latn`, and lines never end between
them.

Ethiopic, Cherokee and Canadian syllabics (GDI+'s scripts 25, 26 and 27) have the
generic engine, with the features of `ethi`, `cher` and `cans`. A line can end after
Ethiopic's wordspace and other punctuation, U+1361 to U+1368, which have a class of
their own. GDI+ takes Lisu (U+A4D0 to U+A4FF) for more Yi radicals: it is in Yi's
runs, with the features of `yi  `, and lines end at either side of its characters.

Thaana (U+0780 to U+07BF) is GDI+'s script 9. Its letters do not make GDI+ look for
directions: from the left, Thaana stays in the order of the text, and only
`DIRECTION_RIGHT_TO_LEFT` turns it around. In a font with `thaa` layout the engine
for Hebrew shapes it. A vowel sign belongs to the letter before it, or else stands on
a dotted circle, and the glyphs that the engine hides are those of the formatting
characters, glyph 0 too where the font lacks them: such digits have neither ink nor
width. Without the layout the generic engine shapes Thaana. Its glyphs have whole
pixels whatever the rendering hint.

A combining mark belongs to the character before it, whatever the font says, and
lines never end before it. The generic engine first composes a letter with up to
three marks where Unicode has a character for both and the font has its glyph
(`marks`). A mark has no width where the font's GDEF table calls its glyph a mark,
and does not count as a letter when a line is filled. One that begins a run of
Arabic or Hebrew stands on a dotted circle, U+25CC. Hebrew's engine puts points in
their canonical order first.

Thai has an engine of its own in a font with OpenType layout for it, and the
generic one in any other font, which uses no glyphs for private use. The engine
takes sara am (U+0E33) apart into nikhahit and sara aa, and moves the nikhahit
before the marks above the letter. A mark that begins a run stands on a dotted
circle. Lao has the generic engine, and a font's layout for Lao (`lao `) does not
apply: its sara am stays whole, and its marks keep the places that their glyphs
have. Lines of Thai and Lao end only at blanks.

The nine scripts of India that GDI+ knows (Devanagari, Bengali, Gurmukhi, Gujarati,
Oriya, Tamil, Telugu, Kannada and Malayalam) have the Indic engine (`indic`), in
fonts with their newer layouts (`dev2`, `bng2` and so on) or else their older ones
(`deva`, `beng` and so on), which it takes for the same. In a font without a layout for
the script, as for Khmer, Myanmar and the other scripts of the clusters' engine, there
is no engine of their own: each character has its glyph in the order of the text, and
nothing gets a dotted circle. Their vowel signs of two parts first come apart into
the characters that Unicode decomposes them into. Text then falls into syllables, each
one cluster. A ra and virama before another consonant become a reph where the font
has a reph for the two. The base is the
last consonant that the font has no form for after a virama, below (`blwf`), after
(`pstf`) or before the base (`pref`). Those before it take `half` forms, and a
virama and consonant after it `blwf`. In Malayalam a virama before ra after the base
goes after the ra, and in Kannada the forms below the base go after the vowel signs.
The vowel signs that are written first (i in Devanagari, Gurmukhi and Gujarati; i, e
and ai in Bengali; e and its vowel signs of two parts in Oriya; e, ee and ai in Tamil
and Malayalam) go before the consonants. Gurmukhi's tippi and addak are signs. The
basic features from `nukt` to `cjct` then apply one after the other, each to its own
glyphs; the reph moves after the base and its forms below, before those after it; and
the presentation features and `abvm`, `blwm`, `kern` and `dist` follow. A syllable
that begins with a mark stands on a dotted circle. Glyphs of Devanagari have whole
pixels whatever the rendering hint, as those of Arabic do, but those of the other
scripts follow the hint. The dandas belong to Devanagari's runs.

Zero-width spaces and joiners, direction marks and the other formatting characters
belong to the runs around them and are shaped with them: the font's features see
their glyphs, which then become blanks without a width. A joiner (U+200C, U+200D)
that does not belong to the character before is a piece of its own. With
`DISPLAY_FORMAT_CONTROL`, or for the embeddings and overrides (U+202A to U+202E),
the font's own glyphs for them are drawn.

Dashes, no-break spaces and hyphens, the wider spaces and the joiners are runs of
their own for Line Services. A combining mark on one of them would make a glyph
belong to two runs: GDI+ then draws nothing of the text.
Line Services places such a character by the width that GDI+ gives it as a
character, which in Arabic text is 0.4 of its advance, as GDI+ takes Arabic
characters for narrower because they join. Its glyph is drawn there, but what follows
begins that much later.

In a block the other control characters are glyphs like any other, which are drawn
if the font has them. U+2029, U+2028 and form feeds end no line, as GDI+ gives Line
Services the end of a paragraph only at the end of the text. Line feeds do. The
characters from U+0001 to U+0008, U+000E to U+001F and U+007F to U+009F are
ordinary for breaking lines, and form feeds, U+2028, U+2029 and soft hyphens are like
hyphens: a line can end after them. A soft hyphen (U+00AD) has no width and no ink,
unless a line ends after it. There it is placed by itself, with its glyph and width.

GDI+ has classes and scripts of its own for some characters, which `line_breaking`
gives them:

- A code point that no character has yet, in the blocks of Hebrew, Syriac, Thaana,
  Thai, Lao, Hangul and the Arabic presentation forms, is a letter of its block, or a mark where
  the block's marks are: U+0590, U+0E3B to U+0E3E and U+0ECF. It is drawn by the
  engine of its script with the font's glyph, if the font has one.
- The Arabic signs that span digits, U+0600 to U+0605 and U+06DD, are Arabic
  characters that do not join, and U+06DE is an Arabic mark. The circled digit zero
  (U+24EA) is a digit of the Arabic script, though it goes from left to right.
- The deprecated formatting characters U+206A to U+206F are control characters with
  a run of their own, drawn with their glyphs as U+202A to U+202E are.
- The combining grapheme joiner (U+034F) is a mark without a width or ink.
- The interlinear annotations (U+FFF9 to U+FFFB), the noncharacters U+FDD0 to U+FDEF
  and U+FFFE, and the tone letters (U+02E5 to U+02E9) are ordinary characters, drawn
  with their glyphs. So is U+0000, but fitted to the grid it has the advance of glyph 0.
- U+FFFF, which GDI+ also puts in the place of a hotkey's ampersand, belongs to the run
  before it. Where the text has it itself, it has glyph 0, whatever glyph the font's
  character map gives it, with that glyph's width, and Thaana's engine hides it.
- A character beyond U+FFFF is two characters to GDI+, its surrogates, which `strings`
  keeps as UTF-16 code units as GDI+ does. Both halves have a script of their own,
  whatever the character's script, so that a run holds all such characters next to
  each other, and the spaces among them. It has no OpenType script: the generic
  engine shapes it with the font's features for the default script. The second half
  stays with the first, as a mark does, and the pair is one cluster with the glyph
  that the font's format 12 character map gives the character, glyph 0 if it has
  none. A pair is ordinary for breaking lines, and such text is always a block. A
  surrogate without its other half is a character of its own with glyph 0.

Text with Hebrew, Arabic or Syriac letters, or with `DIRECTION_RIGHT_TO_LEFT`, is always a
block. GDI+ has a bidirectional analysis of its own, that of Unicode before version
6.3. It is in `directions`, which also tells where its levels are not those of GDI's
text in `pillow_wmf.bidi`. Without right-to-left letters and without the flag there
is no analysis. What it finds has these effects:

| Property | Rule |
| --- | --- |
| Runs | End where the level changes. Brackets and other characters with a mirror image are runs of their own where they are read from right to left, and take the glyph of the other one |
| `DIRECTION_RIGHT_TO_LEFT` | Lines begin on the right, and near and far alignment change places. The margins keep their sides. The ellipsis is on the left, and tab stops count from the right |
| The same in vertical text | The first line is on the right. Nothing else changes, and the analysis begins from left to right |
| Text of the other direction | Is an object in its line with a line of its own, and can hold others. GDI+ looks for the last place to end the line inside of it and then before it |
| A line end at its edge | Needs a blank, a slash or a full-width digit there, and cannot be next to an opening bracket or before a closing one |
| No place to end a line | It ends before the object that crosses the margin, or within an object that begins the line |
| Blanks where an object goes on in the next line | Count for alignment and stay beside the next text. They have no width if the object begins the line |
| Places of glyphs | The right end of each one is an advance to the left of the one before. The glyph's left end is an advance further. This one is the font's at the size, without kerning or what has been added to fill the line, and with the tracking for glyphs that are paths |
| Kerning offsets | Move glyphs to the same side as in other text |

Hebrew's shaping engine hides joiners and direction marks by their glyphs, in fonts
with a GSUB table. A font that lacks one of these four characters has glyph 0 for
it, and then everything that is missing in a run of Hebrew is hidden and has no
width, so that no other font is asked for it.

Arabic has the forms, ligatures and cursive joins that `shaping` finds for GDI, from
the script `arab` or `DFLT`. With grid fitting or not, its glyphs have whole pixels. If
a run without blanks is too short, the rest goes to its two ends and not between
the letters, and GDI+ never stretches them with a kashida. Presentation forms are
drawn as they are. In a font without OpenType forms for Arabic the letters keep their
own glyphs, whatever presentation forms its character map has, and so do Hebrew letters
with points in a font without OpenType layout: no forms, no lam-alef and no composed
letters, and marks and points stand where they are. Syriac letters in a font without
OpenType forms for them do the same.

GDI+ is older than the Arabic letters from U+0750 to U+077F, and reads them from
left to right. Their engine turns the text around and takes their forms from that
order, so the first letter has its final form. Without marks it turns each character
around. With marks it turns each letter around with the marks after it, shapes and
positions the glyphs as text from right to left, and turns them back, so each
cluster's glyphs begin with its marks and DirectWrite has the cluster start at its
letter. GDI+ gives Line Services the glyphs of a run only as far as the start of
its last character's cluster, and those after it that start no cluster. So the
letter of a last cluster with marks is drawn nowhere and has no width, and its
marks stand where they would without a letter. Each mark before the first letter of
a run stands on a dotted circle, U+25CC, of its own, which begins its cluster as a
letter does: glyph 0 in a font without the circle. Letters without marks are
positioned turned around as well.

Syriac is shaped as Arabic is, from the script `syrc` or `DFLT`, with whole pixels
too, but no letter takes its isolated form. Alaph, which joins only the letter
before it, has forms of its own: med2 where it joins that letter and another
follows, fin3 at the end of a word after Dalath or Rish, and fin2 at the end of a
word after another letter that does not join it. The abbreviation mark (U+070F)
stays in the run, lets the letters on its two sides join, and is drawn without a
width. GDI+ has no script for N'Ko: its letters are Latin to it, go from left to
right and keep their nominal glyphs.

A format that asks for the digits of another script, by `NATIONAL` or `TRADITIONAL`
`digit_substitution` and a `digit_language` that has some, makes runs of the numbers
in the text: digits with the signs beside them and the separators between them.
DirectWrite is told of no substitution, and draws the digits as they are. Numbers
for Arabic are shaped as Arabic. `USER` is taken for that of an English Windows.

The characters of East Asia (`east_asia`) have scripts and classes of their own
that GDI+ knows. A line can end at either side of ideographs, kana and syllables of
Hangul, but not before a closing bracket, a full stop or a small kana, nor after an
opening bracket. U+3000 is a blank. In a font with a code page of East Asia some
signs and symbols of other scripts have the rules of ideographs, and quotation marks
those of brackets.

Lines are left out when less than a quarter of their height is free, or with
`LINE_LIMIT` any of it. The last line before that is filled up by `trimming`: with
characters, or with an ellipsis. With `NO_WRAP` every line is trimmed instead. An
ellipsis is the font's own or three dots, and is left out if it needs more than
half of the line.

The ellipsis for paths, `ELLIPSIS_PATH`, lays out lines without a limit of length.
Where one is longer than the room between the margins and the ellipsis fits, the
text itself changes: the ellipsis takes the place of characters before the last
backslash, as many as the begin of the line needs to fit, or else of characters in
the middle, with as much room on either side. The characters that it replaces are
kept as hidden dots, and the lines are laid out again.

GDI+ measures the begin of a line in the order of the text, also in text of both
directions: each object of another direction counts from its own begin. Where it
takes away the character after an object, Line Services gives it the last
character inside the object, which goes as well.

#### Upright text

In vertical text the characters of East Asia stay upright: the runs of UTF-16 code
units in `east_asia.UPRIGHT`, in `DrawString` and in a `DrawDriverString` of
characters. GDI+ realizes the font a second time without the turn, and draws these
runs with it. DirectWrite measures upright glyphs as if they were turned the other
way:

| Property | Rule |
| --- | --- |
| Advance | The height of the glyph's cell: from the font's `vmtx` table, or else its typographic ascender and descender |
| Place | The top of the cell is on the line, as far up as the font's top bearing and the glyph's top say, or the ascender. The cell is centred across, by the glyph's advance width and GDI's ascent and descent. A glyph that is a path has its width times the tracking for this |
| Clusters | A cluster of several glyphs advances by one cell, that of its last glyph. Its glyphs stand side by side by their advance widths in the font, and the cluster is centred across as one glyph of their sum |
| Forms | `DrawDriverString` takes the single substitutions of `vert`, in the default language of `DFLT` if the font has one. A block applies `vert`, `locl`, `ccmp`, `rlig` and `rvrn` |
| Whole pixels | The top and the bottom of the cell of a TrueType glyph are rounded to pixels, with halves up for the top and down for the bottom. Simulated bold makes the cell a pixel higher. Glyphs with PostScript outlines keep the cells of their design, for their advances too |
| Simulated bold without whole pixels | Makes the cell and its top a fiftieth of the em higher |
| Rounding and bearings in a block | Are measured across the device, whatever the direction of the text |
| Simulated italic | Slants the outline down the column by the lean of horizontal text, about the middle of the em; the glyph is otherwise realized as an upright one, so that simulated bold widens its pixels as there |
| Right to left | A glyph is drawn the height of its cell before the end of its place, times the tracking if it is a path |
| Positions | A block applies `vkrn`, `vpal`, `mark`, `mkmk` and `dist` of GPOS, for Hangul `vkrn` and `vpal`. A placement moves the glyph down the column and across it as its font units do, and the advances change nothing. A mark lies from the origin of its base by their anchors, and takes no part in the cluster. A cursive join moves the later glyph down the column by the difference of the anchors' heights, and gives the earlier one the distance of the anchors across as its width, by which it is centred |

Their measures are in `glyphs.upright_cell` and `CompatibleMeasures.cell`.

#### Clusters of letters and signs

GDI+ knows Sinhala, Tibetan, Mongolian, Khmer and Myanmar as scripts of their own. The
shaping library shapes the first three with its universal engine, and Khmer and
Myanmar with engines of their own that work alike (`shaped_glyphs._clustered`, with
an `_Engine` for each script):

| Step | Rule |
| --- | --- |
| Clusters | A letter or digit with the marks and signs after it, and a letter after a halant, coeng or virama. Marks after anything else stand on a dotted circle, U+25CC. In Khmer a second vowel sign begins a cluster of its own |
| Split vowel signs | Those of Sinhala and Tibetan that Unicode decomposes become their parts. Khmer's of two parts become U+17C1 and themselves |
| Order | Pre-base vowel signs (U+0DD9, U+0DDB, U+17C1 to U+17C3, U+1031, U+1084) move to the begin of their cluster, before a dotted circle too. Then coeng with ro, and Myanmar's medial ra. Kinzi moves after the letter that follows it |
| GSUB of the universal engine | In stages: `locl`, `ccmp`, `nukt`, `akhn`, `rphf`, `pref`, `rkrf`, `half`, `abvf`, `blwf`, `vatu`, `cjct` and `pstf`; then `isol`, `init`, `medi` and `fina` by the joining of letters; then `pres`, `abvs`, `blws`, `psts`, `haln`, `rlig`, `rclt` and `calt` |
| GSUB of Khmer and Myanmar | `locl`, `ccmp`, `rphf`, `pref`, `blwf`, `abvf`, `pstf` and `cfar`; then `pres`, `abvs`, `blws`, `psts`, `clig`, `rlig`, `rclt` and `calt` |
| GPOS | `kern`, `mark`, `mkmk`, `dist`, `abvm` and `blwm` |

The tables come from the script's tag (`sinh`, `tibt`, `mong`, `khmr`, `mym2`), or
else `latn` or `DFLT`. The scripts that are newer than GDI+, such as Balinese, are
Latin to it.

#### Hangul

The engine for Hangul (`hangul`) composes nothing: each syllable and each modern jamo
is a glyph of its own and a cluster, so that lines can end between modern jamo. A run
of a leading jamo and a vowel, and perhaps a trailing one, is one cluster if any of
them is old. A state machine finds these, and `hangul.TABLE` has its transitions.

| Table | Features |
| --- | --- |
| GSUB | `locl`, `rclt` and `ccmp`, and `ljmo`, `vjmo` and `tjmo` for the three parts of a cluster of jamo only |
| GPOS | None |

They come from the script `hang`, or else `DFLT`, and there from the language system
`KOR ` if the font has one, or else the default one. Upright text takes `vert`, `locl`
and `ccmp` instead, with the features of jamo. A combining mark after a syllable, a
jamo or another character of the run stands on a dotted circle, U+25CC, as a cluster
of the two. After a hyphen, a dash, a bullet, U+00A0, U+00D7 or a dotted circle the
marks belong to that character. Tone marks are runs of their own in GDI+, and the engine
does not see them.

#### Font fallback

GDI+ draws the characters of a block that the font lacks in another face, unless the
format has `NO_FONT_FALLBACK` or the font is a symbol font. A `DrawDriverString` and a
line never do: they draw glyph 0. In each run GDI+ shapes what is left with the font.
The characters before the first glyph that it lacks keep their glyphs as a run of
their own. Those that it lacks from there on are shaped by themselves with the face
that `emfplus.fallback` chooses for them, as far as that face stays the same:

| Characters | Faces, in this order |
| --- | --- |
| Scripts of East Asia | The font's links, then the default family and its links |
| For private use, U+E7C7 to U+E864 | None, as only the font of end-user defined characters would have them |
| Other characters for private use | The font's links, then the default family and its links |
| All others | The family that GDI+ names for the script, such as Segoe UI for Armenian and Georgian, or else Microsoft Sans Serif, Arial or Tahoma; then the font's links and those of the default family |

A face is taken only if it has a glyph for the character, in the style nearest to that
of the font, which simulates what it lacks. The links of a family are those of
`FontCollection.fallbacks`, the registry key `FontLink\SystemLink` on Windows. The
default family is the substitute for "MS Shell Dlg" in the collection's `aliases`, or
else MS UI Gothic, Gulim, PMingLiu or SimSun for the ANSI code page of East Asia.
`SystemFontCollection` finally takes the best ranked installed face that has the
character, as the host has other fonts than Windows. Without any face the character
keeps the font's glyph 0, and is reported as missing. A face that stands in is reported
as a substitution.

The face is drawn larger by the ratio of the font's cell height to its own, both
ascent and descent to the em, but at most by a tenth and never smaller. The height
of lines and the baseline stay those of the font, and so do the tabs and the ellipsis.
A number whose digits the format would substitute falls back as any other run does.

Underlines and strikeouts have whole pixels in thickness, and at least one. They
follow the [compositing](#compositing) mode and are anti-aliased if gray text
without grid fitting is. In a block every run and tab has its own. A strikeout is
that of the run's face at its size, and is not drawn if it is not between the font's
ascent and descent. The underlines of a line have one place and thickness, as Line
Services joins them: the means of those of the runs' faces, weighed by the lengths
of the runs. `hotkey_prefix` removes ampersands, and can underline the character
after one, with the underline of its face.

In any [brush](#brushes) but a solid one the glyphs follow the rules above for such
[text](#text). Underlines and strikeouts are strokes with a pen of the brush,
which tell it their bounds as any shape does.

Some strings are [omitted](#what-is-missing), and no part of them is drawn then.

## Modules

The record layer:

| Module | Holds |
| --- | --- |
| `fixed` | Records with fixed fields: state, transforms, modes, clips, `Clear`, and path and region fills |
| `drawing` | Records with rectangles, points or text |
| `system` | `Header`, `Comment`, `Object`, `SerializableObject`, `MultiFormatStart`, `SetTSGraphics`, `SetTSClip` |
| `brushes` | `SolidBrush`, `HatchBrush`, `TextureBrush`, `LinearGradientBrush`, `PathGradientBrush`, and their blends |
| `pens`, `paths`, `regions` | `Pen`; `Path`, `CustomLineCap`, `AdjustableArrowCap`; `Region` |
| `images` | `Bitmap`, `Palette`, `MetafileImage` |
| `objects` | `Font`, `StringFormat`, `ImageAttributes`, and decoding by object type |
| `effects` | The parameters of the eleven image effects |
| `encodings` | `Points`, `PathTypes`, `ClipRects` |
| `records`, `stream` | The envelope of a record; `Payload`, `payloads`, `ObjectAssembler`, `assemble` |
| `writer` | `Writer` |
| `validation` | What GDI+ accepts |
| `constants` | Enumerations and flags |

Playback:

| Module | Holds |
| --- | --- |
| `player` | `play`, which records play, the EMF+ state and the EMF+ records |
| `graphics` | `Graphics`, the target bitmap, and the bitmap for GDI; `WindowGraphics`, where that is the target |
| `table`, `saves` | `ObjectTable`, the objects that records name; `SavedStates`, the states that they save and restore |
| `gdi_records`, `dib_scaling` | `GdiRecords`, the `emf.player.Playback` with GDI+'s changes, and the bitmaps that GDI+ scales |
| `wmf_picture`, `wmf_records`, `display_recorder` | `play_wmf` and the conversion of a WMF, `WmfRecords`, and the recording DC for the conversion |
| `image_records`, `metafile_images`, `metafile_bitmap` | Image records in a file, where a metafile in one plays, and the bitmap that some play on |

The pixels, which depend on no file:

| Module | Holds |
| --- | --- |
| `single` | Single-precision [arithmetic](#arithmetic) and `Matrix` |
| `placement`, `coordinates` | The place of the picture; `Coordinates`, the page, world and container transforms of a state |
| `areas`, `clipping` | `Area`, the sets of pixels that clips and regions become; `Clipping`, the clip of a state |
| `aliased` | The spans of every [shape](#shapes) |
| `outline`, `scan` | Figures and the geometry of arcs, ellipses and splines; fixed-point polygons and their spans |
| `penstyle`, `dashes`, `linecaps`, `anchors`, `widening` | From a pen and an outline to the outline of the stroke |
| `hairline`, `pixel_outlines` | One-pixel strokes; the path around the pixels of an inset pen |
| `antialias` | The coverage of polygons |
| `blending`, `compositing` | A colour on the pixels of spans; the arithmetic of every [mode and quality](#compositing) |
| `inks` | `Ink`, the source of pixels for a [brush](#brushes), and the runs that it paints |
| `hatches`, `gradients`, `path_gradients`, `textures` | The pixels of each kind of brush |
| `pixels`, `image_files`, `decoders`, `gif_files` | Rows of premultiplied pixels of a raw bitmap or an image file, and what Windows' decoders do where Pillow does something else |
| `image_drawing`, `image_geometry` | The place of an [image](#images), and GDI+'s choice of steps and filters |
| `reduction`, `sampling` | The filters |
| `image_effects`, `effect_tables`, `effect_filters`, `red_eye` | [Effects](#effects), and the one that waits for its record |
| `driver_strings`, `glyphs` | [Text](#text) at given positions, and the glyphs of a font |
| `strings`, `line_breaking`, `directions`, `shaped_glyphs`, `marks`, `east_asia`, `hangul`, `fallback` | The layout of [strings](#strings): in lines and blocks, where lines end, text from right to left, marks, East Asia, font fallback, and the features of fonts |

Geometry does not depend on how an outline is filled: `scan.polygons` gives the
fixed-point figures to both rasterisers. Coverage does not depend on the colour,
and `blending` not on the shape.

## Limits

`Limits` bounds the bytes of a comment and of an assembled object, the records
of a comment, the points, rectangles, region nodes and other array items of a
record or object, and the saved states. A count or size that the data cannot hold
is malformed instead, and is found before anything is allocated. Playback counts
the bytes and records of all metafiles in a file against the same limits, once for
each time that one plays, and refuses more than
`metafile_images.MAX_NESTED_METAFILES` within each other. Other code that follows
embedded metafiles must bound their nesting itself.

Work follows the pixels that show and the number of points, not the numbers in
the file. Curves outside the clip are not flattened for fills, dashes outside it
are not widened, and of a scaled bitmap or image only the visible pixels are
calculated. Glyphs outside the clip are not realized, and their masks are kept up
to a limit for the sizes used last. The path of an inset pen is an exception: it depends on all pixels
of its stroke, so the rows outside the clip count as well. `Graphics` has three
allowances for a whole file, and as many again for all its GDI records:

| Parameter | Bounds |
| --- | --- |
| `max_geometry_points` | Points generated by curves, pens and dashes |
| `max_painted_pixels` | Pixels visited on the bitmap, and the edges and bands that lead to them |
| `max_bitmap_pixels` | The pixels of one image. A multiple of it bounds the work |

Work is all that takes time besides those: decoding and filtering images,
effects, the pixels of gradients, blending that has to go pixel by pixel, the
layout and the glyphs of text, and the bitmaps for GDI. It is counted in units of about 10 nanoseconds, so that no
mix of features takes much longer than another. Each charge stands beside the
code that it is for, as a constant whose name ends in `WORK`. The allowance is
`limits.BITMAP_WORK_FACTOR` units for each of the `max_bitmap_pixels`, and
`limits.CANVAS_WORK` more for each pixel of the picture. Change a charge together
with the speed of its code, and not to let a file pass.

The work of EMF+ records and that of GDI records also count together against one
such allowance, a `geometry.WorkClock`, and so do the other two allowances: a painted
pixel as `limits.PAINTED_PIXEL_WORK` and a generated point as `limits.POINT_WORK`.
A file that uses most of each allowance in turn therefore takes no longer than one
that uses all of one.

Passing a limit raises `ResourceLimitError`, which is never an omission. If a file
has too many records, objects or saved states it is a `PlaybackLimitError`, which
is a `PlaybackError` as well. `render` also refuses a picture of more pixels than
`max_painted_pixels`. A caller of `aliased` without a `GeometryBudget` gets a
default one for each figure.

## Native references

Most references for EMF+ are what GDI+ draws on a bitmap of its own, which is how
.NET and similar programs convert an EMF:

```csharp
var bitmap = new Bitmap(width, height);  // 32-bit ARGB
var graphics = Graphics.FromImage(bitmap);
graphics.Clear(Color.White);
graphics.DrawImage(metafile, new Rectangle(0, 0, width, height));
```

`render_emf_plus` in
[`scripts/windows_wmf_render.py`](../scripts/windows_wmf_render.py) makes the
same calls through the flat API: `GdipCreateMetafileFromEmf`,
`GdipCreateBitmapFromScan0` with `PixelFormat32bppARGB`,
`GdipGetImageGraphicsContext`, `GdipGraphicsClear` and `GdipDrawImageRectI`.
The other settings of the `Graphics` keep their defaults. Three things are
fixed or stricter:

- The bitmap has 96 DPI. A new one has the display's resolution.
- Every failure is an error. .NET ignores a metafile's failure to draw.
- `GdiplusStartup` asks for version 1. This is the default in the Windows
  headers and what .NET Framework and .NET Core 3 use, but .NET 5 and later
  ask for 2. Only version 2 anti-aliases the edges of images, in the smoothing
  modes that ask for it, and guesses the frame of a WMF without bounds from the
  window that the file sets. It can also select [other code](#arithmetic) for
  blending and scaling.

`render_wmf_plus` does the same with a WMF, which it loads from a file with
`GdipCreateMetafileFromFile`, as .NET's `new Metafile(path)` does.

A reference that is not opaque everywhere keeps its alpha, which a comparison
then includes.

With `window`, `render_emf_plus` and `render_wmf_plus` draw on a white device context
in memory instead, through `GdipCreateFromHDC`. It has a 32-bit DIB section, on which
GDI+ draws as on the bitmap of a window.

GDI+ takes the fonts of a metafile from DirectWrite's system collection, which
has those that the registry lists for the machine and the user. Fonts that only
the process has added, as for the GDI references, are not in it, and GDI+ then
draws in another font without saying so. `installed_fonts` in
[`scripts/emfplus_fonts.py`](../scripts/emfplus_fonts.py) therefore lists the test
fonts for the user while the references with EMF+ text are drawn:

- It writes registry values that name the files in `test/fonts`, has DirectWrite
  read them, and deletes them at the end. No file is copied.
- Windows gives the listed fonts to GDI as well, and takes them back a moment
  after the values are gone. `installed_fonts` waits for that.
- It is an error if DirectWrite finds no font of the family or one with other
  bytes, if GDI+ finds another family, or if the file names a family that is not
  among the test fonts.
- `update-goldens.py` therefore draws these references last, in a process of
  their own, when GDI's are finished.
- `system_links` writes the links that `LINKS` in
  [`scripts/kerning_font.py`](../scripts/kerning_font.py) has for the fonts of the
  references into the machine's key `FontLink\SystemLink`, which GDI+ reads at its
  first font fallback in a process, and deletes them at the end. That needs the
  rights of an administrator, as the hosted runners have. The fonts that they link
  to are installed with the others.

The [`emfplus-text` probe](../scripts/probe-windows-emfplus-text.py) shows whether
that works and that nothing stays behind. It also draws smoothed text for
comparison by eye.

The [`emfplus-reference` probe](../scripts/probe-windows-emfplus-reference.py)
shows what the result depends on. It varies the format and the resolution of
the bitmap, and compares the result with .NET's and with version 2.

The [`emfplus-dc-target` probe](../scripts/probe-windows-emfplus-dc-target.py)
draws pictures on device contexts too, as `Graphics.FromHdc` does, and shows where
the result is another than on a bitmap. It draws every `emfplus-` fixture, so it also
tells which of them need a copy for [the window](#fixtures).

### Fixtures

A metafile under `test/compatibility` whose name starts with `emfplus-` has a
GDI+ reference. Everything else has a GDI one, even if it contains EMF+ records.
A name that starts with `emfplus-window-` is for a copy of an `emfplus-` file whose
picture is another one in a window, which its reference shows. Without such a copy
the one reference is for both, and the comparisons play the file in both modes. In a
window they leave out the opacity that a reference may have.
[`reference_cases.py`](../scripts/reference_cases.py) holds these rules for the
[reference workflow](../.github/workflows/update-goldens.yml), its Linux
preflight and the comparisons.

The scripts that make them have one subject each:

| Script | Fixtures |
| --- | --- |
| [`emfplus_fixtures.py`](../scripts/emfplus_fixtures.py) | Playback, GDI+'s device context, and what fits nowhere else |
| [`emfplus_record_fixtures.py`](../scripts/emfplus_record_fixtures.py) | Records that only other programs than GDI+ could write |
| [`emfplus_gdi_fixtures.py`](../scripts/emfplus_gdi_fixtures.py) | GDI records that GDI+ plays |
| [`emfplus_get_dc_corpus_fixtures.py`](../scripts/emfplus_get_dc_corpus_fixtures.py) | The GDI records after `GetDC` that real files have, with their values |
| [`emfplus_wmf_fixtures.py`](../scripts/emfplus_wmf_fixtures.py) | WMF files |
| [`emfplus_coordinate_fixtures.py`](../scripts/emfplus_coordinate_fixtures.py) | Transforms and states |
| [`emfplus_clipping_fixtures.py`](../scripts/emfplus_clipping_fixtures.py) | Clips and regions |
| [`emfplus_shape_fixtures.py`](../scripts/emfplus_shape_fixtures.py) | Shapes |
| [`emfplus_antialias_fixtures.py`](../scripts/emfplus_antialias_fixtures.py) | Shapes with anti-aliasing |
| [`emfplus_cap_fixtures.py`](../scripts/emfplus_cap_fixtures.py) | Custom line caps |
| [`emfplus_compositing_fixtures.py`](../scripts/emfplus_compositing_fixtures.py) | Modes, qualities and opacity |
| [`emfplus_brush_fixtures.py`](../scripts/emfplus_brush_fixtures.py) | Hatches, gradients and textures |
| [`emfplus_image_fixtures.py`](../scripts/emfplus_image_fixtures.py) | Images |
| [`emfplus_effect_fixtures.py`](../scripts/emfplus_effect_fixtures.py) | Image effects |
| [`emfplus_turned_fixtures.py`](../scripts/emfplus_turned_fixtures.py) | Turned and mirrored metafiles |
| [`emfplus_degenerate_fixtures.py`](../scripts/emfplus_degenerate_fixtures.py) | Degenerate geometry: shapes, pens, brushes and images where sizes, turns or transforms vanish |
| [`emfplus_text_fixtures.py`](../scripts/emfplus_text_fixtures.py) | Text in the controlled font, unsmoothed or clipped to the insides of strokes |
| [`emfplus_string_fixtures.py`](../scripts/emfplus_string_fixtures.py) | The same for strings that GDI+ lays out |

Run `python scripts/generate-emf-fixtures.py`, or `generate-wmf-fixtures.py` for
WMFs, whose names are in [`local_regressions.py`](../scripts/local_regressions.py),
and commit the file without a PNG. The name of a file without EMF+ starts with
`emfplus-plain-`. The generators also write the copies for the window of the
fixtures that `OTHER_IN_WINDOW` in [`emfplus_fixtures.py`](../scripts/emfplus_fixtures.py)
names. A new fixture belongs there if `render` draws it differently in the two modes.

A file therefore draws at 1:1 on 128 pixels if its frame has 127. Frames are in
0.01 mm, and few devices make 127 pixels exact. The fixtures use one with 4
pixels to the millimetre, for which a pixel is 25 units.

`reference_compare.py` plays these fixtures in the GDI+ modes, so a fixture
must not need anything that is an omission.

## Tests

`test/unit/emfplus` has the rules one at a time, and the [fixtures](#fixtures)
compare them together with Windows:

| Tests `test_emfplus_...` | Fixtures `emfplus-...` | Subject |
| --- | --- | --- |
| `records`, `objects`, `encodings`, `stream`, `validation`, `writer` | | The bytes of every record and object type, specified by hand, with truncated, extended and damaged variants |
| `player`, `gdi_records` | `get-dc-`, `records-`, `plain-` | Which records play, what is missing, and the calls that GDI gets |
| `window` | `window-` | What differs in a window |
| `wmf`, `wmf_files` | `wmf-` | WMF files |
| `coordinates` | `coordinates-` | Transforms and states. Its first test has corners that GDI+ itself calculated for the GDI half of a dual file |
| `clipping` | `clipping-` | Clips and regions, also against those that GDI+ recorded for GDI |
| `shapes`, `antialias` | `shapes-`, `antialias-` | Shapes, the latter also by counting the samples one by one |
| `caps` | `custom-` | Custom line caps |
| `compositing` | `compositing-` | Modes, qualities and opacity |
| `gradients`, `inks` | `brushes-` | Brushes |
| `images`, `image_records`, `metafile_images` | `images-`, `turned-` | Images alone and in playback, and metafiles in image records |
| `effects` | `effects-` | Image effects |
| `text` | `text-` | Text at given positions |
| `strings`, `line_breaking`, `directions`, `marks`, `east_asia`, `hangul`, `fallback` | `string-` | The layout of strings, the bidirectional analysis, Hangul and font fallback |
| `work` | | That every kind of work counts, and that what does not show is not done |

The external corpus of [real files](emfplus-corpus.md) has a survey that checks
the record layer on them.
