"""WMF recorders for fixtures: they write each object where it is made, which Windows only does where it is used."""

import heapq
from dataclasses import replace

from pillow_wmf.bitmap import RejectedBitmap, read_pattern_dib
from pillow_wmf.bitmap16 import read_bitmap16
from pillow_wmf.constants import BS_PATTERN, MFCOMMENT
from pillow_wmf.emf.dib import info_header, recorded_dib
from pillow_wmf.execution import CREATED_KINDS
from pillow_wmf.gdi import Call
from pillow_wmf.objects import BitmapData
from pillow_wmf.paint import uses_source
from pillow_wmf.trace import TraceContext
from pillow_wmf.transfer import accepts_dib, accepts_pattern
from pillow_wmf.wmf import Recorder
from pillow_wmf.wmf.adapters import wire_arguments
from pillow_wmf.wmf.bindings import BINDINGS


class VerbatimRecorder(Recorder):
    """Writes every call as it is given, also one that fails for its bitmap or creates nothing."""

    def __init__(self, **options):
        super().__init__(**options)
        self._indexes = {}

    def prepare(self, call):
        if call.name == "gdi_comment":
            call = Call.make("escape", escape_function=MFCOMMENT, data=call.kwargs["data"])
        token = TraceContext.prepare(self, call)
        name = token.call.name
        binding = BINDINGS[name]
        arguments = wire_arguments(name, token.call.kwargs)
        for parameter in binding.signed_words:
            if not -32768 <= arguments[parameter] <= 32767:
                raise ValueError(f"{parameter} must fit a signed WMF word")
            arguments[parameter] &= 0xFFFF
        for parameter, field in binding.references:
            handle = arguments.pop(parameter)
            arguments[field] = 0 if handle is None else self._indexes[handle]
        if name == "create_pen":
            arguments["unused_y"] = 0
        if name == "set_layout":
            arguments["reserved"] = 0
        record = binding.record(**arguments)
        record.to_bytes()
        return replace(token, payload=record)

    def _execute(self, prepared):
        call = prepared.call
        result = self._commit(call)
        if call.name in CREATED_KINDS:
            if self._free:
                self._indexes[result] = heapq.heappop(self._free)
            else:
                self._indexes[result] = self._capacity
                self._capacity += 1
        elif call.name == "delete_object":
            heapq.heappush(self._free, self._indexes.pop(call.kwargs["handle"]))
        self.records.append(prepared.payload)
        return result


class EagerRecorder(VerbatimRecorder):
    """Leaves out the calls that fail for their bitmap, and those with a brush that couldn't be made."""

    def prepare(self, call):
        token = TraceContext.prepare(self, call)
        try:
            arguments = _accepted(token.call.name, token.call.kwargs)
        except RejectedBitmap:
            arguments = None
        if arguments is None:
            return replace(token, null_object=call.name in CREATED_KINDS)
        references = BINDINGS[call.name].references if call.name in BINDINGS else ()
        if any(arguments[parameter] in self._null for parameter, _ in references):
            return token
        return super().prepare(Call.unchecked(call.name, **arguments))

    def _execute(self, prepared):
        if prepared.payload is not None:
            return super()._execute(prepared)
        result = self._commit(prepared.call)
        if prepared.null_object:
            self._null.add(result)
        return result


def _accepted(name, a):
    """The arguments with a longer header for a core DIB, which Windows takes in no WMF, or None if the call fails."""
    if name == "create_pattern_brush":
        return a if read_bitmap16(a["bitmap"], native_pattern=a["bitmap"].format == "pattern16").device else None
    if name == "create_dib_pattern_brush":
        legacy = a["style"] == BS_PATTERN
        usage = 0 if legacy else a["color_usage"]
        layout = read_pattern_dib(a["bitmap"], color_usage=usage)
        a |= {"bitmap": _widened(a["bitmap"], layout.data[: layout.offset], layout.data[layout.offset :], usage)}
        layout = replace(read_pattern_dib(a["bitmap"], color_usage=usage), color_usage=0)
        accepted = accepts_dib(layout) and not layout.top_down if legacy else accepts_pattern(layout)
        return a if layout.complete and accepted else None
    if name not in ("stretch_dib", "set_dib_to_device") or (name == "stretch_dib" and not uses_source(a["rop"])):
        return a
    if a["source"] is None:
        return None
    info, bits, faults = recorded_dib(a["source"], a["color_usage"])
    if faults & {"planes", "masks", "usage"}:
        return None
    return a | {"source": _widened(a["source"], info, bits, a["color_usage"])}


def _widened(bitmap, info, bits, usage):
    return BitmapData("dib", info_header(info, usage) + bits) if bitmap.data[:4] == b"\x0c\0\0\0" else bitmap
