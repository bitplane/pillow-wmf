"""WMF reader/writer. Import record classes from fixed, variable and bitmaps."""

from . import bitmaps, fixed, variable
from .binary import FormatError, Limits
from .constants import RecordType
from .conversion import from_emf
from .file import Header, Metafile, PlaceableHeader
from .recorder import Recorder
from .records import RECORD_CLASSES, Record, UnknownRecord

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
