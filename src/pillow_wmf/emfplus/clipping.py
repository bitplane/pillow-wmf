"""The clip of a graphics state, and the pixels of region objects.

GDI+ keeps the shape of a clip in pixels of the target, as numbers with
fractions, and makes whole pixels of it after each change. Only
``Clipping.offset`` still needs the shape.

Paths become pixels without anti-aliasing in every mode, by rounding to the
nearest sixteenth of a pixel and not up, as fills do. ``window`` is the box
outside which the pixels of a path do not matter. They are left out there.
"""

from dataclasses import dataclass, replace
from math import ceil, floor

from ..budget import charge_painting, recall
from ..constants import ALTERNATE, WINDING
from ..geometry import coverage_bands
from ..world import Transform
from .areas import BAND_WORK, EMPTY, REACH, UNLIMITED, Area, Box
from .constants import CombineMode, RegionNodeType
from .outline import Outline, path_outline, rectangle
from .paths import Path
from .regions import Region, RegionNode
from .scan import fill, flattened, polygons
from .single import EPSILON, IDENTITY, Matrix, PointF, RectF, add, f32, pixel_edge, sixteenth, sub

NEAREST, LARGEST = -4194304.0, 8388608.0  # Rectangles of GDI+'s regions begin at and extend to this at most.
FEW_ROWS = 1 << 16  # Of a target. A window that is higher is looked at only where the rows change.
MARGIN = 4096  # Around a picture, pixels that a reader could still show are at least this many.
MOVE_WORK = 8  # What transforming or moving a point counts as, in painted pixels.


class UnknownNode(ValueError):
    """A region with a leaf of an unpublished type, of which GDI+ makes no pixels."""


# Shapes


@dataclass(frozen=True)
class Figures:
    """A path, taken to pixels by a matrix, and moved after that."""

    outline: Outline
    matrix: Matrix
    moves: tuple[PointF, ...] = ()

    def points(self) -> list[PointF]:
        points = self.matrix.transform(self.outline.points)
        for across, down in self.moves:
            points = [(add(across, x), add(down, y)) for x, y in points]
        return points


@dataclass(frozen=True)
class Tree:
    """A region object in the same way."""

    region: Region
    matrix: Matrix
    moves: tuple[PointF, ...] = ()


@dataclass(frozen=True)
class Combined:
    """Everything up to here, and one shape more."""

    mode: int
    before: "Shape"
    last: "Shape"


# A rectangle in pixels, one of the classes above, or ``RegionNodeType.EMPTY`` or ``INFINITE``.
type Shape = RectF | Figures | Tree | Combined | RegionNodeType


def mapped_rectangle(rect: RectF, matrix: Matrix) -> RectF:
    """A rectangle under a matrix that is ``simple``. GDI+ uses the parts that such a matrix neglects, too."""
    if not matrix.kind:
        return rect
    x, y, width, height = rect
    corners = (x, y), (add(x, width), add(y, height))
    (x1, y1), (x2, y2) = (
        (
            add(add(f32(matrix.m11 * u), f32(matrix.m21 * v)), matrix.dx),
            add(add(f32(matrix.m12 * u), f32(matrix.m22 * v)), matrix.dy),
        )
        for u, v in corners
    )
    left, right = (x2, x1) if x2 < x1 else (x1, x2)
    top, bottom = (y2, y1) if y2 < y1 else (y1, y2)
    return left, top, sub(right, left), sub(bottom, top)


def limited(rect: RectF) -> RectF | RegionNodeType:
    """A rectangle as GDI+ puts it into a region: upright, and within limits."""
    x, y, width, height = rect
    if width < 0:
        x, width = add(x, width), -width
    if height < 0:
        y, height = add(y, height), -height
    if x < NEAREST:
        if width < LARGEST:
            width = sub(width, sub(NEAREST, x))
        x = NEAREST
    if y < NEAREST:
        if height < LARGEST:
            height = sub(height, sub(NEAREST, y))
        y = NEAREST
    # Written so that a size that is not a number makes an empty rectangle.
    if not (width > EPSILON and height > EPSILON):
        return RegionNodeType.EMPTY
    if width >= LARGEST and height >= LARGEST:
        return RegionNodeType.INFINITE
    return x, y, min(width, LARGEST), min(height, LARGEST)


