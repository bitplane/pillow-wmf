"""Text in ``test/fonts/accent.ttf`` and ``accent-whole.ttf``, whose letters' own instructions move their accents.

GDI draws it without smoothing, in gray and in ClearType: at 20 pixels to the
em, at 16, at 18, where the fonts turn their instructions off, and at uneven
sizes. ``DrawDriverString`` draws it fitted to the grid, in the same three.
``accent-native.ttf``, whose instructions work across in ClearType too, is in gray.
A sheet of its own has both in ClearType, whatever their instructions move.
The accented letters of Liberation Sans are in gray and in ClearType, and through EMF+ transforms.
"""

import struct
import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from accent_font import ADVANCE, AVERAGE, FAMILY, FAR, LETTERS, LOOSE_FAMILY, NATIVE_FAMILY, SIMPLE, WHOLE_FAMILY
from composite_fixtures import ANTIALIASED, CLEARTYPE, EQUAL, NONANTIALIASED, SQUARE, ink
from emf_feature_fixtures import ext_text_w
from emfplus_fixtures import picture
from emfplus_text_fixtures import CLEAR, FITTED, MATRICES, Sheet

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.emfplus.constants import TextRenderingHint

GRAY_FITTED = TextRenderingHint.ANTIALIAS_GRID_FIT
# Smoothed, letters are drawn whose instructions move the accent down the em, not across it.
FARS, SMOOTH_FARS = ["far", "far-whole", "far-quarter"], ["far", "far-whole", "far-raised"]
# Windows rounds some edges of scaled components to the other side of a sample. They are left out where it shows.
SCALED = [kind for kind in LETTERS if kind.startswith("scaled")]
NEAR = [kind for kind in LETTERS if kind not in {*FARS, *SMOOTH_FARS, *SCALED, "raised"}]
SMOOTH = ["none", "whole", "raised", "nested", "metrics"]
NATIVE = ["none", "unrounded", "nested", "scaled", "metrics", "raised"]
# Kinds for the size without instructions.
OFFS = ["none", "whole", "quarter", "nested", "metrics"]


def run(kinds):
    return "".join("".join(SIMPLE) if kind == "simple" else LETTERS[kind] for kind in kinds)


def rows(em, kinds, *, top, width=None, left=1):
    """(x, baseline, text) for each row of letters, ``width`` pixels to the em wide."""
    width, pitch = width or em, (em * 3 + 9) // 10 + 1
    letters, per_row = run(kinds), int((127 - left) / (width * ADVANCE / 1000))
    # Letters whose ink is far to the right begin as far to the left.
    x = left - round(width * FAR / 1000) if kinds[0] == "far" else left
    for number, at in enumerate(range(0, len(letters), per_row)):
        yield x, top + pitch * (number + 1), letters[at : at + per_row]


def gdi_text(quality, plan, y=1):
    """Rows for each (family, pixels to the em, width requested, sets of kinds), and where they end."""
    records = []
    for slot, (family, em, wide, sets) in enumerate(plan, quality * 10):
        face = family.encode("utf-16-le").ljust(64, b"\0")
        logfont = LogFont(height=-em, width=wide, weight=400, quality=quality, face_name=face)
        extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
        records += variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)
        for kinds in sets:
            for x, baseline, letters in rows(em, kinds, top=y, width=wide * 1000 / AVERAGE):
                records.append(ext_text_w(None, x, baseline, letters, mode=1, scales=EQUAL))
            y = baseline
    return records, y


def bilevel():
    plan = (
        (FAMILY, 20, 0, (NEAR, FARS)),
        (FAMILY, 16, 0, (NEAR, FARS)),
        (FAMILY, 18, 0, (OFFS,)),
        (WHOLE_FAMILY, 20, 9, (FARS,)),
        (WHOLE_FAMILY, 20, 8, (FARS,)),
        (FAMILY, 20, 8, (FARS,)),
    )
    return ink(*gdi_text(NONANTIALIASED, plan)[0])


