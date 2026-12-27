"""What GDI's bitmap and pattern transfers draw, prepared without changing pixels or drawing state."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from functools import cache, reduce
from operator import or_
from typing import TYPE_CHECKING, Protocol

from PIL import Image, ImageChops

from .bitmap import DECODED, DIBLayout, IndexedBitmap, RGBBitmap, encode_dib24, read_dib, valid_masks
from .bitmap16 import read_bitmap16
from .blit import BlitAxis, EdgeStretchAxis, StretchAxis
from .budget import charge_painting
from .clip import ClipRegion, PolygonRegion, RegionMask
from .color_adjustment import AdjustedBitmap, ColorAdjustment
from .color_engine import MappedBitmap, MappedView, colour_lookup
from .constants import BLACKONWHITE, COLORONCOLOR, HALFTONE, SRCCOPY, WHITEONBLACK
from .dib_header import CORE_SIZE, INFO_SIZE, RUNS, Compression
from .gdi import InvalidOperation
from .halftone import (
    HalftoneExpansion,
    HalftoneMode,
    classify_content,
    fixup_candidate,
    halftone_bitmap,
    output_bounds,
)
from .halftone_alpha import alpha_blend, constant_blend, unpremultiplied
from .halftone_fixup import fixup_bitmap
from .mapping import Mapping
from .objects import PlayedSource
from .paint import pattern_rop2
from .palette import LogicalPalette, PaletteIndex, logical_color
from .sources import Source
from .surface import Surface
from .turned_bits import TurnedBits, parallelogram
from .turned_transfer import SHOWN, Placement, SmoothedPicture, TurnedColors, TurnedPicture, TurnedTransfer

if TYPE_CHECKING:
    from .raster_paint import RasterPainter

# The calls that ``TransferPreparation`` has a method for.
TRANSFER_CALLS = frozenset(
    (
        "pat_blt",
        "bit_blt",
        "stretch_blt",
        "dib_bit_blt",
        "dib_stretch_blt",
        "stretch_dib",
        "set_dib_to_device",
        "mask_blt",
        "plg_blt",
        "transparent_blt",
        "alpha_blend",
    )
)


class FailedTransfer(Exception):
    """A transfer that GDI refuses: the call fails without effect."""


class Transfer(Protocol):
    """What a call was found to draw."""

    def draw(self, painter: RasterPainter) -> None: ...


class EmptyTransfer:
    """A transfer that succeeds and draws nothing."""

    def draw(self, painter: RasterPainter) -> None:
        pass


NOTHING = EmptyTransfer()


@dataclass(frozen=True)
class PatternTransfer:
    """The brush on a logical rectangle, by a ROP3 that reads no source."""

    x: int
    y: int
    width: int
    height: int
    operation: int

    def draw(self, painter: RasterPainter) -> None:
        painter.pat_blt(self.x, self.y, self.width, self.height, self.operation)


@dataclass(frozen=True)
class SourceTransfer:
    """A source bound for the device pixels of two axes, by a ROP3."""

    bitmap: Source
    horizontal: BlitAxis | StretchAxis
    vertical: BlitAxis | StretchAxis
    operation: int
    # A rectangle to draw in where it is outside the source too, as if that were black there.
    pad_bounds: tuple[int, int, int, int] | None = None
    # A mask that is read at source positions, and the ROP3 where it is 0.
    mask: tuple[TransferMask, int] | None = None
    # The axes of the mask of a smoothed copy, which shows a pixel if any bit of its runs is 1.
    mask_axes: tuple[StretchAxis, StretchAxis] | None = None
    # A stretch mode, if not the DC's.
    mode: int | None = None
    # ``blend(source, destination, x, y)`` gives each pixel that a copy writes.
    blend: Callable | None = None
    # What the source's levels of gray stand for, if these are indices.
    colors: tuple[tuple[int, int, int], ...] | None = None

    @property
    def stretched(self) -> bool:
        return isinstance(self.horizontal, StretchAxis) or isinstance(self.vertical, StretchAxis)

    def draw(self, painter: RasterPainter) -> None:
        if painter.has_brush_for(self.operation, self.mask[1] if self.mask is not None else None):
            painter.source_blt(self)


@dataclass(frozen=True)
class AlphaTransfer:
    """A source to mix with the destination. ``alpha`` is a byte per pixel, or None for ``constant`` only."""

    bitmap: RGBBitmap
    alpha: bytes | None
    horizontal: BlitAxis | StretchAxis
    vertical: BlitAxis | StretchAxis
    constant: int

    def draw(self, painter: RasterPainter) -> None:
        painter.alpha_blt(self)


@dataclass(frozen=True)
class TransferMask:
    """The 1-bpp mask of a MaskBlt or PlgBlt, whose rows count from its top one whichever way up the source is."""

    bitmap: DIBLayout
    left: int
    top: int
    # Which way it goes along x and y from there: 1, or -1 if it is mirrored.
    steps: tuple[int, int] = (1, 1)

    def row_reader(self, columns: Iterable[tuple[int, ...]], operation: Callable = or_) -> Callable[..., bytes]:
        """A function from rows of the transfer to a byte for each pixel, which reads some of its columns: 255 or 0.

        It is what ``operation``, AND or OR, makes of all the bits that a pixel
        reads. They are 0 all around the mask, and for a pixel that reads none.
        """
        width, height = self.bitmap.width, self.bitmap.height
        places = [[self.left + x * self.steps[0] for x in xs] for xs in columns]
        places = [[x if 0 <= x < width else width for x in xs] or [width] for xs in places]
        single = [xs[0] for xs in places] if max(map(len, places), default=1) == 1 else None
        chosen = max if operation is or_ else min

        def line(y):
            y = self.top + y * self.steps[1]
            return self.bitmap.bit_row(y) + b"\0" if 0 <= y < height else bytes(width + 1)

        @cache  # Enlargements and patterns repeat rows, which may be far wider than what is read of them.
        def read(rows):
            if len(rows) < 2:
                row = line(rows[0]) if rows else bytes(width + 1)
            else:
                row = reduce(operation, (int.from_bytes(line(y)) for y in rows)).to_bytes(width + 1)
            return bytes([row[x] for x in single] if single else [chosen([row[x] for x in xs]) for xs in places])

        return read

    def opacity(self, left, top, width, height) -> bytes:
        """For a source of this size, whose mask starts at this position in it: a byte per pixel, 255 if that is 1."""
        shown = Image.new("L", (width, height))
        shown.paste(self.bitmap.bits(), (left - self.left, top - self.top))
        return shown.tobytes()

    def holds(self, width, height) -> bool:
        """Whether a transfer of this logical size stays within the mask."""
        across, down = sorted((self.left, self.left + width)), sorted((self.top, self.top + height))
        return across[0] >= 0 and across[1] <= self.bitmap.width and down[0] >= 0 and down[1] <= self.bitmap.height


@dataclass(frozen=True)
class MaskedPattern:
    """A MaskBlt without a source: each mask bit picks the foreground or background pattern ROP.

    A scaled or mirrored page leaves the mask as it is, and a turned one
    turns it. Windows counts what a clip cuts off the left and the top
    twice, so the mask moves that far, and it starts again where it runs
    out. It must hold the size of the source, though that isn't read.
    """

    rectangle: tuple[int, int, int, int]
    mask: TransferMask
    foreground: int
    background: int
    # The mask on a turned page, unless the size is empty.
    turned: TurnedBits | None

    def draw(self, painter: RasterPainter) -> None:
        mask, turned, state = self.mask, self.turned, painter.state
        if not painter.has_brush_for(self.foreground, self.background):
            return
        x, y, width, height = self.rectangle
        bounds = 0, 0, painter.surface.width, painter.surface.height
        clip = state.clip.within(bounds)
        if state.mapping.rotated:
            if turned is None:
                return
            box = turned.box
            across, down = box[2] - box[0], box[3] - box[1]
            # A mirrored size leaves the mask's own offset in place.
            offset_x, offset_y = max(0, -width) and mask.left, max(0, -height) and mask.top
            if across - offset_x < abs(width) or down - offset_y < abs(height):
                return
            clip = clip.intersection(PolygonRegion((parallelogram(turned.corners),)).clipped(bounds))
        else:
            (x0, y0), (x1, y1) = state.mapping.device_point(x, y), state.mapping.device_point(x + width, y + height)
            box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            across, down = mask.bitmap.width, mask.bitmap.height
            offset_x, offset_y = mask.left + min(0, width), mask.top + min(0, height)
        if box[0] >= box[2] or box[1] >= box[3]:
            return
        clip = clip.clipped(box)
        if not clip.bands:
            return
        window = left, top, right, bottom = clip.bounds
        offset_x, offset_y = offset_x + left - box[0], offset_y + top - box[1]
        if turned is not None:
            bits = turned.rows(window, (offset_x, offset_y))
        else:
            columns = range(left - box[0], right - box[0])
            read = TransferMask(mask.bitmap, 0, 0).row_reader(((x + offset_x) % across,) for x in columns)
        for y in range(top, bottom):
            charge_painting(right - left)
            marks = bits[y - top].translate(SHOWN) if turned is not None else read(((y - box[1] + offset_y) % down,))
            for start, end in clip.spans(y):
                part = marks[start - left : end - left]
                painter.rop_run(y, start, bytes(3 * len(part)), self.foreground, part, self.background)


def device_indexes(layout) -> bool:
    """Whether the pixels are indexes into the palette of a device of their depth, which the display is not."""
    return layout.color_usage == 2 and layout.depth != 32


def accepts_dib(layout):
    # The native reference surface is a 32-bit RGB DIB. PAL_INDICES avoids
    # colour translation and requires matching source/device pixel depths.
    # JPEG, PNG, alpha bit fields, CMYK, 2- and 64-bit sources and OS/2
    # Huffman or RLE24 sources do not draw on it.
    return (
        layout.header_size != CORE_SIZE
        and layout.compression in DECODED
        and layout.depth in (1, 4, 8, 16, 24, 32)
        and not (layout.header_size == 64 and layout.compression == Compression.BITFIELDS)
        and not device_indexes(layout)
    )


def device_band(layout, args) -> tuple[int, int] | None:
    """How many of the bitmap's first scans SetDIBitsToDevice draws, and which row of them comes to its top.

    None if it draws nothing.
    """
    start, count, height = args["start_scan"], args["scan_count"], args["height"]
    # This operation accepts a complete packed DIB, even for a scan band.
    # Short buffers are rejected regardless of SizeImage.
    if (
        not accepts_dib(layout)
        or not layout.complete
        or (layout.compression in RUNS and (layout.top_down or not layout.image_size))
        or args["width"] <= 0
        or height <= 0
        or not count
        or start >= layout.height
    ):
        return None
    if layout.compression in RUNS:
        start, count = 0, layout.height
    if not layout.top_down:
        count = min(count, layout.height - start)
    return min(count, layout.height), start + count - args["src_y"] - height


def accepts_pattern(layout):
    """Whether a pattern brush made of the DIB draws; compressed ones and masks within a longer header do not."""
    return (
        accepts_dib(layout)
        and layout.compression not in RUNS
        and not (layout.header_size > INFO_SIZE and layout.compression == Compression.BITFIELDS)
    )


def is_monochrome(layout) -> bool:
    """Whether DIB[STRETCH]BITBLT makes a monochrome bitmap of a DIB, which it does for a canonical black/white table."""
    return layout.depth == 1 and layout.colors == ((0, 0, 0), (255, 255, 255))


def monochrome_pattern(layout):
    """The pixels of the monochrome brush that a WMF makes of a DIB, or None: GDI makes no such bitmap top-down."""
    if not accepts_dib(layout) or layout.top_down:
        return None
    if layout.depth in (16, 32) and layout.compression == Compression.RGB:
        # Playback leaves room for three channel masks before the bits, which only bit fields have.
        layout = replace(layout, offset=layout.offset + 12, data=layout.data + bytes(12))
    return layout.monochrome()


def _plays_as_scans(source) -> bool:
    """Whether Windows copies this source of a blit with StretchDIBits, as for a WMF, and not from a bitmap in a DC."""
    return not isinstance(source, PlayedSource) or source.from_wmf


def _others(value, bits):
    """A table that is 0 for the values of a channel that are this one in so many bits, and 255 for the others."""
    unread = max(8 - bits, 0)
    return [255 * (other >> unread != value >> unread) for other in range(256)]


@dataclass(frozen=True)
class Marks:
    """A byte for each pixel of a large picture in shades of grey, which is read when it is asked for."""

    bitmap: IndexedBitmap

    def __getitem__(self, part: slice) -> bytes:
        """Part of one row."""
        y, left = divmod(part.start, self.bitmap.width)
        return self.bitmap.run(y, left, left + part.stop - part.start)[::3]


@dataclass(frozen=True)
class TransferPreparation:
    """Inputs from the current DC, valid during one preparation operation.

    Each of ``TRANSFER_CALLS`` has a method, which takes the call's arguments
    and gives a ``Transfer``, or raises ``FailedTransfer`` or ``RejectedBitmap``.
    The surface is read only here; self-blits snapshot it before execution.
    Mapping, palette and clipping retain their current native semantics.
    """

    surface: Surface
    mapping: Mapping
    palette: LogicalPalette
    clip: ClipRegion
    stretch_mode: int
    color_adjustment: ColorAdjustment
    text_color: tuple[int, int, int] | PaletteIndex
    background_color: tuple[int, int, int] | PaletteIndex
    max_bitmap_pixels: int

    def pat_blt(self, a) -> Transfer:
        return self._pattern(a, a["rop"])

    def _pattern(self, a, rop) -> Transfer:
        return PatternTransfer(a["x"], a["y"], a["width"], a["height"], rop)

    def bit_blt(self, a) -> Transfer:
        return self._legacy("bit_blt", a)

    def stretch_blt(self, a) -> Transfer:
        return self._legacy("stretch_blt", a)

    def dib_bit_blt(self, a) -> Transfer:
        return self._dib("dib_bit_blt", a, scans=_plays_as_scans(a["source"]))

    def dib_stretch_blt(self, a) -> Transfer:
        return self._dib("dib_stretch_blt", a, scans=_plays_as_scans(a["source"]))

    def stretch_dib(self, a) -> Transfer:
        return self._dib("stretch_dib", a, scans=True)

    def set_dib_to_device(self, args) -> Transfer:
        """Realize a scan band without stretching its device-pixel geometry."""
        if args["color_usage"] not in (0, 1, 2):
            return NOTHING  # Other colour usages fail natively.
        layout = read_dib(args["source"], color_usage=args["color_usage"], max_pixels=self.max_bitmap_pixels)
        band = device_band(layout, args)
        if band is None:
            return NOTHING
        count, source_y = band
        width, height, source_x = args["width"], args["height"], args["src_x"]
        x, y = self.mapping.device_point(args["x"], args["y"])
        if self.mapping.rtl:
            # Device scans keep their order; only the destination
            # rectangle is reflected about the anchor pixel.
            x -= width - 1
        horizontal = BlitAxis(x, source_x, width)
        vertical = BlitAxis(y, source_y, height)
        if layout.compression in RUNS:
            bitmap = self._decode_device_rle(layout, horizontal, vertical)
        else:
            bitmap = layout.source(count, preserve_gaps=True, palette=self.palette.colors())
        return SourceTransfer(bitmap, horizontal, vertical, SRCCOPY)

    def _legacy(self, name, a) -> Transfer:
        transfer = self._upright_legacy(name, a)
        if self.mapping.rotated and isinstance(transfer, SourceTransfer):
            return NOTHING  # GDI rejects a source DC that is turned.
        return transfer

    def _upright_legacy(self, name, a) -> Transfer:
        if a["source"] is not None:
            layout = read_bitmap16(a["source"], max_pixels=self.max_bitmap_pixels)
            # PlayMetaFileRecord exits after successful bitmap selection,
            # before testing the ROP. Other device depths, and bitmaps that
            # CreateBitmap rejects, leave the RGB32 memory DC's default
            # bitmap; only source-independent operations then execute.
            if not layout.selects and pattern_rop2(a["rop"]) is not None:
                return self._pattern(a, a["rop"])
            return NOTHING
        if pattern_rop2(a["rop"]) is not None:
            return self._pattern(a, a["rop"])
        # Without embedded bits Windows uses the destination DC as source.
        # Snapshot before painting so overlapping transfers read original data.
        bitmap = self.surface.snapshot()
        if name == "bit_blt":
            # Equal transforms order both half-open rectangles, then use the
            # destination size and source's low corner. Fractional rounding
            # can give the source a different size; that does not stretch it.
            x, y = self.mapping.edge_point(a["x"], a["y"])
            right, bottom = self.mapping.edge_point(a["x"] + a["width"], a["y"] + a["height"])
            sx, sy = self.mapping.edge_point(
                a["src_x"] + (a["width"] if right < x else 0),
                a["src_y"] + (a["height"] if bottom < y else 0),
            )
            left, top = min(x, right), min(y, bottom)
            return SourceTransfer(
                bitmap,
                BlitAxis(left, sx, abs(right - x)),
                BlitAxis(top, sy, abs(bottom - y)),
                a["rop"],
            )
        sx, sy = self.mapping.device_point(a["src_x"], a["src_y"])
        sw, sh = a.get("src_width", a["width"]), a.get("src_height", a["height"])
        right, bottom = self.mapping.device_point(a["src_x"] + sw, a["src_y"] + sh)
        a = dict(a, src_x=sx, src_width=right - sx, src_height=bottom - sy)
        return self._prepare_bitmap_transfer(
            a, bitmap, sy, depth=32, halftone=self.stretch_mode == HALFTONE, source_dc=True
        )

    def _dib(self, name, a, *, scans=False, combined=False) -> Transfer:
        """``scans`` says that Windows makes a copy with StretchDIBits, and ``combined`` that it is for other operations."""
        if pattern_rop2(a["rop"]) is not None:
            return self._pattern(a, a["rop"])  # A source that the operation does not read may be damaged.
        layout = self._source(a)
        copy = (a["rop"] >> 16) & 255 == 0xCC
        if self.mapping.rotated:
            return self._turned(name, a, layout, copy=copy)
        return self._upright(name, a, layout, copy=copy, scans=scans and copy, combined=combined)

    def _source(self, a) -> DIBLayout:
        """The bitmap that a transfer reads, if it draws on the display."""
        usage = a.get("color_usage", 0)
        if a["source"] is None or usage not in (0, 1, 2):
            raise FailedTransfer
        layout = read_dib(a["source"], color_usage=usage, max_pixels=self.max_bitmap_pixels)
        if not accepts_dib(layout):
            raise FailedTransfer
        return layout

    def _upright(self, name, a, layout, *, copy, scans, combined=False) -> Transfer:
        # StretchDIBits, which plays copies through DIBSTRETCHBLT too, decodes
        # a top-down or unsized stream bottom-up, from biSizeImage bytes; the
        # other transfers reject it.
        stretch_dibits = name == "stretch_dib" or (name == "dib_stretch_blt" and copy)
        if layout.compression in RUNS and (layout.top_down or not layout.image_size) and not stretch_dibits:
            return NOTHING
        # A monochrome bitmap's bits use the destination DC's text/background
        # colours; STRETCHDIB keeps an explicit RGB table instead.
        monochrome = name != "stretch_dib" and is_monochrome(layout)
        if monochrome:
            layout = replace(
                layout, colors=tuple(self.palette.colorref(c) for c in (self.text_color, self.background_color))
            )
        sy, rows = a["src_y"], a.get("src_height", a["height"])
        # STRETCHDIB exposes DIB-origin coordinates; DIB[STRETCH]BITBLT
        # adapts the source to top-left. Anything but SRCCOPY counts the rows of
        # a top-down DIB from the other end.
        if (name == "stretch_dib") != (layout.top_down and not copy):
            sy = layout.height - sy - rows
        # A positive, unstretched SRCCOPY from the DIB origin can be sent
        # straight to device scans. Other blits first realize a source bitmap.
        # The distinction is observable for RLE run phase and unwritten gaps.
        unstretched = (
            copy
            and self.stretch_mode != HALFTONE
            and self.mapping.translation_only
            and a["src_x"] == 0
            and a["width"] == a.get("src_width", a["width"])
            and a["height"] == rows
            and a["width"] > 0
            and a["height"] > 0
        )
        direct = scans and unstretched and sy + rows == layout.height and not monochrome
        if direct and layout.top_down and layout.compression not in RUNS:
            # The device gets as many scans as the copy has rows, which are the first ones: those at the top.
            sy = min(rows, layout.height) - rows
        if layout.compression in RUNS and unstretched and a["src_y"] == 0:
            x, y = self.mapping.device_point(a["x"], a["y"])
            horizontal = BlitAxis.unscaled(x, a["width"], 0, a["width"], layout.width)
            vertical = BlitAxis.unscaled(y, a["height"], sy, a["height"], layout.height)
            bitmap = self._decode_device_rle(layout, horizontal, vertical)
            return SourceTransfer(bitmap, horizontal, vertical, a["rop"])
        if self.stretch_mode == HALFTONE and copy and not valid_masks(layout.masks):
            return NOTHING  # HALFTONE validates bit fields the colour conversion accepts.
        bitmap = layout.source(
            replicate_channels=not (self.stretch_mode == HALFTONE and copy),
            palette=self.palette.colors(),
            # Ternary RLE blits realize a cleared RGB bitmap, not a cleared
            # indexed bitmap: unwritten source pixels are black, not index 0.
            gap_color=None if copy else (0, 0, 0),
            whole_bytes=copy,
        )
        transfer = self._prepare_bitmap_transfer(
            a,
            bitmap,
            sy,
            depth=layout.depth,
            halftone=self.stretch_mode == HALFTONE,
            monochrome_bitblt=monochrome and name == "dib_bit_blt",
        )
        if (combined or not copy) and layout.depth <= 8 and layout.compression not in RUNS:
            return self._with_indices(transfer, layout)
        return transfer

    def _with_indices(self, transfer: Transfer, layout: DIBLayout) -> Transfer:
        """A stretch that has a source of indices, which are what the stretch modes combine.

        GDI first stretches a source as it is, unless it only copies it. So
        it has the first colour where there is no source.
        """
        if not isinstance(transfer, SourceTransfer) or not (transfer.stretched or transfer.pad_bounds):
            return transfer
        layout = layout.with_palette(self.palette.colors()) if layout.color_usage else layout
        indices = range(1 << layout.depth)
        bitmap = replace(layout, colors=tuple((index,) * 3 for index in indices)).source()
        return replace(transfer, bitmap=bitmap, colors=tuple(map(layout.color, indices)))

    def _blend_samples(self, a, layout) -> Transfer:
        """What a blend mixes with the page: samples of the source that are not combined, in its own colours.

        A mirroring transform, like a rotating one, samples the source onto
        the device pixels first and then blends those unstretched.
        """
        x, y, width, height = (a[key] for key in ("src_x", "src_y", "src_width", "src_height"))
        inside = x >= 0 and y >= 0 and x + width <= layout.width and y + height <= layout.height
        if min(a["width"], a["height"], width, height) < 0 or not inside:
            raise FailedTransfer
        colors = {"text_color": (0, 0, 0), "background_color": (255, 255, 255)}
        transfer = replace(self, stretch_mode=COLORONCOLOR, **colors)._dib("dib_stretch_blt", {**a, "rop": SRCCOPY})
        if not isinstance(transfer, SourceTransfer):
            return transfer
        axes = transfer.horizontal, transfer.vertical
        if transfer.stretched and any(axis.mirrored for axis in axes) and not self.mapping.rtl:
            axes = (EdgeStretchAxis(**vars(axis)) for axis in axes)
        horizontal, vertical = axes
        return replace(transfer, horizontal=horizontal, vertical=vertical, pad_bounds=None, mode=COLORONCOLOR)

    def transparent_blt(self, a) -> Transfer:
        layout = self._source(a)
        transfer = self._blend_samples(a, layout)
        if transfer is NOTHING:
            return transfer
        # The picture is in a DC of its own, whose palette is the default one.
        key = LogicalPalette.default().colorref(logical_color(a["transparent"]))
        shown = self._shown(layout, bytes(key))
        if isinstance(transfer, SourceTransfer):
            return replace(transfer, bitmap=replace(transfer.bitmap, coverage=shown))
        opacity = shown.bitmap if isinstance(shown, Marks) else shown
        return replace(transfer, source=replace(transfer.source, opacity=opacity))

    def _shown(self, layout, key) -> bytes | Marks:
        """A byte for each pixel of a source, which is 0 for those of the colour to leave out: that in its format."""
        if layout.depth > 8:
            image = Image.frombytes("RGB", (layout.width, layout.height), layout.decode().pixels)
            bands = zip(image.split(), key, layout.masks, strict=True)
            others = (band.point(_others(value, mask.bit_count())) for band, value, mask in bands)
            return reduce(ImageChops.lighter, others).tobytes()
        colors = layout.with_palette(self.palette.colors()).colors
        nearest = min(range(len(colors)), key=lambda i: sum((a - b) ** 2 for a, b in zip(colors[i], key, strict=True)))
        marks = [(255, 255, 255)] * (1 << layout.depth)
        marks[nearest] = (0, 0, 0)
        marks = replace(layout, colors=tuple(marks), color_usage=0).source()
        return marks.pixels[::3] if isinstance(marks, RGBBitmap) else Marks(marks)

    def alpha_blend(self, a) -> Transfer:
        operation, flags, constant, alpha_format = (a["blend"] >> shift & 255 for shift in (0, 8, 16, 24))
        if operation != 0 or alpha_format not in (0, 1):
            raise InvalidOperation("Unsupported BLENDFUNCTION")
        layout, alpha = self._source(a), None
        if alpha_format:
            # Per-pixel alpha needs a 32-bit source in BGRA order: BI_RGB, or
            # bit fields with the same masks. A header's alpha mask is ignored.
            if layout.depth != 32 or layout.masks != (0xFF0000, 0xFF00, 0xFF) or not layout.complete:
                raise FailedTransfer
            # The fourth byte of each BGRA sample, in top-down order.
            rows = [
                layout.data[layout.offset + row * layout.stride : layout.offset + (row + 1) * layout.stride][3::4]
                for row in range(layout.height)
            ]
            alpha = b"".join(rows if layout.top_down else reversed(rows))
        transfer = self._blend_samples(a, layout)
        if transfer is NOTHING:
            return transfer
        if isinstance(transfer, TurnedTransfer):
            if alpha is None:
                return replace(transfer, constant=constant)
            return replace(transfer, source=replace(transfer.source, opacity=alpha), constant=constant)
        # BlendFlags bit 0 sends a stretched source through the HALFTONE
        # engine; applications write 0x80, and the other bits are ignored.
        if flags & 1 and transfer.stretched and not isinstance(transfer.horizontal, EdgeStretchAxis):
            return self._halftone_blend(a, transfer, layout, alpha, constant)
        return AlphaTransfer(transfer.bitmap, alpha, transfer.horizontal, transfer.vertical, constant)

    def _halftone_blend(self, a, nearest, layout, alpha, constant) -> Transfer:
        """Stretch a blend's colours as a HALFTONE copy with a neutral colour adjustment.

        Both rectangles are ordered, so a right-to-left layout does not mirror
        the source. Under a partial constant the source's own alpha is ignored.
        """
        source = tuple(a[key] for key in ("src_x", "src_y", "src_width", "src_height"))
        per_pixel = alpha is not None and constant == 255
        bitmap = a["source"]
        if per_pixel:
            bitmap = encode_dib24(unpremultiplied(layout.decode(), alpha))
        across, down = nearest.horizontal, nearest.vertical
        destination = (across.destination, down.destination, across.length, down.length)
        transfer = replace(self._on_device(), stretch_mode=HALFTONE, color_adjustment=ColorAdjustment())._dib(
            "dib_stretch_blt",
            dict(zip(("x", "y", "width", "height"), destination, strict=True))
            | dict(zip(("src_x", "src_y", "src_width", "src_height"), source, strict=True))
            | {"source": bitmap, "rop": SRCCOPY},
        )
        if not isinstance(transfer, SourceTransfer):
            return transfer
        transfer = replace(transfer, mode=HALFTONE)
        if not per_pixel:
            return replace(transfer, blend=constant_blend(constant))
        blend = alpha_blend(transfer, alpha, layout.width, source, destination, self.clip, self.surface)
        return replace(transfer, blend=blend) if blend is not None else NOTHING

    def _on_device(self) -> TransferPreparation:
        """The same for arguments in device pixels."""
        return replace(self, mapping=Mapping.pixels(surface_width=self.surface.width))

    def plg_blt(self, a) -> Transfer:
        corners = tuple(self.mapping.fixed_points(a["points"]))
        (x0, y0), (x1, y1), (x2, y2) = corners
        if y1 == y0 and x2 == x0 and not any(value & 15 for value in (x0, y0, x1, x2, y2)):
            return self._rectangular_plg_blt(a, x0 >> 4, y0 >> 4, (x1 - x0) >> 4, (y2 - y0) >> 4)
        size = a["src_width"], a["src_height"]
        mask = self._mask(a, size) if a["mask"] is not None else None
        return self._turned_copy(a, corners, size, mask, filled=False)

    def _turned_copy(self, a, corners, size, mask, *, filled) -> Transfer:
        """The samples as they are, whose mask, if there is one, is read where the source is."""
        layout = self._source(a)
        placement = Placement.oriented(corners, (a["src_x"], a["src_y"], *size), filled=filled)
        if placement is None:
            raise FailedTransfer
        if mask is None:
            return TurnedTransfer(placement, self._turned_samples(layout, placement, gaps=True))
        picture = self._turned_picture(layout, gaps=True)
        opacity = mask.opacity(a["src_x"], a["src_y"], layout.width, layout.height)
        return TurnedTransfer(placement, replace(picture, opacity=opacity))

    def _rectangular_plg_blt(self, a, x, y, width, height) -> Transfer:
        """A parallelogram that is a whole-pixel device rectangle is a stretch.

        It copies (a BitBlt at equal extents outside HALFTONE) or stretches the
        source onto the device rectangle in the DC's stretch mode, a negative
        extent mirroring the source. The mask lies over the destination: a
        mirrored axis reads it mirrored within the source rectangle.
        """
        sw, sh = a["src_width"], a["src_height"]
        arguments = {key: a[key] for key in ("src_x", "src_y", "source")}
        arguments |= {"x": x, "y": y, "width": width, "height": height, "rop": SRCCOPY}
        name = "dib_bit_blt"
        if (width, height) != (sw, sh) or self.stretch_mode == HALFTONE:
            name = "dib_stretch_blt"
            arguments |= {"src_width": sw, "src_height": sh}
        device = self._on_device()
        transfer = device._dib(name, arguments) if a["mask"] is None else device._masked(name, arguments, copy=True)
        if not isinstance(transfer, SourceTransfer):
            return transfer
        transfer = replace(transfer, pad_bounds=None)
        if a["mask"] is None:
            return transfer
        mask = self._mask(a, (sw, sh))
        left, top = mask.left - a["src_x"], mask.top - a["src_y"]
        steps = 1, 1
        if width < 0:
            left, steps = mask.left + sw - 1 + a["src_x"], (-1, 1)
        if height < 0:
            top, steps = mask.top + sh - 1 + a["src_y"], (steps[0], -1)
        return replace(transfer, mask=(TransferMask(mask.bitmap, left, top, steps), 0x00AA0029))

    def mask_blt(self, a) -> Transfer:
        """MAKEROP4 packs the background ROP3's table in the high byte."""
        foreground = a["rop"] & 0x00FFFFFF
        background = ((a["rop"] >> 24) & 255) << 16
        operations = (foreground,) if a["mask"] is None else (foreground, background)
        if all(pattern_rop2(operation) is not None for operation in operations):
            return self._masked_pattern(a, foreground, background)
        if a["source"] is None:
            raise FailedTransfer
        arguments = {key: a[key] for key in ("x", "y", "width", "height", "src_x", "src_y", "source")}
        source_width, source_height = a.get("src_size") or (a["width"], a["height"])
        name = "dib_bit_blt"
        if (source_width, source_height) != (a["width"], a["height"]):
            name = "dib_stretch_blt"
            arguments |= {"src_width": source_width, "src_height": source_height}
        if a["mask"] is None:
            return self._dib(name, {**arguments, "rop": foreground})
        # Equal operations leave nothing for the mask to choose.
        chosen = foreground >> 16 & 255 != background >> 16 & 255
        size = source_width, source_height
        mask = self._mask(a, size if chosen else None)
        if self.mapping.rotated:
            return self._turned_mask_blt(a, arguments, size, foreground, background, mask if chosen else None)
        # Realize the source as for a copy; each pixel's ROP3 is chosen later.
        arguments["rop"] = SRCCOPY
        copy = (foreground >> 16 & 255, background >> 16 & 255) == (0xCC, 0xAA)
        transfer = self._masked(name, arguments, copy=copy)
        if not isinstance(transfer, SourceTransfer):
            return transfer
        mask = replace(mask, left=mask.left - a["src_x"], top=mask.top - a["src_y"])
        return replace(transfer, operation=foreground, mask=(mask, background))

    def _masked(self, name, arguments, *, copy) -> Transfer:
        """The source of a transfer with a mask, which only leaves out pixels of a ``copy``.

        Stretched, a copy takes single samples in BLACKONWHITE and WHITEONBLACK
        too, and only it is smoothed in HALFTONE, though its mask is not.
        """
        mode = COLORONCOLOR if copy or self.stretch_mode == HALFTONE else self.stretch_mode
        transfer = replace(self, stretch_mode=mode)._dib(name, arguments, combined=not copy)
        if not isinstance(transfer, SourceTransfer) or not transfer.stretched:
            return self._dib(name, arguments)
        axes = horizontal, vertical = transfer.horizontal, transfer.vertical
        if copy and self.stretch_mode == HALFTONE:
            transfer = self._dib(name, arguments)
            return replace(transfer, mask_axes=axes) if isinstance(transfer, SourceTransfer) else transfer
        if not copy:  # As for other stretches, there is a source all over the rectangle.
            left, top = horizontal.destination, vertical.destination
            transfer = replace(transfer, pad_bounds=(left, top, left + horizontal.length, top + vertical.length))
        return replace(transfer, mode=mode)

    def _masked_pattern(self, a, foreground, background) -> Transfer:
        """A MaskBlt that reads no source, which may be a damaged one or none."""
        if a["mask"] is None or foreground >> 16 & 255 == background >> 16 & 255:
            return self._pattern(a, foreground)
        size = a.get("src_size") or (a["width"], a["height"])
        mask = self._mask(a, size)
        turned = self._turned_mask(a, mask, *size) if self.mapping.rotated else None
        rectangle = (a["x"], a["y"], a["width"], a["height"])
        return MaskedPattern(rectangle, mask, foreground, background, turned)

    def _mask(self, a, size=None) -> TransferMask:
        """The mask of a transfer, which must hold a source rectangle of this size, if one is given."""
        mask = read_dib(a["mask"], color_usage=a["mask_usage"], max_pixels=self.max_bitmap_pixels)
        if mask.depth != 1 or not mask.complete:
            raise InvalidOperation("Masks are complete 1-bpp DIBs")  # GDI fails the transfer.
        mask = TransferMask(mask, a["mask_x"], a["mask_y"])
        if size is not None and not mask.holds(*size):
            raise FailedTransfer
        return mask

    def _turned(self, name, a, layout, *, copy) -> Transfer:
        """A rotating or shearing transform maps a destination rectangle to a parallelogram.

        Only a ``copy`` is smoothed in HALFTONE, and leaves pixels alone that get no sample.
        """
        width, height = a.get("src_width", a["width"]), a.get("src_height", a["height"])
        top = a["src_y"]
        if name == "stretch_dib" and not layout.top_down:
            # StretchDIBits measures a bottom-up source from its last row.
            top = layout.height - a["src_y"] - height
        placement = Placement.oriented(self._corners(a), (a["src_x"], top, width, height))
        if placement is None:
            raise FailedTransfer
        source = self._turned_samples(layout, placement, gaps=copy)
        if self.stretch_mode == HALFTONE and copy:
            # Other calls get the picture from a device context, which has made its colours the display's.
            depth = layout.depth if name == "stretch_dib" else 32
            indexed = depth <= 8 and layout.compression == Compression.RGB
            around = layout.with_palette(self.palette.colors()).color(0) if indexed else (0, 0, 0)
            source = SmoothedPicture(source, depth, around)
        return TurnedTransfer(placement, source, a["rop"])

    def _corners(self, a):
        """The 28.4 device points of a rectangle's upper-left, upper-right and lower-left corners."""
        x, y = a["x"], a["y"]
        return tuple(self.mapping.fixed_points(((x, y), (x + a["width"], y), (x, y + a["height"]))))

    def _turned_samples(self, layout, placement, *, gaps) -> TurnedPicture | TurnedColors:
        """The source's samples. The stretch modes that combine these turn the bits of one of two colours."""
        if self.stretch_mode in (BLACKONWHITE, WHITEONBLACK) and layout.depth == 1 and layout.complete:
            colors = tuple(map(layout.with_palette(self.palette.colors()).color, (0, 1)))
            return TurnedColors(self._turned_bits(layout, placement), colors, gaps=gaps)
        return self._turned_picture(layout, gaps=gaps)

    def _turned_picture(self, layout, *, gaps) -> TurnedPicture:
        """The source's samples; palette indices resolve through the DC palette and
        unwritten (RLE or truncated) pixels are black."""
        if layout.complete and not layout.color_usage:
            return TurnedPicture(layout.source(), gaps=gaps)
        return TurnedPicture(layout.source(palette=self.palette.colors(), gap_color=(0, 0, 0)), gaps=gaps)

    def _turned_mask_blt(self, a, arguments, size, foreground, background, mask) -> Transfer:
        """A MaskBlt of a source of this size. Without a mask both operations are the same."""
        copy = foreground >> 16 & 255 == 0xCC
        if mask is not None and copy and background >> 16 & 255 == 0xAA:
            return self._turned_copy(a, self._corners(a), size, mask, filled=True)
        transfer = self._turned(
            "dib_bit_blt", {**arguments, "rop": foreground}, self._source(a), copy=copy and mask is None
        )
        if mask is None:
            return transfer
        # The mask covers the source rectangle and is scaled with it.
        return replace(transfer, mask=self._turned_mask(a, mask, *size), background=background)

    def _turned_mask(self, a, mask, width, height) -> TurnedBits | None:
        placement = Placement.oriented(self._corners(a), (mask.left, mask.top, width, height))
        return self._turned_bits(mask.bitmap, placement) if placement is not None else None

    def _turned_bits(self, bitmap, placement) -> TurnedBits:
        """A rectangle of a two-colour DIB, turned in the current stretch mode."""
        return TurnedBits(bitmap, placement.rectangle, placement.corners, self.stretch_mode)

    def _decode_device_rle(self, layout, horizontal, vertical):
        """Clip compressed runs at the transfer boundary, before RGB realization."""
        left = max(0, horizontal.destination)
        top = max(0, vertical.destination)
        right = min(self.surface.width, horizontal.destination + horizontal.length)
        bottom = min(self.surface.height, vertical.destination + vertical.length)
        clip = RegionMask()
        if left < right and top < bottom:
            clip = self.clip.within((left, top, right, bottom)).offset(
                horizontal.source - horizontal.destination, vertical.source - vertical.destination
            )
        return layout.source(preserve_gaps=True, palette=self.palette.colors(), clip_spans=clip.spans)

    def _engine_source(self, bitmap, hx, hy, sw, sh, dw, dh, content):
        """The source, and a wrapper for the filtered view, for the colour engine.

        Enlargements map source scans as they are read, each read advancing
        the dither one row; reductions map the reduced destination pixels.
        Dithering starts at the first column of ``output_bounds`` modulo 65
        (each dither row holds 64 thresholds and a copy of its first) and at
        its first row, or the last for a vertically flipped transfer, which
        counts down. Scans start at the first source column and row a pixel
        in there samples (by the stretch's centre-phase step), and:

        - replication reads from there;
        - the fast enlargement filter first reads two more scans, re-reading
          the bitmap's top row where it has none above (when mirrored, two
          scans whatever is above);
        - the general filter, and the fast one when mirrored, first read up
          to two real columns, and the general one up to two real scans;
        - scans beyond the bitmap's edges are each dithered afresh.
        """
        width, height = abs(dw), abs(dh)
        left, top = hx.destination, hy.destination
        bounds = output_bounds(self.clip, self.surface, (left, top, left + width, top + height))
        if bounds is None:
            return bitmap, None
        x0, y0, x1, y1 = bounds
        adjustment = self.color_adjustment
        lookup = colour_lookup(adjustment.colorfulness, adjustment.tint, adjustment.illuminant)
        mode = halftone_bitmap(bitmap, hx.source, hy.source, abs(sw), abs(sh), width, height, content=content)
        replicate = mode is HalftoneMode.REPLICATE or mode is HalftoneMode.NOOP
        if not replicate and not isinstance(mode, HalftoneExpansion):
            column = left + width - 1 if hx.mirrored else left
            row = top + height - 1 if hy.mirrored else top
            x_step, y_step = (-1 if hx.mirrored else 1), (-1 if hy.mirrored else 1)
            return bitmap, lambda view: MappedView(view, lookup, column, row, x_step, y_step, x0 % 65 - x0)
        fast = not replicate and mode.fast
        general = not replicate and not fast
        mirrored = hx.mirrored or hy.mirrored

        def first(offset, source, source_length, length):
            if fast:
                return source + ((2 * offset + 1) * source_length - 1) // (2 * length)
            return source + (2 * offset + 1) * source_length // (2 * length)

        source_x = first(left + width - x1 if hx.mirrored else x0 - left, hx.source, abs(sw), width)
        source_y = first(top + height - y1 if hy.mirrored else y0 - top, hy.source, abs(sh), height)
        column = x0 % 65 - source_x + (min(2, max(0, source_x)) if general or (fast and mirrored) else 0)
        if general:
            lead = min(2, max(0, source_y))
        elif fast:
            lead = 2 if mirrored else 2 - min(2, max(0, source_y))
        else:
            lead = 0
        if hy.mirrored:
            mapped = MappedBitmap(bitmap, lookup, column, y1 - 1 - lead + source_y, -1)
        else:
            mapped = MappedBitmap(bitmap, lookup, column, y0 + lead - source_y)
        return (mapped.materialize() if replicate and isinstance(bitmap, RGBBitmap) else mapped), None

    def _prepare_bitmap_transfer(self, a, bitmap, sy, *, depth, halftone, monochrome_bitblt=False, source_dc=False):
        x, y = self.mapping.device_point(a["x"], a["y"])
        right, bottom = self.mapping.device_point(a["x"] + a["width"], a["y"] + a["height"])
        sw, sh = a.get("src_width", a["width"]), a.get("src_height", a["height"])
        dw, dh = right - x, bottom - y
        if self.mapping.rtl and dw > 0 and not source_dc:
            # A second X reflection restores forward scan order. Its anchor
            # is then the exclusive RTL edge rather than the mirrored pixel;
            # negative device extents get this conversion in Blit/StretchAxis.
            # A source using the same DC already shares the RTL transform.
            x += 1
        if not all((sw, sh, dw, dh)):
            return NOTHING
        scaled = abs(dw) != abs(sw) or abs(dh) != abs(sh)
        mirrored = (dw < 0) != (sw < 0) or (dh < 0) != (sh < 0)
        copy = (a["rop"] >> 16) & 255 == 0xCC
        halftone = halftone and copy and not (monochrome_bitblt and not scaled)
        if halftone:
            hx = StretchAxis.create(x, dw, a["src_x"], sw, bitmap.width)
            hy = StretchAxis.create(y, dh, sy, sh, bitmap.height)
            left, top = max(0, hx.source), max(0, hy.source)
            right, bottom = min(bitmap.width, hx.source + abs(sw)), min(bitmap.height, hy.source + abs(sh))
            if left >= right or top >= bottom:
                return NOTHING
            # Classify the original source once: filtering introduces colours
            # which must not change CheckBMPNeedFixup's dispatch decision.
            content = classify_content(bitmap, left, top, right - left, bottom - top, depth=depth)
            if content.fixup and fixup_candidate(abs(sw), abs(sh), abs(dw), abs(dh)):
                bitmap = fixup_bitmap(bitmap, left, top, right, bottom)
        engine_view = None
        if scaled and halftone and self.color_adjustment.engine:
            bitmap, engine_view = self._engine_source(bitmap, hx, hy, sw, sh, dw, dh, content)
        if scaled and halftone:
            filtered = halftone_bitmap(
                bitmap, hx.source, hy.source, abs(sw), abs(sh), abs(dw), abs(dh), content=content
            )
            if filtered is HalftoneMode.NOOP:
                return NOTHING
            if filtered is not HalftoneMode.REPLICATE:
                if not filtered.valid:
                    return NOTHING
                if engine_view:
                    filtered = engine_view(filtered)
                if not self.color_adjustment.neutral_tables:
                    filtered = AdjustedBitmap(filtered, self.color_adjustment)
                return SourceTransfer(
                    filtered,
                    BlitAxis(hx.destination, abs(dw) - 1 if hx.mirrored else 0, abs(dw), -1 if hx.mirrored else 1),
                    BlitAxis(hy.destination, abs(dh) - 1 if hy.mirrored else 0, abs(dh), -1 if hy.mirrored else 1),
                    a["rop"],
                )
        if scaled and halftone and not self.color_adjustment.neutral_tables:
            # Replicated HALFTONE enlargements are colour-adjusted too.
            bitmap = AdjustedBitmap(bitmap, self.color_adjustment)
        if scaled:
            horizontal = StretchAxis.create(x, dw, a["src_x"], sw, bitmap.width)
            vertical = StretchAxis.create(y, dh, sy, sh, bitmap.height)
        else:
            horizontal = BlitAxis.unscaled(x, dw, a["src_x"], sw, bitmap.width, anchor_pixel=copy or mirrored)
            vertical = BlitAxis.unscaled(y, dh, sy, sh, bitmap.height, anchor_pixel=copy or mirrored)
        pad_bounds = None
        if (scaled or mirrored) and (not copy or (scaled and self.stretch_mode == HALFTONE)):
            left, top = x + min(0, dw + 1), y + min(0, dh + 1)
            pad_bounds = (left, top, left + abs(dw), top + abs(dh))
        return SourceTransfer(bitmap, horizontal, vertical, a["rop"], pad_bounds)
