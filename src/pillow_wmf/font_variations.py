"""The named styles of variable fonts, each made a plain font once.

What reads a font finds the style's outlines, widths and metrics where those of any other font are.
"""

import struct
from array import array
from dataclasses import dataclass, replace
from io import BytesIO
from math import inf

from fontTools.misc.roundTools import otRound
from fontTools.ttLib import newTable
from fontTools.ttLib.tables.DefaultTable import DefaultTable
from fontTools.ttLib.tables.otBase import OTTableReader, OTTableWriter
from fontTools.ttLib.tables.otTables import VarStore
from fontTools.varLib.builder import buildVarData, buildVarRegionList, buildVarStore
from fontTools.varLib.models import normalizeLocation, supportScalar
from fontTools.varLib.varStore import VarStoreInstancer

from .binary import FormatError
from .font_family import PERCENT, FontNames, Member
from .font_tables import NumberedFont, font_number, reading_font, style_location

# Names that a family's name goes without, as LOGFONT has members for them.
MEMBERS = frozenset(("regular", "bold", "italic", "bold italic"))
ELIDABLE = 0x2
# The places on axes whose names DirectWrite leaves out of a family's, whatever they are, and GDI+ with it.
USUAL = (("wght", 375, 425), ("wght", 675, 725), ("ital", 0, 0), ("ital", 1, 1))
# The most that is looked at to name the styles: for each on each axis, all that the font names. Fonts have some
# thousands.
COMPARED = 1 << 20
LAYOUT = ("GDEF", "GSUB", "GPOS", "BASE", "JSTF")
# What nothing here reads, and fontTools would vary too. Tables in capitals come before their usual ones to it.
UNUSED = ("STAT", "COLR", "VARC", "GLYF", "GVAR", "LOCA", "MAXP", "HHEA", "HMTX", "VHEA", "VMTX")
# How the advances vary. The outlines of a TrueType font say it too, and may say something else: Windows believes
# ``HVAR``, but not ``VVAR`` about upright advances.
ADVANCES = ("HVAR", "VVAR")
# The tables that vary outlines, the values of instructions, metrics and advances, by fontTools' functions for them.
VARYING = {
    "gvar": "instantiateGvar",
    "cvar": "instantiateCvar",
    "MVAR": "instantiateMVAR",
    "HVAR": "instantiateHVAR",
    "VVAR": "instantiateVVAR",
}
# The version of a layout table that has other features for some designs.
VARIED = b"\0\1\0\1"


@dataclass(frozen=True)
class NamedStyle:
    """A style by the number that ``FontFace`` takes and what the name of its family adds to the font's."""

    number: int
    suffix: str
    # That of its name, and that of its place on the axis, which may be another.
    weight: int
    place: float
    italic: bool
    width: float
    # The ascent and descent of the default design. With TrueType outlines GDI has them for all styles.
    cell: tuple[int, int]
    # What it is called in its family, whose name comes before it in the name of the font by itself.
    name: str = ""
    # Its place on each axis in 2.14, which instructions can ask for.
    coordinates: tuple[int, ...] = ()
    # The suffix for GDI+.
    listed_suffix: str = ""

    def family(self, name: str) -> str:
        """The family of the style in a font whose family has a name."""
        return f"{name} {self.suffix}" if self.suffix else name

    def listed_family(self, name: str) -> str:
        """The same for GDI+, which may have other styles in one family."""
        return f"{name} {self.listed_suffix}" if self.listed_suffix else name

    def member(self, names: FontNames) -> Member:
        """What the style is in the family of a font with these names."""
        font = names.member()
        width = min(PERCENT.values(), key=lambda percent: abs(percent - self.width)) if self.width else font.width
        return replace(font, weight=min(round(self.place), 999), width=width, slope=2 * self.italic)

    def bold_from(self, truetype: bool) -> float:
        """The weight from which GDI does not embolden the style."""
        return 500 if truetype else inf


