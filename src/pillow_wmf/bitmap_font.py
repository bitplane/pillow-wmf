"""Windows raster fonts: strike selection, integer scaling and simulated styles.

A raster face is the set of FNT strikes sharing one family, weight, slant and
charset. GDI realizes it as follows:

* **Strike and scale.** Each strike offers one scale. A positive height
  compares cells with the request (in device pixels, through 28.4); a
  negative height compares character heights (cell less internal leading). A
  strike under four sevenths of the request scales by the request plus a
  quarter of the strike over the strike, rounded down, at most eight times;
  one no more than two pixels taller than its own scale is passed over.
  Without a requested width the horizontal factor is the vertical one, up to
  five times; for strikes digitized for non-square pixels it instead restores
  the square aspect as closely as a whole factor can. With a requested width
  it is that width, in device pixels, over the strike's average width,
  rounded half up, from one to five, and it never narrows the strike. The
  mapper takes the least cost (``_strike_cost``): the height and width
  differences, taller costing more than shorter, plus a price for scaling at
  all, for each factor, and for factors that differ. Equal costs go to the
  first strike in the font module. A strike 66 pixels short of the request
  after scaling is no candidate, nor is one with no average width when a
  width is requested; where none is left GDI substitutes another face. The
  default (zero) height is a 16 pixel device cell, whatever the mapping. At
  PROOF_QUALITY strikes are offered unscaled in either direction. Scaling
  replicates each pixel.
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

Byte codes are glyph codes: text reaches them through the code page of the
font's charset, glyph indices name them directly, and codes outside the font
draw its default character. A font of an OEM or undefined charset decodes
text and codes alike through the ANSI code page, so bytes name its glyphs
whatever they mean there. GDI's mapper takes such a face for its own charset
or DEFAULT_CHARSET only, and the face's charset decodes the text. A font of
an East Asian charset draws its single-byte characters, and its default
character for the others; it loads a second face whose name starts with @. Control characters are drawn with a system fallback
face, which also moves the run's other glyphs under a fractional scale, so
they are refused, as are paired (ETO_PDY) advances under a quarter turn.
Windows loads no font from version 1.0 or colour version
3.0 resources.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path

from .binary import ResourceLimitError
from .dbcs import LEAD_RANGES
from .font import Glyph, GlyphCache
from .gdi import UnsupportedOperation
from .mapping import rounded
from .numeric import float32
from .text_encoding import (
    TEXT_CHARSETS,
    UNMAPPED,
    UTF8_CODEPAGE,
    decode_codepage,
    decode_single_byte,
    glyph_code_character,
)
from .winfnt import FntFont, read_fonts

# GDI scales a strike's height at most eight times and its width at most five.
MAX_VERTICAL_SCALE, MAX_HORIZONTAL_SCALE = 8, 5
# The mapper's costs: per pixel of height and of width difference, a strike
# taller than the request counting four pixels more, and the cost at which a
# height difference rules a strike out.
HEIGHT_COST, WIDTH_COST, TALLER_PIXELS, HEIGHT_LIMIT = 150, 50, 4, 10000
# Aspect ratios compare in percent; each percent apart costs this much.
ASPECT_COST = 30
# The cell height of the default (zero) request, in device pixels.
DEFAULT_HEIGHT = 16
# The family an unspecified request maps as.
FF_SWISS = 0x20
# A request quality that disables raster scaling.
PROOF_QUALITY = 2
# A face simulates bold for weights more than this above its own.
BOLD_SIMULATION = 150
OEM_CHARSET, SYMBOL_CHARSET = 255, 2
VERTICAL_CHARSETS = {128, 129, 134, 136}
OEM_COVERAGE_BIT = 30


def font_codepage(charset, ansi=1252):
    """The code page a raster or vector font's bytes decode through, text's as well as its own.

    OEM and undefined charsets take the ANSI code page, so that a byte of
    text reaches the glyph of the same code; a double-byte or UTF-8 ANSI
    environment takes Windows-1252 instead.
    """
    if charset == 254:
        return UTF8_CODEPAGE
    if charset in TEXT_CHARSETS:
        return TEXT_CHARSETS[charset][0]
    return 1252 if ansi in LEAD_RANGES or ansi == UTF8_CODEPAGE else ansi


def font_characters(font, codepage, symbol=False):
    """Character -> one-based position in the font's code range.

    Each byte code stands for its character; a double-byte page leaves its
    lead bytes out. A symbol font answers to its codes' ANSI characters and,
    from 0x20, to U+F000 plus the code.
    """
    codes = range(font.first_char, font.last_char + 1)
    if codepage in (932, 936, 949, 950):
        characters = [glyph_code_character(code, codepage) for code in codes]
    else:
        # Windows converts the whole range at once, as one string.
        characters = decode_codepage(bytes(codes), codepage).text
    cmap = {}
    for position, character in enumerate(characters, 1):
        if character != UNMAPPED:
            cmap.setdefault(ord(character), position)
    if symbol:
        for position, code in enumerate(codes, 1):
            if code >= 0x20:
                cmap.setdefault(0xF000 | code, position)
    return cmap


def font_break_character(font, codepage, symbol=False):
    """The character whose advances justification stretches."""
    code = font.first_char + font.break_char & 0xFF
    if symbol:
        return 0xF000 | code
    return ord(decode_codepage(bytes((code,)), codepage).text)


def device_pixels(length, scale):
    """The whole device pixels GDI's mapper gives a logical font height or width, through 28.4."""
    return rounded(Fraction(rounded(abs(float32(length * float32(scale * 16)))), 16))


