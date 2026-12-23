"""EMF+ sheets of TIFF images in JPEG of the old kind, whose tables are in tags and which have no JPEG header.

What Windows draws depends on where in the file the strips are, so each file is put together from its parts in the
order that a cell needs. Besides the photograph that the other sheets show, there is a drawing of a few levels, a slope
and a bright block, all of which are small enough for every decoder to give the same pixels.
"""

import struct
from itertools import batched

from emfplus_image_rule_fixtures import DC_SIZES
from emfplus_lossy_images import CODED_FILES
from emfplus_lossy_images import FILES as LOSSY_FILES
from emfplus_refused_tiff_fixtures import (
    BITS,
    CIELAB,
    COLORMAP,
    EXTRA_SAMPLES,
    FORMS,
    GREY,
    HEIGHT_TAG,
    JPEG_AC_TABLES,
    JPEG_DC_TABLES,
    JPEG_PROC,
    JPEG_Q_TABLES,
    LONG,
    OLD_JPEG,
    PALETTE,
    PHOTOMETRIC,
    PLANAR,
    RGB,
    ROWS_PER_STRIP,
    SAMPLES,
    SEPARATED,
    SHORT,
    STRIP_COUNTS,
    STRIP_OFFSETS,
    SUBSAMPLING,
    TILE_COUNTS,
    TILE_LENGTH,
    TILE_OFFSETS,
    TILE_WIDTH,
    WHITE_IS_ZERO,
    WIDTH_TAG,
    YCBCR,
    jpeg_parts,
    marked_sheet,
    page,
)

SIZE = 24, 20
TALL = 24, 40
JPEG_RESTART = 515
MARKERS = [bytes((0xFF, 0xD0 + at)) for at in range(8)]
END = b"\xff\xd9"
AC_SIZES = bytes((0, 0, 0, 11) + (0,) * 12) + bytes(range(11))  # The end of a block, and levels without a run.
HUFFMAN = DC_SIZES + bytes(range(12)), AC_SIZES
ONES = bytes([1]) * 64
STEPS = bytes((8, 5, 3)) + bytes(range(10, 71))  # Those of the slopes across and down differ.
OTHER_STEPS = bytes((4, 2, 6)) + bytes(range(20, 81))
DIRECTORY, VALUES, TABLES = "directory", "values", "tables"


def code(value):
    """Four bits for the size of a number, and the number, as JPEG has them."""
    size = abs(value).bit_length()
    return f"{size:04b}" + (f"{value if value > 0 else value - 1 + (1 << size):0{size}b}" if size else "")


