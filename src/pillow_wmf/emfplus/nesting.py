"""Where a metafile plays, by itself or within another one, and what those in a file may cost together."""

from dataclasses import dataclass

from ..binary import Limits, ResourceLimitError
from ..objects import RegionGeometry
from ..raster import RasterContext
from .areas import Area
from .clipping import Clipping
from .coordinates import Coordinates
from .graphics import Graphics
from .metafile_bitmap import MetafileBitmap
from .placement import Rect
from .single import Matrix

MAX_NESTED_METAFILES = 8
CLIP_WORK = 2500  # Of a rectangle of a clip that GDI gets.
RGN_AND = 1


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
