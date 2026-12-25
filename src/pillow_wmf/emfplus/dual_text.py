"""The GDI records of text in dual files."""

from collections.abc import Callable, Iterable, Iterator, Sequence, Set
from contextlib import contextmanager, nullcontext
from dataclasses import astuple, dataclass, replace
from functools import partial
from itertools import chain, pairwise
from math import atan2, ceil, degrees, floor, hypot, inf

from ..constants import ETO_RTLREADING, GM_ADVANCED, SYSTEM_FONT, TA_BASELINE
from ..emf.recorder import Recorder
from ..font_requests import OUT_TT_ONLY_PRECIS
from ..font_scaler import OBLIQUE
from ..gdi import Handle
from ..objects import FontRequest, GlyphIndices, UnicodeText
from ..text import FontFace
from ..world import MWT_LEFTMULTIPLY
from . import aliased, drawing
from .areas import Box
from .brushes import Brush, HatchBrush, LinearGradientBrush, PathGradientBrush, SolidBrush, TextureBrush
from .constants import CombineMode, DriverStringOption, FontStyle, TextRenderingHint, UnitType
from .driver_strings import placed_driver_string
from .dual_bitmaps import on_paper
from .dual_canvas import OPAQUE, Paint, gdi_color, pattern_level
from .dual_leftovers import DEFAULT_MITER_LIMIT
from .dual_lines import SCALE, Lines
from .dual_shaping import NO_CHARACTER, SPACES, Shaper
from .dual_strokes import Strokes
from .glyphs import Smoothing
from .image_files import load_image
from .images import Bitmap
from .inks import PatternInk, SolidInk
from .objects import Font, StringFormat
from .outline import Outline, bounds, polyline
from .penstyle import PenStyle
from .pixels import PixelSource
from .scan import polygons
from .single import IDENTITY, Matrix, PointF, f32, pixels_around, rounded
from .state import State
from .string_layout import Rule
from .table import ObjectTable
from .text_engine import MEDIUM, Realization, Text, TextEngine, TextMode

TEXT_QUALITY = {
    TextRenderingHint.SYSTEM_DEFAULT: 0,
    TextRenderingHint.SINGLE_BIT_PER_PIXEL_GRID_FIT: 3,
    TextRenderingHint.SINGLE_BIT_PER_PIXEL: 3,
    TextRenderingHint.ANTIALIAS_GRID_FIT: 4,
    TextRenderingHint.ANTIALIAS: 4,
    TextRenderingHint.CLEAR_TYPE_GRID_FIT: 5,
}
TINY = 5  # The em of text whose letters end up elsewhere if they stand on whole pixels.
SMALL = 20  # The em of text whose strokes are about a pixel wide.
LARGE = 60  # The em of text whose bold letters are some pixels higher than ClearType makes them.
THIN = 1.5  # The pixels of strokes that need the hints of the font to look alike, and from less than one, to show.
MIRRORED = Matrix(-1.0, 0.0, 0.0, 1.0)
HALF_BACK = Matrix(1.0, 0.0, 0.0, 1.0, -0.5, -0.5)  # Shapes have the middle of a pixel where letters have its corner.


def _text_color(brush: Brush) -> int:
    """The one colour that text has in GDI."""
    if isinstance(brush, SolidBrush):
        return gdi_color(brush.color)
    if isinstance(brush, HatchBrush):
        return gdi_color(_mean(brush.foreground, brush.background))
    if isinstance(brush, LinearGradientBrush):
        return gdi_color(brush.colors[0])
    if isinstance(brush, PathGradientBrush):
        return gdi_color(_mean(brush.center_color, (*brush.surround_colors, 0xFFFFFFFF)[0]))
    return 0x808080  # Whatever a texture is.


def _colours(brush: Brush) -> tuple[int, ...]:
    """The colours that a brush without an image has."""
    if isinstance(brush, SolidBrush):
        return (brush.color,)
    if isinstance(brush, HatchBrush):
        return brush.foreground, brush.background
    preset = brush.preset_colors.colors if brush.preset_colors else ()
    if isinstance(brush, LinearGradientBrush):
        return *brush.colors, *preset
    return brush.center_color, *brush.surround_colors, *preset


def _fits(family: str, upright: bool) -> bool:
    """Whether GDI has room for the name of a font, which begins with an ``@`` for upright text."""
    return len(("@" * upright + family).encode("utf-16-le")) <= 62


