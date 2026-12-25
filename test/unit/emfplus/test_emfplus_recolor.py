"""Images whose colours a program changes while it draws them.

The files in ``recordings/recolor`` are from GDI+ itself, which was given the
bitmap or the metafile of the test with ``ImageAttributes``.
"""

from dataclasses import replace
from io import BytesIO
from pathlib import Path as FilePath
from struct import pack

import pytest
from PIL import Image

from pillow_wmf import emf, render, wmf
from pillow_wmf.binary import Limits, ResourceLimitError
from pillow_wmf.constants import BS_DIBPATTERN, BS_PATTERN, SRCCOPY
from pillow_wmf.emf.bitmaps import ExtCreatePen, MaskBlt, StretchDIBits
from pillow_wmf.emf.constants import CommentIdentifier, PublicComment
from pillow_wmf.emf.variable import Comment
from pillow_wmf.emfplus import Recoloring, Recorder, dual
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import MetafileType, UnitType
from pillow_wmf.emfplus.drawing import DrawImagePoints
from pillow_wmf.emfplus.image_files import recorded_image
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.interpreter import comment_data
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.png_files import write_png
from pillow_wmf.emfplus.stream import Payload, assemble
from pillow_wmf.emfplus.system import Object
from pillow_wmf.emfplus.validation import file_header
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.objects import BitmapData, PaletteEntries, PaletteUpdate
from pillow_wmf.wmf.embedded import is_chunk
from pillow_wmf.wmf.file import PlaceableHeader

RECORDINGS = FilePath(__file__).resolve().parent / "recordings" / "recolor"
PATCOPY, SRCAND, SRCPAINT = 0x00F00021, 0x008800C6, 0x00EE0086
COMPATIBILITY = FilePath(__file__).resolve().parents[2] / "compatibility"
GRAY = (0.3, 0.3, 0.3, 0, 0, 0.6, 0.6, 0.6, 0, 0, 0.1, 0.1, 0.1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)
# The channels change places, so nothing is rounded. Black and white stay.
TURN = (0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)
# Black becomes 0x336699, and white stays.
LIGHTER = (0.8, 0, 0, 0, 0, 0, 0.6, 0, 0, 0, 0, 0, 0.4, 0, 0, 0, 0, 0, 1, 0, 0.2, 0.4, 0.6, 0, 1)
MIX = (0.5, 0.1, 0.2, 0, 0, 0.2, 0.6, 0.1, 0, 0, 0.1, 0.2, 0.4, 0, 0, 0, 0, 0, 0.8, 0, 0.1, 0.05, 0.15, 0, 1)
WIDE = (3, 0, 0, 0, 0, 0, -2, 0, 0, 0, 0, 0, 1.5, 0, 0, 0, 0, 0, 1, 0, -0.7, 1.4, -0.2, 0, 1)
KEY = 0xFF302010, 0xFF90A0B0
CHANGES = {
    "matrix": Recoloring(matrix=GRAY),
    "gamma": Recoloring(gamma=2.0),
    "color-key": Recoloring(color_key=(0xFF000000, 0xFF404040)),
    "remap": Recoloring(remap=((0xFF3C5040, 0xFFFF0000),)),
}
SEEDS = 0xFF20A0E0, 0xFFC05070, 0xFF606060, 0x80406080, 0xFF405060
# Windows had more pairs, but none for another colour of the chart.
PAIRS = (
    (0xFF20A0E0, 0xFF0000FF),
    (0xFFC05070, 0xFF28D8E7),
    (0xFF606060, 0xFF2B55D2),
    (0xFF242424, 0xFF750BCC),
    (0x80406080, 0xFF9DE3B4),
    (0xFF405060, 0xFF0F7196),
)
CHARTS = {
    "all": Recoloring(matrix=MIX, gamma=2.0, color_key=KEY, remap=PAIRS),
    "gray-matrix": Recoloring(matrix=MIX, gray_matrix=WIDE, gamma=2.0),
    "threshold": Recoloring(gamma=2.0, threshold=0.4),
}


def bitmap():
    """12 rows of 10 pixels with alpha, as in the recordings."""
    rows = [b"".join(bytes((64, 20 * y, 20 * x, 255)) for x in range(10)) for y in range(12)]
    return Bitmap.from_file(write_png(10, rows, alpha=True))


