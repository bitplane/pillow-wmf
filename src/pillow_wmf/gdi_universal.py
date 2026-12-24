"""What Uniscribe's universal engine makes of the items that GDI text has of most other scripts.

It has no rules for a script, but a kind for each character. The signs of a
cluster follow its letter in the order of ``_SIGNS``; one that cannot has a
circle to stand on. GDI+'s (``shaped_glyphs``) shares the features, but not
where clusters end, the circles nor the order of all glyphs.
"""

import unicodedata
from bisect import bisect_right
from functools import cache

from .characters import CIRCLE, FORMATTING, ZWJ, ZWNJ
from .gdi_indic import IGNORED
from .gdi_syllables import shaped
from .indic import kinds_of
from .joining import joining_type
from .shaped_glyphs import POSITIONAL, Shown

# Letters B, digits and the like D, which no virama joins, the virama and other joiners H, what a virama that kills the
# vowel for good is K, letters below others U, and symbols S. Then signs, each kind above, below, before or after the
# letter: x, s and y change the letter, m, n, o and q are medials, l, t, b, k and r vowel signs, i, v, w and z stand for
# what ends a syllable, as do f, g and h and at last e. u is what else goes after the vowel signs. # is a number that +
# joins to another, and F selects a form of the letter before it.
_KINDS = {
    "mand": (0x840, "B00-18 y19-1b"),
    "nko": (0x7C0, "B00-2a v2b-33 v3d"),
    "mong": (0x1800, "B00 B07 B0a F0b-0d F0f B20-78 D80-84 x85-86 B87-a8 ya9 Baa"),
    "phag": (0xA840, "B00-33"),
    "adlm": (0x1E900, "B00-43 x44-4a B4b"),
    "tibt": (
        0xF00,
        "B00-01 B04-06 S15-17 b18-19 S1a-1f D2a-33 S34 e35 S36 e37 S38 x39 r3e l3f B40-47 B49-6c y71 b72 t73-74 b75 t76"
        " k77 t78 k79 b7a-7d v7e b80 t81 v82-83 b84 B85 v86-87 B88-8c U8d-97 U99-bc Sbe-c5 ec6 Sc7-cc Sce-cf",
    ),
    "tglg": (0x1700, "B00-11 t12 b13-14 r15 B1f"),
    "hano": (0x1720, "B00-11 t12 b13 r14"),
    "buhd": (0x1740, "B00-11 t12 b13"),
    "tagb": (0x1760, "B00-0c B0e-10 t12 b13"),
    "limb": (
        0x1900,
        "D00 B01-1e t20-21 b22 r23-24 u25-26 t27-28 U29-2b h30-31 w32 h33-38 g39 v3a e3b",
    ),
    "tale": (0x1950, "B00-1d B20-24"),
    "bugi": (0x1A00, "B00-16 t17-18 l19 r1a t1b"),
    "lana": (
        0x1A20,
        "B00-34 m35 o36 q37 f38-3a U3b-3e H40 r41 t42 r43-44 t45-48 b49-4a t4b b4c r4d l4e-52 t53 v54-59 t5a v5b-5c w5f",
    ),
    "bali": (
        0x1B00,
        "v00-02 f03 z04 B05-33 x34 r35 t36-37 b38-3b k3c t3d l3e-41 t42-43 H44 B45-4c S61-6a s6b-73 S74-7c",
    ),
    "sund": (0x1B80, "v00 f01 z02 B03-20 q21 U22-23 t24 b25 l26 r27 t28-29 r2a H2b U2c-2d B2e-2f D3a B3b-3f"),
    "batk": (0x1BC0, "B00-25 x26 r27 t28-29 r2a-2c t2d r2e t2f f30-31 K32-33"),
    "lepc": (0x1C00, "B00-23 q24-25 r26 l27-29 r2a-2b b2c f2d-33 i34-35 e36 y37 B4d-4f"),
    "sylo": (0xA800, "B00-01 t02 B03-05 H06 B07-0a v0b B0c-22 r23-24 b25 t26 r27 b2c"),
    "saur": (0xA880, "z00-01 B02-33 q34 r35-43 H44 v45"),
    "kali": (0xA900, "B0a-25 t26-2a w2b-2d"),
    "rjng": (0xA930, "B00-16 b17-19 t1a b1b-1e f1f-21 h22 r23"),
    "java": (0xA980, "v00-01 f02 z03 B04-32 x33 r34-35 t36-37 b38-39 l3a-3b t3c o3d q3e o3f H40"),
    "cham": (
        0xAA00,
        "B00-28 v29 t2a-2c b2d t2e l2f-30 t31 b32 q33 m34 o35-36 B40-42 f43 B44-4b f4c h4d",
    ),
    "tavt": (0xAA80, "B00-2f t30 B31 t32-33 b34 B35-36 t37-38 B39-3d t3e v3f B40 v41 B42 B5b-5c"),
    "mtei": (
        0xAAE0,
        "B00-0a l0b b0c t0d l0e r0f B12 z15 H16 Be0-102 r103-104 t105 r106-107 b108 r109-10a z10c b10d",
    ),
    "tfng": (0x2D30, "B00-37 B3f H4f"),
    "khar": (0x10A00, "B00 r01 b02-03 t05 r06 r0c w0d-0e v0f B10-13 B15-17 B19-35 y38-3a H3f D40-48"),
    "brah": (
        0x11000,
        "z00 v01 z02 B03-37 t38-3b b3c-41 t42-45 H46 #52-65 t70 B71-72 t73-74 B75 +7f",
    ),
    "cakm": (0x11100, "v00-02 B03-26 b27-29 t2a-2b l2c b2d t2e-2f b30 t31-32 H33 x34 B44 r45-46 B47"),
    "gran": (
        0x11300,
        "v00-01 z02-03 B05-0c B0f-10 B13-28 B2a-30 B32-33 B35-39 y3b-3c D3d r3e-3f t40 r41-44 l47-48 l4b-4c H4d B50"
        " r57 B5d-61 r62-63 v66-6c v70-74",
    ),
    "newa": (
        0x11400,
        "B00-34 r35 l36 r37 b38-3d t3e-3f r40-41 H42 v43-44 z45 y46 D47 B48-4a e5e B5f-61",
    ),
}
# The signs of the Vedas, in texts of any of these scripts.
_VEDIC = 0x1CD0, "v00-02 u04 w05-09 v0a-0b w0c-0f v10 z11 u12-18 u1d v24 B25-26 z27 v28-29 D2a"
_OTHERS = {ZWNJ: "j", ZWJ: "J", **IGNORED, **dict.fromkeys(f"-\xa0\xd7\u2010\u2011\u2012\u2013\u2014{CIRCLE}", "D")}
_SIGNS = "xymnoqltbkruivwzfghe"
_WITH_CIRCLE = frozenset(_SIGNS + "sHKUF+")
# These keep to the character that they are shown for, though they are of more than one part, or have a letter's kind.
_WHOLE = "\u0f75"
# A vowel sign that makes another vowel of the letter before it does not join that.
_APART = frozenset(("\U00011005\U00011038", "\U0001100b\U0001103e", "\U0001100f\U00011042"))
_UNJOINED = "\u200b\u2060\ufeff\U0001e94b"
# In the order of their places.
_BEFORE = "ilm."
# What a letter with a form above, as ra has at the start of a syllable, does not go past.
_PAST = frozenset(_SIGNS.replace("x", "") + "HKJj")
_REPHA, _PREF = ("rphf",), ("pref",)
_WITHIN = (
    ("locl", "ccmp", "nukt", "akhn"),
    _REPHA,
    _PREF,
    ("rkrf", "half", "abvf", "blwf", "vatu", "cjct", "pstf"),
)
_ACROSS = (POSITIONAL, ("pres", "abvs", "blws", "psts", "haln", "rlig", "rclt", "calt", "liga", "clig", "rvrn"))
_HIDDEN = (*FORMATTING, *"\u180b\u180c\u180d\u180e\u180f")
_JOINING = frozenset(("mand", "nko ", "mong", "phag", "adlm"))


