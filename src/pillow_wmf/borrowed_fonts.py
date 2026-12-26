"""The fonts that the language pack makes for characters that a font lacks, which stay in a recording.

It makes and selects them in the DC to measure a text. A recording DC draws
nothing in them, but keeps the calls, after the text.
"""

from __future__ import annotations

import json
import unicodedata
import zlib
from bisect import bisect_right
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import cache, cached_property
from importlib.resources import files
from itertools import takewhile

from .bidi import level_runs
from .bitmap_font import device_pixels, is_control
from .characters import NO_BREAK_SPACE, SOFT_HYPHEN, VARIATION_SELECTORS
from .complex_text import (
    ARABIC,
    ENGINES,
    FALLBACK_FACE,
    HANGUL,
    MYANMAR,
    WESTERN,
    Strike,
    fallback_ratio,
    itemize_letters,
    lacks_layout,
    whole_characters,
)
from .font import FontFace
from .mapping import rounded
from .objects import FontRequest
from .text import SYMBOL_FACE
from .text_encoding import blank_control
from .text_runs import spaceless

_DEFAULT_EM = 16
# Fonts with cells of their own have them for ems up to this many pixels.
FITTED_EMS = 254
# The characters that have no part in what font measures those beside them, and that no other measures.
_TRANSPARENT = frozenset("\u200b\u200c\u200d\u2060\ufeff")
_FONTS_OF_SIGNS = frozenset((SYMBOL_FACE, "Segoe UI Emoji"))
_MARKS_OF_DIRECTION = frozenset("\u200e\u200f")
# Beside the scripts with a shaper, those that vertical fonts take from another font: Tai Le and New Tai Lue are two.
_LENT_UPRIGHT = frozenset((*ENGINES, "ETHIOPIC", "CHEROKEE", "TAI", "NEW"))


@dataclass(frozen=True)
class SystemFont:
    """The measures of a font of Windows' own. No copy of the font is needed to record its sizes."""

    name: str
    units: int
    design: tuple[int, int]  # The ascent and descent.
    box: tuple[int, int]  # The bottom and top.
    off: list = field(default_factory=list)  # What the cells of ems of whole pixels, from 1, are off from rounding.
    fitted: dict = field(default_factory=dict)

    def whole(self, em):
        """The ascent and descent rounded in an em of some pixels."""
        return tuple(rounded(Fraction(em) * part / self.units) for part in self.design)

    def _of_em(self, em):
        ascent, descent = self.whole(em)
        if em != int(em) or not 1 <= em <= len(self.off):
            return ascent, descent
        above, below = self.off[int(em) - 1]
        return ascent + above, descent + below

    def cell(self, height):
        """The ascent and descent in pixels that the font has upright for a font height in pixels."""
        if height <= 0:
            return self._of_em(-height or _DEFAULT_EM)
        if height in self.fitted:
            return tuple(self.fitted[height])
        em = Fraction(height * self.units, sum(self.design))
        if len(self.off) <= FITTED_EMS // 2 or em >= FITTED_EMS + 1:
            return self._of_em(em)
        return self._of_em(next((em for em in range(FITTED_EMS, 1, -1) if sum(self._of_em(em)) <= height), 1))

    @cached_property
    def face(self):
        """A face with these measures, by which the font is measured where it is turned."""
        face = FontFace.bundled_sans()
        face.units_per_em, (face.ascent, face.descent) = self.units, self.design
        face.outline_cell = self.box[1], -self.box[0]
        return face


@dataclass(frozen=True)
class Lender:
    """The font that Windows measures a character with where the text's own lacks it."""

    family: str
    charset: int
    lacking: bool = False  # Whether that font lacks it too, so that another as high as the text's cell follows.
    unusable: bool = False  # Whether Uniscribe can't shape the script with that font at all.
    shaped: bool = True  # Whether Uniscribe lays out a text in a bitmap font for it.


