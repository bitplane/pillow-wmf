"""Logical palette objects for the RGB reference device.

DC snapshots retain an object reference, not a copy of its mutable entries.
There is no display-wide hardware palette to animate on this device.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class PaletteIndex:
    index: int


DIBINDEX = 0x10FF0000


def rgb(colorref: int) -> tuple[int, int, int]:
    return colorref & 255, (colorref >> 8) & 255, (colorref >> 16) & 255


def logical_color(colorref: int) -> tuple[int, int, int] | PaletteIndex:
    # PALETTEINDEX is a flag, not an exclusive high-byte value. Other high
    # bits do not cancel it, including sign-extended colours in legacy files.
    if colorref & 0x01000000:
        return PaletteIndex(colorref & 65535)
    # Without it, the DIBINDEX bits name an entry of the target DIB's colour
    # table, whatever else the high byte holds. The 32-bit reference DIB has
    # none, and the logical palette plays no part: the colour is black.
    if colorref & DIBINDEX == DIBINDEX:
        return (0, 0, 0)
    return rgb(colorref)


def colorref(color: tuple[int, int, int] | PaletteIndex) -> int:
    """The COLORREF that ``logical_color`` makes a colour of."""
    if isinstance(color, PaletteIndex):
        return 0x01000000 | color.index
    return int.from_bytes(bytes(color), "little")


DEFAULT_COLORS = (
    (0, 0, 0),
    (128, 0, 0),
    (0, 128, 0),
    (128, 128, 0),
    (0, 0, 128),
    (128, 0, 128),
    (0, 128, 128),
    (192, 192, 192),
    (192, 220, 192),
    (166, 202, 240),
    (255, 251, 240),
    (160, 160, 164),
    (128, 128, 128),
    (255, 0, 0),
    (0, 255, 0),
    (255, 255, 0),
    (0, 0, 255),
    (255, 0, 255),
    (0, 255, 255),
    (255, 255, 255),
)

# Of a device with 256 colours. The default palette is its first and last ten.
DEVICE_COLORS = DEFAULT_COLORS[:10] + ((0, 0, 0),) * 236 + DEFAULT_COLORS[10:]


PC_EXPLICIT = 2  # The entry's flag that makes it name one of the hardware palette.


@dataclass(eq=False)
class LogicalPalette:
    entries: tuple
    stock: bool = False

    @classmethod
    def default(cls):
        return cls(tuple((*c, 0) for c in DEFAULT_COLORS), stock=True)

    def update(self, start, entries, *, animate=False):
        if self.stock:
            return
        values = list(self.entries)
        for i, entry in enumerate(entries, start):
            if i >= len(values):
                break
            if not animate or values[i][3] & 1:
                values[i] = entry
        self.entries = tuple(values)

    def resize(self, count):
        if not self.stock and count:
            self.entries = self.entries[:count] + ((0, 0, 0, 0),) * max(0, count - len(self.entries))

    def colors(self):
        return tuple(self.color(i) for i in range(len(self.entries)))

    def color(self, index):
        entry = self.entries[index % len(self.entries)]
        # The RGB reference device has no hardware entries; their translation is black.
        return (0, 0, 0) if entry[3] & PC_EXPLICIT else entry[:3]

    def colorref(self, color):
        if isinstance(color, PaletteIndex):
            # COLORREF indexes fall back to entry zero; DIB WORD tables wrap.
            return self.color(color.index if color.index < len(self.entries) else 0)
        return color
