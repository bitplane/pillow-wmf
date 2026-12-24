"""What Uniscribe's engines for the scripts of India and Sinhala make of the items that GDI text has of them.

GDI+ has engines for the same scripts (``indic``, ``shaped_glyphs``), which
share the features and their stages, but not where one syllable ends, what
gets a dotted circle nor the order of all glyphs. A character joins the
syllable before it as long as ``_next`` or ``_SINHALA`` allows it, and each
syllable is one cluster. One that starts with a mark has a circle.
"""

import unicodedata
from dataclasses import replace
from itertools import dropwhile, pairwise

from .gdi_engines import moves
from .indic import BASIC, EVERYWHERE, PRESENTATION, SCRIPTS, apply, form_of, split, substitutes
from .opentype import Entry
from .scripts import SINHALA
from .shaped_glyphs import ENGINES, EVERY, FORMATTING, INDIC, Shown, in_clusters
from .shaping import CIRCLE, ShapedGlyph, clusters
from .uniscribe import BLANK

ZWNJ, ZWJ, NBSP = "\u200c", "\u200d", "\xa0"
# The kinds of characters by script, as places in its block: consonants C, vowels V, nuktas N, signs above a and after
# e, and vowel signs before the consonants l, above t, below b, both above and below or before w, before and after x,
# above and after y, all three z, and after r. All others stand alone.
_KINDS = {
    "dev2": "C15-39 C58-5f C78-7f V04-14 V60-61 V72-77 N3c a00-02 a51-54 e03 l3f l4e t3a t45-48 t55 b41-44 b56-57 b62-63"
    " r3b r3e r40 r49-4c r4f",
    "bng2": "R70 C15-39 C4e C5c-5f C71 V00 V05-14 V60-61 N3c a01 a7e e02-03 l3f l47-48 b41-44 b62-63 r3e r40 r57 x4b-4c",
    "tml2": "C05-39 a02 l46-48 t40 b41-42 r3e-3f r57 x4a-4c",
    "mlm2": "C15-3a C54-56 C7a-7f V05-14 V5f-61 a00-01 e02-03 l46-48 t3b-3c b62-63 r3e-44 r57 x4a-4c F4e",
    "gur2": "C15-39 C59-5e V05-14 V72-73 N3c a01-02 a51 a70-71 a75 e03 l3f t47-4c b41-42 r3e r40",
    "gjr2": "C15-39 C79 V05-14 V60-61 N3c a01-02 a7a-7c e03 e7d-7f l3f t45-48 b41-44 b62-63 r3e r40 r49-4c",
    "ory2": "C15-39 C5c-5f C71 V05-14 V60-61 N3c a01 e02-03 l47 t3f t56 b41-44 b62-63 w48 r3e r40 r55 x4b y57 z4c",
    "tel2": "C15-39 C58-5d V05-14 V60-61 N3c a00 a04 e01-03 t3e-40 t46-47 t4a-4c t55 b56 b62-63 w48 r41-44",
    "knd2": "C15-39 C5d-5e V05-14 V60-61 N3c a01 e02-03 e73 t3f t46 t4c b62-63 r3e r41-44 r55-56 y40 y47-48 y4a-4b",
}
# The states of a syllable: which kinds of characters may follow, and the state that each leads to. R is ra, J the
# joiner, j the non-joiner and D what takes signs like a consonant. A state of vowel signs is the signs so far.
_SIGNS = {"a": "above", "e": "after"}
_VOWEL_SIGNS = {sign: sign for sign in "ltbwxyzr"}
_LETTERS = dict.fromkeys("CRD", "consonant")
_JOINERS = {"J": "joined", "P": "joined", "j": "apart"}
_STATES = {
    "consonant": {"N": "nukta", "H": "virama", **_JOINERS, **_SIGNS, **_VOWEL_SIGNS},
    "nukta": {"N": "nuktas", "H": "virama", **_JOINERS, **_SIGNS, **_VOWEL_SIGNS},
    "nuktas": {**_SIGNS, **_VOWEL_SIGNS},
    "virama": {
        **_LETTERS,
        "N": "virama nukta",
        "J": "half",
        "P": "half",
        "j": "end",
        "a": "virama above",
        "e": "after",
    },
    "virama nukta": {**_LETTERS, "J": "half", "P": "half", "j": "end", "a": "virama above", "e": "after"},
    "virama above": {"N": "above", "e": "after", "j": "end"},
    "half": {**_LETTERS, "V": "vowel", **_SIGNS},
    "joined": {**_LETTERS, "V": "vowel", "H": "joined virama", "N": "nukta", **_SIGNS, **_VOWEL_SIGNS},
    "joined virama": _LETTERS,
    "apart": {"H": "apart virama", "N": "nuktas", "J": "joined", "j": "apart", **_SIGNS, **_VOWEL_SIGNS},
    "apart virama": {**_LETTERS, **_SIGNS},
    "vowel": {"N": "vowel nukta", "H": "virama", **dict.fromkeys("JPj", "vowel joined"), **_SIGNS},
    "vowel nukta": {"N": "vowel nuktas", "H": "virama", **dict.fromkeys("JPj", "vowel joined"), **_SIGNS},
    "vowel nuktas": _SIGNS,
    "vowel joined": {**dict.fromkeys("CRD", "vowel"), "H": "joined virama"},
    "above": {"e": "after", "j": "end"},
    "after": {"e": "after", "j": "end"},
    # A ra at the start may become a reph, also on a vowel letter, or with a joiner stand like a consonant.
    "ra": {"N": "nukta", "H": "ra virama", **_JOINERS, **_SIGNS, **_VOWEL_SIGNS},
    "ra virama": {**_LETTERS, "V": "vowel", "N": "virama nukta", "J": "ra half", "P": "half", "j": "end", **_SIGNS},
    "ra half": {**_LETTERS, "V": "vowel", "H": "joined virama", "N": "nukta", **_SIGNS, **_VOWEL_SIGNS},
    # A dot reph, which stands before its consonant, and joiners at the start.
    "reph": _LETTERS,
    "joiner": {"H": "joined virama", **dict.fromkeys("Naeltbwrxyz", "end")},
    "space": dict.fromkeys("HNaeltbwrxyz", "end"),
    "end": {},
}
_STARTS = {**_LETTERS, "R": "ra", "V": "vowel", "J": "joiner", "P": "space", "F": "reph"}


