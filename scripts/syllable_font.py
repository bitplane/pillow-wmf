"""Small fonts with Khmer, Myanmar and Sinhala, for the engines that GDI shapes them with, and with other scripts.

Every glyph is a box of its own height and width, so that pixels show which one was drawn and where. The geometry is
original and dedicated to the public domain under CC0 1.0. Marks above and below have no advance and lie left of
their origin.

``SYLLABLES`` has a sign of each kind that a syllable of the three scripts can have, Myanmar under ``mym2``. In
``OLD_MYANMAR`` the layout is under ``mymr``, the older script of Myanmar, and in ``BOTH_MYANMAR`` under both, the
newer without stacked letters. The first two also have a letter for each feature that becomes another glyph with it,
and one glyph with the letter that comes first in the alphabet, and letters that two features change, the later one
with the earlier lookup.

``OTHER_SCRIPTS`` has two letters and a sign of many scripts, which become a ligature if the script is shaped at all,
and Khmer, Myanmar and Hangul without any rules.
"""

from kerning_font import FONTS, font_bytes

SYLLABLES, OTHER_SCRIPTS = "Pillow WMF Syllables", "Pillow WMF Other Scripts"
OLD_MYANMAR, BOTH_MYANMAR = "Pillow WMF Old Myanmar", "Pillow WMF Both Myanmar"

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
KHMER = {
    "ka": (0x1780, 600, (40, 0, 560, 500)),
    "da": (0x178A, 560, (40, 0, 520, 400)),
    "ro": (0x179A, 480, (40, 0, 440, 300)),
    "qi": (0x17A5, 640, (40, 0, 600, 600)),
    "coeng": (0x17D2, 0, (-280, -280, -40, -40)),
    "ka.below": (None, 0, (-520, -300, -120, -60)),
    "da.post": (None, 300, (0, -200, 260, 300)),
    "ro.pre": (None, 260, (40, -300, 260, 400)),
    "e": (0x17C1, 300, (40, 0, 260, 700)),
    "oe": (0x17BE, 320, (40, 0, 280, 260)),
    "aa": (0x17B6, 280, (40, 0, 260, 440)),
    "i": (0x17B7, 0, (-280, 560, -40, 800)),
    "u": (0x17BB, 0, (-300, -300, -60, -60)),
    "au": (0x17C5, 340, (40, 0, 300, 560)),
    "nikahit": (0x17C6, 0, (-300, 560, -60, 800)),
    "reahmuk": (0x17C7, 300, (40, 100, 260, 340)),
    "triisap": (0x17CA, 0, (-320, 560, -60, 800)),
    "robat": (0x17CC, 0, (-260, 540, -20, 780)),
    "one": (0x17E1, 500, (40, 0, 460, 240)),
    "e_ka": (None, 900, (40, 0, 860, 240)),
    "ka_aa": (None, 900, (40, 0, 860, 340)),
}
MYANMAR = {
    "mka": (0x1000, 600, (40, 0, 560, 450)),
    "mnga": (0x1004, 560, (40, 0, 520, 350)),
    "mra": (0x101B, 480, (40, 0, 440, 550)),
    "mu": (0x1025, 640, (40, 0, 600, 250)),
    "virama": (0x1039, 0, (-280, -280, -40, -40)),
    "mka.below": (None, 0, (-520, -300, -120, -60)),
    "asat": (0x103A, 0, (-280, 560, -40, 800)),
    "kinzi": (None, 0, (-320, 560, -60, 800)),
    "medya": (0x103B, 260, (0, -200, 220, 300)),
    "medra": (0x103C, 260, (40, -300, 260, 600)),
    "medwa": (0x103D, 0, (-300, -300, -60, -60)),
    "medha": (0x103E, 0, (-340, -300, -100, -60)),
    "me": (0x1031, 300, (40, 0, 260, 400)),
    "maa": (0x102C, 280, (40, 0, 260, 500)),
    "mi": (0x102D, 0, (-300, 540, -60, 780)),
    "mu.sign": (0x102F, 0, (-260, -280, -20, -40)),
    "mai": (0x1032, 0, (-320, 540, -80, 780)),
    "mam": (0x1036, 0, (-340, 560, -100, 800)),
    "mdot": (0x1037, 0, (-240, -300, 0, -60)),
    "mvisarga": (0x1038, 280, (40, 100, 260, 340)),
    "mone": (0x1041, 500, (40, 0, 460, 700)),
    "me_mka": (None, 900, (40, 0, 860, 240)),
    "medra_mka": (None, 860, (40, 0, 820, 650)),
}
SINHALA = {
    "sika": (0xD9A, 600, (40, 0, 560, 480)),
    "sira": (0xDBB, 480, (40, 0, 440, 600)),
    "lakuna": (0xDCA, 0, (-300, 540, -60, 780)),
    "aela": (0xDCF, 280, (40, 0, 260, 360)),
    "ispilla": (0xDD2, 0, (-280, 560, -40, 800)),
    "papilla": (0xDD4, 0, (-300, -300, -60, -60)),
    "kombuva": (0xDD9, 300, (40, 0, 260, 700)),
    "kombuva_aela": (0xDDC, 560, (40, 0, 520, 220)),
    "gayanukitta": (0xDDF, 320, (40, 0, 280, 300)),
    "sianusvara": (0xD82, 300, (40, 100, 260, 340)),
    "sivisarga": (0xD83, 300, (40, 100, 260, 600)),
}
KHMER_RULES = {
    "pref": "sub coeng ro by ro.pre;",
    "blwf": "sub coeng ka by ka.below;",
    "pstf": "sub coeng da by da.post;",
    "pres": "sub e ka by e_ka;",
    "psts": "sub ka aa by ka_aa;",
}
MYANMAR_RULES = {
    "rphf": "sub mnga asat virama by kinzi;",
    "blwf": "sub virama mka by mka.below;",
    "pres": "sub me mka by me_mka; sub medra mka by medra_mka;",
}
MARKS = """
markClass [i nikahit triisap robat] <anchor -160 540> @KHMER_ABOVE;
markClass [u ka.below] <anchor -180 -40> @KHMER_BELOW;
markClass [asat kinzi mi mai mam] <anchor -180 540> @MYANMAR_ABOVE;
markClass [medwa medha mu.sign mdot mka.below] <anchor -180 -40> @MYANMAR_BELOW;
markClass [ispilla lakuna] <anchor -160 540> @SINHALA_ABOVE;
markClass [papilla] <anchor -180 -40> @SINHALA_BELOW;
"""
KHMER_POSITIONS = {
    "abvm": "pos base [ka da ro qi circle] <anchor 300 520> mark @KHMER_ABOVE;",
    "blwm": "pos base [ka da ro qi circle] <anchor 280 -20> mark @KHMER_BELOW;",
    "mkmk": "pos mark [i nikahit triisap] <anchor -160 700> mark @KHMER_ABOVE;",
}
MYANMAR_POSITIONS = {
    "abvm": "pos base [mka mnga mra mu circle] <anchor 300 520> mark @MYANMAR_ABOVE;",
    "blwm": "pos base [mka mnga mra mu circle] <anchor 280 -20> mark @MYANMAR_BELOW;",
}
SINHALA_POSITIONS = {
    "abvm": "pos base [sika sira circle] <anchor 300 520> mark @SINHALA_ABOVE;",
    "blwm": "pos base [sika sira circle] <anchor 280 -20> mark @SINHALA_BELOW;",
}
# The features in the order that the engine of GDI+ has for them, and those that it leaves out.
# fmt: off
SHAPED = (
    "locl", "ccmp", "rphf", "pref", "blwf", "abvf", "pstf", "cfar", "pres", "abvs", "blws", "psts", "clig",
    "rlig", "rclt", "calt", "liga",
)
OTHERS = (
    "nukt", "akhn", "rkrf", "half", "vatu", "cjct", "haln", "init", "isol", "fina", "medi", "rvrn", "salt",
)
# fmt: on
STAGES = {
    "khmr": [*range(0x1781, 0x178A), *range(0x178B, 0x179A), *range(0x179B, 0x17A3)],
    "mym2": [*range(0x1001, 0x1004), *range(0x1005, 0x101B), *range(0x101C, 0x1022), 0x105A, 0x105B],
}
SPARE = {"khmr": [*range(0x17A6, 0x17B4)], "mym2": [0x1023, 0x1024, *range(0x1026, 0x102B), *range(0x1075, 0x107B)]}


