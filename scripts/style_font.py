"""Variable fonts whose named styles tell where Windows takes a style's name from, and which ones it lists.

The letters measure the axes as those of ``axis_font.py`` do: A the weight, B whichever other axis there is, as if it
were a width of 50, 100 and 200 at its least, default and greatest value. The geometry is original and dedicated to
the public domain under CC0 1.0.

``SHEETS`` are the ones in ``test/fonts`` that sheets draw. Their lines for underlined and struck out
text move and grow with the weight. Alef and dal are the A and the B again, nearer to each other the heavier they are.
"""

from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path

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
    # Whether ``head`` calls it bold, as ``OS/2`` does unless told.
    bold: bool | None = None
    weight: int = 400
    width: int = 5
    postscript: bool = False
    # Places to give the instances after the font is built, outside of their axes.
    moved: dict = field(default_factory=dict)
    # Whether it has what the sheets draw besides A and B.
    drawn: bool = False
    # Characters that have the glyphs of others, and the size of the em, to which the measures here are scaled.
    alike: dict = field(default_factory=dict)
    units: int = 1000
    # What ``avar`` makes of the normalized places on an axis, and which places on all axes it moves together, and where to.
    bends: dict = field(default_factory=dict)
    joint: tuple = ()
    # How much more the advances vary by ``HVAR`` than by the outlines, which say so too.
    apart: int = 1
    # What the lightest and the heaviest design have instead: the ascents of the cell and of the line, and the descent.
    cells: dict = field(default_factory=dict)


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
    "styles.ttf": Styled(
        "Pillow WMF Styles",
        {
            "Regular": (100, 400),
            "Bold": (100, 700),
            "Light": (100, 300),
            "Medium": (100, 500),
            "SemiBold": (100, 600),
            "Condensed": (60, 400),
            "Condensed Bold": (60, 700),
        },
        {"wdth": WIDTHS, "wght": weights(300, 400, 500, 600, 700)},
        (WIDTH, WEIGHT),
        drawn=True,
    ),
    "styles.otf": Styled(
        "Pillow WMF CFF2 Styles",
        {"Regular": (400,), "SemiBold": (600,), "Bold": (700,)},
        {"wght": weights(400, 600, 700)},
        postscript=True,
        drawn=True,
    ),
    "curved-weights": Styled(
        "Styles Curved Weights",
        {"Regular": (400,), "Light": (300,), "Medium": (500,), "SemiBold": (600,), "Bold": (700,)},
        {"wght": weights(300, 400, 500, 600, 700)},
        postscript=True,
    ),
    # Which styles count as each other's bold and italic ones: by width, by slope and from which weight on.
    "narrow": Styled(
        "Styles Narrow",
        {"Regular": (100, 400), "Bold": (100, 700), "Condensed": (60, 400), "Condensed Light": (60, 300)},
        {"wdth": WIDTHS, "wght": weights(300, 400, 700)},
        (WIDTH, WEIGHT),
    ),
    "upright-medium": Styled(
        "Styles Upright Medium",
        {"Regular": (400, 0), "Medium": (500, 0), "Italic": (400, 1)},
        {"wght": weights(400, 500), "ital": ROMAN},
        (WEIGHT, ITALIC),
    ),
    "no-bold-italic": Styled(
        "Styles No Bold Italic",
        {"Regular": (400, 0), "Italic": (400, 1), "Bold": (700, 0)},
        {"wght": weights(400, 700), "ital": ROMAN},
        (WEIGHT, ITALIC),
    ),
    "no-italic": Styled(
        "Styles No Italic",
        {"Regular": (400, 0), "Bold": (700, 0), "Bold Italic": (700, 1)},
        {"wght": weights(400, 700), "ital": ROMAN},
        (WEIGHT, ITALIC),
    ),
    "oblique": Styled(
        "Styles Oblique",
        {"Regular": (400, 0), "Oblique": (400, -10), "Light": (300, 0)},
        {"wght": weights(300, 400), "slnt": UPRIGHT},
        (WEIGHT, SLANT),
    ),
    # The default design is upright, whatever its name says.
    "slanted": Styled(
        "Styles Slanted",
        {"Regular": (400, 0), "SemiBold": (600, 0)},
        {"wght": weights(400, 600), "slnt": UPRIGHT},
        (WEIGHT, SLANT),
    ),
    "step": Styled(
        "Styles Step",
        {"Regular": (400,), "Step": (510,)},
        {"wght": [*weights(400), {"value": 510, "name": "Step"}]},
    ),
    "carried": Styled(
        "Styles Carried",
        {NAMES[weight]: (weight,) for weight in (400, 300, 600, 700, 900)},
        {"wght": weights(300, 400, 600, 700, 900)},
    ),
}
BOLD_FLAG, OBLIQUE_FLAG = 0x20, 0x200
# Fonts of one weight, without axes. In some the flag for bold contradicts the weight.
STATIC = {
    f"static-{kind}-{weight}{'-flag' * flagged}".lower(): Styled(
        f"Styles {kind} {weight}{' Flag' * flagged}",
        {},
        axes=(),
        names={2: "Bold"} if flagged else {},
        selection=BOLD_FLAG if flagged else 0x40,
        weight=weight,
        postscript=kind == "PostScript",
    )
    for kind in ("TrueType", "PostScript")
    for weight, flagged in (
        *((weight, False) for weight in (400, 450, 500, 550, 600, 650, 700, 800)),
        *((weight, True) for weight in (400, 550)),
    )
}
# Those of the sheets that show which weights are thickened. The last two are bold by one of the two flags.
WEIGHTS = {
    "weight-500.ttf": Styled("Pillow WMF Weight 500", {}, axes=(), weight=500),
    "weight-600.otf": Styled("Pillow WMF Weight 600", {}, axes=(), weight=600, postscript=True),
    "weight-700.ttf": Styled("Pillow WMF Weight 700", {}, axes=(), weight=700),
    "weight-flag-os2.ttf": Styled("Pillow WMF Flag OS2", {}, axes=(), selection=BOLD_FLAG, bold=False),
    "weight-flag-head.ttf": Styled("Pillow WMF Flag Head", {}, axes=(), bold=True),
    # Variable ones without a bold style.
    "weights.ttf": Styled("Pillow WMF Varied", {"Regular": (400,), "Light": (300,)}, {"wght": weights(300, 400)}),
    "weights.otf": Styled(
        "Pillow WMF Curved",
        {"Regular": (400,), "Light": (300,), "Medium": (500,), "SemiBold": (600,)},
        {"wght": weights(300, 400, 500, 600)},
        postscript=True,
    ),
    # One with italic styles, and a default design that is not the regular one.
    "italics.ttf": Styled(
        "Pillow WMF Italics",
        {
            "Light": (300, 0),
            "Light Italic": (300, 1),
            "Regular": (400, 0),
            "Italic": (400, 1),
            "Medium": (500, 0),
            "SemiBold": (600, 0),
            "SemiBold Italic": (600, 1),
        },
        {"wght": weights(300, 400, 500, 600), "ital": ROMAN},
        (("Weight", "wght", (100, 300, 900)), ITALIC),
        {
            1: "Pillow WMF Italics Light",
            2: "Regular",
            4: "Pillow WMF Italics Light",
            16: "Pillow WMF Italics",
            17: "Light",
        },
        weight=300,
    ),
}


