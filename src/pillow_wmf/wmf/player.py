"""Translate WMF records to backend calls without rasterizing or decoding text."""

import heapq
from collections.abc import Callable
from dataclasses import replace

from ..bitmap import RejectedBitmap, read_dib
from ..constants import BS_PATTERN, ETO_PDY
from ..execution import REFERENCES
from ..gdi import GDI, Call, Handle, InvalidOperation, UnsupportedOperation
from ..objects import BitmapData, PlayedSource
from ..paint import uses_source
from ..playback import Omission as Omission
from ..playback import Omissions, PlaybackError, Player, SaveLevels
from ..transfer import accepts_dib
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


def usable_dib(bitmap, color_usage: int, scans: int | None = None, *, drawn: bool = False) -> bool:
    """Whether playback uses a record's DIB: one that its record cuts short is not used.

    Windows uses none with a 12-byte core header in a WMF either, though it does in an EMF. We do, on purpose.
    The bits of a scan band must be there for ``scans`` lines as well as for the height in the header.
    With ``drawn``, the display must also take its format.
    """
    try:
        layout = read_dib(bitmap, color_usage=color_usage)
    except RejectedBitmap:
        return False
    except ResourceLimitError:
        return True  # The backend has the limit that counts.
    if not layout.complete or drawn and not accepts_dib(layout):
        return False
    return scans is None or replace(layout, height=scans).complete


# What playback changes about the arguments of a call. None if it doesn't make the call after all.


def _font(arguments):
    """WMF playback converts the UTF-8 extension to DEFAULT_CHARSET.

    It does not preserve the direct GDI font API's UTF-8 request. Our explicit ANSI environments are all legacy
    code pages.
    """
    if arguments["font"].charset == 254:
        arguments["font"] = replace(arguments["font"], charset=1)
    return arguments


def _text(arguments):
    """Playback uses exactly one advance (or pair) per byte, or none at all."""
    if arguments["text"]:
        count = len(arguments["text"]) * (2 if arguments["options"] & ETO_PDY else 1)
        advances = arguments["advances"]
        arguments["advances"] = advances[:count] if len(advances) >= count else ()
    return arguments


def _brush(arguments):
    """WMF playback turns bitmap and unknown brush styles into solid black."""
    if arguments["style"] > 2:
        arguments |= {"style": 0, "color": 0}
    return arguments


def _pattern(arguments):
    # Monochrome patterns always have RGB colours.
    usage = 0 if arguments["style"] == BS_PATTERN else arguments["color_usage"]
    return arguments if usable_dib(arguments["bitmap"], usage) else None


CHANGES: dict[int, Callable] = {
    RecordType.CREATEFONTINDIRECT: _font,
    RecordType.EXTTEXTOUT: _text,
    RecordType.CREATEBRUSHINDIRECT: _brush,
    RecordType.DIBCREATEPATTERNBRUSH: _pattern,
}
REGION_PAINTING = (RecordType.FILLREGION, RecordType.FRAMEREGION, RecordType.INVERTREGION, RecordType.PAINTREGION)


