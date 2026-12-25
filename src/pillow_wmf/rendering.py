"""Draw a WMF or an EMF completely; ``play`` draws what can be drawn and says what cannot."""

import logging
import os
from typing import BinaryIO

from PIL import Image

from .binary import ResourceLimitError
from .embedded_fonts import NO_FONTS, CarriedFonts
from .emf import RecordType as EmfRecordType
from .emf import loader as emf_loader
from .emf import opengl
from .emf.color_profile import profile_of
from .emf.records import record_type
from .gdi import UnsupportedOperation
from .limits import Limits
from .picture_size import NaturalSize, chosen_size
from .playback import PlaybackMode, checked_gdiplus_version
from .raster import RasterContext
from .system_fonts import SystemFontCollection
from .text import FontCollection, substitutions_drawn
from .transparency import ROUNDED, WHITE, see_through
from .wmf import loader as wmf_loader
from .wrapped import opened, read_file

logger = logging.getLogger("pillow_wmf")

GDI_PLUS_MODES = (PlaybackMode.GDI_PLUS, PlaybackMode.GDI_PLUS_WINDOW)
EMPTY_FALLBACK = "The file says that it has a GDI fallback, but it has no GDI records, so GDI draws nothing"
EMPTY_PICTURE = "The header says that nothing was drawn in the picture, so it is blank"
REFUSED = "Nothing in the file leaves a mark, so GDI+ fails to draw it, and the picture is blank"
OPENGL = "The file holds a drawing made with OpenGL, which Windows doesn't play either, so it isn't in the picture"
NOT_GDI = frozenset({EmfRecordType.HEADER, EmfRecordType.COMMENT, EmfRecordType.EOF})


def _gdi_records(metafile) -> bool:
    """Whether an EMF has records besides its header, comments and end, which GDI could draw."""
    return any(record_type(record) not in NOT_GDI for record in metafile.records)


def _file_header(metafile):
    from . import emfplus  # Never a module of it first: a thread that loads the whole then waits for this one.

    return emfplus.validation.file_header(metafile)


def draw(
    loader,
    data: bytes,
    size,
    playback: PlaybackMode | None,
    *,
    placement=None,
    map_mode=None,
    limits: Limits,
    fonts,
    carried: CarriedFonts = NO_FONTS,
    warning: str | None = None,
    background=None,
    transparent=False,
    gdiplus_version=1,
):
    """The complete picture of a file that ``loader`` accepts, for ``render`` and the Pillow plugin.

    Without a ``playback`` mode, an EMF with an EMF+ header plays as GDI+ draws it
    on a bitmap, unless something in it is missing and it has a GDI fallback.
    Other files play as GDI draws them. Without a ``background`` the page is white.
    A WMF starts in ``map_mode`` if the clipboard has given it one. The fonts
    that are ``carried`` in the file come before ``fonts``.
    """
    if transparent and background is not None:
        raise ValueError("Specify transparent or background, not both")
    checked_gdiplus_version(gdiplus_version)
    metafile = emf_loader.read(data, limits) if loader is emf_loader else None
    header = _file_header(metafile) if metafile is not None else None
    fonts = carried.over(fonts)
    refusals = []

    def drawn(playback: PlaybackMode, page, approximations: list):
        """The surface after drawing on a page of this colour, and its opacity where drawing has ended that of the page."""
        if playback in GDI_PLUS_MODES:
            # A third of the package's import time, which most WMFs have no use for.
            from . import emfplus
            from .emfplus.player import play
            from .emfplus.wmf_picture import play_wmf

            surface = emfplus.WindowGraphics if playback is PlaybackMode.GDI_PLUS_WINDOW else emfplus.Graphics
            target = surface(*size, fonts=fonts, background=page, gdiplus_version=gdiplus_version, limits=limits)
            # Drawings of one picture share the list, so that each approximation is logged once.
            target.approximations = approximations
            if metafile is not None:
                play(metafile, target, strict=True, limits=limits)
            else:
                play_wmf(data, target, strict=True, limits=limits, map_mode=map_mode)
                refusals.append(target.refused)
            return target.surface, target.alpha
        target = RasterContext(*size, fonts=fonts, background=page, limits=limits)
        if metafile is not None:
            emf_loader.fit(metafile, target, limits)
        else:
            loader.play_into(target, data, placement, limits, map_mode)
        return target.surface, None

    def picture(playback: PlaybackMode) -> Image.Image:
        approximations = []

        def shown(page) -> tuple[Image.Image, bool]:
            surface, alpha = drawn(playback, page, approximations)
            image = surface.image
            if alpha is not None:
                image = Image.composite(image, Image.new("RGB", size, page), alpha)
            return image, surface.searched

        def approximate(approximation: str) -> None:
            approximations.append(approximation)
            # Smooth edges are always rounded, which is worth no warning.
            level = logging.INFO if approximation == ROUNDED else logging.WARNING
            logger.log(level, "Approximation: %s", approximation)

        # Only the substitutions of the picture that is shown count.
        with substitutions_drawn() as substitutions:
            carried.report(fonts)
            if transparent:
                image, alpha = see_through(shown, approximate), None
            else:
                surface, alpha = drawn(playback, WHITE if background is None else background, approximations)
                image = surface.image
        if alpha is not None:
            image.info["wmf_alpha"] = alpha
        if approximations:
            image.info["wmf_approximations"] = approximations
        warnings = [warning] if warning else []
        if metafile is not None and metafile.header.empty:
            warnings.append(EMPTY_PICTURE)
        elif any(refusals):
            warnings.append(REFUSED)
        elif playback not in GDI_PLUS_MODES and header is not None and header.dual and not _gdi_records(metafile):
            warnings.append(EMPTY_FALLBACK)
        if metafile is not None and opengl.has_drawing(metafile):
            warnings.append(OPENGL)
        if warnings:
            image.info["wmf_warning"] = "; ".join(warnings)
        if metafile is not None and (names := metafile.header.names):
            image.info["description"] = names
        # With EMF+ records, one bitmap of GDI may not be all of the picture.
        if metafile is not None and header is None and (profile := profile_of(metafile)):
            image.info["icc_profile"] = profile
        image.info["wmf_playback"] = playback.value
        image.info["wmf_font_substitutions"] = tuple(substitutions)
        return image

    if playback is not None or header is None:
        return picture(playback or PlaybackMode.GDI)
    try:
        return picture(PlaybackMode.GDI_PLUS)
    except UnsupportedOperation as error:
        if not header.dual:
            raise
        missing = str(error)
    image = picture(PlaybackMode.GDI)
    image.info["wmf_fallback"] = missing
    return image


