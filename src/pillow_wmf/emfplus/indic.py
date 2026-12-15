"""The Indic engine of the shaping library that GDI+'s text goes through, for the scripts of India in fonts with
their newer layouts, such as ``dev2``.

Text falls into syllables, after vowel signs of two parts have come apart. In
one of consonants, a ra and virama before another consonant become a reph, the
last consonant that has no form below or after it in the font is the base,
those before it take half forms, and a virama with a consonant after it the
form below. In Malayalam a virama before ra after the base goes after the ra.
The vowel signs that are written first go before all of them. The basic features then
apply one after the other, each to its own glyphs, and the reph moves after the
base and its forms below. The other features then apply to all glyphs. A
syllable that begins with a mark gets a dotted circle for a base. The glyphs of
a syllable are one cluster.
"""

import unicodedata
from dataclasses import dataclass

from ..opentype import Entry

CONSONANT, RA, VIRAMA, NUKTA, PRE_MATRA, MATRA, SIGN, VOWEL, JOINER, NON_JOINER, OTHER = range(11)
BASIC = ("nukt", "akhn", "rphf", "rkrf", "pref", "blwf", "abvf", "half", "pstf", "vatu", "cjct")
PRESENTATION = ("init", "pres", "abvs", "blws", "psts", "haln", "calt", "clig", "liga", "rlig", "locl", "ccmp")
EVERYWHERE = frozenset(("nukt", "akhn", "rkrf", "pref", "abvf", "pstf", "vatu", "cjct") + PRESENTATION)
CIRCLE = "◌"
TAIL = (MATRA, PRE_MATRA, SIGN, NUKTA)


@dataclass(frozen=True)
class Script:
    """A script of India. Its block has the same layout as that of Devanagari."""

    tag: str
    block: int
    # The vowel signs that are written before the consonants.
    pre_matras: str
    # Whether a virama before ra after the base goes after the ra.
    ra_after: bool = False

    @property
    def ra(self) -> str:
        return chr(self.block + 0x30)


DEVANAGARI = Script("dev2", 0x900, "\u093f\u094e")
SCRIPTS = {
    "dev2": DEVANAGARI,
    "bng2": Script("bng2", 0x980, "\u09bf\u09c7\u09c8"),
    "tml2": Script("tml2", 0xB80, "\u0bc6\u0bc7\u0bc8"),
    "mlm2": Script("mlm2", 0xD00, "\u0d46\u0d47\u0d48", ra_after=True),
}


def category(character: str, script: Script = DEVANAGARI) -> int:
    offset = ord(character) - script.block
    if not 0 <= offset < 0x80:
        return {"‍": JOINER, "‌": NON_JOINER}.get(character, OTHER)
    if character == script.ra:
        return RA
    if 0x15 <= offset <= 0x39 or 0x58 <= offset <= 0x5F or 0x78 <= offset <= 0x7F:
        return CONSONANT
    if offset == 0x4D:
        return VIRAMA
    if offset == 0x3C:
        return NUKTA
    if character in script.pre_matras:
        return PRE_MATRA
    if 0x3A <= offset <= 0x4F or 0x55 <= offset <= 0x57 or offset in (0x62, 0x63):
        return MATRA
    if 0 <= offset <= 3 or 0x51 <= offset <= 0x54:
        return SIGN
    if 4 <= offset <= 0x14 or 0x60 <= offset <= 0x61 or 0x72 <= offset <= 0x77:
        return VOWEL
    return OTHER


def split(text: str, script: Script) -> tuple[str, list[int]]:
    """The text with its vowel signs of two parts apart, and where each character came from."""
    result, sources = [], []
    for at, character in enumerate(text):
        parts = character
        if category(character, script) == MATRA and (decomposition := unicodedata.decomposition(character)):
            parts = "".join(chr(int(code, 16)) for code in decomposition.split())
        result.append(parts)
        sources += [at] * len(parts)
    return "".join(result), sources


def syllables(text: str, script: Script = DEVANAGARI) -> list[tuple[int, int, str]]:
    """Start, end and kind of each syllable: consonant, vowel, broken (without a base) or other."""
    kinds = [category(character, script) for character in text]
    found, at = [], 0
    while at < len(text):
        start, kind = at, kinds[at]
        if kind in (CONSONANT, RA):
            at += 1 + (at + 1 < len(text) and kinds[at + 1] == NUKTA)
            while at < len(text) and kinds[at] == VIRAMA:
                at += 1
                if at < len(text) and kinds[at] in (JOINER, NON_JOINER):
                    at += 1
                if at < len(text) and kinds[at] in (CONSONANT, RA):
                    at += 1 + (at + 1 < len(text) and kinds[at + 1] == NUKTA)
                    continue
                break
            name = "consonant"
        elif kind == VOWEL:
            at += 1 + (at + 1 < len(text) and kinds[at + 1] == NUKTA)
            name = "vowel"
        elif kind in (*TAIL, VIRAMA):
            at += 1
            name = "broken"
        else:
            found.append((at, at + 1, "other"))
            at += 1
            continue
        while at < len(text) and kinds[at] in TAIL:
            at += 1
        found.append((start, at, name))
    return found


