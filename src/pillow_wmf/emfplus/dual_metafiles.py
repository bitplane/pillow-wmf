"""The GDI records of a metafile that a dual file has as an image.

GDI+ plays the metafile on the device context of the new file as it does on a
picture (see ``metafile_images``), and GDI writes the calls down.
"""

import struct
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from math import hypot

from PIL import Image, ImageOps

from .. import compressed, wmf
from ..binary import FormatError, Limits, ResourceLimitError
from ..budget import charge_canvas
from ..constants import (
    ALTERNATE,
    BLACK_PEN,
    BLACKONWHITE,
    BS_HATCHED,
    BS_NULL,
    BS_SOLID,
    COLORONCOLOR,
    DEFAULT_PALETTE,
    DEVICE_DEFAULT_FONT,
    GM_ADVANCED,
    GM_COMPATIBLE,
    MM_ANISOTROPIC,
    NULL_BRUSH,
    NULL_PEN,
    OPAQUE,
    PS_GEOMETRIC,
    PS_INSIDEFRAME,
    PS_NULL,
    PS_SOLID,
    R2_COPYPEN,
    RGN_COPY,
    SRCCOPY,
    STOCK_OBJECT,
    SYSTEM_FONT,
    WHITE_BRUSH,
)
from ..dib_header import DIBHeader, row_bytes, with_fields
from ..emf import Metafile, RecordType
from ..emf.bitmaps import AlphaBlend, BitBlt, MaskBlt, PlgBlt, SetDIBitsToDevice, StretchBlt, TransparentBlt
from ..emf.constants import CommentIdentifier, PublicComment
from ..emf.dib import DIB_PAL_INDICES, DIB_RGB_COLORS, RUNS, is_device_header
from ..emf.fixed import ExtFloodFill, ModifyWorldTransform
from ..emf.player import culling_box
from ..emf.recorder import Recorder
from ..emf.records import record_type
from ..emf.system import CreateColorSpace, CreateColorSpaceW
from ..emf.transform import frame_pixels
from ..emf.variable import Comment
from ..gdi import BitmapData, Handle, PaletteUpdate, UnsupportedOperation
from ..mapping import Mapping
from ..numeric import float32_down
from ..paint import uses_source
from ..raster import RasterContext
from ..wmf.bitmaps import StretchDib
from ..world import MWT_LEFTMULTIPLY
from . import dib_scaling
from .areas import Area, Box
from .clipping import Clipping, Shape
from .constants import MetafileType, UnitType
from .coordinates import Coordinates, Device
from .dib import Dib, read_packed_dib, read_wmf_dib
from .drawing import DrawImage, DrawImagePoints
from .dual_bitmaps import Rows
from .dual_images import LARGE
from .dual_leftovers import BLACK, WHITE, Leftovers
from .dual_meta_regions import MetaRegions
from .dual_refusals import NoRecords
from .fixed import EndContainer, GetDC, Restore, StrokeFillPath
from .gdi_records import GdiRecords
from .graphics import Graphics
from .image_geometry import Extent, bounding_box, pixels_around, reaches, source_to_world
from .image_records import destination
from .images import MetafileImage
from .interpreter import comment_data
from .metafile_bitmap import MetafileBitmap, with_margin
from .metafile_images import own_extent, place
from .nesting import Placement
from .pixels import StoredPixels
from .placement import Rect, gdi_rectangle
from .player import Player, play_steps
from .records import Record
from .shared_records import no_operation, rounded, true_type_stock_font
from .single import Matrix, pixel_edge
from .state import State
from .system import SetTSClip, SetTSGraphics
from .validation import NO_OBJECT, file_header
from .wmf_picture import play_placeable
from .wmf_records import WmfRecords
from .writer import DRAWING

# Those that GDI resets before it plays a file on another one's device context.
RESET_OBJECTS = WHITE_BRUSH, BLACK_PEN, DEVICE_DEFAULT_FONT
PALETTERGB = 0x02000000  # Black.
FONT = true_type_stock_font(SYSTEM_FONT)
# A LOGCOLORSPACE has its kind and its file at these places. GDI writes the file that it takes for sRGB.
COLOR_SPACE_KIND, COLOR_SPACE_FILE = slice(12, 16), 68
SRGB = b"BGRs"
SRGB_FILE = "C:\\Windows\\system32\\spool\\drivers\\color\\sRGB Color Space Profile.icm"

THINNEST = 2  # GDI has no transform to a rectangle of a single pixel, and would play a metafile at its own size.

# What a program's calls change that GDI+ does not notice when it draws after them, with the calls that undo it.
UNDONE = {
    "begin_path": ("abort_path",),
    "set_text_color": ("set_text_color", BLACK),
    "set_background_color": ("set_background_color", WHITE),
    "set_rop2": ("set_rop2", R2_COPYPEN),
    "set_color_adjustment": ("set_color_adjustment",),
    "set_text_justification": ("set_text_justification", 0, 0),
}
CLIP_CALLS = {
    "select_clip_region",
    "ext_select_clip_region",
    "select_clip_path",
    "offset_clip_region",
    "intersect_clip_rect",
    "exclude_clip_rect",
}


