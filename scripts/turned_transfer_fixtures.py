"""Two-colour pictures and pictures of palette entries, on turned and sheared pages."""

import struct

from emf_feature_fixtures import (
    BLACKONWHITE,
    BS_SOLID,
    DEFAULT_PALETTE,
    DIB_PAL_COLORS,
    SRCAND,
    SRCCOPY,
    SRCINVERT,
    mono_dib,
    palette_dib,
    transfer_background,
)

from pillow_wmf.emf import bitmaps, fixed, variable

TILTED, SHEARED, MIRRORED = (0.96, 0.28, -0.28, 0.96), (1.0, 0.0, 0.4, 1.0), (-0.96, 0.28, 0.28, 0.96)
# How far right and down of its cell's corner each page has its origin.
ORIGINS = {TILTED: (4, 1), SHEARED: (1, 2), MIRRORED: (14, 1)}
WHITEONBLACK, COLORONCOLOR = 2, 3
MERGECOPY, NOTSRCCOPY = 0x00C000CA, 0x00330008
# A part of a picture of 16 by 12 that goes beyond three of its edges.
BEYOND = (-3, 2, 20, 12)


def bit(x, y):
    return (73 * x + 41 * y * y + 29 * x * y ^ x * x) % 7 < 3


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


SHEETS = (palette_bits, two_colours)


def cases(drawing_class):
    for draw in SHEETS:
        drawing = drawing_class(128)
        draw(drawing)
        yield f"emf-turned-{draw.__name__.replace('_', '-')}", drawing.metafile()