def _states():
    """The states of a cluster, most by the kind of its last character: which kinds may follow, and what state each leads to.

    A joiner J lets the same follow as before it, but no second one. "end" is of a cluster that nothing joins.
    """
    states = {
        sign: _SIGNS[place:].replace("e", "" if sign == "e" else "e") + ("HKU" if sign in "xy" else "")
        for place, sign in enumerate(_SIGNS)
    }
    states |= {"B": _SIGNS + "HKU", "S": "x", "#": "+", "+": "#", "K": "fghe", "H": "Bfghe", "F": "", "other": ""}
    table = {state: {kind: kind for kind in kinds} for state, kinds in states.items()}
    table["S"] = {"x": "S"}
    # What a letter below another has after it can join no further letter.
    table["U"] = {**table["B"], "H": "other"}
    for after in table.values():
        if "x" in after:
            after["s"] = after["x"]
    for state, after in table.items():
        if state != "K":
            after["="] = state
        if state != "other":
            after["F"] = "F"
    table["H="] = {**table["H"], "H": "H", "=": "H="}
    table["H"]["="] = "H="
    joined = {f"{state} joined": {**after, "j": "end"} for state, after in table.items()}
    for state, after in table.items():
        after |= {"J": f"{state} joined", "j": "end"}
    return {**table, **joined, "end": {}}


_STATES = _states()
_STARTS = {"B": "B", "D": "B", "S": "S", "#": "#", "J": "end", "j": "end"}


@cache
def _table(tag):
    return {base + place: kind for base, spec in (_VEDIC, _KINDS[tag]) for place, kind in kinds_of(spec).items()}