def entropy(units, restart=0):
    """The data of units of blocks, each block (sample, level, slope across, slope down), with a marker after each
    ``restart`` units."""
    pieces = []
    for piece in batched(units, restart or len(units), strict=False):
        bits, before = "", {}
        for sample, level, *slopes in (block for unit in piece for block in unit):
            bits += code(level - before.get(sample, 0)) + "".join(map(code, slopes)) + "0000"
            before[sample] = level
        bits += "1" * (-len(bits) % 8)
        pieces.append(int(bits, 2).to_bytes(len(bits) // 8).replace(b"\xff", b"\xff\0"))
    return pieces[0] + b"".join(bytes((0xFF, 0xD0 + at % 8)) + piece for at, piece in enumerate(pieces[1:]))


def block(sample, x, y):
    """Steps of the levels and slopes of one block: many levels and one bright one, or weaker colours."""
    if sample:
        return sample, (x * (sample + 1) + 2 * y) % 5 * 24 - 48, 9 * sample, -7
    return sample, 110 if (x, y) == (1, 1) else (5 * x + 3 * y) % 8 * 16 - 64, 12 * (x % 3) - 12, 10 * (y % 3) - 10


def drawing(samples, sampling=(1, 1), size=SIZE):
    """Rows of the units of a picture."""
    across, down = sampling
    columns, rows = -(-size[0] // (8 * across)), -(-size[1] // (8 * down))
    return [
        [
            [block(0, across * x + h, down * y + v) for v in range(down) for h in range(across)]
            + [block(sample, x, y) for sample in range(1, samples)]
            for x in range(columns)
        ]
        for y in range(rows)
    ]


def whole(rows):
    return [unit for row in rows for unit in row]


def put_together(entries, strips, tables, order, byte_order="<"):
    """A TIFF file of its parts in ``order``, in which a number is that of a strip. The tables of each tag are at
    their numbers in ``tables``."""
    entries = {tag: entry for tag, entry in entries.items() if entry is not None}
    parts = dict(enumerate(strips)) | {TABLES: b"".join(tables)}
    parts[DIRECTORY] = bytes(2 + 12 * len(entries) + 4)
    lengths = [struct.calcsize(f"<{len(values)}{FORMS[kind]}") for kind, values in entries.values()]
    parts[VALUES] = bytes(sum(length + length % 2 for length in lengths if length > 4))
    places, at = {}, 8
    for name in order:
        places[name] = at
        at += len(parts[name]) + len(parts[name]) % 2
    starts = [places[TABLES] + sum(map(len, tables[:index])) for index in range(len(tables))]
    directory, extra = struct.pack(f"{byte_order}H", len(entries)), b""
    for tag, (kind, values) in sorted(entries.items()):
        if tag in (STRIP_OFFSETS, TILE_OFFSETS):
            values = [places[index] for index in range(len(strips))]
        elif tag in (JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES):
            values = [starts[number] for number in values]
        packed = struct.pack(f"{byte_order}{len(values)}{FORMS[kind]}", *values)
        if len(packed) > 4:
            packed, extra = struct.pack(f"{byte_order}I", places[VALUES] + len(extra)), extra + packed
            extra += bytes(len(extra) % 2)
        directory += struct.pack(f"{byte_order}HHI", tag, kind, len(values)) + packed.ljust(4, b"\0")
    parts |= {DIRECTORY: directory + bytes(4), VALUES: extra}
    out = {"<": b"II", ">": b"MM"}[byte_order] + struct.pack(f"{byte_order}HI", 42, places[DIRECTORY])
    return out + b"".join(parts[name] + bytes(len(parts[name]) % 2) for name in order)


def old_jpeg(
    strips,
    components=((0, 2, 4), (1, 3, 5), (1, 3, 5)),
    tables=(STEPS, OTHER_STEPS, HUFFMAN[0], HUFFMAN[0], HUFFMAN[1], HUFFMAN[1]),
    *,
    kind=None,
    sampling=(1, 1),
    size=SIZE,
    rows=None,
    restart=0,
    order=None,
    changes=(),
    byte_order="<",
):
    """JPEG of the old kind: ``components`` are the numbers of the quantisation, DC and AC table of each sample. The
    strips come first unless ``order`` says otherwise."""
    if kind is None:
        kind = YCBCR if len(components) == 3 else GREY
    fields, _ = page(len(components), 8, kind, compression=OLD_JPEG, strips=strips)
    fields |= {
        WIDTH_TAG: (SHORT, [size[0]]),
        HEIGHT_TAG: (SHORT, [size[1]]),
        ROWS_PER_STRIP: (SHORT, [rows or size[1]]),
        STRIP_OFFSETS: (LONG, [0] * len(strips)),
        STRIP_COUNTS: (LONG, list(map(len, strips))),
        JPEG_PROC: (SHORT, [1]),
        JPEG_RESTART: (SHORT, [restart]) if restart else None,
        SUBSAMPLING: (SHORT, sampling) if kind == YCBCR and sampling else None,
    }
    for tag, numbers in zip(
        (JPEG_Q_TABLES, JPEG_DC_TABLES, JPEG_AC_TABLES), zip(*components, strict=True), strict=True
    ):
        fields[tag] = LONG, numbers
    order = order or [*range(len(strips)), DIRECTORY, VALUES, TABLES]
    return put_together(fields | dict(changes), strips, tables, order, byte_order)


GREY_TABLES = ((0, 2, 4),)


def drawn(samples=3, sampling=(1, 1), size=SIZE, restart=0, **options):
    """The drawing in one strip."""
    components = {} if samples == 3 else {"components": GREY_TABLES}
    data = entropy(whole(drawing(samples, sampling, size)), restart)
    options = {"sampling": sampling, "size": size, "restart": restart, **components, **options}
    return old_jpeg([data], **options)


def photograph(name, *, files=LOSSY_FILES, size=SIZE, **options):
    """The JPEG file with its tables in tags."""
    quantisation, dc, ac, components, data = jpeg_parts(files[name])
    sorts = [(sort, number) for sort, found in enumerate((quantisation, dc, ac)) for number in found]
    tables = [(quantisation, dc, ac)[sort][number] for sort, number in sorts]
    numbers = [tuple(sorts.index((sort, number)) for sort, number in enumerate(each)) for each in components]
    return old_jpeg([data], numbers, tables, size=size, **options)


def apart(rows, restart=0):
    """The data of strips that each have one row of units."""
    return [entropy(row, restart) for row in rows]


def tiled(size, tile, data, **options):
    changes = {
        STRIP_OFFSETS: None,
        STRIP_COUNTS: None,
        ROWS_PER_STRIP: None,
        TILE_WIDTH: (SHORT, [tile[0]]),
        TILE_LENGTH: (SHORT, [tile[1]]),
        TILE_OFFSETS: (LONG, [0]),
        TILE_COUNTS: (LONG, [len(data)]),
    }
    return old_jpeg([data], size=size, changes=changes, **options)


def place_files():
    """One strip in the place where Windows looks for it."""
    after_directory = [DIRECTORY, 0, VALUES, TABLES]
    yield photograph("jpeg-grey")
    yield photograph("jpeg-444")
    yield photograph("jpeg-422", sampling=(2, 1))
    yield photograph("jpeg-420", sampling=(2, 2))
    yield photograph("jpeg-420-odd", sampling=None, size=(23, 19))
    for sampling in ((1, 2), (4, 1), (4, 2), (1, 4), (2, 4), (3, 1)):
        yield drawn(sampling=sampling)
    yield drawn(kind=RGB)
    yield drawn(tables=(ONES, ONES, HUFFMAN[0], HUFFMAN[0], HUFFMAN[1], HUFFMAN[1]))
    yield drawn(byte_order=">")
    yield photograph("jpeg-444", order=after_directory)
    yield drawn(order=after_directory)
    yield drawn(changes={STRIP_COUNTS: (LONG, [1])})
    yield drawn(changes={STRIP_COUNTS: None})
    yield drawn(changes={JPEG_PROC: (SHORT, [14])})
    yield drawn(changes={PLANAR: (SHORT, [2])})
    data = entropy(whole(drawing(3)))
    yield old_jpeg([data[:-40]])  # The directory follows the data that is there.
    yield old_jpeg([data[:-40]], order=after_directory)
    yield old_jpeg([b"\xff\xda\0\x0c\x03\x01\0\x02\x11\x03\x11\0\x3f\0" + data])  # The header of a scan.
    yield drawn(restart=3)
    yield drawn(restart=2)
    yield drawn(1, restart=1)
    yield drawn(3, (2, 2), restart=1)
    yield photograph("restart", files=CODED_FILES, sampling=(2, 2), restart=2)
    yield drawn(1, changes={JPEG_RESTART: (SHORT, [3])})  # Data without the markers.


def strip_files():
    """Several strips, and tiles of which one is enough."""
    grey, colored = apart(drawing(1)), apart(drawing(3))
    yield old_jpeg(grey, GREY_TABLES, rows=8)
    yield old_jpeg(colored, rows=8)
    yield old_jpeg(apart(drawing(3, (2, 2))), sampling=(2, 2), rows=16)
    yield old_jpeg(apart(drawing(3, (2, 1))), sampling=(2, 1), rows=8)
    yield old_jpeg(colored, rows=8, order=[0, DIRECTORY, VALUES, TABLES, 2, 1])
    yield old_jpeg(colored, rows=8, order=[DIRECTORY, 0, 1, 2, VALUES, TABLES])
    yield old_jpeg([entropy(whole(drawing(3)[:2])), colored[2]], rows=16)
    yield old_jpeg(colored, rows=8, changes={STRIP_COUNTS: (LONG, [1, 1, 1])})
    yield old_jpeg([grey[at // 2] for at in range(5)], GREY_TABLES, rows=4)
    marked = [marker + data for marker, data in zip((b"", MARKERS[0], MARKERS[1]), colored, strict=True)]
    yield old_jpeg(marked, rows=8, restart=3)  # The intervals go on from strip to strip.
    yield old_jpeg(colored, rows=8, restart=9)  # An interval as long as the picture.
    for size in ((16, 16), (9, 16)):
        yield tiled(size, (16, 16), entropy(whole(drawing(1, size=(16, 16)))), components=GREY_TABLES)


def detail_files():
    three_tables = (STEPS, OTHER_STEPS, ONES, *(sizes for sizes in HUFFMAN for _ in range(3)))
    components = (0, 3, 6), (1, 4, 7), (2, 5, 8)
    yield drawn(components=components, tables=three_tables)
    yield drawn(components=components, tables=three_tables, kind=RGB, changes={SUBSAMPLING: (SHORT, (2, 2))})
    yield drawn(sampling=(1, 3))
    yield drawn(1, kind=WHITE_IS_ZERO)
    colored, blended = apart(drawing(3)), apart(drawing(3, (2, 2)))
    yield old_jpeg(colored, changes={PLANAR: (SHORT, [2])})
    # Strips that begin inside a row of blocks.
    both = entropy(whole(drawing(1)[:2]))
    yield old_jpeg([both, both], GREY_TABLES, rows=12)
    yield old_jpeg([blended[0], blended[1], blended[1]], sampling=(2, 2), rows=8)
    yield old_jpeg([entropy(whole(drawing(3, (2, 2)))), blended[1]], sampling=(2, 2), rows=12)
    yield old_jpeg([data + END for data in colored], rows=8)
    rows = drawing(3)
    first, second = entropy(whole(rows[:2]), 2), entropy(rows[2], 2)
    yield old_jpeg([first, MARKERS[2] + second.replace(MARKERS[0], MARKERS[3])], rows=16, restart=2)
    yield tiled(SIZE, (32, 32), entropy(whole(drawing(3, (2, 2), (32, 32)))), sampling=(2, 2))


def intervals(rows, restart, first):
    """The data of rows of units, in which the first interval has the marker of number ``first``, if there is one."""
    pieces = [entropy(piece) for piece in batched(whole(rows), restart, strict=False)]
    marked = [MARKERS[(first + at) % 8] + piece for at, piece in enumerate(pieces)]
    return b"".join(marked)[0 if first >= 0 else 2 :]


def tall_files():
    """Pictures of five rows of blocks, in strips that begin inside them."""
    rows = drawing(1, size=(24, 80))
    pairs = [rows[at : at + 2] for at in range(0, 8, 2)]
    grey = {"components": GREY_TABLES, "size": TALL}
    yield old_jpeg(list(map(entropy, map(whole, pairs))), rows=12, **grey)
    yield old_jpeg(apart(rows[:8]), rows=5, **grey)
    colored = drawing(3, (2, 2), (24, 80))
    strips = [entropy(whole(colored[at : at + 2])) for at in (0, 2)]
    yield old_jpeg(strips, sampling=(2, 2), rows=24, size=TALL)
    colored = drawing(3, (2, 1), (24, 80))
    strips = [entropy(whole(colored[at : at + 2])) for at in range(0, 8, 2)]
    yield old_jpeg(strips, sampling=(2, 1), rows=12, size=TALL)
    # Intervals of a row, counted by the rows that are drawn.
    strips = [intervals(pair, 3, first) for pair, first in zip(pairs, (-1, 1, 2, 4), strict=True)]
    yield old_jpeg(strips, rows=12, restart=3, **grey)
    strips = [intervals([row], 3, first) for row, first in zip(rows[:8], (-1, 0, 1, 1, 2, 3, 3, 4), strict=True)]
    yield old_jpeg(strips, rows=5, restart=3, **grey)
    # Markers of more than eight numbers.
    strips = [intervals([row], 1, 3 * at - 1) for at, row in enumerate(rows[:5])]
    yield old_jpeg(strips, rows=8, restart=1, **grey)


def space_files():
    """Other numbers of samples and colour spaces than those of JPEG files."""
    for kind in (RGB, YCBCR, PALETTE):
        colors = [value << 8 | value for channel in range(3) for value in bytes(range(256))[:: (-1) ** channel]]
        yield drawn(1, kind=kind, changes={COLORMAP: (SHORT, colors)} if kind == PALETTE else {})
    yield drawn(1, changes={PHOTOMETRIC: None})
    components = {count: {"components": GREY_TABLES * count} for count in (2, 3, 4)}
    yield drawn(2, **components[2])
    yield drawn(2, **components[2], changes={EXTRA_SAMPLES: (SHORT, [2])})
    for kind in (GREY, WHITE_IS_ZERO, CIELAB):
        yield drawn(3, **components[3], kind=kind)
    yield drawn(changes={SAMPLES: None})
    yield drawn(**components[3], kind=RGB, changes={SAMPLES: None})
    for bits in ((SHORT, [16] * 3), (SHORT, [12] * 3), None):
        yield drawn(changes={BITS: bits})
    yield drawn(1, changes={BITS: None})


def ink_files():
    components = {"components": GREY_TABLES * 4}
    yield drawn(4, **components, kind=SEPARATED)
    yield drawn(4, **components, kind=RGB)
    yield drawn(4, **components, kind=RGB, changes={EXTRA_SAMPLES: (SHORT, [2])})
    yield drawn(4, components=((0, 2, 4), *((1, 3, 5),) * 3), kind=YCBCR)


def cells(files):
    for data in files:
        yield data, SIZE


def cases():
    for name, files in (
        ("places", place_files()),
        ("strips", strip_files()),
        ("details", detail_files()),
        ("spaces", space_files()),
        ("inks", ink_files()),
    ):
        yield f"emfplus-images-old-jpeg-{name}", marked_sheet(cells(files), size=SIZE, step=(25, 21))
    sheet = marked_sheet([(data, TALL) for data in tall_files()], size=TALL, step=(25, 41))
    yield "emfplus-images-old-jpeg-tall", sheet