def shade(x, y):
    """A pixel of the chart in the recordings: the grays, many colours, some of them translucent, and the seeds."""
    if y < 8:
        return 0xFF000000 | (32 * y + x) * 0x010101
    if y == 31:
        return SEEDS[x % len(SEEDS)]
    alpha = 255 if y < 20 else 37 * x + 11 * y & 255
    red, green, blue = 83 * x + 29 * y & 255, 41 * x + 137 * y & 255, 199 * x + 53 * y & 255
    if y >= 28:
        green = blue = red
    return alpha << 24 | red << 16 | green << 8 | blue


def metafile_image(data):
    """GDI+ takes a WMF with a placeable header alone, so any other gets one."""
    if data.startswith(b"\1\0\x09\0"):
        file = replace(wmf.Metafile.from_bytes(data), placeable=PlaceableHeader(0, 0, 100, 100, 96))
        return MetafileImage.from_placeable(file.to_bytes(canonical=True))
    return MetafileImage(MetafileType.EMF, data)


def fixture(name):
    path = next(COMPATIBILITY.rglob(name))
    return metafile_image(path.read_bytes())


def records(file):
    payloads = (Payload.from_bytes(data) for record in file.records if (data := comment_data(record)) is not None)
    return list(assemble(record for payload in payloads for record in payload.records))


def images(file):
    return [record.interpret() for record in records(file) if isinstance(record, Object)]


def pixels(image):
    decoded = recorded_image(image)
    return [bytes(decoded.straight_row(y)) for y in range(decoded.height)]


def picture(data, size=(128, 128), **options):
    image = render(data, size, **options)
    page = Image.new("RGB", image.size, "white")
    return Image.composite(image.convert("RGB"), page, image.info.get("wmf_alpha", Image.new("L", image.size, 255)))


def file_of(image):
    return image.metafile().to_bytes(canonical=True)


def recolored(image, change):
    """What the picture should be: each of its pixels with its new colour."""
    data = image.tobytes()
    colors = (0xFF000000 | int.from_bytes(data[at : at + 3], "big") for at in range(0, len(data), 3))
    return Image.frombytes("RGB", image.size, b"".join(change.color(color).to_bytes(4, "big")[1:] for color in colors))


@pytest.mark.parametrize("name", CHANGES)
def test_a_bitmap_gets_the_pixels_of_windows(name):
    recorder = Recorder(frame=(0, 0, 3000, 3000))
    recorder.draw_image(bitmap(), (0, 0, 10, 12), recolor=CHANGES[name])
    windows = emf.Metafile.from_bytes((RECORDINGS / f"bitmap-{name}.emf").read_bytes())
    ours, theirs = (
        next(image for image in images(file) if isinstance(image, Bitmap)) for file in (recorder.metafile(), windows)
    )
    assert pixels(ours) == pixels(theirs) != pixels(bitmap())


@pytest.mark.parametrize("name", CHARTS)
def test_several_changes_have_the_order_of_windows(name):
    windows = emf.Metafile.from_bytes((RECORDINGS / f"chart-{name}.emf").read_bytes())
    theirs = pixels(next(image for image in images(windows) if isinstance(image, Bitmap)))
    colors = ([shade(x, y).to_bytes(4, "little") for x in range(32)] for y in range(32))
    assert [CHARTS[name].pixels(b"".join(row)) for row in colors] == theirs


def test_translucent_images_in_a_metafile_are_rounded_as_by_windows():
    change = Recoloring(matrix=MIX, color_key=KEY)
    ours = change.image(MetafileImage(MetafileType.EMF_PLUS_ONLY, (RECORDINGS / "mixed.emf").read_bytes()))
    windows = emf.Metafile.from_bytes((RECORDINGS / "mixed-matrix-and-key.emf").read_bytes())
    theirs = next(image for image in images(windows) if isinstance(image, MetafileImage))
    ours, theirs = (
        [pixels(image) for image in images(item.metafile()) if isinstance(image, Bitmap)] for item in (ours, theirs)
    )
    assert ours == theirs
    assert any(0 < alpha < 255 for row in ours[0] for alpha in row[3::4])


