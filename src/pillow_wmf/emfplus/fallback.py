"""The face that GDI+ takes for characters of a string that its font lacks.

GDI+ asks three places in turn, depending on the script of the run and the
character:

- for scripts other than those of East Asia, a family named for the script, or
  else, and for a no-break space, the generic sans serif one: Microsoft Sans
  Serif, Arial or Tahoma;
- font linking: the families that the font's family links to, in order, and
  then those of the default family, the substitute for "MS Shell Dlg" and its
  links, or else a family for the ANSI code page of East Asia;
- for the private use area from U+E7C7 to U+E864 none, as GDI+ asks only the
  font of end-user defined characters there, which this module does not know.

A ``FontCollection`` supplies the families: by name with ``installed_face``,
its links in ``fallbacks``, and the substitute for "MS Shell Dlg" in
``aliases``. A face stands in for a character only if it has a glyph for it.
Without such a face the character keeps the font's own glyph 0.
"""

from ..characters import NO_BREAK_SPACE
from ..font import FontFace
from ..objects import FontRequest
from ..scripts import (
    ARMENIAN,
    BOPOMOFO,
    BRAILLE,
    CANADIAN,
    CHEROKEE,
    DEVANAGARI,
    ETHIOPIC,
    GEORGIAN,
    KHMER,
    LAO,
    MONGOLIAN,
    MYANMAR,
    OGHAM,
    RUNIC,
    SINHALA,
    SYRIAC,
    THAANA,
    TIBETAN,
    YI,
)
from ..text_encoding import private_use
from .scripts import CONTROL
from .text_engine import GENERIC_FAMILIES

# The family that GDI+ names for a script, by its number for the script.
SCRIPT_FAMILIES = {
    ARMENIAN: "Segoe UI",
    SYRIAC: "Segoe UI Historic",
    THAANA: "Mv Boli",
    **dict.fromkeys(range(DEVANAGARI, SINHALA + 1), "Nirmala UI"),
    LAO: "Leelawadee UI",
    TIBETAN: "Microsoft Himalaya",
    MYANMAR: "Myanmar Text",
    GEORGIAN: "Segoe UI",
    ETHIOPIC: "Ebrima",
    CHEROKEE: "Gadugi",
    CANADIAN: "Gadugi",
    OGHAM: "Segoe UI Historic",
    RUNIC: "Segoe UI Historic",
    KHMER: "Leelawadee UI",
    MONGOLIAN: "Mongolian Baiti",
    BRAILLE: "Segoe UI Symbol",
    YI: "Microsoft Yi Baiti",
    CONTROL: "Arial",
    # Numbers that no character here has.
    **dict.fromkeys(range(47, 56), "Nirmala UI"),
    56: "Microsoft Himalaya",
    57: "Leelawadee UI",
    58: "Leelawadee UI",
    59: "Myanmar Text",
    60: "Mongolian Baiti",
    63: "Nirmala UI",
}
# Scripts of East Asia, which only font linking serves.
LINKED_ONLY = range(BOPOMOFO, YI)
# The default family where nothing substitutes for "MS Shell Dlg", by ANSI code page.
DEFAULT_FAMILIES = {932: "MS UI Gothic", 949: "Gulim", 950: "PMingLiu", 936: "Simsun"}
# Characters of the private use area that only end-user defined characters can have.
END_USER = range(0xE7C7, 0xE865)


def has(face: FontFace | None, codepoint: int) -> bool:
    return face is not None and bool(face.cmap.get(codepoint, 0))


class Fallback:
    """The faces that stand in for the characters a face lacks, in the style of a request."""

    def __init__(self, fonts, face: FontFace, request: FontRequest):
        self.fonts, self.face, self.request = fonts, face, request
        self._known: dict[tuple[int, int], FontFace | None] = {}

    def face_for(self, codepoint: int, script: int) -> FontFace | None:
        """The face for a character that the font lacks, in a run of a script, or None."""
        key = codepoint, script
        if key not in self._known:
            self._known[key] = self._find(codepoint, script)
        return self._known[key]

    def _find(self, codepoint: int, script: int) -> FontFace | None:
        if script in LINKED_ONLY:
            found = self._linked(codepoint)
        elif private_use(codepoint):
            found = None if codepoint in END_USER else self._linked(codepoint)
        else:
            by_script = script in SCRIPT_FAMILIES and codepoint != ord(NO_BREAK_SPACE)
            names = (SCRIPT_FAMILIES[script],) if by_script else GENERIC_FAMILIES
            named = next((face for face in map(self._named, names) if face is not None), None)
            found = named if has(named, codepoint) else self._linked(codepoint)
        if found is None:
            found = self.fonts.covering_face(self.request, codepoint)
        return found

    def _named(self, family: str) -> FontFace | None:
        face = self.fonts.installed_face(family, self.request)
        return face and self.fonts.slanted_alike(face, self.request)

    def _linked(self, codepoint: int) -> FontFace | None:
        default = self.fonts.aliases.get("ms shell dlg") or DEFAULT_FAMILIES.get(self.fonts.ansi_codepage)
        families = [*self.fonts.fallbacks.get(self.face.family.casefold(), ())]
        if default is not None:
            families += [default, *self.fonts.fallbacks.get(default.casefold(), ())]
        for family in families:
            face = self._named(family)
            if has(face, codepoint):
                return face
        return None