def smoothed():
    plan = (
        (FAMILY, 18, 0, (OFFS,)),
        (FAMILY, 20, 0, (SMOOTH,)),
        (WHOLE_FAMILY, 20, 9, (SMOOTH_FARS,)),
        (WHOLE_FAMILY, 20, 8, (SMOOTH_FARS,)),
        (FAMILY, 20, 8, (SMOOTH_FARS,)),
    )
    gray, y = gdi_text(ANTIALIASED, plan)
    return ink(*gray, *gdi_text(CLEARTYPE, plan, y + 4)[0])


def native():
    plan = (
        (NATIVE_FAMILY, 20, 0, (NATIVE, ["far", "far-raised"])),
        (NATIVE_FAMILY, 16, 0, (NATIVE,)),
        (NATIVE_FAMILY, 18, 0, ([*OFFS[:-1], "scaled", "metrics"],)),
    )
    return ink(*gdi_text(ANTIALIASED, plan)[0])


def cleartype():
    kinds = [kind for kind in LETTERS if kind not in {*FARS, *SMOOTH_FARS}]
    some = [kind for kind in kinds if kind.startswith(("scaled", "metrics"))]
    plan = [(family, em, 0, (sets,)) for em, sets in ((20, kinds), (16, some)) for family in (FAMILY, NATIVE_FAMILY)]
    return ink(*gdi_text(CLEARTYPE, plan)[0])


def loose():
    """Letters that move to their side bearings: by the exact distance at 18 pixels, where nothing fits them."""
    plan = [(LOOSE_FAMILY, em, wide, (["none", "nested", "simple"],)) for em in (18, 20) for wide in (0, 9, 8)]
    records, y = [], 1
    for quality in (NONANTIALIASED, ANTIALIASED, CLEARTYPE):
        more, y = gdi_text(quality, plan, y)
        records += more
    return ink(*records)


def unfitted():
    """ClearType letters at sizes up to where the font asks not to be fitted, and past it, level and turned."""
    kinds = ["none", "still", "whole", "raised", "metrics", "simple"]
    plan = [(LOOSE_FAMILY, em, wide, (kinds,)) for em, wide in ((12, 0), (14, 8), (16, 0), (17, 0))]
    records, y = gdi_text(CLEARTYPE, plan)
    for slot, (em, turn, italic) in enumerate(((15, 300, 0), (13, 900, 0), (16, 0, 1), (17, 300, 0)), 1):
        logfont = LogFont(
            height=-em,
            weight=400,
            escapement=turn,
            orientation=turn,
            italic=italic,
            quality=CLEARTYPE,
            face_name=LOOSE_FAMILY.encode("utf-16-le").ljust(64, b"\0"),
        )
        extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
        records += variable.ExtCreateFontIndirectW(slot, logfont, extension), fixed.SelectObject(slot)
        records.append(ext_text_w(None, 30 * slot - 26, 120, "%-uy", mode=1, scales=EQUAL))
    return ink(*records)


def emfplus_text(sheet, plan, y=1):
    for family, em, sets in plan:
        for kinds in sets:
            for x, baseline, letters in rows(round(em), kinds, top=y):
                sheet.text(letters, (x, baseline), float(em), family=family)
            y = baseline
    return y


def emfplus():
    sheet = Sheet(FITTED)
    plan = (
        (FAMILY, 20, (NEAR, FARS)),
        (FAMILY, 16, (NEAR, FARS)),
        (FAMILY, 18, (OFFS,)),
        (WHOLE_FAMILY, 19.6, (FARS,)),
        (FAMILY, 19.6, (FARS,)),
    )
    emfplus_text(sheet, plan)
    return picture(sheet)


