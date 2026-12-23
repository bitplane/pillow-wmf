"""GDI's recording of a WMF on the display, which GDI+ makes of a file without placeable bounds."""

from dataclasses import replace

from ..bitmap import RejectedBitmap
from ..emf.recorder import Recorder, _Object
from ..execution import CREATED_KINDS
from ..gdi import Call
from ..numeric import float32_down
from ..objects import BitmapData


class DisplayRecorder(Recorder):
    """A ``Recorder`` for the calls of any WMF, whose bitmaps may be of any size, and damaged.

    GDI+ has it made while the processor rounds down; see ``float32_down``.
    """

    scale_rounding = staticmethod(float32_down)

    def prepare(self, call: Call):
        source = call.kwargs.get("source")
        if isinstance(source, BitmapData) and len(source.data) % 4:
            # A WMF aligns its data to words, an EMF to double words.
            padded = replace(source, data=source.data + bytes(-len(source.data) % 4))
            call = Call.unchecked(call.name, **call.kwargs | {"source": padded})
        return super().prepare(call)

    def _record(self, call: Call, state):
        try:
            return super()._record(call, state)
        except RejectedBitmap:
            # GDI refuses the bitmap: a creation fails, and any other call has no effect.
            if call.name in CREATED_KINDS:
                self._created(state, _Object(CREATED_KINDS[call.name], null=True))
            return []
