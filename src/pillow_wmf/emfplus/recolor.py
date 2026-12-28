"""The colours that a program changes in an image while it draws it, with GDI+'s ``ImageAttributes``.

A file has no place for these. GDI+ writes an image that has the new colours
already: a bitmap as another PNG file, and a metafile with other records.
``Recoloring`` makes such images. In a metafile the new colours are those of
what GDI draws with the old one, also where Windows loses something of that.
They are there before GDI scales a bitmap. With HALFTONE it softens the brighter
two pixels of a square whose corners alternate, and those can be the others then.
"""

from collections.abc import Generator, Iterator
from contextlib import suppress
from dataclasses import dataclass, fields, replace
from functools import cached_property, lru_cache
from math import floor
from struct import pack

from .. import emf, wmf
from ..binary import FormatError, Limits, ResourceLimitError
from ..bitmap import DIBLayout, bitfield_color, encode_dib24, read_dib, read_pattern_dib
from ..bitmap16 import read_bitmap16
from ..constants import (
    BS_DIBPATTERN,
    BS_HATCHED,
    BS_PATTERN,
    BS_SOLID,
    PS_INSIDEFRAME,
    PS_SOLID,
    SRCCOPY,
    STOCK_BRUSH_COLORS,
    STOCK_OBJECT,
    WHITE_PEN,
)
from ..dib_header import INFO_SIZE, Compression, DIBHeader, dib_header, row_bytes, with_fields
from ..emf import bitmaps, variable
from ..emf import fixed as gdi
from ..emf.constants import CREATION_TYPES, CommentIdentifier, PublicComment, RecordType
from ..emf.dib import (
    DIB_PAL_COLORS,
    DIB_RGB_COLORS,
    Fails,
    info_header,
    pen_dib,
    record_dib,
    source_dib,
    with_info_header,
)
from ..emf.player import MAX_EMBEDDED_BYTES, SLOT_BYTES, VERSION, Playback, embedded_metafile
from ..emf.records import record_type
from ..emf.transform import PlaybackTransform, natural_size
from ..gdi import UnsupportedOperation
from ..numeric import float32
from ..objects import BitmapData
from ..paint import uses_destination, uses_source
from ..palette import (
    DEFAULT_COLORS,
    DEVICE_COLORS,
    PC_EXPLICIT,
    LogicalPalette,
    PaletteIndex,
    colorref,
    logical_color,
    rgb,
)
from ..playback import PlaybackError, saved_index
from ..raster import RasterContext
from ..signatures import EMF_SIGNATURE
from ..transfer import accepts_dib, accepts_pattern, is_monochrome
from ..wmf import bitmaps as wmf_bitmaps
from ..wmf import fixed as wmf_fixed
from ..wmf import variable as wmf_variable
from ..wmf.constants import RecordType as WmfRecordType
from ..wmf.embedded import is_chunk
from ..wmf.file import CREATION_TYPES as WMF_CREATION_TYPES
from . import drawing, fixed
from .brushes import BlendColors, Brush
from .constants import MetafileType, UnitType
from .dib import read_dib as read_record_dib
from .dib import read_wmf_dib
from .gdi_records import STOCK_PALETTE, GdiRecords
from .image_files import image_size, recorded_image
from .image_geometry import units_to_pixels
from .images import PLACEABLE_HEADER_SIZE, Bitmap, Image, MetafileImage
from .interpreter import comment_data, interpreted
from .objects import GraphicsObject
from .pens import Pen
from .pixels import UnreadableImage, premultiply, unpremultiplied
from .png_files import write_png
from .shared_records import PALETTEINDEX, looked_up
from .stream import ObjectAssembler, Payload
from .system import Header, Object, SerializableObject
from .validation import file_header
from .wmf_records import MONOCHROME_TABLE, WmfRecords

OPAQUE = 0xFF000000
PIXELS = UnitType.WORLD, UnitType.DISPLAY, UnitType.PIXEL
ALPHA_STAYS = 0.0, 0.0, 0.0, 1.0, 0.0  # A row or a column of a matrix.
KINDS = "bitmaps", "brushes", "pens", "texts"
FORMAT = EMF_SIGNATURE, VERSION  # Of a metafile in a comment.
BLACK_AND_WHITE = (0, 0, 0), (255, 255, 255)
# GDI+ leaves the bitmaps of these as they are, as it does those of SetDibToDev and the colours of gradients.
KEPT = bitmaps.AlphaBlend, bitmaps.TransparentBlt, bitmaps.MaskBlt, bitmaps.PlgBlt, bitmaps.SetDIBitsToDevice
COLORS = {"color", "foreground", "background", "center_color", "clamp_color"}
# What a colour in a record is for: that of a flood is whatever was drawn there, and pixels are of no kind.
COLORED = (
    ((gdi.CreateBrushIndirect, wmf_fixed.CreateBrushIndirect), "brushes"),
    ((gdi.CreatePen, wmf_fixed.CreatePenIndirect), "pens"),
    ((gdi.SetTextColor, wmf_fixed.SetTextColor), "texts"),
)
FLOODS = gdi.ExtFloodFill, wmf_fixed.FloodFill, wmf_fixed.ExtFloodFill
# What a player needs of an EMF to know its palettes, and the DC that the metafiles in its comments find.
PALETTE_TYPES = CREATION_TYPES | {
    RecordType.DELETEOBJECT,
    RecordType.SELECTPALETTE,
    RecordType.SETPALETTEENTRIES,
    RecordType.RESIZEPALETTE,
    RecordType.SAVEDC,
    RecordType.RESTOREDC,
}
WMF_PALETTE_TYPES = WMF_CREATION_TYPES | {WmfRecordType.DELETEOBJECT, WmfRecordType.SELECTPALETTE}


