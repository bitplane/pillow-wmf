"""Malformed packed DIBs drawn by each WMF and EMF bitmap record, one grid per record.

Each fixture fills the canvas grey, then draws one case per 21-pixel cell:
a 6x4 source stretched to 18x12, or copied unscaled for records that cannot
stretch. Cells whose DIB native GDI rejects stay grey. The cases vary one
header field, table, mask or RLE stream of a valid 8-bit source at a time.
"""

import struct
from struct import pack

from verbatim_recorder import VerbatimRecorder

from pillow_wmf.emf import Metafile, bitmaps, fixed
from pillow_wmf.mapping import REFERENCE_DEVICE
from pillow_wmf.wmf.objects import BitmapData

WIDTH, HEIGHT = 6, 4
COLORS = ((0, 0, 255), (0, 255, 0), (255, 0, 0), (0, 255, 255))  # BGR order: red, green, blue, yellow
SAMPLES = tuple((x // 2 + y) % 4 for y in range(HEIGHT) for x in range(WIDTH))  # Top-down.
CELL, COLUMNS = 21, 6
SRCCOPY, SRCINVERT, PATCOPY = 0xCC0020, 0x660046, 0xF00021


def info(*, size=40, width=WIDTH, height=HEIGHT, planes=1, depth=8, compression=0, image_size=0, used=4):
    return pack("<IiiHHIIiiII", size, width, height, planes, depth, compression, image_size, 0, 0, used, 0)


def table(count=4):
    return b"".join(bytes((*COLORS[i % 4], 0)) for i in range(count))


def indexed_rows(depth=8, samples=SAMPLES):
    """Bottom-up rows of indexed samples, DWORD aligned."""
    stride = (WIDTH * depth + 31) // 32 * 4
    rows = []
    for y in range(HEIGHT - 1, -1, -1):
        value = 0
        for x in range(WIDTH):
            value |= samples[y * WIDTH + x] << (stride * 8 - depth * (x + 1))
        rows.append(value.to_bytes(stride, "big"))
    return b"".join(rows)


def rle8(rows):
    """RLE8 from bottom-up rows of (count, index) runs; None ends with no EOB."""
    data = bytearray()
    for runs in rows:
        if runs == "delta":
            data += bytes((0, 2, 9, 0))
            continue
        for count, index in runs:
            data += bytes((count, index))
        data += bytes((0, 0))
    return bytes(data)


def rle_source(rows, *, eob=True, height=HEIGHT):
    stream = rle8(rows) + (bytes((0, 1)) if eob else b"")
    return info(compression=1, image_size=len(stream), height=height) + table(), stream


def words(samples):
    stride = (WIDTH * 2 + 3) // 4 * 4
    rows = []
    for y in range(HEIGHT - 1, -1, -1):
        rows.append(b"".join(pack("<H", samples[y * WIDTH + x]) for x in range(WIDTH)).ljust(stride, b"\0"))
    return b"".join(rows)


def bitfields(masks):
    values = (0x7C00, 0x03E0, 0x001F, 0x7FE0)
    return info(depth=16, compression=3, used=0) + pack("<III", *masks), words(tuple(values[s] for s in SAMPLES))


ROWS = tuple(((2, y % 4), (2, (y + 1) % 4), (2, (y + 2) % 4)) for y in range(HEIGHT))


def sources():
    """(name, header and colour table, bits); EMF records address the two separately."""
    yield "valid", info() + table(), indexed_rows()
    # Header sizes: OS/2 2.x short headers carry no colour count, so a full table.
    yield "header-16", pack("<IiiHH", 16, WIDTH, HEIGHT, 1, 8) + table(256), indexed_rows()
    for size in (44, 100, 200):
        yield f"header-{size}", info(size=size) + bytes(size - 40) + table(), indexed_rows()
    yield "header-0", info(size=0) + table(), indexed_rows()
    yield "header-8", info(size=8) + table(), indexed_rows()
    yield "core-depth16", pack("<IHHHH", 12, WIDTH, HEIGHT, 1, 16), words(SAMPLES)
    # Depth and compression.
    yield "depth-3", info(depth=3) + table(), indexed_rows()
    yield "depth-48", info(depth=48, used=0), bytes(WIDTH * 6 * HEIGHT)
    yield "compression-7", info(compression=7) + table(), indexed_rows()
    yield "rle8-depth4", info(depth=4, compression=1, image_size=48) + table(), indexed_rows(4)
    yield "bitfields-24", info(depth=24, compression=3, used=0) + pack("<III", 0xFF0000, 0xFF00, 0xFF), bytes(72)
    yield "rgb-depth0", info(depth=0) + table(), indexed_rows()
    # Dimensions.
    yield "width-0", info(width=0) + table(), indexed_rows()
    yield "width-negative", info(width=-WIDTH) + table(), indexed_rows()
    yield "height-0", info(height=0) + table(), indexed_rows()
    yield "planes-2", info(planes=2) + table(), indexed_rows()
    # Colour tables.
    yield "used-300", info(used=300) + table(300), indexed_rows()
    yield "index-outside", info(used=2) + table(2), indexed_rows()
    yield "table-truncated", info() + table(2), b""
    yield "header-truncated", info()[:24], b""
    yield "bits-truncated", info() + table(), indexed_rows()[:16]
    # Channel masks.
    yield "masks-overlap", *bitfields((0xFC00, 0x07E0, 0x001F))
    yield "masks-gap", *bitfields((0xF400, 0x03E0, 0x001F))
    yield "masks-zero", *bitfields((0, 0x03E0, 0x001F))
    # RLE streams.
    stream = rle8(ROWS) + bytes((0, 1))
    yield "rle-valid", info(compression=1, image_size=len(stream)) + table(), stream
    yield "rle-top-down", info(height=-HEIGHT, compression=1, image_size=len(stream)) + table(), stream
    yield "rle-size-0", info(compression=1) + table(), stream
    yield "rle-no-eob", *rle_source(ROWS, eob=False)
    yield "rle-overrun", *rle_source((((9, 1),), *ROWS[1:]))
    yield "rle-extra-rows", *rle_source((*ROWS, ROWS[0]))
    yield "rle-delta-outside", *rle_source((ROWS[0], "delta", *ROWS[2:]))


def rle4(rows):
    """RLE4 from bottom-up rows of raw command bytes, each row ending with EOL."""
    return b"".join(bytes(row) + bytes((0, 0)) for row in rows) + bytes((0, 1))


def extra_sources():
    """Second grid: planes, header boundaries, mask placement, RLE4 and direct depths."""
    yield "planes-0", info(planes=0) + table(), indexed_rows()
    yield "planes-3", info(planes=3) + table(), indexed_rows()
    yield "header-41", info(size=41) + bytes(1) + table(), indexed_rows()
    yield "header-248", info(size=248) + bytes(208) + table(), indexed_rows()
    yield "header-249", info(size=249) + bytes(209) + table(), indexed_rows()
    masks = (0x7C00, 0x03E0, 0x001F)
    _, bits = bitfields(masks)
    yield "bitfields-44", info(size=44, depth=16, compression=3, used=0) + pack("<III", *masks), bits
    yield "bitfields-52", info(size=52, depth=16, compression=3, used=0) + pack("<III", *masks), bits
    yield "alphabitfields-40", info(depth=16, compression=6, used=0) + pack("<IIII", *masks, 0x8000), bits
    yield "alphabitfields-56", info(size=56, depth=16, compression=6, used=0) + pack("<IIII", *masks, 0x8000), bits
    yield "rgb-depth16", info(depth=16, used=0), bits
    rgb = b"".join(bytes((*COLORS[s], 0)) for y in range(HEIGHT - 1, -1, -1) for s in SAMPLES[y * WIDTH :][:WIDTH])
    yield "rgb-depth32", info(depth=32, used=0), rgb
    yield (
        "core-depth8",
        pack("<IHHHH", 12, WIDTH, HEIGHT, 1, 8) + b"".join(bytes(c) for c in COLORS * 64),
        (indexed_rows()),
    )
    yield (
        "core-depth4",
        pack("<IHHHH", 12, WIDTH, HEIGHT, 1, 4) + b"".join(bytes(c) for c in COLORS * 4),
        (indexed_rows(4)),
    )
    yield "used-20-depth4", info(depth=4, used=20) + table(20), indexed_rows(4)
    yield "index-outside-depth4", info(depth=4, used=2) + table(2), indexed_rows(4)
    rows = ((6, 0x12), (6, 0x23), (6, 0x30), (6, 0x01))
    stream = rle4(rows)
    yield "rle4-valid", info(depth=4, compression=2, image_size=len(stream)) + table(), stream
    odd = rle4(((0, 5, 0x12, 0x30, 0x10, 0, 1, 0x22), *rows[1:]))
    yield "rle4-absolute-odd", info(depth=4, compression=2, image_size=len(odd)) + table(), odd
    over = rle4(((9, 0x31), *rows[1:]))
    yield "rle4-overrun", info(depth=4, compression=2, image_size=len(over)) + table(), over
    yield "rle4-depth8", info(compression=2, image_size=len(stream)) + table(), stream
    top = rle4(rows)
    yield "rle4-top-down", info(depth=4, height=-HEIGHT, compression=2, image_size=len(top)) + table(), top


def operations():
    def stretched(name, rop=SRCCOPY):
        return lambda dc, x, y, bitmap, grey: getattr(dc, name)(
            *(
                (x, y, 18, 12, 0, 0, WIDTH, HEIGHT, rop, 0, bitmap)
                if name == "stretch_dib"
                else (x, y, 18, 12, 0, 0, WIDTH, HEIGHT, rop, bitmap)
            )
        )

    yield "stretch_dib", stretched("stretch_dib")
    yield "dib_stretch_blt", stretched("dib_stretch_blt")
    yield "dib_stretch_blt-srcinvert", stretched("dib_stretch_blt", SRCINVERT)
    yield "dib_bit_blt", lambda dc, x, y, bitmap, grey: dc.dib_bit_blt(x, y, WIDTH, HEIGHT, 0, 0, SRCCOPY, bitmap)
    yield (
        "set_dib_to_device",
        lambda dc, x, y, bitmap, grey: dc.set_dib_to_device(x, y, WIDTH, HEIGHT, 0, 0, 0, HEIGHT, 0, bitmap),
    )

    def halftone(dc, x, y, bitmap, grey):
        dc.stretch_dib(x, y, 18, 12, 0, 0, WIDTH, HEIGHT, SRCCOPY, 0, bitmap)

    yield "stretch_dib-halftone", halftone

    def brush(dc, x, y, bitmap, grey):
        handle = dc.create_dib_pattern_brush(5, 0, bitmap)
        dc.select_object(handle)
        dc.pat_blt(x, y, 18, 12, PATCOPY)
        dc.select_object(grey)
        dc.delete_object(handle)

    yield "brush", brush


def _wmf_grid(draw, cases, *, halftone=False):
    dc = VerbatimRecorder()
    if halftone:
        dc.set_stretch_mode(4)
    grey = dc.create_brush(0, 0x808080, 0)
    dc.select_object(grey)
    dc.pat_blt(0, 0, 128, 128, PATCOPY)
    for index, (_, head, bits) in enumerate(cases):
        row, column = divmod(index, COLUMNS)
        data = head + bits
        bitmap = BitmapData("dib", data + bytes(len(data) % 2))
        draw(dc, 2 + column * CELL, 2 + row * CELL, bitmap, grey)
    return dc


def cases():
    for operation, draw in operations():
        yield f"dib-malformed-{operation}", _wmf_grid(draw, sources(), halftone=operation.endswith("halftone"))
    # Without the core headers, which Windows draws in an EMF only, and we draw in both.
    others = [source for source in extra_sources() if not source[0].startswith("core-")]
    yield "dib-malformed-extra-stretch_dib", _wmf_grid(dict(operations())["stretch_dib"], others)


def _blit(**fields):
    blit = dict.fromkeys(bitmaps.BitBlt.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0, "background": 0xFFFFFF}
    return blit | dict(zip(bitmaps.BOUNDS, (0, 0, 127, 127), strict=True)) | fields


def emf_operations():
    """EMF records address the header and bits blocks by offset and size."""

    def offsets(cls, head, bits):
        offset = 8 + struct.calcsize("<" + cls.wire_layout)
        return {
            "bitmap_offset": offset,
            "bitmap_size": len(head),
            "bits_offset": offset + len(head),
            "bits_size": len(bits),
        }

    def stretch_dib(x, y, head, bits, slot):
        fields = offsets(bitmaps.StretchDIBits, head, bits)
        yield bitmaps.StretchDIBits(
            0, 0, 127, 127, x, y, 0, 0, WIDTH, HEIGHT, *fields.values(), 0, SRCCOPY, 18, 12, head + bits
        )

    def stretch_blt(x, y, head, bits, slot):
        fields = offsets(bitmaps.StretchBlt, head, bits)
        place = {"x": x, "y": y, "width": 18, "height": 12, "rop": SRCCOPY, "src_width": WIDTH, "src_height": HEIGHT}
        yield bitmaps.StretchBlt(**_blit(**fields, **place), data=head + bits)

    def set_dib_to_device(x, y, head, bits, slot):
        fields = offsets(bitmaps.SetDIBitsToDevice, head, bits)
        yield bitmaps.SetDIBitsToDevice(
            0, 0, 127, 127, x, y, 0, 0, WIDTH, HEIGHT, *fields.values(), 0, 0, HEIGHT, head + bits
        )

    def brush(x, y, head, bits, slot):
        fields = offsets(bitmaps.CreateDIBPatternBrushPt, head, bits)
        yield bitmaps.CreateDIBPatternBrushPt(2, 0, *fields.values(), head + bits)
        yield fixed.SelectObject(2)
        blit = _blit(x=x, y=y, width=18, height=12, rop=PATCOPY)
        yield bitmaps.BitBlt(**blit, data=b"")
        yield fixed.SelectObject(1)
        yield fixed.DeleteObject(2)

    yield "stretch_dib", stretch_dib
    yield "stretch_blt", stretch_blt
    yield "set_dib_to_device", set_dib_to_device
    yield "brush", brush


# Native EMF SetDIBitsToDevice of a zero-height DIB draws whatever its
# uninitialised conversion buffer holds; the grid leaves that cell grey.
NONDETERMINISTIC = {"set_dib_to_device": {"height-0"}}


def _emf_grid(draw, cases, skip=()):
    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, round(128 * mm_x * 100 / pixels_x), round(128 * mm_y * 100 / pixels_y))
    records = [fixed.CreateBrushIndirect(1, 0, 0x808080, 0), fixed.SelectObject(1)]
    records.append(bitmaps.BitBlt(**_blit(width=128, height=128, rop=PATCOPY), data=b""))
    for index, (name, head, bits) in enumerate(cases):
        if name in skip:
            continue
        row, column = divmod(index, COLUMNS)
        head += bytes(-len(head) % 4)
        bits += bytes(-len(bits) % 4)
        records.extend(draw(2 + column * CELL, 2 + row * CELL, head, bits, 2))
    return Metafile.build(records, frame=frame, bounds=(0, 0, 127, 127))


def emf_cases():
    for operation, draw in emf_operations():
        yield f"emf-dib-malformed-{operation}", _emf_grid(draw, sources(), NONDETERMINISTIC.get(operation, ()))
    yield "emf-dib-malformed-extra-stretch_dib", _emf_grid(dict(emf_operations())["stretch_dib"], extra_sources())


if __name__ == "__main__":
    for grid in (sources, extra_sources):
        for index, (name, *_) in enumerate(grid()):
            print(f"{grid.__name__} {index:2} row {index // COLUMNS} column {index % COLUMNS}: {name}")
