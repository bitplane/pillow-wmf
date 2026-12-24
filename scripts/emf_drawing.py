"""What the EMF fixtures are drawn with.

Each drawing is laid out on a 128-unit design grid and scaled to a logical
picture of ``extent`` reference-device pixels. The header frame covers that
picture, so native playback onto the 128-pixel canvas scales it by
128 / ``extent``: 1:1 (where the frame fit snaps to an exact unit scale),
up, down, and up by a non-integer factor.
"""

from pillow_wmf.emf import Metafile, fixed
from pillow_wmf.mapping import REFERENCE_DEVICE

EXTENTS = {"unit": 128, "up": 96, "down": 171, "up-2-5": 51}


def frame(extent, device=REFERENCE_DEVICE):
    """A frame covering ``extent`` pixels of ``device`` on both axes."""
    (pixels_x, pixels_y), (mm_x, mm_y) = device.pixels, device.millimetres
    return 0, 0, round(extent * mm_x * 100 / pixels_x), round(extent * mm_y * 100 / pixels_y)


class Drawing:
    """Records with explicit object slots, scaled from the 128-unit design grid."""

    def __init__(self, extent):
        self.extent = extent
        self.records = []
        self.slot = 0
        # The header's reference device; drawings may choose a denser one.
        self.device = REFERENCE_DEVICE

    def u(self, value):
        return round(value * self.extent / 128)

    def rect(self, left, top, right, bottom):
        return self.u(left), self.u(top), self.u(right), self.u(bottom)

    def add(self, *records):
        self.records.extend(records)

    def select(self, creation):
        self.slot += 1
        self.add(creation(self.slot), fixed.SelectObject(self.slot))
        return self.slot

    def pen(self, style, width, color):
        return self.select(lambda slot: fixed.CreatePen(slot, style, width, 0, color))

    def brush(self, style, color, hatch=0):
        return self.select(lambda slot: fixed.CreateBrushIndirect(slot, style, color, hatch))

    def metafile(self):
        return Metafile.build(self.records, frame=frame(self.extent, self.device), device=self.device)
