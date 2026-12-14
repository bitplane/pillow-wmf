"""AlphaBlend with BlendFlags bit 0 over a destination that varies per pixel.

Each pixel samples one (alpha, source, destination) triple per channel, so a
128x128 reference pins the blend arithmetic across the whole alpha range:
per-pixel alpha, constant alpha, and both, unscaled and enlarged.
"""

import struct

from pillow_wmf.emf import Metafile, bitmaps
from pillow_wmf.mapping import REFERENCE_DEVICE

SIZE = 128
SRCCOPY = 0x00CC0020
CONSTANTS = (1, 37, 85, 127, 128, 170, 200, 254)


def dib32(width, height, pixel):
    """A bottom-up 32-bit BI_RGB DIB from pixel(x, y) -> (r, g, b, a), top-down."""
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)
    rows = (bytes(v for x in range(width) for v in _bgra(pixel(x, y))) for y in range(height - 1, -1, -1))
    return header, b"".join(rows)


def dib24(width, height, pixel):
    stride = (width * 3 + 3) & ~3
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, stride * height, 0, 0, 0, 0)
    rows = (
        bytes(v for x in range(width) for v in pixel(x, y)[::-1]).ljust(stride, b"\0")
        for y in range(height - 1, -1, -1)
    )
    return header, b"".join(rows)


def _bgra(rgba):
    r, g, b, a = rgba
    return b, g, r, a


def destination(x, y):
    return (y * 37 + x * 3) % 256, (x * 53 + y * 11) % 256, (255 - x * 2 - y) % 256


def premultiplied(x, y):
    """Alpha rises along x; each channel is a different fraction of it."""
    alpha = (x * 2 + (y & 1)) % 256
    fractions = ((y * 7) % 16, (y * 5 + 3) % 16, (x + y * 3) % 16)
    return (*(alpha * f // 15 for f in fractions), alpha)


def opaque(x, y):
    return (x * 2 + y) % 256, (y * 4 + x) % 256, (x * y) % 256, 255


def _fields(header, bits, **place):
    offset = 8 + struct.calcsize("<" + bitmaps.AlphaBlend.wire_layout)
    fields = dict.fromkeys(bitmaps.AlphaBlend.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0, "background": 0xFFFFFF}
    fields |= dict(zip(bitmaps.BOUNDS, (0, 0, SIZE - 1, SIZE - 1), strict=True))
    fields |= {"bitmap_offset": offset, "bitmap_size": len(header)}
    fields |= {"bits_offset": offset + len(header), "bits_size": len(bits)}
    return fields | place


def _background():
    header, bits = dib24(SIZE, SIZE, destination)
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    placement = (0, 0, 0, 0, SIZE, SIZE, offset, len(header), offset + len(header), len(bits))
    return bitmaps.StretchDIBits(0, 0, SIZE - 1, SIZE - 1, *placement, 0, SRCCOPY, SIZE, SIZE, header + bits)


def _blend(header, bits, x, y, width, height, src_y, src_width, src_height, constant, per_pixel):
    blend = 0x0100 | constant << 16 | (0x01000000 if per_pixel else 0)
    place = {"x": x, "y": y, "width": width, "height": height, "blend": blend, "src_y": src_y}
    place |= {"src_width": src_width, "src_height": src_height}
    return bitmaps.AlphaBlend(**_fields(header, bits, **place), data=header + bits)


def _metafile(records):
    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, round(SIZE * mm_x * 100 / pixels_x), round(SIZE * mm_y * 100 / pixels_y))
    return Metafile.build(records, frame=frame, bounds=(0, 0, SIZE - 1, SIZE - 1))


def emf_cases():
    pixel = dib32(SIZE, SIZE, premultiplied)
    solid = dib32(SIZE, SIZE, opaque)
    records = [_background(), _blend(*pixel, 0, 0, SIZE, 64, 0, SIZE, 64, 255, True)]
    for band, constant in enumerate(CONSTANTS):
        top = 64 + band * 8
        source, per_pixel = (solid, False) if band < 4 else (pixel, True)
        records.append(_blend(*source, 0, top, SIZE, 8, top, SIZE, 8, constant, per_pixel))
    yield "emf-alphablend-flag1-unscaled", _metafile(records)
    small = dib32(32, 32, lambda x, y: premultiplied(x * 4, y))
    records = [_background(), _blend(*small, 0, 0, SIZE, 64, 0, 32, 16, 255, True)]
    records.append(_blend(*small, 0, 64, SIZE, 64, 16, 32, 16, 160, True))
    yield "emf-alphablend-flag1-stretched", _metafile(records)
