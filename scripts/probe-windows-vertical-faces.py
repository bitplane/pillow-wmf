"""Ask which characters the vertical faces of fonts, whose names begin with an @, lay on their side, and where.

A font of ours has a glyph for every character of the Basic Multilingual Plane, 1000 units wide and 500 high, so the
widths of the vertical face tell which are on their side. It is made for many sets of code pages. ``turned.json.gz``
has the answers by the character set asked for, also by the numbers of glyphs and by what is drawn, then the characters
that each code page has in two bytes. ``cells.zip`` has opaque text in fonts of ours in three colors, as ``cells``
lists it, and ``metrics.json.gz`` the metrics of the same glyphs at an em of 1000 and 2000 pixels. ``faces.json.gz``
has the faces that names with an @ give, and ``advances.json.gz`` the widths of glyphs in regular and simulated bold.

``slants.json.gz`` has the outlines of glyphs in simulated italic of fonts with PostScript outlines that differ in one
thing each from a plain one for Latin 1, and ``slants.zip`` how some of them are drawn.
"""

import argparse
import ctypes
import gzip
import json
import struct
import tempfile
import time
import zipfile
from contextlib import contextmanager
from ctypes import wintypes
from io import BytesIO
from itertools import combinations
from pathlib import Path

import cff_font
import kerning_font
import vertical_font
from PIL import Image
from windows_wmf_render import bind, private_fonts, reference_surface

ROOT = Path(__file__).resolve().parents[1]
LATIN, JAPANESE, CHINESE, KOREAN, TAIWANESE, JOHAB = (1 << bit for bit in (0, 17, 18, 19, 20, 21))
EAST = JAPANESE, CHINESE, KOREAN, TAIWANESE
CHARSETS = 1, 0, 128, 129, 130, 134, 136
CODEPAGES = 932, 936, 949, 950, 1361
WIDE, HIGH = 1000, 500
# The em for asking widths, and those of the glyphs there.
EM, LEVEL, SIDEWAYS = 100, 100, 50
# Characters beyond the plane whose glyphs follow the others.
BEYOND = 0x10000, 0x1B000, 0x1D400, 0x1F100, 0x1F200, 0x1F300, 0x1F600, 0x20000, 0x20B9F, 0x2A700, 0x30000
GLYPH_COUNT = 0x10000 - 0x800 + len(BEYOND)
NAME = "Pillow WMF Turned"


def glyph_number(code):
    """The glyph of a character of the plane, after .notdef; None for surrogates and the last one."""
    if code < 0xD800:
        return code + 1
    return code + 1 - 0x800 if 0xE000 <= code < 0xFFFF else None


def character_fonts():
    """The bits of code pages and of blocks of each font for the characters."""
    subsets = [sum(pages) for count in range(1, 5) for pages in combinations(EAST, count)]
    blocks = 0b11 | 1 << 9 | 1 << 31
    fonts = [(pages, blocks) for pages in subsets]
    fonts += [(LATIN | pages, blocks) for pages in (*EAST, sum(EAST))]
    # Another code page before those of East Asia, or after them.
    fonts += [(1 << bit | JAPANESE, blocks) for bit in (1, 2, 7, 8, 16, 21, 29, 30, 31)]
    fonts += [(JOHAB | pages, blocks) for pages in (0, KOREAN, CHINESE)]
    # All blocks of East Asia.
    fonts += [(pages, blocks | 0x3FF << 48 | 1 << 59) for pages in (LATIN | KOREAN, KOREAN)]
    return fonts


