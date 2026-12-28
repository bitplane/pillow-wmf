"""Metafiles as images of a file: where each kind goes.

GDI+ plays such a metafile on the picture itself, as ``Graphics::DrawImage``
does with a whole file. The source rectangle selects a part of it, which the
clip then ends. EMF+ records need no more than their transform, but GDI ones
play in one of three ways:

* Upright, into a rectangle.
* Turned or sheared, under a world transform of the device context.
* On a bitmap, which is then drawn as an image, if an axis of an upright
  destination is mirrored, and for a WMF that is not upright.
"""

from collections.abc import Generator
from dataclasses import replace

from .. import compressed, emf, wmf
from ..binary import FormatError, Limits
from ..emf.file import Header
from ..playback import Omission
from .clipping import Clipping
from .constants import CombineMode, MetafileType, UnitType
from .coordinates import Coordinates
from .drawing import DrawImage, DrawImagePoints
from .graphics import Graphics
from .image_geometry import Extent, bounding_box, reaches, rounded, source_to_world, without_last_pixel
from .image_records import destination
from .images import MetafileImage
from .metafile_bitmap import MetafileBitmap, with_margin
from .nesting import Nesting, Placement
from .placement import source_axis
from .single import SCALES, Matrix, add, divide, dots_per_inch, f32, pixel_edge, sub
from .state import State
from .validation import placeable_bounds

PLACEABLE_INCH = slice(14, 16)
DEFAULT_WMF_INCH = 1440
# Of a metafile that is read and played, whatever it draws.
BYTE_WORK = 100
RECORD_WORK = 2000
# Plays a metafile, all but those that it has as images: it yields another of these for each.
type Steps[T] = Generator[Steps[None], None, T]


def resolution(header: Header) -> tuple[float, float]:
    """Dots per inch of the reference device, which ``source_axis`` checks."""
    return tuple(
        dots_per_inch(pixels, millimetres)
        for pixels, millimetres in zip(header.device, header.millimetres, strict=True)
    )


def own_extent(image: MetafileImage, metafile: emf.Metafile | wmf.Metafile) -> tuple[Extent, tuple[float, float]]:
    """All of a metafile in pixels of the device that it is for, and how many of those make an inch."""
    if image.metafile_type != MetafileType.WMF_PLACEABLE:
        (x, width), (y, height) = (source_axis(metafile.header, axis) for axis in range(2))
        return Extent(x, y, width, height), resolution(metafile.header)
    if metafile.header.type == 0:
        # It loads no such file, but plays one without a placeable header.
        raise FormatError("GDI+ takes no placeable WMF of header type 0")
    inch = int.from_bytes(image.placeable[PLACEABLE_INCH], "little", signed=True)
    # Only a caller that has the image from an object that was not accepted finds no bounds.
    if (window := placeable_bounds(image.placeable)) is None:
        raise FormatError("The placeable header has no bounds that GDI+ takes")
    return Extent(*map(float, window)), (float(inch if inch > 0 else DEFAULT_WMF_INCH),) * 2


def whole_pixels(extent: Extent) -> Extent:
    """The part of an EMF in whole pixels, which GDI+ takes for its size: at least two, unless it is just one."""
    x, width, y, height = extent.x, extent.width, extent.y, extent.height
    starts = (rounded(min(start, start + size - 1)) for start, size in ((x, width), (y, height)))
    return Extent(*map(float, starts), *(float(abs(rounded(size - 1)) + 1) for size in (width, height)))


def place(
    area: Extent,
    matrix: Matrix,
    bounds: Extent,
    outer: Coordinates,
    clip: Clipping,
    *,
    by_record: bool = False,
    hidden: bool = False,
) -> Placement | None:
    """Where the part ``area`` of a metafile with these bounds plays. None if nothing shows.

    ``matrix`` takes the part to world units of ``outer``. A pixel offset mode
    moves what is drawn, but not the part, unlike that of a bitmap. ``by_record``
    is for a WMF, which GDI cannot play under a world transform. With ``hidden``
    a metafile at the edge of its clip has a place, though it draws no pixels.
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
    if inner is None or clip.area.empty and not hidden:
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
        rect = pixel_edge(left), pixel_edge(top), pixel_edge(right), pixel_edge(bottom)
    if rect[0] >= rect[2] or rect[1] >= rect[3]:
        return None
    return Placement(rect, clip, inner, world, bitmap)


def leaves_transform(state: State, nesting: Nesting) -> bool:
    """Whether an upright WMF is played on a device context that still has a world transform.

    It is in a file whose frame GDI+ scales to the destination, and in any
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
    state: State,
) -> Steps[tuple[Omission, ...]]:
    """Play the metafile of an image record in the state of the file that has it. Returns what is missing.

    ``nesting`` is that of the metafile.
    """
    # These play the files that have such records.
    from . import player, wmf_picture

    if compressed.accepts(image.data):
        return ()  # Windows draws none, not even those it would draw if they were not compressed.
    # A few records can play the same metafile over and over.
    graphics.charge(BYTE_WORK * len(image.data))
    metafile = image.metafile(limits)
    graphics.charge(RECORD_WORK * len(metafile.records))
    if image.metafile_type != MetafileType.WMF_PLACEABLE and metafile.header.empty:
        return ()
    bounds, dpi = own_extent(image, metafile)
    window = bounds if image.metafile_type == MetafileType.WMF_PLACEABLE else None
    area, matrix = source_to_world(record.source, destination(record), record.unit, dpi)
    with graphics.geometry.activate():
        where = place(area, matrix, bounds, state.coordinates, state.clip, by_record=window is not None)
    if where is None:
        return ()
    if where.bitmap is not None:
        graphics.charge_bitmap(where.bitmap.size)
    elif window is not None and where.world is None and leaves_transform(state, nesting):
        where = replace(where, transformed=True)
    options = {"strict": False, "limits": limits, "placement": where, "outer": state}
    if window is not None:
        # The window is the source rectangle, whichever part of the file that is.
        return wmf_picture.play_placeable(metafile, graphics, bounds=tuple(map(rounded, area)), **options)
    within = player.Player(metafile, graphics, nesting=nesting, **options)
    yield from within.steps()
    return within.omissions.result()
