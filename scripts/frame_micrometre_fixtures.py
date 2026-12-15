"""Whole pictures whose header gives a size in micrometres other than its size in millimetres.

GDI+ measures the frame by one of these sizes for the GDI records, and GDI
fits the frame by the other, so the fit can come out some units in the last
place apart. Each cell sets a world transform whose product with the fit is
just at or just below a scale that puts a cosmetic line on a 28.4 tie
(``row`` + 8.5/16 pixels), so that a fit one unit smaller moves the line
down a row or left a column. The scales were found for the device of 650 x
595 pixels on 114 x 105 mm and the frame of 5728 x 5250 below.

Vertical lines test the fit across, horizontal lines the fit down. Other
files have no size in micrometres, or a size of zero.
"""

import struct
from dataclasses import replace

from emfplus_gdi_fixtures import pen

from pillow_wmf.emf import Metafile, fixed
from pillow_wmf.emfplus import Writer
from pillow_wmf.mapping import ReferenceDevice

DEVICE = ReferenceDevice((650, 595), (114, 105))
FRAME = (0, 0, 5728, 5250)
BOUNDS = (0, 0, 127, 127)
MICROMETRES = (114570, 105020)
LINE = 64  # Logical coordinate of every line on its tie.

# (row or column of the tie, world scale on the axis of the tie) for the files with micrometres.
ACROSS = ((10, 0.42316320538520813), (40, 1.6286131143569946), (70, 2.834062099456787))
DOWN = ((10, 0.38546353578567505), (40, 1.4835195541381836))
# For those without: between the frame measured in millimetres and the destination less a pixel.
ACROSS_WITHOUT = ((10, 0.4231630265712738),)
DOWN_WITHOUT = ((10, 0.3854634463787079),)


def records(across, down):
    result = [*pen(1, 0, 0, 0)]
    for _, scale in across:
        # Down from about 65 to 118 pixels.
        result += (fixed.SetWorldTransform(scale, 0.0, 0.0, 2.0, 0.0, 0.0), fixed.MoveToEx(LINE, 76))
        result.append(fixed.LineTo(LINE, 138))
    for _, scale in down:
        # Across from about 81 to 123 pixels.
        result += (fixed.SetWorldTransform(2.0, 0.0, 0.0, scale, 0.0, 0.0), fixed.MoveToEx(104, LINE))
        result.append(fixed.LineTo(158, LINE))
    result.append(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    return result


def with_micrometres(metafile, micrometres):
    """The file with a header of 108 bytes giving ``micrometres``, or of 88 bytes without them if None."""
    extra = b"" if micrometres is None else struct.pack("<III2i", 0, 0, 0, *micrometres)
    metafile = replace(metafile, header=replace(metafile.header, extra=extra))
    return replace(metafile, header=metafile._canonical_header())


def get_dc(micrometres, across, down):
    writer = Writer()
    writer.get_dc(*records(across, down))
    return with_micrometres(writer.metafile(bounds=BOUNDS, frame=FRAME, device=DEVICE), micrometres)


def cases():
    yield "emfplus-get-dc-frame-micrometres", get_dc(MICROMETRES, ACROSS, DOWN)
    plain = Metafile.build(records(ACROSS, DOWN), bounds=BOUNDS, frame=FRAME, device=DEVICE)
    yield "emfplus-plain-frame-micrometres", with_micrometres(plain, MICROMETRES)
    yield "emfplus-get-dc-frame-no-micrometres", get_dc(None, ACROSS_WITHOUT, DOWN_WITHOUT)
    yield "emfplus-get-dc-frame-zero-micrometres", get_dc((0, 0), ACROSS_WITHOUT, DOWN_WITHOUT)
