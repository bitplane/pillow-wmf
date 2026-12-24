"""Call sequences whose recorded bounds depend on the DC's state, for the recorder's tests and the EMF recording probe.

Each is written as its own name: the words of a POSITIONS case are the STEPS
it takes, and a CLIP_PATHS case gives the fill mode, the combine mode and the
path's figures in sixteenths of a pixel.
"""

RADIAL = (20, 20, 40, 34, 40, 27, 20, 20)
MIRRORED = (("set_map_mode", 8), ("set_viewport_extent", 96, 96))
STEPS = {
    "advanced": (("set_graphics_mode", 2),),
    "compatible": (("set_graphics_mode", 1),),
    "page": (("set_map_mode", 8), ("set_window_extent", 100, 100), ("set_viewport_extent", 150, 125)),
    "isotropic": (("set_map_mode", 7), ("set_window_extent", 100, 100), ("set_viewport_extent", 150, 125)),
    "isotropic-backward": (("set_map_mode", 7), ("set_viewport_extent", 60, 30), ("set_window_extent", 100, 40)),
    "isotropic-large": (
        *(("set_map_mode", 7), ("set_window_extent", 1000, 1000), ("set_viewport_extent", 1000, 1000)),
        *(("set_window_origin", 930, 930), ("set_viewport_origin", -15, -15)),
    ),
    # Pages that run leftward, upward or both, and one that shrinks a shape to a line.
    "leftward": (*MIRRORED, ("set_window_extent", -64, 48), ("set_viewport_origin", 90, 0)),
    "upward": (*MIRRORED, ("set_window_extent", 64, -48), ("set_viewport_origin", 0, 90)),
    "backward": (*MIRRORED, ("set_window_extent", -64, -48), ("set_viewport_origin", 90, 90)),
    "layout": (("set_layout", 1), ("set_viewport_origin", 900, 0)),
    "double-page": (("set_map_mode", 8), ("set_window_extent", 10, 10), ("set_viewport_extent", 20, 20)),
    "large-page": (("set_map_mode", 8), ("set_window_extent", 10, 10), ("set_viewport_extent", 35, 35)),
    "tiny-page": (("set_map_mode", 8), ("set_window_extent", 2000, 2000), ("set_viewport_extent", 100, 100)),
    # Draw from the current position.
    "line-to": (("line_to", 40, 30),),
    "arc-to": (("arc_to", *RADIAL),),
    "angle-arc": (("angle_arc", 30, 30, 8, 30.0, 120.0),),
    "angle-arc-back": (("angle_arc", 30, 30, 8, 30.0, -120.0),),
    # Move far off, the bounds clipped away.
    "far-line": (("intersect_clip_rect", 2, 2, 5, 5), ("line_to", 700, 450), ("select_clip_region", None)),
    "far-arc": (
        ("intersect_clip_rect", 2, 2, 5, 5),
        ("arc_to", 700, 450, 720, 464, 720, 457, 700, 450),
        ("select_clip_region", None),
    ),
    "far-move": (("move_to", 700, 450),),
    # A figure that PolyDraw closes: its last point is the logical position, its first the one on the device.
    "far-closed": (
        ("intersect_clip_rect", 2, 2, 5, 5),
        ("poly_draw", 6223, 700, 450, 760, 450, 760, 470, 730, 490),
        ("select_clip_region", None),
    ),
    "far-closed-start": (
        ("move_to", 700, 450),
        ("intersect_clip_rect", 2, 2, 5, 5),
        ("poly_draw", 223, 760, 450, 760, 470, 730, 490),
        ("select_clip_region", None),
    ),
    # Changes to the transform, and calls that leave it as it was.
    "window-org": (("set_window_origin", 30, 50),),
    "viewport-org": (("set_viewport_origin", -45, -25),),
    "offset-nothing": (("offset_window_origin", 0, 0),),
    "viewport-ext": (("set_viewport_extent", 90, 210),),
    "scale-window": (("scale_window_extent", 1, 2, 2, 3),),
    "metric-mode": (("set_map_mode", 2),),
    "any-mode": (("set_map_mode", 8),),
    "square-mode": (("set_map_mode", 7),),
    "window-ext": (("set_window_extent", 100, 60),),
    "pixel-mode": (("set_map_mode", 1),),
    "turn": (("set_world_transform", 0.866, 0.5, -0.5, 0.866, 20.0, 0.0),),
    "shift": (("set_world_transform", 1.0, 0.0, 0.0, 1.0, -27.0, -33.0),),
    # Other calls.
    "rectangle": (("rectangle", 30, 30, 40, 40),),
    "ellipse": (("ellipse", 30, 30, 40, 40),),
    "arc": (("arc", *RADIAL),),
    "round-rect": (("round_rect", 30, 30, 40, 40, 6, 5),),
    "pie": (("pie", *RADIAL),),
    "chord": (("chord", *RADIAL),),
    # Shapes without a width or a height.
    "narrow-rectangle": (("rectangle", 30, 30, 30, 40),),
    "narrow-ellipse": (("ellipse", 30, 30, 30, 40),),
    "narrow-round-rect": (("round_rect", 30, 30, 30, 40, 6, 5),),
    "narrow-arc": (("arc", 30, 30, 30, 40, 40, 32, 20, 32),),
    "narrow-chord": (("chord", 30, 30, 30, 40, 40, 32, 20, 32),),
    "low-rectangle": (("rectangle", 30, 30, 40, 30),),
    "low-ellipse": (("ellipse", 30, 30, 40, 30),),
    "polyline-to": (("polyline_to", 40, 30, 50, 60),),
    "polyline": (("polyline", ((30, 30), (35, 35))),),
    "poly-polyline": (("poly_polyline", (((30, 30), (35, 35)), ((30, 40), (35, 45)))),),
    "poly-polygon": (("poly_polygon", (((30, 30), (35, 35), (30, 40)), ((40, 30), (45, 35), (40, 40)))),),
    "pixel": (("set_pixel", 33, 30, 0),),
    "text": (("text", 30, 30),),
    "spaced-text": (("advance", 30, 30, 5, 6),),
    "text-moves": (("set_text_alignment", 1),),
    "pat-blt": (("pat_blt", 30, 30, 5, 5, 0x00F00021),),
    "transfers": (("transfers",),),
    "fill-region": (("fill_region", 30, 30, 35, 35),),
    "regions": (("frame_region", 30, 30, 37, 38), ("paint_region", 40, 30, 47, 35), ("invert_region", 30, 40, 33, 46)),
    "wide-pen": (("pen", 10),),
    "inside-pen": (("inside_pen", 5),),
    "even-inside-pen": (("inside_pen", 4),),
    "no-pen": (("no_pen",),),
    "clockwise": (("set_arc_direction", 2),),
    "save": (("save_dc",),),
    "restore": (("restore_dc", -1),),
    "restore-first": (("restore_dc", 1),),
    "restore-second": (("restore_dc", 2),),
    "wide-lines": (("polyline", ((-5000, -5000), (5000, 5000))),),
    "exclude-clip": (("exclude_clip_rect", 90, 90, 95, 95),),
    "empty-clip": (("intersect_clip_rect", 2, 2, 5, 5), ("intersect_clip_rect", 7, 7, 9, 9)),
    "small-clip": (("intersect_clip_rect", 20, 20, 36, 34),),
    "meta": (("set_meta_region",),),
    "no-clip": (("select_clip_region", None),),
    "right-clip": (("intersect_clip_rect", 28, 10, 60, 60),),
    "right-region": (("select_clip_rectangle", 28, 10, 60, 60),),
    "move-clip": (("offset_clip_region", 9, 7),),
    "exclude-left": (("exclude_clip_rect", 0, 0, 25, 60),),
    "begin": (("begin_path",),),
    "end": (("end_path",),),
    "fill-path": (("fill_path",),),
    "stroke-path": (("stroke_path",),),
    "stroke-fill-path": (("stroke_and_fill_path",),),
    "clip-path": (("select_clip_path", 5),),
    "add-path": (("select_clip_path", 2),),
}