def member(family, weight, face="", *, width="", italic=False, postscript=False, **more):
    """One of the files of a family, with the names that such files have.

    ``face`` is the name of its weight in the family. GDI knows no more than four of one name, so any but these names
    a family of its own.
    """
    face = face or NAMES[weight]
    apart = " ".join(part for part in (width, face) if part not in ("", "Regular", "Bold"))
    bold = face == "Bold"
    own = f"{family} {apart}" if apart else family
    style = " ".join(["Bold"] * bold + ["Italic"] * italic) or "Regular"
    whole = " ".join(
        [width] * bool(width) + [face] * (face != "Regular" or not (width or italic)) + ["Italic"] * italic
    )
    full, single = own if style == "Regular" else f"{own} {style}", f"{family}-{whole}".replace(" ", "")
    names = {2: style, 4: full, 6: single, 16: family, 17: whole}
    selection = BOLD_FLAG * bold | italic or 0x40
    more = {"names": names, "selection": selection, "weight": weight, "postscript": postscript} | more
    return Styled(own, {}, axes=(), **more)


# Families whose files are one only by their typographic names, with a bold one and without.
GROUPED, PAIRED = "Pillow WMF Group", "Pillow WMF Pair"
SEPARATE = {
    **{f"group-{NAMES[weight].lower()}.ttf": member(GROUPED, weight) for weight in (300, 400, 600, 700)},
    **{f"pair-{NAMES[weight].lower()}.otf": member(PAIRED, weight, postscript=True) for weight in (300, 400)},
}
# Families that are one by the words in their names alone, of which the tables say something else.
CONTRARY = {
    "slope-regular.ttf": Styled("Pillow WMF Slope", {}, axes=()),
    "slope-oblique.ttf": Styled("Pillow WMF Slope Oblique", {}, axes=()),
    "slope-bold-italic.ttf": Styled("Pillow WMF Slope Bold Italic", {}, axes=()),
    "words-regular.ttf": Styled("Pillow WMF Words", {}, axes=()),
    "words-oblique.ttf": Styled("Pillow WMF Words Oblique", {}, axes=()),
    "words-black.ttf": Styled("Pillow WMF Words Black", {}, axes=()),
    "near-regular.ttf": Styled("Pillow WMF Near", {}, axes=()),
    "near-medium.ttf": Styled("Pillow WMF Near Medium", {}, axes=(), weight=375),
    "width-regular.ttf": Styled("Pillow WMF Width", {}, axes=()),
    "width-condensed.ttf": Styled("Pillow WMF Width Condensed", {}, axes=(), weight=600),
    "lean-regular.ttf": Styled("Pillow WMF Lean", {}, axes=()),
    "lean-italic.ttf": Styled("Pillow WMF Lean Italic", {}, axes=(), selection=OBLIQUE_FLAG),
    # The one has a bold oblique font but no oblique one, the other a semibold italic one but no bold italic one.
    "both-regular.ttf": Styled("Pillow WMF Both", {}, axes=()),
    "both-bold-oblique.ttf": Styled("Pillow WMF Both Bold Oblique", {}, axes=()),
    "tilt-regular.ttf": Styled("Pillow WMF Tilt", {}, axes=()),
    "tilt-italic.ttf": Styled("Pillow WMF Tilt", {}, axes=(), names={2: "Italic"}, selection=1),
    "tilt-semibold-italic.ttf": Styled("Pillow WMF Tilt SemiBold Italic", {}, axes=()),
}
# Two whose bold italic is slanted alone, as that of Pillow WMF Slope is, with letters for all directions and an ellipsis.
MADE = "Pillow WMF Made", "Pillow WMF Fine"
SLANTED = {
    f"{family.rpartition(' ')[2]}-{style or 'regular'}.ttf".lower().replace(" ", "-"): Styled(
        f"{family} {style}".strip(), {}, axes=(), alike={0x5D0: "A", 0x5D1: "B", 0x2026: "B"}, units=units
    )
    for family, units in zip(MADE, (1000, 2048), strict=True)
    for style in ("", "Oblique", "Bold Italic")
}