def staged(tag, first):
    """Glyphs and rules for a letter for each feature, and for one that two features after each other change."""
    glyphs, rules = {}, {}
    letters, spare = list(STAGES[tag]), list(SPARE[tag])

    def letter(name, code, new):
        glyphs[name] = code, 500, (40, 0, 460, 240)
        glyphs[f"{name}.{new}"] = None, 500, (40, 360, 460, 600)

    glyphs[f"{tag}.joined"] = None, 1000, (40, 0, 960, 120)
    for feature in SHAPED:
        name = f"{tag}.{feature}"
        letter(name, letters.pop(0), "new")
        rules[feature] = [f"sub {name} {first} by {tag}.joined;", f"sub {name} by {name}.new;"]
    for feature in OTHERS:
        name = f"{tag}.{feature}"
        letter(name, spare.pop(0), "new")
        rules[feature] = [f"sub {name} by {name}.new;"]
    for one, two in zip(SHAPED, SHAPED[1:], strict=False):
        if not letters:
            break
        name = f"{tag}.{one}_{two}"
        letter(name, letters.pop(0), one)
        glyphs[f"{name}.{two}"] = None, 500, (40, 600, 460, 840)
        for feature in (one, two):
            rules[feature].append(f"sub {name} by {name}.{feature};")
    return glyphs, {feature: " ".join(found) for feature, found in rules.items()}


