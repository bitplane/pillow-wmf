"""The letters that the code page of a WMF's font lacks, though the EMF has them."""

from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import groupby
from math import ceil, floor, hypot

from ..bidi import combining, reorders
from ..bitmap_font import SYMBOL_CHARSET, font_characters, font_codepage
from ..complex_text import _whole
from ..constants import (
    BS_SOLID,
    ETO_CLIPPED,
    ETO_IGNORELANGUAGE,
    ETO_OPAQUE,
    ETO_PDY,
    ETO_RTLREADING,
    GM_COMPATIBLE,
    PS_SOLID,
    R2_COPYPEN,
    TA_BASELINE,
    TA_CENTER,
    TA_RTLREADING,
    TA_UPDATECP,
    TRANSPARENT,
    WINDING,
)
from ..face_metrics import character_glyph
from ..font_scaler import driver_matrix
from ..gdi import UnsupportedOperation
from ..mapping import Mapping, round_half_away
from ..objects import UnicodeText
from ..palette import colorref
from ..raster import RasterContext
from ..text import DEFAULT_FONT
from ..text_encoding import SINGLE_BYTE_CHARSETS, TEXT_CHARSETS
from ..text_layout import TextLayout
from ..text_preparation import text_path_figures
from . import fixed, variable
from .conversion_objects import NULL_PEN
from .conversion_reach import MOST, area_within, reached
from .conversion_strokes import hairlines

SHIFTJIS_CHARSET = 128
# The ideographs of all are in the code page of the first, so that texts beside each other get one font.
EAST_ASIAN_CHARSETS = 134, SHIFTJIS_CHARSET, 136, 129, 130
DRIFT = 1  # How many pixels too far a line may end before its letters are placed one by one.
OUTLINE_EM = 500  # How many pixels high the letters are at least whose outlines are taken, so that no hint shows.


@dataclass(frozen=True)
class Run:
    """Letters beside each other in a text that are drawn in one way."""

    start: int
    end: int
    charset: int | None
    text: str = ""
    place: tuple | None = None  # Where it starts, in units of the WMF.
    based: bool = False  # Whether that lies on the baseline, whatever the alignment is.
    data: bytes = b""  # The text in the code page of the charset.
    advances: tuple[int, ...] = ()
    outlines: tuple = ()


def clip_to(box):
    """The record that clips to the rectangle of a text, whose edges may be in any order."""
    (left, right), (top, bottom) = sorted(box[::2]), sorted(box[1::2])
    return fixed.IntersectClipRect(bottom=bottom, right=right, top=top, left=left)


