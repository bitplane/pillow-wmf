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
  width is requested. Where none is left, nor under SetMapperFlags(1) a
  strike for square pixels, GDI draws the outline face the request's charset
  and hints name (``default_face``), whatever the raster face's own family
  and whatever the weight: not the raster default a missing family can take.
  The default (zero) height is a 16 pixel device cell, whatever the mapping. At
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
* **Paired advances.** Upright, an ETO_PDY run's rules follow each glyph and
  reach over its italic slant. Turned by quarters it is placed by
  ``paired_turn``. Under GM_ADVANCED it takes no character extra.
* **Faces of a family.** The mapper weighs the strikes of all the family's
  faces together, a weight or slant against a height (``cost``), so a bold
  request near a regular strike's size takes that strike, emboldened.
  SetMapperFlags(1) leaves only strikes digitized for square pixels.
* **Metafiles.** A text record's font transform does not change the
  realization. Where playback scales the world, an orientation off the right
  angles then rules a raster face out.
* **Control characters.** The language pack shapes runs that hold them, in
  faces of a single-byte or UTF-8 charset, and every run of such a raster
  face whose codes start past the space; in other faces, and past it, the
  font draws each character as any other. It finds a code's character from
  the font's first code to 0xFF, but none at U+0010 to U+001F nor any whose
  code is the font's default character, unless that is the space. U+0080
  to U+009F draw the font's space without its advance. Tabs, line ends and
  U+001C to U+001F it does not find draw nothing. Text it does not find
  outside the private use area comes from Microsoft Sans Serif, sized from
  the request (``FontCollection._language_pack_face``), or the first link in
  ``FontCollection(fallbacks=...)`` that shapes. Any other control it does
  not find takes a system face natively: here that link, scaled from the
  strike's cell to its ascent and descent, or else the font's default
  character. A run of control and other characters opens with a space as
  wide as the run, which paints the background and carries the rules.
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
character for the others; it loads a second face whose name starts with @.
A glyph index that stands for no character, as a lead byte does not, draws
the default character. A font of fixed pitch advances by its cell whatever a
glyph's width. Windows loads no font from version 1.0 or colour version 3.0
resources, nor from a module that mixes raster and vector fonts.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import cached_property
from pathlib import Path

