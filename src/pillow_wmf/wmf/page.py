"""The page that a WMF without usable placeable bounds draws on, read from its first records.

Such a file has no size, but its window extent says what shape it is, or the
clipboard gives a size with it. Nothing here raises: damaged records end the
search, and are reported when they play.
"""

import struct
from copy import copy
from dataclasses import dataclass, field
from math import sqrt

from ..constants import MM_ANISOTROPIC, MM_ISOTROPIC, MM_TEXT
from ..mapping import REFERENCE_DEVICE, UNITS_PER_INCH, Mapping
from ..placement import Placement
from .binary import Limits
from .constants import RecordType
from .fixed import (
    OffsetViewportOrg,
    RestoreDC,
    SaveDC,
    ScaleViewportExt,
    ScaleWindowExt,
    SetMapMode,
    SetViewportExt,
    SetViewportOrg,
    SetWindowExt,
)
from .records import decode_record, dispatched_kind

# How much of a file is searched. Real files state their page in the first few hundred bytes.
PREFIX_BYTES = 1 << 16
# The longer side of a picture of which only the shape is known.
LONGER_SIDE = 1024

PAGE_KINDS = frozenset(
    record.kind
    for record in (
        OffsetViewportOrg,
        RestoreDC,
        SaveDC,
        ScaleViewportExt,
        ScaleWindowExt,
        SetMapMode,
        SetViewportExt,
        SetViewportOrg,
        SetWindowExt,
    )
)
DRAWING_KINDS = frozenset(
    {
        RecordType.ARC,
        RecordType.BITBLT,
        RecordType.CHORD,
        RecordType.DIBBITBLT,
        RecordType.DIBSTRETCHBLT,
        RecordType.ELLIPSE,
        RecordType.EXTFLOODFILL,
        RecordType.EXTTEXTOUT,
        RecordType.FILLREGION,
        RecordType.FLOODFILL,
        RecordType.FRAMEREGION,
        RecordType.INVERTREGION,
        RecordType.LINETO,
        RecordType.PAINTREGION,
        RecordType.PATBLT,
        RecordType.PIE,
        RecordType.POLYGON,
        RecordType.POLYLINE,
        RecordType.POLYPOLYGON,
        RecordType.RECTANGLE,
        RecordType.ROUNDRECT,
        RecordType.SETDIBTODEV,
        RecordType.SETPIXEL,
        RecordType.STRETCHBLT,
        RecordType.STRETCHDIB,
        RecordType.TEXTOUT,
    }
)


@dataclass(frozen=True)
class Page:
    """The default ``size`` of a picture in pixels, and its ``dpi`` where the map mode has real units.

    GDI draws such units at the resolution of the device, whatever the size of
    the canvas is.
    """

    size: tuple[int, int]
    dpi: tuple[int, int] | None = None


