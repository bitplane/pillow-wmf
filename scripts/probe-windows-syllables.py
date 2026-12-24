"""Ask Uniscribe how it shapes Khmer, Myanmar, old Hangul and Sinhala's signs in fonts of our own, and which other scripts.

The output has the form of ``probe-windows-indic.py``'s, whose classes ask here too: ``shapes.json.gz`` for glyphs and
places in units of the font, ``ink.json.gz`` for what ExtTextOutW draws, and ``extents.json.gz`` for the widths of
texts, whose glyphs may be from fonts of Windows. The last has the texts of ``OTHER_SCRIPTS`` as well, where a font has
rules for two letters of each script.
"""

import argparse
import random
import runpy
from itertools import product
from pathlib import Path

import indic_font
import kerning_font
import syllable_font
from windows_wmf_render import private_fonts, reference_surface

ROOT = Path(__file__).resolve().parents[1]
INDIC = runpy.run_path(str(Path(__file__).with_name("probe-windows-indic.py")))
COMMON = "A 3\u25cc\u200c\u200d"
# For each script letters and signs, of which a letter and the sign that joins the next one come first.
KHMER = "\u1780\u17d2\u179a\u178a\u17a5\u17c1\u17be\u17b6\u17b7\u17bb\u17c5\u17c6\u17c7\u17ca\u17cc\u17e1"
MYANMAR = (
    "\u1000\u1039\u1004\u101b\u1025\u103a\u103b\u103c\u103d\u103e\u1031\u102c\u102d\u102f\u1032\u1036\u1037\u1038\u1041"
)
SINHALA = "\u0d9a\u0dca\u0dbb\u0dcf\u0dd2\u0dd4\u0dd9\u0ddc\u0ddf\u0d82\u0d83"
HANGUL = "\u1100\u1161\u11a8\u1113\u1176\u11c3\uac00\ub098\u115f\u1160\u302e\u302f\u0301"
# The older fonts for these scripts have fewer glyphs.
KHMER_FEW, MYANMAR_FEW = (
    "\u1780\u17d2\u179a\u17c1\u17b6\u17c4\u17b7\u17bb",
    "\u1000\u1039\u1004\u103a\u103c\u103b\u1031\u102c\u102d",
)
BLOCKS = {
    KHMER: (*range(0x1780, 0x1800), 0x19E0, 0x19FF),
    MYANMAR: (*range(0x1000, 0x10A0), *range(0xAA60, 0xAA80), *range(0xA9E0, 0xAA00)),
    SINHALA: (*range(0xD80, 0xE00),),
    HANGUL: (
        *range(0x1100, 0x1200, 5),
        *(
            0x1112,
            0x1112,
            0x1113,
            0x115E,
            0x115F,
            0x1160,
            0x1161,
            0x1175,
            0x1176,
            0x11A7,
            0x11A8,
            0x11C2,
            0x11C3,
            0x11FF,
        ),
        *(
            0xA95F,
            0xA960,
            0xA97C,
            0xA97D,
            0xD7B0,
            0xD7C6,
            0xD7C7,
            0xD7CB,
            0xD7FB,
            0xD7FC,
            0xD7A3,
            0xAC01,
            0x3131,
            0x318E,
        ),
        *(0x302A, 0x302D, 0x302E, 0x302F, 0x3164, 0xFFA1),
    ),
}
ELSEWHERE = (0xA0, 0x2D, 0x34F, 0x301, 0x200B, 0x200E, 0x200F, 0x2010, 0x2060, 0xFEFF, 0x25CB, 0xD7, 0x964)
ELSEWHERE += (0xFE00, 0xFE01, 0xFE0F)
MYANMAR_SIGNS = "\u1039\u103a\u103b\u103c\u103d\u103e\u1031\u102c\u102d\u102f\u1032\u1036\u1037\u1038\u200d"
SINHALA_SIGNS = "\u0dca" + "".join(map(chr, range(0xDCF, 0xDE0))) + "\u0d82\u0d83\u200d"
# What to put in every order after each of some beginnings, and how many.
SEQUENCES = {
    KHMER: ((("\u1780",), "\u17d2\u178a\u17c1\u17be\u17b6\u17b7\u17bb\u17c6\u17c7\u17ca\u17cc\u200d", 4),),
    MYANMAR: (
        (("\u1000", "\u1004", "\u102c"), MYANMAR_SIGNS, 3),
        (("\u1000\u102c", "\u1000\u1031"), MYANMAR_SIGNS, 3),
    ),
    SINHALA: (
        (tuple(map(chr, range(0xD85, 0xD97))), SINHALA_SIGNS, 1),
        (("\u0d85", "\u0d8b", "\u0d9a", "-", "\xd7"), SINHALA_SIGNS, 2),
        (("\u0d9a",), "\u0dca\u0dcf\u0dd2\u0dd4\u0dd9\u0ddc\u0ddf\u0d82\u0d83\u200d", 4),
    ),
    HANGUL: ((("-", "\xd7", "\xa0", "\u25cc", "\uac00"), "\u0301\u302e\u1100\u1161\u200d\ufe00", 3),),
}


