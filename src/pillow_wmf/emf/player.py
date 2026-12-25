"""Translate EMF records to backend calls without rasterizing or decoding text.

Playback follows PlayEnhMetaFile: the backend is put in GM_ADVANCED, and the
metafile's mapping records become one world transform that also fits the
picture frame to the target rectangle (see ``transform``). Other records
translate only where their meaning matches an existing GDI call; the rest
are reported as omissions, so a caller can tell a complete rendering from a
partial one. Comments never draw; EMF+ drawing is reported only when a file
has no GDI fallback for it. What draws nothing goes to a backend that
``keeps_undrawn``, the recorder of an EMF, and is reported if it can't.
"""

import struct
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache

from ..binary import FormatError, Limits, ResourceLimitError
from ..clip import outline_region, region_outlines
from ..constants import ALTERNATE, BLACKONWHITE, GM_ADVANCED, OPAQUE, R2_COPYPEN, RGN_COPY, STOCK_OBJECT
from ..gdi import GDI, Handle, UnsupportedOperation
from ..limits import (
    MAX_EMBEDDED_BYTES,
    METAFILE_BYTE_WORK,
    METAFILE_RECORD_WORK,
    METAFILE_WORK,
    PLAYER_BYTES,
    SLOT_BYTES,
)
from ..mapping import IDENTITY_TRANSFORM, Mapping
from ..mapping import fixed as to_fixed
from ..numeric import float32, int32, wrapped_pixel
from ..objects import PaletteUpdate, PlayedSource, RegionGeometry, RegionOutline
from ..playback import DrawingError, Omissions, PlaybackError, Player, SaveLevels
from ..playback import Omission as Omission
from ..signatures import EMF_SIGNATURE
from . import bitmaps, fixed, system, variable
from .calls import TRANSLATIONS, calls_of
from .constants import CREATION_TYPES, CommentIdentifier, PublicComment, RecordType, public_comment
from .dib import DEFAULT_MEMORY_BITMAP
from .file import VERSION, Metafile
from .objects import region_rectangles
from .plus_header import plus_header
from .records import UnknownRecord, interpret_record, record_type
from .transform import PlaybackTransform, frame_pixels, natural_size
from .validation import accepted

CS_ENABLE = 1
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)

# Records with no effect on a bitmap DC's output, established against native
# references: colour management, font linking, OpenGL and escapes. Windows
# records what a program draws with OpenGL but plays none of it, so nothing
# counts as missing here. ``render`` gives a warning of it.
#
# A backend that ``keeps_undrawn`` gets the calls of some. These have none that
# Windows records again when it plays them.
UNKEPT_RECORDS = (
    fixed.ForceUFIMapping,
    system.ColorMatchToTargetW,
    system.SetLinkedUFIs,
    system.GlsRecord,
    system.GlsBoundedRecord,
    system.PixelFormat,
    system.DrawEscape,
    system.ExtEscape,
)

# The records that paint a region of their own.
REGION_CALLS = {
    variable.FillRgn: "fill_region",
    variable.FrameRgn: "frame_region",
    variable.InvertRgn: "invert_region",
    variable.PaintRgn: "paint_region",
}
# Records native playback skips when their bounds miss the clip box it reads
# before the first record.
CULLED_RECORDS = (
    bitmaps.AlphaBlend,
    bitmaps.BitBlt,
    bitmaps.MaskBlt,
    bitmaps.PlgBlt,
    bitmaps.SetDIBitsToDevice,
    bitmaps.StretchBlt,
    bitmaps.StretchDIBits,
    bitmaps.TransparentBlt,
    *REGION_CALLS,
)
# The reference display's resolution in pixels per millimetre.
REFERENCE_DENSITY = (float32(1024 / 271), float32(768 / 203))
AD_COUNTERCLOCKWISE = 1
# The stock objects native playback selects before the first record: the white
# brush, black pen, device default font and default palette.
RESET_OBJECTS = ((0, "select_object"), (7, "select_object"), (14, "select_object"), (15, "select_palette"))
# Attributes it resets after that.
RESET_ATTRIBUTES = (
    ("set_background_color", {"color": 0xFFFFFF}),
    ("set_text_color", {"color": 0}),
    ("set_text_character_extra", {"extra": 0}),
    ("set_background_mode", {"mode": OPAQUE}),
    ("set_polygon_fill_mode", {"mode": ALTERNATE}),
    ("set_rop2", {"mode": R2_COPYPEN}),
    ("set_stretch_mode", {"mode": BLACKONWHITE}),
    ("set_text_alignment", {"alignment": 0}),
    ("set_mapper_flags", {"flags": 0}),
    ("set_brush_origin", {"x": 0, "y": 0}),
    ("set_miter_limit", {"limit": 10.0}),
    ("set_text_justification", {"break_count": 0, "break_extra": 0}),
    ("set_arc_direction", {"direction": AD_COUNTERCLOCKWISE}),
    ("move_to", {"x": 0, "y": 0}),
)


