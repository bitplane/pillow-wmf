"""Play a WMF or an EMF into what draws it, records it or lists its calls."""

import os
import sys
from dataclasses import replace
from typing import TYPE_CHECKING, BinaryIO

from .arguments import group, integer, located
from .constants import MM_ANISOTROPIC
from .embedded_fonts import NO_FONTS
from .emf import Metafile as EnhancedMetafile
from .emf import loader as emf_loader
from .emf.player import play as play_enhanced
from .gdi import GDI
from .playback import Omission
from .wmf import Metafile as WindowsMetafile
from .wmf import loader as wmf_loader
from .wmf.player import play as play_windows
from .wrapped import only_page, opened, read_file

if TYPE_CHECKING:
    from .emfplus import Graphics, Recorder

RECT = group(*[integer(32, signed=True)] * 4)


def play(
    metafile: WindowsMetafile | EnhancedMetafile | str | os.PathLike[str] | bytes | BinaryIO,
    target: "GDI | Graphics | Recorder",
    *,
    page: int = 0,
    rect: tuple[int, int, int, int] | None = None,
    strict: bool = False,
) -> tuple[Omission, ...]:
    """Draw a picture on part of another, or record it; return what could not be, which ``strict`` raises instead.

    ``metafile`` is a ``Metafile``, or a file as ``render`` takes it: its path,
    an open one or its bytes, compressed or not. ``target`` says how it plays:

    * As GDI plays it into a ``RasterContext``, which draws, a ``Recorder``, a
      ``RecordingContext``, which does both, a ``TraceContext``, or any ``GDI``.
      EMF+ records are ignored.
    * As GDI+ draws it on an ``emfplus.Graphics``.
    * Into an ``emfplus.Recorder``, so that its file draws the same. The records
      of an EMF+ file go into it, and it is in the same state afterwards. A file
      without EMF+, or for another resolution, goes in whole as a metafile image,
      and so does one that draws with GDI after a GetDC, except into a new
      recorder without ``rect``. The GDI records that a dual file has as well are
      lost, and returned.

    ``page`` is which one of a spool file, from 0, as in ``render``. The fonts that
    the file has for it come before those of the target.

    ``rect`` is where: the left, top, right and bottom in pixels of the target. By
    default it is all of the target's picture, or for an EMF that goes to a target
    without one, such as a ``Recorder``, the size of its frame. The frame of an EMF
    fills it, and so do the bounds of a placeable WMF on a ``Graphics``. For GDI, a
    WMF only has the window that its records set, or else a unit for each pixel.
    GDI also draws what a picture has outside it; a ``Graphics`` leaves that out.

    A ``GDI`` with a ``rect`` is afterwards in the state that it was in, ready for
    another picture beside this one. Without, the file plays as the target's own
    and leaves its state there: that is how to copy one into a ``Recorder``. A WMF
    then plays in the mapping that the target has, as PlayMetaFile does, which in a
    new one covers all of its picture.

    What a ``Recorder`` of an EMF has no call for, such as OpenGL and EMF+ records,
    is returned as well when an EMF is played into it. As it draws nothing with
    GDI, ``strict`` doesn't raise it.

    The ``limits`` of the target are for the file too. A ``Metafile``, which has
    been read already, may be of any size. A WMF that is given as a file and
    carries an intact embedded EMF plays as that, as ``render`` draws it; as a
    ``Metafile`` it plays its own records into a ``GDI``.
    """
    if rect is not None:
        try:
            rect = RECT(rect)
        except (TypeError, ValueError) as error:
            raise located(error, "rect") from None
    if not isinstance(target, GDI):
        # A third of the package's import time.
        from . import emfplus

        if not isinstance(target, emfplus.Graphics | emfplus.Recorder):
            expected = "a GDI context, an emfplus.Graphics or an emfplus.Recorder"
            raise TypeError(f"Expected {expected} to play into, not {type(target).__name__}")
    limits, map_mode, carried = target.limits, None, NO_FONTS
    if isinstance(metafile, WindowsMetafile | EnhancedMetafile):
        only_page(page)
        limits = replace(limits, max_bytes=sys.maxsize)
    else:
        with opened(metafile) as stream:
            metafile, limits, pict, carried, _ = read_file(stream, limits, page)
        if emf_loader.accepts(metafile[: emf_loader.HEADER_BYTES]):
            metafile = emf_loader.read(metafile, limits)
        elif pict is not None:
            map_mode = pict.mode
    with carried.lent_to(target):
        return _play(metafile, target, rect, map_mode, strict=strict, limits=limits)


def _play(metafile: WindowsMetafile | EnhancedMetafile | bytes, target, rect, map_mode: int | None, **options):
    if not isinstance(target, GDI):
        from . import emfplus

        if isinstance(target, emfplus.Recorder):
            from .emfplus.replay import play as draw_enhanced
            from .emfplus.replay import play_wmf as draw_windows
        else:
            from .emfplus.player import play as draw_enhanced
            from .emfplus.wmf_picture import play_wmf as draw_windows

        if isinstance(metafile, EnhancedMetafile):
            return draw_enhanced(metafile, target, rect=rect, **options)
        return draw_windows(metafile, target, rect=rect, map_mode=map_mode, **options)
    if isinstance(metafile, bytes):
        records, embedded = wmf_loader.picture(metafile, options["limits"])
        metafile = records if embedded is None else embedded
    if rect is not None:
        saved = target.save_dc()
        try:
            return _play_gdi(metafile, target, rect, map_mode, **options)
        finally:
            target.restore_dc(saved)
    size = getattr(target, "size", None)
    if size is not None and (map_mode is not None or isinstance(metafile, EnhancedMetafile)):
        rect = 0, 0, *size
    return _play_gdi(metafile, target, rect, map_mode, **options)


def _play_gdi(metafile: WindowsMetafile | EnhancedMetafile, target: GDI, rect, map_mode: int | None, **options):
    if isinstance(metafile, EnhancedMetafile):
        return play_enhanced(metafile, target, rect=rect, **options)
    if rect is not None or map_mode is not None:
        target.set_map_mode(MM_ANISOTROPIC if map_mode is None else map_mode)
    if rect is not None:
        left, top, right, bottom = rect
        size = right - left, bottom - top
        target.set_window_origin(0, 0)
        target.set_viewport_origin(left, top)
        target.set_window_extent(*size)
        target.set_viewport_extent(*size)
    return play_windows(metafile, target, **options)
