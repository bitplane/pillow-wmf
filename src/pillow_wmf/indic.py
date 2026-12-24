"""The engine of Windows' shaping library for the scripts of India, the same in GDI+ and in GDI.

Text falls into syllables, after vowel signs of two parts have come apart. A
character joins the syllable before it as long as ``_next`` allows it, and each
syllable is one cluster. One that starts with a mark gets a dotted circle.

In a syllable a ra and virama before another consonant become a reph, the last
consonant that has no form below, after or before it in the font is the base,
and those before it take half forms. The basic features apply one after the
other, each to its own glyphs. Then the vowel signs that are written first go
before all of them, the reph and the signs after the base get their order, and
the other features apply to all glyphs.
"""

import unicodedata
from dataclasses import dataclass
from itertools import chain, dropwhile, pairwise, takewhile

from .characters import CIRCLE, JOINERS, NO_BREAK_SPACE, ZERO_WIDTH_SPACE, ZWJ, ZWNJ
from .opentype import Entry

# The basic features, each for its own glyphs and one after the other, and those for all after.
BASIC = ("nukt", "akhn", "rphf", "rkrf", "pref", "blwf", "abvf", "half", "pstf", "vatu", "cjct")
PRESENTATION = ("init", "pres", "abvs", "blws", "psts", "haln", "calt", "clig", "liga", "rlig", "locl")
EVERYWHERE = frozenset(("nukt", "akhn", "rkrf", "pref", "abvf", "pstf", "vatu", "cjct") + PRESENTATION)


@dataclass(frozen=True)
class Script:
    """A script of India. Its block has the same layout as that of Devanagari."""

    tag: str
    block: int

    @property
    def ra(self) -> str:
        return chr(self.block + 0x30)

    @property
    def virama(self) -> str:
        return chr(self.block + 0x4D)