def _features(scripts):
    """Feature code of rules by feature for each script. A later feature of the engine has the earlier lookups."""
    names = dict.fromkeys(name for rules in scripts for name in rules[1])
    order = [*(name for name in reversed(SHAPED) if name in names), *(name for name in names if name not in SHAPED)]
    lines = [f"languagesystem {tag} dflt;" for tag in ("DFLT", *(tag for tag, _ in scripts))]
    for name in order:
        parts = "".join(f"    script {tag}; {rules[name]}\n" for tag, rules in scripts if name in rules)
        lines.append(f"feature {name} {{\n{parts}}} {name};")
    return "\n".join(lines) + "\n"


def _merged(*rules):
    found = {}
    for one in rules:
        for name, rule in one.items():
            found[name] = f"{found[name]} {rule}" if name in found else rule
    return found


def _marks(*names):
    return "\n".join(line for line in MARKS.split("\n") if any(f"@{name}" in line for name in names)) + "\n"


def _with(marks, features):
    """Classes of marks come after the language systems."""
    systems = [line for line in features.split("\n") if line.startswith("languagesystem")]
    rest = [line for line in features.split("\n") if not line.startswith("languagesystem")]
    return "\n".join([*systems, marks, *rest])


def syllables():
    khmer, khmer_rules = staged("khmr", "ka")
    myanmar, myanmar_rules = staged("mym2", "mka")
    scripts = (
        ("khmr", _merged(KHMER_RULES, khmer_rules, KHMER_POSITIONS)),
        ("mym2", _merged(MYANMAR_RULES, myanmar_rules, MYANMAR_POSITIONS)),
        ("sinh", SINHALA_POSITIONS),
    )
    return COMMON | KHMER | MYANMAR | SINHALA | khmer | myanmar, _with(MARKS, _features(scripts))


def old_myanmar():
    glyphs, rules = staged("mym2", "mka")
    features = _features((("mymr", _merged(MYANMAR_RULES, rules, MYANMAR_POSITIONS)),))
    return COMMON | MYANMAR | glyphs, _with(_marks("MYANMAR"), features)


def both_myanmar():
    newer = {name: rule for name, rule in MYANMAR_RULES.items() if name != "blwf"}
    features = _features(
        (("mym2", newer | MYANMAR_POSITIONS), ("mymr", {"blwf": MYANMAR_RULES["blwf"]} | MYANMAR_POSITIONS))
    )
    return COMMON | MYANMAR, _with(_marks("MYANMAR"), features)


