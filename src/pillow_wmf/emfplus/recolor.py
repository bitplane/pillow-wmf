"""The colours that a program changes in an image while it draws it, with GDI+'s ``ImageAttributes``.

A file has no place for these. GDI+ writes an image that has the new colours
already: a bitmap as another PNG file, and a metafile with other records.
``Recoloring`` makes such images.
"""

from collections.abc import Iterator
from dataclasses import dataclass, fields, replace
from functools import cached_property, lru_cache
from math import floor
from struct import pack

from .. import emf, wmf
from ..binary import FormatError, Limits, ResourceLimitError
from ..bitmap import RejectedBitmap, decode_dib, encode_dib24
from ..constants import BS_HATCHED, BS_PATTERN, BS_SOLID, R2_BLACK, R2_WHITE, SRCCOPY, STOCK_OBJECT
from ..dib_header import Compression, DIBHeader, row_bytes
from ..emf import bitmaps, system, variable
from ..emf import fixed as gdi
from ..emf.constants import CommentIdentifier, PublicComment
from ..emf.dib import pen_dib, record_dib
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
from .brushes import BlendColors
from .constants import MetafileType, UnitType
from .image_files import image_size, recorded_image
from .image_geometry import units_to_pixels
from .images import PLACEABLE_HEADER_SIZE, Bitmap, Image, MetafileImage
from .interpreter import comment_data, interpreted
from .objects import GraphicsObject
from .pixels import UnreadableImage
from .png_files import write_png
from .stream import ObjectAssembler, Payload
from .system import Header, Object, SerializableObject
from .validation import file_header

OPAQUE = 0xFF000000
KEEPS_DESTINATION = 0xAA
FILLS = {0x00: 0, 0xFF: 0xFFFFFF}  # The raster operations that need no brush, by their middle bytes.
PIXEL_ALPHA = 1  # Of the format of a blend, its last byte.
DEEPEST = 16  # Metafiles within metafiles.
PIXELS = UnitType.WORLD, UnitType.DISPLAY, UnitType.PIXEL
INFO_SIZE = 40
FORMAT = SIGNATURE, VERSION  # Of a metafile in a comment.
DIRECT = 24, 32  # Bits of a pixel whose channels are bytes.
RUNS = Compression.RLE4, Compression.RLE8
WHITE_BRUSH, BLACK_PEN = STOCK_OBJECT, STOCK_OBJECT | 7
# The colours of stock objects, as COLORREFs. The last two are the brush and the pen that a program can colour.
STOCK_BRUSHES = {0: 0xFFFFFF, 1: 0xC0C0C0, 2: 0x808080, 3: 0x404040, 4: 0, 18: 0xFFFFFF}
STOCK_PENS = {6: 0xFFFFFF, 7: 0, 19: 0}
COLORS = {"color", "foreground", "background", "center_color", "clamp_color"}
WMF_OBJECTS = {
    wmf_fixed.SelectObject: ("object_index",),
    wmf_fixed.DeleteObject: ("object_index",),
    wmf_fixed.SelectPalette: ("palette",),
    wmf_fixed.SelectClipRegion: ("region",),
    wmf_fixed.PaintRegion: ("region",),
    wmf_fixed.InvertRegion: ("region",),
    wmf_fixed.FillRegion: ("region", "brush"),
    wmf_fixed.FrameRegion: ("region", "brush"),
}


def in_pixels(source, unit: int, before: Bitmap) -> tuple[tuple[float, float, float, float], int]:
    """The part of an image, in pixels unless it is already: the new file has not the resolution of the one ``before``."""
    if unit in PIXELS:
        return source, unit
    across, down = units_to_pixels(unit, image_size(before)[1])
    x, y, width, height = source
    return (x * across, y * down, width * across, height * down), UnitType.PIXEL


def _level(value: float) -> int:
    return min(max(floor(value + 0.5), 0), 255)


