"""EMF+ records and objects. See the modules for record and object classes.

``fixed``, ``drawing`` and ``system`` hold the record classes, ``brushes``,
``pens``, ``paths``, ``regions``, ``images`` and ``objects`` the object
classes, ``effects`` the image effects, ``encodings`` the encoded points and
path types, and ``validation`` what GDI+ accepts. ``Writer`` builds whole
files, and ``play`` and ``play_wmf`` draw one on a ``Graphics`` as GDI+ does.
"""

from ..binary import FormatError, Limits, ResourceLimitError
from . import (
    brushes,
    constants,
    drawing,
    effects,
    encodings,
    fixed,
    images,
    objects,
    paths,
    pens,
    regions,
    system,
    validation,
)
from .constants import ObjectType, RecordType
from .encodings import ClipRects, PathTypes, PointEncoding, Points
from .graphics import Graphics, WindowGraphics
from .objects import OBJECT_CLASSES, GraphicsObject, UnknownObject, decode_object, interpret_object
from .player import play
from .records import RECORD_CLASSES, Record, UnknownRecord, decode_record, interpret_record, record_type
from .stream import ObjectAssembler, Payload, assemble, payloads
from .wmf_picture import play_wmf
from .writer import Writer

__all__ = [
    "OBJECT_CLASSES",
    "RECORD_CLASSES",
    "ClipRects",
    "FormatError",
    "Graphics",
    "GraphicsObject",
    "Limits",
    "ObjectAssembler",
    "ObjectType",
    "PathTypes",
    "Payload",
    "PointEncoding",
    "Points",
    "Record",
    "RecordType",
    "ResourceLimitError",
    "UnknownObject",
    "UnknownRecord",
    "WindowGraphics",
    "Writer",
    "assemble",
    "brushes",
    "constants",
    "decode_object",
    "decode_record",
    "drawing",
    "effects",
    "encodings",
    "fixed",
    "images",
    "interpret_object",
    "interpret_record",
    "objects",
    "paths",
    "payloads",
    "pens",
    "play",
    "play_wmf",
    "record_type",
    "regions",
    "system",
    "validation",
]
