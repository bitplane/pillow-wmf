"""Explicit font selection, encoding policy and linked glyph runs."""

import logging
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from copy import copy
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import cached_property
from itertools import groupby
from operator import attrgetter
from threading import Lock

from .bitmap_font import (
    BLANK,
    DEFAULT_HEIGHT,
    BitmapFontFace,
    CodedGlyphs,
    character_height,
    device_pixels,
    font_codepage,
    is_control,
)
from .characters import WORD_JOINER
from .constants import DEVICE_DEFAULT_FONT
from .dbcs import DecodedText
from .environment_codepages import MAC_CODECS, OEM_CODECS, OEM_COVERAGE_BITS
from .font import FontFace, StyledFace
from .font_family import Member
from .font_requests import (
    DEFAULT_FONT,
    OUT_PS_ONLY_PRECIS,
    OUTLINE_PRECISIONS,
    STOCK_FONTS,
    FontSubstitution,
    StockFont,
    drawn_substitutions,
)
from .font_weight import mapper_class_cost, mapper_slant_cost, mapper_weight_cost, usual_place
from .glyph import Glyph
from .linked_font import cell_growth, link_request
from .mac_dbcs import CODECS as MAC_DBCS_CODECS
from .mapping import rounded
from .numeric import Linear, Number, Scale
from .objects import EncodedFaceName, FontRequest, FormatFont
from .raster_font import RasterFont
from .text_encoding import (
    BLANK_CONTROLS,
    C1_CONTROLS,
    CODEPAGE_BITS,
    SYMBOL_CODEPAGE,
    TEXT_CHARSETS,
    UTF8_CODEPAGE,
    blank_control,
    decode_codepage,
    private_use,
)
from .wingdings import decode_wingdings

type TextFace = FontFace | BitmapFontFace

logger = logging.getLogger("pillow_wmf")

# The faces Windows' mapper names for a charset; FIXED_SUBSTITUTES' where the
# hints ask for fixed pitch. Other charsets take default_face's. Undefined
# charsets realize ANSI.
NATIVE_SUBSTITUTES = {
    2: "Wingdings",
    128: "MS PGothic",
    129: "Gulim",
    130: "Nirmala UI Semilight",
    134: "SimSun",
    136: "PMingLiU",
    222: "Leelawadee UI",
}
FIXED_SUBSTITUTES = {128: "MS Gothic", 129: "GulimChe", 134: "NSimSun", 136: "MingLiU"}
DEFAULT_FACES = {"sans": "Arial", "serif": "Times New Roman", "mono": "Courier New"}
# The face the language pack draws text in where the selected face and its links lack it.
LANGUAGE_PACK_FACE = "Microsoft Sans Serif"
# The one it draws punctuation and letterlike signs in first, but not the hyphen and the space that do not break.
SYMBOL_FACE = "Segoe UI Symbol"
SYMBOLIC = frozenset((*range(0x2010, 0x205F), *range(0x2100, 0x2150))) - {0x2011, 0x202F}
# The raster faces the mapper's table names beside them, in its order of
# preference, and the cell heights and internal leadings of their strikes
# as Windows installs them, at 96 and 120 DPI.
RASTER_DEFAULTS = {"sans": ("MS Sans Serif", "Small Fonts"), "serif": ("MS Serif",), "mono": ("Fixedsys", "Courier")}
WINDOWS_RASTER_STRIKES = {
    "ms sans serif": ((13, 2), (16, 3), (20, 4), (24, 6), (25, 5), (29, 5), (29, 6), (36, 6), (37, 5), (46, 6)),
    "small fonts": ((3, 0), (5, 1), (6, 1), (8, 1), (10, 2), (11, 2), (12, 2), (13, 2)),
    "ms serif": ((10, 2), (11, 2), (13, 2), (16, 3), (19, 3), (20, 4), (21, 3), (23, 3), (27, 3), (27, 4), (33, 3))
    + ((35, 3), (43, 3)),
    "fixedsys": ((15, 3),),
    "courier": ((13, 0), (16, 0), (20, 0), (25, 0)),
}
# The weights of the default faces' styles.
DEFAULT_WEIGHTS = (400, 700)
# The order in which Windows' TrueType driver lists a face's charsets, after
# the system's own; text in a charset the face lacks takes the list's first.
DRIVER_CHARSETS = (0, 128, 129, 130, 134, 136, 177, 178, 161, 162, 186, 238, 204, 222, 163)
# The system charsets the driver does not list first: Hebrew, Arabic and Thai.
UNPROMOTED_CHARSETS = (177, 178, 222)


def symbol_substitute(pitch_and_family):
    """The symbol face Windows substitutes for a SYMBOL_CHARSET request, from its pitch and family hints."""
    hint = pitch_and_family & 0xF0
    if pitch_and_family & 3 == 1 and hint in (0, 0x10):
        return "Webdings"
    return "Symbol" if hint == 0x10 else NATIVE_SUBSTITUTES[2]


def hinted_category(pitch_and_family, charset=0):
    """The kind of face a request's pitch and family hints ask Windows' mapper for.

    In the ANSI and DEFAULT charsets, FF_MODERN asks for fixed pitch only
    where the pitch is left open.
    """
    pitch, family = pitch_and_family & 3, pitch_and_family & 0x70
    if pitch == 1 or family == 0x30 and (not pitch or charset not in (0, 1)):
        return "mono"
    return "serif" if family == 0x10 else "sans"


def default_face(charset, pitch_and_family):
    """The face Windows' mapper turns to when it cannot use the requested one.

    The choice depends on the request alone: its charset and its pitch and
    family hints. The refused face's own family plays no part: a missing
    family, and a raster or vector face asked for in a charset it lacks, take
    the same face. For FF_SCRIPT, FF_DECORATIVE and, in the East Asian, Johab
    and Thai charsets, FF_ROMAN, and fixed pitch in Thai, Windows may instead
    weigh every installed face; that choice is the host's.
    """
    if charset == 2:
        return symbol_substitute(pitch_and_family)
    if charset in NATIVE_SUBSTITUTES:
        fixed = hinted_category(pitch_and_family) == "mono"
        return (FIXED_SUBSTITUTES if fixed else {}).get(charset, NATIVE_SUBSTITUTES[charset])
    return DEFAULT_FACES[hinted_category(pitch_and_family, charset)]


def exact_strike(strikes, height, character, width=None):
    """Whether one of raster ``strikes`` (cell height, internal leading and average width) is ``height`` pixels
    high, and where a ``width`` is asked, that wide on average.

    With ``character`` the height is the cell's less its internal leading. A
    request 2 pixels high also takes a strike of 3, under every raster
    default; no other height takes a strike one pixel off.
    """
    for cell, leading, average in strikes:
        size = cell - max(0, leading) if character else cell
        if (size == height or height == 2 and size == 3) and width in (None, average):
            return True
    return False