@dataclass(frozen=True)
class Recoloring:
    """One change to the colours of an image, which are 0xAARRGGBB.

    ``matrix`` has five rows of five numbers, one after the other: what red,
    green, blue, alpha and the constant 1 add to each of them. ``gamma`` is an
    exponent. ``color_key`` makes the colours between two others transparent,
    and ``remap`` has pairs of an old colour and a new one.
    """

    matrix: tuple[float, ...] | None = None
    gamma: float | None = None
    color_key: tuple[int, int] | None = None
    remap: tuple[tuple[int, int], ...] | None = None

    def __post_init__(self):
        given = [name for name, value in vars(self).items() if value is not None]
        if len(given) != 1:
            if given:
                raise UnsupportedOperation(
                    f"recolor: it is not known in which order GDI+ applies {' and '.join(given)}; give one of them"
                )
            raise ValueError("Recoloring needs a matrix, a gamma, a color_key or a remap")
        if self.matrix is not None:
            object.__setattr__(self, "matrix", tuple(map(float32, self.matrix)))
            if len(self.matrix) != 25 or not all(abs(value) < float("inf") for value in self.matrix):
                raise ValueError("matrix must have 25 finite numbers")
        if self.gamma is not None and not 0 < self.gamma < float("inf"):
            raise ValueError("gamma must be positive")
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

    def color(self, color: int) -> int:
        """What becomes of a colour."""
        alpha, *channels = color.to_bytes(4, "big")
        if self.matrix is not None:
            values = *channels, alpha, 255
            red, green, blue, alpha = (
                _level(sum(value * self.matrix[5 * row + column] for row, value in enumerate(values)))
                for column in range(4)
            )
            return int.from_bytes((alpha, red, green, blue), "big")
        if self.gamma is not None:
            return int.from_bytes((alpha, *(_level(255 * (level / 255) ** self.gamma) for level in channels)), "big")
        if self.color_key is not None:
            low, high = (key.to_bytes(4, "big")[1:] for key in self.color_key)
            keyed = all(first <= level <= last for first, level, last in zip(low, channels, high, strict=True))
            return color & 0xFFFFFF if keyed else color
        return next((new for old, new in self.remap if old == color), color)

    def image(self, image: Image, limits: Limits | None = None, depth: int = 0) -> Image:
        """The image with its new colours, or itself if it has none that change."""
        if isinstance(image, Bitmap):
            return self._bitmap(image)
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

    def _bitmap(self, image: Bitmap) -> Bitmap:
        try:
            pixels = recorded_image(image)
        except UnreadableImage:
            return image  # GDI+ draws nothing for it.
        if pixels.approximation is not None:
            raise UnsupportedOperation(f"recolor: {pixels.approximation}")
        before = [pixels.straight_row(y) for y in range(pixels.height)]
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
            records = self._with_wmf_defaults([self.record(record) for record in kept])
            data = replace(file, records=records).to_bytes(canonical=True)
            return replace(image, data=data[PLACEABLE_HEADER_SIZE:], padding=None)
        header = file_header(file)
        if header is None:
            kept = (record for record in file.records if not _is_copy(record))
            records = self._with_defaults([self.record(record) for record in kept], file.header.handle_count)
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
                    record = self.record(record)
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
        # What the DC has at first counts from the first of its records on.
        return [*records[:first], *self._with_defaults(records[first:], file.header.handle_count)]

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
            yield replace(known, color=self.change.color(known.color))
        elif isinstance(known, (drawing.DrawImage, drawing.DrawImagePoints)) and known.image in self.before:
            source, unit = in_pixels(known.source, known.unit, self.before[known.image])
            yield replace(known, source=source, unit=unit)
        elif getattr(known, "color_brush", False):
            yield replace(known, brush=self.change.color(known.brush))
        else:
            yield record

    def object(self, value: GraphicsObject) -> GraphicsObject:
        """A brush, a pen, an image or attributes with new colours, and any other object as it is."""
        if isinstance(value, Image):
            return self.change.image(value, self.limits, self.depth + 1)
        changes = {}
        for field in fields(value):
            item = getattr(value, field.name)
            if field.name in COLORS:
                item = self.change.color(item)
            elif field.name in ("colors", "surround_colors"):
                item = tuple(map(self.change.color, item))
            elif isinstance(item, BlendColors):
                item = replace(item, colors=tuple(map(self.change.color, item.colors)))
            elif isinstance(item, GraphicsObject):
                item = self.object(item)
            changes[field.name] = item
        return type(value)(**changes)

    # GDI

    def rgb(self, red: int, green: int, blue: int) -> tuple[int, int, int]:
        color = self.change.color(OPAQUE | red << 16 | green << 8 | blue)
        if color < OPAQUE:
            raise UnsupportedOperation(
                "recolor: a colour in a record of GDI, which has no transparent ones, would become transparent"
            )
        return color >> 16 & 0xFF, color >> 8 & 0xFF, color & 0xFF

    def color(self, value: int) -> int:
        """A COLORREF. One that names an entry of a palette with new colours stays."""
        color = logical_color(value)
        if isinstance(color, PaletteIndex) and self.selected:
            return value
        before = LogicalPalette.default().colorref(color)
        after = self.rgb(*before)
        return value if after == before else colorref(after)

    def entries(self, entries) -> tuple:
        return tuple((*self.rgb(*entry[:3]), entry[3]) for entry in entries)

    def record(self, record):
        """A record of either format with its new colours."""
        fill = FILLS.get(rop >> 16 & 0xFF) if isinstance(rop := getattr(record, "rop", None), int) else None
        if isinstance(record, (gdi.SetROP2, wmf_fixed.SetROP2)):
            fill = {R2_BLACK: 0, R2_WHITE: 0xFFFFFF}.get(record.mode)
        if fill is not None:
            if self.color(fill) != fill:
                raise UnsupportedOperation("recolor: a raster operation that fills with black or white itself")
            return record
        if isinstance(record, (gdi.CreateBrushIndirect, wmf_fixed.CreateBrushIndirect)):
            return replace(record, color=self.color(record.color)) if record.style in (BS_SOLID, BS_HATCHED) else record
        if isinstance(record, bitmaps.ExtCreatePen):
            if record.brush_style in (BS_SOLID, BS_HATCHED):
                return replace(record, color=self.color(record.color))
            if record.brush_style == BS_PATTERN:
                return record  # Its bitmap has the colours of the text and its background.
            return self.bitmap_record(record, record.color) if record.bitmap_size else record
        if isinstance(record, variable.GradientFill):
            return replace(record, vertices=tuple(map(self._vertex, record.vertices)))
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
        elif isinstance(record, (wmf_bitmaps.Blit, wmf_bitmaps.StretchDib, wmf_bitmaps.SetDibToDev)):
            usage = getattr(record, "color_usage", 0)
            return self._wmf_bitmap(record, "source", usage, getattr(record, "rop", SRCCOPY))
        elif isinstance(record, wmf_variable.DibCreatePatternBrush) and (
            record.style == BS_PATTERN or _paints_nothing(record.bitmap.data)
        ):
            pass  # The same, or nothing to see.
        elif isinstance(record, (wmf_variable.CreatePatternBrush, wmf_variable.DibCreatePatternBrush)):
            return self._wmf_bitmap(record, "bitmap", getattr(record, "color_usage", 0), SRCCOPY)
        elif isinstance(getattr(record, "color", None), int):
            return replace(record, color=self.color(record.color))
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
        records = [inner.record(old) for old in file.records if comment_data(old) is None]
        records = inner._with_defaults(records, file.header.handle_count)
        data = replace(file, records=tuple(records)).to_bytes(canonical=True)
        start = 28 + 16
        head = pack(
            "<II4iI4I", CommentIdentifier.PUBLIC, PublicComment.MULTIFORMATS, *output, 1, *FORMAT, len(data), start
        )
        return variable.Comment(head + data)

    def _vertex(self, vertex):
        x, y, *channels, alpha = vertex
        before = [channel >> 8 for channel in channels]
        after = self.rgb(*before)
        same = (channel if old == new else new << 8 for channel, old, new in zip(channels, before, after, strict=True))
        return x, y, *same, alpha

    def bitmap_record(self, record, usage: int):
        """A record of an EMF with a bitmap, whose mask stays."""
        if not record.bitmap_size or not record.bits_size:
            return record
        try:
            info = record.bitmap_info
            packed = (pen_dib(record) if isinstance(record, bitmaps.ExtCreatePen) else record_dib(record, info)).data
        except ResourceLimitError:
            raise
        except FormatError:
            return record  # GDI draws nothing with it.
        if isinstance(record, (bitmaps.ExtCreatePen, bitmaps.CreateDIBPatternBrushPt)) and _paints_nothing(packed):
            return record
        changed = self.dib(packed, usage)
        if changed == packed:
            return record
        _check_transfer(record)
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
        changed = self.dib(bitmap.data, usage)
        if changed == bitmap.data:
            return record
        if uses_source(rop) and rop != SRCCOPY:
            raise _mixed()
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
        if header.compression not in (Compression.RGB, Compression.BITFIELDS):
            raise UnsupportedOperation(
                "recolor: a bitmap in a record of GDI that holds a JPEG or PNG file or is in CMYK"
            )
        try:
            pixels = decode_dib(BitmapData("dib", data), max_pixels=DEFAULT_MAX_BITMAP_PIXELS)
        except (FormatError, RejectedBitmap) as error:
            raise UnsupportedOperation(f"recolor: a bitmap that has not all of its pixels: {error}") from None
        before = encode_dib24(pixels, top_down=header.height < 0).data
        after = before[:INFO_SIZE] + self._bits(before[INFO_SIZE:], DIBHeader.read(before))
        return data if after == before else after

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

    # What a device context has before any record says otherwise

    def _defaults(self) -> list[tuple[type, int, int]]:
        """The colours of text and of its background that change, with the names of their calls."""
        return [
            (name, new)
            for name, old in (("SetTextColor", 0), ("SetBkColor", 0xFFFFFF))
            if (new := self.color(old)) != old
        ]

    def _with_defaults(self, records: list, handles: int) -> list:
        """Stock objects can't change, so others take their place."""
        named = {record.object_index for record in records if isinstance(record, gdi.SelectObject)}
        made, places = [], {}
        first = max(handles, emf.file.object_capacity(records), 1)
        for stock in sorted({WHITE_BRUSH, BLACK_PEN, *(index for index in named if index & STOCK_OBJECT)}):
            number, slot = stock & ~STOCK_OBJECT, first + len(places)
            if (old := STOCK_BRUSHES.get(number, STOCK_PENS.get(number))) is None or (new := self.color(old)) == old:
                continue
            brush = number in STOCK_BRUSHES
            made.append(gdi.CreateBrushIndirect(slot, 0, new, 0) if brush else gdi.CreatePen(slot, 0, 0, 0, new))
            places[stock] = slot
        made += (gdi.SelectObject(places[stock]) for stock in (WHITE_BRUSH, BLACK_PEN) if stock in places)
        made += (getattr(gdi, name)(color) for name, color in self._defaults())
        return made + [
            replace(record, object_index=places.get(record.object_index, record.object_index))
            if isinstance(record, gdi.SelectObject)
            else record
            for record in records
        ]

    def _with_wmf_defaults(self, records: list) -> tuple:
        """A WMF numbers its objects by the first free place, so two more at its start move all others."""
        made = [getattr(wmf_fixed, name)(color) for name, color in self._defaults()]
        brush, pen = self.color(0xFFFFFF), self.color(0)
        if (brush, pen) != (0xFFFFFF, 0):
            made += (
                wmf_fixed.CreateBrushIndirect(BS_SOLID, brush, 0),
                wmf_fixed.SelectObject(0),
                wmf_fixed.CreatePenIndirect(0, 0, 0, pen),
                wmf_fixed.SelectObject(1),
            )
            records = [
                replace(record, **{name: getattr(record, name) + 2 for name in WMF_OBJECTS.get(type(record), ())})
                for record in records
            ]
        return *made, *records


