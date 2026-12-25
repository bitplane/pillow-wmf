"""What pictures ask of fonts and are told of them, apart from the fonts: those that draw no text need no more."""

from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING

from .constants import DEVICE_DEFAULT_FONT
from .objects import FontRequest

if TYPE_CHECKING:
    from .text import FontCollection

# The cell heights and average widths of the strikes Windows draws stock fonts in, at any scale.
STOCK_STRIKES = {
    "terminal": ((6, 4), (8, 6), (12, 8), (18, 10)),
    "courier": ((13, 8), (16, 9), (20, 12), (25, 15)),
    "ms sans serif": ((13, 5), (16, 7), (20, 8), (24, 9), (25, 10), (29, 12), (36, 15), (37, 16), (46, 20)),
    "system": ((16, 7),),
    "fixedsys": ((15, 8),),
}


@dataclass(frozen=True)
class StockFont(FontRequest):
    """A stock font that Windows draws in a raster face of its own.

    GM_COMPATIBLE draws that face at its own size on every page. GM_ADVANCED
    draws the strike that suits the page's scale, as for any font.
    """

    def strike(self, scale=(1, 1)):
        """The cell height and average width of the strike Windows draws at a page's scale, or None for an outline font.

        That is the one GDI's mapper costs least. It rules out strikes far
        below the request, but always keeps System.
        """
        from .bitmap_font import HEIGHT_LIMIT, WIDTH_COST, device_pixels, height_cost

        width, height = device_pixels(self.width, scale[0]), device_pixels(self.height, scale[1])
        family = self.face_name.casefold()

        costs = [
            (cost + abs(width - average) * WIDTH_COST, cell, average)
            for cell, average in STOCK_STRIKES[family]
            if (cost := height_cost(cell, height)) < HEIGHT_LIMIT or family == "system"
        ]
        return min(costs)[1:] if costs else None

    def ordinary(self, height=None, width=None):
        """The logical font as CreateFont would make it, of another size if one is given."""
        values = {item.name: getattr(self, item.name) for item in fields(FontRequest)}
        return FontRequest(**values if height is None else values | {"height": height, "width": width})


# The stock fonts' logical fonts on a 96 DPI display. Most name raster faces
# at PROOF_QUALITY; text with them is font-limited like any face the
# collection lacks. DEFAULT_GUI_FONT is an ordinary logical font.
STOCK_FONTS = {
    10: StockFont(height=12, width=8, weight=400, charset=255, quality=2, pitch_and_family=0x31, face_name="Terminal"),
    11: StockFont(height=12, width=9, weight=400, quality=2, pitch_and_family=0x01, face_name="Courier"),
    12: StockFont(height=12, width=9, weight=400, quality=2, pitch_and_family=0x02, face_name="MS Sans Serif"),
    13: StockFont(height=16, width=7, weight=700, quality=2, pitch_and_family=0x22, face_name="System"),
    14: StockFont(height=16, width=7, weight=700, quality=2, pitch_and_family=0x22, face_name="System"),
    16: StockFont(height=15, width=8, weight=400, quality=2, pitch_and_family=0x31, face_name="Fixedsys"),
    17: FontRequest(height=-11, weight=400, face_name="MS Shell Dlg"),
}
# A DC starts with the System font.
DEFAULT_FONT = STOCK_FONTS[13]


# OUT_TT_ONLY_PRECIS and OUT_PS_ONLY_PRECIS requests never realize a raster
# face. The first takes the mapper's default face; the second realizes only a
# family with PostScript outlines, which no default face has, and else ends at
# the System font.
OUT_TT_ONLY_PRECIS, OUT_PS_ONLY_PRECIS = 7, 10
OUTLINE_PRECISIONS = {OUT_TT_ONLY_PRECIS, OUT_PS_ONLY_PRECIS}


@dataclass(frozen=True)
class FontSubstitution:
    """A face drawn in place of the requested one, or a style or glyphs it lacked.

    Of a font in the file itself that cannot be used, ``selected`` is empty, and one whose named styles cannot be is
    the same as ``requested``.
    """

    requested: str
    selected: str
    reason: str


# The substitutions of the picture being drawn, where one is being drawn.
drawn_substitutions: ContextVar[list | None] = ContextVar("drawn_substitutions", default=None)


@contextmanager
def substitutions_drawn():
    """Collect the substitutions that collections report while a picture is drawn, each once."""
    drawn = []
    token = drawn_substitutions.set(drawn)
    try:
        yield drawn
    finally:
        drawn_substitutions.reset(token)


class FontsWhenNeeded:
    """A new collection, which is made when a text first asks for it."""

    def __init__(self, make: Callable[[], "FontCollection"]):
        self._make = make
        self._made: FontCollection | None = None

    @property
    def collection(self) -> "FontCollection":
        if self._made is None:
            self._made = self._make()
        return self._made

    @property
    def device_default_font(self) -> "FontRequest | StockFont":
        # A new collection has no default of its own.
        return STOCK_FONTS[DEVICE_DEFAULT_FONT] if self._made is None else self._made.device_default_font


def host_fonts() -> "FontCollection":
    from .system_fonts import SystemFontCollection

    return SystemFontCollection()


def no_fonts() -> "FontCollection":
    from .text import FontCollection

    return FontCollection()


def ready(fonts: "FontCollection | FontsWhenNeeded") -> "FontCollection":
    return fonts.collection if isinstance(fonts, FontsWhenNeeded) else fonts
