"""The objects of a WMF made of an EMF: their slots, and the fonts and stock objects."""

import heapq
from dataclasses import replace
from fractions import Fraction
from math import atan2, cos, degrees, hypot, isfinite, radians, sin

from ..constants import (
    BLACK_PEN,
    BS_NULL,
    BS_SOLID,
    DC_BRUSH,
    DC_PEN,
    DEVICE_DEFAULT_FONT,
    GM_ADVANCED,
    NULL_BRUSH,
    NULL_PEN,
    PS_ALTERNATE,
    PS_DOT,
    PS_NULL,
    PS_SOLID,
    PS_USERSTYLE,
    STOCK_BRUSH_COLORS,
    WHITE_PEN,
)
from ..font_scaler import fix, whole_em
from ..gdi import UnsupportedOperation
from ..mapping import round_half_away
from . import fixed, variable
from .conversion_reach import low_word
from .objects import Font

CLOSE = Fraction(1, 100)  # How much of its width a letter may be off, to be hinted as in the EMF.
FINE = 100  # From this height of a font on, a unit is less than a hundredth of it.
SLANTED = "No font of a WMF is mirrored or slanted by a transform"
STOCK_PEN_COLORS = {WHITE_PEN: 0xFFFFFF, BLACK_PEN: 0, NULL_PEN: 0xFFFFFF}
STOCK_FONTS = {
    10: (12, 8, 400, 255, 1, 49, b"Terminal"),
    11: (12, 9, 400, 0, 0, 1, b"Courier"),
    12: (12, 9, 400, 0, 0, 2, b"MS Sans Serif"),
    13: (16, 7, 700, 0, 1, 34, b"System"),
    14: (16, 7, 700, 0, 1, 34, b"System"),
    16: (15, 8, 400, 0, 1, 49, b"Fixedsys"),
}
PEN_STYLES = {PS_USERSTYLE: PS_SOLID, PS_ALTERNATE: PS_DOT}  # For those that a WMF doesn't have.


class Slots(dict):
    """The slots of a WMF's objects by the handles of the EMF, and of stock objects by their indexes."""

    def __init__(self, write):
        self.made = None  # The last one.
        self._write = write
        self._free = []
        self._capacity = 0
        self.pen_widths = {}  # Of the slots that have a pen.

    def make(self, key, record):
        """Write what makes an object, in the lowest free slot, or give None if that doesn't fit in a record."""
        if self._free:
            slot = heapq.heappop(self._free)
        else:
            slot = self._capacity
            self._capacity += 1
        if record is not None and not self._write(record):
            heapq.heappush(self._free, slot)
            return None
        self[key] = self.made = slot
        self.pen_widths.pop(slot, None)
        if isinstance(record, fixed.CreatePenIndirect):
            self.pen_widths[slot] = record.width
        return slot

    def free(self, slot):
        self._write(fixed.DeleteObject(slot))
        heapq.heappush(self._free, slot)

    def delete(self, key):
        self.free(self.pop(key))

    def delete_all(self, handle):
        """Delete an object with those that were made in other sizes of it, which come after it."""
        for key in [key for key in self if key == handle or isinstance(key, tuple) and key[0] == handle]:
            self.delete(key)

    def forget_stock(self):
        """Have stock objects made again, and leave those there are."""
        for index in [key for key in self if isinstance(key, int)]:
            del self[index]


def stock_record(index, units, stretch, *, as_windows):
    """What makes an object that is the same as a stock object, or None if there is no such record."""
    if index in STOCK_PEN_COLORS:
        return fixed.CreatePenIndirect(PS_NULL if index == NULL_PEN else 0, 0, 0, STOCK_PEN_COLORS[index])
    if index == NULL_BRUSH:
        return fixed.CreateBrushIndirect(BS_NULL, 0, 0)
    if index in STOCK_BRUSH_COLORS and not (index == DC_BRUSH and as_windows):
        return fixed.CreateBrushIndirect(BS_SOLID, STOCK_BRUSH_COLORS[index], 0)
    if index in STOCK_FONTS:
        return variable.CreateFontIndirect(stock_font(index, units, stretch))
    if index == DC_PEN and not as_windows:
        return fixed.CreatePenIndirect(PS_SOLID, 0, 0, 0)
    return None


