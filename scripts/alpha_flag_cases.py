"""AlphaBlend with BlendFlags bit 0 over a destination that varies per pixel.

Each pixel samples one (alpha, source, destination) triple per channel, so a
128x128 reference pins the blend arithmetic across the whole alpha range:
per-pixel alpha, constant alpha, and both, unscaled and enlarged. The other
stretched cases cover each HALFTONE path (replication, the fast and general
enlargement filters and reduction), whole and clipped: alpha is replicated or
averaged beside the filtered colours, with a phase that depends on the clip.
"""

import struct

from pillow_wmf.emf import Metafile, bitmaps, fixed, variable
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


def region_data(rectangles):
    """A RegionData object (MS-EMF 2.2.24) around ``rectangles``."""
    lefts, tops, rights, bottoms = zip(*rectangles, strict=True)
    header = struct.pack(
        "<4I4i", 32, 1, len(rectangles), 16 * len(rectangles), min(lefts), min(tops), max(rights), max(bottoms)
    )
    return header + b"".join(struct.pack("<4i", *rectangle) for rectangle in rectangles)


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


def textured(x, y):
    """Premultiplied noise with more colours than the engine's colour census tolerates."""
    alpha = (x * 37 + y * 61 + x * y) % 256
    return (*(alpha * ((x * a + y * b) % 256) // 255 for a, b in ((29, 83), (101, 43), (67, 149))), alpha)


def unclamped(x, y):
    """Not premultiplied: channels can exceed alpha."""
    return (x * 83 + y * 29) % 256, (x * 41 + y * 113) % 256, (x * 151 + y * 7) % 256, (x * 97 + y * 59) % 256


def _stretch(source, size, rectangle, *, clip=None, constant=255, per_pixel=True, flags=1, **place):
    """A blend of the whole source onto (x, y, width, height), inside an optional clip."""
    x, y, width, height = rectangle
    blend = flags << 8 | constant << 16 | (0x01000000 if per_pixel else 0)
    place = {"x": x, "y": y, "width": width, "height": height, "blend": blend, "src_width": size[0]} | place
    header, bits = source
    record = bitmaps.AlphaBlend(**_fields(header, bits, **{"src_height": size[1]} | place), data=header + bits)
    if clip is None:
        return [record]
    region = variable.ExtSelectClipRgn(5, region_data(clip))  # RGN_COPY
    return [fixed.SaveDC(), region, record, fixed.RestoreDC(-1)]


def _filtered_cases():
    """Sources above the engine's small-image limit, with many colours."""
    size = (50, 50)
    noise = dib32(*size, textured)
    records = _stretch(noise, size, (2, 1, 124, 62))
    records += _stretch(noise, size, (2, 65, 124, 62), clip=[(37, 80, 119, 123)])
    yield "fast", records
    records = _stretch(noise, size, (-100, 1, 330, 50), clip=[(0, 0, 128, 51)])
    records += _stretch(noise, size, (2, -60, 60, 270), clip=[(2, 53, 62, 128)])
    records += _stretch(noise, size, (-90, -101, 330, 270), clip=[(65, 54, 127, 127)])
    yield "general", records
    size = (64, 48)
    noise = dib32(*size, textured)
    records = _stretch(noise, size, (1, 1, 40, 31)) + _stretch(noise, size, (43, 1, 40, 48))
    records += _stretch(noise, size, (85, 1, 41, 60)) + _stretch(noise, size, (1, 34, 41, 14))
    records += _stretch(noise, size, (1, 51, 64, 31)) + _stretch(noise, size, (1, 84, 90, 42))
    records += _stretch(noise, size, (67, 63, 40, 31), clip=[(75, 68, 107, 94)])
    records += _stretch(noise, size, (93, 63, 34, 64), clip=[(109, 70, 127, 127)])
    yield "reduced", records
    size = (50, 50)
    noise = dib32(*size, textured)
    # A clip of two rectangles, then one of sixteen inside the blend and another far outside it.
    records = _stretch(noise, size, (2, 1, 124, 60), clip=[(31, 12, 70, 30), (52, 30, 119, 57)])
    holes = [
        (40 + 18 * column, 76 + 12 * row, 52 + 18 * column, 84 + 12 * row) for row in range(4) for column in range(4)
    ]
    records += _stretch(noise, size, (2, 65, 124, 60), clip=[*holes, (0, 0, 1, 1)])
    yield "complex-clip", records


def _replicated_cases():
    """Small sources, whose colours are replicated; reductions keep each run's last scan."""
    records = []
    for column, (clip, pixel) in enumerate(((None, textured), (None, unclamped), ((2, 11, 5, 25), textured))):
        for row, (size, (width, height)) in enumerate(
            (((9, 8), (6, 30)), ((8, 9), (30, 6)), ((7, 6), (33, 41)), ((18, 5), (14, 23)))
        ):
            x, y = 3 + 42 * column, (2, 36, 46, 92)[row]
            low = (x + clip[0], y + clip[1]) if clip else None
            clips = [(*low, x + width, y + height)] if clip and low[1] < y + height else None
            records += _stretch(dib32(*size, pixel), size, (x, y, width, height), clip=clips)
    header, bits = dib24(9, 8, lambda x, y: opaque(x * 13, y * 29)[:3])
    records.append(fixed.SetStretchBltMode(4))
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    placement = (20, 2, 0, 0, 9, 8, offset, len(header), offset + len(header), len(bits))
    records.append(bitmaps.StretchDIBits(0, 0, SIZE - 1, SIZE - 1, *placement, 0, SRCCOPY, 6, 30, header + bits))
    yield "replicated", records


def _constant_cases():
    """A partial constant ignores per-pixel alpha; the DC's stretch mode and colour adjustment never apply."""
    size = (50, 50)
    solid = dib24(*size, lambda x, y: unclamped(x, y)[:3])
    noise = dib32(*size, textured)
    adjusted = fixed.SetColorAdjustment(24, 0, 2, 20000, 10000, 5000, 500, 9000, 30, -20, 40, 25)
    records = [fixed.SetStretchBltMode(4), adjusted]
    records += _stretch(solid, size, (1, 1, 62, 60), per_pixel=False)
    records += _stretch(solid, size, (65, 1, 62, 60), per_pixel=False, constant=97)
    records += _stretch(noise, size, (1, 64, 62, 60), constant=254)
    records += _stretch(noise, size, (65, 64, 30, 30), constant=255)
    records += _stretch(noise, size, (97, 64, 30, 30), constant=255, per_pixel=False)
    records += _stretch(solid, size, (65, 96, 30, 30), constant=1, per_pixel=False)
    records += _stretch(noise, size, (97, 96, 30, 30), constant=128, flags=0x81)
    yield "constant", records


def _transformed_cases():
    """Mirroring and rotating transforms sample the source first, so bit 0 has no effect."""
    size = (20, 16)
    noise = dib32(*size, textured)
    records = [fixed.SaveDC()]
    for transform in (
        (-1.0, 0.0, 0.0, 1.0, 62.0, 2.0),
        (1.0, 0.0, 0.0, -1.0, 66.0, 60.0),
        (0.8, 0.6, -0.6, 0.8, 34.0, 64.0),
    ):
        records += [fixed.SetWorldTransform(*transform), *_stretch(noise, size, (2, 2, 54, 50))]
    yield "transformed", [*records, fixed.RestoreDC(-1)]


def _mirrored_cases():
    """Mirrored blends with and without bit 0, enlarged and reduced on either axis."""
    size = (20, 16)
    noise = dib32(*size, textured)
    records = [fixed.SaveDC()]
    for row, flags in enumerate((0, 1)):
        for column, (xx, yy) in enumerate(((-1.0, 1.0), (1.0, -1.0), (-1.0, -1.0))):
            for half, extent in enumerate(((33, 27), (13, 11), (13, 27))):
                left = column * 42 + (2 if half < 1 else 2 + (half - 1) * 18)
                top = row * 64 + (2 if half == 0 else 32)
                offset = (left + extent[0] if xx < 0 else left, top + extent[1] if yy < 0 else top)
                records += [
                    fixed.SetWorldTransform(xx, 0.0, 0.0, yy, *map(float, offset)),
                    *_stretch(noise, size, (0, 0, *extent), flags=flags),
                ]
    yield "mirrored", [*records, fixed.RestoreDC(-1)]


def _rejected_cases():
    """A source rectangle outside the bitmap and reversed extents draw nothing."""
    size = (20, 16)
    noise = dib32(*size, textured)
    records = _stretch(noise, size, (2, 2, 40, 40), src_x=1)
    records += _stretch(noise, size, (44, 2, 40, 40), src_y=-1)
    records += _stretch(noise, size, (84, 44, -40, 40))
    records += _stretch(noise, size, (86, 44, 40, 40), src_x=20, src_width=-20)
    records += _stretch(noise, size, (2, 86, 40, 40), src_x=2, src_width=18)
    yield "rejected", records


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
    groups = (_filtered_cases, _replicated_cases, _constant_cases, _transformed_cases, _mirrored_cases, _rejected_cases)
    for name, records in (case for group in groups for case in group()):
        yield f"emf-alphablend-flag1-{name}", _metafile([_background(), *records])