def keeps_family(requested, installed, *, first=False):
    """Whether an installed face keeps a request in a charset Windows does not define.

    Both arguments are pitch and family bytes. No face has such a charset, so
    the mapper's last pass weighs every installed face: the named face against
    the hinted family's default, which its name costs 9000. The mapper counts
    a missing family hint as Swiss, unless the face itself has no family. A tie
    goes to the face listed ``first``, as Arial is.
    """

    # Arial, Times New Roman and Courier New.
    default = min(9000 + mapper_class_cost(each, requested) for each in (0x22, 0x12, 0x31))
    named = mapper_class_cost(installed, requested)
    return named < default or (first and named == default)


# The families that bundled faces of their own stand in for.
BUNDLED_SYMBOLS = ("wingdings", "symbol")


def other_names(face) -> dict[str, int]:
    """What GDI finds a face by besides the name of its family, casefolded, and what each costs in its mapper: its family's
    name in another language and its own, as long as LOGFONT can hold. Raster faces have neither."""
    alias, own = (getattr(face, name, "")[:31].casefold() for name in ("family_alias", "full_name"))
    names = {alias: 1} | {own: 0}
    return {name: cost for name, cost in names.items() if name and name != face.family.casefold()}


def goes_by(face, name: str) -> bool:
    """Whether GDI finds a face by a casefolded name."""
    return name == face.family.casefold() or name in other_names(face)


def of_family(face, name: str) -> bool:
    """Whether a casefolded name is that of a face's family, in English or the other language."""
    return name in (face.family.casefold(), getattr(face, "family_alias", "")[:31].casefold())


def found_by(name: str, family: Iterable, others: Iterable) -> list:
    """Of the faces of a family and others with its name, those that GDI weighs: a family's name hides the same one in
    another language."""
    family = [*family]
    return family + [face for face in others if not (family and other_names(face)[name])]


def hints(request: FontRequest) -> tuple[int, bool]:
    """What a request says of the kind of face besides weight and slant. Any family will do for symbols."""
    return request.pitch_and_family & 0x73, request.charset == 2


def class_cost(face, hinted: tuple[int, bool]) -> int:
    """The mapper's penalty for the pitch and family of a face, given the ``hints`` of a request."""
    requested, symbols = hinted
    if symbols and not requested & 0x70:
        requested |= face.pitch_and_family & 0x70
    return mapper_class_cost(face.pitch_and_family, requested)


def _key(face) -> tuple[str, int, bool]:
    """The family, weight and slant that a collection finds a face by."""
    return face.family.casefold(), face.weight, face.italic


def _stretched(face) -> tuple[bool, float]:
    """The place of the face's width among those that fonts of one name, weight and slant have."""
    return face.member.stretched if face.outline else (False, 0.0)


def _listed(faces) -> tuple[dict[tuple[str, int, bool], "FontFace | BitmapFontFace | StyledFace"], tuple]:
    """The faces by their keys, with the named styles of variable fonts where no other font has the same, and the rest.

    GDI never draws with the rest, but GDI+ goes by the weight that a font has in its family, which may be another.
    """
    listed, others = {}, []
    for face in faces:
        if face.outline and face.styles:
            continue
        # Of several widths the first stays, but of two that are the same the last.
        if _stretched(listed.setdefault(_key(face), face)) == _stretched(face):
            listed[_key(face)] = face
    for face in faces:
        for each in face.listed() if face.outline else ():
            if listed.setdefault(_key(each), each) is not each:
                others.append(each)
    return listed, tuple(others)


def _nearest(faces, weight, italic, hinted=None, name=None) -> "FontFace | BitmapFontFace":
    """The face of a family that costs GDI's mapper the least, where one that will be emboldened counts as bolder.

    ``hinted`` are the ``hints`` of the request, which tell apart faces that say different things of their class.
    Of faces that cost the same, one whose family has the ``name`` wins, then
    the one asked for, then one of the requested slant, then the first by
    ``usual_place``, then the one supplied first. The styles of a variable
    font are in the order of the font.
    """

    def cost(face):
        penalty = mapper_weight_cost(face.weight, weight, bold_from=face.bold_from)
        penalty += mapper_slant_cost(face.italic, italic) + (0 if hinted is None else class_cost(face, hinted))
        slanted, named = face.italic != italic, other_names(face).get(name)
        return (
            penalty + (named or 0),
            named is not None,
            slanted or face.weight != weight,
            slanted,
            0 if isinstance(face, StyledFace) else usual_place(face),
        )

    return _made(min(faces, key=cost))


def _made(face) -> TextFace:
    return face.face if isinstance(face, StyledFace) else face


class _Unavailable(Exception):
    """The collection has no face that Windows would draw a request with; it would draw ``substitute``."""

    def __init__(self, substitute, reason):
        super().__init__(substitute, reason)
        self.substitute, self.reason = substitute, reason


class Relations:
    """What fonts are to each other in their families, by what each is a member of."""

    def __init__(self, faces: Iterable):
        self.weights: dict[tuple, set[int]] = {}
        self.alike: dict[tuple, dict] = {}
        for face in faces:
            self.weights.setdefault(face.member.group, set()).add(face.member.weight)
            alike = self.alike.setdefault((face.listed_family.casefold(), face.member.family), {})
            alike.setdefault((face.member, face.italic), face)


