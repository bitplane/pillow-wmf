"""The text of ``DrawDriverString`` and of ``DrawString`` alike: its face, its glyphs in their places, and their pixels."""

from collections.abc import Callable, Container, Sequence
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from math import cos, floor, isfinite, pi, sin, sqrt

from ..budget import charge_bitmap_work, charge_painting
from ..font import FontFace
from ..font_scaler import OBLIQUE, fix
from ..glyph import Glyph
from ..numeric import float32
from ..objects import FontRequest
from ..shaped_glyphs import Shaping
from ..text import OUT_TT_ONLY_PRECIS, FontCollection
from . import aliased
from .antialias import EIGHT_BY_FOUR
from .areas import Area
from .constants import PER_INCH, FontStyle, TextRenderingHint
from .glyphs import (
    CompatibleMeasures,
    GlyphSource,
    Linear,
    Realization,
    Smoothing,
    compatible_advances,
    design_advance,
    design_outline,
    raster_em,
    realize,
    sideways,
    upright_cell,
)
from .inks import PatternInk, SolidInk
from .objects import Font
from .outline import Outline
from .single import Matrix, PointF, add, divide, f32, sub
from .text_layers import (
    DEFAULT_CONTRAST,
    HIGHEST_CONTRAST,
    Layer,
    glyph_box,
    limited_contrast,
    mask_layers,
    merged_glyphs,
    misread,
    pattern_layer,
)

NO_GLYPH = 0xFFFF
# What GDI+ takes for a family that is not installed, in this order.
GENERIC_FAMILIES = ("Microsoft Sans Serif", "Arial", "Tahoma")
LIGHT = 350  # The least weight of a font that DirectWrite makes a bold one of.
MEDIUM = 500  # The greatest weight of a font that is not one of the bold ones of its family.
HEAVY = 550  # The greatest weight of a font that DirectWrite makes a bold one of.
REACH = 2**30  # Pixels from the origin within which anything is drawn.
SOURCES = 16  # Realized sizes that stay in memory.
DESIGNS = 64  # The same for outlines, of which most faces have one for all sizes.
GLYPH_WORK = 1000  # Of a glyph in its place.


@dataclass(frozen=True)
class TextMode:
    """The state of a ``Graphics`` that is for text alone."""

    hint: int = TextRenderingHint.SYSTEM_DEFAULT
    contrast: int = DEFAULT_CONTRAST

    @property
    def smoothing(self) -> Smoothing:
        match self.hint:
            case TextRenderingHint.SYSTEM_DEFAULT | TextRenderingHint.CLEAR_TYPE_GRID_FIT:
                return Smoothing.CLEAR_TYPE  # Windows comes with ClearType turned on.
            case TextRenderingHint.ANTIALIAS_GRID_FIT | TextRenderingHint.ANTIALIAS:
                return Smoothing.GRAY
        return Smoothing.NONE

    def with_contrast(self, contrast: int) -> "TextMode":
        """``SetTextContrast`` refuses a contrast above 12, and keeps the one before."""
        return replace(self, contrast=contrast) if contrast <= HIGHEST_CONTRAST else self

    @property
    def smooth(self) -> bool:
        return self.smoothing is not Smoothing.NONE

    @property
    def fitted(self) -> bool:
        """Whether advances are whole pixels."""
        return self.hint not in (TextRenderingHint.SINGLE_BIT_PER_PIXEL, TextRenderingHint.ANTIALIAS)


def font_scale(unit: int, dpi: float, page: float = 1.0) -> float:
    """World units to one unit of a font. ``page`` is the pixels to a page unit, across."""
    per_inch = PER_INCH.get(unit)
    if per_inch is None:
        return 1.0
    return divide(dpi if per_inch == 1 else divide(dpi, per_inch), page)


