"""Complete WMF or EMF rendering; use ``play`` when collecting omissions is required."""

from PIL import Image

from .bitmap import DEFAULT_MAX_BITMAP_PIXELS
from .emf import loader as emf_loader
from .geometry import DEFAULT_MAX_GEOMETRY_POINTS
from .limits import DEFAULT_MAX_PAINTED_PIXELS
from .raster import RasterContext
from .system_fonts import SystemFontCollection
from .text import FontCollection
from .wmf import Limits
from .wmf import loader as wmf_loader


def render(
    data: bytes,
    size: tuple[int, int],
    *,
    fonts: FontCollection | None = None,
    background=(255, 255, 255),
    limits: Limits | None = None,
    max_bitmap_pixels: int = DEFAULT_MAX_BITMAP_PIXELS,
    max_geometry_points: int = DEFAULT_MAX_GEOMETRY_POINTS,
    max_painted_pixels: int = DEFAULT_MAX_PAINTED_PIXELS,
) -> Image.Image:
    """Render to an RGB image, raising if any record cannot be rendered.

    Size is the output canvas in pixels. WMF playback uses the file's mapping
    calls; neither placeable bounds nor drawing bounds implicitly fit the
    image. EMF playback fits the picture frame to the whole canvas, as
    PlayEnhMetaFile does with that rectangle. A WMF that carries an intact
    embedded EMF, as GetWinMetaFileBits writes it, renders that EMF instead
    of its records, as SetWinMetaFileBits would return it.

    ``fonts`` defaults to the host's, a new ``SystemFontCollection``: text in a
    missing font is drawn with a substitute, listed in the image's
    ``info["wmf_font_substitutions"]`` and logged as a warning. A
    ``FontCollection`` draws with the supplied faces only and refuses other
    text. For partial rendering with diagnostics, use
    ``play(metafile, context, strict=False)`` and inspect its omissions instead.
    """
    fonts = fonts if fonts is not None else SystemFontCollection()
    limits = limits if limits is not None else Limits()
    loader = emf_loader if emf_loader.accepts(data[: emf_loader.HEADER_BYTES]) else wmf_loader
    context = RasterContext(
        *size,
        background=background,
        fonts=fonts,
        max_bitmap_pixels=max_bitmap_pixels,
        max_geometry_points=max_geometry_points,
        max_painted_pixels=max_painted_pixels,
        max_objects=limits.max_objects,
        max_saved_states=limits.max_saved_states,
        trace_calls=False,
    )
    loader.play_into(context, data, None, limits)
    if isinstance(fonts, SystemFontCollection):
        context.image.info["wmf_font_substitutions"] = tuple(fonts.substitutions)
    return context.image
