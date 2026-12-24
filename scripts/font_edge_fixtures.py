"""EMF fixtures in raster and vector faces, and the font modules they need.

``python scripts/font_edge_fixtures.py`` writes ``test/fonts/edges.fon``
(raster strikes that mix scales, aspects and equal cells, and an OEM face
whose glyphs show their byte codes), ``test/fonts/defaults.fon`` (raster
faces whose default character is inside, just past and far past their range),
``test/fonts/vector.fon`` (several vector
fonts of one face) and ``test/fonts/narrow.fon`` (a vector font without an
average width). Their geometry is that of ``raster_font.py`` and
``vector_font.py``.
"""

import struct
import sys
from pathlib import Path

# Generators run by path; the scripts beside this one are imported by name.
if str(Path(__file__).parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).parent))

from emf_drawing import Drawing
from emf_feature_fixtures import ext_text_a, ext_text_w
from font_edge_cases import CODE_HEIGHT, code_font, strike
from raster_font import DEFAULT_FAMILIES, FAMILY, STRIKES, default_fnt, fon_bytes
from vector_font import DESCRIPTION, LOADABLE, vector_fnt_bytes

from pillow_wmf.emf import fixed, variable
from pillow_wmf.emf.objects import LogFont

FONTS = Path(__file__).resolve().parents[1] / "test/fonts"
UNEVEN, ASPECT = "Pillow WMF Raster Uneven", "Pillow WMF Raster Aspect"
EQUAL, OEM = "Pillow WMF Raster Equal", "Pillow WMF Raster OEM"
SEVERAL, NARROW = "Pillow WMF Several", "Pillow WMF Vector Narrow"
ETO_RTLREADING, ETO_PDY = 0x80, 0x2000
TA_RIGHT, TA_CENTER = 2, 6
DEFAULTS = [DEFAULT_FAMILIES[name] for name in ("default-inside.fon", "default-past.fon", "default-outside.fon")]


def font_modules():
    raster = [strike(UNEVEN, height, height - 1, 0) for height in (8, 22)]
    raster += [strike(ASPECT, *metrics, resolution=72, horizontal_resolution=96) for metrics in STRIKES]
    raster += [strike(EQUAL, 14, 12, 4), strike(EQUAL, 14, 11, 2), code_font(OEM, 255)]
    vector = [
        vector_fnt_bytes(face=SEVERAL, **LOADABLE),
        vector_fnt_bytes(face=SEVERAL, special=False, **LOADABLE),
        vector_fnt_bytes(face=SEVERAL, fixed=True),
    ]
    narrow = vector_fnt_bytes(face=NARROW, average=0, **LOADABLE)
    return {
        "edges.fon": fon_bytes(raster, module="Pillow WMF Edges"),
        "defaults.fon": fon_bytes([default_fnt(*font) for font in DEFAULTS], module="Pillow WMF Defaults"),
        # GDI loads no module whose vector fonts have different names.
        "vector.fon": fon_bytes(vector, module=SEVERAL, description=DESCRIPTION % SEVERAL.encode()),
        "narrow.fon": fon_bytes([narrow], module=NARROW, description=DESCRIPTION % NARROW.encode()),
    }


def font(d, face, height, **fields):
    encoded = face.encode("utf-16-le").ljust(64, b"\0")
    logfont = LogFont(height=height, face_name=encoded, **{"weight": 400} | fields)
    d.select(
        lambda slot: variable.ExtCreateFontIndirectW(slot, logfont, bytes(256) + struct.pack("<II", 0x08007664, 0))
    )


def opaque(d):
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetBkMode(2))


def strikes(d):
    """Strikes chosen and scaled by the mapper's costs."""
    opaque(d)
    rows = (
        (4, 2, UNEVEN, 14, {}, "AB|B"),
        (60, 2, UNEVEN, 40, {}, "B"),
        (4, 20, ASPECT, 28, {}, "AB"),
        (60, 50, ASPECT, 14, {"width": 12}, "AB|"),
        (4, 52, EQUAL, 14, {}, "AB|"),
        (4, 70, FAMILY, 14, {"width": 9}, "AB|"),
        (4, 90, FAMILY, 30, {"width": 40}, "B"),
        (60, 80, UNEVEN, -17, {}, "AB"),
    )
    for x, y, face, height, fields, string in rows:
        font(d, face, height, **fields)
        d.add(ext_text_w(d, x, y, string))


