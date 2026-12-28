"""What drawing one picture may cost in points, source pixels and painted pixels, charged as the work is done."""

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from .binary import ResourceLimitError
from .limits import (
    BITMAP_WORK_FACTOR,
    CANVAS_WORK,
    DEFAULT_MAX_BITMAP_PIXELS,
    DEFAULT_MAX_GEOMETRY_POINTS,
    DEFAULT_MAX_PAINTED_PIXELS,
    FILE_SHARE,
    KEPT_BYTES,
    KEPT_ENTRY,
    KEPT_POINTS,
    PAINTED_PIXEL_WORK,
    PICTURE_SHARE,
    POINT_WORK,
    RECORD_SHARE,
    SAVED_STATE_BYTES,
    Limits,
)

_active_budget = ContextVar("geometry_budget", default=None)
_results = ContextVar("results", default=None)


@dataclass
class WorkClock:
    """The time that all drawing of a picture may take, in units of about 10 nanoseconds.

    Each allowance of a ``GeometryBudget`` bounds one kind of work. Budgets that share
    a clock also count every kind of it here, so that using most of each one in turn
    takes no longer than using all of one.
    """

    left: int

    def __post_init__(self):
        self._allowance = self.left

    def grow(self, size: int) -> None:
        """Allow the time that a file of this many bytes may take besides."""
        self.left += self._allowance * size // FILE_SHARE

    def spend(self, units: int) -> None:
        if units > self.left:
            raise ResourceLimitError("Work limit exceeded")
        self.left -= units


class Recent:
    """What a picture has worked out from its outlines, for when it draws them again: the last results, as many as fit."""

    def __init__(self, room: int = KEPT_POINTS):
        self._results: OrderedDict = OrderedDict()
        self._most, self._room = room // 2, room

    def get(self, key, make, size):
        """The result for a key, which has to be all that it depends on."""
        if key in self._results:
            self._results.move_to_end(key)
            return self._results[key][0]
        result = make()
        taken = KEPT_ENTRY + size(result)
        if taken <= self._most:
            self._results[key] = result, taken
            self._room -= taken
            while self._room < 0:
                self._room += self._results.popitem(last=False)[1][1]
        return result


@dataclass
class GeometryBudget:
    """Cumulative allowances owned by one raster context: generated points, source pixels read and pixels painted.

    ``at_once`` is how many points one operation may generate, or None for as many as there are, and
    ``memory`` how many bytes it may keep meanwhile.
    """

    remaining: int
    bitmap_work: int = BITMAP_WORK_FACTOR * DEFAULT_MAX_BITMAP_PIXELS
    painting: int = DEFAULT_MAX_PAINTED_PIXELS
    clock: WorkClock | None = None
    at_once: int | None = None
    memory: int | None = None
    recent: Recent = field(default_factory=Recent, repr=False, compare=False)

    def __post_init__(self):
        if self.remaining < 0:
            raise ValueError("Geometry point limit must be nonnegative")
        if self.painting < 0:
            raise ValueError("Painted pixel limit must be nonnegative")
        self._allowances = self.remaining, self.bitmap_work, self.painting, self.at_once
        self._generated = 0

    @classmethod
    def within(cls, limits: Limits, width: int, height: int) -> "GeometryBudget":
        """What drawing a picture of this size may cost."""
        budget = cls.for_picture(
            width, height, limits.max_geometry_points, limits.max_bitmap_pixels, limits.max_painted_pixels
        )
        budget.memory = limits.memory
        return budget

    @classmethod
    def for_picture(cls, width: int, height: int, points: int, bitmap_pixels: int, painted: int) -> "GeometryBudget":
        """What drawing a picture of this size may cost, by the limits for a small one.

        A larger one may cost more, except for the memory that one operation takes.
        """
        size = width * height
        return cls(
            points + points * size // PICTURE_SHARE,
            BITMAP_WORK_FACTOR * bitmap_pixels + CANVAS_WORK * size,
            painted + painted * size // PICTURE_SHARE,
            at_once=points,
        )

    def grow(self, size: int) -> None:
        """Allow what a file of this many bytes may cost besides. The clock, which others may share, grows by itself."""
        points, work, painting, at_once = self._allowances
        self.remaining += points * size // FILE_SHARE
        self.bitmap_work += work * size // FILE_SHARE
        self.painting += painting * size // FILE_SHARE
        if at_once is not None:
            self.at_once += at_once * size // RECORD_SHARE

    def activate(self) -> "Activation":
        """Charge what is done meanwhile to this budget, in a ``with`` statement."""
        return Activation(self)

    def keep(self, clips: int, states: int = 0) -> None:
        """Check how many bytes so many saved states take, and the clips in them.

        A few bytes of a file could otherwise keep another copy of a large region for each level.
        """
        if self.at_once is not None and clips > KEPT_BYTES * self.at_once:
            raise ResourceLimitError("Saved clip limit exceeded")
        self.hold(clips + SAVED_STATE_BYTES * states)

    def hold(self, size: int) -> None:
        """Check about how many bytes something takes that is in memory all at once."""
        if self.memory is not None and size > self.memory:
            raise ResourceLimitError("Memory limit exceeded, which a larger max_bytes raises")

    def affords(self, points: int) -> bool:
        """Whether so many more points can be generated, and in the time that is left."""
        at_once = self.at_once is None or self._generated + points <= self.at_once
        return points <= self.remaining and at_once and (self.clock is None or points * POINT_WORK <= self.clock.left)

    def generate(self, points: int) -> None:
        self._generated += points
        if points > self.remaining or (self.at_once is not None and self._generated > self.at_once):
            raise ResourceLimitError("Generated geometry point limit exceeded")
        self.remaining -= points