def character_font_bytes(fonts):
    """The fonts for the characters, which differ in their names and bits only."""
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables.DefaultTable import DefaultTable

    font = TTFont(
        BytesIO(kerning_font.font_bytes(NAME, vertical_font.LOW, "", cells={})),
        recalcTimestamp=False,
        recalcBBoxes=False,
    )
    count = GLYPH_COUNT
    # An upright bar.
    x, y = (125, 0, 250, 0), (0, 750, 0, -750)
    bar = struct.pack(">5hHH4B8h", 1, 125, 0, 375, 750, 3, 0, 1, 1, 1, 1, *x, *y)
    bar += bytes(-len(bar) % 4)
    segments = (
        (0, 0xD7FF, 1),
        (0xE000, 0xFFFE, (1 - 0x800) & 0xFFFF),
        (0xFFFF, 0xFFFF, 1),
    )
    ends, starts, deltas = (struct.pack(">3H", *(segment[place] for segment in segments)) for place in (1, 0, 2))
    short = struct.pack(">HHHHHHH", 4, 16 + 8 * 3, 0, 6, 4, 1, 2) + ends + bytes(2) + starts + deltas + bytes(6)
    first = 1 + 0x10000 - 0x800 - 1
    groups = [(0, 0xD7FF, 1), (0xE000, 0xFFFE, 0xE001 - 0x800)]
    groups += [(code, code, first + place) for place, code in enumerate(BEYOND)]
    long = struct.pack(">HHLLL", 12, 0, 16 + 12 * len(groups), 0, len(groups))
    long += b"".join(struct.pack(">3L", *group) for group in groups)
    raw = {
        "glyf": bar * count,
        "loca": struct.pack(f">{count + 1}L", *range(0, len(bar) * (count + 1), len(bar))),
        "hmtx": struct.pack(">Hh", WIDE, 125) + struct.pack(">h", 125) * (count - 1),
        "vmtx": struct.pack(">Hh", HIGH, 0) + bytes(2 * (count - 1)),
        "cmap": struct.pack(">HHHHLHHL", 0, 2, 3, 1, 20, 3, 10, 20 + len(short)) + short + long,
    }
    for tag, data in raw.items():
        font[tag] = DefaultTable(tag)
        font[tag].data = data
    font["maxp"].numGlyphs = count
    font["head"].indexToLocFormat = 1
    font["hhea"].numberOfHMetrics = font["vhea"].numberOfVMetrics = 1
    font["hhea"].advanceWidthMax, font["vhea"].advanceHeightMax = WIDE, HIGH
    font["head"].xMin, font["head"].yMin, font["head"].xMax, font["head"].yMax = 125, 0, 375, 750
    font["post"].formatType = 3
    for tag in ("GSUB", "GPOS", "GDEF", "kern"):
        if tag in font:
            del font[tag]
    for number, (pages, blocks) in enumerate(fonts):
        family, os2 = f"{NAME} {number}", font["OS/2"]
        os2.ulCodePageRange1 = pages
        for word in range(4):
            setattr(os2, f"ulUnicodeRange{word + 1}", blocks >> 32 * word & 0xFFFFFFFF)
        for name in font["name"].names:
            text = {1: family, 3: family, 4: family, 6: family.replace(" ", "")}.get(name.nameID)
            if text:
                name.string = text
        stream = BytesIO()
        font.save(stream)
        yield family, stream.getvalue()


def outline_fonts():
    """Fonts with PostScript outlines that differ in one of their vertical metrics each."""
    changes = {
        "Whole": {},
        "Origins": {"origins": None},
        "Windows": {"windows": (900, 200)},
        "Typographic": {"typographic": (760, -260)},
        "Horizontal": {"horizontal": (850, -150)},
        "Low": {"typographic": (850, -150)},
        "All": {"origins": None, "windows": (900, 200), "typographic": (760, -260), "horizontal": (850, -150)},
    }
    for name, change in changes.items():
        family = f"Pillow WMF Curved {name}"
        yield family, vertical_font.outlines_font_bytes(family, **change)


