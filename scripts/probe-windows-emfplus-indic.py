"""Ask GDI+ which glyphs it makes of texts in the scripts of India, and GDI of the same.

The font has a glyph for each character of the nine blocks whose only ink is a column of pixels, the bits of the
glyph's number over a foot, so that a picture of a text tells its glyphs and their order. ``texts.json`` has the names
of the glyphs by number and the texts of each script, and ``plus-TAG-N.png`` and ``gdi-TAG-N.png`` have them drawn by
DrawString and ExtTextOutW, one to a cell. ``driver-TAG-N.png`` has driver strings of single characters and pairs.

Windows shapes these scripts only in a font that has another layout table beside GSUB: without one (run 51571407117)
DrawString left every character its glyph, and GDI took another font. So this one has GDEF, and GPOS with a rule that
no text meets.
"""

import argparse
import ctypes
import json
import random
import sys
import traceback
import unicodedata
from contextlib import contextmanager
from ctypes import wintypes
from itertools import product
from pathlib import Path

import emfplus_fonts
import windows_wmf_render as native
from kerning_font import font_bytes
from PIL import Image

FAMILY = "Pillow WMF Indic Numbers"
SCRIPTS = {
    "dev2": 0x900,
    "bng2": 0x980,
    "gur2": 0xA00,
    "gjr2": 0xA80,
    "ory2": 0xB00,
    "tml2": 0xB80,
    "tel2": 0xC00,
    "knd2": 0xC80,
    "mlm2": 0xD00,
}
OTHERS = "A3-\xa0\u0301\u034f\u200b\u200c\u200d\u2060\u25cc"
# Vowel signs before the consonant, and of two parts.
BEFORE = dict(zip(SCRIPTS, "\u093f\u09bf\u0a3f\u0abf\u0b47\u0bc6\u0c3f\u0cbf\u0d46", strict=True))
SPLIT = dict(zip(SCRIPTS, "\u094b\u09cb\u0a4b\u0acb\u0b4b\u0bca\u0c48\u0cca\u0d4a", strict=True))
EM, UNIT, BITS, FOOT = 20, 50, 10, 1  # Pixels, units of the font in one, and pixels of a glyph's column.
CELL, ROWS, COLUMNS = (72, 16), 128, 28
PAGE = CELL[0] * COLUMNS, CELL[1] * ROWS + 16
KA, YA, RA, SSA, NUKTA, VIRAMA = 0x15, 0x2F, 0x30, 0x37, 0x3C, 0x4D

# Where each character x stands: with ka, ra, virama, nukta, a sign s above, a vowel sign a after and one i before the
# consonant, a joiner J and a non-joiner j.
CONTEXTS = (
    "x kx xk kax kix xa xi kxa kvx kvxv kxv kxvk xvk xJ xj kxJ kxj kaxJ kaxj kJx kjx kvJx kvjx rvx xx kxx xn sx ksx kxs"
    " xki"
)


def assigned(start):
    return [chr(code) for code in range(start, start + 0x80) if unicodedata.category(chr(code)) != "Cn"]


def font():
    """The glyphs of the font, whose places are their numbers, and its features."""
    glyphs = {".notdef": None, "space": 0x20}
    glyphs |= {f"u{ord(character):04X}": ord(character) for character in OTHERS}
    rules = {}
    for tag, start in SCRIPTS.items():
        glyphs |= {f"u{ord(character):04X}": ord(character) for character in assigned(start)}
        ka, ya, ra, ssa, nukta, virama = (f"u{start + place:04X}" for place in (KA, YA, RA, SSA, NUKTA, VIRAMA))
        wanted = [
            ("nukt", (ka, nukta), "nukta"),
            ("akhn", (ka, virama, ssa), "k_ssa"),
            ("rphf", (ra, virama), "reph"),
            ("half", (ka, virama), "half"),
            ("half", (ya, virama), "ya.half"),
            ("pref" if tag == "mlm2" else "blwf", (virama, ra), "below"),
            ("pstf", (virama, ya), "post"),
            ("haln", (ka, virama), "halant"),
        ]
        for feature, parts, name in wanted:
            if all(part in glyphs for part in parts):
                glyphs[f"{tag}.{name}"] = None
                rules.setdefault(feature, []).append(f"script {tag}; sub {' '.join(parts)} by {tag}.{name};")
    features = "".join(f"languagesystem {tag} dflt;\n" for tag in ("DFLT", *SCRIPTS))
    features += "".join(f"feature {name} {{ {' '.join(found)} }} {name};\n" for name, found in rules.items())
    features += "feature kern { pos u0041 u0041 0; } kern;\n"
    bases = " ".join(name for name in glyphs if name not in (".notdef", "space"))
    features += f"table GDEF {{ GlyphClassDef [{bases}], , , ; }} GDEF;\n"
    return glyphs, features


