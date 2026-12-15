"""Opaque cells of upright text without advances, under frame fits and page scales.

GM_COMPATIBLE text in pictures that the frame fit scales up (by 128/51) or
down (by 128/165). Each row adds a page scale: none (MM_TEXT, in the layout
face and in the face with device metrics), or MM_ANISOTROPIC up or down on
both axes, or across only. Opaque text is drawn in the colour of its
background, so each cell shows only its length. The runs' device advances
land between logical units, mostly past a half, so a cell whose logical
extent is rounded differs from one whose extent is floored.

The columns are ExtTextOutW; ExtTextOutW with an ETO_OPAQUE rectangle as wide
as the column over the cell's top; SmallTextOut with such a rectangle;
SmallTextOut without one; and ExtTextOutW of a run whose advance lands short
of a half, where a cell rounded up differs from one rounded to nearest.
Each is drawn by PlayEnhMetaFile and by GDI+ after GetDC.

The ``chars`` sheet draws runs of the same two glyphs in the frame and
scale of emf-text-records-up-2-5, in its face and characters and in
others: a run with a character outside the ANSI code page floors its
logical extent where one of ANSI characters rounds it.
"""

import struct

from emf_feature_fixtures import TEXT_FACE, TEXT_SCALES, ext_text_w

from pillow_wmf.emf import Metafile, fixed, text, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus import Writer
from pillow_wmf.mapping import REFERENCE_DEVICE, ReferenceDevice

DEVICE_FACE = "Pillow WMF Device Metrics"
ENCODING_FACE = "Pillow WMF Encoding"
MM_TEXT, MM_ANISOTROPIC = 1, 8
NONANTIALIASED = 3
OPAQUE = 2
ETO_OPAQUE, ETO_NO_RECT = 0x02, 0x100
COLORS = (0xFF0000, 0x00FF00, 0x0000FF)
FITS = {"up": 128 / 51, "down": 128 / 165}
WINDOW = 200
EM = 12
# Device pixels between columns and between rows, and a rectangle's width and height.
COLUMN, ROW, RECTANGLE = 25, 20, (24, 4)
# Each row's face, page viewport extents (None for MM_TEXT) and, per fit,
# the runs of its first four columns and of its last.
ROWS = (
    (TEXT_FACE, None, {"up": ("AB", "B"), "down": ("AAB", "A B")}),
    (DEVICE_FACE, None, {"up": ("AB", "A"), "down": ("AAB", "BBB")}),
    (TEXT_FACE, (320, 320), {"up": ("AAB", "B"), "down": ("AB B", "AA")}),
    (TEXT_FACE, (120, 120), {"up": ("ABBB", "AA"), "down": ("ABB", "AA")}),
    (TEXT_FACE, (70, 200), {"up": ("AAAB", "A"), "down": ("AA", "A")}),
    (TEXT_FACE, (280, 200), {"up": ("BB", "AB"), "down": ("AB", "A")}),
)


def device(fit):
    """A reference device whose frame of 3200 is drawn at the fit's scale on 128 pixels."""
    return ReferenceDevice((1280, 1024), (round(320 * fit), round(256 * fit)))


def font(slot, face, height):
    name = face.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(height=-height, weight=400, quality=NONANTIALIASED, face_name=name)
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)


