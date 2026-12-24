"""PostScript Type 1 fonts as OpenType ones with the same outlines, which all that draws text can read.

Windows has such a font in two files: the outlines, and the metrics, which also have the name that its fonts are listed
by. A multiple master font has several designs, and may be asked for any between them.
"""

import re
import struct
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from io import BytesIO
from itertools import product
from math import hypot, prod

from fontTools import agl
from fontTools.encodings.StandardEncoding import StandardEncoding
from fontTools.misc.roundTools import otRound

from .binary import FormatError
from .bitmap_font import font_codepage
from .budget import WorkClock
from .font_tables import reading_font
from .type1_design import master_shares
from .type1_outlines import REACH, Type1Glyph, Type1Outlines
from .type1_program import PROCEDURES, Type1Program
from .type1_stroke import stroked, thinly_stroked

METRICS_VERSION, SYMBOL = 0x100, 2
STROKED = 2  # The PaintType of a font whose letters are lines.
# What precedes the name of the metrics' device: the version, the size, a notice, then the metrics themselves.
METRICS = struct.Struct("<HI60s7H3BHB2HB2H4BH4I")
EXTENDED = METRICS.size + 2
# Characters whose glyphs have the names of others, as in FreeType.
SHARED = {
    0x394: "Delta",
    0x3A9: "Omega",
    0x2215: "fraction",
    0xAD: "hyphen",
    0x2C9: "macron",
    0x3BC: "mu",
    0x2219: "periodcentered",
    0xA0: "space",
    0x21A: "Tcommaaccent",
    0x21B: "tcommaaccent",
}
WEIGHTS = {
    "thin": 100,
    "extralight": 200,
    "ultralight": 200,
    "light": 300,
    "book": 400,
    "medium": 500,
    "demi": 600,
    "demibold": 600,
    "semibold": 600,
    "bold": 700,
    "extrabold": 800,
    "ultrabold": 800,
    "heavy": 900,
    "black": 900,
}
GLYPHS = 0xFFFF
EPOCH = 0x7C25B080  # The start of 1970, as OpenType counts: a font has to be of some time.
# In units of about 10 nanoseconds, as a ``WorkClock`` counts: what each glyph takes besides its outline.
GLYPH_WORK = 8000
# The entries that hints go by: heights that stand for one, with how many numbers there may be, and usual stems.
ZONES = {"BlueValues": 14, "OtherBlues": 10, "FamilyBlues": 14, "FamilyOtherBlues": 10}
STEMS = ("StemSnapH", "StemSnapV")
SINGLE = ("StdHW", "StdVW")
NUMBERS = ("BlueScale", "BlueShift", "BlueFuzz", "ForceBold", "LanguageGroup", "ExpansionFactor")


@dataclass(frozen=True)
class Type1Metrics:
    """What the file beside the outlines says about the font, in thousandths of the em."""

    family: str
    ascent: int
    descent: int
    leading: int
    weight: int
    italic: bool
    charset: int
    average_width: int
    # How thick the line through struck out text is, and how high.
    strikeout: tuple[int, int] | None

    @staticmethod
    def accepts(data: bytes) -> bool:
        # The signature of a TrueType font starts with the same two bytes, and would be the size of a huge file.
        version, size = struct.unpack_from("<HI", data) if len(data) >= METRICS.size else (0, 0)
        return version == METRICS_VERSION and size < 1 << 24

    @classmethod
    def read(cls, data: bytes) -> "Type1Metrics":
        _, _, _, _, _, _, _, ascent, _, leading, *more = METRICS.unpack_from(data)
        italic, _, _, weight, charset, _, height, _, average, _, _, _, _, _, _, _, face, _, _ = more
        # A name without an end has been cut off.
        name = data[face:end] if (end := data.find(b"\0", face)) > 0 < face else b""
        try:
            family = name.decode(f"cp{font_codepage(charset)}", "replace")
        except LookupError:
            family = name.decode("latin-1")
        # A record of what applications ask for has it, if the file goes on that far.
        extended = int.from_bytes(data[EXTENDED : EXTENDED + 4], "little")
        line = struct.unpack_from("<2h", data, extended + 44) if 0 < extended <= len(data) - 52 else (0, 0)
        strikeout = (line[1], line[0]) if line[1] > 0 else None
        return cls(family, ascent, max(height - ascent, 0), leading, weight, bool(italic), charset, average, strikeout)


