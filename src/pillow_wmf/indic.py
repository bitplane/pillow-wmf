"""The engine of Windows' shaping library for the scripts of India, the same in GDI+ and in GDI.

A syllable is one cluster. One that starts with a mark gets a dotted circle.
Its consonants fall into those that take half forms, the base, and those with
forms below and after it, of which the font decides. That gives eight places
that a sign can go to. The basic features apply one after the other, each to
its own glyphs. Then the reph and what is written first go past the viramas
that have remained, and the other features apply to all glyphs.
"""

import unicodedata
from dataclasses import dataclass
from functools import cached_property
from itertools import takewhile

from .characters import CIRCLE, JOINERS, NO_BREAK_SPACE, ZERO_WIDTH_SPACE, ZWJ, ZWNJ
from .opentype import MARK, Entry

# The basic features, each for its own glyphs and one after the other, and those for all after.
BASIC = ("locl", "nukt", "akhn", "rphf", "rkrf", "pref", "blwf", "half", "pstf", "vatu", "cjct")
PRESENTATION = ("init", "pres", "abvs", "blws", "psts", "haln", "rclt", "calt", "clig", "liga", "rlig")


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
    "dev2": "C15-39 C58-5f C78-7f V04-14 V60-61 V72-77 N3c a00-02 m51-52 a53-54 e03 l3f l4e t3a t45-48 t55 b41-44 b56-57 b62-63"
    " r3b r3e r40 r49-4c r4f",
    "bng2": "R70 C15-39 C4e C5c-5f C71 V00 V05-14 V60-61 N3c a01 m7e e02-03 l3f l47-48 b41-44 b62-63 r3e r40 r57 x4b-4c",
    "tml2": "V05 C06 V07-14 C15-39 a02 l46-48 t40 b41-42 r3e-3f r57 x4a-4c",
    "mlm2": "C15-3a C54-56 C7a-7f V05-14 V5f-61 a00-01 e02-03 l46-48 t3b-3c b62-63 r3e-44 r57 x4a-4c F4e",
    "gur2": "C15-39 C59-5e V05-14 V72-73 N3c a01-02 n51 a70-71 n75 e03 l3f t47-4c b41-42 r3e r40",
    "gjr2": "C15-39 C79 V05-14 V60-61 N3c N7d-7f a01-02 m7a a7b m7c e03 l3f t45-48 b41-44 b62-63 r3e r40 r49-4c",
    "ory2": "C15-39 C5c-5f C71 V05-14 V60-61 N3c a01 e02-03 l47 t3f t56 b41-44 b62-63 v48 r3e r40 r55 x4b y57 z4c",
    "tel2": "C15-39 C58-5a C5d V05-14 V60-61 N3c a00 a04 e01-03 t3e-40 t46-47 t4a-4c t55 b56 b62-63 w48 r41-44",
    "knd2": "C15-39 C5d-5e V05-14 V60-61 N3c a01 e02-03 e73 t3f t46 t4c b62-63 r3e r41-44 r55-56 y40 y47-48 y4a-4b",
}
# Vowel signs by the bits of the sides that they are on: before the consonants, above, below and after. One joins those
# before it if its bits are greater, and any number of signs may be after.
_GROUPS = {"l": 1, "t": 2, "b": 4, "v": 3, "w": 6, "r": 8, "x": 9, "y": 10, "z": 11}
# The states of a syllable: which kinds of characters may follow, and the state that each leads to. C is any consonant or
# a circle, S any vowel sign and a any sign that isn't one, but for the accents m. J is the joiner and j the non-joiner,
# P a no-break space, n what only follows a consonant, and F a dot reph, which stands before its consonant.
_MARKS = {"a": "above", "m": "last"}
_STATES = {
    "start": {
        **dict.fromkeys("HNamS", "end"),
        **{"C": "letter", "V": "vowel", "J": "joiner", "P": "space", "-": "hyphen", "F": "dot"},
    },
    "dot": {"C": "letter"},
    "space": {**dict.fromkeys("SHNam", "end"), "F": "dot", "J": "joiner", "P": "joiner"},
    "joiner": {**dict.fromkeys("SNam", "end"), "F": "dot", "H": "joined virama"},
    "hyphen": {"S": "hyphen", "a": "hyphen mark"},
    "hyphen mark": {"S": "end", "a": "hyphen mark"},
    "vowel": {"S": "signs", "H": "virama", "N": "vowel", **dict.fromkeys("JPj", "vowel joined"), **_MARKS},
    "vowel joined": {"S": "signs", "H": "virama", "C": "vowel"},
    "letter": {"S": "signs", "H": "virama", "N": "letter", "n": "alone", "J": "joined", "P": "joined", "j": "letter"}
    | _MARKS,
    "ra": {"S": "signs", "H": "ra virama", "N": "letter", "J": "joined", "P": "joined", "j": "letter", **_MARKS},
    "alone": {"S": "signs", "H": "virama", **_MARKS},
    "joined": {"S": "signs", "H": "joined virama", "N": "letter", "C": "letter", "V": "vowel", **_MARKS},
    "signs": {"S": "signs", "H": "signs", "N": "signs", **_MARKS},
    "virama": {"C": "letter", "N": "virama", "J": "half", "P": "half", "j": "end", **_MARKS},
    "ra virama": {"C": "letter", "V": "vowel", "N": "virama", "J": "joined", "P": "joined", "j": "end", **_MARKS},
    "half": {"C": "letter", "V": "vowel", "N": "half", **_MARKS},
    "joined virama": {"C": "letter"},
    "above": {"j": "end", **_MARKS},
    "last": {"j": "end", "m": "end"},
    "end": {},
}
# The only conjuncts of Tamil.
_CONJUNCTS = ("\u0b95\u0bcd\u0bb7", "\u0bb6\u0bcd\u0bb0\u0bc0", "\u0bb8\u0bcd\u0bb0\u0bc0")
_JOINING = (*JOINERS, NO_BREAK_SPACE)
# The basic features that Windows doesn't look for in a script.
_MISSING = {
    "dev2": ("pref", "pstf"),
    "gjr2": ("pref", "pstf"),
    "bng2": ("pref",),
    "gur2": ("pref", "rkrf"),
    "ory2": ("pref", "rkrf", "half", "vatu"),
    "tml2": ("nukt", "rkrf", "blwf", "pstf", "vatu", "cjct"),
    "tel2": ("nukt", "rkrf", "vatu"),
    "knd2": ("rkrf", "vatu"),
    "mlm2": ("rkrf", "vatu"),
}
_HYPHENS = "-\xd7\u2012\u2013\u2014\u2015\u2022"
# Signs and letters for Vedic texts that are neither accents nor alone.
_VEDIC = {**dict.fromkeys("\u1ce9\u1cea\u1ceb\u1cec\u1cf2\u1cf3", "C"), "\u1cfa": "V", "\ua8fe": "V", "\ua8ff": "t"}
# Where the signs of a script go: 1 before the half forms, 2 before the base, 3 right after it, 4 before the forms below
# it, 5 after those, 6 before the forms after it, 7 after those, 8 to the end, and 9 with the sign before. An R is where
# the reph goes, and * any other vowel sign.
_PLACES = {
    "dev2": "1l 5* 6R 8aem 5H",
    "bng2": "1l 5b 7* 5R 7a 8em 7H",
    "gur2": "1l 7* 6R 7a 8e 5H",
    "gjr2": "1l 5* 6R 8aem 5H",
    "ory2": "1l 3t 5b 7* 9:55 3R 4a 8e 7H",
    "tml2": "2l 5t 7* 0R 8a 7H",
    "tel2": "4* 5:43 5:44 7R 8ae 7H",
    "knd2": "4* 5:43 5:44 5:55 5:56 7R 8ae 4H",
    "mlm2": "1l 4b 7* 3R 8ae 7H",
}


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