# Pixels


def rectangle_area(rect: RectF) -> Area:
    x, y, width, height = rect
    return Area.rectangle(pixel_edge(x), pixel_edge(y), pixel_edge(add(x, width)), pixel_edge(add(y, height)))


def figures_area(outline: Outline, matrix: Matrix, window: Box) -> Area:
    """The pixels of a path."""
    if len(outline.points) < 2:
        return EMPTY
    if outline.curved:
        figures = [vertices for vertices, _ in polygons(outline, matrix)]
    else:
        points = [(sixteenth(x), sixteenth(y)) for x, y in flattened(outline, matrix).points]
        figures = [points[part.first : part.last + 1] for part in outline.figures() if part.first != part.last]
    if len(figures) == 1 and (corners := _upright(figures[0])) is not None:
        return Area.rectangle(*(value + 15 >> 4 for value in corners))
    charge_painting(sum(map(len, figures)))
    if window[3] - window[1] <= FEW_ROWS:
        return Area.rows(fill(figures, outline.winding, window))
    mode = WINDING if outline.winding else ALTERNATE
    return recall(
        ("clip", tuple(map(tuple, figures)), window, mode),
        lambda: Area.banded(coverage_bands(figures, *window, fill_mode=mode)),
        lambda area: sum(map(len, figures)) + area.size // 8,
    )


def _upright(vertices: list[tuple[int, int]]) -> Box | None:
    """The sides of a figure that is an upright rectangle. One may be far larger than the window."""
    if len(vertices) == 5 and vertices[4] == vertices[0]:
        vertices = vertices[:4]
    if len(vertices) != 4:
        return None
    (x1, y1), (x2, y2), (x3, y3), (x4, y4) = vertices
    if not (y1 == y2 and x2 == x3 and y3 == y4 and x4 == x1 or x1 == x2 and y2 == y3 and x3 == x4 and y4 == y1):
        return None
    return min(x1, x3), min(y1, y3), max(x1, x3), max(y1, y3)


def _node_area(node: RegionNode, matrix: Matrix, window: Box, moves: tuple[PointF, ...] | None) -> Area:
    """The pixels of one leaf. ``moves`` is None for a region that is drawn and not part of a clip."""
    charge_painting(BAND_WORK + MOVE_WORK * len(moves or ()))
    match node.type:
        case RegionNodeType.EMPTY:
            return EMPTY
        case RegionNodeType.INFINITE:
            return UNLIMITED
        case RegionNodeType.PATH:
            return shape_area(Figures(path_outline(node.value), matrix, moves or ()), window, drawn=moves is None)
        case RegionNodeType.RECT:
            rect = node.value
            # A clip has been transformed before, which puts a reversed rectangle in order.
            if moves is None and not _has_size(rect):
                return EMPTY
            if not matrix.simple:
                return shape_area(Figures(rectangle(rect), matrix, moves or ()), window)
            rect = mapped_rectangle(rect, matrix)
            for move in moves or ():
                rect = moved_rectangle(rect, move)
            return rectangle_area(rect) if _has_size(rect) else EMPTY
    raise UnknownNode(f"Region node type {node.type:#x}")


def _has_size(rect: RectF) -> bool:
    return rect[2] > 0 and rect[3] > 0


def moved_rectangle(rect: RectF, by: PointF) -> RectF:
    return add(by[0], rect[0]), add(by[1], rect[1]), rect[2], rect[3]


def region_area(region: Region, matrix: Matrix, window: Box, moves: tuple[PointF, ...] | None = None) -> Area:
    """The pixels of a region object, whose coordinates ``matrix`` takes to the target.

    Leaves wait until they are combined: a tree can have very many.
    """

    def area(value: RegionNode | Area) -> Area:
        return value if isinstance(value, Area) else _node_area(value, matrix, window, moves)

    return area(region.evaluate(lambda node: node, lambda mode, left, right: area(left).combine(mode, area(right))))