def overhanging_fonts():
    """Fonts whose glyphs begin before their cells, with PostScript outlines and with TrueType ones."""
    glyphs = {
        ".notdef": (None, 500, (50, 0, 400, 500)),
        "space": (0x20, 300, None),
        "A": (0x41, 600, (-60, 0, 500, 700)),
        "ideograph": (0x4E00, 900, (-60, 40, 620, 700)),
        "comma": (0xFF0C, 1000, (-60, -60, 260, 160)),
        "comma.vert": (None, 1000, (-60, -60, 260, 160)),
    }
    cells = {"ideograph": (940, -60), "comma": (700, -60), "comma.vert": (700, -60)}
    forms = {tag: f"feature {tag} {{ sub comma by comma.vert; }} {tag};\n" for tag in ("vert", "vrt2")}
    options = {"pages": LATIN | JAPANESE, "windows": (900, 200)}
    fonts = {
        OVERHANGING[0]: (True, "vert vrt2", cells),
        OVERHANGING[1]: (False, "vert vrt2", cells),
        # Whether each has a vertical face at all.
        "Pillow WMF Curved Formless": (True, "", cells),
        "Pillow WMF Curved Vert": (True, "vert", cells),
        "Pillow WMF Curved Turning": (True, "vrt2", cells),
        "Pillow WMF Curved Heightless": (True, "vert vrt2", None),
        "Pillow WMF Curved Bare": (True, "", None),
        "Pillow WMF Formless": (False, "", None),
    }
    for name, (curved, tags, heights) in fonts.items():
        features = "".join(forms[tag] for tag in tags.split())
        yield name, kerning_font.font_bytes(name, glyphs, features, cells=heights, cff=curved, **options)


def _as_cid(font):
    """Key the glyphs by number, as the fonts of East Asia do."""
    from fontTools.cffLib import FDArrayIndex, FDSelect, FontDict

    table = font["CFF "].cff
    top = table.topDictIndex[0]
    names = font.getGlyphOrder()
    keyed = [".notdef", *(f"cid{number:05}" for number in range(1, len(names)))]
    strings, private = top.CharStrings, top.Private
    shapes = {new: strings[old] for old, new in zip(names, keyed, strict=True)}
    cmap = {code: keyed[names.index(name)] for code, name in font.getBestCmap().items()}
    font["hmtx"].metrics = {new: font["hmtx"].metrics[old] for old, new in zip(names, keyed, strict=True)}
    entry = FontDict()
    entry.setCFF2(False)
    entry.FontName, entry.Private = top.FullName.replace(" ", "") + "-One", private
    top.FDArray = FDArrayIndex()
    top.FDArray.append(entry)
    top.FDSelect = FDSelect()
    top.FDSelect.gidArray = [0] * len(names)
    top.ROS, top.CIDCount = ("Adobe", "Identity", 0), len(names)
    del top.Private
    top.rawDict.pop("Private", None)
    top.charset = keyed
    strings.charStrings = {name: number for number, name in enumerate(keyed)}
    strings.charStringsIndex.items = [shapes[name] for name in keyed]
    strings.charStringsIndex.fdArray, strings.charStringsIndex.fdSelect = top.FDArray, top.FDSelect
    font.setGlyphOrder(keyed)
    for table in font["cmap"].tables:
        table.cmap = cmap
    font["post"].formatType = 3


def _leaning(font, *, post=0, cff=0, italic=False, bold=False):
    font["post"].italicAngle = post
    if cff:
        font["CFF "].cff.topDictIndex[0].ItalicAngle = cff
    if italic or bold:
        font["OS/2"].fsSelection = italic * 1 | bold * 0x20
        font["OS/2"].usWeightClass = 700 if bold else 400
        font["head"].macStyle = bold * 1 | italic * 2


def _paged(font, pages, version=3):
    font["OS/2"].ulCodePageRange1, font["OS/2"].version = pages, version


def _scaled(font, units):
    from fontTools.ttLib.scaleUpem import scale_upem

    scale_upem(font, units)


SLANTED = {
    "Plain": lambda font: None,
    "Units": lambda font: _scaled(font, 2048),
    "Keyed": _as_cid,
    "Cyrillic": lambda font: _paged(font, 0b101),
    "Pageless": lambda font: _paged(font, 0, 0),
    "Japanese": lambda font: _paged(font, LATIN | JAPANESE),
    "Japanese Only": lambda font: _paged(font, JAPANESE),
    "Lean Post": lambda font: _leaning(font, post=-12),
    "Lean Names": lambda font: _leaning(font, cff=-12),
    "Lean Both": lambda font: _leaning(font, post=-12, cff=-12),
    "Italic": lambda font: _leaning(font, post=-12, cff=-12, italic=True),
    "Bold": lambda font: _leaning(font, bold=True),
}
SLANTED_NAME = "Pillow WMF Slant "