_TABLES = {
    script: {
        at: kind
        for at, kind in {0x4D: "H", **kinds_of(_KINDS[script]), 0x30: "R"}.items()
        if unicodedata.category(chr(SCRIPTS[script].block + at)) != "Cn"
    }
    for script in SCRIPTS
}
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
OTHERS = {ZWNJ: "j", ZWJ: "J", NO_BREAK_SPACE: "P", CIRCLE: "D"}
# Characters that are spaces without a width where the font does not merge them.
BLANK = (*JOINERS, ZERO_WIDTH_SPACE)


def _kind(character, script):
    """The kind of a character; "" for one that stands alone."""
    offset = ord(character) - script.block
    if 0 <= offset < 0x80:
        return _TABLES[script.tag].get(offset, "")
    if character in OTHERS:
        return OTHERS[character]
    if character in _HYPHENS:
        return "-"
    if "\u0951" <= character <= "\u0954":
        return _TABLES["dev2"][ord(character) - 0x900]
    # Signs and letters for Vedic texts are of all scripts, but Devanagari has more.
    if "\u1cd0" <= character < "\u1d00" or (script.tag == "dev2" and "\ua8e0" <= character < "\ua900"):
        return _VEDIC.get(character) or ("m" if unicodedata.category(character)[0] == "M" else "")
    return ""


def _spots(spec):
    spots = {}
    for part in spec.split():
        place, kinds = int(part[0]), part[1:]
        spots.update({int(kinds[1:], 16): place} if kinds[0] == ":" else dict.fromkeys(kinds, place))
    return spots


_SPOTS = {tag: _spots(spec) for tag, spec in _PLACES.items()}


