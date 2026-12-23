"""Changes to the clip region of a DC that records, for the recorded clips probe and the tests of its results.

Each case is written as in ``state_call_cases.py``, with two calls of its own. ``combine_clip`` is ExtSelectClipRgn with
its mode and the rectangles of its region, and ``reset_clip`` is ExtSelectClipRgn with a mode and no region. ``DRAWS``
follow each case: their bounds show where the clip ends, and whether it reaches into what the figures cover.
"""

import random

DRAWS = "; ".join(f"pen {width}; polyline -40 -30 170 180; polyline 45 50 62 60" for width in (0, 9))
TRIANGLE = "begin_path; polygon 20 15 95 40 35 90; end_path"
ELLIPSE = "begin_path; ellipse 25 20 90 70; end_path"
MAIN, ABOVE, BELOW = (
    "polygon 20 40 50 40 50 60 20 60",
    "polygon 25 10 40 10 40 25 25 25",
    "polygon 25 75 40 75 40 85 25 85",
)
# Figures drawn twice, which cancel out but whose rows count.
CANCELLED = f"begin_path; {MAIN}; {ABOVE}; {ABOVE}; {BELOW}; {BELOW}; end_path"
STARTS = {
    "none": "",
    "rectangle": "combine_clip 5 10 10 90 80",
    "corner": "combine_clip 5 10 10 100 30 10 10 30 100",
    "two": "combine_clip 5 10 10 30 30 80 10 100 30",
    "empty": "combine_clip 5 5 5 5 5",
    "triangle": f"{TRIANGLE}; select_clip_path 5",
    "cancelled": f"{CANCELLED}; select_clip_path 5",
}
REGIONS = ("30 20 60 120", "20 5 40 90 70 25 120 110", "10 10 90 80", "-1000 -900 3000 2000", "5 5 5 5")
CHANGES = (
    *(f"combine_clip {mode} {region}" for mode in range(1, 6) for region in REGIONS),
    *(f"reset_clip {mode}" for mode in range(1, 6)),
    *(f"{path}; select_clip_path {mode}" for path in (TRIANGLE, CANCELLED) for mode in range(1, 6)),
    "intersect_clip_rect 40 40 90 90",
    "intersect_clip_rect 5 5 120 120",
    "intersect_clip_rect 25 15 85 70",
    "intersect_clip_rect 90 70 25 15",
    "intersect_clip_rect 7 7 7 60",
    "exclude_clip_rect 75 0 110 40",
    "exclude_clip_rect 0 0 128 30",
    "exclude_clip_rect 40 45 60 55",
    "exclude_clip_rect 200 200 210 210",
    "exclude_clip_rect 0 0 128 128",
    "offset_clip_region 7 -5",
    "offset_clip_region -60 0; offset_clip_region 60 0",
    "set_meta_region",
    "set_meta_region; intersect_clip_rect 5 5 120 120",
    "set_meta_region; combine_clip 5 25 15 60 120; set_meta_region",
    "set_meta_region; offset_clip_region 9 7",
    "set_meta_region; combine_clip 2 5 5 60 120",
    "save_dc; intersect_clip_rect 40 40 90 90; restore_dc -1",
    "save_dc; set_meta_region; restore_dc -1; combine_clip 4 30 20 60 120",
)
TURN = "set_graphics_mode 2; set_world_transform 0.866 0.5 -0.5 0.866 40 -10"
PAGES = {
    "turned": TURN,
    "scaled": "set_map_mode 8; set_window_extent 100 100; set_viewport_extent 150 125",
    "advanced": "set_graphics_mode 2; set_world_transform 1.5 0 0 1.25 3.3 2.7",
    "mirrored": "set_layout 1",
}
MOVES = (
    "combine_clip 5 30 20 60 70",
    "combine_clip 2 30 20 60 120",
    "combine_clip 4 30 20 60 120",
    "intersect_clip_rect 25 15 85 70",
    "exclude_clip_rect 25 15 85 70",
    "exclude_clip_rect 0 -90 200 40",
    "intersect_clip_rect 25 15 85 70; offset_clip_region 7 -5",
    "offset_clip_region 7 -5",
    f"{TRIANGLE}; select_clip_path 2",
)
# What the clip leaves of figures that other records hold.
FIGURES = (
    "pat_blt 45 50 20 10 15728673",
    "pat_blt 25 20 40 50 15728673",
    "fill_region 45 50 65 60",
    "fill_region 25 20 65 70",
    "polygon 45 50 70 50 60 70",
    "rectangle 45 50 65 60",
    "rectangle 25 20 65 70",
    "ellipse 45 50 65 60",
    "set_pixel 50 50 0",
    "begin_path; rectangle 45 50 65 60; end_path; fill_path",
    "begin_path; rectangle 25 20 65 70; end_path; stroke_path",
    "text 45 50",
)
# A rectangle that a path makes or a quarter turn leaves, around the figures that cancel out, and one that only just is.
AROUND = "begin_path; polygon 5 5 120 5 120 120 5 120; end_path"
QUARTER = "set_graphics_mode 2; set_world_transform 0 1 -1 0 125 0"
AROUNDS = (
    f"{AROUND}; select_clip_path 1",
    f"{AROUND[:-10]}; polygon 200 200 210 200 210 210 200 210; end_path; select_clip_path 1",
    f"{QUARTER}; intersect_clip_rect 5 5 120 120",
    *(f"combine_clip 1 {box}" for box in ("20 25 50 85", "20 25 50 84", "20 26 50 85", "21 25 50 85", "20 25 49 85")),
)
# Modes there are not, clips too large for a region and very tall ones, on a turned page too.
LIMITS = (
    *(f"combine_clip {mode} 30 20 60 120" for mode in (0, 6)),
    *(f"{TRIANGLE}; select_clip_path {mode}" for mode in (0, 6)),
    *(
        f"{page}{name}_clip_rect -200000000 -200000000 40 40"
        for page in ("", f"{TURN}; ")
        for name in ("intersect", "exclude")
    ),
    *(f"{page}offset_clip_region {dx} 0" for page in ("", f"{TURN}; ") for dx in (130000000, 150000000)),
    f"{TURN}; intersect_clip_rect -32768 -32768 32767 32767; exclude_clip_rect 0 -32768 60 32767",
    f"{TURN}; intersect_clip_rect -2000000 -2000000 50 2000000; intersect_clip_rect 0 0 90 40",
)


