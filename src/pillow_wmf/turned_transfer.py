"""Transfers of a source onto a parallelogram: those of a turned or sheared page, and PlgBlt's."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from functools import cached_property, reduce
from typing import TYPE_CHECKING, Protocol

from PIL import Image, ImageChops

from .bitmap import RGBBitmap
from .budget import charge_painting
from .clip import ClipRegion
from .constants import SRCCOPY
from .halftone import classify_content
from .halftone_alpha import alpha_image
from .halftone_fixup import fixup_bitmap
from .turned_bits import TurnedBits, parallelogram

if TYPE_CHECKING:
    from .raster_paint import RasterPainter

BLACK = bytes(3)
# As a mask, what is not 0 shows.
SHOWN = bytes((0, *(255,) * 255))

Position = tuple[int, int]
Run = tuple[int, int, int]
# Reads a row run: its RGB bytes, and a byte per pixel for how much of it shows, or None if all does.
RowReader = Callable[[int, int, int], tuple[bytes, bytes | None]]


def _box(runs: list[Run]) -> tuple[int, int, int, int]:
    """The box of row runs, which are in order from the top."""
    rows, starts, ends = zip(*runs, strict=True)
    return min(starts), rows[0], max(ends), rows[-1] + 1


def _mask(*parts: bytes | None) -> Image.Image | None:
    """A row's mask of what shows in all the parts, whose bytes are 0 or 255. A part that is None shows everything."""
    images = [Image.frombytes("L", (len(part), 1), part) for part in parts if part is not None]
    return reduce(ImageChops.multiply, images) if images else None


