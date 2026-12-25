"""``emf.from_wmf`` against SetWinMetaFileBits.

``wmf_conversions.json.gz`` holds what Windows made of the cases in ``scripts/wmf_to_emf_cases.py``: the EMF, the
start of its SHA-256 for most, or nothing if it refused. The cases that still differ are not there: mostly texts that
Windows measures with fonts of its own, and bounds or advances of some scaled, turned, spaced or slanted text.

Windows leaves whatever its memory held in the padding after a text of odd length. For 63 cases the hash is that of the
EMF with zeros there, and the checksum that goes with them.
"""

import gzip
import hashlib
import json
import runpy
import struct
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import ImageChops, ImageOps

from pillow_wmf import Font
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.borrowed_fonts import system_cell
from pillow_wmf.complex_text import FALLBACK_FACE
from pillow_wmf.constants import MM_ISOTROPIC, MM_TEXT
from pillow_wmf.emf import Metafile, conversion, from_wmf
from pillow_wmf.emf.recorder import RECORDING_DEVICE
from pillow_wmf.emf.text import ExtTextOutW
from pillow_wmf.font import FontFace
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.objects import BitmapData, EncodedText, FontRequest, RegionGeometry
from pillow_wmf.playback import Omission
from pillow_wmf.playing import play
from pillow_wmf.raster import RasterContext
from pillow_wmf.rendering import render
from pillow_wmf.text import FontCollection
from pillow_wmf.wmf import FormatError, Recorder, loader
from pillow_wmf.wmf import Metafile as WindowsMetafile
from pillow_wmf.wmf.bitmaps import BitBlt
from pillow_wmf.wmf.file import PlaceableHeader
from pillow_wmf.wmf.fixed import SetWindowExt
from pillow_wmf.wmf.variable import PolyPolygon