def shaped(text: str, cmap, shaper, kind, script: Script = DEVANAGARI) -> tuple[list[Entry], list[int], list[int]]:
    """The glyphs in their order, each with its own place as its cluster, the first glyph of each character, and the
    places of the glyphs of joiners."""
    layout = shaper.substitutions
    original, (text, sources) = text, split(text, script)
    buffer: list[Entry] = []
    clusters = [0] * len(text)
    joiners: set[int] = set()
    for start, end, name in syllables(text, script):
        first = len(buffer)
        entries, roles = _syllable(text, start, end, name, cmap, kind, script, layout)
        for stage in BASIC:
            _apply(layout, entries, stage)
        _move_reph(entries, roles)
        joiners |= {id(entry) for entry in entries if roles.get(id(entry)) == "joiner"}
        for stage in PRESENTATION:
            _apply(layout, entries, stage)
        buffer += entries
        clusters[start:end] = [first] * (end - start)
    blanks = [at for at, entry in enumerate(buffer) if id(entry) in joiners]
    for at, entry in enumerate(buffer):
        entry.cluster, entry.members = at, (at,)
    first_parts = {source: at for at, source in reversed(list(enumerate(sources)))}
    return buffer, [clusters[first_parts[at]] for at in range(len(original))], blanks


def _apply(layout, entries: list[Entry], stage: str) -> None:
    for index in sorted(layout.features.get(stage, ())):
        if index in layout.lookups:
            layout.apply(entries, index, frozenset((stage,)))


def _form(layout, cmap, kind, virama: str, consonant: str) -> str | None:
    """The feature of the font that has a form below, after or before the base for a consonant after a virama."""
    glyphs = cmap(virama + consonant)
    for feature in ("blwf", "pstf", "pref"):
        entries = [Entry(glyph, 0, frozenset((feature,)), kind(glyph), ()) for glyph in glyphs]
        _apply(layout, entries, feature)
        if [entry.glyph for entry in entries] != glyphs:
            return feature
    return None


def _syllable(text, start, end, name, cmap, kind, script, layout) -> tuple[list[Entry], dict[int, str]]:
    characters = list(text[start:end])
    kinds = [category(character, script) for character in characters]
    if name == "broken":
        characters.insert(0, CIRCLE)
        kinds.insert(0, CONSONANT)
    roles = ["other"] * len(characters)
    if name == "consonant":
        consonants = [at for at, value in enumerate(kinds) if value in (CONSONANT, RA)]
        reph = (
            len(consonants) > 1
            and kinds[0] == RA
            and len(kinds) > 2
            and kinds[1] == VIRAMA
            and kinds[2] not in (JOINER, NON_JOINER)
        )
        candidates = consonants[1:] if reph else consonants
        # The base is the last consonant that has no form below, after or before it after a virama.
        number = len(candidates) - 1
        while number > 0 and kinds[candidates[number] - 1] == VIRAMA:
            at = candidates[number]
            if _form(layout, cmap, kind, characters[at - 1], characters[at]) is None:
                break
            number -= 1
        base = candidates[number]
        for at in range(len(characters)):
            if reph and at < 2:
                roles[at] = "reph"
            elif at < base:
                roles[at] = "half"
            elif at == base:
                roles[at] = "base"
            elif kinds[at] in (VIRAMA, CONSONANT, RA, JOINER, NON_JOINER):
                roles[at] = "below"
        # Forms after the base stay after a reph.
        for at in range(base + 2, len(characters)):
            after = kinds[at - 1] == VIRAMA and kinds[at] in (CONSONANT, RA)
            if after and _form(layout, cmap, kind, characters[at - 1], characters[at]) == "pstf":
                roles[at - 1] = roles[at] = "post"
        # A virama before a non-joiner keeps its consonant whole.
        for at, value in enumerate(kinds):
            if value == NON_JOINER and at >= 2 and kinds[at - 1] == VIRAMA and roles[at - 1] == "half":
                roles[at - 1] = roles[at - 2] = "explicit"
    elif name in ("vowel", "broken"):
        roles[0] = "base"
    if script.ra_after:
        for at in range(len(characters) - 1):
            if roles[at] == "below" and kinds[at] == VIRAMA and kinds[at + 1] == RA:
                characters[at : at + 2] = characters[at + 1], characters[at]
                kinds[at : at + 2] = kinds[at + 1], kinds[at]
    roles = [
        "joiner" if value in (JOINER, NON_JOINER) and role != "below" else role
        for value, role in zip(kinds, roles, strict=True)
    ]
    glyphs = cmap("".join(characters))
    entries = []
    for value, role, glyph in zip(kinds, roles, glyphs, strict=True):
        features = set(EVERYWHERE)
        features |= {"reph": {"rphf"}, "half": {"half"}, "below": {"blwf"}}.get(role, set())
        entry = Entry(glyph, 0, frozenset(features), kind(glyph), ())
        entries.append((value, role, entry))
    # The vowel sign i goes before the consonants, after a reph.
    first = 2 if roles[:2] == ["reph", "reph"] else 0
    pre = [item for item in entries if item[0] == PRE_MATRA]
    rest = [item for item in entries if item[0] != PRE_MATRA]
    ordered = rest[:first] + pre + rest[first:]
    # Entries are the same objects until the features merge them, so they keep their roles.
    return [entry for _, _, entry in ordered], {id(entry): role for _, role, entry in ordered}


def _move_reph(entries: list[Entry], roles: dict[int, str]) -> None:
    """The reph goes after the base and its forms below, and before the vowel signs."""
    role_of = [roles.get(id(entry), "other") for entry in entries]
    if not entries or role_of[0] != "reph" or (len(entries) > 1 and role_of[1] == "reph"):
        return  # Without a reph, or where the font has none for ra and virama.
    place = max((at + 1 for at, role in enumerate(role_of) if role in ("half", "base", "below", "explicit")), default=1)
    entries.insert(place - 1, entries.pop(0))
