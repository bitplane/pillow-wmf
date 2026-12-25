"""The texts of an EMF in a WMF made of it."""

from dataclasses import replace
from fractions import Fraction
from itertools import accumulate, pairwise
from math import hypot
from unicodedata import normalize

from ..bitmap_font import SYMBOL_CHARSET, font_codepage
from ..clip import PolygonRegion
from ..constants import (
    ETO_CLIPPED,
    ETO_IGNORELANGUAGE,
    ETO_OPAQUE,
    ETO_PDY,
    GM_COMPATIBLE,
    RGN_AND,
    TA_UPDATECP,
    WINDING,
)
from ..gdi import UnsupportedOperation
from ..mapping import Mapping, round_half_away
from ..objects import GlyphIndices, UnicodeText
from ..raster import RasterContext
from ..text_layout import TextLayout
from ..text_preparation import TurnedRectangle
from . import fixed, variable
from .conversion_units import LARGEST_CLIP

DRIFT = 1  # How many pixels too far a line may end before its letters are placed one by one.


class Texts:
    """Writes the texts that calls draw in a DC."""

    def __init__(self, dc):
        self.dc = dc

    def write_as_windows(self, a):
        text, options = a["text"], a["options"] & ~ETO_IGNORELANGUAGE
        steps = [(advance, 0) for advance in a["advances"]]
        if options & ETO_PDY:
            steps = list(zip(a["advances"][::2], a["advances"][1::2], strict=False))
        data, steps = self._encoded(text, steps)
        x, y = a["x"], a["y"]
        if not steps and self.dc.mapping.rotated:
            steps = [(advance, 0) for advance in self.dc.measure_text(a | {"options": a["options"] & ~ETO_PDY})[1]]
        moved = self.dc.state.text_state.alignment & TA_UPDATECP
        if moved:
            layout, _ = self.dc.prepare_text(a)
            self.dc.started()
            x, y = self.dc.mapping.text_end(self.dc._start_point())
        rectangle = None
        if a["rectangle"] is not None and options & (ETO_OPAQUE | ETO_CLIPPED):
            left, top, right, bottom = a["rectangle"]
            rectangle = *self.dc.places.at(left, top), *self.dc.places.at(right, bottom)
        if self.dc.mapping.rotated and steps:
            for index, step in enumerate(steps):
                left, top = self.dc.places.at(x, y)
                self.dc.write(variable.ExtTextOut(left, top, data[index : index + 1], options, rectangle))
                x, y = x + step[0], y - step[1]
        else:
            left, top = self.dc.places.at(x, y)
            if options & ETO_PDY:  # Windows takes the numbers one by one from the pairs.
                steps = [(value, 0) for step in steps for value in step][: len(steps)]
            advances = self._advances(x, y, steps, single=True)
            self.dc.write(variable.ExtTextOut(left, top, data, options, rectangle, advances))
        if moved:
            self.dc.state.text_ended(layout.position, layout.fixed_position)

    def write(self, a):
        """Write a text whose letters are where the EMF has them, on a line that turns as its does."""
        text, options = a["text"], a["options"] & ~ETO_IGNORELANGUAGE
        state = self.dc.state.text_state
        layout = None
        try:
            layout, rectangle = self.dc.prepare_text(a)
        except UnsupportedOperation:
            rectangle = a["rectangle"]
        if layout == TextLayout() and rectangle is None:
            return  # GDI can't make the font or fails otherwise.
        steps = [(advance, 0) for advance in a["advances"]]
        if options & ETO_PDY:
            steps = list(zip(a["advances"][::2], a["advances"][1::2], strict=False))
        if steps and state.character_extra:
            extra = self._extra(steps)
            steps = [(across + extra, up) for across, up in steps]
        data, steps = self._encoded(text, steps)
        form, along = self.dc.fit_font()
        if not steps:
            measured = [(advance, 0) for advance in self.dc.measure_text(a | {"options": a["options"] & ~ETO_PDY})[1]]
            spaced = any(state.justification) or state.character_extra
            if spaced or self.dc.mapping.rotated or self.dc.places.warped or self._strays(a, layout, form):
                steps = measured
        x, y = a["x"], a["y"]
        moved = state.alignment & TA_UPDATECP
        if moved:
            self.dc.started()
            x, y = self.dc.mapping.text_end(self.dc._start_point())
        box, clipped = None, False
        if a["rectangle"] is not None and options & (ETO_OPAQUE | ETO_CLIPPED):
            if isinstance(rectangle, TurnedRectangle) and not _square(rectangle.corners):
                outline = PolygonRegion((rectangle.corners,), WINDING).clipped(LARGEST_CLIP)
                if options & ETO_OPAQUE:
                    self.dc.fill_pixels(outline, self.dc.state.background_color)
                if options & ETO_CLIPPED:
                    clipped = True
                    self.dc.write(fixed.SaveDC())
                    self.dc.write_clip(self.dc.state.clip.combine(outline, RGN_AND, LARGEST_CLIP))
                options &= ~(ETO_OPAQUE | ETO_CLIPPED)
            else:
                left, top, right, bottom = a["rectangle"]
                box = *self.dc.places.at(left, top), *self.dc.places.at(right, bottom)
        left, top = self.dc.places.at(x, y)
        if along is None:
            advances = self._advances(x, y, steps, single=not options & ETO_PDY)
        else:
            advances = self._lengths(steps, along, options)
        self.dc.write(variable.ExtTextOut(left, top, data, options, box, advances))
        if clipped:
            self.dc.write(fixed.RestoreDC(-1))
        if moved:
            self.dc.position = None  # The letters of a WMF end somewhere near.
            if layout is None:
                self.dc.lose("Where the text ends is not known")
            else:
                self.dc.state.text_ended(layout.position, layout.fixed_position)

    def _extra(self, advances):
        """What the space between letters adds to these advances. A WMF's font would always add it."""
        preparation = self.dc._text_preparation()
        try:
            _, face, _ = preparation.device_em()
        except UnsupportedOperation:
            return 0
        return preparation.character_extra(face, advances)

    def _strays(self, a, layout, form):
        """Whether the letters of a line without advances lie elsewhere with the WMF's font, which rounds them anew."""
        if layout is None or max(abs(form.height), abs(form.width)) > 0x7FFF:
            return False
        page = self.dc.units.page or Mapping(
            window_extent=(self.dc.units.fineness,) * 2, viewport_extent=(1, 1), device=self.dc.units.device
        )
        state = self.dc.state.snapshot()
        state.mapping = replace(page, graphics_mode=GM_COMPATIBLE)
        context = RasterContext.measuring(state, fonts=self.dc.fonts)
        context.select_object(context.create_font(form))
        x, y = self.dc.places.at(a["x"], a["y"])
        placed, _ = context.prepare_text(a | {"x": x, "y": y, "options": 0, "rectangle": None})
        if len(placed.glyphs) != len(layout.glyphs):
            return True
        pairs = zip(placed.glyphs, layout.glyphs, strict=True)
        return any(abs(ours[0] - theirs[0]) > DRIFT for ours, theirs in pairs)

    def _lengths(self, steps, along, options):
        """The advances along a line that is turned, and away from it."""
        length = hypot(*along) * float(self.dc.units.per_pixel[0])
        ends = [(0, 0), *accumulate(steps, lambda sums, step: (sums[0] + step[0], sums[1] + step[1]))]
        ends = [tuple(round_half_away(Fraction(value * length)) for value in end) for end in ends]
        rounded = [value for start, end in pairwise(ends) for value in (end[0] - start[0], end[1] - start[1])]
        return tuple(rounded if options & ETO_PDY else rounded[::2])

    def _encoded(self, text, steps):
        """The bytes of the text in the code page of its font, and an advance for each."""
        if isinstance(text, GlyphIndices):
            if self.dc.as_windows:
                return bytes(index & 0xFF for index in text.indices), steps
            return b"".join(index.to_bytes(2, "little") for index in text.indices), steps + [(0, 0)] * len(steps)
        if not isinstance(text, UnicodeText):
            return text.data, steps
        font = self.dc.state.text_state.font
        charset = font.charset if font else 0
        page = None if charset == SYMBOL_CHARSET else font_codepage(charset)
        data, spread, lost = bytearray(), [], []
        for index, character in enumerate(text.text):
            code = _character(character, page)
            if self.dc.as_windows and page is None and ord(character) < 0xF000:
                code = b"\0"
            if code is None:
                lost.append(character)
                code = b"??" if ord(character) > 0xFFFF else b"?"
            data += code
            if index < len(steps):
                # A character of two bytes has all of its advance on the first.
                spread += [steps[index], *[(0, 0)] * (len(code) - 1)]
        if lost and not self.dc.as_windows:
            self.dc.lose(f"The code page of the font has no {ascii(''.join(lost))}")
        return bytes(data), spread

    def _advances(self, x, y, steps, *, single):
        """The advances in the units of the WMF, so that each character starts where it would."""
        places = [self.dc.places.at(x, y)]
        for across, up in steps:
            x, y = x + across, y - up
            places.append(self.dc.places.at(x, y))
        rounded = [value for start, end in pairwise(places) for value in (end[0] - start[0], start[1] - end[1])]
        return tuple(rounded[::2] if single else rounded)


def _square(corners):
    (x0, y0), (x1, y1), (x2, y2), _ = corners
    return x0 == x1 and y1 == y2 or y0 == y1 and x1 == x2


def _character(character, page):
    """A character in a code page, or one that stands for the same, or None."""
    code = ord(character)
    if page is None:
        return bytes((code & 0xFF if code >> 8 in (0, 0xF0) else 0,))
    for form in (character, normalize("NFKD", character)[:1]):
        try:
            return form.encode(f"cp{page}")
        except UnicodeEncodeError:
            pass
    return None
