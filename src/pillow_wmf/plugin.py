"""Pillow's entry point for the metafile formats rendered here: WMF and EMF.

Input no loader accepts remains with Pillow's existing handler.
"""

import math

from PIL import Image, ImageFile, WmfImagePlugin

from .emf import loader as emf_loader
from .gdi import UnsupportedOperation
from .limits import DEFAULT_MAX_PAINTED_PIXELS
from .placement import Placement
from .playback import PlaybackError, PlaybackMode
from .render import draw
from .system_fonts import SystemFontCollection
from .wmf import FormatError, Limits
from .wmf import loader as wmf_loader

# Each loader identifies its format from a prefix, reads the declared
# placement from the headers, and plays the whole file into a context.
LOADERS = (wmf_loader, emf_loader)
HEADER_BYTES = max(loader.HEADER_BYTES for loader in LOADERS)
# Of a file that says nothing about its size.
DEFAULT_SIZE = (128, 128)


def _loader(prefix):
    return next((loader for loader in LOADERS if loader.accepts(prefix)), None)


class WmfImageFile(ImageFile.ImageFile):
    format = "WMF"
    format_description = "Windows Metafile"

    def _open(self):
        # Identify from the headers only; load() reads and checks the records.
        data = self.fp.read(HEADER_BYTES)
        self._loader = _loader(data)
        if self._loader is None:
            raise SyntaxError("Not a supported metafile")
        try:
            self._placement = self._loader.placement(data)
        except FormatError as error:
            raise SyntaxError(str(error)) from error
        # What gives the picture its real size: the placement, or the frame of an embedded EMF.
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
            data += self.fp.read(wmf_loader.PAGE_BYTES - len(data))
            page = wmf_loader.page(data, Image.MAX_IMAGE_PIXELS or DEFAULT_MAX_PAINTED_PIXELS)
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

    def load(self, *, size=None, dpi=None, fonts=None, playback=None):
        """Rasterize once; choose size or placement DPI before the first load.

        The default size of a WMF with a placeable header is its bounds at 72
        dots per inch, and that of an EMF its picture frame in pixels of the
        device it was made on. Other WMFs take the size or shape of the page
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
        other entries of ``info``.
        """
        if self._im is not None:
            if any(option is not None for option in (size, dpi, fonts, playback)):
                raise ValueError(f"{self._loader.FORMAT} is already loaded; reopen it to change rendering options")
            return Image.Image.load(self)
        if size is not None and dpi is not None:
            raise ValueError("Specify size or dpi, not both")
        target = self.size if size is None else size
        if dpi is not None:
            if self._frame is None:
                raise ValueError("DPI requires valid placeable bounds; use size instead")
            density = dpi if isinstance(dpi, tuple) else (dpi, dpi)
            if len(density) != 2 or any(not math.isfinite(v) or v <= 0 for v in density):
                raise ValueError("DPI must contain two positive finite values")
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
            self.fp.seek(0)
            data = self.fp.read(Limits().max_bytes + 1)
            image = draw(self._loader, data, target, playback, placement=self._placement, fonts=fonts)
        except (UnsupportedOperation, PlaybackError, FormatError) as error:
            raise OSError(f"Cannot render {self._loader.FORMAT}: {error}") from error
        self._im = image.im
        self._size = target
        self.info.update(image.info)
        self._set_dpi(self.info["wmf_playback"])
        if self._exclusive_fp:
            self.fp.close()
        self.fp = None
        return Image.Image.load(self)


def _factory(fp, filename):
    prefix = fp.read(HEADER_BYTES)
    fp.seek(0)
    if _loader(prefix) is not None:
        return WmfImageFile(fp, filename)
    return WmfImagePlugin.WmfStubImageFile(fp, filename)


def register():
    # Importing the built-in module above first prevents lazy Pillow plugin
    # initialization from subsequently replacing this registry entry.
    Image.register_open("WMF", _factory, lambda prefix: _loader(prefix) is not None or WmfImagePlugin._accept(prefix))
    Image.register_extension("WMF", ".wmf")
