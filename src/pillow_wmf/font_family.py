"""The family that DirectWrite has a font in, which its names tell: GDI goes by the first two of them alone."""

from dataclasses import dataclass

from .font_tables import NumberedFont

ITALIC, OBLIQUE = 1, 0x200  # Flags in OS/2 fsSelection.
# What the names say of a font, whatever its tables do.
WEIGHTS = {
    "thin": 100,
    **dict.fromkeys(("extralight", "ultralight"), 200),
    "light": 300,
    "medium": 500,
    **dict.fromkeys(("demi", "demibold", "semibold"), 600),
    "bold": 700,
    **dict.fromkeys(("ultra", "extrabold", "ultrabold"), 800),
    **dict.fromkeys(("black", "heavy", "nord"), 900),
    **dict.fromkeys(("extrablack", "ultrablack"), 950),
}
WIDTHS = {
    "ultracondensed": 1,
    **dict.fromkeys(("extracondensed", "compressed"), 2),
    **dict.fromkeys(("condensed", "cond"), 3),
    **dict.fromkeys(("semicondensed", "narrow"), 4),
    **dict.fromkeys(("semiexpanded", "wide"), 6),
    **dict.fromkeys(("expanded", "extended"), 7),
    "extraexpanded": 8,
    "ultraexpanded": 9,
}
SLOPES = {**dict.fromkeys(("oblique", "slanted", "inclined"), 1), **dict.fromkeys(("italic", "cursive"), 2)}
PLAIN = frozenset(("regular", "normal", "book", "roman", "upright"))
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
        """The place that the names give the font, by the last word of each kind in them, or else its classes."""
        words = [*self.family.split(), *(word for word in self.style.split() if word.casefold() not in PLAIN)]
        found = {}
        for kind, known in (("slope", SLOPES), ("width", WIDTHS), ("weight", WEIGHTS)):
            words, found[kind] = _taken(words, known)
        weight = found["weight"] or self.weight
        if weight == WEIGHTS["medium"] and self.weight >= 400:
            weight = self.weight  # A font called medium may be a regular or a bold one of the family.
        slope = 2 if self.selection & ITALIC else 1 if self.selection & OBLIQUE else 0
        return Member(
            " ".join(words).casefold(),
            weight,
            PERCENT.get(found["width"] or self.width, 100.0),
            found["slope"] or slope,
        )


def _taken(words: list[str], known: dict[str, int | None]) -> tuple[list[str], int | None]:
    """The words without the last that is known, which may be two of them, and what it says. The first one is a name."""
    for at in reversed(range(len(words))):
        for start in (at - 1, at):
            word = "".join(words[start : at + 1]).replace("-", "").casefold() if start > 0 else ""
            if word in known:
                return words[:start] + words[at + 1 :], known[word]
    return words, None