ROOT = Path(__file__).parents[3]
CASES = {
    name: rest for name, *rest in runpy.run_path(str(ROOT / "scripts/wmf_to_emf_cases.py"), run_name="cases")["cases"]()
}
NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("wmf_conversions.json.gz").read_bytes()))
GROUPS = sorted({name.split("/")[0] for name in NATIVE})
FILES = ROOT / "test/fonts"
FONTS = FontCollection(
    [
        *(FontFace.from_path(path) for path in sorted([*FILES.glob("*.ttf"), *FILES.glob("*.otf")])),
        *(face for path in sorted(FILES.glob("*.fon")) for face in BitmapFontFace.from_path(path)),
        FontFace.from_path(ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf"),
    ]
)
PRINTER = ReferenceDevice((5100, 6600), (216, 279), (600, 600), (215900, 279400), printer=True)


def converted(source: bytes, pict, device: str) -> bytes | None:
    options = {} if pict is None else {"mode": pict[0] or 8, "extents": pict[1:]}
    try:
        metafile = WindowsMetafile.from_bytes(source, stop_at_invalid_size=True)
        device = PRINTER if device == "printer" else RECORDING_DEVICE
        return from_wmf(metafile, device=device, fonts=FONTS, as_windows=True, **options).to_bytes()
    except (FormatError, ValueError):
        return None


@pytest.mark.parametrize("group", GROUPS)
def test_a_wmf_becomes_the_emf_that_windows_makes(group):
    wrong = []
    for name, native in NATIVE.items():
        if name.split("/")[0] != group:
            continue
        ours = converted(*CASES[name])
        if ours is not None:
            ours = hashlib.sha256(ours).hexdigest()[:16] if native and len(native) == 16 else ours.hex()
        if ours != native:
            wrong.append(name)
    assert wrong == []


def drawing(draw, box=None, inch=1440) -> WindowsMetafile:
    recorder = Recorder()
    draw(recorder)
    return recorder.metafile(placeable=box and PlaceableHeader(*box, inch))


def assert_same_box(result, source, size):
    """Whether both draw in the same place. An EMF can be a pixel off, as its frame is in 0.01 mm."""
    boxes = [ImageOps.invert(render(x.to_bytes(), size, playback="gdi")).getbbox() for x in (result, source)]
    assert boxes[0] == pytest.approx(boxes[1], abs=1)


def test_a_placeable_box_is_the_picture():
    def draw(r):
        r.rectangle(-50, 20, 150, 120)

    source = drawing(draw, (-100, 0, 300, 200), 100)
    result = from_wmf(source)
    assert result.header.frame == (0, 0, 10160, 5080)
    assert_same_box(result, source, (384, 192))
    # Windows is only given the size.
    native = from_wmf(source, as_windows=True)
    assert native.header.frame == (0, 0, 10160, 5080)
    assert native.header.bounds == (-50, 20, 149, 119)
    assert from_wmf(source, extents=(2540, 1270)).header.frame == (0, 0, 2540, 1270)


def test_the_page_that_the_records_set_keeps_its_margins():
    def draw(r):
        r.set_map_mode(8)
        r.set_window_extent(400, 200)
        r.rectangle(100, 50, 300, 150)

    source = drawing(draw)
    result = from_wmf(source)
    assert_same_box(result, source, (1024, 512))
    assert from_wmf(source, as_windows=True).header.frame != result.header.frame


def leftward(r):
    r.set_layout(1)
    r.set_map_mode(8)
    r.set_viewport_extent(200, 100)
    r.set_window_extent(200, 100)
    r.rectangle(10, 10, 60, 40)


def turned_midway(r):
    r.set_map_mode(8)
    r.set_viewport_extent(200, 100)
    r.set_window_extent(400, 300)
    r.rectangle(20, 20, 120, 110)
    r.set_layout(1)
    r.rectangle(20, 20, 60, 110)


def turned_and_restored(r):
    r.set_map_mode(8)
    r.set_viewport_extent(200, 100)
    r.set_window_extent(200, 100)
    r.set_window_origin(-5, 0)
    r.save_dc()
    r.set_layout(1)
    r.set_window_origin(5, 0)
    r.offset_window_origin(-30, 0)
    r.rectangle(10, 10, 30, 40)
    r.scale_window_extent(2, 1, 1, 1)
    r.rectangle(10, 50, 30, 80)
    r.restore_dc(-1)
    r.rectangle(3, 10, 30, 40)


@pytest.mark.parametrize("draw", (leftward, turned_midway, turned_and_restored))
def test_a_page_that_runs_leftward_keeps_its_place(draw):
    source = drawing(draw)
    result = from_wmf(source, extents=(5292, 2646))
    assert result.header.frame == (0, 0, 5292, 2646)
    pictures = [render(x.to_bytes(), (200, 100), playback="gdi").convert("L") for x in (result, source)]
    for box in (0, 0, 100, 50), (100, 0, 200, 50), (0, 50, 200, 100):
        found, expected = (ImageOps.invert(picture.crop(box)).getbbox() for picture in pictures)
        assert found == (expected and pytest.approx(expected, abs=1))


@pytest.mark.parametrize("alignment", (0, 2, 4, 6, 0x100, 0x102))
@pytest.mark.parametrize("reading", (0, 0x80))
@pytest.mark.parametrize("text", (b"AB", b"A||B"))
def test_text_on_a_page_that_runs_leftward_keeps_its_side_and_order(alignment, reading, text):
    def draw(r):
        r.set_map_mode(8)
        r.set_viewport_extent(128, 128)
        r.set_window_extent(128, 128)
        r.set_text_alignment(alignment)
        r.select_object(r.create_font(Font(height=-20, quality=3, face_name=b"Pillow WMF Bidi".ljust(32, b"\0"))))
        r.ext_text_out(60, 10, text, options=reading)
        r.save_dc()
        r.set_layout(1)
        r.ext_text_out(60, 50, text, options=reading)
        r.restore_dc(-1)
        r.ext_text_out(60, 90, text, options=reading)

    source = drawing(draw)
    result = from_wmf(source, fonts=FONTS, extents=(3387, 3387))
    pictures = [render(x.to_bytes(), (128, 128), playback="gdi", fonts=FONTS) for x in (result, source)]
    for top in 0, 44, 88:
        found, expected = (ImageOps.invert(x.crop((0, top, 128, top + 40)).convert("L")).getbbox() for x in pictures)
        assert found == pytest.approx(expected, abs=1)


@pytest.mark.parametrize("layout", (1, 2, 3))
@pytest.mark.parametrize("mode", (1, 8, 99))
def test_chords_run_the_same_way_on_a_page_that_runs_leftward(layout, mode):
    def draw(r):
        r.set_layout(layout)
        r.set_map_mode(mode)
        for left in 10, -118:
            r.chord(left, 10, left + 100, 100, left + 90, 40, left + 5, 20)

    source = drawing(draw)
    pictures = [
        ImageOps.invert(render(x.to_bytes(), (128, 128), playback="gdi").convert("L"))
        for x in (from_wmf(source, extents=(3387, 3387)), source)
    ]
    assert pictures[1].getbbox()
    assert pictures[0].getbbox() == pytest.approx(pictures[1].getbbox(), abs=1)


def scaled_twice(r):
    r.set_window_extent(13, 13)
    r.scale_window_extent(31, 10, 31, 10)  # Whole units: 40.
    r.scale_window_extent(1, 2, 1, 2)


def square(r):
    r.set_map_mode(MM_ISOTROPIC)
    r.set_window_extent(40, 20)
    r.set_viewport_extent(40, 40)


def smaller(r):
    r.set_window_extent(20, 20)
    r.set_viewport_extent(20, 20)


def in_pixels(r):
    r.set_window_extent(7, 9)
    r.set_map_mode(MM_TEXT)
    r.set_window_extent(3, 3)  # Which fails in this mode.


def in_pixels_and_back(r):
    in_pixels(r)
    r.set_map_mode(8)
    r.set_window_extent(1, 2)
    r.set_viewport_extent(2, 2)


@pytest.mark.parametrize("known", (False, True))
def test_the_window_of_the_wmf_is_there_before_its_fonts(known):
    """Other readers scale a font by the window that there is when it is made."""

    def draw(r):
        if not known:
            r.pat_blt(0, 0, 50, 50, 0x42)  # Drawn with the window that was there before.
        r.select_object(r.create_font(Font(height=-240, face_name=b"Arial")))
        r.set_window_origin(-100, 0)
        r.set_window_extent(4000, 2000)
        r.rectangle(0, 0, 3000, 1000)

    def windows(metafile):
        kinds = [type(record).__name__ for record in metafile.records]
        extents = [(record.cx, record.cy) for record in metafile.records if type(record).__name__ == "SetWindowExtEx"]
        return extents, kinds.index("SetWindowExtEx") < kinds.index("ExtCreateFontIndirectW")

    source = drawing(draw)
    result, native = from_wmf(source), from_wmf(source, as_windows=True)
    extents, early = windows(result)
    assert early and (extents[0] == (4000, 2000)) == known
    assert windows(native)[0][0] != (4000, 2000)
    assert_same_box(result, source, (400, 200))


def in_millimetres_between(r):
    r.set_window_extent(20, 40)
    r.set_map_mode(2)
    r.pat_blt(10, -20, 5, 5, 0x42)
    r.set_map_mode(8)
    r.set_window_extent(40, 20)


def restored(r):
    r.set_window_extent(20, 40)
    r.save_dc()
    r.set_window_extent(40, 20)
    r.pat_blt(2, 3, 1, 1, 0x42)
    r.restore_dc(-1)


def mirrored(r):
    r.set_window_extent(40, 40)
    r.set_layout(1)


def turned_over(r):
    r.set_window_extent(40, 40)
    r.set_layout(2)
    r.set_window_origin(30, 0)


def untouched(r):
    r.set_map_mode(8)
    r.set_window_extent(40, 40)


@pytest.mark.parametrize(
    "page",
    (
        scaled_twice,
        square,
        smaller,
        in_pixels,
        in_pixels_and_back,
        in_millimetres_between,
        restored,
        mirrored,
        turned_over,
        untouched,
    ),
)
@pytest.mark.parametrize("side", (1048, 1069))  # 39.6 and 40.4 pixels
def test_a_picture_of_broken_pixels_fills_its_frame(page, side):
    def draw(r):
        page(r)
        r.pat_blt(1, 2, 1, 16, 0x42)
        r.pat_blt(19, 2, 1, 16, 0x42)

    results = [from_wmf(drawing(draw), extents=(size, size)) for size in (side, 1058)]  # 1058 is 40 pixels.
    assert results[0].header.frame == (0, 0, side, side)
    pictures = [render(result.to_bytes(), (400, 400), playback="gdi").convert("L") for result in results]
    found, expected = (ImageOps.invert(picture).getbbox() for picture in pictures)
    assert found == pytest.approx(expected, abs=1)


def colours(width, height, *, down=False, runs=None):
    """A bitmap with another colour in each pixel, or an RLE8 one of these runs."""
    header = struct.pack("<IiiHHIIiiII", 40, width, -height if down else height, 1, 24, 0, 0, 0, 0, 0, 0)
    if runs is not None:
        header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 8, 1, len(runs), 0, 0, 4, 0)
        return BitmapData("dib", header + b"".join(bytes((60 * i, 0, 200, 0)) for i in range(4)) + runs)
    row = [bytes((20 * x, 30 * y, 90)) for y in range(height) for x in range(width)]
    padding = bytes(-3 * width % 4)
    rows = (b"".join(row[at : at + width]) + padding for at in range(0, len(row), width))
    return BitmapData("dib", header + b"".join(rows))


