"""Lines and polygon edges whose transformed coordinates are exact half sixteenths.

A coordinate times a scale of 1/32 or 1/64 steps can fall halfway between two
28.4 values. Each cell puts such a tie where its rounding decides a pixel: a
cosmetic line at k + 8.5/16 is drawn on row k or k + 1, and a fill edge at
k + 0.5/16 takes pixel k in or leaves it out. The cells differ in the sign of
the product, the parity of the sixteenths below it, and whether the tie is in
the product or in the translation; others are exact halves and quarters.

``world`` cells each have a world transform of their own under a 1:1 frame
fit. ``fit`` cells have no world transform: the frame fit itself scales by
23/32 and 85/64, through a ratio that binary32 cannot hold. Both are drawn by
PlayEnhMetaFile and by GDI+ after GetDC.
"""

from math import floor

from emfplus_fixtures import picture

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emfplus import Writer
from pillow_wmf.mapping import REFERENCE_DEVICE, ReferenceDevice
from pillow_wmf.numeric import float32

NULL_PEN = 0x80000008
BLACK = 0x000000
SCALES = (85 / 64, 23 / 32, 45 / 32, 17 / 32)
# A device whose millimetres per pixel are exact, as in the picture they come from.
FIT_DEVICE = ReferenceDevice((1280, 1024), (230, 340))


def sixteenths(value, scale):
    return float32(value * scale) * 16


def tie(scale, sign, parity):
    """A logical coordinate whose product is a tie above sixteenths of the parity, nearest zero."""
    for magnitude in range(1, 200):
        value = sign * magnitude
        product = sixteenths(value, scale)
        if product % 1 == 0.5 and floor(product) % 2 == parity:
            return value
    raise ValueError("No tie")


def exact(scale, sign):
    """A logical coordinate whose product is whole sixteenths."""
    for magnitude in range(1, 200):
        if sixteenths(sign * magnitude, scale) % 1 == 0:
            return sign * magnitude
    raise ValueError("No exact product")


def placed(scale, value, target, residue=8):
    """The translation that puts the sixteenths below ``value`` at ``residue`` past pixel ``target``."""
    return (16 * target + residue - floor(sixteenths(value, scale))) / 16


# Product classes: (sign of the product, parity of the sixteenths below it).
PRODUCTS = ((1, 0), (1, 1), (-1, 1), (-1, 0))
# Exact positions: sixteenths below the pixel, with no tie.
EXACT = (8, 4, 12)


def world_records(scale):
    """A column of cells for one scale, 30 pixels wide, from ``left``."""

    def transform(dx, dy):
        return fixed.SetWorldTransform(scale, 0.0, 0.0, scale, dx, dy)

    def length(pixels):
        return exact(scale, 1) * max(1, round(pixels / (exact(scale, 1) * scale)))

    def column(left):
        records = []
        run = length(10)

        def horizontal(value, dy):
            # Left to right at ``left``, right to left at ``left`` + 14.
            for start in (left, left + 14):
                records.append(transform(start, dy))
                ends = (0, run) if start == left else (run, 0)
                records.extend((fixed.MoveToEx(ends[0], value), fixed.LineTo(ends[1], value)))

        def vertical(value, x, residue=8):
            dx = placed(scale, value, x, residue)
            for top, ends in ((36, (0, run)), (50, (run, 0))):
                records.append(transform(dx, top))
                records.extend((fixed.MoveToEx(value, ends[0]), fixed.LineTo(value, ends[1])))

        def square(value, edge, x, y):
            """A square of about four pixels from (x, y) whose ``edge`` is at ``value``, a tie.

            The opposite edge is a tie too, but one whose rounding keeps the same pixels.
            """
            step = exact(scale, 1)
            side = length(4)
            if sixteenths(side, scale) % 16 in (0, 15, 1):
                side += step
            near = edge in ("top", "left")
            low, high = (value, value + side) if near else (value - side, value)
            place = placed(scale, value, (y if edge in ("top", "bottom") else x) + (0 if near else 4), 0)
            if edge in ("top", "bottom"):
                records.append(transform(x, place))
                points = ((0, low), (side, low), (side, high), (0, high))
            else:
                records.append(transform(place, y))
                points = ((low, 0), (high, 0), (high, side), (low, side))
            records.append(variable.Polygon((0, 0, 0, 0), points))

        # Horizontal lines: the four product ties, then exact halves and quarters.
        for row, (sign, parity) in enumerate(PRODUCTS):
            value = tie(scale, sign, parity)
            horizontal(value, placed(scale, value, 4 + 4 * row))
        for row, residue in enumerate(EXACT, 4):
            value = exact(scale, 1)
            horizontal(value, placed(scale, value, 4 + 4 * row, residue))
        # Vertical lines, down at the top and up below.
        for index, (sign, parity) in enumerate(PRODUCTS):
            vertical(tie(scale, sign, parity), left + 1 + 4 * index)
        for index, residue in enumerate(EXACT, 4):
            vertical(exact(scale, 1), left + 1 + 4 * index, residue)
        # Squares with one edge at a tie: a column for each product, a row for each edge.
        records.append(fixed.SelectObject(NULL_PEN))
        for row, edge in enumerate(("top", "bottom", "left", "right")):
            for index, (sign, parity) in enumerate(PRODUCTS):
                square(tie(scale, sign, parity), edge, left + 7 * index, 64 + 7 * row)
        records.append(fixed.SelectObject(1))
        # Ties in the translation, below whole sixteenths of product, positive and negative.
        for row, (sign, parity) in enumerate(PRODUCTS):
            top = 94 + 4 * row
            # A tie of d + 1/2 sixteenths, below whole product p: the line is at p + d or p + d + 1.
            for value in range(-sign, -sign * 1000, -sign):
                product = sixteenths(value, scale)
                d = 16 * top + 8 - product
                if product % 1 == 0 and d % 2 == parity and (d > 0) == (sign > 0) and d:
                    break
            else:
                raise ValueError("No translation tie")
            horizontal(value, (d + 0.5) / 16)
        return records

    return column


