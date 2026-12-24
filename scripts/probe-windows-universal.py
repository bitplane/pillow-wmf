"""Ask Uniscribe how it shapes the scripts of its universal engine, and Mandaic, in fonts of our own.

The output has the form of ``probe-windows-syllables.py``'s: ``shapes.json.gz`` for glyphs and places in units of the
font, ``ink.json.gz`` for what ExtTextOutW draws, and ``extents.json.gz`` for the widths of texts in a font without
rules for these scripts, and of texts with letters that a font with rules lacks. ``probe-windows-western.py`` asks
what a font's rules do to Latin letters in the same run.
"""

import argparse
import random
import runpy
import traceback
from itertools import product
from pathlib import Path

import universal_font
from windows_wmf_render import private_fonts, reference_surface

ROOT = Path(__file__).resolve().parents[1]
INDIC, SYLLABLES, WESTERN = (
    runpy.run_path(str(Path(__file__).with_name(f"probe-windows-{name}.py")))
    for name in ("indic", "syllables", "western")
)
COMMON, ELSEWHERE = SYLLABLES["COMMON"], SYLLABLES["ELSEWHERE"]
units = SYLLABLES["units"]
# The blocks of each script, first and last code point.
BLOCKS = {
    "mand": ((0x840, 0x85F),),
    "nko": ((0x7C0, 0x7FF),),
    "mong": ((0x1800, 0x18AF), (0x11660, 0x1166C)),
    "phag": ((0xA840, 0xA877),),
    "adlm": ((0x1E900, 0x1E95F),),
    "tibt": ((0xF00, 0xFFF),),
    "tglg": ((0x1700, 0x171F),),
    "hano": ((0x1720, 0x173F),),
    "buhd": ((0x1740, 0x175F),),
    "tagb": ((0x1760, 0x177F),),
    "limb": ((0x1900, 0x194F),),
    "bugi": ((0x1A00, 0x1A1F),),
    "lana": ((0x1A20, 0x1AAF),),
    "bali": ((0x1B00, 0x1B7F),),
    "sund": ((0x1B80, 0x1BBF), (0x1CC0, 0x1CCF)),
    "batk": ((0x1BC0, 0x1BFF),),
    "lepc": ((0x1C00, 0x1C4F),),
    "sylo": ((0xA800, 0xA82F),),
    "saur": ((0xA880, 0xA8DF),),
    "kali": ((0xA900, 0xA92F),),
    "rjng": ((0xA930, 0xA95F),),
    "java": ((0xA980, 0xA9DF),),
    "cham": ((0xAA00, 0xAA5F),),
    "tavt": ((0xAA80, 0xAADF),),
    "mtei": ((0xAAE0, 0xAAFF), (0xABC0, 0xABFF)),
    "tfng": ((0x2D30, 0x2D7F),),
    "khar": ((0x10A00, 0x10A5F),),
    "brah": ((0x11000, 0x1107F),),
    "cakm": ((0x11100, 0x1114F),),
    "gran": ((0x11300, 0x1137F),),
    "newa": ((0x11400, 0x1147F),),
}


def weighted(script, chance, shortest, longest):
    """A random text: letters and what joins them more often than the rest."""
    signs = script.others + script.above + script.below
    alphabet = script.letters + script.joiner + signs + COMMON
    weights = [4] * len(script.letters) + [9] * len(script.joiner) + [3] * len(signs) + [1] * len(COMMON)
    return "".join(chance.choices(alphabet, weights, k=chance.randint(shortest, longest)))


def texts(tag, script):
    """What to ask of a script."""
    chance = random.Random(f"490 {tag}")
    alphabet = script.alphabet() + COMMON
    found = dict.fromkeys(map("".join, (parts for length in (1, 2) for parts in product(alphabet, repeat=length))))
    found.update(dict.fromkeys(weighted(script, chance, 3, 4) for _ in range(2500)))
    found.update(dict.fromkeys(weighted(script, chance, 5, 9) for _ in range(2500)))
    found.update(dict.fromkeys("\u202e" + weighted(script, chance, 2, 5) for _ in range(60)))
    # Every character of the blocks beside a letter, what joins it, and a sign of each place.
    signs = script.others[:2] + script.above[:2] + script.below[:2]
    letter, beside = script.letters[0], dict.fromkeys(script.letters[1] + script.joiner + signs + "\u25cc\u200c\u200d")
    blocks = [code for first, last in BLOCKS[tag] for code in range(first, last + 1)]
    for code in (*blocks, *ELSEWHERE, *(range(0x1CD0, 0x1D00) if tag == "gran" else ())):
        one = chr(code)
        found.update(dict.fromkeys((one, one + one, letter + one, letter + one + one, letter + one + letter)))
        for other in beside:
            found.update(dict.fromkeys((one + other, letter + one + other, letter + other + one)))
        for sign in signs:
            found[letter + sign + one + sign] = None
        if script.joiner:
            found[letter + script.joiner + one + script.joiner + letter] = None
    return list(found)


