"""An EMF converted to a WMF, as GetWinMetaFileBits does it.

The EMF plays into a DC whose drawing calls write WMF records, with every point
in pixels of the reference device or fractions of them. So the WMF has no transforms, paths or
curves: they are worked out here as they are for drawing.
"""

import heapq
from dataclasses import replace
from fractions import Fraction
from itertools import accumulate, pairwise
from math import atan2, ceil, cos, degrees, floor, hypot, isfinite, radians, sin
from operator import xor
from struct import pack, unpack
from unicodedata import normalize

from ..binary import FieldError, FormatError
from ..bitmap import RejectedBitmap, RGBBitmap, encode_dib, encode_dib24, read_dib, read_pattern_dib
from ..bitmap16 import read_bitmap16
from ..bitmap_font import SYMBOL_CHARSET, font_codepage
from ..budget import GeometryBudget
from ..clip import ClipRegion, PolygonRegion, RegionMask
from ..color_adjustment import NEUTRAL
from ..constants import (
    BLACKONWHITE,
    BS_DIBPATTERN,
    BS_HATCHED,
    BS_NULL,
    BS_PATTERN,
    BS_SOLID,
    COLORONCOLOR,
    ETO_CLIPPED,
    ETO_IGNORELANGUAGE,
    ETO_OPAQUE,
    ETO_PDY,
    GM_ADVANCED,
    GM_COMPATIBLE,
    HALFTONE,
    MM_ANISOTROPIC,
    MM_ISOTROPIC,
    MM_TEXT,
    PS_ALTERNATE,
    PS_DOT,
    PS_GEOMETRIC,
    PS_INSIDEFRAME,
    PS_NULL,
    PS_SOLID,
    PS_USERSTYLE,
    RGN_AND,
    SRCCOPY,
    TA_UPDATECP,
    WINDING,
)
from ..dib_header import INFO_SIZE, RUNS, Compression, DIBHeader, dib_header, row_bytes, with_fields
from ..ellipse import BoxFigures
from ..emf import bitmaps as emf_bitmaps
from ..emf import fixed as emf_fixed
from ..emf import variable as emf_variable
from ..emf.dib import DIB_PAL_COLORS, DIB_PAL_INDICES, has_two_bits, info_header
from ..emf.file import Metafile as EnhancedMetafile
from ..emf.player import HANDLERS, EmbeddedPlayback, Playback, culling_box, embedded_metafile, record_type
from ..emf.text import SmallTextOut
from ..gdi import Call, UnsupportedOperation
from ..geometry import Curves, DevicePath
from ..limits import DEFAULT_LIMITS
from ..mapping import REFERENCE_DEVICE, Mapping, ReferenceDevice, round_half_away, rounded
from ..numeric import float32
from ..objects import BitmapData, GlyphIndices, PlayedSource, UnicodeText
from ..paint import uses_source
from ..palette import PaletteIndex
from ..raster import RasterContext
from ..raster_state import RecordedPath, pen_style
from ..surface import Surface
from ..text_layout import TextLayout
from ..text_preparation import TurnedRectangle
from ..transfer import TRANSFER_CALLS, TransferMask
from ..world import multiply
from . import bitmaps, fixed, variable
from .adapters import font_record, region_record
from .bindings import RECORDS
from .embedded import comments
from .file import Metafile, PlaceableHeader
from .objects import Font, Palette
from .recorder import _device_pattern, _region

BLACK_AND_WHITE = (0, 0, 0), (255, 255, 255)
LARGEST_CLIP = -30000, -30000, 30000, 30000  # What a change of the clip starts from where there is none.
LARGEST_UNIT = 32000
FINEST = 32  # Units of a pixel. Drawing itself places points to 1/16 of one.
NO_CLIP = ClipRegion()
DEVICE_DEFAULT_FONT = 14
SLANTED = "No font of a WMF is mirrored or slanted by a transform"
KEPT_STATE = frozenset(
    (
        "set_background_mode",
        "set_polygon_fill_mode",
        "set_rop2",
        "set_stretch_mode",
        "set_text_alignment",
        "set_text_color",
        "set_background_color",
        "set_mapper_flags",
        "set_text_character_extra",
    )
)
STOCK_PEN_COLORS = {6: 0xFFFFFF, 7: 0, 8: 0xFFFFFF}
STOCK_BRUSH_COLORS = {0: 0xFFFFFF, 1: 0xC0C0C0, 2: 0x808080, 3: 0x404040, 4: 0, 5: 0}
STOCK_FONTS = {
    10: (12, 8, 400, 255, 1, 49, b"Terminal"),
    11: (12, 9, 400, 0, 0, 1, b"Courier"),
    12: (12, 9, 400, 0, 0, 2, b"MS Sans Serif"),
    13: (16, 7, 700, 0, 1, 34, b"System"),
    14: (16, 7, 700, 0, 1, 34, b"System"),
    16: (15, 8, 400, 0, 1, 49, b"Fixedsys"),
}
BLACK_PEN, NULL_PEN = 7, 8
PEN_STYLES = {PS_USERSTYLE: PS_SOLID, PS_ALTERNATE: PS_DOT}  # For those that a WMF doesn't have.


def from_emf(
    metafile: EnhancedMetafile,
    *,
    mode: int = MM_ANISOTROPIC,
    device: ReferenceDevice = REFERENCE_DEVICE,
    embed: bool = True,
    fonts=None,
    as_windows: bool = False,
    omissions: list | None = None,
) -> Metafile:
    """Convert an EMF to a WMF, as GetWinMetaFileBits does.

    The WMF is in the units of the mapping ``mode`` on the reference ``device``. MM_ISOTROPIC and MM_ANISOTROPIC
    have none of their own: there, a unit is a fraction of a pixel, and a placeable header tells the size of the
    picture. With ``embed`` its first comments hold the EMF itself, which Windows and this library then read instead
    of the converted records. Give the ``fonts`` that the picture is to be drawn with, as some text is recorded with
    the places of its letters.

    What a WMF cannot hold raises ``UnsupportedOperation``, or, if there is a list of ``omissions``, goes into that and
    is left out. With ``as_windows`` the file is the one that Windows writes, without a word about what it loses.
    """
    if mode not in range(MM_TEXT, MM_ANISOTROPIC + 1):
        raise ValueError(f"Unknown mapping mode: {mode}")
    fineness = 1 if as_windows or mode < MM_ISOTROPIC else _fineness(metafile.header, device)
    while True:
        target = _Target(mode, device, metafile.header, as_windows=as_windows, fonts=fonts, fineness=fineness)
        target.extend_limits(metafile.byte_count)
        found = _Converter(metafile, target, strict=omissions is None and not as_windows).run()
        if fineness == 1 or not target.too_far:
            break
        fineness //= 2  # Something lies farther out than the picture does.
    if target.lost and omissions is None and not as_windows:
        index, _, reason = target.lost
        raise UnsupportedOperation(f"Record {index}: {reason}")
    if omissions is not None:
        omissions.extend(found)
    frame = target.frame(metafile.header)
    records = [*frame, *target.records]
    found = comments(metafile.to_bytes(), records) if embed else Metafile.build(records)
    if as_windows or target.page is not None:
        return found
    return replace(found, placeable=_placeable(*frame[1:], fineness, device))


def _placeable(origin, extent, fineness, device):
    """The header that says how large the picture is, as the units of its window don't."""
    left, top = origin.x, origin.y
    if max(left + extent.x, top + extent.y) > 0x7FFF:
        left = top = 0
    inch = round(Fraction(fineness * device.pixels[0] * 254, device.millimetres[0] * 10))
    return PlaceableHeader(left, top, left + extent.x, top + extent.y, min(inch, 0xFFFF))


def _fineness(header, device):
    """How many units a pixel has, so that a drawing twice as large as the picture still has 16-bit numbers."""
    reach = max(map(abs, _frame_edges(header, device)))
    fineness = FINEST
    while fineness > 1 and 2 * reach * fineness > 0x7FFF:
        fineness //= 2
    return fineness


def _frame_edges(header, device):
    """The edges of an EMF's frame in pixels of a device."""
    return tuple(
        Fraction(edge * pixels, millimetres * 100)
        for edge, pixels, millimetres in zip(header.frame, device.pixels * 2, device.millimetres * 2, strict=True)
    )


def _meant_edge(edge, step):
    """The whole pixel that an edge stands for, unless it is farther away than one of the steps edges are told in."""
    return round(edge) if abs(edge - round(edge)) <= step else edge


DITHER_SIZE = 65, 65  # Of the table that Windows dithers colours by as it adjusts them.
SRCAND = 0x008800C6
SRCINVERT = 0x00660046
MASK = 0x00FF0000  # MaskBlt's operation that draws the mask: white where it is set, black elsewhere.


# The one selected for a pen that no pen of a WMF can stand for. Its outlines are filled then.
FLAT_CAP = 2  # PS_ENDCAP_FLAT, as a pen of the state numbers it.
MITER_JOIN = 2  # PS_JOIN_MITER, likewise.
DASHED = range(PS_SOLID + 1, PS_NULL)  # The pen styles that have dashes.
DRIFT = 1  # How many pixels too far a line may end before its letters are placed one by one.
NO_PEN = fixed.CreatePenIndirect(PS_NULL, 0, 0, 0)
PEN_RECORDS = (
    fixed.LineTo,
    variable.Polyline,
    variable.Polygon,
    variable.PolyPolygon,
    fixed.Rectangle,
    fixed.RoundRect,
    fixed.Ellipse,
    fixed.Arc,
    fixed.Chord,
    fixed.Pie,
)
FILL_RECORDS = tuple(set(PEN_RECORDS) - {fixed.LineTo, variable.Polyline, fixed.Arc}) + (
    fixed.PaintRegion,
    fixed.FillRegion,
)


def _halves(rop):
    """Two operations that together do another: what it does where the source is white, and where it is black."""
    return (rop & 0xCC | 0x22) << 16, (rop & 0x33 | 0x88) << 16


def _with_colors(layout, colors):
    """A bitmap of these bits with a table of its own."""
    signed = -layout.height if layout.top_down else layout.height
    size = row_bytes(layout.width, layout.depth) * layout.height
    table = b"".join(bytes((blue, green, red, 0)) for red, green, blue in colors)
    header = dib_header(layout.width, signed, layout.depth, colors=len(colors))
    return BitmapData("dib", header + table + bytes(layout.data[layout.offset : layout.offset + size]))


def _around(corners):
    """The box in pixels around points of 1/16 of one."""
    places = [tuple(value + 8 >> 4 for value in corner) for corner in corners]
    return [edge(axis) for edge in (min, max) for axis in zip(*places, strict=True)]