@pytest.mark.parametrize("name", ["emf-blend-sources", "emf-transparentblt", "emf-gradientfill"])
def test_blends_and_gradients_of_gdi_keep_their_colors_as_on_windows(name):
    windows = emf.Metafile.from_bytes((RECORDINGS / f"{name}-matrix.emf").read_bytes())
    drawing = next(record for record in records(windows) if isinstance(record, DrawImagePoints))
    recorder = Recorder(frame=windows.header.frame)
    image = fixture(f"{name}-unit.emf")
    recorder.draw_image(image, tuple(drawing.points.coordinates), drawing.source, recolor=Recoloring(matrix=MIX))
    ours, theirs = (picture(file.to_bytes()) for file in (recorder.metafile(), windows))
    assert ours.tobytes() == theirs.tobytes()


@pytest.mark.parametrize("name", ["emf-shapes", "emf-dib"])
def test_a_metafile_is_drawn_for_gdi_as_by_windows(name):
    windows = emf.Metafile.from_bytes((RECORDINGS / f"{name}-remap.emf").read_bytes())
    drawing = next(record for record in records(windows) if isinstance(record, DrawImagePoints))
    recorder = Recorder(frame=windows.header.frame)
    recorder.draw_image(
        fixture(f"{name}-unit.emf"),
        tuple(drawing.points.coordinates),
        drawing.source,
        recolor=CHANGES["remap"],
    )
    recorder.fill_rectangles(0xFFFF0000, [(100.0, 100.0, 10.0, 10.0)])
    made = dual(recorder.metafile(), as_windows=True)
    ours, theirs = (picture(file.to_bytes(), playback="gdi") for file in (made, windows))
    assert ours.tobytes() == theirs.tobytes()


@pytest.mark.parametrize(
    "name",
    [
        "emf-shapes-unit.emf",
        "emf-extended-pens-unit.emf",
        "emf-invalid-modes-unit.emf",
        "emfplus-brushes-linear-wraps.emf",
        "emfplus-images-exif-types.emf",
        "emfplus-images-large-metafiles.emf",
        "emf-nested-state-unit.emf",
        "pie-wide-collapsed.wmf",
        # Bitmaps of every kind that GDI reads.
        "bitmap16-bit_blt-embedded-depth-rop-atlas.wmf",
        "core-dib-pattern-brushes.wmf",
        "parts-of-bitmaps.wmf",
        "emf-dib-malformed-brush.emf",
        "emf-usage-pattern-brushes.emf",
        "palette-count-65535.wmf",
    ],
)
def test_the_picture_of_a_metafile_has_its_new_colors(name):
    change, image = Recoloring(matrix=TURN), fixture(name)
    expected = recolored(picture(file_of(image)), change)
    assert expected.tobytes() == picture(file_of(change.image(image))).tobytes()


# GDI+ gives GDI the bitmaps of a WMF with colours in place of indexes, but still says that they are indexes.
READ_INDEXES = ("gdi+",)


def check_in_a_drawing(image, change, playbacks=("gdi", "gdi+")):
    """That GDI+ draws the image with the new colours of what it draws without."""
    for playback in playbacks:
        pictures = []
        for recolor in None, change:
            recorder = Recorder(frame=(0, 0, 3000, 3000), dual=True)
            recorder.draw_image(image, (0, 0, 100, 100), recolor=recolor)
            page = render(recorder.to_bytes(), (100, 100), playback=playback)
            pictures.append((page.convert("RGB"), page.info.get("wmf_alpha")))
        (old, _), (new, _) = pictures
        assert recolored(old, change).tobytes() == new.tobytes() != old.tobytes(), playback


@pytest.mark.parametrize(
    "name",
    [
        "emf-palette-sources-unit.emf",
        "palette-state-1-brush.wmf",
        "palette-brush-aligned-storage.wmf",
        "usage-colorrefs.wmf",
    ],
)
def test_indexes_of_a_palette_have_its_new_colors_in_an_image(name):
    check_in_a_drawing(
        fixture(name), Recoloring(matrix=TURN), READ_INDEXES if name.endswith(".wmf") else ("gdi", "gdi+")
    )


