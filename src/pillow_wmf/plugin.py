"""Pillow's entry point for the metafile formats rendered here: WMF and EMF.

Pillow's own plugin has one stub, and one name, for both.
"""

import os
from functools import partial

from PIL import Image, ImageFile, WmfImagePlugin
from PIL._util import DeferredError

from . import compressed, wrapped
from .binary import ResourceLimitError
from .emf import loader as emf_loader
from .gdi import UnsupportedOperation
from .limits import DEFAULT_LIMITS
from .picture_size import NaturalSize, chosen_size, resolution
from .playback import PlaybackError, PlaybackMode
from .render import draw
from .saving import DEFAULT_DPI, emf_bytes, wmf_bytes
from .system_fonts import SystemFontCollection
from .wmf import FormatError
from .wmf import loader as wmf_loader

COMPRESSED_EXTENSIONS = (".wmz", ".emz")
CLIPBOARD_EXTENSION, SPOOL_EXTENSION = ".clp", ".spl"
# What these hold can be opened, but is not written.
READ_ONLY = {CLIPBOARD_EXTENSION: "clipboard files", SPOOL_EXTENSION: "print spool files"}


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
        try:
            self._identify()
        except ResourceLimitError as error:
            # It may as well be a file of another format, of which more would have to be unpacked to tell.
            raise SyntaxError(str(error)) from error

    def _identify(self):
        # Identify from the headers only; load() reads and checks the records.
        data, pict, _, gzip = wrapped.read(self.fp, self._loader.HEADER_BYTES)
        if not self._loader.accepts(data):
            raise SyntaxError(f"No {self.format} header")
        if gzip:
            self.custom_mimetype = self._compressed_mime
        try:
            self._placement = self._loader.placement(data)
        except FormatError as error:
            raise SyntaxError(str(error)) from error
        if self._placement is not None:
            self.info["wmf_bbox"] = self._placement.bounds
            self._natural = NaturalSize.placed(self._placement)
        else:
            data, *_ = wrapped.read(self.fp, wmf_loader.PAGE_BYTES)
            self._natural = NaturalSize.paged(data, pict)
        self._describe(data, lambda size: wrapped.read(self.fp, size)[0])
        self._show_size()

    def _describe(self, header, read_start):
        """Add what the header says of the picture. That of a WMF has no room for any."""

    def _show_size(self):
        """Be a picture of the natural size, not drawn yet."""
        self._size = self._natural.pixels
        self._describe_size(PlaybackMode.GDI)
        self._mode = "RGB"

    def _read_file(self, limits) -> wrapped.File:
        return wrapped.read_file(self.fp, limits)

    def _finish_reading(self):
        if self._exclusive_fp:
            self._close_fp()
        self.fp = None

    def _describe_size(self, playback):
        for key in ("dpi", "wmf_full_size"):
            self.info.pop(key, None)
        self.info.update(self._natural.info(self.size))
        dpi = self._natural.dpi(self.size, playback)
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

        If that is more pixels than Pillow opens, twice ``Image.MAX_IMAGE_PIXELS``,
        the size is the largest of the same shape that is within that limit
        itself, and ``info["wmf_full_size"]`` is the size in pixels that it would
        have been. ``size`` and ``dpi`` can ask for any that Pillow allows.

        ``info["dpi"]`` is the pair of the horizontal and vertical resolution,
        before loading and after, where the file has a real size.
        ``info["wmf_bbox"]`` holds the bounds of a placeable header in its own
        units, or the frame of an EMF in 0.01 mm. ``info["description"]`` is the
        pair of the application and the title that the header of an EMF names.

        Opening validates only the headers; records are read and parsed here,
        so malformed records, like unsupported drawing, raise OSError rather
        than returning partial art. A record of an impossible size ends the
        picture, as in Windows. What a file that is cut off still has is drawn if
        ``ImageFile.LOAD_TRUNCATED_IMAGES`` is set, as for Pillow's formats.
        Invalid caller options raise ValueError.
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
        target = chosen_size(size, dpi, self._natural)
        Image._decompression_bomb_check(target)
        fonts = SystemFontCollection() if fonts is None else fonts
        playback = None if playback is None else PlaybackMode(playback)
        try:
            # Bound the read before parsing; header sizes are only advisory.
            data, limits, pict, carried, warning = self._read_file(limits or DEFAULT_LIMITS)
            if ImageFile.LOAD_TRUNCATED_IMAGES:
                data = self._loader.mended(data, limits)
            image = draw(
                self._loader,
                data,
                target,
                playback,
                placement=self._placement,
                map_mode=pict and pict.mode,
                fonts=fonts,
                carried=carried,
                warning=warning,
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
        self._describe_size(self.info["wmf_playback"])
        self._finish_reading()
        return Image.Image.load(self)


class EmfImageFile(WmfImageFile):
    """An opened EMF, with or without EMF+ records: all else is as for a WMF.

    The pages of a print spool file are its frames, each an EMF of its own size.
    ``seek`` goes to one, where ``info`` starts anew and ``load`` takes options
    again. The file stays open if it has several, as those of Pillow's formats do.
    One of Windows 95 or 98 only names the EMF file of each page, which has to be
    beside it. Opening or going to a page without its file raises ``OSError``.
    """

    format = "EMF"
    format_description = "Enhanced Metafile"
    _loader = emf_loader
    _compressed_mime = "image/x-emz"
    # An image that was copied or unpickled has neither.
    _pages: wrapped.Pages | None = None
    _frame = 0

    def _identify(self):
        self._pages = wrapped.spooled(self.fp)
        if self._pages is None:
            super()._identify()
        else:
            self._fp = self.fp
            self._show_page(0, self._placement_of(0))

    def _describe(self, header, read_start):
        try:
            names = emf_loader.names(header, read_start)
        except ResourceLimitError:
            # Of a packed file, which can still be drawn with other limits.
            return
        if names:
            self.info["description"] = names

    def _show_page(self, frame, placement):
        self._frame, self._placement = frame, placement
        self.info = {"wmf_bbox": placement.bounds}
        self._natural = NaturalSize.placed(placement)
        self._describe(self._pages.read(frame, emf_loader.HEADER_BYTES), partial(self._pages.read, frame))
        self._show_size()

    def _placement_of(self, frame):
        pages = self._open_pages()
        try:
            return pages.placement(frame)
        except FormatError as error:
            raise OSError(f"Cannot open page {frame + 1}: {error}") from error

    def _open_pages(self) -> wrapped.Pages:
        if isinstance(self._fp, DeferredError):
            raise self._fp.ex
        return self._pages

    @property
    def n_frames(self) -> int:
        """The number of pages. The first use looks through a spool file for them."""
        if self._pages is None:
            return 1
        try:
            return len(self._pages if self._pages.ended else self._open_pages())
        except FormatError as error:
            raise OSError(f"Cannot count the pages: {error}") from error

    @property
    def is_animated(self) -> bool:
        return self.n_frames > 1

    def tell(self) -> int:
        return self._frame

    def seek(self, frame: int) -> None:
        """Go to a page, from 0. Raises ``EOFError`` without such a page, and ``OSError`` for one with a damaged header."""
        if not self._seek_check(frame):
            return
        placement = self._placement_of(frame)
        self._im = None
        self._show_page(frame, placement)

    def _read_file(self, limits):
        if self._pages is None:
            return super()._read_file(limits)
        return wrapped.read_page(self._open_pages(), limits, self._frame)

    def _finish_reading(self):
        # Only as far as the next page, as the others of a packed file may take long to find.
        if self._pages is not None and self._pages.has(1):
            self.fp = None
        else:
            self._pages = None
            super()._finish_reading()


def _handler_saves() -> bool:
    return hasattr(WmfImagePlugin.WmfStubImageFile._handler, "save")


def _emf_bytes(image, dpi):
    options = image.encoderinfo
    profile = options.get("icc_profile", image.info.get("icc_profile"))
    return emf_bytes(image, dpi, description=options.get("description"), icc_profile=profile)


def _save(encode, image, fp, filename):
    """Write the image as ``encode`` does, unless the application gave Pillow's own plugin a handler that saves.

    It is compressed if the option ``compressed`` or else the name of the file says so, whatever its format.
    """
    if _handler_saves():
        WmfImagePlugin._save(image, fp, filename)
        return
    extension = os.path.splitext(os.fsdecode(filename))[1].lower()
    if extension in READ_ONLY:
        raise OSError(f"Cannot save the image: {READ_ONLY[extension]} ({extension}) can only be opened")
    dpi = image.encoderinfo.get("dpi")
    dpi = DEFAULT_DPI if dpi is None else resolution(dpi)
    try:
        data = encode(image, dpi)
    except ValueError as error:
        raise OSError(f"Cannot save the image: {error}") from error
    compress = image.encoderinfo.get("compressed")
    if compress is None:
        compress = extension in COMPRESSED_EXTENSIONS
    fp.write(compressed.packed(data) if compress else data)


def _save_all(format, save, image, fp, filename):
    """Write the only frame of an image. An application's own handler decides for itself what to do with several."""
    frames = getattr(image, "n_frames", 1) + len(list(image.encoderinfo.get("append_images") or ()))
    if frames > 1 and not _handler_saves():
        raise OSError(f"Cannot save {frames} images: {format} holds one picture. Save each to a file of its own")
    save(image, fp, filename)


def register():
    # Importing the built-in module above first prevents lazy Pillow plugin
    # initialization from subsequently replacing these registry entries.
    for kind, encode, extensions, mime in (
        (WmfImageFile, wmf_bytes, [".wmf", ".wmz", CLIPBOARD_EXTENSION], "image/wmf"),
        (EmfImageFile, _emf_bytes, [".emf", ".emz", SPOOL_EXTENSION], "image/emf"),
    ):
        Image.register_open(kind.format, kind, kind._accepts)
        save = partial(_save, encode)
        Image.register_save(kind.format, save)
        Image.register_save_all(kind.format, partial(_save_all, kind.format, save))
        Image.register_extensions(kind.format, extensions)
        Image.register_mime(kind.format, mime)
    # A spool file starts as an icon does. Pillow's plugin for those comes to an error in most, after which no other is
    # asked, while this one leaves icons alone.
    if "ICO" in Image.ID and Image.ID.index("ICO") < Image.ID.index(EmfImageFile.format):
        Image.ID.remove(EmfImageFile.format)
        Image.ID.insert(Image.ID.index("ICO"), EmfImageFile.format)
