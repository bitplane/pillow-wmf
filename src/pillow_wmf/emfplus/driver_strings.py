"""``DrawDriverString``: glyphs at given positions, as GDI+ draws them on a bitmap.

GDI+ realizes the font for the transform in force and places bitmaps of its
glyphs. A font whose glyphs would be too large is filled as a path instead.
Layout, sizes, advances and the choice of a face follow GDI+ exactly, and so do
the pixels of unsmoothed text in a font without instructions. Smoothed edges
only look like Windows'.
"""

from collections import deque
from collections.abc import Iterator, Sequence
from functools import cached_property
from itertools import chain, islice, pairwise
from math import nan, sqrt

from ..font import FontFace
from ..objects import FontRequest
from ..text import FontCollection
from . import aliased
from .constants import DriverStringOption, FontStyle
from .drawing import DrawDriverString
from .east_asia import UPRIGHT
from .glyphs import Realization, Smoothing, design_advance
from .objects import Font
from .outline import extent
from .single import Matrix, PointF, RectF, add, f32, sub
from .text_engine import NO_GLYPH, Text, TextEngine, TextMode, font_scale, resolve, vector
from .text_layers import Layer


class _DriverText(Text):
    """The glyphs of one record, or some of them with one orientation."""

    def __init__(self, record: DrawDriverString, font: Font, face: FontFace, glyphs, stage, *of):
        super().__init__(font, face, glyphs, stage, *of)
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
        return vector(self.shape, x, 0.0) if self.shape is not None else (x, 0.0)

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
        cells = self.cells(compatible=realization.compatible)
        ways = {"from_ink": self.slants_from_ink(realization), "in_units": self.hangs_in_units(realization)}
        hung = {}
        for index in set(self.glyphs) - {NO_GLYPH}:
            width, height, top = cells(index)
            hung[index] = self.hung(index, (self.alone(index, width, realization), height, top), **ways)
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
        length = self.turned.x_scale
        if self.upright:
            cells = self.cells(compatible=realization.compatible)
            width = lambda index: cells(index)[1]  # noqa: E731
        elif realization.compatible:
            width = self.drawn_advance(self.em_linear(self.turned))
        else:
            width = self.drawn_design_advance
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
            across, down = self.hung(index, cells(index), matrix, as_path=True) if index != NO_GLYPH else (0.0, 0.0)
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


def driver_string_layers(
    engine: TextEngine,
    record: DrawDriverString,
    font: Font,
    stage: aliased.Stage,
    mode: TextMode = TextMode(),  # noqa: B008 - it cannot change
    *,
    page: float = 1.0,
    copy: bool = False,
) -> list[Layer]:
    """What a record paints, or ``UnsupportedOperation`` for text that cannot be drawn.

    ``stage`` gives the transform in force, the clip, the horizontal resolution
    and the brush; ``mode`` and not its grid decides about anti-aliasing.
    ``page`` is the pixels to a page unit, across. ``copy`` is for the mode ``SourceCopy``.
    """
    if copy and mode.smoothing is Smoothing.CLEAR_TYPE:
        return []  # GDI+ refuses the record, whatever the font.
    return [
        layer
        for text, realization in placed_driver_string(engine, record, font, stage, mode, page)
        for layer in engine.draw(text, realization, mode.contrast, copy=copy)
    ]