def resolve(fonts: FontCollection, font: Font) -> tuple[FontRequest, FontFace]:
    """The face for a font object. A family that is missing gives way to the generic one, whatever it is.

    Where the collection has none of these, a bundled face stands in, and the substitution is reported.
    """
    request = FontRequest(
        weight=700 if font.style & FontStyle.BOLD else 400,
        italic=bool(font.style & FontStyle.ITALIC),
        charset=1,
        out_precision=OUT_TT_ONLY_PRECIS,
        # GDI+ cuts a name off here.
        face_name=font.family.split("\0", 1)[0][:31],
    )
    for family in (request.face_name, *GENERIC_FAMILIES):
        face = fonts.supplied_face(replace(request, face_name=family))
        # The vertical faces are GDI's: to GDI+ their names are those of missing families.
        if face and face.outline and face.turned is None:
            face = fonts.slanted_alike(face, replace(request, face_name=family))
            bold = request.weight > MEDIUM
            face = _of_one_name(fonts, face, bold, request.italic)
            if request.italic:
                face = _bold_italic(fonts, face) if bold else _italic(face)
            return request, face
    face = fonts.resolve(request)
    return request, face if face.turned is None else fonts.resolve(replace(request, face_name=GENERIC_FAMILIES[0]))


# What GDI+ takes for a style by the name of several fonts, whether they are bold and whether they are italic. A bold
# italic font comes first for that style, and what comes after it is up to ``_bold_italic``.
STYLES = {
    (False, False): ((False, False), (False, True), (True, False), (True, True)),
    (True, False): ((True, False), (False, False), (False, True), (True, True)),
    (False, True): ((False, True), (False, False), (True, True), (True, False)),
    (True, True): ((True, True), (False, True), (True, False), (False, False)),
}


def _of_one_name(fonts: FontCollection, face: FontFace, bold: bool, italic: bool) -> FontFace:
    """The face that GDI+ has for a style of several with one name: the first in the family's order that comes nearest.

    If it is not bold but should be, the lines are those of the one that is made bold.
    """
    styles = STYLES[bold, italic]

    def rank(kind):
        member = kind[0]
        return styles.index((member.weight > MEDIUM, member.slope > 0)), member.place

    face = fonts.face_alike(face, min(fonts.alike(face), key=rank))
    heavy = _emboldened(fonts, face, italic) if bold and face.member.weight <= MEDIUM else None
    return face if heavy in (None, face) else face.in_line_with(heavy)


def _italic(face: FontFace) -> FontFace:
    """The face for italic text whose name has nothing but bold ones.

    The name may be that of a bold style of a variable font, which GDI+ has for bold and for upright text. In place of the
    italic one it takes the file, which gives the default design. That is upright, so it is slanted, but the lines are
    those of the style.
    """
    if face.member.weight <= MEDIUM or face.default_design is None:
        return face
    return face.default_design.in_line_with(face)


def _bold_italic(fonts: FontCollection, face: FontFace) -> FontFace:
    """The face for bold italic text that found an italic one, which is an upright one where that comes before it."""
    if face.member.weight > MEDIUM or not face.member.slope:
        return face
    upright = _of_one_name(fonts, face, True, False)
    return face if upright.member.slope else max(face, upright, key=lambda face: _made(fonts, face))


def _made(fonts: FontCollection, face: FontFace) -> tuple[bool, bool]:
    """Whether what GDI+ takes for bold italic by the name of a face is bold, and whether it is sloped.

    That is a font with both, else a bold one, else a sloped one. Besides the face there are those that DirectWrite makes
    of it: a bold one of the heaviest in a slope, and oblique ones of the upright fonts that have none beside them, but no
    bold oblique one where it made that of an oblique font.
    """
    own = face.member
    bold, sloped = own.weight > MEDIUM, own.slope > 0
    made = [(bold, sloped)]
    thickened = None if bold else _emboldened(fonts, face, True)
    if thickened is not None:
        made.append((True, sloped))
    if not sloped:
        obliques = fonts.weights(own, 1)
        if own.weight not in obliques:
            made.append((bold, True))
        if thickened is not None and not LIGHT <= max(fonts.weights(thickened.member, 1)) <= HEAVY:
            made.append((True, True))
    return max(made)


