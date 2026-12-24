"""Valid forms of WMF and EMF files that hardly any program writes, one per cell.

Each cell draws something else if its form is read as a more usual one: the
colours of a bitmap differ from those that another colour usage gives, the
brush that a cell selects depends on the slots that the records before it took,
and a size in micrometres would change a cell's shape where it does not count.
"""

import struct
from dataclasses import replace

import emf_drawing
from emf_feature_fixtures import (
    ALTERNATE,
    BS_DIBPATTERN,
    BS_HATCHED,
    BS_NULL,
    BS_SOLID,
    HALFTONE,
    PS_ENDCAP_FLAT,
    PS_ENDCAP_ROUND,
    PS_GEOMETRIC,
    PS_JOIN_MITER,
    PS_NULL,
    PS_SOLID,
    SRCCOPY,
    _brush_offsets,
    ext_text_w,
    gradient,
    mono_dib,
    palette_dib,
    poly_text,
    rgb_dib,
    source_fields,
    text_font,
)
from verbatim_recorder import VerbatimRecorder

from pillow_wmf import PlaceableHeader
from pillow_wmf.bitmap import encode_dib
from pillow_wmf.emf import Metafile, UnknownRecord, bitmaps, fixed, text, variable
from pillow_wmf.mapping import REFERENCE_DEVICE
from pillow_wmf.objects import BitmapData, FontRequest
from pillow_wmf.wmf import UnknownRecord as UnknownFunction

RED, GREEN, BLUE, ORANGE = 0x0000FF, 0x00A000, 0xFF0000, 0x0080FF
DIB_PAL_COLORS, DIB_PAL_INDICES = 1, 2
BS_PATTERN = 3
MM_ISOTROPIC = 7
CELL, SMALL = 16, 8


def words(*values):
    return struct.pack(f"<{len(values)}I", *(value & 0xFFFFFFFF for value in values))


def corner(index):
    return index % 8 * CELL, index // 8 * CELL


def frame(size):
    (px, py), (mx, my) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    return 0, 0, round(size * mx * 100 / px), round(size * my * 100 / py)


# Headers

EMF_FORMAT, EPS_FORMAT = 0x464D4520, 0x46535045
EMF_VERSION = 0x10000
EPS = b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 16 16\n0 0 16 16 rectfill\n%%EOF\n"
# The pixels are half as high as the millimetres make them, which a mode with square units shows.
MICROMETRES = (270933, 101600)
DESCRIPTION = "Pillow\0Rare\0\0"


def picture(color):
    """A block that fills the cell, and a dark square in units whose shape the header's device gives."""
    return [
        fixed.CreateBrushIndirect(1, BS_SOLID, color, 0),
        fixed.SelectObject(1),
        fixed.Rectangle(1, 1, CELL - 1, CELL - 1),
        fixed.SelectObject(0x80000004),
        fixed.SetMapMode(MM_ISOTROPIC),
        fixed.SetWindowExtEx(100, 100),
        fixed.SetViewportExtEx(12, 12),
        fixed.Rectangle(20, 20, 90, 90),
    ]


def with_header(records, *, extension=0, description=None, pixel_format=b"", tail=b"", version=EMF_VERSION, size=CELL):
    """An EMF whose header has the first ``extension`` bytes after its 88, then what is given, each aligned."""
    metafile = Metafile.build(records, frame=frame(size), bounds=(0, 0, size - 1, size - 1))
    extra = bytearray(struct.pack("<III2i", 0, 0, 0, *MICROMETRES)[:extension])
    length = offset = 0
    if description is not None:
        data = description.encode("utf-16-le")
        length, offset = len(description), 88 + len(extra)
        extra += data + bytes(-len(data) % 4)
    if pixel_format:
        struct.pack_into("<II", extra, 0, len(pixel_format), 88 + len(extra))
        extra += pixel_format
    header = replace(
        metafile.header,
        extra=bytes(extra) + tail,
        description_length=length,
        description_offset=offset,
        version=version,
    )
    metafile = replace(metafile, header=header)
    return replace(metafile, header=metafile._canonical_header())


# A PIXELFORMATDESCRIPTOR for a double-buffered OpenGL window of 24 bits.
PIXEL_FORMAT = struct.pack("<HHI2B", 40, 1, 0x25, 0, 24) + bytes(13) + bytes((24, 8)) + bytes(15)


