"""What Uniscribe's engines for Hebrew, Thaana, Thai and Lao make of the items that GDI text has of them.

GDI+ has engines for the same scripts (``shaped_glyphs``), which share the
tables of the fonts and most of the order of characters, but not the clusters,
the dotted circles nor the places of points. Each function here takes an item's
strike, the face's ``ScriptShaper`` for the script or None, and the text, and
returns the ``ShapedGlyph`` of each glyph and the one that each character's
cluster starts at, both in logical order.
"""

import unicodedata
from typing import NamedTuple

from .bidi import VARIATIONS, combining, zero_width
from .characters import CIRCLE, JOINERS, ZERO_WIDTH_SPACE, ZWJ, ZWNJ
from .marks import is_point, ordered_points
from .opentype import Entry
from .shaped_glyphs import ABOVE, EVERY, NIKHAHIT, SARA_AA, SARA_AM, Shown
from .shaping import ShapedGlyph, clusters, divide_ligatures
from .uniscribe import CHARACTER

# The letters with points that fonts have as presentation forms, by the letter and its point.
_FORMS = {
    tuple(chr(int(code, 16)) for code in unicodedata.decomposition(chr(form)).split()): chr(form)
    for form in (0xFB1D, 0xFB1F, *range(0xFB2A, 0xFB4F))
    if unicodedata.decomposition(chr(form))
}
# Shin has its dot before its dagesh here, where Unicode takes these forms apart the other way round.
_FORMS |= {("\ufb2a", "\u05bc"): "\ufb2c", ("\ufb2b", "\u05bc"): "\ufb2d"}
# The dagesh and the dots of shin.
_INSIDE = "\u05bc\u05c1\u05c2"
_NO_VOWELS = "\u05b9\u05ba\u05bc\u05bf\u05c1\u05c2"
_RAFE_DAGESH, _DOT_DAGESH = "\u05bf\u05bc", ("\u05c1\u05bc", "\u05c2\u05bc")
# In bitmap and vector fonts the forms have byte codes from 6 on, but for those of alef, with a vowel and with rafe.
_UNCODED = "\ufb1d\ufb1f\ufb2e\ufb2f\ufb30\ufb4b\ufb4c\ufb4d\ufb4e"
_CODES = {form: code for code, form in enumerate(sorted({*_FORMS.values()} - {*_UNCODED}), 6)}
# Thai marks above and below, the letters that rise or go down where these stand, and what older fonts have for them.
_THAI_VOWELS, _THAI_BELOW = "\u0e31\u0e34\u0e35\u0e36\u0e37\u0e47", "\u0e38\u0e39\u0e3a"
_THAI_TONES = "\u0e48\u0e49\u0e4a\u0e4b\u0e4c"
_TALL, _DESCENDING = "\u0e1b\u0e1d\u0e1f", "\u0e0e\u0e0f"
_SHORT = {"\u0e0d": "\uf70f", "\u0e10": "\uf700"}
_VOWELS_LEFT = dict(zip(_THAI_VOWELS + NIKHAHIT, "\uf710\uf701\uf702\uf703\uf704\uf712\uf711", strict=True))
_TONES_LOW_LEFT, _TONES_LOW = "\uf705\uf706\uf707\uf708\uf709", "\uf70a\uf70b\uf70c\uf70d\uf70e"
_TONES_LEFT, _BELOW_LOW = "\uf713\uf714\uf715\uf716\uf717", "\uf718\uf719\uf71a"


class _Letters(NamedTuple):
    """The letters of a script that marks stand on, its sara am, the parts that this has, and the marks above."""

    letters: frozenset
    sara_am: str
    nikhahit: str
    sara_aa: str
    above: frozenset


_THAI = _Letters(frozenset(map(chr, range(0xE01, 0xE2F))), SARA_AM, NIKHAHIT, SARA_AA, ABOVE)
_LAO = _Letters(
    frozenset(map(chr, (*range(0xE81, 0xEAF), 0xEBD, *range(0xEDC, 0xEE0)))),
    "\u0eb3",
    "\u0ecd",
    "\u0eb2",
    frozenset("\u0eb1\u0eb4\u0eb5\u0eb6\u0eb7\u0ebb\u0ec8\u0ec9\u0eca\u0ecb\u0ecc\u0ecd\u0ece"),
)


