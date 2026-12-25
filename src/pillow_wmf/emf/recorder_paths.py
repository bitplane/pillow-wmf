"""The path that a recording device context builds between BeginPath and EndPath."""

from collections.abc import Callable
from dataclasses import replace

from ..constants import GM_ADVANCED, GM_COMPATIBLE, PS_INSIDEFRAME, PS_NULL
from ..ellipse import BoxFigures, advanced_arc
from ..gdi import Call, InvalidOperation
from ..raster import RasterContext
from ..raster_state import BOX_SHAPES, TEXT_CALLS, DrawingState
from ..stroke import is_hairline
from ..text_preparation import text_path_figures
from .recorder_bounds import shape_box
from .recorder_state import RecordingState, raster_pen


def box_figures(state: RecordingState) -> BoxFigures:
    """The figures of the recording DC as they are drawn, by its transform and arc direction."""
    drawn = DrawingState(replace(state.mapping), arc_direction=state.arc_direction, recording_path=True)
    if state.pen_object.style == PS_NULL and state.mapping.graphics_mode != GM_ADVANCED:
        drawn.pen = replace(drawn.pen, style=PS_NULL)  # It makes the shape a little larger.
    elif state.pen_object.style == PS_INSIDEFRAME:
        drawn.pen = raster_pen(state.pen_object)
    return BoxFigures(drawn)


def arc_to_path(state, a):
    """The arc a metafile DC strokes for ArcTo.

    In GM_COMPATIBLE that is the one Arc draws, until the DC has had a
    world transform. A wide inside-frame pen insets the call's box at its
    corners, as in GM_ADVANCED whatever the mode; one wider than the box
    gives None.
    """
    box, inner = shape_box(state, a)
    width, pen = 0, state.pen_object
    if pen.style == PS_INSIDEFRAME:
        geometric = pen.realize is not None and pen.realize[0] == "ext_create_pen"
        if geometric or not is_hairline(pen.width, state.mapping):
            width, inner = pen.width, box
    if state.mapping.graphics_mode == GM_COMPATIBLE and not width:
        if not state.world_transformed:
            return box_figures(state).compatible_arc(a)
        inner = box
    box, inner = ((*state.mapping.shape_edges(left, right), top, bottom) for left, top, right, bottom in (box, inner))
    return advanced_arc(
        state.mapping,
        inner[0::2] + inner[1::2],
        (a["start_x"], a["start_y"]),
        (a["end_x"], a["end_y"]),
        direction=3 - state.arc_direction if state.mapping.rtl else state.arc_direction,
        inside_frame=width,
        radial_box=box[0::2] + box[1::2],
    )


def path_context(state: RecordingState) -> RasterContext:
    """A raster DC that holds the path of the recording DC, to add to it or widen it as raster does."""
    own = replace(state.snapshot(), pen=raster_pen(state.pen_object))
    return RasterContext.measuring(own)


def follow_path(call: Call, state: RecordingState, text_context: Callable[[RecordingState], RasterContext]) -> None:
    """Add what a call adds to the path of the recording DC.

    In GM_COMPATIBLE, ArcTo builds its figure as in GM_ADVANCED, but from
    its inclusive box, as the recording DC does.
    """
    if call.name in TEXT_CALLS:
        follow_text(call, state, text_context)
        return
    if call.name in BOX_SHAPES and shape_box(state, call.kwargs)[1] is None:
        return  # It records and draws nothing.
    compatible = state.mapping.graphics_mode != GM_ADVANCED
    path = None
    if call.name == "arc_to" and compatible:
        # The figure the recording DC builds: see _record_arc_to.
        path = arc_to_path(state, call.kwargs)
        if path is None:
            return
    try:
        context = path_context(state)
        if path is not None:
            context.stroke_from_position(path)
        else:
            context.invoke(call)
    except InvalidOperation:
        return  # The call failed before changing the path, as natively.
    state.path = context.state.path


def follow_text(call: Call, state: RecordingState, text_context: Callable[[RecordingState], RasterContext]) -> None:
    """Add what text adds to a recording DC's path.

    A recording DC adds no glyph outlines: only the ETO_OPAQUE rectangle
    and, in OPAQUE background mode, the run's background. An empty string
    paints its rectangle instead.
    """
    if not call.kwargs["text"]:
        return
    try:
        layout, rectangle = text_context(state).prepare_text(call.kwargs)
    except InvalidOperation:
        return  # The call failed before changing the path, as natively.
    for figure in text_path_figures(layout, rectangle, call.kwargs.get("options", 0), outlines=False) or ():
        state.path = state.path.added(figure.commands, figure.closed)
