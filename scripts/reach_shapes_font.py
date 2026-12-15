"""Build ``test/fonts/reach-shapes.ttf``, whose glyphs end in curves, slants and points.

Like ``reach.ttf``, at 16 pixels to the em a pixel is 64 units, each letter
advances 4 pixels, its ink starts one pixel after its origin and is 10
pixels high, and the digits 1 to 9 are blanks. Each letter's rightmost ink
lies a known number of units past its advance, at a point whose height
lies on a pixel row's edge or at its centre:

- ``round``: a curve whose rightmost point, an on-curve point, is at 5
  pixels, a row's edge; ``centred`` puts it at 4 1/2 pixels, a row's centre.
- ``bulge``: a single curve whose rightmost point lies at 4 1/2 pixels,
  between on-curve points, halfway to its off-curve point.
- ``top`` and ``bottom``: a slant to the corner at the glyph's top or its
  baseline, one pixel across for two up.
- ``point``: a point at 5 pixels, one pixel across for one up on either
  side; ``tip`` puts it at 4 1/2 pixels.

The font has no instructions. The geometry is original and dedicated to the
public domain under CC0 1.0.
"""

from pathlib import Path

from reach_font import ADVANCE, PIXEL, build, polygon

FAMILY = "Pillow WMF Reach Shapes"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/reach-shapes.ttf"
TOP = 10 * PIXEL
# Each shape's reaches past the advance, in units.
SHAPES = {
    "round": (5, 6, 11, 15, 16, 17, 18, 22, 80, 81),
    "centred": (0, 5, 6, 8, 16),
    "bulge": (-8, 0, 5, 6, 8, 16),
    "top": (5, 6, 16, 21, 22, 24, 85, 86),
    "bottom": (5, 6, 16, 21, 22, 24, 85, 86),
    "point": (6, 16, 32, 37, 38, 40, 101, 102),
    "tip": (0, 5, 6, 8),
}
LETTERS = dict(
    zip(
        (chr(code) for code in (*range(ord("A"), ord("Z") + 1), *range(ord("a"), ord("z") + 1))),
        ((shape, reach) for shape, reaches in SHAPES.items() for reach in reaches),
        strict=False,
    )
)


def letter(shape, reach):
    """The letter of ``shape`` whose ink reaches ``reach`` units past its advance."""
    return next(name for name, value in LETTERS.items() if value == (shape, reach))


def rounded_end(right, middle):
    """A bar ending in two curves that meet at (right, middle), two pixels across and one up or down."""
    inner = right - 2 * PIXEL

    def draw(pen):
        pen.moveTo((PIXEL, 0))
        pen.lineTo((PIXEL, TOP))
        pen.lineTo((inner, TOP))
        pen.lineTo((inner, middle + PIXEL))
        pen.qCurveTo((right, middle + PIXEL), (right, middle))
        pen.qCurveTo((right, middle - PIXEL), (inner, middle - PIXEL))
        pen.lineTo((inner, 0))
        pen.closePath()

    return draw


def bulge(right):
    """A bar ending in one curve, from a pixel before ``right``, whose off-curve point is a pixel after it."""
    inner = right - PIXEL

    def draw(pen):
        pen.moveTo((PIXEL, 0))
        pen.lineTo((PIXEL, TOP))
        pen.lineTo((inner, TOP))
        pen.lineTo((inner, 5 * PIXEL + PIXEL // 2))
        pen.qCurveTo((right + PIXEL, 4 * PIXEL + PIXEL // 2), (inner, 3 * PIXEL + PIXEL // 2))
        pen.lineTo((inner, 0))
        pen.closePath()

    return draw


def outline(shape, reach):
    right = ADVANCE + reach
    inner = right - PIXEL
    if shape == "round":
        return rounded_end(right, 5 * PIXEL)
    if shape == "centred":
        return rounded_end(right, 4 * PIXEL + PIXEL // 2)
    if shape == "bulge":
        return bulge(right)
    if shape == "top":
        return polygon((PIXEL, 0), (PIXEL, TOP), (right, TOP), (inner, TOP - 2 * PIXEL), (inner, 0))
    if shape == "bottom":
        return polygon((PIXEL, 0), (PIXEL, TOP), (inner, TOP), (inner, 2 * PIXEL), (right, 0))
    middle = 5 * PIXEL if shape == "point" else 4 * PIXEL + PIXEL // 2
    return polygon(
        (PIXEL, 0),
        (PIXEL, TOP),
        (inner, TOP),
        (inner, middle + PIXEL),
        (right, middle),
        (inner, middle - PIXEL),
        (inner, 0),
    )


def font_bytes():
    return build(FAMILY, {name: outline(*value) for name, value in LETTERS.items()})


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
