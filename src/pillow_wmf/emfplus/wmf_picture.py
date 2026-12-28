"""Play a WMF as GDI+ draws it on a bitmap.

GDI+ has two ways to draw a WMF:

* With valid placeable bounds, its records play one by one, with the bounds
  filling the target (``wmf_records``). An embedded EMF is ignored.
* Otherwise the file becomes an EMF, which then plays as any EMF does. It is
  the EMF that GetWinMetaFileBits has embedded or, without one, a recording
  of the WMF's records by GDI on the display's device context.
"""

from dataclasses import replace

from ..binary import FormatError, Limits
from ..constants import MFCOMMENT, MM_ANISOTROPIC
from ..emf import Metafile as EnhancedMetafile
from ..emf import loader as emf_loader
from ..gdi import UnsupportedOperation
from ..mapping import REFERENCE_DEVICE
from ..playback import Omission
from ..wmf import Metafile, RecordType
from ..wmf import loader as wmf_loader
from ..wmf.embedded import ENHANCED_METAFILE, HEADER, IDENTIFIER, word_sum
from ..wmf.page import DRAWING_KINDS
from ..wmf.player import play as play_records
from ..wmf.records import UnknownRecord
from .display_recorder import DisplayRecorder
from .graphics import Graphics
from .nesting import Placement
from .placement import Rect
from .player import Player
from .state import State
from .validation import placeable_bounds
from .wmf_records import WmfRecords

# The records that end GDI+ version 2's search for the window that the file sets.
USES_WINDOW = DRAWING_KINDS | {
    RecordType.CREATEREGION,
    RecordType.EXCLUDECLIPRECT,
    RecordType.INTERSECTCLIPRECT,
    RecordType.MOVETO,
    RecordType.OFFSETCLIPRGN,
    RecordType.RESTOREDC,
    RecordType.SAVEDC,
    RecordType.SELECTCLIPREGION,
}


def embedded_emf(source: bytes | memoryview, metafile: Metafile) -> bytes | None:
    """The EMF in the comments that start a WMF, as GDI+ puts it together.

    The sum of the file's words must be zero, as for SetWinMetaFileBits, and
    the first comment must have no flags. The comments need only add up to
    the size that the first one gives.
    """
    pieces, total = [], None
    for record in metafile.records:
        data = getattr(record, "data", b"")
        if (
            getattr(record, "kind", None) != RecordType.ESCAPE
            or record.escape_function != MFCOMMENT
            or len(data) < HEADER.size
        ):
            break
        identifier, kind, _, _, flags, _, size, _, whole = HEADER.unpack_from(data)
        if identifier != IDENTIFIER or kind != ENHANCED_METAFILE:
            break
        if total is None:
            if flags or not whole or word_sum(source):
                return None
            total = whole
        if len(data) < HEADER.size + size:
            return None
        pieces.append(data[HEADER.size : HEADER.size + size])
    result = b"".join(pieces)
    return result if pieces and len(result) == total else None


def stated_window(metafile: Metafile) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """The origin and the size of the window that a WMF sets for its drawing, or None if it sets no size.

    Each is the last one set before the first record of ``USES_WINDOW``, or
    else the first one set after. Only the two records that set them count,
    whatever saves, restores or scales the window. The size has no sign: a
    mirrored window extends from its origin to the right and down like any
    other.

    The records count by the function word in the file, and those that use the
    window do so even if they are damaged, unlike when they are played. With an
    origin or a size cut short the file has no window. Where that record would
    not have counted, what Windows does is not known.
    """
    values = {}
    used = False
    for record in metafile.records:
        function = record.function if isinstance(record, UnknownRecord) else record.function()
        if function in USES_WINDOW:
            used = True
        elif function in (RecordType.SETWINDOWORG, RecordType.SETWINDOWEXT):
            settled = used and function in values
            if isinstance(record, UnknownRecord):
                if settled:
                    raise UnsupportedOperation("GDI+ version 2 with a damaged window record after the drawing starts")
                return None
            if not settled:
                values[function] = record.x, record.y
    width, height = values.get(RecordType.SETWINDOWEXT, (0, 0))
    if not (width and height):
        return None
    return values.get(RecordType.SETWINDOWORG, (0, 0)), (abs(width), abs(height))


