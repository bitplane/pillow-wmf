"""Record GDI commands into WMF with deterministic file-handle allocation."""

import heapq
from dataclasses import replace

from ..bitmap import RejectedBitmap, read_pattern_dib
from ..bitmap16 import read_bitmap16
from ..clip import too_far
from ..constants import BS_PATTERN, MFCOMMENT
from ..emf.dib import UnsizedLines, info_header, recorded_dib
from ..execution import CREATED_KINDS
from ..gdi import Call, Handle, UnsupportedOperation
from ..objects import BitmapData
from ..paint import uses_source
from ..raster_state import brush_created
from ..trace import TraceContext
from ..transfer import accepts_dib, accepts_pattern
from .adapters import wire_arguments
from .bindings import BINDINGS
from .file import Metafile, PlaceableHeader
from .records import Record


def _recorded_arguments(name: str, a: dict) -> dict | None:
    """The arguments of a call as Windows records them, or None for a call that fails and so has no record."""
    if name == "create_brush":
        made = brush_created(a)
    elif name == "create_palette":
        made = a["palette"] is not None and a["palette"].entries
    elif name == "create_region":
        made = a["region"] is not None and not any(map(too_far, a["region"].rectangles))
    elif name == "create_pattern_brush":
        made = read_bitmap16(a["bitmap"], native_pattern=a["bitmap"].format == "pattern16").device
    elif name == "create_dib_pattern_brush":
        legacy = a["style"] == BS_PATTERN  # Made through a monochrome bitmap, which GDI makes of no top-down DIB.
        usage = 0 if legacy else a["color_usage"]
        layout = read_pattern_dib(a["bitmap"], color_usage=usage)
        a |= {"bitmap": _widened(a["bitmap"], layout.data[: layout.offset], layout.data[layout.offset :], usage)}
        layout = replace(read_pattern_dib(a["bitmap"], color_usage=usage), color_usage=0)
        accepted = accepts_dib(layout) and not layout.top_down if legacy else accepts_pattern(layout)
        made = layout.complete and accepted
    elif name == "stretch_dib" and not uses_source(a["rop"]):
        made = True
        a |= {"color_usage": a["color_usage"] & 0xFFFF}
    elif name in ("stretch_dib", "set_dib_to_device"):
        if a["source"] is None or isinstance(a["source"], UnsizedLines):
            return None
        info, bits, faults = recorded_dib(a["source"], a["color_usage"])
        made = not faults & {"planes", "masks", "usage"}
        a |= {"source": _widened(a["source"], info, bits, a["color_usage"])}
    else:
        made = True
    return a if made else None


def _widened(bitmap: BitmapData, info: bytes, bits: bytes, usage: int) -> BitmapData:
    """The DIB, with a longer header for a core one, as GDI gives it: playback takes no DIB with a core header."""
    if bitmap.data[:4] != b"\x0c\0\0\0":
        return bitmap
    return BitmapData("dib", info_header(info, usage) + bits)


def _check_binding(call: Call) -> None:
    if call.name not in BINDINGS:
        raise UnsupportedOperation(f"A WMF has no record for {call.name}")


class Recorder(TraceContext):
    """A checked command recorder, not a rendering device-context emulator.

    Use direct Record construction for reserved fields, unknown opcodes and
    intentionally invalid test cases. Public calls use logical backend handles.
    """

    def __init__(
        self,
        *,
        trace_calls: bool = False,
    ):
        super().__init__(trace_calls=trace_calls)
        self.records: list[Record] = []
        self._indexes: dict[Handle, int] = {}
        self._free: list[int] = []
        self._capacity = 0
        self._null: set[Handle] = set()

    def is_null_object(self, handle: Handle) -> bool:
        return handle in self._null

    def fail(self, call: Call) -> None:
        """Playback into a recording DC copies the record of a bitmap transfer, whatever is wrong with the bitmap."""
        token = super().prepare(call)
        _check_binding(call)
        self.apply(self._recorded(token))

    def prepare(self, call: Call):
        if call.name == "gdi_comment":
            # GdiComment on a WMF DC writes the MFCOMMENT escape.
            call = Call.make("escape", escape_function=MFCOMMENT, data=call.kwargs["data"])
        token = super().prepare(call)
        call = token.call
        _check_binding(call)
        try:
            arguments = _recorded_arguments(call.name, call.kwargs)
        except RejectedBitmap:
            arguments = None
        if arguments is None:
            return replace(token, null_object=call.name in CREATED_KINDS)
        return self._recorded(replace(token, call=Call.unchecked(call.name, **arguments)))

    def _recorded(self, token):
        """The token with the record of its call, unless the call names an object that couldn't be made."""
        call = token.call
        binding = BINDINGS[call.name]
        arguments = wire_arguments(call.name, call.kwargs)
        for parameter in binding.signed_words:
            value = arguments[parameter]
            if not -32768 <= value <= 32767:
                raise ValueError(f"{parameter} must fit a signed WMF word")
            arguments[parameter] = value & 0xFFFF
        for parameter, field in binding.references:
            handle = arguments.pop(parameter)
            null = handle is None or self.is_null_object(handle)
            if null and call.name != "select_clip_region":
                return token
            if call.name == "select_clip_region":
                if null:
                    arguments[field] = 0
                    continue
                if self._indexes[handle] == 0:
                    raise ValueError("WMF clip region slot zero means reset; use select_object for this region")
            arguments[field] = self._indexes[handle]
        if call.name == "create_pen":
            arguments["unused_y"] = 0
        if call.name == "set_layout":
            arguments["reserved"] = 0
        record = binding.record(**arguments)
        record.to_bytes()  # Validate before changing bookkeeping or appending.
        return replace(token, payload=record)

    def _execute(self, prepared):
        call = prepared.call
        result = self._commit(call)
        if prepared.null_object:
            self._null.add(result)
        if prepared.payload is None:
            return result
        if call.name in CREATED_KINDS:
            if self._free:
                index = heapq.heappop(self._free)
            else:
                index = self._capacity
                self._capacity += 1
            self._indexes[result] = index
        elif call.name == "delete_object":
            heapq.heappush(self._free, self._indexes.pop(call.kwargs["handle"]))
        self.records.append(prepared.payload)
        return result

    def metafile(self, *, placeable: PlaceableHeader | None = None) -> Metafile:
        return Metafile.build(self.records, placeable=placeable)

    def to_bytes(self, *, placeable: PlaceableHeader | None = None) -> bytes:
        return self.metafile(placeable=placeable).to_bytes()