def render(
    source: str | os.PathLike[str] | bytes | BinaryIO,
    size: tuple[int, int] | None = None,
    *,
    page: int = 0,
    dpi: float | tuple[float, float] | None = None,
    playback: PlaybackMode | str | None = None,
    gdiplus_version: int = 1,
    fonts: FontCollection | None = None,
    background: str | tuple[int, ...] | None = None,
    transparent: bool = False,
    limits: Limits | None = None,
) -> Image.Image:
    """Render to an RGB image, or RGBA if ``transparent``, raising if any record cannot be rendered.

    ``source`` is a WMF or an EMF, given as its path, as a file open for reading
    or as its bytes. Either may be compressed, as .wmz and .emz files are, or have
    the header that the clipboard or OLE puts before it, or be in a clipboard file
    (.clp). A WMF starts in the mapping mode of such a header.

    ``page`` is which one of a spool file (.spl), which has an EMF for each page
    that was to be printed, counted from 0 as Pillow counts frames. Without such
    a page, ``EOFError`` is raised, as ``seek`` does. If the file ends within a
    page, that one is left out, and the ``info["wmf_warning"]`` of the one before
    it says so. A spool file of Windows 95 or 98 only names the EMF file of each
    page. Give the path of such a file, or open it from there, with those beside it.

    ``size`` is the output canvas in pixels, of which there may be no more than the
    ``max_painted_pixels`` of ``limits``. ``dpi``, one number or a pair, asks
    instead for the size of the picture at that resolution, which the file must
    say how large it really is for. Without either it is the size at which
    ``Image.open`` opens the file, and the picture is the same as from there. If
    that is smaller than the file asks for, because Pillow doesn't allow as many
    pixels, ``info["wmf_full_size"]`` is the size it would have been. The
    bounds of a placeable WMF fill the canvas until its records set a window of
    their own; ``play`` it into a new ``RasterContext`` to have a unit for each
    pixel instead, as PlayMetaFile does. EMF playback fits the picture frame to
    the whole canvas, as PlayEnhMetaFile does with that rectangle. A WMF that
    carries an intact embedded EMF, as GetWinMetaFileBits writes it, renders that
    EMF instead of its records, as SetWinMetaFileBits would return it.

    ``fonts`` defaults to the host's, a new ``SystemFontCollection``. A
    ``FontCollection`` draws with the supplied faces. Text in a missing font
    is drawn with a substitute, a bundled face where no other stands in,
    listed in the image's ``info["wmf_font_substitutions"]`` and logged as a
    warning. The fonts that a spool file has for its pages come before all of
    these; those that cannot be used are left out and listed with the
    substitutions.

    ``playback`` "gdi" draws what GDI would, which ignores EMF+ records; "gdi+"
    draws what GDI+ would on a bitmap of its own, with them, and "gdi+window" what
    it would in a window. By default an EMF with an EMF+ header plays as "gdi+",
    and other files as "gdi". A file that also has a GDI fallback plays that
    instead if anything in it cannot be drawn as GDI+ does, and its
    ``info["wmf_fallback"]`` says what that was. If GDI draws such a file blank
    because it has no GDI records at all, ``info["wmf_warning"]`` says so, as it
    does of an EMF whose header says that nothing was drawn, which is always blank
    and one pixel large in Pillow, of a WMF that GDI+ fails to draw because nothing
    in it leaves a mark, and of an EMF that holds a drawing made with OpenGL, which
    Windows doesn't play either. Most files that have EMF+ leave text to GDI, which
    on a bitmap does not see the picture and gives smoothed letters dark edges. Both
    GDI+ modes also change plain files: for one, the placeable bounds of a WMF then
    fill the canvas. The image's ``info["wmf_playback"]`` says which it was. With
    "gdi+" its ``info["wmf_alpha"]`` is the opacity, as an image in mode L, in the
    rare case that the drawing has made the bitmap translucent. In the GDI+ modes,
    what is drawn only close to what Windows draws, such as the colours of CMYK
    images or lines that wrap inside Thai or Lao words by ICU's dictionaries, is
    listed in ``info["wmf_approximations"]`` and logged as a warning.

    ``gdiplus_version`` is the version that the GDI+ modes draw like. GDI+ is
    started as version 1 by .NET Framework and as version 2 by .NET 5 and
    later, which smooths the edges of images where the file has smoothing on,
    and shows a WMF without placeable bounds in the window that it sets. It has
    no effect on what GDI draws, whether by ``playback`` or by default.

    ``info["description"]`` is the pair of the application and the title that the
    header of an EMF names, if it has either. ``info["icc_profile"]`` is the colour
    profile of an EMF that is one bitmap with a profile for RGB. The pixels are as
    they are in the bitmap, as Windows only uses the profile if asked to.

    ``background`` is the colour of the page, white by default. ``transparent``
    leaves the page out instead: the image is RGBA, with colours that aren't
    multiplied by the opacity. What the picture paints itself stays, so one that
    paints its own page white has a white page. The file is drawn on white and on
    black, and again on gray if anything is partly transparent or reads the page,
    so it takes two or three times as long, and each drawing may use the limits in
    full. What isn't exact on other backgrounds is listed in
    ``info["wmf_approximations"]``, in every mode: smooth edges, by up to 2
    levels, which isn't logged as a warning; ClearType text, which gets gray
    edges, and what GDI+ blends in a gamma, as neither has a single opacity; and
    what reads the page, as raster operations that invert or mask it do, which
    looks as it does on white.

    ``limits`` is what the file may cost to read and to draw, by default up to
    64 MiB of it once it is unpacked: see ``Limits``.

    What cannot be drawn exactly raises ``UnsupportedOperation``, a malformed
    file ``FormatError`` or ``PlaybackError``, and one that needs more than the
    limits allow ``ResourceLimitError``, which is a ``FormatError``.

    To draw what can be drawn of a file and be told of the rest, ``play`` it into
    a ``RasterContext``, or into an ``emfplus.Graphics`` to do the same as GDI+.
    """
    limits = limits if limits is not None else Limits()
    fonts = fonts if fonts is not None else SystemFontCollection()
    with opened(source) as stream:
        data, limits, pict, carried, warning = read_file(stream, limits, page)
    loader = emf_loader if emf_loader.accepts(data[: emf_loader.HEADER_BYTES]) else wmf_loader
    placement = loader.placement(data)
    natural = None
    if size is None:
        natural = NaturalSize.placed(placement) if placement else NaturalSize.paged(data[: wmf_loader.PAGE_BYTES], pict)
    width, height = size = chosen_size(size, dpi, natural)
    if width * height > limits.max_painted_pixels:
        # Before anything is allocated.
        allowed = limits.max_painted_pixels
        raise ResourceLimitError(f"A picture of {width}x{height} pixels exceeds the limit of {allowed}")
    image = draw(
        loader,
        data,
        size,
        None if playback is None else PlaybackMode(playback),
        placement=placement,
        map_mode=pict and pict.mode,
        limits=limits,
        fonts=fonts,
        carried=carried,
        warning=warning,
        background=background,
        transparent=transparent,
        gdiplus_version=gdiplus_version,
    )
    if natural is not None:
        image.info.update(natural.info(size))
    return image
