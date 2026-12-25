"""Record GDI calls into EMF the way a native enhanced-metafile DC does.

Unlike the WMF recorder, which writes one record per call, an EMF recording
DC is emulated: Windows rewrites some calls as it records them, and the
header summarizes the drawing.

- Objects are written lazily. A created pen, brush, font or palette gets its
  creation record and the 1-based slot freed last, or a new one, when it is first
  selected; an object that is never selected never appears, nor does its
  deletion. Stock objects are selected as ``0x80000000 | index``.
- In GM_COMPATIBLE, box shapes become lower-right inclusive: the right and
  bottom edges are mapped to device pixels, moved in by one, and mapped
  back.
- Point records use their 16-bit forms whenever every coordinate fits.
- Records with a bounds field, and the header, carry inclusive device
  bounds. Regions are written inline as region data, never as objects.

The recording DC starts in MM_TEXT and GM_COMPATIBLE on ``device``. Text
records as EMR_EXTTEXTOUTW, measured with the recorder's fonts.
"""

from __future__ import annotations

import re
import struct
from dataclasses import replace
from fractions import Fraction

from ..bitmap import RejectedBitmap, read_dib
from ..bitmap16 import read_bitmap16
from ..constants import COLORONCOLOR, MM_ANISOTROPIC, RGN_AND, SRCCOPY
from ..dib_header import RUNS, DIBHeader
from ..gdi import UnsupportedOperation
from ..mapping import CONVERSION_LIMIT, IDENTITY_TRANSFORM, Mapping, enlarged, round_half_away, rounded
from ..numeric import float32, int32
from ..objects import BitmapData, PlayedSource
from ..paint import uses_source
from ..palette import rgb
from ..transfer import device_band, is_monochrome
from . import bitmaps, fixed, system, variable
from .bitmaps import offset_record
from .constants import PublicComment, public_comment
from .dib import (
    DEFAULT_MEMORY_BITMAP,
    DIB_PAL_INDICES,
    UnsizedLines,
    device_bitmap,
    dib_height,
    info_depth,
    mask_bitmap,
    recorded_dib,
    source_rectangle,
    transferred_part,
    with_every_colour,
)
from .file import Metafile
from .objects import FONT_EXTENSION
from .recorder_base import RECORDING_DEVICE, from_wmf
from .recorder_bounds import box_around, clipped_box, device_pixel, pixels_between, wrapped_point
from .recorder_objects import Objects
from .recorder_shapes import Shapes
from .recorder_state import BLACK_PEN, EMPTY_BOX, NULL_BRUSH, NULL_PEN, Rect
from .recorder_text import Texts
from .records import ENVELOPE_SIZE

__all__ = ["BLACK_PEN", "FONT_EXTENSION", "NULL_BRUSH", "NULL_PEN", "RECORDING_DEVICE", "Recorder"]


ICM_MODES = 1, 2, 4  # ICM_OFF, ICM_ON and ICM_DONE_OUTSIDEDC: the others ask, or fail.


def _source_background(bitmap, state) -> int:
    """The background a transfer records: for an indexed source, the colour
    of its table entry nearest the DC's background colour (the first of any
    equally near), otherwise the background colour itself."""
    layout = read_dib(bitmap)
    background = state.background
    if layout.depth > 8 or not layout.colors:
        return background
    target = (background & 0xFF, background >> 8 & 0xFF, background >> 16 & 0xFF)
    table = list(layout.colors[: 1 << layout.depth])
    table += [(0, 0, 0)] * ((1 << layout.depth) - len(table))
    red, green, blue = min(table, key=lambda colour: sum((a - b) ** 2 for a, b in zip(colour, target, strict=True)))
    return red | green << 8 | blue << 16


def _terminated(name: str) -> bytes:
    return f"{name}\0".encode("utf-16-le", "surrogatepass")


def _padding(size: int) -> bytes:
    return bytes(-size % 4)