def slanted_fonts():
    """The plain font with PostScript outlines, changed in one thing each, and one with tables for vertical text."""
    from fontTools.ttLib import TTFont

    for name, change in SLANTED.items():
        family = SLANTED_NAME + name
        font = TTFont(BytesIO(cff_font.font_bytes()), recalcTimestamp=False)
        top = font["CFF "].cff
        top.fontNames, top.topDictIndex[0].FullName = [family.replace(" ", "")], family
        top.topDictIndex[0].FamilyName = family
        for record in font["name"].names:
            text = {1: family, 3: family, 4: family, 6: family.replace(" ", "")}.get(record.nameID)
            if text:
                record.string = text
        change(font)
        stream = BytesIO()
        font.save(stream)
        yield family, stream.getvalue()
    glyphs = {".notdef": (None, 500, (50, 0, 400, 500)), "A": (0x41, 600, (50, 0, 550, 700))}
    family = SLANTED_NAME + "Tall"
    yield family, kerning_font.font_bytes(family, glyphs, "", pages=LATIN, cells={"A": (940, 100)}, cff=True)


# The family, em, angle, weight, italic, quality and text of the cells of ``slants.zip``.
SLANTED_CELLS = (
    *(
        ("Plain", em, angle, weight, italic, quality, "AC")
        for em in (14, 20, 30, 48, 100)
        for angle in (0, 300, 900)
        for weight in (400, 700)
        for italic in (0, 1)
        for quality in (3, 4, 5)
    ),
    *(
        (name, em, 0, 400, 1, quality, "AC")
        for name in SLANTED
        if name != "Plain"
        for em in (30, 100)
        for quality in (3, 4)
    ),
)


OVERHANGING = "Pillow WMF Curved Over", "Pillow WMF Over"
CURVED = tuple(
    f"Pillow WMF Curved {name}" for name in ("Whole", "Origins", "Windows", "Typographic", "Horizontal", "Low", "All")
)
SIDE, CENTER = 400, 200


def cells():
    """The family, em, angle, weight, slant, alignment and text of each cell of ``cells.zip``."""
    ideograph, kana, comma = "\u4e00", "\u3042", "\uff0c"
    others = kana, comma, "\uff71"
    whole, full = CURVED[0], CURVED[-1]
    result = []
    for family in CURVED:
        result += [(f"@{family}", em, 0, 400, 0, 0, ideograph + "A") for em in (10, 14, 16, 20, 28, 30, 48, 100, 150)]
    for family in (whole, full):
        ems = 10, 14, 17, 20, 30, 48, 100, 150
        result += [(f"@{family}", em, 0, 400, 1, 0, text) for em in ems for text in (ideograph, kana, "A", comma)]
        result += [(family, em, 0, 400, 1, 0, text) for em in ems for text in (ideograph, kana)]
        result += [(f"@{family}", em, 0, 700, slant, 0, ideograph) for em in ems for slant in (0, 1)]
        result += [(f"@{family}", em, 0, 400, 0, 0, text) for em in ems for text in (comma, "C", kana, "A" + comma)]
        turns = 900, 1800, 2700
        result += [(f"@{family}", 30, turn, 400, slant, 0, comma) for turn in turns for slant in (0, 1)]
        result += [(f"@{family}", 30, turn, 400, slant, 0, ideograph) for turn in turns for slant in (0, 1)]
    names = f"@{vertical_font.VERTICAL}", f"@{vertical_font.BARE}", vertical_font.VERTICAL, f"@{whole}", whole
    for family in names:
        result += [
            (family, em, turn, 400, 0, alignment, text)
            for em in (14, 17, 20, 40, 100)
            for turn in (100, 300, 450, 600, 1200, 2100, 3300, 3500)
            for alignment in (0, 24)
            for text in (ideograph, "A")
        ]
    for family in OVERHANGING:
        texts = ideograph, comma, "A", ideograph + "A", "A" + ideograph
        faces = f"@{family}", family
        result += [(face, em, 0, 400, 0, 0, text) for face in faces for em in (14, 20, 30, 48, 100) for text in texts]
    for family in (whole, full, vertical_font.VERTICAL):
        ems, texts, faces = (10, 14, 17, 20, 30, 48, 100), (ideograph * 2, "AA"), (f"@{family}", family)
        result += [(face, em, 0, 700, 0, 0, text) for face in faces for em in ems for text in texts]
    turns = 100, 300, 450, 600, 1200, 2100, 3300, 3500
    result += [(names[0], em, turn, 400, 0, 24, text) for em in (40, 100) for turn in turns for text in others]
    turns, texts = (900, 1800, 2700), (ideograph, comma, "A")
    result += [(f"@{name}", 30, turn, 400, 0, 0, text) for name in OVERHANGING for turn in turns for text in texts]
    return result


