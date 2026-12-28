"""Logical-to-device coordinate state; the default device is the Windows reference bitmap."""

from array import array
from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from itertools import chain, cycle, repeat, starmap
from math import floor, hypot, isfinite
from operator import mul
from typing import Self

from .arguments import group, integer, located
from .constants import (
    GM_ADVANCED,
    GM_COMPATIBLE,
    LAYOUT_ORIENTATIONMASK,
    LAYOUT_RTL,
    MM_ANISOTROPIC,
    MM_HIENGLISH,
    MM_HIMETRIC,
    MM_ISOTROPIC,
    MM_LOENGLISH,
    MM_LOMETRIC,
    MM_TEXT,
    MM_TWIPS,
)
from .numeric import float32, int32, trunc_div, wrapped_pixel

# GDI converts single-precision results to integers only below this magnitude.
CONVERSION_LIMIT = 2**32


# How many answers about pens a mapping keeps, up to four for each pen.
KEPT_PENS = 256


def rounded(value: float) -> int:
    """Round half up; a result that is not finite converts to nothing, leaving zero."""
    try:
        return floor(value + 0.5)
    except (OverflowError, ValueError):
        return 0


def fixed(value: float) -> int:
    """Convert to signed 28.4; exact half-unit ties go away from zero.

    A magnitude GDI cannot convert, an infinity or a NaN leaves zero.
    """
    magnitude = abs(value) * 16
    if not magnitude < CONVERSION_LIMIT:
        return 0
    magnitude = floor(magnitude + 0.5)
    return -magnitude if value < 0 else magnitude


def fixed_translation(value: float) -> int:
    """``fixed`` for a translation. GDI takes the pixels of one that is too large for sixteenths of them."""
    return fixed(value) if abs(value) * 16 < CONVERSION_LIMIT else fixed(value / 16)


def _sixteenths(value) -> int:
    """``fixed`` for a coordinate left unscaled, which is never too large."""
    return value * 16 if isinstance(value, int) else fixed(value)


def _exact(value: float) -> Fraction:
    """A scale as a Fraction. One that is not finite draws as zero, since none of its products convert."""
    return Fraction(value) if isfinite(value) else Fraction(0)


def round_half_away(value) -> int:
    """``numeric.round_away``, in double precision, except that a value that is not finite leaves zero."""
    magnitude = rounded(abs(value))
    return magnitude if value >= 0 else -magnitude


def _page_extent(viewport: int, window: int) -> int | Fraction:
    """The viewport extent GDI scales by: its 28.4 value is a 32-bit integer, and wraps.

    Equal extents give a unit scale without this conversion.
    """
    return viewport if viewport == window or abs(viewport) < 2**27 else Fraction(int32(viewport * 16), 16)


# Logical units per inch of each physical mapping mode. A new isotropic
# mapping starts from the low-metric extents.
UNITS_PER_INCH = {
    MM_LOMETRIC: 254,
    MM_HIMETRIC: 2540,
    MM_LOENGLISH: 100,
    MM_HIENGLISH: 1000,
    MM_TWIPS: 1440,
    MM_ISOTROPIC: 254,
}


# World transforms are (m11, m12, m21, m22, dx, dy): x' = x*m11 + y*m21 + dx.
IDENTITY_TRANSFORM = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


SIZE = group(*[integer(32, signed=True)] * 2)


