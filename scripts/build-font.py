"""Build the packaged stand-ins for Wingdings, from Noto's outlines, and for Symbol, from Wine's."""

import argparse
from io import BytesIO
from itertools import pairwise
from pathlib import Path

from fontTools.ttLib import TTFont

from pillow_wmf.wingdings import FALLBACK_FAMILY, decode_wingdings

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/fonts/NotoSansSymbols2-Regular.ttf"
METRICS = ROOT / "src/fonts/wingdings-metrics.txt"
OUTPUT = ROOT / "src/pillow_wmf/fonts/PillowWMFWingdingsFallback.ttf"
SYMBOL_SOURCE = ROOT / "src/fonts/symbol.ttf"
SYMBOL_METRICS = ROOT / "src/pillow_wmf/fonts/symbol/symbol-metrics.txt"
SYMBOL_OUTPUT = ROOT / "src/pillow_wmf/fonts/symbol/PillowWMFSymbol.ttf"

# The licence asks for a notice in a changed file.
SYMBOL_CHANGES = "Changed for pillow-wmf on 2026-12-25: glyphs scaled and moved to the measures of Windows' Symbol."
# The average width of Windows' Symbol, in 2048ths of the em.
AVERAGE_WIDTH = 1229
# The straight pieces of tall brackets and integrals, with the pieces that go above them and those below.
# The middle of a brace has the straight piece at both ends.
STRAIGHT_PIECES = {
    0xE7: ((0xE6,), (0xE8,)),
    0xEA: ((0xE9,), (0xEB,)),
    0xEF: ((0xEC, 0xED, 0xFC, 0xFD), (0xEE, 0xFE)),
    0xF4: ((0xF3,), (0xF5,)),
    0xF7: ((0xF6,), (0xF8,)),
    0xFA: ((0xF9,), (0xFB,)),
}


def build_font(data, metrics):
    """Fit supplied Unicode outlines to Wingdings design-space metrics.

    One affine rule applies to every mapped glyph, independently of the WMF,
    requested size and canvas. This preserves legacy placement/advances, not
    the original artwork. The derivative is renamed and retains Noto's OFL.
    """
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.recordingPen import DecomposingRecordingPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    with TTFont(BytesIO(data)) as source:
        glyph_set = source.getGlyphSet()
        cmap = source.getBestCmap()
        outlines, widths, encoding = {}, {}, {}

        def outline(name, transform):
            recording = DecomposingRecordingPen(glyph_set)
            glyph_set[name].draw(recording)
            pen = TTGlyphPen(None)
            recording.replay(TransformPen(pen, transform))
            return pen.glyph()

        em_scale = 2048 / source["head"].unitsPerEm
        outlines[".notdef"] = outline(".notdef", (em_scale, 0, 0, em_scale, 0, 0))
        widths[".notdef"] = tuple(round(v * em_scale) for v in source["hmtx"][".notdef"])
        for line in metrics.splitlines():
            if not line or line.startswith("#"):
                continue
            byte, *values = line.split()
            codepoint = ord(decode_wingdings(bytes([int(byte, 16)])))
            if codepoint not in cmap:
                continue
            advance, left, bottom, right, top = map(int, values)
            name = cmap[codepoint]
            glyph = source["glyf"][name]
            if glyph.numberOfContours:
                sx = (right - left) / (glyph.xMax - glyph.xMin)
                sy = (top - bottom) / (glyph.yMax - glyph.yMin)
                transform = (sx, 0, 0, sy, left - glyph.xMin * sx, bottom - glyph.yMin * sy)
            else:
                transform = (em_scale, 0, 0, em_scale, 0, 0)
            target = f"u{codepoint:04X}"
            encoding[codepoint] = target
            outlines[target] = outline(name, transform)
            widths[target] = advance, left

        builder = FontBuilder(2048, isTTF=True)
        builder.setupGlyphOrder(list(outlines))
        builder.setupCharacterMap(encoding)
        builder.setupGlyf(outlines)
        builder.setupHorizontalMetrics(widths)
        builder.setupHorizontalHeader(ascent=1841, descent=-432)
        names = source["name"]
        builder.setupNameTable(
            {
                "familyName": FALLBACK_FAMILY,
                "styleName": "Regular",
                "uniqueFontIdentifier": FALLBACK_FAMILY,
                "fullName": FALLBACK_FAMILY,
                "psName": "PillowWMFWingdingsFallback",
                "version": "Version 1.0",
                "copyright": names.getDebugName(0) or "",
                "licenseDescription": names.getDebugName(13) or "",
                "licenseInfoURL": names.getDebugName(14) or "",
            }
        )
        builder.setupOS2(
            sTypoAscender=1841,
            sTypoDescender=-432,
            usWinAscent=1841,
            usWinDescent=432,
            xAvgCharWidth=1822,
            yStrikeoutPosition=800,
            yStrikeoutSize=100,
            ulCodePageRange1=1,
        )
        builder.setupPost(underlinePosition=-200, underlineThickness=100)
        builder.font["head"].created = builder.font["head"].modified = 2082844800
        builder.font.recalcTimestamp = False
        output = BytesIO()
        builder.save(output)
        return output.getvalue()