def _along(text: Text) -> Matrix:
    """Font units to pixels, with the first axis along the line."""
    matrix = text.baseline
    return Matrix(matrix.m21, matrix.m22, -matrix.m11, -matrix.m12) if text.vertical else matrix


def _size(text: Text) -> float:
    """The pixels of the em, down."""
    matrix = text.baseline
    return hypot(matrix.m21, matrix.m22) * text.face.units_per_em


def _area(matrix: Matrix) -> float:
    return matrix.m11 * matrix.m22 - matrix.m12 * matrix.m21


def _crooked(matrix: Matrix, units: int) -> int:
    """The em for text that no font of GDI has without a transform, as it is sheared or wider than high, or else 0.

    What moves nothing in the em by half a pixel is left out.
    """
    wide, high = hypot(matrix.m11, matrix.m12) * units, hypot(matrix.m21, matrix.m22) * units
    lean = (matrix.m11 * matrix.m21 + matrix.m12 * matrix.m22) * units * units / wide
    return ceil(max(wide, high)) if max(abs(wide - high), abs(lean)) >= 0.5 else 0


def _mean(one: int, other: int) -> int:
    pairs = zip(one.to_bytes(4, "little"), other.to_bytes(4, "little"), strict=True)
    return int.from_bytes(bytes(first + second + 1 >> 1 for first, second in pairs), "little")


@dataclass(frozen=True)
class _Written:
    """The glyphs of a run and the characters that they are for, if those are known."""

    glyphs: Sequence[int]
    characters: str | None
    clusters: Sequence[int]  # The first glyph of each character.

    def pieces(self) -> list[tuple[int, int, int, int]]:
        """What stays together: the first glyph and the one after the last, and the same of the characters."""
        starts = [
            at for at, first in enumerate(self.clusters) if not at or self.clusters[at - 1] != first < len(self.glyphs)
        ]
        firsts = [self.clusters[at] for at in starts]
        return list(
            zip(firsts, [*firsts[1:], len(self.glyphs)], starts, [*starts[1:], len(self.clusters)], strict=True)
        )

    def inked(self, face: FontFace) -> set[int]:
        """The places of the glyphs that have any ink."""
        return {place for place, index in enumerate(self.glyphs) if index in face.ink_spans}

    def part(self, first: int, last: int) -> UnicodeText | GlyphIndices:
        if self.characters is None:
            return GlyphIndices(tuple(self.glyphs[first:last]))
        return UnicodeText(self.characters[first:last])


# What a font was asked for, and its handle.
MadeFont = tuple[tuple[object, ...], Handle]


def _corners(matrix: Matrix, origin: PointF, across: PointF, up: PointF) -> list[PointF]:
    """The corners of a part of a glyph that stands at a pixel, from its design units."""
    x, y = origin
    return [(x + a * matrix.m11 - u * matrix.m21, y + a * matrix.m12 - u * matrix.m22) for a in across for u in up]


def _pixels_of(points: Iterable[PointF]) -> Box:
    (left, right), (top, bottom) = ((min(edges), max(edges)) for edges in zip(*points, strict=True))
    return pixels_around((left, top, right - left, bottom - top))


def _origins(text: Text, realization: Realization) -> list[PointF]:
    """The pixels where GDI+ draws the glyphs of a text."""
    if realization.source is None:
        return text.stage.matrix.transform(text.world_origins(realization))
    return text.origins(realization)