def in_bands(r):
    whole = colours(9, 8)
    for start in 0, 3, 6:
        band = whole.data[40 + 28 * start :] + bytes(28 * start)
        r.set_dib_to_device(
            100, 100, 9, 8, 0, 0, start, min(3, 8 - start), 0, BitmapData("dib", whole.data[:40] + band)
        )


def in_strips(r):
    for strip in range(4):
        r.set_dib_to_device(33, 33 + 50 * strip, 9, 5, 0, 0, 0, 5, 0, colours(9, 5))


def beyond_its_edges(r):
    r.set_dib_to_device(-30, -30, 9, 8, 0, 0, 0, 8, 0, colours(9, 8))
    r.set_dib_to_device(200, 200, 12, 11, -2, -1, 0, 8, 0, colours(9, 8))
    r.set_dib_to_device(100, 330, 5, 4, 3, 2, 0, 8, 0, colours(9, 8, down=True))
    r.set_dib_to_device(970, 970, 9, 8, 0, 0, 0, 8, 0, colours(9, 8))


def with_gaps(r):
    r.pat_blt(100, 100, 100, 100, 0x42)
    r.set_dib_to_device(110, 110, 6, 4, 0, 0, 0, 4, 0, colours(6, 4, runs=bytes((2, 1, 0, 2, 2, 1, 2, 2, 0, 1))))


