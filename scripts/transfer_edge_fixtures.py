"""Transfers that a rule alone decides whether to draw, on upright pages and on turned ones."""

import struct

from emf_drawing import Drawing
from emf_feature_fixtures import (
    BS_NULL,
    BS_SOLID,
    DIB_PAL_COLORS,
    MASK,
    SCATTERED,
    SOURCE,
    SRCCOPY,
    indexed_dib,
    mono_dib,
    region_data,
    source_fields,
    transfer_background,
)
from turned_transfer_fixtures import BEYOND, BLENDS, KEY, MERGECOPY, TILTED, bit, select_palette, transfer

from pillow_wmf.emf import bitmaps, fixed, variable

UPRIGHT, FLIPPED = (1.0, 0.0, 0.0, 1.0), (-1.0, 0.0, 0.0, 1.0)
ORIGINS = {UPRIGHT: (1, 1), FLIPPED: (13, 1), TILTED: (4, 1)}
DSTINVERT, PATCOPY, PATINVERT = 0x00550009, 0x00F00021, 0x005A0049
CHOSEN, COPY = 0xCCAA0029, 0xAACC0020
TRANSPARENT = KEY[0] | KEY[1] << 8 | KEY[2] << 16
FAR = 1 << 27


def cells(d, content, size=(14, 12)):
    """Draws each (page, function) at its own place."""
    transfer_background(d)
    d.brush(BS_SOLID, 0x4040FF)
    select_palette(d)
    across = 128 // size[0]
    for index, (page, draw) in enumerate(content):
        x, y = ORIGINS[page]
        d.add(fixed.SaveDC())
        d.add(
            fixed.SetWorldTransform(
                *page, float(size[0] * (index % across) + x), float(size[1] * (index // across) + y)
            )
        )
        draw(d)
        d.add(fixed.RestoreDC(-1))


def null_brush(d):
    d.brush(BS_NULL, 0)


def stretch_dib(source, rop=SRCCOPY, place=(0, 0, 12, 9), crop=(0, 0, 16, 12), usage=0):
    return whole_picture("StretchDIBits", source, place, crop, usage=usage, rop=rop)


def whole_picture(name, source, place, crop, **more):
    """A StretchDIBits or SetDIBitsToDevice record, which have no transform of the source."""
    cls = getattr(bitmaps, name)
    fields, data = source_fields(cls, source)
    fields |= dict(zip(("x", "y", "width", "height"), place, strict=True))
    fields |= dict(zip(("src_x", "src_y", "src_width", "src_height"), crop, strict=True)) | more
    fields = {key: value for key, value in fields.items() if key in cls.fields}
    return lambda d: d.add(cls(**fields, data=data))


def to_device(source, usage=0, lines=12, start=0, crop=(2, 1, 12, 9)):
    more = {"usage": usage, "start_scan": start, "scan_count": lines}
    return whole_picture("SetDIBitsToDevice", source, (0, 0, 0, 0), crop, **more)


def mask_blt(rop, source=SOURCE, mask=SCATTERED, place=(0, 0, 12, 9), crop=(1, 2, 0, 0), **more):
    return transfer("MaskBlt", (*source, *mask), place, crop, rop=rop, **more)


def every_transfer(source, usage=0, crop=(0, 0, 16, 12)):
    """The records that take a picture, each drawing ``source``."""
    pal = {"usage": usage}
    corners = (0, 0, 12, 0, 0, 9)
    return [
        transfer("BitBlt", source, rop=SRCCOPY, **pal),
        transfer("StretchBlt", source, crop=crop, rop=SRCCOPY, **pal),
        mask_blt(CHOSEN, source, crop=(0, 0, 0, 0), **pal),
        plg(corners, source, crop, **pal),
        transfer("AlphaBlend", source, crop=crop, blend=0x00C00000, **pal),
        transfer("TransparentBlt", source, crop=crop, transparent=TRANSPARENT, **pal),
        stretch_dib(source, crop=crop, usage=usage),
        to_device(source, usage),
    ]


def plg(corners, blocks=SOURCE, crop=(0, 0, 16, 12), **more):
    names = ("x0", "y0", "x1", "y1", "x2", "y2")
    return transfer("PlgBlt", blocks, crop=crop, **dict(zip(names, corners, strict=True)), **more)


def core_dib(depth, width, height, sample, table=b""):
    """A bottom-up DIB of a 12-byte header."""
    stride = (width * depth + 31) // 32 * 4
    rows = []
    for y in range(height - 1, -1, -1):
        value = 0
        for x in range(width):
            value |= sample(x, y) << (stride * 8 - depth * (x + 1))
        rows.append(value.to_bytes(stride, "big"))
    table += bytes(-len(table) % 4)  # Records are made of whole DWORDs.
    return struct.pack("<IHHHH", 12, width, height, 1, depth) + table, b"".join(rows)


def triples(colours, depth):
    colours = [*colours, *[(0, 0, 0)] * ((1 << depth) - len(colours))]
    return b"".join(bytes(colour[::-1]) for colour in colours)


COLOURS = (KEY, (200, 30, 90), (20, 110, 230), (250, 250, 250))


def sample(x, y):
    return (x // 3 + y // 2) % 4


def formats():
    """(source, colour usage) of the layouts that some of the records refuse."""
    names = struct.pack("<16H", 1, 2, 3, 4, *[0] * 12)
    two_bits = struct.pack("<IiiHHIIiiII", 40, 16, 12, 1, 2, 0, 48, 0, 0, 4, 0)
    return (
        (core_dib(8, 16, 12, sample, triples(COLOURS, 8)), 0),
        (core_dib(24, 16, 12, lambda x, y: (0x28C8F0, 0xC81E5A, 0x6E14E6)[(x // 3 + y // 2) % 3]), 0),
        (core_dib(4, 16, 12, sample, names), DIB_PAL_COLORS),
        (core_dib(1, 16, 12, bit, triples(COLOURS[:2], 1)), 0),
        ((two_bits + b"".join(bytes((*c[::-1], 0)) for c in COLOURS), core_dib(2, 16, 12, sample)[1]), 0),
    )


def packed():
    """An 8-bit picture of runs of one entry, which none of the source records reads."""
    header = struct.pack("<IiiHHIIiiII", 40, 16, 12, 1, 8, 1, 76, 0, 0, 2, 0)
    return header + bytes((40, 200, 240, 0, 90, 30, 200, 0)), b"\x08\x00\x08\x01\x00\x00" * 12 + b"\x00\x01\x00\x00"


def sized(width, height):
    info, bits = SOURCE
    return info[:4] + struct.pack("<ii", width, height) + info[12:], bits


def direct_dib(depth, word, masks=()):
    """A picture of 16 by 12 pixels of this many bits, which ``word(x, y)`` gives as they are."""
    header = struct.pack("<IiiHHIIiiII", 40, 16, 12, 1, depth, 3 if masks else 0, 24 * depth, 0, 0, 0, 0)
    header += struct.pack(f"<{len(masks)}I", *masks)
    pixels = (word(x, y).to_bytes(depth // 8, "little") for y in range(11, -1, -1) for x in range(16))
    return header, b"".join(pixels)


def recoloured(d):
    """Colours that a bitmap of two colours takes in a copy."""
    d.add(fixed.SetTextColor(0x2020E0), fixed.SetBkColor(0xE0A020))


def keys():
    """TransparentBlt records whose colour to leave out is none of the picture's, or which looks like one that is."""

    def keyed(source, key, **more):
        return transfer("TransparentBlt", source, transparent=key, **more)

    two = mono_dib(16, 12, bit, ((0, 0, 0), (255, 255, 255)))
    four = indexed_dib(16, 12, 4, sample, COLOURS)
    # Two entries of one colour, and one as far from the first key as another.
    twice = indexed_dib(16, 12, 8, sample, ((20, 110, 230), KEY, KEY, (250, 250, 250)))
    tied = indexed_dib(16, 12, 8, sample, ((90, 0, 0), (110, 0, 0), (0, 90, 0), (0, 0, 200)))
    listed = indexed_dib(16, 12, 8, sample, ((240, 240, 160), KEY, (200, 30, 90), (0, 96, 0)))
    # 0x7F20 is (248, 200, 0) or, with its high bits again as low ones, (255, 206, 0).
    five = direct_dib(16, lambda x, y: (0x7F20, 0xFF20, 0x001F, 0x03E0)[sample(x, y)])
    junk = direct_dib(32, lambda x, y: (0x00F0C828, 0x7FF0C828, 0xFFF0C829, 0x001E5AC8)[sample(x, y)])
    # Two that differ in the lowest of the six bits of green, and in the lowest of blue.
    six = direct_dib(16, lambda x, y: (0xCB26, 0xCB06, 0xCB27, 0x001F)[sample(x, y)], (0xF800, 0x07E0, 0x001F))
    three = direct_dib(24, lambda x, y: (0xF0C828, 0xF0C829, 0xF1C828, 0x1E5AC8)[sample(x, y)])
    return [
        keyed(two, 0x000000, brush=recoloured),
        keyed(two, 0x909090, brush=recoloured),
        keyed(four, 0x605090),
        keyed(twice, TRANSPARENT),
        keyed(tied, 0x000064),
        keyed(five, 0x00C8F8),
        keyed(five, 0x00CEFF),
        keyed(three, TRANSPARENT),
        keyed(junk, TRANSPARENT),
        keyed(listed, 0x01000002),
        keyed(listed, 0x02000000 | TRANSPARENT),
        keyed(three, 0x02000000 | TRANSPARENT),
        keyed(listed, 0x0100000D),
        keyed(six, 0x3264C8),
        transfer("AlphaBlend", two, blend=0x00C00000, brush=recoloured),
    ]


SMALL = mono_dib(8, 6, lambda x, y: (x + y) % 2, ((0, 0, 0), (255, 255, 255)))


def blend_crops(name, source, more):
    """A blend of a part beyond the picture, of negative sizes, and mirrored."""
    whole = (0, 0, 16, 12)
    ways = [
        (UPRIGHT, {"crop": (6, 3, 16, 12)}),
        (UPRIGHT, {"crop": (-3, 2, 12, 9)}),
        (UPRIGHT, {"crop": (5, 2, 12, 9)}),
        (UPRIGHT, {"crop": (2, 4, 12, 9)}),
        (UPRIGHT, {"place": (12, 0, -12, 9), "crop": whole}),
        (UPRIGHT, {"place": (0, 9, 12, -9), "crop": whole}),
        (UPRIGHT, {"crop": (16, 0, -16, 12)}),
        (UPRIGHT, {"crop": (0, 12, 16, -12)}),
        (UPRIGHT, {"place": (12, 0, -12, 9), "crop": (16, 0, -16, 12)}),
        (UPRIGHT, {"src_m11": -1.0, "src_dx": 16.0}),
        (FLIPPED, {"crop": whole}),
        (FLIPPED, {"place": (12, 0, -12, 9), "crop": whole}),
        (FLIPPED, {"src_m11": -1.0, "src_dx": 16.0}),
        (UPRIGHT, {"crop": (16, 0, -16, 12), "src_m11": -1.0, "src_dx": 16.0}),
    ]
    return [(page, transfer(name, source, **way, **more)) for page, way in ways]


def refused_blends(d):
    """Blends beyond the picture and mirrored, transfers with a null brush, masks that are too small, and colour keys.

    Of each blend, parts beyond the right and bottom (stretched), the left, the
    right and the bottom by one pixel, then negative sizes of the destination,
    of the source and of both, then sources and pages that are mirrored.
    """
    content = [cell for kind in BLENDS for cell in blend_crops(*kind)]

    def bare(*names, **more):
        return [(UPRIGHT, transfer(name, SOURCE, **{"rop": MERGECOPY, "brush": null_brush} | more)) for name in names]

    # The brush where the mask is 1, where it is 0, at both, and at neither.
    rops = (0xCCF00021, 0xF0CC0020, 0x55C000CA, 0xC05500CA, 0xF0C000CA, CHOSEN)
    content += [(UPRIGHT, mask_blt(rop, brush=null_brush)) for rop in rops]
    content += [(UPRIGHT, mask_blt(rop, brush=null_brush, src_m11=0.5, src_m22=0.5)) for rop in rops[:2]]
    content += [(UPRIGHT, mask_blt(rop, brush=null_brush)) for rop in (0x55F00021, 0xF0550009, 0xAAF00021)]
    ones = mono_dib(16, 12, lambda x, y: 1, ((0, 0, 0), (255, 255, 255)))
    content += [(UPRIGHT, mask_blt(0xF0CC0020, mask=ones, brush=null_brush))]
    content += bare("BitBlt", "StretchBlt") + bare("MaskBlt", crop=(0, 0, 0, 0))
    content += bare("MaskBlt", crop=(0, 0, 0, 0), rop=0xF0CC0020)
    content += bare("StretchBlt", mode=4) + bare("StretchBlt", rop=SRCCOPY)
    dib = stretch_dib(SOURCE, MERGECOPY)
    content += [(UPRIGHT, lambda d: (null_brush(d), dib(d)))]
    # Masks that hold the destination but not the source, and neither.
    for rop in (COPY, CHOSEN):
        content += [
            (UPRIGHT, mask_blt(rop, mask=SMALL, place=(0, 0, 8, 6), crop=(0, 0, 0, 0), src_m11=2.0, src_m22=2.0)),
            (UPRIGHT, mask_blt(rop, mask=SMALL, crop=(0, 0, 0, 0))),
            (UPRIGHT, mask_blt(rop, mask=SMALL, crop=(0, 0, 0, 0), src_m11=0.5, src_m22=0.5)),
        ]
    content += [(UPRIGHT, plg((0, 0, 12, 0, 0, 9), (*SOURCE, *SMALL)))]
    content += [(UPRIGHT, plg((0, 0, 12, 0, 0, 9), (*SOURCE, *MASK), BEYOND))]
    # The same where no operation reads the source.
    unread = {"mask": SMALL, "crop": (0, 0, 0, 0)}
    content += [
        (UPRIGHT, mask_blt(0xF0550009, **unread, src_m11=0.5, src_m22=0.5)),
        (UPRIGHT, mask_blt(0xF0550009, **unread, place=(0, 0, 8, 6), src_m11=2.0, src_m22=2.0)),
    ]
    content += [(UPRIGHT, draw) for draw in keys()]
    # Two colours and a mask that is not of the source's size, on a turned page.
    two = mono_dib(16, 12, bit, ((0, 0, 0), (255, 255, 255)))
    content += [
        (TILTED, transfer(name, two, (0, 0, 9, 7), brush=recoloured, **more))
        for name, more in (("TransparentBlt", {"transparent": 0x909090}), ("AlphaBlend", {"blend": 0x00C00000}))
    ]
    content += [
        (TILTED, mask_blt(0xF0550009, **unread, place=(0, 0, 9, 7), src_m11=0.5, src_m22=0.5)),
        (TILTED, mask_blt(0xF0550009, **unread, place=(0, 0, 8, 6), src_m11=2.0, src_m22=2.0)),
    ]
    cells(d, content)


def regions(d, first):
    """Regions of a rectangle in each cell and of another that reaches the last place a region can, or beyond it."""

    def region(x, y, far, scale=1):
        near = (x // scale, y // scale, (x + 12) // scale, (y + 4) // scale)
        return region_data([near, far(y // scale)])

    def right(edge, top=2, bottom=6):
        return lambda y: (300, y + top, edge, y + bottom)

    def left(edge):
        return lambda y: (edge, y + 2, -300, y + 6)

    box = {"bounds": (0, 0, 127, 127)}
    green, blue = d.brush(BS_SOLID, 0x309020), d.brush(BS_SOLID, 0x4040FF)

    def doubled(far):
        """On a page of twice the size."""
        return lambda x, y: [
            fixed.SetWorldTransform(2.0, 0.0, 0.0, 2.0, 0.0, 0.0),
            variable.FillRgn(**box, brush=green, region=region(x, y, far, 2)),
        ]

    # Those whose far edge comes out on the left are rows across the sheet, which the others are drawn over.
    ways = {
        9: lambda x, y: [
            fixed.SetWorldTransform(*UPRIGHT, float(x), float(y)),
            variable.FillRgn(**box, brush=green, region=region(0, 0, right(FAR - 1))),
        ],
        10: doubled(right(FAR // 2 - 1, 2, 3)),
        11: doubled(right(FAR // 2, 4, 5)),
    }
    fills = (right(FAR - 1), right(FAR), left(-FAR), left(-FAR - 1), lambda y: (300, y + 2, 310, FAR))
    for index, far in enumerate(fills):
        ways[index] = lambda x, y, far=far: [variable.FillRgn(**box, brush=blue, region=region(x, y, far))]
    ways |= {
        5: lambda x, y: [variable.PaintRgn(**box, region=region(x, y, right(FAR)))],
        6: lambda x, y: [variable.InvertRgn(**box, region=region(x, y, right(FAR)))],
    }
    for index, edge in ((7, FAR - 1), (8, FAR)):
        ways[index] = lambda x, y, edge=edge: [
            variable.ExtSelectClipRgn(5, region(x, y, right(edge))),
            fixed.Rectangle(x, y, x + 13, y + 9),
        ]
    for index, way in ways.items():
        cell = first + index
        d.add(fixed.SaveDC(), *way(14 * (cell % 9) + 1, 12 * (cell // 9) + 1), fixed.RestoreDC(-1))


def refused_sources(d):
    """Pictures whose layout, size or packing some records refuse, a row or more to each, and regions far away."""
    content = [(UPRIGHT, draw) for source, usage in formats() for draw in every_transfer(source, usage)]
    core_mask = core_dib(1, 16, 12, bit, triples(((0, 0, 0), (255, 255, 255)), 1))
    content += [(UPRIGHT, mask_blt(CHOSEN, mask=core_mask)), (UPRIGHT, plg((0, 0, 12, 0, 0, 9), (*SOURCE, *core_mask)))]
    for width, height in ((0, 12), (16, 0)):
        content += [(UPRIGHT, draw) for draw in every_transfer(sized(width, height), crop=(0, 0, 1, 1))]
    # Operations that do not read their picture, which is packed or of an unknown colour usage.
    for source, usage in ((packed(), 0), (SOURCE, 3)):
        pal = {"usage": usage}
        content += [
            (UPRIGHT, transfer("BitBlt", source, rop=PATCOPY, **pal)),
            (UPRIGHT, transfer("StretchBlt", source, rop=DSTINVERT, **pal)),
            (UPRIGHT, transfer("MaskBlt", source, rop=PATINVERT, **pal)),
            (UPRIGHT, mask_blt(0xF0550009, source, **pal)),
            (UPRIGHT, stretch_dib(source, PATCOPY, usage=usage)),
        ]
    # A picture whose header gives it no row, of which the record has more or fewer than it draws.
    ways = ({"lines": 5}, {"lines": 6, "start": 3}, {"lines": 20}, {"lines": 9, "crop": (0, 0, 12, 9)})
    content += [(UPRIGHT, to_device(sized(16, 0), **way)) for way in ways]
    cells(d, content)
    regions(d, len(content))


def refused_turned(d):
    """What the other two sheets hold on a turned page, where pictures of two colours by PlgBlt and MaskBlt follow."""
    content = [(TILTED, draw) for source, usage in formats() for draw in every_transfer(source, usage)]
    two = mono_dib(16, 12, bit, (KEY, (60, 20, 130)))
    corners, slanted = (0, 0, 12, 0, 0, 9), (0, 0, 11, 1, 2, 9)
    for mode in (1, 2):
        content += [
            (TILTED, plg(corners, two, mode=mode)),
            (TILTED, plg(corners, (*two, *MASK), mode=mode)),
            (UPRIGHT, plg(slanted, two, mode=mode)),
            (TILTED, mask_blt(COPY, two, MASK, crop=(0, 0, 0, 0), mode=mode)),
        ]
    for name, source, more in BLENDS:
        ways = (
            {"place": (0, 9, 12, -9)},
            {"crop": (16, 0, -16, 12)},
            {"crop": (0, 12, 16, -12)},
            {"src_m11": -1.0, "src_dx": 16.0},
        )
        content += [(TILTED, transfer(name, source, **way, **more)) for way in ways]
    small = {"mask": SMALL, "crop": (0, 0, 0, 0)}
    content += [
        (TILTED, mask_blt(COPY, crop=(8, 5, 0, 0))),
        (TILTED, plg(corners, (*SOURCE, *MASK), BEYOND)),
        (TILTED, mask_blt(COPY, **small, src_m11=0.5, src_m22=0.5)),
        (TILTED, mask_blt(COPY, **small, place=(0, 0, 8, 6), src_m11=2.0, src_m22=2.0)),
        (TILTED, mask_blt(CHOSEN, **small)),
        (TILTED, mask_blt(0xF0550009, packed())),
        (TILTED, stretch_dib(packed(), PATCOPY)),
        (TILTED, transfer("BitBlt", SOURCE, rop=PATCOPY, usage=3)),
        (TILTED, transfer("StretchBlt", SOURCE, rop=MERGECOPY, brush=null_brush)),
    ]
    empty = every_transfer(sized(0, 12), crop=(0, 0, 1, 1))
    content += [(TILTED, draw) for draw in (empty[1], empty[2], empty[6])]
    cells(d, content, (16, 14))


def far_frames(d):
    """FrameRgn of regions that reach nearer and nearer to the last place a region can: a row for each kind of frame.

    Each has a box in its place on the sheet, and another beyond the sheet that ends so far before that last place.
    Windows draws none of them, as a stroke must end within half that distance.
    """
    transfer_background(d)
    box = {"bounds": (0, 0, 127, 127), "brush": d.brush(BS_SOLID, 0x4040FF)}

    def near(width):
        """Distances around ten times the width, as a mitred join reaches, below that and far above it."""
        first = max(10 * width - 10, 1)
        less = sorted({n for n in (1, 2, width, width + 1, 2 * width, 2 * width + 1, 4 * width) if n < first})
        window = range(first, first + 27 - len(less))
        return [*less, *window, first + 40, 256, 1 << 13, 1 << 20, 1 << 25]

    ends = {
        "right": lambda x, y, far: (300, y, FAR - far, y + 3),
        "bottom": lambda x, y, far: (300, y, 310, FAR - far),
        "left": lambda x, y, far: (far - FAR, y, -300, y + 3),
        "top": lambda x, y, far: (300, far - FAR, 310, -300),
    }
    rows = [("right", (1, 1)), ("right", (2, 2)), ("right", (3, 3)), ("right", (8, 8))]
    rows += [("bottom", (1, 1)), ("bottom", (2, 2)), ("left", (1, 1)), ("top", (1, 1)), ("right", (1, 4))]
    rows += [("right", (4, 1)), ("moved", (1, 1)), ("moved", (2, 2))]
    for row, (end, (width, height)) in enumerate(rows):
        for index, far in enumerate(near(max(width, height))):
            x, y = 4 * index, 10 * row + 1
            page = []
            if end == "moved":
                page, y = [fixed.SetWorldTransform(*UPRIGHT, 0.0, float(y))], 0
            away = ends.get(end, ends["right"])(x, y, far)
            rectangles = sorted([(x, y, x + 3, y + 3), away], key=lambda r: (r[1], r[0]))
            d.add(fixed.SaveDC(), *page)
            d.add(variable.FrameRgn(**box, width=width, height=height, region=region_data(rectangles)))
            d.add(fixed.RestoreDC(-1))


SHEETS = {
    "emf-far-frames": far_frames,
    "emf-transfer-refused-blends": refused_blends,
    "emf-transfer-refused-sources": refused_sources,
    "emf-turned-refused": refused_turned,
}


def cases():
    for name, draw in SHEETS.items():
        drawing = Drawing(128)
        draw(drawing)
        yield name, drawing.metafile()
