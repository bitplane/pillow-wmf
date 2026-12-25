"""The vertical faces of outline fonts, which Windows offers under the names of the fonts with an @ before them.

They lay the characters of East Asia on their side, turned a quarter anticlockwise, and the others as they are, so that
a run turned by 270 degrees reads as a column. A character on its side takes the height of its cell in the column. With
PostScript outlines every glyph lies on its side: the font has others for the characters that are not to stand upright.
"""

import re
from copy import copy
from fractions import Fraction
from functools import cache, cached_property
from struct import unpack_from

# The code pages of which a font needs one for a vertical face, by their bits in OS/2. The first here that it lists
# decides which characters lie on their side.
CODEPAGES = {17: 932, 20: 950, 18: 936, 19: 949}
VERTICAL_CODEPAGES = sum(1 << bit for bit in CODEPAGES)
# Characters on their side in every font.
SIDEWAYS = re.compile(
    "[\u1100-\u11ff\u2000-\u206f\u2100-\u214f\u2460-\u24ff\u25a0-\u27ff\u3001-\u319f\u31f0-\ua4cf\uac00-\ud7a3"
    "\ue000-\ufaff\ufe30-\ufe4f\uff01-\uff60\uffe0-\uffee]"
)
# Where Windows writes other characters with two bytes than Python does: those it adds, often as one like them, and
# those it has none for.
ADDED = {
    932: "\xab\xaf\xb5\xb7\xb8\xbb",
    936: "\xa2\xa3\xa5\xaf\xb4\xb5\xc0\xc1\xc8\xc9\xca\xcc\xcd\xd2\xd3\xd9\xda\xdc\u0100\u0112\u011a\u012a\u014c\u016a"
    "\u01c1\u01cd\u01cf\u01d1\u01d3\u01d5\u01d7\u01d9\u01db\u2218\u223c",
    949: "\xa2\xa3\xa5\xa9\xab\xac\xb5\xbb\u0110",
    950: "\xa8\xb4\xb5\xb8\u0305\u2216\u2218\u2263\u2307",
}
LACKING = {932: re.compile("\u2212"), 950: re.compile("[\u0400-\u04ff\u223c]")}
# The half-width letters of Hangul, which Windows writes as the full ones.
HALF_HANGUL = re.compile("[\uffa0-\uffbe\uffc2-\uffc7\uffca-\uffcf\uffd2-\uffd7\uffda-\uffdc]")


@cache
def sideways_characters(codepages: int) -> frozenset[str]:
    """The characters outside ``SIDEWAYS`` on their side in a font that lists ``codepages``, the bits in OS/2.

    They are those of two bytes in the code page that decides. Beside Latin 1 there are none.
    """
    codepage = next((page for bit, page in CODEPAGES.items() if codepages >> bit & 1), None)
    if codepage is None or codepages & 1:
        return frozenset()
    lacking = LACKING.get(codepage)
    return frozenset(ADDED[codepage]) | {
        character
        for character in map(chr, range(0x80, 0x10000))
        if len(character.encode(f"cp{codepage}", "ignore")) == 2
        and not (lacking and lacking.match(character))
        or codepage == 949
        and HALF_HANGUL.match(character)
    }


def vertical_feature(font, *, postscript: bool):
    """The feature of a font's GSUB table with the glyphs for vertical text, or None.

    Windows takes the first ``vert``, whatever script that is for. For PostScript outlines it takes ``vrt2``, and
    offers no vertical face without it.
    """
    table = font["GSUB"].table if "GSUB" in font else None
    if table is None or not (table.FeatureList and table.LookupList):
        return None
    tag = "vrt2" if postscript else "vert"
    return next((record.Feature for record in table.FeatureList.FeatureRecord if record.FeatureTag == tag), None)