def _place(character, script):
    """Where a character goes in its syllable, 0 for one that has no place of its own."""
    kind, spots = _kind(character, script), _SPOTS[script.tag]
    if kind in _GROUPS:
        return spots.get(ord(character) - script.block) or spots.get(kind) or spots["*"]
    if kind == "m" or "\u0951" <= character <= "\u0954":
        return 8
    return spots.get(kind, 3 if kind == "F" else 0)


def apply(layout, entries: list[Entry], stage: str) -> None:
    """Apply a feature to the glyphs that have it."""
    for index in sorted(layout.features.get(stage, ())):
        if index in layout.lookups:
            layout.apply(entries, index, frozenset((stage,)))


# The features for forms beside the base, which take the virama before the consonant in all but older layouts.
_BESIDE = ("vatu", "blwf", "pstf", "pref")
_FORMS = ("pref", "rphf", "half", "vatu", "blwf", "pstf")
# The forms that Malayalam has in a font without any below or after the base.
_BARE = {"\u0d32": {"blwf"}, "\u0d2f": {"pstf"}, "\u0d35": {"pstf"}, "\u0d30": {"pstf", "pref"}}


def _plain(character, script):
    """Whether a character is a consonant, or a circle, that is not one with a nukta."""
    return _kind(character, script) in ("C", "R", "D") and not unicodedata.decomposition(character)


def _split(character):
    """The parts of a vowel sign, only itself if it has one."""
    parts = unicodedata.decomposition(character).split()
    return [one for part in parts for one in _split(chr(int(part, 16)))] or [character]


class _Font:
    """What a font has for the consonants of a script."""

    def __init__(self, cmap, layout, tag):
        self.cmap, self.layout, self.script, self.known = cmap, layout, SCRIPTS[tag], {}
        self.old = layout.script != tag
        self.letters = [chr(self.script.block + at) for at, kind in sorted(_TABLES[tag].items()) if kind in "CR"]
        # Windows takes Tamil to have no forms at all in a font without one before the base.
        self.none = tag == "tml2" and not self._any("pref")
        self.bare = tag == "mlm2" and not self._any("blwf", "pstf")
        # Whether a virama goes after a consonant that has a form.
        self.behind = self.old or self.bare

    def _any(self, *features):
        return any(len(self._pair(feature, letter)) == 1 for feature in features for letter in self.letters)

    def _pair(self, feature, letter):
        """The glyphs that a feature makes of a consonant and a virama, the virama last; none if the font lacks it."""
        if feature not in self.layout.features:
            return ()
        ahead = feature in _BESIDE and not self.old
        glyphs = self.cmap(self.script.virama + letter if ahead else letter + self.script.virama)
        kind, both = self.layout.glyph_class, frozenset(("locl", feature))
        entries = [Entry(glyph, at, both, kind(glyph), (at,)) for at, glyph in enumerate(glyphs)]
        for one in ("locl", feature):
            apply(self.layout, entries, one)
        return [entry.glyph for entry in (reversed(entries) if ahead else entries)]

    def forms(self, letter):
        """The features that make one glyph of a consonant and a virama."""
        if letter not in self.known:
            features = () if self.none else _FORMS
            found = {feature for feature in features if len(self._pair(feature, letter)) == 1}
            if letter == self.script.ra and self.script.tag in ("dev2", "gjr2"):
                found.add("vatu")
            if letter == "\u09f0":
                found.add("rphf")  # The ra of Assamese is a reph in any font.
            if self.script.tag == "mlm2" and self.behind and letter in "\u0d31\u0d33\u0d34":
                found.add("kept")
            self.known[letter] = found | (_BARE.get(letter, set()) if self.bare else set())
        return self.known[letter]

    @cached_property
    def virama(self):
        """The glyph that Windows knows a virama by: that in the first pair which stays two glyphs."""
        pairs = (
            self._pair(feature, letter) for feature in _FORMS[: 1 if self.none else None] for letter in self.letters
        )
        return next((pair[1] for pair in pairs if len(pair) == 2), 0)


# What the last consonant of a syllable was: nothing yet, one with a joiner after its virama, a ra that becomes a reph,
# the base so far, a base that no other replaces, a form below or after it. Nothing comes after a sign has closed it.
_NONE, _JOINED, _REPH, _BASE, _KEPT, _BELOW, _POST, _CLOSED = range(8)
# The bounds of the parts of a syllable, as places among its characters: where the half forms start, where the signs
# of place 2 go, the base, what is right after it, the start and the end of the forms below it, and of those after it.
_HALVES, _FIRST, _MAIN, _NEXT, _LOW, _LOW_END, _AFTER, _END = range(8)
# For each place of signs the bound that they go to, and the first of those that then move on.
_BOUND = {1: _HALVES, 2: _FIRST, 3: _NEXT, 4: _LOW, 5: _LOW_END, 6: _AFTER, 7: _END}
_MOVED = {1: _HALVES, 2: _FIRST, 3: _LOW, 4: _LOW, 5: _AFTER, 6: _AFTER, 7: 8, 8: 8}
_FAR = 1 << 16