SCRIPTS = {
    tag: Script(tag, block)
    for tag, block in {
        "dev2": 0x900,
        "bng2": 0x980,
        "gur2": 0xA00,
        "gjr2": 0xA80,
        "ory2": 0xB00,
        "tml2": 0xB80,
        "tel2": 0xC00,
        "knd2": 0xC80,
        "mlm2": 0xD00,
    }.items()
}
# The kinds of characters by script, as places in its block: consonants C, vowels V, nuktas N, signs above a and after
# e, and vowel signs before the consonants l, above t, below b, both above and below or before w, before and after x,
# above and after y, all three z, and after r. All others stand alone.
_KINDS = {
    "dev2": "C15-39 C58-5f C78-7f V04-14 V60-61 V72-77 N3c a00-02 a51-54 e03 l3f l4e t3a t45-48 t55 b41-44 b56-57 b62-63"
    " r3b r3e r40 r49-4c r4f",
    "bng2": "R70 C15-39 C4e C5c-5f C71 V00 V05-14 V60-61 N3c a01 m7e e02-03 l3f l47-48 b41-44 b62-63 r3e r40 r57 x4b-4c",
    "tml2": "V05-14 C15-39 a02 l46-48 t40 b41-42 r3e-3f r57 x4a-4c",
    "mlm2": "C15-3a C54-56 C7a-7f V05-14 V5f-61 a00-01 e02-03 l46-48 t3b-3c b62-63 r3e-44 r57 x4a-4c F4e",
    "gur2": "C15-39 C59-5e V05-14 V72-73 N3c a01-02 n51 a70-71 n75 e03 l3f t47-4c b41-42 r3e r40",
    "gjr2": "C15-39 C79 V05-14 V60-61 N3c N7d-7f a01-02 m7a a7b m7c e03 l3f t45-48 b41-44 b62-63 r3e r40 r49-4c",
    "ory2": "C15-39 C5c-5f C71 V05-14 V60-61 N3c a01 e02-03 l47 t3f t56 b41-44 b62-63 w48 r3e r40 r55 x4b y57 z4c",
    "tel2": "C15-39 C58-5d V05-14 V60-61 N3c a00 a04 e01-03 t3e-40 t46-47 t4a-4c t55 b56 b62-63 w48 r41-44",
    "knd2": "C15-39 C5d-5e V05-14 V60-61 N3c a01 e02-03 e73 t3f t46 t4c b62-63 r3e r41-44 r55-56 y40 y47-48 y4a-4b",
}
# The states of a syllable: which kinds of characters may follow, and the state that each leads to. R is ra, J the
# joiner, j the non-joiner and D what takes signs like a consonant. n is a nukta only right after a consonant, and m
# goes after all others. A state of vowel signs is the signs so far.
_SIGNS = {"a": "above", "e": "after", "m": "last"}
_VOWEL_SIGNS = {sign: sign for sign in "ltbwxyzr"}
_LETTERS = dict.fromkeys("CRD", "consonant")
_JOINERS = {"J": "joined", "P": "joined", "j": "apart"}
_STATES = {
    "consonant": {"N": "nukta", "n": "own", "H": "virama", **_JOINERS, **_SIGNS, **_VOWEL_SIGNS},
    "nukta": {"N": "nuktas", "n": "own", "H": "virama", **_JOINERS, **_SIGNS, **_VOWEL_SIGNS},
    "nuktas": {"H": "virama", **_JOINERS, **_SIGNS, **_VOWEL_SIGNS},
    "own": {"H": "own virama", **_SIGNS, **_VOWEL_SIGNS},
    "own virama": _SIGNS,
    "virama": {
        **_LETTERS,
        "N": "virama nukta",
        "J": "half",
        "P": "half",
        "j": "end",
        "a": "virama above",
        "e": "after",
        "m": "last",
    },
    "virama nukta": {**_LETTERS, "J": "half", "P": "half", "j": "end", "a": "virama above", "e": "after"},
    "virama above": {"N": "above", "e": "after", "J": "end", "j": "end"},
    "half": {**_LETTERS, "V": "vowel", "N": "joined", **_SIGNS},
    "joined": {**_LETTERS, "V": "vowel", "H": "joined virama", "N": "nukta", **_SIGNS, **_VOWEL_SIGNS},
    "joined virama": _LETTERS,
    "apart": {
        "H": "apart virama",
        "N": "nuktas",
        "n": "own",
        "J": "joined",
        "P": "joined",
        "j": "apart",
        **_SIGNS,
        **_VOWEL_SIGNS,
    },
    "apart virama": {**_LETTERS, "N": "virama nukta", "J": "end", "j": "end", **_SIGNS},
    "vowel": {"N": "vowel nukta", "H": "virama", **dict.fromkeys("JPj", "vowel joined"), **_SIGNS},
    "vowel nukta": {"N": "vowel nuktas", "H": "virama", **dict.fromkeys("JPj", "vowel joined"), **_SIGNS},
    "vowel nuktas": _SIGNS,
    "vowel joined": {**dict.fromkeys("CRD", "vowel"), "H": "open virama"},
    "open virama": {**_LETTERS, "N": "virama nukta", "e": "after"},
    "above": {"e": "after", "m": "last", "j": "end"},
    "after": {"e": "after", "m": "last", "j": "end"},
    # A ra at the start may become a reph, also on a vowel letter, or with a joiner stand like a consonant.
    "ra": {"N": "nukta", "n": "own", "H": "ra virama", **_JOINERS, **_SIGNS, **_VOWEL_SIGNS},
    "ra virama": {**_LETTERS, "V": "vowel", "N": "virama nukta", "J": "ra half", "P": "half", "j": "end", **_SIGNS},
    "ra half": {**_LETTERS, "V": "vowel", "H": "joined virama", "N": "nukta", **_SIGNS, **_VOWEL_SIGNS},
    # A dot reph, which stands before its consonant, and joiners at the start.
    "reph": _LETTERS,
    "joiner": {"H": "joined virama", **dict.fromkeys("Naemltbwrxyz", "end")},
    "space": dict.fromkeys("HNJaeltbwrxyz", "end"),
    "hyphen": dict.fromkeys("aeltbwrxyz", "end"),
    "last": {"j": "end"},
    "end": {},
}
# What starts a syllable after a state in some scripts, although it joins in the others.
_APART = {
    ("virama above", "J"): SCRIPTS.keys() - {"dev2"},
    ("virama above", "N"): {"gur2", "gjr2"},
}
_STARTS = {**_LETTERS, "R": "ra", "V": "vowel", "J": "joiner", "P": "space", "-": "hyphen", "F": "reph"}