def shape_area(shape: Shape, window: Box, *, drawn: bool = False) -> Area:
    """The pixels of a shape, as a combination also of any depth.

    Curves that are ``drawn`` are flattened under the transform, those of a
    clip after it.
    """
    later = []
    while isinstance(shape, Combined):
        later.append((shape.mode, shape.last))
        shape = shape.before
    match shape:
        case RegionNodeType.EMPTY:
            area = EMPTY
        case RegionNodeType.INFINITE:
            area = UNLIMITED
        case Tree():
            area = region_area(shape.region, shape.matrix, window, shape.moves)
        case Figures():
            outline, matrix = shape.outline, shape.matrix
            if not drawn:
                charge_painting(MOVE_WORK * len(outline.points) * (1 + len(shape.moves)))
                outline = outline.transformed(matrix)
                for across, down in shape.moves:
                    points = tuple((add(across, x), add(down, y)) for x, y in outline.points)
                    outline = replace(outline, points=points)
                matrix = IDENTITY
            area = figures_area(outline, matrix, window)
        case _:
            area = rectangle_area(shape) if _has_size(shape) else EMPTY
    for mode, last in reversed(later):
        area = area.combine(mode, shape_area(last, window))
    return area


def _moved(shape: Shape, by: PointF) -> Shape:
    later = []
    while isinstance(shape, Combined):
        charge_painting(BAND_WORK)
        later.append((shape.mode, shape.last))
        shape = shape.before
    shape = _moved_one(shape, by)
    for mode, last in reversed(later):
        shape = Combined(mode, shape, _moved_one(last, by))
    return shape


def _moved_one(shape: Shape, by: PointF) -> Shape:
    if isinstance(shape, RegionNodeType):
        return shape
    if isinstance(shape, Figures | Tree):
        return replace(shape, moves=(*shape.moves, by))
    return moved_rectangle(shape, by)


# The state


