"""Metafiles as images of a file: where each kind goes, and what they may cost.

GDI+ plays such a metafile on the picture itself, as ``Graphics::DrawImage``
does with a whole file. The source rectangle selects a part of it, which the
clip then ends. EMF+ records need no more than their transform, but GDI ones
play in one of three ways:

* Upright, into a rectangle.
* Turned or sheared, under a world transform of the device context.
* On a bitmap, which is then drawn as an image, if an axis of an upright
  destination is mirrored, and for a WMF that is not upright.
"""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from ..binary import Limits, ResourceLimitError
from ..emf.file import Header
from ..numeric import float32
from ..objects import RegionGeometry
from ..playback import Omission
from ..raster import RasterContext
from .areas import Area
from .clipping import Clipping
from .constants import CombineMode, MetafileType, UnitType
from .coordinates import Coordinates
from .drawing import DrawImage, DrawImagePoints
from .graphics import Graphics
from .image_drawing import placement, reaches
from .image_geometry import Rect as Extent
from .image_geometry import bounding_box, onto, rounded
from .image_records import destination
from .images import MetafileImage
from .metafile_bitmap import MetafileBitmap, with_margin
from .placement import Rect, source_axis
from .single import SCALES, Matrix, add, divide, f32, root, sub
from .validation import placeable_bounds

if TYPE_CHECKING:
    from .player import State

MAX_NESTED_METAFILES = 8
CLIP_WORK = 2500  # Of a rectangle of a clip that GDI gets.
RGN_AND = 1
PLACEABLE_INCH = slice(14, 16)
DEFAULT_WMF_INCH = 1440


@dataclass(frozen=True)
class Placement:
    """Where a metafile plays: the destination of its GDI records, and the clip and the coordinates it begins with.

    The destination is in pixels of the target. It is in units of ``world``
    if the device context has that transform, and in pixels of ``bitmap`` if
    the records play on one. ``extended`` is whether a WMF's pens become
    ExtCreatePen pens (see ``wmf_records``).
    """

    rect: Rect
    clip: Clipping
    coordinates: Coordinates = Coordinates()
    world: Matrix | None = None
    bitmap: MetafileBitmap | None = None
    extended: bool = False

    @classmethod
    def whole(cls, graphics: Graphics, rect: Rect, coordinates: Coordinates | None = None) -> "Placement":
        """A file of its own, which nothing but the rectangle and the edges of the bitmap clip."""
        left, top, right, bottom = rect
        target = Area.rectangle(max(left, 0), max(top, 0), min(right, graphics.width), min(bottom, graphics.height))
        return cls(rect, Clipping.within(target), coordinates or Coordinates())

    def context(self, graphics: Graphics) -> RasterContext:
        """The device context for the GDI records. The clip limits it unless they play on a bitmap."""
        if self.bitmap is not None:
            return self.bitmap.context(graphics)
        context = graphics.gdi_context()
        if not self.clip.area.empty:
            graphics.charge(CLIP_WORK * len(self.clip.area.boxes) if self.clip.area.bands is not None else 0)
            confine(context, self.clip.area)
        return context


def confine(context: RasterContext, area: Area) -> None:
    """Let GDI draw only in an area, which no clip of the records can reach beyond."""
    if area.bands is None:
        context.intersect_clip_rect(**dict(zip(("left", "top", "right", "bottom"), area.box, strict=True)))
    else:
        region = context.create_region(RegionGeometry(area.boxes))
        context.ext_select_clip_region(region, RGN_AND)
        context.delete_object(region)
    context.set_meta_region()


@dataclass
class _Allowance:
    bytes: int
    records: int


@dataclass(frozen=True)
class Nesting:
    """How deep a metafile lies in a file, and the allowance that the file shares with all metafiles in it."""

    allowance: _Allowance
    depth: int = 0

    @classmethod
    def of(cls, limits: Limits) -> "Nesting":
        return cls(_Allowance(limits.max_bytes, limits.max_records))

    def deeper(self) -> "Nesting":
        if self.depth >= MAX_NESTED_METAFILES:
            raise ResourceLimitError(f"More than {MAX_NESTED_METAFILES} metafiles within each other")
        return Nesting(self.allowance, self.depth + 1)

    def charge(self, *, size: int = 0, records: int = 0) -> None:
        left = self.allowance
        if size > left.bytes or records > left.records:
            raise ResourceLimitError("The metafiles in a file exceed its limit of bytes or records")
        left.bytes -= size
        left.records -= records


def _edge(value: float) -> int:
    """Up to a whole pixel, from sixteenths of one."""
    return rounded(f32(value * 16)) + 15 >> 4


def resolution(header: Header) -> tuple[float, float]:
    """Dots per inch of the reference device, which ``source_axis`` checks."""
    return tuple(
        f32(divide(f32(pixels), f32(millimetres)) * float32(25.4))
        for pixels, millimetres in zip(header.device, header.millimetres, strict=True)
    )


def without_last_pixel(source: Extent, matrix: Matrix) -> Matrix:
    """A transform of ``source`` that leaves a pixel off its right and bottom, before and after.

    These are the steps of ``placement.emf_plus_transform`` for a transform of any kind.
    """
    if source.width <= 1 or source.height <= 1:
        return matrix
    start, right, _, below = matrix.transform(source.corners)
    ends = []
    for corner in (right, below):
        across, down = sub(corner[0], start[0]), sub(corner[1], start[1])
        length = root(add(f32(across * across), f32(down * down)))
        if not length > 1:
            return matrix
        part = divide(sub(length, 1), length)
        ends.append((add(f32(part * across), start[0]), add(f32(part * down), start[1])))
    return onto(source._replace(width=sub(source.width, 1), height=sub(source.height, 1)), (start, *ends))


