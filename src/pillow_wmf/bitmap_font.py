"""Windows raster fonts: strike selection, integer scaling and simulated styles.

A raster face is the set of FNT strikes sharing one family, weight, slant and
charset. GDI realizes it as follows:

* **Strike and scale.** Each strike offers its cell at every whole multiple
  up to eight. A positive height takes the largest offered cell not above the
  request (in device pixels); a negative height compares character heights
  (cell less internal leading) the same way. A request below every strike
  takes the smallest strike unscaled. The default (zero) height is a 16 pixel
  device cell, whatever the mapping.
* **Width.** The vertical factor also scales glyphs horizontally, up to five
  times, unless a width is requested: then the horizontal factor is that
  width over the strike's average width, rounded half up, from one to five.
  A factor past five adds a penalty for the width that stops scaling to the
  height difference the mapper minimises; native choices bound the
  penalties (``UNEVEN_PENALTIES``), and a choice they leave open is refused,
  as is such a factor with a requested width. Scaling replicates each pixel.
* **Bold.** A weight more than 150 above the face's ORs each glyph with a
  copy one device pixel to the right and widens every advance by one pixel.
* **Italic.** Device row ``y`` of a cell ``h`` pixels high shifts right by
  ``(h - 1) // 2 - y // 2``; advances are unchanged. Bold italic glyphs of a
  scaled strike shift one pixel further. Emboldening a slanted row stops at
  the last byte the row covers, so the pixel bold adds past a glyph is lost
  where it starts a byte.
* **Background.** An opaque run spans its advance cells, or explicit advances
  and the furthest advance cell, plus TEXTMETRIC's overhang: the italic
  overhang ``(h - 1) // 2`` and one pixel for bold.
* **Decorations.** Rules are a twelfth of the strike's cell thick, at least
  one pixel, and scale with the strike. The underline starts half its
  thickness plus one row below the baseline, no lower than the cell's last
  row; the strikeout starts a third of the character height above it,
  rounded up. Italic shifts the strikeout right by half its unscaled
  distance above the baseline.
* **Advances.** A run advances by whole device pixels, not rounded through
  logical units. An explicit height under a fractional GM_COMPATIBLE scale
  rounds them some other way and is refused.
* **Orientation.** Escapement and orientation do not rotate raster text. A
  GM_ADVANCED scale changes the realized height without stretching glyphs; a
  quarter turn turns the run about its reference point (``transformed_run``),
  and any other transform realizes an outline substitute. A reflected
  GM_COMPATIBLE page draws the run upright; aligned runs on a horizontally
  reflected page are refused.

Byte codes are glyph codes: text reaches them through the font's charset
code page, and characters outside the font draw its default character.
Control characters are drawn with a system fallback face, so they are
refused, as are glyph indices, metafile font transforms, character and
justification spacing, and other combinations native GDI has not been
observed drawing.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from fractions import Fraction
from math import floor
from pathlib import Path

from .binary import ResourceLimitError
from .font import Glyph, GlyphCache
from .gdi import UnsupportedOperation
from .mapping import rounded
from .text_encoding import SINGLE_BYTE_CHARSETS, decode_single_byte
from .winfnt import FntFont, read_fonts

# GDI scales a strike's height at most eight times and its width at most five.
MAX_VERTICAL_SCALE, MAX_HORIZONTAL_SCALE = 8, 5
# A height scaled six, seven or eight times, past the width limit, costs the
# mapper (f6, f7, f8) pixels of height difference. Native choices bound these
# to 6 < f6 <= 8, 4 < f7 <= f6 + 19 and f6 + 4 < f8 <= 17: the vertices.
UNEVEN_PENALTIES = (
    (6, 4, 10),
    (6, 4, 17),
    (6, 25, 10),
    (6, 25, 17),
    (8, 4, 12),
    (8, 4, 17),
    (8, 27, 12),
    (8, 27, 17),
)
# The cell height of the default (zero) request, in device pixels.
DEFAULT_HEIGHT = 16
# A face simulates bold for weights more than this above its own.
BOLD_SIMULATION = 150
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
        self.family_bits = first.pitch_and_family & 0xF0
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

    def select(self, height, *, width=False):
        """The strike and vertical factor for a nonzero device-pixel height.

        Every strike offers its cell at factors one to eight not above the
        request; the mapper takes the least height difference plus, past five,
        the penalty for a width that stops scaling. A choice the bounded
        penalties leave open is refused, as is a factor past five with a
        requested ``width``.
        """
        target = abs(height)

        def size(font):
            return font.pixel_height if height > 0 else font.pixel_height - font.internal_leading

        candidates = [
            (font, factor)
            for font in self.strikes
            for factor in range(1, MAX_VERTICAL_SCALE + 1)
            if size(font) * factor <= target
        ]
        if not candidates:
            return min(self.strikes, key=lambda font: (size(font), font.pixel_height)), 1
        centre = [Fraction(sum(column), len(UNEVEN_PENALTIES)) for column in zip(*UNEVEN_PENALTIES, strict=True)]
        choices = set()
        for vertex in UNEVEN_PENALTIES:
            # A point just inside the open bounds near each vertex.
            penalties = [value + (middle - value) / 1000 for value, middle in zip(vertex, centre, strict=True)]
            choices.add(
                min(
                    candidates,
                    key=lambda candidate: (
                        target
                        - size(candidate[0]) * candidate[1]
                        + (penalties[candidate[1] - 6] if candidate[1] > 5 else 0),
                        -size(candidate[0]) * candidate[1],
                        candidate[1],
                    ),
                )
            )
        if len(choices) > 1:
            raise UnsupportedOperation("Raster strike choice between uneven and even scaling")
        ((font, factor),) = choices
        if factor > MAX_HORIZONTAL_SCALE and width:
            raise UnsupportedOperation("Raster height scaled more than five times with a requested width")
        return font, factor

    def realize(self, request, scale, *, missing_glyph="notdef", advanced=False, aspect=1, codepage=None):
        """Realize for a device scale; ``codepage`` decodes the font's bytes (its charset's)."""
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        if aspect != 1:
            raise UnsupportedOperation("Raster font under a metafile font transform")
        sx, sy = (Fraction(value) for value in scale)
        if request.height and not advanced and 1 not in (sx.numerator, sx.denominator):
            # Such a run places glyphs through logical units, by a rule not yet settled.
            raise UnsupportedOperation("Raster font of an explicit height under a fractional compatible scale")
        if request.height:
            height = rounded(abs(request.height) * sy) * (1 if request.height > 0 else -1)
            if not height:
                height = 1 if request.height > 0 else -1
        else:
            # The default height is a device cell height, whatever the mapping.
            height = DEFAULT_HEIGHT
        font, vertical = self.select(height, width=bool(request.width))
        horizontal = vertical
        if request.width:
            if font.average_width <= 0:
                raise UnsupportedOperation("Raster font has no usable average width")
            horizontal = max(1, floor(abs(request.width) * sx / font.average_width + Fraction(1, 2)))
        horizontal = min(horizontal, MAX_HORIZONTAL_SCALE)
        if codepage is None:
            codepage = SINGLE_BYTE_CHARSETS.get(self.charset, (None,))[0]
            if codepage is None and not self.symbol:
                raise UnsupportedOperation("Raster OEM font without an OEM code page")
        bold = request.weight - self.weight > BOLD_SIMULATION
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


def font_decorations(font):
    """A strike's rule thickness and underline and strikeout offsets above the baseline, unscaled.

    Rules are a twelfth of the cell thick, at least one pixel. The underline
    starts half its thickness plus one row below the baseline, but no lower
    than the cell's last row; the strikeout starts a third of the character
    height (cell less internal leading) above it, rounded up.
    """
    thickness = max(1, font.pixel_height // 12)
    descent = font.pixel_height - font.ascent
    return thickness, -min(thickness // 2 + 1, descent - 1), -(-(font.ascent - font.internal_leading) // 3)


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
    def build(
        cls,
        font,
        vertical,
        horizontal,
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
        thickness, underline_offset, strikeout_offset = font_decorations(font)
        decorations = []
        if underline:
            decorations.append((underline_offset * vertical, thickness * vertical))
        if strikeout:
            # Simulated italic shifts the strikeout right by half its unscaled
            # distance above the baseline.
            decorations.append(
                (strikeout_offset * vertical, thickness * vertical, strikeout_offset // 2 if italic else 0)
            )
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
    def italic_overhang(self):
        """Half the cell height less one, for simulated italic."""
        return (self.font.pixel_height * self.vertical - 1) // 2 if self.italic else 0

    @property
    def overhang(self):
        """TEXTMETRIC's overhang: the italic overhang, plus one pixel for bold."""
        return self.italic_overhang + int(self.bold)

    @property
    def background_overhang(self):
        """TEXTMETRIC's overhang: an opaque run extends this far past its advances."""
        return self.overhang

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
        # Simulated bold italic on a scaled strike moves one pixel further right.
        lead = int(bold and (horizontal > 1 or vertical > 1)) if self.italic else 0
        overhang = (height - 1) // 2 + lead if self.italic else 0
        advance = source.width * horizontal + bold
        width = advance + overhang
        if width * height > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        pixels = bytearray(width * height)
        run = horizontal + bold
        scaled = source.width * horizontal
        for row in range(height):
            y = row // vertical
            shift = overhang - row // 2 if self.italic else 0
            start = row * width + shift
            for x in range(source.width):
                if source.pixel(x, y):
                    left = start + x * horizontal
                    pixels[left : left + run] = b"\xff" * run
            if bold and self.italic and (shift + scaled) % 8 == 0:
                # Emboldening stops at the last byte the slanted row covers:
                # the pixel it adds past the glyph is lost on a byte boundary.
                pixels[start + scaled] = 0
        return Glyph(
            (width, height),
            (0, -self.ascent),
            bytes(pixels),
            advance,
            ink_span=(0, advance),
            background_ink_span=(0, advance),
        )


