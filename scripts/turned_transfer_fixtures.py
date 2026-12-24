"""Transfers on turned and sheared pages, a kind of source to each sheet."""

import struct

from emf_drawing import Drawing
from emf_feature_fixtures import (
    BLACKONWHITE,
    BS_HATCHED,
    BS_NULL,
    BS_SOLID,
    DEFAULT_PALETTE,
    DIB_PAL_COLORS,
    HALFTONE,
    HS_DIAGCROSS,
    SCATTERED,
    SOURCE,
    SRCAND,
    SRCCOPY,
    SRCINVERT,
    argb_dib,
    gradient,
    indexed_dib,
    mono_dib,
    palette_dib,
    rgb_dib,
    source_fields,
    transfer_background,
)

from pillow_wmf.emf import bitmaps, fixed, variable

TILTED, SHEARED = (0.96, 0.28, -0.28, 0.96), (1.0, 0.0, 0.4, 1.0)
MIRRORED, QUARTER = (-0.96, 0.28, 0.28, 0.96), (0.0, 1.0, -1.0, 0.0)
# How far right and down of its cell's corner each page has its origin.
ORIGINS = {TILTED: (4, 1), SHEARED: (1, 2), MIRRORED: (14, 1), QUARTER: (13, 2)}
WHITEONBLACK, COLORONCOLOR, DIB_PAL_INDICES = 2, 3, 2
MERGECOPY, PATPAINT = 0x00C000CA, 0x00FB0A09
NOTSRCCOPY = 0x00330008


def bit(x, y):
    return (73 * x + 41 * y * y + 29 * x * y ^ x * x) % 7 < 3


KEY = (240, 200, 40)
KEYED = indexed_dib(
    16, 12, 4, lambda x, y: 0 if bit(x, y) else (x + y) % 5, (KEY, *((40 * n, 90, 200 - 30 * n) for n in range(1, 5)))
)
BLENDS = (
    ("TransparentBlt", KEYED, {"transparent": KEY[0] | KEY[1] << 8 | KEY[2] << 16}),
    ("AlphaBlend", SOURCE, {"blend": 0x00800000}),
    ("AlphaBlend", argb_dib(16, 12), {"blend": 0x01C00000}),
)
# A part of a picture of 16 by 12 that goes beyond three of its edges.
BEYOND = (-3, 2, 20, 12)


def cells(d, content, across=6, height=32):
    """Draws each (page, function) at its own place, with the function's clip in the cell's pixels."""
    transfer_background(d)
    d.brush(BS_SOLID, 0x4040FF)
    for index, (page, draw, *clipped) in enumerate(content):
        left, top = 128 // across * (index % across), height * (index // across)
        d.add(fixed.SaveDC())
        if clipped:
            # A notch and a hole, so that the rows of the clip are of several parts.
            d.add(fixed.IntersectClipRect(left + 2, top + 2, left + 17, top + 14))
            d.add(fixed.ExcludeClipRect(left + 6, top + 5, left + 9, top + 8))
            d.add(fixed.ExcludeClipRect(left + 12, top + 1, left + 14, top + 11))
        x, y = ORIGINS[page]
        d.add(fixed.SetWorldTransform(*page, float(left + x), float(top + y)))
        draw(d)
        d.add(fixed.RestoreDC(-1))


def stretch_dib(source, rop=SRCCOPY, *, mode=COLORONCOLOR, usage=0, place=(0, 0, 12, 9), crop=(0, 0, 16, 12)):
    info, bits = source
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)

    def draw(d):
        blocks = offset, len(info), offset + len(info), len(bits)
        d.add(fixed.SetStretchBltMode(mode))
        d.add(bitmaps.StretchDIBits(0, 0, 0, 0, *place[:2], *crop, *blocks, usage, rop, *place[2:], info + bits))

    return draw


