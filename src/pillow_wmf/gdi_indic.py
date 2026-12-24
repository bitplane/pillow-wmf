"""What Uniscribe's engines for the scripts of India and Sinhala make of the items that GDI text has of them.

That for the scripts of India is GDI+'s (``indic``). GDI+'s engine for Sinhala
(``shaped_glyphs``) shares the features and their stages, but not where one
syllable ends nor what gets a dotted circle. A character joins the syllable
before it as long as ``_SINHALA`` allows it.
"""

import unicodedata
from dataclasses import replace

from .characters import (
    CIRCLE,
    FORMATTING,
    GRAPHEME_JOINER,
    JOINERS,
    VARIATION_SELECTORS,
    ZERO_WIDTH_SPACE,
    is_mark,
)
from .gdi_engines import moves
from .indic import OTHERS, SCRIPTS, apply, in_order, kinds_of
from .indic import shaped as indic_shaped
from .opentype import Entry
from .scripts import SINHALA
from .shaped_glyphs import ENGINES, EVERY, INDIC, Shown, in_clusters
from .shaping import ShapedGlyph, clusters, divide_ligatures
from .uniscribe import BLANK

# The variation selectors and the grapheme joiner.
IGNORED = {**dict.fromkeys(VARIATION_SELECTORS, "~"), GRAPHEME_JOINER: "="}


def glyphs(strike, shaper, text, tag, backward=False):
    """The glyphs of an item, and the one that each character's cluster starts at, both in logical order.

    ``tag`` is what fonts call the script, and ``backward`` whether the item reads right to left.
    """
    if tag == "sinh":
        return sinhala(strike, shaper, text)
    if tag in SCRIPTS:
        cmap = lambda characters: [strike.cmap.get(ord(character), 0) for character in characters]  # noqa: E731
        entries, shown, heads = indic_shaped(text, cmap, shaper.substitutions, tag, gdi=True)
        return placed_glyphs(entries, shown), heads
    if tag in ("khmr", "mym2", "hang"):
        from . import gdi_syllables

        engines = {"khmr": gdi_syllables.khmer, "mym2": gdi_syllables.myanmar, "hang": gdi_syllables.hangul}
        return engines[tag](strike, shaper, text)
    from .gdi_universal import universal

    return universal(strike, shaper, text, tag, backward)


def has_forms(face, tag):
    """Whether Windows draws a script of India in a face that has a layout for it, and in no other.

    It needs GDEF and the script in GPOS. All but Tamil and Malayalam need a form of a consonant with a virama too, in
    the order that the font's layout has them in. The form of ra below a letter doesn't tell in two scripts.
    """
    tags = next(tags for tags in INDIC.values() if tag in tags)
    if not face.classes_glyphs or face.positioned_scripts.isdisjoint(tags):
        return False
    if tag in ("tml2", "mlm2"):
        return True
    layout, script = face.script_shaper(tag).substitutions, SCRIPTS[tag]
    virama = face.cmap.get(ord(script.virama), 0)
    consonants = [glyph for code in range(script.block + 0x15, script.block + 0x3A) if (glyph := face.cmap.get(code))]
    after = layout.script != tag  # An older layout has the virama last in all of them.
    return bool(virama) and any(
        _joins(layout, feature, (letter, virama) if after or feature in ("rphf", "half") else (virama, letter))
        for feature in ("rphf", "half", "blwf", "pstf", "pref", "vatu")
        if layout.features.get(feature)
        for letter in consonants
        if feature != "vatu" or tag not in ("dev2", "gjr2") or letter != face.cmap.get(ord(script.ra))
    )


def _joins(layout, feature, pair):
    """Whether a feature does something to two glyphs that it doesn't do to either alone."""

    def applied(glyphs):
        entries = [Entry(glyph, 0, frozenset((feature,)), layout.glyph_class(glyph), ()) for glyph in glyphs]
        apply(layout, entries, feature)
        return [entry.glyph for entry in entries]

    return applied(pair) != applied(pair[:1]) + applied(pair[1:])


def changes(face, shaper, text, tag):
    """Whether the layout of a face changes or moves any glyph of a text without marks."""
    shaped, _ = glyphs(face, shaper, text, tag)
    if [glyph.glyph for glyph in shaped] != [face.cmap.get(ord(character), 0) for character in text]:
        return True
    return moves(face, shaper, shaped)


def placed_glyphs(entries, shown, spaces=BLANK, hidden=()):
    """Glyphs as an item has them, numbered in the order that they have now, as a mark sits on what is before it.

    Explicit advances go to the ``spaces`` among them, or else to the last glyph.
    """
    entries, shown = in_order(entries, shown)
    return [
        ShapedGlyph(
            entry.glyph,
            entry.cluster,
            entry.features,
            entry.mark_class,
            entry.members,
            advances=not (entry.glyph in hidden or (len(entry.members) == 1 and shown[entry.members[0]] in JOINERS)),
            kind=spaces if shown[entry.cluster] == " " else 0,
        )
        for entry in entries
    ]