def changes(face, shaper, text):
    """Whether the layout of a face substitutes or moves any glyph of a text without marks."""
    entries = _entries(face.cmap, shaper, [Shown(character, at) for at, character in enumerate(text)])
    glyphs = [entry.glyph for entry in entries]
    if shaper.substitutions:
        shaper.substitute(entries)
        if [entry.glyph for entry in entries] != glyphs:
            return True
    return moves(face, shaper, entries)


def moves(face, shaper, entries):
    """Whether the layout of a face changes the place or the width of any glyph."""
    if not shaper.touches({entry.glyph for entry in entries}):
        return False
    advances, offsets = shaper.positions.position(entries, [0] * len(entries), (face.units_per_em,) * 2)
    return any(advances) or any(map(any, offsets))


def _entries(cmap, shaper, shown):
    """A glyph for each character that an engine shows."""
    layout, blank = shaper and (shaper.substitutions or shaper.positions), cmap.get(32, 0)
    glyphs = [blank if zero_width(item.character) else cmap.get(ord(item.character), 0) for item in shown]
    return [
        Entry(glyph, at, EVERY, layout.glyph_class(glyph) if layout else 0, (at,)) for at, glyph in enumerate(glyphs)
    ]


def _shaped(shaper, shown, entries, stretches, wide="", every=False):
    """The glyphs once the font has substituted them. ``stretches`` tells from a character's place whether explicit
    advances widen it, ``every`` glyph of it or its first, and ``wide`` are characters that keep the width of a blank."""
    if shaper and shaper.substitutions:
        shaper.substitute(entries)
        divide_ligatures(entries)
    starts = clusters(entries, [item.joined for item in shown])
    last = {item.source: at for at, item in enumerate(shown)}
    glyphs = [
        ShapedGlyph(
            entry.glyph,
            entry.cluster,
            entry.features,
            entry.mark_class,
            entry.members,
            advances=(character := shown[entry.cluster].character) in wide or not zero_width(character),
            kind=CHARACTER if (every or entry.members) and stretches(entry.cluster) else 0,
        )
        for entry in entries
    ]
    return glyphs, [starts[last[at]] for at in range(len(last))]


def hebrew(strike, shaper, text):
    """Hebrew, whose points are reordered but never stand on dotted circles, and keep the widths that they have.

    Only the first point after a letter belongs to it, and each other one is a cluster of its own. In a font that both
    substitutes and places glyphs all belong to it up to one that it has already, and the others stand on blanks.
    For a face that doesn't place points the engine substitutes nothing, and moves the one that belongs to a letter to
    its middle, where it has no width. Without any layout it takes the presentation forms of letters with points too.
    There a dagesh, holam, rafe or dot of a shin that is in one of the font's forms stands beside a letter that has no
    form with it, and the point after it moves to its middle, but is a cluster of its own.
    """
    placed = shaper and shaper.substitutions and shaper.positions
    text, coded = ordered_points(text), not strike.face.outline
    forms = {} if shaper else _forms(strike, text)
    beside = () if shaper else _INSIDE if coded else _beside(strike)
    shown, letter, inside, points, centred = [], False, False, "", set()
    for at, character in enumerate(text):
        joined = letter and is_point(character)
        if placed and is_point(character):
            joined = letter = letter and character not in points
            points += character
            if not joined:
                shown.append(Shown(" ", at))
            shown.append(Shown(character, at, True))
            continue
        points, after = "", inside
        inside = at not in forms and character in beside and (joined or text[at - 1 : at + 1] != _RAFE_DAGESH)
        if joined and not inside:
            centred.add(at)
        letter = at in forms or inside or "\u05d0" <= character <= "\u05ea"
        if coded and at not in forms:
            # The dots of shin turn into a dagesh before one, and holam into the character after it.
            character = "\u05bc" if text[at : at + 2] in _DOT_DAGESH else character.replace("\u05b9", "\u05ba")
        shown.append(Shown(character, at, joined and not after))
    entries = []
    for at, entry in enumerate(_entries(strike.cmap, shaper, shown)):
        if at in forms:
            # A form that has two points stands there from the first of them.
            entries[-1].glyph = forms[at]
            entries[-1].members += entry.members
        else:
            entries.append(entry)
    last = _last_stretches(shown)
    stretches = lambda at: not shown[at].joined and (not placed or last(at))  # noqa: E731
    glyphs, starts = _shaped(placed and shaper, shown, entries, stretches)
    for glyph in glyphs if placed else ():
        glyph.advances &= shown[glyph.cluster].character != " " or text[shown[glyph.cluster].source] == " "
    if shaper is None or not shaper.positions:
        width = 0
        for glyph in glyphs:
            if glyph.cluster in centred:
                glyph.advances, glyph.right = False, int((width - strike.width(glyph.glyph)) / 2)
            else:
                width = strike.width(glyph.glyph)
    return glyphs, starts