from .binary import ResourceLimitError
from .dbcs import LEAD_RANGES
from .font import Glyph, GlyphCache, mapper_weight_cost, simulates_bold
from .font import UnrealizedFont as UnrealizedFont
from .gdi import UnsupportedOperation
from .mapping import rounded
from .numeric import float32
from .text_encoding import (
    BLANK_CONTROLS,
    SINGLE_BYTE_CHARSETS,
    TEXT_CHARSETS,
    UTF8_CODEPAGE,
    decode_codepage,
    decode_single_byte,
    glyph_code_character,
)
from .text_layout import TextLayout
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

    Each byte code stands for its character; a double-byte page's lead bytes
    stand for none. Johab and UTF-8 convert the whole range as one string, and
    the codes past its end then stand for NUL: sorted before the others, they
    push each character of the first run onto an earlier character's code. A
    symbol font answers to its codes' ANSI characters and, from 0x20, to
    U+F000 plus the code.
    """
    codes = range(font.first_char, font.last_char + 1)
    if codepage in (932, 936, 949, 950):
        characters = [ord(glyph_code_character(code, codepage)) for code in codes]
    else:
        characters = [ord(character) for character in decode_codepage(bytes(codes), codepage).text]
        characters += [0] * (len(codes) - len(characters))
    pairs = [(character, position) for position, character in enumerate(characters, 1)]
    if symbol:
        pairs += [(0xF000 | code, position) for position, code in enumerate(codes, 1) if code >= 0x20]
    pairs.sort(key=lambda pair: pair[0])
    # The driver lists runs of consecutive characters, repeats included, and
    # reads each run's codes off from its start.
    cmap, start = {}, 0
    for index in range(1, len(pairs) + 1):
        if index == len(pairs) or pairs[index][0] > pairs[index - 1][0] + 1:
            first, last = pairs[start][0], pairs[index - 1][0]
            cmap.update((first + offset, pairs[start + offset][1]) for offset in range(last - first + 1))
            start = index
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
                raise ValueError(f"Windows loads no such font: {font._undecoded_reason()}")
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
        # The language pack leaves runs in other charsets to the font.
        self.scripted = first.charset in SINGLE_BYTE_CHARSETS or first.charset == 254
        if self.symbol:
            self.codepages = 0
        elif first.charset == OEM_CHARSET:
            self.codepages = 1 << OEM_COVERAGE_BIT
        else:
            self.codepages = 1 << TEXT_CHARSETS.get(first.charset, (None, 0))[1]
        self._sizes = {}

    @classmethod
    def from_bytes(cls, data):
        """Every raster and vector face that Windows loads from a ``.fon`` module or ``.fnt`` file, in resource order.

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
        best = self._cheapest(height, width, character, scaling, pitch_and_family)
        return best and best[1:]

    def _cheapest(self, height, width, character, scaling, pitch_and_family):
        best = None
        for font in self.strikes:
            offer = _strike_cost(font, height, width, character, scaling)
            if offer is not None:
                cost = offer[0] + pitch_family_cost(font, pitch_and_family)
                if best is None or cost < best[0]:
                    best = cost, font, *offer[1:]
        return best

    def squared(self):
        """The face with only its strikes for square pixels, or None."""
        fonts = tuple(font for font in self.strikes if font.horizontal_resolution == font.vertical_resolution)
        return self if len(fonts) == len(self.strikes) else type(self)(fonts) if fonts else None

    def cost(self, request, scale):
        """The mapper's cost of the face for a request: its best strike's, its slant's and its weight's; None if ruled out.

        A weight difference costs 73/256 of itself, 120 less where bold is
        simulated; a request naming no weight counts 19/128 of the
        difference from a regular one.
        """
        best = self._cheapest(*self._requested(request, scale))
        if best is None:
            return None
        slant = 0 if bool(request.italic) == self.italic else 1 if request.italic else 4
        if not request.weight:
            return best[0] + slant + (abs(self.weight - 400) * 19 >> 7)
        return best[0] + slant + mapper_weight_cost(self.weight, request.weight, outline=False)

    def choose(self, request, scale):
        """The strike and factors for a request at a device scale, as ``select`` gives them."""
        best = self._cheapest(*self._requested(request, scale))
        return best and best[1:]

    def _requested(self, request, scale):
        # A metafile text record's font transform does not change a raster
        # realization, and the default height is a device cell height,
        # whatever the mapping.
        sx, sy = scale
        return (
            device_pixels(request.height, sy) if request.height else DEFAULT_HEIGHT,
            device_pixels(request.width, sx) if request.width else None,
            request.height < 0,
            request.quality != PROOF_QUALITY,
            request.pitch_and_family,
        )

    def realize(self, request, scale, *, missing_glyph="notdef", advanced=False, aspect=1, codepage=None):
        """Realize for a device scale; ``codepage`` decodes the font's bytes (its charset's).

        Raises ValueError where the mapper rules every strike out (``choose``
        gives None). A ``FontCollection`` draws such a request in the face
        Windows draws instead, as ``FontCollection.resolve`` gives it for an
        outline-only request.
        """
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        choice = self.choose(request, scale)
        if choice is None:
            raise ValueError(f"No strike of raster face {self.family!r} suits the request")
        font, vertical, horizontal = choice
        if codepage is None:
            codepage = font_codepage(self.charset)
        bold = simulates_bold(self.weight, request.weight, outline=False)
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
                scripted=self.scripted,
            )
        return realized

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


def is_control(character):
    """Whether the language pack shapes a character as a control; the form feed counts as text."""
    return character < " " and character != "\f" or "\x7f" <= character <= "\x9f"


BLANK = Glyph((0, 0), (0, 0), b"", 0)


