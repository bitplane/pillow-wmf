"""What GDI's choice and metrics of fonts need from font files, and no more.

fontTools names every glyph before it reads a character map, which takes most
of the time that a font costs. Windows knows glyphs by their numbers alone, so
``NumberedFont`` gives them as names. The black boxes of glyphs, which few kinds
of text need, are measured one by one.
"""

import struct
import zlib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from functools import cached_property
from io import BytesIO
from itertools import pairwise
from math import ceil, floor
from threading import Lock
from typing import NamedTuple

from fontTools.misc.psCharStrings import T2OutlineExtractor
from fontTools.pens.boundsPen import BoundsPen, ControlBoundsPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont, TTLibError, newTable
from fontTools.ttLib.tables._n_a_m_e import NameRecord, table__n_a_m_e
from fontTools.ttLib.tables.otBase import BaseTable

from .binary import FormatError
from .components import Composites
from .instructions import FontPrograms
from .playback import PlaybackError

# What fontTools raises for damaged or unsupported files.
FONT_ERRORS = (
    OSError,
    TTLibError,
    KeyError,
    ValueError,
    IndexError,
    AssertionError,
    ZeroDivisionError,
    struct.error,
)
GLYPH_HEADER = struct.Struct(">5h")
WORDS, SCALE, MORE, TWO_SCALES, MATRIX, INSTRUCTIONS = 0x1, 0x8, 0x20, 0x40, 0x80, 0x100


@contextmanager
def reading_font():
    """Whatever fontTools trips over in the block, which only reads a font, leaves it as a ``FormatError``."""
    try:
        yield
    except FormatError:
        raise
    except (*FONT_ERRORS, AttributeError, TypeError, OverflowError, EOFError, RecursionError, zlib.error) as error:
        raise FormatError(f"The font cannot be read: {error!r}") from error


def font_number(index: int) -> int:
    """A font's place in its file. As in FreeType, the bits above it are the number of a named style, from 1."""
    return index & 0xFFFF


def style_location(font: TTFont, number: int) -> dict[str, float]:
    """Where a named style of a variable font is on each of its axes, which it cannot leave."""
    coordinates = font["fvar"].instances[number - 1].coordinates
    return {
        axis.axisTag: min(max(coordinates[axis.axisTag], axis.minValue), axis.maxValue) for axis in font["fvar"].axes
    }


# The most glyphs that the layout tables of a font may name, and as how many each list of them counts by itself. A few
# bytes can name a range of any length, and lists may share their bytes, but each time they are read they take memory.
# The largest among 2000 fonts come to about a million.
MOST_NAMED, LIST = 1 << 23, 32


class NumberedFont(TTFont):
    """A font whose glyphs have their numbers for names."""

    _named = 0

    def getGlyphOrder(self):
        return range(self.getGlyphCount())

    def getGlyphName(self, glyphID):
        return glyphID

    def getGlyphNameMany(self, lst):
        self._named += LIST + len(lst)
        if self._named > MOST_NAMED:
            raise TTLibError("The layout tables name too many glyphs")
        return lst

    def getGlyphID(self, glyphName):
        return glyphName


class ListedName(NameRecord):
    """A name that is decoded once."""

    def __init__(self, string: bytes, number: int, platform: int, encoding: int, language: int):
        self.string, self.nameID = string, number
        self.platformID, self.platEncID, self.langID = platform, encoding, language

    def toUnicode(self, errors="strict"):
        if (text := self._text) is None:
            text = super().toUnicode(errors)
        return text

    @cached_property
    def _text(self) -> str | None:
        """The name if it is as Windows' names should be. fontTools knows ways to mend others."""
        if self.platformID != 3 or self.platEncID not in (0, 1, 10) or len(self.string) % 2:
            return None
        try:
            text = self.string.decode("utf-16-be")
        except UnicodeDecodeError:
            return None
        return None if text[:1] == "\0" else text


class ListedNames(table__n_a_m_e):
    def __init__(self, names: list[ListedName]):
        self.names = names


class ListedPanose(NamedTuple):
    bFamilyType: int
    bSerifStyle: int
    bProportion: int


class ListedClasses(NamedTuple):
    usWeightClass: int
    usWidthClass: int
    sFamilyClass: int
    panose: ListedPanose
    fsSelection: int
    ulCodePageRange1: int = 0