def in_pixels(source, unit: int, before: Bitmap) -> tuple[tuple[float, float, float, float], int]:
    """The part of an image, in pixels unless it is already: the new file has not the resolution of the one ``before``."""
    if unit in PIXELS:
        return source, unit
    across, down = units_to_pixels(unit, image_size(before)[1])
    x, y, width, height = source
    return (x * across, y * down, width * across, height * down), UnitType.PIXEL


def _level(value: float) -> int:
    return min(max(floor(value + 0.5), 0), 255)


def _with_matrix(matrix: tuple[float, ...], values: tuple[int, ...]) -> tuple[int, ...]:
    """GDI+ adds products that it has cut to 16 bits after the point, so a half can go down."""
    values = *values, 255
    return tuple(
        min(
            max(
                sum(floor(value * matrix[5 * row + column] * 65536) for row, value in enumerate(values)) + 32768 >> 16,
                0,
            ),
            255,
        )
        for column in range(4)
    )


def _matrix(name: str, matrix) -> tuple[float, ...]:
    matrix = tuple(map(float32, matrix))
    if len(matrix) != 25 or not all(abs(value) < float("inf") for value in matrix):
        raise ValueError(f"{name} must have 25 finite numbers")
    return matrix


def _rounded(row: bytes) -> bytes:
    """Straight pixels as they are after being premultiplied."""
    if row[3::4].count(255) * 4 == len(row):
        return row
    row = premultiply(row)
    return b"".join(unpremultiplied(row[at : at + 4]) for at in range(0, len(row), 4))


@dataclass(frozen=True)
class Recoloring:
    """Changes to the colours of an image, which are 0xAARRGGBB. GDI+ makes them in this order:

    ``remap`` has pairs of an old colour and a new one. ``color_key`` makes the
    colours between two others transparent. ``matrix`` has five rows of five
    numbers, one after the other: what red, green, blue, alpha and the constant
    1 add to each of them. With ``keep_grays`` the colours whose red, green and
    blue are equal don't get it, and with ``gray_matrix`` they become opaque and
    get that one. ``gamma`` is an exponent. ``threshold``, from 0 to 1, leaves
    of each channel but alpha only whether it reaches this part of its range.

    The records of a metafile can have changes of their own by what they draw:
    ``bitmaps``, ``brushes``, ``pens`` and ``texts``. Those count instead of
    the others and not after them, so ``Recoloring()`` keeps the old colours.
    What is none of these gets the others: a clear, a single pixel and what is
    behind text. GDI+ takes the text of EMF+ for its brush.
    """

    matrix: tuple[float, ...] | None = None
    gamma: float | None = None
    color_key: tuple[int, int] | None = None
    remap: tuple[tuple[int, int], ...] | None = None
    threshold: float | None = None
    keep_grays: bool = False
    gray_matrix: tuple[float, ...] | None = None
    bitmaps: "Recoloring | None" = None
    brushes: "Recoloring | None" = None
    pens: "Recoloring | None" = None
    texts: "Recoloring | None" = None

    def __post_init__(self) -> None:
        for name in ("matrix", "gray_matrix"):
            if (value := getattr(self, name)) is not None:
                object.__setattr__(self, name, _matrix(name, value))
        if self.keep_grays or self.gray_matrix is not None:
            if self.matrix is None:
                raise ValueError("keep_grays and gray_matrix need a matrix for the other colours")
            if self.keep_grays and self.gray_matrix is not None:
                raise ValueError("The grays have a gray_matrix or stay")
        if self.gray_matrix is not None and (self.gray_matrix[3::5], self.gray_matrix[15:20]) != (
            ALPHA_STAYS,
            ALPHA_STAYS,
        ):
            raise UnsupportedOperation("recolor: a gray_matrix that uses alpha or changes it")
        if self.gamma is not None and not 0 < self.gamma < float("inf"):
            raise ValueError("gamma must be positive")
        if self.threshold is not None and not 0 <= self.threshold <= 1:
            raise ValueError("threshold must be from 0 to 1")
        colors = []
        if self.color_key is not None:
            object.__setattr__(self, "color_key", tuple(self.color_key))
            if len(self.color_key) != 2:
                raise ValueError("color_key must have two colours")
            colors += self.color_key
        if self.remap is not None:
            object.__setattr__(self, "remap", tuple(map(tuple, self.remap)))
            if any(len(pair) != 2 for pair in self.remap):
                raise ValueError("remap must have pairs of colours")
            colors += (color for pair in self.remap for color in pair)
        if not all(isinstance(color, int) and 0 <= color <= 0xFFFFFFFF for color in colors):
            raise ValueError("Colours are integers, 0xAARRGGBB")
        for name in KINDS:
            change = getattr(self, name)
            if change is not None and (not isinstance(change, Recoloring) or change.by_kind):
                raise ValueError(f"{name} must be a Recoloring without others in it")

    @property
    def by_kind(self) -> bool:
        return any(getattr(self, name) is not None for name in KINDS)

    def of(self, kind: str | None) -> "Recoloring":
        """What changes the bitmaps, brushes, pens or texts, or what is none of them."""
        change = kind and getattr(self, kind)
        return self if change is None else change

    def color(self, color: int) -> int:
        """What becomes of a colour."""
        if self.remap is not None:
            color = self._remapped.get(color, color)
        alpha, *channels = color.to_bytes(4, "big")
        if self.color_key is not None:
            low, high = (key.to_bytes(4, "big")[1:] for key in self.color_key)
            if all(first <= level <= last for first, level, last in zip(low, channels, high, strict=True)):
                alpha = 0
        gray = len(set(channels)) == 1
        if gray and self.gray_matrix is not None:
            *channels, alpha = _with_matrix(self.gray_matrix, (*channels, 255))
        elif self.matrix is not None and not (gray and self.keep_grays):
            *channels, alpha = _with_matrix(self.matrix, (*channels, alpha))
        values = channels if self.gamma is None else [255 * (level / 255) ** self.gamma for level in channels]
        if self.threshold is None:
            channels = map(_level, values)
        else:
            channels = (255 * (float32(value / 255) >= float32(self.threshold)) for value in values)
        return int.from_bytes((alpha, *channels), "big")

    @cached_property
    def _remapped(self) -> dict[int, int]:
        return dict(reversed(self.remap))  # The first of two for the same colour counts.

    def image(self, image: Image, limits: Limits | None = None) -> Image:
        """The image with its new colours, or itself if it has none that change."""
        if isinstance(image, Bitmap):
            return self.of("bitmaps")._bitmap(image)
        return _finished(_Metafiles(self, limits if limits is not None else Limits()).image(image))

    @cached_property
    def _pixel(self):
        """The same for the bytes of a pixel, BGRA."""

        @lru_cache(maxsize=65536)
        def convert(pixel: bytes) -> bytes:
            return self.color(int.from_bytes(pixel, "little")).to_bytes(4, "little")

        return convert

    def pixels(self, row: bytes) -> bytes:
        convert = self._pixel
        return b"".join(convert(row[at : at + 4]) for at in range(0, len(row), 4))

    def _bitmap(self, image: Bitmap, nested: bool = False) -> Bitmap:
        """The image with new colours. GDI+ takes one within a metafile through premultiplied pixels, twice."""
        try:
            pixels = recorded_image(image)
        except UnreadableImage:
            return image  # GDI+ draws nothing for it.
        if pixels.approximation is not None:
            raise UnsupportedOperation(f"recolor: {pixels.approximation}")
        before = [pixels.straight_row(y) for y in range(pixels.height)]
        if nested:
            rows = [_rounded(self.pixels(_rounded(row))) for row in before]
        else:
            rows = [self.pixels(row) for row in before]
        if rows == before:
            return image
        opaque = all(row[3::4].count(255) == pixels.width for row in rows)
        return Bitmap.from_file(write_png(pixels.width, rows, alpha=not opaque))