def _device_scales(pixels, millimetres, device):
    """How many pixels of a device are as long as one of another."""
    sizes = zip(millimetres, pixels, device.pixels, device.millimetres, strict=True)
    return [Fraction(size * theirs, count * length) for size, count, theirs, length in sizes]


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
        return _EmbeddedConverter(metafile, backend, **options)

    def play_record(self, index, record):
        self.playing = index, record_type(record)
        self.backend.record = record
        self.backend.device_bits = isinstance(record, emf_bitmaps.SetDIBitsToDevice)
        if self.backend.as_windows and isinstance(record, (emf_fixed.SetLayout, SmallTextOut)):
            return True
        handler = OWN_HANDLERS.get(type(record))
        if handler is not None:
            return handler(self, index, record.kind, record) is not False
        return super().play_record(index, record)

    def create_object(self, index, kind, record):
        if not self.backend.as_windows:
            super().create_object(index, kind, record)
        # Windows finds no place for an object where there is one already, and writes nothing for it.
        elif record.object_index < len(self.slots) and self.slots[record.object_index] is None:
            backend = self.backend
            backend.made = None
            super().create_object(index, kind, record)
            handle = self.slots[record.object_index]
            if handle is not None and not backend.is_null_object(handle):
                return
            # Windows writes an object that it can't make itself too, and uses it.
            if backend.made is None and isinstance(record, emf_bitmaps.ExtCreatePen):
                width = backend._pen_width(record.width) if record.style & 0xF0000 else 0
                style = record.style & 0xF
                backend._slot(None, fixed.CreatePenIndirect(PEN_STYLES.get(style, style), width, 0, 0))
            if backend.made is not None:
                self.failed[record.object_index] = backend.made

    def use_object(self, index, kind, record):
        super().use_object(index, kind, record)
        if record.object_index in self.failed:
            self.backend._write(fixed.SelectObject(self.failed[record.object_index]))
        elif self.backend.as_windows and record.object_index < len(self.slots):
            handle = self.slots[record.object_index]
            if getattr(handle, "kind", None) == "palette" and handle in self.backend._slots:
                self.backend._write(fixed.SelectObject(self.backend._slots[handle]))  # Though it is no such object.

    def free_object(self, index, kind, record):
        super().free_object(index, kind, record)
        slot = self.failed.pop(record.object_index, None)
        if slot is not None:
            self.backend._free_slot(slot)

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
                self.backend.write_stored(record, header._replace(height=count), record.start_scan)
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
            self.backend.write_stored(record, header)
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

    def comment(self, index, kind, record):
        if not self.backend.as_windows or embedded_metafile(record) is not None:
            super().comment(index, kind, record)


class _Converter(_Records, Playback):
    """The EMF's player, which writes objects when the file makes them.

    Windows also writes records that it leaves out of a picture for their bounds.
    """

    def __init__(self, metafile, target, *, strict):
        header = metafile.header
        left, top, right, bottom = header.frame
        upright = min(left, right), min(top, bottom), max(left, right), max(top, bottom)
        super().__init__(replace(metafile, header=replace(header, frame=upright)), target, strict=strict)
        scales = [float32(scale) for scale in _device_scales(header.device, header.millimetres, target.screen)]
        # The frame keeps its place on the device, in the size it has in millimetres.
        self.transform.fit = self.transform.device = (scales[0], 0.0, 0.0, scales[1], 0.0, 0.0)
        target.lose = self.omit

    def begin(self):
        self.playing = -1, 1
        self.set_transform(-1, 1)
        target = self.backend
        if not target.as_windows and (box := target.show_page(self.metafile.header)) is not None:
            self.cull = culling_box(box, self.metafile.header)
        return True


class _EmbeddedConverter(_Records, EmbeddedPlayback):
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
    **{record: _Converter.use_object for record, handler in HANDLERS.items() if handler is Playback.use_object},
    emf_fixed.DeleteObject: _Converter.free_object,
    **{record: _Converter.create_object for record, handler in HANDLERS.items() if handler is Playback.create_object},
    emf_fixed.ExtFloodFill: _Converter.flood_fill,
    emf_fixed.ResizePalette: _Converter.change_palette,
    emf_variable.SetPaletteEntries: _Converter.change_palette,
    emf_bitmaps.SetDIBitsToDevice: _Converter.device_lines,
    emf_bitmaps.StretchDIBits: _Converter.stored_bitmap,
    emf_bitmaps.StretchBlt: _Converter.stored_bitmap,
    emf_bitmaps.BitBlt: _Converter.stored_bitmap,
    emf_bitmaps.MaskBlt: _Converter.stored_bitmap,
    emf_bitmaps.PlgBlt: _Converter.stored_bitmap,
    **{record: _Converter.comment for record, handler in HANDLERS.items() if handler is Playback.comment},
}