class ListedFont:
    """A font that is only listed: of its names and classes it has those that place it in a family.

    There can be thousands to list before the first text is drawn, and most are like this. ``read`` leaves
    any other to fontTools: packed fonts, variable ones, whose styles have names of their own, and those with a table
    that is not as it should be.
    """

    NAMES = frozenset((1, 2, 4, 16, 17, 21, 22))
    # The length of OS/2 by its version.
    CLASSES = {0: 78, 1: 86, 2: 96, 3: 96, 4: 96, 5: 100}

    # A directory of so many bytes has 64 tables.
    BEGINNING = 12 + 16 * 64

    def __init__(self, file, directory: bytes):
        self.file = file
        self._places = {tag: (offset, length) for tag, _, offset, length in struct.iter_unpack(">4s3L", directory)}
        if b"fvar" in self._places:
            raise ValueError("The font is variable")
        self._tables = {"name": self._names(self.data("name")), "OS/2": self._classes(self.data("OS/2"))}
        self.post = self.data("post")
        if len(self.post) < 32:
            raise ValueError("The table is short")

    @classmethod
    def read(cls, file, index: int) -> "ListedFont | NumberedFont":
        file.seek(0)
        beginning = file.read(cls.BEGINNING)
        if beginning[:4] == b"ttcf":
            file.seek(int.from_bytes(beginning[12 + 4 * index :][:4]))
            beginning = file.read(cls.BEGINNING)
        end = 12 + 16 * int.from_bytes(beginning[4:6])
        if beginning[:4] in (b"\0\1\0\0", b"OTTO", b"true") and len(beginning) >= end:
            with suppress(ValueError, KeyError):
                return cls(file, beginning[12:end])
        return NumberedFont(file, fontNumber=index, lazy=True)

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        pass

    def __contains__(self, tag: str) -> bool:
        return tag.encode() in self._places

    def __getitem__(self, tag: str):
        return self._tables[tag]

    def start(self, tag: str) -> int:
        return self._places[tag.encode()][0]

    def data(self, tag: str) -> bytes:
        start, length = self._places[tag.encode()]
        self.file.seek(start)
        data = self.file.read(length)
        if len(data) != length:
            raise ValueError("The table is cut off")
        return data

    def _names(self, data):
        _, count, start = struct.unpack_from(">3H", data.ljust(6))
        if start != 6 + 12 * count or start > len(data):
            raise ValueError("The names are not after their list")
        names = []
        for platform, encoding, language, number, length, offset in struct.iter_unpack(">6H", data[6:start]):
            if (end := start + offset + length) > len(data):
                raise ValueError("A name is cut off")
            if number in self.NAMES:
                names.append(ListedName(data[start + offset : end], number, platform, encoding, language))
        return ListedNames(names)

    def _classes(self, data):
        if self.CLASSES.get(int.from_bytes(data[:2])) != len(data):
            raise ValueError("The classes are not as long as their version is")
        weight, width, kind, *panose, selection = struct.unpack_from(">2H22xh2BxB26xH", data, 4)
        codepages = int.from_bytes(data[78:82])
        return ListedClasses(weight, width, kind, ListedPanose(*panose), selection, codepages)


# What is read when some text needs it, after the face has been accepted.
LATER = frozenset(("GDEF", "GSUB", "GPOS", "JSTF", "gasp", "hdmx", "LTSH", "vmtx"))


def damaged_table(family: str, tag: str) -> PlaybackError:
    return PlaybackError(f"The font {family!r} has a damaged {tag.strip()} table")


class LaterTables(NumberedFont):
    """A loaded face's file, opened again for tables that the face was accepted without.

    fontTools reads them piece by piece as they are used, so whatever is
    wrong with one can come up anywhere in the ``with`` block. It leaves the
    block as a ``PlaybackError`` that names the font and the table. Nothing
    read here may be used outside the block, but for copies.
    """

    def __init__(self, data: bytes, index: int, family: str):
        super().__init__(BytesIO(data), fontNumber=index, lazy=True)
        self.family = family
        self._latest = None

    def __getitem__(self, tag):
        if tag in LATER:
            self._latest = tag
        return super().__getitem__(tag)

    def __exit__(self, kind, error, traceback):
        super().__exit__(kind, error, traceback)
        if self._latest is None or isinstance(error, (FormatError, PlaybackError)):
            return
        # fontTools has None where an offset is 0, and no attributes for what a table of its format does not have.
        missing = isinstance(error, AttributeError) and isinstance(error.obj, BaseTable | None)
        if missing or isinstance(error, FONT_ERRORS):
            raise damaged_table(self.family, self._latest) from error


