"""Cross-state holdouts for failed objects, saved selection and RTL frames."""

from itertools import product

from verbatim_recorder import EagerRecorder as Recorder
from verbatim_recorder import VerbatimRecorder

from pillow_wmf.bitmap import encode_dib
from pillow_wmf.bitmap16 import encode_bitmap16
from pillow_wmf.wmf.fixed import RestoreDC
from pillow_wmf.wmf.objects import Font, Palette, Region, Scan


def cases():
    for operation, failure in product(("fill_region", "frame_region"), ("short-pattern", "core-dib")):
        r = VerbatimRecorder()
        r.select_object(r.create_brush(0, 0x0000FF, 0))
        region = r.create_region(Region((8, 8, 112, 112), (Scan(8, 112, (8, 112)),)))
        if failure == "short-pattern":
            brush = r.create_pattern_brush(encode_bitmap16(1, 1, (1,), pattern=True))
        else:
            brush = r.create_dib_pattern_brush(
                5, 0, encode_dib(1, 1, (0,), depth=1, colors=((0, 0, 0), (255, 255, 255)), header_size=12)
            )
        getattr(r, operation)(region, brush, *((5, 7) if operation == "frame_region" else ()))
        r.paint_region(region)
        # The failed explicit operation must be visible outside this later mark.
        # XOR makes an earlier accidental fill survive the control operation.
        r.set_rop2(7)
        getattr(r, operation)(region, brush, *((5, 7) if operation == "frame_region" else ()))
        yield f"state-review-null-{operation}-{failure}", r

    for flags, extent, dimensions in product((0, 1, 9), (48, -48), ((5, 1), (5, 9))):
        r = Recorder()
        r.select_object(r.create_brush(0, 0x315719, 0))
        region = r.create_region(
            Region((8, 8, 100, 104), (Scan(8, 40, (8, 100)), Scan(40, 72, (8, 36, 68, 100)), Scan(72, 104, (8, 100))))
        )
        brush = r.create_brush(0, 0x0000FF, 0)
        r.set_layout(flags)
        r.set_window_extent(64, 64)
        r.set_viewport_extent(extent, 72)
        r.set_window_origin(3, 2)
        r.set_viewport_origin(100 if extent < 0 else 5, 1)
        r.frame_region(region, brush, *dimensions)
        yield f"state-review-frame-layout{flags}-scale{extent}-{dimensions[0]}x{dimensions[1]}", r

    for kind, saved in product(("brush", "pen", "palette"), (False, True)):
        r = Recorder()
        if kind == "palette":
            original = r.create_palette(Palette(entries=((255, 0, 0, 0),)))
            replacement = r.create_palette(Palette(entries=((0, 255, 0, 0),)))
            select = r.select_palette
            r.select_object(r.create_brush(0, 0x01000000, 0))
        else:
            if kind == "brush":
                original, replacement = (r.create_brush(0, color, 0) for color in (0x0000FF, 0x00FF00))
            else:
                original, replacement = (r.create_pen(0, 3, color) for color in (0x0000FF, 0x00FF00))
            select = r.select_object
        select(original)
        r.save_dc()
        if saved:
            select(replacement)
        r.delete_object(original)
        r.rectangle(8, 8, 40, 40)
        select(replacement)
        r.rectangle(48, 8, 80, 40)
        r.restore_dc(-1)
        r.rectangle(8, 56, 40, 88)
        # Reuse the released WMF slot without changing the retained selection.
        r.create_brush(0, 0xFF0000, 0)
        r.rectangle(48, 56, 80, 88)
        yield f"state-review-delete-{kind}-saved{int(saved)}", r

    # Modes there are not, each after one that there is, and what they leave of it.
    r = Recorder()
    r.set_window_extent(128, 128)
    unknown = (
        *(("set_map_mode", mode) for mode in (0, 9, 99, 0x101, 0x108, 0xFFFF)),
        *(("set_layout", layout) for layout in (0, 1, 2, 3, 4, 5, 8, 9, 0x10, 0x11, 0x8001, 0xFFFF)),
        *(("set_rop2", mode) for mode in (0, 17, 0x107, 0xFFFF)),
        *(("set_polygon_fill_mode", mode) for mode in (0, 3, 0x102, 0xFFFF)),
        *(("set_background_mode", mode) for mode in (0, 3, 0x101, 0xFFFF)),
    )
    for index, (name, value) in enumerate(unknown):
        r.save_dc()
        r.set_viewport_origin(16 * (index % 4), 12 * (index // 4))
        r.set_viewport_extent(128, 128)
        brush = r.create_brush(2 if name == "set_background_mode" else 0, 0x2060FF + 0x1800 * (index % 7), 5)
        r.select_object(brush)
        r.set_background_color(0xFFFF00)
        r.set_rop2(7 if name == "set_rop2" else 13)
        r.set_polygon_fill_mode(2)
        r.set_background_mode(1)
        getattr(r, name)(value)
        if name == "set_map_mode":
            r.set_window_extent(64, 64)
        r.polygon(((1, 1), (9, 1), (9, 8), (4, 8), (4, 3), (12, 3), (12, 10), (1, 10)))
        r.restore_dc(-1)
        r.delete_object(brush)
    # Saved states there are not, around the one there is.
    r.set_viewport_origin(4, 100)
    r.save_dc()
    r.set_viewport_origin(24, 100)
    for index, level in enumerate((0, 2, -2, 5, -5, 1, 1, -1)):
        if index == 5:
            r.restore_dc(level)
        else:  # The recorder has no such state to go back to.
            r.records.append(RestoreDC(level))
        r.rectangle(2 * index, 3 * index, 2 * index + 8, 3 * index + 3)
    yield "state-review-unknown-modes", r

    # A layout after another one, and calls that fail under one. Each cell draws at every place that may be left of it:
    # turned over or not, its origin too or not, or from the picture's other edge. The brush says which one it is.
    r = Recorder()
    brushes = [
        r.create_brush(0, color, 0)
        for color in (0x0000FF, 0x00C000, 0xFF4000, 0x00C0FF, 0xFF00FF, 0xC0C000, 0x808080, 0x004080)
    ]
    turns = [
        (("set_layout", first), ("set_layout", second))
        for first, second in product((0, 1, 2, 3, 4, 8, 9), repeat=2)
        if first != second
    ]
    turns += [(("set_layout", layout), ("set_map_mode", mode)) for layout in (1, 2, 3, 8, 9) for mode in (99, 1)]
    turns += [(("set_layout", layout), ("set_window_extent", -16, 16)) for layout in (1, 2)]
    for index, calls in enumerate(turns):
        x, y = 16 * (index % 8) + 1, 16 * (index // 8) + 1
        r.save_dc()
        r.intersect_clip_rect(x, y, x + 14, y + 15)
        r.set_map_mode(8)
        r.set_window_extent(16, 16)
        r.set_viewport_extent(16, 16)
        r.set_viewport_origin(x, y)
        for name, *arguments in calls:
            getattr(r, name)(*arguments)
        rightward, leftward = (0, 2 * x, 2 * x - 127, -127), (0, -2 * x, 127 - 2 * x, 127)
        places = [(left, 1) for left in rightward] + [(left, -1) for left in leftward]
        for brush, (left, step) in zip(brushes, places, strict=True):
            r.select_object(brush)
            r.polygon(((left, 0), (left + 11 * step, 2), (left + 3 * step, 6)))
            r.chord(min(left, left + 12 * step), 7, max(left, left + 12 * step), 14, left + 12, 10, left, 7)
        r.restore_dc(-1)
    yield "state-review-layout-turns", r

    # Lines from where text that isn't seen left the position, once the page has changed: in the corner, or where
    # sixteenths of a pixel taken for whole ones put them.
    r = Recorder()
    colors = 0x000080, 0x800000, 0x008000, 0x800080
    pens = [r.create_pen(0, 1, color) for color in colors]
    face = b"Pillow WMF Test".ljust(32, b"\0")
    r.select_object(r.create_font(Font(height=-12, width=0, weight=400, quality=3, face_name=face)))
    r.set_text_alignment(1)
    r.set_background_mode(1)
    r.set_map_mode(8)
    r.set_window_extent(128, 128)
    r.set_viewport_extent(128, 128)
    spaces = "ext_text_out", 0, 0, b"  "
    small = ("set_window_extent", 100, 100), ("set_viewport_extent", 150, 125)
    outside = "rectangle", -9, -9, -5, -5
    for index, (before, (x, y), changes, end) in enumerate(
        (
            ((), (1, 2), (("set_window_origin", 4, -6),), (30, 4)),
            ((), (3, 1), (("set_viewport_origin", -5, 4),), (62, 4)),
            ((), (5, 2), (("offset_window_origin", 3, -8),), (92, 6)),
            ((), (7, 1), (("offset_viewport_origin", 6, 10),), (118, 2)),
            (small, (1, 3), (("set_viewport_extent", 120, 60),), (16, 60)),
            (small, (3, 4), (("set_window_extent", 80, 160),), (52, 60)),
            (small, (5, 3), (("scale_viewport_extent", 3, 4, 3, 2),), (90, 26)),
            (small, (6, 4), (("scale_window_extent", 3, 2, 2, 3),), (150, 34)),
            ((("set_viewport_origin", 0, 9),), (1, 6), (("set_map_mode", 1),), (30, 70)),
            ((("set_viewport_origin", 9, 0),), (3, 5), (("set_map_mode", 2),), (190, -170)),
            ((), (5, 5), (outside, ("set_viewport_origin", 3, 5)), (92, 64)),
            ((), (7, 5), (("set_viewport_origin", 3, 5), outside), (118, 62)),
            ((), (1, 7), (("set_viewport_origin", 3, 5), spaces), (30, 100)),
            ((), (3, 7), (("save_dc",), ("set_viewport_origin", 3, 5), ("restore_dc", -1)), (62, 100)),
            ((), (5, 7), (("set_pixel", -9, -9, 0), ("set_window_origin", 0, 3)), (92, 102)),
            ((("set_window_origin", 0, 3),), (6, 9), (("line_to", 118, 90), ("set_window_origin", 9, 0)), (118, 100)),
        )
    ):
        r.save_dc()
        r.select_object(pens[index % 4])
        for name, *arguments in (*before, ("move_to", x, y), spaces, *changes, ("line_to", *end)):
            getattr(r, name)(*arguments, **({"advances": (1, 1)} if name == "ext_text_out" else {}))
        r.restore_dc(-1)
    yield "state-review-lines-after-text", r
