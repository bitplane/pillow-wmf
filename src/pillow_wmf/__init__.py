"""WMF and EMF codecs, GDI recording and Pillow loading with an RGB raster backend."""

from typing import TYPE_CHECKING

from .loading import on_demand as _on_demand
from .registration import register as _register

if TYPE_CHECKING:
    from . import emf as emf
    from . import emfplus as emfplus
    from . import wmf as wmf
    from .binary import ResourceLimitError
    from .contained import ContainedMetafile, metafiles
    from .font_requests import FontSubstitution
    from .formats import Metafile, Recorder
    from .gdi import GDI, Call, Handle, InvalidOperation, PreparedCall, UnsupportedOperation
    from .objects import (
        BitmapData,
        EncodedFaceName,
        EncodedText,
        FontRequest,
        GlyphIndices,
        PaletteEntries,
        PaletteUpdate,
        PolyText,
        RegionGeometry,
        UnicodeText,
    )
    from .playback import Omission, PlaybackError, PlaybackMode
    from .playing import play
    from .raster import RasterContext
    from .recording import RecordingContext
    from .rendering import render
    from .system_fonts import SystemFontCollection
    from .text import BitmapFontFace, FontCollection, FontFace
    from .trace import TraceContext
    from .wmf import FormatError, Limits, PlaceableHeader
    from .wmf.objects import Font

_register()

# Where the public names are. A program that only opens other images with Pillow pays for none of it.
_SOURCES = {
    "font_requests": ("FontSubstitution",),
    "binary": ("ResourceLimitError",),
    "contained": ("ContainedMetafile", "metafiles"),
    "formats": ("Metafile", "Recorder"),
    "gdi": ("GDI", "Call", "Handle", "InvalidOperation", "PreparedCall", "UnsupportedOperation"),
    "objects": (
        "BitmapData",
        "EncodedFaceName",
        "EncodedText",
        "FontRequest",
        "GlyphIndices",
        "PaletteEntries",
        "PaletteUpdate",
        "PolyText",
        "RegionGeometry",
        "UnicodeText",
    ),
    "playback": ("Omission", "PlaybackError", "PlaybackMode"),
    "playing": ("play",),
    "raster": ("RasterContext",),
    "recording": ("RecordingContext",),
    "rendering": ("render",),
    "system_fonts": ("SystemFontCollection",),
    "text": ("BitmapFontFace", "FontCollection", "FontFace"),
    "trace": ("TraceContext",),
    "wmf": ("FormatError", "Limits", "PlaceableHeader"),
    "wmf.objects": ("Font",),
}
__getattr__, __dir__ = _on_demand(__name__, _SOURCES, ("emf", "emfplus", "wmf"))

__all__ = [
    "BitmapData",
    "GDI",
    "Call",
    "ContainedMetafile",
    "Font",
    "FontRequest",
    "EncodedFaceName",
    "EncodedText",
    "GlyphIndices",
    "PaletteEntries",
    "PaletteUpdate",
    "PolyText",
    "RegionGeometry",
    "UnicodeText",
    "BitmapFontFace",
    "FontCollection",
    "FontFace",
    "FontSubstitution",
    "SystemFontCollection",
    "FormatError",
    "Handle",
    "InvalidOperation",
    "Limits",
    "Metafile",
    "Omission",
    "PlaceableHeader",
    "PreparedCall",
    "PlaybackError",
    "PlaybackMode",
    "RasterContext",
    "RecordingContext",
    "Recorder",
    "ResourceLimitError",
    "TraceContext",
    "UnsupportedOperation",
    "metafiles",
    "play",
    "render",
]