def placed_driver_string(
    engine: TextEngine, record: DrawDriverString, font: Font, stage: aliased.Stage, mode: TextMode, page: float
) -> Iterator[tuple[Text, Realization]]:
    """The glyphs of a record in their places. Only vertical text has several parts."""
    if font.style & (FontStyle.UNDERLINE | FontStyle.STRIKEOUT):
        return  # GDI+ refuses the record.
    left, top, right, bottom = stage.clip
    if left >= right or top >= bottom:
        return
    request, face = resolve(engine.fonts, font)
    glyphs = _glyphs(engine, record, request, face)
    make = lambda glyphs: _DriverText(  # noqa: E731
        record, font, face, glyphs, stage, font_scale(font.unit, stage.dpi, page), engine.fonts
    )
    if not (text := make(glyphs)).drawn():
        return
    spans, begin = _upright_spans(engine.fonts, record, face), None
    for start, end in pairwise(sorted({0, len(glyphs), *chain(*spans)})) if spans else ((0, len(glyphs)),):
        if spans:
            text = make(glyphs[start:end])
            text.positions = text.positions[start:end] if begin is None else (begin,)
            if (start, end) in spans:
                text.upright, variants = True, face.upright_metrics.variants
                text.glyphs = tuple(variants.get(index, index) for index in text.glyphs)
        realization = engine.realize(text, mode)
        if realization is None:
            return
        yield text, realization
        if spans and record.options & DriverStringOption.REALIZED_ADVANCE:
            begin = text.following(realization)


def _whole_text(engine: TextEngine, record: DrawDriverString, font: Font, stage: aliased.Stage, page: float):
    request, face = resolve(engine.fonts, font)
    glyphs = _glyphs(engine, record, request, face)
    return _DriverText(record, font, face, glyphs, stage, font_scale(font.unit, stage.dpi, page), engine.fonts)


def realized_positions(
    engine: TextEngine,
    record: DrawDriverString,
    font: Font,
    stage: aliased.Stage,
    mode: TextMode,
    *,
    page: float = 1.0,
) -> list[PointF] | None:
    """Where ``REALIZED_ADVANCE`` puts the glyphs of a record, in world units."""
    text = _whole_text(engine, record, font, stage, page)
    realization, inverse = engine.realize(text, mode), stage.matrix.inverse()
    if realization is None or inverse is None:
        return None
    (dx, dy), mapped = text.offset, inverse.mapper()
    places = (mapped(*place) for place in text.places(realization)[1:])
    return [text.positions[0], *((sub(x, dx), sub(y, dy)) for x, y in places)]


def driver_string_box(
    engine: TextEngine,
    record: DrawDriverString,
    font: Font,
    stage: aliased.Stage,
    mode: TextMode,
    *,
    page: float = 1.0,
) -> RectF | None:
    """The box in pixels around the cells of the glyphs, from the font's ascent to its descent."""
    text = _whole_text(engine, record, font, stage, page)
    face, realization = text.face, engine.realize(text, mode)
    if realization is None:
        return None
    metrics, matrix = face.design_metrics, stage.matrix.linear()
    if text.shape is not None:
        matrix = (text.shape @ matrix).linear()
    top, bottom, mapped = f32(-metrics.ascent * text.unit), f32(metrics.descent * text.unit), matrix.mapper()
    points = []
    for index, (x, y) in zip(text.glyphs, text.places(realization), strict=True):
        width = f32(design_advance(face, index, embolden=text.wider) * text.unit)
        cell = (0.0, top), (width, top), (0.0, bottom), (width, bottom)
        corners = (mapped(-down, across) if text.vertical else mapped(across, down) for across, down in cell)
        points += [(add(x, across), add(y, down)) for across, down in corners]
    left, top, right, bottom = extent(points)
    return left, top, sub(right, left), sub(bottom, top)


def _upright_spans(fonts: FontCollection, record: DrawDriverString, face: FontFace) -> set[tuple[int, int]]:
    """Where characters stay upright in vertical text. Glyphs never do."""
    wanted = DriverStringOption.CMAP_LOOKUP | DriverStringOption.VERTICAL
    if record.options & wanted != wanted or fonts.symbolic(face):
        return set()
    return {found.span() for found in UPRIGHT.finditer("".join(map(chr, record.glyphs)))}


def _glyphs(engine: TextEngine, record: DrawDriverString, request: FontRequest, face: FontFace) -> tuple[int, ...]:
    if not record.options & DriverStringOption.CMAP_LOOKUP:
        return record.glyphs
    # GDI+ looks up each UTF-16 code unit by itself, and links no other font.
    glyphs = engine.character_glyphs(face, "".join(map(chr, record.glyphs)))
    if 0 in glyphs:
        engine.fonts.report_missing(request, face)
    return glyphs
