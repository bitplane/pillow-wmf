"""What Uniscribe's engines for Khmer, Myanmar and Hangul make of the items that GDI text has of them.

Those for Khmer and Hangul are GDI+'s (``khmer``, ``hangul``). GDI+'s engine for
Myanmar (``shaped_glyphs``) shares the features, but not where clusters end, what
gets a dotted circle nor the order of all glyphs. A character joins the cluster before
it as long as the tables of states below allow it. Text without a letter to
stand on has a circle.
"""

from itertools import accumulate

from .characters import (
    CIRCLE,
    FORMATTING,
    JOINERS,
    VARIATION_SELECTORS,
    ZERO_WIDTH_SPACE,
    ZWJ,
    ZWNJ,
)
from .gdi_indic import IGNORED, placed_glyphs
from .hangul import clusters as hangul_clusters
from .indic import kinds_of, walked
from .khmer import clusters as khmer_clusters
from .opentype import Entry
from .scripts import KHMER
from .shaped_glyphs import ENGINES, EVERY, Shown
from .shaping import divide_ligatures
from .uniscribe import CHARACTER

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
# The states as for Khmer in ``khmer``. The signs stand in this order, but anything after a vowel sign after the letter
# may begin anew.
_AA = {"a": "aa", "g": "aa"}
_BROKEN = {"J": "end", "j": "end"}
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
    found, numbers = _found(khmer_clusters, text)
    glyphs, starts = shaped(strike, shaper, found, numbers, across=ENGINES[KHMER].across, hides=JOINERS)
    return _wide_ends(glyphs, found), starts


def _found(clusters, text):
    """What an engine that is GDI+'s as well makes of a text, by its clusters, and the number of each character's.

    A variation selector goes with the character before it, and nothing else notices it.
    """
    kept = [at for at, character in enumerate(text) if not at or character not in VARIATION_SELECTORS]
    found, cluster_of = [], {}
    for character, source, begins, feature in clusters("".join(text[at] for at in kept)):
        if begins:
            found.append([])
        cluster_of[kept[source]] = len(found) - 1
        found[-1].append(Shown(character, kept[source], feature=feature))
    return found, [
        cluster_of[at] for at in accumulate(range(len(text)), lambda last, at: at if at in cluster_of else last)
    ]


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
    found, numbers = _found(hangul_clusters, text)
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