def _next(state, kind):
    """The state of a syllable once a character of some kind joins it, None where that begins another."""
    if state in _STATES:
        if state.startswith("vowel") and kind in "ltb":
            return "V" + kind
        return _STATES[state].get(kind)
    signs = state.rstrip("N")
    if kind == "N":
        return state + "N" if state == signs else None
    if kind == "H":
        return state + "H" if "H" not in state else None
    if kind in _SIGNS:
        return _SIGNS[kind]
    if kind not in _VOWEL_SIGNS or (state[0] == "V" and kind not in "tb"):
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


_TABLES = {tag: {0x4D: "H", **kinds_of(spec), 0x30: "R"} for tag, spec in _KINDS.items()}
# The newer name of each older one of a script.
_NEWER = {older: newer for newer, older in INDIC.values()}
# Gurmukhi's signs that have no circle.
_ALONE = ("\u0a51", "\u0a75")
_OTHERS = {ZWNJ: "j", ZWJ: "J", NBSP: "P", CIRCLE: "D"}
VARIATIONS = frozenset(map(chr, range(0xFE00, 0xFE10)))
# The variation selectors and the grapheme joiner.
IGNORED = {**dict.fromkeys(VARIATIONS, "~"), "\u034f": "="}
_BASES = frozenset("CRVDP")
_MATRAS = frozenset("ltbwxyzr")
_JOINER_KINDS = frozenset("Jj")
JOINERS = (ZWNJ, ZWJ)
# Gujarati's nuktas above, and Gurmukhi's signs above that take the places of vowel signs.
_NUKTAS = "\u0afd\u0afe\u0aff"
_ABOVE = "\u0a70\u0a71"
# Malayalam's ya, ra, la and va, which always have a form after the base, and Kannada's signs of length, which go last.
_AFTER = "\u0d2f\u0d30\u0d32\u0d35"
_LENGTHS = ("\u0cd5", "\u0cd6")


def _kind(character, script):
    """The kind of a character; "" for one that stands alone."""
    offset = ord(character) - script.block
    if 0 <= offset < 0x80:
        return _TABLES[script.tag].get(offset, "")
    if character in _OTHERS:
        return _OTHERS[character]
    if script.tag == "dev2" and (0x1CD0 <= ord(character) < 0x1D00 or 0xA8E0 <= ord(character) < 0xA900):
        return {"\ua8fe": "V", "\ua8ff": "t"}.get(character, "a" if ord(character) < 0xA8F2 else "")
    return ""


