"""WMF records whose payloads are truncated, inconsistent or oddly numbered.

Each program draws one case per cell and follows it with a dot, so both the
effect of the damaged record and continued playback are visible. Records are
raw words: the typed classes cannot express most of them.
"""

from dataclasses import replace
from itertools import chain, product
from pathlib import Path
from struct import pack

from pillow_wmf import Metafile
from pillow_wmf.wmf import RECORD_CLASSES, RecordType, fixed, variable
from pillow_wmf.wmf.objects import Font, Palette
from pillow_wmf.wmf.records import FixedRecord, UnknownRecord

RED, GREEN, BLUE = 0x0000FF, 0x00AA00, 0xCC4400
PATCOPY, SRCCOPY = 0xF00021, 0xCC0020


def words(*values):
    return pack(f"<{len(values)}H", *(value & 0xFFFF for value in values))


def raw(function, payload):
    return UnknownRecord(int(function), payload)


def program(records, objects=0):
    result = Metafile.build(records)
    return replace(result, header=replace(result.header, object_count=objects))


def dot(x, y):
    return fixed.SetPixel(0, y, x)


def grid(cases, size, columns):
    """(x, y, case) for cells of ``size`` pixels, row by row."""
    for index, case in enumerate(cases):
        yield index % columns * size, index // columns * size, case