class _Target(RasterContext):
    """The DC that the EMF plays into. It follows the DC's state, and drawing writes records."""

    def __init__(self, mode, device, header, *, as_windows, fonts, fineness):
        self._start(
            Surface(1, 1, (255, 255, 255)),
            DEFAULT_LIMITS,
            GeometryBudget.within(DEFAULT_LIMITS, *device.pixels),
            fonts,
            False,
        )
        self.device = device
        self.source_device = header.device, header.millimetres  # The device that the EMF was made for.
        self.as_windows = as_windows
        self._ended = False  # What a comment held has just been played.
        self.unwritten = ()  # Kinds of records that Windows leaves out here.
        self.device_bits = False  # The bitmap comes from SetDIBitsToDevice.
        self.lose = None  # Set by the player.
        self.lost = None  # The first thing that it was told.
        self.mode = mode
        self.page = None
        self.fineness = fineness  # How many units a pixel has where the page doesn't say it.
        self.too_far = False  # Some number was too large for a WMF.
        self._page_box = None  # The pixels of the picture.
        self.screen = device  # Where the drawing takes place.
        self.ahead = None  # How many units a pixel of that is for points and boxes.
        if MM_TEXT < mode < MM_ISOTROPIC:
            window, viewport = replace(device, dpi=None).extents(mode)  # Windows takes the size, not the resolution.
            self.page = Mapping(mode=mode, window_extent=window, viewport_extent=viewport, device=device)
        elif as_windows and self.source_device != (device.pixels, device.millimetres):
            # Windows draws on the device that the EMF was made for. It only takes points and boxes straight to the
            # other device.
            self.screen = replace(device, pixels=header.device, millimetres=header.millimetres, dpi=None)
            self.ahead = _device_scales(*self.source_device, device)
        self._state.mapping = Mapping.pixels(
            device=self.screen, graphics_mode=GM_ADVANCED, surface_width=self.screen.pixels[0]
        )
        self.records = []
        self._slots = {}  # Those of the objects by their handles, and of stock objects by their indexes.
        self._stock = {}
        self._palette, self._unsized, self.changes_palette = None, [], False
        self._free = []
        self._capacity = 0
        self._pen = None  # The handle of the pen that is selected.
        self._font = None
        self._makers = {}  # What gives the record for the pen of a handle under the transform of the moment.
        self._pens = {}  # The arguments that they were made of.
        self._form = None  # The font that a text of the WMF is written with.
        self._fonts = {}  # The fonts of handles in logical units.
        self._first = {}  # The records that they were made with.
        self._shown = {}  # The records of the pen and the font that the WMF has selected.
        self._drawing = None  # The name of the call.
        self._flat = False  # The figure is a line.
        self._outlined = False  # The WMF can't have the pen that the last record needs, so it takes its outlines.
        self._position = None  # The current position that the records so far give the WMF.

    @property
    def _bounds(self):
        return self._page_box or LARGEST_CLIP

    def invoke(self, call):
        self._outlined = self._flat = False
        self._drawing = call.name
        before = None if self.as_windows or self._pen not in self._makers else self._state.snapshot()
        first = len(self.records)
        result = super().invoke(call)
        patterned = any(self._state.brush_origin) and self._state.brush.style not in (BS_SOLID, BS_NULL)
        filled = patterned and any(isinstance(record, FILL_RECORDS) for record in self.records[first:])
        if filled and not self.as_windows:
            self.lose("A WMF has no origin for the pattern of a brush")
        if self._outlined:
            self._outlined = False
            self._outline(call, before)
        return result

    def _outline(self, call, state):
        """Fill the outlines of what a pen draws that no pen of a WMF does."""
        if call.name in ("stroke_path", "stroke_and_fill_path"):
            calls = ()
            if call.name == "stroke_and_fill_path" and state.path:
                state.path = RecordedPath((commands, True) for commands, _ in state.path)
        else:
            calls = Call("begin_path", ()), call, Call("end_path", ())
        if self._flat:
            state.pen = replace(state.pen, geometric=True, cap=FLAT_CAP)
        elif call.name == "rectangle" and not state.pen.geometric:
            state.pen = replace(state.pen, geometric=True, join=MITER_JOIN)  # Only a path rounds its corners.
        context = RasterContext.measuring(state, fonts=self.fonts)
        for each in (*calls, Call("widen_path", ())):
            context.invoke(each)
        figures = [self._figure(figure, close=True) for figure in state.path_figures(close=True)]
        figures = [figure for figure in figures if len(figure) > 2]
        if not figures:
            return
        self._write(fixed.SaveDC())
        self._write(fixed.SetPolyFillMode(WINDING))
        self._show(self._pen, self._pen_brush(self._pen))
        if self._flat:
            self._write(fixed.SelectObject(self._stock_slot(NULL_PEN)))
        pen, self._pen = self._pen, None
        self._polygons(figures)
        self._pen = pen
        self._write(fixed.RestoreDC(-1))

    # Units

    def _unit(self, x, y):
        """A pixel of the device in the units of the WMF."""
        if self.ahead is not None:  # In 28.4 numbers first.
            return tuple(
                floor(value * scale * 16 + Fraction(1, 2)) + 8 >> 4
                for value, scale in zip((x, y), self.ahead, strict=True)
            )
        if self.page is None:
            return x * self.fineness, y * self.fineness
        return self.page.device_logical_point(x, y)

    def _direct(self, x, y):
        """A pixel that Windows takes straight to the device of the WMF."""
        if self.ahead is None:
            return self._unit(x, y)
        return tuple(floor(value * scale + Fraction(1, 2)) for value, scale in zip((x, y), self.ahead, strict=True))

    def _fixed_unit(self, point):
        """A 28.4 point in the finer units of a page. They are rounded down, so that they stay on their pixel."""
        return tuple(value * self.fineness >> 4 for value in point)

    def _unit_box(self, left, top, right, bottom):
        (left, top), (right, bottom) = self._unit(left, top), self._unit(right, bottom)
        return min(left, right), min(top, bottom), max(left, right), max(top, bottom)

    def _pixel(self, x, y, mapping=None):
        """The nearest pixel. Drawing finds the nearest sixteenth of one first."""
        return tuple(floor(value + 0.5) if isfinite(value) else 1 << 31 for value in self._point(x, y, mapping))

    def _point(self, x, y, mapping=None):
        m11, m12, m21, m22, dx, dy = (mapping or self.mapping).device_world
        return x * m11 + y * m21 + dx, x * m12 + y * m22 + dy

    def _far_pixel(self, x, y):
        """The nearest pixel of the device of the WMF, where that is another one."""
        return self._pixel(x, y, mapping=self._far)

    @property
    def _far(self):
        """The transform to the device of the WMF, where that is another one."""
        if self.ahead is None:
            return self.mapping
        across, down = map(float32, self.ahead)
        world = multiply(self.mapping.world, (across, 0.0, 0.0, down, 0.0, 0.0), checked=False)
        return replace(self.mapping, world=world)

    def _place(self, x, y):
        if self.fineness > 1:
            return self._fixed_unit(self.mapping.fixed_point(x, y))
        if self.ahead is not None:
            return self._far_pixel(x, y)
        if self.page is None or self._unscaled:
            return self._unit(*self._pixel(x, y))
        return self.page.fixed_logical_point(*self.mapping.fixed_point(x, y))

    def _corner(self, x, y):
        """A corner of a bitmap, which drawing takes to the nearest pixel at once."""
        if self.fineness == 1:
            return self._place(x, y)
        return tuple(floor(value * self.fineness) if isfinite(value) else 1 << 31 for value in self._point(x, y))

    def _size(self, x, y, width, height):
        """The place and the size of a box, which a mirroring transform makes negative."""
        left, top = self._corner(x, y)
        right, bottom = self._corner(x + width, y + height)
        return {"x": left, "y": top, "width": right - left, "height": bottom - top}

    def _whole(self, point):
        """A 28.4 point in the units of the WMF. A transform takes it back to a logical point first."""
        if self.fineness > 1:
            return self._fixed_unit(point)
        if self._unscaled:
            return self._direct(*(value + 8 >> 4 for value in point))
        return self._place(*self.mapping.fixed_logical_point(*point))

    def _end(self, point):
        """The place of a current position, as GetCurrentPositionEx gives it."""
        return self._place(*self.mapping.text_end(point))

    @property
    def _unscaled(self):
        return self.mapping.device_world[:4] == (1, 0, 0, 1)

    def _figure(self, path, *, close=False):
        points = [self._whole(point) for point in path.flattened().vertices]
        if (close or path.closed) and (points[0] != points[-1] or path.commands and len(path.commands[-1]) == 4):
            points.append(points[0])  # GDI closes a figure whose last curve ends at its start once more.
        return tuple(points)

    def show_page(self, header):
        """The clip box that a picture of the frame has as it starts. It is None for an empty one."""
        left, top, right, bottom = _frame_edges(header, self.device)
        width, height = (int(abs(size) + Fraction(1, 2)) for size in (right - left, bottom - top))
        left, top = (int(edge + Fraction(1, 2)) for edge in (min(left, right), min(top, bottom)))
        self._page_box = left, top, left + width, top + height
        return self.get_clip_box()

    def frame(self, header):
        """The records that all others stand on."""
        left, top, right, bottom = _frame_edges(header, self.device)
        scale = self.fineness
        if scale > 1:
            steps = [Fraction(*pair) / 100 for pair in zip(self.device.pixels, self.device.millimetres, strict=True)]
            edges = zip((left, top, right, bottom), steps * 2, strict=True)
            left, top, right, bottom = (_meant_edge(edge, step) for edge, step in edges)
        width, height = (int(size * scale + Fraction(1, 2)) for size in (right - left, bottom - top))
        if self.page is None:
            x, y = (int(edge * scale + Fraction(1, 2)) for edge in (left, top))
        else:
            x, y = self.page.fixed_logical_point(*(floor(edge * 16) for edge in (left, top)))
        if max(abs(x), abs(y), width, height) > 0x7FFF:
            raise UnsupportedOperation(f"A WMF has no window as large as the frame of this EMF: {width} x {height}")
        return (
            fixed.SetMapMode(self.mode),
            fixed.SetWindowOrg(y=y, x=x),
            fixed.SetWindowExt(y=height, x=width),
        )

    # Writing

    def _write(self, record):
        """Add a record. Windows leaves out what is too far away for one."""
        try:
            if isinstance(record, self.unwritten):
                return False
            record.to_bytes()
            if isinstance(record, PEN_RECORDS) and not self.as_windows:
                self._fit_pen(self._pen)
        except FieldError:
            self.too_far = True
            if not self.as_windows:
                self.lose(f"A WMF has only 16 bits for a number, and one of this {type(record).__name__} needs more")
            return False
        self.records.append(record)
        return True

    def _prepare_effect(self, call):
        if call.name in TRANSFER_CALLS:
            return None
        return super()._prepare_effect(call)

    def _apply_state_call(self, call, prepared, result):
        super()._apply_state_call(call, prepared, result)
        if call.name in KEPT_STATE and (self.as_windows or call.name != "set_text_character_extra"):
            record = RECORDS[call.name]
            value, *_ = call.kwargs.values()
            size = 0xFFFFFFFF if call.name in ("set_text_color", "set_background_color", "set_mapper_flags") else 0xFFFF
            self._write(record(value & size))

    # Objects

    def _slot(self, key, record):
        """Write what makes an object, in the lowest free slot."""
        if self._free:
            slot = heapq.heappop(self._free)
        else:
            slot = self._capacity
            self._capacity += 1
        self._slots[key] = self.made = slot
        if record is not None:
            self._write(record)
        return slot

    def _made(self, result, prepared, record):
        self._objects[result] = prepared
        self._slot(result, record)

    def _fit_pen(self, handle):
        """Select a pen of the size that it has now.

        Windows writes it once, in the size that it has where it is made. A WMF has no transforms, so it takes another
        object after each that changes the size.
        """
        maker = self._makers.get(handle)
        if maker is None:
            return
        record = maker()
        self._outlined = record is NO_PEN
        if record == self._shown.get("pen"):
            return
        self._show(handle, record)
        self._shown = self._shown | {"pen": record}

    def _show(self, handle, record):
        slot = self._slots.get((handle, record))
        self._write(fixed.SelectObject(self._slot((handle, record), record) if slot is None else slot))

    def _pen_width(self, width):
        return round_half_away(abs(width) * self._scales()[0])

    def _widest(self, width):
        """How many pixels wide a pen is at most."""
        return round_half_away(
            abs(width) * max(scale / unit for scale, unit in zip(self._scales(), self._units, strict=True))
        )

    def _scales(self):
        """How much longer the transform makes something across and something upright."""
        m11, m12, m21, m22 = self._far.device_world[:4]
        scales = hypot(m11, m12), hypot(m21, m22)
        units = self._units if self.ahead is None else (1, 1)
        return tuple(
            Fraction(scale if isfinite(scale) else 0) * unit for scale, unit in zip(scales, units, strict=True)
        )

    @property
    def _units(self):
        """How many units of the WMF a pixel is across and upright."""
        if self.ahead is not None:
            return tuple(self.ahead)
        if self.page is None:
            return Fraction(self.fineness), Fraction(self.fineness)
        extents = zip(self.page.window_extent, self.page.viewport_extent, strict=True)
        return tuple(abs(Fraction(window, viewport)) for window, viewport in extents)

    def _apply_create_pen(self, call, prepared, result):
        a = call.kwargs
        style = PEN_STYLES.get(a["style"], pen_style(a["style"]))

        def maker():
            width = self._pen_width(a["width"])
            if (
                not self.as_windows
                and self._widest(a["width"]) > 1
                and style not in (PS_NULL, PS_INSIDEFRAME)
                and self._warped
            ):
                return NO_PEN
            return fixed.CreatePenIndirect(style, width, 0, a["color"])

        self._make(result, prepared, maker, call.kwargs)

    def _make(self, result, prepared, maker, arguments):
        if not self.as_windows:
            self._makers[result] = maker
            self._pens[result] = arguments
            self._first[result] = maker()
        self._made(result, prepared, maker())

    @property
    def _warped(self):
        """Whether the transform makes a circle an ellipse, which no pen of a WMF is."""
        m11, m12, m21, m22 = map(float, self.mapping.device_world[:4])
        across, down = hypot(m11, m12), hypot(m21, m22)
        return not (0.98 < across / (down or 1) < 1.02 and abs(m11 * m21 + m12 * m22) < 0.02 * across * down)

    def _pen_brush(self, handle):
        """The brush that draws as a pen does."""
        a = self._pens[handle]
        style = a.get("brush_style", BS_SOLID)
        if a.get("bitmap") is not None:
            return self._dib_brush(BS_PATTERN if style == BS_PATTERN else BS_DIBPATTERN, a["bitmap"], a["color"])
        return fixed.CreateBrushIndirect(style, a["color"], a.get("hatch", 0) & 0xFFFF)

    def _apply_ext_create_pen(self, call, prepared, result):
        a = call.kwargs
        geometric = a["style"] & PS_GEOMETRIC
        style = PEN_STYLES.get(a["style"] & 0xF, a["style"] & 0xF)
        color = a["color"]
        if a["brush_style"] == BS_NULL:
            style, color = PS_NULL, 0
        elif a["brush_style"] not in (BS_SOLID, BS_HATCHED):
            color = 0
        if style != a["style"] & 0xF and not geometric and not self.as_windows:
            self.lose("No pen of a WMF has these dashes")
        solid = style in (PS_SOLID, PS_INSIDEFRAME) and a["brush_style"] == BS_SOLID
        round_ends = not a["style"] & 0xFF00

        def maker():
            width = self._pen_width(a["width"]) if geometric else 0
            if (
                not self.as_windows
                and geometric
                and style != PS_NULL
                and not (
                    solid
                    and (
                        self._widest(a["width"]) < 2 or (round_ends or self._drawing == "ellipse") and not self._warped
                    )
                )
            ):
                return NO_PEN
            return fixed.CreatePenIndirect(style, width, 0, color)

        self._make(result, prepared, maker, call.kwargs)

    def _apply_create_brush(self, call, prepared, result):
        a = call.kwargs
        style, hatch = a["style"], a["hatch"]
        # Those from 8 on take the colour of the text or of the background when they are used.
        if style == BS_HATCHED and (hatch in (6, 7) or self.as_windows and hatch > 7):
            style = BS_SOLID
        self._made(result, prepared, fixed.CreateBrushIndirect(style, a["color"], hatch & 0xFFFF))

    def _apply_create_dib_pattern_brush(self, call, prepared, result):
        a = call.kwargs
        if prepared is None:
            self._objects[result] = None
            return
        header = DIBHeader.read(self.record.bitmap_info) if self.as_windows else None
        if self.as_windows and header.size < 40:
            self._objects[result] = prepared
            return
        if self.as_windows and self.record.usage == DIB_PAL_COLORS and header.compression == Compression.BITFIELDS:
            self._made(result, prepared, None)  # It has a place, but nothing makes it.
            return
        if not (prepared.realizable or self.as_windows):
            self._made(result, prepared, fixed.CreateBrushIndirect(BS_NULL, 0, 0))  # It paints nothing.
            return
        self._made(result, prepared, self._dib_brush(a["style"], a["bitmap"], a["color_usage"]))

    def _dib_brush(self, style, bitmap, usage):
        layout = read_pattern_dib(bitmap, color_usage=usage)
        if layout.depth in (16, 32):
            bitmap, usage = encode_dib24(layout.decode()), 0
        return variable.DibCreatePatternBrush(style, usage, bitmap)

    def _apply_create_pattern_brush(self, call, prepared, result):
        if self.as_windows:
            # It keeps the bits as they are, whatever their depth is, and gives them two colours.
            info, bits = self.record.bitmap_info, self.record.bits
            size = DIBHeader.read(info).image_size or len(bits)
            sizes = pack("<I", 40) + info[4:20] + pack("<I", size) + info[24:40]
            data = b"".join((sizes, bytes(4), b"\xff\xff\xff\0", bits))
            self._made(result, prepared, variable.DibCreatePatternBrush(3, 0, BitmapData("dib", data)))
            return
        layout = read_bitmap16(call.kwargs["bitmap"], native_pattern=True, max_pixels=self.max_bitmap_pixels)
        self._made(result, prepared, _device_pattern(layout.device_bitmap()))

    def _apply_create_font(self, call, prepared, result):
        font = font_record(call.kwargs["font"])
        record = variable.CreateFontIndirect(self._sized(font))
        if not self.as_windows:
            self._fonts[result] = font
            self._first[result] = record
        self._made(result, prepared, record)

    def _sized(self, font):
        across, down = self._scales()
        height, width = round_half_away(font.height * down), round_half_away(font.width * across)
        if font.height and not height and not self.as_windows:
            height = 1 if font.height > 0 else -1  # Zero is the default height.
        return replace(font, height=height, width=width)

    def _fit_font(self):
        """Select a font that has the size and the turn of the selected one under the transform of the moment.

        It gives what a logical unit along the line of the text is in pixels, or None for text as it is upright.
        """
        font = self._fonts.get(self._font) or self._stock_font(self._stock.get(self._font))
        first = self._first.get(self._font) or variable.CreateFontIndirect(self._stock_font())
        form, along = self._font_form(font)
        self._form = form
        record = variable.CreateFontIndirect(form)
        if record != self._shown.get("font", first):
            self._show(self._font, record)
            self._shown = self._shown | {"font": record}
        return along

    def _font_form(self, font):
        try:
            request, face, em = self._text_preparation().device_em()
        except UnsupportedOperation:
            em = None
        simple = font if self._font in self._stock or self._font is None else self._sized(font)
        if em is None:  # Only the height of a raster or vector font is sure.
            turn, whole = self._text_turn()
            if not whole:
                self.lose(SLANTED)
            turned = {"escapement": simple.escapement + turn, "orientation": simple.orientation + turn}
            return replace(simple, **turned), self._along(font.escapement)
        across, up, along = em
        wide, high = hypot(*across), hypot(*up)
        upright = self._along(0)[1] == 0 and self._along(0)[0] > 0
        if across[0] * up[1] > across[1] * up[0] or abs(across[0] * up[0] + across[1] * up[1]) > 0.02 * wide * high:
            self.lose(SLANTED)
            if not self.mapping.rotated:  # They stay upright, at the places that the EMF gives them.
                across, along = self._along(font.escapement), (abs(self.mapping.device_world[0]), 0.0)
                upright = True
        angle = _angle(across)
        if abs((angle - _angle(along) + 1800) % 3600 - 1800) > 5:
            self.lose("The letters of a WMF's font are turned as its line is")
        wide, high = (float(size * unit) for size, unit in zip((wide, high), self._units, strict=True))
        height, exact = simple.height, high
        if not self._unscaled or not height:
            cell = (face.ascent + face.descent) / face.units_per_em if request.height > 0 else 1
            size = max(1, round_half_away(high * cell))
            height = size if request.height > 0 else -size
            if not request.height and abs(size - 16 * self._units[1]) < 2 * self._units[1]:
                height = 0  # The default is as high.
            high = size / cell
        average = face.average_width / face.units_per_em
        width = simple.width
        if not width and average > 0 and abs(wide - exact) > 0.02 * exact:
            wanted = wide * average
            nearest = max(1, round_half_away(wanted))
            if abs(nearest - wanted) < abs(high * average - wanted) - 0.05:
                width = nearest
        elif width and average > 0:
            width = max(1, round_half_away(wide * average))
        turn = angle if angle or font.escapement else 0
        form = replace(simple, height=height, width=width, escapement=turn, orientation=turn)
        return form, None if not angle and upright else along

    def _along(self, escapement):
        """What a logical unit along a line of this angle is in pixels."""
        m11, m12, m21, m22 = map(float, self.mapping.device_world[:4])
        if not self.mapping.upward:
            m21, m22 = -m21, -m22
        angle = radians(escapement / 10)
        return m11 * cos(angle) + m21 * sin(angle), m12 * cos(angle) + m22 * sin(angle)

    def _text_turn(self):
        """The angle that the transform turns text by, in 1/10 degrees, and whether that is all it does but for sizes."""
        if self.mapping.graphics_mode != GM_ADVANCED:
            return 0, True
        across, along, slant, down = map(float, self.mapping.device_world[:4])
        if not self.mapping.upward:
            slant, down = -slant, -down
        upright = along * slant - across * down > 0
        if not isfinite(across * along) or not upright and not self.mapping.rotated:
            return 0, False
        return -round(degrees(atan2(along, across)) * 10), upright and not (self.mapping.rotated and self._warped)

    def _apply_create_palette(self, call, prepared, result):
        palette = call.kwargs["palette"]
        if self.as_windows:  # It is written when it is selected.
            self._objects[result] = prepared
            if prepared is not None:
                self._unsized.append(prepared)
            return
        entries = palette.entries if palette is not None else ()
        self._made(result, prepared, variable.CreatePalette(Palette(entries=entries)))

    def _apply_get_stock_object(self, call, prepared, result):
        self._objects[result] = prepared
        self._stock[result] = index = call.kwargs["index"]
        if index in STOCK_FONTS and not self.as_windows:
            self._first[result] = variable.CreateFontIndirect(self._stock_font(index))

    def _stock_slot(self, index):
        """The slot of a stock object, which the file has to make as any other."""
        if index in self._slots:
            return self._slots[index]
        if index in STOCK_PEN_COLORS:
            record = fixed.CreatePenIndirect(PS_NULL if index == NULL_PEN else 0, 0, 0, STOCK_PEN_COLORS[index])
        elif index in STOCK_BRUSH_COLORS:
            record = fixed.CreateBrushIndirect(BS_NULL if index == 5 else 0, STOCK_BRUSH_COLORS[index], 0)
        elif index in STOCK_FONTS:
            record = variable.CreateFontIndirect(self._stock_font(index))
        elif index == 18 and not self.as_windows:
            record = fixed.CreateBrushIndirect(BS_SOLID, 0xFFFFFF, 0)
        elif index == 19 and not self.as_windows:
            record = fixed.CreatePenIndirect(PS_SOLID, 0, 0, 0)
        elif index == 15 and fixed.SelectPalette not in self.unwritten:
            record = variable.CreatePalette(Palette(entries=self._default_palette.entries))
        else:
            return None
        return self._slot(index, record)

    def _stock_font(self, index=None):
        # Of those that are not in the list, 17 is the default font of dialogs.
        if index not in STOCK_FONTS:
            index = DEVICE_DEFAULT_FONT
        height, width, weight, charset, precision, family, name = STOCK_FONTS[index]
        face = name.ljust(32, b"\0")
        mine, theirs = (self.screen.pixels, self.screen.millimetres), self.source_device
        across, down = (
            unit * pixels * their_size / (size * their_pixels or 1)
            for unit, pixels, size, their_pixels, their_size in zip(self._units, *mine, *theirs, strict=True)
        )
        width, height = round_half_away(width * across), round_half_away(height * down)
        return Font(height, width, 0, 0, weight, 0, 0, 0, charset, precision, 2, 2, family, face)

    def _slot_of(self, handle):
        return self._stock_slot(self._stock[handle]) if handle in self._stock else self._slots.get(handle)

    def _apply_select_object(self, call, prepared, result):
        super()._apply_select_object(call, prepared, result)
        handle = call.kwargs["handle"]
        slot = self._slot_of(handle)
        if slot is not None:
            self._write(fixed.SelectObject(slot))
        if handle.kind == "pen":
            self._pen = handle
            self._shown = self._shown | {"pen": self._first.get(handle)}
        elif handle.kind == "font":
            self._font = handle
            self._shown = self._shown | {"font": self._first.get(handle)}

    def _apply_select_palette(self, call, prepared, result):
        before, handle = self._state.palette, call.kwargs["handle"]
        super()._apply_select_palette(call, prepared, result)
        if self.as_windows:
            if not self._show_palette(handle) and not self.changes_palette:
                self._state.palette = before  # The last one written isn't selected again, even after a RestoreDC.
            return
        slot = self._slot_of(handle)
        if slot is not None:
            self._write(fixed.SelectPalette(slot))

    def _show_palette(self, handle):
        """Windows makes a palette each time that it takes the place of another, and deletes that one.

        It does nothing for the last one that it wrote.
        """
        key = None if self._stock.get(handle) == 15 else handle
        if self.changes_palette or key == self._palette or self._objects.get(handle) is None:
            return False
        before, self._palette = self._palette, key
        if key is None:
            slot = self._slot(15, variable.CreatePalette(Palette(entries=self._default_palette.entries)))
        elif key in self._slots:
            slot = self._slots[key]
        else:
            slot = self._slot(
                key, variable.CreatePalette(Palette(entries=self._written_entries(self._objects[handle])))
            )
        self._write(fixed.SelectPalette(slot))
        old = self._slots.pop(15 if before is None else before, None)
        if old is not None:
            self._free_slot(old)
        return True

    def _written_entries(self, palette):
        entries = tuple(palette.entries)
        if any(other is palette for other in self._unsized):
            entries += (255, 255, 255, 0), (0, 0, 0, 0)  # For some reason, but not if its size has changed.
        return entries

    @property
    def _palette_shown(self):
        return not self.as_windows or self._state.palette is self._objects.get(self._palette)

    def _apply_realize_palette(self, call, prepared, result):
        self._write(fixed.RealizePalette())

    def _apply_set_palette_entries(self, call, prepared, result):
        super()._apply_set_palette_entries(call, prepared, result)
        update = call.kwargs["palette"]
        if self._palette_shown:
            self._write(variable.SetPalEntries(Palette(update.start, update.entries)))

    def _apply_resize_palette(self, call, prepared, result):
        super()._apply_resize_palette(call, prepared, result)
        self._unsized = [palette for palette in self._unsized if palette is not self._state.palette]
        if self._palette_shown:
            self._write(fixed.ResizePalette(call.kwargs["count"]))

    def _apply_delete_object(self, call, prepared, result):
        self._delete(call.kwargs["handle"])
        super()._apply_delete_object(call, prepared, result)

    def _delete(self, handle):
        self._makers.pop(handle, None)
        self._first.pop(handle, None)
        self._pens.pop(handle, None)
        self._fonts.pop(handle, None)
        # Those of other sizes come after the one of the handle itself.
        for key in [key for key in self._slots if key == handle or isinstance(key, tuple) and key[0] == handle]:
            self._free_slot(self._slots.pop(key))

    def _free_slot(self, slot):
        self._write(fixed.DeleteObject(slot))
        heapq.heappush(self._free, slot)

    # Saved DCs

    def _capture_saved_state(self):
        return super()._capture_saved_state(), self._pen, self._font, self._shown, self._position

    def _restore_saved_state(self, state):
        state, self._pen, self._font, self._shown, self._position = state
        super()._restore_saved_state(state)

    @property
    def clip_bytes(self):
        return 0

    def start_nested(self):
        """A metafile within the EMF starts from a state of its own. Windows doesn't write all of it."""
        if self.as_windows:
            self._write(fixed.SetMapMode(self.mode))
            self._write(fixed.SaveDC())
            # It makes stock objects again, and leaves those it has.
            self._slots = {key: slot for key, slot in self._slots.items() if not isinstance(key, int)}
            self.unwritten = (
                fixed.SelectClipRegion,
                fixed.IntersectClipRect,
                variable.CreatePalette,
                fixed.SelectPalette,
                fixed.SetTextCharExtra,
                fixed.SetMapperFlags,
            )

    def end_nested(self, handles):
        self._ended = self.as_windows
        if self.as_windows:
            self._write(fixed.RestoreDC(-1))
        for handle in handles:
            self._delete(handle)

    def _apply_save_dc(self, call, prepared, result):
        self._write(fixed.SaveDC())

    def _apply_restore_dc(self, call, prepared, result):
        level = call.kwargs["saved_dc"]
        # From the last one, as the DC of whoever plays the WMF can have saved states already.
        level -= len(self._saved) + 1 if level > 0 else 0
        if self._ended:
            level = -1
        self._ended = False
        self._write(fixed.RestoreDC(level))

    # Lines and figures

    def _polyline(self, points):
        self._write(variable.Polyline(tuple(points)))

    def _recorded(self, call, prepared, result):
        """Whether an open path takes the figure."""
        if not self._state.recording_path:
            return False
        getattr(RasterContext, f"_apply_{call.name}")(self, call, prepared, result)
        return True

    def _move(self, x, y):
        if self._write(fixed.MoveTo(y=y, x=x)):
            self._position = x, y

    def _apply_move_to(self, call, prepared, result):
        super()._apply_move_to(call, prepared, result)
        if not self._state.recording_path and (place := self._place(**call.kwargs)) != self._position:
            self._move(*place)

    def _started(self):
        """Move the WMF's position to where the EMF's is, unless it is there."""
        logical = self._state.current.logical
        start = self._end(self._start_point()) if logical is None else self._place(*logical)
        if start != self._position:
            self._move(*start)
        return start

    def _apply_line_to(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        a = call.kwargs
        self._started()
        x, y = self._place(a["x"], a["y"])
        if self._write(fixed.LineTo(y=y, x=x)):
            self._position = x, y
        self._state.drawn_to(a["x"], a["y"])

    def _places(self, points):
        return tuple(self._place(*point) for point in points)

    def _apply_polyline(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._polyline(self._places(call.kwargs["points"]))

    def _apply_poly_polyline(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            for points in call.kwargs["polylines"]:
                self._polyline(self._places(points))

    def _apply_polygon(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._write(variable.Polygon(self._places(call.kwargs["points"])))

    def _apply_poly_polygon(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._polygons(self._places(points) for points in call.kwargs["polygons"])

    def _polygons(self, figures):
        figures = tuple(
            figure if figure[:1] == figure[-1:] and len(figure) > 1 else figure + figure[:1]
            for figure in figures
            if figure
        )
        if figures:
            self._write(variable.PolyPolygon(figures))

    def _apply_poly_bezier(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._polyline(self._figure(DevicePath(Curves(self._mapped_path(call.kwargs["points"])))))

    def _apply_polyline_to(self, call, prepared, result):
        points = call.kwargs["points"]
        if self._recorded(call, prepared, result) or not points:
            return
        self._started()
        places = self._places(points)
        self._write(fixed.LineTo(y=places[0][1], x=places[0][0]))
        self._polyline(places)
        self._move(*places[-1])
        self._state.drawn_to(*points[-1])

    def _apply_poly_bezier_to(self, call, prepared, result):
        points = call.kwargs["points"]
        if self._recorded(call, prepared, result) or not points:
            return
        curve = DevicePath(Curves((self._start_point(), *self._mapped_path(points))))
        places = self._figure(curve)
        self._polyline(places)
        self._state.drawn_to(*points[-1])

    def _apply_poly_draw(self, call, prepared, result):
        """``_stroke_paths`` gets the figures."""
        super()._apply_poly_draw(call, prepared, result)
        points = call.kwargs["points"]
        if self.as_windows and not self._state.recording_path and points:
            self._state.drawn_to(*points[-1])  # Also where GDI is back at the start of a closed figure.

    def _stroke_paths(self, paths, *, miter=False, extend=False):
        if self._state.recording_path:
            super()._stroke_paths(paths, miter=miter, extend=extend)
            return
        for path in paths:
            self._polyline(self._figure(path))

    def _apply_set_pixel(self, call, prepared, result):
        a = call.kwargs
        x, y = self._place(a["x"], a["y"])
        self._write(fixed.SetPixel(a["color"], y=y, x=x))

    def _apply_ext_flood_fill(self, call, prepared, result):
        a = call.kwargs
        x, y = self._place(a["x"], a["y"])
        self._write(fixed.ExtFloodFill(a["mode"], a["color"], y=y, x=x))

    # Boxes

    def _box(self, a):
        """The box of a figure, whose far edges a WMF's leave out."""
        if self.fineness > 1:
            corners = self.mapping.fixed_point(a["left"], a["top"]), self.mapping.fixed_point(a["right"], a["bottom"])
            (left, right), (top, bottom) = map(sorted, zip(*corners, strict=True))
            left, top = self._fixed_unit((left, top))
            right, bottom = self._far_edges(right + 8 >> 4, bottom + 8 >> 4)
            return {"left": left, "top": top, "right": right, "bottom": bottom}
        corners = self._far_pixel(a["left"], a["top"]), self._far_pixel(a["right"], a["bottom"])
        (left, right), (top, bottom) = map(sorted, zip(*corners, strict=True))
        if self.ahead is not None:
            return {"left": left, "top": top, "right": right + 1, "bottom": bottom + 1}
        left, top = self._unit(left, top)
        right, bottom = self._unit(right + 1, bottom + 1)
        return {"left": left, "top": top, "right": right, "bottom": bottom}

    def _far_edges(self, right, bottom):
        """The far edges of a figure that ends on these pixels, in units that round to the next."""
        return ((2 * edge + 1) * self.fineness // 2 for edge in (right, bottom))

    def _thin_box(self, name, a):
        """The box of a figure whose edges are not simply the nearest pixels, or None.

        They are rounded up with a pen of one pixel around a rectangle and without a pen. A pen that stays inside
        the box draws the pixels whose middle its line reaches.
        """
        pen = self._painter().realized_pen
        inside = self._state.pen.style == PS_INSIDEFRAME and not pen.cosmetic
        thin = pen.cosmetic and (name == "rectangle" or self._state.pen.style == PS_NULL)
        figure = BoxFigures(self._state).figure(name, a, pen) if (thin or inside) and not self.as_windows else None
        if figure is None:
            return None
        edges = figure.box.pixels
        if inside:
            if figure.covered or not figure.box.advanced:
                return None
            left, top, right, bottom = figure.box.advanced
            across, down = (max(axis) for axis in zip(*pen.vertices, strict=True))
            edges = -(across - left >> 4), -(down - top >> 4), (right + across >> 4) + 1, (bottom + down >> 4) + 1
        return dict(zip(("left", "top", "right", "bottom"), self._unit_box(*edges), strict=True))

    @property
    def _clockwise(self):
        m11, m12, m21, m22 = self.mapping.device_world[:4]
        return (self._state.arc_direction == 2) != (m11 * m22 - m12 * m21 < 0)

    def _lose_dashes(self):
        if not self.as_windows and not self._outlined and self._state.pen.style in DASHED:
            self.lose("A WMF's figures run counterclockwise, so the dashes around this one start elsewhere")

    def _radials(self, a):
        """The ends of an arc, which a WMF always draws counterclockwise."""
        ends = [self._place(a[f"{end}_x"], a[f"{end}_y"]) for end in ("start", "end")]
        if self._clockwise:
            self._lose_dashes()
            ends.reverse()
        (start_x, start_y), (end_x, end_y) = ends
        return {"start_x": start_x, "start_y": start_y, "end_x": end_x, "end_y": end_y}

    def _apply_rectangle(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        name, a = call.name, call.kwargs
        pen, wide = self._state.pen, not self._painter().realized_pen.cosmetic
        flat = name == "rectangle" and (a["left"] == a["right"]) != (a["top"] == a["bottom"])
        if flat and wide and pen.style != PS_NULL and not self.as_windows and (self.mapping.rotated or self._outlined):
            self._outlined = self._flat = True  # A line without the round ends that a pen of a WMF has.
            return
        if self.mapping.rotated:
            self._state.recording_path = True  # A figure of a path is not cut to a pen's width.
            figure = BoxFigures(self._state).figure(name, a, self._painter().realized_pen)
            self._state.recording_path = False
            if figure is None:
                return
            if name == "arc":
                self._polyline(self._figure(figure.path))
            else:
                self._polygons((self._figure(figure.path, close=True),))
            return
        fields = self._thin_box(name, a) or self._box(a)
        if self._clockwise and name in ("rectangle", "round_rect", "ellipse"):
            self._lose_dashes()
        if name == "round_rect":
            world = self.mapping.device_world
            scales = (Fraction(world[index]) * unit for index, unit in zip((0, 3), self._units, strict=True))
            for field, scale in zip(("ellipse_width", "ellipse_height"), scales, strict=True):
                fields[field] = round_half_away(abs(a[field] * Fraction(scale)))
        elif name in ("arc", "chord", "pie"):
            fields |= self._radials(a)
        self._write(RECORDS[name](**fields))

    _apply_ellipse = _apply_rectangle
    _apply_round_rect = _apply_rectangle
    _apply_arc = _apply_rectangle
    _apply_chord = _apply_rectangle
    _apply_pie = _apply_rectangle

    def _apply_arc_to(self, call, prepared, result):
        if self._recorded(call, prepared, result):
            return
        path = BoxFigures(self._state).arc_to_path(call.kwargs)
        if path is not None:
            self._arc_from_position(path, call.kwargs)

    def _arc_from_position(self, path, a, *, swept=False):
        """A line to an arc and the arc, which a WMF has no single record for."""
        if self.mapping.rotated:
            start = self._started()
            figure = self._figure(path)
            if self.as_windows and not swept:
                self._write(fixed.LineTo(y=figure[0][1], x=figure[0][0]))
                self._polyline(figure)
            else:
                self._polyline((start, *figure))
        else:
            self._started()
            if swept and self.as_windows:  # It draws the arc between whole logical points, as ArcTo does.
                path = BoxFigures(self._state).arc_to_path(a) or path
            x, y = self._end(path.commands[0][0])
            self._write(fixed.LineTo(y=y, x=x))
            self._write(fixed.Arc(**self._box(a), **self._radials(a)))
        self._state.ended_at(path.commands[-1][-1])

    def _apply_angle_arc(self, call, prepared, result):
        if not self._recorded(call, prepared, result):
            self._angle = call.kwargs
            super()._apply_angle_arc(call, prepared, result)

    def stroke_from_position(self, path):
        if self._state.recording_path:
            super().stroke_from_position(path)
            return
        a = self._angle
        x, y, radius = a["x"], a["y"], a["radius"]
        ends = {}
        for name, angle in (("start", a["start"]), ("end", a["start"] + a["sweep"])):
            angle = radians(angle) if isfinite(angle) else 0.0
            across, up = cos(angle), sin(angle)
            if self.as_windows:  # One more than the nearest where that is negative, for some reason.
                across, up = (floor(radius * float32(ratio) + 0.5) for ratio in (across, up))
                across, up = across + (across < 0), up + (up < 0)
            else:
                across, up = ceil(radius * across), ceil(radius * up)
            ends[f"{name}_x"], ends[f"{name}_y"] = x + across, y - up
        box = {"left": x - radius, "top": y - radius, "right": x + radius, "bottom": y + radius}
        direction, self._state.arc_direction = self._state.arc_direction, 1 if a["sweep"] >= 0 else 2
        self._arc_from_position(path, box | ends, swept=True)
        self._state.arc_direction = direction

    # Paths

    def _apply_stroke_path(self, call, prepared, result):
        if self._completed_path():
            figures, self._state.path = self._state.path_figures(close=False), None
            self._stroke_paths(figures)

    def _apply_stroke_and_fill_path(self, call, prepared, result):
        if self._completed_path():
            figures, self._state.path = self._state.path_figures(close=True), None
            self._polygons(self._figure(figure, close=True) for figure in figures)

    def _apply_fill_path(self, call, prepared, result):
        if not self._completed_path():
            return
        if not self._state.path:
            self._state.path = None
            return
        selected, self._pen = self._pen, None
        self._write(fixed.SelectObject(self._stock_slot(NULL_PEN)))
        self._apply_stroke_and_fill_path(call, prepared, result)
        slot = self._slot_of(selected) if selected is not None else None
        self._write(fixed.SelectObject(self._stock_slot(BLACK_PEN) if slot is None else slot))
        self._pen = selected
        self._shown = self._shown | {"pen": self._first.get(selected)}

    # The clip

    def _write_clip(self):
        """Write the whole clip as rectangles: a WMF has no other region that it could combine."""
        region = self._state.clip.within(LARGEST_CLIP)
        self._write(fixed.SelectClipRegion(0))
        for record in self._clip_records(region):
            self._write(record)

    def _clip_records(self, region: RegionMask):
        if not region.bands:
            return [self._clip_record(fixed.IntersectClipRect, (0, 0, 0, 0))]
        left, _, right, _ = region.bounds
        records = [self._clip_record(fixed.IntersectClipRect, region.bounds)]
        bands = [
            (band_top, band_bottom, (left, *endpoints, right)) for band_top, band_bottom, endpoints in region.bands
        ]
        gaps = [(end, start, (left, right)) for (_, end, _), (start, _, _) in pairwise(region.bands) if start > end]
        for band_top, band_bottom, edges in sorted((*bands, *gaps), reverse=self.page is not None):
            records += [
                self._clip_record(fixed.ExcludeClipRect, (start, band_top, end, band_bottom))
                for start, end in zip(edges[::2], edges[1::2], strict=True)
                if start < end
            ]
        return records

    def _clip_record(self, record, box):
        left, top, right, bottom = box
        if self.page is not None or self.ahead is not None or self.fineness > 1:
            # The farthest edges have no numbers in units this small.
            left, top, right, bottom = (max(-30000, min(30000, edge)) for edge in self._unit_box(*box))
        return record(left=left, top=top, right=right, bottom=bottom)

    def _apply_intersect_clip_rect(self, call, prepared, result):
        clip = self._state.clip
        RasterContext._apply_intersect_clip_rect(self, call, prepared, result)
        if self._state.clip is not clip:
            self._write_clip()

    _apply_exclude_clip_rect = _apply_intersect_clip_rect

    def _apply_ext_select_clip_region(self, call, prepared, result):
        super()._apply_ext_select_clip_region(call, prepared, result)
        if call.kwargs["region"] is not None:
            self._write_clip()
        elif not self.as_windows:
            if self._state.clip.meta is None:
                self._write(fixed.SelectClipRegion(0))
            else:
                self._write_clip()

    def _apply_select_clip_path(self, call, prepared, result):
        clip = self._state.clip
        super()._apply_select_clip_path(call, prepared, result)
        if self._state.clip is not clip:
            self._write_clip()

    def _apply_set_meta_region(self, call, prepared, result):
        super()._apply_set_meta_region(call, prepared, result)
        self._write_clip()

    def _apply_offset_clip_region(self, call, prepared, result):
        super()._apply_offset_clip_region(call, prepared, result)
        if not self.as_windows:
            self._write_clip()  # A part of it can stay where it is, or lie beyond the numbers of a WMF till now.
            return
        x, y = self._direct(*self.mapping.clip_displacement(**call.kwargs))
        self._write(fixed.OffsetClipRgn(y=y, x=x))

    # Regions

    def _apply_fill_region(self, call, prepared, result):
        a = call.kwargs
        region = self._objects[a["region"]]
        if region is None:
            return
        region = region.whole()
        if not self.as_windows:
            frame = (a["width"], a["height"]) if "width" in a else None
            brush = self._slot_of(a["brush"]) if "brush" in a else None
            self._draw_region(call.name, self._drawn_region(region, frame), brush)
            return
        drawn = self._far_region(region) if self.mapping.rotated else region.transformed(self._far.device_point)
        rectangles = drawn.rectangles() if self.page is None else tuple(self._unit_box(*b) for b in drawn.rectangles())
        geometry = region_record(_Rectangles(rectangles if self.page is None else tuple(sorted(rectangles, key=_row))))
        slot = self._slot("region", variable.CreateRegion(_region(geometry, True)))
        fields = {"region": slot}
        if "brush" in a:
            fields["brush"] = self._slot_of(a["brush"])
        if "width" in a:
            world = self._far.device_world
            fields["width"] = round_half_away(abs(a["width"] * Fraction(world[0])))
            fields["height"] = round_half_away(abs(a["height"] * Fraction(world[3])))
        self._write(RECORDS[call.name](**fields))
        self._write(fixed.DeleteObject(slot))
        heapq.heappush(self._free, self._slots.pop("region"))

    def _far_region(self, region):
        """The pixels of a turned region on the device of the WMF."""
        state, self._state = self._state, replace(self._state, mapping=self._far)
        try:
            return self._drawn_region(region, None)
        finally:
            self._state = state

    def _draw_region(self, name, drawn, brush=None):
        """Draw pixels with the brush of a slot, with the one that is selected or by inverting them."""
        rectangles = (
            tuple(max(-LARGEST_UNIT, min(LARGEST_UNIT, edge)) for edge in self._unit_box(*box))
            for box in drawn.rectangles()
        )
        rectangles = sorted((box for box in rectangles if box[0] < box[2] and box[1] < box[3]), key=_row)
        if not rectangles:
            return
        slot = self._slot("region", variable.CreateRegion(_region(region_record(_Rectangles(tuple(rectangles))), True)))
        if name == "invert_region":
            self._write(fixed.InvertRegion(slot))
        elif brush is None:
            self._write(fixed.PaintRegion(slot))
        else:
            self._write(fixed.FillRegion(region=slot, brush=brush))
        self._free_slot(self._slots.pop("region"))

    _apply_paint_region = _apply_fill_region
    _apply_invert_region = _apply_fill_region
    _apply_frame_region = _apply_fill_region

    # Bitmaps

    def _apply_transfer(self, call, prepared, result):
        a = call.kwargs
        name = call.name
        handler = getattr(self, f"_transfer_{name}", None)
        if handler is None and name != "plg_blt":
            if not self.as_windows:
                self._stamp(call, self._transfer_corners(a))
            return
        if not self.as_windows and self._needs_picture(call):
            self._stamp(call, self._transfer_corners(a))
            return
        both = a.get("rop", 0) & 0xFFFFFF, a.get("rop", 0) >> 8 & 0xFF0000
        if self.as_windows and name == "mask_blt" and self._masks(a) and not any(map(uses_source, both)):
            a = a | {"source": None}
            call = Call(name, tuple(a.items()))
        try:
            if self.mapping.rotated or call.name == "plg_blt":
                self._turned(call)
            else:
                handler(a)
        except RejectedBitmap:
            pass

    def _needs_picture(self, call):
        """Whether only a picture of what a transfer draws is the same: in its final colours, or turned."""
        a, name = call.kwargs, call.name
        source = a.get("source")
        if name == "plg_blt" or name == "mask_blt" and (a["mask"] or self.mapping.rotated):
            if self.mapping.rotated or name == "plg_blt" or not self._unscaled:
                return True
            left, top, right, bottom = _around(self._transfer_corners(a))
            page = self._bounds
            # A mask without a picture starts elsewhere where the page cuts it off.
            return a["source"] is None and (left < page[0] or top < page[1] or right > page[2] or bottom > page[3])
        if source is None or not uses_source(a.get("rop", SRCCOPY)):
            return False
        adjusted = self._state.color_adjustment != NEUTRAL and self._state.stretch_mode == HALFTONE
        return adjusted or self.mapping.rotated or _is_run_length(source)

    def _transfer_corners(self, a):
        return self._mapped_path(self._logical_corners(a))

    def _logical_corners(self, a):
        if "points" in a:
            upper_left, upper_right, lower_left = a["points"]
            lower_right = tuple(b + c - o for o, b, c in zip(*a["points"], strict=True))
            return upper_left, upper_right, lower_right, lower_left
        x, y, width, height = a["x"], a["y"], a["width"], a["height"]
        return (x, y), (x + width, y), (x + width, y + height), (x, y + height)

    def _apply_gradient_fill(self, call, prepared, result):
        if not self.as_windows and call.kwargs["meshes"]:
            self._stamp(call, self._mapped_path(tuple(vertex[:2] for vertex in call.kwargs["vertices"])))

    def _stamp(self, call, corners):
        """Write what a call without a record of a WMF draws as a picture, if that doesn't depend on what is below."""
        clip = self._state.clip.within(self._bounds).bounds
        if clip is None:
            return
        left, top, right, bottom = _around(corners)
        # A turned one can reach a pixel further.
        left, top = max(left - 1, clip[0]), max(top - 1, clip[1])
        width, height = min(right + 1, clip[2]) - left, min(bottom + 1, clip[3]) - top
        if width <= 0 or height <= 0:
            return
        if width * height > self.max_bitmap_pixels:
            self.lose(f"A WMF has no record for {call.name}, and it is too large for a picture")
            return
        dark, light = (self._stamped(call, left, top, width, height, paper) for paper in (0, 255))
        if dark == light:
            passes = [(SRCCOPY, dark)]
        else:
            # Every operation gives a bit of the paper, its opposite, 0 or 1.
            kept = bytes(map(xor, dark, light))
            if call.name == "alpha_blend" and set(kept) - {0, 255}:
                self.lose("A WMF has no record for alpha_blend, which mixes colours with those below")
                return
            if all(byte == 255 for byte in kept) and not any(dark):
                return
            passes = [(SRCAND, kept), (SRCINVERT, dark)]
        x, y = self._unit(left, top)
        far = self._unit(left + width, top + height)
        place = {"x": x, "y": y, "width": far[0] - x, "height": far[1] - y}
        for rop, pixels in passes:
            picture = encode_dib24(RGBBitmap(width, height, pixels))
            self._pass(place, rop, picture, src_width=width, src_height=height)

    def _stamped(self, call, left, top, width, height, paper):
        """What a call draws there. Where the dither of its colours starts depends on the place in the picture."""
        near, far = (left, top), (left + width, top + height)
        clip = self._state.clip.within(self._bounds)
        if clip.bounds and clip.rectangle is None:  # It matters how many rectangles it has, also elsewhere.
            whole = tuple(map(min, near, clip.bounds[:2])), tuple(map(max, far, clip.bounds[2:]))
            if (whole[1][0] - whole[0][0]) * (whole[1][1] - whole[0][1]) <= self.max_bitmap_pixels:
                near, far = whole
        x, y = (
            edge - first + (first - start) % size
            for edge, first, start, size in zip((left, top), near, self._bounds, DITHER_SIZE, strict=False)
        )
        across, down = far[0] - left + x, far[1] - top + y
        pixels = self._drawn(call, (left - x, top - y), across, down, rop=None, paper=paper, clip=self._state.clip)
        rows = range(3 * (across * y + x), 3 * across * (y + height), 3 * across)
        return b"".join(pixels[at : at + 3 * width] for at in rows)

    def _turned(self, call):
        """A turned picture is written as one of the box around it, clipped to its outline."""
        a = call.kwargs
        if call.name == "pat_blt" and uses_source(a["rop"]) or call.name == "mask_blt" and not self._masks(a):
            return
        corners = self._transfer_corners(a)
        left, top, right, bottom = _around(corners)
        if self.as_windows:
            m11, m12, m21, m22, dx, dy = self.mapping.device_world
            places = [
                (rounded(x * m11 + y * m21 + dx), rounded(x * m12 + y * m22 + dy)) for x, y in self._logical_corners(a)
            ]
            left, top, right, bottom = (edge(axis) for edge in (min, max) for axis in zip(*places, strict=True))
        if max(-left, -top, right, bottom) > 0x7FFF:
            self.lose(f"The place of this {call.name} is too far away for a WMF")
            return
        whole = call.name == "plg_blt"
        more = self.as_windows and whole  # The box has a row and a column too many.
        width, height = right - left + more, bottom - top + more
        if not width or not height:
            return
        x, y = self._direct(left, top)
        far_x, far_y = self._direct(left + width, top + height)
        place = {"x": x, "y": y, "width": far_x - x, "height": far_y - y}
        shown = self._with_palette(call) if self.as_windows else call
        if shown is None:
            return
        origin, mapping = (left, top), self.mapping
        if self.ahead is not None and not whole:
            origin, mapping, width, height = (x, y), self._far, place["width"], place["height"]
        passes = [
            (rop, self._picture(shown, origin, width, height, mapping, **drawing) if uses_source(rop) else None)
            for rop, drawing in self._passes(call.name, a)
        ]
        if whole:
            self._write(fixed.SaveDC())
            for rop, source in passes:
                self._pass(place, rop, source, src_width=width, src_height=height)
            self._write(fixed.RestoreDC(-1))
            return
        corners = tuple((x + 8 & -16, y + 8 & -16) for x, y in corners)
        outline = PolygonRegion((corners,)).clipped(LARGEST_CLIP)
        clip = self._state.clip
        inside = clip.combine(outline, RGN_AND, LARGEST_CLIP)
        for rop, source in passes:
            self._write(fixed.SaveDC())
            self._state.clip = inside
            self._write_clip()
            self._state.clip = clip
            self._pass(place, rop, source, src_width=width, src_height=height)
            self._write(fixed.RestoreDC(-1))

    def _pass(self, place, rop, source, src_x=0, src_y=0, *, src_width, src_height):
        if source is None:
            self._write(bitmaps.DibBitBlt(**place, src_x=0, src_y=0, rop=rop))
            return
        self._blit(place, {"src_x": src_x, "src_width": src_width, "src_height": src_height, "rop": rop}, src_y, source)

    def _passes(self, name, a):
        """The operations that make up a transfer, each with how its picture is drawn.

        A WMF has no masks. A first operation does what the one wanted does where the picture is white, and a second
        what it does where it is black, so a picture that is black for the first and white for the second leaves the
        rest as it is.
        """
        if name not in ("mask_blt", "plg_blt"):
            return [(a.get("rop", SRCCOPY), {})]
        if name == "plg_blt":
            passes = [
                *((rop, {"paper": paper}) for rop, paper in zip(_halves(0xCC), (0, 255), strict=True)),
                *((rop, {}) for rop in _halves(0xAA)),
            ]
        else:
            fore, back = a["rop"] >> 16 & 0xFF, a["rop"] >> 24
            if a["mask"] is None or fore == back and not self.as_windows:  # The same on both sides needs no mask.
                return [(fore << 16, {"rop": SRCCOPY})]
            if a["source"] is None:  # The mask is the picture.
                return [(_halves(fore)[0], {"rop": MASK}), (_halves(back)[1], {"rop": MASK})]
            passes = [
                (
                    rop,
                    {
                        "rop": SRCCOPY & 0xFF0000 | other << 24
                        if rop_is_fore
                        else SRCCOPY << 8 & 0xFF000000 | other << 16
                    },
                )
                for wanted, rop_is_fore in ((fore, True), (back, False))
                for rop, other in zip(_halves(wanted), (0x00, 0xFF), strict=True)
            ]
        return passes if self.as_windows else [each for each in passes if each[0] != 0xAA0000]

    def _picture(self, call, origin, width, height, mapping, **drawing):
        if self.as_windows:
            a = call.kwargs
            picture = self._indexes(call, origin, width, height, mapping)
            if picture is not None:
                return picture
            drawing["stretch"] = COLORONCOLOR
            if call.name == "mask_blt" and a["source"] is not None and a["mask"] is not None:
                call = Call(call.name, tuple((a | self._whole_mask(a)).items()))
        return encode_dib24(RGBBitmap(width, height, self._drawn(call, origin, width, height, mapping, **drawing)))

    def _whole_mask(self, a):
        """The mask of a transfer with a row or a column for all of the picture. It has no bits beyond its edges.

        A mirrored one isn't mirrored, but begins at the same place.
        """
        mask = read_dib(a["mask"], color_usage=a["mask_usage"], max_pixels=self.max_bitmap_pixels)
        size = a["src_size"] or (a["width"], a["height"])
        if mask.depth != 1 or not mask.complete:
            return {}
        wide, high = map(abs, size)
        left, top = a["mask_x"], a["mask_y"]
        row = TransferMask(mask, left, top).row_reader(range(wide))
        samples = [value & 1 for y in range(high) for value in row(y)]
        mask = encode_dib(wide, high, samples, depth=1, colors=BLACK_AND_WHITE)
        return {"mask": mask, "mask_usage": 0, "mask_x": max(0, -size[0]), "mask_y": max(0, -size[1])}

    def _indexes(self, call, origin, width, height, mapping):
        """A picture with the depth and the colours of its source, or of the mask if that is the picture.

        The first colour is around it. There is none for a bitmap without a table, or with two sources.
        """
        a = call.kwargs
        if call.name == "plg_blt" or a["source"] is not None and a.get("mask") is not None:
            return None
        name, usage = ("source", 0) if a["source"] is not None else ("mask", a["mask_usage"])
        layout = read_dib(BitmapData("dib", a[name].data), color_usage=usage, max_pixels=self.max_bitmap_pixels)
        if layout.depth > 8 or not layout.complete or DIBHeader.read(a[name].data).compression != Compression.RGB:
            return None
        colors = BLACK_AND_WHITE if name == "mask" else layout.colors
        colors = (*colors, *[(0, 0, 0)] * ((1 << layout.depth) - len(colors)))
        places = map(colors.index, colors) if layout.depth > 1 else (0, 1)  # The first of equal colours stands for all.
        plain = _with_colors(layout, [(place, place, place) for place in places])
        if name == "mask":
            # A mirrored mask isn't mirrored here, and begins a pixel too far.
            wide, high = map(abs, a["src_size"] or (a["width"], a["height"]))
            size = {
                "src_x": a["mask_x"] + (a["width"] < 0),
                "src_y": a["mask_y"] + (a["height"] < 0),
                "src_width": wide,
                "src_height": high,
            }
            left, top = min(a["x"], a["x"] + a["width"]), min(a["y"], a["y"] + a["height"])
            place = {"x": left, "y": top, "width": abs(a["width"]), "height": abs(a["height"])}
            call = Call.make("dib_stretch_blt", **place, **size, rop=SRCCOPY, source=plain)
        else:
            call = Call(call.name, tuple((a | {"source": plain}).items()))
        stretch = BLACKONWHITE if layout.depth == 1 else COLORONCOLOR
        drawn = self._drawn(call, origin, width, height, mapping, stretch=stretch)
        data = encode_dib(width, height, drawn[::3], depth=layout.depth, colors=colors).data
        return BitmapData("dib", with_fields(data, colors=0))

    def _with_palette(self, call):
        """A transfer whose bitmap has colours in place of indexes into the palette, or None if it can't have any."""
        a, usage = call.kwargs, getattr(self.record, "usage", 0)
        if a.get("source") is None or not usage:
            return call
        if usage != DIB_PAL_COLORS:
            return None
        bitmap = BitmapData("dib", info_header(self.record.bitmap_info, usage) + self.record.bits)
        layout = read_dib(bitmap, color_usage=usage, max_pixels=self.max_bitmap_pixels)
        if layout.depth > 8 or not layout.complete or DIBHeader.read(bitmap.data).compression != Compression.RGB:
            return call
        entries = self._written_entries(self._state.palette)
        palette = [tuple(entry[:3]) for entry in entries]
        changes = {"source": _with_colors(layout, layout.with_palette(palette).colors)} | (
            {"color_usage": 0} if "color_usage" in a else {}
        )
        return Call(call.name, tuple((a | changes).items()))

    def _drawn(self, call, origin, width, height, mapping=None, *, rop=SRCCOPY, paper=0, clip=NO_CLIP, stretch=None):
        """The pixels of a box when only this call draws there, with another ``rop`` unless that is None."""
        surface = Surface(width, height, (paper, paper, paper))
        context = RasterContext.lent(surface, limits=self.limits, geometry=self._geometry_budget)
        mapping = mapping or self.mapping
        x, y = mapping.viewport_origin
        mapping = replace(mapping, viewport_origin=(x - origin[0], y - origin[1]))
        context._state = replace(self._state, mapping=mapping, clip=_moved_clip(clip, origin))
        if stretch is not None:
            context._state.stretch_mode = stretch
        arguments = call.kwargs | ({"rop": rop} if "rop" in call.kwargs and rop is not None else {})
        context.invoke(Call(call.name, tuple(arguments.items())))
        return context.image.convert("RGB").tobytes()

    def _masks(self, a):
        """Whether a mask is one that the EMF draws with: it has a bit for all of the picture.

        Windows writes nothing if the rows of the mask or of the source begin at the top.
        """
        if self.as_windows:
            return all(bitmap is None or DIBHeader.read(bitmap.data).height > 0 for bitmap in (a["mask"], a["source"]))
        if a["mask"] is None:
            return True
        mask = read_dib(a["mask"], color_usage=a["mask_usage"], max_pixels=self.max_bitmap_pixels)
        chosen = a["rop"] >> 16 & 0xFF != a["rop"] >> 24
        size = a["src_size"] or (a["width"], a["height"])
        place = TransferMask(mask, a["mask_x"], a["mask_y"])
        return mask.depth == 1 and mask.complete and not (chosen and not place.holds(*size))

    def _transfer_mask_blt(self, a):
        if not self._masks(a):
            return
        passes = self._passes("mask_blt", a)
        place = self._size(a["x"], a["y"], a["width"], a["height"])
        across, down = a["src_size"] or (a["width"], a["height"])
        source, x, y = a["source"], a["src_x"], a["src_y"]
        if source is None and a["mask"] is not None:
            colors = None if self.as_windows else BLACK_AND_WHITE  # A mask's own mean nothing.
            source, x, y = self._bitmap(a["mask"], a["mask_usage"], colors)[0], a["mask_x"], a["mask_y"]
            if self.as_windows:  # A mirrored mask isn't mirrored, and begins a pixel too far.
                x, y = (at + 1 - size if size < 0 else at for at, size in ((x, across), (y, down)))
        elif source is not None and a["mask"] is None:
            source = self._bitmap(source, 0)[0]
        for rop, drawing in passes:
            picture = None
            if uses_source(rop):
                if source is None:
                    return
                picture = source
                if a["source"] is not None and a["mask"] is not None:
                    picture = self._masked(a, drawing["rop"], across, down)
            self._pass(place, rop, picture, x, y, src_width=across, src_height=down)

    def _masked(self, a, rop, across, down):
        """The source, with the part that is not wanted in black or white."""
        layout = read_dib(BitmapData("dib", a["source"].data), max_pixels=self.max_bitmap_pixels)
        size = layout.width, layout.height
        surface = Surface(*size, (0, 0, 0))
        context = RasterContext.lent(surface, limits=self.limits, geometry=self._geometry_budget)
        box = {"x": 0, "y": 0, "width": size[0], "height": size[1], "src_x": 0, "src_y": 0}
        context.dib_bit_blt(**box, rop=SRCCOPY, source=a["source"])
        place = {"x": a["src_x"], "y": a["src_y"], "width": across, "height": down, "src_size": None}
        context.mask_blt(**(a | place | {"rop": rop}))
        return encode_dib24(RGBBitmap(*size, context.image.convert("RGB").tobytes()))

    def _transfer_pat_blt(self, a):
        if uses_source(a["rop"]):
            return  # There is no bitmap.
        place = self._size(a["x"], a["y"], a["width"], a["height"])
        self._write(bitmaps.DibBitBlt(**place, src_x=0, src_y=0, rop=a["rop"]))

    def _transfer_dib_bit_blt(self, a):
        # Windows forgets the colours of a bitmap that doesn't say how many it has, but not when it is stretched.
        self._transfer_dib_stretch_blt(a | {"src_width": a["width"], "src_height": a["height"]})

    def _transfer_dib_stretch_blt(self, a, usage=0, *, bottom_up=False):
        if not uses_source(a["rop"]):
            self._transfer_pat_blt(a)
            return
        if a["source"] is None or usage > 1:
            return
        source, height = self._bitmap(a["source"], usage)
        src_y = height - a["src_y"] - a["src_height"] if bottom_up else a["src_y"]
        self._blit(self._size(a["x"], a["y"], a["width"], a["height"]), a, src_y, source)

    def _blit(self, place, a, src_y, source):
        self._write(
            bitmaps.DibStretchBlt(
                **place,
                src_x=a["src_x"],
                src_y=src_y,
                rop=a["rop"],
                source=source,
                src_width=a["src_width"],
                src_height=a["src_height"],
            )
        )

    def write_stored(self, record, header, first=0):
        """A bitmap without rows or columns, with the bits that it has all the same."""
        across, down = (getattr(record, name, None) for name in ("src_width", "src_height"))
        width, height = getattr(record, "width", across), getattr(record, "height", down)
        across, down = across or width, down or height
        a = {"src_x": record.src_x, "src_width": across, "src_height": down, "rop": getattr(record, "rop", SRCCOPY)}
        src_y = record.src_y if hasattr(record, "src_m11") else header.height + first - record.src_y - down
        size = len(record.bits) if self.device_bits else header.image_size
        data = with_fields(record.bitmap_info, height=header.height, image_size=size) + record.bits
        place = self._size(record.x, record.y, width, height)
        self._blit(place, a, src_y, BitmapData("dib", data))

    def _transfer_stretch_dib(self, a):
        self._transfer_dib_stretch_blt(a, a["color_usage"], bottom_up=True)

    def _bitmap(self, bitmap, usage, colors=None):
        """A bitmap in a form that a WMF always draws, and its height. It can be given other ``colors``."""
        layout = read_dib(BitmapData("dib", bitmap.data), color_usage=usage, max_pixels=self.max_bitmap_pixels)
        if not layout.complete:
            raise RejectedBitmap("The bitmap ends early")
        header = DIBHeader.read(bitmap.data)
        layout = layout.with_palette(self._state.palette.colors())
        if layout.depth in (16, 32) or header.compression != Compression.RGB:
            return encode_dib24(layout.decode()), layout.height
        given = colors is not None
        colors = b"".join(bytes((blue, green, red, 0)) for red, green, blue in colors or layout.colors)
        if usage or header.size < 40 or given:
            info = dib_header(layout.width, layout.height, layout.depth)
            if self.as_windows and usage == DIB_PAL_INDICES:
                colors = b""
            colors = colors.ljust(4 << layout.depth, b"\0") if colors else colors
        else:
            info = bitmap.data[: header.size]
            if self.as_windows:
                # Windows takes no colours where the header doesn't say how many there are.
                colors = colors[: 4 * header.colors]
                info = with_fields(info, colors=min(header.colors, 1 << layout.depth))
                if getattr(self.record, "usage", 0) and not usage:  # It has colours for indices of the palette.
                    info, colors = with_fields(info, colors=0), colors.ljust(4 << layout.depth, b"\0")
        stride, height = row_bytes(layout.width, layout.depth), layout.height
        bits = bytes(layout.data[layout.offset : layout.offset + stride * height])
        signed = -height if layout.top_down else height
        size = header.image_size if self.as_windows and not (usage or self.device_bits) else stride * height
        info = b"".join((info[:8], pack("<i", signed), info[12:20], pack("<I", size), info[24:]))
        if header.size == 124 and not usage and info[56:60] in (b"DEBM", b"KNIL"):
            offset, count = unpack("<II", info[112:120])
            bits += bitmap.data[offset : offset + count]  # The colour profile, or the name of one.
        data = info + colors + bits
        return BitmapData("dib", data + b"\0" * (len(data) & 1)), height

    # Text

    def _prepare_ext_text_out(self, a):
        return super()._prepare_ext_text_out(a) if self._state.recording_path else None

    def _apply_ext_text_out(self, call, prepared, result):
        a = call.kwargs
        if self._state.recording_path and a["text"]:
            self._text_to_path(*prepared, a["options"])
            return
        if not self.as_windows:
            self._write_text(a)
            return
        text, options = a["text"], a["options"] & ~ETO_IGNORELANGUAGE
        steps = [(advance, 0) for advance in a["advances"]]
        if options & ETO_PDY:
            steps = list(zip(a["advances"][::2], a["advances"][1::2], strict=False))
        data, steps = self._encoded(text, steps, options)
        x, y = a["x"], a["y"]
        if not steps and self.mapping.rotated:
            steps = [(advance, 0) for advance in self.measure_text(a | {"options": a["options"] & ~ETO_PDY})[1]]
        moved = self._state.text_state.alignment & TA_UPDATECP
        if moved:
            layout, _ = self.prepare_text(a)
            self._started()
            x, y = self.mapping.text_end(self._start_point())
        rectangle = None
        if a["rectangle"] is not None and options & (ETO_OPAQUE | ETO_CLIPPED):
            left, top, right, bottom = a["rectangle"]
            rectangle = *self._place(left, top), *self._place(right, bottom)
        if self.mapping.rotated and steps:
            for index, step in enumerate(steps):
                left, top = self._place(x, y)
                self._write(variable.ExtTextOut(left, top, data[index : index + 1], options, rectangle))
                x, y = x + step[0], y - step[1]
        else:
            left, top = self._place(x, y)
            advances = self._advances(x, y, steps, options)
            self._write(variable.ExtTextOut(left, top, data, options, rectangle, advances))
        if moved:
            self._state.text_ended(layout.position, layout.fixed_position)

    _apply_text_out = _apply_ext_text_out

    def _write_text(self, a):
        """Write a text whose letters are where the EMF has them, on a line that turns as its does."""
        text, options = a["text"], a["options"] & ~ETO_IGNORELANGUAGE
        state = self._state.text_state
        layout = None
        try:
            layout, rectangle = self.prepare_text(a)
        except UnsupportedOperation:
            rectangle = a["rectangle"]
        if layout == TextLayout() and rectangle is None:
            return  # GDI can't make the font or fails otherwise.
        steps = [(advance, 0) for advance in a["advances"]]
        if options & ETO_PDY:
            steps = list(zip(a["advances"][::2], a["advances"][1::2], strict=False))
        if steps and state.character_extra:
            extra = self._extra(steps)
            steps = [(across + extra, up) for across, up in steps]
        data, steps = self._encoded(text, steps, options)
        along = self._fit_font()
        if not steps:
            measured = [(advance, 0) for advance in self.measure_text(a | {"options": a["options"] & ~ETO_PDY})[1]]
            spaced = any(state.justification) or state.character_extra
            if spaced or self.mapping.rotated or self._warped or self._strays(a, layout):
                steps = measured
        x, y = a["x"], a["y"]
        moved = state.alignment & TA_UPDATECP
        if moved:
            self._started()
            x, y = self.mapping.text_end(self._start_point())
        box, clipped = None, False
        if a["rectangle"] is not None and options & (ETO_OPAQUE | ETO_CLIPPED):
            if isinstance(rectangle, TurnedRectangle) and not _square(rectangle.corners):
                outline = PolygonRegion((rectangle.corners,), WINDING).clipped(LARGEST_CLIP)
                if options & ETO_OPAQUE:
                    self._fill_region(outline, self._state.background_color)
                if options & ETO_CLIPPED:
                    clipped = True
                    clip = self._state.clip
                    self._write(fixed.SaveDC())
                    self._state.clip = clip.combine(outline, RGN_AND, LARGEST_CLIP)
                    self._write_clip()
                    self._state.clip = clip
                options &= ~(ETO_OPAQUE | ETO_CLIPPED)
            else:
                left, top, right, bottom = a["rectangle"]
                box = *self._place(left, top), *self._place(right, bottom)
        left, top = self._place(x, y)
        if along is None:
            advances = self._advances(x, y, steps, options)
        else:
            advances = self._lengths(steps, along, options)
        self._write(variable.ExtTextOut(left, top, data, options, box, advances))
        if clipped:
            self._write(fixed.RestoreDC(-1))
        if moved:
            self._position = None  # The letters of a WMF end somewhere near.
            if layout is None:
                self.lose("Where the text ends is not known")
            else:
                self._state.text_ended(layout.position, layout.fixed_position)

    def _extra(self, advances):
        """What the space between letters adds to these advances. A WMF's font would always add it."""
        preparation = self._text_preparation()
        try:
            _, face, _ = preparation.device_em()
        except UnsupportedOperation:
            return 0
        return preparation.character_extra(face, advances)

    def _strays(self, a, layout):
        """Whether the letters of a line without advances lie elsewhere with the WMF's font, which rounds them anew."""
        if layout is None or max(abs(self._form.height), abs(self._form.width)) > 0x7FFF:
            return False
        page = self.page or Mapping(window_extent=(self.fineness,) * 2, viewport_extent=(1, 1), device=self.device)
        state = self._state.snapshot()
        state.mapping = replace(page, graphics_mode=GM_COMPATIBLE)
        context = RasterContext.measuring(state, fonts=self.fonts)
        context.select_object(context.create_font(self._form))
        x, y = self._place(a["x"], a["y"])
        placed, _ = context.prepare_text(a | {"x": x, "y": y, "options": 0, "rectangle": None})
        if len(placed.glyphs) != len(layout.glyphs):
            return True
        pairs = zip(placed.glyphs, layout.glyphs, strict=True)
        return any(abs(ours[0] - theirs[0]) > DRIFT for ours, theirs in pairs)

    def _fill_region(self, drawn, color):
        color = 0x01000000 | color.index if isinstance(color, PaletteIndex) else int.from_bytes(bytes(color), "little")
        slot = self._slot("filling", fixed.CreateBrushIndirect(BS_SOLID, color, 0))
        self._draw_region("fill_region", drawn, slot)
        self._free_slot(self._slots.pop("filling"))

    def _lengths(self, steps, along, options):
        """The advances along a line that is turned, and away from it."""
        length = hypot(*along) * float(self._units[0])
        ends = [(0, 0), *accumulate(steps, lambda sums, step: (sums[0] + step[0], sums[1] + step[1]))]
        ends = [tuple(round_half_away(Fraction(value * length)) for value in end) for end in ends]
        rounded = [value for start, end in pairwise(ends) for value in (end[0] - start[0], end[1] - start[1])]
        return tuple(rounded if options & ETO_PDY else rounded[::2])

    def _encoded(self, text, steps, options):
        """The bytes of the text in the code page of its font, and an advance for each."""
        if isinstance(text, GlyphIndices):
            if self.as_windows:
                return bytes(index & 0xFF for index in text.indices), steps
            return b"".join(index.to_bytes(2, "little") for index in text.indices), steps + [(0, 0)] * len(steps)
        if not isinstance(text, UnicodeText):
            return text.data, steps
        font = self._state.text_state.font
        charset = font.charset if font else 0
        page = None if charset == SYMBOL_CHARSET else font_codepage(charset)
        data, spread, lost = bytearray(), [], []
        for index, character in enumerate(text.text):
            code = _character(character, page)
            if self.as_windows and page is None and ord(character) < 0xF000:
                code = b"\0"
            if code is None:
                lost.append(character)
                code = b"??" if ord(character) > 0xFFFF else b"?"
            data += code
            if index < len(steps):
                # A character of two bytes has all of its advance on the first.
                spread += [steps[index], *[(0, 0)] * (len(code) - 1)]
        if lost and not self.as_windows:
            self.lose(f"The code page of the font has no {ascii(''.join(lost))}")
        return bytes(data), spread

    def _advances(self, x, y, steps, options):
        """The advances in the units of the WMF, so that each character starts where it would."""
        single = not options & ETO_PDY
        if self.as_windows and not single:
            # Windows takes the numbers one by one from the pairs.
            single, steps = True, [(value, 0) for step in steps for value in step][: len(steps)]
        places = [self._place(x, y)]
        for across, up in steps:
            x, y = x + across, y - up
            places.append(self._place(x, y))
        rounded = [value for start, end in pairwise(places) for value in (end[0] - start[0], start[1] - end[1])]
        return tuple(rounded[::2] if single else rounded)


def _is_run_length(bitmap):
    try:
        return "RLE" in Compression(DIBHeader.read(bitmap.data).compression).name
    except ValueError:  # A number that names none.
        return False


def _moved_clip(clip, origin):
    """A clip in the pixels of a picture that starts at a place."""
    if clip == NO_CLIP:
        return clip
    region = clip.within(LARGEST_CLIP)
    moved = [
        (left - origin[0], top - origin[1], right - origin[0], bottom - origin[1])
        for left, top, right, bottom in region.rectangles()
    ]
    return NO_CLIP.combine(RegionMask.from_rectangles(tuple(moved)), RGN_AND, LARGEST_CLIP)


def _square(corners):
    (x0, y0), (x1, y1), (x2, y2), _ = corners
    return x0 == x1 and y1 == y2 or y0 == y1 and x1 == x2


def _angle(vector):
    """The angle of a direction on the page in 1/10 degrees."""
    return round(degrees(atan2(-vector[1], vector[0])) * 10) % 3600


def _row(box):
    return box[1], box[0]


class _Rectangles:
    def __init__(self, rectangles):
        self.rectangles = rectangles


def _character(character, page):
    """A character in a code page, or one that stands for the same, or None."""
    code = ord(character)
    if page is None:
        return bytes((code & 0xFF if code >> 8 in (0, 0xF0) else 0,))
    for form in (character, normalize("NFKD", character)[:1]):
        try:
            return form.encode(f"cp{page}")
        except UnicodeEncodeError:
            pass
    return None
