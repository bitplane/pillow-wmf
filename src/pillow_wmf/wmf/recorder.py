"""Record GDI commands into WMF with deterministic file-handle allocation."""

import heapq
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from ..binary import FieldError
from ..bitmap import RejectedBitmap, encode_dib24, read_dib, read_pattern_dib
from ..bitmap16 import Bitmap16Layout, monochrome_layout, read_bitmap16
from ..clip import too_far
from ..constants import BS_DIBPATTERN, BS_NULL, BS_PATTERN, BS_SOLID, ETO_PDY, HS_API_MAX, MFCOMMENT, PS_NULL
from ..dib_header import INFO_SIZE, Compression, DIBHeader, dib_header, with_fields
from ..emf.bitmaps import StretchDIBits
from ..emf.dib import (
    UnsizedLines,
    device_pattern,
    dib_height,
    packed_bitmap,
    recorded_dib,
    with_every_colour,
)
from ..execution import CREATED_KINDS
from ..gdi import Call, Handle, PreparedCall, UnsupportedOperation
from ..objects import BitmapData, PlayedSource
from ..paint import uses_source
from ..playback import saved_index
from ..raster_state import brush_created, pen_style
from ..trace import TraceContext
from ..transfer import accepts_pattern, monochrome_pattern
from . import fixed, variable
from .adapters import wire_arguments
from .bindings import BINDINGS
from .constants import RecordType
from .file import Metafile, PlaceableHeader
from .objects import Region
from .records import Record

# What GDI writes for its stock objects.
NULL_PEN = {"style": PS_NULL, "width": 1, "color": 0}
NULL_BRUSH = {"style": BS_NULL, "color": 0, "hatch": 0}
BLACK_AND_WHITE = b"\0\0\0\0\xff\xff\xff\0"
# GDI writes 32 bits of these, of which playback reads 16, with a sign.
MODES = tuple(
    getattr(RecordType, name)
    for name in ("SETBKMODE", "SETPOLYFILLMODE", "SETROP2", "SETSTRETCHBLTMODE", "SETTEXTALIGN")
)
PALETTE_CHANGES = ("animate_palette", "resize_palette", "set_palette_entries")
SLOTS = 0xFFFF  # The header counts them in 16 bits.


@dataclass(eq=False)
class _Object:
    kind: str
    creation: Record | None  # None if GDI has no record for it.
    stock: bool = False
    index: int | None = None  # Its slot in the file, once it is written.


@dataclass(frozen=True)
class _Step:
    """What a call adds to the file."""

    records: list[Record]
    written: list[_Object] = field(default_factory=list)  # These take the lowest free slots.
    selected: _Object | None = None
    freed: tuple[int, ...] = ()
    spare: tuple[_Object, ...] = ()  # Those of ``Recorder._kept`` that are deleted first after all.


def _created_object(name: str, a: dict, as_windows: bool) -> _Object | None:
    """The object that a call makes, or None if it fails."""
    stock = False
    if name == "create_brush":
        if not brush_created(a):
            return None
        stock = a["style"] == BS_NULL
        if stock:
            a |= NULL_BRUSH
        elif a["style"] == BS_SOLID or a["hatch"] in (6, 7) or (as_windows and a["hatch"] >= HS_API_MAX):
            # GDI writes all its internal hatches so, but from 8 on they draw in the colour of the text or background.
            a |= {"style": BS_SOLID, "hatch": 0}
    elif name == "create_pen":
        a |= {"style": pen_style(a["style"])}
        stock = a["style"] == PS_NULL
        if stock:
            a |= NULL_PEN
    elif name == "create_palette":
        if a["palette"] is None or not a["palette"].entries:
            return None
    elif name == "create_region":
        if a["region"] is None or any(map(too_far, a["region"].rectangles)):
            return None
        return _Object("region", variable.CreateRegion(_region(wire_arguments(name, a)["region"], as_windows)))
    elif name == "create_pattern_brush":
        layout = read_bitmap16(a["bitmap"], native_pattern=a["bitmap"].format == "pattern16")
        if layout.device is None:
            return None
        if as_windows or layout.device in (1, 32):
            return _Object("brush", _device_pattern(layout.device_bitmap()))
    elif name == "create_dib_pattern_brush" and a["style"] == BS_PATTERN:
        pattern = monochrome_pattern(read_pattern_dib(a["bitmap"]))
        return None if pattern is None else _Object("brush", _device_pattern(monochrome_layout(pattern)))
    elif name == "create_dib_pattern_brush":
        layout = read_pattern_dib(a["bitmap"], color_usage=a["color_usage"])
        if not layout.complete or not accepts_pattern(
            replace(layout, color_usage=0, header_size=max(layout.header_size, 40))
        ):
            return None
        a["style"] = BS_DIBPATTERN
        if layout.depth <= 8:
            a["bitmap"] = BitmapData("dib", b"".join(packed_bitmap(a["bitmap"], a["color_usage"])))
        elif as_windows or layout.color_usage != 2 or layout.depth == 32:
            # GDI writes one without a table in 24 bits, which draws even where palette indices make a brush draw nothing.
            a |= {"bitmap": encode_dib24(layout.decode()), "color_usage": 0}
    return _Object(CREATED_KINDS[name], _record(Call.unchecked(name, **a)), stock)