def _weights(program: Type1Program, design: Sequence[int] | None, clock: WorkClock) -> Sequence[float]:
    """How much of each master a design has. Without one it is that of the font's own choice."""
    own = program.values.get(b"WeightVector", ())
    if design is None:
        return own
    places, maps = program.values.get(b"BlendDesignPositions"), program.values.get(b"BlendDesignMap")
    if not places or not maps:
        raise FormatError("The font of the design has no axes")
    if len(design) != len(maps):
        raise FormatError("The design does not have a value for each axis of its font")
    at = [_place(steps, value) for steps, value in zip(maps, design, strict=True)]
    ends = [sorted(set(axis)) for axis in zip(*places, strict=True)]
    if len(places) != len(own) or len(at) != len(ends):
        raise FormatError("The axes of the font are damaged")
    if len(set(map(tuple, places))) != len(places) or prod(map(len, ends)) != len(places):
        # Only the font's own procedures say how those are mixed whose masters stand between the others.
        procedures = [program.procedures.get(name) for name in PROCEDURES]
        if not all(procedures):
            raise FormatError("It has masters between the others, and does not say how they are mixed")
        within = [min(max(value, min(steps)[0]), max(steps)[0]) for steps, value in zip(maps, design, strict=True)]
        return master_shares(*procedures, within, len(own), clock)
    near = [_nearness(axis, place) for axis, place in zip(ends, at, strict=True)]
    shares = {corner: prod(map(dict.get, near, corner)) for corner in product(*ends)}
    return [shares[tuple(place)] for place in places]


def _place(steps: Sequence[Sequence[float]], value: float) -> float:
    """Where on an axis, from 0 to 1, a value is. It goes no further than the font does."""
    steps = sorted(steps)
    if value <= steps[0][0]:
        return steps[0][1]
    for (low, start), (high, end) in zip(steps, steps[1:], strict=False):
        if value <= high:
            return start + (end - start) * (value - low) / (high - low)
    return steps[-1][1]


def _nearness(ends: Sequence[float], place: float) -> dict[float, float]:
    """The share that each of the places on an axis has in one between two of them."""
    place = min(max(place, ends[0]), ends[-1])
    shares = dict.fromkeys(ends, 0)
    for low, high in zip(ends, ends[1:], strict=False):
        if low <= place <= high:
            share = (place - low) / (high - low)
            return shares | {low: 1 - share, high: share}
    return shares | {place: 1}


def _mixed(value, weights: Sequence[float]):
    """What the masters' values, which are the innermost arrays, come to."""
    if value and isinstance(value[0], list):
        return [_mixed(part, weights) for part in value]
    return sum(weight * number for weight, number in zip(weights, value, strict=True))


def _redesigned(program: Type1Program, weights: Sequence[float]) -> dict[bytes, object]:
    """The values that a font has at other weights than its own."""
    values = dict(program.values)
    for name, blend in program.blends.items():
        values[name] = _mixed(blend, weights)
        if name == b"ForceBold":
            values[name] = values[name] >= values.get(b"ForceBoldThreshold", 0.5)
    return values


def _private(values: dict[bytes, object]) -> dict[str, object]:
    """What the hints of all glyphs go by."""
    private = {}
    for name, most in ZONES.items():
        numbers = [otRound(number) for number in values.get(name.encode(), ())][:most]
        pairs = [tuple(numbers[at : at + 2]) for at in range(0, len(numbers) - 1, 2)]
        # The first is the baseline. The others need not be in order in a font with several masters.
        first = 1 if name in ("BlueValues", "FamilyBlues") else 0
        if pairs := pairs[:first] + sorted(pairs[first:]):
            private[name] = [number for pair in pairs for number in pair]
    for name in STEMS:
        if widths := sorted({otRound(number) for number in values.get(name.encode(), ())})[:12]:
            private[name] = widths
    for name in SINGLE:
        if widths := values.get(name.encode()):
            private[name] = otRound(widths[0])
    private |= {name: values[name.encode()] for name in NUMBERS if name.encode() in values}
    return private


def _around(boxes: Sequence[Sequence[float]]) -> tuple[float, ...]:
    """The box that has others in it."""
    sides = zip((min, min, max, max), zip(*boxes, strict=True), strict=True)
    return tuple(furthest(side) for furthest, side in sides)


def _characters(names: Sequence[str]) -> dict[int, str]:
    """The glyphs of characters, by the names that glyphs have for them."""
    found = {}
    for name in names:
        # What follows a point tells variants of a character apart. The plain name goes before others for it.
        text = "" if "." in name else agl.toUnicode(name)
        if len(text) == 1 and (name in agl.AGL2UV or ord(text) not in found):
            found[ord(text)] = name
    known = set(names)
    return {code: name for code, name in SHARED.items() if name in known} | found


def _is_symbols(program: Type1Program, characters: dict[int, str]) -> bool:
    """Whether a font without metrics has something else than letters at their codes, or else mostly no characters."""
    named = set(characters.values())
    codes = {code: name for code, name in program.encoding.items() if name in program.glyphs}
    if letters := {code: name for code, name in codes.items() if code < 0x80 and chr(code).isalpha()}:
        return 2 * sum(characters.get(code) == name for code, name in letters.items()) < len(letters)
    return 2 * sum(name in named for name in codes.values()) < len(codes)


