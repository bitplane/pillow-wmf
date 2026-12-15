"""AlphaBlend of BI_BITFIELDS sources, in plain EMF and after an EMF+ GetDC.

Each row is one source format: 32-bit BI_RGB, 32-bit bit fields with the
standard masks, with red and blue swapped, and moved up a byte, in 40-byte, V4
and V5 headers with and without an alpha mask, 16-bit bit fields, and 24-bit
BI_RGB. The columns blend it with per-pixel alpha at constants 255 and 128,
then with a constant 128 alone. Across each source opacity falls from 255 to
128 to 0 in bands of four; down it is red, green, then blue, premultiplied.
Bits that no colour mask selects carry the opacity. On the right, sources with
the standard masks are stretched, with and without BlendFlags bit 0, and stored
top-down.
"""

import struct

from emfplus_fixtures import picture
from emfplus_gdi_fixtures import fill

from pillow_wmf.emf import Metafile, bitmaps
from pillow_wmf.emfplus import Writer
from pillow_wmf.mapping import REFERENCE_DEVICE

SIZE = 128
WIDTH, HEIGHT = 12, 9
WHITENESS, BLACKNESS = 0xFF0062, 0x000042
WHITE, BLACK = 0xFFFFFFFF, 0xFF000000  # ARGB.
LCS_SRGB, LCS_GM_IMAGES = 0x73524742, 4
STANDARD = (0xFF0000, 0xFF00, 0xFF)
SWAPPED = (0xFF, 0xFF00, 0xFF0000)
SHIFTED = (0xFF000000, 0xFF0000, 0xFF00)
# (depth, compression, colour masks, header size, alpha mask)
FORMATS = (
    (32, 0, STANDARD, 40, None),
    (32, 3, STANDARD, 40, None),
    (32, 3, SWAPPED, 40, None),
    (32, 3, SHIFTED, 40, None),
    (32, 3, STANDARD, 108, 0xFF000000),
    (32, 3, STANDARD, 124, 0),
    (32, 3, SWAPPED, 124, 0xFF000000),
    (16, 3, (0xF800, 0x07E0, 0x001F), 40, None),
    (16, 3, (0x7C00, 0x03E0, 0x001F), 40, None),
    (24, 0, STANDARD, 40, None),
)
# (AC_SRC_ALPHA, SourceConstantAlpha)
BLENDS = ((True, 255), (True, 128), (False, 128))


def premultiplied(x, y):
    """Opaque, half and clear bands across; red, green and blue bands down."""
    alpha = (255, 128, 0)[x // 4]
    return (*(alpha if channel == y // 3 else 0 for channel in range(3)), alpha)


def _field(value, mask):
    low = (mask & -mask).bit_length() - 1
    bits = (mask >> low).bit_length()
    return (value >> max(8 - bits, 0)) << low


def source(depth, compression, masks, header_size, alpha_mask, *, top_down=False):
    """A packed DIB of ``premultiplied``; bits outside the colour masks hold the opacity."""
    stride = (WIDTH * depth + 31) // 32 * 4
    spare = ((1 << depth) - 1) & ~(masks[0] | masks[1] | masks[2])
    rows = []
    for y in range(HEIGHT) if top_down else reversed(range(HEIGHT)):
        row = b""
        for x in range(WIDTH):
            *colour, alpha = premultiplied(x, y)
            if depth == 24:
                row += bytes(colour[::-1])
                continue
            value = sum(_field(channel, mask) for channel, mask in zip(colour, masks, strict=True))
            if depth == 32 and spare == 0xFF << (spare & -spare).bit_length() - 1:
                value |= _field(alpha, spare)
            row += value.to_bytes(depth // 8, "little")
        rows.append(row.ljust(stride, b"\0"))
    bits = b"".join(rows)
    height = -HEIGHT if top_down else HEIGHT
    header = struct.pack("<IiiHHIIiiII", header_size, WIDTH, height, 1, depth, compression, len(bits), 0, 0, 0, 0)
    if header_size == 40:
        return header + (struct.pack("<3I", *masks) if compression == 3 else b""), bits
    extra = struct.pack("<4II36x3I", *masks, alpha_mask, LCS_SRGB, 0, 0, 0)
    if header_size == 124:
        extra += struct.pack("<4I", LCS_GM_IMAGES, 0, 0, 0)
    return header + extra, bits


def alpha_blend(x, y, dib, per_pixel, constant, *, width=WIDTH, height=HEIGHT, flags=0):
    info, bits = dib
    offset = 8 + struct.calcsize("<" + bitmaps.AlphaBlend.wire_layout)
    fields = dict.fromkeys(bitmaps.AlphaBlend.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0}
    fields |= dict(zip(bitmaps.BOUNDS, (x, y, x + width - 1, y + height - 1), strict=True))
    fields |= {"x": x, "y": y, "width": width, "height": height, "src_width": WIDTH, "src_height": HEIGHT}
    fields |= {"blend": flags << 8 | constant << 16 | per_pixel << 24, "background": 0xFFFFFF}
    fields |= {"bitmap_offset": offset, "bitmap_size": len(info)}
    fields |= {"bits_offset": offset + len(info), "bits_size": len(bits)}
    return bitmaps.AlphaBlend(**fields, data=info + bits)


def blends():
    records = []
    for row, format in enumerate(FORMATS):
        dib = source(*format)
        for column, (per_pixel, constant) in enumerate(BLENDS):
            records.append(alpha_blend(4 + 20 * column, 4 + 12 * row, dib, per_pixel, constant))
    standard = source(*FORMATS[1])
    for column, flags in enumerate((0, 1)):
        records.append(alpha_blend(68 + 28 * column, 4, standard, True, 255, width=24, height=18, flags=flags))
    top_down = source(*FORMATS[1], top_down=True)
    records += [alpha_blend(68 + 20 * column, 28, top_down, *blend) for column, blend in enumerate(BLENDS)]
    return records


def stripes():
    """Black columns two pixels wide, four apart."""
    return [(x, 0, 2, SIZE) for x in range(2, SIZE, 4)]


def blit(x, y, width, height, rop):
    fields = (x, y, x + width - 1, y + height - 1, x, y, width, height, rop, 0, 0, 1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    return bitmaps.BitBlt(*fields, 0, 0, 0, 0, 0, 0, b"")


def emf_sheet():
    records = [blit(0, 0, SIZE, SIZE, WHITENESS), *(blit(*stripe, BLACKNESS) for stripe in stripes()), *blends()]
    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, round(SIZE * mm_x * 100 / pixels_x), round(SIZE * mm_y * 100 / pixels_y))
    return Metafile.build(records, frame=frame, bounds=(0, 0, SIZE - 1, SIZE - 1))


def get_dc_sheet():
    writer = Writer()
    writer.add(fill(WHITE, (0, 0, SIZE, SIZE)), fill(BLACK, *stripes()))
    writer.get_dc(*blends())
    return picture(writer)


def cases():
    yield "emf-alphablend-bitfields", emf_sheet()
    yield "emfplus-get-dc-alphablend-bitfields", get_dc_sheet()
