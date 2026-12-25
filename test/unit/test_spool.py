"""Print spool files, whose pages are frames, drawn with the fonts that the file has for them."""

import pickle
import random
import subprocess
import sys
import tracemalloc
from contextlib import suppress
from io import BytesIO
from itertools import accumulate, pairwise
from pathlib import Path
from struct import iter_unpack, pack, unpack_from
from types import SimpleNamespace

import pytest
from fontTools.cffLib import SubrsIndex
from fontTools.misc.psCharStrings import T2CharString
from fontTools.ttLib import TTCollection, TTFont
from fontTools.ttLib.sfnt import SFNTReader, SFNTWriter
from fontTools.ttLib.tables._g_l_y_f import Glyph, GlyphComponent
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from pillow_wmf import (
    FontCollection,
    FontFace,
    FontRequest,
    FormatError,
    Limits,
    Metafile,
    RasterContext,
    Recorder,
    RecordingContext,
    SystemFontCollection,
    emfplus,
    font_tables,
    play,
    render,
    wrapped,
)
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emf import spool
from pillow_wmf.font_subset import PartialFont
from pillow_wmf.playback import PlaybackError
from pillow_wmf.plugin import EmfImageFile, WmfImageFile

FONTS = Path(__file__).parents[1] / "fonts"
METAFILE, ENGINE_FONT, DEVMODE, TYPE1_FONT, PRESTARTPAGE, DESIGNVECTOR, SUBSET_FONT, DELTA_FONT = range(1, 9)
FORM_METAFILE, BW_METAFILE, BW_FORM_METAFILE, METAFILE_DATA, METAFILE_EXT, BW_METAFILE_EXT = range(9, 15)
DATA_KINDS = METAFILE, FORM_METAFILE, BW_METAFILE, BW_FORM_METAFILE, METAFILE_DATA
OUTSIDE = "attempt to seek outside sequence"


