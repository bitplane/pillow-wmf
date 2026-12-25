"""The records of an EMF that are played in another way for a WMF than for a picture."""

from dataclasses import replace
from math import isfinite

from ..binary import FormatError
from ..bitmap import RejectedBitmap, encode_dib24, read_dib
from ..constants import (
    SRCCOPY,
)
from ..dib_header import INFO_SIZE, RUNS, Compression, DIBHeader, row_bytes, with_fields
from ..emf import bitmaps as emf_bitmaps
from ..emf import fixed as emf_fixed
from ..emf import variable as emf_variable
from ..emf.dib import DIB_PAL_COLORS, has_two_bits
from ..emf.objects import region_rectangles
from ..emf.player import HANDLERS, EmbeddedPlayback, Playback, culling_box, embedded_metafile, record_type
from ..emf.text import SmallTextOut
from ..emf.validation import accepted
from ..gdi import UnsupportedOperation
from ..numeric import float32
from ..objects import BitmapData, PlayedSource
from ..paint import uses_source
from ..palette import colorref
from . import fixed
from .conversion_ground import Ground
from .conversion_objects import (
    PEN_STYLES,
)
from .conversion_units import device_scales


class _Records:
    """Plays the records that a WMF needs in another way than a picture does."""

    playing = None

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.failed = {}  # The slots in the WMF of objects that couldn't be made.

    def omit(self, reason):
        self.omissions.note(*self.playing, reason)
        self.backend.lost = self.backend.lost or (*self.playing, reason)  # An error here would fail the drawing call.

    def nested(self, metafile, backend, **options):
        return EmbeddedConverter(metafile, backend, **options)

    def play_record(self, index, record):
        self.playing = index, record_type(record)
        self.backend.record = record
        self.backend.device_bits = isinstance(record, emf_bitmaps.SetDIBitsToDevice)
        if self.backend.as_windows and isinstance(record, (emf_fixed.SetLayout, SmallTextOut)):
            return True
        if self.backend.as_windows and isinstance(record, emf_fixed.SetArcDirection) and record.direction != 2:
            record = replace(record, direction=1)  # Also for a direction that GDI doesn't know.
        handler = OWN_HANDLERS.get(type(record))
        # Playback ends at a record of the wrong size, but Windows' conversion doesn't.
        if handler is not None and (self.backend.as_windows or accepted(record, self.transform.page.mode)):
            return handler(self, index, record.kind, record) is not False
        return super().play_record(index, record)

    def clip_region(self, index, kind, record):
        across, skewed, turned, down, x, y = self.transform.fit
        if record.region and self.backend.units.fineness > 1 and not (skewed or turned):
            try:
                rectangles = region_rectangles(record.region, transformed=True)
            except FormatError:
                return
            corners = (corner for box in rectangles for corner in (box[:2], box[2:]))
            self.backend.note_clip_edges(
                [(round(16 * (h * across + x)), round(16 * (v * down + y))) for h, v in corners]
            )
        super().clip_region(index, kind, record)

    def create_object(self, index, kind, record):
        if not self.backend.as_windows:
            super().create_object(index, kind, record)
        # Windows finds no place for an object where there is one already, and writes nothing for it.
        elif record.object_index < len(self.slots) and self.slots[record.object_index] is None:
            backend = self.backend
            backend.slots.made = None
            super().create_object(index, kind, record)
            handle = self.slots[record.object_index]
            if handle is not None and not backend.is_null_object(handle):
                return
            # Windows writes an object that it can't make itself too, and uses it.
            if backend.slots.made is None and isinstance(record, emf_bitmaps.ExtCreatePen):
                width = backend.places.pen_width(record.width) if record.style & 0xF0000 else 0
                style = record.style & 0xF
                color = colorref(backend._state.text_color)
                backend.slots.make(None, fixed.CreatePenIndirect(PEN_STYLES.get(style, style), width, 0, color))
            if backend.slots.made is not None:
                self.failed[record.object_index] = backend.slots.made

    def use_object(self, index, kind, record):
        super().use_object(index, kind, record)
        if record.object_index in self.failed:
            self.backend.write(fixed.SelectObject(self.failed[record.object_index]))
        elif self.backend.as_windows and record.object_index < len(self.slots):
            handle = self.slots[record.object_index]
            if getattr(handle, "kind", None) == "palette" and handle in self.backend.slots:
                self.backend.write(fixed.SelectObject(self.backend.slots[handle]))  # Though it is no such object.

    def free_object(self, index, kind, record):
        super().free_object(index, kind, record)
        slot = self.failed.pop(record.object_index, None)
        if slot is not None:
            self.backend.slots.free(slot)

    def flood_fill(self, index, kind, record):
        if not self.backend.as_windows:
            super().flood_fill(index, kind, record)
            return
        # Windows doesn't keep it within the frame.
        fields = ("x", "y", "color", "mode")
        self.invoke(index, kind, "ext_flood_fill", {field: getattr(record, field) for field in fields})

    def change_palette(self, index, kind, record):
        """Playback selects the palette that it changes, which Windows doesn't write."""
        self.backend.changes_palette = True
        try:
            return super().play_record(index, record)
        finally:
            self.backend.changes_palette = False

    def device_lines(self, index, kind, record):
        """Windows writes the lines that a call has as a bitmap of their own, also those that lie outside of it."""
        if not self.backend.as_windows or not _has_bitmap(record):
            return super().play_record(index, record)
        header = DIBHeader.read(record.bitmap_info)
        given = record.start_scan or record.scan_count < abs(header.height)
        count = record.scan_count
        runs, stride = header.compression in RUNS, row_bytes(header.width, header.depth)
        if not runs and header.size >= INFO_SIZE and header.width and not header.height:
            if count * stride <= len(record.bits):
                self.backend.transfers.write_stored(record, header._replace(height=count), record.start_scan)
            return True
        if not given or not runs and header.compression != Compression.RGB:
            return self.stored_bitmap(index, kind, record)
        if runs:
            lines = self.expanded(record, count, record.bits)
            if lines is None:
                return True
        else:
            bits = record.bits[: count * stride]
            lines = with_fields(record.bitmap_info, height=count, image_size=0) + bits
        arguments = {
            "x": record.x,
            "y": record.y,
            "width": record.src_width,
            "height": record.src_height,
            "src_x": record.src_x,
            "src_y": record.src_y - record.start_scan,
            "src_width": record.src_width,
            "src_height": record.src_height,
            "rop": SRCCOPY,
            "color_usage": record.usage,
            "source": PlayedSource.of(record, BitmapData("dib", lines)),
        }
        self.invoke(index, kind, "stretch_dib", arguments)
        return True

    def stored_bitmap(self, index, kind, record):
        """Windows writes a bitmap as it is stored, also one that playback draws differently or not at all."""
        if not (self.backend.as_windows and _has_bitmap(record) and uses_source(getattr(record, "rop", SRCCOPY))):
            return super().play_record(index, record)
        header = DIBHeader.read(record.bitmap_info)
        masks = isinstance(record, (emf_bitmaps.MaskBlt, emf_bitmaps.PlgBlt))
        empty = header.compression == Compression.RGB and not header.width * header.height
        if header.size >= INFO_SIZE and empty and not masks:
            self.backend.transfers.write_stored(record, header)
            return True
        if header.size < INFO_SIZE or header.depth > 32 or not record.bits:
            return True
        if record.usage == DIB_PAL_COLORS and header.compression == Compression.BITFIELDS:
            return True
        if masks:
            return has_two_bits(record.bitmap_info) or super().play_record(index, record)
        given, height = isinstance(record, emf_bitmaps.SetDIBitsToDevice), header.height
        if isinstance(record, emf_bitmaps.StretchDIBits):
            runs = header.compression in RUNS
            if header.planes != 1 or runs and height < 0:
                return True
            if not runs and len(record.bits) < row_bytes(header.width, header.depth) * abs(header.height):
                return True
        if header.compression in RUNS and (height > 0 or given):
            bits = record.bits if header.image_size or given else b"\0\1"  # It has no pixels at all.
            drawn = self.expanded(record, abs(height), bits)
            if drawn is not None:
                start = record.data_offset()
                places = {"bitmap_offset": start, "bitmap_size": INFO_SIZE, "bits_offset": start + INFO_SIZE}
                record = replace(record, **places, bits_size=len(drawn) - INFO_SIZE, data=drawn)
        return super().play_record(index, record)

    def expanded(self, record, height, bits):
        """A compressed bitmap as Windows writes it: in 24 bits, with black where no run is."""
        data = with_fields(record.bitmap_info, height=height, image_size=len(bits)) + bits
        try:
            layout = read_dib(BitmapData("dib", data), max_pixels=self.backend.max_bitmap_pixels)
        except (RejectedBitmap, UnsupportedOperation):
            return None
        return encode_dib24(layout.decode(gap_color=(0, 0, 0))).data if layout.complete else None

    def set_transform(self, index, kind, matrix=None):
        """Windows keeps the last transform where the one on its device has a number that is too large."""
        if self.backend.as_windows and not all(map(isfinite, matrix or self.transform.device)):
            return
        super().set_transform(index, kind, matrix)

    def comment(self, index, kind, record):
        if not self.backend.as_windows or embedded_metafile(record) is not None:
            super().comment(index, kind, record)