def _kind(character, table):
    """The kind of a character; "" for one that stands alone."""
    if character in _OTHERS or ord(character) in table:
        return _OTHERS.get(character) or table[ord(character)]
    if "\u0300" <= character < "\u0370":
        return "r"
    return "D" if unicodedata.category(character) == "Nd" else ""


def _clusters(text, table):
    """The characters of each cluster with their kinds, and the number of the cluster that each character is in."""
    found, numbers, state = [], [], None
    for at, character in enumerate(text):
        kind = _kind(character, table)
        if kind != "~" or not state:
            after = _STATES[state].get(kind) if state else None
            if after is None or text[at - 1 : at + 1] in _APART:
                circle = kind in _WITH_CIRCLE
                found.append([(Shown(CIRCLE, at), "D")] if circle else [])
                after = "end" if circle else _STARTS.get(kind, "other")
            parts = [character]
            if kind in _SIGNS and kind and character not in _WHOLE:
                parts = unicodedata.normalize("NFD", character)
            shown = [(Shown(part, at), _kind(part, table)) for part in parts]
            state = after if len(parts) == 1 or after == "end" else shown[-1][1]
            found[-1] += shown
        numbers.append(len(found) - 1)
    return found, numbers


def _forms(items, backward):
    """The characters, each letter with the feature of the form that it has beside its neighbours. A circle joins none."""
    forms, last = [], None
    for at, item in enumerate(items):
        character = item.character
        kind = "U" if character in _UNJOINED else joining_type(character)
        if kind == "L" and not backward:
            # The superfixed ra of Phags-pa joins what is left of it, in either direction.
            kind = "R"
        forms.append(None)
        if kind == "T":
            continue
        joined = last is not None and kind in ("D", "R", "C")
        if kind in ("D", "R", "L"):
            forms[at] = "fina" if joined else "isol"
        if joined and forms[last]:
            forms[last] = {"isol": "init", "fina": "medi"}[forms[last]]
        last = at if kind in ("D", "L", "C") else None
    return [item._replace(feature=form) for item, form in zip(items, forms, strict=True)]


def _ordered(entries, kinds, above, before):
    """The glyphs of a cluster in the order that they are shown in.

    The first letter with a form ``above`` goes to the end of the letters. Signs and medials before the letter, and the
    first letter with a form ``before`` it, go to the front, or after the last virama before them.
    """
    entries = list(entries)

    def kind(entry):
        return kinds[entry.members[0]] if len(entry.members) == 1 else ""

    at = next((at for at, entry in enumerate(entries) if entry.members in above), None)
    if at is not None:
        first = next((place for place in range(at + 1, len(entries)) if kind(entries[place]) not in ("J", "j")), at)
        end = next((place for place in range(first, len(entries)) if kind(entries[place]) in _PAST), len(entries))
        if first > at:
            entries.insert(max(end, at + 1) - 1, entries.pop(at))
    pre = next((entry for entry in entries if entry.members in before), None)
    start, at, ranks = 0, 0, []
    while at < len(entries):
        end = at + 1
        rank = _BEFORE.find("." if entries[at] is pre else kind(entries[at]) or "-")
        if kind(entries[at]) == "H":
            start, ranks = end, []
        elif rank >= 0:
            while end < len(entries) and kind(entries[end]) == "=":
                end += 1
            place = bisect_right(ranks, rank)
            if start + place < at:
                moved = entries[at:end]
                del entries[at:end]
                entries[start + place : start + place] = moved
            ranks[place:place] = [rank] * (end - at)
        at = end
    return entries


def universal(strike, shaper, units, tag, backward):
    """The glyphs of an item of the script called ``tag``, and the one that each UTF-16 unit's cluster starts at.

    It does so with the glyphs of a font without layout too, for which there is no ``shaper``.
    """
    text = units.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    found, numbers = _clusters(text, _table(tag.strip()))
    kinds = [kind for cluster in found for _, kind in cluster]
    shown = [[item for item, _ in cluster] for cluster in found]
    if tag in _JOINING:
        formed = iter(_forms([item for cluster in shown for item in cluster], backward))
        shown = [[next(formed) for _ in cluster] for cluster in shown]

    def within(cluster):
        above = before = frozenset()
        for stage in _WITHIN if shaper else ():
            known = {entry.members for entry in cluster}
            shaper.substitute(cluster, stage)
            made = {entry.members for entry in cluster} - known
            if stage == _REPHA:
                above = made
            elif stage == _PREF:
                before = made
        return _ordered(cluster, kinds, above, before)

    glyphs, starts = shaped(strike, shaper, shown, numbers, within, _ACROSS if shaper else (), _HIDDEN)
    return glyphs, [starts[at] for at, character in enumerate(text) for _ in range(1 + (character > "\uffff"))]