def join(*calls):
    return "; ".join(call for call in calls if call)


def sequences(count):
    """Changes one after another, which show what a clip keeps of those before."""
    choose = random.Random(470).choice
    alone = [*CHANGES, *(start for start in STARTS.values() if start), f"{ELLIPSE}; select_clip_path 2"]
    for _ in range(count):
        yield join(*(choose(alone) for _ in range(choose((3, 4, 5, 6)))), DRAWS)


CASES = list(
    dict.fromkeys(
        (
            *(join(start, change, DRAWS) for start in STARTS.values() for change in ("", *CHANGES)),
            *(
                join(STARTS[start], page, move, DRAWS)
                for start in ("none", "rectangle", "corner")
                for page in PAGES.values()
                for move in MOVES
            ),
            *(join(STARTS[start], figure) for start in ("rectangle", "corner", "two", "empty") for figure in FIGURES),
            *sequences(200),
            *(join(STARTS["cancelled"], change, DRAWS) for change in AROUNDS),
            *(
                join(change, STARTS["cancelled"][:-1] + "1", DRAWS)
                for change in (f"{AROUND}; select_clip_path 5", AROUNDS[2])
            ),
            *(join(STARTS[start], change, DRAWS) for start in ("none", "rectangle", "corner") for change in LIMITS),
        )
    )
)