class _Part:
    """A part of some data, read as a file."""

    def __init__(self, data: bytes, start: int, length: int):
        self._data, self._start, self._length, self._at = data, start, length, 0

    def seek(self, place: int) -> None:
        self._at = place

    def tell(self) -> int:
        return self._at

    def read(self, size: int = -1) -> bytes:
        start = self._at
        self._at = max(start, self._length if size < 0 else min(start + size, self._length))
        return self._data[self._start + start : self._start + self._at]


def table_place(font: TTFont, tag: str) -> tuple[bytes, int, int]:
    """The data that has a table, with where it starts there and its length: the font's own data where they can be.

    A copy of the outlines alone takes many megabytes in fonts for Chinese.
    """
    entry, file = font.reader.tables[tag], font.reader.file
    if not font.reader.flavor and isinstance(file, BytesIO):
        data = file.getvalue()  # The same object as was opened.
        if entry.offset + entry.length <= len(data):
            return data, entry.offset, entry.length
    data = font.reader[tag]
    return data, 0, len(data)


def _outline_table(font: TTFont, tag: str):
    """The table of PostScript outlines, read as ``table_place`` has it."""
    if not font.isLoaded(tag):
        table = newTable(tag)
        table.cff.decompile(_Part(*table_place(font, tag)), font, isCFF2=tag == "CFF2")
        if len(table.cff) != 1:
            raise TTLibError("A table of outlines for several fonts")
        font[tag] = table
    return font[tag]


def post_header(font: TTFont | ListedFont) -> tuple[tuple[int, int], int]:
    """The underline's position and thickness, and whether the pitch is fixed, without the glyph names."""
    data = font.post if isinstance(font, ListedFont) else font.reader["post"]
    if len(data) < 32:
        table = font["post"]  # Let fontTools report the short table.
        return (table.underlinePosition, table.underlineThickness), table.isFixedPitch
    position, thickness, fixed = struct.unpack_from(">hhI", data, 8)
    return (position, thickness), fixed


# The stem of a font that states none, in font units, as GDI's smoothed text has it.
STANDARD_STEM = 50


def italic_angle(font: TTFont) -> float:
    """The angle that the font gives itself in degrees, negative if it leans to the right."""
    data = font.reader["post"]
    return struct.unpack_from(">i", data, 4)[0] / 0x10000 if len(data) >= 8 else font["post"].italicAngle