class Fonts:
    """A device context to choose fonts in."""

    def __init__(self, gdi, dc):
        integer, pointer = ctypes.c_int, ctypes.c_void_p
        dword, uint = wintypes.DWORD, wintypes.UINT
        self.dc = dc
        self.create = bind(gdi, "CreateFontW", pointer, *(integer,) * 5, *(dword,) * 8, ctypes.c_wchar_p)
        self.select = bind(gdi, "SelectObject", pointer, pointer, pointer)
        self.delete = bind(gdi, "DeleteObject", wintypes.BOOL, pointer)
        self.face = bind(gdi, "GetTextFaceW", integer, pointer, integer, ctypes.c_wchar_p)
        self.widths = bind(gdi, "GetCharWidth32W", wintypes.BOOL, pointer, uint, uint, pointer)
        self.widths_of_glyphs = bind(gdi, "GetCharWidthI", wintypes.BOOL, pointer, uint, uint, pointer, pointer)
        self.extents = bind(gdi, "GetTextExtentPoint32W", wintypes.BOOL, pointer, ctypes.c_wchar_p, integer, pointer)
        self.outline = bind(gdi, "GetGlyphOutlineW", dword, pointer, uint, uint, pointer, dword, pointer, pointer)
        self.metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, pointer, pointer)
        self.data = bind(gdi, "GetFontData", dword, pointer, dword, dword, pointer, dword)
        self.numbers = bind(gdi, "GetGlyphIndicesW", dword, pointer, ctypes.c_wchar_p, integer, pointer, dword)
        self.align = bind(gdi, "SetTextAlign", uint, pointer, uint)
        self.paper = bind(gdi, "SetBkColor", dword, pointer, dword)
        self.mode = bind(gdi, "SetBkMode", integer, pointer, integer)
        self.draw = bind(
            gdi,
            "ExtTextOutW",
            wintypes.BOOL,
            *(pointer, integer, integer, uint, pointer, ctypes.c_wchar_p, uint, pointer),
        )
        self.flush = bind(gdi, "GdiFlush", wintypes.BOOL)

    @contextmanager
    def chosen(self, family, em, *, charset=1, angle=0, weight=400, italic=0, quality=3):
        handle = self.create(-em, 0, angle, angle, weight, italic, 0, 0, charset, 0, 0, quality, 0, family)
        previous = self.select(self.dc, handle)
        try:
            name = ctypes.create_unicode_buffer(64)
            self.face(self.dc, 64, name)
            yield name.value
        finally:
            self.select(self.dc, previous)
            self.delete(handle)

    def width(self, code):
        """The advance of a character as GDI tells it."""
        value = ctypes.c_int()
        return value.value if self.widths(self.dc, code, code, ctypes.byref(value)) else None

    def extent(self, text):
        """The width and height of a run."""
        size = wintypes.SIZE()
        self.extents(self.dc, text, len(text), ctypes.byref(size))
        return size.cx, size.cy

    def glyph_metrics(self, code, *, native=False):
        """The box, origin and advance of a glyph, and its outline's bytes."""
        metrics, identity = (ctypes.c_int32 * 5)(), struct.pack("<hhhhhhhh", 0, 1, 0, 0, 0, 0, 0, 1)
        kind = 2 if native else 0
        size = self.outline(self.dc, code, kind, metrics, 0, None, identity)
        if size == 0xFFFFFFFF:
            return None
        width, height, x, y, advance = metrics
        result = [width, height, x, y, *struct.unpack("<hh", struct.pack("<i", advance))]
        if native and size:
            data = ctypes.create_string_buffer(size)
            self.outline(self.dc, code, kind, metrics, size, data, identity)
            result.append(data.raw.hex())
        return result


