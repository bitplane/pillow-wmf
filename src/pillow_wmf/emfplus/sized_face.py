"""A face at the size of a string: the widths, cells and places of its glyphs, in pixels and in units of 1/2048 em."""

from collections.abc import Callable, Container, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from itertools import accumulate
from math import floor

from ..font import FontFace
from ..font_scaler import OBLIQUE
from ..numeric import float32
from ..scripts import ARABIC, LATIN
from .glyphs import (
    CompatibleMeasures,
    Linear,
    Realization,
    Smoothing,
    bold_width,
    compatible_advances,
    design_advance,
    font_box,
    raster_em,
    sideways,
    upright_cell,
)
from .single import Matrix, PointF, add, divide, f32, rounded, sub, truncate_int
from .text_engine import Text, TextEngine, TextMode

IDEAL = 2048.0  # Units of a block to an em.
WHOLE = 0x10000


def _fallback_factor(original: FontFace, face: FontFace) -> float:
    """How much larger GDI+ makes a face that stands in for another one."""
    metrics, own = face.design_metrics, original.design_metrics
    units, theirs = float32(face.units_per_em), float32(original.units_per_em)
    above, below = float32(metrics.ascent / units), float32(metrics.descent / units)
    if not (above > 0 and below > 0):
        return 1.0
    ratio = float32(float32(float32(own.descent / theirs) + float32(own.ascent / theirs)) / float32(below + above))
    return 1.0 if ratio <= 1 else float32(1.1) if ratio >= 1.1 else ratio


def fixed(value: float) -> int:
    """16.16, with halves away from zero."""
    result = floor(abs(value) * WHOLE + 0.5)
    return -result if value < 0 else result


def _fixed_product(first: int, second: int) -> int:
    product = first * second
    return -(-product + 0x8000 >> 16) if product < 0 else product + 0x8000 >> 16


def cells_of_one(places: range) -> list[range]:
    """Cells of one glyph each, as horizontal text has them."""
    return [range(at, at + 1) for at in places]


def from_bases(offsets: list, advances: Sequence[int], attached: Mapping[int, int], cells: Sequence[range]) -> list:
    """The offsets of marks that GPOS attaches to an upright glyph that is not the last one in its cell.

    GPOS places them from the base with its own advance, which the layout gives to the cell's last glyph instead,
    so they keep that advance in their offsets.
    """
    result = list(offsets)
    if not attached:
        return result
    moved, places = {at for cell in cells for at in cell[:-1]}, list(accumulate(advances, initial=0))
    for mark, base in attached.items():
        if base in moved and base < mark < len(result):
            along, up = result[mark]
            result[mark] = along + places[mark] - places[base], up
    return result


class PlacedText(Text):
    """Glyphs with their places in pixels, or in world units if they are to become a path."""

    points: Sequence[PointF] = ()
    realization: Realization | None = None
    # For GDI's records: the characters with the first glyph of each, and all glyphs, also those that are not drawn, with
    # their places on the baseline before anything moves them.
    characters = ""
    clusters: Sequence[int] = ()
    every: Sequence[int] = ()
    track: Sequence[PointF] = ()

    def __init__(self, *args, vertical: bool = False):
        super().__init__(*args)
        self.vertical = vertical

    def placed(self, glyphs: Sequence[int], points: Sequence[PointF]) -> "PlacedText":
        result = PlacedText.__new__(PlacedText)
        vars(result).update(vars(self), glyphs=glyphs, points=points)
        return result

    def substitute(self, face: FontFace, original: FontFace) -> "PlacedText":
        """The font in a face that stands in for the original one, at a size that gives it a cell as high, or
        up to a tenth larger."""
        result = PlacedText(self.font, face, (), self.stage, self.scale, self.fonts, vertical=self.vertical)
        size = f32(self.size * _fallback_factor(original, face))
        result.size, result.unit = size, divide(size, float(face.units_per_em)) if size > 0 else 0.0
        return result

    def standing(self) -> "PlacedText":
        """The font for glyphs that stay upright in vertical text."""
        result = self.placed((), ())
        result.upright = True
        return result

    def origins(self, realization: Realization) -> Sequence[PointF]:
        return self.points

    world_origins = origins