def emfplus_smoothed():
    sheet, y = Sheet(GRAY_FITTED), 1
    plan = (
        (FAMILY, 18, (OFFS,)),
        (FAMILY, 20, (SMOOTH, SMOOTH_FARS)),
        (WHOLE_FAMILY, 19.6, (SMOOTH_FARS,)),
    )
    for hint in (GRAY_FITTED, CLEAR):
        sheet.hint(hint)
        y = emfplus_text(sheet, plan, y) + 4
    return picture(sheet)


SANS = "Liberation Sans"
# Of other letters, single samples are not as Windows has them yet. That is so without accents, too.
GRAY_LETTERS = (12, "ÀÉÎÕÜÇÅàéîõ"), (16, "üçåñýšÀÉ")
CLEAR_LETTERS = (9, "ÀÉÎÕÅàéîõüåñ"), (18, "ÉÕÜÇàé"), (18, "üçåýš"), (27, "ÀÉÎÕ"), (27, "éõüñ")


# The transforms in whose ClearType text samples are not as Windows has them yet.
NEARLY = 1, 2, 3, 4, 13


def spread(plan, y):
    """(em, x, baseline, letter), each letter as far from the one before as the em is wide, and where the rows end."""
    placed = []
    for em, letters in plan:
        y += em * 5 // 4
        placed += [(em, 1 + i * (em - em // 9), y - em // 4, letter) for i, letter in enumerate(letters)]
    return placed, y


def letters():
    records, y = [], 0
    for quality, plan in ((ANTIALIASED, GRAY_LETTERS), (CLEARTYPE, CLEAR_LETTERS)):
        placed, y = spread(plan, y)
        slots = {em: quality * 10 + i for i, em in enumerate(sorted({em for em, _ in plan}))}
        for em, slot in slots.items():
            logfont = LogFont(
                height=-em, weight=400, quality=quality, face_name=SANS.encode("utf-16-le").ljust(64, b"\0")
            )
            extension = bytes(256) + struct.pack("<II", 0x08007664, 0)
            records.append(variable.ExtCreateFontIndirectW(slot, logfont, extension))
        for em, x, baseline, letter in placed:
            records.append(fixed.SelectObject(slots[em]))
            records.append(ext_text_w(None, x, baseline, letter, mode=1, scales=EQUAL))
    return ink(*records)


def emfplus_letters():
    sheet, y = Sheet(GRAY_FITTED), 0
    for hint, plan in (
        (GRAY_FITTED, ((9, "ÀÉÎÕÜÇÅàéîõüçåñý"), (14, "ÀÉÎÕÜÇÅàéî"), (22, "õüçåñý"))),
        (CLEAR, ((9, "ÀÉÎÕÜÇÅàéîõüçåñý"), (14, "õüçåñýšÀÉÎ"), (22, "ÀÉÎÕÜÇ"))),
    ):
        sheet.hint(hint)
        placed, y = spread(plan, y)
        for em, x, baseline, letter in placed:
            sheet.text(letter, (x, baseline), float(em), family=SANS)
    return picture(sheet)


def emfplus_turned(hint, without=()):
    sheet = Sheet(hint)
    for i, matrix in enumerate(MATRICES):
        if i in without:
            continue
        sheet.text("éÎ", (16 + 32 * (i % 4), 18 + 32 * (i // 4)), 12.0, matrix=matrix, family=SANS)
    return picture(sheet)


def cases():
    for name, records in (
        ("bilevel", bilevel()),
        ("smoothed", smoothed()),
        ("native", native()),
        ("cleartype", cleartype()),
        ("loose", loose()),
        ("unfitted", unfitted()),
        ("letters", letters()),
    ):
        yield f"emf-accents-{name}", Metafile.build(records, frame=(0, 0, 3200, 3200), device=SQUARE)
    yield "emfplus-accents-bilevel", emfplus()
    yield "emfplus-accents-smoothed", emfplus_smoothed()
    yield "emfplus-accents-letters", emfplus_letters()
    yield "emfplus-accents-turned", emfplus_turned(GRAY_FITTED)
    yield "emfplus-accents-turned-cleartype", emfplus_turned(CLEAR, NEARLY)
