"""TrueType faces with embedded bitmap strikes (EBLC, EBDT and EBSC), and EMF sheets that ask Windows how it draws
them (#301).

``broken_fonts.py`` writes the faces to ``test/fonts/broken`` beside its own,
which the reference workflow installs. Each face has an em of 1000 units, a
Windows cell of 800 above the baseline and 200 below, and an average width of
500. Its outlines are boxes from 100 units past the origin to 100 short of the
advance, and from 200 below the baseline to 500 above it: a solid box that
crosses the baseline, which no bitmap of a strike is, so a sheet tells a glyph
drawn from its outline from one drawn from a strike. A strike's own advances
are 3 pixels longer than the outlines' at its size, unless said otherwise, so
that a sheet also tells which advance Windows takes.

Images are rows of ``#`` (ink) and ``.``, or rows of levels for strikes of
more than one bit a pixel. Bearings are in pixels: across from the origin to
the bitmap's left edge, and up from the baseline to its top edge.
"""

import struct
from dataclasses import dataclass
from fractions import Fraction
from math import cos, floor, radians, sin

from emf_drawing import Drawing
from emf_feature_fixtures import ext_text_w

from pillow_wmf.emf import fixed, variable
from pillow_wmf.emf.objects import LogFont

TA_BASELINE = 24
TRANSPARENT, OPAQUE = 1, 2
GM_COMPATIBLE, GM_ADVANCED = 1, 2
NONANTIALIASED, ANTIALIASED, CLEARTYPE, DEFAULT, CLEARTYPE_NATURAL = 3, 4, 5, 0, 6


@dataclass(frozen=True)
class Image:
    """A glyph's bitmap in a strike, with its bearings and the strike's own advance; or, with ``components``, a
    composite of other glyphs' bitmaps, (name, left, top) within a box ``size`` wide and high."""

    rows: tuple
    left: int
    top: int
    advance: int
    components: tuple = ()
    size: tuple | None = None

    @property
    def width(self):
        return self.size[0] if self.size else max(map(len, self.rows), default=0)

    @property
    def height(self):
        return self.size[1] if self.size else len(self.rows)

    def levels(self):
        """Rows of levels; ``#`` is 1 and ``.`` is 0."""
        return [[int(pixel == "#") if isinstance(pixel, str) else pixel for pixel in row] for row in self.rows]


def block(width, height, left, top, advance):
    """A solid bitmap."""
    return Image(("#" * width,) * height, left, top, advance)


def nearest(image, numerator, denominator, advance):
    """An image scaled by a ratio, each pixel the one whose centre maps nearest; bearings rounded."""

    def scaled(value):
        return floor(Fraction(value * numerator, denominator) + Fraction(1, 2))

    rows = image.levels()
    width, height = scaled(image.width), scaled(image.height)
    columns = [floor((column + Fraction(1, 2)) * image.width / width) for column in range(width)]
    lines = [floor((row + Fraction(1, 2)) * image.height / height) for row in range(height)]
    picked = tuple("".join("#" if rows[line][column] else "." for column in columns) for line in lines)
    return Image(picked, scaled(image.left), scaled(image.top), advance)


def _pixels(image, depth, *, aligned):
    """The image's rows, ``depth`` bits a pixel, high bits first: each row padded to a byte where ``aligned``, else
    all rows run on and only the end is padded."""
    bits = []
    for row in image.levels():
        bits += [(level >> shift) & 1 for level in row for shift in range(depth - 1, -1, -1)]
        if aligned:
            bits += [0] * (-len(bits) % 8)
    bits += [0] * (-len(bits) % 8)
    return bytes(int("".join(map(str, bits[start : start + 8])), 2) for start in range(0, len(bits), 8))


def _small(image):
    return struct.pack(">BBbbB", image.height, image.width, image.left, image.top, image.advance)