@dataclass(frozen=True)
class Glyphs:
    """Glyphs in a row that are placed together, in units of the block."""

    glyphs: Sequence[int]
    advances: Sequence[int]
    # How far they are from their places in the direction of the text and upwards, if this is known for any.
    offsets: Sequence[tuple[int, int]] | None = None
    # What gives the same for whole pixels of a number to the em, from the advances without kerning.
    positioned: Callable[[Sequence[int], int], tuple[Sequence[int], Sequence[tuple[int, int]]]] | None = None
    # Glyphs without a width.
    empty: Container[int] = ()
    # Glyphs of combining marks, which are no letters for the length of a line.
    marks: Container[int] = ()
    script: int = LATIN
    # Whether the glyphs are not turned, in vertical text.
    upright: bool = False
    # Which of upright glyphs share a cell. All but the last one of a cell are ``empty``.
    cells: Sequence[range] = ()
    # Upright marks with the bases from whose origins GPOS places them, and widths in font units that cursive joins
    # give upright glyphs.
    attached: Mapping[int, int] = field(default_factory=dict)
    widths: Mapping[int, int] = field(default_factory=dict)
    # Glyphs whose advance in whole pixels is that of glyph 0.
    defaulted: Container[int] = ()


class SizedFace:
    """A face at the size of a text: the font's own, or one that stands in for it.

    It measures in font units, in units of the block, and in pixels as far as the
    transform allows.
    """

    def __init__(
        self, engine: TextEngine, text: PlacedText, mode: TextMode, tracking: float, scale: float | None = None
    ):
        self.engine, self.mode, self.tracking = engine, mode, tracking
        self.text = text  # The font at its size, without any glyphs.
        self.face: FontFace = text.face
        self.metrics = self.face.design_metrics
        self.units, self.size = self.face.units_per_em, text.size
        # Units of a block to one of the world, which a face that stands in for the font shares with it.
        self.scale = divide(IDEAL, self.size) if scale is None else scale
        # An em and a font unit in units of the block. A division of
        # ``em`` can give another font unit, so the two do not replace each other.
        self.em = f32(self.size * self.scale)
        self.unit = f32(divide(self.size, float(self.units)) * self.scale)
        self._known: dict[tuple[int, bool], int] = {}
        self._measured: dict[bool, Callable[[int], tuple[int, int, int]]] = {}
        self._pixels: dict[bool, tuple[Callable[[int], int], float, float]] = {}

    def substitute(self, face: FontFace) -> "SizedFace":
        """Another face in the place of this one."""
        return SizedFace(self.engine, self.text.substitute(face, self.face), self.mode, self.tracking, self.scale)

    def realize(self, *, upright: bool = False) -> bool:
        """Find out how the face is drawn, also ``upright`` in vertical text. False if it is not drawn at all."""
        self.text.realization = self.engine.realize(self.text, self.mode)
        if self.text.realization is None:
            return False
        if upright:
            self.upright = self.text.standing()
            self.upright.realization = self.engine.realize(self.upright, self.mode)
            return self.upright.realization is not None
        return True

    def cmap(self, characters: str) -> list[int]:
        """The glyphs of single characters."""
        return list(self.engine.character_glyphs(self.face, characters))

    @cached_property
    def blank(self) -> int:
        """The glyph of a space."""
        return self.cmap(" ")[0]

    @property
    def grid_fitted(self) -> bool:
        return self.mode.fitted

    @property
    def natural(self) -> bool:
        return self.mode.smoothing is Smoothing.CLEAR_TYPE

    def cell(self) -> tuple[int, int]:
        """The rows of pixels above and below the baseline that the font needs, for upright text."""
        down = fixed(self.text.baseline.m22)
        top, bottom = _fixed_product(down, -self.metrics.ascent), _fixed_product(down, self.metrics.descent)
        if down < 1:
            return bottom, top  # Upside down.
        if self.grid_fitted:
            # The font can have measured what its instructions do.
            entry = self.face.device_metrics.get(_fixed_product(down, self.units))
            if entry is not None:
                top, bottom = min(top, -entry[0]), max(bottom, -entry[1])
        return top, bottom

    def cell_height(self, text: Text | None = None) -> int:
        matrix = (text or self.text).turned
        if matrix.m12 or matrix.m21:
            linear = matrix.m11, matrix.m12, matrix.m21, matrix.m22
            return (font_box(self.face, linear, oblique=self.text.italic) or (0, 0))[1]
        top, bottom = self.cell()
        return bottom - top

    @cached_property
    def underline(self) -> tuple[int, int]:
        """The place below the baseline and the thickness of the face's underline, in units of the block."""
        under, thickness = self.metrics.underline
        return rounded(f32(-under * self.unit)), rounded(f32(thickness * self.unit))

    def nominal_width(self, glyph: int, script: int, *, upright: bool = False) -> int:
        """The width of a character by itself. GDI+ takes Arabic ones for narrower, as they join."""
        factor = f32(self.unit * self.tracking)
        if script == ARABIC:
            factor *= 0.4
        width = upright_cell(self.face, glyph)[0] if upright else self.face.design_advances.get(glyph, 0)
        return rounded(f32(width * factor))

    @property
    def thickened(self) -> bool:
        """Whether simulated bold makes glyphs wider in a block."""
        return self.text.bold and self.text.wider

    @property
    def thickened_design(self) -> bool:
        """Whether it does so in font units. GDI+ measures other fonts without it."""
        return self.thickened and self.units == IDEAL

    @cached_property
    def ideal_unit(self) -> float:
        return float32(f32(self.units * divide(self.em, float(self.units))) / self.units)

    def design_width(self, index: int, *, bold: bool, upright: bool) -> int:
        """An advance in units of the font, with the simulated bold of upright glyphs in any case."""
        if upright:
            return upright_cell(self.face, index, embolden=self.text.wider)[0]
        return design_advance(self.face, index, embolden=bold)

    def ideal_units(self, width: int, *, upright: bool = False) -> int:
        """An advance in units of the font as one in those of the block, with the tracking."""
        value = rounded(f32(float32(width * self.ideal_unit) * self.tracking))
        # GDI+ itself makes the glyphs of simulated bold wider, by the same number whatever the size.
        bold = self.thickened and not self.thickened_design and not upright
        wider = (2 * self.units - 1) // 100 if bold else 0
        return value + wider if value else 0

    def ideal_width(self, index: int, *, upright: bool = False) -> int:
        if (index, upright) not in self._known:
            width = self.design_width(index, bold=self.thickened_design, upright=upright)
            self._known[index, upright] = self.ideal_units(width, upright=upright)
        return self._known[index, upright]

    def compatible_advance(self, linear: Linear) -> Callable[[int], int]:
        """Advances of whole pixels as font units."""
        return compatible_advances(self.face, self.size, linear, embolden=self.text.wider, natural=self.natural)

    @cached_property
    def realized_advance(self) -> Callable[[int], int]:
        """Advances in font units of the font as it is drawn."""
        face, bold = self.text.drawn_face, self.text.drawn_wider
        if self.text.realization.compatible:
            linear = self.text.em_linear(self.text.turned)
            return compatible_advances(face, self.size, linear, embolden=bold, natural=self.natural, drawn=True)
        return self.text.drawn_design_advance

    def _pixel_advance(self, upright: bool) -> tuple[Callable[[int], int], float, float]:
        """Advances in font units, the pixels to such a unit, and back to world units."""
        if upright not in self._pixels:
            self._pixels[upright] = self._pixel_measures(upright)
        return self._pixels[upright]

    def _pixel_measures(self, upright: bool) -> tuple[Callable[[int], int], float, float]:
        matrix, small = self.text.stage.matrix, 2.0**-16
        m11, m12, m21, m22 = (abs(value) for value in (matrix.m11, matrix.m12, matrix.m21, matrix.m22))
        factor = 1.0
        if m12 < small and m21 < small:
            sides = m11, m22
        elif m11 < small and m22 < small:
            sides = m12, m21
        else:
            sides = 0.0, 1.0
        if abs(float32(sides[0] - sides[1])) < small:
            factor = float32(float32(self.size * sides[0]) / self.units)
        whole = float32(factor * self.units)
        linear = matrix.m11, matrix.m12, matrix.m21, matrix.m22
        advance = self.compatible_advance(linear)
        if upright:
            found = CompatibleMeasures.create(
                self.face, self.size, sideways(linear), embolden=self.text.wider, natural=self.natural
            )
            if found is None:
                advance = lambda index: upright_cell(self.face, index, embolden=self.text.wider)[0]  # noqa: E731
            else:
                advance = lambda index: self.units * found.cell(index)[0] + 0x8000 >> 16  # noqa: E731
        return (
            advance,
            factor,
            float32(self.size / whole) if whole else 0.0,
        )

    def bearings(
        self,
        glyphs: Sequence[int],
        cells: Sequence[range],
        *,
        backward: bool = False,
        upright: bool = False,
        attached: Container[int] = (),
    ) -> tuple[int, int]:
        """What all ink leaves free at the begin and the end of a text, or less than nothing, in 1/16 pixels.

        The text is the glyphs that are in ``cells``. ``backward`` is for text whose begin is on the right. Upright
        glyphs in vertical text have the measures of horizontal ones, though of a font that DirectWrite takes for
        turned.
        """
        text = self.upright if upright else self.text
        realization, matrix = text.realization, text.turned
        scale = matrix.x_scale
        limit = self.cell_height(text) * 32
        if realization.compatible:
            measures = self._compatible_measures(upright)
        else:
            measures = self._design_measures()
        known: dict[int, tuple[int, int, int]] = {}
        cell_of = text.cells(compatible=realization.compatible) if upright and attached else None

        def heights(index: int) -> int:
            """The height of an upright glyph's cell in 1/16 pixels."""
            return truncate_int(f32(f32(cell_of(index)[1] * scale) * 16.0))

        def sixteenths(index: int) -> tuple[int, int, int]:
            if index not in known:
                left, width, right = measures(index)
                known[index] = (
                    -truncate_int(f32(f32(left * scale) * -16.0)),
                    truncate_int(f32(f32(width * scale) * 16.0)),
                    -truncate_int(f32(f32(right * scale) * -16.0)),
                )
            return known[index]

        def least(order: Iterable[range], side: int, *, ending: bool) -> int:
            result, position = limit, 0
            for cell in order:
                if position >= limit:
                    break
                # A cell is as long as the longest of its glyphs. Each is measured as if it ended where the cell
                # ends, and a mark that GPOS attaches the height of its own cell before that.
                longest = max(sixteenths(glyphs[at])[1] for at in cell)
                for at in cell:
                    measure = sixteenths(glyphs[at])
                    early = heights(glyphs[at]) if at in attached else 0
                    result = min(result, position + measure[side] + (early if ending else longest - measure[1]))
                position += longest
            return result

        before, after = (2, 0) if backward else (0, 2)
        return least(cells, before, ending=False), least(reversed(cells), after, ending=True)

    def _design_measures(self, level: bool = False, upright: bool = False) -> Callable[[int], tuple[int, int, int]]:
        """Those of the font itself.

        A simulated italic slants the box of a glyph, or its outline if the text is ``level``. It slants
        ``upright`` ones across the line, which leaves these measures alone.
        """
        face, bold, italic = self.face, self.text.wider, self.text.italic and not (level and upright)

        def measures(index: int) -> tuple[int, int, int]:
            width = design_advance(self.face, index, embolden=bold)
            if index not in face.ink_spans:
                return 0, width, width
            (left, right), (bottom, top) = face.design_spans[index], face.design_heights[index]
            after = face.design_advances.get(index, 0) - right
            if bold:
                # Simulated bold leaves the bearings as they are, but makes glyphs higher.
                wider = bold_width(face)
                top, after = top + wider, after - (0 if width else wider)
            if italic and level:
                left, leaned = face.leaned_spans[index]
                after += right - leaned
            elif italic:
                left, after = left + (bottom * OBLIQUE >> 16), after - (top * OBLIQUE >> 16)
            return left, width, after

        return measures

    def _compatible_measures(self, upright: bool) -> Callable[[int], tuple[int, int, int]]:
        """The same of glyphs that are drawn with whole pixels."""
        if upright in self._measured:
            return self._measured[upright]
        units, linear = self.units, self.text.em_linear(self.text.turned)
        found = CompatibleMeasures.create(
            self.face,
            self.size,
            sideways(linear) if upright else linear,
            embolden=self.text.wider,
            natural=self.natural,
            oblique=self.text.italic,
            upright=upright,
        )
        if found is None:
            level = not all(raster_em(self.size, linear, whole=True)[0])
            return self._design_measures(level, upright)

        def measures(index: int) -> tuple[int, int, int]:
            width, (left, right) = found.advance(index), found.ink(index)
            return tuple(units * value + 0x8000 >> 16 for value in (left, width, width - right))

        self._measured[upright] = lru_cache(None)(measures)
        return self._measured[upright]

    def fitted(self, run: Glyphs) -> tuple[list[int], list[tuple[int, int]] | None]:
        """Advances and offsets of whole pixels, in units of the block."""
        advance, factor, back = self._pixel_advance(run.upright)
        pixels = {index: advance(index) for index in {*run.glyphs, *([0] if run.defaulted else [])}}
        if factor != 1:
            pixels = {index: floor(float32(units * factor) + 0.5) for index, units in pixels.items()}
        in_block = lambda value: rounded(f32(float32(value * back) * self.scale))  # noqa: E731
        advances = [pixels[0 if at in run.defaulted else index] for at, index in enumerate(run.glyphs)]
        offsets = None
        if run.positioned is not None:
            moved, offsets = run.positioned(advances, floor(float32(factor * self.units) + 0.5))
            advances[: len(moved)] = moved
            offsets = from_bases(offsets, advances, run.attached, run.cells)
            offsets = [tuple(map(in_block, offset)) for offset in offsets]
            offsets += [(0, 0)] * (len(advances) - len(offsets))
        for cell in run.cells:
            if len(cell) > 1:
                advances[cell[-1]] = max(pixels[run.glyphs[at]] for at in cell)
        return [0 if at in run.empty else in_block(value) for at, value in enumerate(advances)], offsets

    def side_by_side(self, run: Glyphs, offsets: Sequence[tuple[int, int]] | None) -> list[tuple[int, int]]:
        """The offsets of upright glyphs fitted to the grid, with the glyphs of a cluster side by side across the column.

        GDI+ has them from DirectWrite, which turns a cluster of sideways glyphs in whole pixels: the middle of each
        glyph is half its own width, rounded down, after its pen, and the pens begin half the cluster's advances,
        rounded down, before the middle of the column. A simulated italic moves each glyph down the column by its
        middle's lean, in whole pixels. Each glyph then hangs by its own width.
        """
        cell_of = self.upright.cells(compatible=True, natural=self.natural)
        _, factor, back = self._pixel_advance(True)
        pixels = (lambda units: floor(float32(units * factor) + 0.5)) if factor != 1 else (lambda units: units)
        glyphs, widths = run.glyphs, run.widths
        result = list(offsets) if offsets else [(0, 0)] * len(glyphs)
        in_block = lambda value: rounded(f32(float32(value * back) * self.scale))  # noqa: E731
        lean = OBLIQUE if self.upright.italic else 0
        for cell in run.cells:
            if len(cell) == 1:
                continue
            advances = [0 if at in run.marks else pixels(widths.get(at, cell_of(glyphs[at])[0])) for at in cell]
            pen = 1 - sum(advances) >> 1
            for at, advance in zip(cell, advances, strict=True):
                if at in run.attached:
                    continue  # It keeps its place by the anchors.
                middle = (pixels(cell_of(glyphs[at])[0]) >> 1) + pen
                along, up = result[at]
                result[at] = along + in_block(lean * middle + 0x8000 >> 16), up + in_block(middle)
                pen += advance
        return result

    def hung(self, run: Glyphs, points: list[PointF], *, as_path: bool) -> list[PointF]:
        """The origins of upright glyphs, which hang from the line in their cells.

        The glyphs of a cluster stand side by side as in horizontal text, and the cluster in the middle of its cell.
        In whole pixels they are ``side_by_side`` already, and each glyph hangs by its own width. Attached marks keep
        their places from their bases' origins.
        """
        glyphs, marks, widths = run.glyphs, run.marks, run.widths
        text, realization = self.upright, self.upright.realization
        compatible = realization.compatible and not as_path
        cell_of = text.cells(compatible=compatible, natural=self.natural)
        matrix = text.baseline
        ways = {"from_ink": text.slants_from_ink(realization), "in_units": text.hangs_in_units(realization)}
        if as_path:
            # Glyphs that are paths have widths in the font's own direction with the tracking, as advances have.
            unit = divide(self.size, float(self.units))
            matrix = Matrix(f32(unit * self.tracking), 0.0, 0.0, unit)
        result = []
        for cell in run.cells:
            first, alone = cell[0], len(cell) == 1
            if compatible and not alone:
                hangs = [cell_of(glyphs[at])[0] for at in cell]
            else:
                sizes = [0 if at in marks else widths.get(at, cell_of(glyphs[at])[0]) for at in cell]
                if alone and first not in widths and first not in marks and not as_path:
                    sizes = [text.alone(glyphs[first], sizes[0], realization)]
                # Centring a cluster narrower by twice the pen moves the glyph along by the pen.
                *pens, width = accumulate(sizes, initial=0)
                hangs = [width - 2 * pen for pen in pens]
            for at, hang in zip(cell, hangs, strict=True):
                # A mark hangs as the first glyph of its cluster.
                _, height, top = cell_of(glyphs[first if at in marks else at])
                across, down = text.hung(glyphs[at], (hang, height, top), matrix, **ways, as_path=as_path)
                x, y = points[at]
                result.append((add(x, across), add(y, down)))
        for mark, at in run.attached.items():
            # The mark's offset from its place already holds its way from its base's.
            (x, y), (left, top) = result[at], points[at]
            result[mark] = add(x, sub(points[mark][0], left)), add(y, sub(points[mark][1], top))
        return result
