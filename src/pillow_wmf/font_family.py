"""The family that DirectWrite has a font in, which its names tell: GDI goes by the first two of them alone."""

import re
import string
from dataclasses import dataclass

from .font_tables import NumberedFont, post_header

ITALIC, SETTLED, OBLIQUE = 1, 0x100, 0x200  # Flags in OS/2 fsSelection.
ENGLISH = 0x409
MONOSPACED = 9  # A proportion in PANOSE.
EAST_ASIAN = 0x3E0000  # The code pages of Japanese, Chinese and Korean in OS/2 ulCodePageRange1.
SEPARATOR, SEPARATORS = r"[\s._-]", string.whitespace + "._-"


def _patterns(*rows: tuple[int, str], suffix: str = "") -> tuple[tuple[int, re.Pattern], ...]:
    """Words that say something in a name, wherever they are but at its beginning. A space may be any separators."""
    form = f"(?<={SEPARATOR})(?:{{}}){suffix}(?={SEPARATOR}|\\Z)"
    return tuple(
        (value, re.compile(form.format(words.replace(", ", "|")).replace(" ", f"{SEPARATOR}*"), re.IGNORECASE))
        for value, words in rows
    )


# As the white paper "WPF Font Selection Model" has them, in the order in which one of a kind is looked for.
# Of the first two kinds the last word counts, whichever it is.
PLAIN = _patterns((0, "book, normal, regular, roman, upright"))
SLOPES = _patterns(
    (2, "ita, ital, italic, cursive, kursiv"),
    (1, "inclined, oblique, backslanted, backslant, slanted"),
)
WIDTHS = _patterns(
    (1, "extra compressed, ext compressed, ultra compressed, ultra condensed, ultra cond"),
    (2, "compressed, extra condensed, ext condensed, extra cond, ext cond"),
    (4, "narrow, compact, semi condensed, semi cond"),
    (6, "wide, semi expanded, semi extended"),
    (8, "extra expanded, ext expanded, extra extended, ext extended"),
    (9, "ultra expanded, ultra extended"),
    (3, "condensed, cond"),
    (7, "expanded, extended"),
)
WEIGHTS = _patterns(
    (100, "extra thin, ext thin, ultra thin"),
    (200, "extra light, ext light, ultra light"),
    (600, "semi bold, demi bold"),
    (800, "extra bold, ext bold, ultra bold"),
    (950, "extra black, ext black, ultra black"),
    (700, "bold"),
    (100, "thin"),
    (300, "light"),
    (500, "medium"),
    (900, "black, heavy, nord"),
    (600, "demi"),
    (800, "ultra"),
    suffix="(?: face)?",
)
# Names of styles by letters, which count where all the font's names agree that they are that.
LETTERS = {"EL": 200, "EB": 800, "SB": 600, "B": 700, "L": 300, "M": 500, "R": 400, "H": 900, "UH": 950, "U": 800}
# The widths of the classes in OS/2 usWidthClass, in percent, which are the places on the axis of a variable font.
PERCENT = {1: 50.0, 2: 62.5, 3: 75.0, 4: 87.5, 5: 100.0, 6: 112.5, 7: 125.0, 8: 150.0, 9: 200.0}


def family_name(font: NumberedFont, *, styled: bool = False) -> str | None:
    """The name that text asks for a font by. The named styles of a variable font add theirs to the family's."""
    names = font["name"]
    return not styled and _primary(names).get(1) or names.getBestFamilyName()


def family_names(font: NumberedFont, *, styled: bool = False) -> tuple[str, ...]:
    """The same in all languages, first the one that is best in English."""
    kinds = (1, 16, 21) if styled else (1,)
    names = (entry.toUnicode(errors="replace") for entry in font["name"].names if entry.nameID in kinds)
    return tuple(dict.fromkeys(name for name in (family_name(font, styled=styled), *names) if name))