POSITIONS = (
    # An arc, a change, and what draws next.
    "advanced arc-to window-org line-to",
    "advanced arc-to viewport-org line-to",
    "advanced arc-to shift line-to",
    "advanced arc-to turn line-to",
    "advanced arc-to any-mode line-to",
    "advanced arc-to metric-mode line-to",
    "advanced arc-to offset-nothing line-to",
    "advanced page arc-to viewport-ext line-to",
    "advanced page arc-to scale-window line-to",
    "advanced angle-arc shift line-to",
    "compatible arc-to window-org line-to",
    "compatible arc-to viewport-org line-to",
    "advanced window-org text arc-to shift line-to",
    "advanced window-org arc-to text shift line-to",
    # ArcTo after a change, with and without a call between that uses it.
    "advanced window-org arc-to",
    "advanced shift arc-to",
    "compatible window-org arc-to",
    "compatible viewport-org arc-to",
    "advanced window-org wide-pen arc-to",
    "advanced shift rectangle arc-to",
    "advanced shift compatible arc-to",
    "advanced begin far-arc window-org rectangle arc-to end clip-path wide-lines",
    "compatible metric-mode far-line arc-to",
    "compatible metric-mode far-arc viewport-org rectangle advanced arc-to",
    # Between two changes, a shape drawn as a path maps the position again.
    "advanced far-line window-org rectangle viewport-org arc-to",
    "advanced far-line window-org wide-pen rectangle viewport-org arc-to",
    "advanced far-line turn rectangle viewport-org arc-to",
    "advanced far-line window-org ellipse viewport-org arc-to",
    "advanced far-line window-org arc viewport-org arc-to",
    "advanced far-line window-org wide-pen arc viewport-org arc-to",
    "advanced far-line window-org polyline viewport-org arc-to",
    "advanced far-line turn polyline viewport-org arc-to",
    "advanced far-line window-org wide-pen polyline viewport-org arc-to",
    "advanced far-line window-org polyline wide-pen rectangle viewport-org arc-to",
    "advanced far-line window-org poly-polyline viewport-org arc-to",
    "advanced far-line window-org wide-pen poly-polyline viewport-org arc-to",
    "advanced far-line window-org poly-polygon viewport-org arc-to",
    "advanced far-move window-org rectangle viewport-org arc-to",
    "advanced far-move window-org wide-pen rectangle viewport-org arc-to",
    "compatible page far-line window-org poly-polygon viewport-org arc-to",
    "compatible page far-line window-org wide-pen polyline viewport-org arc-to",
    "compatible page far-line window-org polyline viewport-org arc-to",
    # A page with free extents, on which shapes use up a change.
    "compatible far-arc page arc-to",
    "compatible isotropic far-arc viewport-org arc-to",
    "compatible isotropic arc-to window-org rectangle viewport-ext line-to",
    "compatible page far-line window-org wide-pen rectangle line-to",
    # A path is measured without its pen.
    "advanced wide-pen begin arc-to line-to end fill-path",
    "advanced turn wide-pen begin arc-to line-to end fill-path",
    # The map mode set again.
    "compatible pixel-mode rectangle",
    "compatible metric-mode metric-mode rectangle",
    "compatible page any-mode rectangle",
    "compatible isotropic square-mode rectangle",
    "compatible isotropic any-mode square-mode rectangle",
    # Units are made square when the page is next used, not as each extent is set.
    "compatible isotropic-backward rectangle",
    "advanced isotropic-backward rectangle",
    "compatible isotropic viewport-ext window-ext rectangle",
    "compatible isotropic rectangle viewport-ext window-ext rectangle",
    "compatible isotropic scale-window viewport-ext arc-to line-to",
    "compatible isotropic-large rectangle",
    "compatible isotropic-backward text",
    # Other bounds that these sequences brought up.
    "compatible metric-mode arc-to any-mode arc angle-arc",
    "advanced turn pixel",
    "advanced exclude-clip wide-lines",
    "advanced empty-clip begin rectangle end add-path wide-lines",
    # SetMetaRgn makes the clip region a limit that resetting the clip keeps.
    "advanced meta wide-lines",
    "advanced small-clip meta wide-lines",
    "advanced small-clip meta no-clip wide-lines",
    "compatible small-clip meta no-clip rectangle ellipse",
    "advanced small-clip meta no-clip text regions pat-blt transfers",
    "advanced small-clip meta right-clip wide-lines",
    "advanced small-clip meta right-region wide-lines",
    "advanced small-clip meta right-clip no-clip wide-lines",
    "advanced small-clip meta move-clip wide-lines",
    "advanced small-clip meta right-clip move-clip wide-lines",
    "advanced small-clip meta exclude-left wide-lines",
    "advanced small-clip meta right-clip exclude-left wide-lines",
    "advanced small-clip meta right-clip meta no-clip wide-lines",
    "advanced small-clip save right-clip meta no-clip restore no-clip wide-lines",
    "advanced small-clip meta empty-clip wide-lines",
    "advanced small-clip meta begin rectangle end clip-path wide-lines",
    # Drawing a path's outline reaches as far as the pen, filling it does not.
    "advanced wide-pen begin ellipse arc end stroke-path",
    "advanced wide-pen begin rectangle end stroke-fill-path",
    "advanced turn wide-pen begin angle-arc-back arc-to end stroke-path",
    "advanced turn small-clip begin angle-arc end fill-path",
    "advanced no-pen begin rectangle end stroke-path",
    "compatible begin rectangle end wide-pen stroke-path",
    "compatible tiny-page wide-pen begin rectangle end stroke-fill-path",
    # Rectangles whose corners fall between pixels.
    "advanced page begin rectangle end stroke-fill-path",
    "advanced page wide-pen rectangle",
    "advanced page turn wide-pen rectangle",
    "advanced upward turn wide-pen ellipse",
    "advanced tiny-page ellipse",
    "advanced metric-mode rectangle shift arc-to",
    # Regions, text and transfers that scale, mirror and turn.
    "advanced page pat-blt",
    "advanced turn pat-blt",
    "advanced turn fill-region",
    "advanced upward turn pat-blt",
    "compatible leftward pat-blt",
    "advanced page regions",
    "advanced page turn regions",
    "advanced turn small-clip regions",
    "compatible upward regions",
    "advanced metric-mode text shift arc-to",
    "advanced upward turn small-clip text",
    "advanced page transfers",
    "advanced upward turn transfers",
    "advanced leftward transfers",
    "compatible upward transfers",
    # AngleArc ignores the arc direction, and a page that is mirrored mirrors it.
    "advanced clockwise angle-arc line-to",
    "compatible clockwise angle-arc-back line-to",
    "compatible tiny-page clockwise ellipse line-to",
    "compatible leftward angle-arc line-to",
    "compatible upward wide-pen angle-arc line-to",
    "compatible upward angle-arc-back line-to",
    "compatible backward clockwise angle-arc line-to",
    # The end restores what is still saved.
    "advanced save",
    "compatible save save restore",
    "compatible save save restore-first",
    "advanced save save save restore-second line-to",
    "advanced save shift save turn restore-second line-to",
    "advanced begin rectangle save end stroke-path",
    # Pens inside the frame, on a page that its layout mirrors or its extents do.
    *(
        f"{mode} layout inside-pen {shape}"
        for mode in ("advanced", "compatible")
        for shape in ("arc-to", "arc", "rectangle", "ellipse", "round-rect", "pie", "chord")
    ),
    *(
        f"{mode} {page} even-inside-pen {shape}"
        for mode in ("advanced", "compatible")
        for page in ("layout", "leftward", "upward")
        for shape in ("arc-to", "ellipse")
    ),
    # Shapes without a width or a height, on pages that are scaled up.
    *(
        f"compatible large-page {shape}"
        for shape in ("narrow-rectangle", "narrow-ellipse", "narrow-round-rect", "narrow-arc", "narrow-chord")
    ),
    "compatible large-page low-rectangle",
    "compatible large-page low-ellipse",
    "advanced large-page narrow-rectangle",
    "compatible double-page narrow-rectangle",
    "compatible double-page narrow-ellipse",
    # What goes on from a figure that PolyDraw closed.
    *(
        f"{mode} {closed} line-to"
        for mode in ("advanced", "compatible")
        for closed in ("far-closed", "far-closed wide-pen", "far-closed-start")
    ),
    "advanced far-closed window-org line-to",
    "advanced far-closed polyline-to",
    # Text with advances, and in a font that has been used, before an arc.
    "advanced window-org spaced-text arc-to shift line-to",
    "advanced text-moves window-org spaced-text arc-to shift line-to",
    "advanced spaced-text window-org text arc-to shift line-to",
    "advanced text window-org text arc-to shift line-to",
    "advanced text-moves spaced-text window-org spaced-text arc-to shift line-to",
)

MAIN = "320,640 800,640 800,960 320,960"
ABOVE = "400,160 640,160 640,400 400,400"
BELOW = "400,1200 640,1200 640,1360 400,1360"
CLIP_PATHS = (
    f"1 5 {MAIN} / {ABOVE} / {ABOVE}",
    f"1 5 {MAIN} / {BELOW} / {BELOW}",
    f"1 5 {MAIN} / {ABOVE} / {ABOVE} / {BELOW} / {BELOW}",
    f"2 5 {MAIN} / {ABOVE} / {ABOVE} / {BELOW} / {BELOW}",
    f"1 5 {ABOVE} / {ABOVE}",
    f"1 2 {ABOVE} / {ABOVE}",
    f"1 3 {ABOVE} / {ABOVE}",
    f"1 5 {MAIN} / 400,163 647,250 512,415 / 400,163 512,415 647,250",
    # One figure, whose thin tip passes the centres of rows it does not cover.
    "2 5 808,960 908,160 708,160",
)