class _Syllable:
    """One syllable: the characters that are of it, the part that each consonant plays, and the glyphs."""

    def __init__(self, text, start, font):
        self.text, self.start, self.font, self.script = text, start, font, font.script
        self.bounds, self.stage, self.ahead = [_FAR] + [0] * 7, _NONE, 0
        self.count = self.last = self.nukta = self.size = self.signs_at = self.groups = 0
        self.vowel, self.flags, self.above = "", set(), False
        state, at = "start", start
        while at < len(text):
            kind = _kind(text[at], self.script)
            after = _STATES[state].get("S" if kind in _GROUPS else {"R": "C", "D": "C", "e": "a"}.get(kind, kind))
            if self.size > 29 or (state in ("vowel joined", "dot") and not _plain(text[at], self.script)):
                after = after if state == "vowel joined" and kind not in ("C", "R", "D") and self.size < 30 else None
            after = after and self._take(at - start, text[at], kind, state, after)
            if not after:
                break
            state, at = after, at + 1
        if state == "joiner" and at < len(text) and "circle" in self.flags:
            self.flags.remove("circle")
            self.count -= 1
        if state == "dot":
            self.flags.add("circle")
        self.length = max(at - start, 1)
        self._close(self.length)

    def _take(self, at, character, kind, state, after):
        """The state after a character that may follow, None if it still doesn't."""
        flags = self.flags
        if state == "start" and kind in "HNaemJP":
            self.count, self.stage = 1, _BASE
            flags.update({"circle"} if kind != "P" else ())
        elif kind == "F":
            self.count += 1
            flags.update(("reph", "dot"))
        elif kind in "CRDV":
            if state == "vowel joined":
                return after
            if (kind == "V" and self.vowel) or at >= 10 or self.stage == _CLOSED:
                return None
            self.vowel += character if kind == "V" else ""
            after = self._consonant(at, self.font.forms(character) if kind in "CR" else frozenset()) or after
            self.above = False
            self.last = at - (state == "dot")
        elif kind in _GROUPS:
            if not self._joins(character, kind):
                return None
            flags.update({"circle"} if state == "start" else ())
            if "signs" not in flags:
                self.signs_at = at + (state == "start")
            self._close(at)
            flags.add("signs")
            flags.discard("open")
        elif kind == "H" and state != "alone":
            return self._virama(at, state, after)
        elif kind == "N" and state not in ("space", "joiner"):
            return self._nukta(at, after)
        elif kind in "JP" and not state.startswith("vowel"):
            self._joiner(at, state)
        elif kind == "j" and state in ("ra", "virama", "ra virama"):
            flags.add("joiners")
            if state == "ra virama" or (state == "ra" and self.script.tag == "bng2"):
                self._no_reph()
            elif self.stage not in (_BELOW, _POST) and self.count > 1:
                self.bounds[_MAIN] = self.last
        elif kind in "HNaem":
            return self._mark(at, character, kind, state, after)
        return after

    def _no_reph(self):
        self.flags.discard("reph")
        self.bounds[_FIRST], self.stage = self.last, _BASE

    def _consonant(self, at, forms):
        """Give a consonant its part, for which one before it may have to become the base."""
        bounds, last, flags = self.bounds, self.last, self.flags
        if self.ahead and self.font.behind and not ("pstf" in forms and "vatu" not in forms):
            bounds[_MAIN], self.stage, self.ahead = last, _BASE, 0
        self.count += 1
        flags.discard("open")
        if "circle" in flags and at:
            at, last = at + 1, last + bool(last)
        if self.stage <= _REPH:
            if self.stage == _REPH:
                flags.add("reph")
            if self.stage != _JOINED and "rphf" in forms and "reph" not in flags:
                self.stage = _REPH
                return "ra"
            bounds[_FIRST] = at
            if "half" in forms:
                bounds[_HALVES] = min(bounds[_HALVES], at)
            self.stage = _KEPT if "kept" in forms else _BASE
        else:
            forms = frozenset() if self.stage == _KEPT else forms
            beside, waits = forms & {"vatu", "blwf"}, "pref" in forms and not self.ahead
            if self.stage in (_BASE, _KEPT):
                self.stage = _POST if "pstf" in forms else _BELOW if beside else _BASE
                if self.stage == _BASE:
                    if bounds[_HALVES] == bounds[_FIRST] and bounds[_MAIN] <= bounds[_FIRST]:
                        bounds[_FIRST] = at
                    bounds[_MAIN] = at
                bounds[_NEXT] = bounds[_LOW] = at
                if self.stage == _POST:
                    bounds[_LOW_END] = bounds[_AFTER] = at
            elif "pstf" in forms:
                if self.stage == _BELOW:
                    bounds[_LOW_END] = bounds[_AFTER] = at
                self.stage = _POST
            elif not (waits or (beside and self.stage == _BELOW)):
                # All before it is no form after all, or only it is one below that after the base.
                bounds[_MAIN], self.ahead = last if beside else at, 0
                if beside:
                    bounds[_NEXT] = bounds[_LOW] = at
                self.stage = _BELOW if beside else _BASE
        if bounds[_FIRST] != at:
            flags.update({"vatu"} & forms)
            if "pref" in forms and not self.ahead:
                self.ahead = at
        return None

    def _joins(self, character, kind):
        """Whether a vowel sign joins the vowel letter and the signs before it."""
        group, place = _GROUPS[kind], 15 if unicodedata.decomposition(character) else _place(character, self.script)
        apart = self.count < 2 or place < {_BELOW: 5, _POST: 7}.get(self.stage, 0) or (self.stage, place) == (_BASE, 3)
        if self.vowel + character in _NEVER and apart:
            return False
        if self.groups >= group and group != 8:
            return False
        self.groups |= group if self.groups < group else 0
        return True

    def _virama(self, at, state, after):
        flags = self.flags
        if "signs" in flags or "open" in flags:
            if "signs" not in flags or "late virama" in flags:
                return None
            flags.add("late virama")
            return after
        flags.add("open")
        if self.script.tag == "tml2":
            joined = state == "letter" and self.last + 1 == at and self.text.startswith(_CONJUNCTS, self.start + at - 1)
            return after if joined else "end"
        return after

    def _nukta(self, at, after):
        if "signs" in self.flags:
            if "late nukta" in self.flags:
                return None
            self.flags.add("late nukta")
        elif self.last + 1 < self.nukta:
            return None
        else:
            self.nukta = at
            if self.stage == _REPH:
                self._no_reph()
            elif self.stage in (_BELOW, _POST):
                self.bounds[_MAIN], self.stage = self.last, _BASE
        self.flags.add("nukta")
        return after

    def _joiner(self, at, state):
        self.flags.add("joiners")
        if "open" in self.flags:
            self.ahead = 0 if self.ahead == self.last else self.ahead
            if self.stage == _REPH and self.script.tag == "knd2":
                self.bounds[_FIRST], self.stage = self.last, _BASE
            else:
                self.flags -= {"open", "vatu"}
                self.bounds[_HALVES] = min(self.bounds[_HALVES], self.bounds[_FIRST])
                self.bounds[_FIRST], self.stage = at + 1, _JOINED
        elif state == "ra":
            self.bounds[_FIRST], self.stage = self.last, _BASE

    def _mark(self, at, character, kind, state, after):
        self.flags.add("marks")
        if after == "last":
            self.flags.add("stressed")
        elif state == "last":
            if self.text[self.start + at - 1] == character:
                return None
        elif after == "above":
            if kind == "a" and self.above:
                return None
            self.above = True
            if kind == "a" and state == "virama" and character < "\u0980":
                return state
        self._close(at)
        return after

    def _close(self, at):
        """Set the bounds of what is after the consonants once those are known."""
        self.size, bounds = at, self.bounds
        if self.stage == _CLOSED:
            return
        at += "circle" in self.flags
        first = {_BELOW: _LOW_END, _POST: _END}.get(self.stage, _NEXT)
        bounds[first:] = [at] * (8 - first)
        self.signs_at = at
        bounds[_HALVES] = min(bounds[_HALVES], bounds[_FIRST])
        bounds[_MAIN] = max(bounds[_MAIN], bounds[_FIRST])
        self.stage = _CLOSED

    # The order of the characters.

    def _arranged(self):
        """The characters in the order that the first features need."""
        flags = self.flags
        items = [CIRCLE] * ("circle" in flags) + [*self.text[self.start : self.start + self.length]]
        self.added = [0] * 9
        if "nukta" in flags or "stressed" in flags:
            before = ""
            for at, one in enumerate(items):
                kind = _kind(one, self.script)
                if (before == "m" and (kind in ("H", "N") or one == "\u0952")) or (before == "H" and kind == "N"):
                    items[at - 1 : at + 1] = one, items[at - 1]
                before = kind
        if self.count > 1:
            if self.font.behind:
                self._virama_behind(items)
            else:
                self._viramas_before(items)
            if "reph" in flags or self.ahead:
                flags.add("unordered")
        if "signs" in flags or "marks" in flags:
            self._signs(items)
        return items

    def _viramas_before(self, items):
        """Let the forms beside the base start at the virama before their consonant, and a joiner there."""
        bounds, tag = self.bounds, self.script.tag
        self.ahead -= bool(self.ahead)

        def begin(at):
            joined = lambda at: items[at - 1] in _JOINING  # noqa: E731
            if "joiners" not in self.flags:
                return at - 1
            if not joined(at):
                return at - 1 - joined(at - 1)
            if tag == "knd2":
                items[at - 2 : at] = items[at - 1], self.script.virama
                return at - 2
            return at

        after = bounds[_AFTER]
        if after < bounds[_END]:
            bounds[_AFTER] = bounds[_LOW_END] = begin(after)
        if bounds[_LOW_END] > bounds[_LOW] or bounds[_AFTER] < after:
            bounds[_LOW] = bounds[_NEXT] = begin(bounds[_LOW])

    def _virama_behind(self, items):
        """Put the virama of the base behind the forms after it, or among the signs."""
        bounds, flags = self.bounds, self.flags
        end = bounds[_NEXT]
        at = next((at for at in (end - 1, end - 2) if at >= 0 and items[at] == self.script.virama), None)
        if at is None or (at == end - 2 and end - 1 <= bounds[_FIRST] + 1):
            return
        if "open" in flags:
            if "joiners" not in flags or items[-1] != ZWNJ:
                self._move(items, at, 1, _place(self.script.virama, self.script))
            return
        for place, start, stop in ((7, _AFTER, _END), (5, _LOW, _LOW_END)):
            if bounds[start] < bounds[stop]:
                if self._move(items, at, 1, place) != at:
                    bounds[stop] += 1
                    self.added[place] -= 1
                return

    def _move(self, items, at, count, place):
        """Move signs to a place, behind those that are there, and give where that is now."""
        bounds = self.bounds
        if place not in _MOVED:
            return at
        to = len(items) if place == 8 else bounds[_BOUND[place]] + (self.added[place] if place in (3, 5, 7) else 0)
        self.added[place] += count
        if count > 6:
            return at
        if at <= to <= at + count:
            to = at
        else:
            moving = items[at : at + count]
            del items[at : at + count]
            to -= count if to > at else 0
            items[to:to] = moving
            bounds[:] = [bound - count if bound > at else bound for bound in bounds]
            self.ahead -= count if self.ahead > at else 0
            self.signs_at -= count if self.signs_at > at else 0
        if to == at < self.signs_at:
            return to
        first = _MOVED[place]
        bounds[first:] = [bound + count for bound in bounds[first:]]
        self.signs_at += count
        if place < 7 and self.ahead and to != at:
            self.ahead += count
        return to

    def _signs(self, items):
        """Put each vowel sign and mark in its place."""
        flags, script = self.flags, self.script
        for at in range(len(items) - 1, self.signs_at - 1, -1):
            if _kind(items[at], script) in _GROUPS:
                items[at : at + 1] = _split(items[at])
        if "marks" in flags and "signs" in flags:
            self._last_first(items)
        at = self.signs_at
        while at < len(items):
            place, count, virama = _place(items[at], script), 1, False
            for one in items[at + 1 :]:
                kind = _kind(one, script)
                if "late virama" in flags and kind == "H":
                    virama = True
                    break
                if not ("late nukta" in flags and kind == "N") and _place(one, script) not in (place, 9):
                    break
                count += 1
            if place <= 2 and self.bounds[_MAIN] != self.bounds[_HALVES if script.tag == "mlm2" else _FIRST]:
                flags.add("unordered")
            self._move(items, at, count, place)
            if virama:
                count, bounds = count + 1, self.bounds
                here = 7 if bounds[_LOW] < bounds[_AFTER] else 5 if bounds[_MAIN] < bounds[_LOW] else 3
                self.added[here] += 1
            at += count

    def _last_first(self, items):
        """Put the last mark, or a non-joiner, before the signs that have a later place.

        Windows moves those signs on by as many bytes as there are of them and not by as many characters, so that at
        most the first is kept, and only in part.
        """
        script, at = self.script, len(items) - 1
        if "stressed" in self.flags and at:
            at -= _kind(items[at - 1], script) == "m"
            at -= at > 0 and _kind(items[at - 1], script) in ("a", "e")
        place, to = _place(items[at], script), at
        late = "late virama" in self.flags or "late nukta" in self.flags
        for before in range(at - 1, max(self.signs_at, 1) - 1, -1):
            if late and _kind(items[before], script) in ("H", "N"):
                continue
            if _place(items[before], script) <= place:
                break
            to = before
        if to < at and self.signs_at:
            codes = bytearray("".join(items).encode("utf-32-le"))
            codes[4 * to + 4 : 4 * to + 4 + at - to] = codes[4 * to : 4 * to + at - to]
            codes[4 * to : 4 * to + 4] = items[at].encode("utf-32-le")
            items[:] = codes.decode("utf-32-le")

    # The glyphs.

    def glyphs(self, inside):
        """The glyphs in their order, and the characters that they are numbered by. ``inside`` a word the first has no
        initial form."""
        self.items = items = self._arranged()
        self.shown = [*items]
        layout, kind, bare = self.font.layout, self.font.layout.glyph_class, self.font.bare
        glyphs = self.font.cmap("".join(items))
        entries = [Entry(glyph, at, frozenset(), kind(glyph), (at,)) for at, glyph in enumerate(glyphs)]
        parts, missing = self._parts(), _MISSING[self.script.tag]
        for stage in BASIC:
            if stage in missing or stage not in layout.features or (stage == "pref" and (bare or not self.ahead)):
                continue
            if stage == "pref" and len(entries[self._glyph(entries, self.ahead)].members) != 1:
                self.ahead = 0
                continue
            self._apply(entries, stage, *parts.get(stage, (0, len(items))))
            if stage == "pref" and len(entries[self._glyph(entries, self.ahead)].members) != 2:
                self.ahead = 0
        if not bare:
            self._reorder(entries)
        for stage in PRESENTATION:
            if stage != "init" or (self.script.tag == "bng2" and not inside):
                self._apply(entries, stage, 0, 1 if stage == "init" else len(items))
        self._reorder(entries)
        return entries, self.shown

    def _parts(self):
        """The characters that each feature applies to, where those aren't all: the first and the end."""
        bounds, end, flags = self.bounds, len(self.items), self.flags
        reph = 0 if "reph" not in flags else 1 if "dot" in flags else 2
        parts = {
            "akhn": (reph, self.ahead or end),
            "rphf": (0, reph),
            "pref": (self.ahead, self.ahead + 2),
            "half": (bounds[_HALVES], bounds[_MAIN]),
            "pstf": (bounds[_AFTER], bounds[_END]),
            "nukt": (0, end if "nukta" in flags else 0),
        }
        below = bounds[_LOW_END] > bounds[_LOW]
        first = 1 if "vatu" in flags else bounds[_FIRST] + 1
        parts["blwf"] = (first, first + bounds[_LOW_END])
        if "vatu" not in flags and not below:
            parts["vatu"] = (0, 0)
            if bounds[_MAIN] <= bounds[_FIRST]:
                parts["blwf"] = (0, 0)
        else:
            parts["vatu"] = (reph, end)
        return parts

    def _glyph(self, entries, character):
        return next((at for at, entry in enumerate(entries) if character in entry.members), len(entries))

    def _apply(self, entries, stage, first, end):
        end = min(end, len(self.items))
        if stage in self.font.layout.features and first < end:
            places = range(self._glyph(entries, first), self._glyph(entries, end - 1) + 1)
            for at, entry in enumerate(entries):
                entry.features = frozenset((stage,) if at in places else ())
            apply(self.font.layout, entries, stage)

    def _carry(self, entries, at, to):
        """Carry the glyph of a character to before another, with its characters. Whether that could be."""
        size = len(self.items)
        if at == to:
            return True
        here, there = self._glyph(entries, at), self._glyph(entries, to) if to < size else len(entries)
        if at < to and there < here + 2:
            return True
        if here >= len(entries) or min(entries[here].members) != at or (to < at and there >= here):
            return False
        count = len(entries[here].members)
        order = [*range(size)]
        moving = order[at : at + count]
        del order[at : at + count]
        place = to - count if at < to else to
        order[place:place] = moving
        places = {one: new for new, one in enumerate(order)}
        entry = entries.pop(here)
        entries.insert(there - (at < to), entry)
        entries[:] = [one.renumbered(places.__getitem__) for one in entries]
        self.shown = [self.shown[one] for one in order]
        return True

    def _stop(self, entries, reph):
        """The place after the last virama that has remained before the base, or after the first from the second
        consonant on for a ``reph``; None if there is none or a mark follows it."""
        bounds = self.bounds
        if not 3 <= bounds[_MAIN] < len(self.items):
            return None
        glyph = lambda at: entries[self._glyph(entries, at)] if self._glyph(entries, at) < len(entries) else None  # noqa: E731
        mark = lambda at: (one := glyph(at)) is not None and one.mark_class == MARK  # noqa: E731
        places = range(4, bounds[_MAIN] + 1) if reph else range(bounds[_MAIN], bounds[_HALVES], -1)
        for at in places:
            if (one := glyph(at - 1)) is not None and one.glyph == self.font.virama:
                joiner = "joiners" in self.flags and self.items[at] in JOINERS
                if not mark(at + joiner):
                    return at + joiner
                break
        if self.script.tag != "mlm2" or reph:
            return None
        last = self.ahead - 1 if self.ahead else bounds[_MAIN]
        first = self._glyph(entries, bounds[_HALVES])
        places = range(bounds[_FIRST], last + 1)
        return next((at for at in places if self._glyph(entries, at) != first and not mark(at)), None)

    def _reorder(self, entries):
        """Put the signs before the base, the reph and a form before the base in their last places."""
        flags, bounds, script = self.flags, self.bounds, self.script
        if "unordered" not in flags:
            return
        flags.remove("unordered")
        stop, moved = self._stop(entries, False), 0
        early = lambda at: _kind(self.items[at], script) in _GROUPS and _place(self.items[at], script) < 3  # noqa: E731
        if "signs" in flags and stop is not None:
            at = next(filter(early, range(max(bounds[_FIRST], 0))), None)
            while at is not None and early(at + moved):
                if not self._carry(entries, at, stop):
                    return
                moved += 1
                bounds[_HALVES] -= 1
                bounds[_FIRST] -= 1
        if "reph" in flags:
            to = self._reph_place(entries)
            if moved and to == stop:
                to -= moved
            if not self._carry(entries, 0, to):
                return
            if self.ahead:
                bounds[_HALVES] -= 2
                bounds[_FIRST] -= 2
                stop = stop and stop - 2
                self.ahead -= 2 if self.ahead < to else 0
        if self.ahead and len(entries[self._glyph(entries, self.ahead)].members) == 2:
            to = bounds[_FIRST] if self.ahead <= bounds[_MAIN] else bounds[_MAIN]
            if stop is not None and bounds[_FIRST] < stop:
                to = stop
            if to < self.ahead:
                self._carry(entries, self.ahead, to)

    def _reph_place(self, entries):
        bounds, script, behind = self.bounds, self.script, self.font.behind
        place, stop = _place(self.items[0], script), self._stop(entries, True)
        if stop is not None and not (place == 7 and bounds[_AFTER] < bounds[_END]):
            return stop
        for at in range(bounds[_NEXT], len(self.items)):
            one = self.items[at]
            kind, sign = _kind(one, script), _place(one, script)
            if kind in _GROUPS or (kind and kind in "aem"):
                if place <= sign:
                    beside = script.tag == "gur2" and kind in _GROUPS and one not in "\u0a3e\u0a40"
                    return at + (sign == place or beside)
            elif self.count > 2 and _plain(one, script):
                if self._glyph(entries, bounds[_FIRST]) >= self._glyph(entries, at):
                    continue
                if "pstf" not in self.font.forms(one):
                    if place == 3:
                        return at if behind else self.ahead + 2 if self.ahead else at - 1
                elif place < 7:
                    return at if behind else at - 1
        return len(self.items)


