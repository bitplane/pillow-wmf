"""The letters that the code page of a WMF's font lacks, though the EMF has them."""

from collections import Counter
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import groupby
from math import ceil

from ..bidi import combining, reorders
from ..bitmap_font import SYMBOL_CHARSET, font_codepage
from ..complex_text import _whole
from ..constants import (
    BS_SOLID,
    ETO_CLIPPED,
    ETO_PDY,
    ETO_RTLREADING,
    GM_COMPATIBLE,
    R2_COPYPEN,
    TA_BASELINE,
    TA_CENTER,
    TA_RTLREADING,
    TRANSPARENT,
    WINDING,
)
from ..face_metrics import character_glyph
from ..gdi import UnsupportedOperation
from ..mapping import Mapping, round_half_away
from ..objects import UnicodeText
from ..palette import colorref
from ..raster import RasterContext
from ..text_encoding import SINGLE_BYTE_CHARSETS, TEXT_CHARSETS
from ..text_preparation import text_path_figures
from . import fixed, variable
from .conversion_objects import NULL_PEN

SHIFTJIS_CHARSET = 128
# The ideographs of all are in the code page of the first, so that texts beside each other get one font.
EAST_ASIAN_CHARSETS = 134, SHIFTJIS_CHARSET, 136, 129, 130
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

    def select(self, form):
        """Select this font in the WMF for the one that the DC has."""
        record = variable.CreateFontIndirect(form)
        self.dc._show(self.dc._font, record)
        self.dc._shown = self.dc._shown | {"font": record}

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
        """A run with its outlines, or None if it needs them and a letter has none.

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
        if layout is None or not all(glyph.index for _, _, glyph in layout.glyphs):
            return None
        figures = text_path_figures(replace(layout, background=None), None, 0)
        if figures is None or not all(figure.closed for figure in figures):
            return None  # Of a raster font, or the strokes of a vector font.
        polygons = []
        for figure in figures:
            points = [_whole_point(place(x / 16, y / 16)) for x, y in figure.vertices]
            points = [point for point, _ in groupby((*points, points[0]))]
            if len(points) > 3:
                polygons.append(tuple(points))
        return replace(run, outlines=tuple(polygons))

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
            "options": options & (ETO_PDY | ETO_RTLREADING if run.charset is None else ETO_RTLREADING),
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
            place = _whole_point(run.place)
            dc.write(variable.ExtTextOut(*place, run.data, options, box if clipped else None, run.advances))
        outlines = tuple(polygon for run in runs for polygon in run.outlines)
        if outlines:
            if clipped and box is not None:
                left, top, right, bottom = box
                dc.write(fixed.IntersectClipRect(bottom=bottom, right=right, top=top, left=left))
            brush = fixed.CreateBrushIndirect(BS_SOLID, colorref(dc.state.text_color), 0)
            dc.write(fixed.SelectObject(dc.slots.make("letters", brush)))
            dc.write(fixed.SelectObject(dc._stock_slot(NULL_PEN)))
            dc.write(fixed.SetPolyFillMode(WINDING))
            dc.write(fixed.SetROP2(R2_COPYPEN))
            dc.write(variable.PolyPolygon(outlines))
        dc.write(fixed.RestoreDC(-1))
        if outlines:
            dc.slots.delete("letters")
        dc._pen = pen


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
    return face is None or character_glyph(face, letter, None) != 0


def _whole_point(point):
    return tuple(map(round_half_away, point))
