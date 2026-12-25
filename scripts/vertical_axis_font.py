"""Build ``test/fonts/vertical-axis.ttf``, whose heights for vertical text vary with its weight, by two tables.

In bold an ideograph is 1,200 units high by the outlines and 1,500 by ``VVAR``, which tells which of them Windows
believes. The geometry is original and dedicated to the public domain under CC0 1.0.
"""

import sys
from io import BytesIO
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import kerning_font

FAMILY = "Pillow WMF Vertical Axis"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/vertical-axis.ttf"
WEIGHTS = {"Regular": 400, "Bold": 700}
# The heights of an ideograph's cell: as the outlines say, and for bold as VVAR does.
HEIGHTS, SAID = {400: 1000, 700: 1200}, 1500


def master(weight):
    from fontTools.ttLib import TTFont

    thick = 200 if weight == 400 else 300
    glyphs = {
        ".notdef": (None, 1000, (0, -200, 1000, 850)),
        "space": (0x20, 300, None),
        "A": (0x41, 600, (60, 0, 60 + thick, 700)),
        "ideograph": (0x4E00, 1000, (100, 0, 100 + thick, 700)),
    }
    features = "languagesystem DFLT dflt; languagesystem hani dflt;"
    cells = {"ideograph": (HEIGHTS[weight], 150)}
    data = kerning_font.font_bytes(FAMILY, glyphs, features, pages=1 | 1 << 17, cells=cells)
    return TTFont(BytesIO(data), recalcTimestamp=False)


def font_bytes():
    from fontTools import varLib
    from fontTools.designspaceLib import AxisDescriptor, DesignSpaceDocument, InstanceDescriptor, SourceDescriptor
    from fontTools.otlLib.builder import buildStatTable

    document = DesignSpaceDocument()
    document.addAxis(AxisDescriptor(name="Weight", tag="wght", minimum=400, default=400, maximum=700))
    for style, weight in WEIGHTS.items():
        location = {"Weight": weight}
        document.addSource(SourceDescriptor(name=style, font=master(weight), location=location))
        instance = InstanceDescriptor(familyName=FAMILY, styleName=style, designLocation=location)
        instance.postScriptFontName = f"{FAMILY}-{style}".replace(" ", "")
        document.addInstance(instance)
    font, *_ = varLib.build(document)
    # The names of the styles, as retail fonts have them.
    regular = {"value": 400, "name": "Regular", "flags": 2, "linkedValue": 700}
    values = [regular, {"value": 700, "name": "Bold"}]
    buildStatTable(font, [{"tag": "wght", "name": "Weight", "values": values}], elidedFallbackName=2)
    changes = [item for data in font["VVAR"].table.VarStore.VarData for item in data.Item]
    grown = [item for item in changes if item == [HEIGHTS[700] - HEIGHTS[400]]]
    for item in grown:
        item[:] = [SAID - HEIGHTS[400]]
    for data in font["VVAR"].table.VarStore.VarData:
        data.calculateNumShorts()
    stream = BytesIO()
    font.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
