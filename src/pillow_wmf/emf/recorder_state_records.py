"""The EMF records of the calls that change the state of a device context."""

from math import isfinite

from ..constants import ETO_RTLREADING, MM_ANISOTROPIC, MM_TEXT, TA_CENTER, TA_RTLREADING
from ..mapping import IDENTITY_TRANSFORM
from ..numeric import float32
from ..text_layout import TextAlignment
from ..world import MWT_IDENTITY, MWT_SET
from . import fixed


def dword(value: int) -> int:
    """A mode as its record holds it, in 32 bits without a sign."""
    return value & 0xFFFFFFFF


def _matrix(a) -> tuple[float, ...]:
    return tuple(float32(a[key]) for key in ("m11", "m12", "m21", "m22", "dx", "dy"))


def _record_world(a, state) -> list:
    """SetWorldTransform, and MWT_SET as well, are written both ways, one after the other."""
    return [fixed.SetWorldTransform(*_matrix(a)), fixed.ModifyWorldTransform(*_matrix(a), MWT_SET)]


def shifted_origin(state) -> fixed.SetWindowOrgEx:
    """The window's origin, as it is written."""
    x, y = state.mapping.window_origin
    return fixed.SetWindowOrgEx(x + state.mirror_shift, y)


def shifted_viewport(state) -> fixed.SetViewportOrgEx:
    """The viewport's origin, as it is written."""
    x, y = state.mapping.viewport_origin
    return fixed.SetViewportOrgEx(x + state.edge_shift, y)


def written_reading(state, options: int = 0) -> tuple[int, int]:
    """The alignment and options of a text as they are written.

    A right-to-left layout exchanges the edges to align with and the two
    reading orders, but playback does neither.
    """
    flags = dword(state.text_state.alignment)
    if not state.mapping.rtl:
        return flags, options
    alignment = TextAlignment.read(flags, rtl=True).mirrored(True)
    leftward = alignment.reading or options & ETO_RTLREADING
    flags = flags & ~(TA_CENTER | TA_RTLREADING) | alignment.horizontal | (0 if leftward else TA_RTLREADING)
    return flags, options & ~ETO_RTLREADING


def placed_record(record, state):
    """A record of the page as it is written for a ``page_width``."""
    if isinstance(record, fixed.SetWindowOrgEx):
        return shifted_origin(state)
    if isinstance(record, fixed.SetViewportOrgEx):
        return shifted_viewport(state)
    if isinstance(record, fixed.SetTextAlign):
        state.written_alignment, _ = written_reading(state)
        return fixed.SetTextAlign(state.written_alignment)
    if isinstance(record, fixed.SetMapMode) and not MM_TEXT <= record.mode <= MM_ANISOTROPIC:
        return fixed.SetLayout(state.mapping.layout)  # The call takes a layout off, but not its record.
    return record


def _record_modified_world(a, state) -> list:
    if a["mode"] == MWT_SET:
        return _record_world(a, state)
    matrix = IDENTITY_TRANSFORM if a["mode"] == MWT_IDENTITY else _matrix(a)
    return [fixed.ModifyWorldTransform(*matrix, dword(a["mode"]))]


# What a recording DC writes for the calls that change its state. The others
# have no record: of the text settings, the advances of recorded text hold
# the effect; the arc direction is written before the next arc that depends
# on it; and playback is always in GM_ADVANCED.
STATE_RECORDS = {
    "set_map_mode": lambda a, state: [fixed.SetMapMode(dword(a["mode"]))],
    "set_window_origin": lambda a, state: [fixed.SetWindowOrgEx(*state.mapping.window_origin)],
    "offset_window_origin": lambda a, state: [fixed.SetWindowOrgEx(*state.mapping.window_origin)],
    "set_viewport_origin": lambda a, state: [fixed.SetViewportOrgEx(*state.mapping.viewport_origin)],
    "offset_viewport_origin": lambda a, state: [fixed.SetViewportOrgEx(*state.mapping.viewport_origin)],
    "set_window_extent": lambda a, state: [fixed.SetWindowExtEx(a["x"], a["y"])],
    "set_viewport_extent": lambda a, state: [fixed.SetViewportExtEx(a["x"], a["y"])],
    "scale_window_extent": lambda a, state: [
        fixed.ScaleWindowExtEx(a["x_numerator"], a["x_denominator"], a["y_numerator"], a["y_denominator"])
    ],
    "scale_viewport_extent": lambda a, state: [
        fixed.ScaleViewportExtEx(a["x_numerator"], a["x_denominator"], a["y_numerator"], a["y_denominator"])
    ],
    "set_layout": lambda a, state: [fixed.SetLayout(dword(a["layout"]))],
    "set_world_transform": _record_world,
    "modify_world_transform": _record_modified_world,
    "set_polygon_fill_mode": lambda a, state: [fixed.SetPolyFillMode(dword(a["mode"]))],
    "set_rop2": lambda a, state: [fixed.SetROP2(dword(a["mode"]))],
    "set_stretch_mode": lambda a, state: [fixed.SetStretchBltMode(dword(a["mode"]))],
    "set_background_mode": lambda a, state: [fixed.SetBkMode(dword(a["mode"]))],
    "set_background_color": lambda a, state: [fixed.SetBkColor(dword(a["color"]))],
    "set_text_color": lambda a, state: [fixed.SetTextColor(dword(a["color"]))],
    "set_text_alignment": lambda a, state: [fixed.SetTextAlign(dword(a["alignment"]))],
    # The limit's whole part, in 32 bits; one that is not finite leaves none.
    "set_miter_limit": lambda a, state: [
        fixed.SetMiterLimit(dword(int(limit)) if isfinite(limit := float32(a["limit"])) else 0)
    ],
    "set_brush_origin": lambda a, state: [fixed.SetBrushOrgEx(a["x"], a["y"])],
    "set_color_adjustment": lambda a, state: [
        fixed.SetColorAdjustment(
            24,
            a["flags"],
            a["illuminant"],
            a["red_gamma"],
            a["green_gamma"],
            a["blue_gamma"],
            a["black"],
            a["white"],
            a["contrast"],
            a["brightness"],
            a["colorfulness"],
            a["tint"],
        )
    ],
}
