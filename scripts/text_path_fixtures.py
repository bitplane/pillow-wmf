"""EMF text inside a path bracket, played onto the RGB reference DIB.

A drawing DC adds text to its path: the cells show what FillPath,
StrokePath, StrokeAndFillPath and SelectClipPath then draw, and an
AbortPath cell shows whether the text painted inside the bracket. Text is
red on green, the path's brush blue and its pen black, so each shows where
it lands.

The layout face at a 20 pixel em puts every outline point on a whole pixel;
at 13 pixels its points fall between 28.4 units. The curve face's glyphs are
quadratic curves, and a quarter page scale puts text origins between pixels.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from emf_drawing import Drawing
from emf_feature_fixtures import TEXT_SCALES, ext_text_w, text_font

from pillow_wmf.emf import fixed, variable

CURVE_FACE = "Pillow WMF Curves"
TRANSPARENT, OPAQUE = 1, 2
ALTERNATE, WINDING = 1, 2
ETO_OPAQUE, ETO_CLIPPED = 2, 4
MM_TEXT, MM_ANISOTROPIC = 1, 8
TA_BASELINE = 24
RGN_COPY = 5
BLACK_PEN, NULL_PEN = 0x80000007, 0x80000008
RED, GREEN, BLUE = 0x0000FF, 0x00FF00, 0xFF0000
# The bounds a path operation records; playback does not read them.
BOUNDS = (0, 0, 127, 127)


def bracket(d, *texts):
    d.add(fixed.BeginPath(), *texts, fixed.EndPath())


def filled(d, x, y, string="AB", **options):
    bracket(d, ext_text_w(d, x, y, string, **options))
    d.add(fixed.FillPath(*BOUNDS))


def layout(d):
    """The layout face: modes, rectangles and the uses of the path."""
    text_font(d, -20)
    d.add(fixed.SetBkMode(TRANSPARENT))
    filled(d, 2, 2)
    d.add(fixed.SetBkMode(OPAQUE))
    filled(d, 34, 2)
    d.add(fixed.SetPolyFillMode(WINDING))
    filled(d, 66, 2)
    d.add(fixed.SetPolyFillMode(ALTERNATE), fixed.SetBkMode(TRANSPARENT))
    # Whatever the text painted inside the bracket stays.
    bracket(d, ext_text_w(d, 98, 2, "AB"))
    d.add(fixed.AbortPath())
    bracket(d, ext_text_w(d, 6, 30, "A", options=ETO_OPAQUE, rectangle=(2, 30, 30, 54)))
    d.add(fixed.StrokePath(*BOUNDS))
    # A clipping rectangle through both glyphs.
    filled(d, 34, 30, options=ETO_CLIPPED, rectangle=(37, 30, 48, 54))
    filled(d, 66, 30, "", options=ETO_OPAQUE, rectangle=(68, 34, 92, 50))
    bracket(d, ext_text_w(d, 98, 30, "AB"))
    d.add(fixed.SelectClipPath(RGN_COPY), fixed.Rectangle(96, 28, 128, 58), variable.ExtSelectClipRgn(RGN_COPY))
    text_font(d, -13)
    filled(d, 98, 58)
    filled(d, 40, 86, advances=(15, 9))
    bracket(d, ext_text_w(d, 98, 86, "AB"))
    d.add(fixed.StrokeAndFillPath(*BOUNDS))
    text_font(d, -20, escapement=900, orientation=900)
    filled(d, 66, 126)


def curves(d):
    text_font(d, -16, CURVE_FACE)
    filled(d, 2, 58, "OD")
    bracket(d, ext_text_w(d, 34, 58, "OD"))
    d.add(fixed.StrokePath(*BOUNDS))
    text_font(d, -13, CURVE_FACE)
    filled(d, 66, 58, "OD")


def scaled(d):
    """A quarter page scale: TA_BASELINE origins at device (2.5, 104.5) and (20.75, 104.75)."""
    d.add(fixed.SetMapMode(MM_ANISOTROPIC), fixed.SetWindowExtEx(512, 512), fixed.SetViewportExtEx(128, 128))
    d.add(fixed.SetTextAlign(TA_BASELINE))
    text_font(d, -80)
    scales = tuple(scale / 4 for scale in TEXT_SCALES)
    bracket(d, ext_text_w(d, 10, 418, "A", scales=scales), ext_text_w(d, 83, 419, "A", scales=scales))
    d.add(fixed.FillPath(*BOUNDS))
    d.add(fixed.SetTextAlign(0), fixed.SetMapMode(MM_TEXT))


def cases():
    d = Drawing(128)
    d.add(fixed.SetTextColor(RED), fixed.SetBkColor(GREEN), fixed.SelectObject(BLACK_PEN))
    d.brush(0, BLUE)
    layout(d)
    curves(d)
    scaled(d)
    yield "emf-text-path", d.metafile()
