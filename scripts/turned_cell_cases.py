"""Turned, slanted and mirrored text in cells of a given height, and under lone bits of an alignment.

A font of a positive height asks for a cell, which a face with device metrics (a VDMX table) looks up. An alignment
of 0x4 or 0x10 is a part of TA_CENTER or of TA_BASELINE without the bit it shares with TA_RIGHT or TA_BOTTOM.
"""

import struct
from math import cos, radians, sin

from emf_feature_fixtures import ext_text_w

from pillow_wmf import Font, Recorder
from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont

DEVICE, OUTLINE = "Pillow WMF Device Metrics", "Pillow WMF Test"
RASTER, VECTOR = "Pillow WMF Raster", "Pillow WMF Several"
COMPATIBLE, ADVANCED = 1, 2
MM_ANISOTROPIC, ETO_PDY, LAYOUT_RTL = 8, 0x2000, 1
UPDATE, LONE_ACROSS, LONE_DOWN = 1, 4, 16
LONE = LONE_ACROSS | LONE_DOWN
PAPER, MARK = (0xC0E0F0, 0xF0D0C0), 0x80FF80
SIDE, FRAME = 32, (0, 0, 3387, 3383)

# A linear world transform, and where in its cell a text that starts there has room.
UPWARD = (1, 0, 0, -1), (4, 30)
LEFTWARD = (-1, 0, 0, 1), (28, 2)
OVER = (-1, 0, 0, -1), (28, 30)
QUARTER = (0, -1, 1, 0), (2, 28)
THREE_QUARTERS = (0, 1, -1, 0), (30, 4)
SLANTED = (1, 0, -0.4, 1), (12, 2)
TILTED = (cos(radians(30)), sin(radians(30)), -sin(radians(30)), cos(radians(30))), (14, 1)


def _scaled(turn, scale):
    return tuple(float(value * scale) for value in turn[0]), turn[1]


def _font(slot, family, height, width=0, **turn):
    name = family.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(height=height, width=width, weight=400, quality=3, face_name=name, **turn)
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)


# The height and width of the font, how much its page scales it by, the records' graphics mode, and the transforms.
HEIGHTS = (
    (28, 0, 1, ADVANCED, (UPWARD, OVER, QUARTER, SLANTED)),
    (28, 14, 1, ADVANCED, (UPWARD, LEFTWARD, THREE_QUARTERS, TILTED)),
    (28, 0, 1, COMPATIBLE, (UPWARD, OVER, QUARTER, SLANTED)),
    (14, 0, 2, ADVANCED, (UPWARD, LEFTWARD, THREE_QUARTERS, TILTED)),
)


def _heights():
    records = []
    for row, (height, width, scale, mode, turns) in enumerate(HEIGHTS):
        records += _font(row + 1, DEVICE, height, width)
        for column, turn in enumerate(turns):
            world, (x, y) = _scaled(turn, scale)
            records += [
                fixed.SetBkColor(PAPER[(row + column) % 2]),
                fixed.SetWorldTransform(*world, float(SIDE * column + x), float(SIDE * row + y)),
                ext_text_w(None, 0, 0, "AB", mode=mode),
            ]
    return records


# The face, its height, the graphics mode, the advances and options, and each cell's transform and alignment.
PAIRS = (7, 2, 6, -1)
ALIGNED = (
    (OUTLINE, -9, ADVANCED, (), 0, ((UPWARD, LONE), (QUARTER, LONE), (OVER, LONE_DOWN), (SLANTED, LONE_ACROSS))),
    (OUTLINE, -9, COMPATIBLE, (), 0, ((UPWARD, LONE), (THREE_QUARTERS, LONE), (LEFTWARD, LONE), (TILTED, LONE))),
    (RASTER, -8, ADVANCED, (), 0, ((OVER, LONE), (QUARTER, LONE), (THREE_QUARTERS, LONE_DOWN), (QUARTER, LONE_ACROSS))),
    (RASTER, -8, ADVANCED, PAIRS, ETO_PDY, ((OVER, LONE), (QUARTER, LONE), (THREE_QUARTERS, LONE_ACROSS))),
    (VECTOR, -9, ADVANCED, (), 0, ((SLANTED, LONE),)),
)


def _aligned():
    """Runs that move the current position, where an A follows each."""
    records, cell = [], 0
    for slot, (family, height, mode, advances, options, cells) in enumerate(ALIGNED, 1):
        records += _font(slot, family, height)
        for (world, _), alignment in cells:
            row, column = divmod(cell, 4)
            x, y = float(SIDE * column + 16), float(SIDE * row + 16)
            records += [
                fixed.SetWorldTransform(*map(float, world), x, y),
                fixed.MoveToEx(0, 0),
                fixed.SetBkColor(PAPER[(row + column) % 2]),
                fixed.SetTextAlign(alignment | UPDATE),
                ext_text_w(None, 0, 0, "AB", mode=mode, advances=advances, options=options),
                fixed.SetBkColor(MARK),
                fixed.SetTextAlign(UPDATE),
                ext_text_w(None, 0, 0, "A", mode=mode),
            ]
            cell += 1
    return records