class Activation:
    """``GeometryBudget.activate``: each call enters two or three of them, so it is no generator."""

    __slots__ = ("_budget", "_token")

    def __init__(self, budget: GeometryBudget):
        self._budget = budget

    def __enter__(self) -> None:
        if _active_budget.get() is not self._budget:
            self._budget._generated = 0
        self._token = _active_budget.set(self._budget)

    def __exit__(self, *error) -> None:
        _active_budget.reset(self._token)


def recall(key, make, size):
    """What ``make`` gives, or gave the last time that the picture asked for this key.

    ``size`` says how many points and runs the key and the result have.
    """
    budget = _active_budget.get()
    recent = _results.get() if budget is None else budget.recent
    return make() if recent is None else recent.get(key, make, size)


@contextmanager
def recalling(recent: Recent):
    """Have ``recall`` go by these results where no budget, which has its own, is active."""
    token = _results.set(recent)
    try:
        yield
    finally:
        _results.reset(token)


def charge_geometry_points(count=1):
    """Charge before generating vertices, including copies used by strokes.

    Scoped context state lets low-level curve and pen helpers share the same
    allowance without attaching mutable render state to immutable paths.
    Standalone helpers retain their per-curve limit.
    """
    budget = _active_budget.get()
    if budget is not None:
        budget.generate(count)
        if budget.clock is not None:
            budget.clock.spend(count * POINT_WORK)


def affords_geometry(count: int) -> bool:
    """Whether ``charge_geometry_points`` would let so many pass, for a caller that can do with fewer."""
    budget = _active_budget.get()
    return budget is None or budget.affords(count)


def hold_memory(size: int) -> None:
    """Check about how many bytes something takes before it is made, or while it grows.

    Most records are drawn in memory of a few times their size, but the points
    and characters of some take hundreds of times as much.
    """
    budget = _active_budget.get()
    if budget is not None:
        budget.hold(size)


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


def charge_canvas(pixels: int) -> None:
    """Charge for a canvas in lists, which has all of its pixels in memory at once: 8 bytes for each even where it is empty."""
    hold_memory(8 * pixels)
    charge_bitmap_work(pixels)


@contextmanager
def bounded_geometry():
    """Charge the active allowance, or a default one for a caller that has none."""
    if _active_budget.get() is not None:
        yield
    else:
        with GeometryBudget(DEFAULT_MAX_GEOMETRY_POINTS).activate():
            yield