def index_bitmap(*entries):
    """One of a row, a pixel for each entry."""
    header = pack("<IiiHHIIiiII", 40, len(entries), 1, 1, 8, 0, 0, 0, 0, len(entries), 0)
    bits = bytes(range(len(entries))) + bytes(-len(entries) % 4)
    return BitmapData("dib", header + pack(f"<{len(entries)}H", *entries) + bits)


def draw_with_palettes(recorder, stock):
    """Cells with colours of palettes that are chosen, changed, deleted and restored."""
    recorder.set_stretch_mode(3)
    cells = iter([(x, y) for y in range(0, 100, 10) for x in range(0, 100, 10)])

    def cell():
        recorder.pat_blt(*next(cells), 10, 10, PATCOPY)

    def choose(entry):
        recorder.select_object(recorder.create_brush(0, 0x01000000 | entry, 0))

    def draw(*entries):
        for entry in entries:
            choose(entry)
            cell()
        x, y = next(cells)
        recorder.stretch_dib(x, y, len(entries), 1, 0, 0, len(entries), 1, SRCCOPY, 1, index_bitmap(*entries))

    choose(1)
    first, second = (
        recorder.create_palette(PaletteEntries(tuple((*color, 0) for color in colors)))
        for colors in (((200, 10, 60), (30, 180, 90)), ((90, 40, 210), (220, 200, 20), (10, 150, 170)))
    )
    recorder.select_palette(first)
    cell()
    draw(0, 1, 5, 300)
    recorder.resize_palette(6)
    draw(1, 5)
    recorder.set_palette_entries(PaletteUpdate(1, ((250, 120, 30, 0), (70, 80, 90, 0))))
    draw(1, 2)
    recorder.save_dc()
    recorder.select_palette(second)
    draw(0, 2, 5)
    recorder.restore_dc(-1)
    cell()
    draw(0, 2, 5)
    recorder.select_palette(second)
    recorder.delete_object(first)
    recorder.select_palette(recorder.create_palette(PaletteEntries(((140, 160, 240, 0),))))
    draw(0, 1)
    choose(0)
    if stock:
        recorder.select_palette(recorder.get_stock_object(15))
        cell()
        draw(1, 4, 15, 40)


@pytest.mark.parametrize("matrix", [TURN, LIGHTER], ids=["turn", "lighter"])
@pytest.mark.parametrize("kind", ["emf", "comment", "wmf"])
def test_colors_of_palettes_are_the_new_ones_of_what_they_were(kind, matrix):
    recorder = (wmf if kind == "wmf" else emf).Recorder()
    if kind == "wmf":
        recorder.set_window_origin(0, 0)
        recorder.set_window_extent(100, 100)
    draw_with_palettes(recorder, kind != "wmf")
    data = recorder.to_bytes()
    if kind == "comment":
        recorder = emf.Recorder()
        recorder.select_object(recorder.create_brush(0, 0x40C0E0, 0))
        recorder.pat_blt(0, 0, 100, 100, PATCOPY)
        head = pack("<II4iI", CommentIdentifier.PUBLIC, PublicComment.MULTIFORMATS, 0, 0, 99, 99, 1)
        recorder.gdi_comment(head + pack("<4I", 0x464D4520, 0x10000, len(data), 44) + data)
        data = recorder.to_bytes()
    image, change = metafile_image(data), Recoloring(matrix=matrix)
    check_in_a_drawing(image, change, READ_INDEXES if kind == "wmf" else ("gdi", "gdi+"))


