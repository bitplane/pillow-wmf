"""Calls that change the DC's state, valid and not, for the EMF recording probe and the tests of its results.

Each case is written as its calls, separated by semicolons, with their arguments. Both readers of this file have
``pen``, ``no_pen``, ``brush``, ``words`` and ``clip_twice``, which stand for more than one call.
"""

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
]