class Playback(Player):
    """One WMF playing into a DC, with the state that lasts between its records.

    ``run`` plays it as PlayMetaFile does. A player that takes the records
    itself, as EnumMetaFile callers do, calls ``play_record`` for each.
    """

    EMPTY = object()

    def __init__(self, metafile: Metafile, backend: GDI, *, strict: bool = False, limits: Limits | None = None):
        self.limits = limits if limits is not None else Limits()
        self.metafile = metafile
        self.backend = backend
        self.strict = strict
        self.slots: list[object] = [self.EMPTY] * metafile.header.object_count
        self.free = list(range(len(self.slots)))
        self.free_slots = set(self.free)
        self.omissions = Omissions(strict=strict)
        self.levels = SaveLevels()

    def take_slot(self) -> int | None:
        """The slot for the next object, which has none until it is put there. None if the table is full."""
        if not self.free:
            return None
        slot = heapq.heappop(self.free)
        self.free_slots.remove(slot)
        self.slots[slot] = self.UNAVAILABLE
        return slot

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
        HANDLERS[record.kind](self, index, record)
        return True

    def arguments(self, index, record) -> dict[str, object] | None:
        """The arguments of the call that a record stands for, or None if playback makes no call."""
        name, binding = BY_KIND[record.kind]
        fields = dict(binding.references)
        arguments = {parameter: getattr(record, fields.get(parameter, parameter)) for parameter in binding.parameters}
        missing = False
        for parameter in fields:
            slot = arguments[parameter]
            if slot == 0 and record.kind == RecordType.SELECTCLIPREGION:
                arguments[parameter] = None
                continue
            if not 0 <= slot < len(self.slots):
                return None  # A failed native object lookup leaves the DC unchanged.
            value = self.slots[slot]
            if value is self.EMPTY:
                if record.kind in REGION_PAINTING:
                    return None  # Native region painting fails locally on null handles.
                value = None
            elif value is self.UNAVAILABLE:
                missing = True
            elif isinstance(value, Handle) and value.kind not in REFERENCES[name][parameter]:
                return None  # GDI rejects another object's handle without changing the DC.
            arguments[parameter] = value
        if missing:
            self.omissions.omit(index, record.function(), "Object creation was unsupported")
            return None
        for parameter in binding.signed_words:
            value = arguments[parameter]
            arguments[parameter] = value - 0x10000 if value & 0x8000 else value
        change = CHANGES.get(record.kind)
        return arguments if change is None else change(arguments)

    def call(self, index, record, arguments, *, fails: bool = False) -> tuple[bool, object]:
        """Whether a record's call took effect, and its result. One that GDI refuses is an omission here."""
        name, _ = BY_KIND[record.kind]
        run = self.backend.fail if fails else self.backend.invoke
        try:
            return True, run(Call.unchecked(name, **arguments))
        except (UnsupportedOperation, InvalidOperation) as error:
            if self.strict and isinstance(error, InvalidOperation):
                raise PlaybackError(f"Record {index}: {error}") from error
            self.omissions.omit(index, record.function(), str(error))
            return False, None

    # The methods that play a type of record, by ``HANDLERS``

    def ignore(self, index, record):
        pass

    def make_call(self, index, record):
        arguments = self.arguments(index, record)
        if arguments is not None:
            self.call(index, record, arguments)

    def transfer(self, index, record):
        """Without a usable bitmap nothing is drawn, whatever the operation, except by STRETCHDIB."""
        arguments = self.arguments(index, record)
        bitmap = arguments["source"]
        if isinstance(bitmap, BitmapData) and bitmap.format == "dib":
            arguments["source"] = PlayedSource.of(record, bitmap)
        fails = (
            bitmap is not None
            and (record.kind != RecordType.STRETCHDIB or uses_source(arguments["rop"]))
            and not usable_dib(bitmap, arguments.get("color_usage", 0), arguments.get("scan_count"), drawn=True)
        )
        self.call(index, record, arguments, fails=fails)

    def create_object(self, index, record):
        arguments = self.arguments(index, record)
        if arguments is None:
            return
        slot = self.take_slot()
        if slot is None:
            return  # Excess creations cannot enter the native handle table.
        ok, result = self.call(index, record, arguments)
        if not ok:
            return
        if not isinstance(result, Handle):
            raise PlaybackError(f"Record {index}: object creation did not return a handle")
        self.slots[slot] = result
        if self.backend.is_null_object(result):
            self.release(slot)

    def free_object(self, index, record):
        """Empty the file slot, whatever becomes of the backend's object."""
        slot = record.object_index
        if not 0 <= slot < len(self.slots) or self.slots[slot] is self.EMPTY:
            return
        self.make_call(index, record)
        self.slots[slot] = self.EMPTY
        self.release(slot)

    def save_level(self, index, record):
        self.levels.save()
        ok, result = self.call(index, record, {})
        if ok and not self.levels.saved(result):
            raise PlaybackError(f"Record {index}: save did not return a valid saved DC identifier")

    def restore_level(self, index, record):
        level = record.saved_dc
        saved = self.levels.restore(level)
        if saved is None:  # Native WMF ignores failed RestoreDC without popping.
            self.backend.fail(Call.unchecked("restore_dc", saved_dc=level))
            return
        native_saved, _ = saved
        if native_saved is None:
            self.omissions.omit(index, record.function(), "Saved DC was unsupported")
            return
        ok, _ = self.call(index, record, {"saved_dc": self.levels.backend_level(native_saved, level)})
        if ok:
            self.levels.restored(native_saved)

    def run(self) -> tuple[Omission, ...]:
        """Play every record; return diagnostics for unsupported work."""
        for index, record in enumerate(self.metafile.records):
            if not self.play_record(index, record):
                break
        return self.omissions.result()


# What plays each type of record, all but EOF.
HANDLERS: dict[int, Callable] = {
    **dict.fromkeys(BY_KIND, Playback.make_call),
    **dict.fromkeys(DIB_USES, Playback.transfer),
    **dict.fromkeys(CREATION_TYPES, Playback.create_object),
    RecordType.SETRELABS: Playback.ignore,  # Required-ignore, even in strict mode.
    RecordType.DELETEOBJECT: Playback.free_object,
    RecordType.SAVEDC: Playback.save_level,
    RecordType.RESTOREDC: Playback.restore_level,
}


def play(
    metafile: Metafile, backend: GDI, *, strict: bool = False, limits: Limits | None = None
) -> tuple[Omission, ...]:
    """Play into a supplied context; return diagnostics for unsupported work.

    The caller owns the backend and its initial state. No implicit drawing-state
    reset, object deletion, or source-byte rewrite is inserted into the trace.
    Unsupported creations occupy their WMF slots to prevent handle aliasing.
    """
    backend.extend_limits(metafile.byte_count)
    return Playback(metafile, backend, strict=strict, limits=limits).run()