def _region(region: Region, as_windows: bool) -> Region:
    """The region with the header that GDI gives it. It counts no scan for an empty one, which playback can't make."""
    if as_windows and region.scans[0].top == region.scans[-1].bottom:
        region = replace(region, scans=())
    size = 24 + sum(len(scan.to_bytes()) for scan in region.scans)
    return replace(region, object_count=0x2F6, declared_size=size)


def _device_pattern(layout: Bitmap16Layout) -> Record | None:
    """The record of a brush made of a bitmap in a device format."""
    if layout.device == 1:
        header, bits = device_pattern(layout)
        return variable.DibCreatePatternBrush(BS_PATTERN, 0, BitmapData("dib", header + BLACK_AND_WHITE + bits))
    if layout.device == 32:
        return variable.DibCreatePatternBrush(BS_DIBPATTERN, 0, encode_dib24(layout.decode()))
    return None  # The display takes no such brush.


def _transferred(name: str, a: dict, as_windows: bool) -> dict | None:
    """The arguments of a transfer as GDI writes them, or None for one that fails and so has no record.

    GDI writes only the lines that SetDIBitsToDevice draws, but doesn't play such a record, and it writes nothing for
    a StretchDIBits of 16 or 32 bits that starts with its top row. Unless ``as_windows`` is set, these can be played.
    """
    if name == "stretch_dib" and not uses_source(a["rop"]):
        return a | {"color_usage": a["color_usage"] & 0xFFFF, "source": None}
    if a["source"] is None or isinstance(a["source"], UnsizedLines):
        return None
    lines = None
    if name == "set_dib_to_device":
        height = abs(dib_height(a["source"].data) or 0)
        lines = min(a["scan_count"], (height - a["start_scan"]) & 0xFFFFFFFF)
        if not lines:
            return None
        if not as_windows:
            lines = None
    try:
        info, bits, faults = recorded_dib(a["source"], a["color_usage"], lines)
    except RejectedBitmap:
        return None
    if faults & {"planes", "masks", "usage"}:
        return None
    if not isinstance(a["source"], PlayedSource):
        info, bits = with_every_colour(a["source"], a["color_usage"], info, bits)
    header = DIBHeader.read(info)
    if name == "stretch_dib" and header.height < 0 and header.depth in (16, 32) and as_windows:
        return None
    if a["color_usage"] == 2 and header.depth == 32 and not as_windows:
        # Palette indices draw as colours in 32 bits, but not at all in the 24 that are written.
        a |= {"color_usage": 0}
    info, bits = _in_24_bits(info, bits, lines)
    return a | {"source": BitmapData("dib", info + bits)}


