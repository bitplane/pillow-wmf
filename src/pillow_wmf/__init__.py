"""WMF and EMF codecs, GDI recording and Pillow loading with an RGB raster backend."""

from typing import TYPE_CHECKING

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
from .plugin import register as _register
from .raster import RasterContext
from .recording import RecordingContext
from .render import render
from .system_fonts import SystemFontCollection
from .text import BitmapFontFace, FontCollection, FontFace, FontSubstitution
from .trace import TraceContext
from .wmf import FormatError, Limits, PlaceableHeader
from .wmf.objects import Font

if TYPE_CHECKING:
    from . import emf as emf
    from . import emfplus as emfplus
    from . import wmf as wmf

_register()


def __getattr__(name):
    """Load ``pillow_wmf.emfplus`` when it is first asked for: it takes a third of the import time."""
    if name == "emfplus":
        from importlib import import_module

        return import_module(".emfplus", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    """The public names, without the modules that they come from."""
    return sorted([*__all__, "emf", "emfplus", "wmf"])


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