class _Windows:
    """What Windows' own fonts are to a text; see ``scripts/build-helper-fonts.py``."""

    def __init__(self, data):
        self.fonts = {
            name: SystemFont(
                name, units, tuple(design), tuple(box), off, {int(key): cell for key, cell in cells.items()}
            )
            for name, units, design, box, off, cells in data["families"]
        }
        names = [*self.fonts]
        # The font as high as the text's cell comes before the last ones.
        self.order = {name: place for place, name in enumerate(names)}
        self.order[None] = len(names) - data["last"] - 0.5
        self.lenders = [
            one and Lender(names[one[0]], one[1], one[2] == 1, one[2] == 2, one[3]) for one in data["classes"]
        ]
        self.starts, self.numbers = zip(*data["characters"], strict=True)

    def lender(self, character):
        """The font for a character beside others, or None where the text's own keeps it."""
        if character < " ":
            return Lender(FALLBACK_FACE, 0, not blank_control(character, {}))
        return self.lenders[self.numbers[bisect_right(self.starts, ord(character)) - 1]]


@cache
def windows():
    data = files("pillow_wmf").joinpath("helper_fonts.zlib").read_bytes()
    return _Windows(json.loads(zlib.decompress(data)))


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

    def __init__(self, own, request):
        self.own, self.request = own, request  # The font as realized, and as it was asked for.
        self.steps, self.made, self.current, self.count = [], {}, 0, 0

    def _make(self, request):
        self.count += 1
        self.steps += [FontStep(self.count, request), FontStep(self.count)]
        self.current = self.count
        return self.count

    def _delete(self, number):
        self.steps.append(FontStep(number, deleted=True))

    def select(self, number):
        if number != self.current:
            self.steps.append(FontStep(number))
            self.current = number

    def _asked(self, family, charset):
        return replace(self.request, face_name=family, charset=charset, underline=False, strikeout=False)

    def lend(self, lender):
        """Select a font of another family, scaled to the text's own. It is made once, whatever its character set."""
        if lender.family in self.made:
            self.select(self.made[lender.family])
            return
        request = self._asked(lender.family, lender.charset)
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
        self.made[lender.family] = self.current = number

    def fail(self, lender):
        """Try a font that can't be used, twice."""
        for _ in range(2):
            self._delete(self._make(self._asked(lender.family, lender.charset)))
            self.select(0)

    def cell_high(self):
        """Select the font as high as the text's own, that draws what no other has."""
        if None in self.made:
            self.select(self.made[None])
        else:
            self.made[None] = self._make(replace(self._asked(FALLBACK_FACE, 0), height=sum(self.own.cell)))

    def _cell(self, request):
        """The logical ascent and descent of a font of Windows' own."""
        font, height, own = windows().fonts[request.face_name], request.height, self.own
        _, across, along, down = own.context._linear_transform()
        if request.escapement % 3600 or (own.context.general_text(request) and (across or along or down < 0)):
            # A turned font has its design's, not those of an em's pixels, and one on a page mirrored sideways too.
            return Strike(own.context, request, font.face).cell
        pixels = device_pixels(height, abs(own.scale[1]))
        return own.logical_cell(*font.cell(-pixels if height < 0 else pixels))

    def finished(self):
        self.select(0)
        for family in sorted(self.made, key=windows().order.__getitem__):
            self._delete(self.made[family])
        return tuple(self.steps)


