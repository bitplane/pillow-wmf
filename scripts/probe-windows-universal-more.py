"""Ask Windows for more of what ``probe-windows-universal.py`` left open, in fonts that are made here and not kept.

``shapes.json.gz`` has every pair of the characters of each script. ``digits.json.gz`` has the digits of the scripts that
are apart from their letters, and those of Latin text, in fonts with all ten of them: how they are shaped, their widths
and what is drawn. ``mixed.json.gz`` has texts of both directions, drawn with widths of their own.
"""

import argparse
import random
import runpy
import tempfile
import unicodedata
from itertools import product
from pathlib import Path

import universal_font
from kerning_font import font_bytes
from windows_wmf_render import private_fonts, reference_surface

ROOT = Path(__file__).resolve().parents[1]
INDIC, SYLLABLES, WESTERN, UNIVERSAL = (
    runpy.run_path(str(Path(__file__).with_name(f"probe-windows-{name}.py")))
    for name in ("indic", "syllables", "western", "universal")
)
selected, save, units = INDIC["selected"], INDIC["save"], SYLLABLES["units"]
ZEROS = {"latn": 0x30, "mong": 0x1810, "limb": 0x1946, "sund": 0x1BB0, "lepc": 0x1C40, "saur": 0xA8D0, "kali": 0xA900}
HEBREW, ARABIC = "\u05d0\u05d1\u05d2", "\u0628\u062a\u062f"
TEN = "Pillow WMF Universal Digits"


def digits(count):
    return {
        f"digit{zero + at:04X}": (zero + at, 360 + 20 * at, (40, 0, 320 + 20 * at, 300 + 40 * at))
        for zero in ZEROS.values()
        for at in range(count)
    }


def with_digits(found, count):
    """The glyphs of a font, with the first digits of each script."""
    names, more = {value[0]: name for name, value in found.items()}, digits(count)
    unwanted = {code for code, *_ in digits(10).values()} - {code for code, *_ in more.values()}
    kept = {name: value for name, value in found.items() if value[0] not in unwanted}
    return kept | {names.get(value[0], name): value for name, value in more.items()}


def fonts():
    """Each font's glyphs and rules by its name."""
    glyphs, rules = universal_font.universal_syllables()
    plain, few = universal_font.plain_universal()
    letters = {
        f"u{ord(one):04X}": (ord(one), 400 + 30 * at, (40, 0, 300, 500)) for at, one in enumerate(HEBREW + ARABIC)
    }
    latin = "languagesystem latn dflt;\n"
    result = {
        "ten": (
            with_digits(glyphs, 10) | letters,
            rules.replace(latin, latin + "languagesystem hebr dflt;\nlanguagesystem arab dflt;\n"),
        ),
        "nine": (with_digits(glyphs, 9), rules),
        "ten without latin": (with_digits(glyphs, 10), rules.replace(latin, "")),
        "ten without rules": (with_digits(plain, 10), few),
    }
    western = {name: value for name, value in WESTERN["glyphs"]().items() if name not in ("one", "two", "three")}
    western |= {
        name: digit for (name, digit) in zip(("one", "two", "three"), list(digits(4).values())[1:4], strict=True)
    }
    western |= {name: digit for name, digit in digits(10).items() if digit[0] in (0x30, *range(0x34, 0x3A))}
    make, both = WESTERN["rules"], WESTERN["BOTH"]
    result["western"] = western, make(both)
    result["western language"] = western, make(("latn TRK ",))
    result["western default"] = western, make(both[:1])
    # Replacements for Latin letters with places for the default script alone, and the other way round.
    kern = "feature kern { pos K V -200; } kern;\n"
    liga = "feature liga { sub A B by A_B; } liga;\n"
    here, there = "{ script latn; ", "{ script DFLT; "
    systems = "".join(f"languagesystem {system};\n" for system in both)
    for name, one, two in (("replacements", here, there), ("places", there, here)):
        result[f"western {name}"] = western, systems + liga.replace("{ ", one, 1) + kern.replace("{ ", two, 1)
    return result


