"""What GDI+ makes of the EMF+ records of a file, whether they are drawn or recorded again."""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace

from ..binary import Limits
from ..budget import GeometryBudget
from ..emf import RecordType as EmfRecordType
from ..emf.file import Metafile
from ..emf.records import ENVELOPE_SIZE
from ..emf.records import record_type as emf_record_type
from ..emf.variable import Comment
from ..playback import Omissions
from . import fixed, system
from .areas import Area
from .brushes import Brush, SolidBrush
from .constants import RecordType, SmoothingMode
from .coordinates import Coordinates
from .encodings import ClipRects
from .paths import Path
from .records import Record, UnknownRecord, interpret_record, record_type
from .regions import Region
from .single import IDENTITY, Matrix
from .state import State
from .stream import IDENTIFIER, Payload
from .table import ObjectTable
from .text_engine import TextMode
from .validation import accepted, file_header
from .waiting_effect import WaitingEffect

VERSION_1_1_REVISION = 0xDBC01002  # Older files store whether to anti-alias, not the mode.
NOTHING = system.SetTSClip(ClipRects.integers(()))  # What GDI+ makes of one with too little data.


def interpreted(record: Record | UnknownRecord) -> Record | None:
    """What GDI+ makes of a record, None if it can't read it."""
    if not isinstance(record, UnknownRecord):
        return record
    read = interpret_record(record.type, record.flags, record.data)
    return NOTHING if read is None and record.type == RecordType.SETTSCLIP else read


def comment_data(record) -> bytes | None:
    """The EMF+ records in a record of the file, none if its size is wrong. None if it is no EMF+ comment."""
    if isinstance(record, Comment) and record.emf_plus:
        return record.data
    if emf_record_type(record) != EmfRecordType.COMMENT:
        return None
    body = record.to_bytes()[ENVELOPE_SIZE:]
    size, data = int.from_bytes(body[:4], "little"), body[4:]
    if data[:4] != IDENTIFIER:
        return None
    return data[:size] if 4 < size <= len(data) else IDENTIFIER


class Interpreter:
    """Follows the EMF+ records of one file: which of them count, the objects that they name and the state they make."""

    state: State
    omissions: Omissions

    def __init__(self, metafile: Metafile, limits: Limits, geometry: GeometryBudget):
        self.metafile, self.limits, self.geometry = metafile, limits, geometry
        self.header = file_header(metafile)
        self.objects = ObjectTable(limits, geometry)
        self.effect = WaitingEffect()
        self.lent = self.header is None  # Whether GDI records play.
        # GDI+ ignores all records after the start of a choice of formats, also those that would choose one.
        self.choosing = False
        self.intact = True  # Whether the playback goes on after the last comment.

    def within_budget(self, records: Iterable) -> Iterator:
        """The records, each of which is read when it is asked for."""
        records = iter(records)
        while True:
            with self.geometry.activate():
                record = next(records, None)
            if record is None:
                return
            yield record

    def effective(self, index: int, data: bytes) -> Iterator[Record]:
        """The records of a comment that do something. Objects go into the table instead."""
        self.lent = False
        payload = Payload.from_bytes(data, limits=self.limits)
        for record in self.within_budget(payload.records):
            record_kind = record_type(record)
            if self.choosing:
                # This one counts before it plays.
                self.lent |= record_kind == RecordType.GETDC
                self.ignored(index, record)
                continue
            if record_kind == RecordType.OBJECT:
                self.objects.add(record)
                continue
            read = interpreted(record)
            if accepted(read):
                yield read
            else:
                self.effect.refused(record)
                self.ignored(index, record)
        self.intact = payload.valid
        if not payload.valid:
            self.omissions.omit(index, EmfRecordType.COMMENT, "Invalid EMF+ record size; playback stops")

    def ignored(self, index: int, record: Record | UnknownRecord) -> None:
        """Called for a record that GDI+ does nothing with."""

    def omit(self, index: int, record: Record, reason: str) -> None:
        self.omissions.omit(index, EmfRecordType.COMMENT, f"EMF+ {record.kind.name}: {reason}")

    def brush(self, record: Record) -> Brush | None:
        if getattr(record, "color_brush", False):
            return SolidBrush(record.brush)
        return self.objects.get(record.brush, Brush)

    # The parts of the state that a record changes

    def smoothing(self, record: fixed.SetAntiAliasMode) -> dict:
        old = self.header.version < VERSION_1_1_REVISION
        mode = SmoothingMode.NONE + record.anti_alias if old else record.mode
        return {"smoothing": mode}

    def clip_rectangle(self, record: fixed.SetClipRect) -> dict:
        state = self.state
        return {"clip": state.clip.set_rectangle(record.rect, record.combine, state.coordinates.matrix)}

    def clip_path(self, record: fixed.SetClipPath) -> dict:
        if (path := self.objects.get(record.path, Path)) is None:
            return {}
        matrix = IDENTITY if record.device_units else self.state.coordinates.matrix
        return {"clip": self.state.clip.set_path(path, record.combine, matrix)}

    def clip_region(self, record: fixed.SetClipRegion) -> dict:
        if (region := self.objects.get(record.region, Region)) is None:
            return {}
        return {"clip": self.state.clip.set_region(region, record.combine, self.state.coordinates.matrix)}

    def terminal_graphics(self, record: system.SetTSGraphics) -> dict:
        """Modes, and a matrix straight to pixels. The palette is for targets that have one.

        GDI+ stores all values without the checks of the records for one mode.
        """
        matrix = Matrix(*record.matrix)
        return {
            "origin": record.origin,
            "interpolation": record.filter_type,
            "coordinates": replace(self.state.coordinates, pixel_offset=record.pixel_offset_mode, direct=matrix),
            "smoothing": record.smoothing_mode,
            "compositing": record.compositing_mode,
            "quality": record.compositing_quality,
            "text": TextMode(record.text_rendering_hint, record.text_contrast),
        }

    def terminal_clip(self, record: system.SetTSClip) -> dict:
        return {"clip": self.state.clip.limit(Area.rectangles(record.rects.rectangles))}

    def offset_clip(self, record: fixed.OffsetClip) -> dict:
        return {"clip": self.state.clip.offset(record.dx, record.dy, self.state.coordinates.matrix)}