def syllables(text, script):
    """The place at which each syllable of a text starts, and the kinds of its characters."""
    found, state = [], None
    kinds = [_kind(character, script) for character in text]
    for at, kind in enumerate(kinds):
        before, state = state, _next(state, kind) if state and kind else None
        if before == "virama above" and kind in ("C", "R", "D") and script.tag == "dev2":
            state = "consonant"
        elif state and kinds[at - 1] == "H" and not _joins(text[at - 2 : at + 1], kind, script):
            state = None
        if state is None:
            found.append(at)
            state = _STARTS.get(kind, "end")
    return found, kinds


def _joins(text, kind, script):
    """Whether a character joins the virama before it, in a script where not all do."""
    if script.tag == "tml2":
        # The one conjunct is that of ka and ssa.
        return kind in _MATRAS or text == "\u0b95\u0bcd\u0bb7"
    return text[-1] not in _ALONE


def glyphs(strike, shaper, text, tag, backward=False):
    """The glyphs of an item, and the one that each character's cluster starts at, both in logical order.

    ``tag`` is what fonts call the script, and ``backward`` whether the item reads right to left.
    """
    if tag == "sinh":
        return sinhala(strike, shaper, text)
    if tag in SCRIPTS:
        return indic(strike, shaper, text)
    if tag in ("khmr", "mym2", "hang"):
        from . import gdi_syllables

        engines = {"khmr": gdi_syllables.khmer, "mym2": gdi_syllables.myanmar, "hang": gdi_syllables.hangul}
        return engines[tag](strike, shaper, text)
    from .gdi_universal import universal

    return universal(strike, shaper, text, tag, backward)


def changes(face, shaper, text, tag):
    """Whether the layout of a face changes or moves any glyph of a text without marks."""
    shaped, _ = glyphs(face, shaper, text, tag)
    if [glyph.glyph for glyph in shaped] != [face.cmap.get(ord(character), 0) for character in text]:
        return True
    return moves(face, shaper, shaped)


def indic(strike, shaper, text):
    """An item of a script of India: its glyphs in their order, and the first glyph of each character's syllable.

    A font's older layout, such as ``deva``, has a virama after the consonants
    that it changes the form of.
    """
    layout = shaper.substitutions
    old = layout.script not in SCRIPTS
    script = SCRIPTS[_NEWER[layout.script] if old else layout.script]

    def cmap(characters):
        return [strike.cmap.get(ord(character), 0) for character in characters]

    starts, letters = syllables(text, script)
    glyphs, heads, shown = [], [], ""
    for start, end in pairwise([*starts, len(text)]):
        characters = list(split(text[start:end], script)[0])
        kinds = [_kind(character, script) for character in characters]
        first = letters[start]
        # Signs that stand alone have no circle, and neither has a joiner before other text.
        alone = first in ("", "j") or text[start] in _ALONE or (first == "J" and end == start + 1 < len(text))
        if not alone and first not in _BASES and not (first == "F" and end > start + 1):
            characters.insert(0, CIRCLE)
            kinds.insert(0, "D")
        items = _arranged(characters, kinds)
        heads += [len(glyphs)] * (end - start)
        places = range(len(shown), len(shown) + len(items))
        glyphs += [
            entry.renumbered(places.__getitem__) for entry in _Syllable(items, cmap, script, layout, old).glyphs()
        ]
        shown += "".join(letter for letter, _ in items)
    return placed_glyphs(glyphs, shown), heads


def placed_glyphs(entries, shown, spaces=BLANK, hidden=()):
    """Glyphs as an item has them, numbered in the order that they have now, as a mark sits on what is before it.

    Explicit advances go to the ``spaces`` among them, or else to the last glyph.
    """
    order = [member for entry in entries for member in entry.members]
    kept = set(order)
    order += [member for member in range(len(shown)) if member not in kept]
    shown = "".join(shown[member] for member in order)
    placed = {member: at for at, member in enumerate(order)}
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
        for entry in (entry.renumbered(placed.__getitem__) for entry in entries)
    ]


