"""What Uniscribe's engines for Khmer, Myanmar and Hangul make of the items that GDI text has of them.

That for Hangul is GDI+'s (``hangul``). GDI+'s engines for the other two
(``shaped_glyphs``) share the features, but not where clusters end, what gets a
dotted circle nor the order of all glyphs. A character joins the cluster before
it as long as the tables of states below allow it. Text without a letter to
stand on has a circle.
"""

from itertools import accumulate

from .characters import (
    CIRCLE,
    FORMATTING,
    GRAPHEME_JOINER,
    JOINERS,
    VARIATION_SELECTORS,
    ZERO_WIDTH_SPACE,
    ZWJ,
    ZWNJ,
)
from .gdi_indic import IGNORED, placed_glyphs, walked
from .hangul import clusters as hangul_clusters
from .indic import kinds_of
from .opentype import Entry
from .scripts import KHMER
from .shaped_glyphs import ENGINES, EVERY, Shown
from .shaping import divide_ligatures
from .uniscribe import CHARACTER

# Consonants C, other letters V, vowel signs before the consonant l, above t, below b and after it r, signs above m, x and k,
# after v and any others o, and the coeng H, which puts the next letter below the one before.
_KHMER_KINDS = {
    0x1700 + place: kind
    for place, kind in kinds_of(
        "C80-a2 Va3-b5 rb6 tb7-ba bbb-bd tbe rbf-c0 lc1-c3 rc4-c5 mc6 vc7-c8 xc9-ca ocb kcc ocd-d1 Hd2 odd"
    ).items()
}
# The grapheme joiner joins nothing here.
_KHMER_KINDS[ord(GRAPHEME_JOINER)] = "."
_KHMER_SIGNS = frozenset("Hltbrkxomv")
# The states of a cluster: which kinds of characters may follow, and the state that each leads to, None for the same.
# J is the joiner, j the non-joiner and * anything else, as ``walked`` takes them.
_KEPT = {"J": None, "j": None}
_BROKEN = {"J": "end", "j": "end"}
_KHMER_MARKS = {"H": "last coeng", "m": "mark", "o": "mark", "v": "end", **_KEPT}
_KHMER_AFTER = {"t": "above", "b": "vowel", "l": "vowel", "r": "vowel", **_KHMER_MARKS}
_KHMER_STATES = {
    "consonant": {**_KHMER_AFTER, "x": "shifted", "k": "robat", "H": "coeng"},
    "letter": {**_KHMER_AFTER, "x": "shifted", "H": "coeng"},
    "robat": {**_KHMER_AFTER, "H": "coeng"},
    # A cluster has no more than two letters below its own, and one more after the signs.
    "coeng": {"C": "stacked", "V": "stacked", **_BROKEN},
    "stacked": {**_KHMER_AFTER, "x": "shifted", "H": "second coeng"},
    "second coeng": {"C": "twice stacked", "V": "twice stacked", **_BROKEN},
    "twice stacked": {**{kind: state for kind, state in _KHMER_AFTER.items() if kind != "H"}, "x": "shifted"},
    "shifted": {**_KHMER_AFTER, "H": "second coeng"},
    "above": {**_KHMER_MARKS, "r": "end"},
    "vowel": _KHMER_MARKS,
    "mark": {**_KHMER_MARKS, "r": "vowel"},
    "last coeng": {"C": "last", "V": "last", **_BROKEN},
    "last": {"v": "end", **_KEPT},
    "stray": {"*": "end"},
    "end": _KEPT,
}
_KHMER_STARTS = {"C": "consonant", "V": "letter", "H": "stray"}
_KHMER_ENGINE = ENGINES[KHMER]
_KHMER_SPLIT = frozenset(_KHMER_ENGINE.split)
_E, _RO, _COENG = "\u17c1", "\u179a", "\u17d2"

