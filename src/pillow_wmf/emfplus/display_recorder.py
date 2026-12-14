"""GDI's recording of a WMF on the display, which GDI+ makes of a file without placeable bounds."""

import struct
from dataclasses import replace

from ..binary import FormatError, ResourceLimitError
from ..bitmap import RejectedBitmap
from ..emf.recorder import Recorder, _Object
from ..execution import CREATED_KINDS
from ..gdi import Call, InvalidOperation, UnsupportedOperation
from ..objects import BitmapData


class DisplayRecorder(Recorder):
    """A ``Recorder`` for the calls of any WMF, whose bitmaps may be of any size, and damaged."""

    def prepare(self, call: Call):
        source = call.kwargs.get("source")
        if isinstance(source, BitmapData) and len(source.data) % 4:
            # A WMF aligns its data to words, an EMF to double words.
            padded = replace(source, data=source.data + bytes(-len(source.data) % 4))
            call = Call.make(call.name, **call.kwargs | {"source": padded})
        try:
            return super().prepare(call)
        except (ResourceLimitError, InvalidOperation, UnsupportedOperation):
            raise
        except (FormatError, ValueError, struct.error) as error:
            raise UnsupportedOperation(f"{call.name} cannot be recorded: {error}") from error

    def _record(self, call: Call, state):
        brush = call.kwargs.get("brush")
        if brush is not None and self._object(state, brush).null:
            return []  # GDI paints no region with a brush that it could not create.
        try:
            return super()._record(call, state)
        except RejectedBitmap:
            # GDI refuses the bitmap: a creation fails, and any other call has no effect.
            if call.name in CREATED_KINDS:
                self._created(state, _Object(CREATED_KINDS[call.name], null=True))
            return []