def _emboldened(fonts: FontCollection, face: FontFace, italic: bool) -> FontFace | None:
    """The font that DirectWrite makes a bold one of, and with that an oblique one, if any has the name of the face.

    It does so with the heaviest font of each of a family's widths and slopes, be they styles of a variable font or files of
    their own, unless that is bold or too light.
    """
    own = face.member
    if own.slope and not italic:
        return None
    heaviest = [
        kind
        for kind in fonts.alike(face)
        if (kind[0].slope, kind[1]) == (own.slope, face.italic)
        and LIGHT <= kind[0].weight <= MEDIUM
        and kind[0].weight == fonts.heaviest(kind[0])
    ]
    return fonts.face_alike(face, min(heaviest, key=lambda kind: kind[0].stretched)) if heaviest else None


class Text:
    """Glyphs to draw, whose places subclasses know."""

    # Whether the glyphs are turned by a quarter, as in vertical text.
    vertical = False
    # Whether the glyphs of vertical text are not turned, as those of East Asia.
    upright = False
    # Whether the text of the glyphs runs from right to left.
    backward = False
    # The places of the glyphs that the font's rules move.
    moved: Container[int] = frozenset()
    # A transform of the glyphs themselves, without a translation.
    shape: Matrix | None = None

    def __init__(
        self,
        font: Font,
        face: FontFace,
        glyphs: Sequence[int],
        stage: aliased.Stage,
        scale: float,
        fonts: FontCollection,
    ):
        self.fonts = fonts  # The collection that has the rest of the face's family.
        self.face, self.glyphs, self.stage, self.font, self.scale = face, glyphs, stage, font, scale
        self.size = f32(scale * font.em_size) if scale != 1 else font.em_size
        # A font that says it is bold is left alone, whatever its weight.
        italic = bool(font.style & FontStyle.ITALIC)
        self.bold = bool(font.style & FontStyle.BOLD) and face.member.weight <= MEDIUM and face.bold_from > 0
        # Whether the font that lines are measured with is one that DirectWrite made bold.
        heavy = _emboldened(fonts, face, italic) if self.bold else None
        self.wider = heavy is not None
        self.italic = italic and not face.member.slope
        # GDI+ takes the file where DirectWrite makes no bold font, and thickens its default design.
        # The face that the glyphs come from. Lines have the measures of the other.
        self.drawn_face = heavy or self.bold and face.default_design or face
        if self.bold and self.italic:
            bold, sloped = _made(fonts, face)
            # Of a font that is one of the two but not both, GDI+ takes the file and does what that lacks.
            self.bold, self.italic = sloped or not bold, bold or not sloped
        # Glyphs become wider with it, but in whole pixels not the PostScript outlines of a default design in place of a
        # style.
        self.drawn_wider = self.bold and (self.wider or self.drawn_face is face or face.truetype)
        self.unit = divide(self.size, float(face.units_per_em)) if self.size > 0 else 0.0

    def origins(self, realization: Realization) -> Sequence[PointF]:
        """Where each glyph begins, in pixels."""
        raise NotImplementedError

    def world_origins(self, realization: Realization) -> Sequence[PointF]:
        """The same in world units, for glyphs that are filled as a path."""
        raise NotImplementedError

    @cached_property
    def baseline(self) -> Matrix:
        """Font units to pixels for horizontal text, without a translation."""
        matrix = self.stage.matrix
        values = matrix.m11, matrix.m12, matrix.m21, matrix.m22
        matrix = Matrix(*(f32(self.unit * value) for value in values))
        return (self.shape @ matrix).linear() if self.shape is not None else matrix

    @property
    def turned(self) -> Matrix:
        """The same for the glyphs, which vertical text turns clockwise."""
        return self._down if self.vertical and not self.upright else self.baseline

    @cached_property
    def _down(self) -> Matrix:
        return _quarter_turn(self.baseline)

    @cached_property
    def outlined_face(self) -> FontFace:
        """The face that has the outlines of the glyphs at their size."""
        return self.drawn_face.drawn_through(self._through)

    @property
    def _through(self) -> tuple[float, float, float, float]:
        matrix = self.turned
        return matrix.m11, matrix.m21, matrix.m12, matrix.m22

    def touching_face(self, samples: int) -> FontFace:
        """The same for glyphs that have all samples, so many a pixel, that their outlines touch."""
        return self.drawn_face.touching(self._through, samples)

    def em_linear(self, matrix: Matrix) -> Linear:
        """A matrix for font units as one for the em, in DirectWrite's order."""
        per_unit = divide(float(self.face.units_per_em), self.size)
        return tuple(f32(per_unit * value) for value in (matrix.m11, matrix.m12, matrix.m21, matrix.m22))

    def drawn_advance(self, linear: Linear, *, natural: bool = False) -> Callable[[int], int]:
        """The function from a glyph to its advance in font units, in whole pixels of the design that is drawn.

        Thickening counts here even where the text is laid out without it.
        """
        face = self.drawn_face
        drawn = face is not self.face and face.truetype
        return compatible_advances(face, self.size, linear, embolden=self.drawn_wider, natural=natural, drawn=drawn)

    def drawn_design_advance(self, index: int) -> int:
        """The same from the design itself, which is wider with any simulated bold."""
        return design_advance(self.drawn_face, index, embolden=self.bold)

    def cells(self, *, compatible: bool, natural: bool = False) -> Callable[[int], tuple[int, int, int]]:
        """The function from an upright glyph to its width, and the height and top of its cell, in font units."""
        face, bold, found = self.face, self.wider, None
        if compatible:
            linear = sideways(self.em_linear(self.baseline))
            found = CompatibleMeasures.create(face, self.size, linear, embolden=bold, natural=natural)
        if found is None:
            measure = lambda index: (  # noqa: E731
                design_advance(face, index, embolden=bold),
                *upright_cell(face, index, embolden=bold),
            )
        else:
            measure = lambda index: tuple(  # noqa: E731
                face.units_per_em * value + 0x8000 >> 16 for value in (found.advance(index), *found.cell(index))
            )
        return lru_cache(None)(measure)

    def hung(
        self,
        index: int,
        cell: tuple[float, int, int],
        matrix: Matrix | None = None,
        *,
        from_ink: bool = False,
        in_units: bool = False,
        as_path: bool = False,
    ) -> PointF:
        """How far the origin of an upright glyph is from its place on the baseline, through a matrix for font units.

        Without a matrix it is that of the realized font. ``from_ink`` slants the glyph about the left of its ink, as
        PostScript outlines fitted to the grid are. ``in_units`` moves it by whole font units, see ``hangs_in_units``.
        """
        (width, _, top), metrics = cell, self.face.design_metrics
        x = sub(f32((metrics.ascent - width + metrics.descent) * 0.5), float(metrics.descent))
        if self.italic:
            # A simulated italic slants the glyph down the column, about the middle of its own advance in the design,
            # without simulated bold, or else about the left of its ink. A path is moved as if it slanted that way
            # too, though it slants across the column: in whole font units, with simulated bold in the advance. So are
            # PostScript outlines in ClearType.
            if from_ink:
                lean = OBLIQUE * self.face.ink_spans.get(index, (0, 0))[0]
                top -= lean >> 16 if in_units else lean / 0x10000
            elif as_path or in_units:
                top -= OBLIQUE * design_advance(self.face, index, embolden=self.wider) // 0x20000
            else:
                top -= OBLIQUE / 0x10000 * self.face.design_advances.get(index, 0) / 2
        if in_units and self.bold and self.straight():
            # Windows' pictures have simulated bold a font unit higher here, by 0.96 to 1.01 thousandths of the em, and
            # with a simulated italic as much further back too.
            top -= 1
            x -= self.italic
        across, down = vector(self.baseline if matrix is None else matrix, x, float(top))
        if from_ink and self.bold:
            # In simulated bold as well, the glyph stands a 64th of a pixel further back across the column.
            m11, m12 = self.baseline.m11, self.baseline.m12
            length = 64 * sqrt(m11 * m11 + m12 * m12)
            across, down = sub(across, m11 / length), sub(down, m12 / length)
        return across, down

    def alone(self, index: int, width: float, realization: Realization) -> float:
        """The width in font units by which an upright glyph that stands alone in its cell is centred across the
        column, for one whose cell is ``width`` wide.

        In a simulated italic of TrueType outlines fitted to the grid, that is the glyph's advance at the em's whole
        pixels before it is rounded to a pixel, with the pixel of simulated bold.
        """
        if not (self.italic and realization.compatible and self.face.truetype):
            return width
        _, pixels = raster_em(self.size, sideways(self.em_linear(self.baseline)), whole=True)
        if not pixels:
            return width
        units = self.face.units_per_em
        scaled = self.face.design_advances.get(index, 0) * pixels / units
        return width + (scaled - floor(scaled + 0.5)) * units / pixels

    def slants_from_ink(self, realization: Realization) -> bool:
        """Whether upright glyphs slant about the left of their ink: in a simulated italic of PostScript outlines
        by a hint that fits text to the grid, which are drawn without their hints."""
        source = realization.source
        fitted = source is not None and source.fitted and realization.compatible
        return self.italic and not self.face.truetype and fitted

    def hangs_in_units(self, realization: Realization) -> bool:
        """Whether simulated styles move upright glyphs by whole font units: PostScript outlines in ClearType."""
        return realization.smoothing is Smoothing.CLEAR_TYPE and not self.face.truetype

    def straight(self) -> bool:
        """Whether the baseline is along an axis of the device."""
        matrix = self.baseline
        return not (matrix.m12 or matrix.m21) or not (matrix.m11 or matrix.m22)

    def drawn(self) -> bool:
        """Whether GDI+ draws text of this size through these transforms at all."""
        matrix = self.baseline
        if not self.size > 0 or self.stage.matrix.inverse() is None or not isfinite(self.size):
            return False
        x, y = (add(matrix.m21, matrix.m11), add(matrix.m22, matrix.m12)) if matrix.kind else (1.0, 1.0)
        units = self.face.units_per_em
        return f32(add(f32(y * y), f32(x * x)) * units * units) >= 0.01

    def visible(self, index: int, matrix: Matrix, origin: PointF, *, as_path: bool = False) -> bool:
        """Whether the ink of a glyph can reach the clip. One without ink cannot."""
        span, height = self.face.ink_spans.get(index), self.face.ink_heights.get(index)
        if span is None or height is None:
            return False
        (left, right), (bottom, top) = span, height
        wide = high = self.face.units_per_em / 40 if self.bold else 0
        if self.italic and self.upright and not as_path:
            high += 0.34 * max(abs(left), abs(right))
        elif self.italic:
            wide += 0.34 * max(abs(top), abs(bottom))
        corners = [(x, y) for x in (left - wide, right + wide) for y in (-top - high, high - bottom)]
        clip = self.stage.clip
        for axis, (across, down) in enumerate(((matrix.m11, matrix.m21), (matrix.m12, matrix.m22))):
            edges = [origin[axis] + x * across + y * down for x, y in corners]
            if not (min(edges) - 3 < clip[axis + 2] and max(edges) + 3 > clip[axis]):
                return False
        return True


