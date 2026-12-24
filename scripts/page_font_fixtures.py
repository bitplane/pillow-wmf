"""Text in pages out of a print spool file, played by themselves, whose comments have other fonts for its families.

Windows draws it in the fonts that are installed. Each row is in a family of the test fonts, for which the page
brings the letters of ``accent.ttf`` or of a Type 1 font, in one kind of the records that spool files have.
"""

import struct
from io import BytesIO

import type1_font
from accent_font import FONT_PATH
from composite_fixtures import SQUARE
from emf_feature_fixtures import TEXT_FACE, ext_text_w
from emfplus_fixtures import picture
from emfplus_text_fixtures import Sheet
from fontTools.ttLib import TTFont
from upright_cell_fixtures import DEVICE_FACE, ENCODING_FACE, font

from pillow_wmf.emf import Metafile, fixed
from pillow_wmf.emf.variable import Comment

ENGINE_FONT, TYPE1_FONT, SUBSET_FONT = 2, 4, 7
TRANSPARENT = 1


def called(family):
    with TTFont(FONT_PATH, recalcTimestamp=False) as face:
        for number, name in ((1, family), (3, family), (4, family), (6, family.replace(" ", ""))):
            face["name"].setName(name, number, 3, 1, 0x409)
        stream = BytesIO()
        face.save(stream)
    return stream.getvalue()


def comment(kind, data):
    data += bytes(-len(data) % 4)
    return Comment(struct.pack("<I", 0) + b"FNOT" + struct.pack("<2I", kind, len(data)) + data)


def fonts():
    """A comment for each family: a whole font, one of some letters, and a Type 1 font with its metrics."""
    whole = called(TEXT_FACE)
    outlines, metrics = type1_font.font_bytes(), type1_font.metrics_bytes(DEVICE_FACE)
    ends = struct.pack("<4I", 0, 2, len(outlines), len(outlines) + len(metrics))
    return (
        comment(ENGINE_FONT, struct.pack("<3I", 0, 1, len(whole)) + bytes(4) + whole),
        comment(SUBSET_FONT, bytes(range(1, 9)) + called(ENCODING_FACE)),
        comment(TYPE1_FONT, ends + outlines + metrics),
    )


def rows(top, em):
    records = [fixed.SetBkMode(TRANSPARENT)]
    for row, face in enumerate((TEXT_FACE, ENCODING_FACE, DEVICE_FACE)):
        records += *font(row + 1, face, em), ext_text_w(None, 4, top + (em + 6) * row, "AB BA")
    return records


def cases():
    yield "emf-page-fonts", Metafile.build((*fonts(), *rows(4, 32)), frame=(0, 0, 3200, 3200), device=SQUARE)
    sheet = Sheet()
    sheet.gdi(*fonts())
    sheet.get_dc(*rows(2, 20))
    sheet.text("AB BA", (4, 114), 32.0)
    yield "emfplus-page-fonts", picture(sheet)
