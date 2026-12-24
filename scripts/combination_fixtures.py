"""Combinations of values that are each on other sheets, but not together, one per small cell.

The raster operations are drawn where the pattern, the source and the canvas have colours at random, so that
each cell holds every combination of their bits.
"""

import struct
from random import Random
from types import SimpleNamespace

from colour_space_fixtures import calibration
from emf_drawing import Drawing
from emf_feature_fixtures import (
    BS_DIBPATTERN,
    BS_HATCHED,
    BS_SOLID,
    HALFTONE,
    OPAQUE,
    PATCOPY,
    PS_DASH,
    PS_ENDCAP_FLAT,
    PS_ENDCAP_ROUND,
    PS_ENDCAP_SQUARE,
    PS_GEOMETRIC,
    PS_JOIN_BEVEL,
    PS_JOIN_MITER,
    PS_JOIN_ROUND,
    PS_NULL,
    PS_SOLID,
    SRCCOPY,
    TRANSPARENT,
    ext_text_a,
    ext_text_w,
    gradient,
    mono_dib,
    poly_text,
    rgb_dib,
    source_fields,
    text_font,
)
from rare_form_fixtures import BS_PATTERN, mono_brush, pen_with
from verbatim_recorder import VerbatimRecorder

from pillow_wmf import PlaceableHeader
from pillow_wmf.bitmap import encode_dib
from pillow_wmf.emf import bitmaps, fixed, text, variable
from pillow_wmf.objects import BitmapData

COLORONCOLOR = 3
PS_DASHDOT, PS_DASHDOTDOT = 3, 4
DIB_RGB_COLORS, DIB_PAL_COLORS = 0, 1
ORANGE, BLUE = 0x0080FF, 0xC04000
BLACK_BRUSH = 0x80000004

# Raster operations

BLOCK, PER_ROW, SIDE = 21, 42, 3


def noise(seed, width, height=None):
    random = Random(seed)
    colors = [[random.randbytes(3) for _ in range(width)] for _ in range(height or width)]
    return rgb_dib(width, height or width, lambda x, y: colors[y][x])


def dib_brush(slot, info, bits, usage=DIB_RGB_COLORS):
    offset = 8 + struct.calcsize("<" + bitmaps.CreateDIBPatternBrushPt.wire_layout)
    parts = offset, len(info), offset + len(info), len(bits), info + bits
    return bitmaps.CreateDIBPatternBrushPt(slot, usage, *parts)


def transfer(name, blocks, place, crop, **more):
    cls = getattr(bitmaps, name)
    fields, data = source_fields(cls, blocks)
    values = dict(zip(("x", "y", "width", "height"), place, strict=True))
    values |= dict(zip(("src_x", "src_y", "src_width", "src_height"), crop, strict=True))
    return cls(**fields | {key: value for key, value in values.items() if key in cls.fields} | more, data=data)


def stretch_dib(source, place, crop, rop=SRCCOPY, usage=DIB_RGB_COLORS):
    info, bits = source
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)
    blocks = offset, len(info), offset + len(info), len(bits)
    x, y, width, height = place
    return bitmaps.StretchDIBits(0, 0, 0, 0, x, y, *crop, *blocks, usage, rop, width, height, info + bits)


def raster_operations(d):
    """Six bands of 256 cells: plain, stretched without and with halftoning, the same of a DIB, and masked."""
    d.pen(PS_NULL, 0, 0)
    d.select(lambda slot: dib_brush(slot, *noise(1, 8)))
    d.add(whole())
    d.select(lambda slot: dib_brush(slot, *noise(2, 8)))
    plain, small, large = noise(3, 3), noise(4, 2), noise(5, 4)
    mask = mono_dib(SIDE, SIDE, lambda x, y: (x + y) % 2, ((0, 0, 0), (255, 255, 255)))
    for table in range(256):
        rop = table << 16
        x, y = table % PER_ROW * SIDE, table // PER_ROW * SIDE
        places = [(x, y + band * BLOCK, SIDE, SIDE) for band in range(6)]
        other = table * 37 + 11 & 0xFF
        d.add(
            transfer("BitBlt", plain, places[0], (0, 0, 3, 3), rop=rop),
            fixed.SetStretchBltMode(COLORONCOLOR),
            transfer("StretchBlt", small, places[1], (0, 0, 2, 2), rop=rop),
            stretch_dib(small, places[2], (0, 0, 2, 2), rop),
            transfer("MaskBlt", (*plain, *mask), places[3], (0, 0, 3, 3), rop=other << 24 | rop),
            fixed.SetStretchBltMode(HALFTONE),
            transfer("StretchBlt", large, places[4], (0, 0, 4, 4), rop=rop),
            stretch_dib(large, places[5], (0, 0, 4, 4), rop),
        )