def several(family, *weights_):
    """A font with styles of these weights in this order, of which those from 450 to 620 have one name."""
    places = [
        plain(400, "Regular"),
        {"nominalValue": 500, "rangeMinValue": 450, "rangeMaxValue": 620, "name": "Middling"},
    ]
    places.append({"value": 700, "name": "Bold"})
    return Styled(f"Styles {family}", {f"W{weight}": (weight,) for weight in weights_}, {"wght": places})


SEVERAL = {
    "later": several("Later", 400, 600, 500),
    "thrice": several("Thrice", 400, 450, 500, 600, 700),
    "limit": several("Limit", 400, 540, 551),
}
# Weights at which an advance tells to how many bits the place on the axis is kept, before and after it is bent.
FINE = 110.5, 112.5, 130.5, 154.5, 177.5, 253, 349, 373, 420, 444, 556, 626, 682, 726, 766, 794, 842
BENT = {"wght": {-1: -1, -0.6: -0.2, 0: 0, 0.4: 0.7, 1: 1}, "wdth": {-1: -1, -0.5: -0.9, 0: 0, 0.3: 0.15, 1: 1}}


def bent(family, bends, *weights_, **more):
    """A font with a style for each of these weights, whose weight axis is bent."""
    names = {weight: NAMES.get(weight, f"W{weight:g}".replace(".", "x")) for weight in weights_}
    places = [
        plain(400, "Regular", 700) if weight == 400 else {"value": weight, "name": name}
        for weight, name in names.items()
    ]
    instances = {name: (weight,) for weight, name in names.items()}
    return Styled(f"Styles {family}", instances, {"wght": places}, bends={"wght": bends}, **more)


