"""The fonts that a file carries, to be drawn with like those of the host.

They come from whoever made the file. So none of them goes to the disk, what
they take counts against the limits of the file, and one that is damaged is
left out, as if it was missing.
"""

import re
import struct
from collections.abc import Iterable
from contextlib import contextmanager
from copy import copy
from dataclasses import dataclass, field
from functools import cached_property
from io import BytesIO

from fontTools.ttLib.sfnt import SFNTReader, readTTCHeader

from .binary import FormatError, Limits, ResourceLimitError
from .budget import WorkClock
from .cff_lists import COPIED, check_lists
from .components import DEPTH, Composites
from .font import FontFace
from .font_family import family_names
from .font_subset import PartialFont
from .font_tables import NumberedFont, reading_font
from .font_variations import named_styles
from .freetype_face import FREETYPE, Face
from .gdi import UnsupportedOperation
from .limits import POINT_WORK
from .playback import PlaybackError
from .style_cost import StyleCost, style_cost
from .text import FontCollection, FontSubstitution
from .type1_font import Type1Font, Type1Metrics
from .type1_lines import ThinnestLines
from .type1_program import is_program

COLLECTION = b"ttcf"
# Compressed fonts are none of them: they could unpack to any size.
SIGNATURES = (b"\0\1\0\0", b"true", b"OTTO", COLLECTION)
CHARACTERS = 0x110000
# The platform and encoding of a table in ``cmap`` that maps no characters: it has variants of them.
VARIANTS = 0, 5
# About what a face takes in memory, and each of its glyphs and characters more. The first is also the price of a font
# that is left out, so that there is an end to the reports of those.
FACE, ENTRY = 1 << 16, 64
# The most components that a glyph may be put together from: FreeType takes no more points than that.
COMPONENTS = 0x7FFF
# The checksums that say no more of a font than that it is a Type 1 font.
TYPE1_IDS = 1, 2
TYPE1_FAMILY = re.compile(rb"/FamilyName\s*\(([^()]{1,100})\)")


@dataclass(frozen=True, eq=False)
class CarriedFont:
    """A font as a file has it: a whole file of its own, or a part of a font."""

    data: bytes
    # Which font it is a part of, None for a whole one.
    part_of: bytes | None = None
    # Whether it only adds to the parts before it.
    adds: bool = False
    # Why it cannot be used, if that shows before it is read.
    problem: str = ""
    # The file that a Type 1 font has its metrics in.
    metrics: bytes = b""

    @property
    def size(self) -> int:
        return len(self.data) + len(self.metrics)

    @cached_property
    def checksums(self) -> frozenset[int]:
        """What the file may know the font by. Which of the files of a Type 1 font counts, no one says."""
        return frozenset(map(_checksum, filter(None, (self.data, self.metrics))))


@dataclass(frozen=True, eq=False)
class CarriedDesign:
    """Which design of a multiple master font a file asks for."""

    # What it knows the font by: a checksum, and a number that means nothing outside of the program that printed.
    font: bytes
    values: tuple[int, ...]