def _instead(gone: Handle, selected: dict[str, Handle | None], other: Handle | None) -> dict[str, Handle | None]:
    return {kind: other if handle == gone else handle for kind, handle in selected.items()}


def unknown(what: str) -> UnsupportedOperation:
    return NoRecords(f"a metafile {what} drawn as an image")


def with_file(record: CreateColorSpace | CreateColorSpaceW) -> CreateColorSpace | CreateColorSpaceW:
    """The colour space with the file that Windows has for it, which is known for sRGB without a file."""
    space = record.color_space
    if space[COLOR_SPACE_KIND] != SRGB or any(space[COLOR_SPACE_FILE:]):
        raise unknown("with a colour space other than sRGB")
    name = SRGB_FILE.encode("utf-16-le" if isinstance(record, CreateColorSpaceW) else "ascii")
    return replace(record, color_space=space[:COLOR_SPACE_FILE] + name.ljust(len(space) - COLOR_SPACE_FILE, b"\0"))


class _Replayed:
    """What the records of either format have in common when GDI+ plays them on a metafile."""

    own_stretch_mode = False
    as_windows = True
    given = 0xFFFFFF, 0  # The background and text colour that the DC has.

    def background_color(self, index, record):
        record = super().background_color(index, record)
        self.given = record.color, self.given[1]
        return record

    def text_color(self, index, record):
        record = super().text_color(index, record)
        self.given = self.given[0], record.color
        return record

    @contextmanager
    def recorded_colors(self, index, kind):
        self._colors(index, kind, self.background, self.foreground)
        try:
            yield
        finally:
            self._colors(index, kind, *self.given)

    def _scaled_dib(self, record, dib, source, flips, size) -> Dib | None:
        """GDI repeats the pixels of a bitmap that it enlarges, where GDI+ blends them. A smaller one keeps them all."""
        if size[0] <= LARGE * abs(source[2]) and size[1] <= LARGE * abs(source[3]):
            return None
        return super()._scaled_dib(record, dib, source, flips, size)

    def _colors(self, index, kind, background, foreground) -> None:
        self.invoke(index, kind, "set_background_color", {"color": background})
        self.invoke(index, kind, "set_text_color", {"color": foreground})


WITH_BITMAPS = BitBlt, StretchBlt, MaskBlt, PlgBlt, AlphaBlend, TransparentBlt


def without_pixels(record) -> bool:
    """Whether the bitmap of a record has no row or no column. GDI draws nothing of it, but writes a black pixel."""
    header = DIBHeader.read(record.bitmap_info)
    return record.bitmap_size > 0 and not (header.width and header.height)