@pytest.mark.parametrize("rop", [SRCCOPY, SRCAND, SRCPAINT])
def test_a_black_and_white_bitmap_of_a_wmf_takes_the_colors_of_the_default_palette(rop):
    recorder = wmf.Recorder()
    recorder.set_window_origin(0, 0)
    recorder.set_window_extent(100, 100)
    recorder.select_object(recorder.create_brush(0, 0x40C0E0, 0))
    recorder.pat_blt(0, 0, 100, 100, PATCOPY)
    recorder.select_palette(recorder.create_palette(PaletteEntries(((200, 100, 20, 0), (20, 100, 200, 0)))))
    recorder.set_text_color(0x01000001)
    recorder.set_background_color(0x01000002)
    header = pack("<IiiHHIIiiII", 40, 8, 8, 1, 1, 0, 0, 0, 0, 0, 0)
    source = BitmapData("dib", header + pack("<2I", 0, 0xFFFFFF) + bytes([0x55, 0, 0, 0]) * 8)
    for x in 0, 20:
        recorder.dib_bit_blt(x, 10, 8, 8, 0, 0, rop, source)
    check_in_a_drawing(metafile_image(recorder.to_bytes()), Recoloring(matrix=TURN))


def test_a_wmf_pen_of_an_unknown_style_takes_its_color_from_the_default_palette():
    recorder = wmf.Recorder()
    recorder.set_window_origin(0, 0)
    recorder.set_window_extent(100, 100)
    recorder.select_palette(recorder.create_palette(PaletteEntries(((200, 100, 20, 0), (20, 100, 200, 0)))))
    recorder.select_object(recorder.create_brush(0, 0x40C0E0, 0))
    recorder.select_object(recorder.create_pen(0, 3, 0x01000001))
    recorder.rectangle(10, 10, 60, 60)
    old, new = (pack("<HhhI", style, 3, 0, 0x01000001) for style in (0, 9))
    data = recorder.to_bytes()
    assert data.count(old) == 1
    check_in_a_drawing(metafile_image(data.replace(old, new)), Recoloring(matrix=TURN))


def drawn_with(choose):
    """Whether a rectangle has other colours in the middle and at its edge after black became 0x336699."""
    recorder = emf.Recorder()
    choose(recorder)
    recorder.rectangle(5, 5, 45, 45)
    image = metafile_image(recorder.to_bytes())
    old, new = (picture(file_of(item), (50, 50)) for item in (image, Recoloring(matrix=LIGHTER).image(image)))
    return [old.getpixel(at) != new.getpixel(at) for at in ((25, 25), (1, 25))]


def test_what_gdi_draws_with_before_any_choice_stays():
    assert drawn_with(lambda recorder: None) == [False, False]


def test_a_stock_brush_changes_when_it_is_selected_but_no_black_pen():
    def choose(recorder):
        recorder.select_object(recorder.get_stock_object(4))
        recorder.select_object(recorder.get_stock_object(7))

    assert drawn_with(choose) == [True, False]


def test_a_made_pen_takes_the_place_of_the_white_one():
    recorder = emf.Recorder()
    recorder.select_object(recorder.get_stock_object(6))
    recorder.rectangle(5, 5, 45, 45)
    image = metafile_image(recorder.to_bytes())
    assert picture(file_of(image), (50, 50)).getpixel((1, 25)) == (255, 255, 255)
    half = (0.6, 0, 0, 0, 0, 0, 0.4, 0, 0, 0, 0, 0, 0.2, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1)
    assert picture(file_of(Recoloring(matrix=half).image(image)), (50, 50)).getpixel((1, 25)) == (153, 102, 51)


@pytest.mark.parametrize("kind", ["bitmaps", "brushes", "pens"])
def test_each_kind_can_have_its_own_change(kind):
    recorder = Recorder(frame=(0, 0, 3000, 3000))
    recorder.fill_rectangles(0xFFFF0000, [(0.0, 0.0, 20.0, 20.0)])
    recorder.draw_lines(Pen(10.0, SolidBrush(0xFFFF0000)), [(30.0, 0.0), (30.0, 40.0)])
    recorder.draw_image(
        Bitmap.from_file(write_png(20, [bytes((0, 0, 255, 255)) * 20] * 20, alpha=True)), (50, 0, 20, 20)
    )
    image = metafile_image(recorder.to_bytes())
    new = picture(file_of(Recoloring(**{kind: Recoloring(matrix=TURN)}).image(image)), (100, 100))
    places = {"brushes": (10, 10), "pens": (30, 10), "bitmaps": (60, 10)}
    assert {name for name, at in places.items() if new.getpixel(at) == (0, 255, 0)} == {kind}