class CodedGlyphs:
    """The glyphs of a realized raster or vector strike, by character or byte code.

    ``scripted`` says that the language pack shapes the face's runs; of the
    other faces it draws every character through the font.
    """

    @property
    def default_code(self):
        """The code drawn for characters and glyph indices the font does not map.

        GDI looks the default character up as any other, through the ANSI
        code page.
        """
        font = self.font
        code = font.default_code
        slot = self.cmap.get(ord(decode_single_byte(bytes((code,)), 1252)))
        return font.first_char + slot - 1 if slot else code

    def character_code(self, character):
        """The byte code of the character's glyph, or None where the font maps none."""
        slot = self.cmap.get(ord(character), 0)
        return self.font.first_char + slot - 1 if slot else None

    def language_pack_code(self, character):
        """The byte code the language pack finds for a character, or None to fall back to another face.

        It converts every code from the font's first to 0xFF, whatever the
        font's last, finds nothing at U+0010 to U+001F, and takes the code
        of the font's default character, unless a space, as missing.
        """
        if "\x10" <= character <= "\x1f":
            return None
        if self._language_pack_codes is None:
            codes = range(self.font.first_char, 0x100)
            text = decode_codepage(bytes(codes), self.codepage).text
            self._language_pack_codes = dict(zip(text, codes, strict=False))
        code = self._language_pack_codes.get(character)
        default = self.font.default_code
        return None if code == default != 0x20 else code

    def finds(self, character, *, raw=False):
        """Whether the character's glyph comes from this strike rather than a fallback face."""
        if raw or not self.scripted:
            return self.character_code(character) is not None
        return self.language_pack_code(character) is not None

    def splits(self, characters):
        """Whether the language pack draws a run as several items, control characters apart from text."""
        return self.scripted and len({is_control(character) for character in characters}) > 1

    def shape(self, characters, max_pixels, *, raw=False):
        """A run's glyphs; ``raw`` bypasses the language pack.

        The language pack draws U+0080 to U+009F as the font's space without
        its advance, and separators the font lacks as nothing. Other control
        characters the font lacks take a system fallback face natively;
        without one they draw the font's default character.
        """
        if raw or not self.scripted:
            return tuple(self.glyph(character, max_pixels) for character in characters)
        glyphs = []
        for character in characters:
            code = self.language_pack_code(character) if is_control(character) else None
            if not is_control(character):
                glyphs.append(self.glyph(character, max_pixels))
            elif character >= "\x80":
                glyphs.append(replace(self.glyph(" ", max_pixels), advance=0) if code is not None else BLANK)
            elif code is None and character in BLANK_CONTROLS:
                glyphs.append(BLANK)
            elif code is None:
                glyphs.append(self.glyph(character, max_pixels))
            else:
                glyphs.append(self._code_glyph(code, max_pixels))
        return tuple(glyphs)

    def glyph(self, character, max_pixels):
        code = self.character_code(character)
        if code is None and self.missing_glyph == "error":
            raise UnsupportedOperation(f"Missing glyph for U+{ord(character):04X}")
        return self._code_glyph(self.default_code if code is None else code, max_pixels)

    def index_code(self, index):
        """A glyph index is a byte code; one that stands for no character draws the default character."""
        return index if index - self.font.first_char + 1 in self._slots else self.default_code

    def glyph_index(self, index, max_pixels):
        return self._code_glyph(self.index_code(index), max_pixels)

    @cached_property
    def _slots(self):
        return frozenset(self.cmap.values())

    def _code_glyph(self, code, max_pixels):
        glyph = self._glyphs.lookup(code)
        if glyph is None:
            glyph = self._render(self.font.glyph(code), max_pixels)
            self._glyphs.store(code, glyph)
        if glyph.outline is None and glyph.size[0] * glyph.size[1] > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        return glyph