def _next(state, kind):
    """The state of a syllable once a character of some kind joins it, None where that begins another."""
    if state in _STATES:
        if state.startswith("vowel") and kind in _VOWEL_SIGNS:
            return "V" + kind
        return _STATES[state].get(kind)
    signs = state.rstrip("N")
    if kind == "N":
        return state + "N" if "N" not in state else None
    if kind == "H":
        return state + "H" if "H" not in state else None
    if kind in _SIGNS:
        return _SIGNS[kind]
    if kind not in _VOWEL_SIGNS:
        return None
    before = [sign for sign in state if sign in _VOWEL_SIGNS]
    if kind != "r":
        if before[-1] == "r":
            allowed = kind in "xyz" and set(before) == {"r"}
        else:
            rising = "ltbwxyz".index(kind) > "ltbwxyz".index(before[-1])
            allowed = rising and len(set(before) - set("lr")) < 2
        if not allowed:
            return None
    # Any number of signs after the letter may follow each other, and the state is the same for all of them.
    return signs if signs[-1] == kind == "r" else signs + kind


def kinds_of(spec):
    """The kind of each character of a script's block that has one, by its place there."""
    kinds = {}
    for part in spec.split():
        first, _, last = part[1:].partition("-")
        kinds.update(dict.fromkeys(range(int(first, 16), int(last or first, 16) + 1), part[0]))
    return kinds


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


_TABLES = {tag: {0x4D: "H", **kinds_of(spec), 0x30: "R"} for tag, spec in _KINDS.items()}
# Gurmukhi's signs that have no circle.
_ALONE = ("\u0a51", "\u0a75")
# Vowel signs that make another letter of the vowel before them don't join it.
_NEVER = frozenset(
    vowel + sign
    for vowel, signs in {
        "\u0905": "\u093e\u0946\u0949\u094a\u094b\u094c",
        "\u0906": "\u0945\u0946\u0947\u0948",
        "\u090f": "\u0945\u0946\u0947",
        "\u0985": "\u09be",
        "\u098b": "\u09c3",
        "\u098c": "\u09e2",
        "\u0a05": "\u0a3e\u0a48\u0a4c",
        "\u0a72": "\u0a3f\u0a40\u0a47",
        "\u0a73": "\u0a41\u0a42",
        "\u0a85": "\u0abe\u0ac5\u0ac7\u0ac8\u0ac9\u0acb\u0acc",
        "\u0a86": "\u0ac5\u0ac7\u0ac8",
        "\u0b05": "\u0b3e",
        "\u0c0b": "\u0c3e",
        "\u0c0c": "\u0c3e",
        "\u0c12": "\u0c4c\u0c55",
        "\u0c92": "\u0ccc",
        "\u0d07": "\u0d57",
        "\u0d09": "\u0d57",
        "\u0d0e": "\u0d46",
        "\u0d12": "\u0d3e\u0d57",
    }.items()
    for sign in signs
)
# Those that don't join it either behind a ra that has a form below.
_NEVER_BELOW = frozenset(
    ("\u0a72\u0a3f", "\u0c0b\u0c3e", "\u0c0c\u0c3e", "\u0c12\u0c4c", "\u0c12\u0c55", "\u0c92\u0ccc")
)
OTHERS = {ZWNJ: "j", ZWJ: "J", NO_BREAK_SPACE: "P", CIRCLE: "D"}
_BASES = frozenset("CRVDP-")
_MATRAS = frozenset("ltbwxyzr")
_MATRAS_N = _MATRAS | {"N"}
# The signs that a virama goes behind if it follows one of the first set, where a script differs from all others.
_VIRAMA = {
    "dev2": (_MATRAS - {"l"}, _MATRAS_N),
    "gjr2": (_MATRAS - {"l"}, _MATRAS_N),
    "gur2": (_MATRAS, _MATRAS_N | {"a"}),
}
_JOINER_KINDS = frozenset("Jj")
# In these scripts a non-joiner stays behind a sign above.
_STILL = ("bng2", "gur2", "ory2")
# Characters that are spaces without a width where the font does not merge them.
BLANK = (*JOINERS, ZERO_WIDTH_SPACE)
_STRESS = ("\u0951", "\u0952")
_ACCENTS = "\u0953\u0954"
# Kannada's signs of length.
_LENGTHS = ("\u0cd5", "\u0cd6")
# The features for forms of consonants around the base that each script has. The later ones only keep a consonant from
# being the base.
_FORMS = {
    "dev2": (("blwf",), ("pstf",)),
    "gjr2": (("blwf",), ("pstf",)),
    "bng2": (("blwf", "pstf"), ()),
    "gur2": (("blwf", "pstf"), ()),
    "ory2": (("blwf", "pstf"), ()),
    "tml2": ((), ()),
    "tel2": (("blwf", "pstf", "pref"), ()),
    "knd2": (("blwf", "pstf", "pref"), ()),
    "mlm2": (("blwf", "pstf", "pref"), ()),
}
# When a consonant with the feature ``pref`` goes before the base: in some scripts always, in Malayalam if the font has
# any forms below or after, and elsewhere if it has one for the same consonant.
_AHEAD = {"tel2": "always", "knd2": "always", "mlm2": "font"}
# Consonants that never are the base after a virama, whatever the font has.
_AFTER = "\u0930\u0ab0\u0d2f\u0d30\u0d32\u0d35"
# Consonants after which a ra without a form is the base.
_KEEPS = "\u0d31\u0d33\u0d34"
_STAYS = ("dev2", "gjr2", "gur2", "knd2")
_NO_NUKTA = ("tel2", "mlm2")
# The order of what follows the base: forms below < and after >, the reph ^, kinds of signs or places in the block, and *
# for all other vowel signs. Everything else stays behind what is before it.
_ORDER = {
    "dev2": "< * > ^ aem",
    "gjr2": "< * > ^ aem",
    "gur2": "<> tb ^ * aem",
    "bng2": "< b ^ > * aem",
    "ory2": "t ^ 01 < b > * em 55",
    "tml2": "<> * ^ aem",
    "tel2": "* < 43-44 > ^ aem",
    "knd2": "* < 43-44,55-56 > ^ aem",
    "mlm2": "^ 62-63 < > * aem",
}


