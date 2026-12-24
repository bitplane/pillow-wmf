"""Small fonts with the scripts that the shaping library has one engine for, the universal one, and Mandaic.

Every glyph is a box of its own height and width, so that pixels show which one was drawn and where. The geometry is
original and dedicated to the public domain under CC0 1.0. Marks above and below have no advance and lie left of
their origin.

``UNIVERSAL_SYLLABLES`` has four letters of each script, what joins the next letter, and signs of each kind. The second letter
has a form after the joiner, the third before it, and the fourth one that goes before the letter. The letters of scripts
that join have their forms. Balinese also has a letter for each feature that becomes another glyph with it, and one
glyph with the letter that comes first, and Tai Tham letters that two features change, the later one with the earlier
lookup.

``PLAIN_UNIVERSAL`` has two letters and two signs of each script, without any rules.
"""

import unicodedata
from typing import NamedTuple

from kerning_font import FONTS, font_bytes

UNIVERSAL_SYLLABLES, PLAIN_UNIVERSAL = "Pillow WMF Universal Syllables", "Pillow WMF Plain Universal"


class Script(NamedTuple):
    letters: str
    joiner: str
    # Signs with a width, those before the letter first, and what else is in the text of a script.
    others: str
    above: str
    below: str

    def alphabet(self):
        return "".join(self)


