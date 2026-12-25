"""Load WMF data for rendering: identify it from its headers, then play it."""

import struct

from ..binary import DamagedEndError, FormatError, Limits, Reader, ResourceLimitError, check_size
from ..constants import MM_ISOTROPIC
from ..emf import Metafile as EnhancedMetafile
from ..emf import loader as emf_loader
from ..placement import Placement as Placement
from .constants import RecordType
from .embedded import enhanced_metafile, first_chunk
from .file import Header, Metafile
from .fixed import Eof
from .page import PREFIX_BYTES, MetafilePict, Page, find_page, records
from .player import play
from .records import decode_record

PLACEABLE_KEY = b"\xd7\xcd\xc6\x9a"
PLACEABLE_SIZE = 22
# The type and the size of the header, and for type 0, where they say little, the version too.
SIGNATURES = (
    PLACEABLE_KEY,
    b"\x01\x00\x09\x00",
    b"\x02\x00\x09\x00",
    b"\x00\x00\x09\x00\x00\x01",
    b"\x00\x00\x09\x00\x00\x03",
)
# Enough to identify the format and read its placement.
HEADER_BYTES = PLACEABLE_SIZE + 18
# Enough to find the page of a file without a placement.
PAGE_BYTES = PLACEABLE_SIZE + PREFIX_BYTES


def accepts(prefix: bytes) -> bool:
    return prefix.startswith(SIGNATURES)


def placement(header: bytes) -> Placement | None:
    """Validate the headers; return the placeable area when it is usable.

    Plain WMFs have none: see ``page``. Empty or reversed placeable bounds, or
    a zero unit density, leave the file without one too.
    """
    placeable = header.startswith(PLACEABLE_KEY)
    Header.read(Reader(header[PLACEABLE_SIZE:] if placeable else header))
    if placeable:
        left, top, right, bottom, inch = struct.unpack_from("<4hH", header, 6)
        if right > left and bottom > top and inch:
            return Placement((left, top, right, bottom), inch)
    return None


def page(prefix: bytes, pict: MetafilePict | None = None) -> Placement | Page | None:
    """What a file without a ``placement`` says about its size in its first ``PAGE_BYTES``.

    That is the size that the clipboard gives with it, the frame of an
    embedded EMF, or else the page that the records set. The wrapper of the
    EMF is not checked, which would take the whole file: if it is damaged,
    the records are the same picture.
    """
    given = pict.page() if pict is not None else None
    if given is not None:
        return given
    source = prefix[PLACEABLE_SIZE:] if prefix.startswith(PLACEABLE_KEY) else prefix
    kind, function, payload = next(records(source), (None, 0, b""))
    embedded = first_chunk(decode_record(function, payload)) if kind == RecordType.ESCAPE else None
    if embedded is not None and emf_loader.accepts(embedded):
        try:
            return emf_loader.placement(embedded)
        except FormatError:
            pass
    return find_page(source, pict and pict.mode)


def read(data: bytes, limits: Limits | None = None) -> Metafile:
    """Read for an explicitly sized DC; the placeable wrapper is not GDI data.

    Keep codec validation strict for callers inspecting the wrapper. Native
    playback receives only the enclosed WMF, independent of wrapper checksum,
    physical units or suggested bounds. Byte limits still include the wrapper.
    Records may end at an invalid one, as natively.
    """
    limits = limits if limits is not None else Limits()
    if not isinstance(data, bytes):
        raise TypeError("Input must be immutable bytes")
    check_size(data, limits)
    if data.startswith(PLACEABLE_KEY):
        if len(data) < PLACEABLE_SIZE:
            raise FormatError("Truncated placeable WMF header")
        data = data[PLACEABLE_SIZE:]
    return Metafile.from_bytes(data, limits=limits, stop_at_invalid_size=True)


def mended(data: bytes, limits: Limits | None = None) -> bytes:
    """The file, or if its end is missing or damaged, what is ahead of that with an end of its own."""
    try:
        read(data, limits)
    except DamagedEndError as error:
        start = PLACEABLE_SIZE if data.startswith(PLACEABLE_KEY) else 0
        return data[: start + error.offset] + Eof().to_bytes()
    return data


def picture(data: bytes, limits: Limits | None = None) -> tuple[Metafile, EnhancedMetafile | None]:
    """Read the WMF and the embedded EMF that replaces its records, if any.

    An intact GetWinMetaFileBits wrapper (see ``embedded``) whose data reads
    as an EMF is the picture, as SetWinMetaFileBits returns it; otherwise the
    WMF records are. Choosing before drawing means a damaged wrapper falls
    back to the records without partial art from either representation.
    """
    limits = limits if limits is not None else Limits()
    metafile = read(data, limits)
    source = memoryview(data)[PLACEABLE_SIZE if data.startswith(PLACEABLE_KEY) else 0 :]
    return metafile, embedded_picture(source, metafile, limits)


def embedded_picture(
    source: bytes | memoryview, metafile: Metafile, limits: Limits | None = None
) -> EnhancedMetafile | None:
    """The EMF of an intact wrapper, given the bytes of the WMF without a placeable header."""
    embedded = enhanced_metafile(source, metafile)
    if embedded is None or not emf_loader.accepts(embedded[: emf_loader.HEADER_BYTES]):
        return None
    try:
        return emf_loader.read(embedded, limits)
    except ResourceLimitError:
        raise
    except FormatError:
        return None


def play_into(
    context, data: bytes, area: Placement | None, limits: Limits | None = None, map_mode: int | None = None
) -> None:
    """Render completely into a fresh context.

    An embedded EMF chosen by ``picture`` is fitted to the whole context, as
    EMF loading does. Otherwise the records play with any placement mapped
    onto the context, or in the ``map_mode`` that the clipboard gives; records
    can override that initial mapping. Unsupported drawing raises rather than
    leaving partial art.
    """
    metafile, enhanced = picture(data, limits)
    if enhanced is not None:
        emf_loader.fit(enhanced, context, limits)
        return
    if area is not None:
        left, top, right, bottom = area.bounds
        context.mapping.window_origin = (left, top)
        context.mapping.window_extent = (right - left, bottom - top)
    elif map_mode == MM_ISOTROPIC:
        # The viewport stays the whole context, as a program sets it to where it wants the picture.
        context.mapping.mode = map_mode
    elif map_mode is not None:
        context.set_map_mode(map_mode)
    play(metafile, context, strict=True, limits=limits)
