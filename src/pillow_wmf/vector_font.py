"""Windows vector (stroke) fonts: scaling, stroke placement and simulated styles.

A vector FNT glyph is a list of strokes on the font's design grid, with y
down from the top of the cell and the baseline at the font's ascent. Strokes
are drawn as cosmetic lines in the text colour: the pen, brush and mix mode do
not apply. Simulated bold and italic leave the advances as they are.

``VectorFontFace.realize`` takes a font request to a ``VectorStrike``, which
places the glyphs of a run in one of four ways:

- upright, by ``advance`` and ``strokes``, like a raster font;
- turned with its glyphs (escapement and orientation equal), by
  ``slanted_layout``, or ``placed_layout`` for explicit advances;
- off the device axes through a transform, by the font driver's own vectors:
  the ``driver_`` methods, or again ``placed_layout``;
- along an escapement apart from the glyphs' orientation, by the ``oriented_``
  methods; ``paired_origins`` lays out paired advances the same way.

:mod:`pillow_wmf.text_placement` and :mod:`pillow_wmf.text_runs` choose among them,
:mod:`pillow_wmf.text_realization` turns the angles on a reflected page, and
:mod:`pillow_wmf.language_pack_text` places the parts of a run that Uniscribe reorders.
Byte codes and control characters are as in raster faces: see
:mod:`pillow_wmf.bitmap_font`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from math import ceil, copysign, cos, floor, hypot, radians, sin

from .binary import ResourceLimitError
from .bitmap_font import (
    DEFAULT_HEIGHT,
    BitmapFontFace,
    CodedGlyphs,
    font_break_character,
    font_characters,
    font_codepage,
    pitch_family_cost,
)
from .constants import TA_BASELINE, TA_BOTTOM, TA_CENTER, TA_RIGHT
from .font_weight import simulates_bold
from .freetype_face import UnrealizedFont
from .gdi_math import sincos_degrees
from .glyph import Glyph, GlyphCache, StrokedPath
from .mapping import rounded
from .numeric import efloat_sqrt, float32, round_away
from .stroke import cosmetic_line
from .text_encoding import BLANK_CONTROLS
from .text_math import glyph_spaces

# The underline's top, in design units below the baseline.
UNDERLINE_DEPTH = 2


def _turned(length, vector):
    """A 28.4 length along a unit vector, each axis rounded half away from zero."""
    return round_away(float32(length * vector[0])), round_away(float32(length * vector[1]))


def _layout_length(mapping, vector):
    """A logical unit's device length along a device unit vector, under a linear ``mapping``.

    The scale itself on a page that scales both axes equally; otherwise the
    inverse of the vector's logical length, through the inverse mapping in
    single precision.
    """
    m11, m12, m21, m22 = mapping
    if not m12 and not m21 and abs(m11) == abs(m22):
        return float32(abs(m11))
    determinant = m11 * m22 - m12 * m21
    x = float32(float32(float32(m22 / determinant) * vector[0]) + float32(float32(-m21 / determinant) * vector[1]))
    y = float32(float32(float32(-m12 / determinant) * vector[0]) + float32(float32(m11 / determinant) * vector[1]))
    return float32(1 / float32(efloat_sqrt(float32(float32(x * x) + float32(y * y))) * 0.0625)) / 16


class VectorFontFace(BitmapFontFace):
    """The vector fonts of one face; a ``FontCollection`` face like ``BitmapFontFace``."""

    raster, vector = False, True

    def font_for(self, pitch_and_family=0):
        """The font GDI's mapper takes: they differ to it only by pitch and family, then by module order."""
        return min(self.strikes, key=lambda font: pitch_family_cost(font, pitch_and_family))

    def realize(
        self,
        request,
        scale,
        *,
        missing_glyph="notdef",
        advanced=False,
        aspect=1,
        codepage=None,
        compatible=False,
        reflect=None,
    ):
        """Realize for a device scale; ``codepage`` decodes the font's bytes (its charset's).

        A positive height is the cell's, a negative one the cell's less its
        internal leading, and zero is 16 pixels of the latter. Unless the
        request gives an average width, the width follows from the height,
        in GM_COMPATIBLE by the resolutions the font was digitized for.

        Under GM_ADVANCED, ``advanced`` is the world-to-device linear transform
        ``(m11, m12, m21, m22)``: the strike is laid out in logical units and
        placed through it. ``compatible`` lays a GM_COMPATIBLE run out through
        a turning or shearing transform the same way, keeping the font's aspect.
        ``reflect`` holds the signs ``(x, y)`` an upright GM_COMPATIBLE run's
        font transform takes on the device, where its font scales and the
        page reflect it.
        """
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        if advanced is True:
            raise ValueError("GM_ADVANCED vector text needs its world-to-device transform")
        font = self.font_for(request.pitch_and_family)
        sx, sy = (Fraction(value) for value in scale) if not advanced else (Fraction(1), Fraction(1))
        stretch = slant = None
        if (
            not advanced
            and sx != sy
            and request.escapement % 900
            and not (request.escapement - request.orientation) % 3600
        ):
            # A slanted run is laid out at the smaller axis's scale, then
            # stretched through the page.
            least = min(sx, sy)
            slant = (sx / least, sy / least)
            sx = sy = least
        if not advanced and sx != sy and (request.escapement - request.orientation) % 3600:
            # Glyphs turned apart from the escapement are laid out at the
            # smaller axis's scale, then stretched through the page.
            least = min(sx, sy)
            stretch = (sx / least, 0, 0, sy / least)
            sx = sy = least
        character = font.pixel_height - font.internal_leading

        def height_scale(axis):
            # The requested height mapped along one device axis, at least a pixel.
            height, cell = abs(request.height), font.pixel_height if request.height > 0 else character
            if not height:
                return Fraction(DEFAULT_HEIGHT, character)
            return max(Fraction(1), height * axis) / cell

        vertical = height_scale(sy)
        if advanced:
            # Logical units, with no correction for the font's aspect.
            vertical = Fraction(
                request.height or DEFAULT_HEIGHT, font.pixel_height if request.height > 0 else character
            )
            vertical = abs(vertical)
        if request.width:
            if font.average_width <= 0:
                raise UnrealizedFont("A requested width over a vector font's zero average width")
            if request.escapement % 3600 and (request.escapement - request.orientation) % 3600 == 0:
                # A turned run keeps the requested width unrounded.
                horizontal = Fraction(abs(request.width) * sx) / font.average_width
            else:
                horizontal = Fraction(rounded(abs(request.width) * sx), font.average_width)
            advance_scale = horizontal
        elif advanced:
            horizontal = advance_scale = vertical
            if compatible:
                # GM_COMPATIBLE keeps the font's aspect through a world transform.
                horizontal = advance_scale = vertical * Fraction(font.vertical_resolution, font.horizontal_resolution)
        stroke_scale = None
        if not request.width and not advanced:
            across = height_scale(sx)
            horizontal = across * Fraction(font.vertical_resolution, font.horizontal_resolution)
            # GDI takes the height's logical scale by the page's, in single precision.
            page = float32(float(sx))
            single = float32(float32(float(across / sx)) * page)
            # For the advances, one double-precision scaling by the font's aspect.
            advance_scale = Fraction(float32(single * font.vertical_resolution / font.horizontal_resolution))
            # For the font transform's x scale, a single-precision one, which the
            # page's scale then divides out of and multiplies back into.
            stroke_scale = float32(float32(single * font.vertical_resolution) / font.horizontal_resolution)
            stroke_scale = float32(float32(stroke_scale / page) * page)
        bold = simulates_bold(self.weight, request.weight, outline=False)
        italic = bool(request.italic) and not self.italic
        decorated = bool(request.underline), bool(request.strikeout)
        escapement = request.escapement % 3600
        orientation = request.orientation % 3600
        scales = axis_scales(request, advanced) if advanced and not compatible else None
        if scales is not None:
            # Laid out in device pixels, for the transform only to turn or reflect.
            vertical, horizontal, advance_scale = (
                vertical * scales[1],
                horizontal * scales[0],
                advance_scale * scales[0],
            )
            advanced = tuple((value > 0) - (value < 0) for value in advanced)
        oriented = None
        if escapement != orientation:
            oriented = (escapement, orientation, bool(advanced))
            matrix = _orientation_matrix(orientation)
            similar = similarity(advanced) if advanced else None
            if similar is not None:
                # Under a GM_ADVANCED transform that scales equally, perhaps
                # turning too, the run is laid out at the device scale and
                # only turned by the transform.
                k, turn = similar
                vertical, horizontal, advance_scale = vertical * k, horizontal * k, advance_scale * k
                advanced = turn
            if stretch is not None:
                advanced = stretch
            if advanced and tuple(advanced) != (1, 0, 0, 1):
                # Laid out in logical units, then mapped to the device.
                m11, m12, m21, m22 = (float(value) for value in advanced)
                c11, c12, c21, c22 = matrix
                matrix = (
                    c11 * m11 + c12 * m21,
                    c11 * m12 + c12 * m22,
                    c21 * m11 + c22 * m21,
                    c21 * m12 + c22 * m22,
                )
                oriented = (*oriented, tuple(advanced))
            advanced = None
        elif escapement % 900 and not advanced:
            # A run turned off the axes draws its strokes through GDI's table
            # sine and cosine, as glyphs turned apart from it do.
            matrix = _orientation_matrix(escapement)
            if slant is not None:
                c11, c12, c21, c22 = matrix
                matrix = (c11 * float(slant[0]), c12 * float(slant[1]), c21 * float(slant[0]), c22 * float(slant[1]))
        else:
            matrix = _placement(escapement, advanced)
            if escapement % 900 and advanced and _isotropic(advanced):
                # Under a transform that only scales, strokes turn through the
                # table sine and cosine as under GM_COMPATIBLE.
                matrix = tuple(value * float(advanced[0]) for value in _orientation_matrix(escapement))
            elif escapement % 900 and advanced:
                # Otherwise the table turn composes with the transform in
                # single precision.
                c11, c12, c21, c22 = _orientation_matrix(escapement)
                m11, m12, m21, m22 = (float32(value) for value in advanced)
                matrix = (
                    float32(c11 * m11 + c12 * m21),
                    float32(c11 * m12 + c12 * m22),
                    float32(c21 * m11 + c22 * m21),
                    float32(c21 * m12 + c22 * m22),
                )
        if codepage is None:
            codepage = font_codepage(self.charset)
        metrics = None
        # Glyphs advance by whole pixels where the baseline is level on the device.
        fractional = bool(advanced) or bool(escapement % 1800) or oriented is not None
        if scales is not None:
            fractional = bool(matrix[1])
        elif advanced and oriented is None and not _isotropic(advanced):
            metrics = _transformed_metrics(font, vertical, escapement, advanced)
        key = (
            id(font),
            vertical,
            horizontal,
            advance_scale,
            bold,
            italic,
            decorated,
            matrix,
            oriented,
            slant,
            codepage,
            missing_glyph,
            reflect,
            stroke_scale,
            advanced and tuple(advanced),
            scales is not None,
        )
        realized = self._sizes.get(key)
        if realized is None:
            if len(self._sizes) >= 32:
                self._sizes.pop(next(iter(self._sizes)))
            realized = self._sizes[key] = VectorStrike.build(
                font,
                vertical,
                horizontal,
                advance_scale,
                bold=bold,
                italic=italic,
                underline=decorated[0],
                strikeout=decorated[1],
                codepage=codepage,
                symbol=self.symbol,
                missing_glyph=missing_glyph,
                matrix=matrix,
                stroke_scale=stroke_scale,
                device_layout=scales is not None,
                fractional=fractional,
                transform=advanced or None,
                oriented=oriented,
                slant=slant,
                metrics=metrics,
                scripted=self.scripted,
                reflection=reflect,
            )
        return realized