# The states of a cluster of Sinhala, as ``walked`` takes them. H is the virama, J the joiner and j the non-joiner. Vowel
# signs stand in the order of their parts before the letter e, above it i, below it u and after it r, where E has the
# first two and s the first and the last. After them come the sign above n and the others a.
_SINHALA_AFTER = {"a": "after"}
_SINHALA_POST = {"r": "post", "n": "above", **_SINHALA_AFTER}
_SINHALA_VOWELS = {"i": "upper", "u": "lower", **_SINHALA_POST}
_SINHALA_LETTER = {"e": "before", "E": "upper", "s": "post", **_SINHALA_VOWELS}
_SINHALA_JOINED = {
    "letter": {"H": "virama", **_SINHALA_LETTER},
    "before": _SINHALA_LETTER,
    "upper": _SINHALA_VOWELS,
    "lower": {"u": "lower", **_SINHALA_POST},
    "post": _SINHALA_POST,
    "above": {"n": "above", **_SINHALA_AFTER},
    "after": _SINHALA_AFTER,
}
_SINHALA = {
    **{state: {**after, "J": f"{state} joined", "j": "end"} for state, after in _SINHALA_JOINED.items()},
    **{f"{state} joined": {**after, "j": "end"} for state, after in _SINHALA_JOINED.items()},
    "virama": {"C": "letter", "V": "letter", "J": "virama joined", "j": "end", "=": "hidden"},
    "hidden": {"H": "virama"},
    "virama joined": {"C": "letter"},
    "other": {"J": "end", "j": "end"},
    "end": {},
}
_SINHALA_STARTS = {**dict.fromkeys("CDVP-", "letter"), **dict.fromkeys("HeEsiurnaJj", "end")}
_SINHALA_SIGNS = frozenset("HeEsiurna")
_SINHALA_KINDS = kinds_of("n81 a82-83 Hca id2-d3 ud4 ud6 ed9 Eda edb sdc-de")
# Vowel signs that make another letter of the vowel before them don't join it.
_SINHALA_NEVER = frozenset(
    letter + sign
    for letter, signs in {
        "\u0d85": "\u0dcf\u0dd0\u0dd1",
        "\u0d8b": "\u0ddf",
        "\u0d8d": "\u0dd8",
        "\u0d8f": "\u0ddf",
        "\u0d91": "\u0dd9\u0dda\u0ddc\u0ddd\u0dde",
        "\u0d94": "\u0ddf",
    }.items()
    for sign in signs
)
_SINHALA_ENGINE = replace(
    ENGINES[SINHALA],
    split={"\u0dda": "\u0dd9\u0dca", "\u0ddc": "\u0dd9\u0dcf", "\u0ddd": "\u0dd9\u0ddd", "\u0dde": "\u0dd9\u0ddf"},
)


def _sinhala_kind(character):
    code = ord(character)
    if character in OTHERS:
        return OTHERS[character]
    if character in " -":
        return character
    if character in IGNORED:
        return IGNORED[character]
    if not 0xD80 <= code < 0xE00:
        if unicodedata.combining(character):
            return "r"
        return "D" if "0" <= character <= "9" else "-" if character == "\xd7" else ""
    if 0xD9A <= code <= 0xDC6:
        return "C"
    if 0xD85 <= code <= 0xD96:
        return "V"
    if is_mark(character):
        return _SINHALA_KINDS.get(code & 0xFF, "r")
    return "-" if unicodedata.category(character) == "Nd" else ""


def walked(kinds, states, starts, other="end", never=()):
    """Go through the ``kinds`` of characters in a table of states, and give the states of each one's cluster before and
    after it, of which the first is None where the character begins one. A state of the table has the kinds that may
    follow, * for any other, and the state that each leads to, None for the same. ~ joins everywhere and changes nothing,
    and = the same but at an end. Places in ``never`` begin a cluster anyway."""
    state = None
    for at, kind in enumerate(kinds):
        before, after = state, states[state] if state else {}
        if state and kind == "~":
            pass
        elif kind in after and at not in never:
            state = after[kind] or state
        elif state and kind == "=" and state != "end":
            pass
        elif "*" in after:
            state = after["*"]
        else:
            before, state = None, starts.get(kind, other)
        yield before, state


def sinhala(strike, shaper, text):
    """An item of Sinhala, which has the engine of GDI+ but for its clusters and the parts of some vowel signs."""
    shown, last = [], []
    kinds = [_sinhala_kind(character) for character in text]
    never = {at + 1 for at in range(len(text)) if text[at : at + 2] in _SINHALA_NEVER}
    for at, (before, _) in enumerate(walked(kinds, _SINHALA, _SINHALA_STARTS, "other", never)):
        character, sign = text[at], kinds[at] in _SINHALA_SIGNS
        if before is None and sign:
            shown.append(Shown(CIRCLE, at))
        if kinds[at] != "~" or not at:
            for part in _SINHALA_ENGINE.split.get(character, character):
                shown.append(Shown(part, at, before is not None or sign or part != character))
        last.append(len(shown) - 1)
    glyphs = [strike.cmap.get(ord(item.character), 0) for item in shown]
    # A font may do no more than place the marks, or nothing.
    layout, substitute = shaper and shaper.positions, lambda *_: False
    if shaper and shaper.substitutions:
        layout, substitute = shaper.substitutions, shaper.substitute
    entries = [
        Entry(glyph, at, EVERY, layout.glyph_class(glyph) if layout else 0, (at,)) for at, glyph in enumerate(glyphs)
    ]
    entries, shown, _ = in_clusters(entries, shown, _SINHALA_ENGINE, substitute)
    divide_ligatures(entries)
    starts = clusters(entries, [item.joined for item in shown])
    # Characters without a look are hidden by their glyphs, so if the font lacks one, all that it lacks are.
    hidden = {strike.cmap.get(ord(character), 0) for character in FORMATTING}
    glyphs = placed_glyphs(entries, "".join(item.character for item in shown), spaces=0, hidden=hidden)
    for glyph in glyphs:
        if shown[glyph.cluster].character == ZERO_WIDTH_SPACE:
            glyph.glyph, glyph.advances = strike.cmap.get(32, 0), True
        elif glyph.glyph in hidden:
            glyph.glyph = strike.cmap.get(32, 0)
    return glyphs, [starts[at] for at in last]