@dataclass(frozen=True)
class ReferenceDevice:
    """Device capabilities behind the physical mapping modes.

    These describe the device a DC belongs to, not the canvas being drawn.
    The default is the Windows reference bitmap device, the only profile
    with native references; others follow the same arithmetic unverified.

    Without a ``dpi``, physical window extents derive from the millimetre
    size instead, as native EMF playback does for the metafile's reference
    device. The size in micrometres, where a header has it, only enters the
    shape of a pixel. The DC of a ``printer`` starts with its own font.
    """

    pixels: tuple[int, int] = (1024, 768)
    millimetres: tuple[int, int] = (271, 203)
    dpi: tuple[int, int] | None = (96, 96)
    micrometres: tuple[int, int] | None = None
    printer: bool = False

    def __post_init__(self) -> None:
        for name in ("pixels", "millimetres"):
            try:
                SIZE(getattr(self, name))
            except (TypeError, ValueError) as error:
                raise located(error, name) from None
        if any(value <= 0 for value in (*self.pixels, *self.millimetres, *(self.dpi or ()))):
            raise ValueError("Device capabilities must be positive")

    def extents(self, mode: int) -> tuple[tuple[int, int], tuple[int, int]]:
        """Window and viewport extents selected by a physical mapping mode."""
        units = UNITS_PER_INCH[mode]
        if self.dpi is None:
            window = tuple(rounded(size * units / 25.4) for size in self.millimetres)
        else:
            window = tuple(rounded(pixels * units / dpi) for pixels, dpi in zip(self.pixels, self.dpi, strict=True))
        return window, (self.pixels[0], -self.pixels[1])

    @property
    def pixel_shape(self) -> float:
        """A pixel's width over its height, as MM_ISOTROPIC takes it: from the resolution, or else the size."""
        if self.dpi is not None:
            return float32(self.dpi[1] / self.dpi[0])
        width, height = self.pixels
        if self.micrometres is not None and all(self.micrometres):
            across, down = self.micrometres
            return float32(round_half_away(Fraction(height * across, width)) / down)
        across, down = self.millimetres
        return float32(float32(float32(across * height) / width) / down)


REFERENCE_DEVICE = ReferenceDevice()
EXACT_BITS = 24  # Of an integer that a FLOAT holds, as GDI makes one of each extent.


def enlarged(window, viewport, scales) -> tuple[tuple[int, int], tuple[int, int]]:
    """Extents of a page with a viewport larger by ``scales``, in units so fine that it can be by a part of a pixel."""
    finer = 1 << max(0, EXACT_BITS - max(map(abs, (*window, *viewport))).bit_length())
    larger = [side * finer * scale for side, scale in zip(viewport, scales, strict=True)]
    if (reach := max(map(abs, larger))) >= 2**31 - 1:  # Then coarser units have to do.
        coarser = Fraction(2**30) / Fraction(reach)
        larger, finer = [side * coarser for side in larger], finer * coarser
    return tuple(rounded(side * finer) or 1 for side in window), tuple(rounded(side) or 1 for side in larger)


def inverse(matrix) -> tuple[float, float, float, float] | None:
    """The inverse of a matrix from the logical plane to 28.4, or None where GDI cannot invert it.

    GDI computes it in float32. For a scale alone each axis takes the other's
    scale over their product, m22 / (m11 m22), which is not always the nearest
    float32 to 1 / m11. That is why halves round up on a page scaled by four
    sevenths but down at two thirds and four fifths.
    """
    f = float32
    m11, m12, m21, m22 = matrix
    determinant = f(f(m22 * m11) - f(m21 * m12))
    if not determinant:
        return None
    return f(m22 / determinant), -f(m12 / determinant), -f(m21 / determinant), f(m11 / determinant)


def fixed_vectors(logical, matrix) -> tuple[list[list[int]], bool]:
    """Logical vectors in 28.4, and whether every component converts.

    Each component is the float32 sum of its two float32 products through
    the 28.4 matrix. One that is infinite, NaN or too large keeps its logical
    value, read as 28.4: through an infinite entry, a zero component is NaN.
    Others from 2**27 pixels on wrap in 32 bits.
    """
    m11, m12, m21, m22 = (float32(16 * value) for value in matrix)
    vectors, converted = [], True
    for x, y in logical:
        vector = []
        for kept, a, b in ((x, m11, m21), (y, m12, m22)):
            value = float32(float32(y * b) + float32(x * a))
            converts = abs(value) < CONVERSION_LIMIT
            converted &= converts
            vector.append(int32(fixed(value / 16)) if converts else kept)
        vectors.append(vector)
    return vectors, converted