@dataclass(frozen=True)
class StandardStems:
    """The widths in font units that a font with PostScript outlines gives its stems, by glyph: that of its upright or
    its level ones, whichever is wider, and no more than twice the other.

    In a font of several dictionaries, Windows keeps to the widths of the third one that it draws from for all letters
    after that, so that the same text gets lighter or darker by what was drawn before it. Here each glyph has those of
    its own."""

    widths: tuple[int, ...] = (STANDARD_STEM,)
    # The font dictionary that each glyph takes its width from, where there are several.
    chosen: bytes | tuple[int, ...] = ()
    # The widths of upright and of level stems that each dictionary states, or else its least usual one, or None.
    given: tuple[tuple[int | None, int | None], ...] = ()
    # The same as GDI+ has them, where one that isn't stated is that of the other direction before the least usual one.
    given_plus: tuple[tuple[int | None, int | None], ...] = ()
    # The width that GDI+ goes by, by dictionary: that of upright stems, whatever the level ones have, or else theirs,
    # or else None.
    upright: tuple[int | None, ...] = (None,)
    # Whether the parts of its letters can overlap, as only those of a CFF2 table should.
    overlapping: bool = False
    # Whether its small letters are to be bold; see ``FontFace.forces_bold``.
    bold: bool = False

    def __getitem__(self, glyph: int) -> int:
        chosen = self._chosen(glyph)
        return self.widths[chosen] if chosen < len(self.widths) else STANDARD_STEM

    def darkening(self, glyph: int) -> int | None:
        """The width by which GDI+ darkens gray text, or None if the font states none."""
        chosen = self._chosen(glyph)
        return self.upright[chosen] if chosen < len(self.upright) else None

    def stated(self, glyph: int, *, plus: bool = False) -> tuple[int | None, int | None]:
        chosen, given = self._chosen(glyph), self.given_plus if plus else self.given
        return given[chosen] if chosen < len(given) else (None, None)

    def _chosen(self, glyph):
        return self.chosen[glyph] if glyph < len(self.chosen) else 0

    @classmethod
    def read(cls, font: TTFont, tag: str) -> "StandardStems":
        """Those of the font's "CFF " or "CFF2" table. Nothing else needs its private dictionaries, so that a font
        keeps its text where they cannot be read."""
        try:
            with reading_font():
                top = _outline_table(font, tag).cff.topDictIndex[0]
                if not hasattr(top, "FDArray"):
                    return cls._stated([top.Private], (), tag == "CFF2")
                chosen = tuple(top.FDSelect.gidArray) if getattr(top, "FDSelect", None) is not None else ()
                return cls._stated([member.Private for member in top.FDArray], chosen, tag == "CFF2")
        except FormatError:
            return cls(overlapping=tag == "CFF2")

    @classmethod
    def _stated(cls, dictionaries, chosen=(), overlapping=False):
        dictionaries = list(dictionaries)
        stated = [[*filter(None, _stems(private, "Std{}W"))] for private in dictionaries]
        given, given_plus = [], []
        for private in dictionaries:
            (upright, level), usual = _stems(private, "Std{}W"), _stems(private, "StemSnap{}")
            given.append((upright or usual[0], level or usual[1]))
            given_plus.append((upright or level or usual[0], level or upright or usual[1]))
        bold = _number(dictionaries[0], "ForceBold") > _number(dictionaries[0], "ForceBoldThreshold")
        upright = tuple(widths[0] if widths else None for widths in stated)
        widths = tuple(min(max(widths), 2 * min(widths)) if widths else STANDARD_STEM for widths in stated)
        return cls(widths, chosen, tuple(given), tuple(given_plus), upright, overlapping, bold)


def _number(private, name):
    """A number of a private dictionary, of the default instance in a variable font; 0 where it has none."""
    value = getattr(private, name, 0)
    value = value[0] if isinstance(value, list) and value else value
    return value if isinstance(value, int | float) else 0


def _stems(private, name) -> tuple[int | None, int | None]:
    """The least widths that a private dictionary names for upright and for level stems, None where it has none."""
    found = []
    for way in "VH":
        stated = getattr(private, name.format(way), None)
        if isinstance(stated, list) and name.startswith("Std"):
            stated = stated[:1]  # The default instance's, of a variable font.
        widths = [
            width[0] if isinstance(width, list) else width
            for width in (stated if isinstance(stated, list) else [stated])
            if width
        ]
        found.append(
            min((min(width, 0x7FFF) for width in widths if width > 0), default=None)
        )  # A damaged one can be infinite.
    return tuple(found)


def has_symbol_map(font: TTFont | ListedFont) -> bool:
    """Whether a character map has Windows' symbol encoding. Only the directory of the maps is read."""
    if isinstance(font, ListedFont):
        file, start = font.file, font.start("cmap")
    else:
        file, start = font.reader.file, font.reader.tables["cmap"].offset
        if font.reader.flavor:
            return any((table.platformID, table.platEncID) == (3, 0) for table in font["cmap"].tables)
    file.seek(start)
    (count,) = struct.unpack(">2xH", file.read(4))
    directory = file.read(8 * count)
    for platform, encoding, offset in struct.iter_unpack(">HHI", directory):
        if (platform, encoding) == (3, 0):
            file.seek(start + offset)
            kind, short, long = struct.unpack(">HHI", file.read(8))
            return bool(long if kind in (8, 10, 12, 13) else short)  # fontTools leaves out a map without a length.
    return False


def character_ranges(font: TTFont) -> list[tuple[int, int]] | None:
    """The characters that fontTools' best map has a glyph for, as half-open ranges in any order.

    None for a map that is not well-formed or of a rare format, which
    fontTools has to read.
    """
    if font.reader.flavor or "DMAP" in font:
        return None
    data = font.reader["cmap"]
    try:
        (count,) = struct.unpack_from(">H", data, 2)
        maps = {}
        for platform, encoding, offset in struct.iter_unpack(">HHI", data[4 : 4 + 8 * count]):
            kind, length = struct.unpack_from(">HH", data, offset)
            if kind not in (0, 4, 6, 12, 14):
                return None
            if kind >= 12:
                (length,) = struct.unpack_from(">I", data, offset + (4 if kind == 12 else 2))
            if not length or offset + length > len(data):
                return None
            maps.setdefault((platform, encoding), (kind, data[offset : offset + length]))
        kind, table = next((maps[key] for key in BEST_MAPS if key in maps), (None, b""))
        return {4: _segments, 12: _groups}[kind](table) if kind in (4, 12) else None
    except struct.error:
        return None


