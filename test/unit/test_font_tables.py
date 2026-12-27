"""Reading fonts without glyph names gives what fontTools reads with them."""

import pickle
import struct
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTCollection, TTFont, newTable
from fontTools.ttLib.tables._c_m_a_p import CmapSubtable
from fontTools.ttLib.tables._n_a_m_e import makeName, table__n_a_m_e
from fontTools.ttLib.tables.DefaultTable import DefaultTable

from pillow_wmf import Font, FontFace, SystemFontCollection
from pillow_wmf import font_tables as tables
from pillow_wmf.binary import FormatError
from pillow_wmf.font_tables import reading_font
from pillow_wmf.system_fonts import Coverage

FONTS = Path(__file__).parents[1] / "fonts"
PACKAGED = Path(tables.__file__).parent / "fonts"
OUTLINES = (
    *sorted(FONTS.glob("*.[ot]tf")),
    PACKAGED / "symbol/PillowWMFSymbol.ttf",
    PACKAGED / "liberation/LiberationSans-Regular.ttf",
)


@pytest.mark.parametrize("path", OUTLINES, ids=lambda path: path.name)
def test_numbers_stand_for_names(path):
    with TTFont(path) as named, tables.NumberedFont(path) as numbered:
        index = named.getGlyphID
        assert {code: index(name) for code, name in (named.getBestCmap() or {}).items()} == (
            numbered.getBestCmap() or {}
        )
        assert {index(name): value for name, value in named["hmtx"].metrics.items()} == numbered["hmtx"].metrics
        post = named["post"]
        assert tables.post_header(numbered) == ((post.underlinePosition, post.underlineThickness), post.isFixedPitch)
        assert tables.has_symbol_map(numbered) == any(
            (table.platformID, table.platEncID) == (3, 0) for table in named["cmap"].tables
        )


CLASSES = ("usWeightClass", "usWidthClass", "sFamilyClass", "fsSelection")


def listed(file, index=0):
    """What a listed font says of its names and classes, and what fontTools reads in full."""
    with tables.ListedFont.read(file, index) as lean, TTFont(file, fontNumber=index) as full:
        tags = list(full.reader.tables)
        for font in lean, full:
            kept = [name for name in font["name"].names if name.nameID in tables.ListedFont.NAMES]
            records = [(n.nameID, n.platformID, n.platEncID, n.langID, n.toBytes()) for n in kept]
            names = [font["name"].getDebugName(number) for number in sorted(tables.ListedFont.NAMES)]
            names += [name.toUnicode(errors="replace") for name in kept]
            classes = [getattr(font["OS/2"], name) for name in CLASSES]
            yield records, names, classes, [tag in font for tag in (*tags, "none")]


@pytest.mark.parametrize("path", OUTLINES, ids=lambda path: path.name)
def test_a_listed_font_has_the_names_and_classes_of_the_whole(path):
    with path.open("rb") as file:
        lean, full = listed(file)
    assert lean == full


@pytest.mark.parametrize(
    "name",
    (
        (3, 1, "Déjà \U0001f600".encode("utf-16-be")),
        (3, 1, b"\0A\0B\0"),
        (3, 1, b"\0\0\0A\0\0\0B"),
        (3, 1, b"\xd8\0\0A"),
        (3, 3, "中".encode("gb2312")),
        (3, 1, b""),
        (1, 0, b"\x8eA"),
        (0, 3, b"\0A"),
    ),
)
def test_a_listed_name_reads_as_fonttools_reads_it(name):
    platform, encoding, data = name
    whole = makeName(data, 1, platform, encoding, 0x409)
    listed = tables.ListedName(data, 1, platform, encoding, 0x409)
    assert listed.toUnicode("replace") == whole.toUnicode("replace")
    names = table__n_a_m_e()
    names.names = [whole]
    assert tables.ListedNames([listed]).getDebugName(1) == names.getDebugName(1)


def test_a_cut_off_table_is_not_listed_from_what_is_left():
    data = (FONTS / "layout.ttf").read_bytes()
    with TTFont(BytesIO(data)) as font:
        end = max(font.reader.tables[tag].offset for tag in ("name", "OS/2", "post"))
    with pytest.raises(FormatError), reading_font(), tables.ListedFont.read(BytesIO(data[: end + 4]), 0) as font:
        font["name"], font["OS/2"], tables.post_header(font)


def test_the_fonts_of_a_collection_are_listed_one_by_one():
    collection, out = TTCollection(), BytesIO()
    collection.fonts = [TTFont(FONTS / name) for name in ("words-black.ttf", "layout.ttf")]
    collection.save(out)
    names = []
    for index in range(2):
        assert isinstance(tables.ListedFont.read(out, index), tables.ListedFont)
        lean, full = listed(out, index)
        assert lean == full
        names.append(lean[1])
    assert names[0] != names[1]