def staged():
    """Letters that a feature changes, by themselves and beside others and what joins them."""
    contexts = "{0}", "{0}{1}", "{0}{2}{1}", "{1}{2}{0}", "{1}{0}{1}", "{0}{3}", "{0}{4}", "{0}{2}", "{0}{0}"
    contexts += "{1}{2}{0}{2}{1}", "{0}\u200d{1}", "{0}\u200c{1}", "{1}{4}{0}"
    result = []
    for tag, codes in ("bali", universal_font.SINGLES), ("lana", universal_font.PAIRS):
        script = universal_font.SCRIPTS[tag]
        others = script.letters[0], script.joiner, script.others[0], script.above[0]
        result += [context.format(chr(code), *others) for code in codes for context in contexts]
    return result


def mixed():
    chance = random.Random(490)
    scripts = list(universal_font.SCRIPTS.values())
    result = []
    for _ in range(3000):
        pair = chance.sample(scripts, 2)
        result.append("".join(weighted(chance.choice(pair), chance, 1, 3) for _ in range(chance.randint(2, 3))))
    return result


def inks(surface, uniscribe, script, chance, count=70):
    """What random texts draw as they stand, with explicit advances and with wider spaces."""
    result = []
    for number in range(count):
        text = units(weighted(script, chance, 2, 7))
        # What the font lacks would have the pixels of a font of Windows' own.
        if any(isinstance(item[3], str) or 0 in item[3] for item in uniscribe.items(text)):
            continue
        advances = [chance.randint(15, 45) for _ in text]
        extra = 7 * text.count(" ") + 1 if number % 3 == 0 and " " in text else 0
        row = [text, surface.width(text), surface.drawn(text), advances, surface.drawn(text, advances)]
        result.append(row + ([extra, surface.drawn(text, None, extra)] if extra else []))
    return result


def lacking(script, plain):
    """Texts of what ``PLAIN_UNIVERSAL`` has of a script, or with a letter that the other font lacks."""
    if plain:
        few = [*script.letters[:2], *(part[:1] for part in script[1:] if part)]
    else:
        few = [script.letters[0], chr(ord(script.letters[-1]) + 3), *(part[:1] for part in script[1:3] if part)]
    few += ["A", " "]
    found = [parts for length in (1, 2) for parts in product(few, repeat=length)]
    found += [(few[0], one, few[0]) for one in few] + [(few[0], one, few[1]) for one in few]
    return list(dict.fromkeys(units("".join(parts)) for parts in found))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    selected, save = INDIC["selected"], INDIC["save"]
    shapes, drawn, widths = {}, {}, {}
    files = [ROOT / "test/fonts" / name for name in universal_font.FILES]
    fonts = (
        ("universal-syllables", universal_font.UNIVERSAL_SYLLABLES, universal_font.universal_syllables()[0]),
        ("plain-universal", universal_font.PLAIN_UNIVERSAL, universal_font.plain_universal()[0]),
    )
    with private_fonts(files), reference_surface(480, 96) as native:
        name, family, glyphs = fonts[0]
        with selected(native, family, -1000) as (_, uniscribe):
            shapes[name] = list(glyphs), []
            asked = {tag: texts(tag, script) for tag, script in universal_font.SCRIPTS.items()}
            asked |= {"staged": staged(), "mixed": mixed()}
            for tag, found in asked.items():
                shapes[name][1].extend([text, uniscribe.items(text)] for text in map(units, found))
                print(f"{tag}: {len(found)} texts", flush=True)
        for name, family, glyphs in fonts:
            with selected(native, family, -1000) as (surface, uniscribe):
                plain, widths[name] = name == "plain-universal", {}
                rows = shapes.setdefault(f"{name} lacking", [list(glyphs), []])[1]
                for tag, script in universal_font.SCRIPTS.items():
                    found = lacking(script, plain)
                    widths[name][tag] = [[text, surface.width(text)] for text in found]
                    rows.extend([text, uniscribe.items(text)] for text in found)
        save(output / "shapes.json.gz", shapes)
        save(output / "extents.json.gz", widths)
        chance = random.Random(492)
        name, family, _ = fonts[0]
        with selected(native, family, -50) as (surface, uniscribe):
            for tag, script in universal_font.SCRIPTS.items():
                drawn[tag] = inks(surface, uniscribe, script, chance)
            print(f"{sum(map(len, drawn.values()))} texts drawn", flush=True)
        save(output / "ink.json.gz", drawn)
    try:
        WESTERN["observe"](output)
    except Exception:
        traceback.print_exc()


if __name__ == "__main__":
    main()
