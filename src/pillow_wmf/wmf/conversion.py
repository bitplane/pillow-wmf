"""An EMF converted to a WMF, as GetWinMetaFileBits does it.

The EMF plays into a DC whose drawing calls write WMF records, with every point
in pixels of the reference device or fractions of them. So the WMF has no transforms, paths or
curves: they are worked out here as they are for drawing.
"""

from dataclasses import astuple, replace
from fractions import Fraction
from math import floor

from ..arguments import mapping_mode
from ..binary import ResourceLimitError
from ..constants import MM_ANISOTROPIC, MM_ISOTROPIC
from ..emf.file import Metafile as EnhancedMetafile
from ..emf.plus_header import has_fallback
from ..emf.records import record_type
from ..emf.transform import check_device
from ..gdi import UnsupportedOperation
from ..limits import Limits
from ..mapping import REFERENCE_DEVICE, ReferenceDevice
from ..options import check_metafile, check_options
from ..playback import Omission
from ..text import FontCollection
from .conversion_playback import Converter
from .conversion_sparing import spared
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
    fonts: FontCollection | None = None,
    limits: Limits | None = None,
    as_windows: bool = False,
    omissions: list[Omission] | None = None,
) -> Metafile:
    """Convert an EMF to a WMF, as GetWinMetaFileBits does.

    The WMF is in the units of the mapping ``mode`` on the reference ``device``. MM_ISOTROPIC and MM_ANISOTROPIC
    have none of their own: there, a unit is a fraction of a pixel, and a placeable header tells the size of the
    picture. A file for MM_ISOTROPIC leaves it to the program that plays it to set that mode, along with a viewport.

    With ``embed`` its first comments hold the EMF itself, which Windows and this library then read instead of the
    converted records, so one with EMF+ records alone has GDI records added there too. Give the ``fonts`` that the
    picture is to be drawn with, as some text is recorded with the places of its letters. The ``limits`` are those that
    hold for drawing it.

    What a WMF cannot hold raises ``UnsupportedOperation``, or, if there is a list of ``omissions``, goes into that and
    is left out. An EMF with EMF+ records alone is converted from what they draw, by ``emfplus.dual``, and one that this
    refuses is such a loss. A bitmap that AlphaBlend mixes with what is below gets the colours that it has on what the
    picture draws before, on white paper. With ``as_windows`` the file is the one that Windows writes, without a word
    about what it loses.
    """
    check_metafile(metafile, EnhancedMetafile)
    check_options(device=device, fonts=fonts, limits=limits, omissions=omissions)
    mode = mapping_mode(mode)
    check_device(metafile.header)
    source, refused = (metafile, None) if as_windows else _with_gdi(metafile, fonts, limits, strict=omissions is None)
    fractions = not as_windows and mode >= MM_ISOTROPIC
    edges = frame_edges(metafile.header, device)
    fineness = _fineness(edges[2] - edges[0], edges[3] - edges[1]) if fractions else 1
    while True:
        # A picture far from the origin has numbers too large for units this small, so it is moved there.
        moved = fractions and (fineness > _fineness(*edges) or max(map(abs, edges)) > 0x7FFF)
        origin = tuple(floor(min(pair)) for pair in (edges[::2], edges[1::2])) if moved else (0, 0)
        target = Target(
            mode,
            device,
            metafile.header,
            as_windows=as_windows,
            fonts=fonts,
            limits=limits,
            fineness=fineness,
            origin=origin,
        )
        target.extend_limits(source.byte_count)
        converter = Converter(source, target, strict=omissions is None and not as_windows, limits=limits)
        converter.plus_only &= refused is None  # Which says it already.
        found = converter.run()
        if fineness == 1 or not target.too_far:
            break
        fineness //= 2  # Something lies farther out than the picture does.
    if target.lost and omissions is None and not as_windows:
        index, _, reason = target.lost
        raise UnsupportedOperation(f"Record {index}: {reason}")
    if omissions is not None:
        omissions.extend((refused,) if refused else ())
        omissions.extend(found)
    frame = target.units.frame(metafile.header, as_windows=as_windows)
    # A page of MM_ISOTROPIC would count upwards until its viewport is set, and that is up to who plays the file.
    start = frame[1:] if mode == MM_ISOTROPIC and not as_windows else frame
    records = [*start, *(target.records if as_windows else spared(target.records))]
    found = comments(source.to_bytes(), records) if embed else Metafile.build(records)
    if as_windows or mode < MM_ISOTROPIC:
        return found
    return replace(found, placeable=_placeable(*frame[1:], fineness, device))


def _with_gdi(metafile, fonts, limits, *, strict):
    """The EMF with GDI records for what its EMF+ ones draw, if it has none, and the omission if some are refused."""
    if has_fallback(metafile):
        return metafile, None
    from .. import emfplus  # It imports this package.

    refused = []
    try:
        made = emfplus.dual(metafile, fonts=fonts, limits=limits, omissions=None if strict else refused)
    except ResourceLimitError:
        raise
    except (UnsupportedOperation, ValueError) as error:
        if strict:
            raise
        reason = f"The EMF+ records are left out, for there are no GDI records for them: {error}"
        return metafile, Omission(0, record_type(metafile.records[0]), reason)
    if not refused:
        return made, None
    names = {kind: kind.name for kind in emfplus.RecordType}
    places = {}  # The records of the EMF with each kind of loss.
    for index, kind, reason in map(astuple, refused):
        places.setdefault(f"{names.get(kind, hex(kind))}, {reason}", {})[index] = None
    lost = "; ".join(f"{loss} (record {', '.join(map(str, indexes))})" for loss, indexes in places.items())
    first = refused[0].record_index
    reason = f"Some EMF+ records are left out, for there are no GDI records for them: {lost}"
    return made, Omission(first, record_type(metafile.records[first]), reason)


def _placeable(origin, extent, fineness, device):
    """The header that says how large the picture is, as the units of its window don't.

    It has one inch for both directions, though a pixel of the device may be higher than wide.
    """
    across, down = (Fraction(*pair) for pair in zip(device.pixels, device.millimetres, strict=True))
    left, top, width, height = origin.x, origin.y, max(1, extent.x), max(1, round(extent.y * across / down))
    inch = fineness * across * Fraction(127, 5)
    # The records set the window themselves, so a box that is too large for the header can have coarser units.
    scale = min(1, 0x7FFF / Fraction(height), 0xFFFF / inch)
    if scale < 1:
        width, height = (max(1, round(side * scale)) for side in (width, height))
    if max(left + width, top + height) > 0x7FFF:
        left = top = 0
    return PlaceableHeader(left, top, left + width, top + height, round(inch * scale))


def _fineness(*sizes):
    """How many units a pixel has, so that as many pixels as these still have 16 bits."""
    reach = max(map(abs, sizes))
    fineness = FINEST
    while fineness > 1 and reach * fineness > 0x7FFF:
        fineness //= 2
    return fineness