def formats(index, *entries, count=None, order=None, size=CELL, top=0):
    """A comment with ``entries`` of (signature, version, data) for a cell, the data in the ``order`` given."""
    x, y = index % (128 // size) * size, top + index // (128 // size) * size
    prefix = struct.pack(
        "<II4iI", 0x43494447, 0x40000004, x, y, x + size, y + size, len(entries) if count is None else count
    )
    start, places, data = len(prefix) + 16 * len(entries), {}, b""
    for place in order or range(len(entries)):
        places[place] = start + len(data)
        data += entries[place][2] + bytes(-len(entries[place][2]) % 4)
    table = b"".join(
        words(signature, version, len(blob), places[place]) for place, (signature, version, blob) in enumerate(entries)
    )
    return variable.Comment(prefix + table + data)


HEADERS = (
    {},
    {"description": DESCRIPTION},  # Long enough for both extensions, which are not there.
    {"description": "a\0b\0\0"},  # Long enough for one.
    {"extension": 12},
    {"extension": 12, "tail": bytes(4)},
    {"extension": 12, "description": DESCRIPTION},
    {"extension": 12, "pixel_format": PIXEL_FORMAT},
    {"extension": 20},
    {"extension": 20, "description": DESCRIPTION},
    {"extension": 20, "pixel_format": PIXEL_FORMAT},
    {"extension": 20, "description": DESCRIPTION, "pixel_format": PIXEL_FORMAT},
    {"extension": 20, "tail": words(*range(1, 9))},
    {"version": 0},
    {"version": 1},
    {"version": 0x10001},
    {"version": 0x20000},
    {"version": 0xFFFFFFFF},
)


def header_sheet():
    """A row for each kind of header, then comments with several formats: the red pictures are not to be drawn."""
    records = []
    for index, header in enumerate(HEADERS):
        records.append(formats(index, (EMF_FORMAT, EMF_VERSION, with_header(picture(BLUE), **header).to_bytes())))
    red, blue = (with_header(picture(color), extension=20).to_bytes() for color in (RED, BLUE))
    several = (
        ((EPS_FORMAT, 1, EPS), (EMF_FORMAT, EMF_VERSION, blue)),
        ((EMF_FORMAT, EMF_VERSION, blue), (EPS_FORMAT, 1, EPS)),
        ((EMF_FORMAT, EMF_VERSION, blue), (EMF_FORMAT, EMF_VERSION, red)),
        ((0x12345678, EMF_VERSION, red), (EMF_FORMAT, EMF_VERSION, blue)),
        ((EPS_FORMAT, 1, EPS),),
        ((EMF_FORMAT, 0, blue),),
        ((EMF_FORMAT, 0x20000, red),),
        ((EMF_FORMAT, 0x20000, red), (EMF_FORMAT, EMF_VERSION, blue)),
        ((EMF_FORMAT, 0, blue), (EMF_FORMAT, EMF_VERSION, red)),
        ((EPS_FORMAT, 2, EPS), (EPS_FORMAT, 1, EPS), (EMF_FORMAT, EMF_VERSION, blue)),
        *(((EMF_FORMAT, version, blue),) for version in (1, 0xFFFF, 0x10001, 0xFFFFFFFF)),
    )
    records.extend(formats(24 + index, *entries) for index, entries in enumerate(several))
    entries = (EPS_FORMAT, 1, EPS), (EMF_FORMAT, EMF_VERSION, blue)
    records.append(formats(38, *entries, order=(1, 0)))
    records.append(formats(39, *entries, count=1))  # The second is past the count.
    records.append(formats(23, *entries, count=0))
    # Reserved records of eight bytes and more, then long ones that name a slot. Nothing is played after a refused one.
    payloads = [(kind, bytes(size)) for kind, longest in ((107, 124), (117, 60)) for size in range(0, longest + 1, 4)]
    payloads += ((kind, words(slot, *range(2, 40))) for kind in (107, 117) for slot in (1, 3))
    for index, payload in enumerate(payloads):
        data = with_header(reserved(*payload), extension=20, size=SMALL).to_bytes()
        records.append(formats(index, (EMF_FORMAT, EMF_VERSION, data), size=SMALL, top=5 * CELL))
    records.append(fixed.SetPixelV(127, 127, 0))
    return Metafile.build(records, frame=frame(128), bounds=(0, 0, 127, 127))


def long_header():
    """A whole file with everything that a header may have."""
    records = [fixed.SetWorldTransform(8.0, 0.0, 0.0, 8.0, 0.0, 0.0), *picture(BLUE)]
    return with_header(records, extension=20, description=DESCRIPTION, pixel_format=PIXEL_FORMAT, size=128)


# Bitmaps

SIDE = 12
DEPTHS = 1, 4, 8, 16, 24, 32
# Each is another colour as a palette index, as an index past the palette's end and as a pixel of the device.
INDEXES = {1: (0, 1), 4: (1, 6, 11, 12), 8: (2, 19, 21, 252)}
COLORS = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)
PALETTE = tuple((*color, 0) for color in ((255, 0, 0), (0, 0, 255), (0, 255, 0), (255, 0, 255)))