def _family(program: Type1Program, metrics: Type1Metrics | None) -> str:
    for name in metrics.family if metrics else "", *map(program.text, (b"FamilyName", b"FullName", b"FontName")):
        if name:
            return name
    raise FormatError("It has no name")


def as_opentype(data: bytes, metrics: bytes, design: Sequence[int] | None, clock: WorkClock) -> bytes:
    """A Type 1 font as an OpenType one; see ``Type1Font``."""
    return Type1Font.read(data, metrics, design, clock).as_opentype(clock)


@dataclass
class Type1Font:
    """A Type 1 font that has been read, at one design."""

    program: Type1Program
    metrics: Type1Metrics | None
    # How much of each master it has, and whether that is another design than the font's own.
    weights: Sequence[float]
    redesigned: bool

    @classmethod
    def read(cls, data: bytes, metrics: bytes, design: Sequence[int] | None, clock: WorkClock) -> "Type1Font":
        """The font at a design of its axes if it is asked for one. ``metrics`` may be empty.

        Raises ``FormatError`` for a damaged font, and ``ResourceLimitError`` for one that takes longer than there is
        time, as ``as_opentype`` does.
        """
        with reading_font():
            program = Type1Program.read(data, clock)
            read = Type1Metrics.read(metrics) if Type1Metrics.accepts(metrics) else None
            weights = _weights(program, design, clock)
            if design is not None:
                program.values = _redesigned(program, weights)
            return cls(program, read, weights, design is not None)

    @property
    def line_width(self) -> float | None:
        """How wide the lines are that its letters are drawn with, None if they are filled.

        Without a width PostScript draws the thinnest lines that there are: of one pixel, at any size.
        """
        values = self.program.values
        return values.get(b"StrokeWidth", 0) if values.get(b"PaintType", 0) == STROKED else None

    def as_opentype(self, clock: WorkClock, scale: Sequence[float] | None = None, pixels: float = 1) -> bytes:
        """The font as an OpenType one. Lines without a width are so many ``pixels`` wide at a ``scale``, as
        ``thinly_stroked`` has it, or else a font unit."""
        with reading_font():
            return _built(self, clock, scale, pixels)


def _parts(glyphs: Iterable[Type1Glyph], units: int) -> int:
    """Into how many parts to divide the units of a font with the thinnest lines, for whole ones to be less than a pixel
    at any size. Its longest lines have to fit yet."""
    reach = max(max(map(abs, (glyph.width, *(glyph.box or ())))) for glyph in glyphs)
    return next((parts for parts in (8, 4, 2) if parts * units <= 0x4000 and 2 * parts * reach <= REACH), 1)