def _beside(strike):
    """The points of the font's presentation forms that it doesn't take for vowels, which would go under a letter."""
    return {point for (_, point), form in _FORMS.items() if point in _NO_VOWELS and strike.cmap.get(ord(form))}


def _forms(strike, text):
    """The glyphs of presentation forms that the font has for letters with points, by the places of the points.

    A letter with two points may have a form in a font without the one for its first point. Bitmap and vector fonts
    are not asked: most have no such form, and show their default character.
    """
    glyphs = {form: strike.cmap.get(ord(form)) for form in _FORMS.values()} if strike.face.outline else _CODES
    result, whole, waiting = {}, "", []
    for at, character in enumerate(text):
        form = _FORMS.get((whole, character), "")
        waiting = [*waiting, at] if form else []
        whole = form or character
        if form and (glyph := glyphs.get(form)):
            result.update(dict.fromkeys(waiting, glyph))
            waiting = []
    return result


def thaana(strike, shaper, text):
    """Thaana, where explicit advances widen neither signs nor the letters that have them."""
    shown, based = [], False
    for at, character in enumerate(text):
        sign = "\u07a6" <= character <= "\u07b0"
        if sign and not based:
            shown.append(Shown(CIRCLE, at))
        shown.append(Shown(character, at, sign))
        based = "\u0780" <= character <= "\u07a5" or character == "\u07b1" or (based and zero_width(character))
    stretches, signed = [False] * len(shown), False
    for at in range(len(shown) - 1, -1, -1):
        character, sign = shown[at].character, shown[at].joined
        stretches[at] = not (sign or signed or character == CIRCLE)
        signed = sign or (signed and zero_width(character))
    return _shaped(shaper, shown, _entries(strike.cmap, shaper, shown), stretches.__getitem__)


def _last_stretches(shown):
    """Whether each character that is shown is the last one of its cluster."""
    return lambda at: at + 1 == len(shown) or not shown[at + 1].joined


def _older_thai(strike, text):
    """Thai in a font without substitutions for it: older ones have the marks for other places as private characters.

    Windows shows a box for each of these that a font lacks. Here it is the ordinary mark.
    """
    cmap, found, starts, count = strike.cmap, [], [], 0
    split = cmap.get(ord(NIKHAHIT)) and cmap.get(ord(SARA_AA))
    for at, character in enumerate(text):
        mark = _is_thai_mark(character) or character == SARA_AM
        if not (mark and found and "\u0e01" <= text[at - 1] <= "\u0e4e"):
            found.append([])
            start = count
        parts = NIKHAHIT + SARA_AA if character == SARA_AM and split and found[-1] else character
        found[-1] += [(part, at) for part in parts]
        count += len(parts)
        starts.append(start)
    glyphs = []
    for cluster in found:
        characters = [character for character, _ in cluster]
        for (character, source), form in zip(cluster, _thai_forms(characters), strict=True):
            mark, blank = _is_thai_mark(character), zero_width(character)
            glyph = strike.blank if blank else cmap.get(ord(form)) or cmap.get(ord(character), 0)
            glyphs.append(
                ShapedGlyph(
                    glyph,
                    source,
                    EVERY,
                    0,
                    (source,),
                    advances=not (mark or blank),
                    right=-strike.width(glyph) if mark else 0,
                )
            )
        # Explicit advances widen the last mark too where sara am comes apart.
        for last in glyphs[-1:] if characters[-1] != SARA_AA or len(cluster) == 1 else glyphs[-2:]:
            last.kind = CHARACTER
    return glyphs, starts


def _is_thai_mark(character):
    return "\u0e00" < character < "\u0e80" and unicodedata.category(character) == "Mn"