# Letters C, those that can become a kinzi N, digits and the like D, the virama H and the asat A, the medials y, r, w and h,
# others of Mon and Shan k and s, vowel signs before the letter l, above t, below b and after it a and g, the anusvara and
# what else goes with it m, the dot below d, tones v, and those of Karen q.
_MYANMAR_KINDS = {
    block + place: kind
    for block, spec in (
        (
            0x1000,
            "C00-2a N04 N1b C3f C4e C50-55 N5a C5b-5d C61 C65-66 C6e-70 C75-81 C8e D40-49 D90-99 H39 A3a y3b y5e-5f"
            " r3c w3d s82 h3e k60 l31 l84 a2c a56-57 a62 a67-68 a83 g2b t2d-2e t33-35 t71-74 t85-86 t9d b2f-30 b58-59"
            " m32 m36 d37 v38 v87-8d v8f v9a-9c q63-64 q69-6d",
        ),
        (0xA900, "Ce0-e4 te5 Ce7-ef Df0-f9 Cfa-fe"),
        (0xAA00, "C60-6f C71-76 C7a q7b v7c-7d C7e-7f"),
    )
    for place, kind in kinds_of(spec).items()
}
_MYANMAR_KINDS |= dict.fromkeys(map(ord, f"-\xa0\xd7{CIRCLE}"), "D")
_MYANMAR_SIGNS = frozenset("HAyrwshklagqtbmdv")
# The states as for Khmer. The signs stand in this order, but anything after a vowel sign after the letter may begin anew.
_AA = {"a": "aa", "g": "aa"}
_LAST = {"d": "dot", "v": "tone", **_BROKEN}
_SIGNS = {**_AA, "q": "karen", "t": "above", "b": "below", "m": "anusvara", **_LAST}
_VOWELS = {"l": "before", **_SIGNS}
_AFTER_AA = {**_AA, "h": "aa late", "k": "aa late", "r": "aa above", "t": "aa above", "m": "aa anusvara", **_LAST}


def _without(states, kinds):
    return {kind: state for kind, state in states.items() if kind not in kinds}


_MEDIALS = {"r": "ra", "w": "wa", "s": "wa", "h": "ha", "k": "ha", **_VOWELS}
_MYANMAR_STATES = {
    "letter": {"H": "virama", "A": "asat", "y": "ya", **_MEDIALS},
    "kinzi letter": {"H": "virama", "A": "kinzi asat", "y": "ya", **_MEDIALS},
    "virama": {"C": "letter", "N": "letter"},
    "asat": {"A": "asat", "y": "ya", **_without(_MEDIALS, "hs")},
    "kinzi asat": {"H": "kinzi", "A": "asat", "y": "ya", **_without(_MEDIALS, "hs")},
    # A kinzi that no letter follows takes any one character.
    "kinzi": {"C": "letter", "N": "letter", "*": "end"},
    "ya": {"A": "medial asat", **_MEDIALS},
    "ra": _without(_MEDIALS, "r"),
    "wa": {"A": "medial asat", **_without(_MEDIALS, "rws")},
    "ha": {"A": "medial asat", **_VOWELS},
    "medial asat": _VOWELS,
    "before": _VOWELS,
    "above": _SIGNS,
    "below": _without(_SIGNS, "t"),
    "anusvara": _without(_SIGNS, "tbg"),
    "aa": {"A": "aa asat", "q": "karen", **_AFTER_AA, "h": "aa ha", "k": "aa ha"},
    "aa ha": {"A": "aa asat", **_AFTER_AA},
    "aa asat": {"A": "aa asat", **_without(_AFTER_AA, "d")},
    "aa above": _AFTER_AA,
    "aa anusvara": _without(_AFTER_AA, "rt"),
    "aa late": _without(_AFTER_AA, "rt"),
    "karen": {"A": "karen", "q": "karen", "m": "anusvara", **_LAST},
    "dot": {"A": "dot asat", **_AA, "q": "karen", "v": "tone", **_BROKEN},
    "dot asat": {**_AA, "v": "tone", **_BROKEN},
    "tone": {"v": "tone", **_BROKEN},
    "end": {},
}
_MYANMAR_STARTS = {"C": "letter", "N": "kinzi letter", "D": "letter"}
# What the engine does in each cluster by itself, and then over the item.
_MYANMAR_WITHIN = (
    ("locl", "ccmp", "rvrn", "isol", "nukt", "akhn", "half", "rkrf", "vatu", "cjct", "haln"),
    ("rphf",),
    ("pref",),
    ("blwf", "abvf", "pstf"),
)
_MYANMAR_ACROSS = (("pres", "abvs", "blws", "psts", "clig", "rlig", "rclt", "calt", "liga"),)


