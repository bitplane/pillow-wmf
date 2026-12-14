"""A pen object with GDI+'s defaults in place of its absent and refused fields."""

from dataclasses import dataclass

from ..numeric import float32
from .constants import DashCap, LineCap, LineJoin, LineStyle, PenAlignment, UnitType
from .pens import Pen
from .single import IDENTITY, Matrix, add, device_length, f32
from .validation import compound_used, dash_pattern_used

PATTERNS = {
    LineStyle.DASH: (3.0, 1.0),
    LineStyle.DOT: (1.0, 1.0),
    LineStyle.DASH_DOT: (3.0, 1.0, 1.0, 1.0),
    LineStyle.DASH_DOT_DOT: (3.0, 1.0, 1.0, 1.0, 1.0, 1.0),
}
ANCHOR = LineCap.ANCHOR_MASK
# The width in pixels up to which a stroke is one pixel wide, and the least width that measures assume.
HAIRLINE = 1.5
LEAST_REACH = float32(1.42)


@dataclass(frozen=True)
class PenStyle:
    """Lengths are in ``unit``, dashes in pen widths. Caps may hold values that GDI+ does not know."""

    width: float
    unit: int = UnitType.WORLD
    transform: Matrix = IDENTITY
    start_cap: int = LineCap.FLAT
    end_cap: int = LineCap.FLAT
    dash_cap: int = DashCap.FLAT
    join: int = LineJoin.MITER
    miter_limit: float = 10.0
    dashed: bool = False
    dashes: tuple[float, ...] = ()
    dash_offset: float = 0.0
    inset: bool = False
    centered: bool = True
    compound: tuple[float, ...] = ()
    custom_caps: bool = False

    @classmethod
    def of(cls, pen: Pen) -> "PenStyle":
        def given(value, default):
            return default if value is None else value

        style = given(pen.line_style, LineStyle.SOLID)
        # A custom style without a pattern has no dashes, but is not solid either.
        dashes, dashed = PATTERNS.get(style, ()), style in PATTERNS or style == LineStyle.CUSTOM
        if dash_pattern_used(pen):
            dashes, dashed = pen.dash_pattern, True
        alignment = given(pen.alignment, PenAlignment.CENTER)
        return cls(
            pen.width if pen.width >= 0 else 1.0,
            pen.unit,
            Matrix(*pen.transform).linear() if pen.transform else IDENTITY,
            given(pen.start_cap, LineCap.FLAT),
            given(pen.end_cap, LineCap.FLAT),
            given(pen.dash_cap, DashCap.FLAT),
            given(pen.join, LineJoin.MITER),
            given(pen.miter_limit, 10.0),
            dashed,
            tuple(dashes),
            given(pen.dash_offset, 0.0),
            alignment == PenAlignment.INSET,
            alignment == PenAlignment.CENTER,
            pen.compound if compound_used(pen) else (),
            any(
                kind == LineCap.CUSTOM and cap is not None
                for kind, cap in ((pen.start_cap, pen.custom_start_cap), (pen.end_cap, pen.custom_end_cap))
            ),
        )

    @property
    def world(self) -> bool:
        return self.unit == UnitType.WORLD

    @property
    def anchored(self) -> bool:
        """Whether either end of a line has an anchor or a custom cap."""
        return bool((self.start_cap | self.end_cap) & ANCHOR)

    @property
    def plain_caps(self) -> bool:
        return not (self.start_cap | self.end_cap | self.dash_cap) & ANCHOR

    def hairline(self, matrix: Matrix, dpi: float) -> bool:
        """Whether lines are one pixel wide. The pen's own transform does not count."""
        width = self.width
        if not self.world:
            width = device_length(width, self.unit, dpi)
        elif matrix.kind <= 1:
            pass
        elif matrix.simple:
            width = f32(max(abs(matrix.m11), abs(matrix.m22)) * width)
        else:
            width = f32(matrix.axes()[0] * width)
        return width <= HAIRLINE

    def reach(self, matrix: Matrix, dpi: float, count: int) -> float:
        """How far GDI+ expects a stroke to extend from a path of ``count`` points, in pixels."""
        width = device_length(self.width, self.unit, dpi)
        if self.world:
            major, minor = (self.transform @ matrix if self.transform.kind else matrix).axes()
            width = f32(major * self.width) if f32(self.width * minor) >= LEAST_REACH else LEAST_REACH
        reach = width
        for cap, extra in (self.start_cap, 1.0), (self.end_cap, 2.0):
            if cap & ANCHOR:
                reach = max(reach, add(add(add(width, extra), width), extra))
        if count > 2:
            joined = 0.5
            if self.dashed or not self.plain_caps or not self.hairline(matrix, dpi):
                miter = self.join in (LineJoin.MITER, LineJoin.MITER_CLIPPED)
                joined = f32(f32(self.miter_limit * width) if miter else width)
                if self.centered:
                    joined = f32(joined * 0.5)
            reach = max(reach, joined)
        return reach
