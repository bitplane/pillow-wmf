"""The bitmaps, masks and gradients of an EMF in a WMF made of it."""

from contextlib import contextmanager
from dataclasses import replace
from math import ceil
from operator import ge, gt, lt
from struct import pack, unpack

from PIL import Image, ImageChops

from ..bitmap import RejectedBitmap, RGBBitmap, encode_dib, encode_dib24, read_dib
from ..clip import ClipRegion, PolygonRegion, RegionMask
from ..color_adjustment import NEUTRAL
from ..constants import (
    BLACKONWHITE,
    BS_NULL,
    COLORONCOLOR,
    HALFTONE,
    RGN_AND,
    SRCCOPY,
)
from ..dib_header import Compression, DIBHeader, dib_header, row_bytes, with_fields
from ..emf.dib import DIB_PAL_COLORS, DIB_PAL_INDICES, info_header
from ..emf.variable import GRADIENT_FILL_TRIANGLE
from ..gdi import Call
from ..mapping import Mapping, rounded
from ..objects import BitmapData
from ..paint import uses_brush, uses_source
from ..palette import colorref
from ..raster import RasterContext
from ..surface import Surface
from ..transfer import TransferMask, is_monochrome
from . import bitmaps, fixed
from .conversion_ground import is_even, mixed, sampled
from .conversion_reach import COARSE, reached
from .conversion_units import LARGEST_CLIP

BLACK_AND_WHITE = (0, 0, 0), (255, 255, 255)
NO_CLIP = ClipRegion()
DITHER_SIZE = 65, 65  # Of the table that Windows dithers colours by as it adjusts them.
LARGE = 1 << 18  # Pixels of a picture that is written in runs, which ImageMagick doesn't read in a WMF.
SRCAND = 0x008800C6
SRCINVERT = 0x00660046
SRCPAINT = 0x00EE0086
# The operations that have a name, by their ROP3. Windows doesn't look at the low word, but other programs do.
NAMED = {
    rop >> 16: rop
    for rop in (
        *(0x000042, 0x1100A6, 0x330008, 0x440328, 0x550009, 0x5A0049, 0xBB0226, 0xC000CA, 0xF00021, 0xFB0A09),
        *(0xFF0062, SRCAND, SRCCOPY, SRCINVERT, SRCPAINT),
    )
}
NO_CHANGE = 0xAA  # The ROP3 that leaves what is there.
MASK = 0x00FF0000  # MaskBlt's operation that draws the mask: white where it is set, black elsewhere.