def character_height(font):
    """A font's cell height less its internal leading, where it has any."""
    return font.pixel_height - max(0, font.internal_leading)


def pitch_family_cost(font, requested):
    """The mapper's cost of a font's pitch and family against a request's lfPitchAndFamily.

    An unspecified pitch barely prefers a variable one and FIXED_PITCH all but
    requires a fixed one; an unspecified family means FF_SWISS unless the
    font declares none.
    """
    if font.vector:
        fixed = not font.pitch_and_family & 0x0F
    else:
        fixed = bool(font.pixel_width)
    pitch, family, wanted = requested & 3, font.pitch_and_family & 0x70, requested & 0x70
    cost = int(fixed) if not pitch else 15000 * (not fixed) if pitch == 1 else 350 * fixed
    if not wanted and family:
        wanted = FF_SWISS
    if wanted != family:
        cost += 8000 if not family else 9000 + 50 * ((wanted > 0x30) != (family > 0x30))
    return cost


def _strike_cost(font, height, width, character, scaling):
    """GDI's mapper's cost of one strike and the factors it would scale by, or None to rule it out."""
    size = character_height(font) if character else font.pixel_height
    vertical = horizontal = 1
    cost = 0
    if scaling and size * 7 // 4 < height:
        if not size:
            return None
        vertical = min((size // 4 + height) // size, MAX_VERTICAL_SCALE)
        if vertical > 1:
            if size <= vertical + 2:
                return None
            size *= vertical
            # As the mapper combines the two prices: bitwise.
            cost = (vertical - 1) * 5 | vertical * 20
    cost += (height - size if size <= height else size - height + TALLER_PIXELS) * HEIGHT_COST
    if cost >= HEIGHT_LIMIT:
        return None
    if width is not None:
        average = min(font.average_width, font.maximum_width)
        if scaling and average < width:
            if not average:
                return None
            horizontal = min((width - (average + 1) // 2) // average + 1, MAX_HORIZONTAL_SCALE)
            if horizontal > 1:
                cost += horizontal * 20 | horizontal - 1
        cost += abs(width - average * horizontal) * WIDTH_COST
    elif scaling:
        across, down = font.horizontal_resolution or 1, font.vertical_resolution or 1
        aspect = across * 100 // down
        if across == down:
            if vertical > 1:
                horizontal = min(vertical, MAX_HORIZONTAL_SCALE)
                cost += horizontal * 20
        else:
            scaled = aspect // vertical
            if scaled * 3 // 2 < 100:
                if not scaled:
                    return None
                horizontal = min(100 // scaled, MAX_HORIZONTAL_SCALE)
                cost += horizontal * 20
        if across != down or horizontal != vertical:
            cost += abs(100 - aspect * horizontal // vertical) * ASPECT_COST
    if horizontal > 1 or vertical > 1:
        cost += 50
        if horizontal != vertical:
            less, more = sorted((horizontal, vertical))
            cost += 4 * ((less // 2 + more * 100) // less if less > 1 else more * 100)
    return cost, vertical, horizontal


class UnrealizedFont(UnsupportedOperation):
    """A font GDI selects but cannot realize; text in it draws nothing."""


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
        # In module order: GDI's mapper breaks ties by the order fonts loaded.
        self.strikes = fonts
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
            self.codepages = 1 << TEXT_CHARSETS.get(first.charset, (None, 0))[1]
        self._sizes = {}

    @classmethod
    def from_bytes(cls, data):
        """Every raster and vector face of a ``.fon`` module or ``.fnt`` file, in resource order.

        A raster face of an East Asian charset also loads as ``@`` and its name.
        """
        from .vector_font import VectorFontFace

        groups = {}
        for font in read_fonts(data):
            groups.setdefault((font.face, font.weight, font.italic, font.charset, font.vector), []).append(font)
        faces = []
        for (*_, vector), fonts in groups.items():
            faces.append((VectorFontFace if vector else cls)(fonts))
            if not vector and fonts[0].charset in VERTICAL_CHARSETS:
                faces.append(cls(replace(font, face=b"@" + font.face) for font in fonts))
        return tuple(faces)

    @classmethod
    def from_path(cls, path):
        return cls.from_bytes(Path(path).read_bytes())

    def select(self, height, width=None, *, character=False, scaling=True, pitch_and_family=0):
        """The strike and its vertical and horizontal factors for a device-pixel height and width.

        The height is the cell's, or with ``character`` the cell's less its
        internal leading; ``width`` is None unless the font requests one.
        Without ``scaling`` (PROOF_QUALITY) only whole strikes are offered.
        None means GDI's mapper rules every strike out.
        """
        best = None
        for font in self.strikes:
            offer = _strike_cost(font, height, width, character, scaling)
            if offer is not None:
                cost = offer[0] + pitch_family_cost(font, pitch_and_family)
                if best is None or cost < best[0]:
                    best = cost, font, *offer[1:]
        return best and best[1:]

    def choose(self, request, scale):
        """The strike and factors for a request at a device scale, as ``select`` gives them."""
        # A metafile text record's font transform does not change a raster
        # realization, and the default height is a device cell height,
        # whatever the mapping.
        sx, sy = scale
        return self.select(
            device_pixels(request.height, sy) if request.height else DEFAULT_HEIGHT,
            device_pixels(request.width, sx) if request.width else None,
            character=request.height < 0,
            scaling=request.quality != PROOF_QUALITY,
            pitch_and_family=request.pitch_and_family,
        )

    def realize(self, request, scale, *, missing_glyph="notdef", advanced=False, aspect=1, codepage=None):
        """Realize for a device scale; ``codepage`` decodes the font's bytes (its charset's)."""
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        choice = self.choose(request, scale)
        if choice is None:
            raise UnsupportedOperation(
                f"Font face unavailable: no strike of raster face {self.family!r} suits the request;"
                " Windows substitutes another face"
            )
        font, vertical, horizontal = choice
        if codepage is None:
            codepage = font_codepage(self.charset)
        bold = request.weight - self.weight > BOLD_SIMULATION
        italic = bool(request.italic) and not self.italic
        key = (
            id(font),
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
        cmap = font_characters(font, codepage, symbol)
        break_character = font_break_character(font, codepage, symbol)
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
