"""The units of a WMF made of an EMF, and the places of the EMF in them."""

from dataclasses import replace
from fractions import Fraction
from math import copysign, floor, hypot, isfinite

from ..constants import (
    MM_ISOTROPIC,
    MM_TEXT,
)
from ..gdi import UnsupportedOperation
from ..geometry import DevicePath
from ..mapping import Mapping, round_half_away
from ..mapping import fixed as sixteenths
from ..numeric import float32
from ..world import multiply
from . import fixed

HAIRLINE = 24  # Sixteenths of a pixel from which on GDI draws lines wider than one.
LARGEST_CLIP = -30000, -30000, 30000, 30000  # What a change of the clip starts from where there is none.
FARTHEST = (
    1 << 26
)  # GDI has 28 bits for a pixel, also for a size. Curves are made of lines from no larger numbers either.
FINEST = 32  # Units of a pixel. Drawing itself places points to 1/16 of one.


class Units:
    """The numbers of the WMF, for places in pixels."""

    def __init__(self, mode, device, header, *, as_windows, fineness, origin=(0, 0)):
        self.device = device
        self.origin = origin  # The pixel of the device that the WMF counts from.
        self.nearest = round_half_away if as_windows else lambda value: floor(value + 0.5)
        self.source_device = header.device, header.millimetres  # The device that the EMF was made for.
        self.mode = mode
        self.page = None
        self.fineness = fineness  # How many units a pixel has where the page doesn't say it.
        self.screen = device  # Where the drawing takes place.
        self.ahead = None  # How many units a pixel of that is for points and boxes.
        # How many pixels of the EMF's device one of this device is, across and upright.
        self.shown = tuple(1 / scale for scale in device_scales(*self.source_device, device))
        if MM_TEXT < mode < MM_ISOTROPIC:
            window, viewport = replace(device, dpi=None).extents(mode)  # Windows takes the size, not the resolution.
            self.page = Mapping(mode=mode, window_extent=window, viewport_extent=viewport, device=device)
        elif as_windows and self.source_device != (device.pixels, device.millimetres):
            # Windows draws on the device that the EMF was made for. It only takes points and boxes straight to the
            # other device.
            self.screen = replace(device, pixels=header.device, millimetres=header.millimetres, dpi=None)
            self.ahead = device_scales(*self.source_device, device)

    def unit(self, x, y):
        """A pixel of the device in the units of the WMF."""
        if self.ahead is not None:  # In 28.4 numbers first.
            return tuple(
                floor(value * scale * 16 + Fraction(1, 2)) + 8 >> 4
                for value, scale in zip((x, y), self.ahead, strict=True)
            )
        if self.page is None:
            return x * self.fineness, y * self.fineness
        return self.page.device_logical_point(x, y)

    def direct(self, x, y):
        """A pixel that Windows takes straight to the device of the WMF."""
        if self.ahead is None:
            return self.unit(x, y)
        return tuple(floor(value * scale + Fraction(1, 2)) for value, scale in zip((x, y), self.ahead, strict=True))

    def fixed(self, point):
        """A 28.4 point in the finer units of a page. They are rounded down, so that they stay on their pixel."""
        return tuple(value * self.fineness >> 4 for value in point)

    def exact(self, point):
        """A point in pixels, not rounded to a unit unless the page has its own."""
        if self.page is None:
            return tuple(value * self.fineness for value in point)
        return self.page.fixed_logical_point(*(round(value * 16) for value in point))

    def box(self, left, top, right, bottom):
        (left, top), (right, bottom) = self.unit(left, top), self.unit(right, bottom)
        return min(left, right), min(top, bottom), max(left, right), max(top, bottom)

    def near(self, edge, place):
        """The unit nearest to a 28.4 place that still rounds to a pixel."""
        first, last = self.near_range(edge)
        return max(first, min(last, place * self.fineness >> 4))

    def near_range(self, edge):
        """The first and the last unit that round to a pixel. GDI rounds to sixteenths before."""
        middle, half = edge * self.fineness, self.fineness // 2
        return middle - half, middle + half - max(1, self.fineness // 16)

    @property
    def per_pixel(self):
        """How many units of the WMF a pixel is across and upright."""
        if self.ahead is not None:
            return tuple(self.ahead)
        if self.page is None:
            return Fraction(self.fineness), Fraction(self.fineness)
        extents = zip(self.page.window_extent, self.page.viewport_extent, strict=True)
        return tuple(abs(Fraction(window, viewport)) for window, viewport in extents)

    def far_edges(self, right, bottom):
        """The far edges of a figure that ends on these pixels, in units that round to the next."""
        return ((2 * edge + 1) * self.fineness // 2 for edge in (right, bottom))

    def edges(self, header):
        """The edges of the frame in pixels, as the WMF counts them."""
        return tuple(
            edge - start for edge, start in zip(frame_edges(header, self.device), self.origin * 2, strict=True)
        )

    def page_box(self, header):
        """The pixels of a picture of the frame."""
        left, top, right, bottom = self.edges(header)
        width, height = (int(abs(size) + Fraction(1, 2)) for size in (right - left, bottom - top))
        left, top = (int(edge + Fraction(1, 2)) for edge in (min(left, right), min(top, bottom)))
        return left, top, left + width, top + height

    def frame(self, header, *, as_windows=False):
        """The records that all others stand on. Windows writes the size in pixels, whatever the units of the page are."""
        left, top, right, bottom = self.edges(header)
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
            if not as_windows:
                width, height = (
                    round_half_away(Fraction(size * window, viewport))
                    for size, window, viewport in zip((right - left, bottom - top), *self.page.extents, strict=True)
                )
        if max(map(abs, (x, y, width, height))) > 0x7FFF:
            raise UnsupportedOperation(f"A WMF has no window as large as the frame of this EMF: {width} x {height}")
        return (
            fixed.SetMapMode(self.mode),
            fixed.SetWindowOrg(y=y, x=x),
            fixed.SetWindowExt(y=height, x=width),
        )


class Places:
    """Where the logical points of a DC with this mapping are in the WMF."""

    def __init__(self, units, mapping):
        self.units, self.mapping = units, mapping

    @property
    def far(self):
        """The transform to the device of the WMF, where that is another one."""
        if self.units.ahead is None:
            return self.mapping
        across, down = map(float32, self.units.ahead)
        world = multiply(self.mapping.world, (across, 0.0, 0.0, down, 0.0, 0.0), checked=False)
        return replace(self.mapping, world=world)

    def point(self, x, y, mapping=None):
        m11, m12, m21, m22, dx, dy = (mapping or self.mapping).device_world
        return tuple(
            float32(float32(float32(x * a) + float32(y * b)) + float32(d))
            for a, b, d in ((m11, m21, dx), (m12, m22, dy))
        )

    def pixel(self, x, y, mapping=None):
        """The nearest pixel. Drawing finds the nearest sixteenth of one first."""
        return tuple(self.units.nearest(value) if isfinite(value) else 1 << 31 for value in self.point(x, y, mapping))

    def far_pixel(self, x, y):
        """The nearest pixel of the device of the WMF, where that is another one."""
        return self.pixel(x, y, mapping=self.far)

    def at(self, x, y):
        if self.units.fineness > 1:
            return self.units.fixed(self.mapping.fixed_point(x, y))
        if self.units.ahead is not None:
            return self.far_pixel(x, y)
        if self.units.page is None or self.unscaled:
            return self.units.unit(*self.pixel(x, y))
        return self.units.page.fixed_logical_point(*self.mapping.fixed_point(x, y))

    def corner(self, x, y):
        """A corner of a bitmap, which drawing takes to the nearest pixel at once."""
        if self.units.fineness == 1:
            return self.at(x, y)
        return tuple(floor(value * self.units.fineness) if isfinite(value) else 1 << 31 for value in self.point(x, y))

    def size(self, x, y, width, height):
        """The place and the size of a box, which a mirroring transform makes negative."""
        left, top = self.corner(x, y)
        right, bottom = self.corner(x + width, y + height)
        return {"x": left, "y": top, "width": right - left, "height": bottom - top}

    def displacement(self, x, y):
        """The pixels that the record moves a clip by. A half is added in single precision, unlike for the move itself."""
        m11, m12, m21, m22 = self.mapping.device_world[:4]
        moves = (float32(float32(x * a) + float32(y * b)) for a, b in ((m11, m21), (m12, m22)))
        return tuple(int(copysign(floor(float32(abs(move) + 0.5)), move)) if isfinite(move) else 0 for move in moves)

    def all(self, points):
        return tuple(self.at(*point) for point in points)

    def whole(self, point):
        """A 28.4 point in the units of the WMF. A transform takes it back to a logical point first."""
        if self.units.fineness > 1:
            return self.units.fixed(point)
        if self.unscaled:
            return self.units.direct(*(value + 8 >> 4 for value in point))
        return self.at(*self.mapping.fixed_logical_point(*point))

    def end(self, point):
        """The place of a current position, as GetCurrentPositionEx gives it."""
        return self.at(*self.mapping.text_end(point))

    @property
    def unscaled(self):
        return self.mapping.device_world[:4] == (1, 0, 0, 1)

    @property
    def warped(self):
        """Whether the transform makes a circle an ellipse, which no pen of a WMF is."""
        m11, m12, m21, m22 = map(float, self.mapping.device_world[:4])
        across, down = hypot(m11, m12), hypot(m21, m22)
        return not (0.98 < across / (down or 1) < 1.02 and abs(m11 * m21 + m12 * m22) < 0.02 * across * down)

    def distorts(self, width):
        """Whether a pen is an ellipse that is at least a pixel longer than wide.

        Anything less shows less than its outline would: that has gaps where it is drawn smaller, as it has no least
        width.
        """
        m11, m12, m21, m22 = map(float, self.mapping.device_world[:4])
        longer = min(hypot(m11 + m22, m12 - m21), hypot(m11 - m22, m12 + m21))
        return self.warped and abs(width) * longer >= 1

    def figure(self, path, *, close=False):
        finer = fineness = self.units.fineness
        while finer > 1 and any(abs(value) * finer > FARTHEST for each in path.commands for p in each for value in p):
            finer //= 2  # Curves this large would have too many lines.
        if finer == 1 or path.straight:
            points = [self.whole(point) for point in path.flattened().vertices]
        else:  # Lines are as close to a curve as in a drawing whose pixels are these units.
            curves = [[(x * finer, y * finer) for x, y in command] for command in path.commands]
            points = [
                (x * fineness // finer >> 4, y * fineness // finer >> 4)
                for x, y in DevicePath(curves, path.closed).flattened().vertices
            ]
        if (close or path.closed) and (points[0] != points[-1] or path.commands and len(path.commands[-1]) == 4):
            points.append(points[0])  # GDI closes a figure whose last curve ends at its start once more.
        return tuple(points)

    @property
    def stretch(self):
        """How much longer the transform makes something across and something upright, in pixels."""
        m11, m12, m21, m22 = self.mapping.device_world[:4]
        return hypot(m11, m12), hypot(m21, m22)

    def scales(self):
        """How much longer the transform makes something across and something upright."""
        m11, m12, m21, m22 = self.far.device_world[:4]
        scales = hypot(m11, m12), hypot(m21, m22)
        units = self.units.per_pixel if self.units.ahead is None else (1, 1)
        return tuple(
            Fraction(scale if isfinite(scale) else 0) * unit for scale, unit in zip(scales, units, strict=True)
        )

    def pen_width(self, width):
        """The width of a pen in units, where they are fine enough the one that GDI rounds to the same sixteenth."""
        scales = [abs(width) * scale for scale in self.scales()]
        if self.units.fineness < 16:
            return round_half_away(scales[0])
        across, down = (sixteenths(wide / unit) for wide, unit in zip(scales, self.units.per_pixel, strict=True))
        if down < HAIRLINE <= across and across + down < 2 * HAIRLINE:
            across = HAIRLINE - 1  # The pens of a WMF are round, and it is nearer to a line of one pixel than of two.
        return round_half_away(Fraction(across, 16) * self.units.per_pixel[0])

    def widest(self, width):
        """How many pixels wide a pen is at most."""
        return round_half_away(
            abs(width) * max(scale / unit for scale, unit in zip(self.scales(), self.units.per_pixel, strict=True))
        )

    def figure_box(self, a):
        """The box of a figure, whose far edges a WMF's leave out."""
        if self.units.fineness > 1:
            corners = self.mapping.fixed_point(a["left"], a["top"]), self.mapping.fixed_point(a["right"], a["bottom"])
            (left, right), (top, bottom) = map(sorted, zip(*corners, strict=True))
            left, top = self.units.fixed((left, top))
            right, bottom = self.units.far_edges(right + 8 >> 4, bottom + 8 >> 4)
            return {"left": left, "top": top, "right": right, "bottom": bottom}
        corners = self.far_pixel(a["left"], a["top"]), self.far_pixel(a["right"], a["bottom"])
        (left, right), (top, bottom) = map(sorted, zip(*corners, strict=True))
        if self.units.ahead is not None:
            return {"left": left, "top": top, "right": right + 1, "bottom": bottom + 1}
        left, top = self.units.unit(left, top)
        right, bottom = self.units.unit(right + 1, bottom + 1)
        return {"left": left, "top": top, "right": right, "bottom": bottom}


def frame_edges(header, device):
    """The edges of an EMF's frame in pixels of a device."""
    return tuple(
        Fraction(edge * pixels, millimetres * 100)
        for edge, pixels, millimetres in zip(header.frame, device.pixels * 2, device.millimetres * 2, strict=True)
    )


def _meant_edge(edge, step):
    """The whole pixel that an edge stands for, unless it is farther away than one of the steps edges are told in."""
    return round(edge) if abs(edge - round(edge)) <= step else edge


def device_scales(pixels, millimetres, device):
    """How many pixels of a device are as long as one of another."""
    sizes = zip(millimetres, pixels, device.pixels, device.millimetres, strict=True)
    return [Fraction(size * theirs, count * length) for size, count, theirs, length in sizes]