class Letters:
    """Finds and draws those of the letters of a text in a DC that need another font than the rest, or their outlines.

    The text itself has blanks in their places, which leaves its background, its lines, its alignment and the current
    position to the one record.
    """

    def __init__(self, dc):
        self.dc = dc

    def face(self):
        """The face that draws the text in the EMF, if it is known."""
        try:
            return self.dc._text_preparation().device_em()[1]
        except UnsupportedOperation:
            return None

    def charset_of_all(self, text, lacked):
        """A charset that has all of a text, as long as its letters stay in the font that they have, or None."""
        whole, face = _whole(text), self.face()
        missing = {whole[place] for place in lacked}
        kept = {letter for place, letter in enumerate(whole) if place not in lacked and not letter.isspace()}
        if self._symbolic(face) and all(ord(letter) < 0x100 or _private(letter) for letter in whole):
            return SYMBOL_CHARSET
        for charset in _charsets(text):
            if _covers(face, charset) and all(_has(face, letter) for letter in missing):
                return charset
            if not kept and not any(_has(face, letter) for letter in missing):
                return charset
        return None

    def runs(self, text, lacked, reversed_reading):
        """The runs of the letters, each with its charset, or None for outlines.

        Text that reads from right to left is one run of outlines, as its letters go by their neighbours. So is one in
        which a mark would come apart from the letter that it is on.
        """
        whole, all_outlines = _whole(text), [Run(0, len(text), None)]
        if reorders(text, reversed_reading):
            return all_outlines
        face = self.face()
        choices = {letter: self._choices(letter, face) for letter in {whole[place] for place in lacked}}
        ranks = Counter(charset for charsets in choices.values() for charset in charsets)
        chosen = {letter: max(charsets, key=ranks.get, default=None) for letter, charsets in choices.items()}
        runs = []
        for place in sorted(lacked):
            charset = chosen[whole[place]]
            if runs and (runs[-1].end, runs[-1].charset) == (place, charset):
                runs[-1] = replace(runs[-1], end=place + 1)
            else:
                runs.append(Run(place, place + 1, charset))
        edges = {place for run in runs for place in (run.start, run.end) if place < len(text)}
        return all_outlines if any(combining(whole[place]) for place in edges) else runs

    def _choices(self, letter, face):
        """The charsets in whose font a letter looks as it does in the EMF, or any if the face there has none."""
        if self._symbolic(face) and _private(letter):
            return [SYMBOL_CHARSET]
        charsets = _charsets(letter)
        return [charset for charset in charsets if _covers(face, charset)] if _has(face, letter) else charsets

    def _symbolic(self, face):
        return face is not None and self.dc.fonts.symbolic(face)

    def pens(self, line):
        """Where each letter of a line starts, whose places are those that they have without its alignment."""
        (x, y), (right, bottom) = line[0], line[-1]
        share = {0: 0, TA_CENTER: Fraction(1, 2)}.get(self.dc.state.text_state.alignment & TA_CENTER, 1)
        return [(left - (right - x) * share, top - (bottom - y) * share) for left, top in line]

    def prepared(self, run, form, options):
        """A run with its outlines, or None if it needs them and the font has none.

        One in a font that isn't that of the text gets the place of its baseline instead, as it may be higher.
        """
        face = self.face()
        if run.charset is not None and (self._symbolic(face) or _covers(face, run.charset)):
            return run
        layout, place = self._enlarged(run, form, options)
        if run.charset is not None:
            for left, top, glyph in layout.glyphs[:1] if layout else ():
                return replace(run, place=place(left - glyph.bearing[0], top - glyph.bearing[1]), based=True)
            return run
        if layout is None:
            return None
        figures = text_path_figures(replace(layout, background=None), None, 0)
        if figures is None or not all(figure.closed for figure in figures):
            return None  # Of a raster font, or the strokes of a vector font.
        outlines = _polygons([place(x / 16, y / 16) for x, y in figure.vertices] for figure in figures)
        return replace(run, outlines=outlines)

    def _enlarged(self, run, form, options):
        """The layout of some letters in a large size, and what takes its pixels to units of the WMF."""
        units = self.dc.units
        page = units.page or Mapping(window_extent=(units.fineness,) * 2, viewport_extent=(1, 1), device=units.device)
        zoom = ceil(OUTLINE_EM / max(1, abs(form.height) / units.per_pixel[1]))
        extent = tuple(size * zoom for size in page.viewport_extent)
        state = self.dc.state.snapshot()
        state.mapping = replace(page, viewport_extent=extent, graphics_mode=GM_COMPATIBLE)
        alignment = state.text_state.alignment & (TA_BASELINE | TA_RTLREADING)
        state.text_state = replace(state.text_state, alignment=alignment, character_extra=0, justification=(0, 0))
        context = RasterContext.measuring(state, fonts=self.dc.fonts)
        context.select_object(context.create_font(_bare(form, options)))
        call = {
            "text": UnicodeText(run.text),
            "x": 0,
            "y": 0,
            "options": options & (ETO_RTLREADING | (ETO_PDY | ETO_IGNORELANGUAGE if run.charset is None else 0)),
            "rectangle": None,
            "advances": run.advances if run.charset is None else None,
        }
        scales = [Fraction(window, size) for window, size in zip(page.window_extent, extent, strict=True)]
        try:
            layout, _ = context.prepare_text(call)
        except UnsupportedOperation:
            layout = None
        return layout, lambda x, y: tuple(
            start + Fraction(value) * scale for start, value, scale in zip(run.place, (x, y), scales, strict=True)
        )

    def of_text(self, a, layout, zoom=None):
        """The polygons that a whole text consists of, whatever the transform makes of it, or None if it has none.

        Its letters are where they are in the ``layout`` that the EMF has, but have no hints.
        """
        dc = self.dc
        em = self._em(dc)
        if em is None or layout is None:
            return None
        zoom = zoom or ceil(OUTLINE_EM / max(1, hypot(*em[1::2])))
        mapping = dc.mapping
        state = dc.state.snapshot()
        extent = tuple(size * zoom for size in mapping.viewport_extent)
        state.mapping = replace(
            mapping,
            viewport_extent=extent,
            window_origin=(0, 0),
            viewport_origin=(0, 0),
            world=(*mapping.world[:4], 0.0, 0.0),
        )
        font = state.text_state.font
        if not font or not font.height:  # The default height is the same whatever the page does.
            font = replace(font or dc.fonts.default_font or DEFAULT_FONT, height=-dc._text_preparation().em_height())
        state.text_state = replace(state.text_state, alignment=state.text_state.alignment & ~TA_UPDATECP, font=font)
        context = RasterContext.measuring(state, fonts=dc.fonts)
        context._font_xform = dc._font_xform and tuple(scale * zoom for scale in dc._font_xform)
        options = a["options"] & ~(ETO_OPAQUE | ETO_CLIPPED)
        try:
            large, _ = context.prepare_text(a | {"x": 0, "y": 0, "options": options, "rectangle": None})
        except UnsupportedOperation:
            return None
        if zoom > 1 and layout.glyphs and not large.glyphs:  # GDI can't make a font that is nearly a line so large.
            return self.of_text(a, layout, 1)
        shape = _between(self._em(context), em)
        if len(large.glyphs) != len(layout.glyphs) or shape is None:
            return None
        origin = tuple(Fraction(value, 16) for value in mapping.fixed_point(a["x"], a["y"]))
        start = tuple(Fraction(value, 16) for value in state.mapping.fixed_point(0, 0))

        def place(point):
            return tuple(to + (value - by) / zoom for to, value, by in zip(origin, point, start, strict=True))

        shifts = [
            tuple(ours - theirs for ours, theirs in zip(pen(own), place(pen(glyph)), strict=True))
            for own, glyph in zip(layout.glyphs, large.glyphs, strict=True)
        ]
        moved = any(abs(value) > DRIFT for shift in shifts for value in shift)
        polygons = []
        for glyph, shift, own in zip(large.glyphs, shifts, layout.glyphs, strict=True):
            figures = text_path_figures(TextLayout(glyphs=(glyph,)), None, 0)
            if figures is None or not all(figure.closed for figure in figures):
                return None
            start_x, start_y = pen(glyph)
            left, top = place((start_x, start_y))
            if moved:
                left, top = left + shift[0], top + shift[1]
            box = _cutting(own)
            for figure in figures:
                points = ((Fraction(x, 16) - start_x, Fraction(y, 16) - start_y) for x, y in figure.vertices)
                points = [(left + x * shape[0] + y * shape[1], top + x * shape[2] + y * shape[3]) for x, y in points]
                polygons.append((area_within(points, *box) or [(left, top)]) if box else points)
        polygons += layout.decorations  # The others are too thin for a pixel.
        return _polygons(map(dc.units.exact, polygon) for polygon in polygons)

    @staticmethod
    def _em(dc):
        """The matrix that takes an em of the font a DC has to the pixels that its letters are drawn with, or None."""
        try:
            _, face, em = dc._text_preparation().device_em()
        except UnsupportedOperation:
            return None
        if em is None:
            return None
        units = face.units_per_em
        across, up, _ = em
        matrix, _, _ = driver_matrix([Fraction(value) / units for value in (across[0], up[0], across[1], up[1])], units)
        return [Fraction(value) * units for value in matrix]

    def draw(self, runs, form, options, box):
        """Draw prepared runs, with the bytes and the advances of those that have a charset."""
        dc = self.dc
        pen, dc._pen = dc._pen, None
        dc.write(fixed.SaveDC())
        clipped = options & ETO_CLIPPED
        written = [run for run in runs if run.charset is not None]
        if written:
            dc.write(fixed.SetBkMode(TRANSPARENT))
        for run in written:
            font = _bare(form, options, charset=run.charset)
            dc._show(dc._font, variable.CreateFontIndirect(font))
            alignment = TA_BASELINE if run.based else dc.state.text_state.alignment & (TA_BASELINE | TA_RTLREADING)
            dc.write(fixed.SetTextAlign(alignment))
            options &= ETO_PDY | ETO_CLIPPED
            place = whole_point(run.place)
            dc.write(variable.ExtTextOut(*place, run.data, options, box if clipped else None, run.advances))
        outlines = tuple(polygon for run in runs for polygon in run.outlines)
        if outlines and clipped and box is not None:
            dc.write(clip_to(box))
        dc._pen = pen
        if outlines:
            self.fill(outlines, dc.state.text_color, thin=True)
        dc.write(fixed.RestoreDC(-1))

    def fill(self, polygons, color, *, thin=False):
        """Fill polygons as text is drawn, with no regard to the brush and the operation of the moment.

        With ``thin``, strokes between two pixels have one of them, as those of letters do.
        """
        dc = self.dc
        dc.write(fixed.SaveDC())
        brush = fixed.CreateBrushIndirect(BS_SOLID, colorref(color), 0)
        dc.write(fixed.SelectObject(dc.slots.make("letters", brush)))
        dc.write(fixed.SelectObject(dc._stock_slot(NULL_PEN)))
        dc.write(fixed.SetPolyFillMode(WINDING))
        dc.write(fixed.SetROP2(R2_COPYPEN))
        with dc.own_objects():
            dc._polygons(polygons)
        lines = self._hairlines(polygons) if thin else ()
        if any(len(line) > 1 for line in lines):
            pen = fixed.CreatePenIndirect(PS_SOLID, 0, 0, colorref(color))
            dc.write(fixed.SelectObject(dc.slots.make("strokes", pen)))
        for line in lines:
            if len(line) > 1:
                dc.write(variable.Polyline((*line, *line[-2::-1])))  # Back, as a line has no last pixel.
            else:
                ((x, y),) = line
                dc.write(fixed.SetPixel(colorref(color), y=y, x=x))
        dc.write(fixed.RestoreDC(-1))
        dc.slots.delete("letters")
        dc.slots.delete_all("strokes")

    def _hairlines(self, polygons):
        """Lines through what a player leaves out of thin strokes at the size of the picture, in units."""
        units = self.dc.units
        if units.page is not None:
            pixels = [[(x / 16, y / 16) for x, y in units.page.fixed_points(polygon)] for polygon in polygons]
        else:  # GDI rounds to sixteenths.
            scale = units.fineness
            pixels = [
                [tuple(floor(v * 16 / scale + 0.5) / 16 for v in point) for point in polygon] for polygon in polygons
            ]
        reach = floor(MOST / min(units.per_pixel))
        lines = ([whole_point(units.exact(point)) for point in line] for line in hairlines(pixels, reach))
        return [line for line in lines if reached(*line)]