def _big(image):
    # Vertical metrics: centred on the vertical origin, advancing by the height and a pixel.
    return _small(image) + struct.pack(">bbB", -(image.width // 2), 1, image.height + 1)


def _glyph_data(image, image_format, depth, ids):
    """EBDT image formats 1, 2, 5, 6, 7, 8 and 9."""
    if image_format in (8, 9):
        metrics = _small(image) + b"\0" if image_format == 8 else _big(image)
        parts = b"".join(struct.pack(">Hbb", ids[name], left, top) for name, left, top in image.components)
        return metrics + struct.pack(">H", len(image.components)) + parts
    metrics = {1: _small, 2: _small, 5: lambda _: b"", 6: _big, 7: _big}[image_format](image)
    return metrics + _pixels(image, depth, aligned=image_format in (1, 6))


@dataclass(frozen=True)
class Subtable:
    """An index subtable: its format, its glyphs' image format, and glyph names to images, in glyph order. Formats
    1 and 3 cover every glyph from the first to the last, an absent one (None) with no data; formats 4 and 5 list
    only those present; formats 2 and 5 hold the one size and metrics of all their images."""

    index_format: int
    image_format: int
    images: dict


@dataclass(frozen=True)
class Strike:
    ppem: int
    subtables: tuple
    depth: int = 1
    # The line metrics' ascender and descender; the others are measured.
    line: tuple = (0, 0)


@dataclass(frozen=True)
class Scale:
    """An EBSC entry: the strike of ``source`` pixels per em, scaled to ``target`` (each across and down)."""

    target: tuple
    source: tuple
    line: tuple = (0, 0)


def _line_metrics(line, images):
    ascender, descender = line
    images = [image for image in images if image is not None]
    return struct.pack(
        ">bbBbbbbbbbxx",
        ascender,
        descender,
        max((image.advance for image in images), default=0),
        1,
        0,
        0,
        min((image.left for image in images), default=0),
        min((image.advance - image.left - image.width for image in images), default=0),
        max((image.top for image in images), default=0),
        min((image.top - image.height for image in images), default=0),
    )


def _index_body(subtable, names, offsets, ids):
    """An index subtable after its header: offsets to its images from its first one, or their one size and metrics,
    and the glyphs present where it lists them."""
    present = [name for name in names if subtable.images[name] is not None]
    if subtable.index_format in (2, 5):
        size = struct.pack(">I", offsets[1] - offsets[0]) + _big(subtable.images[present[0]])
        if subtable.index_format == 2:
            return size
        return size + struct.pack(f">I{len(present)}H", len(present), *(ids[name] for name in present))
    if subtable.index_format == 4:
        pairs = b"".join(struct.pack(">HH", ids[name], offset) for name, offset in zip(names, offsets, strict=False))
        return struct.pack(">I", len(names)) + pairs + struct.pack(">HH", 0, offsets[-1])
    return struct.pack(f">{len(offsets)}{'I' if subtable.index_format == 1 else 'H'}", *offsets)


def strike_tables(strikes, scales, ids):
    """EBLC, EBDT and EBSC data for ``strikes`` and ``scales``; ``ids`` maps glyph names to glyph IDs."""
    data = bytearray(struct.pack(">I", 0x20000))
    sizes, lists = [], []
    offset = 8 + 48 * len(strikes)
    for strike in strikes:
        records, tables = b"", b""
        # Subtable offsets run from the start of the list, past its records.
        head = 8 * len(strike.subtables)
        for subtable in strike.subtables:
            names = list(subtable.images)
            start, offsets = len(data), [0]
            for name in names:
                image = subtable.images[name]
                if image is not None:
                    data += _glyph_data(image, subtable.image_format, strike.depth, ids)
                offsets.append(len(data) - start)
            if subtable.index_format in (4, 5):
                # Only the glyphs present are listed.
                names = [name for name in names if subtable.images[name] is not None]
                offsets = sorted(set(offsets))
            header = struct.pack(">HHI", subtable.index_format, subtable.image_format, start)
            records += struct.pack(">HHI", ids[names[0]], ids[names[-1]], head + len(tables))
            table = header + _index_body(subtable, names, offsets, ids)
            tables += table + bytes(-len(table) % 4)
        images = [image for subtable in strike.subtables for image in subtable.images.values()]
        listed = [ids[name] for subtable in strike.subtables for name in subtable.images]
        line = _line_metrics(strike.line, images)
        sizes.append(
            struct.pack(">4I", offset, len(records + tables), len(strike.subtables), 0)
            + line
            + line
            + struct.pack(">HHBBBb", min(listed), max(listed), strike.ppem, strike.ppem, strike.depth, 1)
        )
        lists.append(records + tables)
        offset += len(records + tables)
    location = struct.pack(">II", 0x20000, len(strikes)) + b"".join(sizes) + b"".join(lists)
    scaling = None
    if scales:
        entries = b""
        for scale in scales:
            line = _line_metrics(scale.line, ())
            entries += line + line + bytes((*scale.target, *scale.source))
        scaling = struct.pack(">II", 0x20000, len(scales)) + entries
    return location, bytes(data), scaling


def _table(tag, data):
    from fontTools.ttLib.tables.DefaultTable import DefaultTable

    table = DefaultTable(tag)
    table.data = data
    return table


def with_strikes(strikes, scales=()):
    """A change that gives a face ``strikes``, and an EBSC table of ``scales`` if any."""

    def change(font):
        ids = {name: font.getGlyphID(name) for name in font.getGlyphOrder()}
        location, data, scaling = strike_tables(strikes, scales, ids)
        font["EBLC"], font["EBDT"] = _table("EBLC", location), _table("EBDT", data)
        if scaling is not None:
            font["EBSC"] = _table("EBSC", scaling)

    return change


def glyphs(advances):
    """Glyphs for ``font_bytes``: .notdef, space, then letters with their advances and boxes (see the module)."""
    result = {".notdef": (None, 500, (50, 0, 450, 700)), "space": (0x20, 300, None)}
    for name, advance in advances.items():
        inset = min(100, advance // 4)
        result[name] = (ord(name), advance, (inset, -200, advance - inset, 500))
    return result


def outline_pixels(advance, ppem):
    """An advance in pixels, as the outlines have it at an em of ``ppem``."""
    return floor(Fraction(advance * ppem, 1000) + Fraction(1, 2))


# The scaled face (strike-scaled.ttf): one strike at 12 pixels per em that EBSC lends to SCALED_EMS. A to F are
# solid blocks whose sizes and bearings, scaled, tell how each is rounded: (width, height, left, top). Between them
# they have values whose scaled sizes end in a half, below and above zero, at most of the ratios. P is a row
# pattern 11 wide and 2 high, and Q a column pattern 9 high and 2 wide, which tell which source column or row each
# scaled one shows.
SCALED_BLOCKS = {
    "A": (1, 6, 0, 6),
    "B": (2, 3, 3, 7),
    "C": (3, 5, 2, 5),
    "D": (5, 2, -1, 2),
    "E": (6, 1, 1, 9),
    "F": (7, 2, 1, -1),
}
ROW_PATTERN = "#.##..###.#"
COLUMN_PATTERN = "#.##..#.#"
SCALED_ADVANCES = {**dict.fromkeys(SCALED_BLOCKS, 750), "P": 1000, "Q": 300}
SCALED_EMS = (4, 5, 6, 7, 8, 9, 10, 11, 13, 14, 15, 16, 17, 18, 20)


def _scaled_face():
    images = {
        name: block(width, height, left, top, outline_pixels(SCALED_ADVANCES[name], 12) + 3)
        for name, (width, height, left, top) in SCALED_BLOCKS.items()
    }
    images["P"] = Image((ROW_PATTERN,) * 2, 0, 2, outline_pixels(1000, 12) + 3)
    images["Q"] = Image(tuple(pixel * 2 for pixel in COLUMN_PATTERN), 0, 9, outline_pixels(300, 12) + 3)
    strike = Strike(12, (Subtable(1, 1, images),), line=(10, -3))
    scales = tuple(
        Scale((em, em), (12, 12), (floor(em * 10 / 12 + 0.5), -floor(em * 3 / 12 + 0.5))) for em in SCALED_EMS
    )
    return glyphs(SCALED_ADVANCES), (with_strikes((strike,), scales),)


# The qualities face (strike-qualities.ttf): strikes at 12 and 20 pixels per em. A is a staircase, B an F, C
# vertical stripes a pixel apart; D has no bitmap in either strike. G is a hollow box 9 wide and 4 high from 2
# pixels left of the origin, past its advance of 6 pixels at 12; H a bar 14 high, 4 above the cell at 12. EBSC
# lends the strike of 20 to 18, and that of 12 to 15, and to 16 across by 12 down. The strikes' line metrics have
# an ascender and descender of 11 and 4 at 12, and 18 and 6 at 20, where the Windows cell has 10 and 2, and 16 and
# 4; at 18, 17 and 5, and at 15, 14 and 5.
QUALITY_ADVANCES = {"A": 600, "B": 600, "C": 600, "D": 400, "G": 500, "H": 300}
STAIRCASE = ("#.....", "##....", ".##...", "..##..", "...##.", "....##")
LETTER_F = ("#####", "#....", "#....", "####.", "#....", "#....", "#....")
STRIPES = ("#.#.#",) * 4


def _quality_images(ppem):
    def advance(name):
        return outline_pixels(QUALITY_ADVANCES[name], ppem) + 3

    small = {
        "A": Image(STAIRCASE, 0, 6, advance("A")),
        "B": Image(LETTER_F, 1, 7, advance("B")),
        "C": Image(STRIPES, 0, 4, advance("C")),
        "D": None,
        "G": Image(("#########", "#.......#", "#.......#", "#########"), -2, 4, 3),
        "H": block(2, 14, 1, 14, 20),
    }
    if ppem == 12:
        return small
    return {name: nearest(small[name], 5, 3, advance(name)) for name in "ABC"} | {"D": None}


def _qualities_face():
    strikes = (
        Strike(12, (Subtable(1, 1, _quality_images(12)),), line=(11, -4)),
        Strike(20, (Subtable(1, 1, _quality_images(20)),), line=(18, -6)),
    )
    scales = (
        Scale((15, 15), (12, 12), (14, -5)),
        Scale((16, 12), (12, 12), (11, -4)),
        Scale((18, 18), (20, 20), (17, -5)),
    )
    return glyphs(QUALITY_ADVANCES), (with_strikes(strikes, scales),)


# The format faces (strike-format-*.ttf): one strike at 12 pixels per em, lent by EBSC to 16, of A to D, each 5
# wide and 7 high on the baseline from the origin, in one index subtable format and image format. Composites (image
# formats 8 and 9) make C of A and B at the same place, and D of A moved a pixel across and 2 down in a box 6 by 9;
# A and B are then images of format 1 or 6 in an index subtable of format 1 before them.
FORMAT_ADVANCES = dict.fromkeys("ABCD", 500)
FORMAT_LETTERS = {
    "A": LETTER_F,
    "B": ("####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"),
    "C": ("..#..", ".##..", "..#..", "..#..", "..#..", "..#..", "#####"),
    "D": ("....#", "....#", "....#", "....#", "#...#", "#...#", ".###."),
}
# File name suffix -> family, index format, image format and the letters without a bitmap.
FORMATS = {
    "1-1": ("Pillow WMF Strike Idx1 Img1", 1, 1, "D"),
    "1-2": ("Pillow WMF Strike Idx1 Img2", 1, 2, ""),
    "1-6": ("Pillow WMF Strike Idx1 Img6", 1, 6, ""),
    "1-7": ("Pillow WMF Strike Idx1 Img7", 1, 7, ""),
    "2-5": ("Pillow WMF Strike Idx2 Img5", 2, 5, ""),
    "3-1": ("Pillow WMF Strike Idx3 Img1", 3, 1, ""),
    "3-7": ("Pillow WMF Strike Idx3 Img7", 3, 7, ""),
    "4-1": ("Pillow WMF Strike Idx4 Img1", 4, 1, "B"),
    "4-7": ("Pillow WMF Strike Idx4 Img7", 4, 7, "B"),
    "5-5": ("Pillow WMF Strike Idx5 Img5", 5, 5, "B"),
    "1-8": ("Pillow WMF Strike Composite 8", 1, 8, ""),
    "1-9": ("Pillow WMF Strike Composite 9", 1, 9, ""),
}


def _format_face(index_format, image_format, absent):
    advance = outline_pixels(500, 12) + 3
    letters = {name: None if name in absent else Image(rows, 0, 7, advance) for name, rows in FORMAT_LETTERS.items()}
    if image_format in (8, 9):
        parts = {name: letters[name] for name in "AB"}
        composites = {
            "C": Image((), 0, 7, advance, (("A", 0, 0), ("B", 0, 0)), (5, 7)),
            "D": Image((), 0, 7, advance, (("A", 1, 2),), (6, 9)),
        }
        simple = 1 if image_format == 8 else 6
        subtables = (Subtable(1, simple, parts), Subtable(1, image_format, composites))
    elif index_format in (4, 5):
        subtables = (Subtable(index_format, image_format, {k: v for k, v in letters.items() if v is not None}),)
    else:
        subtables = (Subtable(index_format, image_format, letters),)
    scales = (Scale((16, 16), (12, 12), (13, -3)),)
    return glyphs(FORMAT_ADVANCES), (with_strikes((Strike(12, subtables, line=(10, -3)),), scales),)


# The depth faces (strike-depth-*.ttf): one strike at 20 pixels per em of 2, 4 or 8 bits a pixel. A is a ramp 16
# by 16 from the baseline: pixel n of it, row by row, has level n * 2**depth // 256, so that each level of 8 bits
# has a pixel, each of 4 a row, and each of 2 four rows. B is a bar 2 by 10 at the top level, C one at the level
# of half, 2**(depth - 1). The pair face has a strike of one bit and one of 4 at 20: in the one-bit strike, A is a
# hollow square 16 by 16, B the bar, and C a bar 2 by 5.
DEPTH_ADVANCES = {"A": 850, "B": 200, "C": 200}


def _depth_images(depth):
    def advance(name):
        return outline_pixels(DEPTH_ADVANCES[name], 20) + 3

    ramp = tuple(tuple((16 * row + column) * 2**depth // 256 for column in range(16)) for row in range(16))
    return {
        "A": Image(ramp, 0, 16, advance("A")),
        "B": Image(((2**depth - 1,) * 2,) * 10, 1, 10, advance("B")),
        "C": Image(((2 ** (depth - 1),) * 2,) * 10, 1, 10, advance("C")),
    }


def _depth_face(depth):
    strike = Strike(20, (Subtable(1, 1, _depth_images(depth)),), depth=depth, line=(16, -4))
    return glyphs(DEPTH_ADVANCES), (with_strikes((strike,)),)


def _pair_face():
    hollow = ("#" * 16,) + ("#" + "." * 14 + "#",) * 14 + ("#" * 16,)
    one = {
        "A": Image(hollow, 0, 16, outline_pixels(850, 20) + 3),
        "B": block(2, 10, 1, 10, outline_pixels(200, 20) + 3),
        "C": block(2, 5, 1, 5, outline_pixels(200, 20) + 3),
    }
    strikes = (
        Strike(20, (Subtable(1, 1, one),), line=(16, -4)),
        Strike(20, (Subtable(1, 1, _depth_images(4)),), depth=4, line=(16, -4)),
    )
    return glyphs(DEPTH_ADVANCES), (with_strikes(strikes),)


# The large face (strike-large.ttf): strikes at 50 and 51 pixels per em, either side of the em where simulated bold
# may shift a bitmap by two pixels rather than one. A is vertical stripes two pixels apart, 10 wide and 8 high from
# a pixel past the origin, ink in its last column; B the staircase. Their advances are 300 units.
LARGE_ADVANCES = {"A": 300, "B": 300}
LARGE_EMS = (50, 51)


def _large_face():
    def images(ppem):
        def advance(name):
            return outline_pixels(LARGE_ADVANCES[name], ppem) + 3

        return {"A": Image(("#..#..#..#",) * 8, 1, 8, advance("A")), "B": Image(STAIRCASE, 0, 6, advance("B"))}

    strikes = tuple(Strike(em, (Subtable(1, 1, images(em)),), line=(em * 4 // 5, -(em // 5))) for em in LARGE_EMS)
    return glyphs(LARGE_ADVANCES), (with_strikes(strikes),)


# The shrunk face (strike-shrunk.ttf): the large face's bitmaps, in strikes at 51 and 99 pixels per em only. Simulated
# bold above 50 pixels per em takes about a fiftieth of the em's whole pixels off its matrix, so ems of 52 and 101
# scale to 51 and 99, which have strikes here, while the ems themselves have none.
SHRUNK_EMS = (51, 99)


def _shrunk_face():
    def images(ppem):
        def advance(name):
            return outline_pixels(LARGE_ADVANCES[name], ppem) + 3

        return {"A": Image(("#..#..#..#",) * 8, 1, 8, advance("A")), "B": Image(STAIRCASE, 0, 6, advance("B"))}

    strikes = tuple(Strike(em, (Subtable(1, 1, images(em)),), line=(em * 4 // 5, -(em // 5))) for em in SHRUNK_EMS)
    return glyphs(LARGE_ADVANCES), (with_strikes(strikes),)


# The smooth faces (strike-smooth-*.ttf): strikes of 1 or 4 bits a pixel at 12, 18 and 22 pixels per em, that of 12
# lent by EBSC to 16, in faces whose gasp table is absent, of version 0, or of version 1 without and with
# SYMMETRIC_SMOOTHING. A has a bitmap in each strike and B in none. Both outlines are a box from 130 units below the
# baseline to 470 above it, whose horizontal edges fall between pixels at all those ems and at 13. The strikes have
# the outlines' own advances.
SMOOTH_STRIKES = (12, 18, 22)
SMOOTH_DEPTHS = (1, 4)
# File name suffix -> the family's, the version of the gasp table and its flags at every size.
SMOOTH_GASPS = {
    "no-gasp": ("No Gasp", None, 0),
    "gasp-0": ("Gasp 0", 0, 0x3),
    "gasp-1": ("Gasp 1", 1, 0x7),
    "symmetric": ("Symmetric", 1, 0xF),
}


def _smooth_face(depth, version, flags):
    def strike(ppem):
        level = 2**depth - 1
        rows = tuple(tuple(level * (pixel == "#") for pixel in row) for row in STAIRCASE)
        image = Image(rows, 0, 6, outline_pixels(500, ppem))
        return Strike(ppem, (Subtable(1, 1, {"A": image, "B": None}),), depth, (ppem * 4 // 5, -(ppem // 5)))

    def gasp(font):
        if version is not None:
            font["gasp"] = _table("gasp", struct.pack(">4H", version, 1, 0xFFFF, flags))

    letters = {name: (ord(name), 500, (100, -130, 400, 470)) for name in "AB"}
    scales = (Scale((16, 16), (12, 12), (12, -3)),)
    return glyphs({}) | letters, (with_strikes(tuple(map(strike, SMOOTH_STRIKES)), scales), gasp)


# File name -> family, and the glyphs and changes for broken_fonts.font_bytes.
STRIKES = {
    "strike-scaled.ttf": ("Pillow WMF Strike Scaled", *_scaled_face()),
    "strike-qualities.ttf": ("Pillow WMF Strike Qualities", *_qualities_face()),
    **{
        f"strike-format-{suffix}.ttf": (family, *_format_face(index_format, image_format, absent))
        for suffix, (family, index_format, image_format, absent) in FORMATS.items()
    },
    **{f"strike-depth-{depth}.ttf": (f"Pillow WMF Strike Depth {depth}", *_depth_face(depth)) for depth in (2, 4, 8)},
    "strike-depth-pair.ttf": ("Pillow WMF Strike Depth Pair", *_pair_face()),
    "strike-large.ttf": ("Pillow WMF Strike Large", *_large_face()),
    "strike-shrunk.ttf": ("Pillow WMF Strike Shrunk", *_shrunk_face()),
    **{
        f"strike-smooth-{depth}-{suffix}.ttf": (f"Pillow WMF Smooth {depth} {family}", *_smooth_face(depth, *gasp))
        for depth in SMOOTH_DEPTHS
        for suffix, (family, *gasp) in SMOOTH_GASPS.items()
    },
}


@dataclass(frozen=True)
class Run:
    """A string drawn from its baseline origin at (x, y), in a face at an em of ``height`` pixels, with the font's
    other fields as given; ``world`` sets a world transform (m11, m12, m21, m22) about (x, y), and the text is then
    drawn at the logical origin in GM_ADVANCED."""

    x: int
    y: int
    face: str
    height: int
    text: str
    width: int = 0
    escapement: int = 0
    quality: int = NONANTIALIASED
    weight: int = 400
    italic: int = 0
    opaque: bool = False
    world: tuple | None = None
    layout: int = 0


# Faces without strikes the sheets draw beside them: those of broken_fonts.py and gray_reach_font.py.
PLAIN_FAMILIES = {
    "intact": "Pillow WMF Intact",
    "gray-reach": "Pillow WMF Gray Reach",
    "one-row": "Pillow WMF One Row",
    "five-row": "Pillow WMF Five Row",
}


def family_of(face):
    return PLAIN_FAMILIES.get(face) or STRIKES[f"strike-{face}.ttf"][0]


def draw(d, runs):
    d.add(fixed.SetBkColor(0xC0C0C0), fixed.SetTextAlign(TA_BASELINE))
    for run in runs:
        name = family_of(run.face).encode("utf-16-le").ljust(64, b"\0")
        logfont = LogFont(
            height=-run.height,
            width=run.width,
            escapement=run.escapement,
            orientation=run.escapement,
            weight=run.weight,
            italic=run.italic,
            quality=run.quality,
            face_name=name,
        )
        d.select(
            lambda slot, logfont=logfont: variable.ExtCreateFontIndirectW(
                slot, logfont, bytes(256) + struct.pack("<II", 0x08007664, 0)
            )
        )
        d.add(fixed.SetBkMode(OPAQUE if run.opaque else TRANSPARENT))
        if run.layout:
            # A mirrored DC (SetLayout's LAYOUT_RTL) for this run alone.
            d.add(fixed.SetLayout(run.layout), ext_text_w(d, run.x, run.y, run.text), fixed.SetLayout(0))
            continue
        if run.world is None:
            d.add(ext_text_w(d, run.x, run.y, run.text))
            continue
        d.add(fixed.SetWorldTransform(*map(float, run.world), float(run.x), float(run.y)))
        d.add(ext_text_w(d, 0, 0, run.text, mode=GM_ADVANCED))
        d.add(fixed.SetWorldTransform(1.0, 0.0, 0.0, 1.0, 0.0, 0.0))


def qualities_sheet():
    """The qualities face. Five rows of ABCD, transparent, at NONANTIALIASED, ANTIALIASED, CLEARTYPE, DEFAULT and
    CLEARTYPE_NATURAL quality, on baselines 14 to 86, 18 apart: at an em of 12 from x 2, of 20 from 34 (both
    strikes), and of 18 from 80 (lent from 20). Then, opaque on gray and NONANTIALIASED, on the baseline 112: GHGD at
    12 from 4, GHG at 15 (lent from 12) from 36, HGH at 12 from 72, and GHG at 12 in CLEARTYPE from 100.

    It tells which qualities draw a strike, whether its bitmaps are smoothed, whether D falls back to its outline
    beside them, and where the bitmaps sit: bearings, advances and the opaque cell, whether it follows the
    strike's line metrics and covers G's ink past its advance or H's above the cell.
    """
    runs = []
    for row, quality in enumerate((NONANTIALIASED, ANTIALIASED, CLEARTYPE, DEFAULT, CLEARTYPE_NATURAL)):
        y = 14 + 18 * row
        for x, height in ((2, 12), (34, 20), (80, 18)):
            runs.append(Run(x, y, "qualities", height, "ABCD", quality=quality))
    for x, height, text, quality in (
        (4, 12, "GHGD", NONANTIALIASED),
        (36, 15, "GHG", NONANTIALIASED),
        (72, 12, "HGH", NONANTIALIASED),
        (100, 12, "GHG", CLEARTYPE),
    ):
        runs.append(Run(x, 112, "qualities", height, text, quality=quality, opaque=True))
    return runs


def scaled_down_sheet():
    """The scaled face, transparent and NONANTIALIASED: ABCDEFPQ from x 2 at an em of 12, its strike's, then at 11,
    10, 9, 8, 7, 6, 5 and 4, and at 17, for which ``scaled_up_sheet`` has no room, all of which EBSC lends it to.
    The first baseline is 10, and each row's top, Q's scaled from 9 pixels above the baseline, is 3 pixels below
    the last one's bottom, F's scaled from 3 below.

    The blocks' sizes and places tell how the strike's metrics are scaled and rounded; P and Q, which source
    column and row each scaled one shows."""
    return _scaled_rows((12, 11, 10, 9, 8, 7, 6, 5, 4, 17))


def scaled_up_sheet():
    """As ``scaled_down_sheet``, at ems of 13, 14, 15, 16, 18 and 20, which EBSC lends the strike of 12 to; the
    first baseline is 11."""
    return _scaled_rows((13, 14, 15, 16, 18, 20))


def _scaled_rows(ems):
    runs, top = [], 1
    for em in ems:
        # Q reaches 9 pixels above the baseline at 12, and F 3 below.
        y = top + floor(Fraction(9 * em, 12) + Fraction(1, 2))
        runs.append(Run(2, y, "scaled", em, "ABCDEFPQ"))
        top = y + floor(Fraction(3 * em, 12) + Fraction(1, 2)) + 3
    return runs


# The transforms sheet's tiles, 32 pixels square, row by row: an offset of the origin in the tile, and the run's
# changes from BA at an em of 12, NONANTIALIASED and upright.
TRANSFORMS = (
    ((4, 20), {}),
    ((20, 28), {"escapement": 900}),
    ((28, 10), {"escapement": 1800}),
    ((8, 4), {"escapement": 2700}),
    ((6, 26), {"escapement": 450}),
    ((4, 20), {"weight": 700}),
    ((4, 20), {"italic": 1}),
    ((4, 24), {"weight": 700, "height": 18}),
    ((4, 20), {"height": 6, "world": (2, 0, 0, 2)}),
    ((20, 28), {"world": (0, -1, 1, 0)}),
    ((6, 24), {"world": (0.866, -0.5, 0.5, 0.866)}),
    ((28, 20), {"world": (-1, 0, 0, 1)}),
    ((2, 20), {"world": (Fraction(4, 3), 0, 0, 1)}),
    ((2, 20), {"width": 8}),
    ((4, 20), {"width": 6}),
    ((4, 8), {"world": (1, 0, 0, -1)}),
)


def transforms_sheet():
    """The qualities face, transparent and NONANTIALIASED: BA in tiles 32 pixels square, four to a row. Row one:
    upright at an em of 12, the strike's; at escapements of 900, 1800 and 2700. Row two: at an escapement of 450;
    simulated bold; simulated italic; simulated bold at an em of 18, lent from 20. Row three, in GM_ADVANCED: at an em
    of 6 under a world scale of 2; at 12 turned a quarter left, and 30 degrees left, by the world transform; and
    mirrored across by it. Row four: at 12 under a world scale of 4/3 across, in GM_ADVANCED, and at 12 with a
    requested width of 8, in GM_COMPATIBLE, both 16 pixels per em across, which EBSC lends the strike of 12 to; at
    12 with the natural width of 6 requested; and mirrored down by the world transform in GM_ADVANCED."""
    runs = []
    for tile, ((dx, dy), changes) in enumerate(TRANSFORMS):
        x, y = 32 * (tile % 4) + dx, 32 * (tile // 4) + dy
        changes = {"height": 12} | changes
        runs.append(Run(x, y, "qualities", text="BA", **changes))
    return runs


def formats_sheet():
    """The format faces, transparent and NONANTIALIASED, in two columns of six rows 21 apart, on baselines from 16:
    ABCD at an em of 12, the strike's, then at 16, which EBSC lends it to, 28 pixels on. The left column has index
    and image formats 1 and 1 (without D's bitmap), 1 and 2, 1 and 6, 1 and 7, 2 and 5, and 3 and 1; the right
    one 3 and 7, 4 and 1 (without B's), 4 and 7 (without B's), 5 and 5 (without B's), and composites of image
    formats 8 and 9.

    It tells which formats Windows reads, and whether a glyph without a bitmap in the strike falls back to its
    outline."""
    runs = []
    for index, suffix in enumerate(FORMATS):
        x, y = 2 + 64 * (index // 6), 16 + 21 * (index % 6)
        runs.append(Run(x, y, f"format-{suffix}", 12, "ABCD"))
        runs.append(Run(x + 28, y, f"format-{suffix}", 16, "ABCD"))
    return runs


def depths_sheet():
    """The depth faces at an em of 20, their strikes', transparent on white: ABC from x 2, 44 and 86 at
    NONANTIALIASED, ANTIALIASED and CLEARTYPE quality, on baselines 20, 50, 80 and 110 for depths of 2, 4 and 8 bits
    and the pair face.

    It tells whether Windows draws strikes of more than one bit a pixel, at which qualities, how it maps their
    levels, and which of two strikes of one size it takes."""
    runs = []
    for row, face in enumerate(("depth-2", "depth-4", "depth-8", "depth-pair")):
        for x, quality in ((2, NONANTIALIASED), (44, ANTIALIASED), (86, CLEARTYPE)):
            runs.append(Run(x, 20 + 30 * row, face, 20, "ABC", quality=quality))
    return runs


def cleartype_rows_sheet():
    """AB transparent on white at CLEARTYPE quality, on baselines 30, 70 and 110: in the qualities face, which has
    strikes at 12 and 20 but none at these ems, in the intact face (broken_fonts.py), which has neither strikes nor
    a gasp table, and in the gray reach face, whose gasp table asks for smoothing without SYMMETRIC_SMOOTHING; at
    ems of 13 from x 2, 21 from 30 and 27 from 70. Their outlines' horizontal edges fall between pixels.

    It tells at which ems and in which faces Windows smooths ClearType ink vertically (partial rows above and below
    the ink) or keeps whole rows: whether a face's own strikes, the size against 20 pixels, or its gasp table
    decide it."""
    runs = []
    for row, face in enumerate(("qualities", "intact", "gray-reach")):
        for x, height in ((2, 13), (30, 21), (70, 27)):
            runs.append(Run(x, 30 + 40 * row, face, height, "AB", quality=CLEARTYPE))
    return runs


def cleartype_strikes_sheet():
    """AB in the smooth faces, transparent on white, a row of 16 pixels each: those with strikes of one bit, without
    a gasp table, with one of version 0, and with one of version 1 without and with SYMMETRIC_SMOOTHING, then those
    with strikes of 4 bits. At CLEARTYPE quality at ems of 12 (a strike's), 13 (none's), 16 (lent by EBSC), 18 and 22
    (strikes'), then at CLEARTYPE_NATURAL at 12 and 18.

    It tells whether a strike, of the glyph drawn or of another, has GDI keep ClearType ink to whole rows."""
    runs = []
    for row, (depth, suffix) in enumerate((depth, suffix) for depth in SMOOTH_DEPTHS for suffix in SMOOTH_GASPS):
        x = 1
        for height, quality in (
            *((height, CLEARTYPE) for height in (12, 13, 16, 18, 22)),
            *((height, CLEARTYPE_NATURAL) for height in (12, 18)),
        ):
            runs.append(Run(x, 12 + 16 * row, f"smooth-{depth}-{suffix}", height, "AB", quality=quality))
            x += height + 2
    return runs


COS30, SIN30 = 0.8660254037844386, 0.5
LAYOUT_RTL = 1


def _turned(degrees):
    """The world transform (m11, m12, m21, m22) that turns text ``degrees`` anticlockwise on the page."""
    cosine, sine = cos(radians(degrees)), sin(radians(degrees))
    return (cosine, -sine, sine, cosine)


def shrunk_sheet():
    """Questions for Windows alone, transparent on white.

    Row one, NONANTIALIASED on the baseline 56: A bold at an em of 101 in the shrunk face from x 2, whose bold
    matrix scales to 99, which has a strike; then A in the shrunk face at its strikes' own ems, regular, 51 from 74
    and 99 from 98, to show its strikes are drawn, and A bold at 52 in the large face from 34 and in the shrunk
    face from 54. A strike's A is eight rows of stripes above the baseline; an outline's is a solid box that crosses
    it. Bold above 50 pixels per em takes a little off each axis's scale, and the strike is looked up at what each
    rounds to; one is found only where both round to the same em. Bold narrows the em across slightly more, so at
    101 the axes round to 100 and 99, and Windows fills the outlines; at 52 both round to 51, and it draws that
    strike, emboldened.

    Rows two and three, A in the intact face in CLEARTYPE, turned by the world transform, on the baselines 101 and
    126 from x 8, 38, 68 and 98: turned 30 degrees at ems of 16, 13, 17 and 18, then turned 20 degrees at 12 and 16
    and 45 degrees at 14 and 17. Their corners fall in different fractions of a sample, so where their ink lands
    tells how a turned glyph is placed.
    """
    runs = [Run(2, 56, "shrunk", 101, "A", weight=700)]
    runs += [Run(x, 56, face, 52, "A", weight=700) for x, face in ((34, "large"), (54, "shrunk"))]
    runs += [Run(x, 56, "shrunk", height, "A") for x, height in ((74, 51), (98, 99))]
    turns = ((30, 16), (30, 13), (30, 17), (30, 18), (20, 12), (20, 16), (45, 14), (45, 17))
    for number, (degrees, height) in enumerate(turns):
        x, y = 8 + 30 * (number % 4), 101 + 25 * (number // 4)
        runs.append(Run(x, y, "intact", height, "A", quality=CLEARTYPE, world=_turned(degrees)))
    return runs


def bold_cleartype_sheet():
    """Upright simulated bold in CLEARTYPE, transparent on white, in the one row face (broken_fonts.py), whose gasp
    table has GDI take one row of samples a pixel. Its A is a bar, its B a triangle; their edges fall in different
    fractions of a pixel. Bold widens the ink by a fiftieth of the em less half a hundredth, in whole pixels and
    truncated, plus one across, and by the same less one up.

    On the baseline 76, B at an em of 101 (two pixels up, three across) bold from x 2 and regular from 54; AB at 16
    (none up, one across) bold from 102 on the baseline 30 and regular on 56. On the baseline 124, AB at 61 (one up,
    two across) bold from x 2 and regular from 60. The bold B reaches past the font-wide bitmap, which cuts its
    columns before they are filtered.

    It tells how simulated bold widens ClearType samples: across from the bar's partly covered right edge and the
    triangle's slanted ones, and up from their tops and the triangle's apex.
    """
    runs = []
    for bold_x, height, text, y, plain_x, plain_y in (
        (2, 101, "B", 76, 54, 76),
        (102, 16, "AB", 30, 102, 56),
        (2, 61, "AB", 124, 60, 124),
    ):
        runs.append(Run(bold_x, y, "one-row", height, text, weight=700, quality=CLEARTYPE))
        runs.append(Run(plain_x, plain_y, "one-row", height, text, quality=CLEARTYPE))
    return runs


def bold_cleartype_five_sheet():
    """Upright simulated bold in CLEARTYPE, transparent on white, in the five row face (broken_fonts.py): the bar and
    triangle of the one row face without a gasp table, so that GDI takes five rows of samples a pixel. Each glyph
    is at least 49 rows of samples high, or its em above 24.

    AB at 30 bold from x 2 and regular from 34, and at 16 bold from 70 and regular from 98, on the baseline 26; B at
    61 bold from 2 and regular from 40 on the baseline 76; AB at 24 bold from 84 on the baseline 50 and regular from
    84 on 76; AB at 20 bold from 2 and regular from 34, and at 18 bold from 66 and regular from 96, on the baseline
    120.

    It tells how simulated bold widens ClearType samples taken five rows a pixel: across from the bar's right edge
    and the triangle's slanted ones, and whether it reaches up at all.
    """
    runs = []
    for bold_x, plain_x, y, plain_y, height, text in (
        (2, 34, 26, 26, 30, "AB"),
        (70, 98, 26, 26, 16, "AB"),
        (2, 40, 76, 76, 61, "B"),
        (84, 84, 50, 76, 24, "AB"),
        (2, 34, 120, 120, 20, "AB"),
        (66, 96, 120, 120, 18, "AB"),
    ):
        runs.append(Run(bold_x, y, "five-row", height, text, weight=700, quality=CLEARTYPE))
        runs.append(Run(plain_x, plain_y, "five-row", height, text, quality=CLEARTYPE))
    return runs


def bold_cleartype_turns_sheet():
    """Simulated bold in CLEARTYPE off the upright, transparent on white: AB at an em of 16, each bold run followed
    by a regular one.

    Row one: at escapement 900, running up from y 28, in the one row face (broken_fonts.py) from x 6 and 22 and in
    the five row face from 38 and 54; then at escapement 2700, running down from y 4, in the one row face from x
    74 and 90. Row two, on the baseline 58: italic in the one row face from x 2 and 34, then in the five row face from
    66 and 98. Row three: the page reflected across in the one row face on the baseline 90 from x 30 and 62, the
    text running left; then reflected down from 66 and 98 on the baseline 82. Row four, on the baseline 122: turned
    30 degrees by the world transform in the one row face from x 2 and 34, then in the five row face from 66 and 98.

    It tells which way simulated bold widens ClearType ink when the glyphs are turned, slanted or reflected, sampled
    once or five times a pixel down.

    Turned 30 degrees, the one row face's bold reaches past the font-wide bitmap, which cuts its columns before they
    are filtered.
    """
    runs = [
        Run(6, 28, "one-row", 16, "AB", weight=700, quality=CLEARTYPE, escapement=900),
        Run(22, 28, "one-row", 16, "AB", quality=CLEARTYPE, escapement=900),
        Run(38, 28, "five-row", 16, "AB", weight=700, quality=CLEARTYPE, escapement=900),
        Run(54, 28, "five-row", 16, "AB", quality=CLEARTYPE, escapement=900),
        Run(74, 4, "one-row", 16, "AB", weight=700, quality=CLEARTYPE, escapement=2700),
        Run(90, 4, "one-row", 16, "AB", quality=CLEARTYPE, escapement=2700),
        Run(2, 58, "one-row", 16, "AB", weight=700, quality=CLEARTYPE, italic=True),
        Run(34, 58, "one-row", 16, "AB", quality=CLEARTYPE, italic=True),
        Run(66, 58, "five-row", 16, "AB", weight=700, quality=CLEARTYPE, italic=True),
        Run(98, 58, "five-row", 16, "AB", quality=CLEARTYPE, italic=True),
        Run(30, 90, "one-row", 16, "AB", weight=700, quality=CLEARTYPE, world=(-1, 0, 0, 1)),
        Run(62, 90, "one-row", 16, "AB", quality=CLEARTYPE, world=(-1, 0, 0, 1)),
        Run(66, 82, "one-row", 16, "AB", weight=700, quality=CLEARTYPE, world=(1, 0, 0, -1)),
        Run(98, 82, "one-row", 16, "AB", quality=CLEARTYPE, world=(1, 0, 0, -1)),
        Run(2, 122, "one-row", 16, "AB", weight=700, quality=CLEARTYPE, world=_turned(30)),
        Run(34, 122, "one-row", 16, "AB", quality=CLEARTYPE, world=_turned(30)),
        Run(66, 122, "five-row", 16, "AB", weight=700, quality=CLEARTYPE, world=_turned(30)),
        Run(98, 122, "five-row", 16, "AB", quality=CLEARTYPE, world=_turned(30)),
    ]
    return runs


def checks_sheet():
    """Questions for Windows alone, transparent on white.

    Row one, on the baseline 20: AB in the large face, bold and NONANTIALIASED, at its strike's own em of 50 from
    x 2. It tells how far simulated bold shifts a strike's bitmap there. At 51 Windows fills the outlines instead,
    for a reason not yet read, so that em is left off.

    Row two, the qualities face at its strike's em of 20, NONANTIALIASED, on the baseline 50: AB on a page
    reflected across, from x 40 (the text runs left), and on a page reflected down from 46; then AB from 84 on a
    page 0.99875 as wide as high, an em of 19.975 by 20. Row three: AB from x 4 in a mirrored DC (LAYOUT_RTL), on
    the baseline 84. They tell how a strike's bitmaps sit on reflected and mirrored pages, and whether a slightly
    unequal em keeps the strike and its whole-em cell.

    Row four, the intact face at an em of 16, an outline face without strikes or gasp table, on the baseline 124:
    AB at escapement 900 in CLEARTYPE from x 10 and in ANTIALIASED from 30, then AB turned 30 degrees by the world
    transform in ANTIALIASED from 88. They tell how turned text is smoothed. Turned 30 degrees in CLEARTYPE,
    Windows puts the first glyph's ink a row lower than its outline gives, for a reason not yet read, so that run
    is left off.
    """
    runs = [Run(2, 20, "large", 50, "AB", weight=700)]
    runs += [
        Run(40, 50, "qualities", 20, "AB", world=(-1, 0, 0, 1)),
        Run(46, 50, "qualities", 20, "AB", world=(1, 0, 0, -1)),
        Run(84, 50, "qualities", 20, "AB", world=(0.99875, 0, 0, 1)),
        Run(4, 84, "qualities", 20, "AB", layout=LAYOUT_RTL),
    ]
    runs += [
        Run(x, 124, "intact", 16, "AB", escapement=900, quality=quality)
        for x, quality in ((10, CLEARTYPE), (30, ANTIALIASED))
    ]
    runs.append(Run(88, 124, "intact", 16, "AB", quality=ANTIALIASED, world=(COS30, -SIN30, SIN30, COS30)))
    return runs


SHEETS = {
    "qualities": qualities_sheet,
    "scaled-down": scaled_down_sheet,
    "scaled-up": scaled_up_sheet,
    "transforms": transforms_sheet,
    "formats": formats_sheet,
    "depths": depths_sheet,
    "cleartype-rows": cleartype_rows_sheet,
    "cleartype-strikes": cleartype_strikes_sheet,
    "checks": checks_sheet,
    "shrunk": shrunk_sheet,
}


def cases():
    for name, runs in SHEETS.items():
        d = Drawing(128)
        draw(d, runs())
        yield f"emf-font-strike-{name}", d.metafile()