def _is_copy(record) -> bool:
    """Whether a record of an EMF holds the same picture as a WMF."""
    start = pack("<II", CommentIdentifier.PUBLIC, PublicComment.WINDOWS_METAFILE)
    return isinstance(record, variable.Comment) and record.data.startswith(start)


def _color_count(header: DIBHeader) -> int:
    return min(header.colors or 1 << header.depth, 1 << header.depth)


def _paints_nothing(data: bytes) -> bool:
    """Whether GDI makes no brush of a bitmap, as of one with masks in a longer header. One in 24 bits would paint."""
    header = DIBHeader.read(data)
    return header.size > INFO_SIZE and header.compression == Compression.BITFIELDS


def _in_text_colors(data: bytes, usage: int) -> bool:
    """Whether a transfer gives a bitmap in black and white the colours of the text and its background."""
    header = DIBHeader.read(data)
    table = data[header.size : header.size + 8]
    black_and_white = table[:3] + table[4:7] == bytes(3) + b"\xff" * 3
    return header.depth == 1 and _color_count(header) == 2 and usage == 0 and black_and_white


def _mixed() -> UnsupportedOperation:
    return UnsupportedOperation("recolor: a bitmap that a raster operation mixes with what is below it")


def _too_deep() -> UnsupportedOperation:
    return UnsupportedOperation("recolor: the metafiles in this one are too deep in each other")


def _check_transfer(record) -> None:
    """Refuse a transfer whose pixels can't change on their own."""
    if isinstance(record, bitmaps.TransparentBlt):
        raise UnsupportedOperation("recolor: a bitmap that is transparent in one of its colours")
    if isinstance(record, bitmaps.AlphaBlend):
        if record.blend >> 24 & PIXEL_ALPHA:
            raise UnsupportedOperation("recolor: a bitmap that is blended by the alpha of its pixels")
        return
    rop = getattr(record, "rop", SRCCOPY)
    if isinstance(record, bitmaps.MaskBlt):
        mixed = rop & 0xFFFFFF != SRCCOPY or rop >> 24 not in (KEEPS_DESTINATION, SRCCOPY >> 16)
    else:
        mixed = uses_source(rop) and rop != SRCCOPY
    if mixed:
        raise _mixed()