SCRIPTS = {
    "mand": Script("\u0840\u0841\u0842\u0843", "", "\u085e", "", "\u0859\u085a"),
    "nko": Script("\u07ca\u07cb\u07cc\u07cd", "", "\u07fa\u07c0\u07c1", "\u07eb\u07ec", ""),
    "mong": Script("\u1820\u1821\u1822\u1823", "", "\u1880\u180a\u180b\u180e\u1810\u1801", "\u1885\u1886", "\u18a9"),
    "phag": Script("\ua840\ua841\ua842\ua843", "", "\ua872\ua873\ua874", "", ""),
    "adlm": Script(
        "\U0001e922\U0001e923\U0001e924\U0001e925", "", "\U0001e94b\U0001e950\U0001e95e", "\U0001e944\U0001e945", ""
    ),
    "tibt": Script(
        "\u0f40\u0f41\u0f42\u0f43",
        "",
        "\u0f3f\u0f3e\u0f0b\u0f7f\u0f20\u0f02",
        "\u0f39\u0f73\u0f74\u0f7e\u0f82",
        "\u0f8d\u0f8e\u0f71\u0f72\u0f18\u0f35",
    ),
    "tglg": Script("\u1700\u1701\u1702\u1703", "", "\u1715", "\u1712", "\u1713\u1714"),
    "hano": Script("\u1720\u1721\u1722\u1723", "", "\u1734", "\u1732", "\u1733"),
    "buhd": Script("\u1740\u1741\u1742\u1743", "", "", "\u1752", "\u1753"),
    "tagb": Script("\u1760\u1761\u1762\u1763", "", "", "\u1772", "\u1773"),
    "limb": Script(
        "\u1901\u1902\u1903\u1904",
        "",
        "\u1900\u1923\u1924\u1930\u1931\u1946\u1940",
        "\u1920\u1921\u193a\u1925",
        "\u1929\u192a\u1922\u1932\u1939\u193b",
    ),
    "bugi": Script("\u1a00\u1a01\u1a02\u1a03", "", "\u1a19\u1a1a\u1a1e", "\u1a17\u1a18", ""),
    "lana": Script(
        "\u1a20\u1a21\u1a22\u1a23",
        "\u1a60",
        "\u1a55\u1a6e\u1a6f\u1a61\u1a63\u1a80\u1aa0",
        "\u1a5a\u1a62\u1a65\u1a74\u1a75\u1a58\u1a59",
        "\u1a57\u1a5b\u1a56\u1a69\u1a6a\u1a7f",
    ),
    "bali": Script(
        "\u1b13\u1b14\u1b15\u1b16",
        "\u1b44",
        "\u1b3e\u1b3f\u1b40\u1b35\u1b04\u1b50\u1b5a",
        "\u1b34\u1b36\u1b37\u1b00\u1b01\u1b03\u1b6b\u1b3c",
        "\u1b38\u1b39",
    ),
    "sund": Script(
        "\u1b8a\u1b8b\u1b8c\u1b8d",
        "\u1bab",
        "\u1ba6\u1ba7\u1baa\u1b82\u1bb0\u1cc0",
        "\u1ba4\u1ba8\u1b80\u1b81",
        "\u1ba1\u1ba2\u1ba5",
    ),
    "batk": Script(
        "\u1bc0\u1bc1\u1bc2\u1bc3", "", "\u1be7\u1bea\u1bfc", "\u1be6\u1be8\u1be9\u1bf0\u1bf1", "\u1bf2\u1bf3"
    ),
    "lepc": Script(
        "\u1c00\u1c01\u1c02\u1c03",
        "",
        "\u1c27\u1c28\u1c34\u1c35\u1c29\u1c26\u1c2a\u1c40\u1c3b",
        "\u1c2d\u1c2e\u1c36",
        "\u1c24\u1c25\u1c37\u1c2c",
    ),
    "sylo": Script("\ua807\ua808\ua809\ua80a", "\ua806", "\ua823\ua824\ua828", "\ua802\ua826\ua80b", "\ua825\ua82c"),
    "saur": Script("\ua892\ua893\ua894\ua895", "\ua8c4", "\ua8b4\ua8b5\ua8b6\ua880\ua881\ua8d0\ua8ce", "\ua8c5", ""),
    "kali": Script("\ua90a\ua90b\ua90c\ua90d", "", "\ua900\ua92f", "\ua926\ua927", "\ua92b\ua92c"),
    "rjng": Script("\ua930\ua931\ua932\ua933", "", "\ua953\ua952\ua95f", "\ua94a\ua94f\ua950", "\ua947\ua948"),
    "java": Script(
        "\ua98f\ua990\ua991\ua992",
        "\ua9c0",
        "\ua9ba\ua9bb\ua9be\ua9b4\ua9b5\ua983\ua9d0\ua9c1",
        "\ua9b3\ua9b6\ua9b7\ua980\ua981\ua982",
        "\ua9bd\ua9bf\ua9b8\ua9b9",
    ),
    "cham": Script(
        "\uaa00\uaa01\uaa02\uaa03",
        "",
        "\uaa34\uaa2f\uaa30\uaa33\uaa4d\uaa50\uaa5c",
        "\uaa35\uaa2a\uaa2b\uaa29\uaa43\uaa4c",
        "\uaa36\uaa2d\uaa32",
    ),
    "tavt": Script("\uaa80\uaa81\uaa82\uaa83", "", "\uaadb", "\uaab4\uaabf\uaac1", "\uaab0\uaab2"),
    "mtei": Script(
        "\uabc0\uabc1\uabc2\uabc3",
        "\uaaf6",
        "\uaaeb\uaaee\uaaef\uabe3\uaaf5\uabec\uabf0\uaaf0",
        "\uaaed\uabe5",
        "\uaaec\uabe8",
    ),
    "tfng": Script("\u2d30\u2d31\u2d32\u2d33", "\u2d7f", "\u2d70", "", ""),
    "khar": Script(
        "\U00010a10\U00010a11\U00010a12\U00010a13",
        "\U00010a3f",
        "\U00010a0c\U00010a50",
        "\U00010a05\U00010a0f",
        "\U00010a38\U00010a39\U00010a01\U00010a02\U00010a0d\U00010a0e",
    ),
    "brah": Script(
        "\U00011013\U00011014\U00011015\U00011016",
        "\U00011046",
        "\U00011003\U00011004\U00011052\U00011053\U00011000\U00011002\U00011066\U00011047",
        "\U00011038\U00011039\U00011001",
        "\U0001107f\U0001103c\U0001103d",
    ),
    "cakm": Script(
        "\U00011107\U00011108\U00011109\U0001110a",
        "\U00011133",
        "\U0001112c\U00011145\U00011146\U00011136\U00011140",
        "\U00011134\U0001112a\U0001112b\U00011100\U00011101\U0001112e",
        "\U00011127\U00011128",
    ),
    "gran": Script(
        "\U00011315\U00011316\U00011317\U00011318",
        "\U0001134d",
        "\U00011347\U00011348\U0001134b\U0001133e\U0001133f\U00011302\U00011303\U00011350",
        "\U00011340\U00011300\U00011301",
        "\U0001133c",
    ),
    "newa": Script(
        "\U0001140e\U0001140f\U00011410\U00011411",
        "\U00011442",
        "\U00011436\U00011460\U00011461\U00011435\U00011437\U00011445\U00011450\U00011448",
        "\U0001143e\U0001143f\U00011443\U00011444\U0001145e",
        "\U00011446\U00011438\U00011439",
    ),
}
# Each glyph's character, advance and box: left, bottom, right and top.
COMMON = {
    ".notdef": (None, 500, (50, 0, 400, 500)),
    "space": (0x20, 300, None),
    "zwnj": (0x200C, 0, None),
    "zwj": (0x200D, 0, None),
    "A": (0x41, 620, (20, 0, 560, 220)),
    "three": (0x33, 520, (40, 0, 480, 440)),
    "circle": (0x25CC, 500, (40, 100, 460, 320)),
}
JOINING = ("mand", "nko", "mong", "phag", "adlm")
# The features in the order that GDI+ applies them in, and those that it leaves out.
# fmt: off
FEATURES = (
    "locl", "ccmp", "nukt", "akhn", "rphf", "pref", "rkrf", "half", "abvf", "blwf", "vatu", "cjct", "pstf",
    "isol", "init", "medi", "fina", "pres", "abvs", "blws", "psts", "haln", "rlig", "rclt", "calt", "liga", "clig",
)
OTHERS = ("cfar", "rvrn", "ljmo", "dlig", "salt")
# fmt: on
SINGLES = [*range(0x1B05, 0x1B13), *range(0x1B17, 0x1B34)]
PAIRS = [*range(0x1A24, 0x1A55)]