def clipped(r):
    r.select_clip_region(r.create_region(RegionGeometry(((12, 13, 17, 19), (21, 13, 30, 15)))))
    r.set_dib_to_device(100, 100, 9, 8, 0, 0, 0, 8, 0, colours(9, 8))
    r.pat_blt(150, 0, 850, 1000, 0x42)


def in_its_own_viewport(r):
    r.set_viewport_extent(50, 30)
    r.set_viewport_origin(20, 10)
    r.offset_viewport_origin(4, 6)
    r.pat_blt(0, 0, 1000, 500, 0x42)
    r.set_dib_to_device(0, 600, 9, 8, 0, 0, 0, 8, 0, colours(9, 8))


def in_picture_pixels(r):
    r.set_map_mode(MM_TEXT)
    r.pat_blt(10, 12, 30, 5, 0x42)
    r.set_map_mode(8)
    r.set_window_extent(10, 10)
    r.set_viewport_extent(30, 30)
    r.pat_blt(10, 12, 10, 5, 0x42)


def in_millimetres(r):
    r.set_map_mode(2)
    r.set_window_origin(-50, 40)
    r.set_window_extent(3, 3)  # Which fails in this mode.
    r.pat_blt(0, 0, 100, -50, 0x42)
    r.set_dib_to_device(0, -70, 9, 8, 0, 0, 0, 8, 0, colours(9, 8))


def leftward_bitmap(r):
    r.set_layout(1)
    r.set_dib_to_device(100, 100, 9, 8, 0, 0, 0, 8, 0, colours(9, 8))


@pytest.mark.parametrize(
    "draw",
    (
        in_bands,
        in_strips,
        beyond_its_edges,
        with_gaps,
        clipped,
        in_its_own_viewport,
        in_picture_pixels,
        in_millimetres,
        leftward_bitmap,
    ),
)
def test_what_counts_in_pixels_is_as_large_as_in_the_picture_of_the_wmf(draw):
    source = drawing(draw, (0, 0, 1000, 1000), 720)  # 100 pixels of the picture, and 133 of the device.
    result, picture = (render(x.to_bytes(), (100, 100), playback="gdi") for x in (from_wmf(source), source))
    assert picture.convert("L").getextrema()[0] < 255
    assert ImageChops.difference(result, picture).getbbox() is None


