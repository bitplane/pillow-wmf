"""``DrawDriverString``: glyphs at given positions, as GDI+ draws them on a bitmap.

GDI+ realizes the font for the transform in force and places bitmaps of its
glyphs. A font whose glyphs would be too large is filled as a path instead.
Layout, sizes, advances and the choice of a face follow GDI+ exactly, and so do
the pixels of unsmoothed text in a font without instructions. Smoothed edges
only look like Windows'.
"""

import re
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from itertools import chain, islice, pairwise
from math import cos, floor, isfinite, nan, pi, sin, sqrt

from PIL import Image, ImageChops

from ..font import FontFace
from ..font_scaler import OBLIQUE, fix
from ..geometry import charge_bitmap_work, charge_painting
from ..glyph import Glyph
from ..numeric import float32
from ..objects import FontRequest
from ..text import OUT_TT_ONLY_PRECIS, FontCollection
from . import aliased
from .antialias import EIGHT_BY_FOUR, Grid
from .areas import Area, Box
from .blending import SAMPLES, divide_255
from .constants import DriverStringOption, FontStyle, TextRenderingHint, UnitType
from .drawing import DrawDriverString
from .east_asia import UPRIGHT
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
from .inks import Ink
from .objects import Font
from .outline import Outline
from .shaped_glyphs import Shaping
from .single import Matrix, PointF, add, divide, f32, root, sub