def codepage(charset):
    """The code page of a charset, or None for symbols."""
    return None if charset == SYMBOL_CHARSET else font_codepage(charset)


def _bare(form, options, **changes):
    """A font without lines, as the blanks have them already. Where letters rise, each has its own, and a blank none."""
    return replace(form, **changes) if options & ETO_PDY else replace(form, **changes, underline=0, strikeout=0)


def _charsets(text):
    """The charsets whose code pages have all of a text, the likeliest first."""
    kana = any("\u3040" <= letter <= "\u30ff" for letter in text)
    asian = sorted(EAST_ASIAN_CHARSETS, key=lambda charset: kana and charset != SHIFTJIS_CHARSET)
    return [charset for charset in (*SINGLE_BYTE_CHARSETS, *asian) if _encodes(font_codepage(charset), text)]


def _encodes(page, text):
    try:
        return bool(text.encode(f"cp{page}"))
    except UnicodeEncodeError:
        return False


def _private(letter):
    return 0xF000 <= ord(letter) <= 0xF0FF


def _covers(face, charset):
    """Whether Windows takes a face for a charset. One that isn't known may have any."""
    return face is None or bool(face.codepages >> TEXT_CHARSETS[charset][1] & 1)


def _has(face, letter):
    if face is None:
        return True
    if not face.outline:
        return ord(letter) in font_characters(face.strikes[0], font_codepage(face.charset), face.symbol)
    return character_glyph(face, letter, None) != 0