def world():
    records = [fixed.CreatePen(1, 0, 0, 0, BLACK), fixed.SelectObject(1)]
    records += [fixed.CreateBrushIndirect(2, 0, BLACK, 0), fixed.SelectObject(2)]
    for index, scale in enumerate(SCALES):
        records += world_records(scale)(2 + 32 * index)
    records.append(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    return records


def fit():
    """At 23/32 across and 85/64 down: every tie has even sixteenths below it."""
    records = [fixed.CreatePen(1, 0, 0, 0, BLACK), fixed.SelectObject(1)]
    records += [fixed.CreateBrushIndirect(2, 0, BLACK, 0), fixed.SelectObject(2)]
    # Rows 34.53125 and 119.53125, one way and back, with a cosmetic pen and one of width 1.
    for y in (26, 90):
        records += (fixed.MoveToEx(4, y), fixed.LineTo(40, y), fixed.MoveToEx(84, y), fixed.LineTo(48, y))
    records += (fixed.CreatePen(3, 0, 1, 0, BLACK), fixed.SelectObject(3))
    for y in (26, 90):
        records += (fixed.MoveToEx(100, y), fixed.LineTo(136, y), fixed.MoveToEx(176, y), fixed.LineTo(144, y))
    records += (fixed.SelectObject(1), fixed.DeleteObject(3))
    # Columns 16.53125, 39.53125, 62.53125, 85.53125 and 108.53125, down and up.
    for x in (23, 55, 87, 119, 151):
        records += (fixed.MoveToEx(x, 4), fixed.LineTo(x, 20), fixed.MoveToEx(x, 44), fixed.LineTo(x, 28))
    # Edges at 5.03125, 28.03125, 74.03125 and 97.03125 across, 77.03125 down.
    records.append(fixed.SelectObject(NULL_PEN))
    records.append(variable.Polygon((0, 0, 0, 0), ((7, 58), (39, 58), (39, 72), (7, 72))))
    records.append(variable.Polygon((0, 0, 0, 0), ((103, 48), (135, 48), (135, 58), (103, 58))))
    return records


def unit_frame(device=REFERENCE_DEVICE):
    """The frame of 128 pixels of ``device``, which PlayEnhMetaFile draws at 1:1."""
    (pixels_x, pixels_y), (mm_x, mm_y) = device.pixels, device.millimetres
    return 0, 0, round(128 * mm_x * 100 / pixels_x), round(128 * mm_y * 100 / pixels_y)


def get_dc(records, frame=None):
    """The records after GetDC, in a picture GDI+ draws at 1:1 unless ``frame`` is given."""
    writer = Writer()
    writer.get_dc(*records)
    if frame is None:
        return picture(writer)
    return writer.metafile(bounds=(0, 0, 127, 127), frame=frame, device=FIT_DEVICE)


def cases():
    yield "emf-half-pixel-world", Metafile.build(world(), frame=unit_frame())
    # 128 / 3200 of 23000 / 1280 and of 34000 / 1024 across and down.
    yield "emf-half-pixel-fit", Metafile.build(fit(), frame=(0, 0, 3200, 3200), device=FIT_DEVICE)
    yield "emfplus-get-dc-half-pixel-world", get_dc(world())
    # GDI+ plays the GDI records into 127 pixels.
    yield "emfplus-get-dc-half-pixel-fit", get_dc(fit(), (0, 0, 3175, 3175))