def record_bounds(record):
    if isinstance(record, variable.RegionRecord):
        return record.bounds
    return record.bounds_left, record.bounds_top, record.bounds_right, record.bounds_bottom


def culling_box(box, header):
    """The clip box, ordered, widened by the margin native playback allows for rounding.

    Each axis widens by one logical unit, or by one more than the whole
    number of reference-display pixels per metafile device pixel when the
    metafile's device is denser.
    """
    left, right = sorted(box[0::2])
    top, bottom = sorted(box[1::2])
    margins = []
    for axis in range(2):
        density = float32(float32(header.device[axis]) / float32(header.millimetres[axis]))
        reference = REFERENCE_DENSITY[axis]
        margins.append(int(float32(density / reference)) + 1 if reference < density else 1)
    return left - margins[0], top - margins[1], right + margins[0], bottom + margins[1]


def culled(record, box) -> bool:
    """Whether a record's non-empty bounds lie wholly outside the culling box."""
    left, top, right, bottom = record_bounds(record)
    if right < left or bottom < top:
        return False
    return right < box[0] or box[2] < left or bottom < box[1] or box[3] < top


@lru_cache(maxsize=8)
def _region_mapping(fit) -> tuple[Mapping, Callable]:
    """The mapping of ExtCreateRegion's transform, and what gives 28.4 positions. It rounds the translation first."""
    mapping = Mapping.pixels(graphics_mode=GM_ADVANCED, world=(*fit[:4], 0.0, 0.0))
    dx, dy = (16 * to_fixed(offset / 16) for offset in fit[4:])
    return mapping, lambda points: [(x + dx, y + dy) for x, y in mapping.fixed_points(points)]


def fitted_rectangles(rectangles, fit):
    """Region rectangles are reference-device pixels; fit them like points. None if a corner is too far for that."""
    if tuple(fit) == IDENTITY_TRANSFORM:
        return rectangles
    mapping, positions = _region_mapping(fit)
    result = []
    for left, top, right, bottom in rectangles:
        corners = (left, top), (right, bottom)
        xs, ys = zip(*positions(corners), strict=True)
        if not mapping.converts(corners) or any(int32(value + 8) != value + 8 for value in (*xs, *ys)):
            return None
        xs, ys = sorted(map(wrapped_pixel, xs)), sorted(map(wrapped_pixel, ys))
        result.append((xs[0], ys[0], xs[1], ys[1]))
    return tuple(result)


def fitted_outlines(rectangles, fit) -> RegionOutline | None:
    """Region rectangles under a fit that turns, shears or moves them far: their outlines, filled like a polygon.

    Each corner goes to a whole pixel first. None if GDI cannot create the region.
    """
    mapping, positions = _region_mapping(fit)
    contours = []
    for loop in region_outlines(rectangles):
        calls = [loop] if mapping.converts(loop) else _converted_together(loop)
        contours.append([(16 * wrapped_pixel(x), 16 * wrapped_pixel(y)) for call in calls for x, y in positions(call)])
    region = outline_region(contours, loose=False)
    return region and RegionOutline(region)