class _Records(_Replayed, GdiRecords):
    """An EMF whose records GDI writes into the file that is being made, also those outside the clip.

    In the files of Windows they are as they were. By default what GDI+ makes of them is
    written, where GDI would draw something else.
    """

    parent_rounding = staticmethod(float32_down)  # GDI does this for a metafile where it does the rest.

    def __init__(
        self,
        metafile: Metafile,
        recorder: Recorder,
        rect: Rect,
        limits: Limits,
        outer: "_Records | None" = None,
        *,
        as_windows: bool = False,
        interpolation: int = dib_scaling.LEFT_TO_GDI,
    ):
        self.as_windows = as_windows
        parent = outer and outer.transform.fit
        super().__init__(
            metafile,
            recorder,
            strict=True,
            limits=limits,
            rect=rect,
            parent=parent,
            interpolation=interpolation,
        )
        self.origin = rect[:2]
        if parent is not None:
            self.origin = Mapping.pixels(graphics_mode=GM_ADVANCED, world=parent).device_point(*rect[:2])
        # The pen, the brush and the font, if a record selects one. None for one that is deleted since.
        self.selected: dict[str, Handle | None] = {}
        self.changed: frozenset[str] = frozenset()  # By which calls, of those that ``undo`` knows.
        self.saved: list[tuple[dict[str, Handle | None], frozenset[str]]] = []
        self.regions: MetaRegions | None = None  # If the meta regions of the programs are to be left out.
        self.left = 0  # How many saved states the end still finds.
        self.creations: dict[Handle, tuple[str, dict]] = {}  # The calls that made the objects.
        self.failed = False  # Whether a record has ended the playback, after which Windows does not end the group.

    def leave_meta_regions_out(self) -> None:
        """Let what follows the programs undo their whole clip."""
        if MetaRegions.among(self.metafile):
            self.regions = MetaRegions(self.metafile, self.backend, self.limits, self.transform.fit)

    def on_device(self, rect: Rect) -> Rect:
        """Where the pixels ``rect`` of this metafile are, for a WMF, whose viewport the transform would scale."""
        fit = self.transform.fit
        if fit[1] or fit[2]:
            raise unknown("that is a WMF in a turned one")
        place = Mapping.pixels(graphics_mode=GM_ADVANCED, world=fit)
        return (*place.device_point(*rect[:2]), *place.device_point(*rect[2:]))

    def invoke(self, index, kind, name, arguments, *, fails=False):
        done, result = super().invoke(index, kind, name, arguments, fails=fails)
        if not done:
            return done, result
        if name == "select_object":
            self.selected = self.selected | {arguments["handle"].kind: arguments["handle"]}
        elif isinstance(result, Handle) and name != "get_stock_object":
            self.creations[result] = name, arguments
        elif name == "delete_object":
            gone = arguments["handle"]
            again = self._again(gone) if self.as_windows else None
            self.selected = _instead(gone, self.selected, again)
            self.saved = [(_instead(gone, selected, again), changed) for selected, changed in self.saved]
        elif name == "save_dc":
            self.saved.append((self.selected, self.changed))
        elif name == "restore_dc":
            self.selected, self.changed = self.saved[arguments["saved_dc"]]
            del self.saved[arguments["saved_dc"] :]
        elif name in ("end_path", "abort_path"):
            self.changed -= {"begin_path"}
        elif name in CLIP_CALLS:
            self.changed |= {"clip"}
        elif name in UNDONE or name == "set_brush_origin":
            self.changed |= {name}
        return done, result

    def _again(self, deleted: Handle) -> Handle | None:
        """Another object like one that is deleted while it is selected. GDI+ puts that back after a drawing."""
        creation = self.creations.pop(deleted, None)
        chosen = [self.selected, *(selected for selected, _ in self.saved)]
        if creation is None or not any(deleted in selected.values() for selected in chosen):
            return None
        name, arguments = creation
        again = getattr(self.backend, name)(**arguments)
        self.creations[again] = creation
        return again

    def undo(self) -> None:
        """Take back what the program has changed, which GDI+ does not notice when it draws after that."""
        gdi, changed = self.backend, self.changed
        if self.transform.device != self.transform.fit:
            gdi.set_world_transform(*self.transform.fit)
        if "set_brush_origin" in changed:
            gdi.set_brush_origin(*self.origin)
        if "clip" in changed:
            gdi.ext_select_clip_region(None, RGN_COPY)
        for name, (undo, *arguments) in UNDONE.items():
            if name in changed:
                getattr(gdi, undo)(*arguments)

    def begin(self) -> bool:
        gdi = self.backend
        gdi.set_graphics_mode(GM_ADVANCED)
        gdi.set_layout(0)
        gdi.set_meta_region()
        for stock in RESET_OBJECTS:
            gdi.select_object(self.lookup(-1, RecordType.HEADER, STOCK_OBJECT | stock))
        gdi.set_background_color(0xFFFFFF)
        gdi.set_text_color(0)
        gdi.set_background_mode(OPAQUE)
        gdi.set_polygon_fill_mode(ALTERNATE)
        gdi.set_rop2(R2_COPYPEN)
        gdi.set_stretch_mode(BLACKONWHITE)
        gdi.set_text_alignment(0)
        gdi.set_brush_origin(0, 0)
        gdi.set_miter_limit(10)
        gdi.move_to(0, 0)
        self.set_transform(-1, RecordType.HEADER)
        if not self.as_windows:
            self.cull = culling_box(frame_pixels(self.metafile.header), self.metafile.header)
        return True

    @contextmanager
    def around(self) -> Iterator[None]:
        """What comes before and after the records, or what GDI+ draws instead of them."""
        gdi = self.backend
        gdi.save_dc()
        gdi.save_dc()
        self.begin()
        gdi.set_layout(0)
        gdi.set_brush_origin(*self.origin)
        self.font = gdi.create_font(FONT)
        gdi.select_object(self.font)
        box = (max(-(2**31), min(edge, 2**31 - 1)) for edge in frame_pixels(self.metafile.header))
        name = (self.metafile.header.description or "").encode("utf-16-le", "surrogatepass")
        begin = struct.pack("<II4iI", CommentIdentifier.PUBLIC, PublicComment.BEGINGROUP, *box, len(name) // 2)
        gdi.gdi_comment(begin + name)
        gdi.replaying, gdi.marks_pens = True, self.as_windows
        yield
        gdi.replaying = gdi.marks_pens = False
        if not self.failed:
            gdi.gdi_comment(struct.pack("<II", CommentIdentifier.PUBLIC, PublicComment.ENDGROUP))
        gdi.restore_dc(-1)
        for handle in self.slots:
            if isinstance(handle, Handle):
                gdi.delete_object(handle)
        gdi.restore_dc(-1 - self.left)
        gdi.select_object(gdi.get_stock_object(SYSTEM_FONT))
        gdi.delete_object(self.font)

    def set_palette_entries(self, index, record):
        """GDI+ never selects a palette, so the file has none. GDI writes what fails with an object of the file."""
        super().set_palette_entries(index, record)
        target = self.slots[record.object_index] if 0 < record.object_index < len(self.slots) else None
        if isinstance(target, Handle) and target.kind != "palette":
            self.backend.set_entries_of(target, PaletteUpdate(record.start, record.entries))

    def resize_palette(self, index, record):
        """This has no record in the file either, so it returns none."""
        super().resize_palette(index, record)

    def create_pen(self, index, record):
        """The wide ones of GDI+ have dashes, and one inside the frame is as wide around a polygon."""
        wide = not self.cosmetic(record.width)
        dashed = PS_SOLID < record.style < PS_NULL and (wide or record.width > 1)
        if not self.as_windows and (dashed or wide and record.style == PS_INSIDEFRAME):
            return super().create_pen(index, record)
        return self.recolored(index, record)

    def ext_create_pen(self, index, record):
        if record.brush_style == BS_NULL and 0 < record.object_index < len(self.slots):
            # A cosmetic pen is not made at all.
            pen = self.backend.get_stock_object(NULL_PEN) if record.style & PS_GEOMETRIC else None
            self.slots[record.object_index] = pen
            return None
        return self.recolored(index, record) if record.brush_style in (BS_SOLID, BS_HATCHED) else record

    def create_pattern_brush(self, index, record):
        dib = read_packed_dib(record) if 0 < record.object_index < len(self.slots) else None
        if record.usage == DIB_PAL_INDICES and dib is not None and dib.fields.depth in (16, 32):
            if self.as_windows:  # No brush is made, so the one before stays selected.
                self.slots[record.object_index] = None
                return None
            if dib.fields.depth == 16:  # It draws nothing.
                self.slots[record.object_index] = self.backend.get_stock_object(NULL_BRUSH)
                return None
            return replace(record, usage=DIB_RGB_COLORS)
        return super().create_pattern_brush(index, record)

    def rectangle(self, index, record):
        return record if self.as_windows else super().rectangle(index, record)

    def _stretch_dib(self, index, record, dib, source):
        self.invoke(index, record.kind, "set_stretch_mode", {"mode": COLORONCOLOR})
        super()._stretch_dib(index, record, dib, source)

    def flood_fill(self, index, kind, record):
        """The seed is where the record says, but under the transform of the whole picture."""
        self.invoke(index, kind, "save_dc", {})
        self.set_transform(index, kind, self.transform.fit)
        left, top, right, bottom = frame_pixels(self.metafile.header)
        self.invoke(
            index, kind, "intersect_clip_rect", {"left": left, "top": top, "right": right + 1, "bottom": bottom + 1}
        )
        self._flood(index, kind, record)
        self.invoke(index, kind, "restore_dc", {"saved_dc": -1})

    def translate(self, record):
        """SetDIBitsToDevice stretches the lines that the record has, counted from the first of them."""
        if not isinstance(record, SetDIBitsToDevice) or not is_device_header(record.bitmap_info):
            return super().translate(record)
        info, bits = record.bitmap_info, record.bits
        header = DIBHeader.read(info)
        if not header.height and not self.as_windows:  # It has the lines of the record, from the top.
            header = header._replace(height=-record.start_scan - record.scan_count)
        if not header.height or not record.scan_count:
            return super().translate(record)
        rows, most = record.scan_count, header.height + 4 - record.start_scan
        if rows > most and header.height > 0:
            whole = record.src_y == 0 and record.src_height == header.height
            if record.src_x == 0 or record.src_width >= header.width:
                if record.src_x or record.src_width != header.width or not whole or most <= 0:
                    raise unknown("with SetDIBitsToDevice for part of a bitmap with more lines than it has")
                rows = most
        if header.compression not in RUNS:
            bits = bits[: row_bytes(header.width, header.depth) * rows]
        info = with_fields(info, height=rows if header.height > 0 else -rows, image_size=len(bits))
        size = {"width": record.src_width, "height": record.src_height}
        arguments = {"x": record.x, "y": record.y} | size
        arguments |= {"src_x": record.src_x, "src_y": record.src_y - record.start_scan}
        arguments |= {f"src_{name}": value for name, value in size.items()}
        arguments |= {"rop": SRCCOPY, "color_usage": record.usage, "source": BitmapData("dib", info + bits)}
        return [("stretch_dib", arguments)]

    def play_record(self, index, record):
        stays, regions = (True, ()) if self.regions is None else self.regions.after(index, record)
        goes_on = not stays or self._play_record(index, record)
        for mode, region in regions:
            self.with_region(index, record_type(record), region, "ext_select_clip_region", {"mode": mode})
        return goes_on

    def _play_record(self, index, record):
        if not self.as_windows and isinstance(record, WITH_BITMAPS) and without_pixels(record):
            return True
        if (
            isinstance(record, ModifyWorldTransform)
            and record.mode == MWT_LEFTMULTIPLY
            and self.transform.apply(record)
        ):
            fields = ("m11", "m12", "m21", "m22", "dx", "dy", "mode")
            arguments = {field: getattr(record, field) for field in fields}
            self.invoke(index, record.kind, "modify_world_transform", arguments)
            return True
        if isinstance(record, Comment):
            # A metafile keeps them all, except EMF+.
            if not record.data.startswith(b"EMF+"):
                self.invoke(index, record.kind, "gdi_comment", {"data": record.data})
            return True
        if isinstance(record, CreateColorSpace | CreateColorSpaceW):
            record = with_file(record)
        if isinstance(record, ExtFloodFill):
            self.flood_fill(index, record.kind, record)
            return True
        return super().play_record(index, record)

    def play(self) -> bool:
        """Whether no record has ended the playback before the last one."""
        for index, record in enumerate(self.metafile.records):
            if not self.play_record(index, record):
                self.failed = record_type(record) != RecordType.EOF
                break
        if self.levels:
            self.backend.restore_dc(-len(self.levels))
        return not self.failed


class _WmfRecords(_Replayed, WmfRecords):
    """A placeable WMF whose records GDI+ hands to GDI one by one."""

    def __init__(
        self,
        metafile: wmf.Metafile,
        recorder: Recorder,
        limits: Limits,
        outer: _Records | None = None,
        *,
        as_windows: bool = False,
        interpolation: int = dib_scaling.LEFT_TO_GDI,
        **place,
    ):
        self.outer, self.as_windows = outer, as_windows
        super().__init__(metafile, recorder, strict=True, limits=limits, interpolation=interpolation, **place)

    def create_brush(self, index, record):
        brush = super().create_brush(index, record)
        return replace(brush, color=PALETTERGB) if brush.style != record.style else brush

    def create_pattern_brush(self, index, record):
        brush = super().create_pattern_brush(index, record)
        return brush if brush is record else replace(brush, color=PALETTERGB)

    def stretch_dib(self, index, record):
        """With palette-index colours GDI gets RGB ones, but reads them as if they were the indices."""
        if no_operation(record.rop):
            return None
        data = record.source.data
        dib = read_wmf_dib(data, record.color_usage)[0] if len(data) >= 40 else None
        if not uses_source(record.rop) or dib is None or (resolved := self.resolve_palette(dib)) is dib:
            return super().stretch_dib(index, record)
        source = BitmapData("dib", dib.header + resolved.table + dib.bits)
        arguments = {name: getattr(record, name) for name in ("x", "y", "width", "height", "rop", "color_usage")}
        arguments |= {name: getattr(record, name) for name in ("src_x", "src_y", "src_width", "src_height")}
        self.invoke(index, record.kind, "stretch_dib", arguments | {"source": source})
        return None

    def _draw_dib(self, index, record, dib, source):
        """The part of the bitmap is what the record says, wherever that ends."""
        if isinstance(record, StretchDib):
            self._stretch_dib(index, record, dib, source)
        elif not self.as_windows or dib.fields.depth == 1 and record.rop != SRCCOPY:
            super()._draw_dib(index, record, dib, source)
        elif source[2] and source[3]:
            if dib.fields.height < 0:
                source = source[0], source[1] - 2 * dib.fields.height, *source[2:]
            self._stretch_dib(index, record, self.resolve_palette(dib), source)

    def _device_points(self, *points):
        return [self.backend.mapping.device_point(*point) for point in points]

    def select_stock(self, *objects: int) -> None:
        for stock in objects:
            self.backend.select_object(self.backend.get_stock_object(stock))

    def play(self) -> bool:
        """Whether no record has ended the playback before the last one."""
        for index, record in enumerate(self.metafile.records):
            if not self.play_record(index, record):
                return getattr(record, "kind", None) == wmf.RecordType.EOF
        return True

    def record(self) -> None:
        gdi = self.backend
        gdi.set_graphics_mode(GM_COMPATIBLE)  # Also under the transform of a metafile around it.
        (left, top, width, height), (x, y, across, down) = self.bounds, self.target
        gdi.set_map_mode(MM_ANISOTROPIC)
        gdi.set_window_origin(left, top)
        gdi.set_window_extent(width, height)
        gdi.set_viewport_origin(x, y)
        gdi.set_viewport_extent(across, down)
        gdi.save_dc()
        self.select_stock(BLACK_PEN, WHITE_BRUSH)
        gdi.set_text_alignment(0)
        gdi.set_text_color(0)
        gdi.set_background_color(0xFFFFFF)
        gdi.set_rop2(R2_COPYPEN)
        font = gdi.create_font(FONT)
        gdi.select_object(font)
        gdi.replaying = True
        self.play()
        gdi.replaying = False
        self.select_stock(BLACK_PEN, WHITE_BRUSH)
        gdi.select_palette(gdi.get_stock_object(DEFAULT_PALETTE))
        gdi.select_object(self.outer.font if self.outer else gdi.get_stock_object(SYSTEM_FONT))
        gdi.ext_select_clip_region(None, RGN_COPY)
        for handle in self.slots:
            if isinstance(handle, Handle):
                gdi.delete_object(handle)
        self.select_stock(WHITE_BRUSH, BLACK_PEN)
        gdi.restore_dc(-1 - len(self.levels))
        self.select_stock(SYSTEM_FONT)
        gdi.delete_object(font)


@dataclass(frozen=True)
class KeptBitmap(MetafileBitmap):
    """A bitmap that GDI records are played on. What they draw is kept for the file that is being made."""

    kept: list[bytes] = field(default_factory=list)

    def draw(self, graphics: Graphics, context: RasterContext, state: State) -> None:
        self.kept.append(graphics.taken(context))

    def take(self, clip: Clipping, interpolation: int) -> "DrawnBitmap":
        width, height = self.size
        pixels = StoredPixels(width, height, 4 * width, self.kept.pop(), lambda row, _: row)
        source = -1.0, -1.0, width + 2.0, height + 2.0  # With a margin of nothing.
        record = DrawImage(NO_OBJECT, UnitType.PIXEL, source, tuple(with_margin(self.area, self.matrix)), image=0)
        state = State(Coordinates(world=self.matrix), clip=clip, interpolation=interpolation)
        return DrawnBitmap(pixels, record, state)


@dataclass(frozen=True)
class DrawnBitmap:
    """What GDI records of a metafile have drawn on a bitmap, to be drawn as an image."""

    pixels: StoredPixels
    record: DrawImage
    state: State


def mirrored_pixels(source: StoredPixels, *, across: bool, down: bool) -> StoredPixels:
    image = Image.frombytes("RGBA", (source.width, source.height), b"".join(map(source.row, range(source.height))))
    image = ImageOps.mirror(image) if across else image
    image = ImageOps.flip(image) if down else image
    return StoredPixels(source.width, source.height, 4 * source.width, image.tobytes(), lambda row, _: row)


def thick_enough(area: Extent, matrix: Matrix) -> Matrix:
    """The matrix, or one that makes the shorter sides of the area longer, so that GDI draws the metafile at all."""
    across = max(1, THINNEST / abs(hypot(matrix.m11, matrix.m12) * area.width))
    down = max(1, THINNEST / abs(hypot(matrix.m21, matrix.m22) * area.height))
    if across == down == 1:
        return matrix
    matrix = matrix.translated(area.x, area.y, append=False).scaled(across, down, append=False)
    return matrix.translated(-area.x, -area.y, append=False)


class Drawings(Player):
    """The EMF+ records of one, whose drawings are to be recorded."""

    def __init__(
        self,
        metafile: Metafile,
        graphics: Graphics,
        limits: Limits,
        clip: Clipping,
        coordinates: Coordinates,
        gdi: _Records,
        bitmap: KeptBitmap | None = None,
        surface: Box | None = None,
        pixels: Matrix | None = None,
    ):
        """GDI records play on ``bitmap`` if there is one. ``surface`` is the picture, if it has its own pixels.

        ``pixels`` takes those of the file that is being made to it. Records of a terminal server name them.
        """
        whole = Placement((0, 0, *bitmap.size), clip, bitmap=bitmap) if bitmap is not None else None
        super().__init__(metafile, graphics, strict=True, limits=limits, placement=whole)
        self.on_bitmap, self.gdi, self.surface, self.pixels = self.gdi, gdi, surface, pixels
        self.state = State(replace(coordinates, device=Device.of(self.header)), clip=clip.contain())
        self.started = False  # If the drawings have saved the device context.
        self._starts: list[bool] = []  # The same at each saved state.
        self.leftovers = Leftovers()  # Of its GDI records.

    def save(self, index: int, *, container: bool) -> None:
        super().save(index, container=container)
        self._starts.append(self.started)

    def play_emf_plus(self, index: int, record: Record) -> None:
        if self.pixels is not None and isinstance(record, SetTSClip):
            area = Area.rectangles(map(self._own_pixels, record.rects.rectangles))
            self.state = replace(self.state, clip=self.state.clip.limit(area))
            return
        super().play_emf_plus(index, record)
        if self.pixels is not None and isinstance(record, SetTSGraphics):
            coordinates = self.state.coordinates
            self.state = replace(self.state, coordinates=replace(coordinates, direct=coordinates.direct @ self.pixels))
        undone = self._starts[len(self.saved) :]
        del self._starts[len(self.saved) :]
        if len(undone) > 1:
            self.started = undone[-1]

    def _own_pixels(self, box: Box) -> Box:
        (left, top), (right, bottom) = self.pixels.transform((box[:2], box[2:]))
        return rounded(left), rounded(top), rounded(right), rounded(bottom)

    def drawings(self) -> Iterator[Record | DrawnBitmap]:
        """Those that draw, and GetDC, after which the GDI records play. ``state`` is what each is drawn in.

        And those that restore a state, after which GDI+ makes its font again.
        """
        clip, gdi = self.state.clip, self.gdi
        if self.bitmap is not None:
            gdi = self.on_bitmap
            gdi.begin()
        for index, record in enumerate(self.metafile.records):
            data = comment_data(record)
            if self.drawn and (data is not None or record_type(record) == RecordType.EOF):
                self.release_dc()
                yield self.bitmap.take(clip, self.state.interpolation)
            if data is None:
                self.drawn = self.lent and self.bitmap is not None
                if self.lent:
                    if not gdi.play_record(index, record):
                        if record_type(record) != RecordType.EOF:
                            raise unknown("whose playback fails")
                        break
                    self.leftovers = self.leftovers.after(record_type(record), record)
                continue
            for item in self.effective(index, data):
                if item.kind in DRAWING or isinstance(item, StrokeFillPath):
                    yield item
                    continue
                self.play_emf_plus(index, item)
                if isinstance(item, (GetDC, Restore, EndContainer)):
                    yield item
            if self.choosing and self.lent:
                yield GetDC()  # It counts though it does not play.
        self.gdi.left = len(self.gdi.levels)


def metafile_rows(record: DrawImage | DrawImagePoints, image: MetafileImage, player: Player, box: Box) -> Rows:
    """The pixels that EMF+ records draw of a metafile in a box, as those of an image.

    What shows through is what differs on black and white.
    """
    left, top, right, bottom = box
    size = right - left, bottom - top
    with player.graphics.geometry.activate():
        charge_canvas(size[0] * size[1])
    coordinates = player.state.coordinates
    coordinates = replace(coordinates, container=coordinates.container.translated(-left, -top, append=True))
    state = replace(player.state, coordinates=coordinates, clip=Clipping.within(Area((0, 0, *size))))
    pages = []
    for level in (0, 255):
        graphics = Graphics(*size, background=(level,) * 3, fonts=player.graphics.fonts, limits=player.limits)
        around = Player(player.metafile, graphics, strict=False, limits=player.limits)
        around.state = state
        play_steps(around.draw_metafile(0, record, image))
        if missing := around.omissions.result():
            raise unknown(f"of which something is missing ({missing[0].reason})")
        pages.append(graphics.image.convert("RGB").tobytes())
    rows = []
    for start in range(0, len(pages[0]), 3 * size[0]):
        on_black, on_white = (zip(*[iter(page[start : start + 3 * size[0]])] * 3, strict=True) for page in pages)
        rows.append(tuple(map(_between, on_black, on_white)))
    return rows


def _between(on_black: tuple[int, ...], on_white: tuple[int, ...]) -> int:
    alpha = 255 - max(0, *(high - low for low, high in zip(on_black, on_white, strict=True)))
    if not alpha:
        return 0
    red, green, blue = (min(255, (255 * level + alpha // 2) // alpha) for level in on_black)
    return alpha << 24 | red << 16 | green << 8 | blue


class DualMetafile:
    """A metafile in a dual file at the place where a record draws it."""

    def __init__(
        self,
        record: DrawImage | DrawImagePoints,
        image: MetafileImage,
        state: State,
        graphics: Graphics,
        limits: Limits,
        outer: _Records | None = None,
        *,
        as_windows: bool = False,
    ):
        """``outer`` has the records of the metafile that the record is in, if it is in one.

        Windows gives GDI all of a metafile of which only a part is drawn, and nothing that hides the rest.
        One that shows nothing has no records here. It is not known if Windows writes any.
        """
        self.outer, self.as_windows = outer, as_windows
        if compressed.accepts(image.data):
            raise unknown("that is compressed")
        try:
            self.metafile, self.wmf = image.metafile(limits), image.metafile_type == MetafileType.WMF_PLACEABLE
        except ResourceLimitError:
            raise
        except FormatError as error:
            raise unknown(f"that is damaged ({error})") from error
        if not self.wmf and self.metafile.header.empty:
            self._hide("without anything in it")
            return
        bounds, dpi = own_extent(image, self.metafile)
        # GDI+ writes this transform down, as if the program had multiplied it.
        area, self.matrix = source_to_world(record.source, destination(record), record.unit, dpi)
        self.clip, box = state.clip, bounding_box(self.matrix @ state.coordinates.matrix, area)
        self.box = pixels_around(box)
        self.shown = reaches(box, self.clip.area.box) and self.clip.area.overlaps(self.box)
        if not self.shown:
            return
        where = place(area, self.matrix, bounds, state.coordinates, state.clip, by_record=self.wmf, hidden=True)
        if where is None:
            self._hide("of which nothing shows")
            return
        self.emf_plus = not self.wmf and file_header(self.metafile) is not None
        self.turned = where.world is not None or where.bitmap is not None
        if (self.emf_plus or area != bounds or not self.turned) and not as_windows:
            self.clip = where.clip
        if self.turned and not self.emf_plus and where.clip.area.empty:  # Only its bounding box is in the clip.
            self._hide("of which nothing shows")
            return
        self.bitmap = None
        if self.turned:
            # A turned one that GDI would play as it is needs a bitmap here, too.
            part, matrix = where.bitmap.area if where.bitmap else area, where.world or where.bitmap.matrix
            self.bitmap = KeptBitmap.of(part, matrix if as_windows else thick_enough(part, matrix))
            if self.bitmap is None:
                raise unknown("thinner than a pixel")
        elif not self.wmf and not as_windows:
            left, top, right, bottom = self._as_drawn(where, bounds) if self.emf_plus else where.rect
            where = replace(where, rect=(left, top, max(right, left + THINNEST), max(bottom, top + THINNEST)))
        self.where, self.graphics, self.limits, self.area = where, graphics, limits, area
        self.surface = pixels_around(bounds)
        self.interpolation = state.interpolation

    @staticmethod
    def _as_drawn(where: Placement, bounds: Extent) -> Rect:
        """The rectangle of the EMF+ drawing, which lacks one unit of the page. Windows gives GDI all of it."""
        corners = (bounds.x, bounds.y), (bounds.right - 1, bounds.bottom - 1)  # The last pixel is where it was.
        (left, top), (right, bottom) = where.coordinates.container.transform(corners)
        return pixel_edge(left), pixel_edge(top), pixel_edge(right + 1), pixel_edge(bottom + 1)

    def _hide(self, what: str) -> None:
        if self.as_windows:
            raise unknown(what)
        self.shown = False

    def drawn(self) -> DrawnBitmap:
        """What one without EMF+ records draws on a bitmap."""
        where = replace(self.where, rect=(0, 0, *self.bitmap.size), world=None, bitmap=self.bitmap)
        options = {"strict": True, "limits": self.limits, "placement": where}
        if self.wmf:
            play_placeable(self.metafile, self.graphics, bounds=tuple(map(rounded, self.area)), **options)
        else:
            Player(self.metafile, self.graphics, **options).run()
        return self.bitmap.take(self.clip, self.interpolation)

    def played(self) -> bool:
        """Whether GDI+ plays all of one without EMF+ records. It draws no bitmap of another one."""
        gdi = Recorder(fonts=self.graphics.fonts)
        if self.wmf:
            bounds = tuple(map(rounded, self.area))
            records = _WmfRecords(self.metafile, gdi, self.limits, rect=self.where.rect, bounds=bounds)
        else:
            records = _Records(self.metafile, gdi, gdi_rectangle((0, 0, *self.bitmap.size)), self.limits)
        try:
            return records.play()
        except UnsupportedOperation:
            return True  # What has no records yet can still be drawn.

    @property
    def clipped(self) -> bool:
        return not self.clip.area.unlimited

    def record(
        self,
        recorder: Recorder,
        draw: Callable[[Iterable[Record], Drawings], tuple[int, Handle | None]],
        limit: Callable[[Area, Shape | None], None],
    ) -> None:
        """Record it on a device context that is saved. ``draw`` gets its EMF+ drawings, and ``limit`` its clip.

        The drawings leave other states saved, unless none of them shows.
        """
        saves, font = 0, None
        if not self.emf_plus:
            recorder.save_dc()
            recorder.set_icm_mode(1)
        if self.clipped:
            recorder.save_dc()
            limit(self.clip.area, None if self.emf_plus else self.clip.shape)
            recorder.set_meta_region()
        mode = {"as_windows": self.as_windows}
        if not self.as_windows:
            mode["interpolation"] = self.interpolation
        if self.wmf:
            bounds, rect = tuple(map(rounded, self.area)), self.where.rect
            if self.outer and not self.as_windows:
                rect = self.outer.on_device(rect)
                recorder.set_world_transform(1, 0, 0, 1, 0, 0)
            _WmfRecords(self.metafile, recorder, self.limits, self.outer, rect=rect, bounds=bounds, **mode).record()
            if self.clipped:
                recorder.restore_dc(-1)
            recorder.restore_dc(-1)
            return
        records = _Records(self.metafile, recorder, gdi_rectangle(self.where.rect), self.limits, self.outer, **mode)
        if self.turned:
            records.font = recorder.get_stock_object(SYSTEM_FONT)
            within = Drawings(
                self.metafile, self.graphics, self.limits, self.clip, self.where.coordinates, records, self.bitmap
            )
            saves, font = draw(within.drawings(), within)
            if saves or self.clipped:
                recorder.restore_dc(-(saves or 1))
            recorder.restore_dc(-2 if saves and self.clipped else -1)
            if font is not None:
                recorder.delete_object(font)
            return
        with records.around():
            if self.emf_plus:
                # They are drawn as if the metafile began at the origin. In the files of Windows they are within the
                # clip, wherever that goes there, though GDI has that already.
                around = self.outer and self.outer.transform.fit
                clip = self.clip if self.as_windows else self.clip.nested(records.transform.fit, around)
                pixels = None if self.as_windows else Matrix(*records.transform.fit).inverse()
                options = {"surface": self.surface, "pixels": pixels}
                if not self.as_windows:
                    records.leave_meta_regions_out()
                within = Drawings(self.metafile, self.graphics, self.limits, clip, Coordinates(), records, **options)
                saves, font = draw(within.drawings(), within)
            else:
                records.play()
        if self.clipped:
            recorder.restore_dc(-1)
        recorder.restore_dc(-1 - saves)
        if font is not None:
            recorder.delete_object(font)