def _ranks(spec):
    ranks = {}
    for rank, group in enumerate(spec.split()):
        for part in group.split(","):
            first, _, last = part.partition("-")
            if first[0].isdigit():
                ranks.update(dict.fromkeys(range(int(first, 16), int(last or first, 16) + 1), rank))
            else:
                ranks.update(dict.fromkeys(part, rank))
    return ranks


_RANKS = {tag: _ranks(spec) for tag, spec in _ORDER.items()}


def _kind(character, script):
    """The kind of a character; "" for one that stands alone."""
    offset = ord(character) - script.block
    if 0 <= offset < 0x80:
        return _TABLES[script.tag].get(offset, "")
    if character in OTHERS:
        return OTHERS[character]
    if character == "-":
        return "-"
    if script.tag == "dev2" and (0x1CD0 <= ord(character) < 0x1D00 or 0xA8E0 <= ord(character) < 0xA900):
        return {"\ua8fe": "V", "\ua8ff": "t"}.get(character, "a" if ord(character) < 0xA8F2 else "")
    return ""


_CONJUNCTS = "\u0b95\u0bcd\u0bb7", "\u0bb8\u0bcd\u0bb0\u0bc0"


def syllables(text, script, reph=True, below=False):
    """The place at which each syllable of a text starts, and the kinds of its characters. ``reph`` is whether the font
    has one, without which ra and a virama don't join a vowel, and ``below`` whether it has a ra below a vowel, which in
    some scripts then still doesn't take the signs that never join it."""
    found, state, vowel, never = [], None, "", _NEVER
    kinds = [_kind(character, script) for character in text]
    for at, kind in enumerate(kinds):
        if kind in _LETTERS and kinds[at - 1] not in _JOINER_KINDS:
            vowel, never = (vowel, _NEVER_BELOW) if below and kind == "R" else ("", _NEVER)
        joins = state and kind and vowel + text[at] not in never
        before, state = state, _next(state, kind) if joins else None
        if before == "virama above" and kind in ("C", "R", "D") and script.tag == "dev2":
            state = "consonant"
        elif before == "above" and text[at] in _STRESS and kinds[at - 2] in _BASES and text[at - 1] == "\u0902":
            state = "above"
        elif (
            before == "ra virama"
            and kind == "V"
            and not reph
            or before == "half"
            and kind == "V"
            and vowel
            or script.tag in _APART.get((before, kind), ())
            or state
            and kinds[at - 1] == "H"
            and not _joins(text, at, kind, script)
        ):
            state = None
        elif state == "ra half" and not reph:
            state = "half"
        if state is None:
            found.append(at)
            state, vowel, never = _STARTS.get(kind, "end"), text[at] if kind == "V" else "", _NEVER
    return found, kinds