def numbered_font_bytes():
    """The font. Its glyphs have an ink of several boxes, which those of ``font_bytes`` don't."""
    from io import BytesIO

    from fontTools.pens.ttGlyphPen import TTGlyphPen
    from fontTools.ttLib import TTFont

    glyphs, features = font()
    assert len(glyphs) < 1 << BITS
    boxes = {name: (code, 3 * UNIT, (0, 0, UNIT, UNIT)) for name, code in glyphs.items()}
    boxes["space"] = 0x20, 3 * UNIT, None
    ranges = sum(1 << bit for bit in (0, *range(15, 24)))
    result = TTFont(BytesIO(font_bytes(FAMILY, boxes, features, unicode=ranges, pages=1)))
    for number, name in enumerate(glyphs):
        if name == "space":
            continue
        pen = TTGlyphPen(None)
        for bottom in (0, *(bit + FOOT for bit in range(BITS) if number >> bit & 1)):
            corners = (0, bottom), (0, bottom + 1), (1, bottom + 1), (1, bottom)
            pen.moveTo((corners[0][0] * UNIT, corners[0][1] * UNIT))
            for x, y in corners[1:]:
                pen.lineTo((x * UNIT, y * UNIT))
            pen.closePath()
        result["glyf"][name] = pen.glyph()
    stream = BytesIO()
    result.save(stream)
    return stream.getvalue()


def texts(tag):
    """Every character in some contexts, all texts of up to three of an alphabet, and longer ones at random."""
    start = SCRIPTS[tag]
    letters = assigned(start)
    ka, ya, ra, ssa, nukta, virama = (chr(start + place) for place in (KA, YA, RA, SSA, NUKTA, VIRAMA))
    aa, before = chr(start + 0x3E), BEFORE[tag]
    names = {"k": ka, "a": aa, "i": before, "v": virama, "J": "\u200d", "j": "\u200c", "r": ra}
    names |= {"n": nukta, "s": chr(start + 2)}
    found = {}
    for character in (*letters, *OTHERS, "\u0964"):
        signs = names | {"x": character}
        found.update(dict.fromkeys("".join(map(signs.get, context)) for context in CONTEXTS.split()))
    places = 0x05, 0x02, 0x03, 0x41, 0x47, 0x3D, 0x66
    alphabet = [ka, virama, ra, ya, ssa, nukta, aa, before, SPLIT[tag], *(chr(start + place) for place in places)]
    alphabet = [character for character in dict.fromkeys(alphabet) if character in letters] + ["\u200c", "\u200d"]
    for length in (2, 3):
        found.update(dict.fromkeys(map("".join, product(alphabet, repeat=length))))
    chance = random.Random(533)
    weights = [5, 7, *(3 for _ in alphabet[2:])]
    for _ in range(1500):
        found["".join(chance.choices(alphabet, weights, k=chance.randint(4, 7)))] = None
    missing = {name for name in names.values() if ord(name) >= 0x900} - set(letters)
    return [text for text in found if not missing.intersection(text)]


