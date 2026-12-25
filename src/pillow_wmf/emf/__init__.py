"""EMF reader/writer. Import record classes from fixed, variable, bitmaps, text and system."""

from typing import TYPE_CHECKING

from ..loading import on_demand as _on_demand

if TYPE_CHECKING:
    from ..binary import FormatError, Limits
    from . import bitmaps, fixed, system, text, variable
    from .constants import CommentIdentifier, RecordType
    from .conversion import from_wmf
    from .file import Header, Metafile, accepts
    from .objects import LogFont
    from .recorder import Recorder
    from .records import RECORD_CLASSES, Record, UnknownRecord

_SOURCES = {
    ".binary": ("FormatError", "Limits"),
    "constants": ("CommentIdentifier", "RecordType"),
    "conversion": ("from_wmf",),
    "file": ("Header", "Metafile", "RECORD_CLASSES", "accepts"),
    "objects": ("LogFont",),
    "recorder": ("Recorder",),
    "records": ("Record", "UnknownRecord"),
}
__getattr__, __dir__ = _on_demand(__name__, _SOURCES, ("bitmaps", "fixed", "system", "text", "variable"))

__all__ = [
    "RECORD_CLASSES",
    "CommentIdentifier",
    "FormatError",
    "Header",
    "Limits",
    "LogFont",
    "Metafile",
    "Record",
    "Recorder",
    "RecordType",
    "UnknownRecord",
    "accepts",
    "bitmaps",
    "fixed",
    "from_wmf",
    "system",
    "text",
    "variable",
]