def _joins(text, at, kind, script):
    """Whether the character at a place joins the virama before it, in a script where not all do."""
    if script.tag == "tml2":
        # The only conjuncts are that of ka and ssa, and that of sa and ra with the vowel sign ii.
        after_sign = kind == "a" and _kind(text[at - 2], script) in _MATRAS
        return kind in _MATRAS or after_sign or text.startswith(_CONJUNCTS, at - 2)
    return text[at] not in _ALONE


def split(text, script):
    """The text with its vowel signs of two parts apart."""
    return "".join(_parts(character, script) for character in text)


def _parts(character, script):
    decomposition = unicodedata.decomposition(character)
    if _kind(character, script) not in _MATRAS or not decomposition:
        return character
    return "".join(_parts(chr(int(code, 16)), script) for code in decomposition.split())


def apply(layout, entries: list[Entry], stage: str, own: str | None = None) -> None:
    """Apply a feature to the glyphs that have it, or that have the feature that it stands in for."""
    for index in sorted(layout.features.get(stage, ())):
        if index in layout.lookups:
            layout.apply(entries, index, frozenset((own or stage,)))


def substitutes(layout, cmap, kind, feature: str, characters: str) -> bool:
    """Whether a feature of the font changes the glyphs of some characters."""
    glyphs = cmap(characters)
    entries = [Entry(glyph, 0, frozenset((feature,)), kind(glyph), ()) for glyph in glyphs]
    apply(layout, entries, feature)
    return [entry.glyph for entry in entries] != glyphs


def shaped(text, cmap, layout, tag, gdi=False):
    """The glyphs of a text in their order, the characters that they are of, and the first glyph of each character's
    syllable. ``tag`` is the newer name of the script.

    GDI draws the glyph that the font has for a space without a width, and no circle for a joiner after digits or for
    the accents U+0953 and U+0954 at the start.

    A font's older layout, such as ``deva``, has a virama after the consonants
    that it changes the form of.
    """
    old, script = layout.script != tag, SCRIPTS[tag]
    reph = substitutes(layout, cmap, layout.glyph_class, "rphf", script.ra + script.virama)
    blank = JOINERS if gdi and cmap(ZERO_WIDTH_SPACE)[0] else BLANK
    below = substitutes(layout, cmap, layout.glyph_class, "blwf", script.virama + script.ra)
    starts, letters = syllables(text, script, reph, below)
    glyphs, heads, shown = [], [], ""
    accents = len(text) - len(text.lstrip(_ACCENTS + "".join(JOINERS))) if gdi and text[0] in _ACCENTS else 0
    for start, end in pairwise([*starts, len(text)]):
        characters = list(split(text[start:end], script))
        kinds = [_kind(character, script) for character in characters]
        first = letters[start]
        # Signs that stand alone have no circle, and neither has a joiner before other text.
        alone = first in ("", "j") or text[start] in _ALONE or start < accents
        if first == "J" and end == start + 1:
            alone |= end < len(text) or (gdi and _digits_end(text[:start], script))
        if not alone and first not in _BASES and not (first == "F" and end > start + 1):
            characters.insert(0, CIRCLE)
            kinds.insert(0, "D")
        items = _arranged(characters, kinds, script)
        heads += [len(glyphs)] * (end - start)
        # The initial form is that of a vowel sign at the start of a word.
        inside = frozenset({"init"} if start and not text[start - 1].isspace() else ())
        syllable = _Syllable(items, cmap, script, layout, old, reph, inside)
        places = range(len(shown), len(shown) + len(items))
        glyphs += [entry.renumbered(places.__getitem__) for entry in syllable.glyphs(blank)]
        shown += "".join(letter for letter, _ in items)
    return *in_order(glyphs, shown), heads


def _digits_end(text, script):
    """Whether a text ends with a digit of a script or one of two signs that count as such, joiners aside."""
    last = text.rstrip("".join(JOINERS))[-1:]
    return last in ("\u09fb", "\u0af1") or (last and 0x66 <= ord(last) - script.block < 0x70)


def in_order(entries, shown):
    """Glyphs whose characters are numbered in the order that the glyphs have now, as a mark sits on what is before it,
    and those characters."""
    order = [member for entry in entries for member in entry.members]
    kept = set(order)
    order += [member for member in range(len(shown)) if member not in kept]
    placed = {member: at for at, member in enumerate(order)}
    return [entry.renumbered(placed.__getitem__) for entry in entries], "".join(shown[member] for member in order)


