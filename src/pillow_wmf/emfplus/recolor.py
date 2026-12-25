"""The colours that a program changes in an image while it draws it, with GDI+'s ``ImageAttributes``.

A file has no place for these. GDI+ writes an image that has the new colours
already: a bitmap as another PNG file, and a metafile with other records.
``Recoloring`` makes such images.
"""

from collections.abc import Iterator
from dataclasses import dataclass, fields, replace
from functools import cached_property, lru_cache
from math import floor
from struct import pack, unpack

from .. import emf, wmf
from ..binary import FormatError, Limits, ResourceLimitError
from ..bitmap import RejectedBitmap, decode_dib, encode_dib24
from ..constants import BS_HATCHED, BS_PATTERN, BS_SOLID, SRCCOPY, STOCK_OBJECT
from ..dib_header import Compression, DIBHeader, row_bytes, with_fields
from ..emf import bitmaps, system, variable
from ..emf import fixed as gdi
from ..emf.constants import CommentIdentifier, PublicComment
from ..emf.dib import BRUSH_MARKER, pen_dib, record_dib
from ..emf.player import SIGNATURE, VERSION, embedded_metafile
from ..gdi import UnsupportedOperation
from ..limits import DEFAULT_MAX_BITMAP_PIXELS
from ..numeric import float32
from ..objects import BitmapData
from ..paint import uses_source
from ..palette import LogicalPalette, PaletteIndex, colorref, logical_color
from ..wmf import bitmaps as wmf_bitmaps
from ..wmf import fixed as wmf_fixed
from ..wmf import variable as wmf_variable
from ..wmf.embedded import is_chunk
from . import drawing, fixed
from .brushes import BlendColors, Brush
from .constants import MetafileType, UnitType
from .image_files import image_size, recorded_image
from .image_geometry import units_to_pixels
from .images import PLACEABLE_HEADER_SIZE, Bitmap, Image, MetafileImage
from .interpreter import comment_data, interpreted
from .objects import GraphicsObject
from .pens import Pen
from .pixels import UnreadableImage, premultiply, unpremultiplied
from .png_files import write_png
from .stream import ObjectAssembler, Payload
from .system import Header, Object, SerializableObject
from .validation import file_header

OPAQUE = 0xFF000000
DEEPEST = 16  # Metafiles within metafiles.
PIXELS = UnitType.WORLD, UnitType.DISPLAY, UnitType.PIXEL
INFO_SIZE = 40
ALPHA_STAYS = 0.0, 0.0, 0.0, 1.0, 0.0  # A row or a column of a matrix.
KINDS = "bitmaps", "brushes", "pens", "texts"
FORMAT = SIGNATURE, VERSION  # Of a metafile in a comment.
DIRECT = 24, 32  # Bits of a pixel whose channels are bytes.
RUNS = Compression.RLE4, Compression.RLE8
# The colours of stock brushes, as COLORREFs. The last one is the brush that a program can colour.
STOCK_BRUSHES = {0: 0xFFFFFF, 1: 0xC0C0C0, 2: 0x808080, 3: 0x404040, 4: 0, 18: 0xFFFFFF}
WHITE_PEN = 6
SRCPAINT = 0x00EE0086
SRCAND = 0x008800C6
MASKED_HEADERS = 40, 108, 124  # Those where GDI+ looks for masks. It passes over the ones in 52 or 56 bytes.
TEN_BITS = 0x3FF, 0xFFC00, 0x3FF00000
MASKS = {16: ((0xF800, 0x7E0, 0x1F), (0x7C00, 0x3E0, 0x1F)), 32: ((0xFF0000, 0xFF00, 0xFF),)}
# GDI+ leaves the bitmaps of these as they are, as it does those of SetDibToDev and the colours of gradients.
KEPT = bitmaps.AlphaBlend, bitmaps.TransparentBlt, bitmaps.MaskBlt, bitmaps.PlgBlt, bitmaps.SetDIBitsToDevice
COLORS = {"color", "foreground", "background", "center_color", "clamp_color"}
COLORED = (
    ((gdi.CreatePen, wmf_fixed.CreatePenIndirect), "pens"),
    ((gdi.SetTextColor, wmf_fixed.SetTextColor), "texts"),
)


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
    GDI+ takes the text of EMF+ for its brush.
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

    def __post_init__(self):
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

    def of(self, kind: str) -> "Recoloring":
        """What changes the bitmaps, brushes, pens or texts."""
        change = getattr(self, kind)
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

    def image(self, image: Image, limits: Limits | None = None, depth: int = 0) -> Image:
        """The image with its new colours, or itself if it has none that change."""
        if isinstance(image, Bitmap):
            return self.of("bitmaps")._bitmap(image)
        if depth == DEEPEST:
            raise _too_deep()
        return _Metafiles(self, limits if limits is not None else Limits(), depth).image(image)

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