@pytest.mark.parametrize("flavor", ("woff", "gap before the names"))
def test_a_listed_font_of_another_layout_is_read_in_full(flavor):
    out = BytesIO()
    with TTFont(FONTS / "layout.ttf") as font:
        if flavor == "woff":
            font.flavor = flavor
        else:
            data = font.getTableData("name")
            count, start = struct.unpack_from(">2H", data, 2)
            table = DefaultTable("name")
            table.data = struct.pack(">3H", 0, count, start + 4) + data[6:start] + bytes(4) + data[start:]
            font["name"] = table
        font.save(out)
    lean, full = listed(out)
    assert lean == full and lean[0]


@pytest.mark.parametrize("path", OUTLINES, ids=lambda path: path.name)
def test_black_boxes_by_glyph(path):
    face = FontFace.from_path(path)
    with TTFont(path) as font:
        for index, name in enumerate(font.getGlyphOrder()):
            if "glyf" in font:
                glyph = font["glyf"][name]
                box = (glyph.xMin, glyph.yMin, glyph.xMax, glyph.yMax) if glyph.numberOfContours else None
            else:
                from fontTools.pens.boundsPen import BoundsPen

                pen = BoundsPen(glyphs := font.getGlyphSet())
                glyphs[name].draw(pen)
                box = pen.bounds and tuple(map(round, pen.bounds))
            assert (index in face.ink_spans) == (box is not None)
            if box is None:
                assert face.ink_spans.get(index) is None and face.ink_heights.get(index, "none") == "none"
                continue
            left, bottom, right, top = box
            # Of PostScript outlines Windows measures the ink itself.
            bearing = font["hmtx"][name][1] if "glyf" in font else left
            assert face.ink_spans[index] == (bearing, bearing + right - left)
            assert face.ink_heights[index] == (bottom, top)
    assert face.ink_spans.get(1 << 20) is None and face.ink_spans.get(-1) is None
    with pytest.raises(KeyError):
        face.ink_heights[1 << 20]
    copied = pickle.loads(pickle.dumps(face))
    assert copied.ink_spans.get(1) == face.ink_spans.get(1) and copied.hinted == face.hinted


@pytest.mark.parametrize("tag, name", [("glyf", "weights.ttf"), ("CFF ", "cff.otf"), ("CFF2", "weights.otf")])
@pytest.mark.parametrize("flavor", [None, "woff"])
def test_outlines_are_read_where_the_font_has_them(tag, name, flavor):
    with TTFont(FONTS / name) as font:
        font.flavor = flavor
        font.save(file := BytesIO())
    data = file.getvalue()
    with TTFont(BytesIO(data), lazy=True) as font:
        held, start, length = tables.table_place(font, tag)
        assert (held is data) == (flavor is None)
        assert held[start : start + length] == font.reader[tag]


def test_a_part_reads_as_a_file():
    part, file = tables._Part(b"-abcdef-", 1, 6), BytesIO(b"abcdef")
    for place, size in ((0, 2), (4, 9), (6, 1), (8, 1), (8, -1), (1, -1)):
        part.seek(place)
        file.seek(place)
        assert (part.read(size), part.tell()) == (file.read(size), file.tell())


def test_instructions_at_the_end_of_a_glyph():
    def glyph(contours, *words, tail=b""):
        return struct.pack(f">5h{len(words)}H", contours, 0, 0, 9, 9, *words) + tail

    assert tables._instructions(glyph(1, 3, 2, tail=b"\1\2"))
    assert not tables._instructions(glyph(1, 3, 0, tail=b"\1\2"))
    assert not tables._instructions(b"") and not tables._instructions(glyph(0, 0))
    # Two components: the first with word offsets and a 2x2 matrix, the second with two scales.
    first, second = (0x20 | 0x80 | 1, 5, 0, 0, 1, 2, 3, 4), (0x40, 6, 0, 1, 2)
    assert not tables._instructions(glyph(-1, *first, *second))
    assert tables._instructions(glyph(-1, 0x100 | first[0], *first[1:], *second, 1, tail=b"\7"))


def with_maps(*maps):
    """A font whose character maps are (platform, encoding, format, characters to glyph names)."""
    font = TTFont(FONTS / "layout.ttf")
    font["cmap"] = table = newTable("cmap")
    table.tableVersion, table.tables = 0, []
    for platform, encoding, kind, characters in maps:
        part = CmapSubtable.newSubtable(kind)
        part.platformID, part.platEncID, part.language, part.cmap = platform, encoding, 0, characters
        table.tables.append(part)
    return font