# In the order of ``TTFont.getBestCmap``.
BEST_MAPS = (3, 10), (0, 6), (0, 4), (3, 1), (0, 3), (0, 2), (0, 1), (0, 0)


def _segments(table: bytes) -> list[tuple[int, int]] | None:
    """Format 4. A segment adds a shift to the characters, or to entries of an array of glyphs."""
    count = struct.unpack_from(">H", table, 6)[0] // 2
    ends, starts, shifts, offsets = (
        struct.unpack_from(f">{count}H", table, 14 + 2 * count * part + 2 * (part > 0)) for part in range(4)
    )
    ranges = []
    places = 16 + 6 * count  # Offsets count from where they are.
    # The last segment is there to end the table.
    for number, (start, end, shift, offset) in enumerate(zip(starts, ends, shifts, offsets, strict=True)):
        if number == count - 1 or start > end:
            continue
        if not offset:
            missing = -shift & 0xFFFF
            if start <= missing <= end:
                ranges += (start, missing), (missing + 1, end + 1)
            else:
                ranges.append((start, end + 1))
            continue
        at, size = places + 2 * number + offset, end + 1 - start
        if offset & 1 or at + 2 * size > len(table):
            return None
        glyphs = struct.unpack_from(f">{size}H", table, at)
        missing = -shift & 0xFFFF
        if 0 not in glyphs and missing not in glyphs:
            ranges.append((start, end + 1))
            continue
        ranges += (
            (start + index, start + index + 1) for index, glyph in enumerate(glyphs) if glyph not in (0, missing)
        )
    return ranges


def _groups(table: bytes) -> list[tuple[int, int]] | None:
    """Format 12, whose groups map a range of characters to one of glyphs."""
    (count,) = struct.unpack_from(">I", table, 12)
    if len(table) != 16 + 12 * count:
        return None
    ranges, last = [], -1
    for start, end, glyph in struct.iter_unpack(">3I", table[16:]):
        if not last < start <= end <= 0x10FFFF:
            return None
        ranges.append((start + (glyph == 0), end + 1))
        last = end
    return ranges


class _Boxes:
    """Black boxes by glyph, as (its extent along the baseline, its extent across): None for a glyph without ink."""

    def __init__(self):
        self._measured: dict[int, tuple | None] = {}

    def __getstate__(self):
        return vars(self) | {"_measured": {}}

    def box(self, index: int):
        if index not in self._measured:
            self._measured[index] = self._measure(index)
        return self._measured[index]


