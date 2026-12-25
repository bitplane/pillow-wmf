"""What GDI+ changes alike about the GDI records of an EMF and of a WMF."""

import math
import struct
from contextlib import contextmanager, nullcontext
from dataclasses import fields, replace

from ..constants import COLORONCOLOR, HALFTONE, SRCCOPY
from ..dib_header import Compression, with_fields
from ..font_requests import OUT_TT_ONLY_PRECIS, STOCK_FONTS
from ..numeric import float32 as single
from ..objects import FontRequest
from ..palette import DEFAULT_COLORS
from . import dib_scaling
from .areas import Box
from .constants import InterpolationMode
from .dib import CMYK, CMYK_RLE4, CMYK_RLE8, Dib, table_size

CLIP_STROKE_PRECIS = 2
DEFAULT_GUI_FONT = 17
PALETTEINDEX = 1  # The high byte of a COLORREF that names a palette entry.
# GDI stretches bitmaps that become larger.
MAX_SCALED_PIXELS = 0x7FFFFF
MARGIN = 8  # Pixels that GDI may take from beside the place that a bitmap has on paper.


def no_operation(rop: int) -> bool:
    """Whether GDI+ drops a transfer because its raster operation keeps the destination."""
    return rop & 0xFFFF0000 == 0x00AA0000


def looked_up(value: int, palette) -> int:
    """A COLORREF as GDI+ passes it on: always RGB, with the entries of the ``palette`` looked up."""
    if value >> 24 != PALETTEINDEX:
        return value & 0xFFFFFF
    entry = value & 0xFF
    red, green, blue = palette[entry][:3] if entry < len(palette) else (0, 0, 0)
    return red | green << 8 | blue << 16


def rounded(value: float) -> int:
    """The nearest integer, or what a conversion to a 32-bit one gives out of range."""
    value = single(value + 0.5)
    return math.floor(value) if -(2**31) <= value < 2**31 else -(2**31)


def _clamp(position: int, extent: int, size: int) -> tuple[int, int]:
    """One axis of a source rectangle within the bitmap. The destination stays as it is."""
    position = min(max(position, 0), size)
    if position + extent < 0:
        extent = -position
    if position + extent > size:
        extent = size - position
    return position, extent


def true_type_stock_font(stock: int) -> FontRequest:
    """The TrueType font that GDI+ takes for a stock one, of the same description."""
    values = {item.name: getattr(STOCK_FONTS[stock], item.name) for item in fields(FontRequest)}
    clip_precision = 0 if stock == DEFAULT_GUI_FONT else CLIP_STROKE_PRECIS
    return FontRequest(**values | {"out_precision": OUT_TT_ONLY_PRECIS, "clip_precision": clip_precision})