def sheet(fit):
    """The records of a sheet of five columns of cells, in six rows of page scales."""
    scale = FITS[fit]
    records = [fixed.SetBkMode(OPAQUE)]
    for row, (face, viewport, runs) in enumerate(ROWS):
        page = (1, 1) if viewport is None else (viewport[0] / WINDOW, viewport[1] / WINDOW)
        if viewport is None:
            records.append(fixed.SetMapMode(MM_TEXT))
        else:
            records += [
                fixed.SetMapMode(MM_ANISOTROPIC),
                fixed.SetWindowExtEx(WINDOW, WINDOW),
                fixed.SetViewportExtEx(*viewport),
            ]
        across, down = scale * page[0], scale * page[1]
        records += font(row + 1, face, round(EM / down))
        near, short = runs[fit]
        for column in range(5):
            color = COLORS[(row + column) % 3]
            records += [fixed.SetTextColor(color), fixed.SetBkColor(color)]
            x, y = round((2 + COLUMN * column) / across), round((2 + ROW * row) / down)
            # A rectangle over the cell's top, as wide as the column.
            rectangle = (x, y, x + round(RECTANGLE[0] / across), y + round(RECTANGLE[1] / down))
            run = near if column < 4 else short
            if column in (0, 4):
                records.append(ext_text_w(None, x, y, run))
            elif column == 1:
                records.append(ext_text_w(None, x, y, run, options=ETO_OPAQUE, rectangle=rectangle))
            else:
                options, bounds = (ETO_OPAQUE, rectangle) if column == 2 else (ETO_NO_RECT, None)
                records.append(text.SmallTextOut(x, y, options, 1, *TEXT_SCALES, bounds, run.encode("utf-16-le")))
    return records


# Runs of the chars sheet: device position, face, text, and whether it is a
# SmallTextOut with an ETO_OPAQUE rectangle in other colours, as in
# emf-text-records-up-2-5.
CHARS = (
    ((5, 5), TEXT_FACE, "AB", False),
    ((30, 5), ENCODING_FACE, "AB", False),
    ((55, 5), ENCODING_FACE, "\u0416\u20ac", False),
    ((80, 5), ENCODING_FACE, "\u0416B", False),
    ((105, 5), ENCODING_FACE, "A\u20ac", False),
    ((5, 30), ENCODING_FACE, "\u00e9B", False),
    ((30, 30), ENCODING_FACE, "\u20ac\u20ac\u20ac", False),
    ((80, 30), ENCODING_FACE, "\u20ac\u0416", False),
    ((5, 55), ENCODING_FACE, "\u0416\u20ac", True),
    ((40, 55), ENCODING_FACE, "\u0416\u20ac", True),
    ((80, 55), ENCODING_FACE, "\u0416\u20ac", False),
    ((5, 80), TEXT_FACE, "AB", True),
    ((40, 80), ENCODING_FACE, "AB", True),
)


def chars():
    """Opaque runs of two glyphs, 8 and 6 pixels wide, in the scale and frame of emf-text-records-up-2-5."""
    scale = 128 / 51
    records = [fixed.SetBkMode(OPAQUE)]
    for slot, face in enumerate((TEXT_FACE, ENCODING_FACE), 1):
        records += font(slot, face, 5)
    for column, ((x, y), face, run, framed) in enumerate(CHARS):
        x, y = round(x / scale), round(y / scale)
        records.append(fixed.SelectObject(1 if face == TEXT_FACE else 2))
        if framed:
            records += [fixed.SetTextColor(0x802000), fixed.SetBkColor(0xC0E0F0)]
            bounds = (x, y, x + 11, y + 5)
            records.append(text.SmallTextOut(x, y, ETO_OPAQUE, 1, *TEXT_SCALES, bounds, run.encode("utf-16-le")))
        else:
            color = COLORS[column % 3]
            records += [fixed.SetTextColor(color), fixed.SetBkColor(color), ext_text_w(None, x, y, run)]
    return records


def cases():
    pixels, millimetres = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = (0, 0, *(round(51 * size * 100 / count) for size, count in zip(millimetres, pixels, strict=True)))
    yield "emf-text-upright-cells-chars", Metafile.build(chars(), frame=frame, device=REFERENCE_DEVICE)
    for fit in FITS:
        records = sheet(fit)
        yield (
            f"emf-text-upright-cells-{fit}",
            Metafile.build(records, frame=(0, 0, 3200, 3200), device=device(FITS[fit])),
        )
        writer = Writer()
        writer.get_dc(*records)
        # GDI+ plays the GDI records into 127 pixels.
        yield (
            f"emfplus-get-dc-upright-cells-{fit}",
            writer.metafile(bounds=(0, 0, 127, 127), frame=(0, 0, 3175, 3175), device=device(FITS[fit])),
        )
