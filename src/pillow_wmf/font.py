"""Font faces: their bytes, what GDI reads from their tables, and their realization at a size."""

import os
from collections.abc import Callable, Mapping
from copy import copy
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import cached_property
from importlib.resources import files
from io import BytesIO
from math import ceil, inf
from pathlib import Path
from threading import Lock
from typing import TYPE_CHECKING

import freetype as ft

from .binary import FormatError
from .budget import recall
from .embolden import postscript_repeats
from .face_metrics import DesignMetrics, ScaledWidths, UprightMetrics, implied_codepages
from .font_family import FontNames, family_name, pitch_and_family
from .font_queries import answering
from .font_scaler import (
    OBLIQUE,
    bold_reach,
    default_em_height,
    driver_matrix,
    equal_scales,
    fix,
    leaned,
    postscript_cell,
    postscript_slant,
    stem_scales,
    strike_em,
    whole_em,
)
from .font_tables import (
    DerivedAdvances,
    DesignBoxes,
    Extents,
    LaterTables,
    NumberedFont,
    OpenedOutlines,
    OutlineBoxes,
    StandardStems,
    TrueTypeBoxes,
    font_number,
    italic_angle,
    post_header,
    reading_font,
)
from .font_variations import NamedStyle, named_styles, styled
from .font_weight import font_bold_from, simulates_bold
from .freetype_face import FREETYPE, MOST_PIXELS_PER_EM, Face, UnrealizedFont
from .gdi import UnsupportedOperation
from .mapping import fixed, rounded
from .numeric import Linear, Number, Scale, float32
from .opentype import script_tags
from .raster_font import RasterFont, Strike
from .shaping import ArabicShaper
from .smoothing import CLEARTYPE_ROWS
from .stem_hints import StemHints
from .strikes import lent_sizes, strike_sizes
from .symbol import WINDOWS_SYMBOL_BYTES
from .text_math import glyph_rotation
from .transformed_font import TransformedFont, device_box, fills_outlines, pixels_per_em
from .vertical_face import VERTICAL_CODEPAGES, TurnedExtents, TurnedGlyphs, vertical_feature

if TYPE_CHECKING:
    from .objects import FontRequest
    from .shaped_glyphs import ScriptShaper

# How much wider simulated bold makes the advances of PostScript outlines, in font units.
POSTSCRIPT_BOLD = 27
# The gasp flag that asks ClearType to smooth vertically too.
GASP_SYMMETRIC_SMOOTHING = 8
# The characters a face's cmap must map for GDI to place runs without
# advances by whole device advances: '"', 'M', 'd' and 'r'.
WHOLE_ADVANCE_CHARACTERS = (0x22, 0x4D, 0x64, 0x72)


@dataclass(frozen=True)
class _Size:
    """The em that a face is realized at, and how its glyphs are turned and styled there."""

    units_per_em: int
    # The em in pixels, and in the scaler's whole ones.
    height: Fraction
    width: Fraction
    whole: int
    # See ``FontFace.ink``.
    smoothing: str | None
    natural_widths: bool
    escapement: int
    bold: bool
    italic: bool
    # Too narrow a font has glyphs without ink.
    blank: bool
    # Whether the face's device metrics (VDMX) are left out.
    proportional: bool = False
    # Whether simulated bold makes the advances wider too; see ``FontFace.forces_bold``.
    widened: bool = False

    @cached_property
    def matrix(self) -> tuple:
        """Notional units to device pixels, at the exact em."""
        across, down = Fraction(self.width) / self.units_per_em, Fraction(self.height) / self.units_per_em
        if not self.escapement:
            return across, 0, 0, -down
        sine, cosine = (Fraction(value) for value in glyph_rotation(self.escapement))
        return cosine * across, -sine * down, -sine * across, -cosine * down

    @cached_property
    def fitted_matrix(self) -> tuple:
        """The matrix of a scale at the whole-pixel em: across too, where the em is square in the driver's 16.16."""
        if self.escapement:
            return self.matrix
        across, _, _, down = self.matrix
        whole = Fraction(self.whole) / self.units_per_em
        return whole if fix(across) == -fix(down) else across, 0, 0, -whole