def _arranged(characters, kinds):
    """The characters of a syllable and their kinds, with nuktas, joiners and viramas in their places among the signs."""
    items = [
        (letter, "N" if letter in _NUKTAS else "t" if letter in _ABOVE else value)
        for letter, value in zip(characters, kinds, strict=True)
    ]
    for start in range(1, len(items)):
        # A nukta goes before a virama, and a joiner before signs.
        passed = {"N": "H", "J": "ae", "j": "ae"}.get(items[start][1], "")
        at = start
        while at and items[at - 1][1] and items[at - 1][1] in passed:
            items[at - 1 : at + 1] = items[at], items[at - 1]
            at -= 1
    for at in range(len(items) - 1, 0, -1):
        if items[at][1] == "H" and items[at - 1][1] in _MATRAS:
            # A virama among vowel signs goes after them, but before a sign of length unless one came first.
            passed = any(letter in _LENGTHS for letter, _ in items[:at])
            signs = [
                place
                for place, (letter, value) in enumerate(items)
                if place > at and value in _MATRAS and (passed or letter not in _LENGTHS)
            ]
            items.insert(signs[-1] if signs else at, items.pop(at))
    return items


class _Syllable:
    """One syllable on its way to glyphs."""

    def __init__(self, items, cmap, script, layout, old):
        self.cmap, self.kind, self.script, self.layout, self.old = cmap, layout.glyph_class, script, layout, old
        self.items = items
        kinds = [value for _, value in items]
        self.reph = self._reph(kinds)
        self.base, self.forms = self._base(kinds)

    def _reph(self, kinds):
        """How many characters at the start become a reph, which goes after the base."""
        if kinds[0] == "F":
            return int(len(kinds) > 1)
        after = list(dropwhile("j".__eq__, kinds[1:]))
        if kinds[0] != "R" or after[:1] != ["H"] or after[1:2] in (["J"], ["j"]) or not _BASES.intersection(after):
            return 0
        ra_virama = self.script.ra + chr(self.script.block + 0x4D)
        return len(kinds) - len(after) + 1 if substitutes(self.layout, self.cmap, self.kind, "rphf", ra_virama) else 0

    def _base(self, kinds):
        """The place of the base, the last consonant without a form below, after or before it, and those forms."""
        forms, below = {}, False
        bases = [at for at, value in enumerate(kinds) if value in _BASES and at >= self.reph]
        for at in reversed(bases):
            joined = at > 1 and (kinds[at - 1] == "H" or (kinds[at - 1] == "J" and kinds[at - 2] != "H"))
            form = self._form(at) if at > bases[0] and joined else None
            # Nothing goes after the base but before a form below it.
            if form is None or (form == "pstf" and below):
                return at, forms
            forms[at] = form
            below = below or form == "blwf"
        return 0, forms

    def _form(self, at):
        virama, letter = chr(self.script.block + 0x4D), self.items[at][0]
        if letter in _AFTER:
            return "pref"
        return form_of(self.layout, self.cmap, self.kind, virama, letter)

    def _entries(self):
        """The glyphs before any feature, and the vowel signs among them that are written before the consonants."""
        order = list(range(len(self.items)))
        kinds = [value for _, value in self.items]
        if self.old or self.script.tag == "mlm2":
            # A virama goes after the consonant that has a form after it, and after the joiners there.
            for at in (at for at in self.forms if kinds[at - 1] == "H"):
                end = at + 1
                while end < len(kinds) and kinds[end] in _JOINER_KINDS:
                    end += 1
                order[at - 1 : end] = [*range(at, end), at - 1]
        glyphs = self.cmap("".join(letter for letter, _ in self.items))
        # A consonant before a virama and a joiner takes its half form although nothing follows.
        halves = kinds[self.base + 1 : self.base + 3] == ["H", "J"]
        entries, first = [], []
        for at in order:
            value, role = kinds[at], kinds[at]
            if at < self.reph:
                own, role = {"rphf"}, "reph"
            elif at < self.base:
                # Only the first consonant cannot stand below one.
                own = {"half", "blwf"} if at > self.reph else {"half"}
            else:
                own = {"blwf", "pstf"} if at > self.base else set()
                if halves and at <= self.base + 2:
                    own.add("half")
                form = self.forms.get(at) or (value == "H" and self.forms.get(at + 1))
                role = {"pstf": "post"}.get(form, "below") if form else role
            features = frozenset(EVERYWHERE - {"pstf", "pref"} | own)
            entry = Entry(glyphs[at], at, features, self.kind(glyphs[at]), (at,), role)
            pre = value == "l" or (value == "N" and kinds[at - 1] == "l")
            (first if pre else entries).append(entry)
        return entries, first

    def glyphs(self):
        entries, first = self._entries()
        entries[self.reph : self.reph] = first
        for stage in BASIC:
            apply(self.layout, entries, stage)
        entries = self._finished(entries, first)
        for stage in PRESENTATION:
            apply(self.layout, entries, stage)
        blank = self.cmap(" ")[0]
        for entry in entries:
            if len(entry.members) == 1 and self.items[entry.members[0]][0] in (*JOINERS, "\u200b"):
                entry.glyph = blank
        return entries

    def _finished(self, entries, first):
        """The glyphs once the basic features have applied, each in its last place."""
        tag = self.script.tag
        first = [entry for entry in entries if any(entry is one for one in first)]
        rest = [entry for entry in entries if not any(entry is one for one in first)]
        reph = [rest.pop(0)] if self.reph else []
        middle = next((at for at, entry in enumerate(rest) if self.base in entry.members), 0)
        head, tail = rest[: middle + 1], rest[middle + 1 :]
        if tag in ("tel2", "knd2"):
            tail = _forms_last(tail, ("below", "post"), _MATRAS)
            tail = self._lengths_last(tail)
        elif tag in ("bng2", "ory2"):
            tail = _forms_last(tail, ("post",), "tb")
        # The places after the viramas before the base that have remained, and after a joiner after them.
        stops = []
        for at, entry in enumerate(head[:-1], 1):
            if entry.role == "H" and len(entry.members) == 1:
                stops.append(at + (head[at].role in _JOINER_KINDS))
            elif tag == "mlm2" and entry.role in _BASES and head[at].role in _JOINER_KINDS:
                stops.append(at)
        if reph and stops:
            head[stops[0] : stops[0]] = reph
            stops = [stop + 1 if stop > stops[0] else stop for stop in stops]
            stops[0] += len(stops) == 1
        elif reph:
            tail = self._with_reph(tail, reph)
        before = stops[-1] if stops else 0
        return head[:before] + first + head[before:] + tail

    def _lengths_last(self, tail):
        """Kannada's signs of length behind the other vowel signs, with a virama that comes after one."""
        groups, late = ([], [], []), 0
        for entry in tail:
            if late == 2 or entry.role in ("a", "e"):
                late = 2
            elif self._letter(entry) in _LENGTHS:
                late = 1
            groups[late if late == 2 or self._letter(entry) in _LENGTHS or entry.role == "H" else 0].append(entry)
        return [entry for group in groups for entry in group]

    def _with_reph(self, tail, reph):
        after = {"a", "e"}
        if self.script.tag in ("bng2", "ory2", "mlm2"):
            after |= {"post", "r"}
        place = next(
            (at for at, entry in enumerate(tail) if entry.role in after or self._letter(entry) == "\u0b57"), len(tail)
        )
        return tail[:place] + reph + tail[place:]

    def _letter(self, entry):
        """The character of a glyph that no feature has changed the number of, else nothing."""
        return self.items[entry.members[0]][0] if len(entry.members) == 1 else ""