@dataclass(frozen=True)
class Placement:
    """A source rectangle on a 28.4 parallelogram.

    ``corners`` are where its upper-left, upper-right and lower-left corners
    go. ``filled``, it covers the polygon fill of the parallelogram, and a
    pixel whose point is beside the rectangle takes the nearest sample.
    Otherwise, as in PlgBlt, only the pixels whose points are inside get one.
    """

    corners: tuple[Position, Position, Position]
    rectangle: tuple[int, int, int, int]
    filled: bool = True

    @classmethod
    def oriented(cls, corners, rectangle, *, filled=True) -> Placement | None:
        """The placement of a rectangle whose extents may be negative, which mirror it, or None if one is 0."""
        (x, y, width, height), (p0, p1, p2) = rectangle, corners
        if not width or not height:
            return None
        if width < 0:
            x, width = x + width, -width
            p0, p1, p2 = p1, p0, (p2[0] + p1[0] - p0[0], p2[1] + p1[1] - p0[1])
        if height < 0:
            y, height = y + height, -height
            p0, p1, p2 = p2, (p1[0] + p2[0] - p0[0], p1[1] + p2[1] - p0[1]), p0
        return cls((p0, p1, p2), (x, y, width, height), filled)

    @cached_property
    def _sides(self) -> tuple[int, int, int, int, int]:
        """The vectors along the top and down the left side, and their signed area."""
        (x0, y0), (x1, y1), (x2, y2) = self.corners
        ax, ay, bx, by = x1 - x0, y1 - y0, x2 - x0, y2 - y0
        return ax, ay, bx, by, ax * by - ay * bx

    def runs(self, painter: RasterPainter) -> list[Run]:
        """The row runs to visit, none of them empty."""
        if not self._sides[-1]:
            return []
        outline = parallelogram(self.corners)
        if self.filled:
            return [run for run in painter.contour_spans((outline,)) if run[1] < run[2]]
        xs, ys = zip(*outline, strict=True)
        surface = painter.surface
        start, end = max(0, min(xs) // 16), min(surface.width, max(xs) // 16 + 1)
        rows = range(max(0, min(ys) // 16), min(surface.height, max(ys) // 16 + 1))
        return [(y, start, end) for y in rows] if start < end else []

    def visited(self, runs: list[Run]) -> Iterator[Run]:
        """The parts of row runs that get samples. A run is charged whole when it is reached."""
        for y, start, end in runs:
            charge_painting(end - start)
            yield (y, start, end) if self.filled else (y, *self.within(y, start, end))

    def _along(self, y: int, start: int) -> tuple[tuple[int, int], tuple[int, int], int]:
        """How the source position goes along a row from a pixel: for x and y its value there and its step.

        They are multiples of one part of a sample, and the last value is how
        many parts a sample has.
        """
        ax, ay, bx, by, area = self._sides
        if area < 0:
            ax, ay, bx, by, area = -ax, -ay, -bx, -by, -area
        left, top, width, height = self.rectangle
        dx, dy = 16 * start - self.corners[0][0], 16 * y - self.corners[0][1]
        # A coordinate that falls along the row is just below its value at the point.
        across = (dx * by - dy * bx) * width + left * area - (by < 0)
        down = (ax * dy - ay * dx) * height + top * area - (ay > 0)
        return (across, 16 * by * width), (down, -16 * ay * height), area

    def positions(self, y: int, start: int, end: int) -> list[Position]:
        """The source position for each pixel of a row run, also beside the rectangle.

        It is the one that the pixel's integer point falls in, nudged right
        along device x: a point on the edge of a source column or row takes
        the one just to its right.
        """
        (u, right), (v, down), area = self._along(y, start)
        return [((u + i * right) // area, (v + i * down) // area) for i in range(end - start)]

    def within(self, y: int, start: int, end: int) -> tuple[int, int]:
        """The part of a row run whose positions are in the rectangle. If there is none, it ends where it starts."""
        *axes, area = self._along(y, start)
        first, last = 0, end - start
        for (value, step), low, extent in zip(axes, self.rectangle[:2], self.rectangle[2:], strict=True):
            low, high = low * area, (low + extent) * area
            if step < 0:
                value, step, low, high = -value, -step, 1 - high, 1 - low
            if step:
                first, last = max(first, -((value - low) // step)), min(last, -((value - high) // step))
            elif not low <= value < high:
                last = first
        return start + first, start + max(first, last)

    def nearest(self, places: list[Position]) -> list[Position]:
        """The nearest position to each that is in the rectangle."""
        left, top, width, height = self.rectangle
        right, bottom = left + width - 1, top + height - 1
        return [
            (
                left if u < left else right if u > right else u,
                top if v < top else bottom if v > bottom else v,
            )
            for u, v in places
        ]


class TurnedSource(Protocol):
    """What gives the pixels of a parallelogram their colours."""

    def reader(self, placement: Placement, runs: list[Run], clip: ClipRegion) -> RowReader:
        """What reads any part of ``runs`` that the clip shows."""


@dataclass(frozen=True)
class TurnedPicture:
    """The samples of a bitmap."""

    bitmap: RGBBitmap
    # What shows of the samples at some positions, given these and their RGB bytes.
    opacity: Callable[[list[Position], bytes], bytes] | None = None
    # Whether pixels beyond the bitmap are left as they are. Otherwise they get black.
    gaps: bool = False

    def reader(self, placement: Placement, runs: list[Run], clip: ClipRegion) -> RowReader:
        partial = self.gaps and not self.holds(placement.rectangle)

        def read(y, start, end):
            places = placement.positions(y, start, end)
            if placement.filled:
                places = placement.nearest(places)
            colors = self.samples(places)
            opacity = self.opacity(places, colors) if self.opacity is not None else None
            if partial:
                width, height = self.bitmap.width, self.bitmap.height
                there = bytes([255 if 0 <= u < width and 0 <= v < height else 0 for u, v in places])
                opacity = bytes(map(min, opacity, there)) if opacity is not None else there
            return colors, opacity

        return read

    def holds(self, rectangle: tuple[int, int, int, int]) -> bool:
        """Whether a source rectangle stays within the bitmap."""
        left, top, width, height = rectangle
        return left >= 0 and top >= 0 and left + width <= self.bitmap.width and top + height <= self.bitmap.height

    def samples(self, places: list[Position]) -> bytes:
        pixels, width, height = self.bitmap.pixels, self.bitmap.width, self.bitmap.height
        return b"".join(
            [
                pixels[(at := 3 * (v * width + u)) : at + 3] if 0 <= u < width and 0 <= v < height else BLACK
                for u, v in places
            ]
        )


@dataclass(frozen=True)
class SmoothedPicture:
    """A picture whose edges, once turned, are smoothed as HALFTONE does without a stretch.

    ``depth`` is the source's bits per pixel. Only what the clip shows is
    smoothed, and beside the source rectangle the edges meet ``around``.
    """

    picture: TurnedPicture
    depth: int
    around: tuple[int, int, int]

    def reader(self, placement: Placement, runs: list[Run], clip: ClipRegion) -> RowReader:
        visible = [(y, *part) for y, start, end in runs for part in clip.spans(y, start, end)]
        if not visible:
            return self.picture.reader(placement, runs, clip)
        left, top, right, bottom = _box(visible)
        size = columns, rows = right - left, bottom - top
        sample = self.picture.reader(placement, runs, clip)
        samples, there, inside = bytearray(), [], bytearray(columns * rows)
        for y in range(top, bottom):
            charge_painting(columns)
            colors, opacity = sample(y, left, right)
            samples += colors
            there.append(opacity)
            row = (y - top) * columns - left
            start, end = placement.within(y, left, right)
            inside[row + start : row + end] = (opacity or b"\xff" * columns)[start - left : end - left]
        image, shown = Image.frombytes("RGB", size, samples), Image.frombytes("L", size, inside)
        edged = Image.new("RGB", size, self.around)
        edged.paste(image, None, shown)
        turned = RGBBitmap(columns, rows, edged.tobytes())
        if classify_content(turned, 0, 0, columns, rows, depth=self.depth).fixup:
            smooth = fixup_bitmap(turned, 0, 0, columns, rows)
            image.paste(Image.frombytes("RGB", size, smooth.pixels), None, shown)
        data = image.tobytes()

        def read(y, start, end):
            row, opacity = 3 * ((y - top) * columns - left), there[y - top]
            shown = opacity[start - left : end - left] if opacity is not None else None
            return data[row + 3 * start : row + 3 * end], shown

        return read


@dataclass(frozen=True)
class TurnedColors:
    """A picture of two colours, whose bits are turned by themselves."""

    bits: TurnedBits
    colors: tuple[tuple[int, int, int], tuple[int, int, int]]
    # Whether pixels without a bit are left as they are. Otherwise they get the first colour.
    gaps: bool

    def reader(self, placement: Placement, runs: list[Run], clip: ClipRegion) -> RowReader:
        left, top, *_ = window = _box(runs)
        rows = self.bits.rows(window, missing=2)
        zero, one = map(bytes, self.colors)
        colors = zero, one, zero

        def read(y, start, end):
            row = rows[y - top][start - left : end - left]
            shown = bytes([0 if bit == 2 else 255 for bit in row]) if self.gaps else None
            return b"".join([colors[bit] for bit in row]), shown

        return read


@dataclass(frozen=True)
class TurnedTransfer:
    """A source to draw on a parallelogram by a ROP3, or with a ``constant`` alpha as AlphaBlend does."""

    placement: Placement
    source: TurnedSource
    operation: int = SRCCOPY
    # Bits that are turned by themselves, and the ROP3 where they are 0.
    mask: TurnedBits | None = None
    background: int | None = None
    constant: int | None = None

    def draw(self, painter: RasterPainter) -> None:
        runs = self.placement.runs(painter)
        if not runs or not painter.has_brush_for(self.operation, self.background):
            return
        surface = painter.surface
        left, top, *_ = window = _box(runs)
        bits = self.mask.rows(window) if self.mask is not None else None
        read = self.source.reader(self.placement, runs, painter.state.clip)
        for y, start, end, visible in painter.shown(self.placement.visited(runs)):
            colors, opacity = read(y, start, end)
            if self.constant is not None:
                box = (start, y, end, y + 1)
                blended = alpha_image(colors, surface.crop(box), opacity, self.constant)
                surface.paste(blended, box, _mask(visible))
                continue
            drawn = painter.rop_row(y, start, colors, self.operation)
            if bits is not None:
                opacity = bits[y - top][start - left : end - left].translate(SHOWN)
                surface.put_row(y, start, painter.rop_row(y, start, colors, self.background), _mask(visible))
            surface.put_row(y, start, drawn, _mask(opacity, visible))
