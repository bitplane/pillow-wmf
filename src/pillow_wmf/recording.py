"""Draw and record the same GDI commands through exclusively owned contexts."""

from dataclasses import replace
from typing import TYPE_CHECKING

from PIL import Image

from .execution import CREATED_KINDS, REFERENCES, STOCK_OBJECT_KINDS, ExecutionContext
from .gdi import Call, Handle, InvalidOperation, PreparedCall
from .limits import Limits

if TYPE_CHECKING:
    from .emf.records import Record as EmfRecord
    from .emf.records import UnknownRecord as UnknownEmfRecord


def _published_kind(call: Call) -> str | None:
    """The kind of object the call returns a handle to, if it does."""
    if call.name == "get_stock_object":
        return STOCK_OBJECT_KINDS[call.kwargs["index"]]
    return CREATED_KINDS.get(call.name)


class RecordingContext(ExecutionContext[tuple[int, int]]):
    """Pair fresh staged backends, rejecting work before either side applies it.

    Issue all drawing through this wrapper after construction. Direct changes
    to the image, backend state or recorder records are not captured. Rendering
    a recording requires the same canvas, initial background and font setup.
    Unexpected execution failures invalidate the pair; no pixel rollback is
    attempted.

    Replaying the recording draws the live image except where Windows parts
    the two as well. A WMF plays a charset 254 (UTF-8) font as
    DEFAULT_CHARSET, so its text may replay differently. An EMF holds a brush
    of GDI's internal hatches 8 to 11, which paints in the text or background
    colour, as a solid brush of its own colour. A DIB_PAL_INDICES pattern pen
    is created live, but EMF playback creates none, so its lines replay in the
    pen selected before it.

    A WMF holds bitmaps of 16 and 32 bits in 24, as Windows records them, which
    HALFTONE can draw a little differently. A recorder made with ``as_windows``
    also leaves out what Windows does, which a replay then lacks.

    An EMF played into the pair is drawn whole, so that the recording holds it
    whole. Played into a drawing alone, it leaves out the records whose bounds
    lie outside the clip.

    An EMF plays in GM_ADVANCED, while a new context starts in GM_COMPATIBLE,
    whose curves, rounded corners and inside-frame pens can differ by some
    pixels: set GM_ADVANCED before drawing to see what a replay draws. A world
    transform set in GM_COMPATIBLE has no effect live, but is recorded and
    moves what follows it in a replay.

    An EMF also plays every page as one transform over its own. An arc_to
    that no move_to came before starts at the old origin live and at the new
    one in a replay; dashes carry on live across a change of mapping and
    start again in a replay; an MM_ISOTROPIC page is made square when it is
    used live and after each record in a replay; and the metric modes measure
    by the resolution live and by the header's millimetres in a replay, which
    can put a line a pixel aside.

    A creation that fails natively returns a null handle and, as on Windows,
    records nothing; neither do the calls that fail on that null object.
    Selecting it as the clip region records the reset that a NULL region
    makes.
    """

    def __init__(self, drawing: ExecutionContext, recorder: ExecutionContext, *, trace_calls: bool = False) -> None:
        if drawing is recorder:
            raise ValueError("Drawing and recording require distinct contexts")
        for backend in (drawing, recorder):
            if not isinstance(backend, ExecutionContext):
                raise TypeError("Recording requires staged ExecutionContext backends")
            backend._check_usable()
            if backend._revision or getattr(backend, "records", ()):
                raise ValueError("Recording must start with fresh contexts")
        super().__init__(trace_calls=trace_calls)
        self.drawing = drawing
        self.recorder = recorder
        self._backends = (drawing, recorder)
        self._backend_revisions = tuple(backend._revision for backend in self._backends)
        self._handles = {}

    @property
    def image(self) -> Image.Image:
        """The live image; mutating it directly bypasses recording."""
        self._check_usable()
        return self.drawing.image

    @property
    def size(self) -> tuple[int, int]:
        """Of the live image, in pixels."""
        return self.drawing.size

    @property
    def limits(self) -> Limits:
        """Those of the drawing."""
        return self.drawing.limits

    @property
    def keeps_undrawn(self) -> bool:
        return self.recorder.keeps_undrawn

    def copy_record(self, record: "EmfRecord | UnknownEmfRecord") -> bool:
        self._check_usable()
        return self.recorder.copy_record(record)

    def extend_limits(self, size: int) -> None:
        self.drawing.extend_limits(size)

    def charge_work(self, units: int) -> None:
        self.drawing.charge_work(units)

    def fail(self, call: Call) -> None:
        self._check_usable()
        self.recorder.fail(call)
        self._backend_revisions = tuple(backend._revision for backend in self._backends)

    def is_null_object(self, handle: Handle) -> bool:
        known = handle.owner is self and handle in self._handles
        return known and self.drawing.is_null_object(self._handles[handle][0])

    def _check_usable(self):
        super()._check_usable()
        if any(backend._failed for backend in self._backends) or self._backend_revisions != tuple(
            backend._revision for backend in self._backends
        ):
            self._failed = True
            raise RuntimeError("Recording context is unusable: a backend was modified independently")

    def _arguments(self, call: Call, side: int) -> dict | None:
        """The call's arguments for one backend, or None when the recorder has nothing to record."""
        arguments = call.kwargs
        for name in REFERENCES.get(call.name, {}):
            handle = arguments[name]
            arguments[name] = None if handle is None else self._handles[handle][side]
            if handle is not None and arguments[name] is None:
                # The recorder never saw this failed creation: the call gets NULL.
                if call.name not in ("select_clip_region", "ext_select_clip_region"):
                    return None  # Natively, the call fails and records nothing.
                if call.name == "ext_select_clip_region" and arguments["mode"] != 5:  # RGN_COPY
                    raise InvalidOperation("Only RGN_COPY accepts a null region")
        if call.name == "restore_dc" and arguments["saved_dc"] > 0:  # A relative level is the same for both.
            index = self._saved_index(arguments["saved_dc"])
            arguments["saved_dc"] = self._saved[index][side]
        return arguments

    def prepare(self, call: Call) -> PreparedCall:
        token = super().prepare(call)
        call = token.call
        drawing = self.drawing.prepare(Call.unchecked(call.name, **self._arguments(call, 0)))
        arguments = self._arguments(call, 1)
        recording = None
        if arguments is not None and not drawing.null_object:
            recording = self.recorder.prepare(Call.unchecked(call.name, **arguments))
            if recording.null_object:
                raise ValueError(f"The drawing and recording contexts disagree on whether {call.name} creates")
        return replace(token, payload=(drawing, recording))

    def _check_prepared(self, prepared: PreparedCall):
        super()._check_prepared(prepared)
        for backend, operation in zip(self._backends, prepared.payload, strict=True):
            if operation is not None:
                backend._check_prepared(operation)

    def _execute(self, prepared: PreparedCall):
        call = prepared.call
        results = tuple(
            None if operation is None else backend.apply(operation)
            for backend, operation in zip(self._backends, prepared.payload, strict=True)
        )
        kind = _published_kind(call)
        if kind is not None:
            null = prepared.payload[0].null_object
            for backend, result in zip(self._backends, results, strict=True):
                if result is None and null and backend is self.recorder:
                    continue  # A failed creation, which the recorder never sees.
                if not isinstance(result, Handle) or result.owner is not backend or result.kind != kind:
                    raise RuntimeError("Backend creation did not return its own correctly typed handle")
                if backend.is_null_object(result) != null:
                    raise RuntimeError("Backend creation did not fail as prepared")
        elif call.name == "save_dc":
            for side, result in enumerate(results):
                if type(result) is not int or result <= 0 or any(frame[side] == result for frame in self._saved):
                    raise RuntimeError("Backend returned an invalid saved-state identifier")
        result = self._commit(call, saved_state=results)
        if kind is not None:
            self._handles[result] = results
        elif call.name == "delete_object":
            handle = call.kwargs["handle"]
            del self._handles[handle]
            self._live.pop(handle.serial, None)  # A null object's handle is this context's own, unlike a backend's.
        self._backend_revisions = tuple(backend._revision for backend in self._backends)
        return result