def dib(depth, colors, *, masks=None, size=40, height=None, usage=3):
    """A bitmap of one pixel in a row, with the masks in a header of ``size`` bytes or after one of 40."""
    header = pack("<IiiHHIIiiII", size, 1, height or len(colors), 1, depth, usage if masks else 0, 0, 0, 0, 0, 0)
    masks = pack("<3I", *masks) if masks else b""
    return BitmapData("dib", (header + masks).ljust(size, b"\0") + b"".join(pack("<I", color) for color in colors))


def turned(recorder, change=TURN):
    """The metafile of the recorder and its picture after the change."""
    image = Recoloring(matrix=change).image(metafile_image(recorder.to_bytes()))
    return image.metafile().records, picture(file_of(image), (100, 100))


RGB565, RGB555, RGB888 = (0xF800, 0x7E0, 0x1F), (0x7C00, 0x3E0, 0x1F), (0xFF0000, 0xFF00, 0xFF)
TEN = 0x3FF, 0xFFC00, 0x3FF00000


@pytest.mark.parametrize(
    "bitmap, expected",
    [
        # Red becomes green, and dark blue dark red.
        (dib(16, [0x7C00]), (0, 255, 0)),
        (dib(16, [0xF800], masks=RGB565), (0, 255, 0)),
        (dib(16, [0xF800], masks=RGB565, size=124), (0, 255, 0)),
        (dib(16, [0xF00], masks=(0xF00, 0xF0, 0xF)), (0, 255, 0)),
        (dib(32, [0x3FF], masks=TEN), (0, 255, 0)),
        (dib(32, [0x200 << 20], masks=TEN, size=108), (128, 0, 0)),
    ],
)
def test_a_bitmap_has_the_colors_that_gdi_reads(bitmap, expected):
    recorder = emf.Recorder()
    recorder.stretch_dib(0, 0, 100, 100, 0, 0, 1, 1, SRCCOPY, 0, bitmap)
    data = file_of(Recoloring(matrix=TURN).image(metafile_image(recorder.to_bytes())))
    for playback in "gdi", "gdi+":
        assert picture(data, (100, 100), playback=playback).getpixel((50, 50)) == expected


def test_a_bitmap_that_gdi_draws_nothing_with_stays():
    recorder = wmf.Recorder()
    recorder.select_object(recorder.create_dib_pattern_brush(BS_DIBPATTERN, 0, dib(24, [0])))
    recorder.pat_blt(0, 0, 100, 100, PATCOPY)
    file = recorder.metafile()
    brush = replace(file.records[0], bitmap=dib(16, [0xF800], masks=RGB565, size=108))
    image = metafile_image(replace(file, records=(brush, *file.records[1:])).to_bytes(canonical=True))
    assert Recoloring(matrix=TURN).image(image).metafile().records[0].bitmap == brush.bitmap


def test_a_part_of_a_bitmap_that_starts_with_its_first_row_comes_from_the_right_rows():
    recorder = wmf.Recorder()
    recorder.dib_stretch_blt(0, 0, 100, 100, 0, 0, 1, 1, SRCCOPY, dib(24, [0xFF0000, 0xFF, 0xFF, 0xFF], height=-4))
    image = metafile_image(recorder.to_bytes())
    new = Recoloring(matrix=TURN).image(image)

    def color(image, playback):
        return picture(file_of(image), (100, 100), playback=playback).getpixel((50, 50))

    assert color(image, "gdi") == (255, 0, 0) != color(image, "gdi+")
    assert color(new, "gdi") == color(new, "gdi+") == (0, 255, 0)


def test_what_windows_would_lose_is_there():
    recorder = emf.Recorder()
    pattern = BitmapData("dib", pack("<IiiHHIIiiII2I", 40, 8, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0, 0xFFFFFF) + bytes(4))
    recorder.select_object(recorder.ext_create_pen(0x10000, 20, 0, BS_PATTERN, 0, (), pattern))
    recorder.move_to(0, 50)
    recorder.line_to(100, 50)
    records, image = turned(recorder)
    assert isinstance(records[0], ExtCreatePen) and image.getpixel((50, 45)) == (0, 0, 0)

    recorder = emf.Recorder()
    recorder.stretch_dib(0, 0, 100, 100, 0, 0, 1, 1, SRCAND, 0, dib(16, [0x7C00]))
    records, image = turned(recorder)
    assert isinstance(records[0], StretchDIBits) and image.getpixel((50, 50)) == (0, 255, 0)

    image = fixture("emf-rare-compressed.emf")
    old, new = (
        [record for record in item.metafile().records if isinstance(record, MaskBlt)]
        for item in (image, Recoloring(matrix=TURN).image(image))
    )
    assert any(record.src_m12 for record in old) and old == new


