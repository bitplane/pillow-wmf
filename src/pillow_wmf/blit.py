"""Integer source-transfer geometry and scan selection."""

from dataclasses import dataclass, replace
from functools import reduce

from .budget import charge_bitmap_work

COMBINED_BYTES = 1 << 20  # Of the rows that are combined at once.


@dataclass(frozen=True)
class BlitAxis:
    destination: int
    source: int
    length: int
    step: int = 1

    def samples(self, coordinate, mode):
        return (self.source + (coordinate - self.destination) * self.step,)

    def unlimited(self) -> "BlitAxis":
        return self

    def visible(self, source_limit: int, destination_limit: int) -> tuple[int, int]:
        """Destination interval with in-bounds single samples, for a unit step in either direction."""
        if self.step == 1:
            first = self.destination - self.source
        else:
            first = self.destination + self.source + 1 - source_limit
        return max(0, self.destination, first), min(
            destination_limit, self.destination + self.length, first + source_limit
        )

    def source_range(self, start: int, stop: int) -> range:
        """The samples of ``start`` to ``stop`` for a unit step, in ascending order."""
        first, last = (self.source + (at - self.destination) * self.step for at in (start, stop - 1))
        return range(min(first, last), max(first, last) + 1)

    @classmethod
    def unscaled(cls, destination: int, extent: int, source: int, source_extent: int, limit: int, *, anchor_pixel=True):
        if abs(extent) != abs(source_extent):
            # Callers send scaled transfers to StretchAxis.
            raise ValueError("An unscaled axis needs extents of equal length")
        # Copy/mirror realization addresses pixels, so a negative extent
        # includes the anchor. Unreflected ternary BitBlt uses half-open edges.
        if extent < 0:
            destination += extent + int(anchor_pixel)
        if source_extent < 0:
            source += source_extent + int(anchor_pixel)
        length = abs(source_extent)
        left, right = max(0, -source), min(length, limit - source)
        length = max(0, right - left)
        destination += left
        source += left
        mirrored = (extent < 0) != (source_extent < 0)
        return cls(destination, source + length - 1 if mirrored else source, length, -1 if mirrored else 1)


def clipped_samples(samples, limit: int):
    """The sample positions from zero up to ``limit``, without enumerating a range of them."""
    if not isinstance(samples, range):
        return tuple(value for value in samples if 0 <= value < limit)
    if samples.step > 0:
        return range(max(0, samples.start), max(0, min(limit, samples.stop)))
    return range(min(limit - 1, samples.start), max(-1, samples.stop), -1)


class SampleReducer:
    """Combines the samples a destination pixel covers, bit by bit, as BLACKONWHITE and WHITEONBLACK do.

    Each destination row combines its source rows once, then every pixel
    the run of columns it covers.
    """

    def __init__(self, bitmap, operation):
        self.bitmap, self.operation = bitmap, operation
        self.rows = self.row = None
        self.reduced = {}

    def combined_row(self, rows):
        bitmap, stride = self.bitmap, 3 * self.bitmap.width
        first, last = min(rows[0], rows[-1]), max(rows[0], rows[-1])
        charge_bitmap_work(len(rows) * bitmap.width)
        if len(rows) <= stride:
            lines = (bitmap.run(y, 0, bitmap.width) for y in range(first, last + 1))
        else:
            height = max(stride, COMBINED_BYTES // stride)
            blocks = (bitmap.rows(top, min(top + height, last + 1)) for top in range(first, last + 1, height))
            lines = (
                bytes(reduce(self.operation, set(block[offset::stride])) for offset in range(stride))
                for block in blocks
            )
        return reduce(self.operation, (int.from_bytes(line, "little") for line in lines)).to_bytes(stride, "little")

    def pixel(self, columns, rows):
        if not columns or not rows:
            return None
        if rows != self.rows:
            self.rows, self.row, self.reduced = rows, self.combined_row(rows), {}
        color = self.reduced.get(columns)
        if color is None:
            first, last = min(columns[0], columns[-1]), max(columns[0], columns[-1])
            run = self.row[3 * first : 3 * last + 3]
            color = self.reduced[columns] = tuple(reduce(self.operation, set(run[channel::3])) for channel in range(3))
        return color


@dataclass(frozen=True)
class StretchAxis:
    destination: int
    source: int
    length: int
    source_length: int
    mirrored: bool
    limit: int

    @classmethod
    def create(cls, destination, extent, source, source_extent, limit):
        return cls(
            destination + min(0, extent + 1),
            source + min(0, source_extent + 1),
            abs(extent),
            abs(source_extent),
            (extent < 0) != (source_extent < 0),
            limit,
        )

    def unlimited(self) -> "StretchAxis":
        """The axis for a mask, which is read past the edges of the source too."""
        return replace(self, limit=1 << 30)

    def samples(self, coordinate, mode):
        """Centre-phase DDA; reduction modes accumulate through each chosen scan."""
        if not self.length or not self.source_length:
            return ()
        index = coordinate - self.destination
        if mode == 4 and self.mirrored:
            # HALFTONE reflects the realized output, not the source DDA.
            index = self.length - 1 - index
        last = ((2 * index + 1) * self.source_length) // (2 * self.length)
        if mode == 4 and self.source_length <= self.length:
            # BuildRepData assigns an exact centre tie to the earlier scan.
            last = ((2 * index + 1) * self.source_length - 1) // (2 * self.length)
        if mode == 4 and self.source_length > self.length:
            # HALFTONE's replication path builds the inverse enlargement's
            # run lengths and keeps the final source scan in each run. It is
            # not COLORONCOLOR's centre sample (e.g. 7 -> 5 keeps 0,2,3,5,6).
            # A scan on an exact tie belongs to the earlier run (9 -> 6 keeps 1,2,4,5,7,8).
            last = (2 * (index + 1) * self.source_length - self.length) // (2 * self.length)
            first = (2 * index * self.source_length + self.length) // (2 * self.length)
            # Keep the last available scan of a partially clipped run.
            last = min(last, self.limit - self.source - 1)
            if last < first:
                return ()
        if not 0 <= self.source + last < self.limit:
            return ()  # The scan selected by the DDA must survive source clipping.
        first = last
        if mode in (1, 2) and self.source_length > self.length:
            first = 0 if index == 0 else ((2 * index - 1) * self.source_length) // (2 * self.length) + 1
        values = range(max(0, self.source + first), min(self.limit, self.source + last + 1))
        if self.mirrored and mode != 4:
            low, high = max(0, self.source), min(self.limit, self.source + self.source_length)
            first, stop = max(values.start, low), min(values.stop, high)
            return range(low + high - 1 - first, low + high - 1 - max(first, stop), -1)
        return values

    def run(self, coordinate):
        """All scans of the run that HALFTONE has for a pixel, of which ``samples`` keeps the last one."""
        kept = self.samples(coordinate, 4)
        if not kept or self.source_length <= self.length:
            return kept
        index = coordinate - self.destination
        if self.mirrored:
            index = self.length - 1 - index
        first = (2 * index * self.source_length + self.length) // (2 * self.length)
        return range(max(0, self.source + first), kept[-1] + 1)


class EdgeStretchAxis(StretchAxis):
    """A stretch sampled at each device pixel's leading edge, as a mirrored blend is."""

    def samples(self, coordinate, mode):
        index = coordinate - self.destination
        if not 0 <= index < self.length:
            return ()
        offset = index * self.source_length // self.length
        value = self.source + (self.source_length - 1 - offset if self.mirrored else offset)
        return (value,) if 0 <= value < self.limit else ()