def fixed_layouts():
    """Every fixed-size record one word short, then a shape that shows the DC state."""
    short = [
        kind
        for kind, cls in sorted(RECORD_CLASSES.items())
        if issubclass(cls, FixedRecord) and cls.fields and kind != RecordType.SETLAYOUT
    ]
    records = [
        fixed.CreatePenIndirect(0, 0, 0, RED),
        fixed.SelectObject(0),
        fixed.CreateBrushIndirect(0, 0xFFCC88, 0),
        fixed.SelectObject(1),
    ]
    for x, y, kind in grid(short, 12, 10):
        size = len(RECORD_CLASSES[kind](**dict.fromkeys(RECORD_CLASSES[kind].fields, 0)).payload())
        records += [raw(kind, words(*[3] * (size // 2 - 1))), fixed.Rectangle(y + 9, x + 9, y + 2, x + 2)]
    # One word is all that native playback requires of SetLayout.
    records += [
        raw(RecordType.SETLAYOUT, words(1)),
        fixed.Rectangle(126, 12, 110, 2),
        raw(RecordType.SETLAYOUT, words(0)),
        fixed.Rectangle(126, 60, 118, 50),
    ]
    return program(records, 4)


def points():
    """Polygon, polyline and polypolygon counts that disagree with the record size."""

    def triangle(x, y):
        return (x + 2, y + 2, x + 13, y + 3, x + 3, y + 12)

    def cases(x, y):
        p = triangle(x, y)
        for function in (RecordType.POLYGON, RecordType.POLYLINE):
            yield raw(function, words(3, *p))
            yield raw(function, words(4, *p))
            yield raw(function, words(3, *p[:5]))
            yield raw(function, words(3, *p, 7, 7, 7))
            yield raw(function, words(0x8003, *p))
            yield raw(function, words(2, *p))
            yield raw(function, words(0))
            yield raw(function, b"")
        poly = RecordType.POLYPOLYGON
        yield raw(poly, words(1, 3, *p))
        yield raw(poly, words(2, 3, *p))
        yield raw(poly, words(1, 4, *p))
        yield raw(poly, words(2, 3, 3, *p))
        yield raw(poly, words(1, 3, *p, 9))
        yield raw(poly, words(0, 3, *p))
        yield raw(poly, words(0xFFFF, 3, *p))
        yield raw(poly, words(1))
        yield raw(poly, b"")

    count = len(list(cases(0, 0)))
    records = [
        fixed.CreatePenIndirect(0, 0, 0, RED),
        fixed.SelectObject(0),
        fixed.CreateBrushIndirect(0, 0xFFCC88, 0),
        fixed.SelectObject(1),
    ]
    for x, y, index in grid(range(count), 16, 8):
        records += [list(cases(x, y))[index], dot(x + 14, y + 14)]
    return program(records, 2)


def text():
    """Text counts, coordinates, rectangles and advances against the record size."""
    font = Font(height=-10, weight=400, quality=3, face_name=b"Pillow WMF Test".ljust(32, b"\0"))

    def pair(text):
        return tuple(chain.from_iterable([text[i] | (text + b"\0")[i + 1] << 8] for i in range(0, len(text), 2)))

    ab, odd = pair(b"AB"), pair(b"ABA")

    def cases(x, y):
        out, ext = RecordType.TEXTOUT, RecordType.EXTTEXTOUT
        yield raw(out, words(2, *ab, y, x))
        yield raw(out, words(2, *ab, 0, 0, y, x))  # The coordinates are the last two words.
        yield raw(out, words(3, *ab, 65, x))  # The text may run into the coordinates: y is also "A".
        yield raw(out, words(7, *ab, y, x))
        yield raw(out, words(0x8002, *ab, y, x))
        yield raw(out, words(2, *ab))
        yield raw(out, words(2))
        yield raw(ext, words(y, x, 2, 0, *ab))
        yield raw(ext, words(y, x, 4, 0, *ab))
        yield raw(ext, words(y, x, 0x8002, 0, *ab))
        yield raw(ext, words(y, x, 3, 0, *odd, 9, 4))  # Too few advances: none are used.
        yield raw(ext, words(y, x, 3, 0, *odd, 9, 4, 6))
        yield raw(ext, words(y, x, 3, 0, *odd, 9, 4, 6, 77))
        yield raw(ext, words(y, x, 2, 2, x, y, x + 20))
        yield raw(ext, words(y, x, 2, 2, x, y, x + 20, y + 9))
        yield raw(ext, words(y, x, 2, 2, x, y, x + 20, y + 9, *ab))
        yield raw(ext, words(y, x, 2, 0x2000, *ab, 9, 0, 9))
        yield raw(ext, words(y, x, 2, 0x2000, *ab, 9, 2, 9, 0))
        yield raw(ext, words(y, x, 2))

    count = len(list(cases(0, 0)))
    records = [
        variable.CreateFontIndirect(font),
        fixed.SelectObject(0),
        fixed.SetTextColor(BLUE),
        fixed.SetBkColor(0xAADDEE),
    ]
    for x, y, index in grid(range(count), 25, 5):
        records += [list(cases(x + 2, y + 3))[index], dot(x + 23, y + 20)]
    return program(records, 1)


def region(scans, *, kind=6, size=None, count=None, trailing=None, extra=()):
    """Region words; each scan is (endpoint count, top, bottom, endpoints)."""
    body = []
    for endpoints, top, bottom, values in scans:
        body += [endpoints, top, bottom, *values, endpoints if trailing is None else trailing]
    size = 22 + len(body) * 2 if size is None else size
    return words(0, kind, 0, 0, size, len(scans) if count is None else count, 2, 0, 0, 128, 128, *body, *extra)


def regions():
    """Region headers and scans, each painted if it was created in slot 1."""

    def cases(x, y):
        left, top, right, bottom = x + 2, y + 2, x + 12, y + 12
        scan = (2, top, bottom, (left, right))
        yield region([scan])
        yield region([scan], kind=5)
        yield region([scan], trailing=9)
        yield region([scan], size=0)
        yield region([scan], size=len(region([scan])) - 11)  # One byte below the native minimum.
        yield region([scan], size=len(region([scan])) - 10)
        yield region([scan], size=0xFFFF)
        yield region([scan], count=2)
        yield region([scan], count=0)  # Native playback creates an empty region.
        yield region([(3, top, bottom, (left, left + 4, right))])
        yield region([(1, top, bottom, (left, right))])
        yield region([(0x8002, top, bottom, (left, right))])
        yield region([(2, top, bottom, (right, left))])
        yield region([(2, bottom, top, (left, right))])
        yield region([(4, top, bottom, (left + 6, right, left, left + 4))])
        yield region([(2, top + 5, bottom, (left, right)), (2, top, top + 4, (left, right))])
        yield region([(2, top, bottom, (left, right)), (2, top + 5, bottom, (left, right + 2))])
        yield region([], extra=(0,) * 5)
        yield region([], extra=(0,) * 6)
        yield region([])
        yield region([scan])[:-2]
        yield region([scan], extra=(1, 2, 3))

    count = len(list(cases(0, 0)))
    records = [fixed.CreateBrushIndirect(0, RED, 0), fixed.SelectObject(0)]
    for x, y, index in grid(range(count), 16, 8):
        records += [
            raw(RecordType.CREATEREGION, list(cases(x, y))[index]),
            fixed.PaintRegion(1),
            # An empty region clips the dash away; a failed one clears the clip.
            fixed.SelectClipRegion(1),
            fixed.MoveTo(y + 14, x + 2),
            fixed.LineTo(y + 14, x + 10),
            fixed.SelectClipRegion(0),
            fixed.DeleteObject(1),
            dot(x + 14, y + 14),
        ]
    return program(records, 2)


def objects():
    """Damaged creations, each followed by a pen that takes the first free slot.

    The saved DC deselects each case's objects before they are deleted.
    """
    entries = ((255, 0, 0, 0), (0, 255, 0, 0))
    dib = pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 0, 0, 0, 0, 0) + bytes(range(16))
    cases = (
        raw(RecordType.CREATEPENINDIRECT, words(0, 3, 0, 255)),
        raw(RecordType.CREATEPENINDIRECT, words(0)),
        raw(RecordType.CREATEBRUSHINDIRECT, words(0, 255, 0)),
        raw(RecordType.CREATEFONTINDIRECT, words(*range(8))),
        raw(RecordType.CREATEFONTINDIRECT, words(*range(9))),
        raw(RecordType.CREATEPALETTE, words(0x300)),
        raw(RecordType.CREATEPALETTE, words(0x300, 0)),
        raw(RecordType.CREATEPALETTE, words(0x300, 3) + bytes(chain(*entries))),
        raw(RecordType.CREATEPALETTE, words(0x301, 2) + bytes(chain(*entries))),
        raw(RecordType.CREATEPALETTE, words(0x300, 2) + bytes(chain(*entries))),
        raw(RecordType.CREATEPATTERNBRUSH, bytes(20)),
        raw(RecordType.CREATEPATTERNBRUSH, words(0, 8, 1, 2) + bytes((1, 1)) + bytes(24)),
        raw(RecordType.CREATEREGION, words(0, 6, 0, 0, 22)),
        raw(RecordType.DIBCREATEPATTERNBRUSH, words(5)),
        raw(RecordType.DIBCREATEPATTERNBRUSH, words(5, 0)),
        raw(RecordType.DIBCREATEPATTERNBRUSH, words(5, 0) + dib[:38]),
        raw(RecordType.DIBCREATEPATTERNBRUSH, words(5, 0) + dib),
        raw(RecordType.CREATEBRUSHINDIRECT, words(3, 255, 0, 0)),
        raw(RecordType.CREATEBRUSHINDIRECT, words(0xFFFF, 255, 0, 2)),
        raw(RecordType.CREATEBRUSHINDIRECT, words(2, 255, 0, 9)),
    )
    records = []
    for x, y, case in grid(cases, 16, 8):
        records += [
            fixed.SaveDC(),
            case,
            fixed.CreatePenIndirect(0, 3, 0, GREEN),
            fixed.SelectObject(0),  # The damaged object when it exists, else the pen.
            fixed.Rectangle(y + 12, x + 12, y + 3, x + 3),
            fixed.RestoreDC(-1),
            fixed.DeleteObject(0),
            fixed.DeleteObject(1),
            dot(x + 14, y + 14),
        ]
    return program(records, 2)


def references():
    """Each object kind passed to every record that takes a handle."""
    scan = (2, 0, 128, (0, 64))
    creations = (
        fixed.CreatePenIndirect(0, 3, 0, GREEN),
        fixed.CreateBrushIndirect(0, 0xFFCC88, 0),
        variable.CreateFontIndirect(Font(height=-10)),
        variable.CreatePalette(Palette(entries=((255, 0, 0, 0),))),
        raw(RecordType.CREATEREGION, region([scan])),
    )
    uses = (
        fixed.SelectObject,
        fixed.SelectPalette,
        fixed.SelectClipRegion,
        fixed.PaintRegion,
        fixed.InvertRegion,
        lambda index: fixed.FillRegion(index, 2),
        lambda index: fixed.FillRegion(1, index),
        lambda index: fixed.FrameRegion(index, 2, 2, 2),
    )
    records = []
    for x, y, (create, use) in grid(list(product(creations, uses)), 16, 8):
        records += [
            fixed.SaveDC(),
            fixed.IntersectClipRect(y + 12, x + 12, y + 1, x + 1),
            fixed.CreateBrushIndirect(0, 0xFFFFFF, 0),
            raw(RecordType.CREATEREGION, region([(2, y + 4, y + 8, (x + 2, x + 9))])),
            fixed.CreateBrushIndirect(0, RED, 0),
            fixed.SelectObject(0),
            create,
            use(3),
            fixed.Ellipse(y + 18, x + 18, y + 5, x + 5),
            fixed.RestoreDC(-1),
            *(fixed.DeleteObject(index) for index in range(4)),
            dot(x + 14, y + 14),
        ]
    return program(records, 4)


def brushes():
    """Hatches beyond the public six, and pens standing in for region brushes."""
    records = [fixed.SetTextColor(GREEN), fixed.SetBkColor(0xAADDEE)]
    box = region([(2, 0, 128, (0, 128))])
    for index, (mode, operation, hatch) in enumerate(product((2, 1), ("rectangle", "pat_blt"), range(6, 14))):
        x, y = index % 16 * 8, index // 16 * 16
        records += [
            fixed.SaveDC(),
            fixed.SetBkMode(mode),
            fixed.CreateBrushIndirect(2, BLUE, hatch),
            fixed.SelectObject(0),
            fixed.Rectangle(y + 12, x + 7, y, x) if operation == "rectangle" else fixed.PatBlt(0x5A0049, 12, 7, y, x),
            fixed.RestoreDC(-1),
            fixed.DeleteObject(0),
            dot(x + 4, y + 14),
        ]
    for index, (operation, style, width) in enumerate(product(("fill", "frame"), range(8), (0, 3))):
        x, y = index % 16 * 8, 32 + index // 16 * 16
        records += [
            fixed.SaveDC(),
            fixed.IntersectClipRect(y + 12, x + 7, y, x),
            fixed.CreatePenIndirect(style, width, 0, RED),
            raw(RecordType.CREATEREGION, box if operation == "fill" else region([(2, y, y + 12, (x, x + 7))])),
            fixed.FillRegion(1, 0) if operation == "fill" else fixed.FrameRegion(1, 0, 3, 2),
            fixed.RestoreDC(-1),
            fixed.DeleteObject(0),
            fixed.DeleteObject(1),
            dot(x + 4, y + 14),
        ]
    return program(records, 2)


def transfers():
    """Bitmap transfers by function word: any word but the documented ones reads a stretch layout."""
    bitmap = words(0, 8, 8, 2) + bytes((1, 1)) + bytes((0xF0, 0, 0xCC, 0, 0xAA, 0, 0xFF, 0) * 2)
    dib = pack("<IiiHHIIiiII", 40, 4, 4, 1, 24, 0, 0, 0, 0, 0, 0) + bytes(i * 5 for i in range(48))
    rop, pat = (SRCCOPY & 0xFFFF, SRCCOPY >> 16), (PATCOPY & 0xFFFF, PATCOPY >> 16)

    def cases(x, y):
        for source, low in ((bitmap, 0x22), (dib, 0x40)):
            exact = {0x22: 0x0922, 0x40: 0x0940}[low]
            blit = words(*rop, 0, 0, 12, 12, y + 1, x + 1)
            stretch = words(*rop, 4, 4, 0, 0, 12, 12, y + 1, x + 1)
            bare = words(*pat, 4, 4, 0, 0, 0, 12, 12, y + 1, x + 1)
            yield raw(exact, blit + source)
            yield raw(low, blit + source)
            yield raw(low, stretch + source)
            yield raw(0x0500 | low, stretch + source)
            yield raw(0x0500 | low + 1, stretch + source)
            yield raw(exact, words(*pat, 0, 0, 0, 12, 12, y + 1, x + 1))
            yield raw(0x0B00 | low, bare)
            yield raw(0x0B00 | low + 1, bare)
            yield raw(0x0C00 | low + 1, bare + words(0))
            yield raw(exact, blit)
            yield raw(exact, blit + source[:6])
            yield raw(exact | 1, stretch[:-2])
        for fields in ((0, 4, 0, 0, 0, 12, 12, y + 1, x + 1),):
            yield raw(RecordType.SETDIBTODEV, words(*fields) + dib)
            yield raw(RecordType.SETDIBTODEV, words(*fields) + dib[:20])
            yield raw(RecordType.SETDIBTODEV, words(*fields[:7]))
        for code in (rop, pat):
            fields = (*code, 0, 4, 4, 0, 0, 12, 12, y + 1, x + 1)
            yield raw(RecordType.STRETCHDIB, words(*fields) + dib)
            yield raw(RecordType.STRETCHDIB, words(*fields) + dib[:20])
            yield raw(RecordType.STRETCHDIB, words(*fields) + dib[:4])
            yield raw(RecordType.STRETCHDIB, words(*fields[:9]))

    count = len(list(cases(0, 0)))
    records = [fixed.CreateBrushIndirect(0, 0xFFCC88, 0), fixed.SelectObject(0)]
    for x, y, index in grid(range(count), 16, 8):
        records += [list(cases(x, y))[index], dot(x + 14, y + 14)]
    return program(records, 1)


def palettes():
    """Palette edits and references, shown by a palette-index pixel and brush."""
    red = bytes((255, 0, 0, 1))
    cases = (
        raw(RecordType.SETPALENTRIES, words(0, 1) + red),
        raw(RecordType.SETPALENTRIES, words(0, 2) + red),
        raw(RecordType.SETPALENTRIES, words(0)),
        raw(0x0137, words(0, 1) + red),  # Any other word with this low byte animates.
        raw(RecordType.ANIMATEPALETTE, words(0, 1) + red),
        raw(RecordType.ANIMATEPALETTE, words(0, 2) + red),
        raw(RecordType.ANIMATEPALETTE, words(0)),
        fixed.SelectPalette(1),
        fixed.SelectPalette(9),
        fixed.SelectClipRegion(9),
    )
    records = []
    for flags in (0, 1):
        for x, y, case in grid(cases, 16, 8):
            y += flags * 64
            records += [
                variable.CreatePalette(Palette(entries=((0, 0, 255, flags), (0, 255, 0, flags)))),
                fixed.SelectPalette(0),
                fixed.RealizePalette(),
                case,
                fixed.CreateBrushIndirect(0, 0x01000000, 0),
                fixed.SelectObject(1),
                fixed.PatBlt(PATCOPY, 10, 10, y + 2, x + 2),
                fixed.DeleteObject(1),
                fixed.DeleteObject(0),
                dot(x + 14, y + 14),
            ]
    return program(records, 2)


def cases():
    yield "fixed-layouts", fixed_layouts()
    yield "points", points()
    yield "text", text()
    yield "regions", regions()
    yield "objects", objects()
    yield "references", references()
    yield "brushes", brushes()
    yield "transfers", transfers()
    yield "palettes", palettes()


def main():
    destination = Path(__file__).resolve().parents[1]
    destination = destination / "test" / "compatibility" / "wmf" / "malformed-records"
    destination.mkdir(parents=True, exist_ok=True)
    for name, metafile in cases():
        (destination / f"{name}.wmf").write_bytes(metafile.to_bytes())


if __name__ == "__main__":
    main()