def _arranged(characters, kinds, script):
    """The characters of a syllable and their kinds, with nuktas, joiners and viramas in their places among the signs."""
    items = list(zip(characters, kinds, strict=True))
    signs = [at for at, (_, kind) in enumerate(items) if kind in _MATRAS]
    last = items[-1]
    lost = items[signs[0] + 1] if signs and signs[0] + 1 < len(items) - 1 else None
    if last[1] == "j" and lost and lost[1] != "m" and lost[0] not in _STRESS:
        # A non-joiner after other signs also takes the place of what follows the first vowel sign.
        del items[signs[0] + 1]
        behind = max(at for at, (_, kind) in enumerate(items) if kind in _MATRAS)
        items.insert(behind + 1, last)
    for start in range(1, len(items)):
        # A nukta goes before a virama, and a joiner before signs.
        passed = {"N": "H", "J": "ae", "j": "em" if script.tag in _STILL else "aem"}.get(items[start][1], "")
        at = start
        if script.tag == "dev2" and [kind for _, kind in items[:start]][-3:] == ["C", "H", "a"]:
            continue
        while at and items[at - 1][1] and items[at - 1][1] in passed:
            items[at - 1 : at + 1] = items[at], items[at - 1]
            at -= 1
    moving, over = _VIRAMA.get(script.tag, (_MATRAS, _MATRAS_N))
    for at in range(len(items) - 1, 0, -1):
        before = items[at - 1][1]
        if before == "N" and at > 1 and items[at - 2][1] in _MATRAS:
            before = items[at - 2][1]
        if items[at][1] == "H" and before in moving:
            # A virama among vowel signs goes after them, but before a sign of length unless one came first.
            passed = any(letter in _LENGTHS for letter, _ in items[:at])
            following = takewhile(lambda place: items[place][1] in over, range(at + 1, len(items)))
            signs = [place for place in following if passed or items[place][0] not in _LENGTHS]
            if script.tag in ("bng2", "ory2") and "b" in (before, *(items[place][1] for place in signs)):
                signs = [place for place in signs if items[place][1] == "N"]
            items.insert(signs[-1] if signs else at, items.pop(at))
    return items