def _coordinates(change: Callable[[Coordinates, Record], Coordinates]) -> Callable[[Interpreter, Record], dict]:
    return lambda file, record: {"coordinates": change(file.state.coordinates, record)}


# Records that change the state, besides those that save and restore it.
STATE_CHANGES = {
    fixed.SetAntiAliasMode: Interpreter.smoothing,
    fixed.SetInterpolationMode: lambda file, record: {"interpolation": record.mode},
    fixed.SetRenderingOrigin: lambda file, record: {"origin": (record.x, record.y)},
    fixed.SetCompositingMode: lambda file, record: {"compositing": record.mode},
    fixed.SetCompositingQuality: lambda file, record: {"quality": record.quality},
    fixed.SetPixelOffsetMode: _coordinates(lambda old, record: old.with_pixel_offset(record.mode)),
    fixed.SetPageTransform: _coordinates(lambda old, record: old.with_page(record.unit, record.scale)),
    fixed.SetWorldTransform: _coordinates(lambda old, record: old.with_world(Matrix(*record.matrix))),
    fixed.ResetWorldTransform: _coordinates(lambda old, record: old.with_world(Matrix())),
    fixed.MultiplyWorldTransform: _coordinates(
        lambda old, record: old.multiply(Matrix(*record.matrix), append=record.append)
    ),
    fixed.TranslateWorldTransform: _coordinates(
        lambda old, record: old.translate(record.dx, record.dy, append=record.append)
    ),
    fixed.ScaleWorldTransform: _coordinates(
        lambda old, record: old.scale_world(record.sx, record.sy, append=record.append)
    ),
    fixed.RotateWorldTransform: _coordinates(lambda old, record: old.rotate(record.angle, append=record.append)),
    fixed.ResetClip: lambda file, record: {"clip": file.state.clip.reset()},
    fixed.SetClipRect: Interpreter.clip_rectangle,
    fixed.SetClipPath: Interpreter.clip_path,
    fixed.SetClipRegion: Interpreter.clip_region,
    fixed.OffsetClip: Interpreter.offset_clip,
    fixed.SetTextRenderingHint: lambda file, record: {"text": replace(file.state.text, hint=record.hint)},
    fixed.SetTextContrast: lambda file, record: {"text": file.state.text.with_contrast(record.contrast)},
    system.SetTSGraphics: Interpreter.terminal_graphics,
    system.SetTSClip: Interpreter.terminal_clip,
}