def shaped(text, cmap, layout, tag, gdi=False):
    """The glyphs of a text in their order, the characters that they are of, and the first glyph of each character's
    syllable. ``tag`` is the newer name of the script.

    GDI draws the glyph that the font has for a space without a width, and leaves digits as they are.
    """
    font, script, start = _Font(cmap, layout, tag), SCRIPTS[tag], 0
    blanks = JOINERS if gdi and cmap(ZERO_WIDTH_SPACE)[0] else BLANK
    blank = cmap(" ")[0]
    plain = gdi and _plain_item(text, script)
    glyphs, heads, shown = [], [], []
    while start < len(text):
        if plain:
            length = len(list(takewhile(lambda one: unicodedata.category(one)[0] == "M", text[start + 1 :]))) + 1
            items = [*text[start : start + length]]
            entries = [
                Entry(glyph, at, frozenset(), layout.glyph_class(glyph), (at,)) for at, glyph in enumerate(cmap(items))
            ]
        else:
            syllable = _Syllable(text, start, font)
            length = syllable.length
            entries, items = syllable.glyphs(start > 0 and not text[start - 1].isspace())
        for entry in entries:
            if len(entry.members) == 1 and items[entry.members[0]] in blanks:
                entry.glyph = blank
        heads += [len(glyphs)] * length
        glyphs += [entry.renumbered(len(shown).__add__) for entry in entries]
        shown += items
        start += length
    return *in_order(glyphs, "".join(shown)), heads


def _plain_item(text, script):
    """Whether GDI has a text for digits, or for accents alone, where nothing gets a circle: it has no letters or vowel
    signs, and the accents of Devanagari itself only with a digit."""
    digits = [0x66 <= ord(one) - script.block < 0x70 or one in "\u09fb\u0af1" for one in text]
    accents = [one in "\u0953\u0954" or "\u1cd0" <= one < "\u1d00" for one in text]
    others = "\xa0" + "".join(JOINERS) + "\u0951\u0952" * any(digits)
    return any(digits + accents) and all(
        digit or accent or one in others for one, digit, accent in zip(text, digits, accents, strict=True)
    )


def in_order(entries, shown):
    """Glyphs whose characters are numbered in the order that the glyphs have now, as a mark sits on what is before it,
    and those characters."""
    order = [member for entry in entries for member in entry.members]
    kept = set(order)
    order += [member for member in range(len(shown)) if member not in kept]
    placed = {member: at for at, member in enumerate(order)}
    return [entry.renumbered(placed.__getitem__) for entry in entries], "".join(shown[member] for member in order)