def named_styles(font: NumberedFont) -> tuple[NamedStyle, ...]:
    """The styles that Windows lists for a variable font instead of its default design; none if it lists that alone.

    ``fvar`` tells where they are and ``STAT`` what they are called, whatever ``fvar`` calls them. GDI knows no more
    than four of a family, so the others have families of their own. A damaged table leaves the default design.
    """
    if "fvar" not in font or "STAT" not in font:
        return ()
    try:
        with reading_font():
            instances = font["fvar"].instances
            if not instances or len(instances) * _listed(font.reader["STAT"]) > COMPARED:
                return ()
            table = font["STAT"].table
            if not table.DesignAxisRecord or not table.AxisValueArray:
                return ()
            if compared(font) > COMPARED:
                return ()
            styles = [_style(font, number, style_location(font, number)) for number in range(1, len(instances) + 1)]
            if all(style.suffix for style in styles):
                # Text that asks for the font by its own name would find none, where Windows' lists have it so.
                own = _style(font, 0, {axis.axisTag: axis.defaultValue for axis in font["fvar"].axes}).suffix
                plain = {} if any(not style.listed_suffix for style in styles) else {"listed_suffix": ""}
                styles += [replace(style, suffix="", **plain) for style in styles if style.suffix == own]
            return tuple(styles)
    except FormatError:
        return ()


def _listed(table: bytes) -> int:
    """How many places on axes a ``STAT`` table gives names to. Names may share their bytes, but each gets a copy."""
    count, start = struct.unpack_from(">HI", table, 12)
    offsets = table[start : start + 2 * count]
    places = (start + int.from_bytes(offsets[at : at + 2]) for at in range(0, len(offsets), 2))
    # Those of format 4 have the number of their places after it.
    return sum(int.from_bytes(table[at + 2 : at + 4]) if table[at : at + 2] == b"\0\4" else 1 for at in places)


def compared(font: NumberedFont) -> int:
    """How much there is to look at to name the styles of a variable font."""
    table = font["STAT"].table
    named = len(table.AxisValueArray.AxisValue) + len(font["name"].names)
    return len(font["fvar"].instances) * len(table.DesignAxisRecord.Axis) * named


def _style(font: NumberedFont, number: int, location: dict[str, float]) -> NamedStyle:
    axes, places = font["STAT"].table.DesignAxisRecord.Axis, font["STAT"].table.AxisValueArray.AxisValue
    names, slanted = font["name"], bool(font["OS/2"].fsSelection & 1)
    weight, italic = location.get("wght", font["OS/2"].usWeightClass), slanted or location.get("ital", 0) > 0
    width, found, parts, listed, called = location.get("wdth", 0), {}, [], [], []
    for value in places:
        if value.Format == 4 and all(
            location.get(axes[record.AxisIndex].AxisTag) == record.Value for record in value.AxisValueRecord
        ):
            found |= dict.fromkeys((record.AxisIndex for record in value.AxisValueRecord), value)
    for index, axis in enumerate(axes):
        near = [value for value in places if value.Format != 4 and value.AxisIndex == index]
        if index not in found and near:
            # An axis of the family that this font does not have.
            place = location.get(axis.AxisTag, float(slanted) if axis.AxisTag == "ital" else _nominal(near[0]))
            found[index] = min(near, key=lambda value: _distance(value, place))  # noqa: B023
    for index in sorted(found, key=lambda index: axes[index].AxisOrdering):
        value, tag = found[index], axes[index].AxisTag
        name = names.getDebugName(value.ValueNameID) or ""
        if value.Format != 4:
            if tag == "wght":
                weight = _nominal(value)
            italic |= tag == "ital" and _nominal(value) > 0
        italic |= "italic" in name.casefold().split()
        if value.Flags & ELIDABLE or value in called:
            continue
        called.append(value)
        if not _usual(value, axes):
            listed.append(value)
        if name.casefold() in MEMBERS:
            continue
        if value.Format != 4 and (tag, _nominal(value)) in (("wght", 700), ("ital", 1)):
            continue
        parts.append(value)
    suffix, listed_suffix, name = (
        " ".join(filter(None, (names.getDebugName(value.ValueNameID) for value in values)))
        for values in (parts, listed, called)
    )
    if not name:
        name = names.getDebugName(getattr(font["STAT"].table, "ElidedFallbackNameID", None) or 2) or "Regular"
    cell = font["OS/2"].usWinAscent, font["OS/2"].usWinDescent
    place = location.get("wght", weight)
    return NamedStyle(number, suffix, round(weight), place, italic, width, cell, name, listed_suffix=listed_suffix)