def other_forms(font, *, postscript: bool) -> dict[int, int]:
    """The glyphs for vertical text by those they replace.

    Windows takes only those that are listed one by one (format 2), but for PostScript outlines either format. There
    a step back (format 1) ends beyond the last glyph, and gives the glyph for missing characters.
    """
    feature = vertical_feature(font, postscript=postscript)
    if feature is None:
        return {}
    data, forms = font.getTableData("GSUB"), {}
    lookups = unpack_from(">H", data, 8)[0]
    for number in feature.LookupListIndex:
        lookup = lookups + unpack_from(">H", data, lookups + 2 + 2 * number)[0]
        for place, subtable in enumerate(font["GSUB"].table.LookupList.Lookup[number].SubTable):
            at = lookup + unpack_from(">H", data, lookup + 6 + 2 * place)[0]
            if hasattr(subtable, "ExtSubTable"):
                subtable, at = subtable.ExtSubTable, at + unpack_from(">L", data, at + 4)[0]
            if subtable.LookupType != 1:
                continue
            kind, _, step = unpack_from(">HHh", data, at)
            if kind == 2 or postscript:
                back = kind == 1 and step < 0
                for old, new in subtable.mapping.items():
                    if back or new < font.getGlyphCount():
                        forms.setdefault(old, 0 if back else new)
    return forms


class TurnedGlyphs:
    """The glyphs that the vertical face of ``level`` lays on their side, and where."""

    def __init__(self, level):
        self.level = level
        # The cell of a glyph for which the font has none.
        self.ownless = level.upright_metrics.ascent + level.upright_metrics.descent, level.upright_metrics.ascent
        self.ascent, self.descent = level.upright_metrics.ascent, level.upright_metrics.descent
        self._all = not level.truetype
        if self._all:
            # The em is centred on the typographic cell.
            self.descent = Fraction(level.units_per_em - self.ascent + self.descent, 2)
        # The font's box as it lies: a cell begins where it does, and is as high as the box and the em at least.
        left, _, right, _ = level.bounds
        below = self.descent - left
        self.em = max(level.units_per_em, right - left) - below, below
        with level.tables() as font:
            forms = other_forms(font, postscript=self._all)
        self.cmap = {code: forms.get(glyph, glyph) for code, glyph in level.cmap.items()}
        others = sideways_characters(level.codepages)
        self._glyphs = frozenset(
            glyph for code, glyph in self.cmap.items() if chr(code) in others or SIDEWAYS.match(chr(code))
        )

    def __contains__(self, index: int) -> bool:
        return self._all or index in self._glyphs

    def cell(self, index: int) -> tuple[int, int]:
        """The height of a glyph's cell, and how far its top is above the glyph's baseline, in font units."""
        if self._all:  # Without a look at the outline, which would have to be drawn.
            return self.level.upright_metrics.cell(index, 0)[0], self.ascent
        if index not in self.level.upright_metrics.cells:
            return self.ownless
        _, top = self.level.ink_heights.get(index, (0, 0))
        return self.level.upright_metrics.cell(index, top)

    @cached_property
    def slanted(self) -> "TurnedGlyphs":
        """The glyphs in a run off the axes, where a font without heights for its cells has those of the Windows cell."""
        turned = copy(self)
        if not self._all:
            turned.ownless = self.level.ascent + self.level.descent, self.level.ascent
        return turned

    def advance(self, index: int, level: int) -> int:
        """The advance of a glyph of the vertical face, whose advance in the level one is ``level``."""
        return self.cell(index)[0] if index in self else level

    def matrix(self, matrix) -> tuple:
        """A notional-to-device matrix for glyphs on their side."""
        a, b, c, d = matrix
        return b, -a, d, -c


class TurnedExtents:
    """The extents of black boxes along a run in a vertical face, or with ``axis`` 1 across it, by glyph."""

    def __init__(self, turned: TurnedGlyphs, axis: int):
        self._turned, self._axis = turned, axis

    def get(self, index: int, default=None):
        turned, level = self._turned, self._turned.level
        if index not in turned:
            return (level.ink_heights if self._axis else level.ink_spans).get(index, default)
        if index not in level.ink_spans:
            return default
        if self._axis:
            left, right = level.ink_spans[index]
            return left - turned.descent, right - turned.descent
        (bottom, top), (_, above) = level.ink_heights[index], turned.cell(index)
        return above - top, above - bottom

    def __contains__(self, index: int) -> bool:
        return index in self._turned.level.ink_spans

    def __getitem__(self, index: int) -> tuple[int, int]:
        extent = self.get(index)
        if extent is None:
            raise KeyError(index)
        return extent
