"""The named styles of variable fonts, each made a plain font once.

What reads a font finds the style's outlines, widths and metrics where those of any other font are.
"""

from dataclasses import dataclass, replace
from io import BytesIO
from math import inf

from fontTools.misc.roundTools import otRound
from fontTools.ttLib import newTable
from fontTools.ttLib.tables.DefaultTable import DefaultTable
from fontTools.varLib.builder import buildVarData, buildVarRegionList, buildVarStore
from fontTools.varLib.varStore import VarStoreInstancer

from .binary import FormatError
from .font_tables import NumberedFont, font_number, reading_font, style_location

# Names that a family's name goes without, as LOGFONT has members for them.
MEMBERS = frozenset(("regular", "bold", "italic", "bold italic"))
ELIDABLE = 0x2
# The most instances times names that are looked at. Fonts have some hundreds of the one and tens of the other.
COMPARED = 1 << 20
LAYOUT = ("GDEF", "GSUB", "GPOS", "BASE", "JSTF")
# The version of a layout table that has other features for some designs.
VARIED = b"\0\1\0\1"


@dataclass(frozen=True)
class NamedStyle:
    """A style by the number that ``FontFace`` takes and what the name of its family adds to the font's."""

    number: int
    suffix: str
    weight: int
    italic: bool
    # The ascent and descent of the default design. With TrueType outlines GDI has them for all styles.
    cell: tuple[int, int]

    def family(self, name: str) -> str:
        """The family of the style in a font whose family has a name."""
        return f"{name} {self.suffix}" if self.suffix else name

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
            table, instances = font["STAT"].table, font["fvar"].instances
            if not table.DesignAxisRecord or not table.AxisValueArray:
                return ()
            if len(instances) * len(table.AxisValueArray.AxisValue) > COMPARED:
                return ()
            styles = [_style(font, number, style_location(font, number)) for number in range(1, len(instances) + 1)]
            if all(style.suffix for style in styles):
                # Text that asks for the font by its own name would find none, where Windows' lists have it so.
                own = _style(font, 0, {axis.axisTag: axis.defaultValue for axis in font["fvar"].axes}).suffix
                styles += [replace(style, suffix="") for style in styles if style.suffix == own]
            return tuple(styles)
    except FormatError:
        return ()


def _style(font: NumberedFont, number: int, location: dict[str, float]) -> NamedStyle:
    axes, places = font["STAT"].table.DesignAxisRecord.Axis, font["STAT"].table.AxisValueArray.AxisValue
    names, slanted = font["name"], bool(font["OS/2"].fsSelection & 1)
    weight, italic = location.get("wght", font["OS/2"].usWeightClass), slanted or location.get("ital", 0) > 0
    found, parts = {}, []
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
        if value.Flags & ELIDABLE or value in parts or name.casefold() in MEMBERS:
            continue
        if value.Format != 4 and (tag, _nominal(value)) in (("wght", 700), ("ital", 1)):
            continue
        parts.append(value)
    suffix = " ".join(filter(None, (names.getDebugName(value.ValueNameID) for value in parts)))
    return NamedStyle(number, suffix, round(weight), italic, (font["OS/2"].usWinAscent, font["OS/2"].usWinDescent))


def _nominal(value) -> float:
    return value.NominalValue if value.Format == 2 else value.Value


def _distance(value, place: float) -> float:
    """How far a place on an axis is from the ones that a STAT value names."""
    if value.Format == 2:
        return max(value.RangeMinValue - place, place - value.RangeMaxValue, 0)
    return abs(value.Value - place)


def styled(data: bytes, index: int, weight: float | None = None) -> tuple[bytes, int, NamedStyle | None]:
    """A font at the design of the style that an index asks for, as plain font data, the index in those, and the style.

    A font without such a style, or that cannot be varied, keeps its default design. ``weight`` moves TrueType
    outlines along their axis of that.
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
                axis = next((axis for axis in font["fvar"].axes if axis.axisTag == "wght"), None)
                if weight is not None and axis is not None and "glyf" in font:
                    location["wght"] = min(max(weight, axis.minValue), axis.maxValue)
                if all(location[axis.axisTag] == axis.defaultValue for axis in font["fvar"].axes):
                    return data, index, style
                return *_instance(font, location, number), style
        except FormatError:
            return data, index, style


def _instance(font: NumberedFont, location: dict[str, float], number: int) -> tuple[bytes, int]:
    from fontTools.varLib import instancer  # It takes a while, and few pictures have use for it.

    normalized = instancer.AxisLimits(location).limitAxesAndPopulateDefaults(font).normalize(font)
    # FreeType varies the outlines of a CFF2 font as they are drawn. To do it for all glyphs here can take many seconds.
    outlines = ("CFF2", "fvar", "avar") if "CFF2" in font else ()
    post = newTable("post")
    # Another format would list the names of the glyphs, which have none here.
    post.decompile(b"\0\3\0\0" + font.getTableData("post")[4:32], font)
    font["post"] = post
    _fix_layout(font, normalized)
    # To take the layout tables apart takes longer than all the others.
    kept = {tag: font.getTableData(tag) for tag in (*LAYOUT, *outlines) if tag in font}
    for tag in kept:
        if tag not in ("fvar", "avar"):
            del font[tag]
    instancer.instantiateVariableFont(
        font, location, inplace=True, overlap=instancer.OverlapMode.KEEP_AND_DONT_SET_FLAGS
    )
    for tag, data in kept.items():
        font[tag] = DefaultTable(tag)
        font[tag].data = data
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue(), number << 16 if outlines else 0


def _fix_layout(font: NumberedFont, normalized) -> None:
    """Have the layout tables' variations say the same for every design as they do for one."""
    if any(tag in font and font.getTableData(tag)[:4] == VARIED for tag in ("GSUB", "GPOS")):
        from fontTools.varLib.instancer.featureVars import instantiateFeatureVariations

        instantiateFeatureVariations(font, normalized)
    store = getattr(font["GDEF"].table, "VarStore", None) if "GDEF" in font else None
    if store is None:
        return
    deltas = VarStoreInstancer(store, font["fvar"].axes, normalized.pinnedLocation())
    # GPOS refers to them by their places. The one region does without all of the axes, so it is everywhere.
    fixed = [
        buildVarData([0], [[otRound(deltas[outer << 16 | inner])] for inner in range(len(data.Item))], optimize=False)
        for outer, data in enumerate(store.VarData)
    ]
    axes = [axis.axisTag for axis in font["fvar"].axes]
    font["GDEF"].table.VarStore = buildVarStore(buildVarRegionList([{}], axes), fixed)