def _usual(value, axes) -> bool:
    """Whether DirectWrite leaves the name of a STAT value out of a family's.

    Of a value for several axes it goes by the first alone, so that a condensed bold font could be the bold one of the
    normal width. Here all have to be usual.
    """
    if value.Format == 4:
        places = [(axes[record.AxisIndex].AxisTag, record.Value) for record in value.AxisValueRecord]
    else:
        places = [(axes[value.AxisIndex].AxisTag, _nominal(value))]
    return all(any(tag == each and low <= place <= high for each, low, high in USUAL) for tag, place in places)


def _nominal(value) -> float:
    return value.NominalValue if value.Format == 2 else value.Value


def _distance(value, place: float) -> float:
    """How far a place on an axis is from the ones that a STAT value names."""
    if value.Format == 2:
        return max(value.RangeMinValue - place, place - value.RangeMaxValue, 0)
    return abs(value.Value - place)


def styled(data: bytes, index: int) -> tuple[bytes, int, NamedStyle | None]:
    """A font at the design of the style that an index asks for, as plain font data, the index in those, and the style.

    A font without such a style, or that cannot be varied, keeps its default design.
    """
    index, number = font_number(index), index >> 16
    if not number:
        return data, index, None
    with (
        reading_font(),
        NumberedFont(BytesIO(data), fontNumber=index, recalcBBoxes=False, recalcTimestamp=False) as font,
    ):
        style = next((style for style in named_styles(font) if style.number == number), None)
        if style is None:
            return data, index, None
        try:
            with reading_font():
                location = style_location(font, number)
                place = _place(font, location)
                if not any(place.values()):
                    return data, index, style
                coordinates = tuple(otRound(place[axis.axisTag] * 0x4000) for axis in font["fvar"].axes)
                return *_instance(font, location, place, number), replace(style, coordinates=coordinates)
        except FormatError:
            return data, index, style


def bent_default(data: bytes, index: int) -> tuple[bytes, int]:
    """A variable font at its default design, as plain font data and the index in those, for the index of a named style.

    The format asks for an ``avar`` table that leaves the default design alone, but GDI+ draws it where the table says.
    """
    index, number = font_number(index), index >> 16
    with (
        reading_font(),
        NumberedFont(BytesIO(data), fontNumber=index, recalcBBoxes=False, recalcTimestamp=False) as font,
    ):
        try:
            with reading_font():
                location = {axis.axisTag: axis.defaultValue for axis in font["fvar"].axes}
                place = _place(font, location)
                # Of outlines that FreeType varies, the place is written in that of the style.
                return _instance(font, location, place, number) if any(place.values()) else (data, index)
        except FormatError:
            return data, index


def _place(font: NumberedFont, location: dict[str, float]) -> dict[str, float]:
    """A place on the axes from -1 to 1, as ``avar`` bends them.

    In version 2 of the table, places on some axes also move those on others. Windows leaves that out.
    """
    axes, table = font["fvar"].getAxes(), font.getTableData("avar") if "avar" in font else b""
    # Windows keeps a place to 16 bits, before it is bent and after. The table has 14.
    place = {tag: otRound(value * 0x10000) for tag, value in normalizeLocation(location, axes).items()}
    at = 8
    for tag in list(axes)[: struct.unpack_from(">H", table, 6)[0]] if table else ():
        (count,) = struct.unpack_from(">H", table, at)
        numbers = struct.unpack_from(f">{2 * count}h", table, at + 2)
        place[tag] = _bent(place[tag], [4 * number for number in numbers])
        at += 2 + 4 * count
    return {tag: value / 0x10000 for tag, value in place.items()}


def _bent(place: int, numbers: list[int]) -> int:
    """Where ``avar`` has a place on an axis, by pairs of places that it names.

    They need not reach to the ends of the axis: Windows goes on as between the first two before those, and leaves
    alone what comes after the last. Of a single pair it makes nothing that is always the same.
    """
    pairs = list(zip(numbers[::2], numbers[1::2], strict=True))
    if len(pairs) < 2 or place > pairs[-1][0]:
        return place
    (start, low), (end, high) = next(
        (part for part in zip(pairs, pairs[1:], strict=False) if place <= part[1][0]), pairs[-2:]
    )
    bent = low + otRound((high - low) * (place - start) / (end - start)) if end > start else high
    return min(max(bent, -0x10000), 0x10000)


