"""Convert a WMF to an EMF, as SetWinMetaFileBits does."""

from __future__ import annotations

import struct
import sys
from dataclasses import replace
from fractions import Fraction
from typing import TYPE_CHECKING

from ..arguments import group, integer, located, mapping_mode, optional
from ..constants import (
    BLACK_PEN,
    DEFAULT_PALETTE,
    DEVICE_DEFAULT_FONT,
    MM_ANISOTROPIC,
    MM_ISOTROPIC,
    MM_TEXT,
    RGN_COPY,
    SYSTEM_FONT,
    WHITE_BRUSH,
)
from ..font_requests import FontsWhenNeeded, host_fonts
from ..gdi import UnsupportedOperation
from ..mapping import IDENTITY_TRANSFORM, ReferenceDevice, rounded
from ..playback import Omission
from . import variable
from .constants import CommentIdentifier, PublicComment
from .file import Metafile
from .loader import FRAME_UNITS_PER_INCH
from .recorder import RECORDING_DEVICE, Recorder
from .transform import frame_fit

if TYPE_CHECKING:
    from ..limits import Limits
    from ..placement import Placement
    from ..text import FontCollection
    from ..wmf import Metafile as WindowsMetafile
    from ..wmf.page import Page

EXTENTS = optional(group(*[integer(32, signed=True)] * 2))
SIZED_MODES = (MM_ISOTROPIC, MM_ANISOTROPIC)
# Its identifiers, the version and the checksum of the WMF, flags and its size.
WINDOWS_METAFILE = struct.Struct("<6I")