class FontFace:
    """A pinned font face with its Windows metrics, not Pillow's metrics.

    TrueType, CFF and CFF2 outlines are accepted; FreeType rasterizes CFF
    glyphs. A variable font draws its default instance, or the named style
    whose number, from 1, the bits of ``index`` above the lowest 16 have. A
    font collection finds the ones of a default instance; see ``listed``.

    Windows loads no font without outlines, without an em or without a
    Windows cell (OS/2 usWinAscent and usWinDescent both zero, whatever the
    hhea table says); such data raises ``FormatError``, and the face is
    missing as it is on Windows. So does a file that is damaged or no
    font, and a font without a family name, by which text asks for it.
    Where OS/2 xAvgCharWidth is 0, Windows takes half the width of head's
    font-wide box, rounded down, as the average width. Where that is
    negative, Windows ignores a requested width. Where it is 0,
    GM_COMPATIBLE ignores one too, but GM_ADVANCED draws no text at all
    with one.

    Windows draws no text at all, not even its opaque cell, with a TrueType
    face whose font-wide box has no width (head xMax not past xMin; its
    height does not matter); see ``draws_text``. Text with a glyph that has
    more points or contours than maxp allows draws nothing; text without
    one draws.
    """

    data: bytes
    index: int
    family: str
    weight: int
    italic: bool
    units_per_em: int
    ascent: int
    descent: int
    average_width: int
    break_character: int
    cmap: dict[int, int]
    # The kind of face: a face of a ``.fon`` module is one of the others.
    outline, raster, vector = True, False, False
    # The glyphs that lie on their side, for a vertical face; see ``vertical_face``.
    turned: TurnedGlyphs | None = None
    # The weight from which GDI does not embolden the face.
    bold_from: float = inf
    # What has the face for each size, where the letters are lines that are always a pixel wide; see ``type1_lines``.
    lines = None

    def __init__(self, data: bytes, *, index: int = 0) -> None:
        self._varied = bytes(data), index
        self._read(*styled(*self._varied))

    def _read(self, data, index, style):
        self.data, self.index = data, index
        with reading_font(), NumberedFont(BytesIO(self.data), fontNumber=font_number(self.index)) as font:
            # CFF and CFF2 outlines are rasterized by FreeType like TrueType ones.
            outlines = next((tag for tag in ("glyf", "CFF ", "CFF2") if tag in font), None)
            if outlines is None:
                raise FormatError("Windows loads no font without TrueType or CFF outlines")
            self.weight = font["OS/2"].usWeightClass
            self.italic, self.bold = (bool(font["OS/2"].fsSelection & bit) for bit in (1, 32))
            self.styles = named_styles(font) if style is None else ()
            self.family = family_name(font, styled=bool(style or self.styles))
            if not self.family:
                raise FormatError("The font has no family name")
            self.names = FontNames.read(font, styled=bool(style or self.styles))
            self.full_name = self.names.full if style is None else f"{self.family} {style.name}"
            self.family_alias = self.names.alias if style is None else ""
            self.pitch_and_family = pitch_and_family(font)
            self.member = style.member(self.names) if style is not None else self.names.member()
            self.units_per_em = font["head"].unitsPerEm
            self.truetype = outlines == "glyf"
            self.variable = style is not None or "fvar" in font
            self.bold_from = font_bold_from(font)
            if style is not None:
                self.family, self.weight, self.italic = style.family(self.family), style.weight, style.italic
                self.bold, self.bold_from = style.weight > 400, style.bold_from(self.truetype)
            self.outline_cell = font["head"].yMax, -font["head"].yMin
            self.bounds = tuple(getattr(font["head"], name) for name in ("xMin", "yMin", "xMax", "yMax"))
            self.ascent = font["OS/2"].usWinAscent
            self.descent = font["OS/2"].usWinDescent
            self._styled_cell = self.ascent + self.descent if style is not None and self.truetype else 0
            if style is not None and self.truetype:
                self.ascent, self.descent = style.cell
            elif not self.truetype:
                # GDI makes the cell of PostScript outlines as high as the em, if it is less.
                self.ascent = max(self.ascent, font["head"].unitsPerEm - self.descent)
            if self.units_per_em <= 0:
                raise FormatError("Windows loads no font without an em")
            if not self.ascent + self.descent:
                raise FormatError("Windows loads no font without a cell")
            self.average_width = font["OS/2"].xAvgCharWidth or (self.bounds[2] - self.bounds[0]) // 2
            self.underline_metrics, _ = post_header(font)
            self.simulated_slant = OBLIQUE if self.truetype else postscript_slant(italic_angle(font))
            self.strikeout_metrics = font["OS/2"].yStrikeoutPosition, font["OS/2"].yStrikeoutSize
            # DirectWrite's metrics; ``ascent`` and ``descent`` are GDI's.
            self.design_metrics = DesignMetrics.read(font)
            first = font["OS/2"].usFirstCharIndex
            self.break_character = first + 2 if first <= 1 else first if first <= 0xFF else 32
            self.design_advances = {i: advance for i, (advance, _) in font["hmtx"].metrics.items()}
            # Glyphs with more points or contours than maxp allows; text with one draws nothing.
            self.overflowing = frozenset()
            self.composites = self.standard_stems = self.stem_hints = None
            # The instructions of TrueType outlines as ClearType text runs them; None without any.
            self.instructions = None
            if outlines == "glyf":
                boxes = TrueTypeBoxes(font)
                self.hinted = "fpgm" in font or boxes.instructed()
                self.composites = boxes.composites()
                if self.hinted:
                    self.instructions = boxes.programs(font, style.coordinates if style is not None else ())
                maxp = font["maxp"]
                if maxp.tableVersion >= 0x10000:
                    self.overflowing = boxes.exceeding(maxp.maxPoints, maxp.maxContours)
            else:
                opened = OpenedOutlines(self.data, self.index)
                boxes = OutlineBoxes(opened, self.family, outlines)
                self.standard_stems = StandardStems.read(font, outlines)
                self.stem_hints = StemHints(opened, self.units_per_em)
                self.leaned_spans = Extents(DesignBoxes(boxes, OBLIQUE), 0)
                # FreeType's own CFF engine draws horizontal glyphs at every quality.
                self.hinted = True
            # Black boxes along the baseline: the left side bearing to it plus the box width.
            # Black boxes across it: the box bottom and top.
            self.ink_spans, self.ink_heights = Extents(boxes, 0), Extents(boxes, 1)
            # The same as DirectWrite has them.
            self.design_spans, self.design_heights = self.ink_spans, self.ink_heights
            if not self.truetype:
                design = DesignBoxes(boxes)
                self.design_spans, self.design_heights = Extents(design, 0), Extents(design, 1)
            symbol_map = next(
                (table.cmap for table in font["cmap"].tables if table.platformID == 3 and table.platEncID == 0), None
            )
            self.symbol = symbol_map is not None
            if self.symbol:
                self.break_character |= 0xF000
            mapping = symbol_map if self.symbol else font.getBestCmap() or {}
            self.cmap = dict(mapping)
            self.lists_codepages = bool(font["OS/2"].version)
            if self.lists_codepages:
                self.codepages = font["OS/2"].ulCodePageRange1 | font["OS/2"].ulCodePageRange2 << 32
            else:
                self.codepages = implied_codepages(self.cmap)
            self.outline_table = outlines
            self.device_metrics = {}
            self.rounds_scales = "VDMX" in font
            self.strike_sizes = strike_sizes(font.getTableData("EBLC")) if "EBLC" in font else {}
            self.lent_sizes = lent_sizes(font.getTableData("EBSC")) if "EBSC" in font and self.strike_sizes else {}
            if "VDMX" in font:
                table = font["VDMX"]
                # RasterContext has square device pixels. These ratios describe
                # the device, not the logical mapping or requested font width.
                for ratio in table.ratRanges:
                    aspect = ratio["xRatio"], ratio["yStartRatio"], ratio["yEndRatio"]
                    if ratio["bCharSet"] == 1 and (
                        aspect == (0, 0, 0) or aspect[0] == 1 and aspect[1] <= 1 <= aspect[2]
                    ):
                        self.device_metrics = dict(sorted(table.groups[ratio["groupIndex"]].items()))
                        break
        self._shapers = {}
        # The named styles that have been made, by their numbers. Copies share them.
        self._designs = {}
        self._sizes = {}
        self._vertical = None
        self._lock = Lock()

    def listed(self) -> "tuple[FontFace | StyledFace, ...]":
        """The faces that Windows lists for the font. Of styles with one family, weight and slant GDI takes the first.

        A variable font has its named styles in place of the default design. That stays where its family would
        otherwise not be found at all.
        """
        styles = tuple(StyledFace(self, style) for style in self.styles)
        return styles if any(not style.suffix for style in self.styles) else (self, *styles)

    def design(self, number: int) -> "FontFace":
        """The font at the design of a named style, or its default one if that one cannot be used."""
        if number not in self._designs:
            try:
                face = FontFace(self.data, index=self.index | number << 16)
                with FREETYPE:
                    Face.outlines(face.data, face.index)  # It may not take a design whose default one it does.
            except (FormatError, UnsupportedOperation):
                face = self
            self._designs[number] = face
        return self._designs[number]

    @property
    def file(self) -> bytes:
        """The font's file, which has all designs of a variable font and all fonts of a collection."""
        return self._varied[0]

    @property
    def style_number(self) -> int:
        """The number of the named style of a variable font that this is, 0 for a default design."""
        return self._varied[1] >> 16

    @cached_property
    def default_design(self) -> "FontFace | None":
        """For a named style of a variable font, the font at its default design, which lists all of the styles."""
        data, index = self._varied
        return FontFace(data, index=font_number(index)) if index >> 16 and self.variable else None

    def in_line_with(self, other: "FontFace") -> "FontFace":
        """This face with the lines of another."""
        face = copy(self)
        face.design_metrics = other.design_metrics
        return face

    def drawn_through(self, matrix: Linear) -> "FontFace":
        """The face that has the outlines for a notional-to-device matrix: this one, unless they depend on it."""
        return self if self.lines is None else self.lines.at(self, matrix)

    def touching(self, matrix: Linear, samples: int) -> "FontFace":
        """The same for letters that have all samples, so many a pixel, that their outlines touch."""
        return self if self.lines is None else self.lines.touching(self, matrix, samples)

    def _drawn_by_gdi(self, matrix, smoothing) -> "FontFace":
        return self if self.lines is None else self.lines.for_gdi(self, matrix, smoothing)

    def emboldened(self, weight: int) -> bool:
        """Whether GDI emboldens the face for a request of a weight."""
        return simulates_bold(self.weight, weight, bold_from=self.bold_from)

    def forces_bold(self, matrix: Linear) -> bool:
        """Whether GDI repeats the pixels of letters as for simulated bold, although their advances stay, because a
        PostScript font asks for that and its standard stems take less than one and a half pixels."""
        if self.truetype or not self.standard_stems.bold:
            return False
        upright, level = (width or 0 for width in self.standard_stems.given[0])
        across, up = stem_scales(matrix, self.units_per_em)
        return 0 < max(upright * across, level * up) < 1.5

    @property
    def draws_text(self) -> bool:
        """Whether Windows draws any text with the face; see ``FontFace``."""
        return not self.truetype or self.bounds[2] > self.bounds[0]

    def check_outline(self, index: int) -> None:
        """Raise ``UnrealizedFont`` for a glyph with more points or contours than maxp allows; see ``FontFace``."""
        if index in self.overflowing:
            raise UnrealizedFont(f"Glyph {index} has more points or contours than maxp allows")

    def __getstate__(self):
        # Realized sizes hold FreeType handles; they are rebuilt on demand.
        return {key: value for key, value in vars(self).items() if key not in ("_sizes", "_vertical", "_lock")}

    def shaper(self, script: str) -> ArabicShaper | None:
        """The face's OpenType shaping of a joined script, read on first use; None where its GSUB table lacks it."""
        if script not in self._shapers:
            with self.tables() as font:
                self._shapers[script] = ArabicShaper.read(font, script)
        return self._shapers[script]

    def script_shaper(self, script: str) -> "ScriptShaper | None":
        """The face's OpenType layout of a script whose letters do not join, read on first use; None without any."""
        if script not in self._shapers:
            from .shaped_glyphs import ScriptShaper

            self._shapers[script] = ScriptShaper.for_item(self, script)
        return self._shapers[script]

    def tables(self) -> LaterTables:
        """The font file, to be used in a ``with`` statement, for tables that are read on first use."""
        return LaterTables(self.data, self.index, self.family)

    @cached_property
    def layout_scripts(self) -> frozenset[str]:
        """The OpenType scripts the face's GSUB and GPOS tables cover, read on first use."""
        with self.tables() as font:
            return script_tags(font, "GSUB") | script_tags(font, "GPOS")

    @cached_property
    def substituted_scripts(self) -> frozenset[str]:
        """The OpenType scripts GDI finds in the face's GSUB table, read on first use.

        It passes over a table whose only feature is the one for vertical text.
        """
        with self.tables() as font:
            features = getattr(font["GSUB"].table, "FeatureList", None) if "GSUB" in font else None
            if features and [record.FeatureTag for record in features.FeatureRecord] == ["vert"]:
                return frozenset()
            return script_tags(font, "GSUB")

    @cached_property
    def positioned_scripts(self) -> frozenset[str]:
        """The OpenType scripts the face's GPOS table covers, read on first use."""
        with self.tables() as font:
            return script_tags(font, "GPOS")

    @cached_property
    def classes_glyphs(self) -> bool:
        """Whether the face has a GDEF table, read on first use."""
        with self.tables() as font:
            return "GDEF" in font

    @cached_property
    def _gasp(self) -> tuple[dict[int, int], int | None]:
        with self.tables() as font:
            return (dict(font["gasp"].gaspRange), font["gasp"].version) if "gasp" in font else ({}, None)

    @property
    def grayscale_ranges(self) -> dict[int, int]:
        """The ``gasp`` flags up to each size in pixels per em, read on first use; empty without the table."""
        return self._gasp[0]

    @property
    def gasp_version(self) -> int | None:
        """The ``gasp`` table's version, read with its flags; None without the table."""
        return self._gasp[1]

    @property
    def whole_advances(self) -> bool:
        """Whether GDI places a run without advances by whole device advances from the precise reference point.

        It does when the cmap maps each of WHOLE_ADVANCE_CHARACTERS, a symbol
        face's through its 0xF000 page too, and otherwise places each glyph
        through the logical units its device offset rounds to.
        """
        return all(
            code in self.cmap or (self.symbol and code | 0xF000 in self.cmap) for code in WHOLE_ADVANCE_CHARACTERS
        )

    def smoothed_in_gray(self, pixels: int, *, bold: bool) -> bool:
        """Whether the ``gasp`` table asks to smooth the face in gray at a size in pixels per em. A font without one is
        smoothed at any size if it is ``bold``, else not at 9 to 17."""
        ranges = self.grayscale_ranges
        if not ranges:
            return bold or not 9 <= pixels <= 17
        return next((bool(flags & 2) for limit, flags in sorted(ranges.items()) if pixels <= limit), False)

    def ink(self, quality: int, pixels: int) -> tuple[str | None, bool]:
        """How GDI smooths the face, asked for ``quality`` at a size in pixels per em: None, "gray" or "cleartype",
        and whether its instructions then decide on every width.

        PostScript outlines are never drawn in ClearType: each quality but
        NONANTIALIASED_QUALITY smooths them in gray, at any size and whatever
        the gasp table says. Undefined qualities render as DEFAULT_QUALITY.
        """
        if quality == 3:
            return None, False
        if quality == 4 and self.truetype and not self.smoothed_in_gray(pixels, bold=self.bold and not self.italic):
            return None, False
        if quality == 4 or not self.truetype:
            return "gray", False
        return "cleartype", quality == 6 and self.hinted

    def cleartype_rows(self, pixels: int) -> int:
        """How many rows of samples a pixel GDI takes of ClearType ink at an em of ``pixels``: 5, smoothing it
        vertically, or 1 (see ``smoothing``).

        It takes one where the gasp table, of version 1 or more, does not ask
        for symmetric smoothing at the size, and five otherwise. Strikes of the
        face at the size change nothing. At 20 pixels or fewer the driver also
        keeps whole rows for a face of bitmaps alone (EBLC without glyf), whose
        ink never comes from outlines here.
        """
        ranges = self.grayscale_ranges
        if not ranges or not self.gasp_version:
            return CLEARTYPE_ROWS
        symmetric = next(
            (flags & GASP_SYMMETRIC_SMOOTHING for limit, flags in sorted(ranges.items()) if pixels <= limit), 0
        )
        return CLEARTYPE_ROWS if symmetric else 1

    @cached_property
    def scaled_widths(self) -> "ScaledWidths":
        """What the font says about its advances in whole pixels, read on first use."""
        with self.tables() as font:
            return ScaledWidths.read(font)

    def answered(self, *, stretched: bool, **kind: str | bool | None) -> bytes | None:
        """The face with Windows' answers about the rasterizer, or None if it does not ask; see ``answering``.

        Glyphs are stretched if their scales across and down differ.
        """
        if not hasattr(self, "_answered"):
            self._answered = {}
        key = stretched, *sorted(kind.items())
        if key not in self._answered:
            try:
                with reading_font():
                    data = answering(self.data, self.index, stretched=stretched, **kind) if self.hinted else None
            except FormatError:
                data = None
            self._answered[key] = data
        return self._answered[key]

    @property
    def programs(self) -> Callable[..., bytes | None] | None:
        """``answered`` for glyphs that instructions fit after ``TransformedFont`` scales them; None without any."""
        return self.answered if self.hinted and self.truetype else None

    def advances(self, *, bold: bool = False) -> Mapping[int, int]:
        """The notional advances, which simulated bold of PostScript outlines makes wider, whatever the em has."""
        return self._bold_advances if bold and not self.truetype else self.design_advances

    @cached_property
    def _bold_advances(self):
        return DerivedAdvances(self.design_advances, self._bold_advance)

    @staticmethod
    def _bold_advance(index, advance):
        return advance and advance + POSTSCRIPT_BOLD

    @property
    def vertical_face(self) -> "FontFace | None":
        """The face that Windows offers under the family's name with an @ before it, made on first use; None where
        the font lists none of the code pages of East Asia or is too old to list any, or where its outlines are
        PostScript and it has no ``vrt2``."""
        if self.turned is not None:
            return self
        if not self._has_vertical_face:
            return None
        with self._lock:
            if self._vertical is None:
                face = copy(self)
                face.family = f"@{self.family}"
                face.turned = TurnedGlyphs(self)
                face.cmap = face.turned.cmap
                if not self.truetype:
                    face.ascent, face.descent = face.turned.em
                face.design_advances = DerivedAdvances(self.design_advances, face.turned.advance)
                vars(face).pop("_bold_advances", None)  # Those of the level face.
                face.ink_spans, face.ink_heights = (TurnedExtents(face.turned, axis) for axis in (0, 1))
                face.design_spans, face.design_heights = face.ink_spans, face.ink_heights
                self._vertical = face
            return self._vertical

    @cached_property
    def _has_vertical_face(self):
        if not self.lists_codepages or not self.codepages & VERTICAL_CODEPAGES:
            return False
        if self.truetype:
            return True
        with self.tables() as font:
            return vertical_feature(font, postscript=True) is not None

    @cached_property
    def upright_metrics(self) -> UprightMetrics:
        """DirectWrite's metrics for upright glyphs in vertical text, read on first use."""
        with self.tables() as font:
            return UprightMetrics.read(font)

    def __setstate__(self, state):
        vars(self).update(state)
        self._sizes = {}
        self._vertical = None
        self._lock = Lock()

    @classmethod
    def from_path(cls, path: str | os.PathLike[str], *, index: int = 0) -> "FontFace":
        """The face in a file, or the one at ``index`` of a font collection.

        Raises ``FormatError`` for a font that ``FontFace`` refuses, and ``OSError`` only for a file that cannot be read.
        """
        return cls(Path(path).read_bytes(), index=index)

    @classmethod
    def bundled_wingdings(cls) -> "FontFace":
        """Load the prebuilt Unicode Wingdings fallback; selection stays explicit."""
        return cls(files("pillow_wmf").joinpath("fonts", "PillowWMFWingdingsFallback.ttf").read_bytes())

    @classmethod
    def bundled_symbol(cls) -> "FontFace":
        """Wine's Symbol face with the measures of Windows' one, retaining its legacy symbol cmap."""
        face = cls(files("pillow_wmf").joinpath("fonts", "symbol", "PillowWMFSymbol.ttf").read_bytes())
        face.cmap = {0xF000 | byte: face.cmap[0xF000 | byte] for byte in WINDOWS_SYMBOL_BYTES}
        return face

    @classmethod
    def bundled_sans(cls) -> "FontFace":
        """The unmodified Liberation Sans, metric-compatible with Arial."""
        return cls(files("pillow_wmf").joinpath("fonts", "liberation", "LiberationSans-Regular.ttf").read_bytes())

    def breaks(self, character: str) -> bool:
        """Whether justification widens a character."""
        return ord(character) == self.break_character

    def realize(
        self,
        request: "FontRequest",
        scale: Scale,
        *,
        missing_glyph: str = "notdef",
        advanced: bool = False,
        aspect: Number = 1,
        reflect: tuple[int, int] | None = None,
    ) -> RasterFont:
        """Classic compatible-mode realization; natural width follows height.

        In GM_ADVANCED the world transform stretches the glyphs: a natural
        width follows the horizontal scale and the height the vertical one,
        the width also multiplied by ``aspect`` (a metafile text record's
        font transform). ``reflect`` holds the signs that the caller gives
        the glyphs: those it turns upside down have no size from a VDMX table
        where they are asked for by the height of their cell.
        """
        proportional = bool(reflect) and reflect[1] < 0 and request.height > 0
        key = "size", self, request, scale, advanced, aspect, proportional
        size = recall(key, lambda: self._requested(request, scale, advanced, aspect, proportional), lambda size: 1)
        return self._of_size(size, missing_glyph, bool(request.underline), bool(request.strikeout))

    def _requested(self, request, scale, advanced, aspect, proportional) -> _Size:
        """The size and style that ``realize`` gives a request."""
        sx, sy = scale
        height = self.em_height(request.height, sy) if request.height else default_em_height(0, sy) * abs(sy)
        whole, device_scale = None, 1
        if request.height > 0 and self.rounds_scales and not (proportional or request.escapement % 3600):
            whole, listed = self.em_for_cell(max(1, rounded(request.height * sy)))
            if listed:
                device_scale = Fraction(whole * (self.ascent + self.descent), self.units_per_em) / (request.height * sy)
                height = whole
        if self.average_width <= 0 or not advanced and self.ignores_width(request, scale):
            request = replace(request, width=0)
        width = (
            abs(request.width) * sx * Fraction(self.units_per_em, self.average_width) * device_scale
            if request.width
            else None
        )
        if advanced and not request.width and (abs(sx) != abs(sy) or aspect != 1):
            width = height * Fraction(abs(sx)) / Fraction(abs(sy)) * Fraction(aspect)
        size = self._sized(
            height,
            whole,
            width,
            request.quality,
            request.escapement,
            self.emboldened(request.weight),
            bool(request.italic) and not self.italic,
        )
        return replace(size, proportional=proportional)

    def ignores_width(self, request: "FontRequest", scale: Scale) -> bool:
        """Whether GM_COMPATIBLE drops the requested width and lets it follow the height.

        It does where the average character, as wide as the height makes it,
        rounds to no device pixels, or is 256 times narrower than requested, or more.
        Both graphics modes drop it where the average width is not positive; see ``FontFace``.
        """
        sx, sy = scale
        height = abs(request.height or default_em_height(0, sy))
        units = self.cell_height if request.height > 0 else self.units_per_em
        natural = rounded(Fraction(height) * abs(Fraction(sy)) * self.average_width / units)
        return natural < 1 or natural <= rounded(abs(Fraction(sx) * request.width)) // 256

    def _transformed(self, size, matrix, **options):
        """The face through a notional-to-device matrix, in the styles of ``size``."""
        return TransformedFont(
            self.data,
            self.index,
            matrix,
            self.units_per_em,
            self.ascent,
            self.descent,
            self.advances(bold=size.widened),
            oblique=size.italic,
            embolden=size.bold,
            blank=size.blank,
            composites=self.composites,
            postscript=not self.truetype,
            standard_stems=self.standard_stems,
            stem_hints=self.stem_hints,
            simulated_slant=self.simulated_slant,
            turned=self.turned,
            whole_pixels=self.scaled_widths.whole_pixels,
            **options,
        )

    def fills_outlines(self, matrix: Linear, smoothing: str | None) -> bool:
        """Whether GDI fills the glyphs as outlines. A font with PostScript outlines counts its Windows cell, where that
        is larger than its box."""
        left, bottom, right, top = self.bounds
        if not self.truetype:
            bottom, top = min(bottom, -self.descent), max(top, self.ascent)
        return fills_outlines(device_box((left, bottom, right, top), matrix), smoothing)

    def _outlines(self, size, *, forced=False):
        """The font as filled outlines, at sizes where GDI makes no glyph bitmaps, or ``forced``; otherwise None.

        Turned text comes from it too, as bitmaps, and so does upright smoothed text in simulated bold and italic: the
        driver slants the outline through its matrix, as it turns one, and smears the samples as upright (see
        ``sampled_bold``).
        """
        outlined = forced or self.fills_outlines(size.matrix, size.smoothing)
        styled = size.bold and size.italic and size.smoothing and not self.hinted
        if not (outlined or size.escapement or styled):
            return None
        return self._scanned(size, outlined=outlined)

    def _scanned(self, size, *, outlined=False):
        """The font through its exact matrix, as bitmaps or as ``outlined`` glyphs."""
        quarter = size.escapement % 1800 == 900
        return self._transformed(
            size,
            size.matrix,
            smoothing=size.smoothing,
            ink_spans=self.ink_spans,
            ink_heights=self.ink_heights,
            bounds=self._bitmap_bounds(quarter),
            outlined=outlined,
            compatible_widths=not size.natural_widths,
            programs=self.programs,
            instructions=self.instructions,
            cleartype_rows=self.cleartype_rows(size.whole),
        )

    def _bitmap_bounds(self, quarter):
        """The box that bounds the bitmaps of a run, turned by a ``quarter`` or not."""
        if self._typographic:
            # Glyphs on their side have an em of room at least, from the box's start.
            left, bottom, right, top = self.bounds
            return left, bottom, max(right, left + self.units_per_em), top
        if not quarter:
            return self.bounds
        return self.bounds[0], -self.descent, self.bounds[2], self.ascent  # The Windows cell.

    def strike(self, matrix: Linear, *, smoothing: str | None, italic: bool, bold: bool = False) -> Strike | None:
        """The strike drawn through ``matrix``, a notional-to-device matrix as ``TransformedFont`` has it, where it
        turns glyphs by quarter turns at most without reflecting them, and text is not smoothed and without simulated
        italic; see ``strikes``. Otherwise, or without one, None.

        The em is in whole pixels each way: a font scaled a little unequally,
        as a metafile's text records may scale it, still draws the strike of
        the em both round to. Simulated ``bold`` looks the strike up at the em
        it leaves (see ``strikes``).
        """
        if not self.strike_sizes or smoothing or italic:
            return None
        a, b, c, d = (Fraction(value) for value in matrix)
        if (a or d) and (b or c) or a * d - b * c >= 0:
            return None
        units = self.units_per_em
        across, down = whole_em(abs(a or c) * units, units), whole_em(abs(b or d) * units, units)
        reach = (1, 0)
        if bold:
            if (ems := strike_em(matrix, units, embolden=True)) is None:
                return None
            across, down = ems
            reach = bold_reach(matrix, units)
        source = (across, down) if (across, down) in self.strike_sizes else self.lent_sizes.get((across, down))
        if source not in self.strike_sizes:
            return None
        scale = (Fraction(across, source[0]), Fraction(down, source[1]))
        unit = tuple((value > 0) - (value < 0) for value in (a, b, c, d))
        vertical = self._per_unit(down)
        cell = self.device_metrics.get(down, (rounded(self.ascent * vertical), -rounded(self.descent * vertical)))
        return Strike(
            self.data,
            self.index,
            self.strike_sizes[source],
            scale=scale,
            unit=unit,
            cell=(cell[0], -cell[1]),
            reach=reach,
        )

    def _per_unit(self, pixels) -> Fraction:
        """Pixels per design unit as the font driver holds them, in 16.16."""
        return Fraction(round(Fraction(pixels) * 65536 / self.units_per_em), 65536)

    def _scales(self, size) -> tuple[Fraction, Fraction]:
        """Pixels per design unit across and down.

        For a font with a VDMX table the driver makes the em a whole number of
        pixels high and keeps the proportions. But scales so close that the
        average character is as wide with either become equal.
        """
        across, down = self._per_unit(size.width), self._per_unit(size.height)
        if not self.rounds_scales or size.proportional:
            return across, down
        whole = self._per_unit(size.whole)
        if not whole or equal_scales(across, down, whole, self.average_width, rounded):
            return whole, whole
        return Fraction(round(across * whole / down * 65536), 65536), whole

    @property
    def cell_height(self) -> int:
        """The font units that a requested cell is high: the style's own, though text is placed by the default design's."""
        return self._styled_cell if self._styled_cell > 0 else self.ascent + self.descent

    def em_height(self, height: Number, scale: Number = 1) -> Number:
        """The em of a font of a requested height at a scale: a positive one is of the cell, a negative one of the em."""
        em = abs(height) * scale
        if height > 0:
            em = Fraction(int(em * Fraction(self.units_per_em, self.cell_height) * 65536), 65536)
        return em

    def em_for_cell(self, pixels: int) -> tuple[int, bool]:
        """The whole-pixel em of an upright cell in a font with a VDMX table, and whether the table lists it.

        It is the first em whose cell is as high, or else the last before a
        higher cell. Where the table skips the em that the font's proportions
        give, rounded, it is that one, and the cell follows from them as well.
        So it is below the table, down from an em whose listed cell is too high.
        Turned text never looks there.
        """
        whole = ceil(Fraction((2 * pixels + 1) * self.units_per_em, 2 * self.cell_height)) - 1
        cells = {em: ascent - bottom for em, (ascent, bottom) in self.device_metrics.items()}
        previous = None
        for em, cell in cells.items():
            if cell == pixels:
                return em, True
            if cell > pixels:
                if previous == em - 1 and whole in cells:
                    return previous, True
                break
            previous = em
        while cells.get(whole, 0) > pixels:
            whole -= 1
        # The driver realizes no em shorter than 2 pixels.
        return max(2, whole), False

    def at_size(
        self,
        size: Number,
        *,
        whole: int | None = None,
        width: Number | None = None,
        quality: int = 3,
        missing_glyph: str = "notdef",
        escapement: int = 0,
        synthetic_bold: bool = False,
        synthetic_italic: bool = False,
        underline: bool = False,
        strikeout: bool = False,
    ) -> RasterFont:
        size = self._sized(size, whole, width, quality, escapement, synthetic_bold, synthetic_italic)
        return self._of_size(size, missing_glyph, underline, strikeout)

    def _sized(self, size, whole, width, quality, escapement, synthetic_bold, synthetic_italic) -> _Size:
        """An em of ``width`` by ``size`` pixels as the driver realizes it, with its style."""
        # Draft and proof only matter to the choice of a bitmap strike. Outlines
        # are smoothed as by default at both.
        if quality not in range(256):
            raise ValueError("Font quality is a byte")
        if size <= 0:
            raise ValueError("Font pixel size must be positive")
        units = self.units_per_em
        width = size if width is None else width
        (across, _, _, down), enlargement, blank = driver_matrix(
            (Fraction(width) / units, 0, 0, -Fraction(size) / units), units, postscript=not self.truetype
        )
        if enlargement != 1:
            size, width, whole = -down * units, across * units, None
        whole = whole_em(size, units) if whole is None else whole
        ink = self.ink(quality, whole)
        size = _Size(units, size, width, whole, *ink, escapement % 3600, synthetic_bold, synthetic_italic, blank)
        forced = self.forces_bold(size.matrix)
        return replace(size, bold=synthetic_bold or forced, widened=synthetic_bold and not forced)

    def _of_size(self, size, missing_glyph, underline, strikeout):
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        key = size, missing_glyph, underline, strikeout
        return self._kept(key, lambda: self._drawn_by_gdi(size.matrix, size.smoothing)._realized(*key))

    def through(
        self,
        matrix: Linear,
        *,
        quality: int = 3,
        advance_matrix: Linear | None = None,
        unit_matrix: Linear | None = None,
        reversed_escapement: bool = False,
        synthetic_bold: bool = False,
        synthetic_italic: bool = False,
        blank: bool = False,
        proportional: bool = False,
    ) -> TransformedFont:
        """The face through a notional-to-device matrix: see ``TransformedFont`` for the arguments.

        A ``proportional`` font leaves the face's device metrics (VDMX) out.

        Whoever asks for the same font gets the same object, so all that sets
        two apart has to be an argument here, or belong to the face.
        """
        down = pixels_per_em(matrix[1], matrix[3], self.units_per_em)
        smoothing, natural_widths = self.ink(quality, down)
        upright, quarter = not (matrix[1] or matrix[2]), not (matrix[0] or matrix[3])

        def realized():
            face = self._drawn_by_gdi(matrix, smoothing)
            forced = face.forces_bold(leaned(matrix, face.simulated_slant * synthetic_italic))
            turned, ink_spans, advances = face.turned, face.ink_spans, face.advances(bold=synthetic_bold and not forced)
            if turned is not None and face.truetype and not (upright or quarter):
                turned = turned.slanted
                ink_spans = TurnedExtents(turned, 0)
                advances = DerivedAdvances(turned.level.design_advances, turned.advance)
            return TransformedFont(
                face.data,
                face.index,
                matrix,
                face.units_per_em,
                # Vertical alignment takes the Windows cell along the device axes,
                # and the font-wide outline bounds off them.
                *((face.ascent, face.descent) if upright or quarter or not face.truetype else face.outline_cell),
                advances,
                smoothing=smoothing,
                ink_spans=ink_spans,
                ink_heights=face.ink_heights,
                advance_matrix=advance_matrix,
                unit_matrix=unit_matrix,
                reversed_escapement=reversed_escapement,
                oblique=synthetic_italic,
                embolden=synthetic_bold or forced,
                blank=blank,
                bounds=face._bitmap_bounds(quarter),
                outlined=face.fills_outlines(matrix, smoothing),
                device_metrics=face.device_metrics if face.rounds_scales and not proportional else None,
                average_width=face.average_width,
                composites=face.composites,
                postscript=not face.truetype,
                standard_stems=face.standard_stems,
                stem_hints=face.stem_hints,
                simulated_slant=face.simulated_slant,
                turned=turned,
                strike=face.strike(matrix, smoothing=smoothing, italic=synthetic_italic, bold=synthetic_bold),
                cleartype_rows=face.cleartype_rows(down),
                whole_pixels=face.scaled_widths.whole_pixels,
                compatible_widths=not natural_widths,
                programs=face.programs,
                instructions=face.instructions,
            )

        styles = synthetic_bold, synthetic_italic, blank, natural_widths, proportional
        return self._kept((matrix, smoothing, advance_matrix, unit_matrix, reversed_escapement, *styles), realized)

    def _kept(self, key, realize):
        """The font realized before for ``key``, or a new one."""
        with self._lock:
            font = self._sizes.pop(key, None)
            if font is None:
                # Bound the cache independently of the number of WMF font objects.
                if len(self._sizes) >= 32:
                    self._sizes.pop(next(iter(self._sizes)))
                font = realize()
            # Least recently used: a hit moves the size to the end of eviction.
            self._sizes[key] = font
            return font

    def _realized(self, size, missing_glyph, underline, strikeout):
        units, whole = self.units_per_em, size.whole
        across, down = self._scales(size)
        stretched = across != down
        slant = self.simulated_slant
        if stretched and not self.truetype:
            # Glyphs with PostScript outlines lean before they are stretched.
            slant = round(slant * across / down)
        # Only TrueType programs make the em a whole number of pixels.
        mask_height = whole if self.truetype else down * units
        mask_width = across * units if stretched else mask_height
        outlines = self._outlines(size)
        if outlines is None and max(mask_width, whole) > MOST_PIXELS_PER_EM:
            # Bitmaps at an em FreeType holds no size for: Windows drew a face whose box has no height
            # there as it drew one whose box holds its glyphs, which fills their outlines.
            outlines = self._outlines(size, forced=True)
        cleartype_rows = self.cleartype_rows(whole)
        try:
            answered = self.answered(
                # ``instructions`` fit letters for ClearType.
                stretched=stretched,
                smoothing=None if size.smoothing == "cleartype" else size.smoothing,
            )
            with FREETYPE:
                font = Face.outlines(self.data, index=self.index) if answered is None else Face.outlines(answered)
            # Glyph IDs come from the selected cmap; FreeType only rasterizes.
            if outlines is None:
                font.set_char_size(max(1, int(mask_width * 64)), max(1, int(mask_height * 64)), 72, 72)
                # FreeType makes a narrower em a pixel wide.
                if min(mask_width, mask_height) >= 1 and not self.truetype:
                    font.scale(int(across * 0x400000), int(down * 0x400000))
                elif stretched and mask_width >= 1:
                    font.scale_across(int(across * 0x400000))
        except (ft.FT_Exception, UnsupportedOperation) as error:
            raise UnsupportedOperation(
                f"Cannot realize font {self.family!r} at {size.height} pixels: {error}"
            ) from error
        ascent, descent = self._cell(size)
        fitted = (
            (across, 0, 0, -down)
            if self.rounds_scales and not (size.escapement or size.proportional)
            else size.fitted_matrix
        )
        scan_masks = plain_masks = turned_masks = strike = None
        if not size.escapement:
            if not size.smoothing and not self.hinted:
                scan_masks = self._transformed(size, fitted)
            if stretched and answered is not None:
                plain_masks = self._transformed(size, fitted)
            if outlines is None:
                strike = self.strike(size.matrix, smoothing=size.smoothing, italic=size.italic, bold=size.bold)
                if self.turned is not None:
                    turned_masks = self._scanned(size)
        plain_width = font.size.x_ppem if stretched and self.scaled_widths.whole_pixels else mask_width
        return RasterFont(
            font,
            ascent,
            descent,
            self.hinted,
            self.advances(bold=size.widened),
            float32(size.width / units),
            size.smoothing,
            self.break_character,
            self.cmap,
            self.symbol,
            missing_glyph,
            natural_widths=size.natural_widths,
            em_width=size.width,
            advance_fixed=across,
            scaled_widths=self.scaled_widths if self.hinted and self.truetype else None,
            square_em=0 if stretched else whole,
            pixels_per_em=whole,
            cleartype_rows=cleartype_rows,
            escapement=size.escapement,
            background_cell=self._background_cell(size, (ascent, descent)),
            alignment_cell=self._alignment_cell(size),
            synthetic_bold=size.bold,
            synthetic_italic=size.italic,
            slant=slant,
            postscript=not self.truetype,
            standard_stems=self.standard_stems,
            stem_hints=self.stem_hints,
            scan_masks=scan_masks,
            plain_masks=plain_masks,
            plain_scale=tuple(64 * float(pixels) / units for pixels in (plain_width, whole)),
            blank=size.blank,
            composites=self.composites,
            instructions=self.instructions,
            strike=strike,
            outlines=outlines,
            turned_masks=turned_masks,
            ink_window=self._ink_window(size, mask_width),
            gray_window=self._gray_window(across, size),
            overflowing=self.overflowing,
            # The same scaler as the glyphs'.
            path_outlines=outlines or self._transformed(size, fitted),
            decorations=self._rules(size, underline, strikeout),
        )

    @property
    def _typographic(self) -> bool:
        """Whether this is a vertical face of PostScript outlines, whose cell is measured from its em and its box."""
        return self.turned is not None and not self.truetype

    def _cell(self, size):
        """The font's ascent and descent in pixels."""
        vertical = self._per_unit(size.height)
        cell = rounded(self.ascent * vertical), -rounded(self.descent * vertical)
        if not self.truetype:
            return postscript_cell(self.ascent, self.descent, self.units_per_em, 0, size.height)
        ascent, bottom = cell if size.proportional else self.device_metrics.get(size.whole, cell)
        return ascent, -bottom

    def _background_cell(self, size, cell):
        """The reach of an opaque run above and below its baseline."""
        if size.escapement % 1800 != 900 or not self.truetype:
            return cell
        # A quarter turn is a general transform, which bounds the Windows cell with an em/64 safety margin.
        margin, scale = self.units_per_em // 64, float32(size.height / self.units_per_em)
        return tuple(
            ceil(Fraction(fixed(float32((units + margin) * scale)), 16)) for units in (self.ascent, self.descent)
        )

    def _alignment_cell(self, size):
        """The ascent and descent that align a run turned by a quarter; None for others, which take the cell's.

        A quarter turn is a general transform to the driver: it widens the
        cell by 1/64 em each way, rounded out to pixels.
        """
        if size.escapement % 1800 != 900 or not self.truetype:
            return None
        scale, margin = float32(float32(float(size.height) / self.units_per_em) * 16), self.units_per_em >> 6
        return tuple(
            (int(float32(float32(units + margin) * scale) + 0.5) + 15) >> 4 for units in (self.ascent, self.descent)
        )

    def _ink_window(self, size, width):
        """The columns that upright glyphs keep at an em of ``width`` pixels, and how far beyond them one may reach.

        The driver sizes the bitmap from head's box in 28.4 pixels, with two
        columns more on the left and one on the right; a glyph reaching more
        than a quarter of it, or 10 pixels, past is lost.
        """
        if size.escapement or size.italic or not self.truetype:
            return None
        left, right = (rounded(Fraction(units * width * 16, self.units_per_em)) for units in self.bounds[::2])
        start, end = (left >> 4) - 2, ((right + 15) >> 4) + 1
        bold = max(0, 2 * size.whole - 1) // 100 + 1 if size.bold else 0
        return start, end, max(10, ((end - start + bold + 7) & ~7) >> 2)

    def _gray_window(self, across, size):
        """The columns that glyphs of upright PostScript outlines keep: whole pixels nearest to head's box, as high as
        the cell where simulated italic slants it, and those that simulated bold repeats."""
        if self.truetype:
            return None
        lean = Fraction(self.simulated_slant * bool(size.italic), 0x10000)
        bold = postscript_repeats(size.whole) if size.bold else 0
        left, right = (rounded(units * across) for units in self.bounds[::2])
        ascent, descent = self._cell(size)
        first, last = sorted((-lean * descent, lean * ascent))
        return rounded(left + first), rounded(right + last) + bold, inf

    def _rules(self, size, underline, strikeout):
        """The position and thickness, in pixels, of each rule text is drawn with."""
        # Axis-aligned rules have a one-pixel minimum. An oblique rule is a filled contour:
        # a thickness that realizes to zero remains degenerate and paints nothing. A font with PostScript outlines
        # that gives no thickness has no rule at all.
        least = int(size.escapement % 900 == 0)
        whole = int if self._typographic else rounded
        rules = [self.underline_metrics] * bool(underline) + [self.strikeout_metrics] * bool(strikeout)
        scale = self._per_unit(size.height)
        return tuple(
            (rounded(position * scale), max(least, whole(thickness * scale)))
            for position, thickness in rules
            if thickness or self.truetype
        )


class StyledFace:
    """A named style of a variable font, which takes making only once it is asked for."""

    outline, raster, vector = True, False, False

    def __init__(self, font: FontFace, style: NamedStyle):
        self.family, self.weight, self.italic = style.family(font.family), style.weight, style.italic
        self.full_name, self.family_alias = f"{font.family} {style.name}", ""
        self.pitch_and_family = font.pitch_and_family
        self.truetype, self.member = font.truetype, style.member(font.names)
        self.bold_from = style.bold_from(font.truetype)
        self._font, self._number, self.style = font, style.number, style
        self._lock = Lock()

    @cached_property
    def _made(self) -> FontFace:
        face = copy(self._font.design(self._number))
        face.family, face.weight, face.italic = self.family, self.weight, self.italic
        face.bold_from = self.bold_from
        return face

    @property
    def face(self) -> FontFace:
        with self._lock:
            return self._made

    @property
    def vertical_face(self) -> FontFace | None:
        return self._font.vertical_face and self.face.vertical_face

    def __getstate__(self):
        return {key: value for key, value in vars(self).items() if key != "_lock"}

    def __setstate__(self, state):
        vars(self).update(state)
        self._lock = Lock()
