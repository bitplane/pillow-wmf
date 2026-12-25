"""Build the packaged stand-ins for Wingdings, from Noto's outlines, and for Symbol, from Wine's."""

import argparse
from io import BytesIO
from pathlib import Path

from fontTools.ttLib import TTFont

from pillow_wmf.fonts.symbol.fit_symbol import build_symbol
from pillow_wmf.wingdings import FALLBACK_FAMILY, decode_wingdings

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/fonts/NotoSansSymbols2-Regular.ttf"
METRICS = ROOT / "src/fonts/wingdings-metrics.txt"
OUTPUT = ROOT / "src/pillow_wmf/fonts/PillowWMFWingdingsFallback.ttf"
SYMBOL_SOURCE = ROOT / "src/fonts/symbol.ttf"
SYMBOL_METRICS = ROOT / "src/pillow_wmf/fonts/symbol/symbol-metrics.txt"
SYMBOL_OUTPUT = ROOT / "src/pillow_wmf/fonts/symbol/PillowWMFSymbol.ttf"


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
