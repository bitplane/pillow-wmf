"""EMF reader/writer. Import record classes from fixed, variable, bitmaps, text and system."""

from ..binary import FormatError, Limits
from . import bitmaps, fixed, system, text, variable
from .constants import CommentIdentifier, RecordType
from .conversion import from_wmf
from .file import Header, Metafile, accepts
from .objects import LogFont
from .recorder import Recorder
from .records import RECORD_CLASSES, Record, UnknownRecord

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