def transfer(name, blocks, place=(0, 0, 12, 9), crop=(0, 0, 16, 12), *, mode=COLORONCOLOR, brush=None, **more):
    """A record that draws ``blocks`` (a source, and perhaps a mask) from ``crop`` in ``place``."""
    cls = getattr(bitmaps, name)
    fields, data = source_fields(cls, blocks)
    values = dict(zip(("x", "y", "width", "height"), place, strict=True))
    values |= dict(zip(("src_x", "src_y", "src_width", "src_height"), crop, strict=True))
    fields |= {key: value for key, value in values.items() if key in cls.fields} | more

    def draw(d):
        d.add(fixed.SetStretchBltMode(mode))
        if brush:
            brush(d)
        d.add(cls(**fields, data=data))

    return draw


def plg_blt(corners, blocks=SOURCE, crop=(0, 0, 16, 12)):
    names = ("x0", "y0", "x1", "y1", "x2", "y2")
    return transfer("PlgBlt", blocks, crop=crop, **dict(zip(names, corners, strict=True)))


def select_palette(d):
    entries = ((255, 0, 0, 0), (0, 96, 0, 0), (240, 240, 160, 0), (32, 0, 160, 0), (255, 160, 64, 0))
    d.add(variable.CreatePalette(100, entries), fixed.SelectPalette(100), fixed.RealizePalette())