def digit_texts():
    found = []
    for tag, zero in ZEROS.items():
        ten = "".join(map(chr, range(zero, zero + 10)))
        script = universal_font.SCRIPTS.get(tag)
        letter = script.letters[0] if script else "A"
        found += [*ten, ten[1:4], ten, letter + ten[1], ten[1] + letter, f"{letter} {ten[1:3]} {letter}", ten[1] + "2A"]
        found += [ten[1] + "/" + ten[2], ten[1] + "." + ten[2], ten[1] + "\u0301"]
    return found + ["A 12", "12 A", "AB1", "1AB", "KV", "AB"]


def pairs(tag):
    """Every pair of the characters of a script's blocks, alone and after a letter."""
    codes = [code for first, last in UNIVERSAL["BLOCKS"][tag] for code in range(first, last + 1)]
    known = [chr(code) for code in codes if unicodedata.category(chr(code)) not in ("Cn", "Nd", "Po", "So", "Sc")]
    signs = [one for one in known if unicodedata.category(one)[0] == "M"]
    letters = [one for one in known if one not in signs]
    first = universal_font.SCRIPTS[tag].letters[0]
    found = ["".join(parts) for parts in product(known, signs)]
    return found + ["".join((first, *parts)) for parts in product(signs, signs)] + [first + one for one in letters]


def mixed_texts(chance, count):
    """Texts of scripts of both directions, a few letters each."""
    scripts = universal_font.SCRIPTS
    backward = [scripts[tag] for tag in ("mand", "nko", "adlm", "khar")]
    forward = [scripts[tag] for tag in ("tibt", "tglg", "java", "newa", "mong")]
    weighted = UNIVERSAL["weighted"]
    result = []
    for _ in range(count):
        parts = []
        for _ in range(chance.randint(2, 4)):
            kind = chance.choice("bbbhaffl ")
            if kind in "bf":
                parts.append(weighted(chance.choice(backward if kind == "b" else forward), chance, 1, 3))
            else:
                parts.append({"h": HEBREW, "a": ARABIC, "l": "A", " ": " "}[kind][: chance.randint(1, 3)])
        result.append(units("".join(parts)))
    return result


def ask_mixed(surface, uniscribe):
    chance, result = random.Random(4902), []
    for text in mixed_texts(chance, 2500):
        found = uniscribe.items(text)
        if any(isinstance(item[3], str) or 0 in item[3] for item in found):
            continue
        advances = [chance.randint(15, 60) for _ in text]
        row = [text, surface.width(text), surface.drawn(text), advances, surface.drawn(text, advances)]
        result.append(row + [[item[:3] for item in found]])
    print(f"{len(result)} mixed texts", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    asked = list(map(units, digit_texts()))
    found, shapes = {}, {}
    with tempfile.TemporaryDirectory() as folder:
        families = {}
        for place, (name, (glyphs, rules)) in enumerate(fonts().items()):
            families[name] = f"{TEN} {place}"
            data = font_bytes(families[name], glyphs, rules, unicode=1, pages=1)
            (Path(folder) / f"{place}.ttf").write_bytes(data)
        files = [ROOT / "test/fonts/universal-syllables.ttf", *sorted(Path(folder).glob("*.ttf"))]
        with private_fonts(files), reference_surface(480, 96) as native:
            for name, family in families.items():
                with selected(native, family, -1000) as (surface, uniscribe):
                    found[name] = [[text, surface.width(text), uniscribe.items(text)] for text in asked]
                with selected(native, family, -50) as (surface, _):
                    for row in found[name]:
                        row.append(surface.drawn(row[0]))
            save(output / "digits.json.gz", found)
            with selected(native, families["ten"], -50) as (surface, uniscribe):
                save(output / "mixed.json.gz", ask_mixed(surface, uniscribe))
            with selected(native, universal_font.UNIVERSAL_SYLLABLES, -1000) as (_, uniscribe):
                rows = []
                for tag in universal_font.SCRIPTS:
                    texts = list(dict.fromkeys(map(units, pairs(tag))))
                    rows.extend([text, uniscribe.items(text)] for text in texts)
                    print(f"{tag}: {len(texts)} pairs", flush=True)
            shapes["universal-syllables"] = [list(universal_font.universal_syllables()[0]), rows]
            save(output / "shapes.json.gz", shapes)


if __name__ == "__main__":
    main()
