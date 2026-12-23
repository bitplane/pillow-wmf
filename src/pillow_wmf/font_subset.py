"""TrueType fonts that were cut down to the glyphs that a document uses, and grow as it uses more.

Windows' font packager writes them. A subset has all tables of the font, but
only the entries of some glyphs in those that have one for each glyph, and
``dttf`` lists which. A delta has the entries of more glyphs, and no other
tables. No other program can read either as a font, so ``PartialFont`` puts
the entries back to where they were.
"""

import struct
from io import BytesIO
from itertools import pairwise
from typing import NamedTuple, Self

from fontTools.ttLib.sfnt import SFNTReader, SFNTWriter

from .binary import FormatError
from .font_tables import NumberedFont, reading_font

# The version, the checksum and the number of glyphs of the whole font, its last glyph that is in use, the kind of
# subset, flags, and how many glyphs are listed.
HEADER = struct.Struct(">IIHHHHH")
SUBSET, DELTA = 1, 2
METRIC = struct.Struct(">Hh")
LOCATION_FORMAT, METRIC_COUNT, GLYPH_COUNT = 50, 34, 4  # The offsets of these fields in head, hhea or vhea, and maxp.


class _Part(NamedTuple):
    """What a subset or a delta has for each of its glyphs, by their numbers in the whole font."""

    tables: dict[str, bytes]
    font: tuple[int, int]
    outlines: dict[int, bytes]
    metrics: dict[str, dict[int, tuple[int, int]]]
    linear: dict[int, int]
    widths: dict[int, dict[int, int]]


def _tables(data: bytes) -> dict[str, bytes]:
    reader = SFNTReader(BytesIO(data))
    if sum(entry.length for entry in reader.tables.values()) > len(data):
        raise FormatError("The tables of the font overlap")
    return {str(tag): reader[tag] for tag in reader.tables}


def _word(table: bytes, offset: int) -> int:
    return struct.unpack_from(">H", table, offset)[0]


def _with_word(table: bytes, offset: int, value: int) -> bytes:
    return table[:offset] + struct.pack(">H", value) + table[offset + 2 :]


def _metrics(table: bytes, long: int, glyphs: tuple[int, ...]) -> dict[int, tuple[int, int]]:
    """Advances and bearings; the glyphs after the first ``long`` ones have the advance of the last of those."""
    pairs = [METRIC.unpack_from(table, METRIC.size * place) for place in range(min(long, len(glyphs)))]
    rest = max(len(glyphs) - long, 0)
    if rest:
        bearings = struct.unpack_from(f">{rest}h", table, METRIC.size * long)
        pairs += ((pairs[-1][0], bearing) for bearing in bearings)
    return dict(zip(glyphs, pairs, strict=True))


def _part(data: bytes) -> _Part | None:
    """The entries of a subset or a delta, or None for a font that has all of its glyphs."""
    tables = _tables(data)
    if "dttf" not in tables:
        return None
    _, checksum, whole, _, _, _, count = HEADER.unpack_from(tables["dttf"])
    if not count:
        return None
    glyphs = struct.unpack_from(f">{count}H", tables["dttf"], HEADER.size)
    if any(after <= before for before, after in pairwise(glyphs)) or glyphs[-1] >= whole:
        raise FormatError("The list of the glyphs in a part of a font is damaged")
    long = _word(tables["head"], LOCATION_FORMAT)
    ends = struct.unpack_from(f">{count + 1}{'I' if long else 'H'}", tables["loca"])
    if not long:
        ends = tuple(2 * end for end in ends)
    if any(end < start for start, end in pairwise(ends)) or ends[-1] > len(tables["glyf"]):
        raise FormatError("The glyphs in a part of a font are damaged")
    outlines = {glyph: tables["glyf"][start:end] for glyph, (start, end) in zip(glyphs, pairwise(ends), strict=True)}
    metrics = {
        name: _metrics(tables[name], _word(tables[header], METRIC_COUNT), glyphs)
        for name, header in (("hmtx", "hhea"), ("vmtx", "vhea"))
        if name in tables and header in tables
    }
    linear = {}
    if "LTSH" in tables:
        linear = dict(zip(glyphs, struct.unpack_from(f">{count}B", tables["LTSH"], 4), strict=True))
    widths = {}
    if "hdmx" in tables:
        _, records, size = struct.unpack_from(">HHI", tables["hdmx"])
        if records and size < 2 + count:
            raise FormatError("The widths in a part of a font are damaged")
        for at in range(8, 8 + records * size, size) if records else ():
            em, _, *entries = struct.unpack_from(f">2B{count}B", tables["hdmx"], at)
            widths[em] = dict(zip(glyphs, entries, strict=True))
    return _Part(tables, (checksum, whole), outlines, metrics, linear, widths)


