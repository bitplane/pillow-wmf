"""The calls of a WMF on a page with finer units than its own."""

from dataclasses import replace

from ..gdi import Call
from ..objects import RegionGeometry
from ..raster_state import TextState

# What calls count in logical units. A source is only in them if it is the picture itself.
_PLACES = frozenset(
    [
        "x",
        "y",
        "left",
        "top",
        "right",
        "bottom",
        "width",
        "height",
        "start_x",
        "start_y",
        "end_x",
        "end_y",
        "ellipse_width",
        "ellipse_height",
        "extra",
        "break_extra",
    ]
)
_SOURCES = frozenset(("src_x", "src_y", "src_width", "src_height"))
SCALED = _PLACES | _SOURCES
# The mapping keeps the page in its own units.
_PAGE = frozenset(
    (
        "set_window_origin",
        "set_window_extent",
        "offset_window_origin",
        "scale_window_extent",
        "set_viewport_origin",
        "set_viewport_extent",
        "offset_viewport_origin",
        "scale_viewport_extent",
    )
)


def refined(call: Call, fineness: int) -> dict:
    """The arguments of a call with ``fineness`` units for each of its own."""
    name, a = call.name, call.kwargs
    if fineness == 1 or name in _PAGE:
        return a
    places = _PLACES
    if name == "set_dib_to_device":  # Its size is in pixels.
        places = places - {"width", "height"}
    elif "src_x" in a and a["source"] is None:
        places = SCALED
    a = {key: value * fineness if key in places else value for key, value in a.items()}
    if "points" in a:
        a["points"] = _scaled(a["points"], fineness)
    if "polygons" in a:
        a["polygons"] = tuple(_scaled(points, fineness) for points in a["polygons"])
    if a.get("rectangle"):
        a["rectangle"] = tuple(value * fineness for value in a["rectangle"])
    if a.get("advances"):
        a["advances"] = tuple(value * fineness for value in a["advances"])
    if name == "create_font":
        font = a["font"]
        font = font.to_gdi(name) if hasattr(font, "to_gdi") else font
        a["font"] = replace(font, height=font.height * fineness, width=font.width * fineness)
    return a


def refined_point(point, fineness: int):
    return point and (point[0] * fineness, point[1] * fineness)


def coarser(values, fineness: int) -> tuple:
    """What a refined call has, in the units of the WMF."""
    return tuple(value // fineness for value in values)


def coarser_text(texts: TextState, fineness: int, *, font: bool) -> TextState:
    """What refined calls set for text, in the units of the WMF. The ``font`` is only refined if a call made it."""
    count, extra = texts.justification
    request = texts.font
    if font and request is not None:
        request = replace(request, height=request.height // fineness, width=request.width // fineness)
    extras = {"character_extra": texts.character_extra // fineness, "justification": (count, extra // fineness)}
    return replace(texts, font=request, **extras)


def refined_region(geometry: RegionGeometry, fineness: int) -> RegionGeometry:
    """A region that is drawn, which is in logical units. As the clip region it is in pixels."""
    if fineness == 1:
        return geometry
    return RegionGeometry(tuple(tuple(value * fineness for value in r) for r in geometry.rectangles))


def _scaled(points, fineness) -> tuple[tuple[int, int], ...]:
    return tuple((x * fineness, y * fineness) for x, y in points)