def build_symbol(data, metrics):
    """Wine's Symbol with each of its own glyphs scaled and moved to where Windows' Symbol has that character.

    Its glyphs start at the origin, and a few have another width. Text that is
    centred, or put together of pieces, falls apart with those.
    """
    # The boxes are those of the curves, not of the points that bend them.
    with TTFont(BytesIO(data), recalcBBoxes=False, recalcTimestamp=False) as font:
        glyphs, widths = font["glyf"], font["hmtx"]
        names = {code & 0xFF: name for code, name in font["cmap"].getcmap(3, 0).cmap.items()}
        boxes = symbol_metrics(metrics)
        stems = {}
        for straight, (above, below) in STRAIGHT_PIECES.items():
            target = boxes[straight][1], boxes[straight][3]
            stems |= {code: (glyphs[names[code]].yMin, *target) for code in above}
            stems |= {code: (glyphs[names[code]].yMax, *target) for code in below}
        for code, (advance, left, bottom, right, top) in boxes.items():
            name = names.get(code, ".notdef")
            glyph = glyphs[name]
            widths[name] = advance, left
            if not glyph.numberOfContours:
                continue
            across = {glyph.xMin: left, glyph.xMax: right}
            if code in stems:
                # Bends may be wider than the stand-in's, but the stem has to go on in the straight piece.
                cut, *stem = stems[code]
                own = [x for x, y in glyph.coordinates if y == cut]
                across = {min(own): stem[0], max(own): stem[1]} | across
            across, down = sorted(across.items()), [(glyph.yMin, bottom), (glyph.yMax, top)]
            for index, (x, y) in enumerate(glyph.coordinates):
                glyph.coordinates[index] = round(between(across, x)), round(between(down, y))
            glyph.xMin, glyph.yMin, glyph.xMax, glyph.yMax = left, bottom, right, top
        lefts, bottoms, rights, tops = zip(*(box for _, *box in boxes.values()), strict=True)
        head = font["head"]
        head.xMin, head.yMin, head.xMax, head.yMax = min(lefts), min(bottoms), max(rights), max(tops)
        font["OS/2"].xAvgCharWidth = AVERAGE_WIDTH
        font["name"].setName(SYMBOL_CHANGES, 10, 3, 1, 0x409)
        output = BytesIO()
        font.save(output)
        return output.getvalue()


def symbol_metrics(text):
    """The advance and the box of each byte in a table of metrics."""
    rows = (line.split() for line in text.splitlines() if not line.startswith("#"))
    return {int(code, 16): tuple(map(int, values)) for code, *values in rows}


def between(knots, value):
    """The value of a line through ``knots``, which goes on straight beyond its ends."""
    pairs = list(pairwise(knots))
    (x0, y0), (x1, y1) = next((pair for pair in pairs if value <= pair[1][0]), pairs[-1])
    return y0 + (value - x0) * (y1 - y0) / (x1 - x0)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.read_bytes() != data:
        path.write_bytes(data)
    else:
        path.touch()
    print(f"{path}: {len(data)} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT, help="where the Wingdings font goes")
    parser.add_argument("--symbol-output", type=Path, default=SYMBOL_OUTPUT, help="where the Symbol font goes")
    args = parser.parse_args()
    write(args.output, build_font(SOURCE.read_bytes(), METRICS.read_text()))
    write(args.symbol_output, build_symbol(SYMBOL_SOURCE.read_bytes(), SYMBOL_METRICS.read_text()))


if __name__ == "__main__":
    main()