def fonts():
    """Each font's file, family, glyph names and alphabets."""
    clusters, whole = kerning_font._clusters()[0], kerning_font._clusters(whole=True)[0]
    few = (KHMER_FEW, MYANMAR_FEW)
    return (
        ("syllables", syllable_font.SYLLABLES, syllable_font.syllables()[0], (KHMER, MYANMAR, SINHALA)),
        ("old-myanmar", syllable_font.OLD_MYANMAR, syllable_font.old_myanmar()[0], (MYANMAR,)),
        ("both-myanmar", syllable_font.BOTH_MYANMAR, syllable_font.both_myanmar()[0], (MYANMAR_FEW,)),
        ("khmer-myanmar", kerning_font.KHMER_MYANMAR, kerning_font.KHMER_MYANMAR_GLYPHS, few),
        ("clusters", kerning_font.CLUSTERS, clusters, ()),
        ("whole-clusters", kerning_font.WHOLE_CLUSTERS, whole, ()),
        ("khmer-without-gdef", kerning_font.KHMER_WITHOUT_GDEF, whole, (KHMER_FEW,)),
        ("khmer-with-gdef", kerning_font.KHMER_WITH_GDEF, whole, (KHMER_FEW,)),
        ("hangul", kerning_font.HANGUL, kerning_font.HANGUL_GLYPHS, (HANGUL,)),
        ("hangul-more", kerning_font.HANGUL_MORE, kerning_font.HANGUL_MORE_GLYPHS, (HANGUL,)),
    )


def random_texts(alphabet, seed, count, shortest, longest, first=""):
    chance = random.Random(seed)
    weights = [5, 7, *(3 for _ in alphabet[2:]), *(1 for _ in COMMON)]
    for _ in range(count):
        yield first + "".join(chance.choices(alphabet + COMMON, weights, k=chance.randint(shortest, longest)))


def texts(alphabets):
    """What to ask of a font."""
    found = {}
    for alphabet in alphabets:
        for length in (1, 2, 3):
            found.update(dict.fromkeys(map("".join, product(alphabet + COMMON, repeat=length))))
        found.update(dict.fromkeys(random_texts(alphabet, 490, 5000, 4, 10)))
        found.update(dict.fromkeys(random_texts(alphabet, 491, 100, 2, 6, "\u202e")))
        for beginnings, signs, longest in SEQUENCES.get(alphabet, ()):
            for beginning, length in product(beginnings, range(1, longest + 1)):
                found.update(dict.fromkeys(beginning + "".join(parts) for parts in product(signs, repeat=length)))
        # Every character of the blocks between a letter and each other one, most of which the font has no glyph for.
        letter = alphabet[0]
        for code in (*BLOCKS.get(alphabet, ()), *ELSEWHERE):
            for other in alphabet + "\u25cc\u200c\u200d":
                one = chr(code)
                found.update(dict.fromkeys((letter + one + other, letter + other + one, one + other + letter)))
            found.update(dict.fromkeys((one, one + one, letter + one + one)))
    if len(alphabets) > 1:
        chance = random.Random(492)
        for _ in range(1000):
            found["".join(chance.choices("".join(alphabets) + COMMON, k=chance.randint(3, 8)))] = None
    return list(found)


def staged(scripts):
    """Letters that a feature changes: alone, beside a letter and its signs, and beside the letter that joins them."""
    contexts = "{0}", "{0}{1}", "{0}{2}{1}", "{1}{2}{0}", "{0}{3}", "{0}{4}", "{0}{3}{1}", "{1}{0}{1}", "{1}{2}{0}{1}"
    contexts += "{0}{2}", "{1}{2}{0}{2}{1}", "{0}{2}{0}", "{1}{3}{0}", "{0}{4}{1}", "{0}\u200d{1}", "{0}\u200c{1}"
    return [
        context.format(chr(code), *signs)
        for start, stop, *signs in scripts
        for code in range(start, stop)
        for context in contexts
    ]


STAGED = (
    (0x1780, 0x17B4, "\u1780", "\u17d2", "\u17b6", "\u17c1"),
    (0x1000, 0x1090, "\u1000", "\u1039", "\u102c", "\u1031"),
)
CLUSTERED = (
    (0x1780, 0x17B4, "\u1783", "\u17d2", "\u17b6", "\u17c1"),
    (0x1000, 0x1021, "\u1005", "\u1039", "\u102c", "\u1031"),
)


