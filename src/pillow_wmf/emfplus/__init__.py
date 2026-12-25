"""EMF+ records and objects. See the modules for record and object classes.

``fixed``, ``drawing`` and ``system`` hold the record classes, ``brushes``,
``pens``, ``paths``, ``regions``, ``images`` and ``objects`` the object
classes, ``effects`` the image effects, ``encodings`` the encoded points and
path types, and ``validation`` what GDI+ accepts. ``Recorder`` makes files with
the calls of a ``Graphics``, ``Writer`` builds them of records, and
``pillow_wmf.play`` draws one on a ``Graphics`` as GDI+ does, or plays it into a
``Recorder``.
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
from .dual import dual
from .encodings import ClipRects, PathTypes, PointEncoding, Points
from .graphics import Graphics, WindowGraphics
from .objects import OBJECT_CLASSES, GraphicsObject, UnknownObject, decode_object, interpret_object
from .recolor import Recoloring
from .recorder import Recorder
from .records import RECORD_CLASSES, Record, UnknownRecord, decode_record, interpret_record, record_type
from .stream import ObjectAssembler, Payload, assemble, payloads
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
    "Recoloring",
    "Record",
    "RecordType",
    "Recorder",
    "dual",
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
    "record_type",
    "regions",
    "system",
    "validation",
]