def from_wmf(
    metafile: WindowsMetafile,
    *,
    mode: int = MM_ANISOTROPIC,
    extents: tuple[int, int] | None = None,
    device: ReferenceDevice = RECORDING_DEVICE,
    fonts: FontCollection | None = None,
    limits: Limits | None = None,
    as_windows: bool = False,
    omissions: list[Omission] | None = None,
) -> Metafile:
    """The picture of a WMF as an EMF.

    ``mode`` and ``extents`` are what the METAFILEPICT of the clipboard has
    beside a WMF: the mapping mode that it starts in, and the size of the
    picture, in 0.01 mm in the modes 7 and 8 and in units of the mode in the
    others. Extents below zero only say what shape it has. By default they are
    those of the placeable header, or else of the page that the records set.
    Without either, the frame is put around what is drawn.

    ``device`` is the one that the EMF is for. Give the ``fonts`` that the
    picture is to be drawn with, as text is recorded with the places of its
    letters. By default they are those of the system, as for drawing. The
    ``limits`` are those that hold for drawing it. An EMF in the comments of the
    WMF, as ``GetWinMetaFileBits`` puts it there, is returned as it is. Bitmaps
    and all else that a placeable WMF counts in pixels are as large as in its
    own picture.

    What an EMF cannot hold raises ``UnsupportedOperation``, or, if there is a
    list of ``omissions``, goes into that and is left out. Each of them names a
    record of ``metafile``. With ``as_windows`` the file is the one that Windows
    writes, without a word about what it loses.
    That is what ``SetWinMetaFileBits`` makes: it has no use for the page or the
    place of the placeable box, takes only extents above zero in the modes 7 and
    8, or else the size of the device, and leaves out calls that fail.
    """
    from ..limits import DEFAULT_LIMITS, Limits
    from ..options import check_metafile, check_options
    from ..picture_size import NaturalSize
    from ..wmf import Metafile as WindowsMetafile
    from ..wmf import embedded, loader
    from ..wmf.player import Playback
    from .conversion_ground import WindowsGround

    check_metafile(metafile, WindowsMetafile)
    check_options(device=device, fonts=fonts, limits=limits, omissions=omissions)
    drawn_with = fonts if fonts is not None else FontsWhenNeeded(host_fonts)
    limits = DEFAULT_LIMITS if limits is None else limits
    try:
        extents = EXTENTS(extents)
    except (TypeError, ValueError) as error:
        raise located(error, "extents") from None
    mode = mapping_mode(mode)
    prefix = metafile.to_bytes()
    metafile = replace(metafile, placeable=None)
    source = metafile.to_bytes()
    intact = loader.embedded_picture(source, metafile, Limits(max_bytes=sys.maxsize))  # Which has been read.
    if intact is not None:
        return intact

    box = loader.placement(prefix[: loader.HEADER_BYTES])
    if as_windows:
        size = extents if extents is not None or box is None else _size(box, device)
        size = size if mode in SIZED_MODES and size is not None and min(size) > 0 else None
    else:
        pict = None if extents is None else loader.MetafilePict(mode, *extents)
        page = (pict and pict.page()) or box or loader.find_page(source, mode)
        size = None if page is None else _size(page, device)
    pixels = device.pixels
    if size is not None:
        pixels = tuple(
            rounded(extent * across / (100 * length))
            for extent, across, length in zip(size, device.pixels, device.millimetres, strict=True)
        )
        if as_windows and not all(pixels):
            refusal = UnsupportedOperation if extents is None else ValueError
            raise refusal("Windows does not convert a picture of less than a pixel")
        if max(*size, *pixels) >= 2**31:
            raise ValueError("The extents are too large for an EMF")

    width = None if as_windows else max(1, pixels[0])  # Windows mirrors a page at the device's, and loses it.
    shown = pixels = tuple(max(1, side) for side in pixels)
    bounds = box.bounds if box is not None and mode in SIZED_MODES and not as_windows else None
    window = None if as_windows or mode != MM_ANISOTROPIC else _first_window(metafile)
    if box is not None and not as_windows:
        # The picture of the WMF has 72 pixels in an inch, unless one is asked for in another size.
        shown = NaturalSize.placed(box).full

    def prepare(context):
        context.set_map_mode(mode)
        _set_page(context, shown, bounds, window)

    fineness, first = 1, None  # In how many units the page has each of its own.
    while True:
        recorder = Recorder(device=device, as_windows=as_windows, page_width=width, fineness=fineness)
        recorder.fonts = drawn_with
        recorder.hold_to(limits)
        recorder.extend_limits(metafile.byte_count)
        frame = None if size is None else (0, 0, *size)
        if frame is not None and not as_windows:
            recorder.played = frame_fit(
                recorder.metafile(frame=frame).header, (0, 0, *(max(1, side) for side in pixels))
            )
            if recorder.played != IDENTITY_TRANSFORM:  # Playback takes a frame that is hardly larger as the same.
                recorder.stretch = tuple(
                    Fraction(side * across, 100 * length * max(1, pixel))
                    for side, across, length, pixel in zip(size, device.pixels, device.millimetres, pixels, strict=True)
                )
        # Windows can give the WMF back from this comment, but not if it was itself made from an EMF.
        commented = mode == MM_ANISOTROPIC and not (metafile.records and embedded.is_chunk(metafile.records[0]))
        if commented:
            recorder.records.append(_comment(metafile, source))
        if mode != MM_TEXT or recorder.stretch != (1, 1) or fineness > 1:
            recorder.set_map_mode(mode)
        _set_page(recorder, pixels, bounds, window)
        if box is not None and not as_windows:
            recorder.picture_pixel = tuple(map(Fraction, pixels, shown))
        if not as_windows:
            recorder.ground = WindowsGround(metafile, shown, prepare, limits=limits, fonts=drawn_with)
        playback = Playback(metafile, recorder, strict=omissions is None and not as_windows, limits=limits)
        play_all(playback, recorder, recorder._state.text_state.font)
        if first is not None and recorder.resized > first[0].resized:
            recorder, playback = first  # A font without outlines may have others stand in, which are smaller there.
        needed = max(recorder.needed, recorder.needed_by_letters)
        if as_windows or fineness > 1 or needed == 1:
            break
        if recorder.needed == 1:
            first = recorder, playback
        fineness = needed  # An edge of a box or a letter lies between the units of the page.
    if omissions is not None:
        omissions.extend(playback.omissions.result())
    result = recorder.metafile(frame=frame)
    if commented:
        total = sum(struct.unpack(f"<{result.header.size // 4}I", result.to_bytes()))
        result = replace(result, records=(_comment(metafile, source, -total & 0xFFFFFFFF), *result.records[1:]))
    return result


