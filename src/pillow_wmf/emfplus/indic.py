"""The Indic engine of the shaping library that GDI+'s text goes through, for Devanagari in fonts with ``dev2``.

Text falls into syllables. In one of consonants, a ra and virama before
another consonant become a reph, the last consonant that has no form below is
the base, those before it take half forms, and a virama and ra after it the
form below. The vowel sign i goes before all of them. The basic features then
apply one after the other, each to its own glyphs, and the reph moves after the
base and its forms below. The other features then apply to all glyphs. A
syllable that begins with a mark gets a dotted circle for a base. The glyphs of
a syllable are one cluster.
"""

from ..opentype import Entry

CONSONANT, RA, VIRAMA, NUKTA, PRE_MATRA, MATRA, SIGN, VOWEL, JOINER, NON_JOINER, OTHER = range(11)
BASIC = ("nukt", "akhn", "rphf", "rkrf", "pref", "blwf", "abvf", "half", "pstf", "vatu", "cjct")
PRESENTATION = ("init", "pres", "abvs", "blws", "psts", "haln", "calt", "clig", "liga", "rlig", "locl", "ccmp")
EVERYWHERE = frozenset(("nukt", "akhn", "rkrf", "pref", "abvf", "pstf", "vatu", "cjct") + PRESENTATION)
CIRCLE = "◌"
TAIL = (MATRA, PRE_MATRA, SIGN, NUKTA)


def category(character: str) -> int:
    code = ord(character)
    if character == "र":
        return RA
    if 0x915 <= code <= 0x939 or 0x958 <= code <= 0x95F or 0x978 <= code <= 0x97F:
        return CONSONANT
    if character == "्":
        return VIRAMA
    if character == "़":
        return NUKTA
    if character in "िॎ":
        return PRE_MATRA
    if 0x93A <= code <= 0x94F or 0x955 <= code <= 0x957 or code in (0x962, 0x963):
        return MATRA
    if 0x900 <= code <= 0x903 or 0x951 <= code <= 0x954:
        return SIGN
    if 0x904 <= code <= 0x914 or 0x960 <= code <= 0x961 or 0x972 <= code <= 0x977:
        return VOWEL
    return {"‍": JOINER, "‌": NON_JOINER}.get(character, OTHER)


def syllables(text: str) -> list[tuple[int, int, str]]:
    """Start, end and kind of each syllable: consonant, vowel, broken (without a base) or other."""
    kinds = [category(character) for character in text]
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


def shaped(text: str, cmap, shaper, kind) -> tuple[list[Entry], list[int], list[int]]:
    """The glyphs in their order, each with its own place as its cluster, the first glyph of each character, and the
    places of the glyphs of joiners."""
    layout = shaper.substitutions
    buffer: list[Entry] = []
    clusters = [0] * len(text)
    joiners: set[int] = set()
    for start, end, name in syllables(text):
        first = len(buffer)
        entries, roles = _syllable(text, start, end, name, cmap, kind)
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
    return buffer, clusters, blanks


def _apply(layout, entries: list[Entry], stage: str) -> None:
    for index in sorted(layout.features.get(stage, ())):
        if index in layout.lookups:
            layout.apply(entries, index, frozenset((stage,)))


def _syllable(text, start, end, name, cmap, kind) -> tuple[list[Entry], dict[int, str]]:
    characters = list(text[start:end])
    kinds = [category(character) for character in characters]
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
        base = candidates[-1]
        if len(candidates) > 1 and kinds[base] == RA and kinds[base - 1] == VIRAMA:
            base = candidates[-2]  # Ra after a virama has a form below.
        for at in range(len(characters)):
            if reph and at < 2:
                roles[at] = "reph"
            elif at < base:
                roles[at] = "half"
            elif at == base:
                roles[at] = "base"
            elif kinds[at] in (VIRAMA, CONSONANT, RA, JOINER, NON_JOINER):
                roles[at] = "below"
        # A virama before a non-joiner keeps its consonant whole.
        for at, value in enumerate(kinds):
            if value == NON_JOINER and at >= 2 and kinds[at - 1] == VIRAMA and roles[at - 1] == "half":
                roles[at - 1] = roles[at - 2] = "explicit"
    elif name in ("vowel", "broken"):
        roles[0] = "base"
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
