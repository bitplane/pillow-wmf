"""Build ``test/fonts/axes.ttf`` and ``axes-bare.ttf``: variable fonts whose letters measure their axes.

Both have a weight axis from 100 over 400 to 900 and a width axis from 50 over 100 to 200. A is an upright bar whose
thickness and advance follow the weight alone, B a level bar whose length and advance follow the width alone, and C is
both, its level bar a component that moves with the width. The Windows cell grows with the weight too. ``axes.ttf``
names five instances. ``axes-bare.ttf`` names none, and lists its axes the other way round. The geometry is original
and dedicated to the public domain under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/axes.ttf"
BARE_PATH = FONT_PATH.with_name("axes-bare.ttf")
FAMILIES = {FONT_PATH: "Pillow WMF Axes", BARE_PATH: "Pillow WMF Bare Axes"}
WEIGHTS, WIDTHS = (100, 400, 900), (50, 100, 200)
EM, DESCENT = 1000, 200
INSTANCES = {
    "Regular": (400, 100),
    "Bold": (700, 100),
    "Light": (200, 100),
    "Condensed": (400, 60),
    "Black Wide": (900, 200),
}
# What the STAT table calls the places on each axis. Regular is also the one that Bold is the bold of.
STYLES = {
    "wght": {200: "Light", 400: "Regular", 700: "Bold", 900: "Black"},
    "wdth": {60: "Condensed", 100: "Normal", 200: "Wide"},
}
AXES = (("Weight", "wght", WEIGHTS), ("Width", "wdth", WIDTHS))


def thickness(weight):
    return 20 + weight // 5


def length(width):
    return 3 * width


def advances(weight, width):
    return {"A": 200 + weight // 2, "B": 100 + 4 * width, "C": 200 + weight // 2 + 4 * width}


def ascent(weight):
    return 760 + weight // 10


def bar(left, bottom, right, top, pen=None):
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    pen = pen or TTGlyphPen(None)
    pen.moveTo((left, bottom))
    for point in (left, top), (right, top), (right, bottom):
        pen.lineTo(point)
    pen.closePath()
    return pen


def outlines(builder, names, weight, width):
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    both = TTGlyphPen(dict.fromkeys(names))
    both.addComponent("A", (1, 0, 0, 1, 0, 0))
    both.addComponent("B", (1, 0, 0, 1, 100 + thickness(weight) + width, 200))
    pens = {
        ".notdef": bar(50, 0, 350, 700),
        "space": TTGlyphPen(None),
        "A": bar(50, 0, 50 + thickness(weight), 700),
        "B": bar(50, 300, 50 + length(width), 400),
        "C": both,
    }
    builder.setupGlyf({name: pen.glyph() for name, pen in pens.items()})


def postscript_outlines(builder, names, widths, weight, width):
    from fontTools.pens.t2CharStringPen import T2CharStringPen

    pens = {name: T2CharStringPen(widths[name], None) for name in names}
    bar(50, 0, 350, 700, pens[".notdef"])
    bar(50, 0, 50 + thickness(weight), 700, pens["A"])
    bar(50, 300, 50 + length(width), 400, pens["B"])
    bar(50, 0, 50 + thickness(weight), 700, pens["C"])
    left = 150 + thickness(weight) + width
    bar(left, 500, left + length(width), 600, pens["C"])
    charstrings = {name: pen.getCharString() for name, pen in pens.items()}
    builder.setupCFF("PillowWMFPostScriptAxes", {}, charstrings, {})


def master(family, weight, width, postscript=False):
    """The font at one place of the design space."""
    from fontTools.fontBuilder import FontBuilder

    builder = FontBuilder(EM, isTTF=not postscript)
    names = [".notdef", "space", "A", "B", "C"]
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap({32: "space", **{ord(name): name for name in "ABC"}})
    widths = {".notdef": 400, "space": 300} | advances(weight, width)
    if postscript:
        postscript_outlines(builder, names, widths, weight, width)
    else:
        outlines(builder, names, weight, width)
    builder.setupHorizontalMetrics({name: (widths[name], 0 if name == "space" else 50) for name in names})
    builder.setupHorizontalHeader(ascent=ascent(weight), descent=-DESCENT)
    compact = family.replace(" ", "")
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": "Regular",
            "uniqueFontIdentifier": f"{compact}-Regular-1",
            "fullName": family,
            "psName": f"{compact}-Regular",
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        version=4,
        usWeightClass=400,
        usWidthClass=5,
        xAvgCharWidth=500,
        sTypoAscender=ascent(weight),
        sTypoDescender=-DESCENT,
        sTypoLineGap=0,
        usWinAscent=ascent(weight),
        usWinDescent=DESCENT,
        fsType=0,
        fsSelection=0x40,
        ulCodePageRange1=1,
        ulCodePageRange2=0,
    )
    builder.setupPost()
    builder.font["head"].created = builder.font["head"].modified = 3786912000
    return builder.font


def variable_font(family, *, named=True, postscript=False):
    from fontTools import varLib
    from fontTools.designspaceLib import AxisDescriptor, DesignSpaceDocument, InstanceDescriptor, SourceDescriptor

    document = DesignSpaceDocument()
    for name, tag, (minimum, default, maximum) in AXES if named else AXES[::-1]:
        document.addAxis(AxisDescriptor(name=name, tag=tag, minimum=minimum, default=default, maximum=maximum))
    places = [(400, 100), (100, 100), (900, 100), (400, 50), (400, 200)]
    for weight, width in places:
        location = {"Weight": weight, "Width": width}
        font = master(family, weight, width, postscript)
        document.addSource(SourceDescriptor(name=f"{weight}-{width}", font=font, location=location))
    for style, (weight, width) in INSTANCES.items() if named else ():
        instance = InstanceDescriptor(familyName=family, styleName=style)
        instance.designLocation = {"Weight": weight, "Width": width}
        instance.postScriptFontName = f"{family}-{style}".replace(" ", "")
        document.addInstance(instance)
    font, *_ = varLib.build(document)
    if named:
        name_places(font)
    stream = BytesIO()
    font.recalcTimestamp = False
    font.save(stream)
    return stream.getvalue()


def name_places(font):
    """Give the font the STAT table of a retail one: a name for the places on its axes, plain ones left out of names."""
    from fontTools.otlLib.builder import buildStatTable

    axes = []
    for name, tag, (_, default, _) in AXES:
        values = [{"value": value, "name": style} for value, style in STYLES[tag].items()]
        for value in values:
            if value["value"] == default:
                value["flags"] = 2  # ELIDABLE_AXIS_VALUE_NAME
                if tag == "wght":
                    value["linkedValue"] = 700
        axes.append({"tag": tag, "name": name, "values": values})
    buildStatTable(font, axes, elidedFallbackName=2)


def font_bytes(path=FONT_PATH):
    return variable_font(FAMILIES[path], named=path == FONT_PATH)


if __name__ == "__main__":
    for path in FAMILIES:
        path.write_bytes(font_bytes(path))
        print(path)
