"""The pixels that a recording device context counts in the bounds of what it draws."""

from ..clip import Region, RegionMask
from ..constants import GM_ADVANCED, GM_COMPATIBLE, PS_NULL
from ..mapping import IDENTITY_TRANSFORM
from ..numeric import int32
from ..stroke import widened_box
from .recorder_state import RecordingState, Rect


def reversed_box(box: Rect) -> bool:
    """Whether a box or a frame ends before it starts, as those of a drawing of nothing do."""
    return box[0] > box[2] or box[1] > box[3]


def united(first: Rect | None, second: Rect | None) -> Rect | None:
    if first is None:
        return second
    if second is None:
        return first
    return (min(first[0], second[0]), min(first[1], second[1]), max(first[2], second[2]), max(first[3], second[3]))


def common_box(first: Rect, second: Rect) -> Rect | None:
    box = (max(first[0], second[0]), max(first[1], second[1]), min(first[2], second[2]), min(first[3], second[3]))
    return box if box[0] <= box[2] and box[1] <= box[3] else None


def _world_left(mapping) -> bool:
    """Whether a DC back in GM_COMPATIBLE still has a world transform, which its round shapes take as in GM_ADVANCED."""
    return mapping.graphics_mode == GM_COMPATIBLE and mapping.world != IDENTITY_TRANSFORM


def wrapped_point(point) -> tuple[int, int]:
    x, y = point
    return int32(x), int32(y)


def pixel_at(point) -> tuple[int, int]:
    """A pixel as its 28.4 position gives it, which has 32 bits."""
    x, y = wrapped_point((point[0] * 16, point[1] * 16))
    return x >> 4, y >> 4


def pixels_across(points) -> Rect | None:
    """The pixels that 28.4 points lie across."""
    box = box_around(points)
    return box and (box[0] >> 4, box[1] >> 4, (box[2] + 15) >> 4, (box[3] + 15) >> 4)


def pixels_between(points) -> Rect | None:
    """The pixels whose corners lie between 28.4 points, the far edges left out."""
    return pixels_within(tuple((edge + 15) >> 4 for edge in box_around(points)))


def pixels_within(edges: Rect) -> Rect | None:
    """The pixels between the edges of a box, the far edges left out."""
    left, top, right, bottom = edges
    return (left, top, right - 1, bottom - 1) if left < right and top < bottom else None


def box_around(points) -> Rect | None:
    points = tuple(points)
    if not points:
        return None
    xs, ys = [x for x, _ in points], [y for _, y in points]
    return (min(xs), min(ys), max(xs), max(ys))


def region_pixels(region: Region, box: Rect) -> RegionMask:
    """A region that takes part in a change, at least what of it is in ``box``."""
    if isinstance(region, RegionMask):
        return region
    left, top, right, bottom = box
    return region.clipped((left, top, right + 1, bottom + 1))


def device_pixel(state: RecordingState, x: int, y: int) -> tuple[int, int]:
    return pixel_at(state.mapping.device_point(x, y))


def exact_box(state: RecordingState, points) -> Rect:
    """The pixels that the exact 28.4 positions of logical points lie across."""
    return pixels_across(wrapped_point(state.mapping.fixed_point(x, y)) for x, y in points)


def device_box(state: RecordingState, points) -> Rect | None:
    """The device pixels points cover; under rotation or shear in
    GM_ADVANCED, the pixels their exact 28.4 positions lie across."""
    if state.mapping.rotated and state.mapping.graphics_mode == GM_ADVANCED:
        return exact_box(state, points)
    return box_around(device_pixel(state, x, y) for x, y in points)


def path_box(state: RecordingState, points) -> Rect | None:
    """The pixels of lines through logical points, which GM_ADVANCED never rounds to whole ones."""
    if state.mapping.graphics_mode == GM_ADVANCED:
        return exact_box(state, points)
    return device_box(state, points)


def device_rect(
    state: RecordingState, left: int, top: int, right: int, bottom: int, *, rectangle: bool, wide: bool
) -> Rect | None:
    """The inclusive device box of a logical box, as bounds count it, or None for one without a pixel.

    Under rotation or shear it spans the pixels its four corners' exact
    positions lie across, the last corner completed from the other three;
    the far edges are exclusive except for a rectangle's. Only a rectangle
    has one otherwise: in GM_COMPATIBLE the device right and bottom edges
    are moved in by one pixel, but not a ``wide`` pen's while the DC has a
    world transform; in GM_ADVANCED the mapped edges are used as they are.
    """
    mapping = state.mapping
    # Without a pen only the interior is drawn.
    inset = int(not rectangle or state.pen_object.style == PS_NULL)
    if mapping.rotated:
        corners = ((left, top), (right, top), (left, bottom))
        exact = first, across, down = [wrapped_point(mapping.figure_point(x, y)) for x, y in corners]
        exact.append(tuple(a + b - c for a, b, c in zip(across, down, first, strict=True)))
        x0, y0, x1, y1 = pixels_across(exact)
        return x0, y0, x1 - inset, y1 - inset
    whole = mapping.translation_only and not wide  # Its pixels have 32 bits, others' their 28.4 positions.
    ends = mapping.region_point(left, top), mapping.region_point(right, bottom)
    x0, y0, x1, y1 = box_around(map(wrapped_point if whole else pixel_at, ends))
    if mapping.graphics_mode == GM_COMPATIBLE and not (wide and _world_left(mapping)):
        x1, y1 = x1 - 1, y1 - 1
        if x1 < x0 or y1 < y0:
            return None
    if inset or not whole:
        return x0, y0, x1 - inset, y1 - inset
    # The outline goes through 28.4, which can wrap, but not the interior within it.
    outline = *pixel_at((x0, y0)), *pixel_at((x1, y1))
    if x1 - x0 < 2 or y1 - y0 < 2 or state.brush_null:
        return outline if outline[0] <= outline[2] and outline[1] <= outline[3] else None
    return united(outline, (x0 + 1, y0 + 1, x1 - 1, y1 - 1))