def aligned(data, size=4):
    return data.ljust(-(-len(data) // size) * size, b"\0")


def record(kind, data):
    return pack("<2I", kind, len(data)) + aligned(data)


def spooled(*records, document="A document", port="Ne02:"):
    names = [(name + "\0").encode("utf-16-le") if name else b"" for name in (document, port)]
    places = [16 if names[0] else 0, 16 + len(names[0]) if names[1] else 0]
    text = aligned(b"".join(names))
    return pack("<4I", 0x10000, 16 + len(text), *places) + text + b"".join(records)


def printed(data, kind=METAFILE_DATA, paper=bytes(220), found=BW_METAFILE_EXT):
    """The records of a page as Windows 2000 and later write them."""
    page = record(kind, data) + record(DEVMODE, paper)
    return page + pack("<IIQ", found, 8, len(page))


def drawing(size=(50, 40), color=0x3060C0, comments=()):
    """A page of its own size in pixels of the reference device."""
    recorder = Recorder("emf")
    for comment in comments:
        recorder.gdi_comment(comment)
    recorder.select_object(recorder.create_brush(0, color, 0))
    recorder.rectangle(0, 0, *size)
    recorder.rectangle(5, 4, 20, 15)
    return recorder.to_bytes()


def writing(text, family, *fonts, size=(120, 40)):
    """A page with text, and the font records that are in it."""
    recorder = Recorder("emf")
    if fonts:
        recorder.gdi_comment(pack("<I", 0) + b"FNOT" + b"".join(fonts))
    recorder.rectangle(0, 0, *size)
    recorder.select_object(recorder.create_font(FontRequest(height=-24, face_name=family)))
    recorder.text_out(4, 4, text)
    return recorder.to_bytes()


PAGES = drawing(), drawing((90, 30), 0x00FF00), drawing((20, 70), 0xFF0000)
FILE = spooled(*map(printed, PAGES))


def shown(image):
    """The pixels of an image as it is now."""
    return image.size, image.convert("RGB").tobytes()


def alone(page, **options):
    with Image.open(BytesIO(page)) as image:
        image.load(**options)
        return shown(image)


def test_each_page_is_a_frame():
    with Image.open(BytesIO(FILE)) as image:
        assert (image.format, image.n_frames, image.is_animated, image.tell()) == ("EMF", 3, True, 0)
        assert image.get_format_mimetype() == "image/emf"
        for number, page in enumerate(PAGES):
            image.seek(number)
            with Image.open(BytesIO(page)) as expected:
                assert (image.tell(), image.size, image.info) == (number, expected.size, expected.info)
            assert shown(image) == alone(page)
        assert [shown(frame) for frame in ImageSequence.Iterator(image)] == [alone(page) for page in PAGES]
        for number in (2, 0, 1):
            image.seek(number)
            assert shown(image) == alone(PAGES[number])


@pytest.mark.parametrize("names", [{}, {"document": ""}, {"port": ""}, {"document": "", "port": ""}])
@pytest.mark.parametrize("kind", DATA_KINDS)
def test_every_kind_of_page(kind, names):
    plain = record(kind, PAGES[0]), record(DEVMODE, b""), record(kind, PAGES[1])
    settings = record(PRESTARTPAGE, bytes(8)), record(0x14, b"job"), record(0x99, b"unknown")
    for records in (plain, [printed(page, kind) for page in PAGES[:2]], (*settings, *plain, *settings)):
        with Image.open(BytesIO(spooled(*records, **names))) as image:
            assert [shown(frame) for frame in ImageSequence.Iterator(image)] == [alone(page) for page in PAGES[:2]]


def test_a_record_ends_at_a_multiple_of_four():
    page = PAGES[0] + b"\0"
    with Image.open(BytesIO(spooled(record(METAFILE_DATA, page), record(METAFILE_DATA, PAGES[1])))) as image:
        assert image.n_frames == 2


def test_a_file_with_one_page_is_as_a_plain_emf(tmp_path):
    path = tmp_path / "00002.SPL"
    path.write_bytes(spooled(printed(PAGES[0])))
    with Image.open(path) as image:
        assert (image.n_frames, image.is_animated) == (1, False)
        file = image.fp
        assert shown(image) == alone(PAGES[0])
        assert file.closed
        assert (image.n_frames, image.tell()) == (1, 0)
        image.seek(0)
        with pytest.raises(EOFError, match=OUTSIDE):
            image.seek(1)


def test_a_plain_emf_has_one_frame():
    with Image.open(BytesIO(PAGES[0])) as image:
        assert (image.n_frames, image.is_animated, image.tell()) == (1, False, 0)
        image.seek(0)
        with pytest.raises(EOFError, match=OUTSIDE):
            image.seek(1)
        assert len(list(ImageSequence.Iterator(image))) == 1


def test_options_hold_for_the_page_that_is_loaded():
    with Image.open(BytesIO(FILE)) as image:
        image.load(size=(33, 22), transparent=True)
        assert (image.size, image.mode) == ((33, 22), "RGBA")
        image.seek(1)
        with Image.open(BytesIO(PAGES[1])) as expected:
            assert (image.size, image.mode, image.info) == (expected.size, "RGB", expected.info)
        image.load(dpi=300)
        assert image.info["dpi"] == pytest.approx((300, 300), rel=0.02)
        image.seek(0)
        assert shown(image) == alone(PAGES[0])
        # Going to the same page again leaves it as it is.
        image.seek(1)
        image.load(size=(9, 8))
        image.seek(1)
        assert image.size == (9, 8)


def test_a_page_that_is_not_there_leaves_the_image_as_it_is():
    with Image.open(BytesIO(FILE)) as image:
        image.seek(1)
        before = shown(image)
        for number in (3, 99, -1):
            with pytest.raises(EOFError, match=OUTSIDE):
                image.seek(number)
            assert image.tell() == 1
            assert shown(image) == before


def test_the_file_stays_open_for_the_other_pages(tmp_path):
    path = tmp_path / "00003.spl"
    path.write_bytes(FILE)
    image = Image.open(path)
    file = image.fp
    image.load()
    assert not file.closed
    copied = image.copy()
    assert not hasattr(copied, "n_frames")
    restored = pickle.loads(pickle.dumps(image))
    assert (shown(restored), restored.n_frames, restored.tell()) == (shown(image), 1, 0)
    image.close()
    assert file.closed
    assert shown(copied) == alone(PAGES[0])
    with pytest.raises(ValueError, match="Operation on closed image"):
        image.seek(1)


def test_a_stream_of_the_caller_stays_open():
    for data in (FILE, spooled(printed(PAGES[0]))):
        stream = BytesIO(data)
        with Image.open(stream) as image:
            image.load()
        assert not stream.closed


def test_render_and_play_take_a_page():
    for number, page in enumerate(PAGES):
        assert render(FILE, (60, 50), page=number) == render(page, (60, 50))
        for playback in ("gdi", "gdi+"):
            expected = render(page, (60, 50), playback=playback)
            assert render(FILE, (60, 50), page=number, playback=playback) == expected
        contexts = [RasterContext(60, 50) for _ in range(2)]
        play(FILE, contexts[0], page=number)
        play(page, contexts[1])
        assert contexts[0].image == contexts[1].image
        recorders = [Recorder("emf") for _ in range(2)]
        play(FILE, recorders[0], page=number)
        play(page, recorders[1])
        assert recorders[0].to_bytes() == recorders[1].to_bytes()
    assert render(FILE, (60, 50)) == render(PAGES[0], (60, 50))


@pytest.mark.parametrize("page", [1, 3, -1])
def test_a_page_that_does_not_exist(page):
    metafile = Metafile.from_bytes(PAGES[0])
    for source in (PAGES[0], spooled(printed(PAGES[0])), *([FILE] if page != 1 else [])):
        with pytest.raises(EOFError, match=OUTSIDE):
            render(source, (9, 9), page=page)
        with pytest.raises(EOFError, match=OUTSIDE):
            play(source, RasterContext(9, 9), page=page)
    with pytest.raises(EOFError, match=OUTSIDE):
        play(metafile, RasterContext(9, 9), page=page)


def test_a_metafile_is_the_first_page():
    assert Metafile.from_bytes(FILE) == Metafile.from_bytes(PAGES[0])
    assert Metafile.from_bytes(FILE).to_bytes() == PAGES[0]


# The fonts of the file.


def font(name):
    return (FONTS / f"{name}.ttf").read_bytes()


def engine_font(*files, padding=0):
    """The first file is at a multiple of 8 from the start of the spool file."""
    sizes = pack(f"<2I{len(files)}I", 0, len(files), *map(len, files))
    return record(ENGINE_FONT, sizes + bytes(padding) + b"".join(map(aligned, files)))


def tables(data):
    reader = SFNTReader(BytesIO(data))
    return {tag: reader[tag] for tag in reader.keys()}  # noqa: SIM118 - it is no mapping


def sfnt(tables):
    file = BytesIO()
    writer = SFNTWriter(file, len(tables))
    for tag, table in tables.items():
        writer[tag] = table
    writer.close()
    return file.getvalue()


def renamed(data, *names):
    """A font of other family names, each a pair of a language and a name; 0x409 is English."""
    with TTFont(BytesIO(data)) as font:
        table = font["name"]
        table.names = [entry for entry in table.names if entry.nameID not in (1, 4, 6, 16, 21)]
        for language, name in names:
            table.setName(name, 1, 3, 1, language)
        file = BytesIO()
        font.save(file)
    return file.getvalue()


def text_of(family, text, *faces, size=(120, 40)):
    """What a page looks like if these are the fonts of the host."""
    return render(writing(text, family), size, fonts=FontCollection(faces))


ACCENT = "Pillow WMF Accent"


def carried(data):
    """A page with a font of its own."""
    return spooled(printed(writing("AB12", ACCENT, engine_font(data))))


def no_fonts():
    return SystemFontCollection(paths=[])


@pytest.mark.parametrize("fonts", [FontCollection, no_fonts])
@pytest.mark.parametrize("playback", ["gdi", "gdi+"])
def test_a_page_is_drawn_with_the_fonts_in_the_file(fonts, playback):
    face = FontFace.from_path(FONTS / "accent.ttf")
    page = writing("AB12", ACCENT)
    expected = render(page, (120, 40), fonts=FontCollection([face]), playback=playback)
    assert expected != render(page, (120, 40), fonts=fonts(), playback=playback)
    for padding in (0, 4):
        file = spooled(printed(writing("AB12", ACCENT, engine_font(font("accent"), padding=padding))))
        collection = fonts()
        image = render(file, (120, 40), fonts=collection, playback=playback)
        assert image == expected
        assert image.info["wmf_font_substitutions"] == ()
        assert not collection.substitutions
        with Image.open(BytesIO(file)) as image:
            image.load(size=(120, 40), fonts=fonts(), playback=playback)
            assert image.tobytes() == expected.tobytes()
        # The collection of the caller doesn't have it afterwards.
        assert render(page, (120, 40), fonts=collection, playback=playback) != expected


def test_a_page_by_itself_is_drawn_without_its_fonts():
    """Windows does not look at the font records of an EMF that it plays, as the ``page-fonts`` sheets show too."""
    for playback in ("gdi", "gdi+"):
        page = writing("AB12", ACCENT, engine_font(font("accent")))
        drawn, plain = (
            render(file, (120, 40), fonts=FontCollection(), playback=playback)
            for file in (page, writing("AB12", ACCENT))
        )
        assert drawn == plain


def test_the_fonts_in_the_file_come_before_the_same_ones_of_the_host(tmp_path):
    """The file has the version that the document was made with."""
    path = tmp_path / "host.ttf"
    path.write_bytes(renamed(font("curves"), (0x409, ACCENT)))
    file = carried(font("accent"))
    expected = text_of(ACCENT, "AB12", FontFace.from_path(FONTS / "accent.ttf"))
    host = FontFace.from_path(path)
    assert text_of(ACCENT, "AB12", host) != expected
    collections = (
        FontCollection([host]),
        FontCollection([host], aliases={ACCENT: "Another"}),
        SystemFontCollection(paths=[path]),
    )
    for fonts in collections:
        assert render(file, (120, 40), fonts=fonts) == expected


def test_a_font_counts_from_its_page_on():
    """Later pages use the font of an earlier one, and a page before it has none yet."""
    plain = writing("AB12", ACCENT)
    page = writing("AB12", ACCENT, engine_font(font("accent")))
    expected = text_of(ACCENT, "AB12", FontFace.from_path(FONTS / "accent.ttf"))
    without = text_of(ACCENT, "AB12")
    file = spooled(printed(plain), printed(page), printed(plain))
    # Not in the order of the file, so that nothing is kept that a page hasn't.
    for number, drawn in ((2, expected), (0, without), (1, expected)):
        assert render(file, (120, 40), page=number, fonts=FontCollection()) == drawn
    with Image.open(BytesIO(file)) as image:
        for number, drawn in ((2, expected), (0, without), (1, expected), (0, without)):
            image.seek(number)
            image.load(size=(120, 40), fonts=FontCollection())
            assert image.tobytes() == drawn.tobytes()


def test_font_records_that_are_in_no_page():
    plain = printed(writing("AB12", ACCENT))
    expected = text_of(ACCENT, "AB12", FontFace.from_path(FONTS / "accent.ttf"))
    fonts = engine_font(font("accent"))
    for records in ((fonts, plain, plain), (plain, fonts, plain)):
        image = render(spooled(*records), (120, 40), page=1, fonts=FontCollection())
        assert image == expected


def collection_of(*fonts):
    collection = TTCollection()
    collection.fonts = [TTFont(BytesIO(data)) for data in fonts]
    file = BytesIO()
    collection.save(file)
    return file.getvalue()


@pytest.mark.parametrize(
    "several", [lambda *fonts: engine_font(*fonts), lambda *fonts: engine_font(collection_of(*fonts))]
)
def test_a_record_may_have_several_fonts(several):
    names = "accent", "curves", "composite"
    record = several(*map(font, names))
    for name in names:
        face = FontFace.from_path(FONTS / f"{name}.ttf")
        file = spooled(printed(writing("AB12", face.family, record)))
        assert render(file, (120, 40), fonts=FontCollection()) == text_of(face.family, "AB12", face)


@pytest.mark.parametrize("fonts", [FontCollection, no_fonts])
def test_a_font_is_found_by_its_names_in_all_languages(fonts):
    """A page asks for a font by the name that it has in the language of the system it was printed on."""
    data = renamed(
        font("accent"), (0x409, "English Name"), (0x412, "\ub9d1\uc740 \uace0\ub515"), (0x411, "\u660e\u671d")
    )
    names = "English Name", "\ub9d1\uc740 \uace0\ub515", "\u660e\u671d"
    pictures = [
        render(spooled(printed(writing("AB12", name, engine_font(data)))), (120, 40), fonts=fonts()) for name in names
    ]
    assert pictures == [text_of(ACCENT, "AB12", FontFace.from_path(FONTS / "accent.ttf"))] * 3


def test_a_font_of_the_file_is_drawn_into_every_target():
    file, page = carried(font("accent")), writing("AB12", ACCENT)
    face = FontFace.from_path(FONTS / "accent.ttf")

    def drawn(source, *faces):
        fonts = [FontCollection(faces) for _ in range(5)]
        raster = RasterContext(120, 40, fonts=fonts[0])
        graphics = emfplus.Graphics(120, 40, fonts=fonts[1])
        recorder = Recorder("emf", fonts=fonts[2])
        pair = RecordingContext(RasterContext(120, 40, fonts=fonts[3]), Recorder("emf", fonts=fonts[4]))
        for target in (raster, graphics, recorder, pair):
            play(source, target)
        assert [raster.fonts, graphics.fonts, graphics.text.fonts, recorder.fonts] == [
            fonts[0],
            fonts[1],
            fonts[1],
            fonts[2],
        ]
        assert [pair.drawing.fonts, pair.recorder.fonts] == fonts[3:]
        texts = [
            [item for item in target.records if type(item).__name__ != "Comment"]
            for target in (recorder, pair.recorder)
        ]
        return raster.image, graphics.image, pair.image, *texts

    assert drawn(file) == drawn(page, face) != drawn(page)
    # A recorder needs not be given fonts.
    bare = Recorder("emf")
    fonts = bare.fonts
    play(file, bare)
    assert bare.fonts is fonts


def test_the_fonts_are_put_back_after_an_error(monkeypatch):
    def broken(*args, **options):
        raise ZeroDivisionError

    monkeypatch.setattr("pillow_wmf.playing._play", broken)
    fonts = FontCollection()
    target = RasterContext(120, 40, fonts=fonts)
    with pytest.raises(ZeroDivisionError):
        play(carried(font("accent")), target)
    assert target.fonts is fonts


# Parts of fonts, as Windows' font packager makes them.

IN_DELTAS = {"head", "maxp", "hhea", "vhea", "cmap", "glyf", "LTSH", "hmtx", "vmtx", "hdmx", "loca"}
IDENTITY = b"font 001"


def part_of(data, characters, kind=1, long_offsets=False, identity=IDENTITY):
    """A subset (1) or a delta (2) of a font, with the glyphs of characters and what those are composed of."""
    whole = tables(data)
    with TTFont(BytesIO(data)) as source:
        names = {name for table in source["cmap"].tables for c, name in table.cmap.items() if chr(c) in characters}
        todo = [*names]
        while todo:
            glyph = source["glyf"][todo.pop()]
            for component in glyph.getComponentNames(source["glyf"]):
                if component not in names:
                    names.add(component)
                    todo.append(component)
        glyphs = sorted({0} | {source.getGlyphID(name) for name in names})
        for table in source["cmap"].tables:
            table.cmap = {c: name for c, name in table.cmap.items() if chr(c) in characters}
        cmap = source["cmap"].compile(source)
    (total,) = unpack_from(">H", whole["maxp"], 4)
    (long,) = unpack_from(">H", whole["head"], 50)
    places = unpack_from(f">{total + 1}{'I' if long else 'H'}", whole["loca"])
    places = [place if long else 2 * place for place in places]
    outlines = [whole["glyf"][places[glyph] : places[glyph + 1]] for glyph in glyphs]
    ends = [0, *accumulate(map(len, outlines))]
    parts = {tag: table for tag, table in whole.items() if kind == 1 or tag in IN_DELTAS} | {
        "cmap": cmap,
        "glyf": b"".join(outlines),
        "maxp": whole["maxp"][:4] + pack(">H", len(glyphs)) + whole["maxp"][6:],
        "head": whole["head"][:50] + pack(">H", long_offsets) + whole["head"][52:],
        "loca": pack(f">{len(ends)}{'I' if long_offsets else 'H'}", *(e if long_offsets else e // 2 for e in ends)),
        "dttf": pack(">IIHHHHH", 0x10000, 0x1234, total, glyphs[-1], kind, 0, len(glyphs))
        + pack(f">{len(glyphs)}H", *glyphs),
    }
    for metrics, header in (("hmtx", "hhea"), ("vmtx", "vhea")):
        if metrics in whole:
            (count,) = unpack_from(">H", whole[header], 34)
            pairs = [*iter_unpack(">Hh", whole[metrics][: 4 * count])]
            bearings = unpack_from(f">{total - count}h", whole[metrics], 4 * count)
            pairs += [(pairs[-1][0], bearing) for bearing in bearings]
            # The last long one stays for its advance, whether or not its glyph does.
            kept = sum(glyph < count for glyph in glyphs) + (count - 1 not in glyphs)
            entries = [pairs[glyph] for glyph in glyphs] + [(0xDEAD, 0x666)]
            parts[metrics] = b"".join(pack(">Hh", *pair) for pair in entries[:kept])
            parts[metrics] += b"".join(pack(">h", bearing) for _, bearing in entries[kept:-1])
            parts[header] = whole[header][:34] + pack(">H", kept)
    if "LTSH" in whole:
        parts["LTSH"] = pack(">HH", 0, len(glyphs)) + bytes(whole["LTSH"][4 + glyph] for glyph in glyphs)
    if "hdmx" in whole:
        _, records, size = unpack_from(">HHI", whole["hdmx"])
        compact = -(-(2 + len(glyphs)) // 4) * 4
        parts["hdmx"] = pack(">HHI", 0, records, compact)
        for at in range(8, 8 + records * size, size):
            line = whole["hdmx"][at : at + size]
            parts["hdmx"] += aligned(line[:2] + bytes(line[2 + glyph] for glyph in glyphs))
    return record(SUBSET_FONT if kind == 1 else DELTA_FONT, identity + sfnt(parts))


PARTS = [
    ("accent", "AB12"),
    ("digits-hinted", "18"),
    ("layout-hdmx", "AB"),
    ("layout-ltsh", "AB"),
    ("composite", "AB12"),
]
PARTS += [("upright", "A1B"), ("curves", "DO")]


@pytest.mark.parametrize("playback", ["gdi", "gdi+"])
@pytest.mark.parametrize("long_offsets", [False, True])
@pytest.mark.parametrize(("name", "text"), PARTS)
def test_a_subset_and_what_is_added_to_it_draw_as_the_whole_font(name, text, long_offsets, playback):
    data, face = font(name), FontFace.from_path(FONTS / f"{name}.ttf")
    subset = part_of(data, text[0], 1, long_offsets)
    deltas = [part_of(data, character, 2, long_offsets) for character in text[1:]]
    pages = [writing(text[:1], face.family, subset)]
    pages += [writing(text[: end + 2], face.family, delta) for end, delta in enumerate(deltas)]
    # A page without a font of its own.
    pages.append(writing(text[::-1], face.family))
    file = spooled(*map(printed, pages))
    with Image.open(BytesIO(file)) as image:
        for number, page in enumerate(pages):
            image.seek(number)
            image.load(size=(120, 40), fonts=FontCollection(), playback=playback)
            expected = render(page, (120, 40), fonts=FontCollection([face]), playback=playback)
            assert image.info["wmf_font_substitutions"] == ()
            assert image.tobytes() == expected.tobytes()


def by_glyph(data):
    """What a font has for each glyph, its characters, and the tables that are for all glyphs together."""
    whole = tables(data)
    with TTFont(BytesIO(data)) as source:
        order = source.getGlyphOrder()
        maps = {
            (table.platformID, table.platEncID): {c: source.getGlyphID(name) for c, name in table.cmap.items()}
            for table in source["cmap"].tables
        }
        entries = [
            [
                source["glyf"][name].compile(source["glyf"]),
                *(source[tag][name] for tag in ("hmtx", "vmtx") if tag in source),
                *(source["LTSH"].yPels[name] for tag in ("LTSH",) if tag in source),
                *([widths[name] for _, widths in sorted(source["hdmx"].hdmx.items())] if "hdmx" in source else ()),
            ]
            for name in order
        ]
    own = {"cmap", "glyf", "loca", "hmtx", "vmtx", "LTSH", "hdmx", "head", "hhea", "vhea"}
    return maps, entries, {tag: table for tag, table in whole.items() if tag not in own}


@pytest.mark.parametrize(("name", "text"), PARTS)
def test_the_parts_of_a_font_make_the_tables_of_the_whole(name, text):
    data = font(name)
    expected_maps, expected, others = by_glyph(data)
    characters = "".join(map(chr, sorted({character for glyphs in expected_maps.values() for character in glyphs})))
    parts = [part_of(data, characters[at::3], 2 if at else 1)[8 + len(IDENTITY) :] for at in range(3)]
    font_of_parts = PartialFont(parts[0]).with_delta(parts[1]).with_delta(parts[2])
    maps, entries, rest = by_glyph(font_of_parts.to_bytes())
    assert (maps, rest, len(entries)) == (expected_maps, others, len(expected))
    glyphs = {glyph for glyphs in maps.values() for glyph in glyphs.values()}
    assert {glyph: entries[glyph] for glyph in glyphs} == {glyph: expected[glyph] for glyph in glyphs}


# Type 1 fonts, which are in several files, and the designs of those with masters.


@pytest.fixture
def made(load_script):
    return SimpleNamespace(**load_script("type1_font.py"))


def type1_font(*files, padding=0, number=0):
    """A record of the files of Type 1 fonts, by where each of them ends."""
    ends = accumulate(map(len, files))
    return record(TYPE1_FONT, pack(f"<{2 + len(files)}I", number, len(files), *ends) + bytes(padding) + b"".join(files))


def checksum(data):
    total = 0
    for (word,) in iter_unpack("<I", data[: len(data) // 4 * 4]):
        total = (257 * total + word) % (1 << 32)
    return total


def design_of(font, *values, signature=0x08007664):
    """The record of a design. The font is told by its checksum, or by a number instead of one."""
    known = font if isinstance(font, int) else checksum(font)
    return record(DESIGNVECTOR, pack(f"<4I{len(values)}i", known, 5, signature, len(values), *values))


def ink(image):
    """The letters on a page, wherever they are."""
    page = image.convert("L").crop((1, 1, image.width - 1, image.height - 1))
    return shown(page.crop(ImageOps.invert(page).getbbox()))


@pytest.mark.parametrize("playback", ["gdi", "gdi+"])
def test_a_type_1_font_is_drawn_like_its_opentype_twin(made, playback):
    outlines, text, metrics = made.font_bytes(), made.font_bytes(text=True), made.metrics_bytes()
    twin = FontFace(made.twin_bytes())
    expected = render(writing("ABC", made.FAMILY), (120, 40), fonts=FontCollection([twin]), playback=playback)
    assert expected != render(writing("ABC", made.FAMILY), (120, 40), fonts=FontCollection(), playback=playback)
    for font in (
        type1_font(outlines, metrics),
        type1_font(metrics, outlines, number=7),
        type1_font(outlines, metrics, padding=4),
        type1_font(metrics, text),
    ):
        for file in (
            spooled(printed(writing("ABC", made.FAMILY, font))),
            spooled(font, printed(writing("ABC", made.FAMILY))),
        ):
            image = render(file, (120, 40), fonts=FontCollection(), playback=playback)
            assert image == expected
            assert image.info["wmf_font_substitutions"] == ()
    # Without its metrics it has the same letters, in a cell that is made out from its box.
    file = spooled(printed(writing("ABC", made.FAMILY, type1_font(outlines))))
    image = render(file, (120, 40), fonts=FontCollection(), playback=playback)
    assert image.info["wmf_font_substitutions"] == ()
    assert ink(image) == ink(expected)


@pytest.mark.parametrize(
    "style", [{"weight": 700}, {"italic": True}, {"height": -13}, {"width": 20}, {"escapement": 300}]
)
def test_a_type_1_font_in_other_styles(made, style):
    def page(*fonts):
        recorder = Recorder("emf")
        if fonts:
            recorder.gdi_comment(pack("<I", 0) + b"FNOT" + b"".join(fonts))
        recorder.select_object(recorder.create_font(FontRequest(**{"height": -40, "face_name": made.FAMILY} | style)))
        recorder.text_out(20, 60, "ABC")
        return recorder.to_bytes()

    expected = render(page(), (200, 130), fonts=FontCollection([FontFace(made.twin_bytes())]))
    font = type1_font(made.font_bytes(), made.metrics_bytes())
    assert render(spooled(printed(page(font))), (200, 130), fonts=FontCollection()) == expected


def test_several_type_1_fonts_in_a_record(made):
    families = "Pillow One", "Pillow Other"
    letters = made.GLYPHS, made.GLYPHS | {"A": made.GLYPHS["C"]}
    fonts = [made.font_bytes(glyphs, family=family) for glyphs, family in zip(letters, families, strict=True)]
    metrics = [made.metrics_bytes(family) for family in families]
    for files in ((fonts[0], metrics[0], fonts[1], metrics[1]), (*metrics, *fonts)):
        drawn = [drawn_without(spooled(printed(writing("ABC", family, type1_font(*files))))) for family in families]
        assert drawn[0] == text_of(families[0], "ABC", FontFace(made.twin_bytes(families[0])))
        assert drawn[0] != drawn[1]


def masters(made, *designs, font=None):
    font = font or type1_font(made.masters_bytes(), made.metrics_bytes(made.MASTERS_FAMILY))
    return spooled(printed(writing("AAA", made.MASTERS_FAMILY, font, *designs)))


def test_the_design_of_a_multiple_master_font(made):
    outlines, metrics = made.masters_bytes(), made.metrics_bytes(made.MASTERS_FAMILY)
    plain = drawn_without(masters(made))
    expected = drawn_without(masters(made, font=type1_font(made.masters_bytes(weights="[0 0 0 1]"), metrics)))
    assert plain != expected
    # Windows knows a font by its checksum, or only says that it is a Type 1 font. The last design counts.
    for known in (outlines, metrics, 1, 2):
        assert drawn_without(masters(made, design_of(known, 800, 700))) == expected
        assert drawn_without(masters(made, design_of(known, 200, 300), design_of(known, 800, 700))) == expected
    assert drawn_without(masters(made, design_of(outlines))) == plain


def test_a_design_that_cannot_be_had(made):
    outlines = made.masters_bytes()
    plain = shown(drawn_without(masters(made)))
    for design in (design_of(1, 800, 700, signature=1), record(DESIGNVECTOR, bytes(12)), design_of(1, *range(17))):
        assert (
            shown(drawn_without(masters(made, design), ("font 2 in the file", "The record of its design is damaged")))
            == plain
        )
    unknown = "design left out: no multiple master font in the file is the one that it is for"
    odd = "design of a font in the file left out: "
    for file, name, reason in (
        (masters(made, design_of(outlines[:-4], 800, 700)), "font 2 in the file", unknown),
        (masters(made, design_of(outlines, 800)), made.MASTERS_FAMILY, odd),
        (masters(made, design_of(outlines, 800, 700, 1)), made.MASTERS_FAMILY, odd),
    ):
        image = render(file, (120, 40), fonts=FontCollection())
        (found,) = image.info["wmf_font_substitutions"]
        assert found.requested == name
        assert found.reason.startswith(reason)
        assert shown(image) == plain


def test_the_design_of_a_font_with_a_master_between_the_others(made):
    metrics = made.metrics_bytes(made.MASTERS_FAMILY)

    def drawn(data, *designs):
        return drawn_without(masters(made, *designs, font=type1_font(data, metrics)))

    font = made.between_bytes()
    for design, weights in (
        ((800, 700), "[0 0 0 1 0]"),
        ((500, 500), "[0.1875 0.0625 0.1875 0.0625 0.5]"),
    ):
        assert drawn(font, design_of(font, *design)) == drawn(made.between_bytes(weights=weights)) != drawn(font)
    # A font that does not say it in a way that is understood keeps its own design, and that is reported.
    for procedures in (
        "",
        made.PROCEDURES.replace("2 mul", "2 mul (x) print"),
        made.PROCEDURES.replace("pop pop\n}", "pop\n}"),
    ):
        font = made.between_bytes(procedures)
        file = masters(made, design_of(font, 500, 500), font=type1_font(font, metrics))
        image = render(file, (120, 40), fonts=FontCollection())
        (found,) = image.info["wmf_font_substitutions"]
        assert found.requested == made.MASTERS_FAMILY
        assert found.reason.startswith("design of a font in the file left out: ")
        assert shown(image) == shown(drawn(font))


def test_a_type_1_font_whose_letters_are_lines(made):
    def drawn(**options):
        font = type1_font(made.font_bytes(**options), made.metrics_bytes())
        return drawn_without(spooled(printed(writing("ABC", made.FAMILY, font))))

    assert len({shown(drawn(**options)) for options in ({}, {"stroke": ""}, {"stroke": 20}, {"stroke": 60})}) == 4


def test_a_design_for_no_font_with_masters_is_reported():
    """Only Windows 2000 wrote designs, which had no variable fonts."""
    file = spooled(printed(writing("AB12", ACCENT, design_of(font("accent"), 400), engine_font(font("accent")))))
    image = render(file, (120, 40), fonts=FontCollection())
    (found,) = image.info["wmf_font_substitutions"]
    assert found.reason.startswith("design left out")
    assert shown(image) == shown(text_of(ACCENT, "AB12", FontFace.from_path(FONTS / "accent.ttf")))


def test_damaged_records_of_type_1_fonts(made):
    outlines, metrics = made.font_bytes(), made.metrics_bytes()
    whole = pack("<4I", 0, 2, len(outlines), len(outlines) + len(metrics)) + outlines + metrics
    damaged, cut = "The record of the font is damaged", "It is cut off"
    number = "font 1 in the file"
    for data, name, problem in (
        (b"", number, damaged),
        (bytes(8), number, damaged),
        (pack("<2I", 0, 0xFFFFFFFF), number, damaged),
        (pack("<4I", 0, 2, 9, 9) + bytes(9), number, damaged),
        (pack("<3I", 0, 1, 8) + b"a string", number, "It has no outlines"),
        (pack("<3I", 0, 1, len(metrics)) + metrics, number, "It has no outlines"),
        (whole[:-8], made.FAMILY, cut),
    ):
        file = spooled(printed(writing("ABC", made.FAMILY, record(TYPE1_FONT, data))))
        assert shown(drawn_without(file, (name, problem))) == shown(text_of(made.FAMILY, "ABC"))


def test_a_font_that_takes_too_long_to_read(made):
    file = spooled(printed(writing("ABC", made.FAMILY, type1_font(made.font_bytes()))))
    image = render(file, (120, 40), fonts=FontCollection(), limits=Limits(max_geometry_points=30))
    found = image.info["wmf_font_substitutions"][0]
    assert found.reason == "font in the file left out: It would take too long to read"


# What a file may have for a font, and cannot be drawn with.


def drawn_without(file, *left_out, page=0, fonts=None, size=(120, 40)):
    """Whether a page is drawn without some of its fonts, which are listed by name with the reason, and logged."""
    image = render(file, size, page=page, fonts=fonts or FontCollection())
    found = [(font.requested, font.reason) for font in image.info["wmf_font_substitutions"] if not font.selected]
    assert found == [(name, f"font in the file left out: {problem}") for name, problem in left_out]
    return image


def test_a_font_that_is_left_out_is_logged(caplog):
    font = type1_font(b"%!PS /FamilyName (Utopia) readonly def")
    file = spooled(printed(writing("AB12", ACCENT, font)))
    image = drawn_without(file, ("Utopia", "It has no glyphs"))
    assert shown(image) == shown(text_of(ACCENT, "AB12"))
    assert [message for message in caplog.messages if "Utopia" in message]
    caplog.clear()
    with Image.open(BytesIO(file)) as image:
        image.load(size=(120, 40), fonts=FontCollection())
        assert image.info["wmf_font_substitutions"][0].requested == "Utopia"
    assert [message for message in caplog.messages if "Utopia" in message]


def changed(name, tag, table=None):
    """A font with another table, or without it."""
    whole = tables(font(name))
    return sfnt({key: value for key, value in (whole | {tag: table}).items() if value is not None})


DAMAGED = {
    "the file is cut": lambda: font("accent")[:-40],
    "it is compressed": lambda: b"wOFF" + font("accent")[4:],
    "it is no font": lambda: b"no font",
    "it has no outlines": lambda: changed("accent", "glyf"),
    "it has no name": lambda: changed("accent", "name"),
    "it has no cell": lambda: (FONTS / "broken/no-cell.ttf").read_bytes(),
    "it has no metrics": lambda: changed("layout-hdmx", "hhea"),
    # With a font of the host, these are errors of the drawing.
    "the em is one that FreeType refuses": lambda: changed(
        "accent", "head", b"\0\1" + bytes(16) + b"\xff\xff" + bytes(34)
    ),
    "the widths are damaged": lambda: changed("layout-hdmx", "hdmx", b"\0\0\xff\xff\0\0\0\4" + bytes(8)),
    "the layout is damaged": lambda: changed("universal", "GSUB", b"\xff" * 10),
}


@pytest.mark.parametrize("playback", ["gdi", "gdi+"])
@pytest.mark.parametrize("damage", DAMAGED)
def test_a_damaged_font_is_left_out(damage, playback):
    file = spooled(printed(writing("AB12", ACCENT, engine_font(DAMAGED[damage]()))))
    image = render(file, (120, 40), fonts=FontCollection(), playback=playback)
    expected = render(writing("AB12", ACCENT), (120, 40), fonts=FontCollection(), playback=playback)
    assert shown(image) == shown(expected)
    left_out = [font for font in image.info["wmf_font_substitutions"] if not font.selected]
    assert len(left_out) == 1
    assert left_out[0].reason.startswith("font in the file left out: ")


@pytest.mark.parametrize("sizes", [(0, 1, 5000), (0, 0xFFFFFFFF), (0,)])
def test_a_damaged_font_record_is_left_out(sizes):
    file = spooled(printed(writing("AB12", ACCENT, record(ENGINE_FONT, pack(f"<{len(sizes)}I", *sizes)))))
    problem = "It is cut off" if len(sizes) == 3 else "The record of the font is damaged"
    assert shown(drawn_without(file, ("font 1 in the file", problem))) == shown(text_of(ACCENT, "AB12"))


def test_a_part_without_what_it_adds_to_is_left_out():
    data = font("accent")
    subset, delta, other = (part_of(data, *part) for part in (("A", 1), ("B", 2), ("B", 2, False, b"font 002")))
    missing = "The font that it adds to is missing"
    image = drawn_without(spooled(printed(writing("AB12", ACCENT, delta))), ("font 1 in the file", missing))
    assert shown(image) == shown(text_of(ACCENT, "AB12"))
    drawn_without(spooled(printed(writing("A", ACCENT, subset, other))), ("font 2 in the file", missing))


def test_a_damaged_part_leaves_the_others():
    data = font("accent")
    face = FontFace.from_path(FONTS / "accent.ttf")
    damaged = record(DELTA_FONT, IDENTITY + b"\0\1\0\0 no font")
    parts = part_of(data, "A"), damaged, part_of(data, "B", 2)
    file = spooled(*(printed(writing("AB"[: 1 + (number == 2)], ACCENT, part)) for number, part in enumerate(parts)))
    for page, text in enumerate(("A", "A", "AB")):
        image = render(file, (120, 40), page=page, fonts=FontCollection())
        assert shown(image) == shown(text_of(ACCENT, text, face))
        assert len(image.info["wmf_font_substitutions"]) == (page > 0)


def test_a_new_subset_takes_the_place_of_the_one_before():
    subsets = [part_of(font("accent"), "A"), part_of(font("composite"), "AB12")]
    families = [FontFace(font(name)).family for name in ("accent", "composite")]
    file = spooled(*(printed(writing("A", name, part)) for name, part in zip(families, subsets, strict=True)))
    file += printed(writing("A", families[0]))
    faces = [FontFace(font(name)) for name in ("accent", "composite")]
    assert render(file, (120, 40), page=1, fonts=FontCollection()) == text_of(families[1], "A", faces[1])
    assert render(file, (120, 40), page=2, fonts=FontCollection()) == text_of(families[0], "A")


def test_the_font_of_the_host_has_what_a_subset_lacks():
    page = writing("AB12", ACCENT, part_of(font("accent"), "A"))
    fonts = SystemFontCollection(paths=[FONTS / "accent.ttf"])
    expected = text_of(ACCENT, "AB12", FontFace.from_path(FONTS / "accent.ttf"))
    assert shown(render(spooled(printed(page)), (120, 40), fonts=fonts)) == shown(expected)


# Fonts that take more than their size says.


def nested(depth, times):
    """A font with a glyph that includes another so many times, which does the same."""
    with TTFont(BytesIO(font("composite"))) as source:
        glyf, last = source["glyf"], source.getBestCmap()[ord("A")]
        chain = [name for name in source.getGlyphOrder()[1:] if name != last][:depth] + [last]
        for inner, outer in pairwise(chain):
            glyph = Glyph()
            glyph.numberOfContours, glyph.components = -1, []
            glyph.xMin = glyph.yMin = glyph.xMax = glyph.yMax = 0
            for _ in range(times):
                component = GlyphComponent()
                component.glyphName, component.x, component.y, component.flags = inner, 1, 0, 2
                glyph.components.append(component)
            glyf.glyphs[outer] = glyph
        source.recalcBBoxes = False
        file = BytesIO()
        source.save(file)
    return file.getvalue()


def mapped(*groups):
    """A font whose character map is these groups of format 12."""
    table = pack(">2H2HI", 0, 1, 3, 10, 12) + pack(">2H3I", 12, 0, 16 + 12 * len(groups), 0, len(groups))
    return sfnt(tables(font("accent")) | {"cmap": table + b"".join(pack(">3I", *group) for group in groups)})


def with_names(count, size):
    entries = pack(">6H", 3, 1, 0x409, 1, size, 0) * count
    return sfnt(
        tables(font("accent")) | {"name": pack(">3H", 0, count, 6 + len(entries)) + entries + b"\0A" * (size // 2)}
    )


def variants(selectors, ranges):
    """A font with a map that has variants instead, the same characters for each selector."""
    size = 10 + 11 * selectors
    table = pack(">2H2HI", 0, 1, 3, 0, 12) + pack(">H2I", 14, size + 4 + 4 * ranges, selectors)
    table += b"".join((0xFE00 + number).to_bytes(3) + pack(">2I", size, 0) for number in range(selectors))
    return sfnt(tables(font("accent")) | {"cmap": table + pack(">I", ranges) + b"\0\0\x20\xff" * ranges})


def postscript(change=lambda top: None):
    """A variable font with PostScript outlines, its top dictionary changed. Also where the parts of that are."""
    with TTFont(FONTS / "styles.otf") as source:
        change(source["CFF2"].cff.topDictIndex[0])
        file = BytesIO()
        source.save(file)
    with TTFont(file) as saved:
        start = saved.reader.tables["CFF2"].offset
        places = {key: start + place for key, place in saved["CFF2"].cff.topDictIndex[0].rawDict.items() if place}
    return bytearray(file.getvalue()), start, places


def many_subroutines():
    data, start, _ = postscript()
    header, top = unpack_from(">BH", data, start + 2)
    data[start + header + top : start + header + top + 4] = pack(">I", 1 << 25)
    return bytes(data)


def many_parts():
    data, _, places = postscript()
    data[places["FDArray"] : places["FDArray"] + 4] = pack(">I", 1 << 25)
    return bytes(data)


def many_variations(times, items):
    """The store of the variations has the same ones again and again."""

    def change(top):
        regions = pack(">2H3h", 1, 1, 0, 0x4000, 0x4000)
        head = pack(">HIH", 1, 8 + 4 * times, times) + pack(">I", 8 + 4 * times + len(regions)) * times
        top.VarStore.data = head + regions + pack(">4H", items, 0, 1, 0) + bytes(items)
        top.VarStore.compile = lambda: None

    return bytes(postscript(change)[0])


HOSTILE = {
    "glyphs in glyphs": (lambda: nested(7, 30), "It has a glyph of too many components"),
    "characters": (lambda: mapped(*[(0, 0x10FFFF, 1)] * 1000), "Its characters are mapped more than once"),
    "variants": (lambda: variants(5, 1024), "Its characters are mapped more than once"),
    "names": (lambda: with_names(1000, 0xFFFE), "Its names are too long"),
    "subroutines": (many_subroutines, "Its outlines list more than they have"),
    "parts": (many_parts, "Its outlines list more than they have"),
    "variations": (lambda: many_variations(1000, 6000), "Its outlines vary in too many ways"),
}


def drawn_with_peak(data):
    """A page with the font, and the most memory that it took."""
    file = carried(data)
    drawn_without(carried(font("accent")))
    tracemalloc.start()
    image = render(file, (120, 40), fonts=FontCollection())
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return image, peak


@pytest.mark.parametrize("kind", HOSTILE)
def test_a_font_that_never_ends_is_left_out(kind):
    make, problem = HOSTILE[kind]
    image, peak = drawn_with_peak(make())
    assert image.info["wmf_font_substitutions"][0].reason == f"font in the file left out: {problem}"
    assert peak < 1 << 23


def upright_forms(coverage, times=1):
    """A font with so many lookups of so many parts for vertical text, all with the same glyphs."""
    script = pack(">H4s5H", 1, b"DFLT", 8, 4, 0, 0, 0xFFFF) + pack(">2H", 1, 0)
    feature = pack(f">H4s3H{times}H", 1, b"vert", 8, 0, times, *range(times))
    lookups = pack(f">H{times}H", times, *[2 + 2 * times] * times)
    lookups += pack(f">3H{times}H", 1, 0, times, *[6 + 2 * times] * times) + pack(">2Hh", 1, 6, 0) + coverage
    head = pack(">5H", 1, 0, 10, 10 + len(script), 10 + len(script) + len(feature))
    return changed("accent", "GSUB", head + script + feature + lookups)


@pytest.mark.parametrize(
    ("coverage", "times"),
    [(pack(">2H", 2, 60) + pack(">3H", 0, 0xFFFF, 0) * 60, 1), (pack(">2H", 1, 0), 200)],
    ids=["glyphs", "lists"],
)
def test_a_layout_that_never_ends_leaves_the_font_out(coverage, times, monkeypatch):
    monkeypatch.setattr(font_tables, "MOST_NAMED", 1 << 20)
    image, peak = drawn_with_peak(upright_forms(coverage, times))
    assert "has a damaged GSUB table" in image.info["wmf_font_substitutions"][0].reason
    assert peak < 1 << 26


def test_an_outline_that_never_ends_is_an_error():
    """The bounds of PostScript outlines are measured as they are needed, by calling their subroutines."""
    with TTFont(FONTS / "cff.otf") as source:
        top = source["CFF "].cff.topDictIndex[0]
        subroutines = SubrsIndex()
        subroutines.append(T2CharString(program=["return"]))
        for number in range(9):
            subroutines.append(T2CharString(program=[number - 107, "callsubr"] * 40 + ["return"]))
        name = source.getBestCmap()[ord("A")]
        outline = top.CharStrings[name]
        outline.private.Subrs = subroutines
        outline.setProgram([0, 0, "rmoveto", 500, "hlineto", 500, "vlineto", 9 - 107, "callsubr", "endchar"])
        source.recalcBBoxes = False
        file = BytesIO()
        source.save(file)
        number = source.getGlyphID(name)
    with pytest.raises(PlaybackError, match="has a damaged CFF table"):
        FontFace(file.getvalue()).ink_spans.get(number)


def test_a_glyph_may_have_many_components():
    data = nested(2, 30)
    family = FontFace(data).family
    drawn_without(spooled(printed(writing("A", family, engine_font(data)))))


@pytest.mark.parametrize("escapement", [0, 300])
@pytest.mark.parametrize("quality", [3, 4, 5])
def test_a_glyph_far_larger_than_its_font_says_is_refused(quality, escapement):
    with TTFont(FONTS / "layout-hdmx.ttf", recalcBBoxes=False) as source:
        glyph = source["glyf"][source.getBestCmap()[ord("A")]]
        glyph.coordinates = type(glyph.coordinates)(
            [(-16000, -16000), (-16000, 16000), (16000, 16000), (16000, -16000)]
        )
        glyph.endPtsOfContours, glyph.flags = [3], bytearray(b"\1" * 4)
        file = BytesIO()
        source.save(file)
    recorder = Recorder("emf")
    recorder.gdi_comment(pack("<I", 0) + b"FNOT" + engine_font(file.getvalue()))
    request = FontRequest(
        height=-300, quality=quality, escapement=escapement, face_name=FontFace(file.getvalue()).family
    )
    recorder.select_object(recorder.create_font(request))
    recorder.text_out(4, 4, "A")
    page = spooled(printed(recorder.to_bytes()))
    drawn_without(carried(font("accent")))
    tracemalloc.start()
    with pytest.raises(ResourceLimitError, match="Glyph pixel limit"):
        render(page, (120, 40), fonts=FontCollection())
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 1 << 24


def test_widths_that_overlap_are_refused():
    whole = tables(part_of(font("layout-hdmx"), "AB")[8 + len(IDENTITY) :])
    whole["hdmx"] = pack(">HHI", 0, 0xFFFF, 0) + whole["hdmx"][8:]
    file = spooled(printed(writing("AB", "Any", record(SUBSET_FONT, IDENTITY + sfnt(whole)))))
    (left_out, *_) = render(file, (120, 40), fonts=FontCollection()).info["wmf_font_substitutions"]
    assert left_out.reason.endswith("The widths in a part of a font are damaged")


# Limits.


def test_the_limit_of_bytes_is_for_each_page():
    longest = max(map(len, PAGES))
    limits = Limits(max_bytes=longest)
    assert len(FILE) > longest
    for number in range(3):
        assert render(FILE, (9, 9), page=number, limits=limits).size == (9, 9)
    short = Limits(max_bytes=longest - 1)
    number = [len(page) for page in PAGES].index(longest)
    with pytest.raises(ResourceLimitError, match="File byte limit"):
        render(FILE, (9, 9), page=number, limits=short)
    with Image.open(BytesIO(FILE)) as image:
        image.seek(number)
        with pytest.raises(OSError, match="File byte limit"):
            image.load(limits=short)


def test_the_fonts_have_a_limit_too():
    many = [engine_font(renamed(font("accent"), (0x409, f"Family {number}"))) for number in range(20)]
    file = spooled(printed(writing("AB12", "Family 7", *many)), printed(PAGES[0]))
    limits = Limits(max_bytes=1 << 20)
    assert len(file) < limits.max_bytes
    for page in (0, 1):
        with pytest.raises(
            ResourceLimitError, match=r"The fonts in the file take more than 1048576 bytes, which Limits"
        ):
            render(file, (120, 40), page=page, limits=limits)
    assert render(file, (120, 40), fonts=FontCollection()) == text_of(
        ACCENT, "AB12", FontFace.from_path(FONTS / "accent.ttf")
    )
    # Fonts without end that are all left out take time as well.
    empty = record(ENGINE_FONT, pack("<2I", 0, 5000) + bytes(4 * 5000))
    with pytest.raises(ResourceLimitError, match="The fonts in the file"):
        render(spooled(printed(writing("A", ACCENT, empty))), (120, 40))


# Cut and damaged files.


def test_a_file_that_ends_within_a_page_has_the_ones_before(caplog):
    first, second = (record(METAFILE_DATA, page) for page in PAGES[:2])
    file = spooled(first, second)
    start = len(file) - len(second)
    for end in range(start, len(file) + 1, 7):
        caplog.clear()
        cut = file[:end]
        with Image.open(BytesIO(cut)) as image:
            if end < start + 8:
                assert (image.n_frames, caplog.messages) == (1, [])
                continue
            assert image.n_frames == 1
            assert shown(image) == alone(PAGES[0])
            assert image.info["wmf_warning"] == "The file ends within page 2, which is left out"
            assert caplog.messages == [image.info["wmf_warning"]]
            with pytest.raises(EOFError, match=OUTSIDE):
                image.seek(1)
        assert render(cut, (9, 9)).info["wmf_warning"] == "The file ends within page 2, which is left out"
    # Only the page before the end says so.
    with Image.open(BytesIO(FILE[: len(FILE) - len(PAGES[2]) - 100])) as image:
        assert image.n_frames == 2
        assert ["wmf_warning" in frame.info for frame in map(loaded, ImageSequence.Iterator(image))] == [False, True]


def loaded(image):
    image.load()
    return image


def opened(data):
    """Whether a file is drawn, damaged or of an unknown format: nothing else may come of it."""
    try:
        # Pillow's plugin for icons has other errors for what is neither.
        with Image.open(BytesIO(data), formats=["EMF"]) as image:
            image.load(size=(9, 9))
        return "drawn"
    except UnidentifiedImageError:
        return "unknown"
    except OSError as error:
        assert "Cannot render" in str(error)
        return "damaged"


def test_a_first_page_that_is_cut_is_as_good_as_a_cut_emf():
    page = PAGES[0]
    file = spooled(record(METAFILE_DATA, page))
    start = len(file) - len(page)
    for end in range(start):
        assert opened(file[:end]) == "unknown"
    for end in range(0, len(page) + 1, 3):
        assert opened(file[: start + end]) == opened(page[:end])


def test_a_later_page_with_a_damaged_header():
    file = spooled(printed(PAGES[0]), printed(b"\1\0\0\0" + bytes(200)), printed(PAGES[2]))
    with Image.open(BytesIO(file)) as image:
        image.load()
        with pytest.raises(OSError, match="Cannot open page 2: No EMF header"):
            image.seek(1)
        assert (image.tell(), shown(image)) == (0, alone(PAGES[0]))
        image.seek(2)
        assert shown(image) == alone(PAGES[2])


def test_values_that_lie_give_the_usual_errors():
    file = carried(font("accent"))
    comment = file.index(b"FNOT")
    for at in (*range(0, file.index(b" EMF"), 4), *range(comment - 16, comment + 60, 4)):
        for value in (b"\0\0", b"\xff\xff", bytes(4), b"\xff\xff\xff\x7f", b"\0\0\0\x80", b"\xff" * 4):
            lie = file[:at] + value + file[at + len(value) :]
            if opened(lie) != "unknown":
                with Image.open(BytesIO(lie)) as image:
                    assert image.n_frames == 1
            with suppress(FormatError):
                Metafile.from_bytes(lie)


def test_nothing_is_allocated_by_a_size_that_lies():
    lies = [
        pack("<4I", 0x10000, 0xFFFFFFFC, 0, 0) + record(METAFILE_DATA, PAGES[0]),
        spooled(pack("<2I", METAFILE_DATA, 0xFFFFFFFF) + PAGES[0]),
        spooled(pack("<2I", ENGINE_FONT, 0xFFFFFFFF), printed(PAGES[0])),
        spooled(printed(PAGES[0]), pack("<2I", SUBSET_FONT, 0xFFFFFFFF)),
        spooled(printed(drawing(comments=[pack("<I4s5I", 0, b"FNOT", ENGINE_FONT, 12, 0, 1, 0xFFFFFFFF)]))),
    ]
    for lie in lies:
        first = opened(lie)
        tracemalloc.start()
        assert opened(lie) == first
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        assert peak < 1 << 19


# Other files.


def is_refused(data):
    for reader in (lambda: render(data, (9, 9)), lambda: Metafile.from_bytes(data)):
        with pytest.raises(FormatError):
            reader()
    for plugin in (WmfImageFile, EmfImageFile):
        with pytest.raises(SyntaxError):
            plugin(BytesIO(data))
    return True


class Counted(BytesIO):
    total = 0

    def read(self, size=-1):
        data = super().read(size)
        self.total += len(data)
        return data


def test_opening_reads_only_what_it_needs():
    big = spooled(printed(PAGES[0] + bytes(1 << 20)), printed(PAGES[1] + bytes(1 << 20)))
    stream = Counted(big)
    with Image.open(stream) as image:
        assert stream.total < 1000
        assert image.n_frames == 2
        image.seek(1)
        assert stream.total < 2000


def test_each_page_has_its_own_description():
    first, last = BytesIO(), BytesIO()
    Image.new("L", (3, 3)).save(first, "EMF", description=("Program", "First"))
    Image.new("L", (3, 3)).save(last, "EMF", description="Last")
    pages = first.getvalue(), PAGES[0], last.getvalue()
    with Image.open(BytesIO(spooled(*map(printed, pages)))) as image:
        assert image.info["description"] == ("Program", "First")
        image.seek(1)
        assert "description" not in image.info
        image.seek(2)
        assert image.info["description"] == ("pillow-wmf", "Last")
        image.load()
        assert image.info["description"] == ("pillow-wmf", "Last")


def test_other_files_are_turned_down_after_a_few_bytes():
    noise = random.Random(521)
    starts = b"", FILE[:16], FILE[:40], spooled(), spooled(record(DEVMODE, bytes(220))), spooled(record(1, bytes(40)))
    for start in starts:
        for _ in range(20):
            data = start + noise.randbytes(1 << 12)
            stream = Counted(data)
            with pytest.raises(SyntaxError):
                EmfImageFile(stream)
            assert stream.total < 3000
            assert is_refused(data)
    # The most that it takes: records without end, none of which is a page.
    stream = Counted(spooled() + record(DEVMODE, b"") * 100000)
    with pytest.raises(SyntaxError):
        EmfImageFile(stream)
    assert stream.total < 40000


def icon(*sizes):
    """An icon with pictures of 32 bits, as they were before PNG was allowed in them."""
    directory, pictures = pack("<3H", 0, 1, len(sizes)), b""
    for width, height in sizes:
        data = pack("<IiiHHIIiiII", 40, width, 2 * height, 1, 32, 0, 0, 0, 0, 0, 0)
        data += b"\x20\x40\x80\xff" * (width * height) + bytes(-(-width // 32) * 4 * height)
        directory += pack("<4B2H2I", width, height, 0, 0, 1, 32, len(data), 6 + 16 * len(sizes) + len(pictures))
        pictures += data
    return directory + pictures


def test_icons_stay_icons():
    """They start with the same four bytes."""
    looked_into = 0
    for count in range(1, 9):
        for size in ((16, 16), (32, 32), (48, 32), (16, 4), (4, 8)):
            data = icon(*[size] * count)
            looked_into += spool.accepts(data[:16])
            assert is_refused(data)
            with Image.open(BytesIO(data)) as image:
                assert (image.format, image.size) == ("ICO", size)
                assert image.convert("RGB").getpixel((1, 1)) == (0x80, 0x40, 0x20)
    assert looked_into


@pytest.mark.parametrize("before", ["", "Image.init(); ", "Image.preinit(); "])
def test_a_spool_file_is_no_icon(before):
    """Pillow's plugin for icons, which may be there before, would come to an error."""
    code = f"""if True:
        import sys, io
        from PIL import Image
        {before}import pillow_wmf
        Image.init()
        data = sys.stdin.buffer.read()
        for size in range(16, 400, 4):
            text = bytes(size - 16)
            file = b"\\0\\0\\1\\0" + size.to_bytes(4, "little") + bytes(8) + text + data
            assert Image.open(io.BytesIO(file)).format == "EMF", size
    """
    subprocess.run([sys.executable, "-c", code], input=printed(PAGES[0]), check=True)


def test_saving_writes_no_spool_file(tmp_path):
    with Image.open(BytesIO(FILE)) as image:
        image.seek(1)
        stream = BytesIO()
        image.save(stream, "EMF")
        assert Image.open(stream).size == image.size
        with pytest.raises(OSError, match=r"print spool files \(.spl\) can only be opened"):
            image.save(tmp_path / "a.SPL")
    assert not (tmp_path / "a.SPL").exists()


def test_no_plugin_of_pillow_has_the_extension():
    code = "from PIL import Image; Image.init(); print('.spl' in Image.EXTENSION)"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout == "False\n"
    assert Image.registered_extensions()[".spl"] == "EMF"


def test_a_prefix_alone_never_decides():
    assert wrapped.accepts(FILE[:16])
    for prefix in (
        b"",
        FILE[:15],
        b"\0\0\1\0" + bytes(12),
        pack("<4I", 0x10000, 18, 0, 0),
        pack("<4I", 0x10000, 16, 16, 0),
    ):
        assert not spool.accepts(prefix)
