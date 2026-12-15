"""Build ``test/fonts/gray-reach.ttf``: the bars of ``reach.ttf`` with a ``gasp`` table that asks for gray smoothing at every size.

At 16 pixels to the em the bars' edges lie on whole pixels, so smoothing leaves
them sharp. The font has no instructions. The geometry is original and
dedicated to the public domain under CC0 1.0.
"""

from io import BytesIO
from pathlib import Path

from reach_font import ADVANCE, LETTERS, bar, build

FAMILY = "Pillow WMF Gray Reach"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/gray-reach.ttf"
GRIDFIT, DOGRAY = 1, 2


def font_bytes():
    from fontTools.ttLib import TTFont, newTable

    data = build(FAMILY, {name: bar(ADVANCE + reach) for name, reach in LETTERS.items()})
    with TTFont(BytesIO(data), recalcTimestamp=False) as font:
        table = newTable("gasp")
        table.version = 1
        table.gaspRange = {0xFFFF: GRIDFIT | DOGRAY}
        font["gasp"] = table
        stream = BytesIO()
        font.save(stream)
    return stream.getvalue()


if __name__ == "__main__":
    FONT_PATH.write_bytes(font_bytes())
    print(FONT_PATH)