class _Letter:
    """A character with its marks, and what the text's own font has of it.

    ``unserved`` is whether that font can't be used for the script, whatever letters it has.
    """

    def __init__(self, text, script, own, unserved=False):
        self.text, self.script, self.first = text, script, text[0]
        lenders = [windows().lender(one) for one in text]
        self.lender = lenders[0] if len(text) == 1 else self._of_marked(lenders)
        self.known = all(own.cmap.get(ord(one)) for one in text)
        self.lacking = (unserved and not self.neutral) or any(
            not own.cmap.get(ord(one)) and (lender or not own.face.outline)
            for one, lender in zip(text, lenders, strict=True)
        )
        if own.face.turned is not None:
            self.lacking &= self._lent_upright()

    def _of_marked(self, lenders):
        """The font for a letter with marks."""
        first = lenders[0] if self.script in ENGINES and lenders[0] else Lender(FALLBACK_FACE, 0)
        others = [lender for lender in lenders if lender]
        # The font for Hangul has no accents, only tone marks.
        accented = self.script == HANGUL and any(lender.family != first.family for lender in others)
        return replace(first, lacking=accented or any(lender.lacking for lender in others))

    def _lent_upright(self):
        """Whether a font for vertical text takes the letter from another at all."""
        if self.neutral or self.first == NO_BREAK_SPACE or unicodedata.category(self.first) == "Co":
            return False
        if self.script in _LENT_UPRIGHT or self.first > "\uffff" or self.first in _MARKS_OF_DIRECTION:
            return True
        accented = unicodedata.combining(self.text[-1]) and self.first != " " and not self.lender.lacking
        return self.sign or is_control(self.first) or bool(accented)

    @property
    def sign(self):
        """Whether a font of signs measures it."""
        return self.lender is not None and self.lender.family in _FONTS_OF_SIGNS

    @property
    def standing(self):
        """Whether it is an item of its own among letters that need shaping."""
        return self.sign or self.first == SOFT_HYPHEN or unicodedata.category(self.first) == "Sc"

    @property
    def apart(self):
        """What makes it an item of its own among letters without a shaper: nothing for these and for most signs."""
        category = unicodedata.category(self.first)
        eastern = self.first >= "\u3000" and category[0] == "P"
        return "eastern" if eastern else category if category == "Cn" else None

    @property
    def neutral(self):
        """Whether it takes the font of the letters beside it."""
        if len(self.text) > 1:
            return False
        plain = " " < self.first < "\x7f" and not self.first.isalpha()
        return plain or self.first in " \u2028\u202f\u205f" or (self.first == NO_BREAK_SPACE and self.script != HANGUL)


def _unserved(script, face):
    """Whether a face has no layout that Uniscribe needs for a script, so that it takes the letters from another."""
    return lacks_layout(script, face) is not None or (script == ARABIC and ENGINES[script].shaper(face) is None)


def _letters(own, characters, clusters, backward):
    """The items of a run of one direction as they stand from left to right, each a list of letters."""
    items, whole = [], whole_characters(characters)
    for script, members in itemize_letters(characters, sorted(index for one in clusters for index in one.indices)):
        texts = []
        for index in members:
            character = whole[index]
            second_half = character > "\uffff" and characters[index] >= "\udc00"
            if second_half or character in VARIATION_SELECTORS:
                continue
            if texts and (unicodedata.combining(character) or unicodedata.category(character) == "Me"):
                texts[-1] += character
            else:
                texts.append(character)
        unserved = own.face.outline and script in ENGINES and _unserved(script, own.face)
        letters = [_Letter(text, script, own, unserved) for text in texts]
        if script in ENGINES:
            # Signs are items of their own among these letters, with what is neutral after them.
            apart = False
            for letter in letters:
                began, apart = apart, letter.standing or (apart and letter.neutral)
                if letter is letters[0] or apart != began:
                    items.append([])
                items[-1].append(_Letter(letter.text, WESTERN, own) if apart else letter)
            continue
        if items and items[-1][0].script in ENGINES and items[-1][0].script != HANGUL:
            # An item of letters that need shaping keeps the signs behind it.
            signs = [*takewhile(lambda letter: letter.neutral, letters)]
            items[-1] += signs
            letters = letters[len(signs) :]
        if letters:
            items.append(letters)
    return [item[::-1] for item in reversed(items)] if backward else items


def _wanted(letters, place):
    """The font for a letter that the text's own lacks. A neutral one takes that of the letters beside it."""
    letter = letters[place]
    if letter.neutral:
        before = (one for one in reversed(letters[:place]) if not one.neutral)
        after = (one for one in letters[place + 1 :] if not one.neutral)
        beside = next(before, None) or next(after, letter)
        if beside.script != HANGUL and beside.lender and not beside.lender.unusable:
            return beside.lender
    return letter.lender or Lender(FALLBACK_FACE, 0)