def whole():
    return fixed.Rectangle(0, 0, 129, 129)


# Pens

ENDS = PS_ENDCAP_ROUND, PS_ENDCAP_SQUARE, PS_ENDCAP_FLAT
JOINS = PS_JOIN_ROUND, PS_JOIN_BEVEL, PS_JOIN_MITER


def pens(d):
    """Hatched pens over both backgrounds, patterns with dashes, then dashes and dots with each end and corner.

    Beside the hatches are the monochrome patterns of deep bitmaps, and bitmaps of which some rows are drawn.
    """
    d.brush(BS_SOLID, 0xE0F0D0)
    d.pen(PS_NULL, 0, 0)
    d.add(whole(), fixed.SetTextColor(0x202080), fixed.SetBkColor(0x60E0F0))
    thick = PS_GEOMETRIC | PS_ENDCAP_FLAT | PS_JOIN_MITER
    for index in range(12):
        x, y = index % 8 * 16, index // 8 * 16
        hatch, mode = index % 6, OPAQUE if index < 6 else TRANSPARENT
        d.add(fixed.SetBkMode(mode))
        d.select(lambda slot, hatch=hatch: pen_with(slot, thick | PS_SOLID, 9, BS_HATCHED, BLUE, hatch))
        d.add(variable.Polyline((0, 0, 0, 0), ((x + 1, y + 11), (x + 10, y + 11), (x + 10, y + 1))))
    mono = mono_dib(8, 8, lambda x, y: int((x ^ y) & 2 > 0), ((0, 0, 0), (255, 255, 255)))
    color = rgb_dib(8, 8, lambda x, y: gradient(4 * x, 3 * y))
    kinds = (
        dict(brush_style=BS_PATTERN, color=DIB_RGB_COLORS, source=mono),
        dict(brush_style=BS_DIBPATTERN, color=DIB_RGB_COLORS, source=color),
        dict(brush_style=BS_HATCHED, color=BLUE, hatch=5),
    )
    d.add(fixed.SetBkMode(TRANSPARENT))
    for index in range(20):
        kind = kinds[index % 3] if index < 12 else kinds[index % 2 + 1]
        dash = (index // 3 if index < 12 else (index - 12) // 2) + PS_DASH
        end = PS_ENDCAP_FLAT if index < 12 else PS_ENDCAP_SQUARE
        x, y = index % 4 * 32, 32 + index // 4 * 8
        style = PS_GEOMETRIC | PS_JOIN_MITER | end | dash
        d.select(lambda slot, style=style, kind=kind: pen_with(slot, style, 4, **kind))
        d.add(variable.Polyline((0, 0, 0, 0), ((x + 2, y + 4), (x + 30, y + 4))))
    for index in range(18):
        dash = (PS_DASHDOT, PS_DASHDOTDOT)[index // 9]
        style = PS_GEOMETRIC | dash | ENDS[index // 3 % 3] | JOINS[index % 3]
        x, y = index % 6 * 21, 73 + index // 6 * 18
        d.select(lambda slot, style=style: pen_with(slot, style, 3, BS_SOLID, BLUE))
        corners = (x + 3, y + 14), (x + 8, y + 3), (x + 11, y + 14), (x + 18, y + 14), (x + 18, y + 3)
        d.add(variable.Polyline((0, 0, 0, 0), corners))
    for index, source in enumerate(channel_formats()):
        filled(d, lambda slot, source=source: mono_brush(slot, DIB_RGB_COLORS, source), 64 + index * CELL, 16)
    source, places = header_dib(40, 24, top_down=True), [(64 + index * CELL, 24) for index in range(8)]
    crop = 0, 0, DRAWN, 5
    d.add(
        set_dib(source, *places[0]),
        set_dib(source, *places[1], src_y=1, height=5),
        set_dib(source, *places[2], src_y=3),
        stretch_dib(source, (*places[3], *crop[2:]), crop),
        stretch_dib(source, (*places[4], *crop[2:]), crop, 0x330008),
        stretch_dib(source, (*places[5], DRAWN, 9), (0, 0, DRAWN, 9)),
        fixed.SetStretchBltMode(HALFTONE),
        stretch_dib(source, (*places[6], *crop[2:]), crop),
        fixed.SetStretchBltMode(COLORONCOLOR),
        fixed.SetWorldTransform(2.0, 0.0, 0.0, 2.0, 0.0, 0.0),
        stretch_dib(source, (places[7][0] // 2, places[7][1] // 2, 3, 3), (0, 0, 3, 3)),
        fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
    )


# Headers

SIZES = 52, 56, 108, 124
CELL, DRAWN = 8, 7
TABLE = (255, 0, 0), (0, 144, 255), (255, 255, 255), (32, 0, 96)
# Another colour by the default palette than by a table of colours.
INDEXES = 2, 19, 4, 12


def index_at(x, y):
    return (x // 2 + y // 3) % 4


def header_dib(size, depth, *, masks=None, own=False, usage=DIB_RGB_COLORS, rle=False, top_down=False):
    """An 8 by 8 DIB as (info, bits), whose header may name a colour space with the red and blue exchanged."""
    count = 2 if depth == 1 else 4
    if depth <= 8:
        samples = [index_at(x, y) % count for y in range(8) for x in range(8)]
        colors = (INDEXES if usage else TABLE)[:count]
    else:
        samples, colors = [], ()
        fields = masks or {16: (0x7C00, 0x3E0, 0x1F)}.get(depth, (0xFF0000, 0xFF00, 0xFF))
        for y in range(8):
            for x in range(8):
                color = (250 - x * 30, 20 + y * 30, 60 + x * 12) if (x + 2 * y) % 5 else (255, 255, 255)
                shares = zip(color, fields, strict=True)
                samples.append(sum(value * (mask // (mask & -mask)) // 255 * (mask & -mask) for value, mask in shares))
    data = encode_dib(
        8, 8, samples, depth=depth, colors=colors, masks=masks, header_size=size, top_down=top_down, rle=rle,
        color_usage=usage,
    ).data  # fmt: skip
    if own and size >= 108:
        data = data[:56] + bytes(4) + calibration() + data[108:]
    split = size + len(colors) * (2 if usage else 4)
    return data[:split], data[split:] + bytes(-len(data) % 4)


def main_formats():
    for size in SIZES:
        yield header_dib(size, 16, masks=(0xF800, 0x07E0, 0x001F))
        yield header_dib(size, 32, masks=(0x000003FF, 0x000FFC00, 0x3FF00000), own=size == 124)
        yield header_dib(size, 8, own=True)
        yield header_dib(size, 24, own=True, top_down=True)


def other_formats():
    """Of these the usage counts too."""
    for size in (52, 124):
        yield DIB_RGB_COLORS, header_dib(size, 1)
        yield DIB_RGB_COLORS, header_dib(size, 4, own=True)
        yield DIB_RGB_COLORS, header_dib(size, 4, rle=True)
        yield DIB_RGB_COLORS, header_dib(size, 8, rle=True)
        yield DIB_PAL_COLORS, header_dib(size, 1, usage=DIB_PAL_COLORS)
        yield DIB_PAL_COLORS, header_dib(size, 8, usage=DIB_PAL_COLORS)
        yield DIB_RGB_COLORS, header_dib(size, 16)
        yield DIB_RGB_COLORS, header_dib(size, 32, own=True)


def channel_formats():
    """Pixels with all bits of the channels, those that 255 has there, some, or none, by the channels and the header."""
    for size, depth, bits in (
        (40, 32, (10, 10, 10)),
        (52, 32, (10, 10, 10)),
        (40, 32, (8, 8, 8)),
        (52, 32, (8, 8, 8)),
        (124, 32, (8, 8, 8)),
        (40, 16, (5, 5, 5)),
        (52, 16, (5, 5, 5)),
        (52, 32, (5, 6, 5)),
    ):
        red, green, blue = bits
        masks = (1 << red) - 1 << green + blue, (1 << green) - 1 << blue, (1 << blue) - 1
        converted = sum(mask & 0xFF * (mask & -mask) << max(bit - 8, 0) for mask, bit in zip(masks, bits, strict=True))
        samples = (sum(masks), converted, masks[0] | masks[1], 0)
        data = encode_dib(
            8, 8, [samples[x // 2] for _ in range(8) for x in range(8)], depth=depth, masks=masks, header_size=size
        ).data
        split = len(data) - 8 * depth
        yield data[:split], data[split:]


# Where the rows of a top-down bitmap are counted from depends on these, if it is not stretched.
ORIGINS = (0, 0), (0, 1), (1, 0), (1, 1)


def set_dib(source, x, y, usage=DIB_RGB_COLORS, *, src_x=0, src_y=0, height=DRAWN):
    info, bits = source
    offset = 8 + struct.calcsize("<" + bitmaps.SetDIBitsToDevice.wire_layout)
    blocks = offset, len(info), offset + len(info), len(bits), usage, 0, 8
    return bitmaps.SetDIBitsToDevice(0, 0, 0, 0, x, y, src_x, src_y, DRAWN, height, *blocks, info + bits)


def filled(d, creation, x, y):
    """A square with a brush, black if none is made."""
    d.pen(PS_NULL, 0, 0)
    d.add(fixed.SelectObject(BLACK_BRUSH))
    d.select(creation)
    d.add(fixed.Rectangle(x, y, x + DRAWN + 1, y + DRAWN + 1))


def mask_with(size):
    data = encode_dib(
        8, 8, [int(x > y) for y in range(8) for x in range(8)], depth=1, header_size=size,
        colors=((0, 0, 0), (255, 255, 255)),
    ).data  # fmt: skip
    return data[: size + 8], data[size + 8 :]


def headers(d):
    """A row for each record with the longer headers, and at the bottom other formats in the common records."""
    d.brush(BS_SOLID, 0xC0E0C0)
    d.pen(PS_NULL, 0, 0)
    d.add(whole(), fixed.SetTextColor(0x202080), fixed.SetBkColor(0x60E0F0), fixed.SetStretchBltMode(COLORONCOLOR))
    crop, part = (0, 0, DRAWN, DRAWN), (0, 0, 5, 5)
    for column, source in enumerate(main_formats()):
        x, mask = column * CELL, mask_with(SIZES[column // 4])
        top_down = column % 4 == 3
        origin = ORIGINS[column // 4] if top_down else (0, 0)
        scans = (*origin, DRAWN, DRAWN) if top_down and column > 3 else part
        places = [(x, row * CELL, DRAWN, DRAWN) for row in range(11)]
        top = places[3][1]
        corners = {"x0": x, "y0": top, "x1": x + DRAWN, "y1": top, "x2": x, "y2": top + DRAWN}
        d.add(
            transfer("BitBlt", source, places[0], crop, rop=SRCCOPY),
            transfer("StretchBlt", source, places[1], part, rop=SRCCOPY),
            transfer("MaskBlt", (*source, *mask), places[2], crop, rop=0xAACC0020),
            transfer("PlgBlt", (*source, *mask), places[3], crop, **corners),
            transfer("AlphaBlend", source, places[4], crop, blend=0x00A00000),
            transfer("TransparentBlt", source, places[5], crop, transparent=0x0000FF),
            set_dib(source, *places[6][:2], src_x=origin[0], src_y=origin[1]),
            stretch_dib(source, places[7], scans),
        )
        filled(d, lambda slot, source=source: mono_brush(slot, DIB_RGB_COLORS, source), *places[8][:2])
        filled(d, lambda slot, source=source: dib_brush(slot, *source), *places[9][:2])
        style = PS_GEOMETRIC | PS_ENDCAP_FLAT
        d.add(fixed.SelectObject(BLACK_BRUSH + 3))  # The black pen.
        d.select(lambda slot, style=style, source=source: pen_with(slot, style, DRAWN, BS_DIBPATTERN, 0, source=source))
        y = places[10][1] + DRAWN // 2
        d.add(variable.Polyline((0, 0, 0, 0), ((x, y), (x + DRAWN, y))))
    for column, (usage, source) in enumerate(other_formats()):
        x = column * CELL
        places = [(x, row * CELL, DRAWN, DRAWN) for row in range(11, 16)]
        d.add(
            transfer("BitBlt", source, places[0], crop, rop=SRCCOPY, usage=usage),
            transfer("AlphaBlend", source, places[1], crop, blend=0x00A00000, usage=usage),
            set_dib(source, *places[2][:2], usage),
            stretch_dib(source, places[3], part, usage=usage),
        )
        filled(d, lambda slot, source=source, usage=usage: dib_brush(slot, *source, usage), *places[4][:2])


# Text

WIDE, HIGH = 32, 11
NO_RECT, NARROW, REVERSE_INDEX_MAP = 0x100, 0x200, 0x10000
HEBREW = "A\u05d01"


def utf16(string):
    return string.encode("utf-16-le")


def small_text(x, y, string, options=0):
    data = string.encode("latin-1") if options & NARROW else utf16(string)
    scales = (0.0, 0.0)
    return text.SmallTextOut(x, y, options | NO_RECT, 2, *scales, None, data)


def poly(x, y, string, options=0, *, narrow=False, rectangle=(0, 0, -1, -1), mode=1):
    cls = text.PolyTextOutA if narrow else text.PolyTextOutW
    data = string.encode("latin-1") if narrow else utf16(string)
    return poly_text(cls, ((x, y, data, options, rectangle, (5,) * len(string)),), unit=1 if narrow else 2, mode=mode)


def texts(d):
    """Alignments in each of the text records, then the option with which nothing of the text is known."""
    d.brush(BS_SOLID, 0xE8E8E8)
    d.pen(PS_NULL, 0, 0)
    d.add(whole(), fixed.SetTextColor(0x802000), fixed.SetBkColor(0xC0E0F0), fixed.SetBkMode(OPAQUE))
    places = [(index % 4 * WIDE, index // 4 * HIGH + 2) for index in range(44)]
    cells = iter(places)

    def point(alignment, left, top):
        return left + WIDE // 2, top + {0: 0, 8: 9, 24: 7}[alignment & 24]

    text_font(d, -8, "Pillow WMF Bidi", charset=177)
    for alignment in (0x108, 0x10A, 0x10E, 0x11A, 0x11E):
        x, y = point(alignment, *next(cells))
        d.add(fixed.SetTextAlign(alignment), ext_text_w(d, x, y, HEBREW))
    for draw in (poly, small_text):
        for alignment in (0x102, 0x108, 0x10E, 0x11A, 0x11E):
            x, y = point(alignment, *next(cells))
            d.add(fixed.SetTextAlign(alignment), draw(x, y, HEBREW))
    text_font(d, -8, "Pillow WMF Encoding")
    word = "A\u00e9B"
    for draw in (
        poly,
        lambda x, y, string: poly(x, y, string, narrow=True),
        small_text,
        lambda x, y, string: small_text(x, y, string, NARROW),
    ):
        for alignment in (2, 6, 8, 0x18):
            x, y = point(alignment, *next(cells))
            d.add(fixed.SetTextAlign(alignment), draw(x, y, word))
    left, top = next(cells)
    d.add(fixed.SetTextAlign(1), fixed.MoveToEx(left + 1, top + 1), small_text(90, 90, "AB"), small_text(90, 90, "B"))
    d.add(fixed.SetTextAlign(0))
    for option in (REVERSE_INDEX_MAP, REVERSE_INDEX_MAP | 2):
        for draw in (
            lambda x, y, box, option=option: ext_text_w(d, x, y, word, options=option, rectangle=box),
            lambda x, y, box, option=option: ext_text_a(d, x, y, b"A\xe9B", options=option, rectangle=box),
            lambda x, y, box, option=option: poly(x, y, word, option, rectangle=box),
            lambda x, y, box, option=option: poly(x, y, word, option, narrow=True, rectangle=box),
        ):
            left, top = next(cells)
            d.add(draw(left + 3, top, (left + 1, top, left + 24, top + 9)))
    for option in (REVERSE_INDEX_MAP, REVERSE_INDEX_MAP | NARROW):
        left, top = next(cells)
        d.add(small_text(left + 3, top, word, option))
    slots = [(left + shift, top) for left, top in cells for shift in (1, 11, 21)]
    text_font(d, -8, "Pillow WMF Bidi", charset=177)
    glyphs = "\x05\x06"
    d.add(
        poly(*slots[0], HEBREW[1:]),
        poly(*slots[1], "\xe01", narrow=True),
        poly(*slots[2], HEBREW[1:], 0x80, mode=2),
        ext_text_w(d, *slots[3], glyphs, options=REVERSE_INDEX_MAP | 0x10),
    )
    text_font(d, -8, "Pillow WMF Arabic", charset=178)
    d.add(poly(*slots[4], "\u0628\u0628"))


def emf_cases():
    sheets = raster_operations, pens, headers, texts
    names = "raster-operations", "pens", "headers", "text"
    for name, draw in zip(names, sheets, strict=True):
        d = Drawing(128)
        draw(d)
        yield f"emf-combined-{name}", d.metafile()


# WMF


def packed(source):
    return BitmapData("dib", b"".join(source))


def wmf_sheet():
    """Four bands of raster operations as in the EMF, then a row for each record with the longer headers."""
    r = VerbatimRecorder(trace_calls=True)
    r.set_map_mode(8)
    r.set_window_extent(128, 128)
    r.set_viewport_extent(128, 128)
    r.select_object(r.create_pen(PS_NULL, 0, 0))
    r.select_object(r.create_dib_pattern_brush(BS_DIBPATTERN, DIB_RGB_COLORS, packed(noise(1, 8))))
    r.pat_blt(0, 0, 128, 128, PATCOPY)
    r.select_object(r.create_dib_pattern_brush(BS_DIBPATTERN, DIB_RGB_COLORS, packed(noise(2, 8))))
    plain, small, large = (packed(noise(seed, side)) for seed, side in ((3, 3), (4, 2), (5, 4)))
    for table in range(256):
        x, y, rop = table % PER_ROW * SIDE, table // PER_ROW * SIDE, table << 16
        r.dib_bit_blt(x, y, SIDE, SIDE, 0, 0, rop, plain)
        r.set_stretch_mode(COLORONCOLOR)
        r.dib_stretch_blt(x, y + BLOCK, SIDE, SIDE, 0, 0, 2, 2, rop, small)
        r.set_stretch_mode(HALFTONE)
        r.dib_stretch_blt(x, y + 2 * BLOCK, SIDE, SIDE, 0, 0, 4, 4, rop, large)
        r.stretch_dib(x, y + 3 * BLOCK, SIDE, SIDE, 0, 0, 4, 4, rop, DIB_RGB_COLORS, large)
    r.set_stretch_mode(COLORONCOLOR)
    black = r.create_brush(BS_SOLID, 0, 0)
    top = 4 * BLOCK + 2
    # Channel masks come last: a brush that isn't made takes no slot, which would move those of the later ones.
    for column, source in sorted(enumerate(map(packed, main_formats())), key=lambda entry: entry[0] % 4 < 2):
        x, top_down = column * CELL, column % 4 == 3
        origin = ORIGINS[column // 4] if top_down else (0, 0)
        part = (*origin, DRAWN, DRAWN) if top_down and column > 3 else (0, 0, 5, 5)
        r.dib_bit_blt(x, top, DRAWN, DRAWN, *origin, SRCCOPY, source)
        r.dib_stretch_blt(x, top + CELL, DRAWN, DRAWN, *part, SRCCOPY, source)
        r.set_dib_to_device(x, top + 2 * CELL, DRAWN, DRAWN, 0, 0, 0, 8, DIB_RGB_COLORS, source)
        r.stretch_dib(x, top + 3 * CELL, DRAWN, DRAWN, *part, SRCCOPY, DIB_RGB_COLORS, source)
        r.select_object(black)
        r.select_object(r.create_dib_pattern_brush(BS_DIBPATTERN, DIB_RGB_COLORS, source))
        r.rectangle(x, top + 4 * CELL, x + DRAWN + 1, top + 5 * CELL)
    return r


# The first row and the number of rows, of bitmaps with six: up to the last one, to one before it and to one after it.
PARTS = (0, 3), (0, 6), (0, 7), (1, 3), (1, 5), (1, 7), (2, 2), (2, 4), (2, 6), (4, 1), (4, 2), (4, 5)
RECORDS = "BitBlt", "StretchBlt", "StretchDIB", "StretchBlt", "StretchDIB", "BitBlt"
PARTS += (6, 3), (-1, 4), (-1, 7), (-3, 7)


def parts_of_bitmaps():
    """A row for each record with RLE8, RLE4 and top-down monochrome bitmaps, then the same with stretched rows."""
    r = VerbatimRecorder(trace_calls=True)
    r.set_map_mode(8)
    r.set_window_extent(128, 128)
    r.set_viewport_extent(128, 128)
    r.set_stretch_mode(COLORONCOLOR)
    r.select_object(r.create_pen(PS_NULL, 0, 0))
    r.select_object(r.create_brush(BS_SOLID, 0xC0E0C0, 0))
    r.rectangle(0, 0, 129, 129)
    random = Random(6)
    colors = [tuple(random.randbytes(3)) for _ in range(16)]
    kinds = dict(depth=8, colors=colors, rle=True), dict(depth=4, colors=colors, rle=True)
    kinds += (dict(depth=1, colors=((120, 0, 0), (255, 220, 0)), top_down=True),)
    sources = []
    for kind in kinds:
        samples = [random.randrange(len(kind["colors"])) for _ in range(8 * 6)]
        sources.append(BitmapData("dib", encode_dib(8, 6, samples, **kind).data))
    for row in range(16):
        source, record = sources[row % 3 if row < 15 else 2], RECORDS[row // 3]
        for column, (first, count) in enumerate(PARTS):
            place = column * CELL, row * CELL, DRAWN
            left = int(row > 14)
            if record == "BitBlt":
                r.dib_bit_blt(*place, count, left, first, SRCCOPY, source)
                continue
            height = DRAWN if row > 8 else count
            if record == "StretchBlt":
                r.dib_stretch_blt(*place, height, left, first, DRAWN, count, SRCCOPY, source)
            else:
                r.stretch_dib(*place, height, left, first, DRAWN, count, SRCCOPY, DIB_RGB_COLORS, source)
    return r


def placed():
    """A file whose placeable header no recorder writes: with an empty box and no units to the inch."""
    r = VerbatimRecorder(trace_calls=True)
    r.set_window_extent(128, 128)
    r.select_object(r.create_brush(BS_SOLID, BLUE, 0))
    r.rectangle(8, 8, 120, 60)
    r.select_object(r.create_brush(BS_SOLID, ORANGE, 0))
    r.ellipse(20, 40, 90, 120)
    data = bytearray(r.to_bytes(placeable=PlaceableHeader(0, 0, 128, 128, 96)))
    struct.pack_into("<2hH", data, 10, 0, 0, 0)
    checksum = 0
    for word in struct.unpack_from("<10H", data):
        checksum ^= word
    struct.pack_into("<H", data, 20, checksum)
    return SimpleNamespace(calls=r.calls, to_bytes=lambda: bytes(data))


def wmf_cases():
    yield "combined-transfers", wmf_sheet()
    yield "parts-of-bitmaps", parts_of_bitmaps()
    yield "emfplus-placeable-empty", placed()