def _name(character):
    return f"u{ord(character):04X}"


def _box(place, *, bottom=0):
    """A box unlike those of its neighbours, by its height and its right edge."""
    return 40, bottom, 300 + 20 * (place % 11), 200 + 40 * (place % 13)


def _signs(script, glyphs):
    for place, character in enumerate(script.others):
        glyphs[_name(character)] = ord(character), 280 + 20 * place, (40, 0, 200 + 20 * place, 700 - 60 * place)
    for place, character in enumerate(script.above):
        glyphs[_name(character)] = ord(character), 0, (-320 + 10 * place, 560, -60, 640 + 20 * place)
    for place, character in enumerate(script.below):
        glyphs[_name(character)] = ord(character), 0, (-300 + 10 * place, -160 - 20 * place, -60, -60)


def universal_syllables():
    glyphs, rules = dict(COMMON), {name: [] for name in (*FEATURES, *OTHERS)}
    bases, above, below = ["circle"], [], []

    def form(name, feature, old, box, advance):
        glyphs[name] = None, advance, box
        rules[feature].append(f"sub {old} by {name};")

    for number, (tag, script) in enumerate(SCRIPTS.items()):
        a, b, c, d = letters = [_name(letter) for letter in script.letters]
        for place, (name, letter) in enumerate(zip(letters, script.letters, strict=True)):
            glyphs[name] = ord(letter), 500 + 30 * place, _box(number + 3 * place)
        bases += letters
        _signs(script, glyphs)
        above += map(_name, script.above)
        below += map(_name, script.below)
        if joiner := script.joiner:
            joiner = _name(joiner)
            glyphs[joiner] = ord(script.joiner), 0, (-280, -280, -40, -200)
            below.append(joiner)
            form(f"{b}.below", "blwf", f"{joiner} {b}", (-420, -240, -120, -40), 0)
            below.append(f"{b}.below")
            form(f"{c}.repha", "rphf", f"{c} {joiner}", (-260, 540, -40, 740), 0)
            above.append(f"{c}.repha")
            form(f"{d}.pre", "pref", f"{joiner} {d}", (40, -120, 200, 620), 260)
            form(f"{d}.haln", "haln", f"{d} {joiner}", (40, -200, 400, 100), 540)
        if tag in JOINING:
            for place, feature in enumerate(("isol", "init", "medi", "fina")):
                for old in (a, b, d):
                    form(
                        f"{old}.{feature}",
                        feature,
                        old,
                        _box(number + 5 * place + ord(old[-1]), bottom=-20),
                        560 + 20 * place,
                    )
        else:
            first = [_name(character) for character in script.others if unicodedata.category(character)[0] == "M"]
            if first:
                form(f"{first[0]}_{a}", "pres", f"{first[0]} {a}", (40, 0, 760, 260), 800)
                form(f"{a}_{first[-1]}", "psts", f"{a} {first[-1]}", (40, 0, 780, 340), 820)
        if len(script.above) > 1:
            one, two = map(_name, script.above[:2])
            form(f"{one}_{two}", "abvs", f"{one} {two}", (-300, 700, -60, 760), 0)
            above.append(f"{one}_{two}")
        form(f"{b}_{b}", "liga", f"{b} {b}", (40, 0, 860, 160), 900)
        bases.append(f"{b}_{b}")
    glyphs["birga"] = 0x1800, 480, (40, 0, 440, 120)
    form("u1820.other", "ccmp", "u1820 u180B", (40, 0, 300, 700), 440)
    first = _name(SCRIPTS["bali"].letters[0])
    glyphs["joined"] = None, 1000, (40, 0, 960, 120)
    for code, feature in zip(SINGLES, (*FEATURES, *OTHERS), strict=False):
        name = f"u{code:04X}"
        glyphs[name] = code, 500, (40, 0, 460, 240)
        rules[feature].append(f"sub {name} {first} by joined;")
        form(f"{name}.{feature}", feature, name, (40, 360, 460, 600), 500)
    for code, one, two in zip(PAIRS, FEATURES, FEATURES[1:], strict=False):
        name = f"u{code:04X}"
        glyphs[name] = code, 500, (40, 0, 460, 240)
        for height, feature in ((360, one), (600, two)):
            form(f"{name}.{feature}", feature, name, (40, height, 460, height + 240), 500)
    lines = [f"languagesystem {tag} dflt;" for tag in ("DFLT", "latn", *SCRIPTS)]
    lines += [
        f"markClass [{' '.join(above)}] <anchor -180 540> @ABOVE;",
        f"markClass [{' '.join(below)}] <anchor -180 -40> @BELOW;",
    ]
    order = (*reversed(FEATURES), *OTHERS)
    lines += [f"feature {name} {{ {' '.join(rules[name])} }} {name};" for name in order if rules[name]]
    lines += [
        "feature mark {",
        f"    pos base [{' '.join(bases)}] <anchor 260 720> mark @ABOVE <anchor 240 -20> mark @BELOW;",
        "} mark;",
        "feature mkmk {",
        f"    pos mark [{' '.join(above)}] <anchor -180 700> mark @ABOVE;",
        "} mkmk;",
    ]
    return glyphs, "\n".join(lines) + "\n"


def plain_universal():
    glyphs = dict(COMMON)
    for number, script in enumerate(SCRIPTS.values()):
        for place, letter in enumerate(script.letters[:2]):
            glyphs[_name(letter)] = ord(letter), 500 + 30 * place, _box(number + 3 * place)
        signs = script.joiner[:1], script.others[:1], script.above[:1], script.below[:1]
        _signs(Script("", "", *signs[1:]), glyphs)
        for character in signs[0]:
            glyphs[_name(character)] = ord(character), 0, (-280, -280, -40, -200)
    return glyphs, "languagesystem DFLT dflt;\nfeature liga { sub A three by three; } liga;\n"


def universal_syllables_font_bytes():
    return font_bytes(UNIVERSAL_SYLLABLES, *universal_syllables(), unicode=0b1, pages=0b1)


def plain_universal_font_bytes():
    return font_bytes(PLAIN_UNIVERSAL, *plain_universal(), unicode=0b1, pages=0b1)


FILES = {
    "universal-syllables.ttf": universal_syllables_font_bytes,
    "plain-universal.ttf": plain_universal_font_bytes,
}


if __name__ == "__main__":
    for name, data in FILES.items():
        (FONTS / name).write_bytes(data())
        print(FONTS / name)