def _in_24_bits(info: bytes, bits: bytes, lines: int | None) -> tuple[bytes, bytes]:
    """A bitmap as GDI writes it: one of more than 8 bits without its masks, if it is all there or has ``lines``."""
    size, width, height, _, depth, compression, *_ = DIBHeader.read(info)
    lines = abs(height) if lines is None else lines
    direct = depth in (16, 32) and compression in (Compression.RGB, Compression.BITFIELDS)
    if size != INFO_SIZE or not direct or not lines:
        return info, bits
    cut = with_fields(info, height=lines if height > 0 else -lines)
    encoded = encode_dib24(read_dib(BitmapData("dib", cut + bits)).decode(), top_down=height < 0).data
    return dib_header(width, height, 24, image_size=len(encoded[40:]) // lines * abs(height)), encoded[40:]


def _record(call: Call, slots: Mapping[Handle, int] | None = None) -> Record:
    """The record of a call, given the slots of the objects that it names."""
    binding = BINDINGS[call.name]
    arguments = wire_arguments(call.name, call.kwargs)
    for parameter in binding.signed_words:
        value = arguments[parameter]
        if not -32768 <= value <= (0xFFFF if parameter == "mode" else 32767):
            raise _too_large(call)
        arguments[parameter] = value & 0xFFFF
    for parameter, field_name in binding.references:
        arguments[field_name] = (slots or {}).get(arguments.pop(parameter), 0)
    if call.name == "create_pen":
        arguments["unused_y"] = 0
    if call.name == "set_layout":
        arguments["reserved"] = 0
    try:
        record = binding.record(**arguments)
        encoded = record.to_bytes()  # Validate before changing bookkeeping or appending.
    except FieldError as error:
        raise _too_large(call) from error
    if record.kind in MODES:
        record = replace(record, trailing=bytes([0xFF * (encoded[7] >> 7)] * 2))
    return record


def _too_large(call: Call) -> UnsupportedOperation:
    return UnsupportedOperation(f"A WMF has only 16 bits for a number, and one of this {call.name} needs more")


def _check_binding(call: Call) -> None:
    if call.name not in BINDINGS:
        raise UnsupportedOperation(f"A WMF has no record for {call.name}")


class Recorder(TraceContext):
    """A checked command recorder, not a rendering device-context emulator.

    It writes what Windows does, each object where a call first uses it, and
    besides that whatever Windows can play but leaves out: changes to a palette,
    the removal of the clip region, text with pairs of advances, 16 and 32 bit
    bitmaps from the top, all lines for a band of SetDIBitsToDevice and, of an EMF
    that is played into it, the bitmaps of BitBlt, StretchBlt and
    SetDIBitsToDevice. With ``as_windows`` it leaves those out too, so that the
    file is the one that Windows writes, but may not draw what the calls draw.

    Use direct Record construction for reserved fields, unknown opcodes and
    intentionally invalid test cases. Public calls use logical backend handles.
    """

    def __init__(
        self,
        *,
        trace_calls: bool = False,
        as_windows: bool = False,
    ) -> None:
        super().__init__(trace_calls=trace_calls)
        self._as_windows = as_windows
        self.records: list[Record] = []
        self._objects: dict[Handle, _Object] = {}
        self._stock: dict[str, _Object] = {}
        self._selected: dict[str, _Object] = {}  # GDI knows the last one of each kind, whatever RestoreDC selects.
        self._kept: list[_Object] = []  # Deleted, but not in the file.
        self._free: list[int] = []
        self._capacity = 0
        self._null: set[Handle] = set()

    def is_null_object(self, handle: Handle) -> bool:
        return handle in self._null

    def fail(self, call: Call) -> None:
        """Playback into a recording DC copies the record of a bitmap transfer, whatever is wrong with the bitmap.

        A RestoreDC is written too, unless the file itself has a level that it would go back to.
        """
        if call.name == "restore_dc":
            self._check_usable()
            if saved_index(call.kwargs["saved_dc"], self._save_depth) is None:
                self.records.append(_record(call))
            return
        token = super().prepare(call)
        _check_binding(call)
        self.apply(self._played(token) or replace(token, payload=_Step([_record(call)])))

    def prepare(self, call: Call) -> PreparedCall:
        if call.name == "gdi_comment":
            # GdiComment on a WMF DC writes the MFCOMMENT escape.
            call = Call.make("escape", escape_function=MFCOMMENT, data=call.kwargs["data"])
        token = super().prepare(call)
        name, a = token.call.name, token.call.kwargs
        _check_binding(token.call)
        if name in CREATED_KINDS:
            try:
                made = _created_object(name, a, self._as_windows)
            except RejectedBitmap:
                made = None
            return replace(token, payload=made, null_object=made is None)
        if name == "delete_object":
            return self._deleted(token, a["handle"])
        if BINDINGS[name].references:
            return self._using(token)
        if self._left_out(name, a):
            return token
        if name in ("stretch_dib", "set_dib_to_device", "dib_bit_blt", "dib_stretch_blt"):
            if played := self._played(token):
                return played
            if name in ("stretch_dib", "set_dib_to_device"):
                a = _transferred(name, a, self._as_windows)
                if a is None:
                    return token
                if a["source"] is None and not self._as_windows:
                    # Playback takes a STRETCHDIB record without a bitmap for a truncated one.
                    name, a = "pat_blt", {key: a[key] for key in ("x", "y", "width", "height", "rop")}
        return replace(token, payload=_Step([_record(Call.unchecked(name, **a))]))

    def _left_out(self, name, a):
        """Whether a call has no record: one that draws nothing, or that Windows leaves out."""
        if name in ("polygon", "polyline"):
            return not a["points"]
        paired = name == "ext_text_out" and a["options"] & ETO_PDY
        if paired and a["text"] and not a["advances"]:
            return True
        return self._as_windows and (paired or name in PALETTE_CHANGES)

    def _played(self, token):
        """The token of a played transfer that isn't recorded as its call."""
        source = token.call.kwargs.get("source")
        if not isinstance(source, PlayedSource):
            return None
        if isinstance(source.record, Record):
            return replace(token, payload=_Step([source.record]))  # Playback copies it.
        return token if self._as_windows and not isinstance(source.record, StretchDIBits) else None

    def _deleted(self, token, handle):
        """GDI doesn't write that the last selected object is deleted, nor uses its slot again. We do once none is left."""
        made = self._objects.get(handle)
        if made is None or made.index is None or made.stock or made is self._selected.get(made.kind):
            return token
        return replace(token, payload=_Step([fixed.DeleteObject(made.index)], freed=(made.index,)))

    def _using(self, token):
        """The token of a call that names objects, with the records of those that aren't written yet."""
        name, a = token.call.name, token.call.kwargs
        handles = [a[parameter] for parameter, _ in BINDINGS[name].references]
        if any(handle is None or self.is_null_object(handle) for handle in handles):
            removes_clip = name == "select_clip_region" and not self._as_windows
            return replace(token, payload=_Step([fixed.SelectClipRegion(0)])) if removes_clip else token
        used = [self._objects[handle] for handle in handles]
        if any(made.creation is None for made in used):
            return token
        written = [made for made in dict.fromkeys(used) if made.index is None]
        spare = ()
        if self._capacity + len(written) - len(self._free) > SLOTS:
            spare = tuple(made for made in self._kept if made is not self._selected.get(made.kind))
        free = heapq.nsmallest(len(written), [*self._free, *(made.index for made in spare)])
        free += range(self._capacity, self._capacity + len(written))
        slots = dict(zip(written, free, strict=False))
        indexes = [slots.get(made, made.index) for made in used]
        records = [*(fixed.DeleteObject(made.index) for made in spare), *(made.creation for made in written)]
        selects = name in ("select_object", "select_palette", "select_clip_region")
        if name == "select_clip_region":
            records.append(fixed.SelectObject(indexes[0]))
        else:
            records.append(_record(token.call, dict(zip(handles, indexes, strict=True))))
        freed = ()
        if used[0].kind == "region":  # GDI writes a region for each use.
            freed = indexes[:1]
            records.append(fixed.DeleteObject(*freed))
        selected = used[0] if selects and not freed else None
        return replace(token, payload=_Step(records, written, selected, tuple(freed), spare))

    def _execute(self, prepared):
        call, step = prepared.call, prepared.payload
        result = self._commit(call)
        if call.name in CREATED_KINDS:
            if step is None:
                self._null.add(result)
            else:
                self._objects[result] = self._stock.setdefault(step.kind, step) if step.stock else step
            return result
        if call.name == "delete_object":
            made = self._objects.pop(call.kwargs["handle"], None)
            if step is None and made is not None and made.index is not None and not made.stock:
                self._kept.append(made)
        if step is None:
            return result
        if step.spare:
            self._kept = [made for made in self._kept if made is self._selected.get(made.kind)]
            for made in step.spare:
                heapq.heappush(self._free, made.index)
        for made in step.written:
            if self._free:
                index = heapq.heappop(self._free)
            else:
                index = self._capacity
                self._capacity += 1
            if made.kind != "region":
                made.index = index
        for index in step.freed:
            heapq.heappush(self._free, index)
        if step.selected is not None:
            self._selected[step.selected.kind] = step.selected
        self.records.extend(step.records)
        return result

    def metafile(self, *, placeable: PlaceableHeader | None = None) -> Metafile:
        return Metafile.build(self.records, placeable=placeable)

    def to_bytes(self, *, placeable: PlaceableHeader | None = None) -> bytes:
        return self.metafile(placeable=placeable).to_bytes()
