"""Windows raster fonts: strike selection, integer scaling and simulated styles.

A raster face is the set of FNT strikes sharing one family, weight, slant and
charset. GDI realizes it as follows:

* **Strike and scale.** Each strike offers its cell at every whole multiple
  up to eight. A positive height compares cells with the request (in device
  pixels); a negative height compares character heights (cell less internal
  leading). The mapper takes the least cost: the pixels an offer falls short,
  or four plus the pixels it overshoots, plus a penalty for a multiple past
  five, then the smaller multiple, then the smaller strike. The default
  (zero) height is a 16 pixel device cell, whatever the mapping. At
  PROOF_QUALITY only the strikes themselves are offered, unscaled in either
  direction; other qualities scale.
* **Width.** The vertical factor also scales glyphs horizontally, up to five
  times, unless a width is requested: then the horizontal factor is that
  width over the strike's average width, rounded half up, from one to five.
  Native choices bound the penalties for multiples of six, seven and eight
  (``UNEVEN_PENALTIES``); a choice they leave open is refused, as is a
  multiple past five with a requested width. Scaling replicates each pixel.
* **Resolution.** Strikes of one square resolution are chosen alike whatever
  it is. GDI weighs a strike digitized for non-square pixels by the aspect it
  realizes (its horizontal factor is the vertical one times its vertical
  over horizontal resolution, rounded down), and the strikes of faces mixing
  resolutions; neither choice is modelled, so such faces are refused, as are
  two strikes of one cell height.
* **Bold.** A weight more than 150 above the face's ORs each glyph with a
  copy one device pixel to the right and widens every advance by one pixel.
* **Italic.** Device row ``y`` of a cell ``h`` pixels high shifts right by
  ``(h - 1) // 2 - y // 2``; advances are unchanged. Bold italic glyphs of a
  scaled strike shift one pixel further. Emboldening a slanted row stops at
  the last byte the row covers, so the pixel bold adds past a glyph is lost
  where it starts a byte.
* **Background.** An opaque run spans its advances, or the furthest advance
  cell plus the italic overhang ``(h - 1) // 2`` if that reaches further,
  plus one pixel for bold. Spaced runs round their 16.16 end up.
* **Decorations.** Rules are a twelfth of the strike's cell thick, at least
  one pixel, and scale with the strike. The underline starts half its
  thickness plus one row below the baseline, no lower than the cell's last
  row; the strikeout starts a third of the character height above it,
  rounded up. Italic shifts the strikeout right by half its unscaled
  distance above the baseline.
* **Advances.** A run advances by whole device pixels, whatever the
  mapping; GDI reports extents as those positions converted to logical units.
  Character extra and justification, scaled to device units, accumulate in
  16.16 fixed point (each break's share truncated) and each glyph starts at
  its position rounded half up. Character extra that would leave an advance
  at zero or below is not added to it.
* **Orientation.** Escapement and orientation do not rotate raster text. A
  GM_ADVANCED scale changes the realized height without stretching glyphs; a
  quarter turn, with any scale, lays the run out upright (aligned, spaced or
  updating the current position alike) and turns it about its reference
  point (``transformed_run``); any other transform realizes an outline
  substitute. A reflected GM_COMPATIBLE page draws the run upright. A centred
  odd-width run puts its extra pixel before the reference point, except on a
  horizontally reflected page or turned to read down the device.
* **Metafiles.** A text record's font transform does not change the
  realization.
* **Right to left.** A run the language pack draws in parts takes the
  advances Uniscribe gives each part, placed whole rather than split into
  Uniscribe's script items. A part read left to right takes the
  differences of GDI's extents along it; GDI converts device widths to
  logical units through the single-precision inverse of the page scale,
  rounded half away from zero, so halves round down on a page scaled by
  four sevenths. A part read right to left takes Uniscribe's own placement.
  Uniscribe caches each glyph's logical width from its ABC widths: the
  advance plus the font's overhang (italic's slant and bold's pixel),
  converted as GDI converts it, less the overhang so converted. Along the
  part, in reading order, the running total of those widths maps to whole
  device pixels and back to logical units, rounded half up; the advances are
  the differences. On a page scaled by two thirds two upright 3 pixel bars
  advance 5 and 6 logical units, italic ones 5 and 3. The parts lie from the
  run's start by MulDiv(offset, end, W), as in every face. The end is
  where a space of advance W leaves the current position: a whole device
  pixel, read back through GDI's single-precision inverse of the page,
  whose halves round up at four sevenths but down at two thirds and four
  fifths. A run read right to left in one part takes the same advances.

Byte codes are glyph codes: text reaches them through the font's charset
code page, glyph indices name them directly, and codes outside the font draw
its default character. Control characters are drawn with a system fallback
face, which also moves the run's other glyphs under a fractional scale, so
they are refused, as are paired (ETO_PDY) advances under a quarter turn.
Windows loads no font from version 1.0 or colour version
3.0 resources; ABC-spaced version 3.0 fonts load natively but are refused
here.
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
# Costs the mapper adds, in pixels of height difference, for a multiple of
# six, seven or eight, past the width limit. Native choices bound them to
# 6 <= f6 < 7, f6 + 3 <= f7 < f6 + 4 and f6 + 5 <= f8 < f6 + 6; against
# whole-pixel differences, these points behave as every point of that region.
UNEVEN_PENALTIES = tuple(
    tuple(Fraction(value) for value in point.split())
    for point in (
        "13/2 19/2 23/2",
        "6 9 11",
        "25/4 37/4 95/8",
        "6 9 23/2",
        "25/4 79/8 95/8",
        "6 19/2 23/2",
        "25/4 75/8 47/4",
        "6 37/4 95/8",
        "27/4 39/4 97/8",
        "13/2 19/2 12",
        "13/2 39/4 49/4",
        "25/4 79/8 12",
        "27/4 81/8 97/8",
        "13/2 10 12",
        "27/4 83/8 25/2",
        "27/4 10 97/8",
    )
)
# An offer taller than the request costs this much more than its overshoot.
OVERSHOOT = 4
# The cell height of the default (zero) request, in device pixels.
DEFAULT_HEIGHT = 16
# A request quality that disables raster scaling.
PROOF_QUALITY = 2
# A face simulates bold for weights more than this above its own.
BOLD_SIMULATION = 150
# Charsets whose bytes the environment's OEM code page decodes.
OEM_CHARSET, SYMBOL_CHARSET = 255, 2
OEM_COVERAGE_BIT = 30


class BitmapFontFace:
    """The strikes of one raster face; a ``FontCollection`` face like ``FontFace``."""

    vector = False

    def __init__(self, fonts):
        fonts = tuple(fonts)
        if not fonts:
            raise ValueError("A raster face needs at least one strike")
        first = fonts[0]
        for font in fonts:
            if font.glyphs is None:
                raise UnsupportedOperation(font._undecoded_reason())
            if font.vector != self.vector:
                raise ValueError("A raster face's strikes are all raster, or one vector font")
            if (font.face, font.weight, font.italic, font.charset) != (
                first.face,
                first.weight,
                first.italic,
                first.charset,
            ):
                raise ValueError("Raster strikes of one face share its name, weight, slant and charset")
        # GDI loads these faces, but how it chooses among their strikes is
        # not modelled: realizing them is refused.
        self.refusal = None
        if self.vector:
            pass
        elif any(font.vertical_resolution != font.horizontal_resolution for font in fonts):
            self.refusal = "Raster strikes digitized for non-square pixels"
        elif len({font.vertical_resolution for font in fonts}) > 1:
            self.refusal = "Raster strikes of several resolutions"
        elif len({font.pixel_height for font in fonts}) != len(fonts):
            self.refusal = "Several raster strikes of one cell height"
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
        """Every raster and vector face of a ``.fon`` module or ``.fnt`` file, in resource order."""
        from .vector_font import VectorFontFace

        groups = {}
        for font in read_fonts(data):
            groups.setdefault((font.face, font.weight, font.italic, font.charset, font.vector), []).append(font)
        faces = []
        for (*_, vector), fonts in groups.items():
            if not vector:
                faces.append(cls(fonts))
            elif len(fonts) > 1:
                raise UnsupportedOperation("Several vector fonts of one face")
            else:
                faces.append(VectorFontFace(fonts[0]))
        return tuple(faces)

    @classmethod
    def from_path(cls, path):
        return cls.from_bytes(Path(path).read_bytes())

    def select(self, height, *, width=False, scaling=True):
        """The strike and vertical factor for a nonzero device-pixel height.

        Every strike offers its cell at factors one to eight. The mapper takes
        the least shortfall, or overshoot plus ``OVERSHOOT``, plus past five
        the penalty for a width that stops scaling; ties go to the smaller
        factor, then the smaller strike. A choice the bounded penalties leave
        open is refused, as is a factor past five with a requested ``width``.
        Without ``scaling`` (PROOF_QUALITY) only whole strikes are offered.
        """
        if self.refusal:
            raise UnsupportedOperation(self.refusal)
        target = abs(height)

        def size(font):
            return font.pixel_height if height > 0 else font.pixel_height - font.internal_leading

        strikes = sorted(self.strikes, key=lambda font: font.pixel_height)
        offers = [
            (target - size(font) * factor, factor, index)
            for index, font in enumerate(strikes)
            for factor in range(1, (MAX_VERTICAL_SCALE if scaling else 1) + 1)
        ]
        choices = set()
        for penalties in UNEVEN_PENALTIES:
            choices.add(
                min(
                    offers,
                    key=lambda offer: (
                        (offer[0] if offer[0] >= 0 else OVERSHOOT - offer[0])
                        + (penalties[offer[1] - 6] if offer[1] > MAX_HORIZONTAL_SCALE else 0),
                        offer[1],
                        offer[2],
                    ),
                )[1:]
            )
        if len(choices) > 1:
            raise UnsupportedOperation("Raster strike choice between uneven and even scaling")
        ((factor, index),) = choices
        font = strikes[index]
        if factor > MAX_HORIZONTAL_SCALE and width:
            raise UnsupportedOperation("Raster height scaled more than five times with a requested width")
        return font, factor

    def realize(self, request, scale, *, missing_glyph="notdef", advanced=False, aspect=1, codepage=None):
        """Realize for a device scale; ``codepage`` decodes the font's bytes (its charset's)."""
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        # A metafile text record's font transform (``aspect``) does not
        # change a raster realization.
        sx, sy = (Fraction(value) for value in scale)
        if request.height:
            height = rounded(abs(request.height) * sy) * (1 if request.height > 0 else -1)
            if not height:
                height = 1 if request.height > 0 else -1
        else:
            # The default height is a device cell height, whatever the mapping.
            height = DEFAULT_HEIGHT
        scaling = request.quality != PROOF_QUALITY
        font, vertical = self.select(height, width=bool(request.width), scaling=scaling)
        horizontal = vertical
        if request.width and scaling:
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
        """How far an opaque run reaches past its advance cells, and past its end.

        The italic overhang extends each advance cell; bold's pixel extends
        the whole run, character extra included.
        """
        return self.italic_overhang, int(self.bold)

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
        """A raster glyph index is a byte code; one outside the font draws its default character."""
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
    position = layout.position
    if position is not None:
        position = tuple(
            start + offset for start, offset in zip((x, y), _turn(turns, position[0] - x, position[1] - y), strict=True)
        )
    return replace(
        layout, glyphs=tuple(glyphs), background=background, decorations=tuple(decorations), position=position
    )
