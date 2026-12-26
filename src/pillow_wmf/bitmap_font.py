"""Windows raster fonts: strike selection, integer scaling and simulated styles.

A raster face is the set of FNT strikes sharing one family, weight, slant and
charset. ``BitmapFontFace`` picks the strike and the whole factors to scale it
by (``_strike_cost``), as GDI's mapper does, and realizes them as a
``BitmapRaster``, whose ``_render`` replicates pixels and simulates bold and
italic. Where no strike will do, ``FontCollection`` draws an outline face.

``CodedGlyphs`` finds the glyphs of raster and vector faces alike. Byte codes
are glyph codes: text reaches them through the code page of the font's charset,
glyph indices name them directly, and codes outside the font draw its default
character. Control characters go through the language pack, which looks up codes
in its own way (``shape``).

Escapement and orientation do not rotate raster text, which advances by whole
device pixels whatever the mapping. Only a GM_ADVANCED transform by quarter
turns does: see :mod:`pillow_wmf.turned_runs`.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import cached_property
from math import inf
from pathlib import Path
from typing import TYPE_CHECKING

from .binary import ResourceLimitError
from .dbcs import LEAD_RANGES
from .font_weight import mapper_slant_cost, mapper_weight_cost, simulates_bold
from .gdi import UnsupportedOperation
from .glyph import Glyph, GlyphCache, RealizedFont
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
from .winfnt import FntFont, read_fonts

if TYPE_CHECKING:
    from .numeric import Linear, Number, Scale
    from .objects import FontRequest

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


def font_characters(codes, codepage, symbol=False):
    """Character -> one-based position in the range of a font's codes.

    Each byte code stands for its character; a double-byte page's lead bytes
    stand for none. Johab and UTF-8 convert the whole range as one string, and
    the codes past its end then stand for NUL: sorted before the others, they
    push each character of the first run onto an earlier character's code. A
    symbol font answers to its codes' ANSI characters and, from 0x20, to
    U+F000 plus the code.
    """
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


def height_cost(size, height):
    """What the mapper charges a strike of ``size`` pixels for a request of ``height``; HEIGHT_LIMIT rules it out."""
    return (height - size if size <= height else size - height + TALLER_PIXELS) * HEIGHT_COST


def _strike_cost(font, height, width, character, scaling):
    """GDI's mapper's cost of one strike and the factors it would scale by, or None to rule it out.

    The height never rules out a font named System, whoever made it.

    A strike under four sevenths of the request's height is scaled. Without a
    requested width the factor across is the one down, or for a strike
    digitized for non-square pixels the one that best restores their aspect.
    """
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
    cost += height_cost(size, height)
    if cost >= HEIGHT_LIMIT and font.face.lower() != b"system":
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

    outline, raster, vector = False, True, False
    # Its vertical face is a face of its own; see ``from_bytes``.
    vertical_face = turned = None
    # As ``FontFace`` has them, for a face without OpenType tables.
    whole_advances = False
    substituted_scripts = positioned_scripts = layout_scripts = frozenset()
    classes_glyphs = False
    bold_from = inf

    def __init__(self, fonts: Iterable[FntFont]) -> None:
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

    def shaper(self, script: str) -> None:
        """As ``FontFace`` has it, for a face without OpenType tables."""
        return None

    script_shaper = shaper

    @classmethod
    def from_bytes(cls, data: bytes) -> tuple[BitmapFontFace, ...]:
        """Every raster and vector face that Windows loads from a ``.fon`` module or ``.fnt`` file, in resource order.

        A raster face of an East Asian charset also loads as ``@`` and its name. Raises ``FormatError`` for a file that
        is damaged or holds no fonts.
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
    def from_path(cls, path: str | os.PathLike[str]) -> tuple[BitmapFontFace, ...]:
        """The faces of a file, as ``from_bytes`` gives them. ``OSError`` only for a file that cannot be read."""
        return cls.from_bytes(Path(path).read_bytes())

    def select(
        self,
        height: int,
        width: int | None = None,
        *,
        character: bool = False,
        scaling: bool = True,
        pitch_and_family: int = 0,
    ) -> tuple[FntFont, int, int] | None:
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

    def squared(self) -> BitmapFontFace | None:
        """The face with only its strikes for square pixels, or None."""
        fonts = tuple(font for font in self.strikes if font.horizontal_resolution == font.vertical_resolution)
        return self if len(fonts) == len(self.strikes) else type(self)(fonts) if fonts else None

    def cost(self, request: FontRequest, scale: Scale) -> int | None:
        """The mapper's cost of the face for a request: its best strike's, its slant's and its weight's; None if ruled out.

        A weight difference costs 73/256 of itself, 120 less where bold is
        simulated; a request naming no weight counts 19/128 of the
        difference from a regular one.
        """
        best = self._cheapest(*self._requested(request, scale))
        if best is None:
            return None
        slant = mapper_slant_cost(self.italic, bool(request.italic))
        if not request.weight:
            return best[0] + slant + (abs(self.weight - 400) * 19 >> 7)
        return best[0] + slant + mapper_weight_cost(self.weight, request.weight)

    def choose(self, request: FontRequest, scale: Scale) -> tuple[FntFont, int, int] | None:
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

    def realize(
        self,
        request: FontRequest,
        scale: Scale,
        *,
        missing_glyph: str = "notdef",
        advanced: bool | Linear = False,
        aspect: Number = 1,
        codepage: int | None = None,
    ) -> CodedGlyphs:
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
        bold = simulates_bold(self.weight, request.weight)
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


class CodedGlyphs(RealizedFont):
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

    def found_codes(self):
        """The byte code that draws each character for which ``finds`` holds: the default one's beyond the font's last."""
        found = dict.fromkeys(map(chr, (code for code, slot in self.cmap.items() if slot)))
        if self.scripted:
            self.language_pack_code(" ")
            found |= dict.fromkeys(self._language_pack_codes)
        codes = {character: self.character_code(character) for character in found if self.finds(character)}
        return {character: self.default_code if code is None else code for character, code in codes.items()}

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

    def breaks(self, character):
        """Whether justification widens a character: also one that the font lacks, if its space stands in for that."""
        if super().breaks(character):
            return True
        lacked = self.character_code(character) is None and not is_control(character)
        return lacked and self.default_code == self.character_code(chr(self.break_character))

    def is_break(self, index):
        """Whether a glyph index is the break character's."""
        return index - self.font.first_char + 1 == self.cmap.get(self.break_character)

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
        cmap = font_characters(font.codes, codepage, symbol)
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
