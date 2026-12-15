"""Text at 45, 30 and 135 degrees of escapement, in pictures fitted with even and uneven scales.

Each sheet has sixteen cells of 32 by 32 pixels. The rows are 45, 30 and 135
degrees with the cell's top-left corner at the origin, then 45 degrees on the
baseline; the columns are without and with CLIP_LH_ANGLES, with advances and
without. The font is the controlled layout face, not smoothed.

The frame fit alone scales the picture: alike across and down, or more down
than across, as in charts that a word processor draws into a wide box, or the
other way round. ``ink`` sheets draw the glyphs over nothing; ``cells`` sheets
draw opaque text in the colour of its background, which shows where its cell
is without any glyph. Both are drawn by PlayEnhMetaFile and by GDI+ after GetDC.
"""

import struct

from emf_feature_fixtures import TEXT_FACE, ext_text_w

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus import Writer
from pillow_wmf.mapping import ReferenceDevice

CLIP_LH_ANGLES = 0x10
NONANTIALIASED_QUALITY = 3
TA_TOP, TA_BASELINE = 0, 24
TRANSPARENT, OPAQUE = 1, 2
RED, BLUE = 0x0000FF, 0xFF0000
# The page scales of a GM_COMPATIBLE record, alike across and down as Office records them.
TEXT_SCALES = (25.0, 25.0)
# Millimetres of a 1280 by 1024 device whose frame of 3200 is drawn at these scales across and down.
SCALES = {"even": (3 / 4, 3 / 4), "narrow": (17 / 32, 27 / 32), "short": (27 / 32, 17 / 32)}
HEIGHT = -16
ADVANCES = (10, 7, 10)
TEXT = "ABA"
# The device position of each row's origin in its cell, and its angle and alignment.
ROWS = (
    (450, TA_TOP, (3, 18)),
    (300, TA_TOP, (3, 13)),
    (1350, TA_TOP, (22, 29)),
    (450, TA_BASELINE, (9, 28)),
)
COLUMNS = ((0, ADVANCES), (CLIP_LH_ANGLES, ADVANCES), (0, ()), (CLIP_LH_ANGLES, ()))


def device(scale):
    across, down = SCALES[scale]
    return ReferenceDevice((1280, 1024), (round(320 * across), round(256 * down)))


def font(slot, escapement, clip):
    face = TEXT_FACE.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(
        height=HEIGHT,
        escapement=escapement,
        orientation=escapement,
        weight=400,
        clip_precision=clip,
        quality=NONANTIALIASED_QUALITY,
        face_name=face,
    )
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)


def sheet(scale, kind):
    """The records of a sheet whose cells are 32 pixels square once the frame fit scales them."""
    across, down = SCALES[scale]
    records = [fixed.SetTextColor(RED), fixed.SetBkMode(TRANSPARENT)]
    if kind == "cells":
        records = [fixed.SetTextColor(BLUE), fixed.SetBkColor(BLUE), fixed.SetBkMode(OPAQUE)]
    slot = 0
    for row, (escapement, alignment, (x, y)) in enumerate(ROWS):
        records.append(fixed.SetTextAlign(alignment))
        for column, (clip, advances) in enumerate(COLUMNS):
            slot += 1
            records += font(slot, escapement, clip)
            left, top = round((32 * column + x) / across), round((32 * row + y) / down)
            records.append(ext_text_w(None, left, top, TEXT, advances=advances, scales=TEXT_SCALES))
    return records


def cases():
    for scale in SCALES:
        for kind in ("ink", "cells"):
            records = sheet(scale, kind)
            yield (
                f"emf-text-escapement-{scale}-{kind}",
                Metafile.build(records, frame=(0, 0, 3200, 3200), device=device(scale)),
            )
            writer = Writer()
            writer.get_dc(*records)
            # GDI+ plays the GDI records into 127 pixels.
            yield (
                f"emfplus-get-dc-escapement-{scale}-{kind}",
                writer.metafile(bounds=(0, 0, 127, 127), frame=(0, 0, 3175, 3175), device=device(scale)),
            )
