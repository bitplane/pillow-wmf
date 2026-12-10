"""Windows vector (stroke) fonts: scaling, stroke placement and simulated styles.

A vector FNT glyph is a list of strokes on the font's design grid, with y
down from the top of the cell and the baseline at the font's ascent. GDI
realizes a vector face as follows:

* **Scale.** A positive height ``h`` scales the design cell (its pixel
  height) to ``h`` device pixels; a negative height scales the character
  height (cell less internal leading) to ``-h``; zero is a 16 pixel
  character height. Under GM_COMPATIBLE the horizontal scale is the vertical
  one times the font's vertical over horizontal resolution, so a font
  digitized for non-square pixels keeps its aspect on a square device. Each
  axis maps the requested height by its own scale, so an anisotropic page
  stretches the glyphs. A requested width scales the font's average width
  to it instead.
* **Metrics.** The cell is ``h`` pixels high and the ascent is the design
  ascent scaled and rounded half up; the descent is the rest.
* **Advances.** Each glyph advances by its scaled width truncated to 28.4
  and rounded half up to whole pixels. GDI derives that horizontal scale
  from the vertical one in single precision, so an exact half on the design
  grid can round down.
* **Strokes.** Each point is placed in 28.4 device units from the glyph's
  cell origin on the baseline: the scaled design offset truncated toward
  zero. A point is held within the glyph's cell: no further right than the
  start of its last pixel column, and no lower than one pixel above the
  scaled bottom of the design cell. Strokes are cosmetic lines in the text
  colour; the pen, brush and mix mode do not apply.
* **Bold.** A weight more than 150 above the face's draws every stroke again
  one pixel to the right, which may reach one pixel further right in the
  cell. Advances are unchanged.
* **Italic.** Each point moves right by half its distance in design units
  above the bottom of the cell, rounded down to a whole unit, before
  scaling; such points are not held within the cell horizontally. Advances
  are unchanged.
* **Background.** An opaque run covers the scaled design cell, widened to
  whole pixels above and below the baseline, across the run's advances. It
  reaches further right for italic by half the cell height in design
  units, scaled, truncated, plus one pixel; bold adds two more pixels to
  that. Upright bold reaches one pixel further, or as far as any glyph's
  ink passes its own advance if that is more.
* **Decorations.** Underline and strikeout are rules one pixel thick, two
  for bold, across the run's advances. The underline starts two design units
  below the baseline and the strikeout a third of the character height
  above it, each scaled and rounded half up.

Control characters are drawn with a system fallback face and are refused,
as are rotation (escapement or orientation), GM_ADVANCED and simulated bold
above 80 pixels, where GDI's offset between the strikes grows. Where a
scaled horizontal offset falls exactly on a 28.4 boundary GDI sometimes
places it 1/16 pixel left; that precision is not modelled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from math import ceil, floor

from .binary import ResourceLimitError
from .bitmap_font import BOLD_SIMULATION, DEFAULT_HEIGHT, BitmapFontFace
from .font import Glyph, GlyphCache
from .gdi import UnsupportedOperation
from .mapping import rounded
from .numeric import float32
from .stroke import cosmetic_line
from .text_encoding import SINGLE_BYTE_CHARSETS, decode_single_byte

# The underline's top, in design units below the baseline.
UNDERLINE_DEPTH = 2
# The tallest cell, in device pixels, whose bold strikes are one pixel apart.
MAX_BOLD_HEIGHT = 80


class VectorFontFace(BitmapFontFace):
    """One vector font; a ``FontCollection`` face like ``BitmapFontFace``."""

    vector = True

    def __init__(self, font):
        super().__init__((font,))
        self.font = font

    def realize(self, request, scale, *, missing_glyph="notdef", advanced=False, aspect=1, codepage=None):
        """Realize for a device scale; ``codepage`` decodes the font's bytes (its charset's)."""
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        if advanced:
            raise UnsupportedOperation("Vector text in GM_ADVANCED")
        font = self.font
        sx, sy = (Fraction(value) for value in scale)
        character = font.pixel_height - font.internal_leading

        def height_scale(axis):
            # The requested height mapped along one device axis.
            if request.height > 0:
                return Fraction(max(1, rounded(request.height * axis)), font.pixel_height)
            if request.height < 0:
                return Fraction(max(1, rounded(-request.height * axis)), character)
            return Fraction(DEFAULT_HEIGHT, character)

        vertical = height_scale(sy)
        if request.width:
            if font.average_width <= 0:
                raise UnsupportedOperation("Vector font has no usable average width")
            horizontal = Fraction(rounded(abs(request.width) * sx), font.average_width)
            advance_scale = horizontal
        else:
            across = height_scale(sx)
            horizontal = across * Fraction(font.vertical_resolution, font.horizontal_resolution)
            # Single precision, then one double-precision scaling by the aspect.
            single = float32(across) * font.vertical_resolution / font.horizontal_resolution
            advance_scale = Fraction(float32(single))
        bold = request.weight - self.weight > BOLD_SIMULATION
        if bold and rounded(font.pixel_height * vertical) > MAX_BOLD_HEIGHT:
            raise UnsupportedOperation("Simulated bold vector text taller than 80 pixels")
        italic = bool(request.italic) and not self.italic
        decorated = bool(request.underline), bool(request.strikeout)
        if codepage is None:
            codepage = SINGLE_BYTE_CHARSETS.get(self.charset, (None,))[0]
            if codepage is None and not self.symbol:
                raise UnsupportedOperation("Vector OEM font without an OEM code page")
        key = (vertical, horizontal, advance_scale, bold, italic, decorated, codepage, missing_glyph)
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
            )
        return realized

    def at_size(self, *args, **kwargs):
        raise UnsupportedOperation("Vector faces are not font-linking fallbacks")


@dataclass
class VectorStrike:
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
    opaque_cell: tuple[int, int]
    cmap: dict[int, int]
    break_character: int
    symbol: bool = False
    missing_glyph: str = "notdef"
    decorations: tuple[tuple[int, int], ...] = ()
    bold: bool = False
    italic: bool = False
    _glyphs: GlyphCache = field(default_factory=GlyphCache, repr=False)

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
    ):
        cmap = {}
        for code in range(font.first_char, font.last_char + 1):
            character = 0xF000 | code if symbol else ord(decode_single_byte(bytes((code,)), codepage))
            cmap.setdefault(character, code - font.first_char + 1)
        break_code = font.first_char + font.break_char
        break_character = (
            0xF000 | break_code if symbol else ord(decode_single_byte(bytes((break_code & 0xFF,)), codepage))
        )
        thickness = 1 + int(bold)
        decorations = []
        if underline:
            decorations.append((-floor(UNDERLINE_DEPTH * vertical + Fraction(1, 2)), thickness))
        if strikeout:
            above = Fraction(font.ascent - font.internal_leading, 3) * vertical
            decorations.append((floor(above + Fraction(1, 2)), thickness))
        height = rounded(font.pixel_height * vertical)
        ascent = floor(font.ascent * vertical + Fraction(1, 2))
        above = font.ascent * vertical
        below = (font.pixel_height - font.ascent) * vertical
        return cls(
            font,
            vertical,
            horizontal,
            advance_scale,
            ascent,
            height - ascent,
            (ceil(above), ceil(below)),
            cmap,
            break_character,
            symbol,
            missing_glyph,
            tuple(decorations),
            bold,
            italic,
        )

    @property
    def background_cell(self):
        return self.opaque_cell

    @property
    def italic_overhang(self):
        """TEXTMETRIC's italic overhang: half the cell height less one."""
        return (self.ascent + self.descent - 1) // 2 if self.italic else 0

    @property
    def overhang(self):
        """TEXTMETRIC's overhang: the italic overhang, plus one pixel for bold."""
        return self.italic_overhang + int(self.bold)

    @property
    def background_overhang(self):
        """How far an opaque run reaches past its advance cells, and past its end."""
        if not self.italic:
            return 0, int(self.bold)
        return 0, int(self.font.pixel_height // 2 * self.advance_scale) + 1 + 2 * int(self.bold)

    @property
    def bold_overflow(self):
        """Whether an opaque run reaches past its end by its glyphs' ink overflow."""
        return self.bold

    def shape(self, characters, max_pixels, *, raw=False):
        return tuple(self.glyph(character, max_pixels) for character in characters)

    def glyph(self, character, max_pixels):
        if ord(character) < 0x20 or 0x7F <= ord(character) < 0xA0:
            raise UnsupportedOperation("Control characters are drawn with a system fallback face")
        index = self.cmap.get(ord(character), 0)
        if not index and self.missing_glyph == "error":
            raise UnsupportedOperation(f"Missing glyph for U+{ord(character):04X}")
        return self._glyph(index, max_pixels)

    def glyph_index(self, index, max_pixels):
        """A vector glyph index is a byte code; one outside the font draws its default character."""
        font = self.font
        return self._glyph(index - font.first_char + 1 if font.first_char <= index <= font.last_char else 0, max_pixels)

    def _glyph(self, index, max_pixels):
        font = self.font
        code = font.first_char + index - 1 if index else font.first_char + font.default_char
        glyph = self._glyphs.lookup(code)
        if glyph is None:
            glyph = self._render(font.glyph(code), max_pixels)
            self._glyphs.store(code, glyph)
        if glyph.size[0] * glyph.size[1] > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        return glyph

    def advance(self, width):
        """A design width in whole device pixels."""
        return (int(width * self.advance_scale * 16) + 8) >> 4

    def strokes(self, source):
        """The glyph's strokes in 28.4 device units from its cell origin on the baseline."""
        font = self.font
        right = (self.advance(source.width) - 1 + int(self.bold)) * 16
        bottom = int((font.pixel_height - font.ascent) * self.vertical * 16) - 16

        def place(x, y):
            if self.italic:
                horizontal = int((x + (font.pixel_height - y) // 2) * self.horizontal * 16)
            else:
                horizontal = min(int(x * self.horizontal * 16), right)
            return horizontal, min(int((y - font.ascent) * self.vertical * 16), bottom)

        return tuple(tuple(place(x, y) for x, y in stroke) for stroke in source.strokes)

    def _render(self, source, max_pixels):
        advance = self.advance(source.width)
        pixels = set()
        for stroke in self.strokes(source):
            for start, end in zip(stroke, stroke[1:], strict=False):
                pixels.update(_line_pixels(start, end))
        if self.bold:
            pixels |= {(x + 1, y) for x, y in pixels}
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
        )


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
