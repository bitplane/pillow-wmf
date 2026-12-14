"""Play a WMF as GDI+ draws it on a bitmap.

GDI+ has two ways to draw a WMF:

* With valid placeable bounds, its records play one by one, with the bounds
  filling the target (``wmf_records``). An embedded EMF is ignored.
* Otherwise the file becomes an EMF, which then plays as any EMF does. It is
  the EMF that GetWinMetaFileBits has embedded or, without one, a recording
  of the WMF's records by GDI on the display's device context.
"""

import math
import struct
from functools import reduce
from operator import xor

from ..binary import FormatError, Limits
from ..constants import MM_ANISOTROPIC
from ..emf import Metafile as EnhancedMetafile
from ..emf import loader as emf_loader
from ..mapping import REFERENCE_DEVICE
from ..numeric import single as f
from ..playback import Omission
from ..wmf import Metafile, RecordType, UnknownRecord
from ..wmf import loader as wmf_loader
from ..wmf.embedded import ENHANCED_METAFILE, HEADER, IDENTIFIER, MFCOMMENT
from ..wmf.player import play as play_records
from .display_recorder import DisplayRecorder
from .graphics import Graphics
from .placement import Rect
from .player import play
from .wmf_records import WmfRecords

R = RecordType
# The records that count as drawing in the search for the picture's window.
# Saving, moving and clipping do too; text alignment and the like do not.
DRAWING = frozenset(
    {
        R.SAVEDC,
        R.RESTOREDC,
        R.INVERTREGION,
        R.PAINTREGION,
        R.SELECTCLIPREGION,
        R.LINETO,
        R.MOVETO,
        R.OFFSETCLIPRGN,
        R.FILLREGION,
        R.POLYGON,
        R.POLYLINE,
        R.EXCLUDECLIPRECT,
        R.INTERSECTCLIPRECT,
        R.ELLIPSE,
        R.FLOODFILL,
        R.RECTANGLE,
        R.SETPIXEL,
        R.FRAMEREGION,
        R.TEXTOUT,
        R.POLYPOLYGON,
        R.EXTFLOODFILL,
        R.ROUNDRECT,
        R.PATBLT,
        R.CREATEREGION,
        R.ARC,
        R.PIE,
        R.CHORD,
        R.BITBLT,
        R.DIBBITBLT,
        R.EXTTEXTOUT,
        R.STRETCHBLT,
        R.DIBSTRETCHBLT,
        R.SETDIBTODEV,
        R.STRETCHDIB,
    }
)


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
        if getattr(record, "kind", None) != R.ESCAPE or record.escape_function != MFCOMMENT or len(data) < HEADER.size:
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


def window(metafile: Metafile) -> tuple[int, int, int, int] | None:
    """The window that GDI+ guesses the picture to fill, as left, top, width and height.

    It is the last origin and the last extent that the file sets before it
    draws, or the first ones after that. A file that sets neither and draws
    one StretchBlt has the destination of that. The width or height may be
    negative for a StretchBlt only.
    """
    origin = extent = blit = None
    mode = drawn = False
    blits = 0
    for record in metafile.records:
        unknown = isinstance(record, UnknownRecord)
        function = record.function if unknown else record.function()
        if function in (R.SETWINDOWORG, R.SETWINDOWEXT, R.SETMAPMODE) and unknown:
            return None
        if function == R.SETWINDOWORG and not (drawn and origin is not None):
            origin = record.x, record.y
        elif function == R.SETWINDOWEXT and not (drawn and extent is not None):
            extent = record.x, record.y
        elif function == R.SETMAPMODE:
            mode = True
        elif function in DRAWING:
            drawn = True
            if function == R.STRETCHBLT:
                payload = record.data if unknown else record.payload()
                if len(payload) < 22 and not blits:
                    return None
                blits += 1
                if blits == 1:
                    # The words of a transfer with a source, whether it has one or not.
                    height, width, top, left = struct.unpack_from("<4h", payload, 12)
                    blit = left, top, width, height
        if drawn and mode and origin is not None and extent is not None:
            break
    if extent is not None:
        left, top = origin or (0, 0)
        result = left, top, abs(extent[0]), abs(extent[1])
    elif origin is None and blits == 1:
        result = blit
    else:
        return None
    return result if result[2] and result[3] else None


def converted(metafile: Metafile, graphics: Graphics, limits: Limits, strict: bool):
    """GDI's recording of a WMF on the display, and the omissions of making it.

    The recording's window is the one that ``window`` finds, with a frame to
    match, or else the whole display, with the bounds of the drawing as frame.
    """
    recorder = DisplayRecorder(
        device=REFERENCE_DEVICE,
        max_objects=limits.max_objects,
        max_saved_states=limits.max_saved_states,
        trace_calls=False,
        fonts=graphics.fonts,
    )
    found = window(metafile)
    pixels = REFERENCE_DEVICE.pixels
    area, frame = found or (0, 0, *pixels), None
    left, top, width, height = area
    if width < 0:
        left, width = left + width, -width
    if height < 0:
        top, height = top + height, -height
    if found:
        # Pixels to the hundredth of a millimetre.
        across, down = (
            f(f(size / length) / 100) for size, length in zip(pixels, REFERENCE_DEVICE.millimetres, strict=True)
        )
        edges = (left, across), (top, down), (left + width - 1, across), (top + height - 1, down)
        frame = tuple(math.floor(f(f(edge / scale) + 0.5)) for edge, scale in edges)
    recorder.set_map_mode(MM_ANISOTROPIC)
    recorder.set_viewport_origin(left, top)
    recorder.set_viewport_extent(width, height)
    recorder.set_window_origin(left, top)
    recorder.set_window_extent(width, height)
    omissions = play_records(metafile, recorder, strict=strict, limits=limits)
    return recorder.metafile(frame=frame), omissions


def _embedded(source: bytes, metafile: Metafile, limits: Limits) -> EnhancedMetafile | None:
    data = embedded_emf(source, metafile)
    if data is None or not emf_loader.accepts(data[: emf_loader.HEADER_BYTES]):
        return None
    try:
        return emf_loader.read(data, limits)
    except FormatError:
        return None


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
        context = graphics.gdi_context()
        left, top, right, bottom = rect
        context.intersect_clip_rect(left=left, top=top, right=right, bottom=bottom)
        context.set_meta_region()  # No clip of the file reaches beyond the target.
        player = WmfRecords(metafile, context, strict=strict, limits=limits, rect=rect, bounds=bounds)
        player.begin()
        omissions = player.run()
        graphics.composite(context)
        return omissions
    source = data[wmf_loader.PLACEABLE_SIZE :] if data.startswith(wmf_loader.PLACEABLE_KEY) else data
    omissions = ()
    picture = _embedded(source, metafile, limits)
    if picture is None:
        picture, omissions = converted(metafile, graphics, limits, strict)
    return omissions + play(picture, graphics, strict=strict, limits=limits, rect=rect)