def sample(x, y):
    return (x // 3 + y // 2) % 4


def pixel_value(depth, x, y):
    if depth <= 8:
        return INDEXES[depth][int(x >= y) if depth == 1 else sample(x, y)]
    red, green, blue = COLORS[sample(x, y)]
    return red >> 3 << 10 | green >> 3 << 5 | blue >> 3 if depth == 16 else red << 16 | green << 8 | blue


def plain_dib(depth, side=SIDE, table=()):
    """A bottom-up DIB of (BitmapInfo, bits), with a table of palette indexes or none at all."""
    info, bits = palette_dib(depth, side, side, table, lambda x, y: 0)
    stride = len(bits) // side
    rows = []
    for y in reversed(range(side)):
        if depth <= 8:
            value = sum(pixel_value(depth, x, y) << (stride * 8 - depth * (x + 1)) for x in range(side))
            rows.append(value.to_bytes(stride, "big"))
        else:
            size = depth // 8
            row = b"".join(pixel_value(depth, x, y).to_bytes(size, "little") for x in range(side))
            rows.append(row.ljust(stride, b"\0"))
    return info, b"".join(rows)


def source_blits(source, x, y, usage):
    """Each of the records that select their source into a device context, of one bitmap, down a column."""
    fields, data = source_fields(bitmaps.BitBlt, source)
    place = {"x": x, "width": SIDE, "height": SIDE, "usage": usage}
    yield bitmaps.BitBlt(**fields | place | {"y": y, "rop": SRCCOPY}, data=data)
    fields, data = source_fields(bitmaps.StretchBlt, source)
    half = {"src_width": SIDE // 2, "src_height": SIDE // 2}
    yield bitmaps.StretchBlt(**fields | place | half | {"y": y + CELL, "rop": SRCCOPY}, data=data)
    fields, data = source_fields(bitmaps.MaskBlt, (*source, *MASK))
    yield bitmaps.MaskBlt(**fields | place | {"y": y + 2 * CELL, "rop": 0xAACC0020}, data=data)
    fields, data = source_fields(bitmaps.PlgBlt, source)
    whole = {"src_width": SIDE, "src_height": SIDE}
    yield plg_blt(fields | whole | {"usage": usage}, data, x, y + 3 * CELL)
    fields, data = source_fields(bitmaps.AlphaBlend, source)
    yield bitmaps.AlphaBlend(**fields | place | whole | {"y": y + 4 * CELL, "blend": 0x00C00000}, data=data)
    fields, data = source_fields(bitmaps.TransparentBlt, source)
    yield bitmaps.TransparentBlt(**fields | place | whole | {"y": y + 5 * CELL, "transparent": 0x00FF00}, data=data)


def plg_blt(fields, data, x, y):
    corners = {"x0": x, "y0": y, "x1": x + SIDE, "y1": y, "x2": x, "y2": y + SIDE}
    return bitmaps.PlgBlt(**fields | corners, data=data)


def set_dib(source, x, y, usage):
    info, bits = source
    offset = 8 + struct.calcsize("<" + bitmaps.SetDIBitsToDevice.wire_layout)
    blocks = (offset, len(info), offset + len(info), len(bits), usage, 0, SIDE)
    return bitmaps.SetDIBitsToDevice(0, 0, 0, 0, x, y, 0, 0, SIDE, SIDE, *blocks, info + bits)


def mask_bit(x, y):
    return int(x > y)


MASK = mono_dib(SIDE, SIDE, mask_bit, ((0, 0, 0), (255, 255, 255)))
REVERSED_MASK = mono_dib(SIDE, SIDE, mask_bit, ((255, 255, 255), (0, 0, 0)))
INDEXED_MASK = palette_dib(1, SIDE, SIDE, (19, 0), mask_bit)
BARE_MASK = palette_dib(1, SIDE, SIDE, (), mask_bit)


def mono_brush(slot, usage, source):
    return bitmaps.CreateMonoBrush(slot, usage, *_brush_offsets(*source))


def bitmap_sheet():
    """Bitmaps of every depth with palette indices, down to SetDIBitsToDevice; then those with palette colours.

    The two columns at the right have monochrome brushes, whose own colours do
    not count, and masks.
    """
    records = [
        fixed.CreateBrushIndirect(1, BS_SOLID, 0xC0E0C0, 0),
        fixed.CreateBrushIndirect(2, BS_SOLID, ORANGE, 0),
        fixed.CreatePen(3, PS_NULL, 0, 0, 0),
        fixed.SelectObject(1),
        fixed.SelectObject(3),
        fixed.Rectangle(0, 0, 129, 129),
        fixed.SetStretchBltMode(3),
    ]
    for column, depth in enumerate(DEPTHS):
        x, source = column * CELL + 2, plain_dib(depth)
        records.extend(source_blits(source, x, 2, DIB_PAL_INDICES))
        records.append(set_dib(source, x, 6 * CELL + 2, DIB_PAL_INDICES))
    tables = {1: (19, 1), 4: (*range(4, 12), *range(8)), 8: tuple(range(255, -1, -1))}
    indexed = [plain_dib(depth, table=tables[depth]) for depth in (1, 4, 8)] + [plain_dib(24)]
    records.extend(
        set_dib(source, column * CELL + 2, 7 * CELL + 2, DIB_PAL_COLORS) for column, source in enumerate(indexed)
    )
    records += (variable.CreatePalette(4, PALETTE), fixed.SelectPalette(4), fixed.RealizePalette())
    records.extend(
        set_dib(source, (4 + column) * CELL + 2, 7 * CELL + 2, DIB_PAL_COLORS)
        for column, source in enumerate(indexed[:3])
    )
    records += (fixed.SetTextColor(BLUE), fixed.SetBkColor(0x00FFFF))
    colored = mono_dib(8, 8, lambda x, y: x > y, ((255, 0, 0), (0, 160, 0)))
    pattern = palette_dib(1, 8, 8, (1, 2), lambda x, y: x > y)
    for index, (usage, source) in enumerate(((0, colored), (DIB_PAL_COLORS, pattern))):
        x = (6 + index) * CELL + 2
        records += (fixed.SelectObject(2), mono_brush(5 + index, usage, source), fixed.SelectObject(5 + index))
        records.append(fixed.Rectangle(x, 2, x + SIDE + 1, SIDE + 3))
    source = rgb_dib(SIDE, SIDE, lambda x, y: gradient(2 * x, 2 * y))
    masks = ((0, REVERSED_MASK), (DIB_PAL_COLORS, INDEXED_MASK), (DIB_PAL_INDICES, BARE_MASK))
    for index, (usage, mask) in enumerate(masks):
        y = (1 + index) * CELL + 2
        fields, data = source_fields(bitmaps.MaskBlt, (*source, *mask))
        place = {"x": 6 * CELL + 2, "y": y, "width": SIDE, "height": SIDE, "mask_usage": usage}
        records.append(bitmaps.MaskBlt(**fields | place | {"rop": 0xAACC0020}, data=data))
        fields, data = source_fields(bitmaps.PlgBlt, (*source, *mask))
        fields |= {"src_width": SIDE, "src_height": SIDE, "mask_usage": usage}
        records.append(plg_blt(fields, data, 7 * CELL + 2, y))
    records += (fixed.SelectObject(3), *conversions())
    return Metafile.build(records, frame=frame(128), bounds=(0, 0, 127, 127))


# Pairs of palette indexes, for a palette with the four colours above and for the default one.
PAIRS = (19, 0), (0, 19), (1, 2), (2, 1), (3, 3), (0, 1), (9, 8), (7, 15), (4, 5), (18, 17), (39, 20), (255, 254)
PAIRS += (13, 11), (6, 16), (10, 12), (0, 0)
COLOR_PAIRS = (0xFFFFFF, 0xFFFFFF), (0, 0), (0xFF0000, 0x00FF00), (0x00FF00, 0x0000FF), (0x808080, 0x7F7F7F)
COLOR_PAIRS += (0x000000, 0x010000), (0xFEFFFF, 0xFFFFFE), (0xFFFF00, 0xC0C0C0)


def stripes(colors=None, table=()):
    """A pattern of four columns for each of two colours or palette indexes."""
    if colors is None:
        return palette_dib(1, 8, 8, table, lambda x, y: x // 4)
    return mono_dib(8, 8, lambda x, y: x // 4, [color.to_bytes(3, "big") for color in colors])


def columns(depth, *values, masks=None, table=(), usage=0):
    """A pattern with four columns of two pixels, each of one of four pixel values."""
    samples = [values[x // 2] for _ in range(8) for x in range(8)]
    source = encode_dib(8, 8, samples, depth=depth, masks=masks, colors=table, color_usage=usage)
    return source.data[: -max(4, depth) * 8], source.data[-max(4, depth) * 8 :]


# Of pixels with more than 8 bits those turn white that have all the bits of the channels and no other.
DEEP = (
    columns(16, 0x7FFF, 0xFFFF, 0x7FFE, 0x0000),
    columns(16, 0xFFFF, 0x7FFF, 0xFFDF, 0x0000, masks=(0xF800, 0x07E0, 0x001F)),
    columns(32, 0x00FFFFFF, 0xFFFFFFFF, 0x01FFFFFF, 0x00000000),
    columns(24, 0xFFFFFF, 0xFFFFFE, 0x000000, 0xFFFFFF),
)


def conversions():
    """What a monochrome brush makes ones: a cell of eight by two pixels for each table of two colours, and
    larger ones for deeper bitmaps."""
    tables = [(DIB_PAL_COLORS, stripes(table=pair)) for pair in PAIRS]
    tables += ((0, stripes(pair)) for pair in COLOR_PAIRS)
    cells = [(104 + index % 2 * 8, 70 + index // 2 * 2, 2, *table) for index, table in enumerate(tables)]
    deep = [(0, source) for source in DEEP]
    deep.append((0, columns(4, 0, 1, 2, 3, table=((255, 0, 0), (250, 250, 255), (255, 255, 0), (250, 255, 250)))))
    deep.append((DIB_PAL_COLORS, columns(8, 0, 1, 2, 3, table=(19, 12, 0, 16), usage=DIB_PAL_COLORS)))
    deep.append((DIB_PAL_INDICES, columns(8, 0, 1, 19, 255, usage=DIB_PAL_INDICES)))
    deep.append((DIB_PAL_INDICES, DEEP[2]))
    cells += ((96 + index % 4 * 8, 96 + index // 4 * 8, 8, *source) for index, source in enumerate(deep))
    for x, y, height, usage, source in cells:
        yield mono_brush(7, usage, source)
        yield fixed.SelectObject(7)
        yield fixed.Rectangle(x, y, x + 9, y + height + 1)
        yield fixed.SelectObject(2)
        yield fixed.DeleteObject(7)


# Compressed bitmaps

# Entries that are light and dark, odd and even, each at odd and even places, and some past the default palette's end.
RLE_TABLES = {
    4: (19, 18, 1, 0, 8, 7, 2, 3, 39, 20, 255, 254, 12, 16, 5, 17),
    8: tuple((7 * index + 19) % 40 for index in range(256)),
}
# No white at the first entry, which Windows takes for white all the same: white at later ones, at even and odd places
# and by indexes past the end, and none but twice the nearest to it.
LATER_WHITE = (8, 9, 1, 10, 0, 7, 39, 2, 19, 20, 255, 254, 19, 16, 5, 17)
NO_WHITE = (8, 9, 1, 0, 7, 2, 3, 4, 30, 5, 10, 6, 16, 9, 8, 17)
# Dark at the first entry: black, dark red and dark blue, with white at the second, a later even place, or nowhere.
DARK_FIRST = (
    (0, 19, 1, 10, 3, 7, 39, 2, 18, 20, 255, 254, 19, 16, 5, 17),
    (1, 0, 19, 8, 9, 7, 39, 2, 18, 20, 255, 254, 19, 16, 5, 17),
    (4, 1, 0, 0, 5, 2, 3, 4, 1, 5, 0, 6, 1, 2, 4, 3),
)
ENDS = b"", b"\0\0", b"\0\1", b"\0\2\1\0"


def literal(depth, values):
    """An RLE command that lists its pixels, padded to a whole word."""
    data = bytes(values) if depth == 8 else pairs(values)
    return bytes((0, len(values))) + data + bytes(len(data) % 2)


def pairs(values):
    values = [*values, 0]
    return bytes(values[at] << 4 | values[at + 1] for at in range(0, len(values) - 1, 2))


def runs(depth, values):
    """RLE commands of one or two pixels each."""
    if depth == 8:
        return b"".join(bytes((1, value)) for value in values)
    return b"".join(bytes((min(2, len(values) - 2 * at), pair)) for at, pair in enumerate(pairs(values)))


def rle_dib(depth, width, height, stream, table=b""):
    """A compressed DIB of (BitmapInfo, bits); ``table`` holds the bytes of its colours or palette indexes."""
    colors = len(table) // 2
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, 1 + (depth == 4), len(stream), 0, 0, colors, 0)
    return header + table, stream


def every_index(depth):
    """A square with every sample value, its rows by turns listed and in runs."""
    rows = [[(16 * y + x if depth == 8 else 3 * y + x) % (1 << depth) for x in range(CELL)] for y in range(CELL)]
    return b"".join((runs if y % 2 else literal)(depth, row) + b"\0\0" for y, row in enumerate(rows)) + b"\0\1"


def with_gaps(depth):
    """A square whose rows leave pixels out: in their middle, at their end, and two rows at a time."""
    values = [5, 0, 7, 2, 1, 6] if depth == 4 else [5, 0, 27, 32, 201, 96]
    rows = (
        runs(depth, values) + b"\0\2\3\0" + literal(depth, values) + b"\0\0",
        literal(depth, values[::-1]) + b"\0\0",
        b"\0\2\6\0" + runs(depth, values) + b"\0\2\0\2" + literal(depth, values[:4]) + b"\0\0",
    )
    return b"".join(rows) * 3 + b"\0\1"


def monochrome_uses(source, usage, x, y):
    """A compressed bitmap as the pattern of a brush and of a pen, and as the mask of MaskBlt and PlgBlt, in a row."""
    info, bits = source
    source = info, bits + bytes(-len(bits) % 4)
    yield mono_brush(5, usage, source)
    yield fixed.SelectObject(5)
    yield fixed.Rectangle(x, y, x + CELL, y + CELL)
    yield fixed.SelectObject(2)
    yield fixed.DeleteObject(5)
    yield pen_with(5, PS_GEOMETRIC | PS_ENDCAP_FLAT, 14, BS_PATTERN, usage, source=source)
    yield fixed.SelectObject(5)
    yield fixed.MoveToEx(x + CELL, y + 8)
    yield fixed.LineTo(x + 2 * CELL - 1, y + 8)
    yield fixed.SelectObject(3)
    yield fixed.DeleteObject(5)
    picture = rgb_dib(CELL, CELL, lambda x, y: gradient(2 * x, 2 * y))
    fields, data = source_fields(bitmaps.MaskBlt, (*picture, *source))
    place = {"x": x + 2 * CELL, "y": y, "width": CELL - 1, "height": CELL - 1, "mask_usage": usage}
    yield bitmaps.MaskBlt(**fields | place | {"rop": 0xAACC0020}, data=data)
    fields, data = source_fields(bitmaps.PlgBlt, (*picture, *source))
    left, side = x + 3 * CELL, CELL - 1
    corners = {"x0": left, "y0": y, "x1": left + side, "y1": y, "x2": left, "y2": y + side}
    yield bitmaps.PlgBlt(**fields | corners | {"src_width": side, "src_height": side, "mask_usage": usage}, data=data)


def flat_sources(x, y):
    """The records with a source whose transform makes it no height, in a row. Then some with that or a turned source,
    or without one, that take no pixels from it."""
    for index, record in enumerate(source_blits(plain_dib(24), 0, 0, 0)):
        moved = {"src_m22": 0.0, "y": y} if "y" in record.fields else {"src_m22": 0.0, "y0": y, "y1": y, "y2": y + SIDE}
        names = ("x",) if "x" in record.fields else ("x0", "x1", "x2")
        moved |= {name: getattr(record, name) + x + index * CELL for name in names}
        yield replace(record, **moved)
    source, flat, turned = plain_dib(24), {"src_m22": 0.0}, {"src_m12": 0.5, "src_m21": 0.25}
    cases = [(bitmaps.BitBlt, blocks, world) for blocks in (source, ()) for world in (flat, turned)]
    cases += [(record, source, world) for record in (bitmaps.StretchBlt, bitmaps.MaskBlt) for world in (flat, turned)]
    for index, (record, blocks, world) in enumerate(cases):
        fields, data = source_fields(record, blocks)
        place = {"x": x + 6 * CELL + index % 4 * SMALL, "y": y + index // 4 * SMALL, "width": 6, "height": 6}
        whole = {"src_width": 6, "src_height": 6} if record is bitmaps.StretchBlt else {}
        rop = 0xAAF00021 if record is bitmaps.MaskBlt else 0x00F00021
        yield record(**fields | place | whole | world | {"rop": rop}, data=data)


def odd_rows(x, y):
    """RLE4 bitmaps of odd widths whose data ends before, at or after the end of their second row, stretched to twice
    the height. A run past the end is a command of its own if it starts there."""
    table = b"".join(bytes((40 * i % 256, 90 * i % 200, 250 - 15 * i, 0)) for i in range(16))
    cases = [
        (width, count, command, end)
        for width in (3, 5)
        for command in (runs, literal)
        for count in range(width - 2, width + 4)
        for end in ENDS
    ]
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    for index, (width, count, command, end) in enumerate(cases):
        first, second = [1] * width, [2 + at for at in range(count)]
        bits = literal(4, first) + b"\0\0" + command(4, second) + end
        info = struct.pack("<IiiHHIIiiII", 40, width, 2, 1, 4, 2, len(bits), 0, 0, 16, 0) + table
        fields = offset, len(info), offset + len(info), len(bits), 0, SRCCOPY
        left, top = x + index % 16 * 8, y + index // 16 * 5
        data = info + bits + bytes((0xEF, 0xFE, 0xEF, 0xFE))[: -len(bits) % 4]
        yield bitmaps.StretchDIBits(0, 0, 0, 0, left, top, 0, 0, width, 2, *fields, width, 4, data)


def compressed_sheet():
    """Compressed bitmaps of palette indexes made monochrome, sources without height, and odd rows cut short."""
    records = [
        fixed.CreateBrushIndirect(1, BS_SOLID, 0xC0E0C0, 0),
        fixed.CreateBrushIndirect(2, BS_SOLID, ORANGE, 0),
        fixed.CreatePen(3, PS_NULL, 0, 0, 0),
        fixed.SelectObject(1),
        fixed.SelectObject(3),
        fixed.Rectangle(0, 0, 129, 129),
        fixed.SetStretchBltMode(3),
        fixed.SelectObject(2),
        fixed.SetTextColor(BLUE),
        fixed.SetBkColor(0x00FFFF),
    ]
    for row, (stream, depth) in enumerate((stream, depth) for stream in (every_index, with_gaps) for depth in (4, 8)):
        table = struct.pack(f"<{1 << depth}H", *RLE_TABLES[depth])
        source = rle_dib(depth, CELL, CELL, stream(depth), table)
        records.extend(monochrome_uses(source, DIB_PAL_COLORS, 0, CELL * row))
        if stream is every_index:
            source = rle_dib(depth, CELL, CELL, stream(depth))
            records.extend(monochrome_uses(source, DIB_PAL_INDICES, 4 * CELL, CELL * row))
        else:
            table = struct.pack("<16H", *(LATER_WHITE if depth == 4 else NO_WHITE))
            source = rle_dib(depth, CELL, CELL, every_index(depth), table)
            records.extend(monochrome_uses(source, DIB_PAL_COLORS, 4 * CELL, CELL * row))
    for column, depth in enumerate((4, 8)):
        table = struct.pack("<4H", *RLE_TABLES[4][:4])  # The other sample values have no entry.
        source = rle_dib(depth, CELL, CELL, every_index(depth), table)
        records.extend(monochrome_uses(source, DIB_PAL_COLORS, 4 * CELL * column, 4 * CELL))
    records.extend(flat_sources(2, 5 * CELL + 2))
    records.extend(odd_rows(0, 6 * CELL + 1))
    return Metafile.build(records, frame=frame(128), bounds=(0, 0, 127, 127))


def dark_first_sheet():
    """Compressed bitmaps made monochrome whose first palette index is a dark colour: of 4 bits, then of 8, whole ones
    and one that leaves pixels out."""
    records = [
        fixed.CreateBrushIndirect(1, BS_SOLID, 0xC0E0C0, 0),
        fixed.CreateBrushIndirect(2, BS_SOLID, ORANGE, 0),
        fixed.CreatePen(3, PS_NULL, 0, 0, 0),
        fixed.SelectObject(1),
        fixed.SelectObject(3),
        fixed.Rectangle(0, 0, 129, 129),
        fixed.SetStretchBltMode(3),
        fixed.SelectObject(2),
        fixed.SetTextColor(BLUE),
        fixed.SetBkColor(0x00FFFF),
    ]
    for column, depth in enumerate((4, 8)):
        for row, (stream, entries) in enumerate(
            [*((every_index, table) for table in DARK_FIRST), (with_gaps, DARK_FIRST[0])]
        ):
            table = struct.pack(f"<{1 << depth}H", *(entries * 16)[: 1 << depth])
            source = rle_dib(depth, CELL, CELL, stream(depth), table)
            records.extend(monochrome_uses(source, DIB_PAL_COLORS, 4 * CELL * column, (CELL + 1) * row))
    return Metafile.build(records, frame=frame(128), bounds=(0, 0, 127, 127))


# Objects and text


def pen_with(slot, style, width, brush_style, color, hatch=0, source=None, marked=False):
    if source is None:
        return bitmaps.ExtCreatePen(slot, 0, 0, 0, 0, style, width, brush_style, color, hatch)
    info, bits = source
    if marked:  # As a recording has it: a mark in the place of the header's size.
        info = words(0x20000000) + info[4:]
    offset = 8 + struct.calcsize("<" + bitmaps.ExtCreatePen.wire_layout) + 4
    blocks = offset, len(info), offset + len(info), len(bits)
    return bitmaps.ExtCreatePen(slot, *blocks, style, width, brush_style, color, hatch, (), info + bits)


def reserved(kind, payload):
    """An EMF in which a reserved record names a slot of a brush, or the next free one."""
    return [
        fixed.CreateBrushIndirect(1, BS_SOLID, BLUE, 0),
        fixed.CreateBrushIndirect(2, BS_SOLID, ORANGE, 0),
        UnknownRecord(kind, payload),
        fixed.CreateBrushIndirect(3, BS_SOLID, GREEN, 0),
        *(
            record
            for slot in (1, 2, 3)
            for record in (fixed.SelectObject(slot), fixed.Rectangle(2 * slot - 2, 0, 2 * slot + 1, 7))
        ),
    ]


def object_sheet(d):
    """Pens of rare brushes, each after a red one that stays if it is not made; dashes; hatches; illuminants; text."""
    d.add(fixed.SetTextColor(BLUE), fixed.SetBkColor(0x00FFFF), fixed.SetPolyFillMode(ALTERNATE))
    mono = mono_dib(8, 8, lambda x, y: (x + y) % 4 < 2, ((255, 0, 0), (0, 160, 0)))
    bare = palette_dib(1, 8, 8, (), lambda x, y: (x + y) % 4 < 2)
    colored = rgb_dib(4, 4, lambda x, y: (255, 0, 255) if (x + y) % 2 else (0, 0, 255))
    wide = PS_GEOMETRIC | PS_ENDCAP_FLAT | PS_JOIN_MITER
    pens = (
        (wide, 5, BS_NULL, GREEN),
        (PS_SOLID, 1, BS_NULL, GREEN),
        (wide, 5, 3, GREEN),
        (wide, 5, 4, GREEN),
        (wide, 5, 3, DIB_PAL_INDICES, 0, bare),
        (wide, 5, 3, 0, 0, mono),
        (wide, 5, 3, 0, 0, mono, True),
        (wide, 5, 3, 0, 0, colored),
        (wide, 5, 3, DIB_PAL_COLORS, 0, palette_dib(1, 8, 8, (19, 0), lambda x, y: (x + y) % 4 < 2)),
        (wide, 5, 3, DIB_PAL_INDICES, 0, bare, True),
        (wide, 5, 3, DIB_PAL_INDICES, 0, plain_dib(8, 8)),
        (wide, 5, 3, DIB_PAL_INDICES, 0, (bare[0][:8] + struct.pack("<i", -8) + bare[0][12:], bare[1])),
        (PS_SOLID, 1, 3, DIB_PAL_INDICES, 0, bare),
        (wide | 1, 3, 3, DIB_PAL_INDICES, 0, bare),
        (1, 1, BS_NULL, GREEN),
        (PS_NULL, 1, BS_NULL, GREEN),
    )
    d.select(lambda slot: pen_with(slot, wide, 3, BS_SOLID, RED))
    red = d.slot
    for index, arguments in enumerate(pens):
        x, y = CELL * (index % 8), 4 * CELL * (index // 8)
        d.add(fixed.SelectObject(red))
        d.select(lambda slot, arguments=arguments: pen_with(slot, *arguments))
        d.add(variable.Polyline((0, 0, 0, 0), ((x + 3, y + 1), (x + 3, y + 12), (x + 15, y + 12))))
    for row, (style, cap, width) in enumerate(
        ((3, PS_ENDCAP_FLAT, 3), (4, PS_ENDCAP_FLAT, 3), (4, PS_ENDCAP_ROUND, 4), (4, PS_ENDCAP_FLAT, 1))
    ):
        d.select(lambda slot, style=style | cap | PS_GEOMETRIC, width=width: pen_with(slot, style, width, 0, 0x803000))
        y = 19 + 5 * row
        d.add(variable.Polyline((0, 0, 0, 0), ((4, y), (100, y), (124, y + 3))))
    d.pen(PS_NULL, 0, 0)
    for index, mode in enumerate((1, 2)):
        d.add(fixed.SetBkMode(mode))
        d.brush(BS_HATCHED, 0x803000, 2)
        d.add(fixed.Rectangle(2 + 16 * index, 38, 16 + 16 * index, 60))
    d.add(fixed.SetStretchBltMode(HALFTONE))
    source, bits = rgb_dib(6, 7, lambda x, y: gradient(5 * x, 4 * y))
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    for index, illuminant in enumerate(range(3, 8)):
        d.add(fixed.SetColorAdjustment(24, 0, illuminant, 10000, 10000, 10000, 0, 10000, 0, 0, 0, 0))
        place = 36 + 18 * index, 38, 0, 0, 6, 7, offset, len(source), offset + len(source), len(bits)
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *place, 0, SRCCOPY, 17, 22, source + bits))
    text_rows(d)


def text_rows(d):
    """Texts of PolyTextOut whose recorded scales would stretch them, and of ExtTextOut with rare options."""
    d.add(fixed.SetTextColor(0x802000), fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(1))
    text_font(d, -11, "Pillow WMF Encoding")
    scales, none = (13.0, 40.0), (0, 0, -1, -1)
    entries = ((4, 82, "A\u0416", 0, none, (10, 10)), (30, 82, "BA", 2, (30, 81, 56, 94), (12, 10)))
    wide = tuple((x, y, string.encode("utf-16-le"), *rest) for x, y, string, *rest in entries)
    narrow = ((68, 82, b"A\xe9", 0, none, (10, 10)), (94, 82, b"BA", 2, (94, 81, 120, 94), (12, 10)))
    d.add(poly_text(text.PolyTextOutW, wide, mode=2, scales=scales))
    d.add(poly_text(text.PolyTextOutA, narrow, mode=2, scales=scales, unit=1))
    d.add(ext_text_w(d, 4, 97, "AB\u0416", options=0x400), ext_text_w(d, 46, 97, "AB\u0416", options=0x1000))
    d.add(ext_text_w(d, 84, 97, "AB\u0416", options=0x1402, rectangle=(82, 97, 126, 110)))
    text_font(d, -11, "Pillow WMF Bidi", charset=177)
    # The digits go before the letter in Hebrew order, and after it if the characters are taken as they come.
    for index, options in enumerate((0x400, 0x1000, 0x1080, 0)):
        d.add(ext_text_w(d, 4 + 31 * index, 113, "A\u05d012", options=options))


def emf_cases():
    yield "emf-rare-headers", header_sheet()
    yield "emf-rare-long-header", long_header()
    yield "emf-rare-bitmap-colours", bitmap_sheet()
    yield "emf-rare-compressed", compressed_sheet()
    yield "emf-rare-compressed-dark", dark_first_sheet()
    d = emf_drawing.Drawing(128)
    object_sheet(d)
    yield "emf-rare-objects", d.metafile()


# WMF


class Drawing(VerbatimRecorder):
    """A recorder whose header may have what Windows writes as zero, and more slots than its own objects take."""

    def __init__(self, *, placeable=None, members=0, slots=0):
        super().__init__()
        self.placeable, self.members, self.slots = placeable, members, slots

    def metafile(self, *, placeable=None):
        result = super().metafile(placeable=placeable or self.placeable)
        header = result.header
        count = max(header.object_count, self.slots)
        return replace(result, header=replace(header, members=self.members, object_count=count))


def packed(depth):
    return BitmapData("dib", b"".join(plain_dib(depth)))


# As their descriptions have them: a brush, and the head and bits of bitmaps.
FUNCTIONS = (
    (0x00F8, struct.pack("<HIHI", 0, 0x0000FF, 0, 0)),
    (0x02FD, struct.pack("<5H2BI", 0, 16, 4, 2, 0, 1, 1, 0) + bytes((0xF0, 0) * 4)),
    (0x06FE, struct.pack("<5H", 16, 4, 1, 1, 0) + bytes((0xF0, 0) * 4)),
)


def wmf_sheet():
    """Bitmaps of palette indices, a row each for two transfers and a brush; monochrome brushes of deep bitmaps;
    then the brushes in the slots after those that three functions would take; and text."""
    r = Drawing(members=7, slots=24)
    paper, orange = r.create_brush(0, 0xC0E0C0, 0), r.create_brush(0, ORANGE, 0)
    r.select_object(paper)
    r.select_object(r.create_pen(PS_NULL, 0, 0))
    r.rectangle(0, 0, 129, 129)
    r.set_stretch_mode(3)
    for column, depth in enumerate(DEPTHS):
        x, source = column * CELL + 2, packed(depth)
        r.set_dib_to_device(x, 2, SIDE, SIDE, 0, 0, 0, SIDE, DIB_PAL_INDICES, source)
        r.stretch_dib(x, 18, SIDE, SIDE, 0, 0, SIDE // 2, SIDE // 2, SRCCOPY, DIB_PAL_INDICES, source)
        r.select_object(orange)
        r.select_object(r.create_dib_pattern_brush(BS_DIBPATTERN, DIB_PAL_INDICES, source))
        r.rectangle(x, 34, x + SIDE + 1, 34 + SIDE + 1)
    r.set_text_color(BLUE)
    r.set_background_color(ORANGE)
    for index, (info, bits) in enumerate(DEEP):
        x, y = 104 + index % 2 * 12, 2 + index // 2 * 16
        r.select_object(r.create_dib_pattern_brush(BS_PATTERN, 0, BitmapData("dib", info + bits)))
        r.rectangle(x, y, x + 11, y + 13)
    colors = 0x2020E0, 0xE02020, 0x20A020, 0xE0E020, 0xE020E0
    for row, (function, payload) in enumerate(FUNCTIONS):
        r.records.append(UnknownFunction(function, payload))
        brushes = [r.create_brush(0, color, 0) for color in colors]
        for column, brush in enumerate(brushes):
            r.select_object(brush)
            r.rectangle(24 * column + 2, 50 + 12 * row, 24 * column + 25, 61 + 12 * row)
        r.select_object(orange)
        for brush in brushes[::-1]:
            r.delete_object(brush)
    r.set_text_color(0x802000)
    r.set_background_color(0xC0E0F0)
    r.set_background_mode(1)
    fonts = (b"Pillow WMF Encoding", 0, b"A\xe9B"), (b"Pillow WMF Bidi", 177, b"A\xe012")
    for row, (face, charset, string) in enumerate(fonts):
        r.select_object(
            r.create_font(FontRequest(-11, weight=400, charset=charset, quality=3, face_name=face.ljust(32, b"\0")))
        )
        for index, options in enumerate((0x800, 0x1000, 0x1802)):
            x, y = 40 * index + 2, 89 + 15 * row
            rectangle = (x, y, x + 36, y + 13) if options & 2 else None
            r.ext_text_out(x + 2, y, string, options, rectangle)
    return r


def placeable_sheet():
    """A file whose placeable header and header have values where Windows writes zeros."""
    bounds = PlaceableHeader(0, 0, 128, 128, 96, handle=0x1234, reserved=0x89ABCDEF)
    r = Drawing(placeable=bounds, members=3)
    r.select_object(r.create_brush(0, BLUE, 0))
    r.rectangle(8, 8, 120, 60)
    r.select_object(r.create_brush(0, ORANGE, 0))
    r.ellipse(20, 40, 90, 120)
    return r


def wmf_cases():
    yield "rare-forms", wmf_sheet()
    yield "emfplus-rare-placeable", placeable_sheet()