def stock_font(index, units, stretch=(1, 1)):
    """A stock font in the size that a WMF needs, made longer across and upright by a transform."""
    # DEFAULT_GUI_FONT, that of dialogs, isn't in the list.
    if index not in STOCK_FONTS:
        index = DEVICE_DEFAULT_FONT
    height, width, weight, charset, precision, family, name = STOCK_FONTS[index]
    face = name.ljust(32, b"\0")
    mine, theirs = (units.screen.pixels, units.screen.millimetres), units.source_device
    across, down = (
        unit * pixels * their_size / (size * their_pixels or 1)
        for unit, pixels, size, their_pixels, their_size in zip(units.per_pixel, *mine, *theirs, strict=True)
    )
    width, height = round_half_away(width * across * stretch[0]), round_half_away(height * down * stretch[1])
    return Font(height, width, 0, 0, weight, 0, 0, 0, charset, precision, 2, 2, family, face)


def sized(font, places, *, as_windows):
    across, down = places.scales()
    height, width = round_half_away(font.height * down), round_half_away(font.width * across)
    if as_windows:
        height, width = low_word(height), low_word(width)
    elif font.height and not height:
        height = 1 if font.height > 0 else -1  # Zero is the default height.
    return replace(font, height=height, width=width)


def font_form(font, simple, preparation, places, lose, borrows):
    """The font of a WMF that draws as one of the EMF does under the transform of the moment.

    ``simple`` is the font in the size that it has without a turn. The second result is what a logical unit along the
    line of the text is in pixels, or None for text as it is upright. ``borrows`` tells of a face whether the text has
    letters that it lacks.
    """
    mapping, per_pixel = places.mapping, places.units.per_pixel
    try:
        if preparation.stands_upright():
            return simple, (abs(float(mapping.linear_scale[0])), 0.0)
        request, face, em = preparation.device_em()
    except UnsupportedOperation:
        em = None
    if em is None:  # Only the height of a raster or vector font is sure.
        turn, whole = _text_turn(places)
        if not whole:
            lose(SLANTED)
        return _turned(simple, simple.escapement + turn, places.units), _along(mapping, font.escapement)
    across, up, along = em
    wide, high = hypot(*across), hypot(*up)
    upright = _along(mapping, 0)[1] == 0 and _along(mapping, 0)[0] > 0
    if across[0] * up[1] > across[1] * up[0] or abs(across[0] * up[0] + across[1] * up[1]) > 0.02 * wide * high:
        lose(SLANTED)
        if not mapping.rotated:  # They stay upright, at the places that the EMF gives them.
            across, along = _along(mapping, font.escapement), (abs(mapping.device_world[0]), 0.0)
            upright = True
    angle = _angle(across)
    if abs((angle - _angle(along) + 1800) % 3600 - 1800) > 5:
        lose("The letters of a WMF's font are turned as its line is")
    wide, high = (float(size * unit) for size, unit in zip((wide, high), per_pixel, strict=True))
    height, exact = simple.height, high
    if not places.unscaled or not height:
        cell = (face.ascent + face.descent) / face.units_per_em if request.height > 0 else 1
        size = max(1, round_half_away(high * cell))
        if high and face.rounds_scales and not (angle or font.escapement):
            if request.height > 0:
                # GDI finds a smaller em for a cell than the font's proportions give, so the em's cell isn't what it was.
                whole = round(high / per_pixel[1])
                size = (
                    _cell_for(face, whole) * per_pixel[1]
                    if mapping.rotated or not simple.height
                    else abs(simple.height)
                )
                wide, high, exact = (value * float(size / (high * cell)) for value in (wide, high, exact))
                size = max(1, round(size))
            else:
                whole = whole_em(high / per_pixel[1], face.units_per_em)
            # It finds it for whole pixels. Where rounding to units leads to another, the unit beside it may not.
            if size >= FINE:
                sizes = size, size + 1, size - 1
                size = next((each for each in sizes if _em_of(face, request, each / per_pixel[1]) == whole), size)
        height = size if request.height > 0 else -size
        if not request.height and abs(size - 16 * per_pixel[1]) < 2 * per_pixel[1]:
            height = 0  # The default is as high.
        high = size / cell
    average = face.average_width / face.units_per_em
    width = simple.width
    if not width and average > 0:
        width = _width_for(
            face,
            wide / per_pixel[0],
            exact / per_pixel[1],
            high / per_pixel[1],
            places.units,
            plain=bool(angle or font.escapement) or borrows(face),
        )
    elif width and average > 0:
        width = max(1, round_half_away(wide * average))
    turn = angle if angle or font.escapement else 0
    form = _turned(replace(simple, height=height, width=width), turn, places.units)
    return form, None if not angle and upright else along


