"""ClearType text in ``test/fonts/samples*.ttf``, whose letters lie at and around the samples GDI takes of them.

``rows`` draws the bars at 16 pixels to the em, a pair of rows for each face
that takes five rows of samples a pixel, then the curves of all four at 16, 11
and 8. ``styles`` draws simulated bold, italic and both, a stretched em, text
at an angle and going up, and a few large letters.
"""

import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

import struct

from composite_fixtures import CLEARTYPE, SQUARE, ink, text
from samples_font import BLOBS, FACES

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont

PLAIN, STILL, MOVED, ROW = FACES.values()
CURVES = "".join(BLOBS)
# Leaning, i has an arc that passes the centres of samples within a few hundredths of one.
LEANING = CURVES[:12].replace("i", "")


def font(slot, family, height, *, width=0, escapement=0, weight=400, italic=0):
    face = family.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(
        height=-height,
        width=width,
        escapement=escapement,
        orientation=escapement,
        weight=weight,
        italic=italic,
        quality=CLEARTYPE,
        face_name=face,
    )
    extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
    return [variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)]


def rows():
    records, slot = [], 0
    for i, face in enumerate((PLAIN, STILL, MOVED)):
        slot += 1
        # Columns beside rows, those above the baseline over those below.
        records += font(slot, face, 16)
        records += text(1, 9 + 10 * i, "KLMNOP"), text(28, 9 + 10 * i, "QRSTUV")
        records += text(49, 1 + 10 * i, "ABCDE"), text(49, 7 + 10 * i, "FGHIJ")
    for i, face in enumerate((PLAIN, STILL, MOVED, ROW)):
        slot += 1
        records += *font(slot, face, 16), text(1, 38 + 8 * i, CURVES)
    for i, face in enumerate((PLAIN, STILL, MOVED, ROW)):
        slot += 1
        records += *font(slot, face, 11), text(1, 69 + 6 * i, CURVES)
        slot += 1
        records += *font(slot, face, 8), text(1 + i % 2 * 64, 93 + i // 2 * 5, CURVES[:12])
    return ink(*records)


def styles():
    records, slot, y = [], 0, 8
    for weight, italic in ((700, 0), (400, 1), (700, 1)):
        for face in (PLAIN, MOVED):
            slot += 1
            records += *font(slot, face, 16, weight=weight, italic=italic), text(1, y, LEANING)
            y += 8
    # Half as wide again.
    records += *font(7, PLAIN, 16, width=14), text(1, y, CURVES[:9])
    records += *font(8, PLAIN, 16, italic=1), text(1, y + 3, "ABCDE")
    records += *font(9, MOVED, 16, italic=1), text(1, y + 7, "ABCDE")
    records += *font(10, PLAIN, 16, escapement=900), text(98, 126, "acdefg")
    for i, (face, letters) in enumerate(((PLAIN, "ac"), (ROW, "abc"), (PLAIN, "gh"))):
        records += *font(11 + i, face, 16, escapement=450), text(105, 84 + 14 * i, letters)
    for i, (face, letters) in enumerate(((PLAIN, "cAK"), (MOVED, "cAK"), (ROW, "dAK"))):
        records += *font(14 + i, face, 40), text(1, 88 + 19 * i, letters)
    return ink(*records)


CASES = {"rows": rows, "styles": styles}


def cases():
    for name, draw in CASES.items():
        yield f"emf-text-samples-{name}", Metafile.build(draw(), frame=(0, 0, 3200, 3200), device=SQUARE)
