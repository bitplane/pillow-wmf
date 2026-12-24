"""Shapes whose box gives its right edge before its left one, its bottom before its top, or both.

Each page is mirrored in another way. The boxes are a few pixels wide, where a
figure that is drawn mirrored in its box shows.
"""

from pillow_wmf.constants import PS_NULL, PS_SOLID
from pillow_wmf.emf import fixed

ACROSS, DOWN = 1, 2
SHAPES = "ellipse", "round_rect", "chord", "pie", "arc", "rectangle"
# The width, height and swapped edges of each column's box, drawn with a null pen and with a hairline.
BOXES = (2, 7, ACROSS), (5, 6, ACROSS), (3, 7, DOWN), (4, 7, ACROSS | DOWN)
# A page is 64 pixels wide and high; its window is 128 units for these.
EXTENT = 142, 154


def shapes():
    """The pen, shape and arguments of each figure of a page."""
    for column in range(2 * len(BOXES)):
        width, height, swapped = BOXES[column // 2]
        for row, shape in enumerate(SHAPES):
            left, top = 1 + 7 * column, 1 + 8 * row + row // 2
            right, bottom = left + width, top + height
            arguments = (4, 5) if shape == "round_rect" else ()
            if shape in ("chord", "pie", "arc"):
                arguments = (right + 3, top + 1, left - 4, top + row)
            if swapped & ACROSS:
                left, right = right, left
            if swapped & DOWN:
                top, bottom = bottom, top
            yield PS_NULL if column % 2 == 0 else PS_SOLID, shape, (left, top, right, bottom, *arguments)


def pages():
    """The directions, layout and viewport origin of each page."""
    for page, (across, down) in enumerate(((1, 1), (-1, 1), (1, -1), (1, 1))):
        left, top = page % 2 * 64, page // 2 * 64
        layout = int(page == 3)
        # A page that its layout mirrors has its origin measured from the right edge.
        yield across, down, layout, (0 if layout else left + 63 * (across < 0), top + 63 * (down < 0))


def wmf_cases(recorder):
    """GM_COMPATIBLE figures, as WMFs have them."""
    recorder.set_map_mode(8)
    recorder.set_window_extent(128, 128)
    recorder.select_object(recorder.create_brush(0, 0x00CC8844, 0))
    pens = {style: recorder.create_pen(style, 0, 0x00402010) for style in (PS_NULL, PS_SOLID)}
    for across, down, layout, origin in pages():
        recorder.set_layout(layout)
        recorder.set_viewport_extent(EXTENT[0] * across, EXTENT[1] * down)
        recorder.set_viewport_origin(*origin)
        for style, shape, arguments in shapes():
            recorder.select_object(pens[style])
            getattr(recorder, shape)(*arguments)
    yield "swapped-boxes", recorder


def swapped_boxes(d):
    """GM_ADVANCED figures, as EMFs have them: every other row's in a path, and one page mirrored by a world transform."""
    calls = fixed.Ellipse, fixed.RoundRect, fixed.Chord, fixed.Pie, fixed.Arc, fixed.Rectangle
    d.add(fixed.SetMapMode(8), fixed.SetWindowExtEx(128, 128))
    d.brush(0, 0xCC8844)
    for across, down, layout, (x, y) in pages():
        if layout:
            # The reference device, whose right edge the layout measures from, is 1024 pixels wide.
            d.add(fixed.SetLayout(layout))
            x = 1024 - 128
        d.add(fixed.SetViewportExtEx(EXTENT[0] * across, EXTENT[1]), fixed.SetViewportOrgEx(x, y))
        d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, float(down), 0.0, 0.0))
        for style, shape, arguments in shapes():
            d.pen(style, 0, 0x402010)
            figure = calls[SHAPES.index(shape)](*arguments)
            if SHAPES.index(shape) % 2:
                d.add(figure)
            else:
                d.add(fixed.BeginPath(), figure, fixed.EndPath(), fixed.StrokeAndFillPath(0, 0, 0, 0))