def _kinds(text, table):
    others = {ZWNJ: "j", ZWJ: "J", **IGNORED}
    return [table.get(ord(character)) or others.get(character, "") for character in text]


def khmer(strike, shaper, text):
    """The glyphs of an item of Khmer, and the one that each character's cluster starts at."""
    found, numbers = [], []
    kinds = _kinds(text, _KHMER_KINDS)
    for at, (before, _) in enumerate(walked(kinds, _KHMER_STATES, _KHMER_STARTS)):
        character, kind = text[at], kinds[at]
        if before is None:
            # A vowel sign that goes to the front of the cluster in the end, and the rest of it.
            first, rest = [], [Shown(CIRCLE, at)] if kind in _KHMER_SIGNS else []
            found.append((first, rest))
            split = below = False
        numbers.append(len(found) - 1)
        if kind == "~" and at:
            continue
        if character in _KHMER_SPLIT and not split and before not in ("stray", "above"):
            rest.insert(0, Shown(_E, at))
        split = split or kind == "l" or character in _KHMER_SPLIT
        item = Shown(character, at, feature="cfar" if below else None)
        (first if kind == "l" and before != "stray" else rest).append(item)
        if character == _RO and not below and len(rest) > 1 and rest[-2].character == _COENG:
            # The form of ro below stands before the letter.
            rest[:] = [*rest[-2:], *rest[:-2]]
            below = True
    shown = [first + rest for first, rest in found]
    glyphs, starts = shaped(strike, shaper, shown, numbers, across=_KHMER_ENGINE.across, hides=JOINERS)
    return _wide_ends(glyphs, shown), starts


def myanmar(strike, shaper, text):
    """As ``khmer``, for Myanmar.

    With the older layout of a font, or none, every character stays where it is, without circles.
    """
    layout = shaper and shaper.substitutions
    older = layout.script == "mymr" if layout else "mym2" not in strike.face.layout_scripts
    found, numbers = [], []
    kinds = _kinds(text, _MYANMAR_KINDS)
    for at, (before, after) in enumerate(walked(kinds, _MYANMAR_STATES, _MYANMAR_STARTS)):
        kind = kinds[at]
        if before is None:
            found.append([("D", Shown(CIRCLE, at))] if kind in _MYANMAR_SIGNS and not older else [])
        numbers.append(len(found) - 1)
        if kind == "~" and at:
            continue
        # A medial ra after the vowel signs stays there.
        found[-1].append(("" if kind == "r" and after not in ("ra", "end") else kind, Shown(text[at], at)))
    shown = [[item for _, item in (cluster if older else _in_order(cluster))] for cluster in found]
    stages = (_MYANMAR_WITHIN, _MYANMAR_ACROSS) if layout else ((), ())
    return shaped(strike, shaper, shown, numbers, *stages, FORMATTING)