@dataclass(frozen=True)
class MetafilePict:
    """METAFILEPICT: the mapping mode that a program is to set before it plays a WMF, and the size of the picture.

    The size is in the units of the mode. MM_ISOTROPIC and MM_ANISOTROPIC have
    none, so there it is a suggestion in 0.01 mm, or if negative only a shape.
    """

    mode: int
    width: int
    height: int

    def page(self, max_pixels: int) -> Placement | Page | None:
        """The real size of the picture, or its size in pixels; None if a side is zero, which suggests nothing."""
        width, height = abs(self.width), abs(self.height)
        if not (width and height):
            return None
        if self.mode in (MM_ISOTROPIC, MM_ANISOTROPIC):
            if self.width < 0 or self.height < 0:
                return Page(shaped(width, height, max_pixels))
            size = max(1, width * 72 // 2540), max(1, height * 72 // 2540)
            if size[0] * size[1] > max_pixels:
                size = shaped(width, height, max_pixels)
            return Placement((0, 0, width, height), 2540, size)
        if self.mode == MM_TEXT:
            size, dpi = (width, height), None
        else:
            dpi = REFERENCE_DEVICE.dpi
            units = UNITS_PER_INCH[self.mode]
            size = max(1, round(width * dpi[0] / units)), max(1, round(height * dpi[1] / units))
        return Page(size, dpi) if size[0] * size[1] <= max_pixels else Page(shaped(width, height, max_pixels))


@dataclass
class _State:
    """What one save level says about the page."""

    # The viewport stands for the canvas until the file sets it.
    mapping: Mapping = field(
        default_factory=lambda: Mapping(window_extent=(LONGER_SIDE,) * 2, viewport_extent=(LONGER_SIDE,) * 2)
    )
    # The last window extent set. Map modes with units of their own ignore it, but files still state it.
    window: tuple[int, int] | None = None
    # Whether the viewport is a number of pixels, rather than all of the canvas.
    fixed: bool = False

    def saved(self) -> "_State":
        return _State(copy(self.mapping), self.window, self.fixed)

    def apply(self, record) -> None:
        mapping = self.mapping
        if isinstance(record, SetMapMode):
            if mapping.set_mode(record.mode):
                self.fixed = self.fixed or record.mode != MM_ANISOTROPIC
        elif isinstance(record, SetWindowExt):
            mapping.set_extent(window=True, x=record.x, y=record.y)
            if record.x and record.y:
                self.window = record.x, record.y
        elif isinstance(record, SetViewportExt):
            mapping.set_extent(window=False, x=record.x, y=record.y)
            self.fixed = self.fixed or bool(record.x and record.y)
        elif isinstance(record, SetViewportOrg):
            mapping.set_origin(window=False, x=record.x, y=record.y)
        elif isinstance(record, OffsetViewportOrg):
            mapping.offset_origin(window=False, x=record.x, y=record.y)
        elif isinstance(record, ScaleWindowExt | ScaleViewportExt):
            window = isinstance(record, ScaleWindowExt)
            scaled = mapping.scale_extent(
                window=window,
                xn=record.x_numerator,
                xd=record.x_denominator,
                yn=record.y_numerator,
                yd=record.y_denominator,
            )
            if scaled and window and self.window:
                self.window = mapping.window_extent

    def page(self, max_pixels: int) -> Page:
        windows, viewports = self.mapping.extents
        if self.fixed:
            size = tuple(
                _reach(origin, extent * viewport / window)
                for origin, extent, viewport, window in zip(
                    self.mapping.viewport_origin, self.window, viewports, windows, strict=True
                )
            )
            if size[0] * size[1] <= max_pixels:
                real = self.mapping.mode in UNITS_PER_INCH and self.mapping.mode != MM_ISOTROPIC
                return Page(size, REFERENCE_DEVICE.dpi if real else None)
            return Page(shaped(*size, max_pixels))
        # The canvas on which the window's units are square.
        return Page(shaped(*(abs(w / v) for w, v in zip(windows, viewports, strict=True)), max_pixels))


def _reach(origin: int, extent: float) -> int:
    """How long a side of the canvas shows all of a viewport, with the margin before it repeated after it."""
    low, high = sorted((origin, origin + extent))
    return max(1, round(high + max(low, 0) if high > 0 else high - low))


def shaped(width: float, height: float, max_pixels: int) -> tuple[int, int]:
    """The size of a picture of the shape given, its longer side ``LONGER_SIDE`` unless that is too many pixels."""
    scale = LONGER_SIDE / max(width, height)
    if width * height * scale * scale > max_pixels:
        scale = sqrt(max_pixels / (width * height))
        return max(1, int(width * scale)), max(1, int(height * scale))
    return max(1, round(width * scale)), max(1, round(height * scale))


def records(source: bytes):
    """The type and payload of each whole record in the start of a WMF, given without its placeable header."""
    offset = struct.calcsize("<HHHIHIH")
    while offset + 6 <= len(source):
        size, function = struct.unpack_from("<IH", source, offset)
        kind = dispatched_kind(function)
        end = offset + size * 2
        if size < 3 or end > len(source) or kind == RecordType.EOF:
            return
        yield kind, function, source[offset + 6 : end]
        offset = end


def find_page(source: bytes, max_pixels: int, map_mode: int | None = None) -> Page | None:
    """The page that the start of a WMF sets for its picture, or None if it sets no window extent.

    The clipboard can give the ``map_mode`` that it starts in.

    It is the one in force when drawing starts, or else the first one that
    something is drawn on. A page set after SaveDC counts only if none is set
    outside: programs put a picture in another one that way.
    """
    limits = Limits()
    state, levels = _State(), []
    if map_mode not in (None, MM_ISOTROPIC):
        # MM_ISOTROPIC starts with all of the canvas, which has the shape of the window then.
        state.apply(SetMapMode(map_mode))
    # The outermost save level with a window extent.
    outermost = None
    for kind, function, payload in records(source):
        if kind in DRAWING_KINDS and outermost is not None:
            break
        if kind not in PAGE_KINDS:
            continue
        record = decode_record(function, payload, limits)
        if isinstance(record, SaveDC):
            levels.append(state.saved())
        elif isinstance(record, RestoreDC):
            level = record.saved_dc if record.saved_dc > 0 else len(levels) + record.saved_dc + 1
            if record.saved_dc and 1 <= level <= len(levels):
                state = levels[level - 1]
                del levels[level - 1 :]
                if outermost is not None and outermost > len(levels):
                    outermost = None
        else:
            state.apply(record)
            if outermost is None and state.window:
                outermost = len(levels)
    if outermost is None:
        return None
    return [*levels, state][outermost].page(max_pixels)
