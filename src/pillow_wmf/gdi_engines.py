"""What Uniscribe's engines for Hebrew, Thaana, Thai and Lao make of the items that GDI text has of them.

GDI+ has engines for the same scripts (``shaped_glyphs``), which share the
tables of the fonts and most of the order of characters, but not the clusters,
the dotted circles nor the places of points. Each function here takes an item's
strike, the face's ``ScriptShaper`` for the script or None, and the text, and
returns the ``ShapedGlyph`` of each glyph and the one that each character's
cluster starts at, both in logical order.
"""

import unicodedata

from .bidi import VARIATIONS, combining, zero_width
from .characters import CIRCLE, ZWJ
from .marks import is_point, ordered_points
from .opentype import Entry
from .shaped_glyphs import EVERY, SARA_AA, SARA_AM, Shown
from .shaped_glyphs import thai as thai_parts
from .shaping import ShapedGlyph, clusters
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


def _shaped(shaper, shown, entries, stretches, wide=""):
    """The glyphs once the font has substituted them. ``stretches`` tells from a character's place whether explicit
    advances widen it, and ``wide`` are characters that keep the width of a blank."""
    if shaper and shaper.substitutions:
        shaper.substitute(entries)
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
            kind=CHARACTER if stretches(entry.cluster) else 0,
        )
        for entry in entries
    ]
    return glyphs, [starts[last[at]] for at in range(len(last))]


def hebrew(strike, shaper, text):
    """Hebrew, whose points are reordered but never stand on dotted circles, and keep the widths that they have.

    Only the first point after a letter belongs to it. Each other one is a cluster of its own. For a face without
    layout the engine takes the presentation forms of letters with points and moves the point that belongs to a letter
    back into its middle, where it has no width. There the point after a dagesh or the dot of a shin is a first one too.
    """
    text = ordered_points(text)
    forms = {} if shaper else _forms(strike, text)
    shown, letter = [], False
    for at, character in enumerate(text):
        joined = letter and is_point(character)
        shown.append(Shown(character, at, joined))
        inside = shaper is None and joined and character in _INSIDE
        letter = at in forms or inside or "\u05d0" <= character <= "\u05ea"
    entries = []
    for at, entry in enumerate(_entries(strike.cmap, shaper, shown)):
        if at in forms:
            # A form that has two points stands there from the first of them.
            entries[-1].glyph = forms[at]
            entries[-1].members += entry.members
        else:
            entries.append(entry)
    glyphs, starts = _shaped(shaper, shown, entries, lambda at: not shown[at].joined)
    if shaper is None:
        width = 0
        for glyph in glyphs:
            if shown[glyph.cluster].joined:
                # In a bitmap or vector font a dagesh stands beside its letter, as Windows showed with one on an alef.
                if strike.face.outline or shown[glyph.cluster].character != "\u05bc":
                    glyph.advances, glyph.right = False, int((width - strike.width(glyph.glyph)) / 2)
            else:
                width = strike.width(glyph.glyph)
    return glyphs, starts


def _forms(strike, text):
    """The glyphs of presentation forms that the font has for letters with points, by the places of the points.

    A letter with two points may have a form in a font without the one for its first point.
    """
    result, whole, waiting = {}, "", []
    for at, character in enumerate(text):
        form = _FORMS.get((whole, character), "")
        waiting = [*waiting, at] if form else []
        whole = form or character
        if form and (glyph := strike.cmap.get(ord(form))):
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


def thai(strike, shaper, text):
    """Thai, where a mark or sara am needs a letter or a mark right before it, or stands on a dotted circle.

    What explicit advances add goes after the last glyph of a cluster, which sara am does not leave. The last glyph of
    the text keeps its width under narrower ones, so what follows is moved on.
    """
    is_thai = lambda character: "\u0e01" <= character <= "\u0e4e"  # noqa: E731
    is_mark = lambda character: unicodedata.category(character) == "Mn" or character == SARA_AM  # noqa: E731
    bare = [at for at in range(1, len(text)) if is_mark(text[at]) and not is_thai(text[at - 1])]
    shown = []
    for start, end in zip([0, *bare], [*bare, len(text)], strict=True):
        if text[start:end].startswith(SARA_AM):
            shown.append(Shown(CIRCLE, start))
        shown += [item._replace(source=item.source + start) for item in thai_parts(text[start:end])]
    shown = [
        item._replace(joined=item.joined or (item.character == SARA_AA and text[item.source] == SARA_AM))
        for item in shown
    ]
    glyphs, starts = _shaped(shaper, shown, _entries(strike.cmap, shaper, shown), _last_stretches(shown), wide="\u200b")
    glyphs[-1].kind = 0
    return glyphs, starts


def lao(strike, shaper, text):
    """Lao, each of whose characters is a cluster of its own."""
    shown = [Shown(character, at) for at, character in enumerate(text)]
    return _shaped(shaper, shown, _entries(strike.cmap, shaper, shown), lambda at: True)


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
    return glyphs, [starts[at] for at, character in enumerate(text) for _ in range(1 + (character > "\uffff"))]