def _forms_last(entries, forms, signs):
    """The glyphs after a base with the forms of consonants, and joiners after them, behind the vowel signs."""
    start = next((at for at, entry in enumerate(entries) if entry.role in signs), None)
    if start is None or not any(entry.role in forms for entry in entries[:start]):
        return entries
    end = start
    while end < len(entries) and entries[end].role in signs:
        end += 1
    begin = next(at for at, entry in enumerate(entries) if entry.role in forms)
    return entries[:begin] + entries[start:end] + entries[begin:start] + entries[end:]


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
    if character in _OTHERS:
        return _OTHERS[character]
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
    if unicodedata.category(character)[0] == "M":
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
    starts = clusters(entries, [item.joined for item in shown])
    # Characters without a look are hidden by their glyphs, so if the font lacks one, all that it lacks are.
    hidden = {strike.cmap.get(ord(character), 0) for character in FORMATTING}
    glyphs = placed_glyphs(entries, "".join(item.character for item in shown), spaces=0, hidden=hidden)
    for glyph in glyphs:
        if shown[glyph.cluster].character == "\u200b":
            glyph.glyph, glyph.advances = strike.cmap.get(32, 0), True
        elif glyph.glyph in hidden:
            glyph.glyph = strike.cmap.get(32, 0)
    return glyphs, [starts[at] for at in last]
