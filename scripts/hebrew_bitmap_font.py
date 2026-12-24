"""Build two fonts with all Hebrew letters and points of the Windows code page.

``test/fonts/hebrew-raster.fon`` has one strike of 24 pixels, and
``test/fonts/hebrew-vector.fon`` strokes. Letters are corners at the lower left
of their cells, points corners at the upper left, all of different sizes, so
that pixels show which one was drawn and where. In the raster font most points
are narrower than the letters. In the vector font many are wider, and some
widths come to half a pixel at small sizes.

The geometry is original and dedicated to the public domain under CC0 1.0.
"""

from bidi_font import FONTS, HEBREW, _script

RASTER, VECTOR = "Pillow WMF Hebrew Raster", "Pillow WMF Hebrew Vector"
LETTERS = range(0xE0, 0xFB)
# Without those that the code page lacks, and maqaf and paseq, which are no points.
POINTS = [code for code in range(0xC0, 0xD3) if code not in (0xCA, 0xCE, 0xD0)]
OTHERS = {0x20: 4, 0x41: 9, 0x31: 7}


def glyph_widths(point_width):
    """The width of each character's cell in pixels."""
    widths = {code: 5 + at * 5 % 9 for at, code in enumerate(LETTERS)}
    return widths | {code: point_width(at) for at, code in enumerate(POINTS)} | OTHERS


def raster_bytes():
    raster, height = _script("raster_font.py"), 24
    glyphs = dict.fromkeys(range(0x20, 0x100), raster["glyph_rows"](6, height, {(x, 22) for x in range(6)}))
    for at, (code, width) in enumerate(glyph_widths(lambda at: 1 + at * 3 % 6).items()):
        ink = {(x, 1 + at % 6) for x in range(width)} | {(0, y) for y in range(1, 2 + at % 6)}
        if code not in POINTS:
            ink = {(0, y) for y in range(8 + at % 7, 20)} | {(x, 19) for x in range(width - 1)}
        glyphs[code] = raster["glyph_rows"](width, height, ink if code != 0x20 else set())
    font = raster["fnt_bytes"](glyphs, face=RASTER, ascent=20, internal_leading=3, charset=HEBREW, last=0xFF)
    return raster["fon_bytes"]([font], module="HebrewRaster")


def vector_bytes():
    vector = _script("vector_font.py")
    make = vector["vector_fnt_bytes"]
    glyphs = make.__globals__["GLYPHS"]
    for at, (code, width) in enumerate(glyph_widths(lambda at: 12 - at * 5 % 11).items()):
        wide = 3 * width - at % 2
        stroke = (0, 9 - at % 6), (0, 3 + at % 6), (max(1, wide - 2), 3 + at % 6)
        if code not in POINTS:
            stroke = (1, 14 + at % 9), (1, 32), (max(2, wide - 3), 32)
        glyphs[code] = wide, (stroke,) if code != 0x20 else ()
    font = make(face=VECTOR, charset=HEBREW, padding=bytes((0x80, 0, 0)) * 3, empty=b"")
    return vector["fon_bytes"]([font], module="HebrewVector", description=vector["DESCRIPTION"] % VECTOR.encode())


FILES = {"hebrew-raster.fon": raster_bytes, "hebrew-vector.fon": vector_bytes}


if __name__ == "__main__":
    for name, build in FILES.items():
        (FONTS / name).write_bytes(build())