class Texts(Strokes):
    """Draws text with the fonts of GDI, and as shapes where those have other glyphs."""

    def __init__(
        self,
        recorder: Recorder,
        surface: Box,
        engine: TextEngine,
        load: Callable[[Bitmap], PixelSource | None] = load_image,
        as_windows: bool = False,
    ):
        super().__init__(recorder, surface, load, as_windows)
        self.engine = engine
        self.shaper = Shaper(engine.fonts)
        self._characters: dict[int, tuple[FontFace, dict[int, str]]] = {}  # Those of glyphs, by the identity of a face.
        self._font: MadeFont | None = None
        self._fonts: list[MadeFont | None] = []  # Those of the states around, which are saved.
        self.font = self.stock(SYSTEM_FONT)

    def at_depth(self, depth: int) -> tuple:
        """The records when the file itself saves or restores a state, so that this many are saved."""
        before = len(self.gdi.records)
        self._keep_font(depth)
        return tuple(self.gdi.records[before:])

    def _keep_font(self, depth: int) -> None:
        """Go to the font of the state at this depth: each saved state has its own, which Windows deletes with it."""
        while len(self._fonts) < depth:
            self._fonts.append(self._font)
            self._font = None
        while len(self._fonts) > depth:
            if self._font is not None:
                self.gdi.delete_object(self._font[1])
            self._font = self._fonts.pop()

    def _text(self, record: drawing.DrawString | drawing.DrawDriverString, state: State, objects: ObjectTable) -> None:
        if (brush := objects.brush(record)) is None or (font := objects.get(record.font, Font)) is None:
            return
        if not self.as_windows and self._transparent(brush):
            return
        coordinates, mode, boxed = state.coordinates, state.text, state
        device = coordinates.device
        page, _ = device.page(coordinates.unit, coordinates.scale)
        stage = aliased.Stage(coordinates.matrix, state.clip.area, SolidInk(0), device.dpi_x, None, device.dpi_y)
        if isinstance(record, drawing.DrawString):
            from .strings import placed_string  # Most files have none to lay out.

            format = objects.get(record.format, StringFormat)
            characters = record.text
            # Windows records a simple line with kerning, but draws it without.
            simple = not self.as_windows
            first, items, box = placed_string(self.engine, record, format, font, stage, mode, page, simple)
            if box is not None:
                clip = state.clip.set_rectangle(box, CombineMode.INTERSECT, coordinates.matrix)
                boxed = replace(state, clip=clip)
            parts = [(item, getattr(item, "realization", None)) for item in items]
        else:
            characters = "".join(map(chr, record.glyphs))
            parts = [*placed_driver_string(self.engine, record, font, stage, mode, page)]
            first = parts[0][0] if parts else None
        paint = self._ink(brush, state)
        for item, realization in parts:
            if isinstance(item, Rule):
                style = PenStyle(item.width, UnitType.PIXEL, miter_limit=DEFAULT_MITER_LIMIT)
                self._stroke(paint, polyline((item.start, item.end)), style, coordinates.matrix, boxed)
                continue
            string = isinstance(record, drawing.DrawString)
            points = item.track if string else item.places(realization)
            if string and realization.source is None:
                points = [item.stage.matrix.mapper()(*point) for point in points]
            if string:
                run = _Written(item.every, item.characters, item.clusters)
            elif record.options & DriverStringOption.CMAP_LOOKUP:
                run = _Written(item.glyphs, characters[: len(item.glyphs)], range(len(item.glyphs)))
                characters = characters[len(item.glyphs) :]
            else:
                run = _Written(item.glyphs, self._named(item), range(len(item.glyphs)))
            inked = run.inked(item.face)
            if not _area(_along(item)) or not inked:
                continue
            cells = self._cells(item, run.glyphs, points, string)
            family = self._family(item, first)
            if self.as_windows:
                if _fits(family, item.vertical):
                    box, color = self._recorded_box(item, points), _text_color(brush)
                    self._run(item, realization, run, points, box, string, family, color, mode, boxed)
                continue
            if state.blend.copy and mode.smoothing is Smoothing.CLEAR_TYPE:
                continue  # GDI+ draws no such text.
            within = state if boxed.clip.area.encloses(self._ink_box(item, realization)) else boxed
            shown = self._shown(paint, within, cells)
            if isinstance(shown, int) and (_size(item) < SMALL or not self._drawn(cells)) and pattern_level(shown):
                shown = on_paper(shown)  # The pixels of a pattern would leave little of thin strokes.
            if not pattern_level(shown) or not within.clip.area.overlaps(cells):
                continue
            plain = isinstance(shown, int) and pattern_level(shown) == OPAQUE and _fits(family, item.upright)
            shapes = self._other_glyphs(item, run) & inked if plain else inked
            if inked - shapes:
                color = gdi_color(shown)
                edges = tuple(zip(self._texts or cells, cells, strict=True))
                self._texts = *map(min, edges[:2]), *map(max, edges[2:])
                shapes = self._run(item, realization, run, points, cells, string, family, color, mode, within, shapes)
                shapes &= inked
            if shapes:
                if string:  # GDI+ leaves out some marks.
                    shapes = {place for place, at in enumerate(item.shown) if at in shapes}
                self._glyph_shapes(item, realization, shapes, shown, mode, within)

    def _square(self) -> bool:
        """Whether the pixels are, as GDI draws letters wider or narrower than GDI+ if they are not."""
        device = self.gdi.device
        (wide, high), (across, down) = device.pixels, device.millimetres
        return abs(wide * down / (high * across) - 1) < 0.02

    def _family(self, text: Text, first: Text | None) -> str:
        """The family that GDI is asked for: the file's own where that is missing, and GDI has the same one instead."""
        if not self.as_windows and first is not None and text.face is first.face:
            request = FontRequest(face_name=text.font.family.split("\0", 1)[0][:31], charset=1)
            fonts = self.engine.fonts
            if fonts.supplied_face(request) is None and fonts.resolve(request).family == text.face.family:
                return request.face_name
        return text.face.family

    def _named(self, text: Text) -> str | None:
        """Characters for glyphs that a file has only the numbers of, or None if its font is missing.

        Programs can search them, and those that aren't Windows take the numbers for characters. Glyphs that no
        character has get ``NO_CHARACTER``.
        """
        fonts, face = self.engine.fonts, text.face
        if self.as_windows or fonts.symbolic(face):
            return None
        asked = text.font.family.split("\0", 1)[0]
        supplied = fonts.supplied_face(FontRequest(face_name=asked[:31], charset=1))
        if asked.casefold() != face.family.casefold() and (supplied is None or supplied.family != face.family):
            return None
        if id(face) not in self._characters:
            # The first of several is the usual one, but for controls.
            codes = sorted((code for code in face.cmap if 0x20 <= code < 0xFFFF), reverse=True)
            self._characters[id(face)] = face, {face.cmap[code]: chr(code) for code in codes}
        known = self._characters[id(face)][1]
        return "".join(known.get(index, NO_CHARACTER) for index in text.glyphs)

    def _transparent(self, brush: Brush) -> bool:
        if not isinstance(brush, TextureBrush):
            return not any(color >> 24 for color in _colours(brush))
        if not isinstance(brush.image, Bitmap) or (source := self._load(brush.image)) is None:
            return False
        return not any(any(source.straight_row(y)[3 : 4 * source.width : 4]) for y in range(source.height))

    @staticmethod
    def _other_glyphs(text: Text, run: _Written) -> set[int]:
        """The places of the glyphs that GDI has others for in upright text."""
        if not text.upright:
            return set()
        face = text.face.vertical_face
        if face is None or text.italic or text.backward or _crooked(_along(text), text.face.units_per_em):
            return {*range(len(run.glyphs))}
        result = {place for place, index in enumerate(run.glyphs) if index not in face.turned}
        if run.characters is not None:
            for first, last, start, end in run.pieces():
                # GDI puts marks on a character, but joins no characters in upright text.
                known = last - first > 1 or (
                    face.cmap.get(ord(run.characters[start])) == run.glyphs[first] and first not in text.moved
                )
                if last - first < end - start or not known:
                    result.update(range(first, last))
        return result

    def _glyph_shapes(
        self, text: Text, realization: Realization, places: set[int], paint: Paint, mode: TextMode, state: State
    ) -> None:
        """Fill the outlines of the glyphs at these places, or their pixels if they are small or have thin strokes."""
        outline, pixels = None, None
        if realization.source is not None and (_size(text) < SMALL or self._thinnest(text, realization, places) < THIN):
            hint = "SINGLE_BIT_PER_PIXEL_GRID_FIT" if mode.fitted else "SINGLE_BIT_PER_PIXEL"
            pixels = self.engine.pixels(text, replace(mode, hint=TextRenderingHint[hint]), places)
        if pixels is None:
            outline, matrix = self.engine.outline(text, realization, places)
            if realization.source is not None:
                matrix = matrix @ HALF_BACK
        else:
            boxes = pixels.boxes  # The outline of all has slopes, which show when a program enlarges it.
            corners = (((x0, y0), (x1, y0), (x1, y1), (x0, y1)) for x0, y0, x1, y1 in boxes)
            outline, matrix = Outline(tuple(chain(*corners)), b"\0\1\1\x81" * len(boxes)), IDENTITY
        if not outline.points or not aliased.drawable(box := bounds(outline.points, matrix)):
            return

        def filled(scale):
            return [Lines.of(outline, matrix, scale)]

        around = pixels_around(box)
        if isinstance(paint, PatternInk):
            self._paint_shape(paint, state, around, outline, matrix)
        else:
            self._fill(paint, state, around, filled)

    def _thinnest(self, text: Text, realization: Realization, places: set[int]) -> float:
        """The pixels across the strokes of the glyph that has the thinnest: twice its area for its edge."""
        result = inf
        for place in {text.glyphs[place]: place for place in places}.values():
            area = edge = 0.0
            for points, _ in polygons(*self.engine.outline(text, realization, {place})):
                for (x0, y0), (x1, y1) in pairwise([*points, points[0]]):
                    area += (x0 * y1 - x1 * y0) / 2
                    edge += hypot(x1 - x0, y1 - y0)
            if edge:
                result = min(result, 2 * abs(area) / edge / 16)
        return result

    @staticmethod
    def _advance(text: Text, index: int, mode: TextMode, turned: bool) -> int:
        """How far a glyph goes in whole pixels, which GDI+ has from GDI's font of whole pixels if it fits text."""
        matrix = text.baseline
        wide = text.drawn_design_advance(index) * hypot(matrix.m11, matrix.m12)
        if not mode.fitted:
            return rounded(wide)
        height, face = hypot(matrix.m21, matrix.m22) * text.face.units_per_em, text.face
        em = rounded(height) * (face.units_per_em / (face.ascent + face.descent) if turned else 1)
        return ceil(wide / height * em - 0.5) + text.bold

    @staticmethod
    def _cells(text: Text, glyphs: Sequence[int], points: Sequence[PointF], characters: bool) -> Box:
        """The pixels of the cells of glyphs, with the space beside them that a string has."""
        matrix, metrics = _along(text), text.face.design_metrics
        beside = text.face.units_per_em / 6 if characters else 0
        corners = [
            corner
            for index, point in zip(glyphs, points, strict=True)
            for corner in _corners(
                matrix,
                point,
                (-beside, text.drawn_design_advance(index) + beside),
                (metrics.ascent, -metrics.descent),
            )
        ]
        return _pixels_of(corners)

    @staticmethod
    def _ink_box(text: Text, realization: Realization) -> Box:
        """The pixels that the ink of glyphs can reach."""
        matrix, face = text.turned, text.face
        points = _origins(text, realization)
        corners = []
        for index, point in zip(text.glyphs, points, strict=True):
            if index in face.ink_spans:
                (left, right), (bottom, top) = face.ink_spans[index], face.ink_heights[index]
                more = (
                    face.units_per_em / 40 * text.bold + 0.34 * max(map(abs, (left, right, bottom, top))) * text.italic
                )
                corners += _corners(matrix, point, (left - more, right + more), (bottom - more, top + more))
        return _pixels_of(corners or [(0, 0)])

    @staticmethod
    def _recorded_box(text: Text, points: Sequence[PointF]) -> Box:
        """The ink of glyphs that stand at some pixels, as Windows takes it to tell whether a clip cuts any off.

        It takes upright glyphs as they are before it turns them.
        """
        matrix, face = text.turned, text.face
        if text.upright:
            whole = text.stage.matrix.times(text.size / face.units_per_em)
            matrix = Matrix(whole.m11, whole.m12, whole.m21, whole.m22)
        corners = [
            corner
            for index, point in zip(text.glyphs, points, strict=False)
            if index in face.ink_spans
            for corner in _corners(matrix, point, face.ink_spans[index], face.ink_heights[index])
        ]
        (left, right), (top, bottom) = ((min(edges), max(edges)) for edges in zip(*corners or points, strict=True))
        return rounded(left), rounded(top), rounded(right), rounded(bottom)

    @staticmethod
    def _drawn_origins(text: Text, realization: Realization, place: Matrix | None) -> dict[int, PointF]:
        """Where the glyphs begin that GDI+ draws, by their places in the run."""
        points = _origins(text, realization)
        if place is not None:
            points = place.inverse().transform(points)
        return dict(zip(getattr(text, "shown", range(len(points))), points, strict=True))

    def _run(
        self,
        text: Text,
        realization: Realization,
        run: _Written,
        points,
        cells: Box,
        string: bool,
        family: str,
        color,
        mode,
        state,
        shapes: Set[int] = frozenset(),
    ) -> Set[int]:
        """Glyphs of one font: together if they stand on a line across, or else one by one.

        It leaves out those at some places, and what GDI would draw other glyphs for, and returns the places of both.
        """
        matrix, place, units = _along(text), None, text.face.units_per_em
        area = _area(matrix)
        # GDI+ writes a font with a positive height for mirrored text, which GDI turns and doesn't mirror.
        turned, leaning = area < 0 and self.as_windows, False
        if turned and text.upright:
            matrix = Matrix(-matrix.m11, -matrix.m12, -matrix.m21, -matrix.m22)
        elif not self.as_windows:
            if leaning := text.italic and not text.face.truetype and not text.upright:
                # GDI makes PostScript letters lean less.
                lean = OBLIQUE / 0x10000
                down = matrix.m21 - lean * matrix.m11, matrix.m22 - lean * matrix.m12
                matrix = Matrix(matrix.m11, matrix.m12, *down)
            em = _crooked(matrix, units)
            if not em and not text.upright and (_size(text) < TINY or not self._square()):
                em = ceil(_size(text))
            if em:
                em *= SCALE  # For the places of small letters.
                place, matrix = matrix.times(units / em), Matrix(em / units, 0.0, 0.0, em / units)
            elif area < 0:
                place, matrix = MIRRORED, matrix @ MIRRORED
            if place is not None:
                points, area = place.inverse().transform(points), _area(matrix)
        angle = rounded(-degrees(atan2(matrix.m12, matrix.m11)) * 10) % 3600
        # A style that the fonts can't have is not asked of GDI, which would make it.
        style, member = text.font.style, text.face.member
        wider = text.wider if self.as_windows else text.bold
        heavy = style & FontStyle.BOLD and (wider or member is not None and member.weight > MEDIUM)
        if self.as_windows:
            sloped = style & FontStyle.ITALIC and not (style & FontStyle.BOLD and text.italic and not text.bold)
        else:
            sloped = style & FontStyle.ITALIC and (text.italic and not leaning or text.face.italic)
        across = (matrix.m21, matrix.m22) if text.upright else (matrix.m11, matrix.m12)
        height = abs(area) / hypot(*across) * units
        quality = TEXT_QUALITY.get(mode.hint, 3)
        if quality in (0, 5) and text.bold and _size(text) >= LARGE and not self.as_windows:
            quality = 4  # Large letters that GDI makes bold come out lower with ClearType.
        request = FontRequest(
            height=floor(f32(height + 0.5)) if turned else -rounded(height),
            escapement=angle,
            orientation=angle,
            weight=700 if heavy else 400,
            italic=int(bool(sloped)),
            charset=2 if self.engine.fonts.symbolic(text.face) else int(not text.face.truetype),
            out_precision=OUT_TT_ONLY_PRECIS,
            quality=quality,
            face_name="@" * text.upright + family,
        )
        alone = text.vertical or string and (turned or matrix.m11 < 0)
        if place in (None, MIRRORED):
            # Windows keeps a level driver string together, though the font goes on along its own line.
            alone = alone or not state.coordinates.matrix.simple or bool(angle) and not self.as_windows
            wide = {index: self._advance(text, index, mode, turned) for index in {*run.glyphs}}
        else:
            wide = {index: rounded(text.drawn_design_advance(index) * matrix.m11) for index in {*run.glyphs}}
        lines = partial(self._lines, run, points, string, wide, alone=alone, backward=text.backward)
        if self.as_windows:
            lines = partial(lines, shared=string and text.upright, leftward=True)
        if run.characters is not None and not self.as_windows and not text.upright:
            drawn = self._drawn_origins(text, realization, place)
            firsts = {start: first for first, _, start, _ in run.pieces()}

            def otherwise(words: bool) -> Iterator[range]:
                """The glyphs of the records that GDI would draw others for."""
                for start, end, *at, steps in lines(shapes, words=words):
                    part = range(firsts[start], firsts.get(end, len(run.glyphs)))
                    own = [(run.glyphs[index], *drawn[index]) for index in part if index in drawn]
                    characters = run.characters[start:end]
                    if not self.shaper.draws(request, text.face, characters, at, steps, own, backward=text.backward):
                        yield part

            if not string:
                # GDI+ took each character by itself, and GDI may do so too with the words or characters apart.
                cuts: set[int] = set()
                lines = partial(lines, cuts=cuts)
                for part in [*otherwise(False)]:
                    cuts |= {part.start, part.stop}
                    cuts |= {at for at in part[1:] if run.characters[at - 1] in SPACES}
                for part in [*otherwise(False)] if cuts else ():
                    cuts |= {*part, part.stop}
            if string or cuts:
                shapes = shapes.union(*otherwise(string))
            if not run.inked(text.face) - shapes:
                return shapes
        gdi = self.gdi
        self._start()
        gdi.set_background_mode(1)
        gdi.set_text_color(color)
        gdi.set_text_alignment(TA_BASELINE)
        if self.as_windows:
            # Windows makes one again for another size, even if it comes to the same request, but not for another hint.
            self._select_font(request, (replace(request, quality=0), text.size))
        with self._clip(state, cells), self._placed(place) if place is not None else nullcontext():
            if not self.as_windows:
                # LibreOffice scales a font by the transform with which it is made.
                self._select_font(request, (request, place))
            for first, last, x, y, steps in lines(shapes):
                options = ETO_RTLREADING if text.backward else 0
                gdi.ext_text_out(x, y, run.part(first, last), options, None, steps)
        gdi.select_object(self.font)
        return shapes

    def _select_font(self, request: FontRequest, asked: tuple[object, ...]) -> None:
        if self._font is None or self._font[0] != asked:
            if self._font is not None:
                self.gdi.delete_object(self._font[1])
            self._font = asked, self.gdi.create_font(request)
        self.gdi.select_object(self._font[1])

    @staticmethod
    def _lines(
        run: _Written,
        points: Sequence[PointF],
        string: bool,
        wide: dict[int, int],
        shapes: Set[int],
        *,
        alone: bool,
        backward: bool,
        shared: bool = False,
        leftward: bool = False,
        words: bool = False,
        cuts: Set[int] = frozenset(),
    ) -> Iterator[tuple[int, int, int, int, tuple[int, ...]]]:
        """What of a run goes into a record: from a character to another, where, and how far each goes.

        Windows writes a step to the left (``leftward``) as one to the right. Or else another record begins there, as
        one does before the glyphs at the ``cuts``.
        """
        pieces = run.pieces()
        places = [points[first] for first, *_ in pieces]
        if backward:
            # The left end of what comes before is the right one of a piece.
            places = [points[last - 1] for _, last, *_ in pieces]
        whole = [(rounded(x), rounded(y)) for x, y in places]
        steps = [rounded(x1 - x0) for (x0, _), (x1, _) in pairwise(places)]
        turns = {at for at, step in enumerate(steps, 1) if step < 0} if not (leftward or backward) else ()
        steps = [0 if at in turns else abs(step) for at, step in enumerate(steps, 1)]
        own = [sum(wide[index] for index in run.glyphs[first:last]) for first, last, *_ in pieces]
        if shared:  # GDI+ divides what a piece of upright text takes among its glyphs, and then goes that far once.
            own = [rounded(width / (last - first)) for width, (first, last, *_) in zip(own, pieces, strict=True)]
        level = len({rounded(y) for _, y in points}) == 1
        apart = alone or (string and not level)
        if alone and (string or run.characters is None):
            steps = own
        elif backward:
            steps = [own[0], *steps]
        else:
            steps = [*steps, own[-1] if string else 0]
        drawn = [first in shapes for first, *_ in pieces]
        # In a string off the line each cluster is on its own, in a driver string each part that is level.
        breaks = (
            at
            for at in range(1, len(pieces))
            if drawn[at] != drawn[at - 1]
            or at in turns
            or pieces[at][0] in cuts
            or words
            and run.characters[pieces[at - 1][2]] in SPACES
            or not backward
            and (apart or (not string and places[at][1] != places[at - 1][1]))
        )
        for start, end in pairwise([0, *breaks, len(pieces)]):
            if drawn[start]:
                continue
            if end - start == 1 and pieces[start][0] in cuts:
                # GDI puts a letter that runs to the left at the right end of its step.
                steps[start] = own[start]
            widths = []
            for step, (_, _, first, last) in zip(steps[start:end], pieces[start:end], strict=True):
                step = min(step, 2**31 - 1)  # As far as a record can say.
                each, count = step // (last - first), last - first
                widths += [each] * (count - 1) + [step - each * (count - 1)]
            yield pieces[start][2], pieces[end - 1][3], *whole[end - 1 if backward else start], tuple(widths)

    @contextmanager
    def _placed(self, matrix: Matrix) -> Iterator[None]:
        """Coordinates that a linear transform takes to pixels."""
        self.gdi.save_dc()
        self.gdi.set_graphics_mode(GM_ADVANCED)
        self.gdi.modify_world_transform(*astuple(matrix), MWT_LEFTMULTIPLY)
        try:
            yield
        finally:
            self.gdi.restore_dc(-1)
