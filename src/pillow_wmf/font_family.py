"""The family that DirectWrite has a font in, which its names tell: GDI goes by the first two of them alone."""

import re
import string
from dataclasses import dataclass

from .font_tables import NumberedFont

ITALIC, OBLIQUE = 1, 0x200  # Flags in OS/2 fsSelection.
SEPARATOR, SEPARATORS = r"[\s._-]", string.whitespace + "._-"


def _patterns(*rows: tuple[int, str], suffix: str = "") -> tuple[tuple[int, re.Pattern], ...]:
    """Words that say something in a name, wherever they are but at its beginning. A space may be any separators."""
    form = f"(?<={SEPARATOR}){{}}{suffix}(?={SEPARATOR}|\\Z)"
    return tuple(
        (value, re.compile(form.format(word).replace(" ", f"{SEPARATOR}*"), re.IGNORECASE))
        for value, words in rows
        for word in words.split(", ")
    )


# As the white paper "WPF Font Selection Model" has them, in the order in which one of a kind is looked for.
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
# The widths of the classes in OS/2 usWidthClass, in percent, which are the places on the axis of a variable font.
PERCENT = {1: 50.0, 2: 62.5, 3: 75.0, 4: 87.5, 5: 100.0, 6: 112.5, 7: 125.0, 8: 150.0, 9: 200.0}


def family_name(font: NumberedFont, *, styled: bool = False) -> str | None:
    """The name that text asks for a font by. The named styles of a variable font add theirs to the family's."""
    names = font["name"]
    return not styled and names.getDebugName(1) or names.getBestFamilyName()


def family_names(font: NumberedFont, *, styled: bool = False) -> tuple[str, ...]:
    """The same in all languages, first the one that is best in English."""
    kinds = (1, 16, 21) if styled else (1,)
    names = (entry.toUnicode(errors="replace") for entry in font["name"].names if entry.nameID in kinds)
    return tuple(dict.fromkeys(name for name in (family_name(font, styled=styled), *names) if name))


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


@dataclass(frozen=True)
class FontNames:
    """The names and classes that place a font without named styles."""

    family: str
    style: str
    weight: int
    width: int
    selection: int

    @classmethod
    def read(cls, font: NumberedFont) -> "FontNames":
        names, os2 = font["name"], font["OS/2"]
        there = {entry.nameID for entry in names.names}
        for place in 21, 16, 1:
            if place in there and (family := names.getDebugName(place)):
                break
        else:
            place, family = 1, ""
        style = place + 1 in there and names.getDebugName(place + 1) or names.getDebugName(2) or ""
        return cls(family, style, os2.usWeightClass, os2.usWidthClass, os2.fsSelection)

    def member(self) -> Member:
        """The place that the names give the font, or its classes where they say nothing or agree well enough."""
        family, face = self.family.strip(), _taken(f" {self.style}", PLAIN)[0]
        # A family's name may have that of the style in it already.
        if face and not re.search(f"{SEPARATOR}{re.escape(face)}(?:{SEPARATOR}|\\Z)", family, re.I):
            family = f"{family} {face}"
        family, slope = _taken(family, SLOPES)
        family, width = _taken(family, WIDTHS)
        family, weight = _taken(family, WEIGHTS)
        own = 1 if self.selection & OBLIQUE else 2 if self.selection & ITALIC else 0
        return Member(
            family.casefold(),
            _weight(self.weight, weight),
            PERCENT.get(self.width if width is None or (width - 5) * (self.width - 5) > 0 else width, 100.0),
            own if slope is None else slope,
        )


def _taken(name: str, known: tuple[tuple[int, re.Pattern], ...]) -> tuple[str, int | None]:
    """A name without the last of the first words of a kind that are in it, and what they say."""
    for value, words in known:
        if places := [found.span() for found in words.finditer(name)]:
            start, end = places[-1]
            return f"{name[:start].rstrip(SEPARATORS)} {name[end:].lstrip(SEPARATORS)}".strip(), value
    return name.strip(), None


def _weight(own: int, named: int | None) -> int:
    """The weight of a font whose names say another, which is right if its own is one that fonts have for want of it."""
    if 0 < own < 10:
        own *= 100
    if (
        named is None
        or max(own, named) < 400
        or min(own, named) > 500 and own != 700
        or {own, named} <= {400, 500}
        or abs(own - named) <= 150 and own not in (400, 500, 700)
    ):  # fmt: skip
        return own
    return named