def _set_page(context, size, bounds, window=None) -> None:
    """The viewport and the window that the records of a WMF find, by the bounds of its placeable box if it has one."""
    context.set_viewport_extent(*size)
    if bounds is None:
        context.set_window_extent(*(window or size))
    else:
        left, top, right, bottom = bounds
        context.set_window_origin(left, top)
        context.set_window_extent(right - left, bottom - top)


def _first_window(metafile: WindowsMetafile) -> tuple[int, int] | None:
    """The window extent that the WMF sets before anything depends on the one it starts with, or None.

    LibreOffice scales a font by the window that there is when the font is made, which many programs do first.
    """
    from ..wmf.constants import RecordType
    from ..wmf.records import UnknownRecord

    before = {
        RecordType.CREATEBRUSHINDIRECT,
        RecordType.CREATEFONTINDIRECT,
        RecordType.CREATEPALETTE,
        RecordType.CREATEPENINDIRECT,
        RecordType.DELETEOBJECT,
        RecordType.SELECTOBJECT,
        RecordType.SELECTPALETTE,
        RecordType.SETBKCOLOR,
        RecordType.SETBKMODE,
        RecordType.SETPOLYFILLMODE,
        RecordType.SETROP2,
        RecordType.SETSTRETCHBLTMODE,
        RecordType.SETTEXTALIGN,
        RecordType.SETTEXTCOLOR,
        RecordType.SETWINDOWORG,
    }
    for record in metafile.records:
        if isinstance(record, UnknownRecord):
            continue
        if record.kind == RecordType.SETWINDOWEXT:
            return (record.x, record.y) if record.x and record.y else None
        no_spacing = record.kind == RecordType.SETTEXTJUSTIFICATION and not (record.break_count or record.break_extra)
        no_change = record.kind == RecordType.SETMAPMODE and record.mode == MM_ANISOTROPIC
        if record.kind not in before and not no_spacing and not no_change:
            return None
    return None


def _size(page: Placement | Page, device: ReferenceDevice) -> tuple[int, int]:
    """The size of a picture in 0.01 mm. One of so many pixels has them on the device."""
    if hasattr(page, "bounds"):
        left, top, right, bottom = page.bounds
        return tuple(
            max(1, rounded(side * FRAME_UNITS_PER_INCH / page.units_per_inch)) for side in (right - left, bottom - top)
        )
    return tuple(
        max(1, rounded(side * 100 * length / across))
        for side, length, across in zip(page.size, device.millimetres, device.pixels, strict=True)
    )


def _comment(metafile: WindowsMetafile, source: bytes, checksum: int = 0) -> variable.Comment:
    """The comment with the WMF. The checksum is to make the DWORDs of the whole EMF add up to zero."""
    kinds = CommentIdentifier.PUBLIC, PublicComment.WINDOWS_METAFILE
    return variable.Comment(WINDOWS_METAFILE.pack(*kinds, metafile.header.version, checksum, 0, len(source)) + source)


def play_all(playback, recorder: Recorder, font=None) -> None:
    """Play all of the WMF, then undo what it left behind, in the order that Windows does.

    ``font`` is the one in the state of the recorder that its DC starts with.
    """
    from ..wmf.variable import PolyPolygon

    for index, record in enumerate(playback.metafile.records):
        if isinstance(record, PolyPolygon) and not record.polygons and not record.trailing:
            continue  # Windows leaves out a count of zero that ends the record, but not one with more after it.
        if recorder.ground is not None:
            recorder.ground.index = index
        if not playback.play_record(index, record):
            break
    for index in BLACK_PEN, WHITE_BRUSH:
        recorder.select_object(recorder.get_stock_object(index))
    recorder.select_palette(recorder.get_stock_object(DEFAULT_PALETTE))
    if recorder._state.text_state.font is not font:
        recorder.select_object(
            recorder.get_stock_object(DEVICE_DEFAULT_FONT if recorder.device.printer else SYSTEM_FONT)
        )
    recorder.ext_select_clip_region(None, RGN_COPY)
    if playback.levels:
        recorder.restore_dc(-len(playback.levels))
    for handle in playback.slots:
        if handle not in (playback.EMPTY, playback.UNAVAILABLE):
            recorder.delete_object(handle)
