"""An EMF converted to a WMF, as GetWinMetaFileBits does it.

The EMF plays into a DC whose drawing calls write WMF records, with every point
in pixels of the reference device or fractions of them. So the WMF has no transforms, paths or
curves: they are worked out here as they are for drawing.
"""

from dataclasses import replace
from fractions import Fraction

from ..constants import (
    MM_ANISOTROPIC,
    MM_ISOTROPIC,
    MM_TEXT,
)
from ..emf.file import Metafile as EnhancedMetafile
from ..gdi import UnsupportedOperation
from ..mapping import REFERENCE_DEVICE, ReferenceDevice
from .conversion_playback import Converter
from .conversion_target import Target
from .conversion_units import FINEST, frame_edges
from .embedded import comments
from .file import Metafile, PlaceableHeader


def from_emf(
    metafile: EnhancedMetafile,
    *,
    mode: int = MM_ANISOTROPIC,
    device: ReferenceDevice = REFERENCE_DEVICE,
    embed: bool = True,
    fonts=None,
    as_windows: bool = False,
    omissions: list | None = None,
) -> Metafile:
    """Convert an EMF to a WMF, as GetWinMetaFileBits does.

    The WMF is in the units of the mapping ``mode`` on the reference ``device``. MM_ISOTROPIC and MM_ANISOTROPIC
    have none of their own: there, a unit is a fraction of a pixel, and a placeable header tells the size of the
    picture. A file for MM_ISOTROPIC leaves it to the program that plays it to set that mode, along with a viewport.

    With ``embed`` its first comments hold the EMF itself, which Windows and this library then read instead of the
    converted records. Give the ``fonts`` that the picture is to be drawn with, as some text is recorded with the
    places of its letters.

    What a WMF cannot hold raises ``UnsupportedOperation``, or, if there is a list of ``omissions``, goes into that and
    is left out. With ``as_windows`` the file is the one that Windows writes, without a word about what it loses.
    """
    if mode not in range(MM_TEXT, MM_ANISOTROPIC + 1):
        raise ValueError(f"Unknown mapping mode: {mode}")
    fineness = 1 if as_windows or mode < MM_ISOTROPIC else _fineness(metafile.header, device)
    while True:
        target = Target(mode, device, metafile.header, as_windows=as_windows, fonts=fonts, fineness=fineness)
        target.extend_limits(metafile.byte_count)
        found = Converter(metafile, target, strict=omissions is None and not as_windows).run()
        if fineness == 1 or not target.too_far:
            break
        fineness //= 2  # Something lies farther out than the picture does.
    if target.lost and omissions is None and not as_windows:
        index, _, reason = target.lost
        raise UnsupportedOperation(f"Record {index}: {reason}")
    if omissions is not None:
        omissions.extend(found)
    frame = target.units.frame(metafile.header, as_windows=as_windows)
    # A page of MM_ISOTROPIC would count upwards until its viewport is set, and that is up to who plays the file.
    start = frame[1:] if mode == MM_ISOTROPIC and not as_windows else frame
    records = [*start, *target.records]
    found = comments(metafile.to_bytes(), records) if embed else Metafile.build(records)
    if as_windows or mode < MM_ISOTROPIC:
        return found
    return replace(found, placeable=_placeable(*frame[1:], fineness, device))


def _placeable(origin, extent, fineness, device):
    """The header that says how large the picture is, as the units of its window don't.

    It has one inch for both directions, though a pixel of the device may be higher than wide.
    """
    across, down = (Fraction(*pair) for pair in zip(device.pixels, device.millimetres, strict=True))
    left, top, width, height = origin.x, origin.y, extent.x, max(1, round(extent.y * across / down))
    if max(left + width, top + height) > 0x7FFF:
        left = top = 0
    height = min(height, 0x7FFF)
    return PlaceableHeader(
        left, top, left + width, top + height, min(round(fineness * across * Fraction(127, 5)), 0xFFFF)
    )


def _fineness(header, device):
    """How many units a pixel has, so that a drawing twice as large as the picture still has 16-bit numbers."""
    reach = max(map(abs, frame_edges(header, device)))
    fineness = FINEST
    while fineness > 1 and 2 * reach * fineness > 0x7FFF:
        fineness //= 2
    return fineness