def _built(source: Type1Font, clock: WorkClock, scale: Sequence[float] | None, pixels: float) -> bytes:
    from fontTools.fontBuilder import FontBuilder  # Few files have use for it.
    from fontTools.ttLib import newTable
    from fontTools.ttLib.tables._c_m_a_p import CmapSubtable

    program, metrics, weights, redesigned = source.program, source.metrics, source.weights, source.redesigned
    values = program.values
    a, b, c, d, right, up = values.get(b"FontMatrix", (0.001, 0, 0, 0.001, 0, 0))
    units = round(1 / hypot(c, d))
    if not 16 <= units <= 0x4000:
        raise FormatError("Its em is of no size that is drawn")
    matrix = a * units, b * units, c * units, d * units, right * units, up * units
    if max(abs(own - usual) for own, usual in zip(matrix, (1, 0, 0, 1, 0, 0), strict=True)) < 1e-4:
        matrix = None
    pen = source.line_width
    if pen is not None and pen < 0:
        raise FormatError("Its letters are drawn with strokes of less than no width")
    codes = program.glyphs
    if len(codes) > GLYPHS:
        raise FormatError("It has too many glyphs")
    names = [".notdef", *(name for name in codes if name != ".notdef")]
    clock.spend(GLYPH_WORK * len(names))
    outlines = Type1Outlines(program.subroutines, weights, clock)
    glyphs = {name: outlines.glyph(codes.get(name, EMPTY)) for name in names}
    parts = 1
    if pen == 0 and (parts := _parts(glyphs.values(), units)) > 1:
        units *= parts
        matrix = tuple(parts * number for number in matrix or (1, 0, 0, 1, 0, 0))
    charstrings, widths, boxes, accented = {}, {}, {}, {}
    for name, glyph in glyphs.items():
        if pen:
            glyph = stroked(glyph, pen, clock)
        if matrix:
            glyph = glyph.placed(matrix)
        if pen == 0:
            glyph = thinly_stroked(glyph, scale, pixels, clock) if scale else stroked(glyph, 1, clock)
        charstrings[name] = glyph.charstring()
        charstrings[name].compile()
        widths[name] = max(otRound(glyph.width), 0)
        if box := glyph.box:
            boxes[name] = box
        if glyph.accent:
            accented[name] = glyph.accent
    for name, (across, higher, *two) in accented.items():
        letter, accent = (StandardEncoding[code] for code in two)
        if letter not in codes or accent not in codes or {letter, accent} & accented.keys():
            raise FormatError("Its glyphs are damaged")
        found = [boxes[letter]] if letter in boxes else []
        if accent in boxes:
            low, bottom, high, top = boxes[accent]
            found.append((low + across, bottom + higher, high + across, top + higher))
        if found:
            boxes[name] = _around(found)
    advances = {name: (width, otRound(boxes[name][0]) if name in boxes else 0) for name, width in widths.items()}
    boxes = list(boxes.values())
    stated = values.get(b"FontBBox", ())
    if len(stated) == 4 and stated[0] < stated[2] and stated[1] < stated[3]:
        boxes.append([parts * side for side in stated])
    box = [otRound(side) for side in _around(boxes)] if boxes else [0] * 4

    characters = _characters(names)
    symbols = metrics.charset == SYMBOL if metrics else _is_symbols(program, characters)
    family, scale = _family(program, metrics), units / 1000
    ascent, descent = (metrics.ascent, metrics.descent) if metrics else (0, 0)
    ascent, descent = otRound(ascent * scale), otRound(descent * scale)
    if not ascent + descent:
        ascent, descent = max(box[3], 0), max(-box[1], 0)
    style = program.text(b"Weight")
    weight = metrics.weight if metrics else WEIGHTS.get(re.sub(r"[\s-]", "", style.lower()), 400)
    slant = values.get(b"ItalicAngle", 0)
    italic, bold = metrics.italic if metrics else bool(slant), weight >= 700
    average = advances.get("x", (0,))[0]
    if metrics and not redesigned:
        average = otRound(metrics.average_width * scale)

    builder = FontBuilder(units, isTTF=False)
    font = builder.font
    font.recalcBBoxes = font.recalcTimestamp = False
    builder.setupGlyphOrder(names)
    if symbols:
        table = CmapSubtable.newSubtable(4)
        table.platformID, table.platEncID, table.language = 3, 0, 0
        encoding = program.encoding or dict(enumerate(StandardEncoding))
        table.cmap = {0xF000 | code: name for code, name in encoding.items() if name in codes and name != ".notdef"}
        font["cmap"] = newTable("cmap")
        font["cmap"].tableVersion, font["cmap"].tables = 0, [table]
    else:
        builder.setupCharacterMap(characters)
    # Zones are where the edges of letters lie, and lines have theirs elsewhere. Thin stems make letters darker, which
    # is not for the thinnest lines.
    private = _private(values) if pen is None else {} if pen else {"StdVW": units}
    builder.setupCFF("Type1", {"FontBBox": box}, charstrings, private)
    builder.setupHorizontalMetrics(advances)
    leading = otRound(metrics.leading * scale) if metrics else 0
    builder.setupHorizontalHeader(ascent=ascent, descent=-descent, lineGap=leading)
    named = " ".join(name for name, there in (("Bold", bold), ("Italic", italic)) if there) or "Regular"
    builder.setupNameTable({"familyName": family, "styleName": named}, mac=False)
    thickness = values.get(b"UnderlineThickness", 50) * parts
    line, height = thickness, units / 4
    if metrics and metrics.strikeout:
        line, height = (part * scale for part in metrics.strikeout)
    builder.setupOS2(
        version=0,
        usWeightClass=weight or 400,
        fsSelection=italic | bold << 5 | (not italic and not bold) << 6,
        xAvgCharWidth=average,
        usWinAscent=ascent,
        usWinDescent=descent,
        sTypoAscender=ascent,
        sTypoDescender=-descent,
        sTypoLineGap=leading,
        yStrikeoutSize=otRound(line),
        yStrikeoutPosition=otRound(height),
    )
    builder.setupPost(
        keepGlyphNames=False,
        italicAngle=slant,
        # PostScript has the middle of the line, and OpenType its top.
        underlinePosition=otRound(values.get(b"UnderlinePosition", -100) * parts + thickness / 2),
        underlineThickness=otRound(thickness),
        isFixedPitch=int(bool(values.get(b"isFixedPitch"))),
    )
    font["head"].xMin, font["head"].yMin, font["head"].xMax, font["head"].yMax = box
    font["head"].macStyle = bold | italic << 1
    font["head"].created = font["head"].modified = EPOCH
    stream = BytesIO()
    builder.save(stream)
    return stream.getvalue()


# A glyph without ink, 500 wide, which FreeType adds as well where the one for what is missing is itself missing.
EMPTY = bytes((139, 248, 136, 13, 14))
