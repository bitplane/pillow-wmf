"""Translate WMF records to backend calls without rasterizing or decoding text."""

import heapq
from dataclasses import replace

from ..bitmap import RejectedBitmap, read_dib
from ..constants import BS_PATTERN, ETO_PDY
from ..execution import REFERENCES
from ..gdi import GDI, Call, Handle, InvalidOperation, UnsupportedOperation
from ..playback import Omission as Omission
from ..playback import Omissions, PlaybackError, PlaybackLimitError, Player, SaveLevels
from .binary import Limits, ResourceLimitError
from .bindings import BY_KIND
from .constants import RecordType
from .file import CREATION_TYPES, Metafile
from .records import UnknownRecord

# The records that hold a packed DIB, and the parameter it becomes.
DIB_USES = {
    RecordType.DIBBITBLT: "source",
    RecordType.DIBSTRETCHBLT: "source",
    RecordType.DIBCREATEPATTERNBRUSH: "bitmap",
    RecordType.SETDIBTODEV: "source",
    RecordType.STRETCHDIB: "source",
}


def usable_dib(bitmap, color_usage: int, scans: int | None = None) -> bool:
    """Whether playback uses a record's DIB: one with a core header, or that its record cuts short, is not used.

    The bits of a scan band must be there for ``scans`` lines as well as for the height in the header.
    """
    try:
        layout = read_dib(bitmap, color_usage=color_usage)
    except RejectedBitmap:
        return False
    except ResourceLimitError:
        return True  # The backend has the limit that counts.
    if layout.header_size < 40 or not layout.complete:
        return False
    return scans is None or replace(layout, height=scans).complete


