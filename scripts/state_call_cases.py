"""Calls that change the DC's state, valid and not, for the EMF recording probe and the tests of its results.

Each case is written as its calls, separated by semicolons, with their arguments. Both readers of this file have
``pen``, ``geometric_pen``, ``no_pen``, ``brush``, ``words``, ``breaks`` and ``clip_twice``, which stand for more than
one call.
"""

import itertools
import math

PAGE = "set_map_mode 8; set_window_extent 64 48; set_viewport_extent 96 96; set_window_origin 4 6; "
MATRICES = {
    "scale": "1.5 0 0 1.25 3 2",
    "mirror": "-1 0 0 1 120 0",
    "turn": "0.866 0.5 -0.5 0.866 40 -10",
    "shear": "1 0 0.45 1 0 0",
}
FIGURES = (
    "rectangle 4 4 24 14; ellipse 30 4 52 18; round_rect 4 20 26 34 8 6; arc 30 22 52 36 52 29 30 22; "
    "pie 4 40 26 56 26 48 10 40; chord 30 40 52 56 52 48 34 40",
    "polygon 4 4 24 8 10 20; move_to 30 4; line_to 52 16; move_to 30 30; arc_to 34 22 54 36 54 29 34 25; "
    "move_to 6 50; angle_arc 14 44 8 20 200; poly_bezier 30 40 40 60 50 30 56 56",
)

# A figure where it may be after a layout: turned over or not, with its origin or not, or from the other edge.
TURNED = "; ".join(
    f"polygon {x} {y} {x + 14} {y + 3} {x + 4} {y + 9}; arc {x + 16} {y} {x + 30} {y + 10} {x + 30} {y + 6} {x + 16} {y}"
    for y, x in enumerate((0, -120, 120, 67, 127, -67, -127))
    for y in (2 + 14 * y,)
)
# What a sequence draws the arguments of each call from, those that fail among them: "|" is between arguments.
ARGUMENTS = {
    "set_map_mode": "0,1,2,3,5,7,8,8,8,99",
    "set_window_extent": "0,1,64,-64,100|0,48,-48,100",
    "set_viewport_extent": "0,1,96,-96,60|0,96,-60,50",
    "scale_window_extent": "1,2,-1,0|1,2,3,0|1,3,-2|1,2",
    "scale_viewport_extent": "1,2,-1,0|1,2,3,0|1,3,-2|1,2",
    "set_window_origin": "0,5,-7|0,6",
    "offset_window_origin": "3,-4|0,2",
    "set_viewport_origin": "0,20,-30,60|0,10",
    "offset_viewport_origin": "12,-5|0,4",
    "set_graphics_mode": "0,1,2,2,2,3",
    "set_world_transform": ",".join((*MATRICES.values(), "1 0 0 1 0 0", "2 0 0 2 1 1", "1 1 1 1 0 0", "0 0 0 0 0 0")),
    "modify_world_transform": ",".join((*MATRICES.values(), "1 0 0 1 0 0", "1 0 0 0 5 5")) + "|0,1,2,2,3,3,4,5",
    "set_layout": "0,0,1,1,2,3,4,8,9,2147483649",
    "set_rop2": "0,1,7,13,16,17,263",
    "set_polygon_fill_mode": "0,1,2,3",
    "set_stretch_mode": "0,1,3,4,5",
    "set_background_mode": "0,1,2,3",
    "set_background_color": "0,255,16777471,4294967295",
    "set_text_color": "0,255,16777471,4294967295",
    "set_text_alignment": "0,6,24,1023",
    "set_text_justification": "0,5,-5|0,1,-2",
    "set_text_character_extra": "0,3,-3,-2147483648",
    "set_mapper_flags": "0,1,2",
    "set_arc_direction": "0,1,2,2,3",
    "set_miter_limit": "0,0.5,1,4,nan",
    "set_brush_origin": "0,3,-5|0,9",
    "set_color_adjustment": "0 0 10000 10000 10000 0 10000 9 0 0 0,1 8 99 1 0 4000 6000 0 0 0 0,0 9 0 0 0 0 0 0 0 0 0",
    "save_dc": "",
    "restore_dc": "-1,-1,1,-2,0,3",
}