def test_a_black_and_white_mask_stays_one():
    header = pack("<IiiHHIIiiII", 40, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0)
    mask = BitmapData("dib", header + pack("<2I", 0, 0xFFFFFF) + bytes(4))
    for rop, expected in (SRCAND, (0, 0, 0)), (SRCCOPY, (0x33, 0x66, 0x99)):
        recorder = emf.Recorder()
        recorder.stretch_dib(0, 0, 100, 100, 0, 0, 1, 1, rop, 0, mask)
        assert turned(recorder, LIGHTER)[1].getpixel((50, 50)) == expected


def test_colors_of_the_default_palette_are_written_out():
    recorder = emf.Recorder()
    recorder.select_object(recorder.create_brush(0, 0x01000001, 0))  # Its second entry is dark red.
    recorder.rectangle(-5, -5, 105, 105)
    assert turned(recorder)[1].getpixel((50, 50)) == (0, 128, 0)


def test_a_color_that_must_change_in_another_way_for_each_kind_is_refused():
    recorder = emf.Recorder()
    recorder.ext_flood_fill(5, 5, 255, 1)
    image = metafile_image(recorder.to_bytes())
    with pytest.raises(UnsupportedOperation, match="another way for each kind"):
        Recoloring(pens=Recoloring(matrix=TURN)).image(image)
    assert Recoloring(matrix=TURN).image(image) != image


def test_metafiles_nest_as_deeply_as_the_memory_allows():
    recorder = emf.Recorder()
    recorder.set_pixel(1, 1, 255)
    data = recorder.to_bytes()
    for _ in range(400):
        recorder = Recorder(frame=(0, 0, 3000, 3000))
        recorder.draw_image(metafile_image(data), (0, 0, 100, 100))
        data = recorder.to_bytes()
    image = Recoloring(matrix=TURN).image(metafile_image(data))
    for _ in range(400):
        (image,) = images(image.metafile())
    assert image.metafile().records[0].color == 0xFF00


def dual_metafile():
    recorder = Recorder(frame=(0, 0, 3000, 3000), dual=True)
    recorder.fill_rectangles(0xFFFF0000, [(10.0, 10.0, 60.0, 60.0)])
    return metafile_image(recorder.to_bytes())


def test_a_metafile_has_its_new_colors_in_both_halves():
    recorder = Recorder(frame=(0, 0, 3000, 3000), dual=True)
    image = dual_metafile()
    recorder.draw_image(image, (0, 0, 100, 100), recolor=Recoloring(matrix=TURN))
    data = recorder.to_bytes()
    for playback in "gdi", "gdi+":
        assert picture(data, (100, 100), playback=playback).getpixel((40, 40)) == (0, 255, 0)
    inner = next(image for image in images(recorder.metafile()) if isinstance(image, MetafileImage))
    # Its half for programs without GDI+ would have the old colours.
    assert file_header(image.metafile()).dual
    assert not file_header(inner.metafile()).dual


def test_an_image_in_a_metafile_changes_too():
    inner = Recorder(frame=(0, 0, 3000, 3000))
    inner.draw_image(dual_metafile(), (0, 0, 100, 100))
    changed = Recoloring(matrix=TURN).image(metafile_image(inner.to_bytes()))
    assert picture(file_of(changed), (100, 100)).getpixel((40, 40)) == (0, 255, 0)


