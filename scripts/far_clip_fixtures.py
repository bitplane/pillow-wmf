"""Clips with corners 2^27 pixels and more from the origin, where 28.4 coordinates of 32 bits start again.

A corner 2^28 pixels too far comes out where it would be without them. That far, single precision only keeps every
sixteenth pixel, so what shows of the shapes is coarse.
"""

from math import hypot

from pillow_wmf.constants import BS_SOLID, RGN_AND, RGN_COPY, RGN_DIFF, RGN_XOR
from pillow_wmf.emf import fixed, variable

HALF, WRAP = 1 << 27, 1 << 28
STOCK_NULL_PEN = 0x80000008
CELL = 21
# The whole reference device, so that the files within play without the slightest change of size.
WHOLE = {"size": (1024, 768), "frame": (0, 0, 27100, 20300)}
WORLDS = (
    (0.8, 0.6, -0.6, 0.8),
    (0.0, 1.0, -1.0, 0.0),
    (1.0, 0.25, 0.5, 1.0),
    (-0.6, 0.8, 0.8, 0.6),
    (0.0, -2.0, 0.5, 0.0),
    (-1.0, 0.0, 0.0, 2.0),
)
# Around the middle of a cell, where they are too far to the side and where they aren't.
FAR_SHAPES = (-24, -9, 8, -2), (-8, -2, 40, 4), (-24, 6, -8, 10)
SHAPES = (-9, -9, 7, 3), (-5, 1, 3, 9), (4, 6, 10, 10)


def _back(world, x, y):
    """The logical point of a device point."""
    m11, m12, m21, m22 = world
    scale = m11 * m22 - m12 * m21
    return (x * m22 - y * m21) / scale, (y * m11 - x * m12) / scale


def _rectangle(world, left, top, right, bottom):
    """The logical rectangle about the middle of a device rectangle, with sides about as long."""
    m11, m12, m21, m22 = world
    x, y = _back(world, (left + right) / 2, (top + bottom) / 2)
    sides = (right - left, bottom - top) if m11 else (bottom - top, right - left)
    width, height = sides[0] / hypot(m11, m12) / 2, sides[1] / hypot(m21, m22) / 2
    return tuple(round(value) for value in (x - width, y - height, x + width, y + height))


def far_clips(embedded_emf, region_data):
    """The feature: files that play within the sheet each make a clip, with one transform a row."""

    def draw(d):
        for index in range(36):
            row, column = divmod(index, 6)
            d.add(*_cell(WORLDS[row], row, column, embedded_emf, region_data))

    return draw


def _cell(world, row, column, embedded_emf, region_data):
    def region(mode, *rectangles):
        data = region_data([_rectangle(world, *rectangle) for rectangle in rectangles])
        return variable.ExtSelectClipRgn(mode, data)

    def across(x):
        return [(x + left, top, x + right, bottom) for left, top, right, bottom in FAR_SHAPES]

    def down(y):
        return [(left, y + top, right, y + bottom) for top, left, bottom, right in FAR_SHAPES]

    x, y = center = 12 + CELL * column, 12 + CELL * row
    # Where a translation brings places that are a little less than 2^28 pixels away.
    if column == 0:
        far = 24 if row % 2 else 48  # Too large to convert, for some of the corners, or not quite.
        clip = [region(RGN_COPY, *across(far - WRAP))]
        x -= far
    elif column == 1:
        clip = [region(RGN_COPY, *down(WRAP - 48))]
        y += 48
    elif column == 2:  # From one side of 2^27 to the other: what shows is the rest of the way round.
        clip = [region(RGN_COPY, (HALF - 64, -9, HALF + 64, 0), (HALF - 96, 4, HALF + 64, 8))]
    elif column == 3 and row % 2:  # A translation that is this large itself.
        near = [(x + left, y + top, x + right, y + bottom) for left, top, right, bottom in SHAPES]
        clip = [region(RGN_COPY, *near), region(RGN_DIFF, (x - 3, y - 6, x + 3, y))]
        x, y = 0, 2.0**31
    elif column == 3:
        clip = [region(RGN_COPY, *across(HALF)), region(RGN_DIFF, (HALF, -4, HALF + 32, 2))]
        x += HALF
    elif column == 4 and row % 2:  # Enlarged, as this call takes no logical coordinates of 2^27.
        world = tuple(4 * value for value in world)
        clip = [fixed.IntersectClipRect(*_rectangle(world, 32 - WRAP, -57, 64 - WRAP, -40))]
        clip.append(
            region(RGN_XOR, *((40 + left, top, 40 + right, bottom) for left, top, right, bottom in down(WRAP - 48)))
        )
        x, y = x - 40, y + 48
    elif column == 4:  # The pixels of a translation of 2^28 or more count as sixteenths.
        clip = [fixed.IntersectClipRect(*_rectangle(world, -HALF // 8 - 9, -8, -HALF // 8 + 8, 9))]
        clip.append(fixed.ExcludeClipRect(*_rectangle(world, -HALF // 8 - 6, -3, -HALF // 8 + 3, 4)))
        x = WRAP + 16.0 * x
    else:
        clip = [
            region(RGN_COPY, *across(HALF // 2 - WRAP + 16)),
            region(RGN_AND, (HALF // 2 - 7, -7, HALF // 2 + 9, 9)),
        ]
        clip.append(fixed.OffsetClipRgn(*map(round, _back(world, -HALF // 2, 0))))
    here = _back(world, center[0] - x, center[1] - y)
    return [
        fixed.SaveDC(),
        fixed.IntersectClipRect(center[0] - 10, center[1] - 10, center[0] + 11, center[1] + 11),
        fixed.SetWorldTransform(*world, float(x), float(y)),
        embedded_emf(
            [
                *clip,
                fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, *here),
                fixed.CreateBrushIndirect(1, BS_SOLID, (0x2060C0, 0xA06020)[(row + column) % 2], 0),
                fixed.SelectObject(1),
                fixed.SelectObject(STOCK_NULL_PEN),
                fixed.Rectangle(-900, -900, 900, 900),
            ],
            **WHOLE,
        ),
        fixed.RestoreDC(-1),
    ]