def pitch_and_family(font: NumberedFont) -> int:
    """What GDI's mapper takes a font for, as in lfPitchAndFamily: PANOSE tells, and ``post`` that it is monospaced."""
    os2 = font["OS/2"]
    kind, serif, proportion = (getattr(os2.panose, name) for name in ("bFamilyType", "bSerifStyle", "bProportion"))
    eastern = getattr(os2, "ulCodePageRange1", 0) & EAST_ASIAN
    fixed = post_header(font)[1] or proportion == MONOSPACED and eastern
    if kind in (3, 4):
        family = 0x40 if kind == 3 else 0x50
    elif proportion == MONOSPACED:
        family = 0x30
    else:
        family = 0x10 if 2 <= serif <= 10 else 0x20 if 11 <= serif <= 15 else 0
    return family | (1 if fixed else 2)


@dataclass(frozen=True)
class Member:
    """What a font is in its family. Fonts of one width and slope are there for each other's bold."""

    family: str
    weight: int
    width: float
    slope: int

    @property
    def group(self) -> tuple[str, float, int]:
        return self.family, self.width, self.slope

    @property
    def stretched(self) -> tuple[bool, float]:
        """The order of widths: the normal one, those that are narrower, and those that are wider."""
        return self.width > 100, abs(self.width - 100)

    @property
    def place(self) -> tuple:
        """The order in which DirectWrite lists the fonts of a family."""
        return self.weight, self.stretched, self.slope


@dataclass(frozen=True)
class FontNames:
    """The names and classes that place a font in a family."""

    family: str
    style: str
    weight: int
    width: int
    selection: int
    # Whether the names are those of a family that differs in nothing but weight, width and slope, and are left alone.
    settled: bool = False
    # Whether the names of GDI's family are the other two together.
    whole: bool = False
    # The name of the font by itself, by which GDI finds it too.
    full: str = ""
    # That of GDI's family in another language, by which it finds the font as well.
    alias: str = ""

    @classmethod
    def read(cls, font: NumberedFont, *, styled: bool = False) -> "FontNames":
        """The names of a font, whose family DirectWrite leaves alone where the font names its styles itself."""
        names, os2 = _primary(font["name"]), font["OS/2"]
        english, flagged = names.pop(0), bool(os2.fsSelection & SETTLED)
        first = names.get(1, "")
        if names.get(21) and names.get(22):
            place, settled = 21, True
        else:
            place, settled = 16 if names.get(16) else 1, styled or flagged or not english
        family, style = names.get(place, ""), names.get(place + 1) or names.get(2, "")
        whole = 2 in names and 17 in names and f"{names.get(16)} {names[17]}" == first
        return cls(
            family,
            style,
            os2.usWeightClass,
            os2.usWidthClass,
            os2.fsSelection,
            settled,
            whole,
            names.get(4, ""),
            _alias(font["name"]),
        )

    def member(self) -> Member:
        """The place that the names give the font, or its classes where they say nothing or agree well enough."""
        own = 1 if self.selection & OBLIQUE else 2 if self.selection & ITALIC else 0
        weight, width = min(self.weight * 100 if self.weight < 10 else self.weight, 999), min(self.width, 9) or 5
        family, face = self.family.strip(), self.style.strip()
        if self.settled:
            return Member(family.casefold(), weight, PERCENT[width], own)
        number = re.match(rf"\d{{2,3}}(?={SEPARATOR}|\Z)", face)
        face = _last(f" {face}", PLAIN)[0]
        # A family's name may have that of the style in it already.
        if face and not re.search(f"{SEPARATOR}{re.escape(face)}(?:{SEPARATOR}|\\Z)", family, re.I):
            family = f"{family} {face}"
        family, slope = _last(family, SLOPES)
        family, stretch = _taken(family, WIDTHS)
        family, named = _taken(family, WEIGHTS)
        if named is None and self.whole:
            letters = _taken(_last(f" {face}", SLOPES)[0], WIDTHS)[0].rpartition(" ")[2]
            named = _lettered(letters)
            if named is None or abs(named - weight) > 100 or not family.endswith(f" {letters}"):
                named = None
            else:
                family = family.removesuffix(letters).rstrip(SEPARATORS)
        slope, weight = own if slope is None else slope, _weight(weight, named)
        if stretch is not None and (stretch - 5) * (width - 5) <= 0:
            width = stretch
        if number and _numbered(int(number[0]), weight, width, slope):
            family = _taken(family, _patterns((0, number[0])))[0]
        return Member(family.casefold(), weight, PERCENT[width], slope)