def _finished(steps: Generator):
    """What ``steps`` return. They yield those for a metafile within theirs, and are sent what these return.

    Metafiles can lie thousands deep in each other, which would be too much for Python's stack.
    """
    running, value = [steps], None
    while running:
        try:
            running.append(running[-1].send(value))
            value = None
        except StopIteration as end:
            running.pop()
            value = end.value
    return value


class _Metafiles:
    """Gives the records of one metafile the new colours, so that both halves of a dual file have them.

    GDI+ looks a colour up in the palette when it plays the record, so each
    one is written as what it was then. GDI, which plays a metafile in a
    comment, does so when it draws. There the palettes have the new colours,
    if the file selects one of its own.
    """

    def __init__(self, change: Recoloring, limits: Limits, kept_bytes: int = 0, around: "_Metafiles | None" = None):
        """``around`` is the metafile that has this one in a comment."""
        self.change, self.limits, self.around = change, limits, around
        self.kept_bytes = kept_bytes  # Of the metafiles around this one.
        self.player: Playback | WmfRecords | None = None  # Follows the palettes, if the file selects one.
        self.renewed = False  # Whether the palettes have the new colours.
        self.indexed = False  # Whether something has kept a colour of theirs.
        self.transform: PlaybackTransform | None = None
        self.saved: list[tuple] = []  # By SaveDC.
        self.before: dict[int, Bitmap] = {}  # The images with their old colours, by their slots.

    def within(self, data: bytes, *, comment: bool = False) -> "_Metafiles":
        """For a metafile in this one."""
        inner = _Metafiles(self.change, self.limits, self.kept_bytes, self if comment else None)
        inner.keep(len(data))
        return inner

    def keep(self, size: int) -> None:
        self.kept_bytes += size
        if self.kept_bytes > MAX_EMBEDDED_BYTES:
            raise ResourceLimitError("Metafiles nest too deeply for the memory they may take")

    def begin(self, file, rect=None, parent=None) -> None:
        self.renewed = self.around is not None and self.around.renewed
        if self.renewed or any(map(_makes_palette, file.records)) and any(map(_selects_palette, file.records)):
            self.renewed = self.around is not None
            with suppress(PlaybackError):  # Nothing is drawn after one.
                self.player = self._player(file)
        if isinstance(file, emf.Metafile):
            try:
                rect = (0, 0, *natural_size(file.header)) if rect is None else rect
                self.transform = PlaybackTransform(file.header, rect, parent=parent)
            except PlaybackError:
                pass  # Nothing is drawn.

    def _player(self, file) -> Playback | WmfRecords:
        """What plays the records that make and select palettes, as it does to draw the file."""
        whole, context = (0, 0, 1, 1), RasterContext(1, 1, limits=self.limits)
        if isinstance(file, wmf.Metafile):
            self.keep(SLOT_BYTES * file.header.object_count)
            return WmfRecords(file, context, rect=whole, bounds=whole, limits=self.limits)
        self.keep(SLOT_BYTES * file.header.handle_count)
        if self.around is None:
            return GdiRecords(file, context, rect=whole, limits=self.limits)
        if self.around.player is not None:
            context.state.palette = self.around.player.backend.state.palette
        return Playback(file, context, rect=whole, limits=self.limits)

    def follow(self, record) -> None:
        if self.player is None:
            return
        legacy = isinstance(self.player, WmfRecords)
        kind = getattr(record, "kind", None) if legacy else record_type(record)
        if kind in (WMF_PALETTE_TYPES if legacy else PALETTE_TYPES):
            self.player.play_record(0, record)

    @property
    def turned(self) -> bool:
        return self.transform is not None and any(self.transform.device[1:3])

    def image(self, image: MetafileImage) -> Generator:
        try:
            file = image.metafile(self.limits)
        except ResourceLimitError:
            raise
        except FormatError:
            return image  # GDI+ draws nothing for it.
        self.begin(file)
        if isinstance(file, wmf.Metafile):
            # A metafile of the other kind in comments has the old colours, for programs that would take it instead.
            # An EMF can have one as well.
            kept = (record for record in file.records if not is_chunk(record))
            records = tuple(self._wmf_records(kept))
            data = replace(file, records=records).to_bytes(canonical=True)
            return replace(image, data=data[PLACEABLE_HEADER_SIZE:], padding=None)
        header = file_header(file)
        if header is None:
            kept = (record for record in file.records if not _is_copy(record))
            records = self._with_stock_objects((yield from self.records(kept)), file.header.handle_count)
        else:
            records = yield from self._with_emf_plus(file, header)
            if header.dual:
                image = replace(image, metafile_type=MetafileType.EMF_PLUS_ONLY)
        data = replace(file, records=tuple(records)).to_bytes(canonical=True)
        return replace(image, data=data, padding=None)

    # EMF+

    def _with_emf_plus(self, file: emf.Metafile, header: Header) -> Generator:
        """The records of a file that GDI+ draws with its own. Those for GDI count after ``GetDC`` alone.

        The others of a dual file are for programs that don't know EMF+, and would keep the old colours. They go.
        """
        objects = ObjectAssembler(self.limits)
        records, lent, first = [], False, None
        for record in file.records:
            data = comment_data(record)
            if data is None:
                if lent and not isinstance(record, variable.Eof):
                    first = len(records) if first is None else first
                    records += yield from self.records([record])
                    continue
                elif header.dual and not isinstance(record, variable.Eof):
                    continue
                records.append(record)
                continue
            payload = Payload.from_bytes(data, limits=self.limits)
            changed = []
            for old in payload.records:
                changed += yield from self.emf_plus(old, objects)
            lent = any(isinstance(old, fixed.GetDC) for old in payload.records)
            records.append(variable.Comment(Payload(changed, payload.trailing).to_bytes()))
        if first is None:
            return records
        return [*records[:first], *self._with_stock_objects(records[first:], file.header.handle_count)]

    def emf_plus(self, record, objects: ObjectAssembler) -> Generator:
        """The records in place of one of EMF+."""
        whole = objects.add(record)
        if isinstance(whole, Object):
            value = whole.interpret()
            changed = value if value is None else (yield from self.object(value))
            self.before.pop(whole.object_id, None)
            if isinstance(value, Bitmap) and changed is not value:
                self.before[whole.object_id] = value
            return (whole if changed == value else Object.create(whole.object_id, changed)).split()
        if whole is None:
            return ()
        known = interpreted(record)
        if isinstance(known, SerializableObject):
            raise UnsupportedOperation("recolor: a metafile with an effect, which comes before the new colours")
        if isinstance(known, Header) and known.dual:
            return (replace(known, dual=False),)
        if isinstance(known, fixed.Clear):
            return (replace(known, color=self.change.color(known.color)),)
        if isinstance(known, (drawing.DrawImage, drawing.DrawImagePoints)) and known.image in self.before:
            source, unit = in_pixels(known.source, known.unit, self.before[known.image])
            return (replace(known, source=source, unit=unit),)
        if getattr(known, "color_brush", False):
            return (replace(known, brush=self.change.of("brushes").color(known.brush)),)
        return (record,)

    def object(self, value: GraphicsObject, change: Recoloring | None = None) -> Generator:
        """A brush, a pen, an image or attributes with new colours, and any other object as it is."""
        if isinstance(value, MetafileImage):
            return (yield self.within(value.data).image(value))
        if change is None:
            change = self.change.of(
                "pens" if isinstance(value, Pen) else "brushes" if isinstance(value, Brush) else "bitmaps"
            )
        if isinstance(value, Bitmap):
            return change._bitmap(value, nested=True)
        changes = {}
        for field in fields(value):
            item = getattr(value, field.name)
            if field.name in COLORS:
                item = change.color(item)
            elif field.name in ("colors", "surround_colors"):
                item = tuple(map(change.color, item))
            elif isinstance(item, BlendColors):
                item = replace(item, colors=tuple(map(change.color, item.colors)))
            elif isinstance(item, GraphicsObject):
                item = yield from self.object(item, change)
            changes[field.name] = item
        return type(value)(**changes)

    # GDI

    def rgb(self, red: int, green: int, blue: int, kind: str | None) -> tuple[int, int, int]:
        """A colour of GDI has no alpha, so GDI+ drops that of the new one, and a colour key does nothing."""
        color = self.change.of(kind).color(OPAQUE | red << 16 | green << 8 | blue)
        return color >> 16 & 0xFF, color >> 8 & 0xFF, color & 0xFF

    def shared(self, red: int, green: int, blue: int) -> tuple[int, int, int]:
        """A colour that drawings of every kind can have."""
        color = self.rgb(red, green, blue, None)
        if any(self.rgb(red, green, blue, kind) != color for kind in KINDS):
            raise UnsupportedOperation(
                "recolor: a colour of a palette or a flood that would have to change in another way for each kind"
            )
        return color

    def color(self, value: int, kind: str | None, *, flood: bool = False) -> int:
        """A COLORREF. One that names an entry of a palette with new colours stays."""
        if self.around is None:
            before = rgb(self.looked_up(value))
        else:
            color = logical_color(value)
            if self.renewed and isinstance(color, PaletteIndex):
                self.indexed = True
                return value
            before = _default_color(value)
        after = self.shared(*before) if flood else self.rgb(*before, kind)
        return value if after == before else colorref(after)

    def looked_up(self, value: int) -> int:
        return looked_up(value, DEFAULT_COLORS if self.player is None else self.player.palette)

    def entries(self, entries) -> tuple:
        result = []
        for *color, flags in entries:
            before = (0, 0, 0) if flags & PC_EXPLICIT else tuple(color)
            after = self.shared(*before)
            result.append((*color, flags) if after == before else (*after, flags & ~PC_EXPLICIT))
        return tuple(result)

    def records(self, records) -> Generator:
        changed = []
        for record in records:
            found = embedded_metafile(record) if isinstance(record, variable.Comment) else None
            if found is not None:
                changed.append((yield from self._embedded(record, *found)))
                continue
            if self.renewed and isinstance(record, gdi.ResizePalette):
                changed += self._resized(record)
            else:
                changed.append(self.record(record))
        return changed

    def _wmf_records(self, records) -> Iterator:
        """GDI gives the colours of the text to a black and white bitmap. It reads them as they were recorded."""
        chosen, written = {}, {}  # The colours of the text and its background, before and after.
        for record in records:
            changed = self.record(record)
            if isinstance(record, (wmf_fixed.SetTextColor, wmf_fixed.SetBkColor)):
                chosen[type(record)], written[type(record)] = record.color, changed.color
            elif chosen and isinstance(record, wmf_bitmaps.Blit) and _takes_text_colors(record):
                colors = {
                    kind: self.rgb(*_default_color(value), "texts" if kind is wmf_fixed.SetTextColor else None)
                    for kind, value in chosen.items()
                }
                if colors != {kind: _default_color(value) for kind, value in written.items()}:
                    written = {kind: colorref(color) for kind, color in colors.items()}
                    set_colors = (kind(color) for kind, color in written.items())
                    yield from (wmf_fixed.SaveDC(), *set_colors, changed, wmf_fixed.RestoreDC(-1))
                    continue
            yield changed

    def _resized(self, record: gdi.ResizePalette) -> list:
        """With new colours for the entries that this adds to a palette, which are black."""
        before = self._palette_size(record.object_index)
        self.follow(record)
        added = self._palette_size(record.object_index) - before
        black = self.shared(0, 0, 0)
        if added <= 0 or not any(black):
            return [record]
        return [record, variable.SetPaletteEntries(record.object_index, before, ((*black, 0),) * added)]

    def _palette_size(self, slot: int) -> int:
        """How many entries the palette in a slot has; none if there isn't one."""
        slots = self.player.slots if self.player is not None else ()
        handle = slots[slot] if slot < len(slots) else None
        if getattr(handle, "kind", None) != "palette":
            return 0
        context = self.player.backend
        selected = context.state.palette
        context.select_palette(handle)
        size, context.state.palette = len(context.state.palette.entries), selected
        return size

    def record(self, record):
        """A record of either format with its new colours, but for a metafile in a comment."""
        changed = self._changed(record)
        self.follow(record)
        return changed

    def _changed(self, record):
        if isinstance(record, (gdi.CreateBrushIndirect, wmf_fixed.CreateBrushIndirect)) and (
            record.style not in (BS_SOLID, BS_HATCHED)
        ):
            return record
        if isinstance(record, bitmaps.ExtCreatePen):
            if record.brush_style in (BS_SOLID, BS_HATCHED):
                return replace(record, color=self.color(record.color, "pens"))
            # One of BS_PATTERN has the colours of the text and its background.
            return record if record.brush_style == BS_PATTERN else self.bitmap_record(record, record.color)
        if self.renewed and isinstance(record, (variable.CreatePalette, variable.SetPaletteEntries)):
            return replace(record, entries=self.entries(record.entries))
        if isinstance(record, PlaybackTransform.MAPPING_RECORDS):
            if self.transform is not None:
                self.transform.apply(record)
        elif isinstance(record, (gdi.SaveDC, wmf_fixed.SaveDC)):
            self.saved.append(self.transform and self.transform.state())
        elif isinstance(record, (gdi.RestoreDC, wmf_fixed.RestoreDC)):
            self._restore(record.saved_dc, relative=isinstance(record, gdi.RestoreDC))
        elif isinstance(record, bitmaps.CreateMonoBrush):
            pass  # It has the colours of the text and its background.
        elif isinstance(record, bitmaps.BitmapRecord):
            return self.bitmap_record(record, record.usage)
        elif isinstance(record, (wmf_bitmaps.Blit, wmf_bitmaps.StretchDib)):
            usage = getattr(record, "color_usage", 0)
            return self._wmf_bitmap(record, "source", usage, getattr(record, "rop", SRCCOPY))
        elif isinstance(record, wmf_variable.CreatePatternBrush):
            return self._device_brush(record)
        elif isinstance(record, wmf_variable.DibCreatePatternBrush):
            # One of BS_PATTERN is like CreateMonoBrush.
            return record if record.style == BS_PATTERN else self._wmf_bitmap(record, "bitmap", record.color_usage)
        elif isinstance(record, wmf_fixed.CreatePenIndirect) and record.style > PS_INSIDEFRAME:
            # GDI+ records its colour as it is, for GDI to read with the default palette.
            before = _default_color(record.color)
            after = self.rgb(*before, "pens")
            return record if after == before else replace(record, color=colorref(after))
        elif isinstance(getattr(record, "color", None), int):
            kind = next((kind for types, kind in COLORED if isinstance(record, types)), None)
            flood = isinstance(record, FLOODS)
            return replace(record, color=self.color(record.color, kind, flood=flood))
        return record

    def _restore(self, level: int, *, relative: bool) -> None:
        """An EMF counts the levels from the last one alone."""
        index = None if relative and level > 0 else saved_index(level, len(self.saved))
        if index is None:
            return
        state = self.saved[index]
        del self.saved[index:]
        if state:
            self.transform.restore(state)

    def _embedded(self, record: variable.Comment, output, data: bytes) -> Generator:
        """A comment with the one metafile in it that GDI plays, or as it is."""
        try:
            file = emf.Metafile.from_bytes(data, limits=self.limits, stop_at_invalid_size=True)
        except ResourceLimitError:
            raise
        except FormatError:
            return record
        inner = self.within(data, comment=True)
        inner.begin(file, output, self.transform and self.transform.device)
        records = yield inner.records(old for old in file.records if comment_data(old) is None)
        records = inner._with_stock_objects(records, file.header.handle_count)
        data = replace(file, records=tuple(records)).to_bytes(canonical=True)
        start = 28 + 16
        head = pack(
            "<II4iI4I", CommentIdentifier.PUBLIC, PublicComment.MULTIFORMATS, *output, 1, *FORMAT, len(data), start
        )
        return variable.Comment(head + data)

    def bitmap_record(self, record, usage: int):
        """A record of an EMF with a bitmap, whose mask stays."""
        rop = getattr(record, "rop", SRCCOPY)
        if self.renewed and usage == DIB_PAL_COLORS and isinstance(record, bitmaps.SetDIBitsToDevice):
            return self._without_indexes(record)
        if isinstance(record, KEPT) or not record.bitmap_size or not record.bits_size or not uses_source(rop):
            return record
        transfer = isinstance(record, (bitmaps.BitBlt, bitmaps.StretchBlt, bitmaps.StretchDIBits))
        if transfer and usage == DIB_PAL_COLORS and self.around is None and read_record_dib(record) is None:
            return record  # GDI+ wants four bytes for each index, and draws nothing without.
        pen, blit = (
            isinstance(record, types) for types in (bitmaps.ExtCreatePen, (bitmaps.BitBlt, bitmaps.StretchBlt))
        )
        brush, known = pen or isinstance(record, bitmaps.CreateDIBPatternBrushPt), usage
        try:
            old = record.bitmap_info
            if pen:
                packed = pen_dib(record).data
            elif brush:
                packed = info_header(old, usage) + record.bits
            elif blit and (usage != DIB_PAL_COLORS or self.around is not None):
                # GDI itself takes its indexes from the default palette, but in an image GDI+ takes the selected one.
                packed, known = source_dib(record).data, DIB_RGB_COLORS
            else:
                packed = record_dib(record, info_header(old, usage)).data
        except ResourceLimitError:
            raise
        except (FormatError, Fails):
            return record  # GDI draws nothing with it.
        changed = self.dib(packed, known, rop, brush=brush, blit=blit)
        if changed is None:
            return record
        info, bits, used = changed
        record = self._in_place(record, info if brush else info + old[len(info) :], bits)
        return record if used == usage else replace(record, **{"color" if pen else "usage": used})

    def _without_indexes(self, record: bitmaps.SetDIBitsToDevice):
        """The record with the old colours of its palette, as GDI+ leaves them as they are."""
        try:
            info = info_header(record.bitmap_info, record.usage)
            layout = read_dib(
                record_dib(record, info), color_usage=record.usage, max_pixels=self.limits.max_bitmap_pixels
            )
        except ResourceLimitError:
            raise
        except (FormatError, Fails):
            return record  # GDI draws nothing with it.
        if layout.depth > 8 or self.player is None:
            return record
        colors = layout.with_palette(self.player.backend.state.palette.colors()).colors
        header = with_fields(layout.data[: layout.header_size], colors=len(colors))
        table = b"".join(bytes((*color[::-1], 0)) for color in colors)
        return replace(self._in_place(record, header + table, record.bits), usage=DIB_RGB_COLORS)

    @staticmethod
    def _in_place(record, info: bytes, bits: bytes):
        """The record with this bitmap: where the old one is, or behind a mask that follows that."""
        data, start = bytearray(record.data), record.data_offset()
        if (len(info), len(bits)) == (record.bitmap_size, record.bits_size):
            data[record.bitmap_offset - start : record.bitmap_offset - start + len(info)] = info
            data[record.bits_offset - start : record.bits_offset - start + len(bits)] = bits
            return replace(record, data=bytes(data))
        if record.bits_offset + record.bits_size - start + 3 >= len(data):
            del data[record.bitmap_offset - start :]  # GDI finds the bitmap of a brush at one place only.
        places = {}
        for (offset, size), part in zip(
            (("bitmap_offset", "bitmap_size"), ("bits_offset", "bits_size")), (info, bits), strict=True
        ):
            places |= {offset: start + len(data), size: len(part)}
            data += part + bytes(-len(part) % 4)
        return replace(record, data=bytes(data), **places)

    def _wmf_bitmap(self, record, name: str, usage: int, rop: int = SRCCOPY):
        bitmap, blit = getattr(record, name), isinstance(record, wmf_bitmaps.Blit)
        if bitmap is None or bitmap.format != "dib" or not uses_source(rop):
            return record  # GDI draws nothing with a bitmap of a device.
        data = with_info_header(bitmap, usage).data
        if usage == DIB_PAL_COLORS and len(data) >= INFO_SIZE:
            found, native = read_wmf_dib(data, usage)
            if name == "source" and found is not None and found.fields.depth <= 8:
                data = found.packed.data  # GDI+ has the bits start at a multiple of four bytes, as GDI has in a brush.
            elif found is None and not native:
                return record  # It draws nothing with it.
        changed = self.dib(data, usage, rop, brush=name == "bitmap", blit=blit, legacy=True)
        if changed is None:
            return record
        info, bits, used = changed
        if blit:
            return _upright(record, info, bits)
        return replace(record, color_usage=used, **{name: BitmapData("dib", info + bits)})

    def _device_brush(self, record: wmf_variable.CreatePatternBrush):
        """A brush of a bitmap in the format of a device, which becomes one of a DIB."""
        try:
            layout = read_bitmap16(record.bitmap, native_pattern=True, max_pixels=self.limits.max_bitmap_pixels)
        except ResourceLimitError:
            raise
        except FormatError:
            return record
        if layout.device is None or (bitmap := layout.device_bitmap()).depth not in (8, 32):
            return record  # It has the colours of the text and its background, or paints nothing.
        colored = encode_dib24(bitmap.decode(colors=DEVICE_COLORS if bitmap.depth == 8 else None))
        brush = wmf_variable.DibCreatePatternBrush(BS_DIBPATTERN, 0, colored)
        changed = self._wmf_bitmap(brush, "bitmap", 0)
        return record if changed is brush else changed

    def dib(
        self,
        data: bytes,
        usage: int,
        rop: int = SRCCOPY,
        *,
        brush: bool = False,
        blit: bool = False,
        legacy: bool = False,
    ) -> tuple[bytes, bytes, int] | None:
        """The header with its colours, the bits and the usage of a bitmap in which GDI finds the new colours.

        None if it stays as it is. It is for a ``brush`` or a pen, for a ``blit`` that can give one in black and white
        the colours of the text, or in a ``legacy`` WMF, where GDI+ reads 16 and 32 bits in its own way.
        """
        try:
            layout = (read_pattern_dib if brush else read_dib)(
                BitmapData("dib", data), color_usage=usage, max_pixels=self.limits.max_bitmap_pixels
            )
        except ResourceLimitError:
            raise
        except FormatError:
            return None
        if not (accepts_pattern if brush else accepts_dib)(layout):
            return None  # GDI draws nothing with it.
        if is_monochrome(layout) and (uses_destination(rop) or blit and not self.turned):
            return None  # A mask, or it has the colours of the text and its background.
        if layout.depth <= 8:
            return self._table(layout, blit=blit)
        return self._direct(layout, legacy=legacy)

    def _table(self, layout: DIBLayout, *, blit: bool) -> tuple[bytes, bytes, int] | None:
        """A bitmap with another table."""
        usage, count = layout.color_usage, 1 << layout.depth
        if usage and self.renewed:
            self.indexed = True
            return None  # It has the colours of the palette.
        if usage == DIB_PAL_COLORS and self.around is None:
            old = tuple(rgb(self.looked_up(PALETTEINDEX << 24 | index)) for index in layout.colors)
        else:
            old = layout.with_palette(LogicalPalette.default().colors()).colors
        old += ((0, 0, 0),) * (count - len(old))
        new = tuple(self.rgb(*color, "bitmaps") for color in old)
        if new == old:
            return None
        header, bits = layout.data[: layout.header_size], layout.data[layout.offset :]
        if blit and new == BLACK_AND_WHITE:  # Which would be the colours of the text.
            new, bits = new[::-1], bytes(byte ^ 0xFF for byte in bits)
        table = b"".join(bytes((*color[::-1], 0)) for color in new)
        if not usage:
            given = layout.data[layout.header_size : layout.offset]
            if not any(table[len(given) :]):
                table = table[: len(given)]
            table = bytearray(table)
            table[3 : len(given) : 4] = given[3::4]
        if len(table) != layout.offset - layout.header_size:
            header = with_fields(header, colors=0)
        return header + bytes(table), bits, 0

    def _direct(self, layout: DIBLayout, *, legacy: bool) -> tuple[bytes, bytes, int] | None:
        """A bitmap with other pixels, in 24 bits if they weren't three bytes for the colours already."""
        plain = layout.compression == Compression.RGB and (layout.depth == 24 or layout.depth == 32 and not legacy)
        size, stride, changes = layout.depth // 8, layout.stride, False

        @lru_cache(maxsize=65536)
        def convert(pixel: bytes) -> bytes:
            nonlocal changes
            old = bitfield_color(int.from_bytes(pixel, "little"), layout.masks)
            new = self.rgb(*old, "bitmaps")
            changes |= new != old
            return bytes(new[::-1]) + (pixel[3:] if plain else b"")

        bits, rows = layout.data[layout.offset :], []
        if not plain:
            bits = bits[: min(len(bits) // stride, layout.height) * stride]
        end = size * layout.width
        for start in range(0, len(bits), stride):
            row = bits[start : start + stride]
            whole = min(end, len(row) // size * size)
            rows += (convert(row[at : at + size]) for at in range(0, whole, size))
            rows.append(row[whole:] if plain else bytes(-3 * layout.width % 4))
        if not changes:
            return None
        if plain:
            return layout.data[: layout.offset], b"".join(rows), layout.color_usage
        height = -layout.height if layout.top_down else layout.height
        return dib_header(layout.width, height, 24), b"".join(rows), 0

    def _with_stock_objects(self, records: list, handles: int) -> list:
        """Stock objects can't change, so others take their place where a metafile selects them.

        GDI+ leaves a black pen as it is, and all that a device context has before the metafile chooses, but for the
        default palette: one with its new colours is selected from the start.
        """
        selected = {record.object_index & ~STOCK_OBJECT for record in records if _selects_stock(record)}
        first, made, places = max(handles, emf.file.object_capacity(records), 1), [], {}
        for number in sorted(selected & {*STOCK_BRUSH_COLORS, WHITE_PEN}):
            old, kind = (0xFFFFFF, "pens") if number == WHITE_PEN else (STOCK_BRUSH_COLORS[number], "brushes")
            if (new := self.color(old, kind)) != old:
                places[number | STOCK_OBJECT] = slot = first + len(places)
                made.append(
                    gdi.CreatePen(slot, PS_SOLID, 0, 0, new)
                    if number == WHITE_PEN
                    else gdi.CreateBrushIndirect(slot, BS_SOLID, new, 0)
                )
        if self.renewed and self.indexed:
            places[STOCK_PALETTE] = slot = first + len(places)
            made.append(variable.CreatePalette(slot, self.entries((*color, 0) for color in DEFAULT_COLORS)))
            if not self.around.renewed:
                made.append(gdi.SelectPalette(slot))
        return made + [
            replace(record, object_index=places.get(record.object_index, record.object_index))
            if _selects_stock(record) or isinstance(record, gdi.SelectPalette)
            else record
            for record in records
        ]


def _default_color(value: int) -> tuple[int, int, int]:
    """What GDI makes of a COLORREF with the default palette."""
    return LogicalPalette.default().colorref(logical_color(value))


def _takes_text_colors(record: wmf_bitmaps.Blit) -> bool:
    if record.source is None or record.source.format != "dib":
        return False
    data = with_info_header(record.source, DIB_RGB_COLORS).data
    dib = read_wmf_dib(data, DIB_RGB_COLORS)[0] if len(data) >= INFO_SIZE else None
    return dib is not None and dib.fields.depth == 1 and dib.table[:8] == MONOCHROME_TABLE


def _selects_stock(record) -> bool:
    return isinstance(record, gdi.SelectObject) and bool(record.object_index & STOCK_OBJECT)


def _makes_palette(record) -> bool:
    return isinstance(record, variable.CreatePalette) or (
        isinstance(record, wmf_variable.CreatePalette) and record.palette.complete
    )


def _selects_palette(record) -> bool:
    """Whether a record selects a palette that the file has made."""
    return isinstance(record, wmf_fixed.SelectPalette) or (
        isinstance(record, gdi.SelectPalette) and not record.object_index & STOCK_OBJECT
    )


def _is_copy(record) -> bool:
    """Whether a record of an EMF holds the same picture as a WMF."""
    start = pack("<II", CommentIdentifier.PUBLIC, PublicComment.WINDOWS_METAFILE)
    return isinstance(record, variable.Comment) and record.data.startswith(start)


def _upright(record: wmf_bitmaps.Blit, info: bytes, bits: bytes) -> wmf_bitmaps.Blit:
    """The record with this bitmap, starting with its last row.

    Where one in a WMF starts with its first row, GDI+ takes a part of it from the wrong rows. So does GDI if it copies
    the last rows without a scale, which nothing else in the file can say.
    """
    header = DIBHeader.read(info)
    height, stride = -header.height, row_bytes(header.width, header.depth)
    rows, y = getattr(record, "src_height", record.height), record.src_y
    if record.rop != SRCCOPY:  # Which alone counts the rows of such a bitmap from its first one.
        y = height - y - rows
    elif y and (record.src_x, y + rows, rows) == (0, height, record.height):
        height = 0
    if height > 0 and header.compression == Compression.RGB and len(bits) >= height * stride and abs(y) < 0x8000:
        info = with_fields(info, height=height)
        bits = b"".join(bits[at : at + stride] for at in range((height - 1) * stride, -1, -stride))
        record = replace(record, src_y=y)
    return replace(record, source=BitmapData("dib", info + bits))
