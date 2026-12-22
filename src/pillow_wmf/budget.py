"""What drawing one picture may cost in points, source pixels and painted pixels, charged as the work is done."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from .binary import ResourceLimitError
from .limits import (
    BITMAP_WORK_FACTOR,
    DEFAULT_MAX_BITMAP_PIXELS,
    DEFAULT_MAX_GEOMETRY_POINTS,
    DEFAULT_MAX_PAINTED_PIXELS,
    PAINTED_PIXEL_WORK,
    POINT_WORK,
)

_active_budget = ContextVar("geometry_budget", default=None)


@dataclass
class WorkClock:
    """The time that all drawing of a picture may take, in units of about 10 nanoseconds.

    Each allowance of a ``GeometryBudget`` bounds one kind of work. Budgets that share
    a clock also count every kind of it here, so that using most of each one in turn
    takes no longer than using all of one.
    """

    left: int

    def spend(self, units: int) -> None:
        if units > self.left:
            raise ResourceLimitError("Work limit exceeded")
        self.left -= units


@dataclass
class GeometryBudget:
    """Cumulative allowances owned by one raster context: generated points, source pixels read and pixels painted."""

    remaining: int
    bitmap_work: int = BITMAP_WORK_FACTOR * DEFAULT_MAX_BITMAP_PIXELS
    painting: int = DEFAULT_MAX_PAINTED_PIXELS
    clock: WorkClock | None = None

    def __post_init__(self):
        if self.remaining < 0:
            raise ValueError("Geometry point limit must be nonnegative")
        if self.painting < 0:
            raise ValueError("Painted pixel limit must be nonnegative")

    @contextmanager
    def activate(self):
        token = _active_budget.set(self)
        try:
            yield
        finally:
            _active_budget.reset(token)


def charge_geometry_points(count=1):
    """Charge before generating vertices, including copies used by strokes.

    Scoped context state lets low-level curve and pen helpers share the same
    allowance without attaching mutable render state to immutable paths.
    Standalone helpers retain their per-curve limit.
    """
    budget = _active_budget.get()
    if budget is not None:
        if count > budget.remaining:
            raise ResourceLimitError("Generated geometry point limit exceeded")
        budget.remaining -= count
        if budget.clock is not None:
            budget.clock.spend(count * POINT_WORK)


def charge_bitmap_work(units: int):
    """Charge reading source pixels: one unit to decode a pixel, more to filter it.

    A few bytes can declare or compress to millions of pixels, which a
    file can then transfer again and again.
    """
    budget = _active_budget.get()
    if budget is not None:
        if units > budget.bitmap_work:
            raise ResourceLimitError("Bitmap work limit exceeded")
        budget.bitmap_work -= units
        if budget.clock is not None:
            budget.clock.spend(units)


def charge_painting(pixels: int):
    """Charge a row of pixels before visiting each of them.

    A short record can cover the whole surface, and a short header ask for
    a very large one.
    """
    budget = _active_budget.get()
    if budget is not None:
        if pixels > budget.painting:
            raise ResourceLimitError("Painted pixel limit exceeded")
        budget.painting -= pixels
        if budget.clock is not None:
            budget.clock.spend(pixels * PAINTED_PIXEL_WORK)


@contextmanager
def bounded_geometry():
    """Charge the active allowance, or a default one for a caller that has none."""
    if _active_budget.get() is not None:
        yield
    else:
        with GeometryBudget(DEFAULT_MAX_GEOMETRY_POINTS).activate():
            yield
