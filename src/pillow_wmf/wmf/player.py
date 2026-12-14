"""Translate WMF records to backend calls without rasterizing or decoding text."""

import heapq
from dataclasses import replace

from ..constants import ETO_PDY
from ..execution import REFERENCES
from ..gdi import GDI, Call, Handle, InvalidOperation, UnsupportedOperation
from ..playback import Omission as Omission
from ..playback import Omissions, PlaybackError, SaveLevels
from .binary import Limits
from .bindings import BY_KIND
from .constants import RecordType
from .file import CREATION_TYPES, Metafile
from .records import UnknownRecord


def play(
    metafile: Metafile, backend: GDI, *, strict: bool = False, limits: Limits | None = None
) -> tuple[Omission, ...]:
    """Play into a supplied context; return diagnostics for unsupported work.

    The caller owns the backend and its initial state. No implicit drawing-state
    reset, object deletion, or source-byte rewrite is inserted into the trace.
    Unsupported creations occupy their WMF slots to prevent handle aliasing.
    """
    limits = limits if limits is not None else Limits()
    if metafile.header.object_count > limits.max_objects or len(metafile.records) > limits.max_records:
        raise PlaybackError("Playback resource limit exceeded")
    empty = object()
    unavailable = object()
    slots = [empty] * metafile.header.object_count
    free = list(range(len(slots)))
    free_slots = set(free)
    omissions = Omissions(strict=strict)
    omit = omissions.omit
    levels = SaveLevels()

    def release(slot):
        if slot not in free_slots:
            heapq.heappush(free, slot)
            free_slots.add(slot)

    for index, record in enumerate(metafile.records):
        if isinstance(record, UnknownRecord):
            continue  # Native playback ignores functions it does not dispatch.
        if record.kind == RecordType.EOF:
            break
        if record.kind == RecordType.SETRELABS:
            continue  # Required-ignore, even in strict mode.
        name, binding = BY_KIND[record.kind]
        if name == "save_dc" and levels.depth >= limits.max_saved_states:
            raise PlaybackError(f"Record {index}: saved-state limit exceeded")
        if name == "restore_dc":
            level = record.saved_dc
            native_saved = levels.restore(level)
            if native_saved is SaveLevels.MISSING:
                continue  # Native WMF ignores failed RestoreDC without popping.
            if native_saved is None:
                omit(index, record.function(), "Saved DC was unsupported")
                continue
        elif name == "save_dc":
            levels.save()
        if any(
            not 0 <= getattr(record, field) < len(slots) and not (name == "select_clip_region" and record.region == 0)
            for _, field in binding.references
        ):
            continue  # A failed native object lookup leaves the DC unchanged.
        if name in {"fill_region", "frame_region", "invert_region", "paint_region"} and any(
            slots[getattr(record, field)] is empty for _, field in binding.references
        ):
            continue  # Native region painting fails locally on null handles.
        references = dict(binding.references)
        arguments = {}
        missing = wrong_kind = False
        for parameter in binding.parameters:
            value = getattr(record, references.get(parameter, parameter))
            if parameter in references:
                if name == "select_clip_region" and value == 0:
                    arguments[parameter] = None
                    continue
                if slots[value] is empty:
                    arguments[parameter] = None
                    continue
                if slots[value] is unavailable:
                    missing = True
                value = slots[value]
                if isinstance(value, Handle) and value.kind not in REFERENCES[name][parameter]:
                    wrong_kind = True
            arguments[parameter] = value
        if wrong_kind:
            continue  # GDI rejects another object's handle without changing the DC.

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
            arguments["saved_dc"] = levels.backend_level(native_saved, level)

        slot = None
        if record.kind in CREATION_TYPES:
            if not free:
                continue  # Excess creations cannot enter the native handle table.
            slot = heapq.heappop(free)
            free_slots.remove(slot)
            slots[slot] = unavailable
        if missing:
            omit(index, record.function(), "Object creation was unsupported")
            # A deletion still releases the file slot of an unsupported object.
            if record.kind == RecordType.DELETEOBJECT:
                slots[record.object_index] = empty
                release(record.object_index)
            continue
        if name == "delete_object" and arguments["handle"] is None:
            continue  # An empty slot has no backend resource to delete.
        try:
            result = backend.invoke(Call.make(name, **arguments))
        except (UnsupportedOperation, InvalidOperation) as error:
            if strict and isinstance(error, InvalidOperation):
                raise PlaybackError(f"Record {index}: {error}") from error
            omit(index, record.function(), str(error))
            # File-slot lifetime is independent of backend resource cleanup.
            if record.kind == RecordType.DELETEOBJECT:
                slots[record.object_index] = empty
                release(record.object_index)
            continue
        if slot is not None:
            if not isinstance(result, Handle):
                raise PlaybackError(f"Record {index}: object creation did not return a handle")
            slots[slot] = result
            if backend.is_null_object(result):
                release(slot)
        if name == "save_dc":
            if not levels.saved(result):
                raise PlaybackError(f"Record {index}: save did not return a valid saved DC identifier")
        elif name == "restore_dc":
            levels.restored(native_saved)
        if record.kind == RecordType.DELETEOBJECT:
            slots[record.object_index] = empty
            release(record.object_index)
    return omissions.result()