@dataclass
class Mapping:
    mode: int = MM_ANISOTROPIC
    window_origin: tuple[int, int] = (0, 0)
    viewport_origin: tuple[int, int] = (0, 0)
    window_extent: tuple[int, int] = (128, 128)
    viewport_extent: tuple[int, int] = (128, 128)
    layout: int = 0
    surface_width: int = 128
    device: ReferenceDevice = REFERENCE_DEVICE
    graphics_mode: int = GM_COMPATIBLE
    # Float32 world transform applied before the page mapping; GM_ADVANCED
    # is required. A rotating or shearing transform needs an identity page.
    world: tuple[float, float, float, float, float, float] = IDENTITY_TRANSFORM
    # Whether the DC has a world transform that is worked into the page here, as where a metafile plays another.
    # It changes how pens and boxes are drawn.
    world_in_page: bool = False
    # Whether MM_ISOTROPIC extents were set since the page was last used,
    # which is when GDI makes its units square.
    unsquared: bool = False
    # Whether a layout has made a page of a metric mode anisotropic since the mode was set.
    metric: bool = False
    # The size of the pixels that the viewport's extents count, in those of the device. It has to be recorded as
    # an anisotropic page.
    pixel: tuple[Fraction, Fraction] = (1, 1)
    # How many units there are to each one of the window. An edge that a layout moves by a unit still moves by all of them.
    fineness: int = 1

    def __setattr__(self, name, value):
        """What was worked out from the mapping is out of date with any change of it."""
        state = vars(self)
        for derived in DERIVED.intersection(state):
            del state[derived]
        state[name] = value

    @classmethod
    def pixels(cls, **options) -> Self:
        """A page whose units are the pixels of the device, as MM_TEXT's are."""
        return cls(mode=MM_TEXT, window_extent=(1, 1), viewport_extent=(1, 1), **options)

    @property
    def rtl(self):
        return bool(self.layout & LAYOUT_RTL)

    @property
    def transformed(self) -> bool:
        """Whether GDI takes the DC to have a world transform."""
        return self.world_in_page or self.world != IDENTITY_TRANSFORM

    @cached_property
    def rotated(self) -> bool:
        """Whether the world transform mixes the axes (rotates or shears)."""
        return bool(self.world[1] or self.world[2])

    @property
    def upward(self) -> bool:
        """Whether text in GM_ADVANCED takes the page to count upwards: by the mode that was set, whatever its extents."""
        return self.pixel == (1, 1) and (self.metric or MM_LOMETRIC <= self.mode <= MM_TWIPS)

    @cached_property
    def device_world(self) -> tuple:
        """The world transform followed by the page mapping, as one float32 matrix.

        GDI composes the two before mapping; with an identity page this is
        the world transform itself.
        """
        (sx, ox), (sy, oy) = ((float32(v / w), o) for v, w, o in self._axes())
        m11, m12, m21, m22, dx, dy = self.world
        if (sx, sy, ox, oy) == (1, 1, 0, 0):
            return self.world
        return (
            float32(m11 * sx),
            float32(m12 * sy),
            float32(m21 * sx),
            float32(m22 * sy),
            float32(float32(dx * sx) + ox),
            float32(float32(dy * sy) + oy),
        )

    def rotated_pen_scale(self, width: int) -> tuple[Fraction, Fraction]:
        """Device scales realizing a pen of ``width`` under a uniform rotation.

        Each device axis takes the logical width vector along that axis,
        rounds both components to 28.4 and truncates its length, so a pen
        narrows slightly at oblique angles.
        """
        m11, m12, m21, m22 = self.device_world[:4]
        if not width:
            return self.linear_scale
        return tuple(
            Fraction(floor(hypot(rounded(width * a * 16), rounded(width * b * 16))), 16 * width)
            for a, b in ((m11, m21), (m12, m22))
        )

    @property
    def extents(self) -> tuple[tuple[int, int], tuple[int, int]]:
        """The window and viewport extents the page is drawn with: MM_ISOTROPIC units are made square by now."""
        if self.unsquared:
            self.unsquared = False
            if self.mode == MM_ISOTROPIC:
                self.viewport_extent = self.isotropic_viewport()
        window = self.window_extent
        if self.fineness != 1:
            window = window[0] * self.fineness, window[1] * self.fineness
        if self.pixel != (1, 1):
            return enlarged(window, self.viewport_extent, self.pixel)
        return window, self.viewport_extent

    @property
    def origin(self) -> tuple[int, int]:
        """The window's origin in units of the page."""
        x, y = self.window_origin
        return x * self.fineness, y * self.fineness

    @cached_property
    def turn_and_scale(self) -> tuple:
        """All of the mapping that the size, turn and direction of text follow from, wherever it stands."""
        world = self.world[:4], self.device_world[:4] if self.rotated else None
        return self.graphics_mode, self.upward, self.rtl, self.extents, *world

    @property
    def identity_page(self) -> bool:
        window, viewport = self.extents
        return not self.rtl and self.window_origin == self.viewport_origin == (0, 0) and window == viewport

    @cached_property
    def identity(self) -> bool:
        """Whether world-to-device is the identity: GDI's world-to-page and page-to-device identity flags.

        The world transform must be exactly the identity, translation
        included, and the page an identity with both origins at zero.
        """
        return self.identity_page and self.world == IDENTITY_TRANSFORM

    @cached_property
    def page_scale(self):
        """The signed scale of the page alone, without the world transform."""
        x, y = (Fraction(_page_extent(v, w), w) for w, v in zip(*self.extents, strict=True))
        return (-x if self.rtl else x), y

    @cached_property
    def linear_scale(self):
        """Signed linear transform for pen support and logical directions.

        Point mapping separately preserves native product/translation rounding.
        Under a rotating or shearing transform these are the lengths of the
        transformed unit vectors, which a rotation preserves.
        """
        if self.rotated:
            m11, m12, m21, m22 = (_exact(value) for value in self.device_world[:4])
            return tuple(_exact(hypot(a, b)) for a, b in ((m11, m12), (m21, m22)))
        x, y = self.page_scale
        return x * _exact(self.world[0]), y * _exact(self.world[3])

    @cached_property
    def _pens(self) -> dict:
        return {}

    def kept(self, work, *of):
        """What ``work`` makes of these values of a pen under this mapping, kept until the mapping changes: most calls
        share a few pens."""
        key = work, *of
        if key not in self._pens:
            answer = work(*of, self)
            if len(self._pens) >= KEPT_PENS:
                self._pens.clear()
            self._pens[key] = answer
        return self._pens[key]

    @cached_property
    def translation_only(self) -> bool:
        """Whether the realized FLOAT transform leaves both axes unchanged."""
        return all(float32(scale) == 1 for scale in self.linear_scale)

    def last_unit(self, width: int) -> int:
        """How far the page is moved to mirror it on a surface of a width.

        GDI's MirrorWindowOrg converts the last device pixel to a logical
        integer with signed truncation before mapping back. At 3/2 scale the
        reflection origin is 126, not 127. A collapsed page has no such unit.
        """
        (window, _), (viewport, _) = self.extents
        return trunc_div((width - 1) * window, viewport * self.fineness) * self.fineness if viewport else 0

    def _axes(self):
        windows, viewports = self.extents
        origins = self.origin
        for i in range(2):
            viewport, window = viewports[i], windows[i]
            window_origin, viewport_origin = origins[i], self.viewport_origin[i]
            if i == 0 and self.rtl:
                window_origin += self.last_unit(self.surface_width)
                viewport = -viewport
                viewport_origin = -viewport_origin
            viewport = _page_extent(viewport, window)
            # Realize each FLOAT operation separately.
            # Rounding only the completed translation moves boundary pixels.
            scale = float32(viewport / window)
            window_translation = float32(-window_origin * scale)
            origin = float32(window_translation + viewport_origin)
            yield viewport, window, origin

    @cached_property
    def _transform(self) -> tuple[tuple[float, float], tuple[float, float]]:
        """Per-axis float32 (scale, origin): the world transform, then the page mapping.

        Each FLOAT product and sum is realized separately. With an identity
        page, as during EMF playback, these are the world transform itself.
        """
        axes = []
        for axis, (viewport, window, origin) in enumerate(self._axes()):
            scale = float32(viewport / window)
            if self.world != IDENTITY_TRANSFORM:
                world_scale, world_origin = self.world[3 * axis], self.world[4 + axis]
                scale, origin = float32(world_scale * scale), float32(float32(world_origin * scale) + origin)
            axes.append((scale, origin))
        return tuple(axes)

    @cached_property
    def _fixed_transform(self) -> tuple[float, float, int, int]:
        """The scales of ``_transform``, and its origins in 28.4."""
        (scale_x, origin_x), (scale_y, origin_y) = self._transform
        return scale_x, scale_y, fixed_translation(origin_x), fixed_translation(origin_y)

    def point(self, x: int, y: int) -> tuple[int, int]:
        if self.rtl or self.world != IDENTITY_TRANSFORM:
            return tuple(
                rounded(value * scale + origin) for value, (scale, origin) in zip((x, y), self._transform, strict=True)
            )
        (window, viewport), origin = self.extents, self.origin
        return (
            rounded(self.viewport_origin[0] + (x - origin[0]) * viewport[0] / window[0]),
            rounded(self.viewport_origin[1] + (y - origin[1]) * viewport[1] / window[1]),
        )

    def vector(self, x: int, y: int) -> tuple[int, int]:
        scale_x, scale_y = self.linear_scale
        return rounded(x * scale_x), rounded(y * scale_y)

    def clip_points(self, points) -> list[tuple[int, int]]:
        """The pixels of a clip's corners. Their 28.4 positions wrap in 32 bits, but only where something scales them."""
        if self.translation_only and not self.rotated:
            (_, dx), (_, dy) = self._transform
            dx, dy = (wrapped_pixel(fixed_translation(offset)) for offset in (dx, dy))
            return [(x + dx + self.rtl, y + dy) for x, y in points]
        return [(wrapped_pixel(x) + self.rtl, wrapped_pixel(y)) for x, y in self.fixed_points(points)]

    def edge_point(self, x: int, y: int) -> tuple[int, int]:
        """Map half-open device edges, rather than inclusive pixel centres."""
        x, y = self.device_point(x, y)
        return x + self.rtl, y

    def device_point(self, x: int, y: int) -> tuple[int, int]:
        """Driver coordinates: quantize translation and product to 28.4.

        The translation is realized separately, not reassociated with the
        logical coordinate as (value - window_origin) * scale. Both stages
        precede pixel rounding, which matters near half-pixel boundaries.
        Driver scale coefficients and products are single precision before
        fixed-point conversion; retaining Python doubles can miss a tie.
        ``point`` retains the separate LPtoDP-style integer conversion.
        """
        return tuple((coordinate + 8) // 16 for coordinate in self.fixed_point(x, y))

    def fixed_point(self, x, y):
        """Map a point without discarding its device-space sixteenths.

        Under a rotating or shearing transform each coordinate is the float32
        sum of its two float32 products, converted to 28.4, plus the 28.4
        translation.
        """
        if self.rotated:
            m11, m12, m21, m22, dx, dy = self.device_world
            x, y = float32(x), float32(y)
            return (
                fixed(float32(float32(x * m11) + float32(y * m21))) + fixed_translation(dx),
                fixed(float32(float32(x * m12) + float32(y * m22))) + fixed_translation(dy),
            )
        scale_x, scale_y, origin_x, origin_y = self._fixed_transform
        if scale_x == scale_y == 1:
            # A unit scale is a translation, applied to integers exactly.
            return _sixteenths(x) + origin_x, _sixteenths(y) + origin_y
        return fixed(float32(float32(x) * scale_x)) + origin_x, fixed(float32(float32(y) * scale_y)) + origin_y

    def shape_edges(self, left: int, right: int, *, twice=False) -> tuple[int, int]:
        """The logical edges that GDI maps for those of a shape.

        On a page that its layout mirrors they are one unit further left,
        where the pixel that they leave out is on the right again. GDI does
        that ``twice`` to a rectangle whose pen is wide.
        """
        shift = self.rtl * (1 + twice) * self.fineness
        return left - shift, right - shift

    def region_point(self, x: int, y: int) -> tuple[int, int]:
        """The pixel a corner of a region that is drawn falls on: GM_ADVANCED takes the ceiling of its 28.4 position."""
        if self.graphics_mode == GM_COMPATIBLE:
            return self.device_point(x, y)
        x, y = self.fixed_point(x, y)
        return (x + 15) // 16, (y + 15) // 16

    def figure_point(self, x: int, y: int) -> tuple[int, int]:
        """The 28.4 position of a figure's point, which GM_COMPATIBLE rounds to a whole pixel."""
        if self.graphics_mode == GM_ADVANCED:
            return self.fixed_point(x, y)
        x, y = self.device_point(x, y)
        return x * 16, y * 16

    def fixed_points(self, points) -> list[tuple[int, int]]:
        """Map a figure's points together, as GDI converts them in one call."""
        return list(self.each_fixed_point(tuple(points)))

    def converts(self, points) -> bool:
        """Whether the points are so near that all their products can be converted."""
        world = self.device_world
        if not self.rotated and world[0] == world[3] == 1:
            return True
        reach = max(map(abs, chain.from_iterable(points)), default=0)
        return reach * max(map(abs, world[:4])) * 32 < CONVERSION_LIMIT

    def each_fixed_point(self, points, *, opened=False) -> Iterable[tuple[int, int]]:
        """``fixed_points`` one after the other, for a sequence of any length.

        A coordinate whose product is too large to convert keeps the last one
        converted on its axis, zero at first; only the translation is added.
        Under a rotating or shearing transform a sum that overflows float32
        leaves every point at the translation. With ``opened`` the first point
        is converted by itself, as for a figure that opens with a move.
        """
        if self.converts(points):
            if self.rotated:
                return starmap(self.fixed_point, points)
            # ``fixed_point`` for each point.
            scale_x, scale_y, origin_x, origin_y = self._fixed_transform
            if scale_x == scale_y == 1:
                return ((_sixteenths(x) + origin_x, _sixteenths(y) + origin_y) for x, y in points)
            # An array rounds many numbers to single precision at once.
            products = map(mul, array("f", chain.from_iterable(points)), cycle((scale_x, scale_y)))
            values = map(fixed, array("f", products))
            return ((x + origin_x, y + origin_y) for x, y in zip(values, values, strict=True))
        if opened:
            return chain(self._each_converted(points[:1]), self._each_converted(points[1:]))
        return self._each_converted(points)

    def _each_converted(self, points):
        """Points of which some may be too large to convert."""
        m11, m12, m21, m22, dx, dy = self.device_world
        points = [(float32(x), float32(y)) for x, y in points]
        if self.rotated:
            sums = (float32(float32(x * a) + float32(y * b)) for x, y in points for a, b in ((m11, m21), (m12, m22)))
            if not all(map(isfinite, sums)):
                yield from repeat((fixed_translation(dx), fixed_translation(dy)), len(points))
                return
        last = [0, 0]
        for x, y in points:
            for axis, (across, down) in enumerate(((m11, m21), (m12, m22))):
                product = float32(float32(x * across) + float32(y * down))
                if abs(product) * 16 < CONVERSION_LIMIT:
                    last[axis] = fixed(product)
            yield last[0] + fixed_translation(dx), last[1] + fixed_translation(dy)

    def _linear(self):
        """The linear part of the logical-to-device transform: m11, m12, m21, m22."""
        if self.rotated:
            return self.device_world[:4]
        (m11, _), (m22, _) = self._transform
        return m11, 0.0, 0.0, m22

    def shape_box(self, left, top, right, bottom, *, clockwise=False):
        """The edges of a shape's logical box, in the order that GDI builds its figure on them.

        GM_ADVANCED sorts them, so that a mirroring transform mirrors the
        figure. GM_COMPATIBLE sorts them as a mirrored page has them in the
        device, so that figures run the same way on every page; a world
        transform it left behind still mirrors them. A clockwise figure is
        built with its top and bottom exchanged.
        """
        left, right = sorted((left, right))
        top, bottom = sorted((top, bottom))
        if self.graphics_mode == GM_COMPATIBLE:
            across, down = self.page_scale
            if across < 0:
                left, right = right, left
            if down < 0:
                top, bottom = bottom, top
        return (left, bottom, right, top) if clockwise else (left, top, right, bottom)

    def shape_corners(self, box, *, inside_frame=0):
        """The 28.4 corners of a box from ``shape_box``: left-top, right-top, right-bottom and left-bottom.

        GDI maps three of them, to whole pixels in GM_COMPATIBLE, and reflects
        the right-bottom one through them. A wide pen of ``inside_frame`` width
        insets each by a vector of its own, halved and rounded up, so opposite
        edges can end up a sixteenth out of parallel.
        """
        left, top, right, bottom = box
        # In this order: a coordinate that cannot be converted keeps the last one.
        rt, lt, lb = self.fixed_points(((right, top), (left, top), (left, bottom)))
        if self.graphics_mode == GM_COMPATIBLE:
            rt, lt, lb = ((x + 8 & ~15, y + 8 & ~15) for x, y in (rt, lt, lb))
        if inside_frame:
            across = inside_frame if left <= right else -inside_frame
            down = inside_frame if top <= bottom else -inside_frame
            vectors, _ = fixed_vectors(((-across, down), (across, down)), self._linear())
            (x0, y0), (x1, y1) = ([value + 1 >> 1 for value in vector] for vector in vectors)
            rt = rt[0] + x0, rt[1] + y0
            lt = lt[0] + x1, lt[1] + y1
            lb = lb[0] - x0, lb[1] - y0
        return lt, rt, (rt[0] + lb[0] - lt[0], rt[1] + lb[1] - lt[1]), lb

    def device_logical_point(self, x: int, y: int) -> tuple[int, int]:
        """GDI's device-to-logical mapping of a whole pixel; see ``fixed_logical_point``."""
        return self.fixed_logical_point(x * 16, y * 16)

    def text_end(self, point) -> tuple[int, int]:
        """The logical current position of text that ends at a 28.4 point: that of the pixel it lies in."""
        return self.device_logical_point(*(value >> 4 for value in point))

    def fixed_logical_point(self, x16: int, y16: int) -> tuple[int, int]:
        """GDI's device-to-logical mapping of a 28.4 point.

        DPtoLP, GetClipBox and GetCurrentPositionEx use it. The 28.4 value
        times the ``inverse`` is rounded half away from zero, and so is the
        inverted translation added to it. A unit scale shifts by the 28.4
        translation's whole pixels instead.
        """
        f = float32
        m11, m12, m21, m22, dx, dy = (f(value * 16) for value in self.device_world)
        x, y = x16 >> 4, y16 >> 4
        if m11 == m22 == 16 and not (m12 or m21):
            return x - (fixed(dx / 16) >> 4), y - (fixed(dy / 16) >> 4)
        inverted = inverse((m11, m12, m21, m22))
        if inverted is None:
            return 0, 0
        i11, i12, i21, i22 = inverted
        x16, y16 = f(x16), f(y16)
        if not (m12 or m21):
            tx, ty = round_half_away(-f(i11 * dx)), round_half_away(-f(i22 * dy))
            return round_half_away(f(x16 * i11)) + tx, round_half_away(f(y16 * i22)) + ty
        tx = round_half_away(-f(f(i21 * dy) + f(i11 * dx)))
        ty = round_half_away(-f(f(i22 * dy) + f(i12 * dx)))
        return (
            round_half_away(f(f(x16 * i11) + f(y16 * i21))) + tx,
            round_half_away(f(f(x16 * i12) + f(y16 * i22))) + ty,
        )

    @property
    def inverts(self) -> bool:
        """Whether GDI can invert the world-to-device matrix, as realizing a font needs unless it is the identity.

        The ``inverse`` fails where the determinant is zero, or where the
        inverted translation is too large to convert to an integer: a scale
        small enough that a translation of a few pixels is billions of
        logical units.
        """
        f = float32
        m11, m12, m21, m22, dx, dy = (f(value * 16) for value in self.device_world)
        if m11 == m22 == 16 and not (m12 or m21):
            return True
        inverted = inverse((m11, m12, m21, m22))
        if inverted is None:
            return False
        if not (dx or dy):
            return True
        i11, i12, i21, i22 = inverted
        if m12 or m21:
            translation = f(f(i21 * dy) + f(i11 * dx)), f(f(i22 * dy) + f(i12 * dx))
        else:
            translation = f(i11 * dx), f(i22 * dy)
        return all(isfinite(value) and abs(value) < CONVERSION_LIMIT for value in translation)

    def clip_displacement(self, x: int, y: int) -> tuple[int, int]:
        """OffsetClipRgn rounds transformed distances symmetrically at ties, those of a world in single precision."""
        if self.world != IDENTITY_TRANSFORM:
            m11, m12, m21, m22 = self.device_world[:4]
            x, y = float32(x), float32(y)
            across, down = (float32(float32(x * a) + float32(y * b)) for a, b in ((m11, m21), (m12, m22)))
            return round_half_away(across), round_half_away(down)
        result = []
        for value, window, viewport in zip((x, y), *self.extents, strict=True):
            numerator = value * viewport
            magnitude = (2 * abs(numerator) + abs(window)) // (2 * abs(window))
            result.append(-magnitude if numerator * window < 0 else magnitude)
        if self.rtl:
            result[0] = -result[0]
        return tuple(result)

    def set_mode(self, mode: int) -> bool:
        """SetMapMode. Returns whether it changed the mode; the one already set leaves the extents alone.

        GDI takes a layout that turns the page over off to change the mode,
        and does not put it back when there is no such mode.
        """
        if mode == self.mode:
            return False
        layout = self.layout
        if layout & LAYOUT_ORIENTATIONMASK:
            self.set_layout(0)
        if mode not in range(MM_TEXT, MM_ANISOTROPIC + 1):
            return False
        self.mode, self.metric = mode, False
        if mode == MM_TEXT:
            self.window_extent = (1, 1)
            self.viewport_extent = (1, 1)
        elif mode in UNITS_PER_INCH:
            self.window_extent, self.viewport_extent = self.device.extents(mode)
            self.unsquared = True
        self.set_layout(layout)
        return True

    def set_layout(self, layout: int) -> bool:
        """SetLayout. Returns whether it turned the page over, as a change of its three orientation bits does.

        LAYOUT_RTL mirrors the page about the surface. The other two bits,
        which GDI has no drawing for, only turn it over where it is.
        """
        turned = (self.layout ^ layout) & LAYOUT_ORIENTATIONMASK
        if turned and not turned & LAYOUT_RTL:
            self.window_extent = (-self.window_extent[0], self.window_extent[1])
            self.viewport_origin = (-self.viewport_origin[0], self.viewport_origin[1])
        self.layout = layout
        if self.rtl:
            self.mode, self.metric = MM_ANISOTROPIC, self.upward
        return bool(turned)

    def set_origin(self, *, window: bool, x: int, y: int) -> bool:
        """SetWindowOrgEx and SetViewportOrgEx. Returns whether it moved the origin."""
        moved = (x, y) != (self.window_origin if window else self.viewport_origin)
        if window:
            self.window_origin = (x, y)
        else:
            self.viewport_origin = (x, y)
        return moved

    def offset_origin(self, *, window: bool, x: int, y: int) -> bool:
        """OffsetWindowOrgEx and OffsetViewportOrgEx, whose sums wrap to 32 bits."""
        old = self.window_origin if window else self.viewport_origin
        return self.set_origin(window=window, x=int32(old[0] + x), y=int32(old[1] + y))

    def set_extent(self, *, window: bool, x: int, y: int) -> bool:
        """SetWindowExtEx and SetViewportExtEx. Returns whether it changed the extent."""
        if self.mode not in (MM_ISOTROPIC, MM_ANISOTROPIC) or not x or not y:
            return False
        if (x, y) == (self.window_extent if window else self.viewport_extent):
            return False
        if window:
            self.window_extent = (x, y)
        else:
            self.viewport_extent = (x, y)
        self.unsquared = True
        return True

    def scale_extent(self, *, window: bool, xn: int, xd: int, yn: int, yd: int) -> bool:
        """ScaleWindowExtEx and ScaleViewportExtEx, in GDI's 32-bit integers.

        Each product wraps to 32 bits and divides truncating toward zero; a
        zero divisor, a zero result or the one overflowing quotient fails.
        Returns whether it succeeded.
        """
        if self.mode not in (MM_ISOTROPIC, MM_ANISOTROPIC) or not xd or not yd:
            return False
        old = self.window_extent if window else self.viewport_extent
        x, y = int32(old[0] * xn), int32(old[1] * yn)
        if (x == -(2**31) and xd == -1) or (y == -(2**31) and yd == -1):
            return False
        x, y = trunc_div(x, xd), trunc_div(y, yd)
        if not x or not y:
            return False
        if window:
            self.window_extent = (x, y)
        else:
            self.viewport_extent = (x, y)
        self.unsquared = True
        return True

    def isotropic_viewport(self) -> tuple[int, int]:
        """The viewport extent reduced on one axis to give the window square units, in GDI's FLOAT arithmetic.

        The height follows from the width unless it is too small for that.
        The reduced axis can round to zero, and then maps everything to one place.
        """
        (wx, wy), (vx, vy) = self.window_extent, self.viewport_extent
        f, shape = float32, self.device.pixel_shape
        height = abs(round_half_away(f(f(f(f(vx) * f(wy)) / f(wx)) * shape)))
        if abs(vy) >= height:
            return vx, height if vy > 0 else -height
        width = abs(round_half_away(f(f(f(f(vy) * f(wx)) / f(wy)) / shape)))
        return width if vx > 0 else -width, vy


# The names of what a mapping works out once, and keeps until any of it changes.
DERIVED = frozenset(name for name, member in vars(Mapping).items() if isinstance(member, cached_property))