def tall(d):
    """A strike scaled six times down and less than that across, as its requested width asks."""
    opaque(d)
    font(d, FAMILY, 114, width=12)
    d.add(ext_text_w(d, 4, 6, "AB|A"))


def oem(d):
    """Bytes, characters and glyph indices reaching an OEM raster font."""
    opaque(d)
    for row, charset in enumerate((255, 1)):
        font(d, OEM, CODE_HEIGHT, charset=charset)
        d.add(ext_text_a(d, 4, 4 + 60 * row, bytes((0x41, 0xB0, 0xC4, 0xDB, 0xE1, 0xFE))))
        d.add(ext_text_w(d, 4, 20 + 60 * row, "A\xc4─€\xfe"))
        d.add(ext_text_w(d, 4, 36 + 60 * row, "\x41\xc4\x81Ā", options=0x10))


def defaults(d):
    """Characters and a glyph index that raster faces lack, by their default characters inside, past and far past their range."""
    opaque(d)
    for row, (face, *_) in enumerate(DEFAULTS):
        y = 4 + 42 * row
        font(d, face, 14)
        d.add(ext_text_w(d, 4, y, "A\u2026B"))
        d.add(ext_text_w(d, 64, y, "A\xc0B"))
        d.add(ext_text_a(d, 4, y + 20, b"A\x85B"))
        d.add(ext_text_w(d, 64, y + 20, "A\u01b0B", options=0x10))


def paired(d):
    """Paired advances in a raster face turned by quarters about the picture's centre."""
    opaque(d)
    font(d, FAMILY, 14)
    turns = ((1, 0, 0, 1), (0, 1, -1, 0), (-1, 0, 0, -1), (0, -1, 1, 0))
    for m11, m12, m21, m22 in turns:
        x = 64 - 64 * m11 - 64 * m21
        y = 64 - 64 * m12 - 64 * m22
        d.add(fixed.SetWorldTransform(*(float(value) for value in (m11, m12, m21, m22, x, y))))
        d.add(ext_text_w(d, 74, 60, "AB|B", options=ETO_PDY, advances=(12, 3, 10, -4, 6, 0, 9, 5), mode=2))


def vectors(d):
    """Vector fonts of one name, and one whose requested width has no average width to scale."""
    opaque(d)
    font(d, SEVERAL, 24)
    d.add(ext_text_w(d, 4, 2, "ABCW"))
    font(d, SEVERAL, 24, pitch_and_family=0x31)
    d.add(ext_text_w(d, 4, 32, "ABCW"))
    font(d, NARROW, 24)
    d.add(ext_text_w(d, 4, 62, "AB|"))
    font(d, NARROW, 24, width=9)
    d.add(ext_text_w(d, 4, 92, "AB|"))


def parts(d):
    """Vector runs read in parts, turned apart from their escapement, with advances that come to nothing or less."""
    opaque(d)
    font(d, SEVERAL, 20, escapement=300)
    runs = (
        (30, 40, 0, (14, 14, -28, 8, 16, -24)),
        (90, 50, TA_CENTER, (-10, -12, -8, -6, -14, -6)),
        (60, 100, TA_RIGHT, (-10, -12, 8, 6, -14, -6)),
    )
    for x, y, alignment, advances in runs:
        d.add(fixed.SetTextAlign(alignment))
        d.add(ext_text_w(d, x, y, "AB! C|", options=ETO_RTLREADING, advances=advances))


def cases():
    for draw in (strikes, tall, oem, defaults, paired, vectors, parts):
        d = Drawing(128)
        draw(d)
        yield f"emf-font-{draw.__name__}", d.metafile()


if __name__ == "__main__":
    for name, data in font_modules().items():
        (FONTS / name).write_bytes(data)