class Recorder(Objects, Texts, Shapes):
    """A recording DC emulator producing native-shaped EMF records.

    Explicit palette entries, which draw black, stay explicit. With
    ``as_windows`` they don't, as when Windows records, and a replay draws them
    in their colours. It then also leaves out brushes of 16 and 32 bits with
    DIB_PAL_INDICES, and the bounds of such a transfer of 32 bits and of text that
    another font draws in part, and the frame of a huge picture wraps.

    Windows has no record for the texts of ``poly_text_out``: each is one of
    ExtTextOut. With ``as_windows`` they are all written as they were given,
    also those that weren't drawn, and Hebrew and Arabic draw in another order.
    Without it they draw as the call did.

    Of an EMF that is played into it, it copies EMF+ records and those of unknown
    types with ``as_windows``, wherever the picture is placed. Without it they are
    reported as lost.

    A right-to-left layout mirrors the page at ``page_width`` pixels. That is
    the width of the device, where playback mirrors it, unless given: then the
    page is written so that it plays as the calls draw it, which takes another
    origin, arc direction, text alignment and reading order than Windows writes.
    What Windows' records lose is then written another way, such as changes of
    the selected palette, or raises ``UnsupportedOperation``.
    """

    def _transfer_bounds(self, state, x, y, width, height, *, mirrored=False) -> Rect | None:
        """The pixels between two opposite corners, without the right and bottom ones.

        A ``mirrored`` transfer leaves out those of its second corner instead,
        which a page that runs backward has on the left or at the top. A
        right-to-left DC always leaves out the left one.
        """
        place = state.mapping.device_point if mirrored else state.mapping.edge_point
        first, last = wrapped_point(place(x, y)), wrapped_point(place(x + width, y + height))
        left, top, right, bottom = box_around((first, last))
        if left == right or top == bottom:
            return None
        dx = int(mirrored and (first[0] > last[0] or state.mapping.rtl))
        dy = int(mirrored and first[1] > last[1])
        return left + dx, top + dy, right - 1 + dx, bottom - 1 + dy

    def _blend_bounds(self, state, x, y, width, height) -> Rect | None:
        if state.mapping.rotated:
            corners = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
            return pixels_between(state.mapping.fixed_point(*corner) for corner in corners)
        bounds = self._transfer_bounds(state, x, y, width, height)
        ends = state.mapping.device_point(x, y), state.mapping.device_point(x + width, y + height)
        dx, dy = (int(a > b) for a, b in zip(*ends, strict=True))
        return bounds and (bounds[0] + dx, bounds[1] + dy, bounds[2] + dx, bounds[3] + dy)

    def _transfer(self, cls, bounds, values, state, records, *blocks):
        """Record a transfer into the device ``bounds``, as far as the clipping lets it draw."""
        bounds = clipped_box(state, bounds)
        values |= zip(bitmaps.BOUNDS, bounds or EMPTY_BOX, strict=True)
        if self.replaying and blocks and blocks[0]:
            values |= {name: values[name] or -0.0 for name in ("src_dx", "src_dy") if name in values}
        records.append(offset_record(cls, values, *blocks))
        self._settle(state, bounds)

    @staticmethod
    def _source(a, sizes, transform, state) -> tuple[dict, tuple[bytes, bytes] | None]:
        """The fields of a source that isn't a DIB, and the part of its bitmap that is written, if it reads any.

        ``sizes`` names the arguments with the width and the height of what is read.
        """
        source, place = a["source"], ("src_x", "src_y", *sizes)
        x, y, width, height = (a[name] for name in place)
        played = isinstance(source, PlayedSource)
        if played:
            record, source = source.record, source.bitmap
            x, y, width, height = (getattr(record, name) for name in place)
            transform = tuple(getattr(record, name) for name in bitmaps.SOURCE_XFORM)
        part, read = None, source_rectangle(transform, x, y, width, height)  # None for a source without a size.
        if read and (played or all(abs(edge) * 16 < CONVERSION_LIMIT for edge in (x, y, x + width, y + height))):
            part = transferred_part(source, *read)
        # Beside its bitmap a source is black, which some operations draw with. Those keep all of it.
        code = a.get("rop", SRCCOPY) >> 16 & 255
        draws = code & 0x33 != 0x22 and code != SRCCOPY >> 16
        block = device_bitmap(source, part, played=played) if part or draws else None
        part = part or (0, 0)
        *scales, dx, dy = transform
        values = dict(zip(bitmaps.SOURCE_XFORM, (*scales, dx - part[0], dy - part[1]), strict=True))
        values |= dict(zip(place, (x, y, width, height), strict=True))
        values["background"] = a.get("source_background") or _source_background(source, state)
        return values, block

    def _blit(
        self, cls, a, state, records, *, extra, sizes=("width", "height"), transform=IDENTITY_TRANSFORM, mask=None
    ):
        source = "rop" not in a or uses_source(a["rop"])
        if source and a.get("source") is None:
            return  # The call fails.
        values = {key: a[key] for key in ("x", "y", "width", "height")}
        values |= {"src_m11": 1.0, "src_m22": 1.0} | extra
        blocks, draws, bounds_of = (), True, self._transfer_bounds
        if source:
            fields, block = self._source(a, sizes, transform, state)
            values |= fields
            if block is None:
                records = []  # It counts as drawn, but isn't recorded.
            blocks = (block, mask)
        elif mask is not None:  # MaskBlt keeps it, and the place of the source that it doesn't read.
            place = "src_x", "src_y", *bitmaps.SOURCE_XFORM
            if isinstance(a["source"], PlayedSource):
                values |= {name: getattr(a["source"].record, name) for name in place}
            else:
                values |= zip(place, (a["src_x"], a["src_y"], *transform), strict=True)
            blocks = (None, mask)
        if cls in (bitmaps.AlphaBlend, bitmaps.TransparentBlt):
            bounds_of = self._blend_bounds
            draws = min(values[name] for name in ("width", "height", *sizes, "src_m11", "src_m22")) >= 0
            draws &= cls is not bitmaps.AlphaBlend or all(values[name] for name in sizes)
        bounds = bounds_of(state, a["x"], a["y"], a["width"], a["height"])
        self._transfer(cls, bounds if draws else None, values, state, records, *blocks)

    def _record_pat_blt(self, a, state, records):
        self._blit(bitmaps.BitBlt, a, state, records, extra={"rop": a["rop"]})

    def _record_self_copy(self, a, state, records):
        """A transfer from the picture itself, which an EMF has no record for: there it is PatBlt, or fails."""
        if self._as_drawn and uses_source(a["rop"]):
            place, source = (a["x"], a["y"], a["width"], a["height"]), (a["src_x"], a["src_y"])
            if clipped_box(state, self._transfer_bounds(state, *place)) is None:
                return
            if (*source, a.get("src_width", place[2]), a.get("src_height", place[3])) != place:
                raise UnsupportedOperation("An EMF cannot copy a part of its own picture")
            # Copied onto itself, a pixel is both the source and the destination.
            black, white = a["rop"] & 0x110000, a["rop"] & 0x880000
            a = {**a, "rop": black | black << 2 | white | white >> 2}
        self._record_pat_blt(a, state, records)

    def _record_bit_blt(self, a, state, records):
        """A legacy-bitmap BitBlt as a recording DC sees it (see ``_legacy_source``); without a source, PatBlt."""
        if a["source"] is None:
            self._record_self_copy(a, state, records)
            return
        source = _legacy_source(a["source"])
        if source is not None:
            self._record_dib_bit_blt({**a, "source": source}, state, records)

    def _record_stretch_blt(self, a, state, records):
        """A legacy-bitmap StretchBlt as a recording DC sees it (see ``_legacy_source``); without a source, PatBlt."""
        if a["source"] is None:
            self._record_self_copy(a, state, records)
            return
        source = _legacy_source(a["source"])
        if source is not None:
            self._record_dib_stretch_blt({**a, "source": source}, state, records)

    def _record_escape(self, a, state, records):
        pass  # An EMF DC records no escape, MFCOMMENT included; comments come from GdiComment.

    def _record_gdi_comment(self, a, state, records):
        data = a["data"]
        if self._as_windows:
            kind = public_comment(data)
            if kind == PublicComment.WINDOWS_METAFILE:
                return
            if kind == PublicComment.MULTIFORMATS and len(data) >= 28:
                # GDI counts the rectangle that the formats fill as drawn on.
                corners = struct.unpack_from("<4i", data, 8)
                left, top, right, bottom = box_around(device_pixel(state, *corners[at : at + 2]) for at in (0, 2))
                self._draw(state, (left, top, right - 1, bottom - 1))
        records.append(variable.Comment(data))

    def _record_set_icm_mode(self, a, state, records):
        if a["mode"] in ICM_MODES:
            records.append(fixed.SetICMMode(a["mode"]))

    def _record_set_icm_profile(self, a, state, records):
        profile = a["profile"]
        if not profile:
            return
        if isinstance(profile, str):
            kind, name = system.SetICMProfileW, _terminated(profile)
        else:
            kind, name = system.SetICMProfileA, profile + b"\0"
        records.append(kind(0, name, trailing=_padding(len(name))))

    def _record_set_pixel_format(self, a, state, records):
        if len(a["descriptor"]) != system.PIXELFORMATDESCRIPTOR_SIZE:
            raise ValueError("A PIXELFORMATDESCRIPTOR has 40 bytes")
        records.append(system.PixelFormat(a["descriptor"]))

    def _record_add_gls_record(self, a, state, records):
        bounds, data = a["bounds"], a["data"]
        kind, given = (system.GlsRecord, ()) if bounds is None else (system.GlsBoundedRecord, (bounds,))
        records.append(kind(*given, data, trailing=_padding(len(data))))

    def _record_named_escape(self, a, state, records):
        driver, data = _terminated(a["driver"]), a["data"]
        records.append(
            system.NamedEscape(a["escape_function"], driver, data, trailing=_padding(len(driver) + len(data)))
        )

    def _record_set_mapper_flags(self, a, state, records):
        pass  # A recording DC keeps no mapper flags.

    def _record_set_font_xform(self, a, state, records):
        """Playback's scales for the font of one record. A recording DC derives its own unless it is ``as_windows``."""
        if self._as_windows and a["x_scale"] is not None:
            self._font_xform = float32(a["x_scale"]), float32(a["y_scale"])
        else:
            self._font_xform = None

    def _record_dib_bit_blt(self, a, state, records):
        a = _monochrome_blit(a, state, as_windows=self._as_windows)
        if from_wmf(a):
            self._record_dib_stretch_blt({**a, "src_width": a["width"], "src_height": a["height"]}, state, records)
            return
        self._blit(bitmaps.BitBlt, a, state, records, extra={"rop": a["rop"]})

    def _record_dib_stretch_blt(self, a, state, records):
        a = _monochrome_blit(a, state, as_windows=self._as_windows)
        if from_wmf(a):
            # Windows plays it with StretchDIBits, which counts the rows from the bottom.
            src_y = abs(dib_height(a["source"].data) or 0) - a["src_y"] - a["src_height"]
            self._record_stretch_dib({**a, "src_y": src_y, "color_usage": 0}, state, records)
            return
        if a["source"] is None or not uses_source(a["rop"]):
            self._record_pat_blt(a, state, records)
            return
        if isinstance(a["source"], PlayedSource) and isinstance(a["source"].record, bitmaps.BitBlt):
            self._record_dib_bit_blt(a, state, records)  # Its source is scaled.
            return
        self._blit(bitmaps.StretchBlt, a, state, records, extra={"rop": a["rop"]}, sizes=("src_width", "src_height"))

    def _record_alpha_blend(self, a, state, records):
        extra = {"blend": a["blend"]}
        self._blit(bitmaps.AlphaBlend, a, state, records, extra=extra, sizes=("src_width", "src_height"))

    def _record_transparent_blt(self, a, state, records):
        source = a["source"].record if isinstance(a["source"], PlayedSource) else None
        sizes = (source.src_width, source.src_height) if source else (a["src_width"], a["src_height"])
        if min(a["width"], a["height"], *sizes) <= 0:
            return  # The call fails.
        extra = {"transparent": a["transparent"]}
        self._blit(bitmaps.TransparentBlt, a, state, records, extra=extra, sizes=("src_width", "src_height"))

    def _record_mask_blt(self, a, state, records):
        if a["source"] is None and not self.replaying:
            return  # Native recording writes nothing for a source-less MaskBlt.
        mask = None if a["mask"] is None else mask_bitmap(a["mask"], a["mask_usage"])
        if mask is None and a["mask"] is not None:
            return  # GDI fails a MaskBlt whose mask is not a 1-bpp bitmap.
        extra = {"rop": a["rop"], "mask_x": a["mask_x"], "mask_y": a["mask_y"], "mask_usage": 2}
        transform = IDENTITY_TRANSFORM
        if a.get("src_size") is not None:
            # A stretched source is a scaling source transform, which an empty destination does not give.
            across, down = (
                size / (a[name] or size or 1) for name, size in zip(("width", "height"), a["src_size"], strict=True)
            )
            transform = (across, 0.0, 0.0, down, a["src_x"] * (1 - across), a["src_y"] * (1 - down))
        self._blit(bitmaps.MaskBlt, a, state, records, extra=extra, transform=transform, mask=mask)

    def _record_plg_blt(self, a, state, records):
        (x0, y0), (x1, y1), (x2, y2) = a["points"]
        corners = [state.mapping.fixed_point(x, y) for x, y in a["points"]]
        corners.append(tuple(b + c - a for a, b, c in zip(*corners, strict=True)))
        values = {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "x2": x2, "y2": y2}
        values |= {"mask_x": a["mask_x"], "mask_y": a["mask_y"], "mask_usage": 2}
        fields, block = self._source(a, ("src_width", "src_height"), IDENTITY_TRANSFORM, state)
        if block is None:
            records = []
        mask = None if a["mask"] is None else mask_bitmap(a["mask"], a["mask_usage"])
        if mask is None and a["mask"] is not None:
            return  # GDI fails a PlgBlt whose mask is not a 1-bpp bitmap.
        self._transfer(
            bitmaps.PlgBlt, pixels_between(map(wrapped_point, corners)), values | fields, state, records, block, mask
        )

    def _record_set_dib_to_device(self, a, state, records):
        if self.picture_pixel != (1, 1) and self._record_enlarged_dib(a, state, records):
            return
        usage, first, count = a["color_usage"], a["start_scan"], a["scan_count"]
        height = dib_height(a["source"].data) or 0
        ends = [abs(height)]
        if from_wmf(a):  # Playback stops at the last line that it draws, but not in a bitmap that starts at the top.
            ends = [height, a["src_y"] + a["height"]] if height >= 0 else []
        # GDI subtracts without a sign, so a first line past the last one leaves the count as it is.
        lines = min([count, *((end - first) & 0xFFFFFFFF for end in ends)])
        if from_wmf(a):
            count = lines
        info, bits, faults = recorded_dib(a["source"], usage, lines, compressed=self._as_windows)
        if not lines:
            return
        if not isinstance(a["source"], PlayedSource):
            info, bits = with_every_colour(a["source"], usage, info, bits)
        values = {key: a[key] for key in ("x", "y", "src_x", "src_y", "start_scan")}
        values |= {"src_width": a["width"], "src_height": a["height"], "scan_count": count, "usage": usage}
        x, y = state.mapping.device_point(a["x"], a["y"])  # Its size is in pixels.
        left, top, right, bottom = box_around(map(wrapped_point, ((x, y), (x + a["width"], y + a["height"]))))
        bounds = (left, top, right - 1, bottom - 1)
        stops = {"size", "planes", "order"} | ({"file"} if not self.device.printer else set())
        self._transfer(
            bitmaps.SetDIBitsToDevice,
            None if faults & stops else bounds,
            values,
            state,
            records,
            (info, bits),
        )

    def _record_enlarged_dib(self, a, state, records) -> bool:
        """Record SetDIBitsToDevice with the pixels of the picture, by copying what it draws on a page of such pixels.

        False if it draws nothing.
        """
        try:
            layout = read_dib(a["source"], color_usage=a["color_usage"])
        except RejectedBitmap:
            return False
        band = device_band(layout, a) if a["color_usage"] in (0, 1, 2) else None
        if band is None:
            return False
        rows, top = band
        mapping, clip, clip_box = state.mapping, state.clip, state.clip_box
        window, viewport = mapping.extents
        scales = tuple(1 / scale for scale in self.picture_pixel)
        origin = tuple(rounded(value * scale) for value, scale in zip(mapping.viewport_origin, scales, strict=True))
        window, viewport = enlarged(window, viewport, scales)
        picture = replace(
            mapping,
            mode=MM_ANISOTROPIC,
            window_extent=window,
            viewport_extent=viewport,
            viewport_origin=origin,
            surface_width=rounded(mapping.surface_width * scales[0]),
            pixel=(1, 1),
        )
        x, y = picture.device_point(a["x"], a["y"])
        if mapping.rtl:
            x -= a["width"] - 1
        # The part that is in the bitmap.
        left, right = max(0, -a["src_x"]), min(a["width"], layout.width - a["src_x"])
        first, last = max(0, -top), min(a["height"], rows - top)
        if left >= right or first >= last:
            return True
        x, y, src_x, width, height = x + left, y + first, a["src_x"] + left, right - left, last - first
        page = Mapping.pixels(device=self.device, surface_width=mapping.surface_width)
        page.pixel = self.picture_pixel
        state.mapping = page
        records.append(fixed.SaveDC())
        if mapping.rtl:
            records.append(fixed.SetLayout(0))
        window, viewport = self._written_extents(state)
        records += [
            fixed.SetMapMode(MM_ANISOTROPIC),
            fixed.SetWindowExtEx(*window),
            fixed.SetViewportExtEx(*viewport),
            fixed.SetWindowOrgEx(0, 0),
            fixed.SetViewportOrgEx(0, 0),
            fixed.SetStretchBltMode(COLORONCOLOR),
        ]
        if layout.compression in RUNS:  # What its runs skip stays as it was.
            shown = _covered(layout.source(preserve_gaps=True, palette=state.palette.colors()))
            if shown is not None:
                across, down = x - src_x, y - top - first
                moved = ((x0 + across, y0 + down, x1 + across, y1 + down) for x0, y0, x1, y1 in shown)
                self._select_clip(state, records, moved, RGN_AND)
        copy = {"x": x, "y": y, "width": width, "height": height, "src_x": src_x, "src_width": width}
        copy["src_y"] = top + first if layout.top_down else rows - top - first - height
        copy |= {"src_height": height, "rop": SRCCOPY, "color_usage": a["color_usage"], "source": a["source"]}
        self._record_stretch_dib(copy, state, records)
        records.append(fixed.RestoreDC(-1))
        state.mapping, state.clip, state.clip_box = mapping, clip, clip_box
        return True

    def _record_stretch_dib(self, a, state, records):
        keys = ("x", "y", "width", "height", "src_x", "src_y", "src_width", "src_height", "rop")
        values = {key: a[key] for key in keys} | {"usage": a["color_usage"]}
        block, faults = (b"", b""), set()
        if uses_source(a["rop"]):
            if a["source"] is None or isinstance(a["source"], UnsizedLines):
                return  # The call fails.
            *block, faults = recorded_dib(a["source"], a["color_usage"], compressed=self._as_windows)
            if not isinstance(a["source"], PlayedSource):
                block = with_every_colour(a["source"], a["color_usage"], *block)
            if self._as_windows and a["color_usage"] == DIB_PAL_INDICES and info_depth(block[0]) in (1, 32):
                faults ^= {"usage"}  # Windows gives bounds to the one that draws nothing, and none to the other.
        stops = {"size", "planes", "masks", "usage", "order", "file"}
        copies = a["rop"] >> 16 & 255 == SRCCOPY >> 16
        if copies and self.device.printer:
            stops -= {"file"}
        if copies:  # GDI has SetDIBitsToDevice copy a part of the bitmap at its own size.
            stops -= {"masks"} if _copies_part(a, block[0]) else {"order"}
        mirrored = copies and not state.mapping.rotated
        bounds = self._transfer_bounds(state, a["x"], a["y"], a["width"], a["height"], mirrored=mirrored)
        self._transfer(
            bitmaps.StretchDIBits,
            None if faults & stops else bounds,
            values,
            state,
            records,
            block,
        )

    @property
    def mapping(self) -> Mapping:
        return self._state.mapping

    @property
    def bounds(self) -> Rect:
        """The inclusive device bounds of everything recorded, or (0, 0, -1, -1)."""
        return self._bounds(self._state) or EMPTY_BOX

    def frame(self, box: Rect | None = None) -> Rect:
        """The picture frame of an inclusive box of pixels, in 0.01 mm. Native recording derives it from the bounds.

        A frame has 32 bits, and ends there for a box that goes further. With
        ``as_windows`` a hundred times a pixel wraps instead, from 21,474,837 on.
        That can reverse the frame, which then doesn't play.
        """
        frame = []
        for value, size, pixels in zip(
            self.bounds if box is None else box, self.device.millimetres * 2, self.device.pixels * 2, strict=True
        ):
            hundred = int32(value * 100) if self._as_windows else value * 100
            edge = round_half_away(Fraction(hundred * size, pixels))
            frame.append(max(-1 << 31, min(edge, (1 << 31) - 1)))
        return tuple(frame)

    @property
    def palette_colors(self) -> tuple:
        """The entries of all palettes, which the last record has."""
        return tuple(self._state.file.colours)

    def metafile(self, *, frame: Rect | None = None, description: str | None = None) -> Metafile:
        saves = len(self._saved)
        result = Metafile.build(
            (
                *self.records,
                *((fixed.RestoreDC(-saves),) if saves else ()),  # Closing the DC undoes the saves it still holds.
                variable.Eof(self.palette_colors),
            ),
            bounds=self.bounds,
            frame=self.frame() if frame is None else frame,
            device=self.device,
            description=description,
        )
        extra = bytearray(result.header.extra)
        extra[:12] = struct.pack("<3I", *self._opengl_fields(result))
        if self.micrometres is not None:
            extra[12:20] = struct.pack("<2i", *self.micrometres)
        return replace(result, header=replace(result.header, extra=bytes(extra)))

    @staticmethod
    def _opengl_fields(metafile: Metafile) -> tuple[int, int, int]:
        """What the header says of OpenGL: the size and the place of the pixel format, and if there are commands."""
        size = offset = 0
        for index, record in enumerate(metafile.records):
            if isinstance(record, system.PixelFormat):
                before = sum(len(earlier.to_bytes()) for earlier in metafile.records[:index])
                size, offset = len(record.descriptor), metafile.header.record_size + before + ENVELOPE_SIZE
        commands = any(isinstance(record, system.GlsRecord | system.GlsBoundedRecord) for record in metafile.records)
        return size, offset, commands

    def to_bytes(self, *, frame: Rect | None = None, description: str | None = None) -> bytes:
        return self.metafile(frame=frame, description=description).to_bytes()


