"""Complete WMF or EMF rendering; use ``play`` when collecting omissions is required."""

from PIL import Image

from .binary import ResourceLimitError
from .bitmap import DEFAULT_MAX_BITMAP_PIXELS
from .emf import RecordType as EmfRecordType
from .emf import loader as emf_loader
from .emf.records import record_type
from .emfplus import Graphics, WindowGraphics, play_wmf
from .emfplus import play as play_gdi_plus
from .emfplus.validation import file_header
from .gdi import UnsupportedOperation
from .geometry import DEFAULT_MAX_GEOMETRY_POINTS
from .limits import DEFAULT_MAX_PAINTED_PIXELS
from .playback import PlaybackMode
from .raster import RasterContext
from .system_fonts import SystemFontCollection
from .text import FontCollection, substitutions_drawn
from .wmf import Limits
from .wmf import loader as wmf_loader

GDI_PLUS_TARGETS = {PlaybackMode.GDI_PLUS: Graphics, PlaybackMode.GDI_PLUS_WINDOW: WindowGraphics}
EMPTY_FALLBACK = "The file says that it has a GDI fallback, but it has no GDI records, so GDI draws nothing"
NOT_GDI = frozenset({EmfRecordType.HEADER, EmfRecordType.COMMENT, EmfRecordType.EOF})


def _gdi_records(metafile) -> bool:
    """Whether an EMF has records besides its header, comments and end, which GDI could draw."""
    return any(record_type(record) not in NOT_GDI for record in metafile.records)


def draw(loader, data: bytes, size, playback: PlaybackMode | None, *, placement=None, limits=None, fonts, **options):
    """The complete picture of a file that ``loader`` accepts, for ``render`` and the Pillow plugin.

    Without a ``playback`` mode, an EMF with an EMF+ header plays as GDI+ draws it
    on a bitmap, unless something in it is missing and it has a GDI fallback.
    Other files play as GDI draws them.
    """
    metafile = None
    if playback is None:
        metafile = emf_loader.read(data, limits) if loader is emf_loader else None
        header = file_header(metafile) if metafile is not None else None
        if header is None:
            playback = PlaybackMode.GDI
        else:
            try:
                return _drawn(loader, data, size, PlaybackMode.GDI_PLUS, metafile, placement, limits, fonts, options)
            except UnsupportedOperation as error:
                if not header.dual:
                    raise
                missing = str(error)
            image = _drawn(loader, data, size, PlaybackMode.GDI, metafile, placement, limits, fonts, options)
            image.info["wmf_fallback"] = missing
            return image
    return _drawn(loader, data, size, playback, metafile, placement, limits, fonts, options)


def _drawn(loader, data, size, playback, metafile, placement, limits, fonts, options) -> Image.Image:
    # Only the substitutions of the picture that is shown count.
    with substitutions_drawn() as substitutions:
        image = _picture(loader, data, size, playback, metafile, placement, limits, fonts, options)
    image.info["wmf_font_substitutions"] = tuple(substitutions)
    return image


def _picture(loader, data, size, playback, metafile, placement, limits, fonts, options) -> Image.Image:
    if playback in GDI_PLUS_TARGETS:
        target = GDI_PLUS_TARGETS[playback](*size, fonts=fonts, **options)
        if loader is emf_loader:
            metafile = metafile if metafile is not None else emf_loader.read(data, limits)
            play_gdi_plus(metafile, target, strict=True, limits=limits)
        else:
            play_wmf(data, target, strict=True, limits=limits)
        if target.alpha is not None:
            target.image.info["wmf_alpha"] = target.alpha
        if target.approximations:
            target.image.info["wmf_approximations"] = list(target.approximations)
    else:
        target = RasterContext(*size, fonts=fonts, trace_calls=False, **options)
        if loader is emf_loader:
            metafile = metafile if metafile is not None else emf_loader.read(data, limits)
            emf_loader.fit(metafile, target, limits)
            if (header := file_header(metafile)) is not None and header.dual and not _gdi_records(metafile):
                target.image.info["wmf_warning"] = EMPTY_FALLBACK
        else:
            loader.play_into(target, data, placement, limits)
    target.image.info["wmf_playback"] = playback.value
    return target.image


