"""A sloped polygon edge from a real file, whose tip lies on a tie of GDI's 28.4 conversion.

Under the transform of ``TIP_SCALE`` and ``TIP_ORIGIN`` the vertex (2809, 2406)
maps to y = 202 + 2.5/16 exactly, and pixel ``TIP_PIXEL`` is filled only if
the tie rounds up. GDI rounds it up; a vertical scale one unit of the last
place smaller leaves the pixel empty.
"""

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.mapping import ReferenceDevice

ALTERNATE, WINDING = 1, 2
MM_TEXT, MWT_SET = 1, 4
NULL_PEN = 0x80000008
BLACK = 0x000000
TIP_SCALE = 0.0609743595123291, 0.081943579018116
SMALLER = 0.0819435715675354  # The binary32 value below TIP_SCALE[1].
TIP_ORIGIN = 3, 5
TIP = ((2701, 2318), (2781, 2389), (2797, 2400), (2809, 2406), (2827, 2413), (2778, 2343), (2681, 2241))
TIP_PIXEL = 174, 202
INNER_DEVICE = ReferenceDevice((1366, 768), (482, 271))


def polygon(points):
    return variable.Polygon16((0, 0, 0, 0), tuple(points))


def plain(d):
    """The tip at its tie by each fill mode, then with the smaller vertical scale: pixels (39, 112), (79, 112), (119, 112)."""
    d.pen(5, 0, 0)
    d.brush(0, BLACK)
    for shift, mode, m22 in ((135, ALTERNATE, TIP_SCALE[1]), (95, WINDING, TIP_SCALE[1]), (55, ALTERNATE, SMALLER)):
        dx, dy = float(TIP_ORIGIN[0] - shift), float(TIP_ORIGIN[1] - 90)
        d.add(fixed.SaveDC(), fixed.SetPolyFillMode(mode))
        d.add(fixed.SetWorldTransform(TIP_SCALE[0], 0.0, 0.0, m22, dx, dy))
        d.add(polygon(TIP), fixed.RestoreDC(-1))


def tip_metafile():
    """An EMF whose world transforms, once its frame is fitted to 256 by 252 pixels, give ``TIP_SCALE``."""
    records = [
        fixed.SetMapMode(MM_TEXT),
        fixed.SetWorldTransform(2.778491258621216, 0.0, 0.0, 2.778784990310669, 0.0, 0.0),
        fixed.ModifyWorldTransform(2.778491258621216, 0.0, 0.0, 2.778784990310669, 0.0, 0.0, MWT_SET),
        fixed.SetWorldTransform(0.07889297604560852, 0.0, 0.0, 0.0786704495549202, 0.0, 0.0),
        fixed.ModifyWorldTransform(0.07889297604560852, 0.0, 0.0, 0.0786704495549202, 0.0, 0.0, MWT_SET),
        fixed.CreateBrushIndirect(1, 0, BLACK, 0),
        fixed.SelectObject(1),
        fixed.SelectObject(NULL_PEN),
        fixed.SetPolyFillMode(ALTERNATE),
        polygon(TIP),
    ]
    return Metafile.build(records, bounds=(0, 0, 331, 242), frame=(0, 0, 11642, 8537), device=INNER_DEVICE)