def _converted_together(loop) -> list[list[tuple[int, int]]]:
    """The corners of an outline that GDI converts in one call.

    It starts with the two ends of the topmost side, each on its own. The ends
    of every other horizontal side come together.
    """
    sides = zip(range(len(loop)), loop, [*loop[1:], loop[0]], strict=True)
    _, _, first = min((y, min(x, end), index) for index, (x, y), (end, level) in sides if y == level)
    loop = loop[first:] + loop[:first]
    return [loop[:1], loop[1:2], *(loop[index : index + 2] for index in range(2, len(loop), 2))]


def emf_plus_only(metafile) -> bool:
    """Whether the file draws with EMF+ and gives GDI no fallback for it."""
    header = plus_header(metafile)
    return header is not None and not header.dual


# What the reason of an omission in an embedded metafile starts with, however deep that is.
EMBEDDED = "Embedded metafile: "
# And that of a note of what a recording lacks.
LOST = "Not kept in the recording: "


class EmbeddedOmissions(Omissions):
    """Those of a metafile in a comment. An error names the outermost comment, which is a record of the file given."""

    def __init__(self, outer: Omissions, index: int, kind: int):
        super().__init__(strict=outer.strict)
        self.place = outer.place if isinstance(outer, EmbeddedOmissions) else (outer, index, kind)

    def error(self, index: int, function: int, reason: str) -> UnsupportedOperation:
        outer, index, kind = self.place
        return outer.error(index, kind, EMBEDDED + reason)


