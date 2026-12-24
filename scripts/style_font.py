"""Variable fonts whose named styles tell where Windows takes a style's name from, and which ones it lists.

The letters measure the axes as those of ``axis_font.py`` do: A the weight, B whichever other axis there is, as if it
were a width of 50, 100 and 200 at its least, default and greatest value. The geometry is original and dedicated to
the public domain under CC0 1.0.
"""

from dataclasses import dataclass, field
from io import BytesIO

import axis_font

WEIGHT = ("Weight", "wght", (100, 400, 900))
WIDTH = ("Width", "wdth", (50, 100, 200))
ITALIC = ("Italic", "ital", (0, 0, 1))
SLANT = ("Slant", "slnt", (-10, 0, 0))
NAMES = {
    100: "Thin",
    200: "ExtraLight",
    300: "Light",
    400: "Regular",
    500: "Medium",
    600: "SemiBold",
    700: "Bold",
    800: "ExtraBold",
    900: "Black",
}
ELIDABLE = 2


def plain(value, name, linked=None):
    """The name of an axis's usual value, which a style's name leaves out."""
    result = {"value": value, "name": name, "flags": ELIDABLE}
    return result if linked is None else result | {"linkedValue": linked}


def weights(*values):
    return [plain(400, "Regular", 700) if value == 400 else {"value": value, "name": NAMES[value]} for value in values]


ROMAN, WIDTHS = (
    [plain(0, "Roman", 1), {"value": 1, "name": "Italic"}],
    [
        {"value": 60, "name": "Condensed"},
        plain(100, "Normal"),
        {"value": 200, "name": "Wide"},
    ],
)
UPRIGHT = [{"value": -10, "name": "Oblique"}, plain(0, "Upright")]


@dataclass(frozen=True)
class Styled:
    family: str
    # The names in ``fvar``, with where they are on the axes.
    instances: dict
    # The names in ``STAT`` by axis, None without that table.
    places: dict | None = None
    axes: tuple = (WEIGHT,)
    # Other entries for the ``name`` table, and changes to ``OS/2``.
    names: dict = field(default_factory=dict)
    selection: int = 0x40
    weight: int = 400
    postscript: bool = False
    # Places to give the instances after the font is built, outside of their axes.
    moved: dict = field(default_factory=dict)


FONTS = {
    "fvar": Styled("Styles Fvar", {NAMES[weight]: (weight,) for weight in (400, 200, 600, 700, 900)}),
    "stat": Styled("Styles Stat", {"Plain": (400,), "Fine": (300,), "Fat": (700,)}, {"wght": weights(300, 400, 700)}),
    "weights": Styled("Styles Weights", {name: (weight,) for weight, name in NAMES.items()}, {"wght": weights(*NAMES)}),
    "italic": Styled(
        "Styles Italic",
        {"Regular": (400, 0), "Bold": (700, 0), "Italic": (400, 1), "Bold Italic": (700, 1), "Light Italic": (300, 1)},
        {"wght": weights(300, 400, 700), "ital": ROMAN},
        (WEIGHT, ITALIC),
    ),
    "slant": Styled(
        "Styles Slant",
        {"Regular": (400, 0), "Bold": (700, 0), "Oblique": (400, -10), "Bold Oblique": (700, -10)},
        {"wght": weights(400, 700), "slnt": UPRIGHT},
        (WEIGHT, SLANT),
    ),
    "width": Styled(
        "Styles Width",
        {
            "Regular": (100, 400),
            "Bold": (100, 700),
            "Condensed": (60, 400),
            "Condensed Bold": (60, 700),
            "Condensed Light": (60, 300),
            "SemiBold Wide": (200, 600),
        },
        {"wdth": WIDTHS, "wght": weights(300, 400, 600, 700)},
        (WIDTH, WEIGHT),
    ),
    "thin": Styled(
        "Styles Thin",
        {"Thin": (100,), "Regular": (400,), "Bold": (700,)},
        {"wght": weights(100, 400, 700)},
        (("Weight", "wght", (100, 100, 900)),),
        {1: "Styles Thin Thin", 2: "Regular", 4: "Styles Thin Thin", 16: "Styles Thin", 17: "Thin"},
        weight=100,
    ),
    "pair": Styled(
        "Styles Pair",
        {"Regular": (400,), "Bold": (700,), "Light": (300,)},
        {"wght": weights(300, 400, 700), "ital": [plain(0, "Roman", 1)]},
    ),
    "pair-italic": Styled(
        "Styles Pair",
        {"Italic": (400,), "Bold Italic": (700,), "Light Italic": (300,)},
        {"wght": weights(300, 400, 700), "ital": [{"value": 1, "name": "Italic"}]},
        names={2: "Italic", 4: "Styles Pair Italic", 6: "StylesPair-Italic"},
        selection=1,
    ),
    "range": Styled(
        "Styles Range",
        {"Regular": (400,), "Medium": (500,), "SemiBold": (600,), "Odd": (650,), "Bold": (700,)},
        {
            "wght": [
                plain(400, "Regular", 700),
                {"nominalValue": 500, "rangeMinValue": 450, "rangeMaxValue": 550, "name": "Middling"},
                {"value": 700, "name": "Bold"},
            ]
        },
    ),
    "others": Styled("Styles Others", {"Light": (300,), "Bold": (700,)}, {"wght": weights(300, 400, 700)}),
    "far": Styled(
        "Styles Far",
        {"Regular": (400,), "Bold": (700,), "Black": (900,)},
        {"wght": weights(400, 700, 900)},
        moved={"Bold": (1200,)},
    ),
    "curves": Styled(
        "Styles Curves",
        {"Regular": (400,), "SemiBold": (600,), "Bold": (700,)},
        {"wght": weights(400, 600, 700)},
        postscript=True,
    ),
}


