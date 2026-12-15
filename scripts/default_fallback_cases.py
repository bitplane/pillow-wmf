"""Controlled faces whose default character is printable, and the runs that use it.

Each raster face holds one 14 pixel strike of barcode glyphs (see
``raster_font.barcode_glyphs``) from 0x20 to 0x7F; the vector face is the
loadable controlled one. They differ in charset, kind and which character is
the default. ``modules`` builds them; ``faces`` says, by module, the family,
the charset requested, the default character and the cell height requested.
"""

from raster_font import barcode_glyphs, fnt_bytes, fon_bytes
from vector_font import DESCRIPTION, LOADABLE, vector_fnt_bytes

FIRST, LAST = 0x20, 0x7F
# Module -> (family, charset, default character, kind).
FACES = {
    "fallback-anchor.fon": ("Pillow WMF Fallback Anchor", 0, "A", "raster"),
    "fallback-spacer.fon": ("Pillow WMF Fallback Spacer", 0, " ", "raster"),
    "fallback-bar.fon": ("Pillow WMF Fallback Bar", 0, "|", "raster"),
    "fallback-oem.fon": ("Pillow WMF Fallback OEM", 255, "A", "raster"),
    "fallback-symbol.fon": ("Pillow WMF Fallback Symbol", 2, "A", "raster"),
    "fallback-vector.fon": ("Pillow WMF Fallback Vector", 0, "A", "vector"),
}
VECTOR_FIRST = 0x20


def raster_fnt(family, charset, default):
    return fnt_bytes(
        barcode_glyphs(FIRST, LAST),
        face=family,
        ascent=11,
        internal_leading=2,
        charset=charset,
        first=FIRST,
        last=LAST,
        default=ord(default),
        break_char=0x20,
    )


def vector_fnt(family, charset, default):
    font = bytearray(vector_fnt_bytes(face=family, charset=charset, unique=True, **LOADABLE))
    font[97] = ord(default) - VECTOR_FIRST  # dfDefaultChar
    return bytes(font)


def modules():
    """Module file name -> bytes, one face each."""
    result = {}
    for name, (family, charset, default, kind) in FACES.items():
        if kind == "raster":
            result[name] = fon_bytes([raster_fnt(family, charset, default)], module=family)
        else:
            font = vector_fnt(family, charset, default)
            result[name] = fon_bytes([font], module=family, description=DESCRIPTION % family.encode())
    return result


def requests(kind):
    """Name -> LOGFONT fields beyond the face and charset; the first is the plain request."""
    if kind == "vector":
        return {"cell-40": {"height": 40}, "cell-20": {"height": 20}}
    return {
        "cell-14": {"height": 14},
        "cell-28": {"height": 28},
        "cell-28-proof": {"height": 28, "quality": 2},
        "cell-14-nonantialiased": {"height": 14, "quality": 3},
        "cell-14-cleartype": {"height": 14, "quality": 5},
    }


def texts(default):
    """Name -> run: the default character inside, alone, beside spaces and a control, and
    characters the face has no code for (A-macron) or a code past its glyphs for (the ellipsis)."""
    return {
        "inside": f"B{default}B",
        "alone": default,
        "spaced": f"B{default} B{default}",
        "control": f"B{default}\x01B",
        "macron": "BĀB",
        "ellipsis": "B…B",
    }