# The extra space of justification, and how many breaks share it.
BREAKS = (
    *(f"{extra} 2" for extra in (-9, -8, -7, -6, -5, -4, -3, -2, -1, 1, 2, 3, 4, 5)),
    *(f"{extra} 1" for extra in (-1, -3, -4, -5, -9)),
    *(f"{extra} 3" for extra in (-1, -2, -4, -5, -8, -10, 1, 4)),
    *(f"{extra} -1" for extra in (-5, -3, 3, 4, 5, 9)),
    *(f"{extra} -2" for extra in (-5, -3, -1, 1, 3, 5, 7, 9)),
    *(f"{extra} -3" for extra in (-4, 4, 5, 8)),
)

# What the calls that draw text at a position draw: the characters and the font.
TEXTS = {
    "words": ("A B", {}),
    "breaks": ("A B A B A", {}),
    "cyrillic": ("\u0416 A \u0416 A \u0416", {"face": "Pillow WMF Encoding"}),
    "raster": ("A B A B A", {"face": "Pillow WMF Raster", "height": 14}),
    "vector": ("A B A B A", {"face": "Pillow WMF Several", "height": -20}),
    "turned": ("A B A B A", {"escapement": 900, "orientation": 900}),
    "slanted": ("A B A B A", {"escapement": 300, "orientation": 300}),
}
CELL = "set_background_color 12640496; "

# Those that decide where the page is, and which way round.
PAGE_CALLS = (*itertools.takewhile(lambda name: name != "set_rop2", ARGUMENTS), "set_arc_direction", "restore_dc")


def sequence(seed, length, names=tuple(ARGUMENTS)):
    """A case of random calls, the same ones for a seed wherever it is made."""

    def pick(values):
        nonlocal seed
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        return values[(seed >> 12) % len(values)]

    names = [pick(names) for _ in range(length)]
    return "; ".join(
        " ".join((name, *(pick(argument.split(",")) for argument in ARGUMENTS[name].split("|")))).strip()
        for name in names
    )


def parse(case):
    """The (name, arguments) of a case's calls."""
    for call in case.split(";"):
        name, *arguments = call.split()
        yield name, [float(value) if not value.lstrip("-").isdigit() else int(value) for value in arguments]


def _each(before, call, values, after=""):
    return [f"{before}{call} {value}{after}" for value in values]


def _adjustments():
    """Each field of the colour adjustment at its bounds and past them."""
    normal = [0, 0, 10000, 10000, 10000, 0, 10000, 0, 0, 0, 0]
    bounds = [(0, 3, 4, 0xFFFF), (8, 9, 0xFFFF), *[(2499, 2500, 65000, 65001)] * 3, (4000, 4001), (5999, 6000, 10001)]
    bounds += [(-101, -100, 100, 101)] * 4
    for field, values in enumerate(bounds):
        for value in values:
            yield " ".join(map(str, [*normal[:field], value, *normal[field + 1 :]]))