def converted(metafile: Metafile, graphics: Graphics, limits: Limits, strict: bool, map_mode: int = MM_ANISOTROPIC):
    """GDI's recording of a WMF on the display, and the omissions of making it.

    A unit is a pixel of the display until the file sets a window, which then
    stands for the whole display. No frame is given: it becomes the box of what
    is drawn, so a window has no effect on where the drawing ends up.

    GDI+ version 2 looks for the ``stated_window`` first. If there is one, its
    units are pixels of the display, and it is the frame.

    ``map_mode`` is the one to start in, which only the clipboard gives.
    """
    window = stated_window(metafile) if graphics.gdiplus_version == 2 else None
    origin, extent = window or ((0, 0), REFERENCE_DEVICE.pixels)
    recorder = DisplayRecorder(fonts=graphics.fonts)
    recorder.set_map_mode(map_mode)
    recorder.set_viewport_origin(*origin)
    recorder.set_viewport_extent(*extent)
    recorder.set_window_origin(*origin)
    recorder.set_window_extent(*extent)
    omissions = play_records(metafile, recorder, strict=strict, limits=limits)
    if window is None:
        return recorder.metafile(), omissions
    (left, top), (width, height) = window
    return recorder.metafile(frame=recorder.frame((left, top, left + width - 1, top + height - 1))), omissions


def _embedded(source: bytes, metafile: Metafile, limits: Limits) -> EnhancedMetafile | None:
    data = embedded_emf(source, metafile)
    if data is None or not emf_loader.accepts(data[: emf_loader.HEADER_BYTES]):
        return None
    try:
        return emf_loader.read(data, limits)
    except FormatError:
        return None


def as_enhanced(
    data: bytes,
    metafile: Metafile,
    graphics: Graphics,
    limits: Limits,
    strict: bool,
    map_mode: int | None = None,
) -> tuple[EnhancedMetafile, tuple[Omission, ...]]:
    """The EMF that GDI+ makes of a WMF without a placeable header to draw it, and the omissions of that."""
    source = memoryview(data)[wmf_loader.PLACEABLE_SIZE if data.startswith(wmf_loader.PLACEABLE_KEY) else 0 :]
    picture = _embedded(source, metafile, limits)
    if picture is not None:
        return picture, ()
    picture, omissions = converted(metafile, graphics, limits, strict, map_mode or MM_ANISOTROPIC)
    # DrawImage fails then, but not for an embedded picture that is empty.
    graphics.refused |= picture.header.empty and not omissions
    return picture, omissions


def play_placeable(
    metafile: Metafile,
    graphics: Graphics,
    *,
    bounds: tuple[int, int, int, int],
    placement: Placement,
    strict: bool,
    limits: Limits,
    outer: State | None = None,
) -> tuple[Omission, ...]:
    """Play the records of a WMF one by one, so that ``bounds`` fill the rectangle of ``placement``.

    ``outer`` is the state of a file that has the WMF as an image.
    """
    if placement.clip.area.empty:
        return ()
    outer = outer if outer is not None else State()
    context = placement.context(graphics)
    player = WmfRecords(
        metafile,
        context,
        strict=strict,
        limits=limits,
        rect=placement.rect,
        bounds=bounds,
        interpolation=outer.interpolation,
        transformed=placement.transformed,
    )
    player.begin()
    omissions = player.run()
    if placement.bitmap is not None:
        placement.bitmap.draw(graphics, context, replace(outer, clip=placement.clip))
    else:
        graphics.composite(context)
    graphics.release(context)
    return omissions


def play_wmf(
    data: bytes | Metafile,
    graphics: Graphics,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: Rect | None = None,
    map_mode: int | None = None,
) -> tuple[Omission, ...]:
    """Draw a WMF file as ``Graphics::DrawImage`` does; return diagnostics for unsupported work.

    ``data`` is the file, or a ``wmf.Metafile`` with its placeable header if
    it has one. ``rect``, in pixels of ``graphics``, defaults to all of it. If
    the file becomes an EMF first, omissions of drawing that name a record of
    the EMF. One in which nothing was drawn plays nothing (``Header.empty``).
    ``map_mode`` is that of METAFILEPICT, if the clipboard gave one with the
    file: GDI+ has no way to get it, so the records start in it as GDI plays
    them.
    """
    limits = limits if limits is not None else Limits()
    if isinstance(data, Metafile):
        if data.byte_count:
            limits = limits.compressed(data.byte_count)
        data = data.to_bytes()
    if not isinstance(data, bytes):
        raise TypeError(f"Expected the bytes of a WMF file or a wmf.Metafile, not {type(data).__name__}")
    metafile = wmf_loader.read(data, limits)
    graphics.extend_limits(metafile.byte_count)
    bounds = placeable_bounds(data)
    if bounds is not None:
        rect = rect if rect is not None else (0, 0, graphics.surface.width, graphics.surface.height)
        return play_placeable(
            metafile, graphics, bounds=bounds, placement=Placement.whole(graphics, rect), strict=strict, limits=limits
        )
    picture, omissions = as_enhanced(data, metafile, graphics, limits, strict, map_mode)
    if picture.header.empty:
        return omissions
    return omissions + Player(picture, graphics, strict=strict, limits=limits, rect=rect).run()