# Those of the sheets, with outlines of either kind.
DRAWN_BENT = {
    "bends.ttf": replace(FONTS["styles.ttf"], family="Pillow WMF Bends", bends=BENT),
    "bends.otf": replace(FONTS["styles.otf"], family="Pillow WMF CFF2 Bends", bends=BENT),
}
ALL = 400, 100, 200, 300, 450, 500, 600, 700, 800, 900
BENDS = {
    "bent": bent("Bent", BENT["wght"], *ALL),
    "bent-curves": bent("Bent PS", BENT["wght"], *ALL, postscript=True),
    "bent-fine": bent("Bent Fine", BENT["wght"], 400, *FINE),
    # Maps that leave out what the format asks for: the ends, the default, or all but one place. One has ends elsewhere,
    # one goes back, and one has no places.
    "bent-inner": bent("Bent Inner", {-0.6: -0.2, 0: 0, 0.4: 0.7}, *ALL),
    "bent-low": bent("Bent Low", {-0.6: -0.8, 0: 0, 0.4: 0.2}, *ALL),
    "bent-lone": bent("Bent Lone", {0.4: 0.7}, *ALL),
    "bent-default": bent("Bent Default", {-1: -1, -0.6: -0.2, 0.4: 0.7, 1: 1}, *ALL),
    "bent-moved": bent("Bent Moved", {-1: -1, 0: 0.2, 1: 1}, *ALL),
    "bent-short": bent("Bent Short", {-1: -0.5, 0: 0, 1: 0.6}, *ALL),
    "bent-back": bent("Bent Back", {-1: -1, -0.5: -0.9, -0.25: -0.1, 0: 0, 0.4: 0.8, 0.8: 0.3, 1: 1}, *ALL),
    "apart": bent("Apart", {}, 400, 600, 700, apart=2),
    "cells": bent("Cells", {}, 400, 100, 900, postscript=True, cells={100: (770, 830, 240), 900: (780, 860, 170)}),
    "bent-none": bent("Bent None", {}, *ALL),
    "bent-width": Styled(
        "Styles Bent Width",
        {"Regular": (100, 400), "Bold": (100, 700), "Condensed": (60, 400), "Wide": (150, 300)},
        {"wdth": [WIDTHS[0], WIDTHS[1], {"value": 150, "name": "Wide"}], "wght": weights(300, 400, 700)},
        (WIDTH, WEIGHT),
        bends=BENT,
    ),
    # Version 2, where the place on one axis moves that on the other: heavier is wider, and wider is lighter.
    "bent-joint": Styled(
        "Styles Bent Joint",
        {
            "Regular": (100, 400),
            "Bold": (100, 700),
            "Condensed": (60, 400),
            "Wide": (150, 400),
            "Wide Bold": (150, 700),
        },
        {"wdth": [WIDTHS[0], WIDTHS[1], {"value": 150, "name": "Wide"}], "wght": weights(400, 700)},
        (WIDTH, WEIGHT),
        bends=BENT,
        joint=(((100, 900), (160, 900)), ((200, 400), (200, 250)), ((200, 900), (200, 700))),
    ),
}
BENDS["bent-inner-curves"] = replace(BENDS["bent-inner"], family="Styles Inner PS", postscript=True)
BENDS["bent-joint-curves"] = replace(BENDS["bent-joint"], family="Styles Joint PS", postscript=True)
FONTS |= WEIGHTS | SEPARATE | CONTRARY | SLANTED | SEVERAL | BENDS | DRAWN_BENT
SHEETS = "styles.ttf", "styles.otf", *WEIGHTS, *SEPARATE, *CONTRARY, *SLANTED, *DRAWN_BENT
FOLDER = Path(__file__).resolve().parents[1] / "test/fonts"
DRAWN, CURVED = (FONTS[name].family for name in SHEETS[:2])
KERNING = """
languagesystem DFLT dflt;
languagesystem arab dflt;
feature ccmp { sub C by C; } ccmp;
feature kern { pos A B (wght=400:-100 wght=900:-300); } kern;
table GDEF { GlyphClassDef [A B C space], , , ; } GDEF;
"""


