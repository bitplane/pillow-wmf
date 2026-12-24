"""The fonts that the language pack makes for characters that a font lacks, which stay in a recording.

It makes and selects them in the DC to measure a text. A recording DC draws
nothing in them, but keeps the calls, after the text.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, replace
from fractions import Fraction
from itertools import groupby

from .bidi import level_runs, zero_width
from .bitmap_font import device_pixels, is_control
from .complex_text import FALLBACK_FACE, ComplexRun, Strike, fallback_ratio, whole_cell
from .mapping import rounded
from .objects import FontRequest
from .text import SYMBOL_FACE, SYMBOLIC
from .text_encoding import blank_control

# The ascent and descent, in 2048ths of an em, of the fonts that Windows takes characters from. They are
# kept here as recording their sizes takes no copy of them.
_CELLS = {FALLBACK_FACE: (1888, 430), SYMBOL_FACE: (2210, 514)}
# Upright, the pixels of Microsoft Sans Serif are not those rounded in an em up to 254: a digit has what
# they are off, the ascent's times three and the descent's, both from -1.
_OFF = (
    "74444444aa797778478b87b87764483277436745448887758874584448577755444551775744454444544448441414414474"
    "4444441174734147341116855248551155844185441254145574421744211775414454114744414444141744444431141344"
    "446452515524455544525115554455414254445544425141254745"
)
# Where a positive height takes another cell than the largest that fits it.
_FITTED = {3: (2, 1), 8: (7, 1), 29: (23, 6), 36: (29, 7)}
_DEFAULT_EM = 16
_CHARSETS = {"CYRILLIC": 204, "ARABIC": 178}


def _em(family, height):
    """The em of a font height, both in the same unit."""
    return Fraction(height * 2048, sum(_CELLS[family])) if height > 0 else Fraction(-height or _DEFAULT_EM)


def _design_cell(family, em):
    return tuple(em * part / 2048 for part in _CELLS[family])


def _pixel_cell(family, em):
    ascent, descent = map(rounded, _design_cell(family, em))
    if family != FALLBACK_FACE or not 1 <= em <= len(_OFF):
        return ascent, descent
    more, extra = divmod(int(_OFF[int(em) - 1], 16), 3)
    return ascent + more - 1, descent + extra - 1


def system_cell(family, height):
    """The ascent and descent in pixels that a font of Windows' own has upright for a font height in pixels."""
    em = _em(family, height)
    if family != FALLBACK_FACE or height <= 0 or em >= len(_OFF) + 1:
        return _pixel_cell(family, em)
    fits = (em for em in range(len(_OFF), 1, -1) if sum(_pixel_cell(family, em)) <= height)
    return _FITTED.get(height) or _pixel_cell(family, next(fits, 1))


@dataclass(frozen=True)
class FontStep:
    """One step of the language pack: ``request`` is made as font ``number``, else that is selected or deleted.

    Number 0 is the text's own font.
    """

    number: int
    request: FontRequest | None = None
    deleted: bool = False


class _Fonts:
    """The steps that the parts of a text take."""

    def __init__(self, own):
        self.own, self.steps, self.made, self.current, self.count = own, [], {}, 0, 0

    def _make(self, request):
        self.count += 1
        self.steps += [FontStep(self.count, request), FontStep(self.count)]
        return self.count

    def _delete(self, number):
        self.steps.append(FontStep(number, deleted=True))

    def select(self, number):
        if number != self.current:
            self.steps.append(FontStep(number))
            self.current = number

    def fallback(self, family, charset):
        """Select a font of another family, scaled to the text's own."""
        key = family, charset
        if key in self.made:
            self.select(self.made[key])
            return
        request = replace(self.own.request, face_name=family, charset=charset, underline=False, strikeout=False)
        number = self._make(request)
        if request.width:
            # It compares the width with the natural one.
            natural = self._make(replace(request, width=0))
            self.steps.append(FontStep(number))
            self._delete(natural)
        ratio = fallback_ratio(self.own.cell, self._cell(request))
        if ratio != 1024:
            height, width = (int(size * ratio / 1024) for size in (request.height, request.width))
            whole, number = number, self._make(replace(request, height=height, width=width))
            self._delete(whole)
        self.made[key] = self.current = number

    def cell_high(self):
        """Select the font as high as the text's own that draws control characters."""
        if None in self.made:
            self.select(self.made[None])
            return
        request = replace(
            self.own.request,
            face_name=FALLBACK_FACE,
            height=sum(self.own.cell),
            charset=0,
            underline=False,
            strikeout=False,
        )
        self.made[None] = self.current = self._make(request)

    def _cell(self, request):
        """The logical ascent and descent of a font of Windows' own."""
        family, height, own = request.face_name, request.height, self.own
        if request.escapement % 3600 or own.context.general_text(request):
            # A turned font has its design's, not those of an em's pixels.
            return whole_cell(*_design_cell(family, _em(family, height)))
        pixels = device_pixels(height, abs(own.scale[1]))
        return own.logical_cell(*system_cell(family, -pixels if height < 0 else pixels))

    def finished(self):
        self.select(0)
        for _, number in sorted((key != (FALLBACK_FACE, 0), number) for key, number in self.made.items()):
            self._delete(number)
        return tuple(self.steps)


def _parts(context, run, reversed_reading, own, shaped):
    """The characters of the parts that Uniscribe measures one by one, as they are read, and whether each borrows a font."""
    if shaped:
        whole = ComplexRun(context, replace(run, request=own.request), reversed_reading)
        spans = [(item.characters, item.strike is not whole.strike) for item in whole.items]
    else:
        spans = [
            ([index for cluster in clusters for index in cluster.indices], False)
            for _, clusters, _ in level_runs(run.characters, reversed_reading)
        ]

    def kind(character):
        apart = (is_control(character) or zero_width(character)) and not own.cmap.get(ord(character))
        return apart, borrows and ord(character) in SYMBOLIC

    parts = []
    for indices, borrows in sorted((sorted(indices), borrows) for indices, borrows in spans):
        text = "".join(run.characters[index] for index in indices)
        for (apart, _), group in groupby(text, kind):
            parts.append(("".join(group), borrows or apart))
    return parts


def borrowed_fonts(context, run, reversed_reading, analysed, shaped):
    """The steps that the language pack takes to measure a ``run`` with what its font lacks, none if it has it all.

    ``context`` is the ``TextPreparation`` laying it out; Uniscribe does not
    analyse the text of every face, and shapes that of some.
    """
    own = Strike(context, context._logical_font(run.request, run.face), run.face)
    fonts = _Fonts(own)
    for characters, borrows in _parts(context, run, reversed_reading, own, shaped):
        # A symbol font has its characters in the private use area.
        coded = characters if analysed else [chr(ord(one) & 0xFF) for one in characters if ord(one) & 0xFF < 0x20]
        shown = any(
            is_control(one) and not own.cmap.get(ord(one)) and not blank_control(one, own.cmap) for one in coded
        )
        if analysed and borrows:
            signs = ord(characters[0]) in SYMBOLIC
            script = unicodedata.name(characters[0], "").split(" ")[0]
            fonts.fallback(SYMBOL_FACE if signs else FALLBACK_FACE, 1 if signs else _CHARSETS.get(script, 0))
        elif not shown:
            fonts.select(0)
        if shown:
            fonts.cell_high()
    return fonts.finished()