def page_reversed(state: RecordingState) -> tuple[bool, bool]:
    """Whether the page runs leftward, and whether it runs upward, on the device."""
    across, down = state.mapping.page_scale
    return across < 0, down < 0


def axes_reversed(state: RecordingState) -> tuple[bool, bool]:
    """Whether logical x runs leftward, and logical y upward, on the device: through the world, then the page."""
    across, down = page_reversed(state)
    return across != (state.mapping.world[0] < 0), down != (state.mapping.world[3] < 0)


def shape_box(state: RecordingState, a) -> tuple[Rect, Rect | None]:
    """A shape's logical box, and the box its record holds.

    In GM_COMPATIBLE both have their edges in device order, but under
    rotation or shear only the record's. Those go to 28.4 device units and
    back, the far ones moved in by a pixel. A shape less than a pixel wide
    or high has no record. It still counts in the bounds if it is drawn.
    """
    left, top, right, bottom = (a[key] for key in ("left", "top", "right", "bottom"))
    if state.mapping.graphics_mode != GM_COMPATIBLE:
        return (left, top, right, bottom), (left, top, right, bottom)
    if not state.mapping.rotated:
        across, down = axes_reversed(state)
        left, right = sorted((left, right), reverse=across)
        top, bottom = sorted((top, bottom), reverse=down)
    near, far = (wrapped_point(point) for point in state.mapping.fixed_points(((left, top), (right, bottom))))
    x0, y0, x1, y1 = box_around((near, far))  # They are out of order if they wrapped.
    near, far = (x0, y0), (x1 - 16, y1 - 16)
    if far[0] < near[0] or far[1] < near[1]:
        return (left, top, right, bottom), None
    logical = state.mapping.fixed_logical_point
    return (left, top, right, bottom), (*logical(*near), *logical(*far))


def stroked_box(state: RecordingState, box: Rect | None, *, frame: bool = False, fixed_points=()) -> Rect | None:
    """A figure's device box, as a stroke reaches past it.

    A wide stroke reaches its 28.4 extent past the figure, here the device
    box with any exact 28.4 points; the low edges round down and the high
    edges up. A figure that only joins the open path has no box yet, and
    one that GDI fails to stroke has none at all.
    """
    if (box is None and not fixed_points) or state.recording_path:
        return None
    reach = state.extent(frame=frame)
    corners = [*fixed_points]
    if box is not None:
        corners += [(box[0] * 16, box[1] * 16), (box[2] * 16, box[3] * 16)]
    if reach == (0, 0):
        if not fixed_points:
            return box
        return united(box, box_around((x >> 4, y >> 4) for x, y in fixed_points))
    wide = widened_box(box_around(corners), reach)
    return wide and (wide[0] >> 4, wide[1] >> 4, -(-wide[2] >> 4), -(-wide[3] >> 4))


def strokes_wide(state: RecordingState) -> bool:
    """Whether lines reach past their figure. A path's are measured before the pen strokes them."""
    return not state.recording_path and state.wide_pen


def line_start(state: RecordingState, *, line=False) -> tuple[tuple, tuple, tuple]:
    """The current position for a *To call's bounds: logical points, exact
    28.4 points, then device pixels.

    The line starts from the device point drawing last left, if that still
    holds, even when the transform has changed since: for a wide pen the
    exact point, for a one-pixel pen or a path the pixels it lies across.
    A plain ``line`` starts from the logical point instead, but not after a
    figure that PolyDraw closed: there the device point is the figure's first.
    """
    logical, device = state.current.logical, state.current.device
    plain = line and logical is not None and state.plain_line
    if device is None or (plain and device == state.mapping.figure_point(*logical)):
        return (logical,), (), ()
    if strokes_wide(state):
        return (), (device,), ()
    left, top, right, bottom = pixels_across((device,))
    return (), (), ((left, top), (right, bottom))


def line_box(state: RecordingState, points, start=((), (), ())) -> Rect | None:
    """The stroked device box of lines or curves through logical points.

    ``start`` is what ``line_start`` gives of the current position. In
    GM_ADVANCED a wide stroke reaches out from the exact 28.4 points.
    """
    logical, exact, pixels = start
    points = (*logical, *points)
    if strokes_wide(state) and state.mapping.graphics_mode == GM_ADVANCED:
        exact += tuple(wrapped_point(point) for point in state.mapping.fixed_points(points))
        return stroked_box(state, box_around(pixels), fixed_points=exact)
    box = path_box(state, points)
    if pixels:
        box = united(box, box_around(pixels))
    return stroked_box(state, box, fixed_points=exact)


def clipped_box(state: RecordingState, box: Rect | None) -> Rect | None:
    """Record bounds are clipped like the header's."""
    for clip in (state.clip_box, state.meta_box):
        if box is not None and clip is not None:
            box = common_box(box, clip)
    return box and tuple(map(int32, box))