@dataclass
class BitmapRaster(CodedGlyphs):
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
    codepage: int = 1252
    scripted: bool = False
    _glyphs: GlyphCache = field(default_factory=GlyphCache, repr=False)
    _language_pack_codes: dict[str, int] | None = field(default=None, repr=False)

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
        scripted=False,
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
            codepage,
            scripted,
        )

    @property
    def background_cell(self):
        return self.ascent, self.descent

    @cached_property
    def cell_width(self):
        """A fixed-pitch font's width, at least its widest glyph's; None for a proportional one."""
        font = self.font
        if not font.pixel_width:
            return None
        stated = font.pixel_width if font.pixel_width == font.average_width else font.maximum_width
        return max(stated, *(glyph.width for glyph in font.glyphs))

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

    def _render(self, source, max_pixels):
        vertical, horizontal, bold = self.vertical, self.horizontal, int(self.bold)
        height = source.height * vertical
        # Simulated bold italic on a scaled strike moves one pixel further right.
        lead = int(bold and (horizontal > 1 or vertical > 1)) if self.italic else 0
        overhang = (height - 1) // 2 + lead if self.italic else 0
        # A fixed-pitch font advances by its cell whatever the glyph's width.
        cell = self.cell_width or source.width
        advance = cell * horizontal + bold
        width = source.width * horizontal + bold + overhang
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
            # GDI gives a glyph without width a cell one pixel wide.
            background_ink_span=(0, advance if source.width else 1),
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
    cross axis moves by its thickness along it. With no turn this is a reflected
    page mapping, which draws the run upright.
    """
    glyphs = []
    for left, top, glyph in layout.glyphs:
        if glyph.outline is not None and not turns:
            # A vector glyph too large for a mask of its own keeps its strokes.
            glyphs.append((left, top, glyph))
            continue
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
            box[0], box[2] = box[2], 2 * box[2] - box[0]
        if down[1] < 0:
            box[1], box[3] = box[3], 2 * box[3] - box[1]
        decorations.append(_box(*box))
    position = layout.position
    if position is not None:
        position = tuple(
            start + offset for start, offset in zip((x, y), _turn(turns, position[0] - x, position[1] - y), strict=True)
        )
    return replace(
        layout, glyphs=tuple(glyphs), background=background, decorations=tuple(decorations), position=position
    )


def reflected_run(layout, reflection, x, y):
    """Reflect a run that a reflected page draws through GDI's general placement about its reference point (x, y).

    ``reflection`` holds the signs (x, y) of the glyphs' transform; their
    strokes are already reflected. Each glyph origin reflects about the
    reference pixel. The box reflects along the run about the reference
    pixel's centre, for it takes the reference pixel and one past the run's
    device end, and across it about the reference point, from the descent
    to the ascent; the rules and the current position move with it.
    """
    rx, ry = reflection

    def across(left, right):
        return (2 * x + 1 - right, 2 * x + 1 - left) if rx < 0 else (left, right)

    def down(top, bottom):
        return (2 * y - bottom, 2 * y - top) if ry < 0 else (top, bottom)

    def box(corners):
        (left, top), (right, bottom) = corners[0], corners[2]
        (left, right), (top, bottom) = across(left, right), down(top, bottom)
        return _box(left, top, right, bottom)

    glyphs = []
    for left, top, glyph in layout.glyphs:
        pen = left - glyph.bearing[0], top - glyph.bearing[1]
        pen = (2 * x - pen[0] if rx < 0 else pen[0]), (2 * y - pen[1] if ry < 0 else pen[1])
        glyphs.append((pen[0] + glyph.bearing[0], pen[1] + glyph.bearing[1], glyph))
    background = None if layout.background is None else box(layout.background)
    decorations = tuple(box(contour) for contour in layout.decorations)
    position = layout.position
    if position is not None:
        position = (2 * x - position[0] if rx < 0 else position[0]), position[1]
    return replace(layout, glyphs=tuple(glyphs), background=background, decorations=decorations, position=position)


def paired_turn(strike, glyphs, pens, turns, start, alignment, opaque):
    """Place a raster run with paired advances turned by quarters.

    ``pens`` are the 28.4 device lengths of the run before each glyph and
    after the last, along the run and down across it, and ``start`` the
    reference point's 28.4 position. Glyphs lie at their turned pens, rounded
    half up to a pixel; TA_RIGHT moves the run back by its whole end vector
    and TA_CENTER by half of it, rounded toward zero. The box bounds the glyph
    cells about the start's nearest pixel, a quarter pixel wider at each end
    of the run, filling whole pixels and one more at the run's far end. Each glyph carries its own rules.
    """
    end = _turn(turns, *pens[-1])
    if alignment & 6 == 2:
        start = start[0] - end[0], start[1] - end[1]
    elif alignment & 6 == 6:
        start = start[0] - int(Fraction(end[0], 2)), start[1] - int(Fraction(end[1], 2))
    baseline = 0 if alignment & 24 == 24 else -strike.descent if alignment & 8 else strike.ascent
    slant = strike.italic_overhang
    placed, decorations = [], []
    for glyph, pen in zip(glyphs, pens, strict=False):
        dx, dy = _turn(turns, *pen)
        x, y = (start[0] + dx + 8) >> 4, (start[1] + dy + 8) >> 4
        rules = [
            _box(x + shift, y + baseline - above, x + shift + glyph.advance + slant, y + baseline - above + thickness)
            for above, thickness, shift in ((*decoration, 0)[:3] for decoration in strike.decorations)
        ]
        upright = TextLayout(((x, y + baseline + glyph.bearing[1], glyph),), decorations=tuple(rules))
        turned = transformed_run(upright, False, turns, x, y)
        placed += turned.glyphs
        decorations += turned.decorations
    background = None
    if opaque and glyphs:
        left = min(u for u, _ in pens[:-1]) - 4
        right = max(u + (glyph.advance + slant) * 16 for glyph, (u, _) in zip(glyphs, pens, strict=False)) + 4
        top = min(v for _, v in pens[:-1]) + (baseline - strike.ascent) * 16
        bottom = max(v for _, v in pens[:-1]) + (baseline + strike.descent) * 16
        box = _turned_box(((left, top), (right, bottom)), turns, 0, 0)
        x, y = (start[0] + 8) >> 4, (start[1] + 8) >> 4
        box = [x + box[0] // 16, y + box[1] // 16, x - (-box[2] // 16), y - (-box[3] // 16)]
        box[2 if turns % 2 == 0 else 3] += 1
        background = _box(*box)
    return TextLayout(tuple(placed), background, decorations=tuple(decorations)), end