@pytest.mark.parametrize("page", (in_its_own_viewport, in_picture_pixels, in_millimetres))
def test_text_is_as_large_as_in_the_picture_of_the_wmf(page):
    def draw(r):
        r.save_dc()
        page(r)
        r.restore_dc(-1)
        r.pat_blt(0, 0, 1000, 1000, 0xFF0062)  # White.
        r.save_dc()
        page(r)
        r.pat_blt(-9999, -9999, 19999, 19999, 0xFF0062)
        r.select_object(r.create_font(FontRequest(-20 if page is not in_millimetres else -70)))
        r.text_out(20, 5, EncodedText(b"Hp"))

    source = drawing(draw, (0, 0, 1000, 1000), 720)
    assert_same_box(from_wmf(source, fonts=FONTS), source, (100, 100))


def test_hinted_letters_are_those_of_the_wmf():
    """The pixels of the reference device aren't quite square, which must not stretch the letters: that turns off hints."""

    def draw(r):
        r.set_window_extent(1500, 1500)
        r.select_object(r.create_font(FontRequest(-240, face_name="Calibri")))
        r.ext_text_out(30, 30, EncodedText(b"Hamburg"), advances=[135] * 7)

    source = drawing(draw, (0, 0, 1500, 1500))
    result = from_wmf(source)
    (text,) = (record for record in result.records if isinstance(record, ExtTextOutW))
    assert text.ex_scale == text.ey_scale
    pictures = [render(x.to_bytes(), (100, 100), playback="gdi") for x in (result, source)]
    assert ImageChops.difference(*pictures).getbbox() is None


def test_a_bitmap_keeps_its_pixels_as_windows_has_it():
    source = drawing(in_strips, (0, 0, 1000, 1000), 720)
    names = [type(record).__name__ for record in from_wmf(source, as_windows=True).records]
    assert names.count("SetDIBitsToDevice") == 4 and "StretchDIBits" not in names


def test_a_frame_that_playback_takes_as_whole_pixels_is_written_so():
    result = from_wmf(drawing(lambda r: r.pat_blt(0, 0, 1000, 700, 0x42)), extents=(26458, 18535))  # 999.7 x 701.2
    extents = [(record.cx, record.cy) for record in result.records if type(record).__name__ == "SetViewportExtEx"]
    assert extents == [(1000, 701)]


def test_without_a_size_the_frame_is_around_the_drawing():
    source = drawing(lambda r: r.rectangle(10, 10, 60, 40))
    assert from_wmf(source).header.frame == from_wmf(source, as_windows=True).header.frame
    result = from_wmf(source, extents=(-300, -200))  # Only a shape.
    left, top, right, bottom = result.header.frame
    assert (left, top) == (0, 0)
    assert (right - left) / (bottom - top) == pytest.approx(1.5, abs=0.01)


def test_a_picture_under_a_pixel_has_one():
    source = drawing(lambda r: r.rectangle(0, 0, 1, 1))
    assert from_wmf(source, extents=(3, 3)).header.frame == (0, 0, 3, 3)
    with pytest.raises(ValueError, match="less than a pixel"):
        from_wmf(source, extents=(3, 3), as_windows=True)


def test_windows_leaves_out_a_polypolygon_of_a_bare_zero_count_only():
    def polygons(trailing):
        record = PolyPolygon((), trailing=trailing)
        metafile = drawing(lambda r: r.rectangle(0, 0, 9, 9))
        metafile = replace(metafile, records=(record, *metafile.records))
        return [type(record).__name__ for record in from_wmf(metafile, as_windows=True).records].count("PolyPolygon16")

    assert (polygons(b""), polygons(bytes(4))) == (0, 1)


def font_records(source, **options):
    records = [type(one).__name__ for one in from_wmf(source, fonts=FONTS, **options).records]
    return [records.count(name) for name in ("ExtCreateFontIndirectW", "SelectObject", "DeleteObject")]


