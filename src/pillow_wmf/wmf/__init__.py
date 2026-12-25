"""WMF reader/writer. Import record classes from fixed, variable and bitmaps."""

from typing import TYPE_CHECKING

from ..loading import on_demand as _on_demand

if TYPE_CHECKING:
    from . import bitmaps, fixed, variable
    from .binary import FormatError, Limits
    from .constants import RecordType
    from .conversion import from_emf
    from .file import Header, Metafile, PlaceableHeader
    from .recorder import Recorder
    from .records import RECORD_CLASSES, Record, UnknownRecord

_SOURCES = {
    "binary": ("FormatError", "Limits"),
    "constants": ("RecordType",),
    "conversion": ("from_emf",),
    "file": ("Header", "Metafile", "RECORD_CLASSES", "PlaceableHeader"),
    "recorder": ("Recorder",),
    "records": ("Record", "UnknownRecord"),
}
__getattr__, __dir__ = _on_demand(__name__, _SOURCES, ("bitmaps", "fixed", "variable"))

__all__ = [
    "RECORD_CLASSES",
    "FormatError",
    "Header",
    "Limits",
    "Metafile",
    "PlaceableHeader",
    "Record",
    "Recorder",
    "RecordType",
    "UnknownRecord",
    "bitmaps",
    "fixed",
    "from_emf",
    "variable",
]