def embedded_metafile(record: variable.Comment):
    """The output rectangle and EMF bytes of a GDIC multi-format comment, or None.

    The first format with the enhanced-metafile signature is used that needs
    no later version than 0x10000; offsets count from the start of the comment data.
    """
    data = record.data
    if len(data) < 28:
        return None
    identifier, kind, *output, count = struct.unpack_from("<II4iI", data)
    if identifier != CommentIdentifier.PUBLIC or kind != PublicComment.MULTIFORMATS:
        return None
    for index in range(min(count, (len(data) - 28) // 16)):
        signature, version, size, offset = struct.unpack_from("<4I", data, 28 + 16 * index)
        if signature == EMF_SIGNATURE and version <= VERSION and offset + size <= len(data):
            return tuple(output), data[offset : offset + size]
    return None


class Playback(Player):
    """One enhanced metafile playing into a DC, with the state that lasts between its records.

    ``run`` plays it as PlayEnhMetaFile does. A player that takes the records
    itself, as EnumEnhMetaFile callers do, calls ``begin`` and then
    ``play_record`` for those it wants played.
    """

    fit_rounding = staticmethod(float32)
    parent_rounding = staticmethod(float32)
    kept_bytes = 0  # What the embedded metafiles take that are being played, this one included.

    def __init__(
        self,
        metafile: Metafile,
        backend: GDI,
        *,
        strict: bool = False,
        limits: Limits | None = None,
        rect: tuple[int, int, int, int] | None = None,
        parent: tuple[float, float, float, float, float, float] | None = None,
    ):
        self.limits = limits if limits is not None else Limits()
        self.metafile = metafile
        self.plus_only = emf_plus_only(metafile)
        self.backend = backend
        self.strict = strict
        # Slot 0 refers to the metafile itself and is never an object.
        self.slots: list[object] = [None] * metafile.header.handle_count
        self.stock: dict[int, Handle] = {}
        self.omissions = Omissions(strict=strict)
        self.levels = SaveLevels()
        self.transform = PlaybackTransform(
            metafile.header,
            rect if rect is not None else (0, 0, *natural_size(metafile.header)),
            parent=parent,
            rounded=self.fit_rounding,
            combined=self.parent_rounding,
        )
        self.selected_palette = None  # None is the stock default palette the DC starts with.
        self.cull = None  # The culling box, once ``begin`` knows the clip.
        self.lost_plus = self.plus_only  # Whether it was said that EMF+ records are lost: once is enough.
        self.max_bitmap_pixels = backend.limits.max_bitmap_pixels

    def lookup(self, index, kind, object_index):
        """The backend object for a file reference, or None.

        A reference to nothing fails natively. An object that the backend could
        not create is reported as an omission; ``invoke`` does so for stock ones.
        """
        if object_index & STOCK_OBJECT:
            # EMF has no record to change the DC brush or pen colour, so those
            # stock objects keep their default colours.
            if object_index not in self.stock:
                ok, handle = self.invoke(index, kind, "get_stock_object", {"index": object_index & ~STOCK_OBJECT})
                if not ok:
                    return None
                self.stock[object_index] = handle
            return self.stock[object_index]
        handle = self.slots[object_index] if 0 < object_index < len(self.slots) else None
        if handle is self.UNAVAILABLE:
            self.omissions.omit(index, kind, "Object creation was unsupported")
            return None
        return handle

    def set_transform(self, index, kind, matrix=None):
        """Set the target's transform to ``matrix``, by default the one that the records so far make."""
        matrix = self.transform.device if matrix is None else matrix
        names = ("m11", "m12", "m21", "m22", "dx", "dy")
        self.invoke(index, kind, "set_world_transform", dict(zip(names, matrix, strict=True)))

    def play_embedded(self, index, kind, output, data):
        """Play a metafile that a comment holds, and in turn those within it.

        They can lie thousands deep, where playing each in a call of its own would be too much for Python's stack.
        """
        playing = [self.embedded(index, kind, output, data)]
        while playing:
            within = next(playing[-1], None)
            if within is None:
                playing.pop()
            else:
                playing.append(within)

    def embedded(self, index, kind, output, data):
        """Play a metafile that a comment holds, all but those within it, which are yielded as more of these."""
        self.backend.charge_work(METAFILE_WORK + METAFILE_BYTE_WORK * len(data))
        try:
            player = self.embedded_player(output, data)
        except ResourceLimitError:
            raise
        except (FormatError, PlaybackError) as error:
            self.omissions.omit(index, kind, f"{EMBEDDED}{error}")
            return
        if player is None:
            return
        del data
        player.omissions = EmbeddedOmissions(self.omissions, index, kind)
        self.backend.charge_work(METAFILE_RECORD_WORK * len(player.metafile.records))
        ok, saved = self.invoke(index, kind, "save_dc", {})
        if not ok:
            return
        try:
            yield from player.steps()
            for omission in player.omissions.result():  # If ``strict``, only notes.
                self.omissions.note(index, kind, EMBEDDED + omission.reason.removeprefix(EMBEDDED))
        except DrawingError:
            raise
        except PlaybackError as error:
            self.omissions.omit(index, kind, f"{EMBEDDED}{error}")
        # By its number: the embedded file may have left levels of its own open.
        self.invoke(index, kind, "restore_dc", {"saved_dc": saved})
        self.set_transform(index, kind)

    def embedded_player(self, output, data):
        """The player of a metafile that a comment holds, or None for one of which Windows draws nothing.

        PlayEnhMetaFile fails if the frame is reversed, as it is if nothing was drawn, and without a device size
        there is nothing to see. What is around it goes on.
        """
        metafile = Metafile.from_bytes(data, limits=self.limits, stop_at_invalid_size=True)
        header = metafile.header
        left, top, right, bottom = header.frame
        if right < left or bottom < top or any(value <= 0 for value in (*header.device, *header.millimetres)):
            return None
        kept = self.kept_bytes + PLAYER_BYTES + SLOT_BYTES * metafile.header.handle_count
        if kept > MAX_EMBEDDED_BYTES:
            raise ResourceLimitError("Embedded metafiles nest too deeply for the memory they may take")
        return self.nested(
            metafile,
            self.backend,
            strict=self.strict,
            limits=self.limits,
            rect=output,
            parent=self.transform.device,
            kept_bytes=kept,
        )

    def nested(self, metafile, backend, **options):
        return EmbeddedPlayback(metafile, backend, **options)

    def begin(self) -> bool:
        """Prepare the DC before the first record; False when nothing is visible, and so no record plays."""
        # Attributed to the header record, which native playback starts from.
        self.invoke(-1, RecordType.HEADER, "set_graphics_mode", {"mode": GM_ADVANCED})
        self.set_transform(-1, RecordType.HEADER)
        self.invoke(-1, RecordType.HEADER, "set_meta_region", {})
        for stock_index, name in RESET_OBJECTS:
            handle = self.lookup(-1, RecordType.HEADER, STOCK_OBJECT | stock_index)
            if handle is not None:
                self.invoke(-1, RecordType.HEADER, name, {"handle": handle})
        for name, arguments in RESET_ATTRIBUTES:
            self.invoke(-1, RecordType.HEADER, name, arguments)
        try:
            box = self.backend.get_clip_box()
        except UnsupportedOperation:
            return True
        if box is None:
            return False  # Nothing is visible; native playback plays no records.
        self.cull = culling_box(box, self.metafile.header)
        return True

    def play_record(self, index: int, record) -> bool:
        """Play one record; False where native playback ends."""
        kind = record_type(record)
        if kind == RecordType.EOF:
            return False
        if not accepted(record, self.transform.page.mode):
            return False  # Native playback stops here; earlier drawing remains.
        if isinstance(record, UnknownRecord):
            # Native playback ignores types it does not know, and fails valid
            # records whose contents it cannot use.
            given, record = record, interpret_record(kind, record.data)
            if record is None:
                if kind not in RecordType and not self.backend.copy_record(given):
                    self.lose(index, kind, f"a record of the unknown type {kind}")
                return True
        if self.cull is not None and isinstance(record, CULLED_RECORDS) and culled(record, self.cull):
            return True
        HANDLERS[type(record)](self, index, kind, record)
        return True

    # The methods that play a type of record, by ``HANDLERS``

    def lose(self, index, kind, what):
        """Say what a recording lacks. A picture that is only drawn lacks nothing."""
        if self.backend.keeps_undrawn:
            self.omissions.note(index, kind, LOST + what)

    def lose_record(self, index, kind, record):
        self.lose(index, kind, f"{RecordType(kind).name} record")

    def keep_calls(self, index, kind, record):
        if self.backend.keeps_undrawn:
            self.make_calls(index, kind, record)

    def keep_profile(self, index, kind, record):
        self.keep_calls(index, kind, record)
        if record.data:
            self.lose(index, kind, f"the colour profile in a {RecordType(kind).name} record")

    def keep_color_space(self, index, kind, record):
        if self.backend.keeps_undrawn:
            self.create_object(index, kind, record)
            if getattr(record, "data", b""):
                self.lose(index, kind, f"the colour space and profile of a {RecordType(kind).name} record")

    def use_color_space(self, index, kind, record):
        if self.backend.keeps_undrawn:
            handle = self.lookup(index, kind, record.object_index)
            if handle is not None:
                self.invoke(index, kind, "set_color_space", {"handle": handle})

    def free_color_space(self, index, kind, record):
        slot = record.object_index
        handle = self.slots[slot] if slot < len(self.slots) else None
        if isinstance(handle, Handle) and handle.kind == "color_space":
            self.free_object(index, kind, record)

    def correct_palette(self, index, kind, record):
        if self.backend.keeps_undrawn:
            palette = self.lookup(index, kind, record.object_index)
            if palette is not None:
                arguments = {"palette": palette, "first": record.first, "count": record.count}
                self.invoke(index, kind, "color_correct_palette", arguments)

    def make_calls(self, index, kind, record):
        for name, arguments in self.translate(record):
            # Windows records a transfer from the bitmap that a DC has at first, but draws nothing.
            source = arguments.get("source")
            fails = isinstance(source, PlayedSource) and source.bitmap is DEFAULT_MEMORY_BITMAP
            self.invoke(index, kind, name, arguments, fails=fails)

    def translate(self, record) -> list[tuple[str, dict[str, object]]]:
        return calls_of(record, self.max_bitmap_pixels)

    def create_object(self, index, kind, record):
        if not 0 < record.object_index < len(self.slots):
            return  # Native playback cannot store the object.
        result = None
        for name, arguments in self.translate(record):
            ok, result = self.invoke(index, kind, name, arguments)
            if ok and not isinstance(result, Handle):
                raise PlaybackError(f"Record {index}: object creation did not return a handle")
        # Replacing an occupied slot leaves the earlier object alive, as natively.
        self.slots[record.object_index] = result

    def use_object(self, index, kind, record):
        handle = self.lookup(index, kind, record.object_index)
        if handle is not None:
            self.invoke(index, kind, "select_object", {"handle": handle})

    def use_palette(self, index, kind, record):
        handle = self.lookup(index, kind, record.object_index)
        if handle is None:
            return
        ok, _ = self.invoke(index, kind, "select_palette", {"handle": handle})
        if ok:
            self.selected_palette = handle

    def edit_palette(self, index, kind, record):
        """EMF names the palette to edit; the shared calls edit the selected one."""
        target = self.lookup(index, kind, record.object_index)
        if target is None or target.kind != "palette":
            return  # Native palette functions fail on other objects.
        if isinstance(record, variable.SetPaletteEntries):
            name, arguments = "set_palette_entries", {"palette": PaletteUpdate(record.start, record.entries)}
        else:
            name, arguments = "resize_palette", {"count": record.count}
        previous = self.selected_palette
        if target is not previous:
            self.invoke(index, kind, "select_palette", {"handle": target})
        self.invoke(index, kind, name, arguments)
        if target is not previous:
            if previous is None:
                previous = self.lookup(index, kind, STOCK_OBJECT | 15)
            self.invoke(index, kind, "select_palette", {"handle": previous})

    def free_object(self, index, kind, record):
        if record.object_index & STOCK_OBJECT or not 0 < record.object_index < len(self.slots):
            return  # Stock objects are never deleted; bad slots fail natively.
        handle = self.slots[record.object_index]
        self.slots[record.object_index] = None
        if isinstance(handle, Handle):
            self.invoke(index, kind, "delete_object", {"handle": handle})

    def save_level(self, index, kind, record):
        self.levels.save((self.transform.state(), self.selected_palette))
        ok, result = self.invoke(index, kind, "save_dc", {})
        if ok and not self.levels.saved(result):
            raise PlaybackError(f"Record {index}: save did not return a valid saved DC identifier")

    def restore_level(self, index, kind, record):
        level = record.saved_dc
        if level >= 0:
            return  # Native playback ignores absolute levels.
        saved = self.levels.restore(level)
        if saved is None:
            return  # A failed native restore leaves the DC unchanged.
        native_saved, (transform, palette) = saved
        self.transform.restore(transform)
        if native_saved is None:
            self.omissions.omit(index, kind, "Saved DC was unsupported")
            return
        ok, _ = self.invoke(index, kind, "restore_dc", {"saved_dc": self.levels.backend_level(native_saved, level)})
        if ok:
            self.levels.restored(native_saved)
            self.selected_palette = palette

    def change_mapping(self, index, kind, record):
        before = self.transform.device
        # Set again to what it was, a transform still starts a pen's dashes again, unless it is the identity.
        if self.transform.apply(record) and not before == self.transform.device == IDENTITY_TRANSFORM:
            self.set_transform(index, kind)

    def clip_region(self, index, kind, record):
        if not record.region:
            if record.mode == RGN_COPY:
                self.invoke(index, kind, "ext_select_clip_region", {"region": None, "mode": RGN_COPY})
            return  # Native playback rejects other modes without a region.
        try:
            rectangles, fit = region_rectangles(record.region, transformed=True), self.transform.fit
        except FormatError:
            return  # GDI cannot create the region.
        fitted = None if fit[1] or fit[2] else fitted_rectangles(rectangles, fit)
        geometry = fitted_outlines(rectangles, fit) if fitted is None else RegionGeometry(fitted)
        if geometry is None:
            return
        # ExtSelectClipRgn copies the region, so a temporary one suffices.
        self.with_region(index, kind, geometry, "ext_select_clip_region", {"mode": record.mode})

    def paint_region(self, index, kind, record):
        """Region painting records carry their region; the brush is a file slot."""
        try:
            geometry = RegionGeometry(region_rectangles(record.region))
        except FormatError:
            return  # GDI cannot create the region.
        arguments = {}
        if isinstance(record, (variable.FillRgn, variable.FrameRgn)):
            brush = self.lookup(index, kind, record.brush)
            if brush is None:
                return
            arguments["brush"] = brush
        if isinstance(record, variable.FrameRgn):
            arguments |= {"width": record.width, "height": record.height}
        self.with_region(index, kind, geometry, REGION_CALLS[type(record)], arguments)

    def with_region(self, index, kind, geometry, name, arguments):
        """Make a call with a region, unless GDI cannot create that."""
        ok, region = self.invoke(index, kind, "create_region", {"region": geometry})
        if ok:
            if not self.backend.is_null_object(region):
                self.invoke(index, kind, name, {"region": region, **arguments})
            self.invoke(index, kind, "delete_object", {"handle": region})

    def flood_fill(self, index, kind, record):
        """A flood stays within the metafile's picture frame."""
        ok, _ = self.invoke(index, kind, "save_dc", {})
        if not ok:
            return
        names = ("m11", "m12", "m21", "m22", "dx", "dy")
        self.invoke(index, kind, "set_world_transform", dict(zip(names, self.transform.fit, strict=True)))
        left, top, right, bottom = frame_pixels(self.metafile.header)
        edges = {"left": left, "top": top, "right": right + 1, "bottom": bottom + 1}
        box = {name: max(-(2**31), min(edge, 2**31 - 1)) for name, edge in edges.items()}
        self.invoke(index, kind, "intersect_clip_rect", box)
        self.set_transform(index, kind)
        self._flood(index, kind, record)
        self.invoke(index, kind, "restore_dc", {"saved_dc": -1})

    def _flood(self, index, kind, record):
        fields = ("x", "y", "color", "mode")
        self.invoke(index, kind, "ext_flood_fill", {field: getattr(record, field) for field in fields})

    def set_dib_to_device(self, index, kind, record):
        """The page and the world transform give the bitmap's place, in pixels of the reference device, not its size."""
        fitted = not self.transform.fit == self.transform.device == IDENTITY_TRANSFORM
        for name, arguments in self.translate(record):
            if fitted:
                arguments |= zip(("x", "y"), self.transform.reference_pixel(record.x, record.y), strict=True)
                self.set_transform(index, kind, self.transform.fit)
            self.invoke(index, kind, name, arguments)
            if fitted:
                self.set_transform(index, kind)

    def comment(self, index, kind, record):
        if record.emf_plus and self.backend.copy_record(record):
            return
        if index == 0 and self.plus_only:
            self.omissions.omit(index, kind, 'EMF+ drawing without a GDI fallback needs playback="gdi+"')
        embedded = embedded_metafile(record)
        if embedded is not None:
            if struct.unpack_from("<I", record.data, 24)[0] > 1:
                self.lose(index, kind, "the other formats of a picture in a comment")
            self.play_embedded(index, kind, *embedded)
        elif record.emf_plus:
            # They draw all of the picture again, in the place that it had.
            if not self.lost_plus:
                self.lose(index, kind, "EMF+ records")
            self.lost_plus = True
        elif public_comment(record.data) == PublicComment.WINDOWS_METAFILE:
            self.lose(index, kind, "a copy of the whole picture as a WMF, in a comment")
        elif self.backend.keeps_undrawn:
            self.invoke(index, kind, "gdi_comment", {"data": record.data})

    def run(self) -> tuple[Omission, ...]:
        """Play every record; return diagnostics for unsupported work."""
        records = enumerate(self.metafile.records)
        if self.begin() and all(self.play_record(index, record) for index, record in records):
            self.stopped(len(self.metafile.records))
        return self.omissions.result()

    def stopped(self, index: int) -> None:
        """Report an invalid record size that ends the file early; earlier drawing remains."""
        self.metafile.report_stop(self.omissions, index)


# What plays each type of record, all but EOF.
HANDLERS: dict[type, Callable] = {
    **dict.fromkeys(UNKEPT_RECORDS, Playback.lose_record),
    **dict.fromkeys(TRANSLATIONS, Playback.make_calls),
    **{record: Playback.create_object for record in TRANSLATIONS if record.kind in CREATION_TYPES},
    **dict.fromkeys(PlaybackTransform.MAPPING_RECORDS, Playback.change_mapping),
    **dict.fromkeys(REGION_CALLS, Playback.paint_region),
    fixed.SaveDC: Playback.save_level,
    fixed.RestoreDC: Playback.restore_level,
    fixed.SelectObject: Playback.use_object,
    fixed.SelectPalette: Playback.use_palette,
    fixed.ResizePalette: Playback.edit_palette,
    variable.SetPaletteEntries: Playback.edit_palette,
    fixed.DeleteObject: Playback.free_object,
    fixed.ExtFloodFill: Playback.flood_fill,
    variable.ExtSelectClipRgn: Playback.clip_region,
    bitmaps.SetDIBitsToDevice: Playback.set_dib_to_device,
    variable.Comment: Playback.comment,
    **dict.fromkeys((fixed.SetICMMode, system.NamedEscape), Playback.keep_calls),
    **dict.fromkeys((system.SetICMProfileA, system.SetICMProfileW), Playback.keep_profile),
    **dict.fromkeys((system.CreateColorSpace, system.CreateColorSpaceW), Playback.keep_color_space),
    fixed.SetColorSpace: Playback.use_color_space,
    fixed.DeleteColorSpace: Playback.free_color_space,
    fixed.ColorCorrectPalette: Playback.correct_palette,
}


class EmbeddedPlayback(Playback):
    """A metafile in a comment of another, which leaves those in its own comments to what plays it."""

    def __init__(self, metafile: Metafile, backend: GDI, *, kept_bytes: int, **options):
        super().__init__(metafile, backend, **options)
        self.kept_bytes = kept_bytes
        self.waiting = None
        self.pauses = False

    def play_embedded(self, index, kind, output, data):
        self.waiting = self.embedded(index, kind, output, data)

    def steps(self):
        """Play as ``run`` does, but yield each embedded metafile, to be played before the next record.

        If it ``pauses``, it also yields the number of each record before it plays that.
        """
        if not self.begin():
            return
        # A comment has a copy of all that lies within it, so the bytes of none are kept once it has been read.
        read, pieces = self.metafile.records.read, deque(self.metafile.records.pieces())
        self.metafile = replace(self.metafile, records=())
        count = len(pieces)
        for index in range(count):
            if self.pauses:
                yield index
            if not self.play_record(index, read(pieces.popleft(), 0)):
                return
            if self.waiting is not None:
                waiting, self.waiting = self.waiting, None
                yield waiting
        self.stopped(count)


def play(
    metafile: Metafile,
    backend: GDI,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: tuple[int, int, int, int] | None = None,
) -> tuple[Omission, ...]:
    """Play into a supplied context; return diagnostics for unsupported work.

    The picture frame is fitted to ``rect`` in the backend's device pixels;
    the default is the frame's own size in header device pixels at the
    origin. Playback starts as natively: the clip becomes the meta region,
    stock objects and attributes are reset, and when the backend answers
    ``get_clip_box``, transfers and region painting whose record bounds miss
    the widened clip box are skipped.

    A GDIC multi-format comment carrying an enhanced metafile plays it as
    PlayEnhMetaFile would: its frame is fitted to the comment's output
    rectangle in this metafile's logical units, under the current world
    transform, inside a saved DC. One whose header says that it is empty
    (``Header.empty``) plays nothing, there or by itself.

    A recorder of an EMF also gets the comments, the escapes and the colour
    management of the file. What it has no call for is among the diagnostics,
    and ``strict`` does not refuse a file for that: it draws nothing.
    """
    if metafile.header.empty:
        return ()
    backend.extend_limits(metafile.byte_count)
    return Playback(metafile, backend, strict=strict, limits=limits, rect=rect).run()