def place(
    area: Extent, matrix: Matrix, bounds: Extent, outer: Coordinates, clip: Clipping, *, by_record: bool = False
) -> Placement | None:
    """Where the part ``area`` of a metafile with these bounds plays. None if nothing shows.

    ``matrix`` takes the part to world units of ``outer``. A pixel offset mode
    moves what is drawn, but not the part, unlike that of a bitmap. ``by_record``
    is for a WMF, which GDI cannot play under a world transform.
    """
    if not area.width or not area.height or not reaches(bounding_box(matrix @ outer.matrix, area), clip.area.box):
        return None
    drawn = outer.multiply(matrix, append=False)
    if drawn is outer:
        return None  # GDI+ refuses the transform, which has no inverse.
    # GDI+ takes the pixel off in page units: neither their size nor the container counts.
    inner = drawn.with_world(without_last_pixel(area, drawn.world)).contain_rectangle(area, area, UnitType.PIXEL)
    whole = drawn
    if bounds != area:
        # GDI plays the whole metafile, so that the part fills the destination.
        x = add(divide(f32(sub(bounds.x, area.x) * area.width), area.width), area.x)
        y = add(divide(f32(sub(bounds.y, area.y) * area.height), area.height), area.y)
        scales = divide(bounds.width, area.width), divide(bounds.height, area.height)
        whole = whole.translate(x, y, append=False).scale_world(*scales, append=False)
        whole = whole.translate(-area.x, -area.y, append=False)
    turned = not whole.matrix.simple
    on_bitmap = by_record if turned else whole.matrix.m11 < 0 or whole.matrix.m22 < 0
    if not turned and not on_bitmap:
        clip = clip.set_rectangle(area, CombineMode.INTERSECT, drawn.matrix)
    elif bounds != area or not on_bitmap:
        # A bitmap ends where the metafile does, so only a part on one needs a clip.
        clip = clip.set_rectangle(with_margin(area, drawn.matrix), CombineMode.INTERSECT, drawn.matrix)
    if inner is None or clip.area.empty:
        return None
    world = bitmap = None
    if on_bitmap:
        bitmap = MetafileBitmap.of(area, whole.matrix)
        rect = (0, 0, *(bitmap.size if bitmap is not None else (0, 0)))
    elif turned:
        world = whole.matrix
        rect = rounded(area.x), rounded(area.y), rounded(area.right), rounded(area.bottom)
    else:
        (left, top), (right, bottom) = whole.matrix.transform(((area.x, area.y), (area.right, area.bottom)))
        rect = _edge(left), _edge(top), _edge(right), _edge(bottom)
    if rect[0] >= rect[2] or rect[1] >= rect[3]:
        return None
    return Placement(rect, clip, inner, world, bitmap)


def extends_pens(state: "State", nesting: Nesting) -> bool:
    """Whether GDI+ gives an upright WMF's pens to GDI as ExtCreatePen pens.

    It does in a file whose frame it scales to the destination, and in any
    file that is itself an image of another.
    """
    return bool(state.coordinates.container.kind & SCALES) or nesting.depth > 1


def play_metafile_image(
    record: DrawImage | DrawImagePoints,
    image: MetafileImage,
    graphics: Graphics,
    *,
    limits: Limits,
    nesting: Nesting,
    state: "State",
) -> tuple[Omission, ...]:
    """Play the metafile of an image record in the state of the file that has it. Returns what is missing."""
    # These play the files that have such records.
    from . import player, wmf_picture

    nesting = nesting.deeper()
    nesting.charge(size=len(image.data))
    window = None
    metafile = image.metafile(limits)
    nesting.charge(records=len(metafile.records))
    if image.metafile_type == MetafileType.WMF_PLACEABLE:
        window = placeable_bounds(image.placeable)  # Otherwise the object was not accepted.
        inch = int.from_bytes(image.placeable[PLACEABLE_INCH], "little", signed=True)
        dpi = (float(inch if inch > 0 else DEFAULT_WMF_INCH),) * 2
        bounds = Extent(*map(float, window))
    else:
        (x, width), (y, height) = (source_axis(metafile.header, axis) for axis in range(2))
        dpi, bounds = resolution(metafile.header), Extent(x, y, width, height)
    area, matrix = placement(record.source, destination(record), record.unit, dpi)
    with graphics.geometry.activate():
        where = place(area, matrix, bounds, state.coordinates, state.clip, by_record=window is not None)
    if where is None:
        return ()
    if where.bitmap is not None:
        graphics.charge_bitmap(where.bitmap.size)
    elif window is not None and where.world is None and extends_pens(state, nesting):
        where = replace(where, extended=True)
    options = {"strict": False, "limits": limits, "placement": where, "outer": state}
    if window is not None:
        # The window is the source rectangle, whichever part of the file that is.
        return wmf_picture.play_placeable(metafile, graphics, bounds=tuple(map(rounded, area)), **options)
    return player.Player(metafile, graphics, nesting=nesting, **options).run()