def _thai_forms(characters):
    """The characters of a letter and its marks, as older fonts have them for the places that the marks take."""
    letter, *marks = characters
    tall = letter in _TALL
    raised = any(mark in _THAI_VOWELS or mark == NIKHAHIT for mark in marks)
    below = any(mark in _THAI_BELOW for mark in marks)
    yield _SHORT.get(letter, letter) if below else letter
    for mark in marks:
        if mark in _THAI_TONES:
            forms = (_THAI_TONES, _TONES_LEFT) if raised else (_TONES_LOW, _TONES_LOW_LEFT)
            yield forms[tall][_THAI_TONES.index(mark)]
        elif mark in _THAI_BELOW and letter in _DESCENDING:
            yield _BELOW_LOW[_THAI_BELOW.index(mark)]
        else:
            yield _VOWELS_LEFT.get(mark, mark) if tall else mark


def thai(strike, shaper, text):
    """Thai, in a font with substitutions for it or without."""
    if not _substitutes(strike.face, "thai"):
        return _older_thai(strike, text)
    return _with_sara_am(strike, shaper, text, _THAI)


def lao(strike, shaper, text):
    """Lao, each of whose characters is a cluster of its own in a font without substitutions for it.

    With them, sara am has the nikhahit of Thai in a text that begins with a space, sign or circle. Windows showed that
    in a font without it, which leaves no trace.
    """
    if _substitutes(strike.face, "lao "):
        own = "\u0e80" < text[0] <= "\u0eff"
        return _with_sara_am(strike, shaper, text, _LAO if own else _LAO._replace(nikhahit=NIKHAHIT))
    shown = [Shown(character, at) for at, character in enumerate(text)]
    return _shaped(shaper, shown, _entries(strike.cmap, shaper, shown), lambda at: True)


def _substitutes(face, tag):
    return face.outline and tag in face.substituted_scripts


def _with_sara_am(strike, shaper, text, script):
    """Thai or Lao, where marks and sara am need a letter, or stand on a dotted circle, which carries one mark only.

    A mark below can't follow one above, nor any mark sara am. That comes apart, and its first part goes before the
    marks above. Either part and the circle leave no trace if the font lacks them. What explicit advances add goes after
    the last glyph of a cluster. The last glyph of the text keeps its width under narrower ones, so what follows is
    moved on.
    """
    present = lambda character: character if strike.cmap.get(ord(character)) else ZWNJ  # noqa: E731
    shown, carried, above = [], False, False
    for at, character in enumerate(text):
        if character in JOINERS:
            shown.append(Shown(character, at, at > 0))
            continue
        mark = unicodedata.category(character) == "Mn" or character == script.sara_am
        if not mark:
            shown.append(Shown(character, at))
            carried, above = character in script.letters or character == CIRCLE, False
            continue
        below = character not in script.above and character != script.sara_am
        if not carried or (below and above):
            shown.append(Shown(present(CIRCLE), at))
            carried = above = False
        if character == script.sara_am:
            place = len(shown)
            while shown[place - 1].joined and (shown[place - 1].character in (*script.above, *JOINERS)):
                place -= 1
            shown.insert(place, Shown(present(script.nikhahit), at, True))
            character, carried = present(script.sara_aa), False
        shown.append(Shown(character, at, True))
        above = above or not below
    wide = "" if ord(ZERO_WIDTH_SPACE) in strike.cmap else ZERO_WIDTH_SPACE
    glyphs, starts = _shaped(shaper, shown, _entries(strike.cmap, shaper, shown), _last_stretches(shown), wide, True)
    for glyph in glyphs:
        if glyph.cluster == glyphs[-1].cluster:
            glyph.kind = 0
    return glyphs, starts


def _added(character):
    """Whether a character belongs to the one before it, in letters that need no layout."""
    return character in VARIATIONS or (character <= "\uffff" and combining(character))


def latin(strike, shaper, units):
    """Letters and symbols that need no layout, whose marks and variations belong to them.

    A mark beyond U+FFFF stands alone, and a joiner that the text begins with belongs to the first letter. A variation
    that the face does not have leaves no trace.
    """
    text = units.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "surrogatepass")
    joiner = text[0] == ZWJ and len(text) > 1
    shown = [
        Shown(
            ZWJ if character in VARIATIONS and not strike.cmap.get(ord(character)) else character,
            at,
            bool(at) and (_added(character) or (joiner and at == 1)),
        )
        for at, character in enumerate(text)
    ]
    entries = _entries(strike.cmap, shaper, shown)
    glyphs, starts = _shaped(shaper, shown, entries, lambda at: at == 1 if joiner and at < 2 else not shown[at].joined)
    for glyph in glyphs:
        glyph.advances = glyph.advances and not glyph.mark
    return glyphs, [starts[at] for at, character in enumerate(text) for _ in range(1 + (character > "\uffff"))]