def test_the_fonts_of_missing_characters_are_kept_only_as_windows_does():
    def draw(recorder, text=b"A\tB"):
        recorder.select_object(recorder.create_font(Font(face_name=b"Pillow WMF Encoding", height=-16)))
        recorder.text_out(5, 5, text)

    plain, lacking = drawing(lambda r: draw(r, b"AB")), drawing(draw)
    assert font_records(lacking) == font_records(plain)
    before, after = (font_records(source, as_windows=True) for source in (plain, lacking))
    # One of the size asked for, which is deleted, and one scaled to the text's own. Then its own again.
    assert [more - less for less, more in zip(before, after, strict=True)] == [2, 3, 2]


def test_windows_leaves_out_glyphs_that_a_string_of_bytes_names():
    source = drawing(lambda r: r.ext_text_out(5, 5, b"\x24\x00\x25\x00", 0x10))
    ours, native = from_wmf(source, fonts=FONTS), from_wmf(source, fonts=FONTS, as_windows=True)
    texts = [[type(one).__name__ for one in result.records].count("ExtTextOutW") for result in (ours, native)]
    assert texts == [1, 0]
    assert native.header.bounds[2] > 5


def test_the_cell_of_microsoft_sans_serif_is_the_one_windows_gives():
    heights = {-13: (13, 3), -24: (23, 6), 0: (16, 4), 17: (14, 3), 29: (23, 6), 288: (234, 54)}
    assert {height: system_cell(FALLBACK_FACE, height) for height in heights} == heights


def share_that_differs(source: WindowsMetafile, **options) -> float:
    """The part of the pixels in which the picture of a WMF is another one than that of the EMF made of it."""
    result = from_wmf(source, fonts=FONTS, **options)
    left, top, right, bottom = result.header.frame
    size = tuple(
        round((far - near) * pixels / (100 * size))
        for near, far, pixels, size in zip(
            (left, top), (right, bottom), RECORDING_DEVICE.pixels, RECORDING_DEVICE.millimetres, strict=True
        )
    )
    ours, theirs = (render(x.to_bytes(), size, fonts=FONTS).convert("RGB") for x in (result, source))
    difference = ImageChops.difference(ours, theirs).convert("L", (1, 1, 1, 0)).point(bool)
    return difference.histogram()[1] / (size[0] * size[1])


@pytest.mark.parametrize(
    ("sheet", "limit"),
    (
        ("arabic-extra", 0.001),
        ("bitmap16-malformed-pattern", 0),
        ("bitmap16-native-pattern-device-palette", 0),
        ("bitmap16-selfcopy-identity-bit_blt-mode3-overlap", 0),
        ("bitmap16-selfcopy-negative-stretch_blt-mode3-signed", 0),
        ("bitmap16-selfcopy-rtl-fractional-stretch_blt-mode4-clip", 0),
        ("brushes", 0),
        ("chord-edge-same-ray", 0.001),
        ("coords-isotropic-when-used", 0.005),
        ("cp932-pdy", 0),
        ("cp932-split", 0),
        ("palette-entry-flags-1", 0),
        ("palette-state-1-brush", 0),
        ("palette-state-1-device", 0),
        ("palettes", 0),
        ("pie-wide-collapsed", 0.001),
        ("text-fitted-turned", 0.01),
        ("text-shaped-slanted", 0.01),
        ("text-slanted-spaced", 0.015),
        ("text-vertical-arabic", 0.01),
        ("text-vertical-charsets", 0.01),
        ("text-vertical-reading", 0.005),
        ("text-vertical-ruled", 0.005),
    ),
)
def test_what_windows_loses_is_in_the_picture(sheet, limit):
    source = WindowsMetafile.from_bytes(next((ROOT / "test").rglob(f"{sheet}.wmf")).read_bytes())
    sized = any(isinstance(record, SetWindowExt) for record in source.records)
    options = {} if sized else {"extents": (3387, 3387)}  # 128 pixels
    assert share_that_differs(source, **options) <= limit
    assert share_that_differs(source, **options, as_windows=True) > limit


def test_text_after_turned_text_goes_on_where_the_wmf_has_it():
    def draw(r):
        r.set_window_origin(0, 0)
        r.set_window_extent(40, 40)
        r.set_viewport_extent(120, 120)
        r.select_object(
            r.create_font(Font(height=-4, escapement=2700, orientation=2700, face_name=b"Pillow WMF Encoding"))
        )
        r.set_text_alignment(1)  # TA_UPDATECP
        r.move_to(35, 2)
        r.text_out(0, 0, b"ilil")
        r.line_to(2, 38)

    source = drawing(draw)
    assert share_that_differs(source, extents=(3175, 3175)) == 0


