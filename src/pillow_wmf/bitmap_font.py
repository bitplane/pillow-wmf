"""Windows raster fonts: strike selection, integer scaling and simulated styles.

A raster face is the set of FNT strikes sharing one family, weight, slant and
charset. GDI realizes it as follows:

* **Strike and scale.** Each strike offers its cell at every whole multiple.
  A positive height takes the largest offered cell not above the request
  (in device pixels); a negative height compares character heights (cell
  less internal leading) the same way. A request below every strike takes the
  smallest strike unscaled. The vertical factor also scales the glyphs
  horizontally unless a width is requested: then the horizontal factor is
  that width over the strike's average width, rounded half up, at least 1.
  Scaling replicates each pixel.
* **Bold.** A weight of 600 or more on a lighter face ORs each glyph with a
  copy one device pixel to the right and widens every advance by one pixel.
* **Italic.** Device row ``y`` of a cell ``h`` pixels high shifts right by
  ``(h - 1) // 2 - y // 2``; advances are unchanged. Bold italic glyphs also
  shift right by the horizontal factor less one.
* **Background.** An opaque run fills its advance cells only: italic ink
  beyond the last cell is drawn over the surrounding pixels.
* **Decorations.** The underline is the scale factor's rows starting that
  many rows below the baseline; the strikeout starts three scaled rows above
  it. Italic shifts the strikeout one pixel right, half its unscaled
  distance above the baseline; bold shortens both rules by its extra pixel.
* **Orientation.** Escapement and orientation do not rotate raster text, and
  a GM_ADVANCED scale changes the realized height without stretching glyphs.

Byte codes are glyph codes: text reaches them through the font's charset
code page, and characters outside the font draw its default character.

Scale factors beyond five, the default (zero) height, glyph indices, metafile
font transforms and rotated or reflected world transforms are refused rather
than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from math import floor
from pathlib import Path

from .binary import ResourceLimitError
from .font import Glyph, GlyphCache
from .gdi import UnsupportedOperation
from .mapping import rounded
from .text_encoding import SINGLE_BYTE_CHARSETS, decode_single_byte
from .winfnt import FntFont, read_fonts

# The largest scale factor validated against native GDI.
MAX_SCALE = 5
# Charsets whose bytes the environment's OEM code page decodes.
OEM_CHARSET, SYMBOL_CHARSET = 255, 2
OEM_COVERAGE_BIT = 30


class BitmapFontFace:
    """The strikes of one raster face; a ``FontCollection`` face like ``FontFace``."""

    def __init__(self, fonts):
        fonts = tuple(fonts)
        if not fonts:
            raise ValueError("A raster face needs at least one strike")
        first = fonts[0]
        for font in fonts:
            if font.glyphs is None:
                raise UnsupportedOperation(font._undecoded_reason())
            if (font.face, font.weight, font.italic, font.charset) != (
                first.face,
                first.weight,
                first.italic,
                first.charset,
            ):
                raise ValueError("Raster strikes of one face share its name, weight, slant and charset")
        heights = [font.pixel_height for font in fonts]
        if len(set(heights)) != len(heights):
            raise UnsupportedOperation("Several raster strikes of one cell height")
        if first.charset not in SINGLE_BYTE_CHARSETS and first.charset not in (OEM_CHARSET, SYMBOL_CHARSET):
            raise UnsupportedOperation(f"Raster font charset {first.charset}")
        self.strikes = tuple(sorted(fonts, key=lambda font: font.pixel_height))
        self.family = decode_single_byte(first.face, 1252)
        self.weight = first.weight or 400
        self.italic = first.italic
        self.charset = first.charset
        self.symbol = first.charset == SYMBOL_CHARSET
        if self.symbol:
            self.codepages = 0
        elif first.charset == OEM_CHARSET:
            self.codepages = 1 << OEM_COVERAGE_BIT
        else:
            self.codepages = 1 << SINGLE_BYTE_CHARSETS[first.charset][1]
        self._sizes = {}

    @classmethod
    def from_bytes(cls, data):
        """Every raster face of a ``.fon`` module or ``.fnt`` file, in resource order."""
        groups = {}
        for font in read_fonts(data):
            groups.setdefault((font.face, font.weight, font.italic, font.charset), []).append(font)
        return tuple(cls(strikes) for strikes in groups.values())

    @classmethod
    def from_path(cls, path):
        return cls.from_bytes(Path(path).read_bytes())

    def select(self, height):
        """The strike and vertical factor for a nonzero device-pixel height."""
        target = abs(height)

        def size(font):
            return font.pixel_height if height > 0 else font.pixel_height - font.internal_leading

        candidates = [(size(font) * (target // size(font)), -(target // size(font)), font) for font in self.strikes]
        fitting = [candidate for candidate in candidates if candidate[1] < 0]
        if not fitting:
            return min(self.strikes, key=lambda font: (size(font), font.pixel_height)), 1
        _, factor, font = max(fitting, key=lambda candidate: candidate[:2])
        return font, -factor

    def realize(self, request, scale, *, missing_glyph="notdef", advanced=False, aspect=1, codepage=None):
        """Realize for a device scale; ``codepage`` decodes the font's bytes (its charset's)."""
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        if aspect != 1:
            raise UnsupportedOperation("Raster font under a metafile font transform")
        if not request.height:
            raise UnsupportedOperation("Default raster font height")
        sx, sy = (Fraction(value) for value in scale)
        height = rounded(abs(request.height) * sy) * (1 if request.height > 0 else -1)
        if not height:
            height = 1 if request.height > 0 else -1
        font, vertical = self.select(height)
        horizontal = vertical
        if request.width:
            if font.average_width <= 0:
                raise UnsupportedOperation("Raster font has no usable average width")
            horizontal = max(1, floor(abs(request.width) * sx / font.average_width + Fraction(1, 2)))
        if max(vertical, horizontal) > MAX_SCALE:
            raise UnsupportedOperation(f"Raster font scaled more than {MAX_SCALE} times")
        if codepage is None:
            codepage = SINGLE_BYTE_CHARSETS.get(self.charset, (None,))[0]
            if codepage is None and not self.symbol:
                raise UnsupportedOperation("Raster OEM font without an OEM code page")
        bold = request.weight >= 600 and self.weight < 600
        italic = bool(request.italic) and not self.italic
        key = (
            font.pixel_height,
            vertical,
            horizontal,
            bold,
            italic,
            bool(request.underline),
            bool(request.strikeout),
            codepage,
            missing_glyph,
        )
        realized = self._sizes.get(key)
        if realized is None:
            if len(self._sizes) >= 32:
                self._sizes.pop(next(iter(self._sizes)))
            realized = self._sizes[key] = BitmapRaster.build(
                font,
                vertical,
                horizontal,
                bold=bold,
                italic=italic,
                underline=bool(request.underline),
                strikeout=bool(request.strikeout),
                codepage=codepage,
                symbol=self.symbol,
                missing_glyph=missing_glyph,
            )
        return realized

    def at_size(self, *args, **kwargs):
        raise UnsupportedOperation("Raster faces are not font-linking fallbacks")

    def __getstate__(self):
        return {key: value for key, value in vars(self).items() if key != "_sizes"}

    def __setstate__(self, state):
        vars(self).update(state)
        self._sizes = {}


@dataclass
class BitmapRaster:
    """A realized raster strike, drawn like ``RasterFont`` but without FreeType.

    ``cmap`` maps characters to one-based positions in the strike's code
    range; zero is the default character.
    """

    font: FntFont
    vertical: int
    horizontal: int
    ascent: int
    descent: int
    cmap: dict[int, int]
    break_character: int
    decorations: tuple[tuple[int, int], ...]
    bold: bool = False
    italic: bool = False
    symbol: bool = False
    missing_glyph: str = "notdef"
    _glyphs: GlyphCache = field(default_factory=GlyphCache, repr=False)

    @classmethod
    def build(cls, font, vertical, horizontal, *, bold, italic, underline, strikeout, codepage, symbol, missing_glyph):
        cmap = {}
        for code in range(font.first_char, font.last_char + 1):
            character = 0xF000 | code if symbol else ord(decode_single_byte(bytes((code,)), codepage))
            cmap.setdefault(character, code - font.first_char + 1)
        break_code = font.first_char + font.break_char
        break_character = (
            0xF000 | break_code if symbol else ord(decode_single_byte(bytes((break_code & 0xFF,)), codepage))
        )
        # Simulated bold shortens the rules by its extra pixel; simulated
        # italic shifts the strikeout, three rows above the baseline, right
        # by half that distance in unscaled rows.
        decorations = []
        if underline:
            decorations.append((-vertical, vertical, 0, int(bold)))
        if strikeout:
            decorations.append((3 * vertical, vertical, 3 // 2 if italic else 0, int(bold)))
        return cls(
            font,
            vertical,
            horizontal,
            font.ascent * vertical,
            (font.pixel_height - font.ascent) * vertical,
            cmap,
            break_character,
            tuple(decorations),
            bold,
            italic,
            symbol,
            missing_glyph,
        )

    @property
    def background_cell(self):
        return self.ascent, self.descent

    @property
    def background_covers_ink(self):
        # An opaque run fills its advance cells; italic overhang spills past them.
        return False

    def shape(self, characters, max_pixels, *, raw=False):
        return tuple(self.glyph(character, max_pixels) for character in characters)

    def glyph(self, character, max_pixels):
        index = self.cmap.get(ord(character), 0)
        if not index and self.missing_glyph == "error":
            raise UnsupportedOperation(f"Missing glyph for U+{ord(character):04X}")
        return self._glyph(index, max_pixels)

    def glyph_index(self, index, max_pixels):
        raise UnsupportedOperation("Glyph indices with a raster font")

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

    def _render(self, source, max_pixels):
        vertical, horizontal, bold = self.vertical, self.horizontal, int(self.bold)
        height = source.height * vertical
        # Simulated bold on a horizontally scaled italic glyph moves it right
        # by the scale less one pixel.
        lead = (horizontal - 1) * bold if self.italic else 0
        overhang = (height - 1) // 2 + lead if self.italic else 0
        advance = source.width * horizontal + bold
        width = advance + overhang
        if width * height > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        pixels = bytearray(width * height)
        run = horizontal + bold
        for row in range(height):
            y = row // vertical
            start = row * width + (overhang - row // 2 if self.italic else 0)
            for x in range(source.width):
                if source.pixel(x, y):
                    left = start + x * horizontal
                    pixels[left : left + run] = b"\xff" * run
        return Glyph(
            (width, height),
            (0, -self.ascent),
            bytes(pixels),
            advance,
            ink_span=(0, advance),
            background_ink_span=(0, advance),
        )