def hangul(strike, shaper, text):
    """As ``khmer``, for Hangul: old syllables of jamo, and tone marks, which are shown before their syllable.

    It does so with the glyphs of a font without layout too, for which there is no ``shaper``.
    """
    # A variation selector goes with the character before it, and nothing else notices it.
    kept = [at for at, character in enumerate(text) if not at or character not in VARIATION_SELECTORS]
    found, cluster_of = [], {}
    for character, source, begins, feature in hangul_clusters("".join(text[at] for at in kept)):
        if begins:
            found.append([])
        cluster_of[kept[source]] = len(found) - 1
        found[-1].append(Shown(character, kept[source], feature=feature))
    numbers = [cluster_of[at] for at in accumulate(range(len(text)), lambda last, at: at if at in cluster_of else last)]
    across = (shaper.substitutions.FEATURES,) if shaper else ()
    glyphs, starts = shaped(strike, shaper, found, numbers, across=across, wide=False)
    return _wide_ends(glyphs, found), starts


def _in_order(cluster):
    """The kinds and characters of a cluster of Myanmar in the order that they are shaped in."""
    early = [item for kind in "lr" for item in cluster if item[0] == kind]
    rest = [item for item in cluster if item[0] not in ("l", "r")]
    if [kind for kind, _ in rest[:3]] == ["N", "A", "H"]:
        # A kinzi goes after its letter with those below it.
        kinzi, rest = rest[:3], rest[3:]
        if not rest or rest[0][0] not in ("C", "N"):
            rest.insert(0, ("D", Shown(CIRCLE, kinzi[0][1].source)))
        end = 1
        while end + 1 < len(rest) and rest[end][0] == "H":
            end += 2
        rest[end:end] = kinzi
    for at in range(1, len(rest)):
        if (rest[at - 1][0], rest[at][0]) == ("b", "m"):
            first = next(start for start in range(at) if all(kind == "b" for kind, _ in rest[start:at]))
            rest.insert(first, rest.pop(at))
            break
    return early + rest


def _wide_ends(glyphs, found):
    """The glyphs, of which justified text and explicit advances widen the last one of each cluster but the last."""
    ends = {end - 1 for end in accumulate(map(len, found[:-1]))}
    for glyph in glyphs:
        glyph.kind = CHARACTER if glyph.cluster in ends else 0
    return glyphs


def shaped(strike, shaper, found, numbers, within=(), across=(), hides=(), wide=True):
    """The glyphs of clusters that are in order, and the first one of each character's, by the ``numbers`` of these.

    ``within`` has what is applied to each cluster by itself, or is a function that makes its glyphs of it.
    A zero-width space is a blank, as ``wide`` as a space or without a width.
    """
    entries, shown = [], []
    for items in found:
        cluster = []
        for item in items:
            glyph = strike.cmap.get(ord(item.character), 0)
            features = EVERY | {item.feature or "isol"}
            glyph_class = shaper.substitutions.glyph_class(glyph) if shaper else 0
            cluster.append(Entry(glyph, len(shown), features, glyph_class, (len(shown),)))
            shown.append(item)
        if callable(within):
            cluster = within(cluster)
        else:
            for stage in within:
                shaper.substitute(cluster, stage)
        entries += cluster
    for stage in across:
        shaper.substitute(entries, stage)
    divide_ligatures(entries)
    first, starts, start = {}, [], 0
    for at, entry in enumerate(entries):
        for member in entry.members:
            first.setdefault(numbers[shown[member].source], at)
    for number in numbers:
        start = first.get(number, start)
        starts.append(start)
    # Characters without a look are hidden by their glyphs, so if the font lacks one, all that it lacks are.
    hidden, blank = {strike.cmap.get(ord(character), 0) for character in hides}, strike.cmap.get(32, 0)
    glyphs = placed_glyphs(entries, "".join(item.character for item in shown), spaces=0, hidden=hidden)
    for entry, glyph in zip(entries, glyphs, strict=True):
        character = shown[entry.cluster].character
        if character == ZERO_WIDTH_SPACE:
            glyph.glyph, glyph.advances = blank, wide
        elif glyph.glyph in hidden or character in JOINERS:
            glyph.glyph = blank
    return glyphs, starts
