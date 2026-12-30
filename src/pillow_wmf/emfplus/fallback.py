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

Control characters have no ink, and no width but for U+0001: Windows finds that
one in its default font, empty and an em wide. ``_blank_face`` is the same. But
a font that it links to has the signs of code page 1252 at most codes from
U+0082 to U+009F, which show in a text whose bytes were never decoded. Without
that font ``spelled`` has the signs themselves.
"""

import re
from functools import cache
from io import BytesIO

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
from ..text_encoding import is_control, private_use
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
# The control characters that Windows has signs for: those of code page 1252 but a few.
SIGNS = {
    code: bytes((code,)).decode("cp1252")
    for code in (*range(0x82, 0x85), *range(0x86, 0x8D), *range(0x91, 0x95), *range(0x96, 0x9D), 0x9F)
}
_SIGNS = re.compile("[" + "".join(map(chr, SIGNS)) + "]")


def has(face: FontFace | None, codepoint: int) -> bool:
    return face is not None and bool(face.cmap.get(codepoint, 0))


@cache
def _blank_face() -> FontFace:
    """A face with a blank for each control character: one of an em for U+0001, the others without a width."""
    from fontTools.fontBuilder import FontBuilder  # Few files have use for it.
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    box = TTGlyphPen(None)
    for point, draw in zip(((0, 0), (0, 128), (128, 128)), (box.moveTo, box.lineTo, box.lineTo), strict=True):
        draw(point)
    box.closePath()
    builder = FontBuilder(256, isTTF=True)
    builder.font.recalcTimestamp = False
    builder.setupGlyphOrder([".notdef", "em", "none"])
    codes = (code for code in range(0xA0) if is_control(chr(code)) or code == ord("\f"))
    builder.setupCharacterMap({code: "em" if code == 1 else "none" for code in codes})
    builder.setupGlyf({".notdef": box.glyph(), "em": TTGlyphPen(None).glyph(), "none": TTGlyphPen(None).glyph()})
    builder.setupHorizontalMetrics({".notdef": (128, 0), "em": (256, 0), "none": (0, 0)})
    builder.setupHorizontalHeader(ascent=220, descent=-36)
    builder.setupNameTable({"familyName": "Control characters", "styleName": "Regular"}, mac=False)
    builder.setupOS2(sTypoAscender=220, sTypoDescender=-36, usWinAscent=220, usWinDescent=36)
    builder.setupPost()
    data = BytesIO()
    builder.save(data)
    return FontFace(data.getvalue())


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

    def spelled(self, text: str) -> str:
        """The text with signs in place of the control characters that no font at hand has them for."""
        if not _SIGNS.search(text):
            return text
        lacked = (code for code in SIGNS if not has(self.face, code) and not self._linked(code))
        return text.translate({code: SIGNS[code] for code in lacked})

    def replaces(self, face: FontFace) -> bool:
        """Whether a face has other glyphs than Windows' own, unlike the blanks of control characters."""
        return face is not _blank_face()

    def _find(self, codepoint: int, script: int) -> FontFace | None:
        if codepoint < 0xA0 and is_control(chr(codepoint)) or codepoint == ord("\f"):
            return codepoint in SIGNS and self._linked(codepoint) or _blank_face()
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