class GdiPlusRecords:
    """Goes before the player of either format, which gives it ``invoke``, ``levels`` and ``backend``.

    ``interpolation`` is the mode of the target when playback starts. GDI+
    scales bitmaps in it.
    """

    own_stretch_mode = True  # Each bitmap gets the mode that suits it.

    def __init__(self, *args, interpolation: int = InterpolationMode.BILINEAR, **options):
        super().__init__(*args, **options)
        self.interpolation = interpolation
        # GDI+ looks colours up in the selected palette, but never selects it
        # into the DC. Each slot's entries are shared, as palettes are.
        self.palettes: dict[int, list] = {}
        self.palette = list(DEFAULT_COLORS)
        self.background, self.foreground = 0xFFFFFF, 0  # As recorded, whatever RestoreDC does.

    def _device_points(self, *points) -> list[tuple[int, int]]:
        raise NotImplementedError

    # Colours

    def color(self, value: int) -> int:
        return looked_up(value, self.palette)

    def recolored(self, index, record):
        return replace(record, color=self.color(record.color))

    def text_color(self, index, record):
        self.foreground = record.color
        return self.recolored(index, record)

    def background_color(self, index, record):
        self.background = record.color
        return self.recolored(index, record)

    @contextmanager
    def recorded_colors(self, index, kind):
        """Draw with the colours of the records so far, whatever the DC has."""
        self.invoke(index, kind, "save_dc", {})
        self.invoke(index, kind, "set_background_color", {"color": self.background})
        self.invoke(index, kind, "set_text_color", {"color": self.foreground})
        yield
        self.invoke(index, kind, "restore_dc", {"saved_dc": -1})

    def resolve_palette(self, dib: Dib) -> Dib:
        """A bitmap with palette-index colours as one with RGB colours, and any other as it is."""
        if dib.usage != 1:
            return dib
        depth, compression = dib.fields.depth, dib.fields.compression
        if depth > 8 or compression == Compression.BITFIELDS:
            return replace(dib, usage=0)
        if compression in (CMYK, CMYK_RLE8, CMYK_RLE4):
            return dib
        count = table_size(depth, compression, dib.fields.colors, len(dib.header))
        colors = (self.color(PALETTEINDEX << 24 | entry) for entry in struct.unpack_from(f"<{count}H", dib.table))
        table = b"".join(color.to_bytes(3, "big") + b"\0" for color in colors)
        return Dib(with_fields(dib.header, colors=count), table, dib.bits, 0)

    # State and objects

    def restore_dc(self, index, record):
        """An absolute level restores the last one, and a level never saved the first."""
        if not self.levels:
            return None
        level = -1 if record.saved_dc >= 0 else max(record.saved_dc, -len(self.levels))
        return replace(record, saved_dc=level)

    def delete_object(self, index, record):
        if entries := self.palettes.pop(record.object_index, None):
            entries.clear()
        return record

    def create_font(self, index, record):
        return replace(record, font=replace(record.font, out_precision=OUT_TT_ONLY_PRECIS))

    # Bitmaps

    def _device_extent(self, record) -> tuple[int, int] | None:
        """The lengths of a transfer's top and left edge, in whole pixels; None if GDI cannot map them."""
        width, height = abs(record.width), abs(record.height)
        corners = (record.x, record.y), (record.x + width, record.y), (record.x, record.y + height)
        try:
            origin, *ends = self._device_points(*corners)
        except (ArithmeticError, ValueError):
            return None
        return tuple(rounded(single(math.dist(origin, end))) for end in ends)

    def _shown(self, record, size) -> Box | None:
        """Which pixels of a bitmap in its final size can show, with a margin; None if that is not known.

        The bitmap's own pixels are those of the destination but for GDI's rounding.
        """
        surface = getattr(self.backend, "surface", None)
        x, y = record.x, record.y
        corners = (x, y), (x + record.width, y), (x, y + record.height)
        try:
            (left, top), across, down = self._device_points(*corners)
        except (ArithmeticError, ValueError):
            return None
        a, b, c, d = across[0] - left, across[1] - top, down[0] - left, down[1] - top
        area = a * d - b * c
        if not area or surface is None:
            return None
        edges = [
            (x - left, y - top) for x in (-MARGIN, surface.width + MARGIN) for y in (-MARGIN, surface.height + MARGIN)
        ]
        columns = [(x * d - y * c) * size[0] // area for x, y in edges]
        rows = [(y * a - x * b) * size[1] // area for x, y in edges]
        return min(columns) - MARGIN, min(rows) - MARGIN, max(columns) + MARGIN, max(rows) + MARGIN

    def _draw_dib(self, index, record, dib, source):
        """Every transfer with a source is a StretchDIBits, after GDI+ has scaled the bitmap itself."""
        kind, rop = record.kind, record.rop
        x, y, width, height = source
        resolved = self.resolve_palette(dib)
        fields = dib.fields
        if resolved is not dib and fields.depth <= 8 and 0 < fields.image_size < len(dib.bits):
            return
        if fields.depth == 1 and rop != SRCCOPY:
            with self.recorded_colors(index, kind):
                self._stretch_dib(index, record, resolved, source)
            if self.own_stretch_mode:
                self.invoke(index, kind, "set_stretch_mode", {"mode": COLORONCOLOR})
            return
        rows = abs(fields.height)
        size = abs(width), abs(height)
        if 0 in size:
            return
        extent = self._device_extent(record)
        if extent is not None:
            x, width = _clamp(x, width, fields.width)
            y, height = _clamp(y, height, rows)
        if (
            extent not in (None, size)
            and min(size) > 1
            and rows  # GDI draws nothing of a bitmap without any.
            and 0 < extent[0] * extent[1] <= MAX_SCALED_PIXELS
            and self.interpolation != dib_scaling.LEFT_TO_GDI
        ):
            flips = math.copysign(1, source[2]), math.copysign(1, source[3])
            scaled = self._scaled_dib(record, resolved, (x, rows - y - height, width, height), flips, extent)
            if scaled is not None:
                self._stretch_dib(index, record, scaled, (0, 0, *extent))
                return
        self._stretch_dib(index, record, resolved, (x, y, width, height))

    def _scaled_dib(self, record, dib, source, flips, size) -> Dib | None:
        """The bitmap drawn as an image of the size that it has on the device; None if GDI+ leaves it to GDI."""
        # Recording backends have no allowance.
        budget = getattr(self.backend, "geometry", None)
        limit = self.backend.limits.max_bitmap_pixels
        with budget.activate() if budget is not None else nullcontext():
            image = dib_scaling.read(dib.header, dib.table, dib.bits, limit)
            if image is None:
                return None
            shown = self._shown(record, size)
            header, bits = dib_scaling.scaled(image, source, flips, size, self.interpolation, shown)
        return Dib(header, b"", bits, 0)

    def _stretch_dib(self, index, record, dib, source):
        mode = HALFTONE if record.rop == SRCCOPY else COLORONCOLOR
        if self.own_stretch_mode:
            self.invoke(index, record.kind, "set_stretch_mode", {"mode": mode})
        arguments = {
            "x": record.x,
            "y": record.y,
            "width": record.width,
            "height": record.height,
            **dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True)),
            "rop": record.rop,
            "color_usage": dib.usage,
            "source": dib.packed,
        }
        self.invoke(index, record.kind, "stretch_dib", arguments)