@pytest.mark.parametrize("nested", [False, True])
def test_a_part_of_a_bitmap_in_inches_stays_the_same_part(nested):
    """The new file of the bitmap has another resolution than the old one."""
    source = (0.0, 0.0, 0.05, 0.05)
    rows = [b"".join(bytes((255 * (x > 9), 0, 255 * (y > 9))) for x in range(20)) for y in range(20)]
    file = Image.frombytes("RGB", (20, 20), b"".join(rows))
    stream = BytesIO()
    file.save(stream, "PNG", dpi=(300, 300))
    image, change = Bitmap.from_file(stream.getvalue()), Recoloring(matrix=TURN)

    def drawn(**options):
        recorder = Recorder(frame=(0, 0, 3000, 3000))
        recorder.draw_image(image, (0, 0, 90, 90), source, unit=UnitType.INCH, **options)
        return recorder

    if nested:
        recorder = Recorder(frame=(0, 0, 3000, 3000))
        inner = metafile_image(drawn().to_bytes())
        recorder.draw_image(inner, (0, 0, 100, 100), recolor=change)
        plain = Recorder(frame=(0, 0, 3000, 3000))
        plain.draw_image(inner, (0, 0, 100, 100))
    else:
        recorder, plain = drawn(recolor=change), drawn()
    old, new = (picture(made.to_bytes(), (100, 100)) for made in (plain, recorder))
    assert recolored(old, change).tobytes() == new.tobytes()
    assert len(set(old.get_flattened_data())) > 4


def test_copies_of_a_metafile_in_its_comments_go():
    """They have the old colours, and nothing draws them where the metafile is an image."""
    old = fixture("embedded-emf-native.wmf")
    new = Recoloring(matrix=TURN).image(old)
    assert any(map(is_chunk, old.metafile().records))
    assert not any(map(is_chunk, new.metafile().records))
    recorder = emf.Recorder()
    recorder.rectangle(0, 0, 10, 10)
    copy = CommentIdentifier.PUBLIC.to_bytes(4, "little") + PublicComment.WINDOWS_METAFILE.to_bytes(4, "little")
    recorder.gdi_comment(copy + bytes(16))
    old = metafile_image(recorder.to_bytes())
    new = Recoloring(matrix=TURN).image(old)
    assert any(isinstance(record, Comment) for record in old.metafile().records)
    assert not any(isinstance(record, Comment) for record in new.metafile().records)


def test_what_gdi_fills_with_black_itself_stays():
    recorder = emf.Recorder()
    recorder.pat_blt(0, 0, 10, 10, 0x42)
    image = metafile_image(recorder.to_bytes())
    assert file_of(Recoloring(matrix=LIGHTER).image(image)) == file_of(image)


def test_a_color_of_gdi_does_not_become_transparent():
    image = fixture("emf-shapes-unit.emf")
    change = Recoloring(color_key=(0xFF000000, 0xFFFFFFFF))
    assert picture(file_of(change.image(image))).tobytes() == picture(file_of(image)).tobytes()


def test_as_windows_refuses_new_colors():
    recorder = Recorder(frame=(0, 0, 3000, 3000), as_windows=True)
    with pytest.raises(UnsupportedOperation, match="recolor"):
        recorder.draw_image(bitmap(), (0, 0, 10, 12), recolor=CHANGES["gamma"])


def test_a_gray_matrix_that_changes_alpha_is_refused():
    with pytest.raises(UnsupportedOperation, match="gray_matrix"):
        Recoloring(matrix=TURN, gray_matrix=MIX)


@pytest.mark.parametrize(
    "options",
    [
        {"gray_matrix": GRAY},
        {"threshold": 1.5},
        {"matrix": GRAY[:-1]},
        {"matrix": (float("nan"), *GRAY[1:])},
        {"gamma": 0},
        {"color_key": (1,)},
        {"remap": ((1, 2, 3),)},
        {"remap": ((-1, 0),)},
    ],
)
def test_other_values_are_errors(options):
    with pytest.raises(ValueError):
        Recoloring(**options)


@pytest.mark.parametrize("data", [b"", b"not a metafile"])
def test_what_is_no_metafile_stays(data):
    image = MetafileImage(MetafileType.EMF, data)
    assert Recoloring(matrix=TURN).image(image) == image


def test_the_limits_of_the_recorder_hold_for_the_metafile():
    with pytest.raises(ResourceLimitError):
        Recoloring(matrix=TURN).image(fixture("emf-shapes-unit.emf"), Limits(max_bytes=100))