def _width_for(face, wide, exact, high, units, *, plain):
    """The width of a font whose em is ``wide`` by ``exact`` pixels, or 0 if it has the font's proportions.

    In the WMF it is ``high`` pixels high.

    A font with instructions has other shapes once its em isn't square to the driver's 16.16, however little it lacks.
    Whether it is depends on the size of the picture, which is taken to be its own here. If it isn't, the width is the
    nearest with which it isn't in the WMF either, unless the units are so coarse that the letters are nearer without a
    width. A ``plain`` text needs none of it: one that is turned, or that has letters of another font, which the width
    would stretch.
    """

    def square(across, down):
        sizes = zip((across, down), units.shown, strict=True)
        across, down = (fix(Fraction(size) * scale / face.units_per_em) for size, scale in sizes)
        return across == down

    if abs(wide - exact) <= 0.02 * exact and (plain or square(wide, exact)):
        return 0
    average = Fraction(face.average_width, face.units_per_em) * units.per_pixel[0]
    wanted = wide * average
    nearest = max(1, round_half_away(wanted))
    near = max(abs(high * average - wanted), wanted * CLOSE if face.hinted else 0)
    widths = sorted(range(max(1, nearest - 2), nearest + 3), key=lambda width: abs(width - wanted))
    return next((each for each in widths if abs(each - wanted) < near and not square(each / average, high)), 0)


def _em_of(face, request, height):
    """The em in pixels that GDI finds for upright text of a height in pixels, in a font with device metrics."""
    if request.height > 0:
        return face.em_for_cell(max(1, round_half_away(height)))[0]
    return whole_em(height, face.units_per_em)


def _cell_for(face, em):
    """The height of an upright cell in pixels that GDI finds this em for, or the nearest one."""
    middle = em * (face.ascent + face.descent) / face.units_per_em
    cells = range(max(1, int(middle * 0.9)), int(middle * 1.1) + 3)
    return min(cells, key=lambda cell: (abs(face.em_for_cell(cell)[0] - em), abs(cell - middle)))


def _turned(font, angle, units):
    """A font of a WMF at an angle on the device. Where the page counts upwards, its angles run the other way."""
    if units.page is not None and units.page.upward:
        angle = -angle
    return replace(font, escapement=angle, orientation=angle)


def _along(mapping, escapement):
    """What a logical unit along a line of this angle is in pixels."""
    m11, m12, m21, m22 = map(float, mapping.device_world[:4])
    if not mapping.upward:
        m21, m22 = -m21, -m22
    angle = radians(escapement / 10)
    return m11 * cos(angle) + m21 * sin(angle), m12 * cos(angle) + m22 * sin(angle)


def _text_turn(places):
    """The angle that the transform turns text by, in 1/10 degrees, and whether that is all it does but for sizes."""
    mapping = places.mapping
    if mapping.graphics_mode != GM_ADVANCED:
        return 0, True
    across, along, slant, down = map(float, mapping.device_world[:4])
    if not mapping.upward:
        slant, down = -slant, -down
    upright = along * slant - across * down > 0
    if not isfinite(across * along) or not upright and not mapping.rotated:
        return 0, False
    return -round(degrees(atan2(along, across)) * 10), upright and not (mapping.rotated and places.warped)


def _angle(vector):
    """The angle of a direction on the page in 1/10 degrees."""
    return round(degrees(atan2(-vector[1], vector[0])) * 10) % 3600