def units(text):
    """A text with a character for each of its UTF-16 units, as Windows counts them."""
    data = text.encode("utf-16-le")
    return "".join(chr(int.from_bytes(data[place : place + 2], "little")) for place in range(0, len(data), 2))


def other_texts():
    """Two letters of a script, the second alone, twice and three times, and the sign after a letter and alone."""
    result = {}
    for tag, (one, two, sign) in syllable_font.SCRIPTS.items():
        a, b = chr(one), chr(two)
        found = [a, b, a + b, b + a, b + b, b + b + b, a + " " + a + b, "A" + a + b]
        if sign is not None:
            mark = chr(sign)
            found += [mark, a + mark, b + mark + a, a + b + mark, a + mark + mark, "\u25cc" + mark]
        result[tag] = [units(text) for text in found]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    selected, save, extents, inks = (INDIC[name] for name in ("selected", "save", "extents", "inks"))
    shapes, drawn, widths = {}, {}, {}
    # Texts of these are drawn with a layout or with letters that the font lacks.
    lacking = (
        ("plain-scripts", indic_font.PLAIN_SCRIPTS, "\u1780\u17d2\u179a\u17c1\u17c4\u17b7\u1781 A"),
        ("other-scripts", syllable_font.OTHER_SCRIPTS, "\u1780\u17d2\u179a\u17c1\u17be\u17b7\u1781 A"),
        ("other-scripts", syllable_font.OTHER_SCRIPTS, "\u1000\u1039\u1004\u103a\u1031\u102d\u1001 A"),
        ("syllables", syllable_font.SYLLABLES, "\u1780\u17d2\u17c1\u17be\u17c4\u17e1\u17e2 3A"),
        ("syllables", syllable_font.SYLLABLES, "\u1000\u1039\u1031\u102d\u102e\u1041\u1042 3A"),
        ("old-myanmar", syllable_font.OLD_MYANMAR, "\u1000\u1039\u1031\u102d\u102e\u1041\u1042 3A"),
        ("hangul", kerning_font.HANGUL, "\u1100\u1161\u11a8\u1102\u1163\uac00\uac01\u302e A"),
        ("plain-scripts", indic_font.PLAIN_SCRIPTS, "\u1100\u1161\u11a8\uac00 A"),
        ("other-scripts", syllable_font.OTHER_SCRIPTS, "\u1100\u1161\u1113\u1176\uac00\u302e\u200d A"),
    )
    rows = fonts()
    names = dict.fromkeys(f"{name}.ttf" for name, *_ in (*rows, *lacking))
    files = [ROOT / "test/fonts" / name for name in names]
    with private_fonts(files), reference_surface(480, 96) as native:
        for name, family, glyphs, alphabets in rows:
            with selected(native, family, -1000) as (_, uniscribe):
                asked = texts(alphabets)
                if name in ("syllables", "old-myanmar"):
                    asked += staged(STAGED)
                elif not alphabets:
                    asked += staged(CLUSTERED)
                shapes[name] = [list(glyphs), [[text, uniscribe.items(text)] for text in asked]]
                print(f"{name}: {len(asked)} texts", flush=True)
        for name, family, alphabet in lacking:
            with selected(native, family, -1000) as (surface, uniscribe):
                key = f"{name} {alphabet}"
                shapes[key] = [[], [[text, uniscribe.items(text)] for text in alphabet]]
                widths[key] = extents(surface, alphabet)
        with selected(native, syllable_font.OTHER_SCRIPTS, -1000) as (surface, uniscribe):
            glyphs = list(syllable_font.other_scripts()[0])
            shapes["other-scripts"], found = [glyphs, []], []
            for tag, asked in other_texts().items():
                items = [uniscribe.items(text) for text in asked]
                shapes["other-scripts"][1] += zip(asked, items, strict=True)
                found += [[tag, text, surface.width(text)] for text in asked]
            widths["other-scripts"] = found
        save(output / "shapes.json.gz", shapes)
        save(output / "extents.json.gz", widths)
        unruled = "other-scripts", syllable_font.OTHER_SCRIPTS, None, ("\u1100\u1161\u1113\u1176\uac00\u302e",)
        for name, family, _, alphabets in (*rows, unruled):
            with selected(native, family, -50) as (surface, uniscribe):
                drawn[name] = inks(surface, uniscribe, alphabets)
                print(f"{name}: {len(drawn[name])} texts drawn", flush=True)
        save(output / "ink.json.gz", drawn)


if __name__ == "__main__":
    main()