def pages(count):
    size = ROWS * COLUMNS
    for first in range(0, count, size):
        places = ((4 + at % COLUMNS * CELL[0], at // COLUMNS * CELL[1]) for at in range(size))
        yield first // size, list(zip(range(first, min(first + size, count)), places, strict=False))


def save(image, path):
    image.convert("L").point(lambda value: 255 * (value > 127)).convert("1").save(path, optimize=True)


def surface_image(bits):
    return Image.frombuffer("RGB", PAGE, ctypes.string_at(bits, PAGE[0] * PAGE[1] * 4), "raw", "BGRX", 0, 1)


HANDLE, REAL = native.HANDLE, ctypes.c_float


class Rect(ctypes.Structure):
    _fields_ = [(name, REAL) for name in ("x", "y", "width", "height")]


class Point(ctypes.Structure):
    _fields_ = [(name, REAL) for name in ("x", "y")]


API = {
    "GdipCreateFont": (HANDLE, REAL, ctypes.c_int, ctypes.c_int, native.HANDLE_OUT),
    "GdipDeleteFont": (HANDLE,),
    "GdipCreateSolidFill": (ctypes.c_uint, native.HANDLE_OUT),
    "GdipDeleteBrush": (HANDLE,),
    "GdipSetTextRenderingHint": (HANDLE, ctypes.c_int),
    "GdipStringFormatGetGenericTypographic": (native.HANDLE_OUT,),
    "GdipCloneStringFormat": (HANDLE, native.HANDLE_OUT),
    "GdipDeleteStringFormat": (HANDLE,),
    "GdipSetStringFormatFlags": (HANDLE, ctypes.c_int),
    "GdipDrawString": (HANDLE, ctypes.c_wchar_p, ctypes.c_int, HANDLE, ctypes.POINTER(Rect), HANDLE, HANDLE),
    "GdipDrawDriverString": (
        HANDLE, ctypes.c_wchar_p, ctypes.c_int, HANDLE, HANDLE, ctypes.POINTER(Point), ctypes.c_int, HANDLE,
    ),
    "GdipFlush": (HANDLE, ctypes.c_int),
}  # fmt: skip
NO_FALLBACK_WRAP_CLIP = 0x400 | 0x1000 | 0x4000
GRID_FITTED = 1
CMAP_LOOKUP_REALIZED = 1 | 4


# The flags of the format, None for those that it has, and whether GDI+ draws on a device context or on a bitmap.
SETUPS = tuple(product((NO_FALLBACK_WRAP_CLIP, None), (True, False)))


@contextmanager
def drawing(gdiplus, graphics, flags):
    """What draws a string at a place with GDI+, and what a driver string."""
    typographic = HANDLE()
    gdiplus("GdipStringFormatGetGenericTypographic", ctypes.byref(typographic))
    with (
        gdiplus.created("GdipCreateFontFamilyFromName", FAMILY, None, delete="GdipDeleteFontFamily") as family,
        gdiplus.created("GdipCreateFont", family, EM, 0, 2, delete="GdipDeleteFont") as font,
        gdiplus.created("GdipCreateSolidFill", 0xFF000000, delete="GdipDeleteBrush") as brush,
        gdiplus.created("GdipCloneStringFormat", typographic, delete="GdipDeleteStringFormat") as layout,
    ):
        if flags is not None:
            gdiplus("GdipSetStringFormatFlags", layout, flags)
        gdiplus("GdipSetTextRenderingHint", graphics, GRID_FITTED)

        def string(text, x, y):
            rect = Rect(x, y, 0, 0)
            gdiplus("GdipDrawString", graphics, text, len(text), font, ctypes.byref(rect), layout, brush)

        def driver(text, x, y):
            at = Point(x, y + 12)
            count = len(text)
            gdiplus(
                "GdipDrawDriverString",
                graphics, text, count, font, brush, ctypes.byref(at), CMAP_LOOKUP_REALIZED, None,
            )  # fmt: skip

        yield {"plus": string, "driver": driver}


def drawn_page(gdiplus, name, rows, cells, setup):
    """A page of texts, and the status of those that GDI+ fails to draw."""
    flags, on_context = setup
    failed = {}

    def draw(graphics):
        with drawing(gdiplus, graphics, flags) as draws:
            for at, (x, y) in cells:
                try:
                    draws[name](rows[at], x, y)
                except native.GdiplusError as error:
                    failed[at] = error.status

    if on_context:
        return native.gdiplus_render_window(gdiplus, *PAGE, draw), failed
    return native.gdiplus_render(gdiplus, *PAGE, draw), failed


def working_setup(gdiplus):
    """The first setup that draws letters without marks, and what the others do."""
    controls = ["A", "A3", *(chr(start + KA) for start in SCRIPTS.values())]
    results = {}
    for setup in SETUPS:
        image, failed = drawn_page(gdiplus, "plus", controls, next(pages(len(controls)))[1], setup)
        results[setup] = len(failed) + (image.convert("L").getextrema()[0] > 127) * len(controls)
        print(f"setup {setup}: failed {failed}, ink {image.convert('L').getextrema()}", flush=True)
    return min(SETUPS, key=results.get)


def clear(bits):
    ctypes.memset(bits, 255, PAGE[0] * PAGE[1] * 4)


def drawn_by_gdiplus(output, asked):
    failures = {}
    with native.gdiplus_session(api=API) as gdiplus:
        native.check_gdiplus_family(gdiplus, FAMILY)
        setup = working_setup(gdiplus)
        for tag, found in asked.items():
            ka = chr(SCRIPTS[tag] + KA)
            singles = [text for text in found if len(text) == 1 or (len(text) == 2 and text[0] == ka)]
            for name, rows in (("plus", found), ("driver", singles)):
                failed = failures[f"{name}-{tag}"] = {}
                for number, cells in pages(len(rows)):
                    image, statuses = drawn_page(gdiplus, name, rows, cells, setup)
                    failed |= statuses
                    save(image, output / f"{name}-{tag}-{number}.png")
                print(f"{name} {tag}: {len(rows)} texts, {len(failed)} failed", flush=True)
                (output / "failures.json").write_text(json.dumps(failures))


def drawn_by_gdi(output, asked):
    ptr, integer, text_type = ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p
    with native.reference_surface(*PAGE) as (gdi, dc, bits):
        create = native.bind(gdi, "CreateFontW", ptr, *(integer,) * 5, *(wintypes.DWORD,) * 8, text_type)
        select, delete = native.bind(gdi, "SelectObject", ptr, ptr, ptr), native.bind(gdi, "DeleteObject", integer, ptr)
        face = native.bind(gdi, "GetTextFaceW", integer, ptr, integer, text_type)
        out = native.bind(gdi, "ExtTextOutW", integer, ptr, integer, integer, integer, ptr, text_type, integer, ptr)
        native.bind(gdi, "SetBkMode", integer, ptr, integer)(dc, 1)
        handle = native.check(create(-EM, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 3, 0, FAMILY), "CreateFontW")
        previous = select(dc, handle)
        try:
            name = ctypes.create_unicode_buffer(64)
            face(dc, 64, name)
            if name.value != FAMILY:
                raise RuntimeError(f"Windows takes {name.value!r} for {FAMILY!r}")
            for tag, found in asked.items():
                for number, cells in pages(len(found)):
                    clear(bits)
                    for at, (x, y) in cells:
                        native.check(out(dc, x, y, 0, None, found[at], len(found[at]), None), "ExtTextOutW")
                    save(surface_image(bits), output / f"gdi-{tag}-{number}.png")
                print(f"gdi {tag}: {len(found)} texts", flush=True)
        finally:
            select(dc, previous)
            delete(handle)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    path = output / "indic-numbers.ttf"
    path.write_bytes(numbered_font_bytes())
    asked = {tag: texts(tag) for tag in SCRIPTS}
    (output / "texts.json").write_text(json.dumps({"glyphs": list(font()[0]), "texts": asked}))
    print(f"versions {native.module_versions(('gdiplus.dll', 'DWrite.dll', 'gdi32.dll', 'gdi32full.dll'))}")
    complete = True
    # As the references are drawn, with the font for GDI too.
    with emfplus_fonts.installed_fonts([path]), native.private_fonts([path]):
        for draw in (drawn_by_gdiplus, drawn_by_gdi):
            try:
                draw(output, asked)
            except Exception:
                traceback.print_exc(file=sys.stdout)
                complete = False
    return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main())