def _master(styled, place):
    measures = dict.fromkeys(("wght", "other"), 100) | {"wght": styled.weight}
    for (_, tag, (least, default, _)), value in zip(styled.axes, place, strict=True):
        if tag == "wght":
            measures["wght"] = value
        elif value != default:
            measures["other"] = 50 if value == least else 200
    font = axis_font.master(styled.family, measures["wght"], measures["other"], styled.postscript)
    for number, text in styled.names.items():
        font["name"].setName(text, number, 3, 1, 0x409)
    font["OS/2"].usWeightClass, font["OS/2"].fsSelection = styled.weight, styled.selection
    font["head"].macStyle = 2 if styled.selection & 1 else 0
    return font


def style_font(key):
    """The bytes of one of ``FONTS``."""
    from fontTools import varLib
    from fontTools.designspaceLib import AxisDescriptor, DesignSpaceDocument, InstanceDescriptor, SourceDescriptor
    from fontTools.otlLib.builder import buildStatTable

    styled, document = FONTS[key], DesignSpaceDocument()
    defaults = tuple(axis[2][1] for axis in styled.axes)
    places = {defaults: None}
    for index, (name, tag, (least, default, most)) in enumerate(styled.axes):
        document.addAxis(AxisDescriptor(name=name, tag=tag, minimum=least, default=default, maximum=most))
        places |= {(*defaults[:index], value, *defaults[index + 1 :]): None for value in (least, most)}
    axes = [name for name, *_ in styled.axes]
    for place in places:
        location = dict(zip(axes, place, strict=True))
        document.addSource(SourceDescriptor(name=repr(place), font=_master(styled, place), location=location))
    for style, place in styled.instances.items():
        instance = InstanceDescriptor(familyName=styled.family, styleName=style)
        instance.designLocation = dict(zip(axes, place, strict=True))
        instance.postScriptFontName = f"{styled.family}-{style}".replace(" ", "")
        document.addInstance(instance)
    font, *_ = varLib.build(document)
    if "STAT" in font:
        del font["STAT"]
    if styled.places is not None:
        titles = {tag: name for name, tag, _ in (WEIGHT, WIDTH, ITALIC, SLANT)}
        tables = [{"tag": tag, "name": titles[tag], "values": values} for tag, values in styled.places.items()]
        buildStatTable(font, tables, elidedFallbackName=2)
    for instance in font["fvar"].instances:
        if moved := styled.moved.get(font["name"].getDebugName(instance.subfamilyNameID)):
            instance.coordinates = dict(zip((axis[1] for axis in styled.axes), moved, strict=True))
    stream = BytesIO()
    font.recalcTimestamp = False
    font.save(stream)
    return stream.getvalue()