DEFAULT_CONTRAST, HIGHEST_CONTRAST = 4, 12
NO_GLYPH = 0xFFFF
# What GDI+ takes for a family that is not installed, in this order.
GENERIC_FAMILIES = ("Microsoft Sans Serif", "Arial", "Tahoma")
PER_INCH = {UnitType.POINT: 72.0, UnitType.INCH: 1.0, UnitType.DOCUMENT: 300.0, UnitType.MILLIMETER: float32(25.4)}
REACH = 2**30  # Pixels from the origin within which anything is drawn.
SOURCES = 16  # Realized sizes that stay in memory.
GLYPH_WORK, SCAN_WORK = 1000, 10  # Of a glyph in its place, and of a byte of the mask of a text.
GRAY_LEVELS = [min((value * 16 + 127) // 255, 15) for value in range(256)]  # Of a mask.
CHANNEL_SAMPLES = bytes((value * SAMPLES + 127) // 255 for value in range(256))
TEXT_COVERAGE = Grid(255, 1)  # What gray text in a brush is covered by, with its contrast.
LEVELS = 15  # The whole coverage of a pixel with gray smoothing, though it has 16 samples.

type Run = tuple[int, int, int, int]  # Row, first pixel, end, and coverage up to 255.
type ClearTypeRun = tuple[int, int, int, bytes]  # The same, with a coverage up to 6 for each of red, green and blue.


@dataclass(frozen=True)
class Layer:
    """Pixels of one colour, 0xAARRGGBB, to draw before those of the next layer.

    The runs are those of a shape, with ``grid`` as in ``Graphics.paint``. With a
    ``contrast`` they are of ClearType, which has a coverage for each channel.

    GDI+ blends the whole box around the glyphs of a text. A layer without
    opacity has the pixels of it that no glyph covers. They can change over a
    translucent picture.

    With an ``ink`` the pixels are those of that brush. The runs are the ones that
    GDI+ asks it for, and have a coverage for each pixel in ClearType.
    """

    runs: Iterable
    color: int
    grid: Grid | None = None
    contrast: int | None = None
    ink: Ink | None = None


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
        if isinstance(face, FontFace):
            return request, face
    return request, fonts.resolve(request)


def contrast_alpha(coverage: int, full: int, contrast: int) -> int:
    """What the coverage of gray text becomes by the text contrast, up to 255."""
    return floor(255 * (1 - (1 - coverage / full) ** (1 / (1 + contrast / 10))) + 0.5)


class Text:
    """Glyphs to draw, whose places subclasses know."""

    # Whether the glyphs are turned by a quarter, as in vertical text.
    vertical = False
    # Whether the glyphs of vertical text are not turned, as those of East Asia.
    upright = False
    # A transform of the glyphs themselves, without a translation.
    shape: Matrix | None = None

    def __init__(self, font: Font, face: FontFace, glyphs: Sequence[int], stage: aliased.Stage, scale: float):
        self.face, self.glyphs, self.stage, self.font, self.scale = face, glyphs, stage, font, scale
        self.size = f32(scale * font.em_size) if scale != 1 else font.em_size
        self.bold = bool(font.style & FontStyle.BOLD) and face.weight <= 500
        self.italic = bool(font.style & FontStyle.ITALIC) and not face.italic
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

    @cached_property
    def turned(self) -> Matrix:
        """The same for the glyphs, which vertical text turns clockwise."""
        return _quarter_turn(self.baseline) if self.vertical and not self.upright else self.baseline

    def em_linear(self, matrix: Matrix) -> Linear:
        """A matrix for font units as one for the em, in DirectWrite's order."""
        per_unit = divide(float(self.face.units_per_em), self.size)
        return tuple(f32(per_unit * value) for value in (matrix.m11, matrix.m12, matrix.m21, matrix.m22))

    def cells(self, *, compatible: bool, natural: bool = False) -> Callable[[int], tuple[int, int, int]]:
        """The function from an upright glyph to its width, and the height and top of its cell, in font units."""
        face, bold, found = self.face, self.bold, None
        # Glyphs of PostScript outlines keep the cells of their design.
        if compatible and face.truetype:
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
        self, index: int, cell: tuple[float, int, int], matrix: Matrix | None = None, *, from_ink: bool = False
    ) -> PointF:
        """How far the origin of an upright glyph is from its place on the baseline, through a matrix for font units.

        Without a matrix it is that of the realized font. ``from_ink`` slants the glyph about the left of its ink, as
        PostScript outlines fitted to the grid are.
        """
        (width, _, top), metrics = cell, self.face.design_metrics
        x = sub(f32((metrics.ascent - width + metrics.descent) * 0.5), float(metrics.descent))
        if self.italic:
            # A simulated italic slants the glyph down the column, about the middle of its own advance in the design,
            # without simulated bold, or else about the left of its ink.
            if from_ink:
                pivot = self.face.ink_spans.get(index, (0, 0))[0]
            else:
                pivot = self.face.design_advances.get(index, 0) / 2
            top -= OBLIQUE / 0x10000 * pivot
        across, down = _vector(self.baseline if matrix is None else matrix, x, float(top))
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
        fitted to the grid, which are drawn without their hints."""
        source = realization.source
        return self.italic and not self.face.truetype and source is not None and source.fitted

    def drawn(self) -> bool:
        """Whether GDI+ draws text of this size through these transforms at all."""
        matrix = self.baseline
        if not self.size > 0 or self.stage.matrix.inverse() is None or not isfinite(self.size):
            return False
        x, y = (add(matrix.m21, matrix.m11), add(matrix.m22, matrix.m12)) if matrix.kind else (1.0, 1.0)
        units = self.face.units_per_em
        return f32(add(f32(y * y), f32(x * x)) * units * units) >= 0.01

    def visible(self, index: int, matrix: Matrix, origin: PointF) -> bool:
        """Whether the ink of a glyph can reach the clip. One without ink cannot."""
        span, height = self.face.ink_spans.get(index), self.face.ink_heights.get(index)
        if span is None or height is None:
            return False
        (left, right), (bottom, top) = span, height
        lean = 0.34 * max(abs(top), abs(bottom)) if self.italic else 0
        thick = self.face.units_per_em / 40 if self.bold else 0
        corners = [(x, y) for x in (left - lean - thick, right + lean + thick) for y in (-top - thick, thick - bottom)]
        clip = self.stage.clip
        for axis, (across, down) in enumerate(((matrix.m11, matrix.m21), (matrix.m12, matrix.m22))):
            edges = [origin[axis] + x * across + y * down for x, y in corners]
            if not (min(edges) - 3 < clip[axis + 2] and max(edges) + 3 > clip[axis]):
                return False
        return True


class _DriverText(Text):
    """The glyphs of one record, or some of them with one orientation."""

    def __init__(self, record: DrawDriverString, font: Font, face: FontFace, glyphs, stage: aliased.Stage, scale):
        super().__init__(font, face, glyphs, stage, scale)
        self.options = record.options
        self.positions: Sequence[PointF] = record.positions.coordinates
        self.vertical = bool(self.options & DriverStringOption.VERTICAL)
        # The record's own matrix turns the glyphs but not their positions, and cannot move them.
        self.shape = Matrix(*record.matrix[:4]) if record.matrix is not None else None

    @cached_property
    def offset(self) -> PointF:
        """What centres the glyphs of vertical text on their positions, in world units."""
        if not self.vertical:
            return 0.0, 0.0
        metrics = self.face.design_metrics
        x = f32(f32((metrics.descent - metrics.ascent) * self.unit) * 0.5)
        return _vector(self.shape, x, 0.0) if self.shape is not None else (x, 0.0)

    def places(self, realization: Realization) -> list[PointF]:
        """Where each glyph begins on the baseline, in pixels."""
        (dx, dy), mapped = self.offset, self.stage.matrix.mapper()
        if self.vertical:
            mapped = lambda x, y, whole=mapped: whole(add(dx, x), add(dy, y))  # noqa: E731
        if not self.options & DriverStringOption.REALIZED_ADVANCE:
            return [mapped(x, y) for x, y in self.positions]
        along, down = self.direction
        x, y = mapped(*self.positions[0])
        result = [(x, y)]
        for advance in islice(self.advances(realization), len(self.glyphs) - 1):
            x, y = add(f32(advance * along), x), add(f32(advance * down), y)
            result.append((x, y))
        return result

    def origins(self, realization: Realization) -> list[PointF]:
        """Where each glyph begins, in pixels."""
        places = self.places(realization)
        if not self.upright:
            return places
        cells, from_ink = self.cells(compatible=realization.compatible), self.slants_from_ink(realization)
        hung = {}
        for index in set(self.glyphs) - {NO_GLYPH}:
            width, height, top = cells(index)
            hung[index] = self.hung(index, (self.alone(index, width, realization), height, top), from_ink=from_ink)
        return [
            (add(x, across), add(y, down))
            for (x, y), (across, down) in zip(
                places, (hung.get(index, (0.0, 0.0)) for index in self.glyphs), strict=True
            )
        ]

    def following(self, realization: Realization) -> PointF:
        """The position of a glyph after these, with the font's advances."""
        (dx, dy), (along, down) = self.offset, self.direction
        (x, y), advance = self.places(realization)[-1], deque(self.advances(realization), maxlen=1)[0]
        x, y = self.stage.matrix.inverse().mapper()(add(f32(advance * along), x), add(f32(advance * down), y))
        return sub(x, dx), sub(y, dy)

    @cached_property
    def direction(self) -> tuple[float, float]:
        """The direction of the text in pixels, with a length of one."""
        matrix = self.baseline
        along, down = (matrix.m21, matrix.m22) if self.vertical else (matrix.m11, matrix.m12)
        length = sqrt(along * along + down * down)
        return (along / length, down / length) if length else (nan, nan)

    def advances(self, realization: Realization) -> Iterator[float]:
        """The advances in pixels of all glyphs."""
        turned = self.turned
        linear = turned.m11, turned.m12, turned.m21, turned.m22
        length = root(add(f32(turned.m12 * turned.m12), f32(turned.m11 * turned.m11)))
        if self.upright:
            cells = self.cells(compatible=realization.compatible)
            width = lambda index: cells(index)[1]  # noqa: E731
        elif realization.compatible:
            per_unit = divide(float(self.face.units_per_em), self.size)
            scaled = tuple(f32(per_unit * value) for value in linear)
            width = compatible_advances(self.face, self.size, scaled, embolden=self.bold)
        else:
            width = lambda index: design_advance(self.face, index, embolden=self.bold)  # noqa: E731
        widths: dict[int, float] = {NO_GLYPH: 0.0}
        for index in self.glyphs:
            if index not in widths:
                widths[index] = f32(width(index) * length)
            yield widths[index]

    def world_origins(self, realization: Realization) -> list[PointF]:
        places = self._world_places(realization)
        if not self.upright:
            return places
        cells, matrix = self.cells(compatible=False), Matrix(self.unit, 0.0, 0.0, self.unit)
        if self.shape is not None:
            matrix = (matrix @ self.shape).linear()
        result = []
        for index, (x, y) in zip(self.glyphs, places, strict=True):
            across, down = self.hung(index, cells(index), matrix) if index != NO_GLYPH else (0.0, 0.0)
            result.append((add(x, across), add(y, down)))
        return result

    def _world_places(self, realization: Realization) -> list[PointF]:
        dx, dy = self.offset
        if not self.options & DriverStringOption.REALIZED_ADVANCE:
            return [(add(dx, x), add(dy, y)) for x, y in self.positions]
        # Back from the pixels, by the offset there and forth again.
        back = self.stage.matrix.inverse().mapper()
        points = (back(*point) for point in self.places(realization))
        return [(add(dx, sub(x, dx)), add(dy, sub(y, dy))) for x, y in points]


def _quarter_turn(matrix: Matrix) -> Matrix:
    """A clockwise quarter turn before a transform. Its cosine is not quite zero."""
    angle = float32(pi / 2)
    cosine, sine = float32(cos(angle)), float32(sin(angle))
    m11, m12, m21, m22 = matrix.m11, matrix.m12, matrix.m21, matrix.m22
    return Matrix(
        add(f32(m11 * cosine), f32(m21 * sine)),
        add(f32(m22 * sine), f32(m12 * cosine)),
        sub(f32(m21 * cosine), f32(m11 * sine)),
        sub(f32(m22 * cosine), f32(m12 * sine)),
    )


def _vector(matrix: Matrix, x: float, y: float) -> PointF:
    if not matrix.kind:
        return x, y
    return add(f32(y * matrix.m21), f32(x * matrix.m11)), add(f32(y * matrix.m22), f32(x * matrix.m12))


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

    def layers(
        self,
        record: DrawDriverString,
        font: Font,
        color: int,
        stage: aliased.Stage,
        mode: TextMode = TextMode(),  # noqa: B008 - it cannot change
        *,
        page: float = 1.0,
        copy: bool = False,
        ink: Ink | None = None,
    ) -> list[Layer]:
        """What a record paints, or ``UnsupportedOperation`` for text that cannot be drawn.

        ``stage`` gives the transform in force, the clip and the horizontal
        resolution; ``mode`` and not its grid decides about anti-aliasing.
        ``page`` is the pixels to a page unit, across. ``copy`` is for the mode ``SourceCopy``,
        and ``ink`` a brush that takes the place of the colour.
        """
        if copy and mode.smoothing is Smoothing.CLEAR_TYPE:
            return []  # GDI+ refuses the record, whatever the font.
        if font.style & (FontStyle.UNDERLINE | FontStyle.STRIKEOUT):
            return []  # GDI+ refuses the record.
        left, top, right, bottom = stage.clip
        if left >= right or top >= bottom:
            return []
        request, face = resolve(self.fonts, font)
        glyphs = self._glyphs(record, request, face)
        make = lambda glyphs: _DriverText(  # noqa: E731
            record, font, face, glyphs, stage, font_scale(font.unit, stage.dpi, page)
        )
        if not (text := make(glyphs)).drawn():
            return []
        spans, layers, begin = self._upright_spans(record, face), [], None
        for start, end in pairwise(sorted({0, len(glyphs), *chain(*spans)})) if spans else ((0, len(glyphs)),):
            if spans:
                text = make(glyphs[start:end])
                text.positions = text.positions[start:end] if begin is None else (begin,)
                if (start, end) in spans:
                    text.upright, variants = True, face.upright_metrics.variants
                    text.glyphs = tuple(variants.get(index, index) for index in text.glyphs)
            realization = self.realize(text, mode)
            if realization is None:
                return layers
            layers += self.draw(text, realization, color, mode.contrast, copy=copy, ink=ink)
            if spans and record.options & DriverStringOption.REALIZED_ADVANCE:
                begin = text.following(realization)
        return layers

    def _upright_spans(self, record: DrawDriverString, face: FontFace) -> set[tuple[int, int]]:
        """Where characters stay upright in vertical text. Glyphs never do."""
        wanted = DriverStringOption.CMAP_LOOKUP | DriverStringOption.VERTICAL
        if record.options & wanted != wanted or self.fonts.symbolic(face):
            return set()
        return {found.span() for found in UPRIGHT.finditer("".join(map(chr, record.glyphs)))}

    def realize(self, text: Text, mode: TextMode) -> Realization | None:
        """How the glyphs of a text are drawn, or None if not at all."""
        realization = realize(
            text.face,
            text.size,
            text.turned,
            mode.smoothing,
            mode.fitted,
            bold=text.bold,
            italic=text.italic,
            upright=text.upright,
        )
        return realization and self._shared(realization)

    def draw(
        self, text: Text, realization: Realization, color: int, contrast: int, *, copy: bool, ink: Ink | None = None
    ) -> list[Layer]:
        if realization.source is None:
            return self._paths(text, realization, color, ink)
        return self._bitmaps(text, realization, color, contrast, copy=copy, ink=ink)

    def _glyphs(self, record: DrawDriverString, request: FontRequest, face: FontFace) -> tuple[int, ...]:
        if not record.options & DriverStringOption.CMAP_LOOKUP:
            return record.glyphs
        # GDI+ looks up each UTF-16 code unit by itself, and links no other font.
        glyphs = self.character_glyphs(face, "".join(map(chr, record.glyphs)))
        if 0 in glyphs:
            self.fonts.report_missing(request, face)
        return glyphs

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

    def _bitmaps(
        self, text: Text, realization: Realization, color: int, contrast: int, *, copy: bool, ink: Ink | None
    ) -> list[Layer]:
        source, smoothing = realization.source, realization.smoothing
        area = text.stage.region or Area(text.stage.clip)
        hidden = False  # Whether any glyph with pixels is wholly outside the clip.
        left, top, right, bottom = text.stage.clip
        limit = 4 * (right - left) * (bottom - top) + (1 << 22)
        placed: list[tuple[int, int, Glyph]] = []
        for index, origin in zip(text.glyphs, text.origins(realization), strict=True):
            if index == NO_GLYPH or not all(abs(value) < REACH for value in origin):
                continue
            if not text.visible(index, text.turned, origin):
                hidden |= index in text.face.ink_spans
                continue
            x, y = floor(origin[0] * smoothing.across + 0.5), floor(origin[1] * smoothing.down + 0.5)
            (x, across), (y, down) = divmod(x, smoothing.across), divmod(y, smoothing.down)
            charge_bitmap_work(GLYPH_WORK)
            mask = source.mask(index, across, down, limit)
            if copy and ink is None and smoothing is Smoothing.NONE:
                mask = _misread(mask)
            if mask.pixels:
                placed.append((x + mask.bearing[0], y + mask.bearing[1], mask))
        layers = []
        batches = [[glyph] for glyph in placed] if realization.separate else [placed]
        if ink is not None:
            contrast = _limited(contrast, smoothing)
            return [
                _inked([glyph for glyph in batch if area.overlaps(_box([glyph]))], area, smoothing, contrast, ink)
                for batch in batches
            ]
        for batch in batches:
            groups, boxed = [[glyph for glyph in batch if area.overlaps(_box([glyph]))]], not copy
            if copy and smoothing is not Smoothing.NONE:
                # One glyph after the other replaces what is there: with its whole box if GDI+
                # needs no clipping for the text, and else only where it covers a pixel.
                groups = [[glyph] for glyph in groups[0]]
                boxed = bool(batch) and area.encloses(_box(batch)) and not (hidden and not realization.separate)
            for group in groups:
                if (merged := _merge(group, text.stage.clip, smoothing)) is not None:
                    layers += _layers(merged, smoothing, color, contrast, boxed=boxed)
        return [replace(layer, runs=text.stage.visible(iter(layer.runs))) for layer in layers]

    # Paths

    def _paths(self, text: Text, realization: Realization, color: int, ink: Ink | None) -> list[Layer]:
        """Glyphs as one path in world units, anti-aliased if the hint smooths other than by ClearType."""
        design = self._design(text)
        origins = text.world_origins(realization)
        matrix = Matrix()
        if text.vertical and not text.upright:
            matrix = _quarter_turn(matrix)
        unit = text.unit
        values = matrix.m11, matrix.m12, matrix.m21, matrix.m22
        matrix = Matrix(*(f32(value * unit) for value in values))
        if text.shape is not None:
            matrix = (matrix @ text.shape).linear()
        mapped, to_pixels = matrix.mapper(), text.stage.matrix.mapper()
        points, types = [], bytearray()
        figures: dict[int, Outline] = {}
        for index, (x, y) in zip(text.glyphs, origins, strict=True):
            if index == NO_GLYPH or not isfinite(x + y) or not text.visible(index, text.turned, to_pixels(x, y)):
                continue
            if index not in figures:
                figures[index] = design_outline(design, index, mapped)
            outline = figures[index]
            charge_painting(len(outline.points))
            points += [(add(x, u), add(y, v)) for u, v in outline.points]
            types += outline.types
        grid = EIGHT_BY_FOUR if realization.smoothing is Smoothing.GRAY else None
        stage = replace(text.stage, grid=grid, ink=ink)
        return [Layer(aliased.fill_shape(Outline(tuple(points), bytes(types), True), stage), color, grid, ink=ink)]

    def _design(self, text: Text) -> GlyphSource:
        """The face's outlines at one pixel per font unit."""
        face = text.face
        key = id(face.data), face.index, text.bold, text.italic
        if key not in self._designs:
            whole = fix(face.units_per_em)
            options = {"fitted": False, "oblique": text.italic, "embolden": text.bold}
            self._designs[key] = GlyphSource.create(face, (whole, 0, 0, whole), **options)
        return self._designs[key]


def _misread(mask: Glyph) -> Glyph:
    """An unsmoothed glyph as ``SourceCopy`` draws it: in pieces, on some of its rows.

    GDI+ keeps a bit for each pixel, and pads the rows to whole bytes after it
    adds 31 bits. The code that blends takes the rows from there. The one that
    copies expects them without the spare bytes, so it soon reads those as rows.
    """
    width, height = mask.size
    if not mask.pixels:
        return mask
    charge_painting(width * height)
    padded = Image.frombytes("L", mask.size, mask.pixels).crop((0, 0, (width + 31) // 8 * 8, height))
    bits = padded.point([0] + [255] * 255, "1").tobytes()[: (width + 7) // 8 * height]
    return replace(mask, pixels=Image.frombytes("1", mask.size, bits).convert("L").tobytes())


def _box(glyphs) -> Box:
    return (
        min(x for x, _, _ in glyphs),
        min(y for _, y, _ in glyphs),
        max(x + mask.size[0] for x, _, mask in glyphs),
        max(y + mask.size[1] for _, y, mask in glyphs),
    )


def _merge(glyphs, clip, smoothing: Smoothing) -> tuple[int, int, Image.Image] | None:
    """The glyphs within the clip as one mask, with its left and top. Where they overlap, they blend once."""
    if not glyphs:
        return None
    left, top, right, bottom = _box(glyphs)
    left, top, right, bottom = max(left, clip[0]), max(top, clip[1]), min(right, clip[2]), min(bottom, clip[3])
    if left >= right or top >= bottom:
        return None
    charge_painting((right - left) * (bottom - top))
    mode = "RGB" if smoothing is Smoothing.CLEAR_TYPE else "L"
    join = ImageChops.add if smoothing is Smoothing.CLEAR_TYPE else ImageChops.lighter
    merged = Image.new(mode, (right - left, bottom - top))
    for x, y, mask in glyphs:
        box = max(x, left), max(y, top), min(x + mask.size[0], right), min(y + mask.size[1], bottom)
        if box[0] >= box[2] or box[1] >= box[3]:
            continue
        charge_painting((box[2] - box[0]) * (box[3] - box[1]))
        tile = Image.frombytes(mode, mask.size, mask.pixels).crop((box[0] - x, box[1] - y, box[2] - x, box[3] - y))
        box = box[0] - left, box[1] - top, box[2] - left, box[3] - top
        merged.paste(join(merged.crop(box), tile), box)
    return left, top, merged


_RUNS = re.compile(rb"([^\0])\1*", re.DOTALL)
_PIXELS = re.compile(rb"(?!\0\0\0)(...)\1*", re.DOTALL)
_BLANKS = re.compile(rb"\0+")


def _blanks(image: Image.Image, left: int, top: int) -> Iterator[tuple[int, int, int]]:
    """The pixels of a mask without coverage."""
    if len(image.getbands()) > 1:
        red, green, blue = image.split()
        image = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    data = image.tobytes()
    for y in range(image.height):
        for match in _BLANKS.finditer(data, y * image.width, (y + 1) * image.width):
            yield y + top, match.start() - y * image.width + left, match.end() - y * image.width + left


def _limited(contrast: int, smoothing: Smoothing) -> int:
    """What text takes for a contrast that is too high. Only ``SetTSGraphics`` can set one."""
    if contrast <= HIGHEST_CONTRAST:
        return contrast
    return HIGHEST_CONTRAST if smoothing is Smoothing.CLEAR_TYPE else DEFAULT_CONTRAST


def _inked(glyphs, area: Area, smoothing: Smoothing, contrast: int, ink: Ink) -> Layer:
    """Glyphs in the pixels of a brush that is not a solid one, which GDI+ draws in another way.

    Without smoothing it asks for each piece of a row of a glyph, and with gray
    smoothing for each with the same coverage, one glyph after the other.
    Where glyphs overlap they blend twice, and there is no box around them.
    ClearType is the same as for a colour, and asks for whole rows of the box.
    """
    if smoothing is Smoothing.CLEAR_TYPE:
        return Layer(_rows_of_box(_merge(glyphs, area.box, smoothing), area, ink), 0, contrast=contrast, ink=ink)
    spans = []
    for x, top, mask in glyphs:
        width, pixels = mask.size[0], mask.pixels
        if smoothing is Smoothing.GRAY:
            pixels = pixels.translate(bytes(GRAY_LEVELS))
        charge_painting(len(pixels))
        for row in range(max(area.box[1] - top, 0), min(area.box[3] - top, mask.size[1])):
            for match in _RUNS.finditer(pixels, row * width, (row + 1) * width):
                at = x - row * width
                for start, end in area.runs(top + row, match.start() + at, match.end() + at):
                    spans.append((top + row, start, end, match[1][0]))
    if smoothing is Smoothing.NONE:
        # The rows of all glyphs take turns.
        spans = sorted((span[:3] for span in spans), key=lambda span: span[0])
        return Layer(_begun(spans, ink), 0, ink=ink)
    shares = [contrast_alpha(level, LEVELS, contrast) for level in range(LEVELS + 1)]
    spans = [(y, start, end, shares[level], number) for number, (y, start, end, level) in enumerate(spans)]
    return Layer(_begun(spans, ink), 0, TEXT_COVERAGE, ink=ink)


def _begun(spans: Iterable, ink: Ink) -> Iterator:
    """Spans for which GDI+ prepares the brush anew. It stays so until the last one."""
    ink.begin(None)
    yield from spans


def _rows_of_box(merged: tuple[int, int, Image.Image] | None, area: Area, ink: Ink) -> Iterator[ClearTypeRun]:
    ink.begin(None)
    if merged is None:
        return
    left, top, image = merged
    samples, width = image.tobytes().translate(CHANNEL_SAMPLES), 3 * image.width
    for row in range(image.height):
        for start, end in area.runs(top + row, left, left + image.width):
            at = row * width - 3 * left
            yield top + row, start, end, samples[at + 3 * start : at + 3 * end]


def _layers(
    merged: tuple[int, int, Image.Image], smoothing: Smoothing, color: int, contrast: int, *, boxed: bool
) -> list[Layer]:
    """``boxed`` adds the pixels that no glyph covers."""
    left, top, image = merged
    contrast = _limited(contrast, smoothing)
    if smoothing is not Smoothing.CLEAR_TYPE:
        image = image.point(GRAY_LEVELS)
    # Those of ClearType blend by its own rules, too.
    of_text = contrast if smoothing is Smoothing.CLEAR_TYPE else None
    blank = [Layer(_blanks(image, left, top), 0, contrast=of_text)] if boxed else []
    width, data = image.width * len(image.getbands()), image.tobytes()
    charge_bitmap_work(len(data) * SCAN_WORK)
    rows = [data[start : start + width] for start in range(0, len(data), width)]
    if smoothing is Smoothing.CLEAR_TYPE:
        runs = []
        for y, row in enumerate(rows, top):
            # A match could begin within a pixel, so the search goes from one pixel to the next.
            at = 0
            while at < width:
                if (match := _PIXELS.match(row, at)) is None:
                    at += 3
                    continue
                runs.append((y, left + at // 3, left + match.end() // 3, match[1].translate(CHANNEL_SAMPLES)))
                at = match.end()
        return [*blank, Layer(runs, color, contrast=contrast)]
    levels: dict[int, list[tuple[int, int, int]]] = {}
    for y, row in enumerate(rows, top):
        for match in _RUNS.finditer(row):
            levels.setdefault(match[1][0], []).append((y, left + match.start(), left + match.end()))
    if smoothing is Smoothing.NONE:
        return [*blank, *(Layer(runs, color) for runs in levels.values())]
    alpha = color >> 24
    for level, runs in sorted(levels.items()):
        share = divide_255(contrast_alpha(level, LEVELS, contrast) * alpha)
        blank.append(Layer(runs, share << 24 | color & 0xFFFFFF))
    return blank