def vector(matrix: Matrix, x: float, y: float) -> PointF:
    """Where a transform takes a vector, which its translation does not move."""
    if not matrix.kind:
        return x, y
    return add(f32(y * matrix.m21), f32(x * matrix.m11)), add(f32(y * matrix.m22), f32(x * matrix.m12))


def _quarter_turn(matrix: Matrix) -> Matrix:
    """A clockwise quarter turn before a transform. Its cosine is not quite zero."""
    angle = float32(pi / 2)
    return matrix.rotated(float32(cos(angle)), float32(sin(angle)), append=False)


class TextEngine:
    """Draws the text of one picture. Keeps the font sizes it used last.

    ``approximate`` is told of text that is drawn other than as GDI+ draws it.
    """

    def __init__(self, fonts: FontCollection, approximate: Callable[[str], None] = lambda approximation: None):
        self.fonts = fonts
        self._sources: dict[tuple, GlyphSource] = {}
        self._designs: dict[tuple, GlyphSource] = {}
        self.shaping = Shaping()
        self.approximate = approximate

    def realize(self, text: Text, mode: TextMode) -> Realization | None:
        """How the glyphs of a text are drawn, or None if not at all."""

        def realized(face: FontFace) -> Realization | None:
            styles = {"bold": text.bold, "italic": text.italic, "upright": text.upright}
            return realize(face, text.size, text.turned, mode.smoothing, mode.fitted, **styles)

        realization = realized(text.outlined_face)
        source = realization and realization.source
        if source and (samples := source.touched_samples) and text.drawn_face.lines is not None:
            thinner = realized(text.touching_face(samples))
            realization = thinner if thinner and thinner.source else realization
        return realization and self._shared(realization)

    def draw(self, text: Text, realization: Realization, contrast: int, *, copy: bool) -> list[Layer]:
        """The layers of a text in the ink of its stage."""
        if realization.source is None:
            return self._paths(text, realization)
        return self._bitmaps(text, realization, contrast, copy=copy)

    def character_glyphs(self, face: FontFace, characters: str) -> tuple[int, ...]:
        if self.fonts.symbolic(face):
            characters = self.fonts.symbol_text(face, characters)
        # Windows takes no glyph for U+FFFF from a font, whose character map ends with it.
        return tuple(0 if code == 0xFFFF else face.cmap.get(code, 0) for code in map(ord, characters))

    def _shared(self, realization: Realization) -> Realization:
        """With the source that was used before for the same glyphs, as it has their masks."""
        new = realization.source
        if new is None:
            return realization
        key = (
            id(new.data),
            new.index,
            new.em,
            new.pixels,
            new.fitted,
            new.smoothing,
            new.oblique,
            new.embolden,
            new.upright,
        )
        source = self._sources.pop(key, new)
        self._sources[key] = source
        while len(self._sources) > SOURCES:
            self._sources.pop(next(iter(self._sources)))
        return replace(realization, source=source)

    # Bitmaps

    def _bitmaps(self, text: Text, realization: Realization, contrast: int, *, copy: bool) -> list[Layer]:
        smoothing = realization.smoothing
        area, ink = text.stage.area, text.stage.ink
        placed, hidden = self._masks(text, realization, misreads=copy and isinstance(ink, SolidInk))
        layers = []
        batches = [[glyph] for glyph in placed] if realization.separate else [placed]
        if isinstance(ink, PatternInk):
            contrast = limited_contrast(contrast, smoothing)
            return [
                pattern_layer(
                    [glyph for glyph in batch if area.overlaps(glyph_box([glyph]))], area, smoothing, contrast, ink
                )
                for batch in batches
            ]
        for batch in batches:
            groups, boxed = [[glyph for glyph in batch if area.overlaps(glyph_box([glyph]))]], not copy
            if copy and smoothing is not Smoothing.NONE:
                # One glyph after the other replaces what is there: with its whole box if GDI+
                # needs no clipping for the text, and else only where it covers a pixel.
                groups = [[glyph] for glyph in groups[0]]
                boxed = bool(batch) and area.encloses(glyph_box(batch)) and not (hidden and not realization.separate)
            for group in groups:
                if (merged := merged_glyphs(group, text.stage.clip, smoothing)) is not None:
                    layers += mask_layers(merged, smoothing, ink, contrast, boxed=boxed)
        return [replace(layer, runs=text.stage.visible(iter(layer.runs))) for layer in layers]

    def _masks(
        self, text: Text, realization: Realization, shown: Container[int] | None = None, *, misreads: bool = False
    ) -> tuple[list[tuple[int, int, Glyph]], bool]:
        """The glyphs, or those at some places among them, and whether any with pixels is wholly outside the clip."""
        source, smoothing, hidden = realization.source, realization.smoothing, False
        left, top, right, bottom = text.stage.clip
        limit = 4 * (right - left) * (bottom - top) + (1 << 22)
        placed: list[tuple[int, int, Glyph]] = []
        for place, (index, origin) in enumerate(zip(text.glyphs, text.origins(realization), strict=True)):
            if shown is not None and place not in shown:
                continue
            if index == NO_GLYPH or not all(abs(value) < REACH for value in origin):
                continue
            if not text.visible(index, text.turned, origin):
                hidden |= index in text.face.ink_spans
                continue
            x, y = floor(origin[0] * smoothing.across + 0.5), floor(origin[1] * smoothing.down + 0.5)
            (x, across), (y, down) = divmod(x, smoothing.across), divmod(y, smoothing.down)
            charge_bitmap_work(GLYPH_WORK)
            mask = source.mask(index, across, down, limit)
            if misreads and smoothing is Smoothing.NONE:
                mask = misread(mask)
            if mask.pixels:
                placed.append((x + mask.bearing[0], y + mask.bearing[1], mask))
        return placed, hidden

    def pixels(self, text: Text, mode: TextMode, shown: Container[int]) -> Area | None:
        """Those of the glyphs at some places in a mode without smoothing, or None if it has none of its own for them."""
        realization = self.realize(text, mode)
        if realization is None or realization.source is None:
            return None
        placed, _ = self._masks(text, realization, shown)
        if (merged := merged_glyphs(placed, text.stage.clip, Smoothing.NONE)) is None:
            return Area.rows(())
        layers = mask_layers(merged, Smoothing.NONE, SolidInk(0), mode.contrast, boxed=False)
        return Area.rows(run for layer in layers for run in layer.runs)

    # Paths

    def _paths(self, text: Text, realization: Realization) -> list[Layer]:
        """Glyphs as one path, anti-aliased if the hint smooths other than by ClearType."""
        outline, _ = self.outline(text, realization)
        grid = EIGHT_BY_FOUR if realization.smoothing is Smoothing.GRAY else None
        stage = replace(text.stage, grid=grid)
        return [Layer(aliased.fill_shape(outline, stage), stage.ink, grid)]

    def outline(
        self, text: Text, realization: Realization, shown: Container[int] | None = None
    ) -> tuple[Outline, Matrix]:
        """The glyphs, or those at some places among them, as one path, and its transform to pixels.

        It is in world units if GDI+ draws the text as a path, and else in pixels, without hints.
        """
        as_path = realization.source is None
        if as_path:
            design, origins, to_pixels = self._design(text), text.world_origins(realization), text.stage.matrix
            matrix = Matrix()
            if text.vertical and not text.upright:
                matrix = _quarter_turn(matrix)
            unit = text.unit
            values = matrix.m11, matrix.m12, matrix.m21, matrix.m22
            matrix = Matrix(*(f32(value * unit) for value in values))
            if text.shape is not None:
                matrix = (matrix @ text.shape).linear()
        else:
            design, origins = self._design(text, upright=text.upright), text.origins(realization)
            matrix, to_pixels = text.turned, Matrix()
        mapped, placed = matrix.mapper(), to_pixels.mapper()
        points, types = [], bytearray()
        figures: dict[int, Outline] = {}
        for place, (index, (x, y)) in enumerate(zip(text.glyphs, origins, strict=True)):
            if (
                index == NO_GLYPH
                or shown is not None
                and place not in shown
                or not isfinite(x + y)
                or not text.visible(index, text.turned, placed(x, y), as_path=as_path)
            ):
                continue
            if index not in figures:
                figures[index] = design_outline(design, index, mapped)
            outline = figures[index]
            charge_painting(len(outline.points))
            points += [(add(x, u), add(y, v)) for u, v in outline.points]
            types += outline.types
        return Outline(tuple(points), bytes(types), True), to_pixels

    def _design(self, text: Text, *, upright: bool = False) -> GlyphSource:
        """The face's outlines at one pixel per font unit.

        In a path a simulated italic slants ``upright`` characters as any others: across the column, unlike in bitmaps.
        """
        face = text.outlined_face
        key = id(face.data), face.index, text.bold, text.italic, upright
        if key not in self._designs:
            whole = fix(face.units_per_em)
            options = {"fitted": False, "oblique": text.italic, "embolden": text.bold, "upright": upright}
            self._designs[key] = GlyphSource.create(face, (whole, 0, 0, whole), **options)
            if len(self._designs) > DESIGNS:
                self._designs.pop(next(iter(self._designs)))
        return self._designs[key]
