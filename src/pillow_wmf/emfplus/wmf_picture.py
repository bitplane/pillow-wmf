"""Play a WMF as GDI+ draws it on a bitmap.

GDI+ has two ways to draw a WMF:

* With valid placeable bounds, its records play one by one, with the bounds
  filling the target (``wmf_records``). An embedded EMF is ignored.
* Otherwise the file becomes an EMF, which then plays as any EMF does. It is
  the EMF that GetWinMetaFileBits has embedded or, without one, a recording
  of the WMF's records by GDI on the display's device context.
"""

import struct
from functools import reduce
from operator import xor

from ..binary import FormatError, Limits
from ..constants import MM_ANISOTROPIC
from ..emf import Metafile as EnhancedMetafile
from ..emf import loader as emf_loader
from ..mapping import REFERENCE_DEVICE
from ..playback import Omission
from ..wmf import Metafile, RecordType
from ..wmf import loader as wmf_loader
from ..wmf.embedded import ENHANCED_METAFILE, HEADER, IDENTIFIER, MFCOMMENT
from ..wmf.player import play as play_records
from .constants import InterpolationMode
from .display_recorder import DisplayRecorder
from .graphics import Graphics
from .metafile_images import Placement, confine
from .placement import Rect
from .player import play
from .wmf_records import WmfRecords


def placeable_bounds(data: bytes) -> tuple[int, int, int, int] | None:
    """Left, top, width and height of valid placeable bounds. GDI+ accepts reversed ones, but not empty ones."""
    if not data.startswith(wmf_loader.PLACEABLE_KEY) or len(data) < wmf_loader.PLACEABLE_SIZE:
        return None
    if reduce(xor, struct.unpack_from("<11H", data)):
        return None
    left, top, right, bottom = struct.unpack_from("<4h", data, 6)
    if left == right or top == bottom:
        return None
    return min(left, right), min(top, bottom), abs(right - left), abs(bottom - top)


def embedded_emf(source: bytes, metafile: Metafile) -> bytes | None:
    """The EMF in the comments that start a WMF, as GDI+ puts it together.

    The sum of the file's words must be zero, as for SetWinMetaFileBits, and
    the first comment must have no flags. The comments need only add up to
    the size that the first one gives.
    """
    words = struct.unpack_from(f"<{len(source) // 2}H", source)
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
            if flags or not whole or sum(words) & 0xFFFF:
                return None
            total = whole
        if len(data) < HEADER.size + size:
            return None
        pieces.append(data[HEADER.size : HEADER.size + size])
    result = b"".join(pieces)
    return result if pieces and len(result) == total else None


def converted(metafile: Metafile, graphics: Graphics, limits: Limits, strict: bool):
    """GDI's recording of a WMF on the display, and the omissions of making it.

    A unit is a pixel of the display until the file sets a window, which then
    stands for the whole display. No frame is given: it becomes the box of what
    is drawn, so a window has no effect on where the drawing ends up.
    """
    recorder = DisplayRecorder(
        device=REFERENCE_DEVICE,
        max_objects=limits.max_objects,
        max_saved_states=limits.max_saved_states,
        trace_calls=False,
        fonts=graphics.fonts,
    )
    recorder.set_map_mode(MM_ANISOTROPIC)
    recorder.set_viewport_origin(0, 0)
    recorder.set_viewport_extent(*REFERENCE_DEVICE.pixels)
    recorder.set_window_origin(0, 0)
    recorder.set_window_extent(*REFERENCE_DEVICE.pixels)
    omissions = play_records(metafile, recorder, strict=strict, limits=limits)
    return recorder.metafile(), omissions


def _embedded(source: bytes, metafile: Metafile, limits: Limits) -> EnhancedMetafile | None:
    data = embedded_emf(source, metafile)
    if data is None or not emf_loader.accepts(data[: emf_loader.HEADER_BYTES]):
        return None
    try:
        return emf_loader.read(data, limits)
    except FormatError:
        return None


def enhanced(
    data: bytes, metafile: Metafile, graphics: Graphics, limits: Limits, strict: bool
) -> tuple[EnhancedMetafile, tuple[Omission, ...]]:
    """The EMF that plays for a WMF without valid bounds, and the omissions of making it."""
    source = data[wmf_loader.PLACEABLE_SIZE :] if data.startswith(wmf_loader.PLACEABLE_KEY) else data
    picture = _embedded(source, metafile, limits)
    return (picture, ()) if picture is not None else converted(metafile, graphics, limits, strict)


def play_placeable(
    metafile: Metafile,
    graphics: Graphics,
    *,
    bounds: tuple[int, int, int, int],
    placement: Placement,
    strict: bool,
    limits: Limits,
    interpolation: int = InterpolationMode.BILINEAR,
) -> tuple[Omission, ...]:
    """Play the records of a WMF one by one, so that ``bounds`` fill the rectangle of ``placement``."""
    context = graphics.gdi_context()
    if placement.clip.area.empty:
        return ()
    confine(context, placement.clip.area)
    player = WmfRecords(
        metafile,
        context,
        strict=strict,
        limits=limits,
        rect=placement.rect,
        bounds=bounds,
        interpolation=interpolation,
    )
    player.begin()
    omissions = player.run()
    graphics.composite(context)
    return omissions


def play_wmf(
    data: bytes,
    graphics: Graphics,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: Rect | None = None,
) -> tuple[Omission, ...]:
    """Draw a WMF file as ``Graphics::DrawImage`` does; return diagnostics for unsupported work.

    ``rect``, in pixels of ``graphics``, defaults to all of it. If the file
    becomes an EMF first, omissions of drawing that name a record of the EMF.
    """
    limits = limits if limits is not None else Limits()
    metafile = wmf_loader.read(data, limits)
    bounds = placeable_bounds(data)
    if bounds is not None:
        rect = rect if rect is not None else (0, 0, graphics.surface.width, graphics.surface.height)
        return play_placeable(
            metafile, graphics, bounds=bounds, placement=Placement.whole(graphics, rect), strict=strict, limits=limits
        )
    picture, omissions = enhanced(data, metafile, graphics, limits, strict)
    return omissions + play(picture, graphics, strict=strict, limits=limits, rect=rect)