def palette_bits(d):
    """Two-colour pictures of palette entries, copied, XORed and ANDed in each stretch mode.

    The first entry is the lighter one. The sheared pictures name one beyond
    the palette. Below, pictures of 4 and 8 bits, and one of the stock palette.
    """
    select_palette(d)
    pictures = {TILTED: palette_dib(1, 16, 12, (2, 3), bit), SHEARED: palette_dib(1, 16, 12, (4, 6), bit)}
    content = [
        (page, stretch_dib(picture, rop, mode=mode, usage=DIB_PAL_COLORS, place=(0, 0, 14, 10)))
        for page, picture in pictures.items()
        for rop in (SRCCOPY, SRCINVERT, SRCAND)
        for mode in (1, 2, 3, 4)
    ]
    four = palette_dib(4, 16, 12, (4, 3, 2, 1, 0, 9), lambda x, y: (x // 3 + y // 2) % 6)
    eight = palette_dib(8, 16, 12, (2, 4, 1, 7), lambda x, y: (x // 2 + y // 3) % 4)
    content += [
        (TILTED, stretch_dib(picture, mode=mode, usage=DIB_PAL_COLORS)) for picture in (four, eight) for mode in (3, 4)
    ]

    def stock(mode):
        draw = stretch_dib(palette_dib(1, 16, 12, (10, 4), bit), mode=mode, usage=DIB_PAL_COLORS)
        return lambda d: (d.add(fixed.SelectPalette(DEFAULT_PALETTE)), draw(d))

    cells(d, content + [(TILTED, stock(mode)) for mode in (1, 2, 3, 4)], height=21)


def odd_sources(d):
    """Sources that a transfer may refuse: palette indexes for the device, flat places, null brushes, beyond the edges."""
    select_palette(d)
    two = palette_dib(1, 16, 12, (2, 3), bit)
    raw = {n: palette_dib(n, 16, 12, (), lambda x, y, n=n: (x // 2 + y // 3) % min(1 << n, 5)) for n in (1, 8)}
    content = [(TILTED, stretch_dib(raw[1], mode=mode, usage=DIB_PAL_INDICES)) for mode in (1, 2, 3, 4)]
    content += [(TILTED, stretch_dib(raw[8], mode=mode, usage=DIB_PAL_INDICES)) for mode in (3, 4)]
    content += [(TILTED, stretch_dib(raw[1], SRCINVERT, mode=mode, usage=DIB_PAL_INDICES)) for mode in (1, 3)]
    content += [(TILTED, stretch_dib(two, mode=mode, usage=3)) for mode in (1, 3)]
    pal = {"usage": DIB_PAL_COLORS}
    content += [(TILTED, transfer("BitBlt", two, rop=SRCCOPY, mode=mode, **pal)) for mode in (1, 4)]
    content += [(TILTED, transfer("StretchBlt", two, rop=SRCINVERT, mode=2, **pal))]
    masked = {"crop": (1, 2, 0, 0), "mask_x": 2, "mask_y": 1}
    content += [(TILTED, transfer("MaskBlt", (*two, *SCATTERED), rop=0xCCAA0029, mode=2, **masked, **pal))]
    content += [(TILTED, stretch_dib(SOURCE, place=(0, 4, 12, 0)))]
    content += [(TILTED, transfer("StretchBlt", SOURCE, (0, 4, 12, 0), rop=SRCCOPY))]
    # The brush, the source and the brush, and neither where the mask is 1.
    for rop in (0xCCF00021, 0x55C000CA, 0xF0550009):
        blocks = (*SOURCE, *SCATTERED)
        content += [(TILTED, transfer("MaskBlt", blocks, rop=rop, **masked, brush=lambda d: d.brush(BS_NULL, 0)))]
    content += [(TILTED, transfer(name, source, crop=BEYOND, **more)) for name, source, more in BLENDS]
    cells(d, content)


def two_colours(d):
    """Two-colour pictures by other operations than a copy, mirrored, clipped, sheared and beyond their edges."""
    picture = mono_dib(16, 12, bit, ((240, 200, 40), (60, 20, 130)))
    content = []
    whole = {"place": (0, 0, 14, 10)}
    for mode in (BLACKONWHITE, WHITEONBLACK):
        content += [
            (TILTED, stretch_dib(picture, rop, mode=mode, **whole))
            for rop in (SRCINVERT, SRCAND, NOTSRCCOPY, MERGECOPY)
        ]
        content += [
            (TILTED, stretch_dib(picture, mode=mode, place=(14, 0, -14, 10))),
            (TILTED, stretch_dib(picture, SRCINVERT, mode=mode, place=(0, 10, 14, -10))),
            (MIRRORED, stretch_dib(picture, mode=mode, **whole)),
            (SHEARED, stretch_dib(picture, mode=mode, **whole)),
            (TILTED, stretch_dib(picture, mode=mode, **whole), True),
            (SHEARED, stretch_dib(picture, SRCINVERT, mode=mode, **whole), True),
            (TILTED, stretch_dib(picture, mode=mode, crop=BEYOND)),
            (TILTED, stretch_dib(picture, SRCINVERT, mode=mode, crop=BEYOND)),
        ]
    cells(d, content)


def pictures(d):
    """Transfers of a picture that are mirrored, clipped, thin, beyond its edges, or also of a brush; then PlgBlts."""

    def hatched(d):
        d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS)

    content = [
        (TILTED, transfer("StretchBlt", SOURCE, crop=(16, 0, -16, 12), rop=SRCCOPY)),
        (TILTED, transfer("StretchBlt", SOURCE, crop=(0, 12, 16, -12), rop=SRCCOPY)),
        (TILTED, transfer("StretchBlt", SOURCE, (12, 0, -12, 9), rop=SRCCOPY)),
        (MIRRORED, transfer("StretchBlt", SOURCE, rop=SRCCOPY)),
        (SHEARED, transfer("StretchBlt", SOURCE, rop=SRCINVERT)),
        (QUARTER, transfer("BitBlt", SOURCE, crop=(2, 1, 0, 0), rop=SRCCOPY)),
        (TILTED, transfer("StretchBlt", SOURCE, crop=BEYOND, rop=SRCCOPY)),
        (TILTED, transfer("StretchBlt", SOURCE, crop=BEYOND, rop=SRCINVERT)),
        (TILTED, stretch_dib(SOURCE, crop=BEYOND)),
        (TILTED, stretch_dib(SOURCE, crop=BEYOND, mode=HALFTONE)),
        (TILTED, transfer("StretchBlt", SOURCE, rop=MERGECOPY)),
        (TILTED, transfer("StretchBlt", SOURCE, rop=PATPAINT, brush=hatched)),
        (SHEARED, transfer("StretchBlt", SOURCE, rop=MERGECOPY, brush=hatched)),
        (TILTED, transfer("StretchBlt", SOURCE, (4, 0, 1, 9), rop=SRCINVERT)),
        (TILTED, stretch_dib(SOURCE, place=(0, 4, 12, 1), mode=HALFTONE)),
        (TILTED, transfer("StretchBlt", SOURCE, (0, 4, 12, 1), rop=SRCCOPY)),
        (TILTED, transfer("StretchBlt", SOURCE, rop=SRCCOPY), True),
        (SHEARED, transfer("StretchBlt", SOURCE, rop=SRCINVERT), True),
    ]
    cells(d, content)
    # PlgBlts, whose corners are on the page: upright pages for the first four.
    corners = ((1, 2, 13, 2, 5, 11), (16, 1, 4, 4, 18, 11), (3, 1, 15, 4, 1, 10), (3, 1, 15, 4, 1, 10))
    for column in range(6):
        x, y = 21 * column, 96
        d.add(fixed.SaveDC())
        if column == 2:
            d.add(
                fixed.IntersectClipRect(x + 2, y + 2, x + 17, y + 14), fixed.ExcludeClipRect(x + 6, y + 5, x + 9, y + 8)
            )
        page = (1.0, 0.0, 0.0, 1.0) if column < 4 else (TILTED, SHEARED)[column - 4]
        d.add(fixed.SetWorldTransform(*page, float(x + 2 * (column == 4)), float(y)))
        crop = BEYOND if column == 3 else (0, 0, 16, 12)
        plg_blt(corners[column % 4], crop=crop)(d)
        d.add(fixed.RestoreDC(-1))


def masks(d):
    """MaskBlts of a picture that are clipped, sheared, mirrored or scaled, and those of a brush too."""
    copy, chosen, merged = 0xAACC0020, 0xCCAA0029, 0xF0660046
    blocks = (*SOURCE, *SCATTERED)
    pattern = rgb_dib(5, 3, gradient)

    def dib_pattern(d):
        info, bits = pattern
        offset = 8 + struct.calcsize("<" + bitmaps.CreateDIBPatternBrushPt.wire_layout)
        place = offset, len(info), offset + len(info), len(bits)
        d.select(lambda slot: bitmaps.CreateDIBPatternBrushPt(slot, 0, *place, info + bits))

    def mask_blt(rop, place=(0, 0, 12, 9), crop=(1, 2, 0, 0), **more):
        return transfer("MaskBlt", blocks, place, crop, **{"rop": rop, "mask_x": 2, "mask_y": 1} | more)

    content = []
    for rop in (copy, chosen, merged):
        content += [
            (TILTED, mask_blt(rop), True),
            (SHEARED, mask_blt(rop)),
            (TILTED, mask_blt(rop, (12, 0, -12, 9), (13, 2, 0, 0), mask_x=14)),
            (TILTED, mask_blt(rop, src_m11=0.5, src_m22=0.5)),
        ]
    brushes = (
        lambda d: d.brush(BS_HATCHED, 0x0000C0, HS_DIAGCROSS),
        dib_pattern,
    )
    for rop in (0xCCF00021, 0x55C000CA, 0xF0550009):
        content += [(TILTED, mask_blt(rop, brush=brush)) for brush in brushes]
    content += [(TILTED, mask_blt(rop, mode=HALFTONE)) for rop in (copy, chosen)]
    cells(d, content)


def blends(d):
    """TransparentBlts and AlphaBlends that are sheared, mirrored, clipped or smaller, or take a part of the picture."""
    content = []
    for name, source, more in BLENDS:
        content += [
            (TILTED, transfer(name, source, **more)),
            (SHEARED, transfer(name, source, **more)),
            (MIRRORED, transfer(name, source, **more)),
            (TILTED, transfer(name, source, **more), True),
            (TILTED, transfer(name, source, (0, 0, 7, 5), **more)),
            (TILTED, transfer(name, source, crop=(3, 2, 9, 7), mode=HALFTONE, **more)),
        ]
    content += [(TILTED, transfer(name, source, (12, 0, -12, 9), **more)) for name, source, more in BLENDS]
    cells(d, content)


SHEETS = (palette_bits, odd_sources, two_colours, pictures, masks, blends)


def cases():
    for draw in SHEETS:
        drawing = Drawing(128)
        draw(drawing)
        yield f"emf-turned-{draw.__name__.replace('_', '-')}", drawing.metafile()