def _measure(fonts, own, items):
    """Take the steps for the items of a run."""
    items = [[letter for letter in item if letter.text not in _TRANSPARENT] for item in items]
    letters = [letter for item in items for letter in item]
    start = 0
    for item in filter(None, items):
        _measure_item(fonts, own, letters, range(start, start + len(item)))
        start += len(item)


def _measure_item(fonts, own, letters, places):
    outline, vertical = own.face.outline, own.face.turned is not None
    script = letters[places[0]].script
    shaped = script in ENGINES and script != HANGUL
    lender = last = None  # The font of the letters that go on, and the one that the item ends with.
    lacking = False  # Whether the letter before was lacking in that font too.
    known = False  # Whether the text's own font has the letter before.
    apart = None  # What sets the letter before apart from others.
    for place in places:
        letter = letters[place]
        if vertical and letter.neutral and not letter.first.isspace():
            continue
        if letter.apart != apart and not letter.neutral:
            lender, apart, lacking = None, letter.apart, False
        if last and last.family in _FONTS_OF_SIGNS and not (shaped or letter.neutral or letter.lender == last):
            if outline:
                fonts.lend(last)
            last, known = None, False
        # Of letters in a row that the text's own font has, it is selected for the first.
        if letter.known and not known:
            fonts.select(0)
        goes_on, known = known and letter.known, letter.known
        if not letter.lacking:
            if letter.sign and outline:
                lender = last = letter.lender
                fonts.lend(lender)
            elif not (goes_on and letter.neutral):
                fonts.select(0)
                lender = None
            lacking = False
            continue
        if letter.neutral and lacking:
            continue
        wanted = _wanted(letters, place)
        other = lender and (wanted.family != lender.family or wanted.unusable or lender.unusable)
        if lender is None or (other and not letter.neutral):
            lender, lacking = wanted, False
        if wanted.unusable:
            fonts.fail(wanted)
            if not vertical:
                fonts.cell_high()
            lacking = True
            continue
        last = lender
        if not (lacking and wanted.lacking):
            fonts.lend(lender)
        lacking = wanted.lacking and not letter.neutral
        if lacking and not vertical:
            fonts.cell_high()
        elif unicodedata.category(letter.first) == "Co":
            fonts.select(0)
            last, lacking = None, True
    if last and not lacking and ((shaped and script != MYANMAR) or (last.family in _FONTS_OF_SIGNS and outline)):
        fonts.lend(last)


def borrowed_fonts(context, run, reversed_reading, analysed):
    """The steps that the language pack takes to measure a ``run`` with what its font lacks, none if it has it all.

    ``context`` is the ``TextPreparation`` laying it out; Uniscribe does not analyse the text of every face, nor that
    in a bitmap font without a character of a script that it shapes.
    """
    own = Strike(context, context._logical_font(run.request, run.face), run.face)
    # A bitmap font stands upright whatever its request says; those that Uniscribe makes turn.
    fonts = _Fonts(own, context._logical_font(context._current_font(), run.face))
    text = run.characters
    lenders = map(windows().lender, whole_characters(text))
    if analysed and (
        (own.face.outline and not own.face.whole_advances)
        or spaceless(own.face)
        or not (_TRANSPARENT | {SOFT_HYPHEN}).isdisjoint(text)
        or any(lender and lender.shaped for lender in lenders)
    ):
        for backward, clusters, _ in level_runs(text, reversed_reading):
            _measure(fonts, own, _letters(own, text, clusters, backward))
        return fonts.finished()
    # A symbol font has its characters in the private use area.
    coded = text if analysed else [chr(ord(one) & 0xFF) for one in text if ord(one) & 0xFF < 0x20]
    if any(is_control(one) and not own.cmap.get(ord(one)) and not blank_control(one, own.cmap) for one in coded):
        fonts.cell_high()
    return fonts.finished()