def render(
    data: bytes,
    size: tuple[int, int],
    *,
    playback: PlaybackMode | str | None = None,
    fonts: FontCollection | None = None,
    background=(255, 255, 255),
    limits: Limits | None = None,
    max_bitmap_pixels: int = DEFAULT_MAX_BITMAP_PIXELS,
    max_geometry_points: int = DEFAULT_MAX_GEOMETRY_POINTS,
    max_painted_pixels: int = DEFAULT_MAX_PAINTED_PIXELS,
) -> Image.Image:
    """Render to an RGB image, raising if any record cannot be rendered.

    Size is the output canvas in pixels, of which there may be no more than
    ``max_painted_pixels``. WMF playback uses the file's mapping
    calls; neither placeable bounds nor drawing bounds implicitly fit the
    image. EMF playback fits the picture frame to the whole canvas, as
    PlayEnhMetaFile does with that rectangle. A WMF that carries an intact
    embedded EMF, as GetWinMetaFileBits writes it, renders that EMF instead
    of its records, as SetWinMetaFileBits would return it.

    ``fonts`` defaults to the host's, a new ``SystemFontCollection``. A
    ``FontCollection`` draws with the supplied faces. Text in a missing font
    is drawn with a substitute, a bundled face where no other stands in,
    listed in the image's ``info["wmf_font_substitutions"]`` and logged as a
    warning.

    ``playback`` "gdi" draws what GDI would, which ignores EMF+ records; "gdi+"
    draws what GDI+ would on a bitmap of its own, with them, and "gdi+window" what
    it would in a window. By default an EMF with an EMF+ header plays as "gdi+",
    and other files as "gdi". A file that also has a GDI fallback plays that
    instead if anything in it cannot be drawn as GDI+ does, and its
    ``info["wmf_fallback"]`` says what that was. If GDI draws such a file blank
    because it has no GDI records at all, ``info["wmf_warning"]`` says so. Most files that have EMF+ leave text
    to GDI, which on a bitmap does not see the picture and gives smoothed letters
    dark edges. Both GDI+ modes also change plain files: for one, the placeable
    bounds of a WMF then fill the canvas. The image's ``info["wmf_playback"]``
    says which it was. With "gdi+" its ``info["wmf_alpha"]`` is the opacity, as
    an image in mode L, in the rare case that the drawing has made the bitmap
    translucent. In the GDI+ modes, what is drawn only close to what Windows
    draws, such as the colours of CMYK images or lines that wrap inside Thai or
    Lao words by ICU's dictionaries, is listed in ``info["wmf_approximations"]``
    and logged as a warning.

    What cannot be drawn exactly raises ``UnsupportedOperation``, a malformed
    file ``FormatError`` or ``PlaybackError``, and one that needs more than the
    limits allow ``ResourceLimitError``, which is a ``FormatError``.

    For partial rendering with diagnostics, use
    ``play(metafile, context, strict=False)`` and inspect its omissions instead,
    or ``emfplus.play`` to do the same as GDI+.
    """
    width, height = size
    if width > 0 and height > 0 and width * height > max_painted_pixels:
        # Before anything is allocated: a file could not paint all of it either.
        raise ResourceLimitError(f"A picture of {width}x{height} pixels exceeds the limit of {max_painted_pixels}")
    fonts = fonts if fonts is not None else SystemFontCollection()
    limits = limits if limits is not None else Limits()
    loader = emf_loader if emf_loader.accepts(data[: emf_loader.HEADER_BYTES]) else wmf_loader
    return draw(
        loader,
        data,
        size,
        None if playback is None else PlaybackMode(playback),
        limits=limits,
        fonts=fonts,
        background=background,
        max_bitmap_pixels=max_bitmap_pixels,
        max_geometry_points=max_geometry_points,
        max_painted_pixels=max_painted_pixels,
        max_objects=limits.max_objects,
        max_saved_states=limits.max_saved_states,
    )