class TrueTypeBoxes(_Boxes):
    """The left side bearing and the box in a glyph's header."""

    def __init__(self, font: NumberedFont):
        super().__init__()
        self._data, self._place, length = table_place(font, "glyf")
        self._starts = font["loca"].locations
        self._metrics = font["hmtx"].metrics
        end = 0
        for start in self._starts:
            if start < end:
                raise TTLibError("Glyph data that end before they start")
            end = start
        if end > length:
            raise TTLibError("Truncated glyph data")
        # FreeType finds damage only when it draws the glyph, too late for another face to stand in.
        if not all(_sound(self._glyph(index)) for index in range(len(self._starts) - 1)):
            raise TTLibError("Damaged glyph")

    def _glyph(self, index: int) -> bytes:
        return self._data[self._place + self._starts[index] : self._place + self._starts[index + 1]]

    def _bearing(self, index: int) -> int:
        return self._metrics[index][1] if index < len(self._metrics) else 0

    def _measure(self, index):
        if not 0 <= index < min(len(self._starts) - 1, len(self._metrics)):
            return None
        data = self._glyph(index)
        if len(data) < GLYPH_HEADER.size:
            return None
        contours, left, bottom, right, top = GLYPH_HEADER.unpack_from(data)
        bearing = self._metrics[index][1]
        return ((bearing, bearing + right - left), (bottom, top)) if contours else None

    def instructed(self) -> bool:
        """Whether any glyph has instructions."""
        return any(_instructions(self._glyph(index)) for index in range(len(self._starts) - 1))

    def exceeding(self, points: int, contours: int) -> frozenset[int]:
        """The glyphs with more contours, or more points, than ``points`` and ``contours`` allow; composite glyphs
        are not counted."""
        found = set()
        for index in range(len(self._starts) - 1):
            data = self._glyph(index)
            count = GLYPH_HEADER.unpack_from(data)[0] if len(data) >= GLYPH_HEADER.size else 0
            if count > 0:
                # The last contour's last point; the glyph is sound, so it lies within the data.
                last = int.from_bytes(data[GLYPH_HEADER.size + 2 * count - 2 : GLYPH_HEADER.size + 2 * count])
                if count > contours or last >= points:
                    found.add(index)
        return frozenset(found)

    def composites(self):
        """The font's composite glyphs and their components; None for a font without any."""
        count = len(self._starts) - 1
        if not any(
            self._data[self._place + start] & 0x80 for start, end in pairwise(self._starts) if end - start >= 10
        ):
            return None
        return Composites(self._glyph, count, self._bearing)

    def programs(self, font: NumberedFont, coordinates: tuple[int, ...] = ()) -> FontPrograms:
        """The font's instructions; ``coordinates`` are the place of its style on the axes of a variable font."""
        controls = font.reader["cvt "] if "cvt " in font else b""
        codes = [font[tag].program.getBytecode() if tag in font else b"" for tag in ("fpgm", "prep")]
        return FontPrograms(
            self._glyph,
            len(self._starts) - 1,
            self._metrics,
            font["head"].unitsPerEm,
            font_program=codes[0],
            control_program=codes[1],
            controls=[value for (value,) in struct.iter_unpack(">h", controls[: len(controls) & ~1])],
            storage=getattr(font["maxp"], "maxStorage", 0),
            twilight=getattr(font["maxp"], "maxTwilightPoints", 0),
            coordinates=coordinates or (0,) * (len(font["fvar"].axes) if "fvar" in font else 0),
        )


class OutlineExtractor(T2OutlineExtractor):
    """Draws a PostScript outline, but not one whose subroutines call others until there is no end to it."""

    CALLS = 1 << 16

    def reset(self):
        super().reset()
        self._calls = 0

    def execute(self, charString):
        self._calls += 1
        if self._calls > self.CALLS:
            raise TTLibError("An outline of too many subroutines")
        super().execute(charString)


class OpenedOutlines:
    """A font with PostScript outlines, opened when the first of them is drawn, which all who draw them share.

    To draw an outline parses it in place, so that only who holds the ``lock`` may.
    """

    def __init__(self, data: bytes, index: int):
        self._data, self._index = data, index
        self._opened = None
        self.lock = Lock()

    def __getstate__(self):
        return self._data, self._index

    def __setstate__(self, state):
        self.__init__(*state)

    def read(self) -> tuple:
        """The names of the glyphs, their outlines and their metrics."""
        if self._opened is None:
            font = TTFont(BytesIO(self._data), fontNumber=font_number(self._index), lazy=True)
            number = self._index >> 16
            location = style_location(font, number) if number else None
            for tag in ("vmtx", "VORG"):
                if tag in font:
                    del font[tag]  # fontTools would read it along, but nobody here needs anything of it.
            for tag in ("CFF ", "CFF2"):
                if tag in font:
                    _outline_table(font, tag)
            self._opened = font.getGlyphOrder(), font.getGlyphSet(location=location), font["hmtx"]
        return self._opened

    def box(self) -> tuple:
        """The left, lower, right and upper bounds that the font states for all of its outlines, 0 where it has none."""
        _, glyphs, _ = self.read()
        return tuple(glyphs.font["CFF "].cff.topDictIndex[0].FontBBox) if "CFF " in glyphs.font else (0, 0, 0, 0)


