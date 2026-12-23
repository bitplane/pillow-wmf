"""Pillow's entry point for the metafile formats rendered here: WMF and EMF.

Pillow's own plugin has one stub, and one name, for both.
"""

import math
import os
from functools import partial

from PIL import Image, ImageFile, WmfImagePlugin

from . import compressed, wrapped
from .emf import loader as emf_loader
from .gdi import UnsupportedOperation
from .limits import DEFAULT_LIMITS, DEFAULT_MAX_PAINTED_PIXELS
from .placement import Placement
from .playback import PlaybackError, PlaybackMode
from .render import draw
from .saving import DEFAULT_DPI, emf_bytes, wmf_bytes
from .system_fonts import SystemFontCollection
from .wmf import FormatError
from .wmf import loader as wmf_loader

# Of a file that says nothing about its size.
DEFAULT_SIZE = (128, 128)
COMPRESSED_EXTENSIONS = (".wmz", ".emz")
CLIPBOARD_EXTENSION = ".clp"


def _resolution(dpi) -> tuple[float, float]:
    """The horizontal and vertical resolution that a ``dpi`` option gives as one number or a pair."""
    pair = tuple(dpi) if isinstance(dpi, (tuple, list)) else (dpi, dpi)
    if len(pair) != 2 or any(not math.isfinite(v) or v <= 0 for v in pair):
        raise ValueError("DPI must contain two positive finite values")
    return pair