@dataclass(frozen=True)
class _DriverFrame:
    """The glyphs' own baseline and vertical on the device, and how a run's escapement lies to them."""

    # Unit vectors along the glyph baseline, up the glyphs and along the escapement.
    base: tuple[float, float]
    side: tuple[float, float]
    escape: tuple[float, float]
    # The escapement's split between the first two.
    along: float
    across: float
    # The cell's reach along ``side``, in 28.4.
    ascent: int
    descent: int
    # A logical unit's device length along the escapement and along ``side``.
    unit: float
    rise_unit: float


@dataclass
class VectorStrike(CodedGlyphs):
    """A realized vector font, placed like ``BitmapRaster``.

    Glyph masks are its strokes rasterized relative to the cell origin on
    the baseline: cosmetic lines are unchanged by whole-pixel translation.
    """

    font: object
    vertical: Fraction
    horizontal: Fraction
    advance_scale: Fraction
    ascent: int
    descent: int
    opaque_cell: tuple[int, int] = field()  # Required, whatever the base class has.
    cmap: dict[int, int]
    break_character: int
    symbol: bool = False
    missing_glyph: str = "notdef"
    decorations: tuple[tuple[int, int], ...] = ()
    bold: bool = False
    italic: bool = False
    matrix: tuple | None = None
    fractional: bool = False
    transform: tuple | None = None
    # (escapement, orientation, GM_ADVANCED) of a run whose glyphs turn
    # apart from the direction it advances in, then the transform or page
    # stretch its layout maps through, if any.
    oriented: tuple | None = None
    # Each rule's height above the baseline in pixels, underline first.
    rules: tuple = ()
    # The page stretch ``(x, y)`` a slanted run laid out at the smaller
    # axis's scale maps through, if any.
    slant: tuple | None = None
    # Each rule's position above the baseline in design units, as the font
    # driver reports it, underline first.
    rule_positions: tuple = ()
    # The font transform's single-precision x scale, where it differs from
    # the horizontal scale's.
    stroke_scale: float | None = None
    # Whether a run through a transform is laid out in device pixels (``axis_scales``).
    device_layout: bool = False
    codepage: int = 1252
    scripted: bool = False
    # The signs (x, y) of the font transform of an upright run its font
    # scales and the page reflect, if any.
    reflection: tuple | None = None
    _glyphs: GlyphCache = field(default_factory=GlyphCache, repr=False)
    _language_pack_codes: dict[str, int] | None = field(default=None, repr=False)

    @classmethod
    def build(
        cls,
        font,
        vertical,
        horizontal,
        advance_scale,
        *,
        bold,
        italic,
        underline,
        strikeout,
        codepage,
        symbol,
        missing_glyph,
        matrix=None,
        fractional=False,
        transform=None,
        oriented=None,
        slant=None,
        metrics=None,
        stroke_scale=None,
        device_layout=False,
        scripted=False,
        reflection=None,
    ):
        cmap = font_characters(font, codepage, symbol)
        break_character = font_break_character(font, codepage, symbol)
        thickness = 1 + int(bold)
        decorations, rules = [], []
        if underline:
            rules.append(-UNDERLINE_DEPTH * vertical)
            decorations.append((-floor(UNDERLINE_DEPTH * vertical + Fraction(1, 2)), thickness))
        if strikeout:
            above = Fraction(font.ascent - font.internal_leading, 3) * vertical
            rules.append(above)
            decorations.append((floor(above + Fraction(1, 2)), thickness))
        height = rounded(font.pixel_height * vertical)
        ascent = floor(font.ascent * vertical + Fraction(1, 2))
        if metrics is not None:
            ascent, descent = metrics
            height = ascent + descent
        above = font.ascent * vertical
        below = (font.pixel_height - font.ascent) * vertical
        return cls(
            font,
            vertical,
            horizontal,
            advance_scale,
            ascent,
            height - ascent,
            (ceil(above), ceil(below)) if metrics is None else metrics,
            cmap,
            break_character,
            symbol,
            missing_glyph,
            tuple(decorations),
            bold,
            italic,
            matrix,
            fractional,
            transform,
            oriented,
            tuple(rules),
            slant,
            _rule_positions(font, underline, strikeout),
            stroke_scale,
            device_layout,
            codepage=codepage,
            scripted=scripted,
            reflection=reflection,
        )

    @property
    def background_cell(self):
        return self.opaque_cell

    @property
    def alignment_cell(self):
        """The ascent and descent that place the baseline, if to a sixteenth of a pixel: those of a GM_ADVANCED run
        laid out in device pixels."""
        if not self.device_layout:
            return None
        lengths = self.font.ascent, self.font.pixel_height - self.font.ascent
        return tuple(Fraction(int(length * self.vertical * 16), 16) for length in lengths)

    @property
    def italic_overhang(self):
        """TEXTMETRIC's italic overhang: half the cell height less one."""
        return (self.ascent + self.descent - 1) // 2 if self.italic else 0

    @property
    def bold_shift(self):
        """How far right simulated bold draws its second strike, in 28.4.

        One design unit, scaled and truncated; a whole pixel where that rounds
        to one pixel. Under a GM_ADVANCED transform the unit is measured on
        the device, along its x axis.
        """
        if not self.bold:
            return 0
        unit = int(self.horizontal * self._device_x() * 16)
        return 16 if (unit + 8) >> 4 <= 1 else unit

    @property
    def bold_step(self):
        """The second strike's device offset in 28.4.

        The font transform maps a design unit along x to the device in
        single precision. Where its length rounds to a pixel or less, the
        strike lies a whole pixel along that vector's direction, each axis
        of the unit vector floored to 28.4 and rounded half up, and a
        diagonal step keeps only its x. Otherwise the strike is the mapped
        unit, each axis truncated toward zero.
        """
        if self.matrix is None:
            m11, m12 = float(self._device_x()) * (self.reflection or (1, 1))[0], 0.0
        else:
            m11, m12 = float(self.matrix[0]), float(self.matrix[1])
        unit = float(self.horizontal * 16)
        vx, vy = float32(unit * m11), float32(unit * m12)
        norm = efloat_sqrt(float32(float32(vx * vx) + float32(vy * vy)))
        if (int(norm) + 8) & ~15 >= 24:
            return int(vx), int(vy)
        x = (floor(float32(float32(vx / norm) * 16)) + 8) >> 4
        y = (floor(float32(float32(vy / norm) * 16)) + 8) >> 4
        return 16 * x, 16 * y * (abs(x) != abs(y))

    def driver_advance(self, width):
        """A glyph's advance vector as the font driver reports it, in 28.4.

        The design width times the transform's image of a design unit along
        x, in single precision: whole pixels where the glyphs lie level.
        """
        (bx, by), (sx, _), _ = self._driver_units()
        if not by and not sx:
            return copysign(self._driver_advance(width), bx), 0.0
        return float32(width * bx), float32(width * by)

    def driver_rules(self):
        """Each rule's offset from the baseline and thickness as whole-pixel 28.4 vectors.

        The driver maps the rule's position, and its thickness of one design
        unit (two for bold), through the image of a design unit down, each
        axis truncated to 28.4 and rounded half up to a pixel.
        """
        unit = float(self.vertical * 16)
        down = float32(unit * float(self.matrix[2])), float32(unit * float(self.matrix[3]))

        def pixels(length):
            return tuple(16 * (((int(float32(length * axis)) >> 3) + 1) >> 1) for axis in down)

        thickness = _visible(pixels(1 + int(self.bold)), down)
        return tuple((pixels(-position), thickness) for position in self.rule_positions)

    def _driver_overhang(self):
        """The driver's 28.4 bold and italic overhang past a glyph's advance (GLYPHDATA's fxAB less fxD)."""
        _, _, (base_norm, _) = self._driver_units()
        bold = 0
        if self.bold:
            bold = (int(base_norm) + 8) & ~15
            bold = 16 if bold < 24 else bold
        if not self.italic:
            return bold, 0
        return bold, (8 - int(float32(float32((self.font.pixel_height + 1) * base_norm) * -0.5))) & ~15

    def _driver_units(self):
        """The images of a design unit along x and up, with their single-precision lengths."""
        across, up = float(self.horizontal * 16), float(self.vertical * 16)
        base = float32(across * float(self.matrix[0])), float32(across * float(self.matrix[1]))
        side = float32(-up * float(self.matrix[2])), float32(-up * float(self.matrix[3]))
        lengths = tuple(efloat_sqrt(float32(float32(x * x) + float32(y * y))) for x, y in (base, side))
        return base, side, lengths

    def driver_spacing(self, widths, breaks, extra, justification, transform):
        """Each glyph's character and break extra after it: a 28.4 length and its 32.32 vector.

        GDI measures a logical unit along the baseline in 28.4 through the
        inverse transform in single precision, rounds the character extra
        half away from zero, and so the break extra; see ``glyph_spaces``.
        Each lies along the baseline's unit vector.
        """
        break_count, break_extra = justification
        if not extra and not (break_extra and break_count):
            return [(0, (0.0, 0.0))] * len(widths)
        (bx, by), _, (base_norm, _) = self._driver_units()
        unit = float32(bx / base_norm), float32(by / base_norm)
        m11, m12, m21, m22 = (float(value) for value in transform)
        determinant = m11 * m22 - m12 * m21
        lx = float32(float32(m22 / determinant) * unit[0] + float32(-m21 / determinant) * unit[1])
        ly = float32(float32(-m12 / determinant) * unit[0] + float32(m11 / determinant) * unit[1])
        length = float32(efloat_sqrt(float32(float32(lx * lx) + float32(ly * ly))) * 0.0625)
        scale = float32(1 / length)
        quad = tuple(int(axis * 2**32) / 2**32 for axis in unit)
        advances = [int(float32(width * base_norm)) for width in widths]
        each, shared = (round_away(float32(value * scale)) for value in (extra, break_extra))
        steps = glyph_spaces(advances, breaks, each, break_count, shared)
        return [(step, (quad[0] * step, quad[1] * step)) for step in steps]

    def driver_box(self, widths, total, spacing=None):
        """The opaque box's corners as 28.4 offsets from the run's start.

        Along the unit baseline from zero to the run's rounded length plus
        the bold and italic overhang past its last advance; across the unit
        vertical from the driver's 28.4 ascent to its descent. Each term
        rounds half away from zero.
        """
        (bx, by), (sx, sy), (base_norm, side_norm) = self._driver_units()
        base_unit = float32(bx / base_norm), float32(by / base_norm)
        side_unit = float32(sx / side_norm), float32(sy / side_norm)
        font = self.font
        bold, italic = self._driver_overhang()
        spacing = spacing or [0] * len(widths)
        steps = [int(float32(width * base_norm)) + space for width, space in zip(widths, spacing, strict=True)]
        pen, low, high = 0, 0, 0
        for step, space in zip(steps, spacing, strict=True):
            low, high = min(low, pen), max(high, pen + step - space + bold + italic)
            pen += step
        low = min(low, pen)
        length = efloat_sqrt(
            float32(float32(float32(total[1] * 0.0625) ** 2) + float32(float32(total[0] * 0.0625) ** 2))
        )
        right = round_away(float32(length * 16)) + max(high - pen, 0)
        ascent = int(float32(font.ascent * side_norm))
        descent = -int(float32((font.pixel_height - font.ascent) * side_norm))

        corners = []
        for height, along in ((ascent, low), (ascent, right), (descent, right), (descent, low)):
            (hx, hy), (ax, ay) = _turned(height, side_unit), _turned(along, base_unit)
            corners.append((hx + ax, hy + ay))
        return tuple(corners)

    def driver_drop(self, vertical):
        """The 28.4 vector GDI subtracts from the reference point for TA_TOP (0) or TA_BOTTOM (8).

        The driver measures the ascent or descent along the transform's
        image of a design unit up, in single precision, truncated to 28.4;
        GDI turns it by that image's unit vector, rounding half away from
        zero.
        """
        if vertical == TA_BASELINE:
            return 0, 0
        unit = float(self.vertical * 16)
        sx, sy = float32(-unit * float(self.matrix[2])), float32(-unit * float(self.matrix[3]))
        norm = efloat_sqrt(float32(float32(sx * sx) + float32(sy * sy)))
        font = self.font
        length = (
            int(float32(font.ascent * norm))
            if vertical == 0
            else -int(float32((font.pixel_height - font.ascent) * norm))
        )
        return tuple(round_away(float32(length * float32(axis / norm))) for axis in (sx, sy))

    @property
    def bold_offset(self):
        """The second strike's offset in whole pixels, rounded."""
        return (self.bold_shift + 8) >> 4

    @property
    def overhang(self):
        """TEXTMETRIC's overhang: the italic overhang, plus the bold offset."""
        return self.italic_overhang + self.bold_offset

    @property
    def background_overhang(self):
        """How far an opaque run reaches past its advance cells, and past its end.

        Italic adds half the cell height in design units, scaled and
        truncated, and a pixel; bold adds its offset and a pixel to that,
        but upright only the pixel.
        """
        if not self.italic:
            return 0, int(self.bold)
        return 0, int(self.font.pixel_height // 2 * self.advance_scale) + 1 + (self.bold_offset + 1) * int(self.bold)

    @property
    def fractional_advances(self):
        """Whether glyphs advance by their 28.4 widths: a run off the horizontal axis, or laid out in logical units."""
        return self.fractional

    @property
    def placement(self):
        """GM_ADVANCED's ``(m11, m12, m21, m22)`` from logical layout offsets to device offsets, else None."""
        return self.matrix if self.transform is not None else None

    @property
    def bold_overflow(self):
        """Whether an opaque run reaches past its end by its glyphs' overflow.

        Upright bold, and bold under a GM_ADVANCED transform, whose run
        reaches past its end by the bold offset in device pixels.
        """
        return self.bold and (self.matrix is None or self._device_x() != 1)

    def design_widths(self, characters=None, indices=None, *, raw=False):
        """The design widths of a run's glyphs, given by characters or glyph indices."""
        if indices is not None:
            return tuple(self.font.glyph(self.index_code(index)).width for index in indices)
        widths = []
        for character in characters:
            code = self.character_code(character)
            blank = (
                self.scripted
                and not raw
                and (
                    "\x80" <= character <= "\x9f"
                    or character in BLANK_CONTROLS
                    and self.language_pack_code(character) is None
                )
            )
            widths.append(0 if blank else self.font.glyph(self.default_code if code is None else code).width)
        return tuple(widths)

    def slanted_metrics(self, escapement, device=1):
        """The ascent and descent of a run turned with its glyphs off the axes, in 28.4.

        Each is the design length times the single-precision length of the
        vertical scale vector through GDI's table sine and cosine, truncated:
        what TEXTMETRIC reports in logical units on a 1/16 pixel page. On an
        anisotropic page the vector is first stretched by the page, so the
        lengths lie along the turned vertical in device space. Under
        GM_ADVANCED the strike's logical scale first scales by ``device``,
        the pixels per logical unit.
        """
        font = self.font
        norm = _scale_norm(float(self.vertical * device), escapement, self._stretch())
        return tuple(int(float32(design * norm) * 16) for design in (font.ascent, font.pixel_height - font.ascent))

    def _device_x(self):
        """Device pixels per logical unit along the logical x axis: 1 without a transform."""
        if self.transform is None or self.oriented is not None:
            return 1
        return Fraction(hypot(float(self.transform[0]), float(self.transform[1])))

    def _stretch(self):
        return tuple(float(value) for value in self.slant) if self.slant is not None else (1.0, 1.0)

    def baseline_stretch(self, escapement):
        """How far the page stretches a length along a slanted run's baseline."""
        sine, cosine = _single_sincos(escapement)
        kx, ky = self._stretch()
        return hypot(cosine * kx, sine * ky)

    def slanted_layout(self, widths, escapement, alignment, device=1, *, spacing=None, steps=None, placed=None):
        """Glyph origins, the box and the end of a GM_COMPATIBLE run turned off the axes.

        Returns each glyph's cell origin and the box's four corners, as 28.4
        offsets from the reference point under the SetTextAlign ``alignment``,
        and the run's advance vector.
        The baseline lies the turned ascent below the reference point for
        TA_TOP (the turned descent above it for TA_BOTTOM), through the
        escapement's single sine and cosine, each axis rounded half away from
        zero. On an anisotropic page the run is laid out at the smaller scale,
        the pen stretched by the page before rounding, and the extent, ascent
        and descent measured in device space; each splits onto the axes
        through the unit vector of the page-stretched baseline (single sine
        and cosine) or vertical (table sine and cosine), rounded half away
        from zero. Each origin adds the pen, the exact sum of the preceding scaled
        widths, through the table sine and cosine, rounded the same way. The
        run's extent is the length of the pen's end vector, or of the
        furthest glyph cell's end if further, rounded to a whole 28.4 unit;
        TA_RIGHT moves everything back along the escapement by it, and
        TA_CENTER by half of it, through the single sine and cosine, each
        axis rounded half away from zero. The box runs the extent, plus the
        font driver's 28.4 bold and italic overhang, along the escapement,
        and across it the turned ascent and descent, each rounded on its own.

        ``placed`` instead gives explicit advances as ``(advances, unit)``:
        see ``placed_layout``.
        """
        ascent, descent = self.slanted_metrics(escapement, device)
        sine, cosine = _single_sincos(escapement)
        table_sine, table_cosine = _table_sincos(escapement)
        kx, ky = self._stretch()
        if self.slant is None:
            across_unit, along_unit = (sine, cosine), (cosine, -sine)
        else:
            # Lengths split onto the axes through the unit vectors of the
            # page-stretched vertical and baseline.
            norm = hypot(table_sine * kx, table_cosine * ky)
            across_unit = table_sine * kx / norm, table_cosine * ky / norm
            norm = hypot(cosine * kx, sine * ky)
            along_unit = cosine * kx / norm, -sine * ky / norm

        def across(length):
            return round_away(length * across_unit[0]), round_away(length * across_unit[1])

        def along(length):
            return round_away(length * along_unit[0]), round_away(length * along_unit[1])

        def turn(pen):
            return round_away(pen * table_cosine * kx), round_away(-pen * table_sine * ky)

        up, down = across(ascent), across(descent)
        vertical = alignment.vertical
        lift = {0: up, TA_BOTTOM: (-down[0], -down[1]), TA_BASELINE: (0, 0)}[vertical]
        if placed is not None:
            return self.placed_layout(widths, placed, alignment, escapement, lift)
        scale = float(self.horizontal * device) * 16
        pens, pen, reach = [], 0.0, 0.0
        for index, width in enumerate(widths):
            pens.append(turn(pen))
            # The box reaches the end of each glyph's own cell.
            reach = max(reach, pen + width * scale)
            pen += steps[index] if steps is not None else width * scale
            if spacing is not None:
                pen += spacing[index]
        # A spaced run moves back by the sum of its steps, others by their length along the baseline.
        end = turn(pen) if spacing is not None else along(round_away(hypot(*turn(pen))))
        back = {0: (0, 0), TA_RIGHT: end, TA_CENTER: (int(end[0] / 2), int(end[1] / 2))}[alignment.horizontal]
        extent = round_away(hypot(*turn(max(pen, reach))))
        origins = tuple((lift[0] - back[0] + dx, lift[1] - back[1] + dy) for dx, dy in pens)
        run = along(extent + sum(self._driver_overhang()))
        top = {0: (0, 0), TA_BOTTOM: (-up[0] - down[0], -up[1] - down[1]), TA_BASELINE: (-up[0], -up[1])}[vertical]
        top = top[0] - back[0], top[1] - back[1]
        height = up[0] + down[0], up[1] + down[1]
        box = (
            top,
            (top[0] + run[0], top[1] + run[1]),
            (top[0] + run[0] + height[0], top[1] + run[1] + height[1]),
            (top[0] + height[0], top[1] + height[1]),
        )
        return origins, box, turn(pen)

    def baseline_unit(self, transform):
        """The 28.4 device length of a logical unit along the glyph baseline, under a linear ``transform``."""
        (bx, by), _, (base_norm, _) = self._driver_units()
        base = float32(bx / base_norm), float32(by / base_norm)
        return float32(_layout_length(tuple(float(value) for value in transform), base) * 16)

    def placed_layout(self, widths, placed, alignment, escapement, lift):
        """GDI's layout of a run placed by explicit advances: 28.4 origins and box corners from the reference point,
        and the run's end vector.

        ``placed`` holds the logical advances and ``unit``, the 28.4 device
        length of a logical unit along the glyph baseline; ``lift`` is the
        28.4 offset from the reference point to the run's start before
        alignment. Each glyph's pen
        is the logical sum of the advances before it times ``unit`` in single
        precision, rounded half away from zero, and the glyph lies that far
        along the baseline's unit vector, each axis rounded the same way.
        The run's end vector moves the run back by itself for TA_RIGHT, or
        by its half, each axis truncated, for TA_CENTER. Along the baseline
        the box spans the glyphs' cells, each its advance plus the bold and
        italic overhang from its pen, and the run's end; across it, the
        ascent to the descent. Each corner sums its two terms along the
        unit vectors, each rounded half away from zero.
        """
        advances, unit = placed
        frame = self.driver_frame(escapement)
        base, side, ascent, descent = frame.base, frame.side, frame.ascent, frame.descent
        bold, italic = self._driver_overhang()
        unit = float32(unit)

        pens, total = [], 0
        for advance in [0, *advances]:
            total += advance
            pens.append(round_away(float32(float32(total) * unit)))
        end = _turned(pens[-1], base)
        shift = {0: (0, 0), TA_RIGHT: end, TA_CENTER: (int(end[0] / 2), int(end[1] / 2))}[alignment.horizontal]
        start = lift[0] - shift[0], lift[1] - shift[1]
        origins = []
        for pen in pens[:-1]:
            x, y = _turned(pen, base)
            origins.append((start[0] + x, start[1] + y))
        low = min(pens[:-1])
        high = max(
            pens[-1], *(pen + self._driver_advance(w) + bold + italic for pen, w in zip(pens, widths, strict=False))
        )
        corners = []
        for height, distance in ((ascent, low), (ascent, high), (descent, high), (descent, low)):
            (hx, hy), (ax, ay) = _turned(height, side), _turned(distance, base)
            corners.append((start[0] + hx + ax, start[1] + hy + ay))
        return tuple(origins), tuple(corners), end

    def driver_extents(self, widths, escapement, least=1, spacing=None, unit=None):
        """The logical extent of each prefix of a run turned with its glyphs, as GetTextExtentExPoint reports it.

        GDI sums the font driver's 28.4 advances and any spacing, and
        converts each sum to logical units by a logical unit's device length
        along the glyph baseline (see ``driver_frame``), in single
        precision, rounded half away from zero. ``least`` is the layout's
        device pixels per logical unit; under a world transform ``unit`` is
        instead that 28.4 length (see ``baseline_unit``).
        """
        if unit is None:
            unit = float32(float32(self.driver_frame(escapement).unit * 16) * float(least))
        inverse = float32(1 / unit)
        pen, extents = 0, []
        for index, width in enumerate(widths):
            pen += self._driver_advance(width) + (round_away(spacing[index]) if spacing is not None else 0)
            extents.append(round_away(float32(pen * inverse)))
        return tuple(extents)

    def paired_origins(self, widths, escapement, alignment, *, steps, rises, frame=None):
        """Glyph origins of a run turned with its glyphs, placed by paired advances, and its advance.

        GDI lays the run out as it lays out glyphs turned apart from it
        (see ``oriented_origins``), with the escapement along the glyph
        baseline's own unit vector; on an anisotropic page both lengths map
        through the page stretch. Origins and advance are 28.4 offsets from
        the reference point; ``frame`` receives what ``oriented_box`` needs.
        """
        return self._driver_oriented(widths, alignment, None, steps, rises, frame, escapement)

    def slanted_rules(self, widths, escapement, device=1, matrix=None, *, spacing=None, steps=None):
        """Underline and strikeout of a run whose baseline is slanted on the device.

        One 28.4 parallelogram per rule as ``(start, along, across)``, its
        start from the first glyph's pixel origin on the baseline: the rule's
        height above the baseline turned through GDI's table sine and cosine
        and rounded half up to whole pixels, as is its thickness (the
        vertical scale, twice it for bold). The rule runs the design widths'
        sum scaled by the scale vector's single-precision length through the
        table sine and cosine, then turned through the single-precision sine
        and cosine, each axis rounded half up to 28.4. Under GM_ADVANCED the
        strike's logical lengths first scale by ``device``, the pixels per
        logical unit, so the rule is built in device pixels as under
        GM_COMPATIBLE. ``matrix`` maps the turned logical offsets to device
        pixels: by default the page's stretch on an anisotropic GM_COMPATIBLE
        page, and under GM_ADVANCED the world-to-device transform.
        """
        sine, cosine = _table_sincos(escapement)
        run_sine, run_cosine = _single_sincos(escapement)
        if matrix is None:
            kx, ky = self._stretch()
            matrix = (kx, 0.0, 0.0, ky)
        m11, m12, m21, m22 = (float(value) for value in matrix)

        def whole(value):
            return floor(value + 0.5) * 16

        def down(length):
            # A length along the baseline's downward normal, in whole device pixels.
            return whole(length * (sine * m11 + cosine * m21)), whole(length * (sine * m12 + cosine * m22))

        thickness = float(self.vertical * device * (1 + int(self.bold)))
        if steps is not None:
            length = sum(steps)
        else:
            length = float(float32(sum(widths) * _scale_norm(float(self.horizontal * device), escapement))) * 16
        if spacing is not None:
            length += sum(spacing)
        along = (
            floor(length * (run_cosine * m11 - run_sine * m21) + 0.5),
            -floor(length * (run_sine * m22 - run_cosine * m12) + 0.5),
        )
        across = _visible(down(thickness), (sine * m11 + cosine * m21, sine * m12 + cosine * m22))
        return tuple((down(-float(height * device)), along, across) for height in self.rules)

    def oriented_rules(self, widths):
        """Underline and strikeout of a run turned apart from its escapement.

        For each glyph, a 28.4 parallelogram per rule as ``(start, along,
        across)`` from the glyph's pixel origin: the driver's whole-pixel
        rule offset and thickness (see ``driver_rules``), and along the
        glyph baseline's unit vector its advance plus the bold and italic
        overhang, each axis rounded half away from zero.
        """
        (bx, by), _, (base_norm, _) = self._driver_units()
        base = float32(bx / base_norm), float32(by / base_norm)
        bold, italic = self._driver_overhang()
        rules = self.driver_rules()
        placed = []
        for width in widths:
            reach = self._driver_advance(width) + bold + italic
            along = round_away(float32(reach * base[0])), round_away(float32(reach * base[1]))
            placed.append(tuple((offset, along, thickness) for offset, thickness in rules))
        return placed

    def oriented_origins(self, widths, alignment, *, spacing=None, steps=None, rises=None, frame=None):
        """Lay out a run whose glyphs turn apart from the direction it advances in.

        ``spacing`` adds logical 28.4 lengths along the escapement after each
        glyph; ``steps`` (explicit advances) and ``rises`` (paired y advances)
        are logical 28.4 lengths too. Returns each glyph's cell origin on its
        baseline, in 28.4 device units from the reference point under the
        SetTextAlign ``alignment``, and the run's advance: its end vector;
        under TA_RIGHT, the move back to the run's start, and under
        TA_CENTER none. A ``frame`` list receives the run's 28.4 start from
        the reference point and each glyph's centre (its 28.4 distance along
        the escapement) and lift, for ``oriented_box``.
        """
        return self._driver_oriented(widths, alignment, spacing, steps, rises, frame)

    def _turns(self, escapement=None):
        """The escapement and orientation a run is laid out along, and the transform or stretch that maps them.

        A run turned with its glyphs gives its ``escapement``; its layout
        maps through the page stretch.
        """
        if escapement is None:
            escapement, orientation = self.oriented[:2]
            mapping = self.oriented[3] if len(self.oriented) > 3 else (1, 0, 0, 1)
        else:
            orientation = escapement
            kx, ky = self._stretch()
            mapping = (kx, 0, 0, ky)
        return escapement, orientation, tuple(float(value) for value in mapping)

    def driver_frame(self, escapement=None) -> _DriverFrame:
        """The frame that the font driver places a run along an escapement in."""
        font = self.font
        _, _, (base_norm, side_norm) = self._driver_units()
        (bx, by), (sx, sy), _ = self._driver_units()
        base = float32(bx / base_norm), float32(by / base_norm)
        side = float32(sx / side_norm), float32(sy / side_norm)
        # The escapement's table sine and cosine, mapped and normalized;
        # its length measures a logical unit along it.
        escapement, orientation, mapping = self._turns(escapement)
        m11, m12, m21, m22 = mapping

        def layout_length(vector):
            return _layout_length(mapping, vector)

        rise_length = layout_length(side)
        if (escapement - orientation) % 1800 == 0:
            # Along the glyph baseline, or against it: GDI takes the
            # baseline's own unit vector and length.
            sign = 1 if escapement == orientation else -1
            escape, self_length = (sign * base[0], sign * base[1]), layout_length(base)
            ascent = int(float32(font.ascent * side_norm))
            descent = -int(float32((font.pixel_height - font.ascent) * side_norm))
            return _DriverFrame(base, side, escape, float32(sign), 0.0, ascent, descent, self_length, rise_length)
        x, y = _escapement_direction(escapement)
        x, y = float32(x * m11 + y * m21), float32(x * m12 + y * m22)
        self_length = efloat_sqrt(float32(float32(x * x) + float32(y * y)))
        escape = float32(x / self_length), float32(y / self_length)

        def cross(u, v):
            return float32(float32(u[0] * v[1]) - float32(u[1] * v[0]))

        determinant = cross(side, base)
        along = float32(cross(side, escape) / determinant)
        across = float32(cross(escape, base) / determinant)
        ascent = int(float32(font.ascent * side_norm))
        descent = -int(float32((font.pixel_height - font.ascent) * side_norm))
        return _DriverFrame(base, side, escape, along, across, ascent, descent, self_length, rise_length)

    def _driver_advance(self, width):
        """A design width's 28.4 advance along the glyph baseline: whole pixels along the x axis."""
        (_, by), (sx, _), (base_norm, _) = self._driver_units()
        advance = int(float32(width * base_norm))
        return (advance + 8) & ~15 if not by and not sx else advance

    def _driver_oriented(self, widths, alignment, spacing, steps, rises, frame, escapement=None):
        """GDI's layout of a run turned apart from its glyphs: see ``oriented_origins``.

        Each glyph's cell spans its advance along its own baseline, and its
        ascent and descent, each padded by a sixteenth of the ascent, across
        it. Along the escapement the glyph reaches out to the ellipse
        inscribed in that cell, behind and ahead of its centre: each radius
        in single precision, rounded half away from zero to 28.4. The pen
        moves by both radii and any spacing; the glyph's cell origin lies
        half its advance vector, truncated, behind its centre. Paired
        advances lift each glyph by the summed rise along its own vertical,
        rounded to 28.4, each axis of that lift rounded half away from zero.
        """
        (bx, by), _, (base_norm, _) = self._driver_units()
        driver = self.driver_frame(escapement)
        base, side, escape, along, across = driver.base, driver.side, driver.escape, driver.along, driver.across
        ascent, descent = driver.ascent, driver.descent
        unit, rise_unit = float32(driver.unit * 16), float32(driver.rise_unit * 16)

        def logical(length, scale):
            # A 28.4 logical length along the escapement or vertical, in device 28.4.
            return round_away(float32(float32(length / 16) * scale))

        axis = not by and not base[1] and not side[0]
        pad = int(ascent / 16)

        def radius(half, height):
            if not along:
                return abs(height)
            term = float32(float32(along / half) ** 2)
            norm = efloat_sqrt(float32(float32(float32(across / height) ** 2) + term))
            return round_away(float32(1 / norm))

        def extent(width):
            # The 28.4 advance, its vector, and the radii behind and ahead.
            advance = self._driver_advance(width)
            if axis:
                vector = (-advance if base[0] < 0 else advance), 0
            else:
                vector = floor(float32(width * bx)), floor(float32(width * by))
            if not advance:
                return vector, 0, 0
            if not across:
                return vector, advance // 2, advance - advance // 2
            low, high = min(descent, 0), max(ascent, 0)
            if across < 0:
                low, high = -high, -low
            high = high + pad or 1
            low = low - pad or -1
            half = float32(advance * 0.5)
            return vector, radius(half, low), radius(half, high)

        def project(length):
            return round_away(float32(length * escape[0])), round_away(float32(length * escape[1]))

        vertical = alignment.vertical
        start = (0, 0)
        if vertical != TA_BASELINE:
            drop = ascent if vertical == 0 else descent
            start = -round_away(float32(drop * side[0])), -round_away(float32(drop * side[1]))

        def lifted(rise):
            return round_away(float32(rise * side[0])), round_away(float32(rise * side[1]))

        pen, total, rise, risen, origins, centres, pens = 0, 0, 0, 0, [], [], []
        for index, width in enumerate(widths):
            (vx, vy), behind, ahead = extent(width)
            pen += behind
            centres.append((pen, rise))
            (px, py), (lx, ly) = project(pen), lifted(rise)
            origins.append((start[0] + px + lx - int(vx / 2), start[1] + py + ly - int(vy / 2)))
            if steps is not None:
                total += steps[index]
                pen = logical(total, unit)
            else:
                pen += ahead + (logical(spacing[index], unit) if spacing is not None else 0)
            if rises is not None:
                risen += rises[index]
                rise = logical(risen, rise_unit)
            pens.append(pen)
        end = project(pen)
        end = end[0] + lifted(rise)[0], end[1] + lifted(rise)[1]
        advance = end
        horizontal = alignment.horizontal
        if horizontal:
            back = end if horizontal == TA_RIGHT else (int(end[0] / 2), int(end[1] / 2))
            origins = [(x - back[0], y - back[1]) for x, y in origins]
            start = start[0] - back[0], start[1] - back[1]
            advance = (-back[0], -back[1]) if horizontal == TA_RIGHT else (0, 0)
        if frame is not None:
            frame.extend((start, tuple(centres), tuple(pens), unit))
        return tuple(origins), advance

    def oriented_cells(self, widths, centres, escapement=None, *, bold=True):
        """Bound the cells of a run turned apart from its glyphs, in its glyphs' 28.4 frame.

        Returns the least and greatest reach along the glyph baseline and
        the greatest and least height across it. The opaque box spans
        them; GetTextExtentExPoint reports their spans, without the bold
        overhang, as the run's size.
        """
        include_bold = bold
        frame = self.driver_frame(escapement)
        base, side = frame.base, frame.side
        bold, italic = self._driver_overhang()
        low = high = top = bottom = None
        right_angle = (not base[0] and not side[1]) or (not base[1] and not side[0])
        for width, (centre, rise) in zip(widths, centres, strict=True):
            cell = self._driver_advance(width)
            origin = round_away(float32(centre * frame.along)) - int(cell / 2)
            lift = round_away(float32(centre * frame.across)) + rise
            low = origin - 4 if low is None else min(low, origin - 4)
            reach = origin + cell + 4 + italic + (0 if right_angle or not include_bold else bold)
            high = reach if high is None else max(high, reach)
            top = lift if top is None else max(top, lift)
            bottom = lift if bottom is None else min(bottom, lift)
        return low, high, top + frame.ascent, bottom + frame.descent

    def oriented_units(self, escapement=None):
        """A logical unit's device length along the glyph baseline and along its vertical, at the strike's scale."""
        (bx, by), (sx, sy), (base_norm, side_norm) = self._driver_units()
        *_, mapping = self._turns(escapement)
        base = float32(bx / base_norm), float32(by / base_norm)
        side = float32(sx / side_norm), float32(sy / side_norm)
        return _layout_length(mapping, base), _layout_length(mapping, side)

    def oriented_box(self, widths, centres, start, escapement=None):
        """The opaque box of a run turned apart from its glyphs, from its 28.4 start: pixel corners.

        GDI bounds the glyph cells in the glyphs' own frame. Along the
        glyph baseline each cell spans its advance plus the bold and italic
        overhang, centred on the glyph's centre projected onto that
        baseline, and padded by 4/16 pixel each side; across it, the
        ascent to the descent from the centre's projection onto the glyph's
        vertical. The escapement's unit vector is split between the two in
        single precision, and each projection rounds half away from zero.
        Each corner sums its two terms along the glyph's unit vectors,
        each rounded half away from zero. Glyphs turned by right angles
        instead fill whole pixels from the start's nearest pixel corner,
        outward to cover each extent, and one pixel further at the far end
        along the glyph baseline.
        """
        frame = self.driver_frame(escapement)
        base, side = frame.base, frame.side
        low, high, top, bottom = self.oriented_cells(widths, centres, escapement)

        if not base[0] and not side[1]:
            # Turned by a right angle: whole pixels about the start's pixel.
            x, y = (start[0] + 8) >> 4, (start[1] + 8) >> 4
            if side[0] < 0:
                left, right = x - ((top + 15) >> 4), x - (bottom >> 4)
            else:
                left, right = x + (bottom >> 4), x + ((top + 15) >> 4)
            if base[1] < 0:
                upper, lower = y - ((high + 15) >> 4), y - (low >> 4) + 1
            else:
                upper, lower = y + (low >> 4), y + ((high + 15) >> 4) + 1
            return (left, upper), (right, upper), (right, lower), (left, lower)
        if not base[1] and not side[0]:
            # Upright or upside down: likewise.
            x, y = (start[0] + 8) >> 4, (start[1] + 8) >> 4
            if base[0] < 0:
                left, right = x - ((high + 15) >> 4), x - (low >> 4) + 1
            else:
                left, right = x + (low >> 4), x + ((high + 15) >> 4) + 1
            if side[1] < 0:
                upper, lower = y - ((top + 15) >> 4), y - (bottom >> 4)
            else:
                upper, lower = y + (bottom >> 4), y + ((top + 15) >> 4)
            return (left, upper), (right, upper), (right, lower), (left, lower)

        corners = []
        for height, distance in ((top, low), (top, high), (bottom, high), (bottom, low)):
            (hx, hy), (ax, ay) = _turned(height, side), _turned(distance, base)
            corners.append((Fraction(start[0] + hx + ax, 16), Fraction(start[1] + hy + ay, 16)))
        return tuple(corners)

    def advance(self, width):
        """A design width in device pixels: whole, or in 28.4 off the horizontal axis.

        GDI derives the scale in single precision, so an exact half on the
        design grid can round down.
        """
        scaled = int(width * self.advance_scale * 16)
        return Fraction(scaled, 16) if self.fractional_advances else (scaled + 8) >> 4

    def strokes(self, source):
        """The glyph's strokes in 28.4 device units from its cell origin on the baseline.

        Points are held within the cell: no further right than the start of
        its last pixel column, nor lower than a pixel above its bottom; the
        cell reflects with the glyph. Italic moves a point right by half its
        height above the bottom of the cell, in whole design units, and lets
        it leave the cell on the right.
        """
        font = self.font
        if self.matrix is not None:
            return self._turned_strokes(source)
        across, down = self.reflection or (1, 1)
        right = (self.advance(source.width) - 1 + self.bold_offset) * 16 if across > 0 else -16
        below = font.pixel_height - font.ascent if down > 0 else font.ascent
        bottom = int(below * self.vertical * 16) - 16

        def place(x, y):
            # The driver scales in single precision, by the matrix entry
            # times 16, and truncates.
            scale = self.stroke_scale if self.stroke_scale is not None else float32(self.horizontal)
            sx, sy = float32(scale * 16) * across, float32(float32(self.vertical) * 16) * down
            if self.italic:
                horizontal = int(float32((x + (font.pixel_height - y) // 2) * sx))
            else:
                horizontal = min(int(float32(x * sx)), right)
            return horizontal, min(int(float32((y - font.ascent) * sy)), bottom)

        return tuple(tuple(place(x, y) for x, y in stroke) for stroke in source.strokes)

    def _turned_strokes(self, source):
        """Strokes through the placement matrix.

        Each coordinate sums its matrix terms, each truncated toward zero in
        28.4. Only a matrix that keeps the axes (a scale, reflection or
        quarter turn) holds points within the placed cell as upright text
        does: no further right or lower than one pixel inside the box
        bounding the placed cell, whose width is the glyph's advance.
        """
        font = self.font
        m11, m12, m21, m22 = self.matrix
        right = bottom = None
        if not (m12 or m21) or not (m11 or m22):
            width = self.advance(source.width) * 16
            above = int(font.ascent * self.vertical * 16)
            below = int((font.pixel_height - font.ascent) * self.vertical * 16)
            along, up = (m11, m12), (m21, m22)
            if self.oriented is not None:
                # The driver's cell: its 28.4 advance, ascent and descent, which the page has stretched already.
                width = self._driver_advance(source.width)
                frame = self.driver_frame()
                above, below = frame.ascent, -frame.descent
                along, up = ([value / hypot(*row) for value in row] for row in (along, up))
            corners = [
                (u * along[0] + v * up[0], u * along[1] + v * up[1]) for u in (0, width) for v in (-above, below)
            ]
            # Bold reaches past the cell along the glyph baseline.
            right = int(max(x for x, _ in corners)) - 16 + 16 * self.bold_offset * (m11 > 0)
            bottom = int(max(y for _, y in corners)) - 16 + 16 * self.bold_offset * (m12 > 0)

        # The driver's single-precision matrix, times 16.
        across = self.stroke_scale if self.stroke_scale is not None else float32(self.horizontal)
        down = float32(self.vertical)
        t11, t12 = (float32(float32(across * float(value)) * 16) for value in (m11, m12))
        t21, t22 = (float32(float32(down * float(value)) * 16) for value in (m21, m22))

        def place(x, y):
            if self.italic:
                x = x + (font.pixel_height - y) // 2
            v = y - font.ascent
            dx = int(float32(x * t11)) + int(float32(v * t21))
            dy = int(float32(x * t12)) + int(float32(v * t22))
            if right is None:
                return dx, dy
            return (dx if self.italic and self.oriented is None else min(dx, right)), min(dy, bottom)

        return tuple(tuple(place(x, y) for x, y in stroke) for stroke in source.strokes)

    def _stroked(self, strokes, advance, offset):
        """A glyph kept as its strokes, to rasterize only where they show; ``offset`` is bold's overhang or None."""
        across, down = self.bold_step if self.bold_shift else (0, 0)
        second = [[(x + across, y + down) for x, y in stroke] for stroke in strokes] if self.bold_shift else []
        xs, ys = zip(*(point for stroke in (*strokes, *second) for point in stroke), strict=True)
        left, top = min(xs) >> 4, min(ys) >> 4
        if offset is None and self.bold_shift:
            offset = (max(x for stroke in strokes for x, _ in stroke) >> 4) + 2 - advance
        return Glyph(
            ((max(xs) >> 4) + 1 - left, (max(ys) >> 4) + 1 - top),
            (left, top),
            b"",
            advance,
            ink_span=(0, advance),
            background_ink_span=(0, advance),
            overflow=offset,
            outline=(*strokes, *second),
            stroked=True,
            path_source=StrokedPath((*strokes, *second)),
        )

    def _render(self, source, max_pixels):
        advance = self.advance(source.width)
        strokes = self.strokes(source)
        length = sum(
            max(abs(end[0] - start[0]), abs(end[1] - start[1]))
            for stroke in strokes
            for start, end in zip(stroke, stroke[1:], strict=False)
        )
        if length > 16 * MAX_STROKE_PIXELS:
            offset = None
            if self._device_x() != 1 and self.bold_shift:
                offset = floor(self.bold_offset / self._device_x() + Fraction(1, 2))
            return self._stroked(strokes, advance, offset)
        pixels = set()
        shift = self.bold_shift
        across, down = self.bold_step if shift else (0, 0)
        second = [[(x + across, y + down) for x, y in stroke] for stroke in strokes] if shift else []
        for stroke in strokes:
            for start, end in zip(stroke, stroke[1:], strict=False):
                pixels.update(_line_pixels(start, end))
        # Bold's background reaches one pixel past its first strike's ink;
        # under a GM_ADVANCED transform, its offset past the advance.
        if self._device_x() != 1 and shift:
            overflow = floor(self.bold_offset / self._device_x() + Fraction(1, 2))
        else:
            overflow = max(x for x, _ in pixels) + 2 - advance if shift and pixels else None
        for stroke in second:
            for start, end in zip(stroke, stroke[1:], strict=False):
                pixels.update(_line_pixels(start, end))
        if not pixels:
            return Glyph((0, 0), (0, 0), b"", advance, ink_span=(0, advance), background_ink_span=(0, advance))
        left = min(x for x, _ in pixels)
        top = min(y for _, y in pixels)
        width = max(x for x, _ in pixels) - left + 1
        height = max(y for _, y in pixels) - top + 1
        if width * height > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        mask = bytearray(width * height)
        for x, y in pixels:
            mask[(y - top) * width + x - left] = 255
        return Glyph(
            (width, height),
            (left, top),
            bytes(mask),
            advance,
            ink_span=(0, advance),
            background_ink_span=(0, advance),
            overflow=overflow,
            path_source=StrokedPath((*strokes, *second)),
        )


# A glyph whose strokes cover more pixels is not drawn into a mask of its own.
MAX_STROKE_PIXELS = 4096


def _placement(escapement, transform):
    """Layout offsets (x right, y down) to device offsets: the escapement's turn, then ``transform``.

    None for upright GM_COMPATIBLE text. Right angles turn exactly; other
    angles use GDI's single-precision sine and cosine.
    """
    quarter, remainder = divmod(escapement, 900)
    if remainder:
        sine, cosine = sincos_degrees(((escapement + 1800) % 3600 - 1800) / 10, accurate=True)
    else:
        sine, cosine = ((0, 1), (1, 0), (0, -1), (-1, 0))[quarter]
    if not transform:
        return None if not escapement else (cosine, -sine, sine, cosine)
    m11, m12, m21, m22 = (float(value) for value in transform)
    return (
        m11 * cosine - m21 * sine,
        m12 * cosine - m22 * sine,
        m11 * sine + m21 * cosine,
        m12 * sine + m22 * cosine,
    )


def _transformed_metrics(font, vertical, escapement, transform):
    """The logical ascent and descent of a run under a GM_ADVANCED transform that does more than scale.

    Each design length scales by the single-precision length of the turned
    vertical mapped to the device (through GDI's table sine and cosine),
    truncates to 28.4 there and maps back to logical units, rounded half up.
    """
    sine, cosine = _table_sincos(escapement)
    m11, m12, m21, m22 = (float32(value) for value in transform)
    x, y = float32(m11 * sine + m21 * cosine), float32(m12 * sine + m22 * cosine)
    norm = efloat_sqrt(float32(float32(x * x) + float32(y * y)))
    return tuple(
        floor(int(float32(float(design * vertical) * norm) * 16) / 16 / norm + 0.5)
        for design in (font.ascent, font.pixel_height - font.ascent)
    )


def axis_scales(request, transform):
    """The device pixels to a logical unit along and across a GM_ADVANCED run that ``transform`` keeps along an axis.

    Such a run is laid out in device pixels, for the signs of ``transform``
    to place. None for any other, laid out in logical units.
    """
    if request.escapement % 900 or (request.escapement - request.orientation) % 3600 or not keeps_axes(transform):
        return None
    m11, m12, m21, m22 = transform
    x, y = abs(Fraction(m11 or m12)), abs(Fraction(m21 or m22))
    return (y, x) if request.escapement % 1800 else (x, y)


def keeps_axes(transform):
    """Whether a transform maps the axes to the axes: a scale, reflection or quarter turn."""
    m11, m12, m21, m22 = transform
    return bool(m11 and m22 and not (m12 or m21) or m12 and m21 and not (m11 or m22))


def similarity(transform):
    """A transform that scales equally, unreflected, perhaps turning: its scale and unit turn, or None."""
    m11, m12, m21, m22 = (float(value) for value in transform)
    if m11 != m22 or m12 != -m21 or not (m11 or m12):
        return None
    scale = hypot(m11, m12)
    return Fraction(scale), (m11 / scale, m12 / scale, m21 / scale, m22 / scale)


def _isotropic(transform):
    """Whether a world-and-page transform only scales, equally and unreflected."""
    m11, m12, m21, m22 = transform
    return not m12 and not m21 and m11 == m22 and m11 > 0


def _visible(thickness, down):
    """A rule's 28.4 thickness vector: a level rule is at least a pixel thick, an upright one can vanish."""
    if down[0] or thickness[1]:
        return thickness
    return 0, int(copysign(16, down[1]))


def _rule_positions(font, underline, strikeout):
    """The driver's underline and strikeout positions above the baseline, in design units."""
    size = font.pixel_height // 12 if font.pixel_height > 12 else 1
    descent = font.pixel_height - font.ascent
    positions = []
    if underline:
        positions.append(max(-(size // 2) - 1, (size + 1) // 2 - descent))
    if strikeout:
        positions.append((font.ascent - font.internal_leading + 2) // 3)
    return tuple(positions)


def _scale_norm(scale, escapement, stretch=(1, 1)):
    """The single-precision length of a scale vector through GDI's table sine and cosine.

    ``stretch`` scales the vector's x and y on an anisotropic page.
    """
    sine, cosine = _table_sincos(escapement)
    across, along = float32(scale * cosine * stretch[1]), float32(scale * sine * stretch[0])
    return efloat_sqrt(float32(float32(across * across) + float32(along * along)))


def _single_sincos(turn):
    """Sine and cosine of tenths of a degree, rounded to single precision; exact at right angles."""
    turn %= 3600
    if not turn % 900:
        return ((0, 1), (1, 0), (0, -1), (-1, 0))[turn // 900]
    angle = radians(turn / 10)
    return float32(sin(angle)), float32(cos(angle))


def _escapement_direction(turn):
    """The escapement's unit vector, x right and y down, as GDI's bComputeUnits takes it.

    GDI turns the escapement into the device angle, 3600 less it, takes
    a tenth of that in single precision and looks up the table sine of the
    angle and of the angle plus 90 degrees. The table's interpolation is not
    symmetric, so this can differ in the last bit from the sine and cosine
    of the escapement itself.
    """
    turn = -turn % 3600
    if not turn % 900:
        return ((1, 0), (0, 1), (-1, 0), (0, -1))[turn // 900]
    angle = float32(float32(turn) / 10)
    return sincos_degrees(float32(angle + 90))[0], sincos_degrees(angle)[0]


def _table_sincos(turn):
    """GDI's table sine and cosine of tenths of a degree; exact at right angles."""
    turn %= 3600
    if not turn % 900:
        return ((0, 1), (1, 0), (0, -1), (-1, 0))[turn // 900]
    return sincos_degrees(((turn + 1800) % 3600 - 1800) / 10)


def _orientation_matrix(orientation):
    """Glyph offsets (x right, y down) to device offsets, turned by the orientation's table sine and cosine."""
    sine, cosine = _table_sincos(orientation)
    return cosine, -sine, sine, cosine


def _line_pixels(start, end):
    """The pixels of a cosmetic line between 28.4 points, at any coordinates."""
    # Rasterize in a frame translated by whole pixels so every coordinate is
    # positive; GIQ coverage does not change under such a translation.
    shift_x = -min(start[0], end[0]) // 16 + 1
    shift_y = -min(start[1], end[1]) // 16 + 1
    moved_start = (start[0] + shift_x * 16, start[1] + shift_y * 16)
    moved_end = (end[0] + shift_x * 16, end[1] + shift_y * 16)
    width = max(moved_start[0], moved_end[0]) // 16 + 2
    height = max(moved_start[1], moved_end[1]) // 16 + 2
    for x, y in cosmetic_line(moved_start, moved_end, width, height):
        yield x - shift_x, y - shift_y