def _primary(table) -> dict[int, str]:
    """The names in the language of the family's, and under 0 whether that is English."""
    kinds: dict[tuple, dict] = {}
    for entry in table.names:
        if entry.platformID == 3:
            language = entry.langID
        elif (entry.platformID, entry.platEncID, entry.langID) == (1, 0, 0):
            language = ENGLISH
        else:
            continue
        # Every language of Windows' names comes before Apple's.
        kind = entry.platformID != 3, language & 0x3FF != ENGLISH & 0x3FF, language != ENGLISH, language
        kinds.setdefault(kind, {}).setdefault(entry.nameID, entry)
    for kind, entries in sorted(kinds.items()):
        if 1 in entries and entries[1].toUnicode(errors="replace"):
            names = {number: entry.toUnicode(errors="replace") for number, entry in entries.items()}
            return names | {0: not kind[1]}
    return {0: True} | {number: name for number in (1, 2, 4, 16, 17) if (name := table.getDebugName(number))}


def _alias(table) -> str:
    """The name of GDI's family that Windows keeps besides the English one: the first in another language."""
    names = [entry for entry in table.names if entry.platformID == 3 and entry.nameID == 1]
    chosen = min(
        names, key=lambda entry: (entry.langID & 0x3FF != ENGLISH & 0x3FF, entry.langID != ENGLISH), default=None
    )
    others = [entry for entry in names if entry is not chosen and entry.platEncID == chosen.platEncID]
    english = [entry.langID & 0x3FF == ENGLISH & 0x3FF for entry in others]
    wanted = chosen is not None and chosen.langID & 0x3FF != ENGLISH & 0x3FF
    # In a font without an English name it is an English one, or else the first that is left.
    found = next((entry for entry, is_english in zip(others, english, strict=True) if is_english == wanted), None)
    found = found or next(iter(others), None)
    return "" if found is None else found.toUnicode(errors="replace")


def _taken(name: str, known: tuple[tuple[int, re.Pattern], ...]) -> tuple[str, int | None]:
    """A name without the last of the first words of a kind that are in it, and what they say."""
    for each in known:
        if any(each[1].finditer(name)):
            return _last(name, (each,))
    return name.strip(), None


def _last(name: str, known: tuple[tuple[int, re.Pattern], ...]) -> tuple[str, int | None]:
    """A name without the last word of a kind, and what that says."""
    places = [(*found.span(), value) for value, words in known for found in words.finditer(name)]
    if not places:
        return name.strip(), None
    start, end, value = max(places)
    return f"{name[:start].rstrip(SEPARATORS)} {name[end:].lstrip(SEPARATORS)}".strip(), value


def _weight(own: int, named: int | None) -> int:
    """The weight of a font whose names say another, which is right if its own is one that fonts have for want of it."""
    if (
        named is None
        or max(own, named) < 400
        or min(own, named) > 500 and own != 700
        or {own, named} <= {400, 500}
        or abs(own - named) <= 150 and own not in (400, 500, 700)
    ):  # fmt: skip
        return own
    return named


def _lettered(letters: str) -> int | None:
    """The weight that letters stand for, as W3 or W300 does for 300."""
    if found := re.fullmatch(r"W(\d{1,3})", letters, re.IGNORECASE | re.ASCII):
        weight = int(found[1])
        return weight * 100 if weight < 10 else weight
    return LETTERS.get(letters.upper())


def _numbered(number: int, weight: int, width: int, slope: int) -> bool:
    """Whether a number is that of a style, as in Neue Helvetica 45 Light or in Univers 430 Basic Regular."""
    side = (weight > 400) - (weight < 400)
    tens, unit = divmod(number, 10)
    normal = 400 <= weight <= 500
    widths = {3: width > 5, 4: width > 5 and slope, 5: width == 5, 6: width == 5 and slope,
              7: width < 5, 8: width < 5 and slope, 9: width < 3}  # fmt: skip
    heavy = side < 0 if tens < 5 else normal if tens == 5 else side > 0
    if 2 <= tens <= 10 and heavy and widths.get(unit):
        return True
    hundreds, tens = divmod(tens, 10)
    if not hundreds or not (side < 0 if hundreds < 4 else normal if hundreds < 6 else side > 0):
        return False
    return {1: width < 5, 2: width < 5, 3: width == 5, 4: width > 5}.get(tens, False) and unit == bool(slope)