def ranges(codes):
    """Sorted numbers as first and last ones."""
    result = []
    for code in sorted(codes):
        if result and result[-1][1] == code - 1:
            result[-1][1] = code
        else:
            result.append([code, code])
    return result


def save(path, value):
    path.write_bytes(gzip.compress(json.dumps(value, separators=(",", ":")).encode(), mtime=0))


class Sets:
    """Sets of numbers, each kept once."""

    def __init__(self):
        self.kept = []

    def number(self, codes):
        found = ranges(codes)
        if found not in self.kept:
            self.kept.append(found)
        return self.kept.index(found)


def drawn(fonts, bits, options):
    """How each character of the plane is drawn: the characters by their pixels."""
    step, side = 12, 12 * 256
    ctypes.memset(bits, 255, side * side * 4)
    for code in range(0x10000):
        if 0xD800 <= code < 0xE000:
            continue
        row, column = divmod(code, 256)
        text = struct.pack("<HH", code, 0)
        buffer = ctypes.create_string_buffer(text, 4)
        fonts.draw(
            fonts.dc,
            step * column + 2,
            step * row + 9,
            options,
            None,
            ctypes.cast(buffer, ctypes.c_wchar_p),
            1,
            None,
        )
    fonts.flush()
    data = ctypes.string_at(bits, side * side * 4)
    found = {}
    for row in range(256):
        lines = [data[4 * side * (step * row + y) : 4 * side * (step * row + y + 1)] for y in range(step)]
        columns = [line[4 * x :: 4 * step] for line in lines for x in range(step)]
        for column, pixels in enumerate(zip(*columns, strict=True)):
            found.setdefault(bytes(pixel < 128 for pixel in pixels), []).append(256 * row + column)
    return found


