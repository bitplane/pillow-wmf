"""WMF and EMF codecs, GDI recording and Pillow loading with an RGB raster backend."""

from typing import TYPE_CHECKING

from .registration import loaded as _loaded
from .registration import register as _register

if TYPE_CHECKING:
    from . import emf as emf
    from . import emfplus as emfplus
    from . import wmf as wmf
    from .binary import ResourceLimitError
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
    from .text import BitmapFontFace, FontCollection, FontFace, FontSubstitution
    from .trace import TraceContext
    from .wmf import FormatError, Limits, PlaceableHeader
    from .wmf.objects import Font

_register()

# Where the public names are. A program that only opens other images with Pillow pays for none of it.
_SOURCES = {
    "binary": ("ResourceLimitError",),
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
    "text": ("BitmapFontFace", "FontCollection", "FontFace", "FontSubstitution"),
    "trace": ("TraceContext",),
    "wmf": ("FormatError", "Limits", "PlaceableHeader"),
    "wmf.objects": ("Font",),
}
_MODULES = {name: module for module, names in _SOURCES.items() for name in names}
_PACKAGES = ("emf", "emfplus", "wmf")


def __getattr__(name):
    """Load what a public name stands for when it is first asked for."""
    if name in _PACKAGES:
        return _loaded(name)
    if name not in _MODULES:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = globals()[name] = getattr(_loaded(_MODULES[name]), name)
    return value


def __dir__():
    """The public names, without the modules that they come from."""
    return sorted([*__all__, *_PACKAGES])


__all__ = [
    "BitmapData",
    "GDI",
    "Call",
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
    "play",
    "render",
]