CASES = [
    # Map modes there are and are not, over extents that would show a change.
    *_each(
        PAGE, "set_map_mode", (0, 9, 99, -1, 257, 264, 1, 3, 7, 8), "; set_window_extent 32 32; rectangle 5 5 20 15"
    ),
    "set_map_mode 1; set_map_mode 0; set_map_mode 9; set_window_extent 32 32; rectangle 5 5 20 15",
    # Extents.
    *(
        f"set_map_mode {mode}; set_window_extent 0 10; set_viewport_extent 10 0; set_window_extent 64 -48; "
        "set_window_extent 64 0; set_viewport_extent 0 0; set_viewport_extent 96 -96; rectangle 5 5 20 15"
        for mode in (1, 3, 7, 8)
    ),
    "set_map_mode 8; set_window_extent 2147483647 -2147483648; set_viewport_extent -2147483648 2147483647",
    *(
        f"{PAGE}scale_{side}_extent {scale}; rectangle 5 5 20 15"
        for side in ("window", "viewport")
        for scale in ("1 0 1 1", "1 1 1 0", "0 1 1 1", "1 200 1 1", "3 2 -5 3", "67108864 1 1 1", "2147483647 3 1 1")
    ),
    *(f"set_map_mode {mode}; scale_window_extent 1 2 1 2; scale_viewport_extent 3 2 3 2" for mode in (1, 3)),
    # Origins, which wrap or do not.
    *(
        f"set_map_mode 8; set_{side}_origin 2147483647 -2147483648; offset_{side}_origin 1 -1; "
        f"offset_{side}_origin 2147483647 5; set_{side}_origin 3 4; offset_{side}_origin -5 7; rectangle 5 5 20 15"
        for side in ("window", "viewport")
    ),
    # Graphics modes.
    "set_graphics_mode 0; set_graphics_mode 3; set_graphics_mode -1; set_graphics_mode 2; set_graphics_mode 0; "
    "set_graphics_mode 3; set_graphics_mode 1",
    "set_graphics_mode 2; set_world_transform 1.5 0 0 1.25 3 2; set_graphics_mode 1; "
    "set_world_transform 2 0 0 2 0 0; modify_world_transform 1 0 0 1 0 0 1; modify_world_transform 2 0 0 2 0 0 2; "
    "set_map_mode 1; save_dc; set_graphics_mode 2; set_world_transform 1 0 0 1 0 0; restore_dc -1; rectangle 5 5 20 15",
    # World transforms.
    "set_world_transform 2 0 0 2 0 0; set_world_transform 1 0 0 1 0 0; rectangle 5 5 20 15",
    *(
        f"set_graphics_mode 2; set_world_transform 2 0 0 2 1 1; set_world_transform {matrix}; rectangle 5 5 20 15"
        for matrix in ("0 0 0 0 0 0", "1 1 1 1 0 0", "1 0 0 0 5 5", "1 0 0 1 1e10 0", "1e10 0 0 1e10 0 0")
    ),
    *(
        f"{before}modify_world_transform 1.5 0 0 1.5 4 0 {mode}; rectangle 5 5 20 15"
        for before in ("", "set_graphics_mode 2; set_world_transform 2 0 0 2 1 1; ")
        for mode in (0, 1, 2, 3, 4, 5, 9, -1)
    ),
    "set_graphics_mode 2; set_world_transform 2 0 0 2 1 1; modify_world_transform 0 0 0 0 0 0 1; "
    "modify_world_transform 0 0 0 0 0 0 2; modify_world_transform 0 0 0 0 0 0 3",
    # What a world transform does to figures once the mode is GM_COMPATIBLE again.
    *(
        f"set_graphics_mode 2; set_world_transform {matrix}; set_graphics_mode 1; brush 8454016; {pen}; {figures}"
        for matrix in MATRICES.values()
        for pen in ("pen 1", "pen 4", "no_pen")
        for figures in FIGURES
    ),
    *(
        f"set_graphics_mode 2; set_world_transform {matrix}; set_graphics_mode 1; intersect_clip_rect 6 6 60 50; "
        "pat_blt 4 4 20 10 15728673; fill_region 30 4 50 20; set_pixel 12 30 255; pat_blt 40 30 40 30 15728673"
        for matrix in MATRICES.values()
    ),
    # Layouts: bits there are and are not, and the page after one.
    *_each("set_map_mode 1; ", "set_layout", (*range(16), 16, 257, 0x80000000, 0xFFFFFFFF), "; rectangle 5 5 40 25"),
    f"{PAGE}set_layout 1; set_map_mode 1; set_window_extent 32 32; set_map_mode 3; set_layout 16; set_layout 0; "
    "set_map_mode 1; rectangle 5 5 20 15",
    f"{PAGE}set_layout 1; set_map_mode 99; scale_window_extent 1 2 1 1; set_window_origin 9 9; rectangle 5 5 20 15",
    # Modes.
    *_each("set_rop2 7; ", "set_rop2", (0, 1, 13, 16, 17, 263, -1), "; rectangle 5 5 20 15"),
    *_each("set_stretch_mode 3; ", "set_stretch_mode", (0, 1, 2, 3, 4, 5, 260, -1)),
    *_each("set_background_mode 1; ", "set_background_mode", (0, 1, 2, 3, 257, 258, -1)),
    *_each(
        "set_polygon_fill_mode 2; ",
        "set_polygon_fill_mode",
        (0, 1, 2, 3, 257, 258, -1),
        "; clip_twice 5 5 40 40; rectangle 0 0 60 60",
    ),
    *_each("set_arc_direction 2; ", "set_arc_direction", (0, 1, 2, 3, 7, 257, -1), "; arc 5 5 45 35 45 20 5 20"),
    "set_graphics_mode 2; set_world_transform -1 0 0 1 60 0; set_arc_direction 7; set_graphics_mode 1; "
    "arc 5 5 45 35 45 20 5 20",
    *_each("set_miter_limit 3; ", "set_miter_limit", (0, -1, 0.5, 0.999, 1, 1.5, 1e10)),
    *_each("set_icm_mode 2; ", "set_icm_mode", (0, 1, 2, 3, 4, 5, -1)),
    *_each("set_mapper_flags 1; ", "set_mapper_flags", (0, 1, 2, 0xFFFFFFFF), "; set_mapper_flags 0"),
    # Colours of each kind.
    *(
        f"set_{which}_color 255; set_{which}_color {color}"
        for which in ("background", "text")
        for color in (0xFFFFFFFF, 0x01000002, 0x010000FF, 0x02123456, 0x03123456, 0x10FF0003, 0x80123456)
    ),
    # Text settings.
    *_each("set_text_alignment 6; ", "set_text_alignment", (0, 24, 256, 0x1FF, 0x200, 0xFFFFFFFF), "; words 20 20"),
    *_each("", "set_text_justification", ("5 1", "5 0", "5 -1", "-5 2", "7 3"), "; words 20 20"),
    *_each("set_text_character_extra 2; ", "set_text_character_extra", (0, 3, -3, 2147483647, -2147483648)),
    *_each("", "set_text_character_extra", (3, -3), "; words 20 20"),
    # Origins of brushes.
    *_each("", "set_brush_origin", ("3 5", "-3 9", "2147483647 -2147483648")),
    # Colour adjustments.
    *_each(
        "set_color_adjustment 1 2 12000 11000 9000 100 9000 10 -20 30 -40; ", "set_color_adjustment", _adjustments()
    ),
    # Saved states there are not.
    "restore_dc -1; restore_dc 0; restore_dc 1; save_dc; restore_dc 0; restore_dc 2; restore_dc -2; restore_dc 1; "
    "restore_dc 1",
    "set_rop2 7; save_dc; set_rop2 8; save_dc; set_rop2 9; restore_dc 3; restore_dc -3; restore_dc 0; "
    "restore_dc -2147483648; restore_dc 2147483647; restore_dc 1; restore_dc -1",
    # Not numbers.
    *(
        f"set_graphics_mode 2; set_world_transform 2 0 0 2 1 1; set_world_transform {matrix}; rectangle 5 5 20 15"
        for matrix in ("1 0 0 1 nan 0", "nan 0 0 1 0 0", "1 0 0 1 inf 0", "inf 0 0 1 0 0")
    ),
    *_each("set_miter_limit 3; ", "set_miter_limit", (math.nan, math.inf, -math.inf)),
    # One layout after another, and what the page is after each.
    *(
        "set_map_mode 8; set_window_extent 64 48; set_viewport_extent 64 48; set_viewport_origin 60 0; "
        f"set_layout {first}; set_layout {second}; {TURNED}"
        for first, second in itertools.permutations((0, 1, 2, 3, 4, 8), 2)
    ),
    *(
        f"{PAGE}set_viewport_origin 60 0; set_layout {layout}; {call}; {TURNED}"
        for layout in (2, 3, 8, 9)
        for call in ("set_map_mode 99", "set_map_mode 1", "set_map_mode 3; set_window_extent 32 -48", "set_layout 0")
    ),
    # Figures on a page that a layout turned over, or its extents did.
    *(
        f"{PAGE}set_graphics_mode {graphics}; set_layout {layout}; set_viewport_origin {origin} 0; pen {pen}; {figures}"
        for layout, origin in ((1, 0), (2, 100), (3, 0))
        for graphics in (1, 2)
        for pen in (1, 4)
        for figures in FIGURES
    ),
    *(
        f"{PAGE}set_window_extent -64 48; set_viewport_origin {origin} 0; set_layout {layout}; "
        f"set_arc_direction {direction}; {FIGURES[0]}; move_to 10 50; arc_to 34 40 54 56 54 49 34 45"
        for layout, origin in ((0, 100), (1, 30), (2, 0))
        for direction in (1, 2)
    ),
    # Miter limits, pens and points that take a stroke's bounds past what GDI holds.
    *(
        f"brush 255; geometric_pen 3 {style}; set_miter_limit {limit}; polygon 10 10 60 20 10 30"
        for style in (0x2000, 0x2100, 0)
        for limit in (10, 17895680, 17895682, 26843520, 26843522, 1e10, math.nan, math.inf)
    ),
    *(
        f"brush 255; pen 5; set_miter_limit {limit}; rectangle 10 10 60 30; polygon 10 40 60 50 10 60"
        for limit in (1, 2, 1e8, math.nan)
    ),
    *(
        f"brush 255; {pen}; polygon 10 10 60 20 10 30; pen 1; line_to 90 90"
        for pen in ("pen 130000000", "pen 134217727", "geometric_pen 80000000 256", "geometric_pen 90000000 256")
    ),
    *(
        f"brush 255; {pen}; polygon 10 10 {far} 20 10 30; move_to 5 40; line_to {far} 50"
        for pen in ("pen 1", "pen 3")
        for far in (67108800, 67108863)
    ),
    "geometric_pen 3 8192; set_miter_limit 1e10; brush 255; begin_path; polygon 10 10 60 20 10 30; end_path; "
    "stroke_and_fill_path; begin_path; polygon 10 40 60 50 10 60; end_path; stroke_path; begin_path; "
    "polygon 10 70 60 80 10 90; end_path; fill_path",
    # Any calls after each other.
    *(
        f"{calls}; pen 1; rectangle 5 5 40 25; arc 5 30 45 60 45 45 5 45; pen 4; polygon 50 5 80 20 55 40"
        for seed in range(1, 31)
        for calls in (sequence(seed, 24), sequence(-seed, 16, PAGE_CALLS))
    ),
    # Justification that takes space away, or that says it is for fewer breaks than none.
    *_each("", "set_text_justification", BREAKS, "; breaks 20 20"),
    *(
        f"set_text_character_extra {extra}; set_text_justification {value}; breaks 20 20"
        for extra in (3, -2, -3, -5)
        for value in ("-5 2", "-3 1", "5 -1", "5 -2")
    ),
    *(
        f"set_text_alignment {alignment}; set_text_justification {value}; breaks 90 20"
        for alignment in (2, 6)
        for value in ("-5 2", "3 -2", "5 -1")
    ),
    *(
        f"{before}set_text_justification {value}; breaks 10 20"
        for before in (PAGE, "set_graphics_mode 2; set_world_transform 1.5 0 0 1.25 3 2; ")
        for value in ("-5 2", "-3 2", "5 -2", "-9 1", "5 -1")
    ),
    # What it and character extra do in other fonts, and to characters outside the ANSI code page.
    *(
        f"{CELL}{extra}set_text_justification {value}; {text}"
        for text in ("raster 10 20", "vector 10 20", "cyrillic 10 20")
        for extra, value in (
            *(("", value) for value in ("-5 2", "-60 2", "5 -2", "7 3", "5 2")),
            *(("set_text_character_extra -3; ", value) for value in ("0 0", "-5 2")),
            *(("set_text_character_extra -20; ", value) for value in ("0 0", "5 1")),
        )
    ),
    *_each(CELL, "set_text_justification", ("9 2", "3 2", "-9 2", "1 4", "3 4"), "; cyrillic 10 20"),
    *(
        f"{CELL}set_text_justification {value}; {text}"
        for text in ("turned 20 110", "slanted 20 100")
        for value in ("-5 2", "-60 2", "5 -2")
    ),
    *_each(CELL, "set_text_character_extra", (-4, -5, -20), "; breaks 10 20"),
    f"{CELL}set_text_character_extra -5; set_text_justification 1 100; breaks 10 20",
    # How wide the cell of text is whose length ends within a pixel.
    *(
        f"{CELL}{extra}set_text_justification {value}; words 20 20"
        for extra in ("", "set_text_character_extra 2; ")
        for value in ("1 2", "7 8", "1 8", "-1 8", "-5 4")
    ),
    *(
        f"{CELL}set_map_mode 8; set_window_extent {window}; set_viewport_extent {viewport}; {extra}breaks 10 20"
        for window, viewport in (("2 2", "3 3"), ("3 3", "2 2"))
        for extra in (
            *(f"set_text_justification {value}; " for value in ("7 3", "2 1", "-2 1")),
            *(f"set_text_character_extra {value}; " for value in (1, 2, -1)),
            "set_text_character_extra 2; set_text_justification 7 3; ",
            "set_text_character_extra 1; set_text_justification 2 1; ",
        )
    ),
]