class OutlineBoxes(_Boxes):
    """The bounds of PostScript outlines, which have to be drawn for it.

    ``family`` and ``tag`` name the font and the outlines' table in the ``PlaybackError`` for a damaged one.
    """

    def __init__(self, outlines: OpenedOutlines, family: str, tag: str):
        super().__init__()
        self._outlines = outlines
        self._family, self._tag = family, tag

    def _measure(self, index):
        bounds = self.drawn(index)
        if bounds is None:
            return None
        left, bottom, right, top = (round(value) for value in bounds)
        return (left, right), (bottom, top)

    def drawn(self, index: int, slant: int = 0, bounds=BoundsPen) -> tuple | None:
        """The bounds of a glyph with a slant in 16.16, by the pen ``bounds``, whatever its left side bearing is; None
        without ink."""
        try:
            return self._drawn(index, slant, bounds)
        except MemoryError:
            raise
        except Exception as error:
            # Only fontTools runs in there, and it raises errors of any kind for what it did not expect in a table.
            raise damaged_table(self._family, self._tag) from error

    def _drawn(self, index, slant, bounds):
        with self._outlines.lock:
            names, glyphs, _ = self._outlines.read()
            if not 0 <= index < len(names):
                return None
            name, pen = names[index], bounds(glyphs)
            outline = glyphs.charStrings[name]
            outline.outlineExtractor = OutlineExtractor
            outline.draw(TransformPen(pen, (1, 0, slant / 0x10000, 1, 0, 0)) if slant else pen, glyphs.blender)
            return pen.bounds


class DesignBoxes(_Boxes):
    """The boxes of PostScript outlines as DirectWrite has them, with a ``slant`` in 16.16: in whole units outwards,
    around the control points of curves too."""

    def __init__(self, outlines: OutlineBoxes, slant: int = 0):
        super().__init__()
        self._outlines, self._slant = outlines, slant

    def _measure(self, index):
        drawn = self._outlines.drawn(index, self._slant, ControlBoundsPen)
        if drawn is None:
            return None
        left, bottom, right, top = drawn
        return (floor(left), ceil(right)), (floor(bottom), ceil(top))


class Extents:
    """One extent of each black box, read like a dictionary by glyph."""

    def __init__(self, boxes: _Boxes, axis: int):
        self._boxes, self._axis = boxes, axis

    def get(self, index: int, default=None):
        box = self._boxes.box(index)
        return default if box is None else box[self._axis]

    def __contains__(self, index: int) -> bool:
        return self._boxes.box(index) is not None

    def __getitem__(self, index: int) -> tuple[int, int]:
        extent = self.get(index)
        if extent is None:
            raise KeyError(index)
        return extent


class DerivedAdvances(Mapping):
    """Advances by glyph that ``derive`` makes from the glyph and its advance in ``base``, each when it is asked for."""

    def __init__(self, base: Mapping[int, int], derive: Callable[[int, int], int]):
        self._base, self._derive = base, derive
        self._known: dict[int, int] = {}

    def __getitem__(self, index: int) -> int:
        if index not in self._known:
            self._known[index] = self._derive(index, self._base[index])
        return self._known[index]

    def __contains__(self, index: int) -> bool:
        return index in self._base

    def __iter__(self) -> Iterator[int]:
        return iter(self._base)

    def __len__(self) -> int:
        return len(self._base)


def _sound(data: bytes) -> bool:
    """Whether the contours and the instructions of a TrueType glyph lie within its data."""
    if not data:
        return True
    if len(data) < GLYPH_HEADER.size:
        return False
    contours = data[0] << 8 | data[1]
    if contours in (0, 0xFFFF):  # Nothing, or other glyphs.
        return True
    at = GLYPH_HEADER.size + 2 * contours
    return contours < 0x8000 and at + 2 + (int.from_bytes(data[at : at + 2]) if at + 2 <= len(data) else 0) < len(data)


def _instructions(data: bytes) -> bool:
    """Whether a TrueType glyph has instructions, at the end of its contours or components."""
    if len(data) < GLYPH_HEADER.size + 2:
        return False
    contours = GLYPH_HEADER.unpack_from(data)[0]
    at = GLYPH_HEADER.size + 2 * max(contours, 0)
    if contours < 0:
        flags, found = MORE, False
        while flags & MORE:
            (flags,) = struct.unpack_from(">H", data, at)
            at += 8 if flags & WORDS else 6
            at += 2 if flags & SCALE else 4 if flags & TWO_SCALES else 8 if flags & MATRIX else 0
            found |= bool(flags & INSTRUCTIONS)
        if not found:
            return False
    (size,) = struct.unpack_from(">H", data, at)
    return bool(data[at + 2 : at + 2 + size])