def emf_cases():
    for name, records in (("heights", _heights()), ("alignment", _aligned())):
        yield f"emf-text-turned-cell-{name}", Metafile.build(records, frame=FRAME)


def _select(r, family, height, width=0, escapement=0, orientation=None):
    orientation = escapement if orientation is None else orientation
    name = family.encode().ljust(32, b"\0")
    font = Font(
        height=height,
        width=width,
        escapement=escapement,
        orientation=orientation,
        weight=400,
        quality=3,
        face_name=name,
    )
    r.select_object(r.create_font(font))


# Where in its cell a text has room that is turned by an angle on the device.
ROOM = {0: (4, 2), 300: (2, 14), 900: (2, 28), 1800: (28, 30), 2700: (30, 4), 3300: (14, 1)}
# The height and width of the font, the page's scale across and down, and the escapements.
PAGE_HEIGHTS = (
    (28, 0, (1, 1), (0, 900, 1800, 3300)),
    (28, 0, (1, -1), (0, 900, 2700, 300)),
    (28, 14, (1, 1), (0, 900, 2700, 3300)),
    (14, 0, (-2, 2), (0, 2700, 1800, 300)),
)


def _page_heights():
    r = Recorder()
    r.set_map_mode(MM_ANISOTROPIC)
    r.set_window_extent(128, 128)
    for row, (height, width, scale, turns) in enumerate(PAGE_HEIGHTS):
        r.set_viewport_extent(*(128 * value for value in scale))
        for column, turn in enumerate(turns):
            # A page that mirrors turns the text the other way.
            x, y = ROOM[turn if scale[0] * scale[1] > 0 else -turn % 3600]
            r.set_viewport_origin(SIDE * column + x, SIDE * row + y)
            _select(r, DEVICE, height, width, turn)
            r.set_background_color(PAPER[(row + column) % 2])
            r.text_out(0, 0, b"AB")
    return r


# The face, its height, escapement and orientation, the page's scale and layout, the advances and the alignment.
PAGE_ALIGNED = (
    (OUTLINE, -9, 900, 900, (1, 1), 0, (), LONE),
    (OUTLINE, -9, 1800, 1800, (1, 1), 0, (), LONE),
    (OUTLINE, -9, 3300, 3300, (1, 1), 0, (), LONE),
    (OUTLINE, -9, 2700, 2700, (1, 1), 0, (9, 8), LONE),
    (OUTLINE, -9, 0, 0, (1, -1), 0, (), LONE),
    (OUTLINE, -9, 900, 900, (-1, 1), 0, (), LONE),
    (RASTER, -8, 0, 0, (-1, 1), 0, (), LONE),
    (RASTER, -8, 0, 0, (1, -1), 0, (9, 8), LONE),
    (VECTOR, -9, 900, 900, (1, 1), 0, (), LONE),
    (VECTOR, -9, 3300, 3300, (1, 1), 0, (), LONE),
    (VECTOR, -9, 900, 0, (1, 1), 0, (), LONE),
    (VECTOR, -9, 3300, 0, (1, -1), 0, (), LONE),
    (OUTLINE, -9, 0, 0, (1, 1), LAYOUT_RTL, (), LONE),
    (OUTLINE, -9, 900, 900, (1, 1), LAYOUT_RTL, (), LONE),
    (RASTER, -8, 0, 0, (1, 1), LAYOUT_RTL, (), LONE),
    (VECTOR, -9, 900, 0, (1, 1), LAYOUT_RTL, (), LONE),
)


def _page_aligned():
    r = Recorder()
    r.set_map_mode(MM_ANISOTROPIC)
    r.set_window_extent(128, 128)
    for cell, (family, height, escapement, orientation, scale, layout, advances, alignment) in enumerate(PAGE_ALIGNED):
        row, column = divmod(cell, 4)
        r.set_layout(layout)
        r.set_viewport_extent(*(128 * value for value in scale))
        x = SIDE * column + 12
        r.set_viewport_origin(127 - x if layout else x, SIDE * row + 16)
        _select(r, family, height, 0, escapement, orientation)
        r.move_to(0, 0)
        r.set_background_color(PAPER[(row + column) % 2])
        r.set_text_alignment(alignment | UPDATE)
        r.ext_text_out(0, 0, b"AB", advances=advances)
        r.set_background_color(MARK)
        r.set_text_alignment(UPDATE)
        r.text_out(0, 0, b"A")
    return r


def wmf_cases():
    yield "text-turned-cell-heights", _page_heights()
    yield "text-turned-cell-alignment", _page_aligned()