class _Metafiles:
    """Gives the records of one metafile the new colours, so that both halves of a dual file have them."""

    def __init__(self, change: Recoloring, limits: Limits, depth: int):
        self.change, self.limits, self.depth = change, limits, depth
        # Whether the palette of the file is selected, whose entries have new colours. The default one keeps its own.
        self.selected = False
        self.transformed = False
        self.before: dict[int, Bitmap] = {}  # The images with their old colours, by their slots.

    def image(self, image: MetafileImage) -> MetafileImage:
        try:
            file = image.metafile(self.limits)
        except ResourceLimitError:
            raise
        except FormatError:
            return image  # GDI+ draws nothing for it.
        if isinstance(file, wmf.Metafile):
            # A metafile of the other kind in comments has the old colours, for programs that would take it instead.
            # An EMF can have one as well.
            kept = (record for record in file.records if not is_chunk(record))
            records = tuple(self.records(kept))
            data = replace(file, records=records).to_bytes(canonical=True)
            return replace(image, data=data[PLACEABLE_HEADER_SIZE:], padding=None)
        header = file_header(file)
        if header is None:
            kept = (record for record in file.records if not _is_copy(record))
            records = self._with_stock_brushes(self.records(kept), file.header.handle_count)
        else:
            records = self._with_emf_plus(file, header)
            if header.dual:
                image = replace(image, metafile_type=MetafileType.EMF_PLUS_ONLY)
        data = replace(file, records=tuple(records)).to_bytes(canonical=True)
        return replace(image, data=data, padding=None)

    # EMF+

    def _with_emf_plus(self, file: emf.Metafile, header: Header) -> list:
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
                    records += self.records([record])
                    continue
                elif header.dual and not isinstance(record, variable.Eof):
                    continue
                records.append(record)
                continue
            payload = Payload.from_bytes(data, limits=self.limits)
            changed = [new for old in payload.records for new in self.emf_plus(old, objects)]
            lent = any(isinstance(old, fixed.GetDC) for old in payload.records)
            records.append(variable.Comment(Payload(changed, payload.trailing).to_bytes()))
        if first is None:
            return records
        return [*records[:first], *self._with_stock_brushes(records[first:], file.header.handle_count)]

    def emf_plus(self, record, objects: ObjectAssembler) -> Iterator:
        whole = objects.add(record)
        if isinstance(whole, Object):
            value = whole.interpret()
            changed = value if value is None else self.object(value)
            self.before.pop(whole.object_id, None)
            if isinstance(value, Bitmap) and changed is not value:
                self.before[whole.object_id] = value
            if changed == value:
                yield from whole.split()
            else:
                yield from Object.create(whole.object_id, changed).split()
            return
        if whole is None:
            return
        known = interpreted(record)
        if isinstance(known, SerializableObject):
            raise UnsupportedOperation("recolor: a metafile whose own images have effects")
        if isinstance(known, Header) and known.dual:
            yield replace(known, dual=False)
        elif isinstance(known, fixed.Clear):
            self.check_kind("clears")
            yield replace(known, color=self.change.color(known.color))
        elif isinstance(known, (drawing.DrawImage, drawing.DrawImagePoints)) and known.image in self.before:
            source, unit = in_pixels(known.source, known.unit, self.before[known.image])
            yield replace(known, source=source, unit=unit)
        elif getattr(known, "color_brush", False):
            yield replace(known, brush=self.change.of("brushes").color(known.brush))
        else:
            yield record

    def check_kind(self, name: str) -> None:
        if self.change.by_kind:
            raise UnsupportedOperation(
                f"recolor: it is not known whether GDI+ changes {name} as brushes, pens or neither"
            )

    def object(self, value: GraphicsObject, change: Recoloring | None = None) -> GraphicsObject:
        """A brush, a pen, an image or attributes with new colours, and any other object as it is."""
        if isinstance(value, MetafileImage):
            self.check_kind("metafiles in others")
        if change is None:
            change = self.change.of(
                "pens" if isinstance(value, Pen) else "brushes" if isinstance(value, Brush) else "bitmaps"
            )
        if isinstance(value, Bitmap):
            return change._bitmap(value, nested=True)
        if isinstance(value, MetafileImage):
            return self.change.image(value, self.limits, self.depth + 1)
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
                item = self.object(item, change)
            changes[field.name] = item
        return type(value)(**changes)

    # GDI

    def rgb(self, red: int, green: int, blue: int, kind: str = "bitmaps") -> tuple[int, int, int]:
        """A colour of GDI has no alpha, so GDI+ drops that of the new one, and a colour key does nothing."""
        color = self.change.of(kind).color(OPAQUE | red << 16 | green << 8 | blue)
        return color >> 16 & 0xFF, color >> 8 & 0xFF, color & 0xFF

    def color(self, value: int, kind: str) -> int:
        """A COLORREF. One that names an entry of a palette with new colours stays."""
        color = logical_color(value)
        if isinstance(color, PaletteIndex) and self.selected:
            return value
        before = LogicalPalette.default().colorref(color)
        after = self.rgb(*before, kind)
        return value if after == before else colorref(after)

    def entries(self, entries) -> tuple:
        self.check_kind("palettes")
        return tuple((*self.rgb(*entry[:3]), entry[3]) for entry in entries)

    def records(self, records) -> list:
        return [self.record(record) for record in records if not _is_lost(record)]

    def record(self, record):
        """A record of either format with its new colours."""
        if isinstance(record, (gdi.CreateBrushIndirect, wmf_fixed.CreateBrushIndirect)):
            return (
                replace(record, color=self.color(record.color, "brushes"))
                if record.style in (BS_SOLID, BS_HATCHED)
                else record
            )
        if isinstance(record, bitmaps.ExtCreatePen):
            if record.brush_style in (BS_SOLID, BS_HATCHED):
                return replace(record, color=self.color(record.color, "pens"))
            if record.brush_style == BS_PATTERN:
                return self._pattern_pen(record)
            return self.bitmap_record(record, record.color) if record.bitmap_size else record
        if isinstance(record, (variable.CreatePalette, variable.SetPaletteEntries)):
            return replace(record, entries=self.entries(record.entries))
        if isinstance(record, wmf_variable.PaletteRecord):
            return replace(record, palette=replace(record.palette, entries=self.entries(record.palette.entries)))
        if isinstance(record, variable.Comment):
            return self._embedded(record)
        if isinstance(record, (system.GlsRecord, system.GlsBoundedRecord)):
            raise UnsupportedOperation("recolor: a drawing of OpenGL")
        if isinstance(record, (gdi.SetWorldTransform, gdi.ModifyWorldTransform)):
            self.transformed = True
        elif isinstance(record, gdi.SelectPalette):
            self.selected = not record.object_index & STOCK_OBJECT
        elif isinstance(record, wmf_fixed.SelectPalette):
            self.selected = True
        elif isinstance(record, bitmaps.CreateMonoBrush):
            pass  # It has the colours of the text and its background.
        elif isinstance(record, bitmaps.BitmapRecord):
            return self.bitmap_record(record, record.usage)
        elif isinstance(record, (wmf_bitmaps.Blit, wmf_bitmaps.StretchDib)):
            usage = getattr(record, "color_usage", 0)
            return self._wmf_bitmap(record, "source", usage, getattr(record, "rop", SRCCOPY))
        elif isinstance(record, wmf_variable.DibCreatePatternBrush) and record.style == BS_PATTERN:
            pass  # The same.
        elif isinstance(record, (wmf_variable.CreatePatternBrush, wmf_variable.DibCreatePatternBrush)):
            return self._wmf_bitmap(record, "bitmap", getattr(record, "color_usage", 0), SRCCOPY)
        elif isinstance(getattr(record, "color", None), int):
            kind = next((kind for types, kind in COLORED if isinstance(record, types)), None)
            if kind is None:
                self.check_kind("single pixels, floods and the background of text")
            return replace(record, color=self.color(record.color, kind or "brushes"))
        return record

    def _embedded(self, record: variable.Comment) -> variable.Comment:
        """A comment with the one metafile in it that GDI plays, or as it is."""
        if (found := embedded_metafile(record)) is None:
            return record
        output, data = found
        if self.depth + 1 >= DEEPEST:
            raise _too_deep()
        try:
            file = emf.Metafile.from_bytes(data, limits=self.limits, stop_at_invalid_size=True)
        except ResourceLimitError:
            raise
        except FormatError:
            return record
        inner = _Metafiles(self.change, self.limits, self.depth + 1)
        records = inner.records(old for old in file.records if comment_data(old) is None)
        records = inner._with_stock_brushes(records, file.header.handle_count)
        data = replace(file, records=tuple(records)).to_bytes(canonical=True)
        start = 28 + 16
        head = pack(
            "<II4iI4I", CommentIdentifier.PUBLIC, PublicComment.MULTIFORMATS, *output, 1, *FORMAT, len(data), start
        )
        return variable.Comment(head + data)

    def bitmap_record(self, record, usage: int):
        """A record of an EMF with a bitmap, whose mask stays."""
        if isinstance(record, KEPT) or not record.bitmap_size or not record.bits_size:
            return record
        try:
            info = record.bitmap_info
            packed = (pen_dib(record) if isinstance(record, bitmaps.ExtCreatePen) else record_dib(record, info)).data
        except ResourceLimitError:
            raise
        except FormatError:
            return record  # GDI draws nothing with it.
        if isinstance(record, (bitmaps.ExtCreatePen, bitmaps.CreateDIBPatternBrushPt)):
            header = DIBHeader.read(packed)
            if header.size > INFO_SIZE and header.compression == Compression.BITFIELDS:
                raise UnsupportedOperation(
                    "recolor: it is not known whether an EMF gets a brush of a bitmap whose header has masks"
                )
        if not uses_source(getattr(record, "rop", SRCCOPY)):
            return record
        changed = self.dib(packed, usage)
        if changed == packed:
            return record
        if _is_mask(packed, usage, getattr(record, "rop", SRCCOPY)):
            return record
        if isinstance(record, (bitmaps.BitBlt, bitmaps.StretchBlt)) and _in_text_colors(packed, usage):
            if self.transformed:
                raise UnsupportedOperation(
                    "recolor: a bitmap in black and white whose colours depend on how it is turned"
                )
            return record
        header = DIBHeader.read(changed)
        start = header.size + 4 * (_color_count(header) if header.depth <= 8 else header.colors)
        if header.depth <= 8:
            return self._in_place(record, (changed[:start] + info[start:])[: len(info)], record.bits)
        return self._in_place(record, changed[:start], changed[start:])

    @staticmethod
    def _pattern_pen(record: bitmaps.ExtCreatePen) -> bitmaps.ExtCreatePen:
        """A pen of a bitmap without colours, as GDI records it again: with a mark that it makes no pen of."""
        if not record.bitmap_size:
            return record
        start = record.bitmap_offset - record.data_offset()
        return replace(record, data=record.data[:start] + BRUSH_MARKER + record.data[start + len(BRUSH_MARKER) :])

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

    def _wmf_bitmap(self, record, name: str, usage: int, rop: int):
        bitmap = getattr(record, name)
        if bitmap is None:
            return record
        if bitmap.format != "dib":
            planes, depth = bitmap.data[8:10]
            if planes * depth == 1:
                return record  # It has the colours of the text and its background.
            raise UnsupportedOperation("recolor: a bitmap of a device, whose colours only that knows")
        if not uses_source(rop):
            return record
        changed = self.dib(bitmap.data, usage)
        if isinstance(record, wmf_bitmaps.Blit):
            changed = _upright(changed, usage)
        if changed == bitmap.data:
            return record
        if _is_mask(bitmap.data, usage, rop):
            return record
        if isinstance(record, wmf_bitmaps.Blit) and _in_text_colors(bitmap.data, usage):
            return record
        return replace(record, **{name: BitmapData("dib", changed)})

    def dib(self, data: bytes, usage: int) -> bytes:
        """A bitmap with its colours or masks and its bits after its header."""
        header = DIBHeader.read(data) if len(data) >= INFO_SIZE else None
        if header is None or header.size < INFO_SIZE:
            raise UnsupportedOperation("recolor: a bitmap with a header of OS/2")
        start = header.size
        if header.depth <= 8 and header.compression in (Compression.RGB, *RUNS):
            if usage:
                if self.selected:
                    return data  # It has the colours of the palette.
                raise UnsupportedOperation("recolor: a bitmap with the colours of the default palette")
            table = data[start : start + 4 * _color_count(header)]
            colors = (table[at : at + 4] for at in range(0, len(table) - 3, 4))
            return data[:start] + b"".join(map(self._quad, colors)) + data[start + len(table) // 4 * 4 :]
        if header.compression == Compression.RGB and header.depth in DIRECT:
            start += 4 * header.colors
            return data[:start] + self._bits(data[start:], header)
        if header.compression in (Compression.JPEG, Compression.PNG):
            return data  # GDI+ leaves these as they are.
        if header.compression not in (Compression.RGB, Compression.BITFIELDS):
            raise UnsupportedOperation("recolor: a bitmap in CMYK in a record of GDI")
        read = _as_read(data, header)
        try:
            pixels = decode_dib(BitmapData("dib", read), max_pixels=DEFAULT_MAX_BITMAP_PIXELS)
        except (FormatError, RejectedBitmap) as error:
            raise UnsupportedOperation(f"recolor: a bitmap that has not all of its pixels: {error}") from None
        before = encode_dib24(pixels, top_down=header.height < 0).data
        after = before[:INFO_SIZE] + self._bits(before[INFO_SIZE:], DIBHeader.read(before))
        return data if after == before and read is data else after

    def _quad(self, color: bytes) -> bytes:
        """Blue, green, red, and a byte that stays."""
        blue, green, red = color[:3]
        return bytes(reversed(self.rgb(red, green, blue))) + color[3:]

    def _bits(self, bits: bytes, header: DIBHeader) -> bytes:
        size, stride = header.depth // 8, row_bytes(header.width, header.depth)
        convert = lru_cache(maxsize=65536)(self._quad)
        rows = []
        for start in range(0, len(bits), max(stride, 1)):
            row = bits[start : start + stride]
            end = min(size * header.width, len(row) // size * size)
            rows += (convert(row[at : at + size]) for at in range(0, end, size))
            rows.append(row[end:])
        return b"".join(rows)

    def _with_stock_brushes(self, records: list, handles: int) -> list:
        """Stock brushes can't change, so others take their place where a metafile selects them.

        GDI+ leaves a black pen as it is, and all that a device context has before the metafile chooses.
        """
        selected = {record.object_index & ~STOCK_OBJECT for record in records if _selects_stock(record)}
        if WHITE_PEN in selected and self.color(0xFFFFFF, "pens") != 0xFFFFFF:
            raise UnsupportedOperation("recolor: it is not known whether GDI+ changes the white pen that GDI has")
        first, made, places = max(handles, emf.file.object_capacity(records), 1), [], {}
        for number in sorted(selected & STOCK_BRUSHES.keys()):
            if (new := self.color(old := STOCK_BRUSHES[number], "brushes")) != old:
                places[number | STOCK_OBJECT] = slot = first + len(places)
                made.append(gdi.CreateBrushIndirect(slot, BS_SOLID, new, 0))
        return made + [
            replace(record, object_index=places.get(record.object_index, record.object_index))
            if _selects_stock(record)
            else record
            for record in records
        ]


def _selects_stock(record) -> bool:
    return isinstance(record, gdi.SelectObject) and bool(record.object_index & STOCK_OBJECT)


def _is_copy(record) -> bool:
    """Whether a record of an EMF holds the same picture as a WMF."""
    start = pack("<II", CommentIdentifier.PUBLIC, PublicComment.WINDOWS_METAFILE)
    return isinstance(record, variable.Comment) and record.data.startswith(start)


def _color_count(header: DIBHeader) -> int:
    return min(header.colors or 1 << header.depth, 1 << header.depth)


def _as_read(data: bytes, header: DIBHeader) -> bytes:
    """A bitmap in 16 or 32 bits whose pixels say what GDI+ reads there, which with some masks isn't what GDI does."""
    start = header.size
    if header.compression == Compression.RGB:
        raise UnsupportedOperation("recolor: it is not known whether GDI+ keeps a bitmap in 16 bits without masks")
    if header.size not in MASKED_HEADERS:
        return with_fields(data[:INFO_SIZE], size=INFO_SIZE, compression=Compression.RGB) + data[start:]
    masks = unpack("<3I", data[INFO_SIZE:].ljust(12, b"\0")[:12])
    if masks in MASKS.get(header.depth, ()):
        return data
    if header.depth != 32 or masks != TEN_BITS or header.size == INFO_SIZE:
        raise UnsupportedOperation("recolor: it is not known how GDI+ reads a bitmap with these masks")
    # The lowest byte is all three channels.
    start += 4 * header.colors
    grays = b"".join(bytes((low, low, low, 0)) for low in data[start::4])
    return with_fields(data[:INFO_SIZE], size=INFO_SIZE, compression=Compression.RGB, colors=0) + grays


def _upright(data: bytes, usage: int) -> bytes:
    """The same bitmap, starting with its last row.

    Where one in a WMF starts with its first row, GDI+ takes a part of it from the wrong rows, but not if it has
    recorded it with new colours.
    """
    header = DIBHeader.read(data)
    if header.height >= 0 or header.compression not in (Compression.RGB, Compression.BITFIELDS):
        return data
    height, stride = -header.height, row_bytes(header.width, header.depth)
    count = _color_count(header) if header.depth <= 8 else header.colors
    start = header.size + count * {0: 4, 1: 2}.get(usage, 0)
    if header.compression == Compression.BITFIELDS and header.size == INFO_SIZE:
        start += 12
    end = start + height * stride
    if len(data) < end:
        return data
    rows = (data[at : at + stride] for at in range(end - stride, start - 1, -stride))
    return with_fields(data[:start], height=height) + b"".join(rows)


def _is_lost(record) -> bool:
    """Whether GDI+ has no record for this one in the metafile with the new colours, and GDI would draw it."""
    if isinstance(record, bitmaps.MaskBlt):
        # GDI doesn't record one whose bitmap is turned, but plays it where the bitmap isn't used.
        return bool(record.bits_size and (record.src_m12 or record.src_m21))
    if isinstance(record, bitmaps.StretchDIBits) and record.rop == SRCAND and record.bits_size:
        try:
            header = DIBHeader.read(record.bitmap_info)
        except FormatError:
            return False
        return (header.size, header.depth, header.compression) == (INFO_SIZE, 16, Compression.RGB)
    return False


def _in_text_colors(data: bytes, usage: int) -> bool:
    """Whether a transfer gives a bitmap in black and white the colours of the text and its background."""
    header = DIBHeader.read(data)
    table = data[header.size : header.size + 8]
    black_and_white = table[:3] + table[4:7] == bytes(3) + b"\xff" * 3
    return header.depth == 1 and _color_count(header) == 2 and usage == 0 and black_and_white


def _is_mask(data: bytes, usage: int, rop: int) -> bool:
    """Whether a raster operation adds a bitmap in black and white, which keeps its colours then."""
    if not uses_source(rop) or rop == SRCCOPY or not _in_text_colors(data, usage):
        return False
    if rop != SRCPAINT:
        raise UnsupportedOperation(
            "recolor: a bitmap in black and white that a raster operation mixes with what is below it"
        )
    return True


def _too_deep() -> UnsupportedOperation:
    return UnsupportedOperation("recolor: the metafiles in this one are too deep in each other")
