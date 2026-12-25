"""Load EMF data for rendering: identify it from its header, then play it."""

from collections.abc import Callable
from dataclasses import replace

from ..binary import DamagedEndError, FormatError, Limits
from ..placement import Placement
from .file import HEADER_SIZE, Header, Metafile
from .file import accepts as accepts
from .player import play
from .transform import natural_size
from .variable import Eof

# The base header object: enough for the frame and reference device.
HEADER_BYTES = HEADER_SIZE
# The most to read for a description. One that goes further is only read when the picture is drawn.
DESCRIBED_BYTES = 1 << 16
FRAME_UNITS_PER_INCH = 2540  # The frame is in 0.01 mm.


def placement(header: bytes) -> Placement:
    """The picture frame, and its size in reference-device pixels as the default."""
    header, _ = Header.base(header)
    if any(value <= 0 for value in (*header.device, *header.millimetres)):
        raise FormatError("EMF header has no reference device size")
    return Placement(header.frame, FRAME_UNITS_PER_INCH, natural_size(header))


def names(header: bytes, read_start: Callable[[int], bytes]) -> tuple[str, str] | None:
    """The application and the title that a file names, if any. Only then is it read again, as far as those go."""
    header, size = Header.base(header)
    end = header.description_offset + 2 * header.description_length
    if not header.description_length or end > min(size, DESCRIBED_BYTES):
        return None
    return replace(header, extra=read_start(end)[HEADER_SIZE:]).names


def read(data: bytes, limits: Limits | None = None) -> Metafile:
    """Read for playback: records end at an invalid record size, as natively."""
    return Metafile.from_bytes(data, limits=limits, stop_at_invalid_size=True)


def mended(data: bytes, limits: Limits | None = None) -> bytes:
    """The file, or if its end is missing or damaged, what is ahead of that with an end of its own."""
    try:
        Metafile.from_bytes(data, limits=limits)
    except DamagedEndError as error:
        return data[: error.offset] + Eof().to_bytes()
    return data


def fit(metafile: Metafile, context, limits: Limits | None = None) -> None:
    """Play completely into a fresh context, its frame fitted to the whole surface.

    Unsupported drawing raises rather than leaving partial art.
    """
    play(metafile, context, strict=True, limits=limits, rect=(0, 0, context.surface.width, context.surface.height))