def ask_turned(native, output, files, seconds=480):
    end = time.monotonic() + seconds
    gdi, dc, bits = native
    fonts, sets = Fonts(gdi, dc), Sets()
    answers, numbers, pictures = [], [], []
    fonts.align(dc, 24)
    fonts.mode(dc, 1)
    for place, (pages, blocks) in enumerate(character_fonts()):
        family = f"{NAME} {place}"
        if time.monotonic() > end:
            print(f"No time left for {family}")
            break
        with private_fonts([files[family]]):
            for charset in CHARSETS:
                with fonts.chosen(f"@{family}", EM, charset=charset) as face:
                    widths = (ctypes.c_int * 0x10000)()
                    done = fonts.widths(dc, 0, 0xFFFF, widths)
                    turned = [code for code, width in enumerate(widths) if width == SIDEWAYS]
                    others = [code for code, width in enumerate(widths) if width not in (SIDEWAYS, LEVEL)]
                    answers.append(
                        [place, pages, blocks, charset, face, done, sets.number(turned), sets.number(others)]
                    )
                    if charset == 1:
                        widths = (ctypes.c_int * GLYPH_COUNT)()
                        done = fonts.widths_of_glyphs(dc, 0, GLYPH_COUNT, None, widths)
                        turned = [glyph for glyph, width in enumerate(widths) if width == SIDEWAYS]
                        numbers.append([place, done, sets.number(turned)])
            if place < 15:
                with fonts.chosen(f"@{family}", 8):
                    for options in (0, 0x1000):
                        found = drawn(fonts, bits, options)
                        pictures.append(
                            [place, options, [[pixels.hex(), sets.number(codes)] for pixels, codes in found.items()]]
                        )
        print(f"{family}: {pages:#x} {answers[-7:]}", flush=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    narrow = bind(
        kernel,
        "WideCharToMultiByte",
        ctypes.c_int,
        *(wintypes.UINT, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_int),
        *(ctypes.c_void_p, ctypes.c_void_p),
    )
    kinds = bind(
        kernel, "GetStringTypeW", wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p
    )
    encoded = {}
    for codepage in CODEPAGES:
        for flags in (0, 0x400):
            sizes = {}
            for code in range(0x10000):
                target, lost = ctypes.create_string_buffer(8), wintypes.BOOL()
                size = narrow(codepage, flags, struct.pack("<H", code), 1, target, 8, None, ctypes.byref(lost))
                sizes.setdefault(0 if lost.value else size, []).append(code)
            encoded[f"{codepage} {flags:#x}"] = {size: sets.number(codes) for size, codes in sizes.items()}
    types = (ctypes.c_uint16 * 0x10000)()
    kinds(4, struct.pack("<65536H", *range(0x10000)), 0x10000, types)
    classes = {bit: sets.number(c for c in range(0x10000) if types[c] >> bit & 1) for bit in range(16)}
    save(
        output / "turned.json.gz",
        {
            "answers": answers,
            "glyphs": numbers,
            "drawn": pictures,
            "encoded": encoded,
            "classes": classes,
            "system": [kernel.GetACP(), kernel.GetOEMCP(), kernel.GetSystemDefaultLCID()],
            "sets": sets.kept,
        },
    )


def ask_cells(native, output, files):
    gdi, dc, bits = native
    fonts = Fonts(gdi, dc)
    fonts.mode(dc, 2)
    fonts.paper(dc, 0x808080)
    paths = [*files, ROOT / "test/fonts/vertical.ttf", ROOT / "test/fonts/vertical-bare.ttf"]
    metrics, missing = [], []
    with private_fonts(paths), zipfile.ZipFile(output / "cells.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for number, (family, em, angle, weight, italic, alignment, text) in enumerate(cells()):
            ctypes.memset(bits, 255, SIDE * SIDE * 4)
            with fonts.chosen(family, em, angle=angle, weight=weight, italic=italic) as face:
                if face != family:
                    missing.append([number, family, face])
                    continue
                fonts.align(dc, alignment)
                fonts.draw(dc, CENTER, CENTER, 0, None, text, len(text), None)
            fonts.flush()
            data = ctypes.string_at(bits, SIDE * SIDE * 4)[::4]
            stream = BytesIO()
            Image.frombytes("L", (SIDE, SIDE), data).save(stream, "PNG")
            archive.writestr(f"{number}.png", stream.getvalue())
        names = [prefix + family for family in CURVED for prefix in ("@", "")]
        names += [f"@{vertical_font.VERTICAL}", vertical_font.VERTICAL]
        for family in names:
            for em, angle, weight, italic in (
                *((em, 0, weight, italic) for em in (1000, 2000) for weight in (400, 700) for italic in (0, 1)),
                (1000, 3300, 400, 0),
                (1000, 900, 400, 0),
            ):
                with fonts.chosen(family, em, angle=angle, weight=weight, italic=italic):
                    text_metrics = ctypes.create_string_buffer(60)
                    fonts.metrics(dc, text_metrics)
                    glyphs = {
                        character: fonts.glyph_metrics(ord(character), native=True)
                        for character in "\u4e00\u3042A\uff0cC"
                    }
                    values = struct.unpack("<11i", text_metrics.raw[:44])
                    metrics.append([family, em, angle, weight, italic, values, glyphs])
    save(output / "metrics.json.gz", metrics)
    print(f"Cells without their face: {missing}", flush=True)


def ask_faces(native, output, files):
    """The faces that Windows gives for the name of each font with an @ before it."""
    gdi, dc, _ = native
    fonts, answers = Fonts(gdi, dc), {}
    for family, path in files.items():
        try:
            with private_fonts([path]), fonts.chosen(f"@{family}", 20) as face:
                answers[family] = face
        except OSError as error:  # Windows does not take every one of them.
            answers[family] = f"refused: {error}"
    print(answers, flush=True)
    save(output / "faces.json.gz", answers)


def ask_slants(native, output, files):
    """The outlines and cells of simulated italic, and the style of the face that was chosen."""
    gdi, dc, bits = native
    fonts, answers = Fonts(gdi, dc), []
    fonts.mode(dc, 2)
    fonts.paper(dc, 0x808080)
    fonts.align(dc, 24)
    styles = [(weight, italic) for weight in (400, 700) for italic in (0, 1)]
    with zipfile.ZipFile(output / "slants.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for family, path in files.items():
            try:
                with private_fonts([path]):
                    for em, angle in ((1000, 0), (2000, 0), (1000, 300), (1000, 900), (100, 0), (20, 0)):
                        for weight, italic in styles:
                            with fonts.chosen(family, em, angle=angle, weight=weight, italic=italic) as face:
                                metrics = ctypes.create_string_buffer(60)
                                fonts.metrics(dc, metrics)
                                outlines = [fonts.glyph_metrics(ord(character), native=True) for character in "AC"]
                                texts = [fonts.width(65), fonts.extent("A"), fonts.extent("AA")]
                                answers.append(
                                    [family, em, angle, weight, italic, face, metrics.raw.hex(), outlines, texts]
                                )
                    for number, (name, em, angle, weight, italic, quality, text) in enumerate(SLANTED_CELLS):
                        if SLANTED_NAME + name != family:
                            continue
                        ctypes.memset(bits, 255, SIDE * SIDE * 4)
                        style = {"angle": angle, "weight": weight, "italic": italic, "quality": quality}
                        with fonts.chosen(family, em, **style):
                            fonts.draw(dc, CENTER, CENTER, 0, None, text, len(text), None)
                        fonts.flush()
                        stream = BytesIO()
                        data = ctypes.string_at(bits, SIDE * SIDE * 4)
                        Image.frombytes("RGB", (SIDE, SIDE), data, "raw", "BGRX").save(stream, "PNG")
                        archive.writestr(f"{number}.png", stream.getvalue())
            except OSError as error:
                answers.append([family, f"refused: {error}"])
                print(family, error, flush=True)
    save(output / "slants.json.gz", answers)


def ask_advances(native, output, files):
    """The widths of glyphs and runs of fonts with PostScript outlines, in regular and simulated bold."""
    gdi, dc, _ = native
    fonts, answers = Fonts(gdi, dc), []
    for family, path in files.items():
        with private_fonts([path]):
            for name in (f"@{family}", family):
                for em in (*range(8, 60), 81, 82, 100, 117, 118, 150, 200, 500, 1000):
                    for weight in (400, 700):
                        with fonts.chosen(name, em, weight=weight) as face:
                            widths = [fonts.width(ord(character)) for character in "\u4e00A"]
                            extents = [fonts.extent(text)[0] for text in ("\u4e00", "\u4e00\u4e00", "A", "AA")]
                            answers.append([name, face, em, weight, widths, extents])
    save(output / "advances.json.gz", answers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    output = parser.parse_args().output
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        files = {}
        for family, data in (*character_font_bytes(character_fonts()), *outline_fonts(), *overhanging_fonts()):
            files[family] = Path(folder) / f"{family}.{'otf' if 'Curved' in family else 'ttf'}"
            files[family].write_bytes(data)
        curved = {family: path for family, path in files.items() if not family.startswith(NAME)}
        slanted = {}
        for number, (family, data) in enumerate(slanted_fonts()):
            slanted[family] = Path(folder) / f"slant{number}.otf"
            slanted[family].write_bytes(data)
        with reference_surface(SIDE, SIDE) as native:
            ask_slants(native, output, slanted)
        with reference_surface(16, 16) as native:
            ask_faces(native, output, curved)
            ask_advances(native, output, {family: files[family] for family in (CURVED[0], CURVED[-1])})
        with reference_surface(SIDE, SIDE) as native:
            ask_cells(native, output, [files[family] for family in CURVED + OVERHANGING])
        with reference_surface(12 * 256, 12 * 256) as native:
            ask_turned(native, output, files)


if __name__ == "__main__":
    main()