# Two letters of a script, and a vowel sign before the letter if the script has one, or else another sign.
SCRIPTS = {
    "latn": (0x61, 0x62, 0x301),
    "grek": (0x3B1, 0x3B2, None),
    "cyrl": (0x430, 0x431, None),
    "armn": (0x561, 0x562, None),
    "samr": (0x800, 0x801, 0x816),
    "mand": (0x840, 0x841, 0x859),
    "nko ": (0x7CA, 0x7CB, 0x7EB),
    "tibt": (0xF40, 0xF41, 0xF72),
    "geor": (0x10D0, 0x10D1, None),
    "ethi": (0x1200, 0x1201, 0x135F),
    "cher": (0x13A0, 0x13A1, None),
    "cans": (0x1401, 0x1402, None),
    "ogam": (0x1681, 0x1682, None),
    "runr": (0x16A0, 0x16A1, None),
    "tglg": (0x1703, 0x1704, 0x1712),
    "hano": (0x1723, 0x1724, 0x1732),
    "buhd": (0x1743, 0x1744, 0x1752),
    "tagb": (0x1763, 0x1764, 0x1772),
    "mong": (0x1820, 0x1821, None),
    "limb": (0x1901, 0x1902, 0x1920),
    "tale": (0x1950, 0x1951, None),
    "talu": (0x1980, 0x1981, 0x19B5),
    "bugi": (0x1A00, 0x1A01, 0x1A19),
    "lana": (0x1A20, 0x1A21, 0x1A6E),
    "bali": (0x1B13, 0x1B14, 0x1B3E),
    "sund": (0x1B83, 0x1B84, 0x1BA6),
    "batk": (0x1BC0, 0x1BC1, 0x1BE7),
    "lepc": (0x1C00, 0x1C01, 0x1C27),
    "olck": (0x1C5A, 0x1C5B, None),
    "glag": (0x2C00, 0x2C01, None),
    "copt": (0x2C80, 0x2C81, None),
    "tfng": (0x2D30, 0x2D31, 0x2D7F),
    "kana": (0x30A2, 0x30A4, None),
    "bopo": (0x3105, 0x3106, None),
    "hani": (0x4E00, 0x4E01, None),
    "yi  ": (0xA000, 0xA001, None),
    "lisu": (0xA4D0, 0xA4D1, None),
    "vai ": (0xA500, 0xA501, None),
    "bamu": (0xA6A0, 0xA6A1, 0xA6F0),
    "sylo": (0xA807, 0xA808, 0xA823),
    "phag": (0xA840, 0xA841, None),
    "saur": (0xA892, 0xA893, 0xA8B5),
    "kali": (0xA90A, 0xA90B, 0xA926),
    "rjng": (0xA930, 0xA931, 0xA947),
    "java": (0xA98F, 0xA990, 0xA9BA),
    "cham": (0xAA00, 0xAA01, 0xAA2F),
    "tavt": (0xAA80, 0xAA81, 0xAAB0),
    "mtei": (0xABC0, 0xABC1, 0xABE3),
    "khar": (0x10A10, 0x10A11, 0x10A01),
    "brah": (0x11013, 0x11014, 0x11038),
    "cakm": (0x11107, 0x11108, 0x1112C),
    "gran": (0x11315, 0x11316, 0x11347),
    "newa": (0x1140E, 0x1140F, 0x11436),
    "adlm": (0x1E922, 0x1E923, 0x1E944),
}


def other_scripts():
    glyphs = COMMON | {
        name: glyph for name, glyph in (KHMER | MYANMAR).items() if glyph[0] is not None
    }  # without rules for these two, nor for the Hangul below
    for place, character in enumerate("\u1100\u1161\u1113\u1176\uac00\u302e"):
        glyphs[f"u{ord(character):04X}"] = ord(character), 510 + 10 * place, (40, 0, 460, 600 - 40 * place)
    lines, joined, forms = ["languagesystem DFLT dflt;"], [], {"init": [], "medi": [], "fina": []}
    for tag, (one, two, sign) in SCRIPTS.items():
        a, b = f"u{one:04X}", f"u{two:04X}"
        glyphs[a] = one, 500, (40, 0, 460, 600)
        glyphs[b] = two, 600, (40, 0, 560, 400)
        glyphs[f"{a}_{b}"] = None, 900, (40, 0, 860, 240)
        if sign is not None:
            glyphs[f"u{sign:04X}"] = sign, 300, (40, 0, 260, 700)
        lines.append(f"languagesystem {tag.strip()} dflt;")
        joined.append(f"    script {tag.strip()}; sub {a} {b} by {a}_{b};\n")
        for number, name in enumerate(forms):
            glyphs[f"{b}.{name}"] = None, 700 + 50 * number, (40, 0, 560, 240)
            forms[name].append(f"    script {tag.strip()}; sub {b} by {b}.{name};\n")
    lines += [f"feature {name} {{\n{''.join(joined)}}} {name};" for name in ("ccmp", "rlig", "calt", "liga", "pres")]
    lines += [f"feature {name} {{\n{''.join(rules)}}} {name};" for name, rules in forms.items()]
    return glyphs, "\n".join(lines) + "\n"


def syllables_font_bytes():
    glyphs, features = syllables()
    return font_bytes(SYLLABLES, glyphs, features, more_unicode=1 << 9 | 1 << 10 | 1 << 16, unicode=0b1, pages=0b1)


def old_myanmar_font_bytes():
    return font_bytes(OLD_MYANMAR, *old_myanmar(), more_unicode=1 << 10, unicode=0b1, pages=0b1)


def both_myanmar_font_bytes():
    return font_bytes(BOTH_MYANMAR, *both_myanmar(), more_unicode=1 << 10, unicode=0b1, pages=0b1)


def other_scripts_font_bytes():
    return font_bytes(OTHER_SCRIPTS, *other_scripts(), more_unicode=1 << 10 | 1 << 16, unicode=0b1, pages=0b1)


FILES = {
    "syllables.ttf": syllables_font_bytes,
    "old-myanmar.ttf": old_myanmar_font_bytes,
    "both-myanmar.ttf": both_myanmar_font_bytes,
    "other-scripts.ttf": other_scripts_font_bytes,
}


if __name__ == "__main__":
    for name, data in FILES.items():
        (FONTS / name).write_bytes(data())
        print(FONTS / name)