SCATTERED = {code: name for code, name in zip((65, 66, 67, 70, 90, 91, 200, 0xFFFE), "ABABBABA", strict=True)}


@pytest.mark.parametrize(
    ("maps", "expected"),
    [
        ([(3, 1, 4, SCATTERED)], set(SCATTERED)),
        ([(3, 1, 4, {65: "A"}), (3, 10, 12, {66: "B", 0x1F600: "A", 0x1F601: "B"})], {66, 0x1F600, 0x1F601}),
        ([(0, 3, 4, {65: "A"}), (3, 1, 4, {66: "B"})], {66}),
        ([(0, 4, 12, {65: "A"}), (3, 1, 4, {66: "B"})], {65}),
        ([(3, 0, 4, {0xF041: "A"})], set()),
        ([(0, 1, 6, {70: "A"})], {70}),
    ],
)
def test_the_characters_of_a_face(tmp_path, maps, expected):
    path = tmp_path / "maps.ttf"
    with_maps(*maps).save(path)
    (entry,) = SystemFontCollection(paths=[path]).inventory
    assert entry.usable and set(entry.coverage) == expected
    assert entry.symbol == any(platform == 3 and not encoding for platform, encoding, *_ in maps)


def test_characters_whose_glyph_is_missing_are_left_out():
    """In every way that a segment can come to glyph 0."""
    ends, starts, shifts, offsets = (12, 25, 32, 0xFFFF), (10, 20, 30, 0xFFFF), (-11 & 0xFFFF, 5, 1, 1), (0, 0, 4, 0)
    words = (*ends, 0, *starts, *shifts, *offsets, 7, 0, 0xFFFF)
    table = struct.pack(f">7H{len(words)}H", 4, 14 + 2 * len(words), 0, 8, 0, 0, 0, *words)
    assert set(Coverage.of_ranges(tables._segments(table))) == {10, 12, *range(20, 26), 30}
    assert tables._segments(table[:-2]) is None  # A glyph beyond the table.
    groups = struct.pack(">2H3I6I", 12, 0, 40, 0, 2, 5, 8, 0, 20, 21, 7)
    assert set(Coverage.of_ranges(tables._groups(groups))) == {6, 7, 8, 20, 21}
    overlapping = struct.pack(">2H3I6I", 12, 0, 40, 0, 2, 5, 8, 1, 8, 9, 7)
    assert tables._groups(overlapping) is None


def test_ranges_join():
    coverage = Coverage.of_ranges([(5, 9), (1, 3), (3, 4), (7, 12), (20, 20), (6, 8)])
    assert coverage == Coverage((1, 2, 3, *range(5, 12))) and len(coverage) == 10


def test_a_face_without_readable_characters_is_not_installed(tmp_path):
    good, bad = tmp_path / "b.ttf", tmp_path / "a.ttf"
    data = (FONTS / "layout.ttf").read_bytes()
    good.write_bytes(data)
    with TTFont(good) as font:
        at = font.reader.tables["cmap"].offset
    # An offset of the first character map beyond the table.
    bad.write_bytes(data[: at + 8] + b"\xff\xff\xff\xff" + data[at + 12 :])
    fonts = SystemFontCollection(paths=[good, bad])
    unusable, usable = fonts.inventory
    assert unusable.path == bad and not unusable.usable and not len(unusable.coverage) and usable.usable
    # A serif one, as the bundled Liberation Sans comes before other families for sans serif text.
    face = fonts.resolve(Font(face_name=b"Unavailable", pitch_and_family=0x12))
    assert face.data == data and not fonts._load(unusable)


@pytest.mark.parametrize("damage", [b"\x7f\xff", b"\xff\x00"])
def test_a_face_with_damaged_glyphs_gives_way_to_another(tmp_path, damage):
    path = tmp_path / "damaged.ttf"
    data = (FONTS / "layout.ttf").read_bytes()
    with TTFont(FONTS / "layout.ttf") as font:
        at = font.reader.tables["glyf"].offset
    path.write_bytes(data[:at] + damage + data[at + 2 :])
    fonts = SystemFontCollection(paths=[path])
    assert fonts.resolve(Font(face_name=b"Pillow WMF Test")).family == "Liberation Sans"


@pytest.mark.parametrize(
    ("name", "character"),
    [("layout", 32), ("bidi", 0x1F), ("returns", 10), ("controls", 3), ("gaps", 2), ("symbols", 0xF020)],
)
def test_the_first_character_of_a_face_is_its_break(name, character):
    # Two further on if it is one of the first two, and the space if it lies past the single bytes.
    assert FontFace.from_path(FONTS / f"{name}.ttf").break_character == character