class Playback(Player):
    """One WMF playing into a DC, with the state that lasts between its records.

    ``run`` plays it as PlayMetaFile does. A player that takes the records
    itself, as EnumMetaFile callers do, calls ``play_record`` for each.
    """

    EMPTY = object()

    def __init__(self, metafile: Metafile, backend: GDI, *, strict: bool = False, limits: Limits | None = None):
        self.limits = limits if limits is not None else Limits()
        if metafile.header.object_count > self.limits.max_objects or len(metafile.records) > self.limits.max_records:
            raise PlaybackLimitError("Playback resource limit exceeded")
        self.metafile = metafile
        self.backend = backend
        self.strict = strict
        self.slots: list[object] = [self.EMPTY] * metafile.header.object_count
        self.free = list(range(len(self.slots)))
        self.free_slots = set(self.free)
        self.omissions = Omissions(strict=strict)
        self.levels = SaveLevels()

    def release(self, slot):
        if slot not in self.free_slots:
            heapq.heappush(self.free, slot)
            self.free_slots.add(slot)

    def play_record(self, index: int, record) -> bool:
        """Play one record; False where native playback ends."""
        if isinstance(record, UnknownRecord):
            return True  # Native playback ignores functions it does not dispatch.
        if record.kind == RecordType.EOF:
            return False
        if record.kind == RecordType.SETRELABS:
            return True  # Required-ignore, even in strict mode.
        name, binding = BY_KIND[record.kind]
        if name == "save_dc" and self.levels.depth >= self.limits.max_saved_states:
            raise PlaybackLimitError(f"Record {index}: saved-state limit exceeded")
        if name == "restore_dc":
            level = record.saved_dc
            native_saved = self.levels.restore(level)
            if native_saved is SaveLevels.MISSING:
                return True  # Native WMF ignores failed RestoreDC without popping.
            if native_saved is None:
                self.omissions.omit(index, record.function(), "Saved DC was unsupported")
                return True
        elif name == "save_dc":
            self.levels.save()
        if any(
            not 0 <= getattr(record, field) < len(self.slots)
            and not (name == "select_clip_region" and record.region == 0)
            for _, field in binding.references
        ):
            return True  # A failed native object lookup leaves the DC unchanged.
        if name in {"fill_region", "frame_region", "invert_region", "paint_region"} and any(
            self.slots[getattr(record, field)] is self.EMPTY for _, field in binding.references
        ):
            return True  # Native region painting fails locally on null handles.
        references = dict(binding.references)
        arguments = {}
        missing = wrong_kind = False
        for parameter in binding.parameters:
            value = getattr(record, references.get(parameter, parameter))
            if parameter in references:
                if name == "select_clip_region" and value == 0:
                    arguments[parameter] = None
                    continue
                if self.slots[value] is self.EMPTY:
                    arguments[parameter] = None
                    continue
                if self.slots[value] is self.UNAVAILABLE:
                    missing = True
                value = self.slots[value]
                if isinstance(value, Handle) and value.kind not in REFERENCES[name][parameter]:
                    wrong_kind = True
            arguments[parameter] = value
        if wrong_kind:
            return True  # GDI rejects another object's handle without changing the DC.

        for parameter in binding.signed_words:
            value = arguments[parameter]
            arguments[parameter] = value - 0x10000 if value & 0x8000 else value

        if name == "create_font" and arguments["font"].charset == 254:
            # WMF playback converts the UTF-8 extension to DEFAULT_CHARSET;
            # it does not preserve the direct GDI font API's UTF-8 request.
            # Our explicit ANSI environments are all legacy code pages.
            arguments["font"] = replace(arguments["font"], charset=1)

        if name == "ext_text_out" and arguments["text"]:
            # Playback uses exactly one advance (or pair) per byte, or none at all.
            count = len(arguments["text"]) * (2 if arguments["options"] & ETO_PDY else 1)
            advances = arguments["advances"]
            arguments["advances"] = advances[:count] if len(advances) >= count else ()

        if name == "create_brush" and arguments["style"] > 2:
            # WMF playback turns bitmap and unknown brush styles into solid black.
            arguments |= {"style": 0, "color": 0}

        if name == "restore_dc":
            arguments["saved_dc"] = self.levels.backend_level(native_saved, level)

        if record.kind in DIB_USES and arguments[DIB_USES[record.kind]] is not None:
            field = DIB_USES[record.kind]
            # Bit blocks and monochrome patterns always have RGB colours.
            usage = 0 if arguments.get("style") == BS_PATTERN else arguments.get("color_usage", 0)
            if not usable_dib(arguments[field], usage, arguments.get("scan_count")):
                if record.kind != RecordType.STRETCHDIB:
                    return True  # Nothing is drawn, whatever the operation, and nothing created.
                arguments[field] = None

        slot = None
        if record.kind in CREATION_TYPES:
            if not self.free:
                return True  # Excess creations cannot enter the native handle table.
            slot = heapq.heappop(self.free)
            self.free_slots.remove(slot)
            self.slots[slot] = self.UNAVAILABLE
        if missing:
            self.omissions.omit(index, record.function(), "Object creation was unsupported")
            # A deletion still releases the file slot of an unsupported object.
            self.release_deleted(record)
            return True
        if name == "delete_object" and arguments["handle"] is None:
            return True  # An empty slot has no backend resource to delete.
        try:
            result = self.backend.invoke(Call.make(name, **arguments))
        except (UnsupportedOperation, InvalidOperation) as error:
            if self.strict and isinstance(error, InvalidOperation):
                raise PlaybackError(f"Record {index}: {error}") from error
            self.omissions.omit(index, record.function(), str(error))
            # File-slot lifetime is independent of backend resource cleanup.
            self.release_deleted(record)
            return True
        if slot is not None:
            if not isinstance(result, Handle):
                raise PlaybackError(f"Record {index}: object creation did not return a handle")
            self.slots[slot] = result
            if self.backend.is_null_object(result):
                self.release(slot)
        if name == "save_dc":
            if not self.levels.saved(result):
                raise PlaybackError(f"Record {index}: save did not return a valid saved DC identifier")
        elif name == "restore_dc":
            self.levels.restored(native_saved)
        self.release_deleted(record)
        return True

    def release_deleted(self, record):
        """Empty the file slot that a DeleteObject record names, whatever became of the object."""
        if record.kind == RecordType.DELETEOBJECT:
            self.slots[record.object_index] = self.EMPTY
            self.release(record.object_index)

    def run(self) -> tuple[Omission, ...]:
        """Play every record; return diagnostics for unsupported work."""
        for index, record in enumerate(self.metafile.records):
            if not self.play_record(index, record):
                break
        return self.omissions.result()


def play(
    metafile: Metafile, backend: GDI, *, strict: bool = False, limits: Limits | None = None
) -> tuple[Omission, ...]:
    """Play into a supplied context; return diagnostics for unsupported work.

    The caller owns the backend and its initial state. No implicit drawing-state
    reset, object deletion, or source-byte rewrite is inserted into the trace.
    Unsupported creations occupy their WMF slots to prevent handle aliasing.
    """
    return Playback(metafile, backend, strict=strict, limits=limits).run()
