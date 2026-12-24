"""Round shapes and rectangles whose box has edges past 2^27 pixels, which 28.4 coordinates of 32 bits don't hold.

An edge 2^28 pixels further out is drawn where it would be without them. It can also come out on the other side of the
edge across from it, or half the range away.
"""

from pillow_wmf.constants import BS_SOLID, PS_INSIDEFRAME, PS_NULL, PS_SOLID
from pillow_wmf.emf import fixed

WRAP = 1 << 28
CELL = 16, 14
FILL, OUTLINE = 0x40C0FF, 0x803000
# The pen, shape and arc direction of each row.
ROWS = (
    ((PS_SOLID, 0), "Ellipse", 1),
    ((PS_NULL, 0), "Ellipse", 1),
    ((PS_SOLID, 0), "Ellipse", 2),
    ((PS_INSIDEFRAME, 3), "Ellipse", 1),
    ((PS_SOLID, 0), "RoundRect", 1),
    ((PS_SOLID, 0), "Pie", 1),
    ((PS_SOLID, 0), "Chord", 1),
    ((PS_SOLID, 3), "Arc", 1),
    ((PS_SOLID, 0), "Rectangle", 1),
)
BOXES = (
    (3, 2, WRAP + 14, 12),
    (3, 2, 14, WRAP + 12),
    (3 - WRAP, 2 - WRAP, 14, 12),
    (13, 2, WRAP + 4, 12),
    (3, 11, 14, WRAP + 3),
    (3, 2, WRAP // 2 + 14, 12),
    (3 - WRAP // 2, 2, 14, 12),
    (3, 2, WRAP // 2 - 40, 12),
)
# For a WMF, whose coordinates have 16 bits: the first edge in pixels, and the size as a product of two numbers, which
# can't reach much further than 2^27.
NEAR, FURTHER, BEFORE, WITHIN = (3, 10, 1), (10, 8194, 16382), (6, -8194, 16382), (6, 8191, 16385)
WMF_BOXES = (
    (FURTHER, NEAR),
    (NEAR, FURTHER),
    (FURTHER, FURTHER),
    (BEFORE, NEAR),
    (NEAR, BEFORE),
    (BEFORE, FURTHER),
    (WITHIN, NEAR),
    (NEAR, WITHIN),
)


def far_boxes(d):
    """GM_ADVANCED figures, as EMFs have them."""
    d.brush(BS_SOLID, FILL)
    for row, (pen, shape, direction) in enumerate(ROWS):
        d.pen(*pen, OUTLINE)
        d.add(fixed.SetArcDirection(direction))
        extra = {"RoundRect": (6, 5), "Pie": (20, 0, 0, 30)}
        extra["Chord"] = extra["Arc"] = extra["Pie"]
        for column, box in enumerate(BOXES):
            d.add(fixed.SaveDC(), fixed.SetViewportOrgEx(CELL[0] * column, CELL[1] * row))
            d.add(fixed.IntersectClipRect(1, 1, *CELL), getattr(fixed, shape)(*box, *extra.get(shape, ())))
            d.add(fixed.RestoreDC(-1))


def far_rectangles(d):
    """GM_ADVANCED rectangles with each kind of pen, and under a world transform that scales or turns them."""
    d.brush(BS_SOLID, FILL)
    plain, doubled, turned = (1, 0, 0, 1), (2, 0, 0, 2), (0, 1, 1, 0)
    pens = (PS_SOLID, 0), (PS_NULL, 0), (PS_SOLID, 3), (PS_INSIDEFRAME, 3)
    rows = [(plain, pen) for pen in pens[1:]] + [(doubled, pen) for pen in pens] + [(turned, pen) for pen in pens[::2]]
    for row, (world, pen) in enumerate(rows):
        d.pen(*pen, OUTLINE)
        size = world[0] or 1
        for column, box in enumerate(BOXES):
            d.add(fixed.SaveDC(), fixed.SetViewportOrgEx(CELL[0] * column, CELL[1] * row))
            d.add(fixed.IntersectClipRect(1, 1, *CELL), fixed.SetWorldTransform(*map(float, world), 0.0, 0.0))
            d.add(fixed.Rectangle(*(edge // size for edge in box)), fixed.RestoreDC(-1))


def wmf_cases(recorder):
    """GM_COMPATIBLE figures, as WMFs have them."""
    recorder.set_map_mode(8)
    recorder.set_window_extent(128, 128)
    recorder.set_viewport_extent(128, 128)
    recorder.select_object(recorder.create_brush(BS_SOLID, FILL, 0))
    pens = {style: recorder.create_pen(style, 0, OUTLINE) for style in (PS_NULL, PS_SOLID)}
    rows = (PS_SOLID, "ellipse"), (PS_NULL, "ellipse"), (PS_SOLID, "round_rect"), (PS_NULL, "round_rect")
    rows += tuple((PS_SOLID, shape) for shape in ("pie", "chord", "arc", "rectangle"))
    for row, (style, shape) in enumerate(rows):
        recorder.select_object(pens[style])
        for column, ((x, width, across), (y, height, down)) in enumerate(WMF_BOXES):
            left, top = CELL[0] * column, 16 * row
            recorder.save_dc()
            recorder.set_window_extent(1, 1)
            recorder.set_viewport_extent(1, 1)
            recorder.intersect_clip_rect(left + 1, top + 1, left + 16, top + 16)
            recorder.set_viewport_extent(across, down)
            recorder.set_viewport_origin(left + x, top + y)
            extra = {"round_rect": (abs(width) // 2, abs(height) // 2), "rectangle": (), "ellipse": ()}
            getattr(recorder, shape)(0, 0, width, height, *extra.get(shape, (width, 0, 0, height)))
            recorder.restore_dc(-1)
    yield "far-boxes", recorder
