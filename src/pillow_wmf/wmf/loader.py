"""Load WMF data for rendering: identify it from its headers, then play it."""

import struct

from ..emf import Metafile as EnhancedMetafile
from ..emf import loader as emf_loader
from ..placement import Placement as Placement
from .binary import FormatError, Limits, Reader, ResourceLimitError
from .embedded import enhanced_metafile
from .file import Header, Metafile
from .player import play

FORMAT = "WMF"
PLACEABLE_KEY = b"\xd7\xcd\xc6\x9a"
PLACEABLE_SIZE = 22
# Enough to identify the format and read its placement.
HEADER_BYTES = PLACEABLE_SIZE + 18


def accepts(prefix: bytes) -> bool:
    return prefix.startswith((PLACEABLE_KEY, b"\x01\x00\x09\x00", b"\x02\x00\x09\x00"))


def placement(header: bytes) -> Placement | None:
    """Validate the headers; return the placeable area when it is usable.

    Plain WMFs have no physical size. Empty or reversed placeable bounds, or
    a zero unit density, leave the file without one too.
    """
    placeable = header.startswith(PLACEABLE_KEY)
    Header.read(Reader(header[PLACEABLE_SIZE:] if placeable else header), Limits())
    if placeable:
        left, top, right, bottom, inch = struct.unpack_from("<4hH", header, 6)
        if right > left and bottom > top and inch:
            return Placement((left, top, right, bottom), inch)
    return None


def read(data: bytes, limits: Limits | None = None) -> Metafile:
    """Read for an explicitly sized DC; the placeable wrapper is not GDI data.

    Keep codec validation strict for callers inspecting the wrapper. Native
    playback receives only the enclosed WMF, independent of wrapper checksum,
    physical units or suggested bounds. Byte limits still include the wrapper.
    """
    limits = limits if limits is not None else Limits()
    if not isinstance(data, bytes):
        raise TypeError("Input must be immutable bytes")
    if len(data) > limits.max_bytes:
        raise ResourceLimitError("File byte limit exceeded")
    if data.startswith(PLACEABLE_KEY):
        if len(data) < PLACEABLE_SIZE:
            raise FormatError("Truncated placeable WMF header")
        data = data[PLACEABLE_SIZE:]
    return Metafile.from_bytes(data, limits=limits)


def picture(data: bytes, limits: Limits | None = None) -> tuple[Metafile, EnhancedMetafile | None]:
    """Read the WMF and the embedded EMF that replaces its records, if any.

    An intact GetWinMetaFileBits wrapper (see ``embedded``) whose data reads
    as an EMF is the picture, as SetWinMetaFileBits returns it; otherwise the
    WMF records are. Choosing before drawing means a damaged wrapper falls
    back to the records without partial art from either representation.
    """
    limits = limits if limits is not None else Limits()
    metafile = read(data, limits)
    source = data[PLACEABLE_SIZE:] if data.startswith(PLACEABLE_KEY) else data
    embedded = enhanced_metafile(source, metafile)
    if embedded is None or not emf_loader.accepts(embedded[: emf_loader.HEADER_BYTES]):
        return metafile, None
    try:
        return metafile, emf_loader.read(embedded, limits)
    except ResourceLimitError:
        raise
    except FormatError:
        return metafile, None


def play_into(context, data: bytes, area: Placement | None, limits: Limits | None = None) -> None:
    """Render completely into a fresh context.

    An embedded EMF chosen by ``picture`` is fitted to the whole context, as
    EMF loading does. Otherwise the records play with any placement mapped
    onto the context; records can override that initial mapping. Unsupported
    drawing raises rather than leaving partial art.
    """
    metafile, enhanced = picture(data, limits)
    if enhanced is not None:
        emf_loader.fit(enhanced, context, limits)
        return
    if area is not None:
        left, top, right, bottom = area.bounds
        context.mapping.window_origin = (left, top)
        context.mapping.window_extent = (right - left, bottom - top)
    play(metafile, context, strict=True, limits=limits)
