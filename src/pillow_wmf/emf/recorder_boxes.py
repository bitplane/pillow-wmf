"""The boxes with which a replay, in GM_ADVANCED, draws what calls in GM_COMPATIBLE do."""

from fractions import Fraction

from ..constants import PS_INSIDEFRAME, PS_NULL
from ..mapping import rounded
from .recorder_bounds import box_around
from .recorder_state import RecordingState, Rect

STEPS = 0, 1, -1  # From where GDI takes a position back to, which isn't always the nearest unit.
FINEST = 1 << 14  # So that 32 bits still hold the sum of two coordinates of a WMF.


def finer_page(state: RecordingState) -> int:
    """How many units there have to be in one of the page, a power of two, to place an edge to a sixteenth of a pixel."""
    needed = 1
    while needed < FINEST and max(map(abs, state.mapping.linear_scale)) * 16 > needed:
        needed *= 2
    return needed


def replayed_box(state: RecordingState, a, *, rectangle: bool) -> tuple[Rect | None, bool]:
    """The logical box to record for a shape, and whether the units of the page are fine enough for it.

    The shape has whole pixels as its edges, and leaves out the last of them. A replay goes up to
    the 28.4 position of the recorded edge, but also keeps a wide inside-frame pen within the box,
    and makes a curve no smaller for having no outline. None is for a shape that draws nothing.
    """
    mapping, style = state.mapping, state.pen_object.style
    exact = box_around(mapping.fixed_points(((a["left"], a["top"]), (a["right"], a["bottom"]))))
    x0, y0, x1, y1 = (value + 8 & ~15 for value in exact)
    if x0 == x1 or y0 == y1:
        return None, True
    by_pixels = rectangle and not state.wide_pen  # Drawn from the first pixel at or after each edge.
    if style == PS_NULL and not rectangle:
        if 16 in (x1 - x0, y1 - y0):
            return None, True
        box = x0 - 4, y0 - 4, x1 - 28, y1 - 28
    elif style == PS_INSIDEFRAME and state.wide_pen:
        box = x0, y0, x1, y1
    else:
        box = x0, y0, x1 - 16, y1 - 16
        if by_pixels:  # As near as that goes to where a larger picture has them.
            box = min(x0, exact[0]), min(y0, exact[1]), *box[2:]
    logical = *mapping.fixed_logical_point(*box[:2]), *mapping.fixed_logical_point(*box[2:])
    places, fine = [], True
    drawn = [
        (*mapping.fixed_point(*near), *mapping.fixed_point(*far))
        for near, far in (
            ((logical[0] + step, logical[1] + step), (logical[2] + step, logical[3] + step)) for step in STEPS
        )
    ]
    for value, wanted, *found in zip(logical, box, *drawn, strict=True):
        ranked = [
            (at + 15 >> 4 != wanted + 15 >> 4 if by_pixels else at != wanted, abs(at - wanted), value + step)
            for at, step in zip(found, STEPS, strict=True)
        ]
        missed, _, place = min(ranked, key=lambda rank: rank[:2])
        places.append(place)
        fine = fine and not missed
    return tuple(places), fine


def replayed_corners(state: RecordingState, a, box: Rect, corners) -> tuple[tuple[int, int], bool]:
    """The size of the rounded corners in the recorded ``box`` that has them in the call's, and whether the units do."""
    sizes, fine = [], True
    sides = (a["right"] - a["left"], box[2] - box[0]), (a["bottom"] - a["top"], box[3] - box[1])
    for corner, (given, side), scale in zip(corners, sides, state.mapping.linear_scale, strict=True):
        size = Fraction(abs(corner * side), abs(given))
        sizes.append(rounded(size) or int(bool(corner)))
        fine = fine and abs((sizes[-1] - size) * scale) * 16 <= 1
    return tuple(sizes), fine