def quarter_turns(m11, m12, m21, m22):
    """The quarter turns a GM_ADVANCED world-to-device transform rotates raster text by.

    ``None`` means GDI realizes an outline substitute instead: under a
    reflection, a shear or any other angle.
    """
    if m11 * m22 - m12 * m21 <= 0:
        return None
    if not (m12 or m21):
        turns = 0 if m11 > 0 else 2
    elif not (m11 or m22):
        turns = 1 if m21 > 0 else 3
    else:
        return None
    if turns and abs(m11 + m12) != abs(m21 + m22):
        raise UnsupportedOperation("Raster font under a rotated non-uniform scale")
    return turns


def _turn(turns, dx, dy):
    """A device offset rotated by quarter turns, counterclockwise on the screen."""
    for _ in range(turns):
        dx, dy = dy, -dx
    return dx, dy


def _turned_box(points, turns, x, y):
    """The bounds of points turned about the device point (x, y)."""
    turned = [_turn(turns, px - x, py - y) for px, py in points]
    xs, ys = [x + dx for dx, _ in turned], [y + dy for _, dy in turned]
    return [min(xs), min(ys), max(xs), max(ys)]


def _box(left, top, right, bottom):
    return ((left, top), (right, top), (right, bottom), (left, bottom))


def transformed_run(layout, bold, turns, x, y):
    """Turn an upright raster run about its device reference point (x, y).

    Glyph pixels turn as unit squares. The opaque cell spans the advances and
    the italic overhang, not bold's extra pixel, and takes one more pixel at
    the device end of the run axis. A rule turned upside down along the
    cross axis moves one pixel along it. With no turn this is a reflected
    page mapping, which draws the run upright.
    """
    glyphs = []
    for left, top, glyph in layout.glyphs:
        width, height = glyph.size
        box = _turned_box(((left, top), (left + width, top + height)), turns, x, y)
        size = (width, height) if turns % 2 == 0 else (height, width)
        pixels = bytearray(size[0] * size[1])
        back = (4 - turns) % 4
        for row in range(size[1]):
            for column in range(size[0]):
                # The source pixel whose square turns onto this one.
                dx, dy = _turn(back, 2 * (box[0] + column - x) + 1, 2 * (box[1] + row - y) + 1)
                source = ((dy + 2 * y - 1) // 2 - top) * width + (dx + 2 * x - 1) // 2 - left
                pixels[row * size[0] + column] = glyph.pixels[source]
        glyphs.append((box[0], box[1], replace(glyph, size=size, pixels=bytes(pixels))))
    background = None
    if layout.background is not None:
        left, top = layout.background[0]
        right, bottom = layout.background[2]
        box = _turned_box(((left, top), (right - int(bold), bottom)), turns, x, y)
        box[2 if turns % 2 == 0 else 3] += 1
        background = _box(*box)
    down = _turn(turns, 0, 1)
    decorations = []
    for contour in layout.decorations:
        box = _turned_box(contour, turns, x, y)
        if down[0] < 0:
            box[0] += 1
            box[2] += 1
        if down[1] < 0:
            box[1] += 1
            box[3] += 1
        decorations.append(_box(*box))
    return replace(layout, glyphs=tuple(glyphs), background=background, decorations=tuple(decorations))