# The reference display's colour depth.
REFERENCE_BITS = 32


def _covered(bitmap) -> list[Rect] | None:
    """The runs of pixels that a compressed bitmap has colours for, or None if that is all of them."""
    if bitmap.coverage is None or 0 not in bitmap.coverage:
        return None
    width = bitmap.width
    rows = (bitmap.coverage[y * width : (y + 1) * width] for y in range(bitmap.height))
    return [(run.start(), y, run.end(), y + 1) for y, row in enumerate(rows) for run in re.finditer(rb"[^\0]+", row)]


def _copies_part(a, info: bytes) -> bool:
    """Whether a transfer with a DIB of this header keeps its size, and stays within it."""
    header = DIBHeader.read(info)
    across, down = a["src_width"], a["src_height"]
    within = 0 <= a["src_x"] <= header.width - across and 0 <= a["src_y"] <= abs(header.height) - down
    return within and (a["width"], a["height"]) == (across, down) and min(across, down) > 0


def _monochrome_blit(a, state, *, as_windows: bool) -> dict:
    """The arguments of a transfer, with the bitmap that playback makes of a DIB with a black and white table.

    It takes the colours of the text and the background.
    """
    if not from_wmf(a):
        return a
    try:
        layout = read_dib(a["source"])
    except RejectedBitmap:
        return a
    if not is_monochrome(layout):
        return a
    data = a["source"].bitmap.data
    colours = state.text_color, state.background_color
    if as_windows:  # A recording DC has no bitmap whose colours DIBINDEX could name.
        given = state.foreground, state.background
        colours = (colour if ref & 0x01000000 else rgb(ref) for colour, ref in zip(colours, given, strict=True))
    colours = map(state.palette.colorref, colours)
    entry = "3B" if layout.header_size == 12 else "3Bx"
    table = b"".join(struct.pack(entry, *reversed(colour)) for colour in colours)
    data = data[: layout.header_size] + table + data[layout.header_size + len(table) :]
    if layout.top_down and a["rop"] >> 16 & 255 != SRCCOPY >> 16:  # Playback counts its rows from the bottom.
        a = {**a, "src_y": layout.height - a["src_y"] - a.get("src_height", a["height"])}
    return {**a, "source": BitmapData("dib", data), "source_background": 0xFFFFFF}


def _legacy_source(bitmap: BitmapData) -> BitmapData | None:
    """The source a recording DC transfers from a legacy (Bitmap16) bitmap.

    The bitmap is selected into a memory DC compatible with the recording
    DC. A monochrome or reference-depth bitmap selects, and the transfer then
    records nothing; any other depth fails to select, so the transfer reads
    the memory DC's default bitmap.
    """
    if read_bitmap16(bitmap).device in (1, REFERENCE_BITS):
        return None
    return DEFAULT_MEMORY_BITMAP