def _maps(data: bytes) -> dict[tuple[int, int], dict[int, int]]:
    """The glyphs of the characters, by the platform and the encoding."""
    with NumberedFont(BytesIO(data), lazy=True) as font:
        # Format 14 maps no characters, only variants of them.
        return {(table.platformID, table.platEncID): table.cmap for table in font["cmap"].tables if table.format != 14}


def _map_table(maps: dict[tuple[int, int], dict[int, int]]) -> bytes:
    """A ``cmap`` table, all in format 12."""
    directory, tables = struct.pack(">HH", 0, len(maps)), b""
    for (platform, encoding), glyphs in sorted(maps.items()):
        directory += struct.pack(">HHI", platform, encoding, 4 + 8 * len(maps) + len(tables))
        groups = []
        for character, glyph in sorted(glyphs.items()):
            if groups and groups[-1][1] == character - 1 and groups[-1][2] + character - groups[-1][0] == glyph:
                groups[-1][1] = character
            else:
                groups.append([character, character, glyph])
        tables += struct.pack(">HHIII", 12, 0, 16 + 12 * len(groups), 0, len(groups))
        tables += b"".join(struct.pack(">3I", *group) for group in groups)
    return directory + tables


class PartialFont:
    """A font of which a file has a subset, with the deltas that have been added to it."""

    def __init__(self, data: bytes):
        with reading_font():
            self._part = _part(data)
        self._data = data
        self._maps = None  # Only read to add to them.

    def with_delta(self, data: bytes) -> Self:
        """The font with the glyphs of a delta too."""
        with reading_font():
            old, new = self._part, _part(data)
            if old is None or new is None or old.font != new.font:
                raise FormatError("It adds to another font than the one before it")
            maps = dict(self._maps or _maps(self._data))
            for key, glyphs in _maps(data).items():
                maps[key] = maps.get(key, {}) | glyphs
        grown = object.__new__(type(self))
        grown._data, grown._maps = self._data, maps
        grown._part = old._replace(
            outlines=old.outlines | new.outlines,
            metrics={name: entries | new.metrics.get(name, {}) for name, entries in old.metrics.items()},
            linear=old.linear | new.linear,
            widths={em: entries | new.widths.get(em, {}) for em, entries in old.widths.items()},
        )
        return grown

    def to_bytes(self) -> bytes:
        """A font that has all glyphs again, those that are missing without outlines."""
        if self._part is None:
            return self._data
        with reading_font():
            return self._whole(self._part)

    def _whole(self, part: _Part) -> bytes:
        count = part.font[1]
        tables = {tag: table for tag, table in part.tables.items() if tag != "dttf"}
        places, outlines = [0], []
        for glyph in range(count):
            outline = part.outlines.get(glyph, b"")
            outlines.append(outline)
            places.append(places[-1] + len(outline))
        tables["glyf"] = b"".join(outlines)
        tables["loca"] = struct.pack(f">{count + 1}I", *places)
        tables["head"] = _with_word(tables["head"], LOCATION_FORMAT, 1)
        tables["maxp"] = _with_word(tables["maxp"], GLYPH_COUNT, count)
        for name, header in (("hmtx", "hhea"), ("vmtx", "vhea")):
            if name in part.metrics:
                entries = part.metrics[name]
                tables[name] = b"".join(METRIC.pack(*entries.get(glyph, (0, 0))) for glyph in range(count))
                tables[header] = _with_word(tables[header], METRIC_COUNT, count)
        if part.linear:
            tables["LTSH"] = struct.pack(">HH", 0, count) + bytes(part.linear.get(glyph, 1) for glyph in range(count))
        if part.widths:
            size = -(-(2 + count) // 4) * 4
            records = [struct.pack(">HHI", 0, len(part.widths), size)]
            for em, widths in sorted(part.widths.items()):
                record = bytes((em, max(widths.values()))) + bytes(widths.get(glyph, 0) for glyph in range(count))
                records.append(record.ljust(size, b"\0"))
            tables["hdmx"] = b"".join(records)
        if self._maps is not None:
            tables["cmap"] = _map_table(self._maps)
        file = BytesIO()
        writer = SFNTWriter(file, len(tables))
        for tag, table in tables.items():
            writer[tag] = table
        writer.close()
        return file.getvalue()