class Converter(_Records, Playback):
    """The EMF's player, which writes objects when the file makes them.

    Windows also writes records that it leaves out of a picture for their bounds.
    """

    def __init__(self, metafile, target, *, strict):
        header = metafile.header
        left, top, right, bottom = header.frame
        upright = min(left, right), min(top, bottom), max(left, right), max(top, bottom)
        super().__init__(replace(metafile, header=replace(header, frame=upright)), target, strict=strict)
        scales = [float32(scale) for scale in device_scales(header.device, header.millimetres, target.units.screen)]
        # The frame keeps its place on the device, in the size it has in millimetres.
        self.transform.fit = self.transform.device = (
            scales[0],
            0.0,
            0.0,
            scales[1],
            *(float(-start) for start in target.units.origin),
        )
        target.lose = self.omit

    def play_record(self, index, record):
        self.backend.place = index
        return super().play_record(index, record)

    def begin(self):
        self.playing = -1, 1
        self.set_transform(-1, 1)
        target = self.backend
        if not target.as_windows and (box := target.show_page(self.metafile.header)) is not None:
            self.cull = culling_box(box, self.metafile.header)
            target.ground = Ground(self.metafile, self.transform.fit, target._bounds, target)
        return True


class EmbeddedConverter(_Records, EmbeddedPlayback):
    """A metafile in a comment of the EMF."""

    def begin(self):
        self.backend.start_nested()
        super().begin()
        self.backend.unwritten = ()
        self.cull = None
        return True

    def steps(self):
        yield from super().steps()
        self.backend.end_nested(self.slots)


