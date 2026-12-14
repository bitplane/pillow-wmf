# EMF+ records

`pillow_wmf.emfplus` decodes and encodes EMF+ (GDI+) records, which EMF files
carry in comment records. It covers records only: playback does not use them
yet, and files with EMF+ draw as [docs/emf.md](emf.md) describes.

The published format is [MS-EMFPLUS](https://learn.microsoft.com/en-us/openspecs/windows_protocols/ms-emfplus/).
Where it is ambiguous, or GDI+ reads or writes something else, the package
follows GDI+; see [Differences from the specification](#differences-from-the-specification).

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

## Contents

| Module | Classes |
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
| `stream` | `Payload`, `payloads`, `ObjectAssembler`, `assemble` |
| `validation` | What GDI+ accepts |
| `constants` | Enumerations and flags |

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
| Multi-format records | Reserved | A list of versions starts them, and one section plays |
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
- An effect whose parameters `effect_accepted` refuses applies with default
  parameters. That includes a `SerializableObject` record that ends after its
  identifier, which has no typed form.
- `file_header` returns the header that makes GDI+ play a file as EMF+.

Pass these functions an interpreted record or object, since they take an
opaque one as malformed. Whether GDI+ can decode a compressed image, find a
font or play an embedded metafile is not checked.

## Limits

`Limits` bounds the bytes of a comment and of an assembled object, the records
of a comment, and the points, rectangles, region nodes and other array items
of a record or object. Exceeding one raises `ResourceLimitError`. A count or
size that the data cannot hold is malformed instead, and is found before
anything is allocated. Code that follows embedded metafiles must bound their
nesting itself.

## Tests

`test/unit/emfplus` specifies the bytes of every record and object type by
hand, and round-trips truncated, extended and damaged variants of each, and
every EMF in the test suite. The external corpus of [real
files](emfplus-corpus.md) has a survey that checks the same.