def _advances(font: NumberedFont, place: dict[str, float]) -> dict[str, int]:
    """The advances of the glyphs at a place, by ``HVAR``."""
    table = font["HVAR"].table
    changes = VarStoreInstancer(table.VarStore, font["fvar"].axes, place)
    parts = table.AdvWidthMap.mapping if table.AdvWidthMap else None
    return {
        name: max(0, advance + otRound(changes[parts[name] if parts else font.getGlyphID(name)]))
        for name, (advance, _) in font["hmtx"].metrics.items()
    }


def _cut_inferred(font: NumberedFont, place: dict[str, float]) -> None:
    """Move the points that ``gvar`` leaves out by whole units, as Windows does.

    It cuts how far each entry moves them, and rounds the points that an entry names only once they are summed.
    """
    outlines, metrics = font["glyf"], font["hmtx"].metrics
    for name, entries in font["gvar"].variations.items():
        for entry in entries:
            named = [change is not None for change in entry.coordinates]
            if all(named) or not (share := supportScalar(place, entry.axes)):
                continue
            points, control = outlines._getCoordinatesAndControls(name, metrics)
            entry.calcInferredDeltas(points, control.endPts)
            # In single precision, or a unit could be lost to noise.
            (share,) = array("f", (share,))
            across, down = (
                array("f", [change * share for change in array("f", changes)])
                for changes in zip(*entry.coordinates, strict=True)
            )
            entry.coordinates = [
                (x, y) if kept else (int(x), int(y)) for kept, x, y in zip(named, across, down, strict=True)
            ]
            entry.axes = {}


def _straight(font: NumberedFont, place: dict[str, float], number: int) -> bytes:
    """The ``fvar`` table with a style where it is without ``avar``, which FreeType has rules of its own for."""
    data = bytearray(font.getTableData("fvar"))
    start, _, count, size, _, step = struct.unpack_from(">6H", data, 4)
    numbers = []
    for tag, (least, default, most) in font["fvar"].getAxes().items():
        value = place[tag]
        numbers.append(otRound((default + value * (most - default if value > 0 else default - least)) * 0x10000))
    struct.pack_into(f">{count}i", data, start + count * size + (number - 1) * step + 4, *numbers)
    return bytes(data)


def _instance(
    font: NumberedFont, location: dict[str, float], place: dict[str, float], number: int
) -> tuple[bytes, int]:
    from fontTools.varLib import instancer  # It takes a while, and few pictures have use for it.

    # FreeType varies the outlines of a CFF2 font as they are drawn. To do it for all glyphs here can take many seconds.
    outlines = ("CFF2", "fvar") if "CFF2" in font else ()
    post = newTable("post")
    # Another format would list the names of the glyphs, which have none here.
    post.decompile(b"\0\3\0\0" + font.getTableData("post")[4:32], font)
    font["post"] = post
    # To take the layout tables apart takes longer than all the others.
    kept = {tag: font.getTableData(tag) for tag in (*LAYOUT, *outlines) if tag in font}
    if outlines:
        kept["fvar"] = _straight(font, place, number)
    # Conditions in them have 14 bits.
    kept |= _fixed_layout(kept, font, {tag: otRound(value * 0x4000) / 0x4000 for tag, value in place.items()})
    for tag in (*kept, *UNUSED, "avar", *(() if outlines else ("VVAR",))):
        if tag in font and tag != "fvar":
            del font[tag]
    advances = None if outlines or "HVAR" not in font else _advances(font, place)
    average = font["OS/2"].xAvgCharWidth
    limits = instancer.NormalizedAxisLimits({tag: (value,) * 3 for tag, value in place.items()})
    if "gvar" in font:
        _cut_inferred(font, place)
    for tag, vary in VARYING.items():
        if tag in font:
            getattr(instancer, vary)(font, limits)
    for name, advance in (advances or {}).items():
        font["hmtx"][name] = advance, font["hmtx"][name][1]
    instancer.instantiateVariableFont(
        font, location, inplace=True, overlap=instancer.OverlapMode.KEEP_AND_DONT_SET_FLAGS
    )
    # Windows goes by that of the default design. fontTools has it follow the advances.
    font["OS/2"].xAvgCharWidth = average
    for tag, data in kept.items():
        font[tag] = DefaultTable(tag)
        font[tag].data = data
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue(), number << 16 if outlines else 0