def _has_bitmap(record):
    """Whether a record has a bitmap within it, so that playback has nothing to refuse."""
    try:
        return bool(record.bitmap_size) and DIBHeader.read(record.bitmap_info) is not None and record.bits is not None
    except FormatError:
        return False


OWN_HANDLERS = {
    **{record: Converter.use_object for record, handler in HANDLERS.items() if handler is Playback.use_object},
    emf_fixed.DeleteObject: Converter.free_object,
    **{record: Converter.create_object for record, handler in HANDLERS.items() if handler is Playback.create_object},
    emf_fixed.ExtFloodFill: Converter.flood_fill,
    emf_variable.ExtSelectClipRgn: Converter.clip_region,
    emf_fixed.ResizePalette: Converter.change_palette,
    emf_variable.SetPaletteEntries: Converter.change_palette,
    emf_bitmaps.SetDIBitsToDevice: Converter.device_lines,
    emf_bitmaps.StretchDIBits: Converter.stored_bitmap,
    emf_bitmaps.StretchBlt: Converter.stored_bitmap,
    emf_bitmaps.BitBlt: Converter.stored_bitmap,
    emf_bitmaps.MaskBlt: Converter.stored_bitmap,
    emf_bitmaps.PlgBlt: Converter.stored_bitmap,
    **{record: Converter.comment for record, handler in HANDLERS.items() if handler is Playback.comment},
}