class WmfImageFile(ImageFile.ImageFile):
    """An opened WMF, compressed or not, drawn by ``load``. It may still have its clipboard or OLE header.

    Saving it, in this format too, writes the pixels that were drawn and not
    the records. ``Metafile.from_bytes`` reads those, and writes them again.
    """

    format = "WMF"
    format_description = "Windows Metafile"
    # Identifies the format from a prefix, reads the declared placement from
    # the headers, and plays the whole file into a context.
    _loader = wmf_loader
    # As Office names it in its documents. Pillow has room for one type for each format, that of a plain file.
    _compressed_mime = "image/x-wmz"

    @classmethod
    def _accepts(cls, prefix):
        # What is compressed or in a wrapper shows when it is opened.
        return cls._loader.accepts(prefix) or wrapped.accepts(prefix)

    def _open(self):
        # Identify from the headers only; load() reads and checks the records.
        data, stored, pict = wrapped.read(self.fp, self._loader.HEADER_BYTES)
        if not self._loader.accepts(data):
            raise SyntaxError(f"No {self.format} header")
        if stored is not None:
            self.custom_mimetype = self._compressed_mime
        try:
            self._placement = self._loader.placement(data)
        except FormatError as error:
            raise SyntaxError(str(error)) from error
        # What gives the picture its real size: the placement, the clipboard, or the frame of an embedded EMF.
        self._frame = self._placement
        # The resolution GDI draws at whatever the size, for a page in real units.
        self._page_dpi = None
        self._size = DEFAULT_SIZE
        if self._placement is not None:
            left, top, right, bottom = self._placement.bounds
            inch = self._placement.units_per_inch
            self._size = self._placement.size or (
                max(1, (right - left) * 72 // inch),
                max(1, (bottom - top) * 72 // inch),
            )
            self.info["wmf_bbox"] = self._placement.bounds
        else:
            data, *_ = wrapped.read(self.fp, wmf_loader.PAGE_BYTES)
            page = wmf_loader.page(data, Image.MAX_IMAGE_PIXELS or DEFAULT_MAX_PAINTED_PIXELS, pict)
            if isinstance(page, Placement):
                self._frame = page
            elif page is not None:
                self._page_dpi = page.dpi
            if page is not None:
                self._size = page.size
        self._set_dpi(PlaybackMode.GDI)
        self._mode = "RGB"

    def _set_dpi(self, playback):
        """Work out ``info["dpi"]`` from the picture's real size and its pixels; without a real size there is none."""
        # GDI+ fits what is drawn to the canvas, so the units of a page mean nothing then.
        dpi = self._page_dpi if playback == PlaybackMode.GDI else None
        if self._frame is not None:
            left, top, right, bottom = self._frame.bounds
            if right > left and bottom > top:
                inch = self._frame.units_per_inch
                dpi = (self.size[0] * inch / (right - left), self.size[1] * inch / (bottom - top))
        self.info.pop("dpi", None)
        if dpi is not None:
            self.info["dpi"] = dpi

    def load(
        self,
        *,
        size=None,
        dpi=None,
        fonts=None,
        playback=None,
        background=None,
        transparent=None,
        gdiplus_version=None,
        limits=None,
    ):
        """Rasterize once; choose size or placement DPI before the first load.

        The default size of a WMF with a placeable header is its bounds at 72
        dots per inch, and that of an EMF its picture frame in pixels of the
        device it was made on. The clipboard or OLE header of a WMF counts like
        a placeable header, or gives only a shape if its size is negative, and
        with a mapping mode that has units, the size is in those at 96 dots per
        inch, as GDI draws them. Other WMFs take the size or shape of the page
        that their first records set, the longer side 1024 pixels if only the
        shape is known, and are 128 pixels square if they set none. Records
        can override the initial mapping.

        ``info["dpi"]`` is the pair of the horizontal and vertical resolution,
        before loading and after, where the file has a real size.
        ``info["wmf_bbox"]`` holds the bounds of a placeable header in its own
        units, or the frame of an EMF in 0.01 mm.

        Opening validates only the headers; records are read and parsed here,
        so malformed records, like unsupported drawing, raise OSError rather
        than returning partial art. Invalid caller options raise ValueError.
        ``playback`` is "gdi", "gdi+" or "gdi+window", and by default the one that
        ``render`` chooses, which also describes ``info["wmf_playback"]`` and the
        other entries of ``info``. ``background`` is the colour of the page, white
        by default. ``transparent=True`` leaves the page out, which gives an image
        in mode RGBA instead of RGB. ``gdiplus_version`` is 1, the default, or 2,
        and has no effect on a file that GDI draws. ``limits`` is needed for a file
        of more than 64 MiB, or one that takes unusually long to draw. All are as
        in ``render``.

        Once it is drawn, the picture stays as it is: ``load`` without options
        does nothing more, and with any raises ValueError. After an error it can
        be called again, with every option anew.
        """
        if self._im is not None:
            options = size, dpi, fonts, playback, background, transparent, gdiplus_version, limits
            if any(option is not None for option in options):
                raise ValueError(f"{self.format} is already loaded; reopen it to change rendering options")
            return Image.Image.load(self)
        if size is not None and dpi is not None:
            raise ValueError("Specify size or dpi, not both")
        target = self.size if size is None else size
        if dpi is not None:
            if self._frame is None:
                raise ValueError("DPI requires valid placeable bounds; use size instead")
            density = _resolution(dpi)
            left, top, right, bottom = self._frame.bounds
            target = tuple(
                max(1, int(extent * value / self._frame.units_per_inch))
                for extent, value in zip((right - left, bottom - top), density, strict=True)
            )
        if len(target) != 2 or any(not isinstance(v, int) or isinstance(v, bool) or v <= 0 for v in target):
            raise ValueError("Size must contain two positive integers")
        target = tuple(target)
        Image._decompression_bomb_check(target)
        fonts = SystemFontCollection() if fonts is None else fonts
        playback = None if playback is None else PlaybackMode(playback)
        try:
            # Bound the read before parsing; header sizes are only advisory.
            data, limits, pict = wrapped.read_file(self.fp, limits or DEFAULT_LIMITS)
            image = draw(
                self._loader,
                data,
                target,
                playback,
                placement=self._placement,
                map_mode=pict and pict.mode,
                fonts=fonts,
                background=background,
                transparent=transparent,
                gdiplus_version=1 if gdiplus_version is None else gdiplus_version,
                limits=limits,
            )
        except (UnsupportedOperation, PlaybackError, FormatError) as error:
            raise OSError(f"Cannot render {self.format}: {error}") from error
        self._im = image.im
        self._mode = image.mode
        self._size = target
        self.info.update(image.info)
        self._set_dpi(self.info["wmf_playback"])
        if self._exclusive_fp:
            self.fp.close()
        self.fp = None
        return Image.Image.load(self)


class EmfImageFile(WmfImageFile):
    """An opened EMF, with or without EMF+ records: all else is as for a WMF."""

    format = "EMF"
    format_description = "Enhanced Metafile"
    _loader = emf_loader
    _compressed_mime = "image/x-emz"


def _save(encode, image, fp, filename):
    """Write the image as ``encode`` does, unless the application gave Pillow's own plugin a handler that saves.

    It is compressed if the option ``compressed`` or else the name of the file says so, whatever its format.
    """
    if hasattr(WmfImagePlugin.WmfStubImageFile._handler, "save"):
        WmfImagePlugin._save(image, fp, filename)
        return
    extension = os.path.splitext(os.fsdecode(filename))[1].lower()
    if extension == CLIPBOARD_EXTENSION:
        raise OSError("Cannot save the image: clipboard files (.clp) can only be opened")
    dpi = image.encoderinfo.get("dpi")
    dpi = DEFAULT_DPI if dpi is None else _resolution(dpi)
    try:
        data = encode(image, dpi)
    except ValueError as error:
        raise OSError(f"Cannot save the image: {error}") from error
    compress = image.encoderinfo.get("compressed")
    if compress is None:
        compress = extension in COMPRESSED_EXTENSIONS
    fp.write(compressed.packed(data) if compress else data)


def register():
    # Importing the built-in module above first prevents lazy Pillow plugin
    # initialization from subsequently replacing these registry entries.
    for kind, encode, extensions, mime in (
        (WmfImageFile, wmf_bytes, [".wmf", ".wmz", CLIPBOARD_EXTENSION], "image/wmf"),
        (EmfImageFile, emf_bytes, [".emf", ".emz"], "image/emf"),
    ):
        Image.register_open(kind.format, kind, kind._accepts)
        Image.register_save(kind.format, partial(_save, encode))
        Image.register_extensions(kind.format, extensions)
        Image.register_mime(kind.format, mime)