def _fixed_layout(tables: dict[str, bytes], font: NumberedFont, location: dict[str, float]) -> dict[str, bytes]:
    """The layout tables whose variations change the design, saying the same for every design as they do for one."""
    axes = font["fvar"].axes
    fixed = {
        tag: _fixed_features(tables[tag], [location[axis.axisTag] for axis in axes])
        for tag in ("GSUB", "GPOS")
        if tables.get(tag, b"")[:4] == VARIED
    }
    if at := variation_store("GDEF", tables.get("GDEF", b"")):
        fixed["GDEF"] = _fixed_store(tables["GDEF"], at, font, location)
    return fixed


def _fixed_features(data: bytes, places: list[float]) -> bytes:
    """A layout table with the features that it has at a place on the axes, and no others."""
    scripts, features, lookups, varied = struct.unpack_from(">3HI", data, 4)
    (count,) = struct.unpack_from(">H", data, features)
    records = [struct.unpack_from(">4sH", data, features + 2 + 6 * index) for index in range(count)]
    found = {index: features + offset for index, (_, offset) in enumerate(records)}
    if varied:
        found |= _alternates(data, varied, places)
    tables, offsets, end = [], {}, 2 + 6 * count
    for at in dict.fromkeys(found[index] for index in range(count)):
        size = 2 * struct.unpack_from(">H", data, at + 2)[0]
        offsets[at] = end
        # Without its parameters, which are for people to choose it by.
        tables.append(b"\0\0" + data[at + 2 : at + 4 + size])
        end += len(tables[-1])
        if end > 0xFFFF:
            raise FormatError("The font has too many features")
    entries = (struct.pack(">4sH", tag, offsets[found[index]]) for index, (tag, _) in enumerate(records))
    added = b"".join((struct.pack(">H", count), *entries, *tables))
    # They go before all else, as an offset to them has 16 bits. Tables count from where they start themselves.
    header = struct.pack(">2H3H", 1, 0, scripts and scripts + len(added), 14, lookups and lookups + len(added))
    return header + data[10:14] + added + data[14:]


def _alternates(data: bytes, varied: int, places: list[float]) -> dict[int, int]:
    """Where the features are that others have in their stead at a place on the axes, by the numbers of those."""
    (records,) = struct.unpack_from(">I", data, varied + 4)
    for conditions, instead in struct.iter_unpack(">2I", data[varied + 8 : varied + 8 + 8 * records]):
        if not conditions or _met(data, varied + conditions, places):
            at = varied + instead
            (count,) = struct.unpack_from(">H", data, at + 4)
            each = struct.iter_unpack(">HI", data[at + 6 : at + 6 + 6 * count])
            return {index: at + offset for index, offset in each} if instead else {}
    return {}


def _met(data: bytes, at: int, places: list[float]) -> bool:
    """Whether a place on the axes is within all the ranges of a set. One of a kind not known here is not met."""
    (count,) = struct.unpack_from(">H", data, at)
    for offset in struct.unpack_from(f">{count}I", data, at + 2):
        kind, axis, least, most = struct.unpack_from(">2H2h", data, at + offset)
        if kind != 1 or axis >= len(places) or not least <= round(places[axis] * 0x4000) <= most:
            return False
    return True


def variation_store(tag: str, data: bytes) -> int:
    """Where a table has the store of what varies in it, 0 for none."""
    if tag == "GDEF":
        return struct.unpack_from(">I", data, 14)[0] if data[:4] == b"\0\1\0\3" else 0
    if tag == "MVAR":
        return struct.unpack_from(">H", data, 10)[0]
    return struct.unpack_from(">I", data, 4)[0]


def _fixed_store(data: bytes, at: int, font: NumberedFont, location: dict[str, float]) -> bytes:
    """A table with another store at its end, that GPOS refers to by the same places."""
    store = VarStore()
    store.decompile(OTTableReader(data, offset=at), font)
    deltas = VarStoreInstancer(store, font["fvar"].axes, location)
    # The one region does without all of the axes, so it is everywhere.
    fixed = [
        buildVarData([0], [[otRound(deltas[outer << 16 | inner])] for inner in range(len(part.Item))], optimize=False)
        for outer, part in enumerate(store.VarData)
    ]
    writer = OTTableWriter()
    axes = [axis.axisTag for axis in font["fvar"].axes]
    buildVarStore(buildVarRegionList([{}], axes), fixed).compile(writer, font)
    return data[:14] + struct.pack(">I", len(data)) + data[18:] + writer.getAllData()