class FontCollection:
    """Supplied faces and explicit aliases; never discover faces.

    Faces are outline ``FontFace`` objects or Windows raster faces,
    ``BitmapFontFace.from_path`` loading every face of a ``.fon`` module.

    A face that lacks the requested charset, or a raster face where the
    precision or the transform asks for outlines, gives way to the face
    Windows substitutes (``default_face``), as native GDI's mapper does. So
    does a family the collection lacks; that substitution is reported. Where
    the collection lacks the substitute too, a bundled face stands in for it
    and is reported: the Wingdings or Symbol fallback for those faces, and
    Liberation Sans for the others. A linked family the collection lacks is
    left out of the links, and reported.

    Of two faces that are equally near to a request, the one supplied first is
    drawn, as Windows draws the one installed first; the regular, bold, bold
    italic and italic faces of a family count in this order, however supplied.

    Each distinct substitution is recorded in ``substitutions`` and logged
    once, as a warning of the ``pillow_wmf`` logger; ``render`` lists those
    of a picture in its ``info["wmf_font_substitutions"]``.

    A character the selected face lacks draws its glyph 0 (``.notdef``) where
    native GDI does not take it from another font either (see
    ``letter_fallback``); ``missing_glyph="error"`` refuses such text instead.

    Text drawn before any font is selected, or with the stock font
    DEVICE_DEFAULT_FONT, uses ``default_font``; without one it uses the
    System stock font, as a native DC does.
    """

    # Whether whoever supplies the fonts names the faces that fill a face's gaps, so that
    # characters for private use mean the same in them.
    named_links = True

    def __init__(
        self,
        faces: Iterable[TextFace] = (),
        *,
        ansi_codepage: int = 1252,
        oem_codepage: int = 437,
        mac_codepage: int | None = None,
        aliases: Mapping[str, str] | None = None,
        fallbacks: Mapping[str, Iterable[str]] | None = None,
        missing_glyph: str = "notdef",
        synthesize_styles: bool = True,
        wingdings_fallback: bool = False,
        symbol_fallback: bool = False,
        default_font: FontRequest | FormatFont | None = None,
    ) -> None:
        if ansi_codepage not in CODEPAGE_BITS:
            raise ValueError(f"Unsupported ANSI environment: {ansi_codepage}")
        if oem_codepage not in OEM_CODECS and oem_codepage not in {874, 932, 936, 949, 950, 1258}:
            raise ValueError(f"Unsupported OEM environment: {oem_codepage}")
        if mac_codepage is not None and mac_codepage not in MAC_CODECS | MAC_DBCS_CODECS:
            raise ValueError(f"Unsupported Macintosh environment: {mac_codepage}")
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        self.ansi_codepage = ansi_codepage
        self.oem_codepage = oem_codepage
        self.mac_codepage = mac_codepage
        self.missing_glyph = missing_glyph
        self.synthesize_styles = synthesize_styles
        self.wingdings_fallback = wingdings_fallback
        self.symbol_fallback = symbol_fallback
        self.default_font = default_font.to_gdi("create_font") if hasattr(default_font, "to_gdi") else default_font
        # Decoding compares faces by identity: create each bundled face once.
        self._lock = Lock()
        self._wingdings_face = None
        self._symbol_face = None
        self._text_face = None
        self.substitutions: list[FontSubstitution] = []
        self.aliases = {name.casefold(): target.casefold() for name, target in (aliases or {}).items()}
        self.fallbacks = {name.casefold(): tuple(targets) for name, targets in (fallbacks or {}).items()}
        faces, known = tuple(faces), set()
        for face in faces:
            if (kind := (_key(face), _stretched(face))) in known:
                raise ValueError(f"Ambiguous font face: {face.family}")
            known.add(kind)
        self._faces, self._others = _listed(faces)
        self._others_named: dict[str, list] = {}
        for face in self._faces.values():
            for name in other_names(face):
                self._others_named.setdefault(name, []).append(face)
        if default_font is not None and self.supplied_face(default_font) is None:
            raise ValueError(f"Invalid default font: {self.face_name(default_font)!r} is not supplied")

    def realize(
        self,
        request: FontRequest,
        face: TextFace,
        scale: Scale,
        *,
        advanced: bool | Linear = False,
        aspect: Number = 1,
        compatible: bool = False,
        reflect: tuple[int, int] | None = None,
    ) -> "FontRun":
        """Realize ``face``; ``compatible`` keeps a vector face's GM_COMPATIBLE aspect under a world transform.

        ``reflect`` holds the signs ``(x, y)`` a vector face's strokes and an outline face's glyphs take on the device.
        """
        if not face.outline:
            strike = face.realize(
                request,
                scale,
                missing_glyph=self.missing_glyph,
                advanced=advanced,
                aspect=aspect,
                codepage=font_codepage(face.charset, self.ansi_codepage),
                **({"compatible": True} if compatible else {}),
                **({"reflect": reflect} if reflect else {}),
            )
            links, control_fallback, shaping = self._strike_links(request, face, strike)
            missing = None
            if shaping is not None or not links:
                missing = self._language_pack_face(request, face, strike, scale, shaping)
            return FontRun(strike, links, control_fallback, missing)
        options = {"advanced": advanced, "aspect": aspect, "reflect": reflect}
        faces = self._linked_faces(request, face)
        primary, linked = self._realize_linked(request, face, faces, scale, **options)
        fallback_faces = [f for f in faces if _shapes(f)]
        control_fallback = FontRun(primary) if faces else None
        if fallback_faces:
            # Shaping fallback preserves the realized cell, not the original
            # em request. Its GDI links follow the replacement's realized em.
            cell = Fraction(primary.ascent + primary.descent) / scale[1]
            raw_request = replace(request, height=cell)
            raw = fallback_faces[0].realize(raw_request, scale, missing_glyph=self.missing_glyph)
            raw_links = tuple(
                f.at_size(
                    raw.pixels_per_em,
                    width=raw.em_width if request.width else None,
                    quality=request.quality,
                    missing_glyph=self.missing_glyph,
                    escapement=request.escapement,
                    synthetic_bold=f.emboldened(request.weight),
                    synthetic_italic=bool(request.italic) and not f.italic,
                )
                for f in fallback_faces[1:]
            )
            control_fallback = FontRun(raw, raw_links)
        return FontRun(primary, linked, control_fallback)

    def nearest_strikes(
        self, request: FontRequest, face: BitmapFontFace, scale: Scale, *, square: bool = False
    ) -> BitmapFontFace | None:
        """The raster face of ``face``'s family whose strikes, weight and slant GDI's mapper costs least, or None.

        ``square`` leaves only strikes of the display's square aspect, as
        SetMapperFlags can ask.
        """
        charset, family = self._charset(request), face.family.casefold()
        candidates = [
            candidate
            for key, candidate in self._faces.items()
            if self.synthesize_styles and key[0] == family and candidate.raster and self._covers(candidate, charset)
        ] or [face]
        costs = []
        for order, candidate in enumerate(candidates):
            candidate = candidate.squared() if square else candidate
            cost = candidate and candidate.cost(request, scale)
            if cost is not None:
                costs.append((cost, order, candidate))
        return min(costs)[2] if costs else None

    def _realize_linked(self, request, face, faces, scale, **options):
        """An outline ``face`` and the ``faces`` linked to it, realized."""
        plain = {"missing_glyph": self.missing_glyph}
        primary = face.realize(request, scale, **plain, **options)
        cell = primary.alignment_cell or (primary.ascent, primary.descent)
        cell = Fraction(sum(cell)) / abs(scale[1])
        # The em before hinting rounds it to pixels.
        em = abs(face.em_height(request.height)) or Fraction(primary.pixels_per_em) / abs(scale[1])
        linked = (
            (link, link_request(request, face, link, cell, em, named=self.named_links), options if link.outline else {})
            for link in faces
        )
        return primary, tuple(link.realize(asked, scale, **plain, **more) for link, asked, more in linked)

    def _linked_faces(self, request, face):
        """The faces configured to fill a face's gaps. GDI links outline, symbol and vector faces, not raster ones."""
        faces = []
        name = face.family.casefold()
        for family in self.fallbacks.get(name) or self.fallbacks.get(name.removeprefix("@"), ()):
            fallback = self._select_face(family.casefold(), request, hinted=False, own_names=False)
            if fallback is None:
                # As where the registry links a font that is not installed.
                self._report(request, face, "linked font unavailable", requested=family)
            elif not fallback.raster:
                faces.append(self._facing(request, fallback))
        return faces

    def fallback_faces(self, request: FontRequest, face: TextFace, characters: Iterable[str]) -> Sequence[TextFace]:
        """The faces to try, in order, for ``characters`` that an outline ``face`` lacks. A symbol face takes none."""
        return () if face.symbol else self._linked_faces(request, face)

    def _strike_links(self, request, face, strike):
        """The links of a raster or vector strike, the run standing in for its control characters, and the
        first link that shapes, which stands in for the language pack's own fallback face.

        A link's cell is as high as a raster strike's ascent, or a vector
        strike's em, and as wide on average as a fixed-pitch raster strike.
        The language pack instead sizes its fallback for control characters
        from the strike's cell (``_language_pack_size``). Glyphs of a turned
        vector run take no link.
        """
        if strike.matrix is not None:
            return (), None, None
        if face.vector:
            height, width = rounded(strike.vertical * character_height(strike.font)), 0
        else:
            height, width = strike.ascent, (strike.cell_width or 0) * strike.horizontal
        faces = self._linked_faces(request, face)
        links = tuple(
            f.realize(replace(request, height=height, width=width), (1, 1), missing_glyph=self.missing_glyph)
            for f in faces
        )
        shaping = next((f for f in faces if _shapes(f)), None)
        if shaping is None:
            return links, None, None
        sized = self._language_pack_size(shaping, request, strike, strike.ascent + strike.descent, width)
        return links, FontRun(sized), shaping

    def _language_pack_size(self, shaping, request, strike, height, width):
        """``shaping`` realized as the language pack's fallback for a raster or vector strike.

        From a device ``height``, it scales by the ratio, in 1024ths, that
        brings its ascent or descent to the strike's, the baseline free to
        move by a pixel: the smaller, at least three quarters, and only when
        it is more than about a fortieth from one.
        """
        whole = replace(request, height=height, width=width)
        sized = shaping.realize(whole, (1, 1), missing_glyph=self.missing_glyph)
        if sized.ascent > 0 and sized.descent > 0 and strike.descent > 0:
            over, under = strike.ascent * 1024 // sized.ascent, strike.descent * 1024 // sized.descent
            step = (over < under) - (over > under)
            if step:
                over = (strike.ascent + step) * 1024 // sized.ascent
                under = (strike.descent - step) * 1024 // sized.descent
            ratio = max(min(over, under), 768)
            if not 1000 <= ratio <= 1048:
                whole = replace(whole, height=int(Fraction(height * ratio, 1024)), width=width * ratio // 1024)
                sized = shaping.realize(whole, (1, 1), missing_glyph=self.missing_glyph)
        return sized

    def _language_pack_face(self, request, face, strike, scale, shaping=None):
        """A call giving the run the language pack draws a strike's missing text in, or None.

        That is the first link that shapes, else Microsoft Sans Serif, sized
        by ``_language_pack_size`` from the request's device height (the
        strike's cell for the default height). The system face is looked up,
        and a stand-in reported, only once text needs it; one that is no
        outline face leaves the text to the strike.
        """
        if strike.matrix is not None:
            return None
        width = 0 if face.vector else (strike.cell_width or 0) * strike.horizontal
        if request.height:
            height = device_pixels(request.height, scale[1])
            height = -height if request.height < 0 else height
        else:
            height = strike.ascent + strike.descent
        found = []

        def realized():
            if not found:
                chosen, sized = shaping, request
                if chosen is None:
                    sized = replace(request, face_name=LANGUAGE_PACK_FACE, charset=0, underline=False, strikeout=False)
                    chosen = self.resolve(sized)
                run = None
                if _shapes(chosen):
                    run = FontRun(self._language_pack_size(chosen, sized, strike, height, width))
                found.append(run)
            return found[0]

        return realized

    def layout_font(
        self,
        request: FontRequest,
        face: TextFace,
        scale: Scale,
        *,
        characters: Iterable[str] | None = None,
        advanced: bool | Linear = False,
        aspect: Number = 1,
        compatible: bool = False,
        reflect: tuple[int, int] | None = None,
    ) -> "FontRun":
        """Prepare a run; controlled fonts never depend on host discovery."""
        return self.realize(
            request, face, scale, advanced=advanced, aspect=aspect, compatible=compatible, reflect=reflect
        )

    def resolve(self, request: FontRequest | None, *, outline: bool = False, scale: Scale | None = None) -> TextFace:
        """The face drawing ``request``; ``outline`` when the transform rules out a raster face.

        ``scale`` is the device pixels of a logical unit, across and down;
        with it a missing family can give way to a raster face, as
        ``raster_default`` describes.

        Where the collection lacks the face Windows would draw with, a
        bundled face stands in for it, and the substitution is reported.
        """
        request = self._request(request)
        try:
            return self._supplied(request, outline, scale=scale)
        except _Unavailable as missing:
            face = self._stand_in(missing.substitute, request)
            self._report(request, face, missing.reason)
            return face

    def supplied_face(
        self, request: FontRequest | None, *, outline: bool = False, own_names: bool = True
    ) -> TextFace | None:
        """The face ``resolve`` draws ``request`` with, where the collection has the requested family.

        None where it lacks the family, or the face Windows would substitute for it, and another stands in. Without
        ``own_names`` it is found by that of its family alone.
        """
        try:
            return self._supplied(self._request(request), outline, families=False, own_names=own_names)
        except _Unavailable:
            return None

    @property
    def device_default_font(self) -> FontRequest:
        """The stock font DEVICE_DEFAULT_FONT, which an EMF starts with: the configured default, else System."""
        return self.default_font if self.default_font is not None else STOCK_FONTS[DEVICE_DEFAULT_FONT]

    def _request(self, request):
        """The request, or the default for text drawn before any font is selected."""
        if request is not None:
            return request
        return self.default_font if self.default_font is not None else DEFAULT_FONT

    def realized_request(self, request: FontRequest) -> FontRequest:
        """The font GDI realizes for a selected one.

        Under OUT_PS_ONLY_PRECIS GDI realizes the requested family only where
        it has PostScript outlines. Any other request, a TrueType, raster or
        vector family or a missing one, realizes the System stock font,
        whatever the height, weight and slant asked: no default face has
        PostScript outlines.
        """
        ps_only = request.out_precision == OUT_PS_ONLY_PRECIS and not isinstance(request, StockFont)
        return DEFAULT_FONT if ps_only and not self.has_postscript_family(request) else request

    def has_postscript_family(self, request: FontRequest) -> bool:
        """Whether the collection's faces of the requested family have PostScript (CFF) outlines."""
        faces = self._named_faces(self._aliased(self.face_name(request)))
        return any(face.outline and not face.truetype for face in faces)

    def raster_default(self, request: FontRequest, scale: Scale) -> tuple[str, BitmapFontFace | None] | None:
        """The raster face Windows' mapper draws a missing family in, and the collection's face of it; or None.

        Unless the request's weight is exactly that of a default face's style,
        or its precision is an outline-only one, the mapper takes the first
        raster face its table names for the hints that has a strike exactly as
        high as the request, at any quality, and in the ANSI and DEFAULT
        charsets only. A request with a width takes only a strike whose
        average width is that width, in device pixels. Where the collection
        lacks the face, its strikes are those Windows installs, and the face is
        None. Their average widths are not kept: where one is as high as a
        request with a width, the raster face Windows draws is not known, and
        None is given.
        """
        charset = self._charset(request)
        if request.weight in DEFAULT_WEIGHTS or request.out_precision in OUTLINE_PRECISIONS or charset not in (0, 1):
            return None
        height = device_pixels(request.height, scale[1]) if request.height else DEFAULT_HEIGHT
        width = device_pixels(request.width, scale[0]) if request.width else None
        for family in RASTER_DEFAULTS[hinted_category(request.pitch_and_family, charset)]:
            key = family.casefold()
            face = self._raster_face(key, request)
            if face is not None:
                strikes = [(font.pixel_height, font.internal_leading, font.average_width) for font in face.strikes]
            else:
                strikes = [(cell, leading, None) for cell, leading in WINDOWS_RASTER_STRIKES[key]]
                if exact_strike(strikes, height, request.height < 0):
                    return None if width else (family, None)
                continue
            if exact_strike(strikes, height, request.height < 0, width):
                return family, face
        return None

    def _raster_face(self, family, request):
        """The collection's raster face of a family, in the style nearest to a request, or None."""
        face = self._select_face(self._aliased(family), request)
        return face if face and face.raster else None

    def _supplied(self, request, outline, *, families=True, missing=False, scale=None, own_names=True):
        """The supplied face Windows' mapper draws ``request`` with.

        A missing family gives way to the one Windows substitutes, unless
        ``families`` is false or the family is that substitute (``missing``).
        Raises ``_Unavailable`` with the face Windows would draw where the
        collection has none to draw with.
        """
        family = self._aliased(self.face_name(request))
        weight = request.weight or 400
        face = self._select_face(family, request, own_names=own_names)
        if face is None and (
            (weight, bool(request.italic)) == (400, False) or self.synthesize_styles and weight in (400, 700)
        ):
            face = self._bundled_face(family)
        if face is None and family in BUNDLED_SYMBOLS:
            raise _Unavailable(family, "bundled font")
        if face is None:
            # The mapper turns to the default its charset and hints name.
            substitute = self._substitute(request)
            if not families or missing or self._aliased(substitute) == family:
                raise _Unavailable(substitute, "bundled font")
            raster = None if outline or scale is None else self.raster_default(request, scale)
            if raster is not None and raster[1] is not None:
                if family:
                    self._report(request, raster[1], "family")
                return raster[1]
            face = self._supplied(replace(request, face_name=substitute), outline, missing=True)
            face = self._facing(request, face)
            # Without a name no family is missing, and this is the face Windows draws.
            if family or raster is not None:
                self._report(request, face, "family" if raster is None else f"family; Windows draws {raster[0]!r}")
            return face
        if not face.outline and (outline or request.out_precision in OUTLINE_PRECISIONS):
            # Outline-only precisions refuse raster and vector faces, transforms raster ones.
            substitute = self._outline_substitute(request, outline)
            face = self._select_face(self._aliased(substitute), request)
            if face is None:
                face = self._bundled_face(substitute.casefold())
            if face is None:
                raise _Unavailable(substitute, f"raster face; Windows substitutes {substitute!r}")
            face = self._facing(request, face)
        if self._keeps(request, face):
            return face
        substitute = self._substitute(request)
        replacement = self._select_face(self._aliased(substitute), request)
        if replacement is None:
            replacement = self._bundled_face(substitute.casefold())
        if replacement is None:
            raise _Unavailable(substitute, f"charset {self._charset(request)}; Windows substitutes {substitute!r}")
        return self._facing(request, replacement)

    def _stand_in(self, family, request=None):
        """The bundled face standing in for a family Windows would draw with: a symbol fallback, or Liberation Sans."""
        family = family.casefold()
        if family == "webdings":
            # Only Webdings has no bundled stand-in; the Roman Symbol suits a Roman hint.
            roman = request is not None and request.pitch_and_family & 0x70 == 0x10
            family = "symbol" if roman else "wingdings"
        with self._lock:
            if family == "wingdings":
                if self._wingdings_face is None:
                    self._wingdings_face = FontFace.bundled_wingdings()
                return self._wingdings_face
            if family == "symbol":
                if self._symbol_face is None:
                    self._symbol_face = FontFace.bundled_symbol()
                return self._symbol_face
            if self._text_face is None:
                self._text_face = FontFace.bundled_sans()
            return self._text_face

    def _report(self, request, face, reason, *, requested=None):
        self.record(FontSubstitution(self.face_name(request) if requested is None else requested, face.family, reason))

    def record(self, record: FontSubstitution) -> None:
        """Record and log a substitution once, and list it with those of the picture being drawn."""
        with self._lock:
            new = record not in self.substitutions
            if new:
                self.substitutions.append(record)
        if new and record.selected:
            logger.warning("Font substitution: %r drawn with %r (%s)", record.requested, record.selected, record.reason)
        elif new:
            logger.warning("Font %r: %s", record.requested, record.reason)
        drawn = drawn_substitutions.get()
        if drawn is not None and record not in drawn:
            drawn.append(record)

    def report_missing(self, request: FontRequest, face: TextFace) -> None:
        """A face lacks characters that are drawn with its glyph 0. That is no substitution in supplied fonts."""

    def report_unshaped(self, request: FontRequest, face: TextFace, lack: str) -> None:
        """Record that a face draws its own letters or digits of a script, where Windows takes another's for its lack."""
        self._report(request, face, f"{lack}; Windows draws another font")

    def report_fallback(self, request: FontRequest, face: TextFace) -> None:
        """Another face draws characters that the requested one lacks. Supplied fonts choose that themselves."""

    def installed_face(self, family: str, request: FontRequest) -> FontFace | None:
        """The outline face of a family by its name, in the style nearest to a request, or None.

        Aliases apply, but no other family stands in.
        """
        face = self._select_face(self._aliased(family), request, hinted=False, own_names=False)
        return face if face and face.outline else None

    def covering_face(
        self, request: FontRequest, *codepoints: int, able: Callable[[FontFace], bool] | None = None
    ) -> FontFace | None:
        """A face for a character where Windows' own fallback finds none. Supplied fonts have none."""
        return None

    def filling_face(self, request: FontRequest, face: FontFace, codepoint: int) -> FontFace | None:
        """The link of an outline ``face``, or the fuller font of its family, that has a character it lacks.

        A document's part of a font may leave its other letters to the host's.
        """
        fuller = self.covering_face(request, codepoint)
        if fuller and fuller.family == face.family:
            return fuller
        return next((link for link in self._linked_faces(request, face) if link.cmap.get(codepoint)), None)

    def lent_face(
        self,
        request: FontRequest,
        family: str,
        codepoints: Collection[int],
        able: Callable[[TextFace], bool] | None = None,
        kept: bool = False,
    ) -> tuple[str, TextFace] | None:
        """The family and face the language pack draws characters in that a text's own font lacks or can't lay out.

        Windows' own ``family`` for them is taken even without them, as it then draws its missing glyph, unless
        ``missing_glyph`` is "error". The font that Windows has for most stands in for it only where it has them all and
        is ``able`` to lay them out, and so does the one that ``resolve`` draws western text in, unless the text's own
        font has them, which are ``kept`` then. None where no font does.
        """
        asked = replace(request, charset=1, underline=False, strikeout=False)
        if (face := self.installed_face(family, asked)) and (
            self.missing_glyph != "error" or all(map(face.cmap.get, codepoints))
        ):
            return family, face
        asked = replace(asked, face_name=LANGUAGE_PACK_FACE, charset=0)
        face = self.installed_face(LANGUAGE_PACK_FACE, asked)
        plain = face or (None if kept or self.missing_glyph == "error" else self._stand_in_text(asked))
        if plain is None or not all(map(plain.cmap.get, codepoints)) or (able and not able(plain)):
            return None
        return LANGUAGE_PACK_FACE, face or self.resolve(asked, outline=True)

    def stand_in_face(
        self, request: FontRequest, codepoints: Collection[int], able: Callable[[TextFace], bool] | None = None
    ) -> tuple[str, TextFace] | None:
        """The family and face of ``covering_face`` for characters that a text's own font lacks or can't lay out."""
        face = self.covering_face(replace(request, charset=1), *codepoints, able=able)
        if face is None:
            return None
        self.report_fallback(request, face)
        return face.family, face

    def _stand_in_text(self, request):
        """The face that ``resolve`` draws a missing family of western text in, without a report."""
        substitute = self._aliased(self._substitute(request))
        return self._select_face(substitute, request) or self._stand_in("")

    def _bundled_face(self, family):
        """The packaged stand-in for a Windows symbol family, where the collection enables it."""
        if family == "wingdings" and self.wingdings_fallback or family == "symbol" and self.symbol_fallback:
            return self._stand_in(family)
        return None

    def symbolic(self, face: TextFace) -> bool:
        """Whether the face's characters are symbol codes, not text."""
        return face.symbol or face is self._wingdings_face

    def _undefined(self, charset):
        """Whether the charset is a value Windows gives no meaning."""
        return charset not in TEXT_CHARSETS and charset not in (1, 2, 254, 255) and self._mac_page(charset) is None

    def _mac_page(self, charset):
        return self.mac_codepage if charset == 77 else None

    def _substitute(self, request):
        """The face Windows' mapper turns to when the requested one lacks the charset."""
        return default_face(self._charset(request), request.pitch_and_family)

    def _outline_substitute(self, request, outline):
        """The face Windows' mapper turns to where the transform or the precision rules out a raster one."""
        if request.out_precision == OUT_PS_ONLY_PRECIS and not outline:
            return "System"
        return self._substitute(request)

    def _keeps(self, request, face):
        """Whether the mapper keeps ``face`` for the request's charset rather than substituting."""
        charset = self._charset(request)
        if self._covers(face, charset):
            return True
        # Windows overlooks the charset of families named Symbol, and keeps
        # an installed symbol face for a charset it does not define.
        return self.face_name(request).casefold().startswith("symbol") or (
            face is self._wingdings_face and self._undefined(charset) and keeps_family(request.pitch_and_family, 2)
        )

    def _covers(self, face, charset):
        """Whether Windows lists ``charset`` among the face's own."""
        if not face.outline:
            return charset in (1, face.charset)  # Raster and vector fonts have one charset.
        if charset == 254:
            return True  # The UTF-8 extension keeps any face.
        if charset == 1:
            return True  # DEFAULT_CHARSET takes whatever the face has.
        if self.symbolic(face):
            return charset == 2
        if charset == 2:
            return False
        if self._undefined(charset):
            return False
        codepage, bit = self._encoding_for(charset)
        coverage = 1 << bit
        if charset == 255:
            page_bit = OEM_COVERAGE_BITS.get(codepage, CODEPAGE_BITS.get(codepage))
            if page_bit is not None:
                coverage |= 1 << page_bit
        return bool(face.codepages & coverage)

    def _first_charset(self, face):
        """The charset the face's own list starts with: the system's where the face has it."""
        if self.symbolic(face):
            return 2
        if not face.outline:
            return face.charset
        system = next(charset for charset, (page, _) in TEXT_CHARSETS.items() if page == self.ansi_codepage)
        listed = DRIVER_CHARSETS if system in UNPROMOTED_CHARSETS else (system, *DRIVER_CHARSETS)
        # A face that lists none takes the system code page.
        return next((charset for charset in listed if face.codepages >> TEXT_CHARSETS[charset][1] & 1), 1)

    def _realized_charset(self, request, face):
        """The charset text decodes in: the request's, or the one the selected face realizes instead."""
        charset = self._charset(request)
        if self._keeps(request, face):
            if charset == 1:
                covered = face.codepages >> CODEPAGE_BITS[self.ansi_codepage] & 1 and not self.symbolic(face)
            else:
                covered = self._covers(face, charset)
            return charset if covered else self._first_charset(face)
        # The face Windows substitutes, or one standing in for it.
        if charset == 2 or self.symbolic(face) or self._undefined(charset):
            return self._first_charset(face)
        return charset

    def carrying(self, faces: Iterable[FontFace]) -> "FontCollection":
        """This collection with the faces that a file has, which come before those here. Both record substitutions."""
        carrying = copy(self)
        faces, others = _listed(tuple(faces))
        carrying._faces, carrying._others = self._faces | faces, (*others, *self._others)
        families = {family for family, _, _ in faces}
        vars(carrying).pop("_relations", None)
        carrying.aliases = {name: target for name, target in self.aliases.items() if name not in families}
        return carrying

    @cached_property
    def _relations(self) -> Relations:
        # DirectWrite lists no default design beside named styles.
        faces = (*self._faces.values(), *self._others)
        return Relations(face for face in faces if face.outline and not getattr(face, "styles", ()))

    def _related(self, member: Member) -> Relations:
        """The relations of the fonts among which are all those of the member's family."""
        return self._relations

    def heaviest(self, member: Member) -> int:
        """The greatest weight that a family has in the width and slope of one of its fonts."""
        return max(member.weight, *self.weights(member, member.slope))

    def weights(self, member: Member, slope: int) -> Collection[int]:
        """The weights that a family has in the width of one of its fonts and in a slope."""
        return self._related(member).weights.get(replace(member, slope=slope).group, (0,))

    def alike(self, face: FontFace, family: str = "") -> dict:
        """The fonts that GDI+ has by the name of one, by what they are in the family and whether GDI has them as italic.

        With the name of a ``family`` they are those of the same font that GDI+ has by that name, if any.
        """
        own, family = face.listed_family.casefold(), (family or face.listed_family).casefold()
        found = self._related(face.member).alike.get((family, face.member.family), {})
        return found | {(face.member, face.italic): face} if family == own else found

    def face_alike(self, face: FontFace, kind: tuple[Member, bool], family: str = "") -> FontFace:
        """The one of these that is of a kind."""
        return _made(self.alike(face, family)[kind])

    def slanted_alike(self, face: FontFace, request: FontRequest) -> FontFace:
        """The outline font with the name of one that has the slant of a request, or the font itself if none has.

        GDI+ looks for the slant first, where to GDI the weight matters more.
        """
        italic = bool(request.italic)
        faces = {} if face.italic == italic else self._family_faces(face.family.casefold())
        faces = [each for (_, slanted), each in faces.items() if each.outline and slanted == italic]
        return _nearest(faces, request.weight or 400, italic) if faces else face

    def __getstate__(self):
        return {key: value for key, value in vars(self).items() if key != "_lock"}

    def __setstate__(self, state):
        vars(self).update(state)
        self._lock = Lock()

    def _aliased(self, name):
        """The casefolded family that a name stands for; an alias holds for the vertical faces of its family too."""
        family = name.casefold()
        if family.startswith("@") and family not in self.aliases:
            return f"@{self._aliased(family[1:])}"
        return self.aliases.get(family, family)

    def _facing(self, request, face):
        """The vertical face of ``face`` for a request by a name with an @ before it, if it has one; else ``face``."""
        vertical = face.vertical_face if self.face_name(request).startswith("@") else None
        return face if vertical is None else vertical

    def _family_faces(self, family):
        """The faces of a family by weight and slant. Of outline fonts, a name with an @ gives the vertical ones."""
        faces = {key[1:]: face for key, face in self._faces.items() if key[0] == family}
        if faces or not family.startswith("@"):
            return faces
        level = self._family_faces(family[1:])
        return {style: face.vertical_face for style, face in level.items() if face.vertical_face is not None}

    def _named_faces(self, name):
        """The faces that GDI finds by a name. Of outline fonts, one with an @ gives the vertical ones."""
        if name.startswith("@") and not (faces := self._family_faces(name)):
            faces = (face.vertical_face for face in self._named_faces(name[1:]))
            return [face for face in faces if face is not None]
        return found_by(name, self._family_faces(name).values(), self._others_named.get(name, ()))

    def _select_face(self, name, request, *, hinted=True, own_names=True):
        """The face that GDI's mapper takes for a name. Realization simulates the missing bold or italic."""
        weight, italic = request.weight or 400, bool(request.italic)
        faces, level = self._named_faces(name), name.removeprefix("@")
        if not own_names:
            faces = [face for face in faces if of_family(face, name) or of_family(face, level)]
        if not self.synthesize_styles:
            faces = [face for face in faces if (face.weight, face.italic) == (weight, italic)]
        return _nearest(faces, weight, italic, hints(request) if hinted else None, level) if faces else None

    def _charset(self, request):
        # GDI realizes SYMBOL_CHARSET for the legacy family named Symbol, not
        # for arbitrary symbol-cmap fonts (including Wingdings).
        family = self.face_name(request)
        return 2 if family.casefold() == "symbol" and request.charset != 254 else request.charset

    def face_name(self, request: FontRequest) -> str:
        """Resolve a logical name, or a legacy name in this ANSI environment."""
        name = request.face_name
        if isinstance(name, str):
            return name.split("\0", 1)[0]
        data = name.data if isinstance(name, EncodedFaceName) else name
        return decode_codepage(data.split(b"\0", 1)[0], self.ansi_codepage).text

    def _encoding_for(self, charset):
        if charset == 1:
            return self.ansi_codepage, CODEPAGE_BITS[self.ansi_codepage]
        if charset == 255:
            return self.oem_codepage, 30
        if self._mac_page(charset) is not None:
            return self.mac_codepage, 29
        if charset == 254:
            return UTF8_CODEPAGE, None  # The Windows UTF-8 extension.
        if encoding := TEXT_CHARSETS.get(charset):
            return encoding
        # Charsets Windows does not define decode as the substitute's first charset.
        raise ValueError(f"Charset {charset} has no code page")

    def decode(self, request: FontRequest, face: TextFace, data: bytes) -> str:
        return self.decode_run(request, face, data).text

    def decode_run(self, request: FontRequest, face: TextFace, data: bytes) -> DecodedText:
        """The characters that select the face's glyphs: symbol codes on a symbol face, else Unicode text."""
        if not (face.outline or face.symbol):
            # The realized face's charset decodes the text.
            return decode_codepage(data, font_codepage(face.charset, self.ansi_codepage))
        charset = self._realized_charset(request, face)
        if charset == 2:
            return DecodedText.single_byte(self.symbol_text(face, data.decode("latin-1")))
        decoded = decode_codepage(data, self._encoding_for(charset)[0])
        return replace(decoded, text=self.symbol_text(face, decoded.text)) if self.symbolic(face) else decoded

    def symbol_text(self, face: TextFace, text: str) -> str:
        """Characters as a symbol face's own: codes below U+0100 reach the glyphs at U+F000-U+F0FF."""
        if face is not self._wingdings_face:
            return "".join(chr(0xF000 | ord(c)) if ord(c) < 0x100 else c for c in text)
        characters = []
        for symbols, group in groupby(text, lambda c: ord(c) < 0x100 or 0xF000 <= ord(c) <= 0xF0FF):
            run = "".join(group)
            characters.append(decode_wingdings(bytes(ord(c) & 0xFF for c in run)) if symbols else run)
        return "".join(characters)

    def recorded_text(self, request: FontRequest, face: TextFace, data: bytes) -> str:
        """The Unicode text a metafile records for ANSI bytes: the code page's, not the face's, on a symbol face."""
        if self.symbolic(face):
            return decode_codepage(data, UTF8_CODEPAGE if self._charset(request) == 254 else SYMBOL_CODEPAGE).text
        return self.decode_run(request, face, data).text


def _shapes(face):
    """Whether a linked face can stand in for a run: an outline text face, not a symbol or vector one."""
    return face.outline and not face.symbol


@dataclass(frozen=True)
class FontRun:
    """Use base line metrics, selecting supplied fallback faces only for holes."""

    primary: RasterFont
    fallbacks: tuple[RasterFont, ...] = ()
    control_fallback: "FontRun | None" = None
    # A raster or vector strike's language pack fallback for text: a call
    # giving its run, or None.
    missing_fallback: "Callable[[], FontRun | None] | None" = field(default=None, compare=False)
    # As ``FontCollection.named_links``.
    named_links: bool = True

    ascent = property(attrgetter("primary.ascent"))
    descent = property(attrgetter("primary.descent"))
    alignment_cell = property(attrgetter("primary.alignment_cell"))
    break_character = property(attrgetter("primary.break_character"))
    decorations = property(attrgetter("primary.decorations"))
    background_cell = property(attrgetter("primary.background_cell"))
    background_overhang = property(attrgetter("primary.background_overhang"))
    placement = property(attrgetter("primary.placement"))
    transform = property(attrgetter("primary.transform"))
    fractional_advances = property(attrgetter("primary.fractional_advances"))
    bold_overflow = property(attrgetter("primary.bold_overflow"))
    opaque_cell = property(attrgetter("primary.opaque_cell"))

    def is_break(self, index):
        return self.primary.is_break(index)

    def breaks(self, character):
        """Whether justification widens a character, which the font itself draws."""
        if ord(character) == self.break_character:
            return True
        return self.primary.breaks(character) and not self.fallbacks and not self._leaves(character)

    def glyph(self, character, max_pixels):
        return self.shape(character, max_pixels)[0]

    def glyph_index(self, index, max_pixels):
        return self.primary.glyph_index(index, max_pixels)

    def shape(self, characters, max_pixels, *, raw=False):
        """Shape SBCS control runs before choosing masks and advances.

        A control run containing an unshapable character falls back to raw
        character output. Its formerly invisible controls then participate in
        font linking too. Separators terminate runs; they are not tab stops or
        multiline layout commands. Paired advances request raw glyph output,
        bypassing the control-run shaper without disabling font linking.
        """
        if isinstance(self.primary, CodedGlyphs):
            return self._strike_glyphs(characters, max_pixels, raw)
        if self.primary.symbol:
            if raw or not isinstance(self.primary, RasterFont):
                return self.primary.shape(characters, max_pixels)
            return self._symbol_glyphs(characters, max_pixels)
        if raw:
            return tuple(self._linked_glyph(c, max_pixels) for c in characters)
        glyphs = []
        for kind, group in groupby(characters, key=_text_run_kind):
            run = "".join(group)
            if kind == "text":
                glyphs.extend(self._linked_glyph(c, max_pixels) for c in run)
                continue
            cmap = self.primary.cmap
            missing = [c for c in run if not blank_control(c, cmap) and not cmap.get(ord(c))]
            fallback = self
            if missing and self.fallbacks:
                fallback = self.control_fallback or FontRun(self.fallbacks[0], self.fallbacks[1:])
            # Uniscribe accepts DEL's default glyph; it does not make an
            # otherwise shapeable control run switch to raw character output.
            if any(c != "\x7f" for c in missing):
                # GDI suppresses linking for a suffix made entirely of C1
                # controls, not for a C1 character preceding another class.
                link_end = len(run.rstrip(C1_CONTROLS))
                glyphs.extend(
                    fallback._linked_glyph(c, max_pixels, replacement="\u30fb")
                    if i < link_end
                    else fallback.primary.glyph(c, max_pixels)
                    for i, c in enumerate(run)
                )
            else:
                glyphs.extend(
                    Glyph((0, 0), (0, 0), b"", 0) if blank_control(c, cmap) else fallback.primary.glyph(c, max_pixels)
                    for c in run
                )
        return tuple(glyphs)

    def _strike_glyphs(self, characters, max_pixels, raw):
        """Shape a raster or vector face's run, taking from its links what the strike lacks.

        In a run the language pack takes, text it does not find, the
        default character's code among it, comes from its fallback face:
        the first link that shapes, else the system face.
        """
        glyphs = []
        for character in characters:
            fallback = None if raw else self._language_pack_fallback(character)
            if fallback is not None:
                glyphs.append(fallback.primary.glyph(character, max_pixels))
            elif not self.fallbacks or self.primary.finds(character, raw=raw):
                glyphs += self.primary.shape(character, max_pixels, raw=raw)
            elif raw or not is_control(character):
                glyphs.append(self._linked_glyph(character, max_pixels))
            elif blank_control(character, {}):
                glyphs.append(BLANK)
            else:
                glyphs.append((self.control_fallback or self).primary.glyph(character, max_pixels))
        return tuple(glyphs)

    def _leaves(self, character):
        """Whether the language pack does not find a character in a strike and takes it from another font."""
        strike = self.primary
        if not strike.scripted or is_control(character) or private_use(ord(character)) or character == WORD_JOINER:
            return False
        return self.missing_fallback is not None and not strike.finds(character)

    def _language_pack_fallback(self, character):
        """The run drawing a character the language pack does not find in a strike; None for the strike's own."""
        return self.missing_fallback() if self._leaves(character) else None

    def _symbol_glyphs(self, characters, max_pixels):
        """Shape a symbol face's run: separators take no room, and other control codes without a glyph one em."""
        em = round(self.primary.em_width) or self.primary.pixels_per_em

        def glyph(character):
            code = ord(character) & 0xFF if 0xF000 <= ord(character) < 0xF100 else ord(character)
            if code >= 0x20:
                return self.primary.glyph(character, max_pixels)
            if chr(code) in BLANK_CONTROLS:
                return Glyph((0, 0), (0, 0), b"", 0)
            if self.primary.cmap.get(0xF000 | code):
                return self.primary.glyph(character, max_pixels)
            return Glyph((0, 0), (0, 0), b"", em)

        return tuple(map(glyph, characters))

    def _linked_glyph(self, character, max_pixels, *, replacement=None):
        codepoint = ord(character)
        if self.primary.cmap.get(codepoint):
            return self.primary.glyph(character, max_pixels)
        for fallback in self.fallbacks if self.named_links or not private_use(codepoint) else ():
            if fallback.cmap.get(codepoint):
                glyph = fallback.glyph(character, max_pixels)
                # GDI's linked-font lookup rejects zero-advance candidates,
                # even when their cmap contains the requested character.
                if glyph.advance:
                    # The cell of a stand-in isn't that of the font which GDI would link.
                    return self._aligned(glyph, fallback) if self.named_links else glyph
        if replacement is not None:
            # Raw GDI output retries the linking chain with the default link
            # character (Katakana middle dot) before using the base .notdef.
            codepoint = ord(replacement)
            for fallback in (self.primary, *self.fallbacks):
                if fallback.cmap.get(codepoint):
                    glyph = fallback.glyph(replacement, max_pixels)
                    if glyph.advance:
                        return glyph
        return self.primary.glyph(character, max_pixels)

    def _aligned(self, glyph, link):
        """The glyph of a link moved to where the font's cell begins, as GDI draws it if both cells are as high."""
        if not (isinstance(self.primary, RasterFont) and isinstance(link, RasterFont)):
            return glyph
        own, other = (font.alignment_cell or (font.ascent, font.descent) for font in (self.primary, link))
        growth = cell_growth(own, other)
        if any(growth):
            return replace(glyph, growth=growth)
        # The two cells are as high, or the link's is within the font's and stays on the baseline.
        return glyph.lowered(int(other[0] - own[0])) if sum(own) == sum(other) else glyph


def _text_run_kind(character):
    if character in "\t\n\v\r\x1c\x1d\x1e\x1f\x85":
        return character
    return "control" if is_control(character) else "text"