def pen(placed):
    """Where the pen is for a glyph of a layout."""
    left, top, glyph = placed
    return left - glyph.bearing[0], top - glyph.bearing[1]


def _cutting(placed):
    """The corners of the box that GDI shows a glyph in, if that cuts it."""
    left, top, glyph = placed
    if glyph.clip is None:
        return None
    low, high = glyph.clip[:2], glyph.clip[2:]
    ends = left + glyph.size[0], top + glyph.size[1]
    return (low, high) if low[0] > left or low[1] > top or high[0] < ends[0] or high[1] < ends[1] else None


def _between(first, second):
    """The matrix that takes what the first one makes of something to what the second makes of it, or None."""
    a, b, c, d = first or (0, 0, 0, 0)
    area = a * d - b * c
    if not area:
        return None
    inverse = d / area, -b / area, -c / area, a / area
    return [second[row] * inverse[at] + second[row + 1] * inverse[at + 2] for row in (0, 2) for at in (0, 1)]


def _polygons(figures):
    """These figures on whole units, without those that are too small for an area."""
    polygons = []
    for figure in figures:
        points = [whole_point(point) for point in figure]
        points = [point for point, _ in groupby((*points, points[0]))]
        if len(points) > 3:
            polygons.append(tuple(points))
    return tuple(polygons)


def whole_point(point):
    return tuple(map(round_half_away, point))