@dataclass(frozen=True)
class Clipping:
    """The clip in force. The methods are those of the records, and return a new value.

    ``area`` is what drawing is clipped to. ``outer`` is the area that the
    records of a container cannot extend: the target, the container that this
    one is in, and the clip that it began with.
    """

    outer: Area
    area: Area
    shape: Shape = RegionNodeType.INFINITE
    inner: Area = UNLIMITED  # The pixels of the shape, as far as the outer area can show them.
    picture: Box | None = None  # What can be seen, if the outer area doesn't tell.

    @classmethod
    def within(cls, outer: Area, picture: Box | None = None) -> "Clipping":
        """The clip of a target. For one without limits, the pixels of paths end some way around the ``picture``."""
        return cls(outer, outer, picture=picture)

    def nested(self, fit: Transform, around: Transform | None = None) -> "Clipping":
        """The clip without limits of a metafile that is drawn in this picture with pixels of its own.

        ``fit`` takes them to the device, and ``around`` those of this clip, if they are others.
        """
        back = Matrix(*fit).inverse()
        if self.picture is None or back is None:
            return Clipping.within(UNLIMITED)
        left, top, right, bottom = self.picture
        corners = (left, top), (right, top), (left, bottom), (right, bottom)
        if around is not None:
            corners = Matrix(*around).transform(corners)
        columns, rows = zip(*back.transform(corners), strict=True)
        box = min(columns), min(rows), max(columns), max(rows)
        # A size that is not a number fails here, too.
        if not all(abs(edge) < REACH for edge in box):
            return Clipping.within(UNLIMITED)
        return Clipping.within(UNLIMITED, (floor(box[0]), floor(box[1]), ceil(box[2]), ceil(box[3])))

    @property
    def window(self) -> Box:
        """The box outside which the pixels of a path do not matter."""
        return (self.outer if self.picture is None else self.outer & Area(_around(self.picture))).box

    def contain(self) -> "Clipping":
        """The clip that a container begins with."""
        return Clipping(self.outer & self.inner, self.area, picture=self.picture)

    def reset(self) -> "Clipping":
        return Clipping(self.outer, self.outer, picture=self.picture)

    def limit(self, area: Area) -> "Clipping":
        """Leave only these pixels of the target, also to the records that follow."""
        area &= self.area
        return replace(self, outer=area, area=area)

    def beyond(self, other: "Clipping") -> int:
        """How many bytes the areas take that are not those of another clip."""
        ours, theirs = ({id(area): area for area in (clip.outer, clip.area, clip.inner)} for clip in (self, other))
        return sum(area.size for key, area in ours.items() if key not in theirs)

    def _with(self, shape: Shape, inner: Area) -> "Clipping":
        return Clipping(self.outer, inner & self.outer, shape, inner, self.picture)

    def _combine(self, shape: Shape, mode: int) -> "Clipping":
        """Combine a shape with the one there is. If GDI+ can make no pixels of it, there is no clip any more."""
        window = self.window
        try:
            if mode == CombineMode.REPLACE:
                return self._with(shape, shape_area(shape, window))
            kept = _simplified(mode, self.shape, shape)
            if kept is None:
                return self._with(
                    Combined(mode, self.shape, shape), self.inner.combine(mode, shape_area(shape, window))
                )
            return self._with(kept, self.inner if kept is self.shape else shape_area(kept, window))
        except UnknownNode:
            return self.reset()

    def set_rectangle(self, rect: RectF, mode: int, matrix: Matrix) -> "Clipping":
        if isinstance(whole := limited(rect), RegionNodeType):
            return self._combine(whole, mode)
        if not matrix.simple:
            return self._combine(Figures(rectangle(rect, closed=False), matrix), mode)
        rect = mapped_rectangle(rect, matrix)
        clipping = self._combine(limited(rect), mode)
        if mode == CombineMode.REPLACE:
            # GDI+ takes these pixels from the rectangle before it is put in order.
            return replace(clipping, area=rectangle_area(rect) & self.outer)
        return clipping

    def set_path(self, path: Path, mode: int, matrix: Matrix) -> "Clipping":
        return self._combine(Figures(path_outline(path), matrix), mode)

    def set_region(self, region: Region, mode: int, matrix: Matrix) -> "Clipping":
        kind = region.nodes[0].type
        whole = kind in (RegionNodeType.EMPTY, RegionNodeType.INFINITE)
        return self._combine(RegionNodeType(kind) if whole else Tree(region, matrix), mode)

    def offset(self, across: float, down: float, matrix: Matrix) -> "Clipping":
        """Move the clip by a distance in world coordinates. It does not move the outer area."""
        if matrix.kind:
            across, down = (
                add(f32(down * matrix.m21), f32(across * matrix.m11)),
                add(f32(down * matrix.m22), f32(across * matrix.m12)),
            )
        if not (across or down):
            return self._with(self.shape, self.inner)
        shape = _moved(self.shape, (across, down))
        return self._with(shape, shape_area(shape, self.window))


def _around(picture: Box) -> Box:
    left, top, right, bottom = picture
    across, down = max(MARGIN, right - left), max(MARGIN, bottom - top)
    return left - across, top - down, right + across, bottom + down


def _simplified(mode: int, before: Shape, last: Shape) -> Shape | None:
    """The result of a combination with everything or nothing, or None if it must be kept as one."""
    nothing, everything = RegionNodeType.EMPTY, RegionNodeType.INFINITE
    if last is nothing:
        return nothing if mode in (CombineMode.INTERSECT, CombineMode.COMPLEMENT) else before
    if last is everything:
        if mode == CombineMode.INTERSECT:
            return before
        if mode == CombineMode.UNION:
            return everything
        if mode == CombineMode.EXCLUDE or (before is everything and mode in (CombineMode.XOR, CombineMode.COMPLEMENT)):
            return nothing
    if before is everything:
        if mode == CombineMode.INTERSECT:
            return last
        if mode == CombineMode.UNION:
            return everything
        if mode == CombineMode.COMPLEMENT:
            return nothing
    if before is nothing:
        return last if mode in (CombineMode.UNION, CombineMode.XOR, CombineMode.COMPLEMENT) else nothing
    return None
