"""Outlines in the whole numbers that GDI has for them, for the GDI records of dual files."""

from collections.abc import Sequence
from dataclasses import dataclass
from math import ceil

from .areas import REACH, Area, Box
from .outline import Outline
from .pixel_outlines import pixel_outlines
from .single import Matrix, f32, pixel_edge

SCALE = 16  # GDI gets the shapes in sixteenths of a pixel, with a world transform that divides by it.
type Point = tuple[int, int]


def finest_scale(box: Box) -> int:
    """The finest part of a pixel, up to a sixteenth, with which GDI can still have a box in 16 bits."""
    scale = SCALE
    while scale > 1 and not all(-0x8000 <= edge * scale <= 0x7FFF for edge in box):
        scale >>= 1
    return scale


def _extent(box: Box) -> int:
    return (box[2] - box[0]) * (box[3] - box[1])


def _apart(boxes: list[Box], axis: int) -> list[list[Box]]:
    """Boxes in groups with a gap between them along an axis."""
    result, end = [], None
    for box in sorted(boxes, key=lambda box: box[axis]):
        if end is None or box[axis] >= end:
            result.append([])
        result[-1].append(box)
        end = box[axis + 2] if end is None else max(end, box[axis + 2])
    return result


def shut_figure(points: Sequence[Point]) -> Sequence[Point]:
    return points if points[0] == points[-1] else (*points, points[0])


@dataclass(frozen=True)
class Lines:
    """The figures of an outline in whole numbers of ``scale`` to a pixel."""

    points: tuple[Point, ...]
    outline: Outline

    @classmethod
    def of(cls, outline: Outline, matrix: Matrix, scale: int) -> "Lines":
        points = matrix.transform(outline.points)
        return cls(tuple((pixel_edge(f32(x * scale)), pixel_edge(f32(y * scale))) for x, y in points), outline)

    def pixels(self, scale: int) -> Box:
        """What a transparent colour covers: from a corner that is rounded towards zero, a pixel more than needed."""
        (left, right), (top, bottom) = ((min(axis), max(axis)) for axis in zip(*self.points, strict=True))
        x, y = int(left / scale), int(top / scale)
        return x, y, x + ceil((right - left) / scale) + 1, y + ceil((bottom - top) / scale) + 1

    def boxes(self, scale: int) -> list[Box]:
        """Boxes that hold all pixels and don't overlap, such as one for each glyph of a line."""
        whole = self.pixels(scale)
        figures = [Lines(points, self.outline).pixels(scale) for points, _, _ in self.figures()]
        result = []
        for line in _apart(figures, 1):
            for part in _apart(line, 0):
                sides = list(zip(*part, strict=True))
                result.append((*map(min, sides[:2]), *map(max, sides[2:])))
        result = cut_boxes(result, whole)
        return result if 2 * sum(map(_extent, result)) < _extent(whole) else [whole]

    @property
    def dots(self) -> bool:
        """Whether a figure is a single point, which a pen of GDI draws by its caps alone."""
        return any(len(set(points)) < 2 for points, _, _ in self.figures())

    @property
    def narrow(self) -> bool:
        """Whether a figure is narrower than a pixel, in lines of ``SCALE``."""
        return any(
            min(max(axis) - min(axis) for axis in zip(*points, strict=True)) < SCALE for points, _, _ in self.figures()
        )

    def figures(self) -> list[tuple[tuple[Point, ...], bytes, bool]]:
        return [
            (self.points[part.first : part.last + 1], self.outline.types[part.first : part.last + 1], part.closed)
            for part in self.outline.figures()
        ]


def cut_boxes(boxes: list[Box], limits: Box) -> list[Box]:
    """The parts of boxes that lie within limits."""
    left, top, right, bottom = limits
    parts = [(max(x, left), max(y, top), min(a, right), min(b, bottom)) for x, y, a, b in boxes]
    return [part for part in parts if part[0] < part[2] and part[1] < part[3]]


def endless(area: Area) -> bool:
    return not all(-REACH < edge < REACH for edge in area.box)


def area_figures(area: Area) -> list:
    """The outline of pixels as polygons. One without limits is traced only around its other edges."""
    far = {}
    if endless(area):
        near: list[int] = []
        for low in range(2):
            edges = {edge for box in area.boxes for edge in box[low::2]} - {-REACH, REACH} or {0}
            near += min(edges) - 2, max(edges) + 2
            far[low] = dict(zip(near[-2:], (-REACH, REACH), strict=True))
        area &= Area((near[0], near[2], near[1], near[3]))
    outlines = pixel_outlines(area, winding=False)
    if far:
        outlines = ([(far[0].get(x, x), far[1].get(y, y)) for x, y in outline] for outline in outlines)
    return [(tuple(outline), b"", True) for outline in outlines]
