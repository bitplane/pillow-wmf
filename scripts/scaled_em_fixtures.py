"""Text whose em lands between whole pixels, in pictures fitted more down than across.

GM_COMPATIBLE text records under MM_ANISOTROPIC, as LibreOffice writes them
after an EMF+ GetDC: the frame fit scales the picture by 13/32 across and
33/32 down, and each row's page scale puts the em of a 16 unit font between
whole pixels, at about 15.6, 16.6, 19.6 and 23.6 of them. The columns are the
face with device metrics (a VDMX table) on a page that reflects y, with
advances and without; that face on an upright page; and the layout face,
which has no device metrics, on a page that reflects y.

``ink`` sheets draw the glyphs over nothing from their cells' tops; ``cells``
sheets draw opaque text in the colour of its background on the baseline,
which shows the cell's ascent and descent without any glyph, and
``cleartype-cells`` do so in ClearType quality. ClearType cells leave out
the upright page, where Windows' cell covers ClearType ink that ours does
not. Each is drawn by PlayEnhMetaFile and by GDI+ after GetDC.
"""

import struct

from emf_feature_fixtures import TEXT_FACE, ext_text_w

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus import Writer
from pillow_wmf.mapping import ReferenceDevice

DEVICE_FACE = "Pillow WMF Device Metrics"
MM_ANISOTROPIC = 8
NONANTIALIASED, CLEARTYPE = 3, 5
TA_TOP, TA_BASELINE = 0, 24
TRANSPARENT, OPAQUE = 1, 2
RED, BLUE, GREEN = 0x0000FF, 0xFF0000, 0x00FF00
ACROSS, DOWN = 13 / 32, 33 / 32
# Millimetres of a 1280 by 1024 device whose frame of 3200 is drawn at those scales.
DEVICE = ReferenceDevice((1280, 1024), (round(320 * ACROSS), round(256 * DOWN)))
HEIGHT = -16
WINDOW = 200
# Each row's viewport extent, for a page scale of that over the window's.
VIEWPORTS = (189, 201, 238, 286)
ADVANCES = (10, 7, 10)
TEXT = "ABA"
# The face, whether the page reflects y, and the advances.
COLUMNS = ((DEVICE_FACE, True, ADVANCES), (DEVICE_FACE, True, ()), (DEVICE_FACE, False, ()), (TEXT_FACE, True, ()))


def font(slot, face, quality):
    name = face.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(height=HEIGHT, weight=400, quality=quality, face_name=name)
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)


def sheet(kind):
    """The records of a sheet of 32 pixel cells, once the frame fit scales them."""
    quality = CLEARTYPE if kind == "cleartype-cells" else NONANTIALIASED
    records = [fixed.SetMapMode(MM_ANISOTROPIC), fixed.SetWindowExtEx(WINDOW, WINDOW)]
    if kind == "ink":
        records += [fixed.SetTextColor(RED), fixed.SetBkMode(TRANSPARENT), fixed.SetTextAlign(TA_TOP)]
    else:
        records += [fixed.SetBkMode(OPAQUE), fixed.SetTextAlign(TA_BASELINE)]
    for column, (face, reflected, advances) in enumerate(COLUMNS):
        if kind == "cleartype-cells" and not reflected:
            continue
        records += font(column + 1, face, quality)
        for row, viewport in enumerate(VIEWPORTS):
            page = viewport / WINDOW
            sign = -1 if reflected else 1
            records.append(fixed.SetViewportExtEx(viewport, sign * viewport))
            if kind != "ink":
                # Rows alternate in colour, so that cells which touch stay apart.
                color = (BLUE, GREEN)[row % 2]
                records += [fixed.SetTextColor(color), fixed.SetBkColor(color)]
            # Ink is drawn from the cell's top, cells on their baseline.
            reference = 32 * row + (2 if kind == "ink" else 24)
            x = round((32 * column + 4) / ACROSS / page)
            y = sign * round(reference / DOWN / page)
            records.append(ext_text_w(None, x, y, TEXT, advances=advances, scales=(25.0, sign * 25.0)))
    return records


def cases():
    for kind in ("ink", "cells", "cleartype-cells"):
        records = sheet(kind)
        yield f"emf-text-scaled-em-{kind}", Metafile.build(records, frame=(0, 0, 3200, 3200), device=DEVICE)
        writer = Writer()
        writer.get_dc(*records)
        # GDI+ plays the GDI records into 127 pixels.
        yield (
            f"emfplus-get-dc-scaled-em-{kind}",
            writer.metafile(bounds=(0, 0, 127, 127), frame=(0, 0, 3175, 3175), device=DEVICE),
        )