def copying(rop, *source):
    def draw(r):
        r.select_object(r.create_brush(0, 0x3060C0, 0))
        r.rectangle(5, 5, 45, 45)
        r.bit_blt(0, 0, 30, 30, *source, rop, None)

    return drawing(draw, (0, 0, 50, 50), 96)


@pytest.mark.parametrize("page", ("plain", "leftward", "scaled", "leftward, scaled", "leftward, turned"))
@pytest.mark.parametrize("rop", (0xCC0020, 0x660046))
@pytest.mark.parametrize(
    "copy",
    (
        (5, 6, 20, 18, 17, 13),
        (25, 26, -20, -18, 17, 13),
        (3, 4, 30, 25, 20, -5),
        (5, 6, 30, 28, 17, 13, 11, 12),
        (35, 6, -30, 28, 17, 13, 11, -9),
    ),
)
def test_a_copy_of_the_picture_itself_is_in_the_picture(page, rop, copy):
    def draw(r, copies=True):
        r.set_layout("leftward" in page)
        if "scaled" in page or "turned" in page:
            r.set_map_mode(8)
            r.set_window_extent(50, 50)
            r.set_viewport_extent(-50 if "turned" in page else 100, 50)
            r.set_viewport_origin(50 if "turned" in page else 0, 0)
        for index in range(49):
            r.select_object(r.create_brush(0, 0x1B2F43 * (index + 1) & 0xFFFFFF, 0))
            r.pat_blt(index % 7 * 7, index // 7 * 7, 7, 7, 0xF00021)
        if copies and len(copy) == 6:
            r.bit_blt(*copy, rop, None)
        elif copies:
            r.stretch_blt(*copy, rop, None)

    source = drawing(draw)
    assert share_that_differs(source, extents=(1323, 1323)) == 0
    # Windows' own recording has only what the brush would draw there.
    assert from_wmf(source, as_windows=True)
    plain = drawing(lambda r: draw(r, copies=False))
    assert render(source.to_bytes(), (50, 50)).tobytes() != render(plain.to_bytes(), (50, 50)).tobytes()


def test_copies_of_the_picture_itself_have_a_limit(monkeypatch):
    source = copying(0xCC0020, 10, 0)
    index = next(i for i, record in enumerate(source.records) if isinstance(record, BitBlt))
    reason = "What this copies of the picture itself is too large, or isn't known"
    monkeypatch.setattr("pillow_wmf.emf.conversion_ground.COPIED_BITMAPS", 0)
    with pytest.raises(UnsupportedOperation, match=reason):
        from_wmf(source)
    omissions = []
    result = from_wmf(source, omissions=omissions)
    assert omissions == [Omission(index, source.records[index].function(), reason)]
    without = replace(source, records=(*source.records[:index], *source.records[index + 1 :]))
    assert result.records[1:] == from_wmf(without).records[1:]  # The first has the WMF itself.
    kept = []
    from_wmf(copying(0xCC0020, 0, 0), omissions=kept)
    assert not kept


def test_an_omission_names_its_record_also_on_a_finer_page(monkeypatch):
    def draw(r):
        r.set_map_mode(8)
        r.set_window_extent(50, 50)
        r.set_viewport_extent(150, 150)
        r.select_object(r.create_pen(5, 0, 0))
        r.ellipse(3, 3, 20, 20)
        r.bit_blt(5, 6, 20, 18, 17, 13, 0xCC0020, None)

    pages, made = [], conversion.Recorder

    def recorder(**options):
        pages.append(options["fineness"])
        return made(**options)

    source = drawing(draw, (0, 0, 50, 50), 96)
    index = next(i for i, record in enumerate(source.records) if isinstance(record, BitBlt))
    monkeypatch.setattr(conversion, "Recorder", recorder)
    monkeypatch.setattr("pillow_wmf.emf.conversion_ground.COPIED_BITMAPS", 0)
    omissions = []
    from_wmf(source, omissions=omissions)
    assert len(pages) == 2 and pages[1] > 1
    assert [(omission.record_index, omission.function) for omission in omissions] == [
        (index, source.records[index].function())
    ]


def pixels(size: int) -> BitmapData:
    return BitmapData("dib", struct.pack("<3I2H6I", 40, size, size, 1, 24, *[0] * 6) + bytes(range(size * size * 3)))


@pytest.mark.parametrize(
    ("call", "scale"),
    (
        # The box of a shape ends a pixel early, which its record can't have where a unit is two.
        (lambda r: r.rectangle(3, 2, 30, 20), 1),
        (lambda r: (r.select_object(r.create_pen(0, 5, 0x800000)), r.rectangle(8, 9, 35, 30)), 1),
        (lambda r: r.ellipse(3, 2, 30, 20), 1),
        (lambda r: r.pie(3, 2, 30, 20, 33, 5, 4, 30), 1),
        (lambda r: r.pat_blt(3, 2, 20, 30, 0xF00021), 2),
        (lambda r: r.dib_stretch_blt(3, 2, 20, 13, 0, 0, 8, 8, 0xCC0020, pixels(8)), 2),
        (lambda r: r.dib_stretch_blt(23, 2, -20, 13, 0, 0, 8, 8, 0x660046, pixels(8)), 2),
        (lambda r: r.set_dib_to_device(23, 12, 7, 5, 1, 1, 0, 8, 0, pixels(8)), 2),
        (lambda r: (r.intersect_clip_rect(3, 2, 30, 20), r.offset_clip_region(3, 4), r.pat_blt(0, 0, 50, 50, 0x42)), 2),
        (lambda r: (r.exclude_clip_rect(3, 2, 30, 20), r.pat_blt(0, 0, 50, 50, 0x42)), 2),
        (
            lambda r: (
                r.select_clip_region(r.create_region(RegionGeometry(((9, 5, 30, 20), (12, 20, 35, 33))))),
                r.pat_blt(0, 0, 50, 50, 0x42),
            ),
            2,
        ),
    ),
)
@pytest.mark.parametrize("across", (1, -1))
def test_a_page_that_runs_leftward_has_each_pixel_in_its_place(across, call, scale):
    def draw(r):
        r.set_layout(1)
        r.set_map_mode(8)
        r.set_window_extent(50, 50)
        r.set_viewport_extent(across * scale * 50, 50)
        r.set_viewport_origin(50 if across < 0 else 0, 0)
        r.select_object(r.create_pen(0, 0, 0))
        r.select_object(r.create_brush(0, 0x3060C0, 0))
        r.save_dc()
        call(r)
        r.restore_dc(-1)
        r.polyline(((3, 40), (30, 45)))

    assert share_that_differs(drawing(draw), extents=(1323, 1323)) == 0


@pytest.mark.parametrize("rop", (0xCC0020, 0x330008, 0x660046, 0x8800C6, 0xEE0086, 0xC000CA, 0xB8074A, 0x5A0049))
def test_a_copy_of_the_picture_onto_itself_is_kept(rop):
    assert share_that_differs(copying(rop, 0, 0)) == 0


def test_an_unknown_mapping_mode_is_refused():
    with pytest.raises(ValueError, match="Unknown mapping mode: 9"):
        from_wmf(drawing(lambda r: None), mode=9)


def test_an_embedded_emf_is_the_picture_with_or_without_a_placeable_header():
    source = (ROOT / "test/compatibility/wmf").rglob("emfplus-wmf-embedded-placeable.wmf")
    data = next(source).read_bytes()
    _, embedded = loader.picture(data)
    metafile = WindowsMetafile.from_bytes(data)
    assert metafile.placeable is not None
    assert from_wmf(metafile).to_bytes() == from_wmf(metafile, as_windows=True).to_bytes() == embedded.to_bytes()


def test_the_wmf_stays_in_the_emf():
    source = drawing(lambda r: r.rectangle(0, 0, 9, 9), (0, 0, 9, 9))
    result = Metafile.from_bytes(from_wmf(source).to_bytes())
    canvas, expected = RasterContext(20, 20), RasterContext(20, 20)
    play(WindowsMetafile.from_bytes(result.records[0].data[24:]), canvas)
    play(source, expected)
    assert canvas.image.tobytes() == expected.image.tobytes()
    assert sum(memoryview(result.to_bytes()).cast("I")) & 0xFFFFFFFF == 0