class Transfers:
    """Writes the bitmaps that calls draw in a DC, and pictures of what no record of a WMF draws."""

    def __init__(self, dc):
        self.dc = dc
        self._restored = None  # The last record after a bitmap that took other colours of text.

    def write_gradient(self, call):
        vertices = call.kwargs["vertices"]
        points = tuple(vertex[:2] for vertex in vertices)
        if self.dc.as_windows or not call.kwargs["meshes"]:
            return
        if call.kwargs["mode"] != GRADIENT_FILL_TRIANGLE:  # A box has two corners more when it is turned.
            pairs = [(vertices[first], vertices[second]) for first, second in call.kwargs["meshes"]]
            points += tuple(place for a, b in pairs for place in ((a[0], b[1]), (b[0], a[1])))
        if self.dc.overflows(points):
            self.stamp_page(call)
        else:
            self._stamp(call, self.dc._mapped_path(points))

    def write(self, call):
        a = call.kwargs
        name = call.name
        handler = getattr(self, f"_transfer_{name}", None)
        if handler is None and name != "plg_blt":
            if not self.dc.as_windows:
                self._stamp(call, self._transfer_corners(a))
            return
        both = _both(a.get("rop", 0))
        drawing = both if a.get("mask") else both[:1]
        if not self.dc.as_windows and all(rop >> 16 == NO_CHANGE for rop in drawing):
            return
        if not self.dc.as_windows and self.dc.state.brush.style == BS_NULL and any(map(uses_brush, drawing)):
            return
        if not self.dc.as_windows and self.dc.overflows(self._logical_corners(a)):
            self.stamp_page(call)
            return
        if not self.dc.as_windows and self._needs_picture(call):
            self._stamp(call, self._transfer_corners(a))
            return
        if self.dc.as_windows and name == "mask_blt" and self._masks(a) and not any(map(uses_source, both)):
            a = a | {"source": None}
            call = Call(name, tuple(a.items()))
        try:
            if self.dc.mapping.rotated or call.name == "plg_blt":
                self._turned(call)
            else:
                handler(a)
        except RejectedBitmap:
            pass

    def _needs_picture(self, call):
        """Whether only a picture of what a transfer draws is the same: in its final colours, or turned."""
        a, name = call.kwargs, call.name
        source = a.get("source")
        if name == "plg_blt" or name == "mask_blt" and (a["mask"] or self.dc.mapping.rotated):
            if self.dc.mapping.rotated or name == "plg_blt" or not self.dc.places.unscaled:
                return True
            if a["source"] is not None and not any(map(uses_source, _both(a["rop"]))):
                return True  # A source that isn't read can be refused, or smaller than the mask.
            left, top, right, bottom = _around(self._transfer_corners(a))
            page = self.dc._bounds
            # A mask without a picture starts elsewhere where the page cuts it off.
            return a["source"] is None and (left < page[0] or top < page[1] or right > page[2] or bottom > page[3])
        if source is None or not uses_source(a.get("rop", SRCCOPY)):
            return False
        if "width" in a and self.dc.units.fineness <= COARSE:
            place = self._place(a).values()
            if not reached((*place, *(a.get(name, 0) for name in ("src_x", "src_y", "src_width", "src_height")))):
                return True
        adjusted = self.dc.state.color_adjustment != NEUTRAL and self.dc.state.stretch_mode == HALFTONE
        return adjusted or self.dc.mapping.rotated or _is_run_length(source)

    def _transfer_corners(self, a):
        return self.dc._mapped_path(self._logical_corners(a))

    def _logical_corners(self, a):
        if "points" in a:
            upper_left, upper_right, lower_left = a["points"]
            lower_right = tuple(b + c - o for o, b, c in zip(*a["points"], strict=True))
            return upper_left, upper_right, lower_right, lower_left
        x, y, width, height = a["x"], a["y"], a["width"], a["height"]
        return (x, y), (x + width, y), (x + width, y + height), (x, y + height)

    def stamp_page(self, call):
        """Write what a call draws on the page as a picture, wherever that is.

        How its numbers overflow depends on where the page starts, so all of the page is drawn.
        """
        left, top, right, bottom = (edge * 16 for edge in self.dc._bounds)  # In 28.4, as corners are.
        self._stamp(call, ((left, top), (right, bottom)), box=self.dc._bounds)

    def _stamp(self, call, corners, *, box=None):
        """Write what a call without a record of a WMF draws as a picture, if that doesn't depend on what is below."""
        clip = self.dc.state.clip.within(self.dc._bounds).bounds
        if clip is None:
            return
        clip = box or clip
        left, top, right, bottom = _around(corners)
        # A turned one can reach a pixel further.
        left, top = max(left - 1, clip[0]), max(top - 1, clip[1])
        width, height = min(right + 1, clip[2]) - left, min(bottom + 1, clip[3]) - top
        if width <= 0 or height <= 0:
            return
        if width * height > self.dc.max_bitmap_pixels:
            self.dc.lose(f"A WMF has no record for {call.name}, and it is too large for a picture")
            return
        dark, light = (self._stamped(call, left, top, width, height, paper) for paper in (0, 255))
        if dark == light:
            passes = [(SRCCOPY, dark)]
        else:
            # Every operation gives a bit of the paper, its opposite, 0 or 1.
            kept = (int.from_bytes(dark) ^ int.from_bytes(light)).to_bytes(len(dark))
            if call.name == "alpha_blend" and set(kept) - {0, 255}:
                self._blend(call, corners, (left, top, width, height), dark, light)
                return
            if all(byte == 255 for byte in kept) and not any(dark):
                return
            left, top, width, height, dark, kept = _changed(left, top, width, height, dark, kept)
            passes = [(SRCAND, kept), (SRCINVERT, dark)] if any(kept) else [(SRCCOPY, dark)]
        with self._clipped_pixels():
            self._write_passes(self._pixels_place(left, top, width, height), passes, width, height)

    @contextmanager
    def _clipped_pixels(self):
        """Take a clip away that is long in rectangles, for pictures that have only its pixels already."""
        ragged = self.dc.ragged_clip() is not None
        if ragged:
            self.dc.write(fixed.SaveDC())
            self.dc.write(fixed.SelectClipRegion(0))
        yield
        if ragged:
            self.dc.write(fixed.RestoreDC(-1))

    def _write_passes(self, place, passes, width, height):
        """Draw pictures one after the other, with one row or column of them where all are the same."""
        rows, columns = height, width
        if all(pixels == pixels[: 3 * width] * height for _, pixels in passes):
            rows = 1
        elif all(_repeats(pixels, width) for _, pixels in passes):
            columns = 1
            passes = [
                (rop, b"".join(pixels[at : at + 3] for at in range(0, len(pixels), 3 * width)))
                for rop, pixels in passes
            ]
        stretched = self.dc.state.stretch_mode == HALFTONE
        if stretched:
            self.dc.write(fixed.SaveDC())
            self.dc.write(fixed.SetStretchBltMode(COLORONCOLOR))
        for rop, pixels in passes:
            picture = compact(RGBBitmap(columns, rows, pixels[: 3 * columns * rows]))
            self._pass(place, rop, picture, src_width=columns, src_height=rows)
        if stretched:
            self.dc.write(fixed.RestoreDC(-1))

    def _blend(self, call, corners, box, dark, light):
        """Draw pixels that mix with what is below: in their final colours where that is known, or else some of them."""
        a = call.kwargs
        size = a["src_width"], a["src_height"]
        whole = _around(corners)
        shown = whole[2] - whole[0], whole[3] - whole[1]
        ground = None
        if self.dc.ground is not None:
            ground = self.dc.ground.before(*self.dc.place)
        upright = not self.dc.mapping.rotated and all(map(lt, corners[0], corners[2]))
        fine = all(map(ge, size, shown)) or ground is not None and is_even(ground, whole, self.dc._bounds)
        if upright and fine and size[0] * size[1] <= self.dc.max_bitmap_pixels:
            # The pixels of the source, which stay sharp in a larger picture.
            plain = Call(call.name, tuple((a | {"x": 0, "y": 0, "width": size[0], "height": size[1]}).items()))
            mapping = Mapping.pixels(surface_width=size[0])
            papers = 0, 255, None if ground is None else sampled(ground, whole, self.dc._bounds, *size)
            rows = mixed(*(self._drawn(plain, (0, 0), *size, mapping, rop=None, paper=paper) for paper in papers), size)
            smooth = a["blend"] >> 8 & 1 and size != shown
            if not smooth or min(map(min, rows)) >= 0xFF000000:  # Masks aren't smoothed.
                place = self._place(a)
                if self._fill_clip(rows, place, whole):
                    return
                # In pixels of the page it can have the clip, unless it is finer than these.
                if any(map(gt, size, shown)) or self.dc.ragged_clip() is None:
                    self._write_mixed(rows, place, HALFTONE if smooth else COLORONCOLOR)
                    return
        left, top, width, height = box
        both = None if ground is None else self._stamped(call, left, top, width, height, ground)
        with self._clipped_pixels():
            self._write_mixed(mixed(dark, light, both, (width, height)), self._pixels_place(left, top, width, height))

    def _fill_clip(self, rows, place, box):
        """Fill the path that is the clip, if a picture of one colour covers it, as it is larger in rectangles.

        Only if this gives the same pixels: the edges of a curve would differ at the size of the EMF.
        """
        colors = set().union(*rows)
        if len(colors) > 1 or not all(pixel >= 0xFF000000 for pixel in colors):
            return False
        color = tuple(colors.pop().to_bytes(4)[1:])
        clip, figures, mode, _ = self.dc.clip_outline
        left, top, width, height = place.values()
        inside = all(left <= x <= left + width and top <= y <= top + height for figure in figures for x, y in figure)
        ragged = None
        if clip is not self.dc.state.clip or not inside or not self.dc.fills_as_clip():
            ragged = self.dc.ragged_clip()
            if ragged is None:
                return False
            ragged = ragged.clipped(box)
        self.dc.write(fixed.SaveDC())
        self.dc.write(fixed.SelectClipRegion(0))
        if ragged is None:
            self.dc.texts.letters.fill(figures, color, mode=mode)
        else:
            self.dc.fill_pixels(ragged, color)
        self.dc.write(fixed.RestoreDC(-1))
        return True

    def _write_mixed(self, rows, place, mode=COLORONCOLOR):
        from ..emfplus.dual_bitmaps import color_bitmap, masked_bitmaps  # It imports this package.

        kept = {pixel >> 24 for pixel in set().union(*rows)}
        if kept == {0}:
            return
        form = {"image": True, "compact": len(rows) * len(rows[0]) > LARGE, "exact": True}
        if kept == {255}:
            passes = [(SRCCOPY, color_bitmap(rows, **form))]
        else:
            if kept - {0, 255}:
                self.dc.lose("What is below this picture isn't known, and a WMF has none that lets it shine through")
            passes = zip((SRCPAINT, SRCAND), masked_bitmaps(rows, **form), strict=True)
        self.dc.write(fixed.SaveDC())
        self.dc.write(fixed.SetStretchBltMode(mode))
        for rop, picture in passes:
            self._pass(place, rop, picture, src_width=len(rows[0]), src_height=len(rows))
        self.dc.write(fixed.RestoreDC(-1))

    def _place(self, a):
        return self.dc.places.size(a["x"], a["y"], a["width"], a["height"])

    def _mask(self, a):
        return read_dib(a["mask"], color_usage=a["mask_usage"], max_pixels=self.dc.max_bitmap_pixels)

    def _context(self, surface):
        return RasterContext.lent(surface, limits=self.dc.limits, geometry=self.dc.geometry, fonts=self.dc.fonts)

    def _pixels_place(self, left, top, width, height):
        x, y = self.dc.units.unit(left, top)
        far = self.dc.units.unit(left + width, top + height)
        return {"x": x, "y": y, "width": far[0] - x, "height": far[1] - y}

    def _stamped(self, call, left, top, width, height, paper):
        """What a call draws there on a grey paper, or on a surface that is as large as the page.

        Where the dither of its colours starts depends on the place in the picture.
        """
        near, far = (left, top), (left + width, top + height)
        clip = self.dc.state.clip.within(self.dc._bounds)
        if clip.bounds and clip.rectangle is None:  # It matters how many rectangles it has, also elsewhere.
            whole = tuple(map(min, near, clip.bounds[:2])), tuple(map(max, far, clip.bounds[2:]))
            if (whole[1][0] - whole[0][0]) * (whole[1][1] - whole[0][1]) <= self.dc.max_bitmap_pixels:
                near, far = whole
        x, y = (
            edge - first + (first - start) % size
            for edge, first, start, size in zip((left, top), near, self.dc._bounds, DITHER_SIZE, strict=False)
        )
        across, down = far[0] - left + x, far[1] - top + y
        if not isinstance(paper, int):
            paper = sampled(paper, (left - x, top - y, *far), self.dc._bounds, across, down)
        pixels = self._drawn(call, (left - x, top - y), across, down, rop=None, paper=paper, clip=self.dc.state.clip)
        rows = range(3 * (across * y + x), 3 * across * (y + height), 3 * across)
        return b"".join(pixels[at : at + 3 * width] for at in rows)

    def _turned(self, call):
        """A turned picture is written as one of the box around it, clipped to its outline."""
        a = call.kwargs
        if call.name == "pat_blt" and uses_source(a["rop"]) or call.name == "mask_blt" and not self._masks(a):
            return
        corners = self._transfer_corners(a)
        left, top, right, bottom = _around(corners)
        if self.dc.as_windows:
            m11, m12, m21, m22, dx, dy = self.dc.mapping.device_world
            places = [
                (rounded(x * m11 + y * m21 + dx), rounded(x * m12 + y * m22 + dy)) for x, y in self._logical_corners(a)
            ]
            left, top, right, bottom = (edge(axis) for edge in (min, max) for axis in zip(*places, strict=True))
        if max(-left, -top, right, bottom) > 0x7FFF:
            if self.dc.as_windows:
                self.dc.lose(f"The place of this {call.name} is too far away for a WMF")
            else:
                self._stamp(call, corners)
            return
        whole = call.name == "plg_blt"
        more = self.dc.as_windows and whole  # The box has a row and a column too many.
        width, height = right - left + more, bottom - top + more
        if not width or not height:
            return
        x, y = self.dc.units.direct(left, top)
        far_x, far_y = self.dc.units.direct(left + width, top + height)
        place = {"x": x, "y": y, "width": far_x - x, "height": far_y - y}
        shown = self._with_palette(call) if self.dc.as_windows else call
        if shown is None:
            return
        origin, mapping = (left, top), self.dc.mapping
        if self.dc.units.ahead is not None and not whole:
            origin, mapping, width, height = (x, y), self.dc.places.far, place["width"], place["height"]
        passes = [
            (rop, self._picture(shown, origin, width, height, mapping, **drawing) if uses_source(rop) else None)
            for rop, drawing in self._passes(call.name, a)
        ]
        if whole:
            self.dc.write(fixed.SaveDC())
            for rop, source in passes:
                self._pass(place, rop, source, src_width=width, src_height=height)
            self.dc.write(fixed.RestoreDC(-1))
            return
        whole_corners = tuple((x + 8 & -16, y + 8 & -16) for x, y in corners)
        outline = PolygonRegion((whole_corners,)).clipped(LARGEST_CLIP)
        inside = self.dc.state.clip.combine(outline, RGN_AND, LARGEST_CLIP)
        if self.dc.fine_clips is not None:
            contour = [tuple(value * self.dc.units.fineness >> 4 for value in corner) for corner in corners]
            self.dc.fine_clips.add(self.dc.state.clip, inside, (contour,), RGN_AND)
        for part in [[each] for each in passes] if self.dc.as_windows else [passes] if passes else []:
            self.dc.write(fixed.SaveDC())
            self.dc.write_clip(inside)
            for rop, source in part:
                self._pass(place, rop, source, src_width=width, src_height=height)
            self.dc.write(fixed.RestoreDC(-1))

    def _pass(self, place, rop, source, src_x=0, src_y=0, *, src_width, src_height, as_is=True):
        if source is None:
            self.dc.write(bitmaps.DibBitBlt(**place, src_x=0, src_y=0, rop=rop))
            return
        a = {"src_x": src_x, "src_width": src_width, "src_height": src_height, "rop": rop}
        blit = self._blit_as_is if as_is else self._blit
        blit(place, a, src_y, source)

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
            if a["mask"] is None or fore == back and not self.dc.as_windows:  # The same on both sides needs no mask.
                return [(self._named(fore << 16), {"rop": SRCCOPY})]
            if a["source"] is None:  # The mask is the picture.
                return [(self._named(rop), {"rop": MASK}) for rop in (_halves(fore)[0], _halves(back)[1])]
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
        if self.dc.as_windows:
            return passes
        return [(self._named(rop), drawing) for rop, drawing in passes if rop != 0xAA0000]

    def _named(self, rop):
        return rop if self.dc.as_windows else NAMED.get(rop >> 16, rop)

    def _picture(self, call, origin, width, height, mapping, **drawing):
        if self.dc.as_windows:
            a = call.kwargs
            picture = self._indexes(call, origin, width, height, mapping)
            if picture is not None:
                return picture
            drawing["stretch"] = COLORONCOLOR
            if call.name == "mask_blt" and a["source"] is not None and a["mask"] is not None:
                call = Call(call.name, tuple((a | self._whole_mask(a)).items()))
        encode = encode_dib24 if self.dc.as_windows else compact
        return encode(RGBBitmap(width, height, self._drawn(call, origin, width, height, mapping, **drawing)))

    def _whole_mask(self, a):
        """The mask of a transfer with a row or a column for all of the picture. It has no bits beyond its edges.

        A mirrored one isn't mirrored, but begins at the same place.
        """
        mask = self._mask(a)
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
        layout = read_dib(BitmapData("dib", a[name].data), color_usage=usage, max_pixels=self.dc.max_bitmap_pixels)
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
        a, usage = call.kwargs, getattr(self.dc.record, "usage", 0)
        if a.get("source") is None or not usage:
            return call
        if usage != DIB_PAL_COLORS:
            return None
        bitmap = BitmapData("dib", info_header(self.dc.record.bitmap_info, usage) + self.dc.record.bits)
        layout = read_dib(bitmap, color_usage=usage, max_pixels=self.dc.max_bitmap_pixels)
        if layout.depth > 8 or not layout.complete or DIBHeader.read(bitmap.data).compression != Compression.RGB:
            return call
        entries = self.dc.written_entries(self.dc.state.palette)
        palette = [tuple(entry[:3]) for entry in entries]
        changes = {"source": _with_colors(layout, layout.with_palette(palette).colors)} | (
            {"color_usage": 0} if "color_usage" in a else {}
        )
        return Call(call.name, tuple((a | changes).items()))

    def _drawn(self, call, origin, width, height, mapping=None, *, rop=SRCCOPY, paper=0, clip=NO_CLIP, stretch=None):
        """The pixels of a box when only this call draws there, with another ``rop`` unless that is None.

        The ``paper`` is a level of gray or a picture.
        """
        if paper is None:
            return None
        surface = Surface(width, height, (paper, paper, paper) if isinstance(paper, int) else BLACK_AND_WHITE[1])
        if not isinstance(paper, int):
            surface.paste(paper, (0, 0, width, height))
        context = self._context(surface)
        mapping = mapping or self.dc.mapping
        x, y = mapping.viewport_origin
        mapping = replace(mapping, viewport_origin=(x - origin[0], y - origin[1]))
        context._font_xform = self.dc._font_xform
        context._state = replace(self.dc.state, mapping=mapping, clip=_moved_clip(clip, origin))
        if stretch is not None:
            context._state.stretch_mode = stretch
        arguments = call.kwargs | ({"rop": rop} if "rop" in call.kwargs and rop is not None else {})
        context.invoke(Call(call.name, tuple(arguments.items())))
        return context.image.convert("RGB").tobytes()

    def _masks(self, a):
        """Whether a mask is one that the EMF draws with: it has a bit for all of the picture.

        Windows writes nothing if the rows of the mask or of the source begin at the top.
        """
        if self.dc.as_windows:
            return all(bitmap is None or DIBHeader.read(bitmap.data).height > 0 for bitmap in (a["mask"], a["source"]))
        if a["mask"] is None:
            return True
        mask = self._mask(a)
        chosen = a["rop"] >> 16 & 0xFF != a["rop"] >> 24
        size = a["src_size"] or (a["width"], a["height"])
        place = TransferMask(mask, a["mask_x"], a["mask_y"])
        return mask.depth == 1 and mask.complete and not (chosen and not place.holds(*size))

    def _transfer_mask_blt(self, a):
        if not self._masks(a):
            return
        passes = self._passes("mask_blt", a)
        place = self._place(a)
        across, down = a["src_size"] or (a["width"], a["height"])
        source, x, y = a["source"], a["src_x"], a["src_y"]
        if source is None and a["mask"] is not None:
            colors = None if self.dc.as_windows else BLACK_AND_WHITE  # A mask's own mean nothing.
            source, x, y = self._bitmap(a["mask"], a["mask_usage"], colors)[0], a["mask_x"], a["mask_y"]
            if self.dc.as_windows:  # A mirrored mask isn't mirrored, and begins a pixel too far.
                x, y = (at + 1 - size if size < 0 else at for at, size in ((x, across), (y, down)))
        elif source is not None and a["mask"] is None:
            source = self._bitmap(source, 0)[0]
            y = self._first_row(y, down, passes[0][0], a["source"], source)
        for rop, drawing in passes:
            picture = None
            if uses_source(rop):
                if source is None:
                    return
                picture = source
                if a["source"] is not None and a["mask"] is not None:
                    picture = self._masked(a, drawing["rop"], across, down)
            as_is = a["source"] is None or a["mask"] is not None
            self._pass(place, rop, picture, x, y, src_width=across, src_height=down, as_is=as_is)

    def _masked(self, a, rop, across, down):
        """The source, with the part that is not wanted in black or white."""
        layout = read_dib(BitmapData("dib", a["source"].data), max_pixels=self.dc.max_bitmap_pixels)
        size = layout.width, layout.height
        surface = Surface(*size, (0, 0, 0))
        context = self._context(surface)
        box = {"x": 0, "y": 0, "width": size[0], "height": size[1], "src_x": 0, "src_y": 0}
        if not self.dc.as_windows:
            context.set_text_color(colorref(self.dc.state.text_color))
            context.set_background_color(colorref(self.dc.state.background_color))
        context.dib_bit_blt(**box, rop=SRCCOPY, source=a["source"])
        place = {"x": a["src_x"], "y": a["src_y"], "width": across, "height": down, "src_size": None}
        context.mask_blt(**(a | place | {"rop": rop}))
        encode = encode_dib24 if self.dc.as_windows else compact
        return encode(RGBBitmap(*size, context.image.convert("RGB").tobytes()))

    def _transfer_pat_blt(self, a):
        if uses_source(a["rop"]):
            return  # There is no bitmap.
        place = self._place(a)
        if not self.dc.as_windows and not reached(place.values()):
            place = self._shown(place)
            if place is None:
                return
        self.dc.write(bitmaps.DibBitBlt(**place, src_x=0, src_y=0, rop=a["rop"]))

    def _shown(self, place):
        """The part of a place that the picture shows, with a little around it, or None."""
        found = {}
        page = self.dc.units.box(*self.dc._bounds)
        for start, size, near, far in (("x", "width", *page[::2]), ("y", "height", *page[1::2])):
            beyond = min(ceil(self.dc.units.per_pixel[0]), (0x7FFF - (far - near)) // 2)
            edges = sorted((place[start], place[start] + place[size]))
            first, last = max(edges[0], near - beyond), min(edges[1], far + beyond)
            if first >= last:
                return None
            found |= {start: first, size: last - first}
        return found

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
        src_y = self._first_row(src_y, a["src_height"], a["rop"], a["source"], source)
        blit = self._blit_as_is if bottom_up else self._blit
        blit(self._place(a), a, src_y, source)

    def _first_row(self, src_y, rows, rop, given, written):
        """Where the rows start in a bitmap that may be written the other way up than it was given.

        All operations but SRCCOPY count the rows of a top-down bitmap from the other end.
        """
        before, after = (DIBHeader.read(bitmap.data).height for bitmap in (given, written))
        if self.dc.as_windows or (before < 0) == (after < 0) or rop >> 16 & 0xFF == SRCCOPY >> 16:
            return src_y
        return abs(after) - src_y - rows

    def _blit_as_is(self, place, a, src_y, source):
        """A WMF draws a bitmap in black and white in the colours of text, which this one doesn't take in an EMF.

        A mask and its picture stay next to each other, as other programs only then see that they belong together.
        """
        state = self.dc.state
        colors = state.text_color, state.background_color
        follows = self._restored is not None and self.dc.records[-1] is self._restored and not uses_brush(a["rop"])
        if follows:
            del self.dc.records[-2:]
        elif self.dc.as_windows or colors == BLACK_AND_WHITE or not self._is_monochrome(source):
            self._blit(place, a, src_y, source)
            return
        else:
            self._show_colors(*BLACK_AND_WHITE)
        self._blit(place, a, src_y, source)
        self._show_colors(*colors)
        self._restored = self.dc.records[-1]

    def _is_monochrome(self, bitmap):
        if DIBHeader.read(bitmap.data).depth != 1:
            return False
        return is_monochrome(read_dib(bitmap, max_pixels=self.dc.max_bitmap_pixels))

    def _show_colors(self, text, background):
        self.dc.write(fixed.SetTextColor(colorref(text)))
        self.dc.write(fixed.SetBkColor(colorref(background)))

    def _blit(self, place, a, src_y, source):
        self.dc.write(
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
        size = len(record.bits) if self.dc.device_bits else header.image_size
        data = with_fields(record.bitmap_info, height=header.height, image_size=size) + record.bits
        data += bytes(len(data) % 2)  # Records have whole words.
        place = self.dc.places.size(record.x, record.y, width, height)
        self._blit(place, a, src_y, BitmapData("dib", data))

    def _transfer_stretch_dib(self, a):
        self._transfer_dib_stretch_blt(a, a["color_usage"], bottom_up=True)

    def _bitmap(self, bitmap, usage, colors=None):
        """A bitmap in a form that a WMF always draws, and its height. It can be given other ``colors``."""
        layout = read_dib(BitmapData("dib", bitmap.data), color_usage=usage, max_pixels=self.dc.max_bitmap_pixels)
        if not layout.complete:
            raise RejectedBitmap("The bitmap ends early")
        if layout.depth == 64 and not self.dc.as_windows:
            raise RejectedBitmap("GDI doesn't draw it, and LibreOffice then nothing of the whole file")
        header = DIBHeader.read(bitmap.data)
        layout = layout.with_palette(self.dc.state.palette.colors())
        kept = layout.depth == 16 and not self.dc.as_windows and not (usage or header.size != 40)
        if layout.depth in (16, 32) and not kept or header.compression != Compression.RGB:
            encode = encode_dib24 if self.dc.as_windows else compact
            return encode(layout.decode()), layout.height
        given = colors is not None
        profile = header.size == 124 and not usage and bitmap.data[56:60] in (b"DEBM", b"KNIL")
        # Many programs know only the header of 40 bytes, and no more colours than the pixels can name.
        named = 1 << layout.depth if layout.depth <= 8 else 0
        plain = not self.dc.as_windows and (not profile and header.size != 40 or header.colors > named)
        colors = b"".join(bytes((blue, green, red, 0)) for red, green, blue in colors or layout.colors)
        if usage or header.size < 40 or given or plain:
            info = dib_header(layout.width, layout.height, layout.depth)
            if self.dc.as_windows and usage == DIB_PAL_INDICES:
                colors = b""
            colors = colors.ljust(4 << layout.depth, b"\0") if colors else colors
        else:
            info = bitmap.data[: header.size]
            if self.dc.as_windows:
                # Windows takes no colours where the header doesn't say how many there are.
                colors = colors[: 4 * header.colors]
                info = with_fields(info, colors=min(header.colors, 1 << layout.depth))
                if getattr(self.dc.record, "usage", 0) and not usage:  # It has colours for indices of the palette.
                    info, colors = with_fields(info, colors=0), colors.ljust(4 << layout.depth, b"\0")
        stride, height = row_bytes(layout.width, layout.depth), layout.height
        bits = bytes(layout.data[layout.offset : layout.offset + stride * height])
        signed = -height if layout.top_down else height
        size = header.image_size if self.dc.as_windows and not (usage or self.dc.device_bits) else stride * height
        info = b"".join((info[:8], pack("<i", signed), info[12:20], pack("<I", size), info[24:]))
        if profile and not plain:
            offset, count = unpack("<II", info[112:120])
            bits += bitmap.data[offset : offset + count]  # The colour profile, or the name of one.
        data = info + colors + bits
        return BitmapData("dib", data + b"\0" * (len(data) & 1)), height


def _changed(left, top, width, height, dark, kept):
    """The part of a picture outside which nothing changes: all is kept there, and nothing is added."""
    added, stays = (Image.frombytes("RGB", (width, height), pixels) for pixels in (dark, kept))
    box = ImageChops.lighter(added, ImageChops.invert(stays)).getbbox()
    parts = (each.crop(box).tobytes() for each in (added, stays))
    return left + box[0], top + box[1], box[2] - box[0], box[3] - box[1], *parts


def _repeats(pixels, width):
    """Whether each row has one colour."""
    size = 3 * width
    return all(pixels[at : at + size] == pixels[at : at + 3] * width for at in range(0, len(pixels), size))


def compact(bitmap):
    """A bitmap with a table of its colours if it has few of them."""
    red, green, blue = (bitmap.pixels[channel::3] for channel in range(3))
    image = Image.frombytes("RGB", (bitmap.width, bitmap.height), bitmap.pixels)
    found = image.getcolors(256)
    if found is None:
        return encode_dib24(bitmap)
    colors = sorted(color for _, color in found)
    depth = next(bits for bits in (1, 4, 8) if len(colors) <= 1 << bits)
    if row_bytes(bitmap.width, depth) * bitmap.height + 4 * len(colors) >= row_bytes(bitmap.width, 24) * bitmap.height:
        return encode_dib24(bitmap)
    places = {color: index for index, color in enumerate(colors)}
    samples = map(places.__getitem__, zip(red, green, blue, strict=True))
    return encode_dib(bitmap.width, bitmap.height, samples, depth=depth, colors=colors)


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


def _both(rop):
    """The operations of a MaskBlt where its mask is set and where it isn't."""
    return rop & 0xFFFFFF, rop >> 8 & 0xFF0000


def _around(corners):
    """The box in pixels around points of 1/16 of one."""
    places = [tuple(value + 8 >> 4 for value in corner) for corner in corners]
    return [edge(axis) for edge in (min, max) for axis in zip(*places, strict=True)]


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