class _Syllable:
    """One syllable on its way to glyphs."""

    def __init__(self, items, cmap, script, layout, old, reph, never):
        self.cmap, self.kind, self.script, self.layout, self.old = cmap, layout.glyph_class, script, layout, old
        self.items = items
        # In older layouts, and in Malayalam, a virama goes after a consonant whose form the font has only that way.
        self.moving, self.moved = old or script.tag == "mlm2", set()
        tag = script.tag
        self.never = never.union({"blwf", "pstf", "pref"}.difference(_FORMS[tag][0]))
        self.never |= {"nukt"} if tag in _NO_NUKTA else set()
        self.dropped = self._joined_below() if tag == "knd2" and not old else set()
        kinds = [value for _, value in items]
        # Only the ra of Bengali itself needs a font with a reph, not that of Assamese.
        self.reph = self._reph(kinds, reph or items[0][0] == "\u09f0")
        self.base, self.forms = self._base(kinds)

    def _joined_below(self):
        """Put a consonant after a joiner below in Kannada, as one after a joiner and a virama. The places of what this
        overwrites."""
        items, dropped = self.items, set()
        for at in range(len(items) - 1, 1, -1):
            before, joiner, letter = (value for _, value in items[at - 2 : at + 1])
            after = [value for _, value in items[at + 1 : at + 2]]
            if letter not in ("C", "R") or joiner not in ("J", "P") or "V" in (before, items[0][1]) or after == ["N"]:
                continue
            form = self._form(at)
            if form not in ("blwf", "pstf"):
                continue
            if before != "H":
                items.insert(at, (self.script.virama, "H"))
                dropped = {place + (place >= at) for place in dropped} | {at - 2}
            elif form == "blwf" and at == 3 and items[0][1] == "R":
                items[1:3] = items[2], items[1]
        return dropped

    def _reph(self, kinds, known):
        """How many characters at the start become a reph, which goes after the base."""
        if kinds[0] == "F":
            return int(len(kinds) > 1)
        after = list(dropwhile("j".__eq__, kinds[1:]))
        if (
            kinds[0] != "R"
            or after[:1] != ["H"]
            or after[1:2] in (["J"], ["j"], ["P"])
            or not _BASES.intersection(after)
        ):
            return 0
        return len(kinds) - len(after) + 1 if known else 0

    def _base(self, kinds):
        """The place of the base, the last consonant without a form below, after or before it, and those forms."""
        forms, below = {}, False
        bases = [
            at
            for at, value in enumerate(kinds)
            if value in _BASES and at >= self.reph and (value != "P" or not at or kinds[at - 1] in "HJj")
        ]
        for at in reversed(bases):
            joined = at > 1 and (kinds[at - 1] == "H" or (kinds[at - 1] == "J" and kinds[at - 2] not in "HV"))
            form = self._form(at) if at > bases[0] and joined else None
            # Nothing goes after the base but before a form below it.
            if form is None or (form == "pstf" and below):
                return at, forms
            forms[at] = form
            below = below or form == "blwf"
        return 0, forms

    def _form(self, at):
        """The feature that has a form for the consonant after a virama, None where it can be the base."""
        kinds = [value for _, value in self.items]
        virama, letter = self.script.virama, self.items[at][0]
        nukta = kinds[at + 1 : at + 2] == ["N"]
        if nukta and self.old:
            return None
        behind, before = letter + virama, virama + letter
        found = [
            (feature, characters)
            for characters in ([behind, before] if self.old else [before, behind] if self.moving else [before])
            for feature in chain(*_FORMS[self.script.tag])
            if substitutes(self.layout, self.cmap, self.kind, feature, characters)
        ]
        forms = [one for one in found if one[0] != "pref"]
        others = {"blwf", "pstf"} & set(self.layout.features)
        ahead = {"always": True, "font": others}.get(_AHEAD.get(self.script.tag), forms)
        if (
            ahead
            and not self.old
            and kinds[at - 1] == "H"
            and substitutes(self.layout, self.cmap, self.kind, "pref", before)
        ):
            forms = [("pref", before)]
        if forms:
            feature, characters = forms[0]
            # Of a row of ras only the first goes before the base, and none does if what precedes it has a half form.
            row = at > 2 and kinds[at - 3 : at] == ["H", "R", "H"]
            half = kinds[at - 3 : at - 2] != ["H"] and self._half(at - 2)
            if feature == "pref" and (row or half):
                return None
            if nukta and feature == "pstf":
                return None
            # That of ya keeps its virama where another follows, in some scripts.
            stays = feature == "pstf" and kinds[at + 1 : at + 2] == ["H"] and self.script.tag in _STAYS
            if (self.old or characters == behind) and not stays:
                self.moved.add(at)
            return feature
        if letter not in _AFTER or nukta or (self.old and found == [("pref", behind)]):
            return None
        if found and not self.old and self.items[at - 2][0] in _KEEPS:
            return None
        if self.old or found or (self.moving and not others):
            self.moved.add(at)
        elif self.moving:
            return None
        return "always"

    def _half(self, at):
        """Whether the font has a half form of a consonant."""
        return substitutes(self.layout, self.cmap, self.kind, "half", self.items[at][0] + self.script.virama)

    def _entries(self):
        """The glyphs before any feature, and the vowel signs among them that are written before the consonants."""
        order = list(range(len(self.items)))
        kinds = [value for _, value in self.items]
        # A virama goes after the consonant that has a form after it, and after the joiners there.
        for at in (at for at in self.moved if kinds[at - 1] == "H"):
            end = at + 1
            while end < len(kinds) and kinds[end] in "JjP":
                end += 1
            order[at - 1 : end] = [*range(at, end), at - 1]
        glyphs = self.cmap("".join(letter for letter, _ in self.items))
        # A consonant before a virama and a joiner takes its half form although nothing follows.
        halves = kinds[self.base + 1 : self.base + 3] == ["H", "J"]
        entries, first = [], []
        for at in (at for at in order if at not in self.dropped):
            value, role = kinds[at], kinds[at]
            if at < self.reph:
                own, role = {"rphf"}, "reph"
            elif at < self.base:
                # Only the first consonant cannot stand below one.
                own = {"half", "blwf", "pref"} if at > self.reph else {"half"}
            else:
                own = {"blwf", "pstf"} if at > self.base else set()
                if halves and at <= self.base + 2:
                    own.add("half")
                form = self.forms.get(at) or (value == "H" and self.forms.get(at + 1))
                own |= {"pref"} if form == "pref" else set()
                role = {"pstf": "post", "pref": "before"}.get(form, "below") if form else role
            features = frozenset(EVERYWHERE - {"pstf", "pref"} | own) - self.never
            entry = Entry(glyphs[at], at, features, self.kind(glyphs[at]), (at,), role)
            pre = value == "l" or (kinds[at - 1] == "l" and (value == "N" or self.items[at][0] == "\u0b55"))
            (first if pre else entries).append(entry)
        return entries, first

    def glyphs(self, blanks):
        entries, first = self._entries()
        entries[self.reph : self.reph] = first
        if self.script.tag in ("ory2", "tel2", "knd2"):
            base = next((at + 1 for at, entry in enumerate(entries) if self.base in entry.members), 0)
            entries = entries[:base] + self._ordered(entries[base:])
        for stage in BASIC:
            if stage != "half" or self.script.tag != "ory2":
                apply(self.layout, entries, stage)
        entries = self._finished(entries, first)
        for stage in PRESENTATION:
            apply(self.layout, entries, stage)
        blank = self.cmap(" ")[0]
        for entry in entries:
            if len(entry.members) == 1 and self.items[entry.members[0]][0] in blanks:
                entry.glyph = blank
        return entries

    def _finished(self, entries, first):
        """The glyphs once the basic features have applied, each in its last place."""
        tag, kinds = self.script.tag, [kind for _, kind in self.items]
        first = [entry for entry in entries if any(entry is one for one in first)]
        rest = [entry for entry in entries if not any(entry is one for one in first)]
        reph = [rest.pop(0)] if self.reph else []
        middle = next((at for at, entry in enumerate(rest) if self.base in entry.members), -1 if self.dropped else 0)
        head, tail = rest[: middle + 1], rest[middle + 1 :]
        before = [entry for entry in tail if entry.role == "before"]
        tail = self._ordered([entry for entry in tail if entry.role != "before"])
        # The places after the viramas before the base that have remained, and after a joiner after them.
        stops = []
        for at, entry in enumerate(head[:-1], 1):
            joined = head[at].role in _JOINER_KINDS
            if entry.role == "H" and len(entry.members) == 1:
                behind = tag != "mlm2" and at > 2 and head[at - 2].role in _JOINER_KINDS and head[at - 3].role != "D"
                # Oriya draws no half forms, but a vowel sign goes before a consonant that the font has one of.
                half = tag == "ory2" and (joined or self._half(entry.members[0] - 1))
                if not (behind or half):
                    stops.append(at + joined)
            elif entry.role in _BASES and (
                (tag == "mlm2" and joined and entry.role != "V")
                or (tag in ("mlm2", "tml2") and any(self.items[member][1] == "H" for member in entry.members))
            ):
                stops.append(at)
        if tag == "mlm2" and before and "pstf" in self.layout.features and kinds[self.base + 1] in _JOINER_KINDS:
            stops.append(len(head))
        if reph and stops and reph[0].role != "F":
            head[stops[0] : stops[0]] = reph
            stops = [stop + 1 if stop > stops[0] else stop for stop in stops]
            stops[0] += len(stops) == 1
        elif reph:
            tail = self._ordered(tail + reph)
        place = stops[-1] if stops else 0
        return head[:place] + first + before + head[place:] + tail

    def _ordered(self, tail):
        ranks, block = _RANKS[self.script.tag], self.script.block
        ranked, rank, last, least, form = [], 0, 0, 0, False
        kinds = [kind for _, kind in self.items]
        for at, entry in enumerate(tail):
            letter = self._letter(entry)
            place = ord(letter) - block if letter else None
            role = {"below": "<", "post": ">", "reph": "^"}.get(entry.role, entry.role)
            if place in ranks:
                rank = ranks[place]
            elif role in ranks or role in _MATRAS:
                rank = ranks.get(role, ranks["*"])
            elif role == "H":
                rank = last
            elif (
                role in _JOINER_KINDS
                and self.script.tag in ("tel2", "knd2")
                and any(one.role == "below" and kinds[one.members[0]] == "H" for one in tail[at + 1 : at + 2])
                and kinds[:2] != ["D", "J"]
            ):
                rank = ranks["<"]
            elif role == "N" and form:
                least = rank
            rank = max(rank, least)
            last = max(rank, last)
            form = role in ("<", ">") or (form and role in _JOINER_KINDS)
            ranked.append((rank, entry))
        return [entry for _, entry in sorted(ranked, key=lambda item: item[0])]

    def _letter(self, entry):
        """The character of a glyph that no feature has changed the number of, else nothing."""
        return self.items[entry.members[0]][0] if len(entry.members) == 1 else ""