def _master(styled, place):
    from fontTools.ttLib.scaleUpem import scale_upem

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
    font["OS/2"].usWidthClass = styled.width
    bold = styled.selection & BOLD_FLAG if styled.bold is None else styled.bold
    font["head"].macStyle = 2 * bool(styled.selection & 1) | bool(bold)
    if styled.drawn:
        heavier = (measures["wght"] - 400) // 10
        font["post"].underlinePosition, font["post"].underlineThickness = -100 - heavier, 50 + heavier
        font["OS/2"].yStrikeoutPosition, font["OS/2"].yStrikeoutSize = 250 + heavier, 50 + heavier
        font["OS/2"].ulCodePageRange1 = 1 << 0 | 1 << 6  # Latin 1 and Arabic.
        for table in font["cmap"].tables:
            table.cmap |= {0x627: "A", 0x62F: "B"}
    if measures["wght"] in styled.cells:
        table = font["OS/2"]
        table.usWinAscent, table.sTypoAscender, table.usWinDescent = styled.cells[measures["wght"]]
    if styled.alike:
        font["OS/2"].ulCodePageRange1 = 1 << 0 | 1 << 5  # Latin 1 and Hebrew.
        for table in font["cmap"].tables:
            table.cmap |= styled.alike
    if styled.units != font["head"].unitsPerEm:
        scale_upem(font, styled.units)
    return font


def _bytes(font):
    stream = BytesIO()
    font.recalcTimestamp = False
    font.save(stream)
    return stream.getvalue()


def style_font(key):
    """The bytes of one of ``FONTS`` or ``STATIC``."""
    from fontTools import varLib
    from fontTools.designspaceLib import (
        AxisDescriptor,
        AxisMappingDescriptor,
        DesignSpaceDocument,
        InstanceDescriptor,
        SourceDescriptor,
    )
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.otlLib.builder import buildStatTable
    from fontTools.ttLib import newTable

    styled, document = (FONTS | STATIC)[key], DesignSpaceDocument()
    if not styled.axes:
        return _bytes(_master(styled, ()))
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
    for places in styled.joint:
        start, end = (dict(zip(axes, place, strict=True)) for place in places)
        document.axisMappings.append(AxisMappingDescriptor(inputLocation=start, outputLocation=end))
    font, *_ = varLib.build(document)
    if "STAT" in font:
        del font["STAT"]
    if styled.places is not None:
        titles = {tag: name for name, tag, _ in (WEIGHT, WIDTH, ITALIC, SLANT)}
        tables = [{"tag": tag, "name": titles[tag], "values": values} for tag, values in styled.places.items()]
        buildStatTable(font, tables, elidedFallbackName=2)
    if styled.drawn:
        addOpenTypeFeaturesFromString(font, KERNING)
    for instance in font["fvar"].instances:
        if moved := styled.moved.get(font["name"].getDebugName(instance.subfamilyNameID)):
            instance.coordinates = dict(zip((axis[1] for axis in styled.axes), moved, strict=True))
    if styled.apart != 1:
        for part in font["HVAR"].table.VarStore.VarData:
            part.Item = [[styled.apart * change for change in changes] for changes in part.Item]
            part.calculateNumShorts()
    if styled.bends:
        if "avar" not in font:
            font["avar"] = newTable("avar")
        font["avar"].segments = {tag: styled.bends.get(tag, {}) for _, tag, _ in styled.axes}
    return _bytes(font)


def main():
    for name in SHEETS:
        (FOLDER / name).write_bytes(style_font(name))


if __name__ == "__main__":
    main()
