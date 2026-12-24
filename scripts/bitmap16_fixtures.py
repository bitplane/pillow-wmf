"""Independent Bitmap16 wire fixtures; no DIB colour tables or DWORD rows."""

from itertools import product
from struct import pack

from verbatim_recorder import EagerRecorder as Recorder
from verbatim_recorder import VerbatimRecorder

from pillow_wmf import Metafile
from pillow_wmf.bitmap import RGBBitmap, encode_dib24
from pillow_wmf.wmf.objects import BitmapData, Palette


def source(depth, width=13, height=7, *, pattern=False, native=False, extra_stride=0):
    stride = ((width * depth + 15) // 16) * 2 + extra_stride
    bits = bytearray(stride * height)
    for y in range(height):
        for x in range(width):
            value = ((x * 0x193B + y * 0x2941) ^ (x << 19) ^ (y << 27)) & ((1 << depth) - 1)
            if depth < 8:
                bits[y * stride + x * depth // 8] |= value << (8 - depth - x * depth % 8)
            else:
                offset = y * stride + x * (depth // 8)
                bits[offset : offset + depth // 8] = value.to_bytes(depth // 8, "little")
    header = pack("<hhhhBB", 0, width, height, stride, 1, depth)
    reserved = bytes(26 if native else 22) if pattern else b""
    return BitmapData("pattern16" if pattern else "bitmap16", header + reserved + bits)


def cases():
    yield from self_copy_cases()
    yield from malformed_cases()
    for operation in ("bit_blt", "stretch_blt"):
        r = Recorder()
        r.select_object(r.create_brush(0, 0x713519, 0))
        for y, depth in enumerate((1, 4, 8, 16, 24, 32)):
            for x, rop in enumerate((0xF00021, 0x550009, 0x000042, 0x330008)):
                bitmap = source(depth)
                if operation == "bit_blt":
                    r.bit_blt(2 + 30 * x, 2 + 20 * y, 13, 7, 0, 0, rop, bitmap)
                else:
                    r.stretch_blt(2 + 30 * x, 2 + 20 * y, 26, 14, 0, 0, 13, 7, rop, bitmap)
        yield f"bitmap16-{operation}-embedded-depth-rop-atlas", r

    r = Recorder()
    indexed = BitmapData("pattern16", pack("<hhhhBB", 0, 16, 16, 16, 1, 8) + bytes(26) + bytes(range(256)))
    brush = r.create_pattern_brush(indexed)
    r.select_object(brush)
    r.pat_blt(0, 0, 32, 32, 0xF00021)
    r.select_palette(r.create_palette(Palette(entries=tuple((i, 31, 73, 0) for i in range(256)))))
    r.realize_palette()
    r.pat_blt(32, 0, 32, 32, 0xF00021)
    r.select_object(r.create_pattern_brush(indexed))
    r.pat_blt(64, 0, 32, 32, 0xF00021)
    yield "bitmap16-native-pattern-device-palette", r

    for depth in (4, 16, 24):
        r = Recorder()
        r.select_object(r.create_pattern_brush(source(depth, pattern=True, native=True)))
        r.select_object(r.create_pen(0, 1, 0x0000FF))
        r.rectangle(2, 2, 32, 32)
        r.pat_blt(40, 2, 30, 30, 0x550009)
        r.move_to(2, 40)
        r.line_to(32, 40)
        r.select_object(r.create_brush(0, 0x713519, 0))
        r.rectangle(2, 50, 32, 80)
        yield f"bitmap16-native-pattern-unrealizable-{depth}", r

    # Native PlayMetaFileRecord reads legacy brush bits at payload byte 36,
    # four bytes beyond the documented Pattern Object layout.
    for depth, extra_stride in (*product((1, 4, 8, 16, 24, 32), (0,)), (1, 4), (32, 4)):
        r = Recorder()
        r.set_text_color(0x713519)
        r.set_background_color(0xABCDEF)
        r.select_object(r.create_pattern_brush(source(depth, pattern=True, native=True, extra_stride=extra_stride)))
        r.pat_blt(2, 2, 54, 42, 0xF00021)
        r.set_text_color(0x371953)
        r.set_background_color(0xB7D3E1)
        r.pat_blt(64, 2, 54, 42, 0xF00021)
        r.set_rop2(7)
        r.select_object(r.create_pen(5, 0, 0))
        r.rectangle(2, 64, 118, 110)
        yield f"bitmap16-native-pattern-{depth}-stride{extra_stride}", r

    for operation, embedded in product(("bit_blt", "stretch_blt"), (False, True)):
        r = Recorder()
        r.select_object(r.create_brush(0, 0x713519, 0))
        bitmap = source(1) if embedded else None
        for i, rop in enumerate((0xF00021, 0x550009, 0xCC0020)):
            if operation == "bit_blt":
                r.bit_blt(2 + i * 40, 2, 13, 7, 0, 0, rop, bitmap)
            else:
                r.stretch_blt(2 + i * 40, 2, 26, 21, 0, 0, 13, 7, rop, bitmap)
        yield f"bitmap16-{operation}-rop-control-embedded{int(embedded)}", r

    for operation in ("bit_blt", "stretch_blt", "brush"):
        r = LegacyRecorder()
        r.set_text_color(0x713519)
        r.set_background_color(0xABCDEF)
        bitmap = source(1, pattern=operation == "brush")
        if operation == "brush":
            r.select_object(r.create_pattern_brush(bitmap))
            r.pat_blt(2, 2, 54, 42, 0xF00021)
        elif operation == "bit_blt":
            r.bit_blt(2, 2, 13, 7, 0, 0, 0xCC0020, bitmap)
        else:
            r.stretch_blt(2, 2, 52, 28, 0, 0, 13, 7, 0xCC0020, bitmap)
        yield f"bitmap16-version100-{operation}", r

    # Source-transfer rejection across depths and stretch modes is a unit
    # contract; the embedded depth/ROP atlases above retain its native oracle.
    for depth in (1, 4, 8, 16, 24, 32):
        r = Recorder()
        r.set_text_color(0x713519)
        r.set_background_color(0xABCDEF)
        r.select_object(r.create_pattern_brush(source(depth, pattern=True)))
        r.pat_blt(2, 2, 54, 42, 0xF00021)
        r.set_text_color(0x371953)
        r.set_background_color(0xB7D3E1)
        r.pat_blt(64, 2, 54, 42, 0xF00021)
        r.set_rop2(7)
        r.select_object(r.create_pen(5, 0, 0))
        r.rectangle(2, 64, 118, 110)
        yield f"bitmap16-{depth}-brush", r


def raw16(width, height, planes, depth, *, width_bytes=0, size=None, pattern=False, fill=None):
    """A Bitmap16 with arbitrary header fields; bits default to the WORD-aligned size of all planes."""
    if size is None:
        size = ((max(width, 0) * planes * depth + 15) // 16) * 2 * max(height, 0)
    bits = bytes(fill[i % len(fill)] for i in range(size)) if fill else bytes(0x5A for _ in range(size))
    header = pack("<hhhhBB", 0, width, height, width_bytes, planes, depth)
    return BitmapData("pattern16" if pattern else "bitmap16", header + (bytes(26) if pattern else b"") + bits)


# (name, width, height, planes, depth, size); size None means all planes' bits.
TRANSFER_CASES = (
    ("valid-1", 5, 3, 1, 1, None),
    ("depth-4", 5, 3, 1, 4, None),
    ("depth-32", 5, 3, 1, 32, None),
    ("planes-2-depth-4", 5, 3, 2, 4, None),
    ("planes-4-depth-8", 5, 3, 4, 8, None),
    ("planes-32-depth-1", 5, 3, 32, 1, None),
    ("planes-8-depth-4", 5, 3, 8, 4, None),
    ("planes-2-depth-32", 5, 3, 2, 32, None),
    ("planes-33-depth-1", 5, 3, 33, 1, None),
    ("depth-33", 5, 3, 1, 33, None),
    ("depth-0", 5, 3, 1, 0, None),
    ("planes-0", 5, 3, 0, 1, None),
    ("depth-4-truncated", 5, 3, 1, 4, 10),
    ("planes-2-one-plane-bits", 5, 3, 2, 4, 12),
    ("width-0", 0, 3, 1, 4, 12),
    ("height-negative", 5, -1, 1, 4, 12),
    ("width-negative", -5, 3, 1, 4, 12),
    ("depth-7", 5, 3, 1, 7, None),
    ("depth-25", 5, 3, 1, 25, None),
)

INDEXES = bytes((1, 2, 3, 4, 5, 6, 7, 8, 9, 249, 250, 251, 252, 253, 254, 255))
# (name, width, height, planes, depth, width_bytes, size); size None means width_bytes rows.
PATTERN_CASES = (
    ("valid-1", 8, 8, 1, 1, 2, None),
    ("valid-8", 4, 4, 1, 8, 4, None),
    ("depth-5", 3, 4, 1, 5, 2, None),
    ("depth-28", 5, 2, 1, 28, 18, None),
    ("depth-2", 8, 8, 1, 2, 2, None),
    ("planes-2", 8, 8, 2, 1, 2, None),
    ("pitch-odd", 8, 8, 1, 1, 3, None),
    ("pitch-0", 8, 8, 1, 1, 0, 16),
    ("pitch-short", 8, 8, 1, 8, 6, None),
    ("pitch-wide", 8, 8, 1, 1, 4, None),
    ("pitch-wide-short-bits", 8, 8, 1, 1, 4, 16),
    ("width-0", 0, 8, 1, 1, 2, None),
    ("height-0", 8, 0, 1, 1, 2, None),
    ("width-negative", -8, 8, 1, 1, 2, None),
    ("depth-0", 8, 8, 1, 0, 2, None),
    ("depth-33", 8, 8, 1, 33, 34, None),
    ("truncated", 8, 8, 1, 1, 2, 14),
)


def malformed_cases():
    """Grids of malformed embedded transfer bitmaps and legacy pattern brushes, 16-pixel cells.

    Transfers use PATCOPY with a red brush: the cell fills only when the bitmap
    passes PlayMetaFileRecord's size check but fails to select. Pattern cells
    first select a green brush, so a brush that fails creation leaves green.
    """
    for operation in ("bit_blt", "stretch_blt"):
        r = Recorder()
        r.select_object(r.create_brush(0, 0x808080, 0))
        r.pat_blt(0, 0, 128, 128, 0xF00021)
        r.select_object(r.create_brush(0, 0x0000FF, 0))
        for index, (_, width, height, planes, depth, size) in enumerate(TRANSFER_CASES):
            x, y = 2 + index % 8 * 16, 2 + index // 8 * 16
            bitmap = raw16(width, height, planes, depth, size=size)
            if operation == "bit_blt":
                r.bit_blt(x, y, 12, 12, 0, 0, 0xF00021, bitmap)
            else:
                r.stretch_blt(x, y, 12, 12, 0, 0, 5, 3, 0xF00021, bitmap)
        yield f"bitmap16-malformed-{operation}", r

    r = VerbatimRecorder()
    r.set_text_color(0xFF0000)
    r.set_background_color(0x00FFFF)
    grey = r.create_brush(0, 0x808080, 0)
    r.select_object(grey)
    r.pat_blt(0, 0, 128, 128, 0xF00021)
    green = r.create_brush(0, 0x00FF00, 0)
    for index, (_, width, height, planes, depth, width_bytes, size) in enumerate(PATTERN_CASES):
        x, y = 2 + index % 8 * 16, 2 + index // 8 * 16
        if size is None:
            size = width_bytes * max(height, 0)
        bitmap = raw16(width, height, planes, depth, width_bytes=width_bytes, size=size, pattern=True, fill=INDEXES)
        r.select_object(green)
        handle = r.create_pattern_brush(bitmap)
        r.select_object(handle)
        r.pat_blt(x, y, 12, 12, 0xF00021)
        r.select_object(green)
        # A failed creation leaves its slot free; deleting it keeps later indexes aligned.
        r.delete_object(handle)
    yield "bitmap16-malformed-pattern", r


def self_copy_cases():
    """Independent source/destination mapping, clipping and overlap holdouts."""
    seed = encode_dib24(
        RGBBitmap(
            128,
            128,
            bytes(
                c
                for y in range(128)
                for x in range(128)
                for c in ((x * 17 + y * 3) % 256, (y * 29 + x * 5) % 256, (x ^ y) * 2)
            ),
        )
    )
    profiles = (
        ("identity", 0, 64),
        ("fractional", 0, 96),
        ("negative", 0, -96),
        ("rtl", 1, 64),
        ("rtl-fractional", 1, 96),
    )
    for (profile, flags, extent), (operation, mode), scenario in product(
        profiles,
        (("bit_blt", 3), ("stretch_blt", 3), ("stretch_blt", 4)),
        ("overlap", "clip", "signed"),
    ):
        r = Recorder()
        r.dib_bit_blt(0, 0, 128, 128, 0, 0, 0xCC0020, seed)
        r.set_layout(flags)
        r.set_window_extent(64, 64)
        r.set_viewport_extent(extent, 80 if "fractional" in profile else 64)
        r.set_window_origin(3, 2)
        r.set_viewport_origin(110 if extent < 0 else 7, 5)
        r.set_stretch_mode(mode)
        r.select_object(r.create_brush(0, 0x713519, 0))
        if scenario == "clip":
            r.intersect_clip_rect(12, 8, 55, 65)
            r.exclude_clip_rect(23, 17, 29, 54)
        for index, rop in enumerate((0xCC0020, 0x660046)):
            y = 10 + index * 38
            sx, sy = (2, y - 5) if scenario == "clip" else (12, y)
            x, dy = 17, y + 3
            width, height = 24, 19
            if scenario == "signed":
                x, dy, width, height = 48, y + 23, -24, -19
            if operation == "bit_blt":
                r.bit_blt(x, dy, width, height, sx, sy, rop)
            else:
                r.stretch_blt(x, dy, width, height, sx, sy, 17, 13, rop)
        yield f"bitmap16-selfcopy-{profile}-{operation}-mode{mode}-{scenario}", r


class LegacyRecorder(Recorder):
    def to_bytes(self):
        return Metafile.build(self.records, version=0x0100).to_bytes()