def _checksum(data: bytes) -> int:
    """The checksum of a font file, by MS-EMFSPOOL."""
    total = 0
    for (word,) in struct.iter_unpack("<I", data[: len(data) // 4 * 4]):
        total = 257 * total + word & 0xFFFFFFFF
    return max(total, 2)


@dataclass(frozen=True)
class CarriedFonts:
    """The faces that a page of a file is drawn with first, and the fonts that had to be left out."""

    faces: tuple[FontFace, ...] = ()
    left_out: tuple[FontSubstitution, ...] = ()

    def over(self, fonts: FontCollection) -> FontCollection:
        """A collection that has these faces before those of ``fonts``."""
        return fonts.carrying(self.faces) if self.faces else fonts

    def report(self, fonts: FontCollection) -> None:
        """Say what was left out, like the substitutions of a collection."""
        for font in self.left_out:
            fonts.record(font)

    @contextmanager
    def lent_to(self, target):
        """Have a context or a ``Graphics`` draw with these faces too, in the block."""
        # Those that draw and record in one have two contexts, and a Graphics draws text by its engine.
        holders = [target, *(getattr(target, name, None) for name in ("drawing", "recorder", "text"))]
        own = [
            (holder, holder.fonts)
            for holder in holders
            if isinstance(getattr(holder, "fonts", False), FontCollection | None)
        ]
        try:
            for holder, fonts in own if self.faces or self.left_out else ():
                # A recorder needs none, and measures with an empty collection.
                collection = FontCollection() if fonts is None else fonts
                self.report(collection)
                holder.fonts = self.over(collection)
            yield
        finally:
            for holder, fonts in own:
                holder.fonts = fonts


NO_FONTS = CarriedFonts()


@dataclass
class _Read:
    """What came of a font, or of the parts of one."""

    faces: list[FontFace] = field(default_factory=list)
    # Of the part at each place, why it cannot be used.
    problems: dict[int, str] = field(default_factory=dict)
    # The parts put together, unless it is a whole font.
    font: PartialFont | None = None
    cost: int = 0
    # Of the variable fonts among them, by their numbers, how many styles they have and what each takes.
    styles: dict[int, tuple[int, StyleCost]] = field(default_factory=dict)
    # Why the design that was asked for cannot be had.
    undesigned: str = ""
    # Those whose styles are damaged, with the reason.
    unstyled: dict[int, str] = field(default_factory=dict)


def _mapped(table: bytes) -> tuple[int, int]:
    """How many characters the maps of a ``cmap`` table have, and how many bytes, counted as they are read."""
    characters = size = 0
    (count,) = struct.unpack_from(">H", table, 2)
    labelled = list(struct.iter_unpack(">HHI", table[4 : 4 + 8 * count]))
    maps = {offset for platform, encoding, offset in labelled if (platform, encoding) != VARIANTS}
    for offset in {offset for _, _, offset in labelled}:
        kind, length = struct.unpack_from(">HH", table, offset)
        if kind >= 8:
            (length,) = struct.unpack_from(">I", table, offset + (2 if kind == 14 else 4))
        size += length
        if kind == 2:
            keys = struct.unpack_from(">256H", table, offset + 6)
            for place in range(max(keys) // 8 + 1):
                characters += struct.unpack_from(">H", table, offset + 518 + 8 * place + 2)[0]
        elif kind == 4:
            segments = struct.unpack_from(">H", table, offset + 6)[0] // 2
            ends = struct.unpack_from(f">{segments}H", table, offset + 14)
            starts = struct.unpack_from(f">{segments}H", table, offset + 16 + 2 * segments)
            characters += sum(max(end + 1 - start, 0) for start, end in zip(starts, ends, strict=True))
        elif kind in (12, 13):
            (groups,) = struct.unpack_from(">I", table, offset + 12)
            entries = table[offset + 16 : offset + 16 + 12 * groups]
            for start, end, _ in struct.iter_unpack(">3I", entries[: len(entries) // 12 * 12]):
                characters += max(end + 1 - start, 0)
        elif kind == 14 and offset in maps:  # They are read where damage has them for a map.
            characters += _variants(table[offset:])
    return characters, size


def _variants(table: bytes) -> int:
    """How many characters a table of variants has, counted no further than there may be. Its lists may share bytes."""
    characters = 0
    (count,) = struct.unpack_from(">I", table, 6)
    for _, places in struct.iter_unpack(">3s8s", table[10 : 10 + 11 * min(count, (len(table) - 10) // 11)]):
        ranges, glyphs = struct.unpack(">2I", places)
        if ranges:  # Each has its first character and how many more there are.
            size = int.from_bytes(table[ranges : ranges + 4])
            more = table[ranges + 7 : ranges + 4 + 4 * size : 4]
            characters += len(more) + sum(more)
        if glyphs:
            characters += int.from_bytes(table[glyphs : glyphs + 4])
        if characters > CHARACTERS:
            break
    return characters


def _check(data: bytes, index: int) -> None:
    """Refuse a font that says so little of so much that it takes far more memory than it has bytes."""
    with reading_font():
        reader = SFNTReader(BytesIO(data), fontNumber=index)
        characters, size = _mapped(reader["cmap"])
        if characters > CHARACTERS or size > COPIED:
            raise FormatError("Its characters are mapped more than once")
        # A part that adds to a font has none.
        if "name" in reader:
            names = reader["name"]
            _, count, _ = struct.unpack_from(">3H", names)
            if sum(entry[4] for entry in struct.iter_unpack(">6H", names[6 : 6 + 12 * count])) > COPIED:
                raise FormatError("Its names are too long")
        for tag in ("CFF ", "CFF2"):
            if tag in reader:  # FreeType reads on where the table ends too early.
                check_lists(memoryview(data)[reader.tables[tag].offset :], wide=tag == "CFF2")


def _check_glyphs(composites: Composites) -> None:
    """Refuse glyphs that include others which include others in turn, until there is no end to drawing them."""
    counts: dict[int, int] = {}

    def count(index: int, depth: int) -> int:
        if index not in counts:
            counts[index] = 1  # FreeType refuses a glyph that includes itself.
            parts = composites.components(index) if depth < DEPTH else ()
            counts[index] = 1 + sum(count(part.glyph, depth + 1) for part in parts)
            if counts[index] > COMPONENTS:
                raise FormatError("It has a glyph of too many components")
        return counts[index]

    for index in range(composites.count):
        count(index, 0)


def _families(data: bytes, index: int) -> tuple[str, ...]:
    """The names of a font's family in all languages, first the one that is best in English."""
    with reading_font(), NumberedFont(BytesIO(data), fontNumber=index, lazy=True) as font:
        return family_names(font, styled=bool(named_styles(font)))


def _named(data: bytes, index: int) -> list[FontFace]:
    """A face, once for each family that text may ask for it by."""
    _check(data, index)
    face = FontFace(data, index=index)
    if face.composites is not None:
        _check_glyphs(face.composites)
    try:
        # What a face reads later stops the drawing if it is damaged. There are other faces for this one yet.
        with reading_font():
            _ = (
                face.grayscale_ranges,
                face.layout_scripts,
                face.scaled_widths,
                face.upright_metrics,
            )
        with FREETYPE:
            Face.outlines(data, index)
    except (PlaybackError, UnsupportedOperation) as error:
        raise FormatError(str(error)) from error
    faces = []
    for family in _families(data, index):
        named = copy(face)
        named.family = family
        faces.append(named)
    return faces


def _clock(limits: Limits, size: int) -> WorkClock:
    """As long as drawing a page may take whose fonts have so many bytes."""
    clock = WorkClock(limits.max_geometry_points * POINT_WORK)
    clock.grow(limits.stored(size))
    return clock


def _converted(font: CarriedFont, design: tuple[int, ...] | None, clock: WorkClock) -> tuple[Type1Font, bytes]:
    """A Type 1 font, and the same as the others are."""
    try:
        read = Type1Font.read(font.data, font.metrics, design, clock)
        return read, read.as_opentype(clock)
    except ResourceLimitError as error:
        raise FormatError("It would take too long to read") from error


def _designed(
    read: _Read, font: CarriedFont, design: tuple[int, ...] | None, clock: WorkClock
) -> tuple[Type1Font, bytes]:
    """A Type 1 font at a design, or at its own if it has no such one."""
    if design is not None:
        try:
            return _converted(font, design, clock)
        except FormatError as error:
            read.undesigned = str(error)
    return _converted(font, None, clock)


def _owner(design: CarriedDesign, fonts: dict) -> int | bytes | None:
    """The place among the fonts of the one that a design is for."""
    checksum = int.from_bytes(design.font[:4], "little")
    masters = {
        key: font
        for key, ((_, font), *_) in fonts.items()
        if font.part_of is None and is_program(font.data) and b"/WeightVector" in font.data
    }
    if checksum in TYPE1_IDS:
        return next(iter(masters)) if len(masters) == 1 else None
    return next((key for key, font in reversed(masters.items()) if checksum in font.checksums), None)


class _StyleAllowance:
    """What the named styles of a page's fonts may take: as long as drawing it, and as much memory as one record.

    To vary a font can take far longer than its size tells. One whose styles would all together take more than there is
    left has its default design alone, whichever of them the page asks for.
    """

    def __init__(self, limits: Limits, size: int):
        self._clock = _clock(limits, size)
        self._memory = limits.memory

    def _allows(self, count: int, cost: StyleCost) -> bool:
        if (count - 1) * cost.kept + cost.peak > self._memory:
            return False
        try:
            self._clock.spend(count * cost.work)
        except ResourceLimitError:
            return False
        self._memory -= count * cost.kept
        return True

    def unstyled(self, read: _Read) -> dict[int, str]:
        """The fonts, by their numbers, that cannot have their styles here, with the reason."""
        slow = (number for number, styles in read.styles.items() if not self._allows(*styles))
        return read.unstyled | dict.fromkeys(slow, "they would take too long to make")


def _plain(face: FontFace) -> FontFace:
    """A variable font with its default design alone."""
    face = copy(face)
    face.styles = ()
    return face


def _checked(font: CarriedFont) -> bytes:
    if font.problem:
        raise FormatError(font.problem)
    if font.data[:4] not in SIGNATURES:
        raise FormatError("It is no TrueType, OpenType or Type 1 font")
    return font.data


def _name(font: CarriedFont, number: int) -> str:
    """What to call a font that is left out."""
    try:
        if font.data[:4] in SIGNATURES:
            _check(font.data, 0)
            return _families(font.data, 0)[0]
    except (FormatError, IndexError):
        pass
    if Type1Metrics.accepts(font.metrics) and (name := Type1Metrics.read(font.metrics).family):
        return name
    if found := TYPE1_FAMILY.search(font.data[: 1 << 16]):
        return found[1].decode("latin-1")
    return f"font {number} in the file"


class FontReader:
    """Reads the fonts that a file carries, each once as long as pages ask for it."""

    def __init__(self):
        # By the parts of each, and by the design that it has.
        self._read: dict[tuple, _Read] = {}

    def read(self, fonts: Iterable[CarriedFont | CarriedDesign], limits: Limits) -> CarriedFonts:
        """The faces of fonts in the order of the file. Raises ``ResourceLimitError`` if they take too much."""
        whole: dict[int | bytes, list[tuple[int, CarriedFont]]] = {}
        asked = []
        for number, font in enumerate(fonts, 1):
            if isinstance(font, CarriedDesign):
                asked.append((number, font))
                continue
            key = number if font.part_of is None else font.part_of
            if not font.adds:
                whole.pop(key, None)  # A font that has been there starts anew.
            whole.setdefault(key, []).append((number, font))
        size = sum(font.size for parts in whole.values() for _, font in parts)
        allowance, clock = _StyleAllowance(limits, size), _clock(limits, size)
        cost, faces, left_out, known = 0, [], [], {}
        designs = {}
        for number, design in asked:
            if (owner := _owner(design, whole)) is None:
                problem = "no multiple master font in the file is the one that it is for"
                left_out.append(FontSubstitution(f"font {number} in the file", "", f"design left out: {problem}"))
            else:
                designs[owner] = design.values  # The last one counts, as with the fonts.
        for owner, parts in whole.items():
            key = tuple(font for _, font in parts)
            design = designs.get(owner)
            read = self._read.get((*key, design)) or self._faces(key, design, limits, clock)
            known[*key, design] = read
            cost += read.cost
            _check_cost(cost, limits)
            unstyled = allowance.unstyled(read)
            faces += (_plain(face) if face.index in unstyled else face for face in read.faces)
            for index, problem in unstyled.items():
                family = next(face.family for face in read.faces if face.index == index)
                left_out.append(FontSubstitution(family, family, f"styles of a font in the file left out: {problem}"))
            if read.undesigned and read.faces:
                family = read.faces[0].family
                left_out.append(
                    FontSubstitution(family, family, f"design of a font in the file left out: {read.undesigned}")
                )
            for place, problem in read.problems.items():
                number, font = parts[place]
                left_out.append(FontSubstitution(_name(font, number), "", f"font in the file left out: {problem}"))
        self._read = known
        return CarriedFonts(tuple(faces), tuple(left_out))

    def _faces(self, parts: tuple[CarriedFont, ...], design, limits: Limits, clock: WorkClock) -> _Read:
        """The faces of a whole font, or of one that is in parts."""
        read, lines = _Read(cost=sum(font.size for font in parts)), None
        try:
            if parts[0].part_of is None and is_program(parts[0].data) and not parts[0].problem:
                font, data = _designed(read, parts[0], design, clock)
                lines = ThinnestLines(font) if font.line_width == 0 else None
                read.cost += len(data)
            elif parts[0].part_of is None:
                data = _checked(parts[0])
            else:
                self._combine(read, parts)
                data = read.font.to_bytes()
                read.cost += len(data)
            count = 1
            if data[:4] == COLLECTION:
                with reading_font():
                    count = readTTCHeader(BytesIO(data)).numFonts
            for index in range(count):
                faces = _named(data, index)
                read.cost += FACE * len(faces) + ENTRY * (len(faces[0].design_advances) + len(faces[0].cmap))
                _check_cost(read.cost, limits)
                for face in faces:
                    face.lines = lines
                read.faces += faces
                if count := len({style.number for style in faces[0].styles}):
                    try:
                        read.styles[index] = count, style_cost(data, index, len(faces[0].cmap))
                    except FormatError as error:  # Its default design does without what varies it.
                        read.unstyled[index] = str(error)
        except ResourceLimitError:
            raise
        except FormatError as error:
            read.problems[0] = str(error)
        read.cost += FACE * len(read.problems)
        return read

    def _combine(self, read: _Read, parts: tuple[CarriedFont, ...]) -> None:
        # Most of the parts have been put together for the page before.
        done = next((count for count in range(len(parts) - 1, 0, -1) if (*parts[:count], None) in self._read), 0)
        if done:
            before = self._read[*parts[:done], None]
            read.font, read.problems = before.font, dict(before.problems)
        for place in range(done, len(parts)):
            try:
                data = _checked(parts[place])
                _check(data, 0)
                if not parts[place].adds:
                    read.font = PartialFont(data)
                elif read.font is not None:
                    read.font = read.font.with_delta(data)
            except FormatError as error:
                read.problems[place] = str(error)
            if read.font is None:
                # Nothing that adds to it is worth a report of its own.
                raise FormatError(read.problems.get(0, "The font that it adds to is missing"))


def _check_cost(cost: int, limits: Limits) -> None:
    if cost > limits.max_bytes:
        raise ResourceLimitError(
            f"The fonts in the file take more than {limits.max_bytes} bytes, which Limits(max_bytes=...) can raise"
        )
