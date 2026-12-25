"""The GDI records of dual files are those of Windows.

The files in ``recordings/dual`` are those of the cases with the same names in
``scripts/emfplus_dual_cases.py`` and ``probe-windows-emfplus-recording.py``.
A ``sheet-`` is the metafile of that name in ``test/compatibility``, drawn as an image.
"""

import importlib
import struct
from dataclasses import replace
from io import BytesIO
from pathlib import Path as FilePath
from zlib import crc32

import pytest
from PIL import Image, ImageChops, ImageFilter, ImageStat

from pillow_wmf import FontCollection, Metafile, emf, render, wmf
from pillow_wmf.constants import ETO_GLYPH_INDEX, R2_NOP
from pillow_wmf.dib_header import DIBHeader
from pillow_wmf.emf.bitmaps import AlphaBlend, ExtCreatePen, StretchDIBits
from pillow_wmf.emf.fixed import CreateBrushIndirect, Rectangle, SelectObject, SelectPalette, SetROP2
from pillow_wmf.emf.variable import Comment, CreatePalette, ExtCreateFontIndirectW, Polygon16, SetPaletteEntries
from pillow_wmf.emfplus import Points, Recorder, dual
from pillow_wmf.emfplus.brushes import (
    BlendColors,
    HatchBrush,
    LinearGradientBrush,
    PathGradientBrush,
    SolidBrush,
    TextureBrush,
)
from pillow_wmf.emfplus.constants import (
    CombineMode,
    CompositingMode,
    DriverStringOption,
    FontStyle,
    LineCap,
    LineStyle,
    MetafileType,
    ObjectType,
    PenAlignment,
    PixelFormat,
    RecordType,
    TextRenderingHint,
    UnitType,
    WrapMode,
)
from pillow_wmf.emfplus.drawing import DrawImage, DrawImagePoints
from pillow_wmf.emfplus.dual import Fallback, frame_pixels
from pillow_wmf.emfplus.dual_bitmaps import color_bitmap, masked_bitmaps
from pillow_wmf.emfplus.dual_images import cut_axis
from pillow_wmf.emfplus.dual_leftovers import KEEP_DESTINATION
from pillow_wmf.emfplus.dual_objects import ObjectPlaces
from pillow_wmf.emfplus.effects import RedEyeCorrection, Tint
from pillow_wmf.emfplus.fixed import MultiplyWorldTransform, SetWorldTransform
from pillow_wmf.emfplus.gdi_records import without_runs
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.objects import Font, ImageAttributes, StringFormat
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.player import comment_data
from pillow_wmf.emfplus.regions import Region
from pillow_wmf.emfplus.stream import Payload
from pillow_wmf.emfplus.system import Object
from pillow_wmf.emfplus.validation import file_header
from pillow_wmf.font import FontFace
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.objects import BitmapData, FontRequest
from pillow_wmf.wmf.file import PlaceableHeader
from pillow_wmf.wmf.objects import Font as WmfFont

RECORDINGS = FilePath(__file__).resolve().parent / "recordings"
COMPATIBILITY = FilePath(__file__).resolve().parents[2] / "compatibility"
FONTS = FontCollection(
    FontFace.from_path(FilePath(__file__).resolve().parents[2] / "fonts" / name)
    for name in (
        "arabic.ttf",
        "cff.otf",
        "devanagari.ttf",
        "hebrew.ttf",
        "kerning.ttf",
        "marks.ttf",
        "symbols.ttf",
        "upright-mark-heights.ttf",
        "upright.ttf",
    )
)
NAMES = sorted(path.stem for path in (RECORDINGS / "dual").glob("*.emf"))
OWN_FONTS = {
    "held-239": ("composite.ttf",),
    "held-330": ("layout.ttf",),
    "text-shaped-turned": ("layout.ttf",),
    "text-shaped-units": ("layout.ttf",),
    "text-shaped-upright": [f"upright-vert{table}.ttf" for table in ("", "-gdef", "-gpos", "-gsub", "-kern")],
}
# The dither of half-transparent shapes moves on through all that a process draws, so a file starts anywhere in it.
STARTS = (
    {"gdi": 1, "failed-41": 1, "pens": 1, "regions": 27, "area-12": 1, "path-clip-2": 1, "path-clip-10": 1}
    | {
        "program-1": 1,
        "program-5": 1,
        "left-25": 1,
        "remains-13": 1,
        "remains-17": 1,
    }
    | {
        "sheet-emfplus-effects-limits": 1,
        "facing-10": 1,
        "facing-57": 1,
        "even-16": 57,
        "even-78": 53,
        "veiled-14": 1,
        "veiled-34": 60,
        "veiled-49": 44,
        "veiled-27": 1,
        "held-245": 5,
        "held-330": 11,
        "again-21": 1,
        "held-349": 3,
        "held-213": 15,
        "held-228": 15,
        "held-230": 13,
        "held-261": 11,
    }
    | dict.fromkeys(("left-5", "left-7", "left-10", "left-12", "left-14", "left-16", "left-19", "left-21"), 1)
)
SHEETS = FilePath(__file__).resolve().parents[2] / "compatibility" / "emf"
RED = 0xFFFF0000
WIDE = Bitmap.create(
    16, 12, PixelFormat.ARGB_32BPP, b"".join(bytes((x * 16, 0, y * 20, 255)) for y in range(12) for x in range(16))
)
BITMAP = Bitmap.create(2, 1, PixelFormat.ARGB_32BPP, struct.pack("<2I", RED, RED))
# The corners at which a program drew a part of a metafile, and those in the file.
CORNERS = struct.pack("<6f", 10, 12, 35, 12, 10, 42)
STORED_CORNERS = struct.pack("<6f", 9.999999, 11.999999, 34.999996, 11.999999, 9.999999, 41.999992)


def without_transforms(comments, index):
    """A comment without the transform of a metafile that the one before draws, which only dual files have."""
    records = Payload.from_bytes(comment_data(comments[index])).records
    if len(records) < 2 or not isinstance(records[0], MultiplyWorldTransform) or records[0].append:
        return comments[index]
    before = Payload.from_bytes(comment_data(comments[index - 1])).records[-1]
    assert isinstance(before, DrawImagePoints) and isinstance(records[1], SetWorldTransform)
    return Comment(Payload(records[2:]).to_bytes())


def without_gdi(windows):
    """The file that has the EMF+ records alone, and the transfer at the end that finds the bounds."""
    header = replace(file_header(windows), dual=False)
    end = next(
        index
        for index in range(len(windows.records) - 1, 0, -1)
        if isinstance(windows.records[index], emf.bitmaps.BitBlt) and windows.records[index].rop == KEEP_DESTINATION
    )
    extra = emf.fixed.SaveDC(), emf.fixed.SetICMMode(1), windows.records[end], emf.fixed.RestoreDC(-1)
    comments = [record for record in windows.records if (comment_data(record) or b"")[:4] == b"EMF+"]
    comments = [without_transforms(comments, index) for index in range(len(comments))]
    first = Comment(Payload((header,)).to_bytes())
    return replace(windows, records=(first, *comments[1:-1], *extra, comments[-1], windows.records[-1]))


def unpacked(item):
    """An image that GDI+ made, with its pixels as they are, since its compression is its own."""
    start = item.data.find(b"\x89PNG") if isinstance(item, Object) else -1
    if start < 0:
        return item.to_bytes()
    with Image.open(BytesIO(item.data[start:])) as image:
        return item.kind, item.object_id, item.data[:start], image.mode, image.size, image.tobytes()


def cleaned(record):
    """The bytes of a record without what Windows leaves where nothing reads it."""
    data = bytearray(record.to_bytes())
    if (comment_data(record) or b"")[:4] == b"EMF+" and b"\x89PNG" in data:
        return list(map(unpacked, Payload.from_bytes(comment_data(record)).records))
    if isinstance(record, emf.text.ExtTextOutW) and record.chars % 2:
        end = len(data) - len(record.data) + 2 * record.chars
        data[end : end + 2] = bytes(2)
    if isinstance(record, emf.bitmaps.StretchDIBits):
        width, height, _, bits = struct.unpack_from("<iiHH", data, record.bitmap_offset + 4)
        row = (width * bits + 31) // 32 * 4
        kept = int.from_bytes(b"\xff" * row) >> 8 * row - width * bits << 8 * row - width * bits
        for start in range(record.bits_offset, record.bits_offset + row * height, row):
            data[start : start + row] = (int.from_bytes(data[start : start + row]) & kept).to_bytes(row)
    return bytes(data)


@pytest.mark.parametrize("name", NAMES)
def test_the_records_are_those_of_windows(name, monkeypatch):
    # The device of the recordings has two colours, and no smooth text.
    monkeypatch.setattr(FontFace, "ink", lambda *_: (None, False))
    begin = Fallback.__init__

    def begin_with(self, *args):
        begin(self, *args)
        self._patterns = STARTS.get(name, 0)

    monkeypatch.setattr(Fallback, "__init__", begin_with)
    windows = Metafile.from_bytes((RECORDINGS / "dual" / f"{name}.emf").read_bytes())
    alone = RECORDINGS / f"{name}.emf"
    source = Metafile.from_bytes(alone.read_bytes()) if alone.exists() else without_gdi(windows)
    fonts = (
        extra(*OWN_FONTS[name]) if name in OWN_FONTS else FONTS if name.startswith(("text-shaped", "fonts")) else None
    )
    ours = dual(source, fonts=fonts, as_windows=True)
    assert list(map(cleaned, ours.records)) == list(map(cleaned, windows.records))
    written = {"size": 0} if any(isinstance(cleaned(record), list) for record in ours.records) else {}
    assert replace(ours.header, **written) == replace(windows.header, **written)


@pytest.mark.parametrize("name", ["metafile-12", "metafile-13"])
def test_a_part_of_a_metafile_has_the_transform_of_the_points_of_the_program(name):
    """GDI+ writes the transform of the points down, and as points those of the source under that transform."""
    windows = Metafile.from_bytes((RECORDINGS / "dual-parts" / f"{name}.emf").read_bytes())
    data = without_gdi(windows).to_bytes()
    assert data.count(STORED_CORNERS) == 1
    ours = dual(Metafile.from_bytes(data.replace(STORED_CORNERS, CORNERS)), as_windows=True)
    written = Metafile.from_bytes(ours.to_bytes().replace(CORNERS, STORED_CORNERS))
    assert list(map(cleaned, written.records)) == list(map(cleaned, windows.records))


def test_images_with_an_effect_in_a_metafile_are_where_windows_puts_them():
    """GDI+ moves the source by half a pixel for some of them, and puts mirrored ones beside their points."""
    windows = Metafile.from_bytes((RECORDINGS / "dual-parts" / "held-278.emf").read_bytes())
    ours = dual(without_gdi(windows), as_windows=True)
    fields = ("x", "y", "width", "height", "src_x", "src_y", "src_width", "src_height")
    places = [
        [[getattr(record, name) for name in fields] for record in file.records if isinstance(record, StretchDIBits)]
        for file in (ours, windows)
    ]
    assert places[0] == places[1]


@pytest.mark.parametrize("name", ["emf-state-color-space-unit", "emf-scan-bands-unit", "emf-state-color-match-unit"])
def test_a_metafile_with_rare_records_looks_the_same_in_both_halves(name):
    (path,) = COMPATIBILITY.rglob(f"{name}.emf")
    recorder = large_recorder()
    recorder.set_world_transform((0.8, 0.0, 0.0, 0.8, 40.0, 60.0))
    recorder.draw_image(MetafileImage(MetafileType.EMF, path.read_bytes()), (0, 0, 400, 400))
    assert apart(recorder, 401) < 3


def test_a_metafile_with_part_of_too_many_lines_is_refused_as_windows():
    """Windows leaves some of the lines out, which is only known for whole bitmaps and parts within them."""
    (path,) = COMPATIBILITY.rglob("emf-scan-bands-unit.emf")
    metafile = Metafile.from_bytes(path.read_bytes())
    band = next(record for record in metafile.records if isinstance(record, emf.bitmaps.SetDIBitsToDevice))
    height = abs(DIBHeader.read(band.bitmap_info).height)
    band = replace(band, src_height=height - 1, start_scan=0, scan_count=height + 5)
    content = Metafile.build((band,), bounds=(0, 0, 40, 40), frame=(0, 0, 1000, 1000))
    recorder = large_recorder(as_windows=True)
    recorder.draw_image(MetafileImage(MetafileType.EMF, content.to_bytes()), (0, 0, 400, 400))
    with pytest.raises(UnsupportedOperation, match="for part of a bitmap with more lines than it has"):
        recorder.metafile()


def test_a_metafile_with_an_unknown_colour_space_is_refused_as_windows():
    """Windows writes the file that it has for one, which only is known for sRGB."""
    records = (emf.system.CreateColorSpace(1, bytes(328)), Rectangle(0, 0, 40, 40))
    content = Metafile.build(records, bounds=(0, 0, 40, 40), frame=(0, 0, 1000, 1000))
    recorder = large_recorder(as_windows=True)
    recorder.draw_image(MetafileImage(MetafileType.EMF, content.to_bytes()), (0, 0, 50, 50))
    with pytest.raises(UnsupportedOperation, match="with a colour space other than sRGB"):
        recorder.metafile()


def test_a_metafile_whose_playback_fails_is_left_without_the_end_of_its_group():
    """What was played stays, and the device context is put back as after any other."""
    (path,) = COMPATIBILITY.rglob("emf-state-color-match-unit.emf")
    metafile = Metafile.from_bytes(path.read_bytes())
    whole = replace(metafile, records=metafile.records[-1:])
    groups, saved = [], []
    for content in (metafile, whole):
        recorder = large_recorder(as_windows=True)
        recorder.draw_image(MetafileImage(MetafileType.EMF, content.to_bytes()), (0, 0, 400, 400))
        records = recorder.metafile().records
        comments = [record.data[:8] for record in records if isinstance(record, Comment)]
        groups.append([comments.count(struct.pack("<4sI", b"GDIC", kind)) for kind in (2, 3)])
        saved.append(
            sum(isinstance(record, emf.fixed.SaveDC) for record in records)
            + sum(record.saved_dc for record in records if isinstance(record, emf.fixed.RestoreDC))
        )
    assert groups == [[1, 0], [1, 1]]
    assert saved[0] == saved[1]


def test_many_metafiles_without_equal_records_become_pixels():
    (path,) = COMPATIBILITY.rglob("emf-state-color-space-unit.emf")
    recorder = large_recorder()
    for column in range(7):  # Each a file of its own.
        data = path.read_bytes() + bytes(4 * column)
        recorder.draw_image(MetafileImage(MetafileType.EMF, data), (56 * column, 0, 52, 360))
    assert len(stored(recorder)) >= 7
    assert apart(recorder, 401) < 6  # The patterns of a brush differ.


def test_the_colors_of_palettes_in_a_metafile_are_in_its_brushes():
    colors = ((255, 0, 0, 0), (0, 160, 0, 0))
    changed = ((128, 0, 128, 0),)
    records = (
        CreatePalette(1, colors),
        CreatePalette(2, colors),
        SelectPalette(1),
        CreateBrushIndirect(1, 0, 0x1000001, 0),  # In the place of the first palette, as Windows allows.
        SelectObject(1),
        SetPaletteEntries(1, 1, changed),
        SelectPalette(2),
        SetPaletteEntries(2, 1, changed),
        CreateBrushIndirect(3, 0, 0x1000001, 0),
        SelectObject(3),
        Rectangle(0, 0, 40, 40),
    )
    recorder = Recorder(dual=True, as_windows=True)
    content = Metafile.build(records, bounds=(0, 0, 40, 40), frame=(0, 0, 1000, 1000))
    recorder.draw_image(MetafileImage(MetafileType.EMF, content.to_bytes()), (0, 0, 50, 50))
    file = Metafile.from_bytes(recorder.to_bytes())
    assert not [record for record in file.records if isinstance(record, CreatePalette | SelectPalette)]
    brushes = [record for record in file.records if isinstance(record, CreateBrushIndirect)]
    assert [brush.color for brush in brushes] == [160 << 8, 0x800080]
    (update,) = (record for record in file.records if isinstance(record, SetPaletteEntries))
    assert (update.object_index, update.entries) == (brushes[0].object_index, changed)
    assert (file.records[-1].entries, file.header.palette_count) == (changed, 1)


def pictures(recorder, *playbacks, size=(100, 100)):
    for playback in playbacks or ("gdi", "gdi+"):
        image = render(recorder.to_bytes(), size, playback=playback)
        page = Image.new("RGB", image.size, "white")
        yield Image.composite(image, page, image.info.get("wmf_alpha", Image.new("L", image.size, 255))).tobytes()


def test_a_dual_file_keeps_a_transfer_of_the_program_that_changes_nothing():
    def draw(dc):
        dc.rectangle(1, 1, 5, 5)
        dc.ellipse(2, 2, 9, 9)
        dc.pat_blt(0, 0, 4, 4, KEEP_DESTINATION)
        dc.rectangle(3, 3, 8, 8)

    recorder = Recorder(dual=True)
    recorder.fill_rectangle(RED, (10, 10, 50, 40))
    with recorder.get_dc() as dc:
        draw(dc)
    program = emf.Recorder()
    draw(program)
    kinds = [type(record) for record in recorder.metafile().records]
    drawn = [type(record) for record in program.metafile().records[:-1]]
    assert any(kinds[start : start + len(drawn)] == drawn for start in range(len(kinds)))


def test_the_closing_transfer_after_a_changed_state_is_written_once():
    recorder = Recorder(dual=True, as_windows=True)
    recorder.fill_rectangle(RED, (10, 10, 50, 40))
    with recorder.get_dc() as dc:
        dc.set_rop2(7)
        dc.set_viewport_origin(3, 3)
    kinds = [type(record) for record in recorder.metafile().records]
    assert kinds.count(emf.fixed.SetICMMode) == 2  # For the rectangle and for the transfer.
    assert kinds.count(emf.fixed.SaveDC) == kinds.count(emf.fixed.RestoreDC) == 2
    assert kinds.count(emf.bitmaps.BitBlt) == 1


def test_a_frame_that_ends_at_a_whole_pixel_reaches_no_further():
    assert frame_pixels((0, 0, 3220, 3220), (1000, 1000), (200, 200)) == (0, 0, 162, 162)  # The last one included.


def test_a_recorder_makes_both_drawings():
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.set_clip_rect((10, 10, 40, 40))
    recorder.fill_rectangle(RED, (0, 0, 30, 30))
    recorder.fill_rectangle(HatchBrush(1, RED, 0xFFFFFFFF), (35, 35, 40, 40))
    by_gdi, by_gdi_plus = pictures(recorder)
    assert by_gdi == by_gdi_plus
    assert len(set(by_gdi)) == 2


def test_the_objects_of_a_program_have_other_handles():
    recorder = Recorder(dual=True)
    with recorder.get_dc() as dc:
        dc.select_object(dc.create_brush(0, 0xFF00, 0))
    recorder.fill_rectangle(RED, (0, 0, 30, 30))
    records = recorder.metafile().records
    created = [record.object_index for record in records if isinstance(record, emf.fixed.CreateBrushIndirect)]
    assert created == [1, 2]


@pytest.mark.parametrize(
    "leave",
    (
        lambda dc: dc.set_map_mode(7),
        lambda dc: (dc.set_window_origin(20, 10), dc.set_viewport_origin(3, 4)),
        lambda dc: dc.set_rop2(7),
        lambda dc: dc.intersect_clip_rect(10, 10, 50, 50),
        lambda dc: (dc.set_background_color(0xFF), dc.set_text_color(0xFF00)),
        lambda dc: dc.set_brush_origin(3, 5),
        lambda dc: dc.set_layout(1),
        lambda dc: dc.set_world_transform(0.5, 0.0, 0.0, 0.5, 10.0, 20.0),
        lambda dc: dc.begin_path(),
        lambda dc: (dc.save_dc(), dc.set_rop2(7)),
        lambda dc: dc.select_object(dc.create_font(WmfFont(height=-12, face_name=b"Upright"))),
    ),
)
def test_what_a_program_leaves_does_not_change_the_drawings_after_it(leave):
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    with recorder.get_dc() as dc:
        leave(dc)
    recorder.fill_rectangle(RED, (0, 0, 30, 30))
    recorder.fill_rectangle(HatchBrush(1, RED, 0xFFFFFFFF), (35, 35, 40, 40))
    with recorder.get_dc() as dc:
        dc.set_rop2(13)
    recorder.fill_rectangle(0xFF0000FF, (20, 40, 10, 30))
    by_gdi, by_gdi_plus = pictures(recorder)
    assert by_gdi == by_gdi_plus
    assert len(set(by_gdi)) == 2


def test_open_figures_beside_closed_ones_stay_open():
    recorder = Recorder(dual=True)
    path = Path.create(
        ((5.0, 5.0), (50.0, 5.0), (50.0, 20.0), (5.0, 30.0), (50.0, 30.0), (50.0, 60.0)),
        (0, 1, 0x81, 0, 1, 1),
    )
    recorder.draw_path(Pen(1.0, SolidBrush(RED)), path)
    names = [type(record).__name__ for record in recorder.metafile().records]
    assert names.count("Polygon16") == names.count("Polyline16") == 1


def test_a_dual_file_is_no_source():
    recorder = Recorder(dual=True)
    recorder.fill_rectangle(RED, (0, 0, 30, 30))
    with pytest.raises(ValueError, match="alone"):
        dual(recorder.metafile())
    with pytest.raises(ValueError, match="alone"):
        dual(emf.Recorder().metafile())


def test_what_draws_nothing_leaves_the_device_context_alone():
    recorder = Recorder(dual=True)
    recorder.fill_rectangle(0x00FF0000, (0, 0, 30, 30))
    recorder.fill_rectangle(0x01FF0000, (0, 0, 30, 30))
    recorder.fill_region(RED, Region.empty())
    recorder.draw_lines(Pen(5.0, SolidBrush(RED)), ((10, 10), (10, 10)))
    recorder.set_clip_rect((5, 5, 30, 30))
    recorder.fill_region(RED, Region.combined(7, Region.rect(10, 10, 5, 5), Region.rect(20, 10, 5, 5)))
    assert {type(record).__name__ for record in recorder.metafile().records} == {"Comment", "Eof"}


@pytest.mark.parametrize(("surrounding", "expected"), [((RED, 0x800000FF), 0x8080FF), ((), 0xFFFFFF)])
def test_text_with_a_path_gradient_has_a_colour_halfway(surrounding, expected):
    """The first is what Windows records for the sheets ``text-brushes`` and ``string-brushes``."""
    brush = PathGradientBrush(0, 0xFFFFFFFF, (20, 20), surrounding, Points.floats([(0, 0), (40, 0), (0, 40)]))
    recorder = Recorder(dual=True, as_windows=True)
    recorder.draw_string("A", Font(12.0, 2, 0, "Liberation Sans"), (0, 0, 60, 30), brush)
    colours = [record.color for record in recorder.metafile().records if isinstance(record, emf.fixed.SetTextColor)]
    assert expected in colours


def created_pens(pen):
    recorder = Recorder(dual=True, as_windows=True)
    recorder.draw_lines(pen, ((3, 75), (18, 78)))
    return [
        (record.style, record.width, record.color)
        for record in recorder.metafile().records
        if isinstance(record, emf.bitmaps.ExtCreatePen)
    ]


def test_a_thin_line_in_physical_units_is_a_plain_pen():
    """As Windows records those of the sheet ``shapes-pen-transforms``, without dashes and opaque."""
    red = SolidBrush(0x80FF0000)
    assert created_pens(Pen(0.75, SolidBrush(0xFF000000), UnitType.POINT, line_style=LineStyle.DASH)) == [
        (74240, 16, 0)
    ]
    assert created_pens(Pen(0.6, red, UnitType.POINT, start_cap=LineCap.ROUND)) == [(73728, 13, 0xFF)]
    # GDI+ widens no line in these units, and so draws nothing of a wide one from the EMF+ records.
    assert created_pens(Pen(3.0, red, UnitType.POINT)) == []


def test_a_thin_line_that_covers_no_area_is_refused():
    with pytest.raises(UnsupportedOperation, match="covers no area"):
        created_pens(Pen(0.75, HatchBrush(0, RED, 0xFF000000), UnitType.POINT))


def test_a_drawing_of_nothing_has_the_reversed_frame_of_windows():
    header = Recorder(dual=True).metafile().header
    assert (header.bounds, header.frame) == ((0, 0, -1, -1), (0, 0, -26, -26))


def row(*pixels):
    return [tuple(pixels)]


@pytest.mark.parametrize(("colors", "bits"), ((2, 1), (3, 4), (16, 4), (17, 8), (256, 8), (257, 16)))
def test_bitmaps_have_a_palette_for_few_colours(colors, bits):
    bitmap = color_bitmap(row(0xFF000000, 0xFFFFFFFF, *(0xFF000000 + 5 * index for index in range(1, colors - 1))))
    assert struct.unpack_from("<H", bitmap.data, 14) == (bits,)


@pytest.mark.parametrize(
    ("length", "first", "last", "size", "expected"),
    (
        (30, 0, 10, 10, (0, 30)),
        (30, 0, 20, 10, (0, 15)),  # Half of it has an end in binary,
        (30, 0, 15, 10, (0, 19)),  # and two thirds have none.
        (-30, 0, 15, 10, (0, -20)),  # Singles are rounded down, away from nothing here.
        (-30, -5, 10, 10, (-10, -20)),
        (31, -4, 12, 10, (7, 19)),
        (10, -1, 9, 10, (1, 8)),
        (9, -2, 7, 8, (2, 6)),
        (40, -3, 12, 12, (7, 31)),
    ),
)
def test_a_destination_is_cut_with_its_source(length, first, last, size, expected):
    assert cut_axis(length, first, last, size) == expected


def test_the_clip_paths_of_turned_images_take_one_place():
    recorder = Recorder()
    matrix = 0.0, 1.0, -1.0, 0.0, 50.0, 0.0
    for left in range(40):
        recorder.set_world_transform((*matrix[:4], 50.0 + left, 0.0))
        recorder.draw_image(BITMAP, (left, 0, 20, 20), (0, 0, 2, 1))
    objects, drawn = {}, []
    records = dual(recorder.metafile(), as_windows=True).records
    payloads = (comment_data(record) or b"" for record in records)
    for record in (r for data in payloads if data[:4] == b"EMF+" for r in Payload.from_bytes(data).records):
        if isinstance(record, Object):
            objects[record.object_id] = record.object_type
        elif isinstance(record, (DrawImage, DrawImagePoints)):
            drawn.append(objects[record.image])
    assert objects == {0: ObjectType.IMAGE, 1: ObjectType.PATH, 2: ObjectType.REGION}
    assert drawn == [ObjectType.IMAGE] * 40


def test_an_object_is_stored_again_after_others_took_its_place():
    places = ObjectPlaces()
    first = Object.create(0, BITMAP)
    assert places.store(first, more=False) is first
    for left in range(64):
        slot, records = places.add(Font(20.0, 2, 0, f"Font {left}"), once=False)
        assert [record.object_id for record in records] == [slot]
    again, changed = places.use(DrawImage(0xFFFFFFFF, UnitType.PIXEL, (0, 0, 2, 1), (0, 0, 9, 9), image=0))
    assert again.object_id == changed.image
    assert again.data == first.data


@pytest.mark.parametrize("alpha", (0, 3))
def test_an_image_that_is_hardly_there_is_not_drawn(alpha):
    recorder = Recorder(dual=True)
    recorder.draw_image(Bitmap.create(1, 1, PixelFormat.ARGB_32BPP, struct.pack("<I", alpha << 24)), (3, 3, 9, 9))
    assert not [record for record in recorder.metafile().records if isinstance(record, StretchDIBits)]


def test_a_mask_paints_what_is_opaque_enough():
    mask, colors = masked_bitmaps(row(0xFF0000FF, 0, 0xFF000000, 0))
    assert mask.data[-4:] == bytes((0b10100000, 0, 0, 0))
    assert colors.data[-4:] == bytes((0x21, 0x01, 0, 0))


LARGE = {"device": ReferenceDevice((400, 400), (100, 100)), "frame": (0, 0, 10000, 10000)}


def large_recorder(**options):
    return Recorder(dual=True, **LARGE, **options)


def turned_image(recorder, matrix=(0.0, 1.0, -1.0, 0.0, 50.0, 0.0)):
    recorder.set_world_transform(matrix)
    recorder.draw_image(BITMAP, (0, 0, 20, 20), (0, 0, 2, 1))


def sheet(name):
    return Metafile.from_bytes((SHEETS / f"emfplus-{name}.emf").read_bytes())


@pytest.mark.parametrize("name", ("clipping-unknown-nodes", "shapes-draw-records", "shapes-pen-transforms"))
def test_what_gdi_plus_skips_or_draws_with_rare_records_has_a_dual_file(name):
    made = dual(sheet(name))
    assert file_header(made).dual
    assert len(made.records) > len(sheet(name).records)


@pytest.mark.parametrize("name", ("text-refused", "records-unknown-modes"))
def test_text_with_an_unknown_hint_has_the_quality_that_windows_writes(name):
    fonts = [record for record in dual(sheet(name)).records if isinstance(record, ExtCreateFontIndirectW)]
    assert any(record.font.quality == 3 for record in fonts)  # Not smoothed.


def test_a_compressed_metafile_shows_nothing_as_in_gdi_plus():
    with pytest.raises(UnsupportedOperation, match="a metafile that is compressed"):
        dual(sheet("images-other-formats"), as_windows=True)
    made = dual(sheet("images-other-formats"))
    assert file_header(made).dual


@pytest.mark.parametrize("start", (0, 400))
def test_a_metafile_larger_than_the_clip_around_it_is_whole(start):
    """The clip is one of the page, also for a metafile with other pixels."""
    corner = start * 9999 // 400
    inner = Recorder(device=LARGE["device"], frame=(corner, corner, corner + 9999, corner + 9999))
    inner.fill_rectangle(0xFFFF0000, (start + 40, start + 40, 320, 320))
    recorder = large_recorder()
    recorder.set_clip_rect((0, 0, 150, 150))
    recorder.draw_image(MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes()), (10, 10, 130, 130))
    assert apart(recorder, 401) < 0.5


@pytest.mark.parametrize("unit, pixels", ((UnitType.MILLIMETER, 100 / 25.4), (UnitType.INCH, 100.0)))
def test_a_metafile_in_other_units_has_the_size_of_the_emf_plus_drawing(unit, pixels):
    """It lacks one unit of the page, a whole inch here."""
    inner = Recorder(**LARGE)
    inner.fill_rectangle(0xFFFF0000, (40, 40, 320, 320))
    recorder = large_recorder()
    recorder.set_page_unit(unit)
    image = MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes())
    recorder.draw_image(image, tuple(side / pixels for side in (20, 20, 360, 360)))
    assert apart(recorder, 401) < 2


def test_an_image_in_a_metafile_away_from_the_origin_is_drawn():
    """It lies outside the pixels of the picture around the metafile."""
    inner = Recorder(device=LARGE["device"], frame=(10000, 10000, 20000, 20000))
    output = BytesIO()
    Image.new("RGB", (30, 30), "red").save(output, "PNG")
    inner.draw_image(Bitmap.from_file(output.getvalue()), (440, 440, 320, 320))
    recorder = large_recorder()
    recorder.draw_image(MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes()), (0, 0, 400, 400))
    assert apart(recorder, 401) < 1
    assert next(iter(pictures(recorder, "gdi", size=(401, 401)))).count(b"\xff\0\0") > 90000


def test_a_turned_metafile_with_only_its_bounding_box_in_the_clip_is_not_drawn():
    recorder = large_recorder()
    recorder.set_clip_rect((0, 0, 40, 40))
    recorder.set_world_transform((0.7, 0.7, -0.7, 0.7, 200, 0))
    recorder.draw_image(green_metafile(), (0, 0, 280, 280))
    assert not apart(recorder, 401)


def test_a_wmf_in_a_metafile_is_where_that_puts_it():
    """The viewport of the WMF, half as large as its window, does not move it."""
    content = wmf.Recorder()
    content.select_object(content.create_brush(0, 0xFF, 0))
    content.rectangle(10, 10, 90, 90)
    inner = Recorder(**LARGE)
    picture = content.to_bytes(placeable=PlaceableHeader(0, 0, 100, 100, 96))
    inner.draw_image(MetafileImage.from_placeable(picture), (0, 0, 50, 50))
    recorder = large_recorder()
    recorder.draw_image(MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes()), (200, 100, 400, 400))
    assert apart(recorder, 401) < 0.5


def test_a_turned_image_with_a_mirrored_source_is_beside_its_points():
    """The place and the number of colours are those of Windows, for the points (84, 100), (120, 103) and (88, 124)."""
    records = dual(sheet("images-sources"), as_windows=True).records
    polygon = [record for record in records if isinstance(record, Polygon16)][-1]
    picture = [record for record in records if isinstance(record, StretchDIBits)][-1]
    assert polygon.points == ((96, 101), (132, 104), (136, 128), (100, 125))
    assert picture.bitmap_size == 392


@pytest.mark.parametrize(
    ("matrix", "place", "size", "pixels"),
    (
        ((0.5, 0.8660254, -0.8660254, 0.5, 60, 50), (47, 50, 21, 22), (23, 23), 2079299941),
        ((1, 1.7320508, -1.7320508, 1, 60, 50), (33, 50, 43, 44), (26, 26), 1591766752),
    ),
)
def test_a_turned_image_has_the_pixels_of_windows(matrix, place, size, pixels):
    """The file stores one without its enlargement, dithered to 16 bits. The checksums are of what Windows wrote."""
    colors = (0xFF000000 | 8 * x << 16 | 16 * y << 8 | x * y for y in range(16) for x in range(16))
    image = Bitmap.create(16, 16, PixelFormat.ARGB_32BPP, struct.pack("<256I", *colors))
    recorder = Recorder()
    recorder.set_world_transform(matrix)
    recorder.draw_image(image, (0, 0, 16, 16))
    *_, record = (
        item for item in dual(recorder.metafile(), as_windows=True).records if isinstance(item, StretchDIBits)
    )
    assert (record.x, record.y, record.width, record.height) == place
    assert (record.src_width, record.src_height) == size
    start = record.bits_offset
    assert crc32(record.to_bytes()[start : start + record.bits_size]) == pixels


@pytest.mark.parametrize(("clip", "written"), (((0, 0, 30, 100), True), ((0, 0, 29, 100), False)))
def test_a_turned_image_that_touches_its_clip_is_written(clip, written):
    """GDI+ keeps one beside the clip, which shows nothing, but not one a pixel farther away."""
    recorder = Recorder()
    recorder.set_clip_rect(clip)
    turned_image(recorder, (0.9, 0.1, -0.1, 0.9, 32, 10))
    records = dual(recorder.metafile(), as_windows=True).records
    assert any(isinstance(record, StretchDIBits) for record in records) == written


@pytest.mark.parametrize(
    ("draw", "message"),
    (
        (
            lambda recorder: recorder.draw_image(
                Bitmap.create(30, 30, PixelFormat.ARGB_32BPP, bytes((0, 0, 90, 255)) * 900),
                (0, 0, 30, 30),
                effect=RedEyeCorrection(((11, 11, 19, 19),)),
            ),
            "red eyes corrected by what is in memory",
        ),
    ),
)
def test_what_has_no_records_yet_is_refused(draw, message):
    recorder = Recorder()
    draw(recorder)
    with pytest.raises(UnsupportedOperation, match=message):
        dual(recorder.metafile(), as_windows=True)


def test_the_recorder_makes_the_records_of_windows_if_asked():
    boxes = []
    for as_windows in (False, True):
        recorder = Recorder(dual=True, as_windows=as_windows)
        recorder.clear(RED)
        recorder.fill_rectangle(RED, (20, 20, 20, 20))
        boxes.append([record.bounds for record in recorder.metafile().records if isinstance(record, Polygon16)])
    assert boxes[0][0] != (0, 0, 1, 1) == boxes[1][0]
    assert boxes[0][1:] == boxes[1][1:]


INSET = {"alignment": PenAlignment.INSET}
TURNED = (20, 10), (80, 30), (0, 70)
LINEAR = LinearGradientBrush(0, (30, 35, 20, 30), (0x80FF0000, 0x8000FF00, 0x80FF0000, 0x8000FF00))
RECT = (10, 10, 60, 40)
TRANSLUCENT = Bitmap.create(60, 40, PixelFormat.ARGB_32BPP, bytes((0, 128, 255, 90)) * 2400)


def drawn(name, *args, **how):
    return lambda recorder: getattr(recorder, name)(*args, **how)


COPIES = drawn("set_compositing_mode", CompositingMode.SOURCE_COPY)


def pen(width, color=RED, unit=UnitType.WORLD, **how):
    return Pen(width, SolidBrush(color), unit, **how)


@pytest.mark.parametrize(
    "draw",
    (
        (drawn("clear", RED),),
        (drawn("set_clip_rect", (10, 10, 40, 40)), drawn("clear", RED)),
        (
            drawn("set_clip_region", Region.combined(4, Region.rect(10, 10, 50, 50), Region.rect(20, 20, 10, 10))),
            drawn("clear", RED),
        ),
        (drawn("clear", 0), drawn("fill_rectangle", RED, (5, 5, 20, 20))),
        (drawn("fill_rectangle", RED, (5, 5, 20, 20)), drawn("clear", 0), drawn("fill_rectangle", RED, (9, 9, 5, 5))),
        (
            drawn("fill_rectangle", RED, (5, 5, 50, 50)),
            drawn("set_compositing_mode", CompositingMode.SOURCE_COPY),
            drawn("fill_region", 0, Region.rect(10, 40, 10, 10)),
        ),
        (drawn("set_clip_rect", (50, 50, -30, -20)), drawn("fill_rectangle", RED, (0, 0, 90, 90))),
        (drawn("set_clip_region", Region.rect(50, 50, -30, -20)), drawn("fill_rectangle", RED, (0, 0, 90, 90))),
        (drawn("draw_lines", pen(6.0, unit=UnitType.POINT), ((10, 10), (80, 60))),),
    ),
)
def test_the_gdi_records_keep_what_those_of_windows_lose(draw):
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    for step in draw:
        step(recorder)
    by_gdi, by_gdi_plus = pictures(recorder)
    assert by_gdi == by_gdi_plus


@pytest.mark.parametrize(
    "draw",
    (
        (drawn("clear", 0x80FF0000),),
        (drawn("fill_rectangle", RED, (5, 5, 20, 20)), drawn("clear", 0x80FF0000)),
        (COPIES, drawn("fill_rectangle", 0x03FF8000, (10, 10, 60, 20))),
        (drawn("fill_rectangle", RED, (5, 5, 50, 50)), COPIES, drawn("fill_ellipse", 0x800000FF, (10, 10, 60, 20))),
        (COPIES, drawn("draw_lines", pen(6.0, 0x4000FF00), ((10, 10), (80, 60)))),
        (COPIES, drawn("fill_rectangle", LINEAR, RECT)),
        (COPIES, drawn("fill_rectangle", TextureBrush(0, TRANSLUCENT), RECT)),
        (COPIES, drawn("draw_image", TRANSLUCENT, RECT)),
    ),
)
def test_copied_colours_are_those_of_a_window(draw):
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    for step in draw:
        step(recorder)
    halves = [Image.frombytes("RGB", (100, 100), data) for data in pictures(recorder, "gdi", "gdi+window")]
    # The edges of a shape can be apart by a pixel.
    for x, y in (0, 0), (40, 30), (42, 34):
        one, other = (image.getpixel((x, y)) for image in halves)
        assert all(abs(a - b) <= 3 for a, b in zip(one, other, strict=True))


@pytest.mark.parametrize("blend", (((0.6, 1.0), (0xFFFF0000, 0xFF00FF00)), ((0.3,), (0xFFFF0000,))))
def test_the_ends_of_opaque_gradients_are_not_lost(blend):
    brush = LinearGradientBrush(0, (0, 0, 80, 80), (RED, RED, RED, RED), preset_colors=BlendColors(*blend))
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.fill_rectangle(brush, (0, 0, 80, 80))
    halves = [Image.frombytes("RGB", (100, 100), data) for data in pictures(recorder, "gdi", "gdi+window")]
    assert max(high for _, high in ImageChops.difference(*halves).getextrema()) <= 6


def test_the_pixels_of_enlarged_images_blend():
    image = Bitmap.create(2, 2, PixelFormat.RGB_32BPP, struct.pack("<4I", 0xFF0000, 0xFF00, 0xFF, 0xFFFFFF))
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.draw_image(image, (10, 10, 60, 60))
    # Further on they lose their opacity towards the edges.
    halves = [Image.frombytes("RGB", (100, 100), data).crop((12, 12, 40, 40)) for data in pictures(recorder)]
    assert max(high for _, high in ImageChops.difference(*halves).getextrema()) <= 16


def apart(recorder, side=101):
    """The mean difference of the two pictures, blurred, at a size where neither is stretched."""
    images = [Image.frombytes("RGB", (side, side), data) for data in pictures(recorder, size=(side, side))]
    difference = ImageChops.difference(*(image.filter(ImageFilter.BoxBlur(2)) for image in images))
    return max(ImageStat.Stat(difference).mean)


HALF = 0x80FF0000
SLOPE = Bitmap.create(
    16,
    16,
    PixelFormat.ARGB_32BPP,
    struct.pack("<256I", *(17 * x << 24 | 0xFF << 8 * (y // 6) for y in range(16) for x in range(16))),
)
EVEN = Bitmap.create(2, 2, PixelFormat.ARGB_32BPP, struct.pack("<4I", HALF, 0x800000FF, 0x800000FF, HALF))
BLOCKS = Bitmap.create(
    16, 16, PixelFormat.ARGB_32BPP, (struct.pack("<I", HALF) * 8 + struct.pack("<I", 0x800000FF) * 8) * 16
)
FADING = LinearGradientBrush(0, (0, 0, 100, 100), (RED, 0x20800000, RED, 0x20800000))


def turned_rectangles(recorder):
    recorder.rotate_world_transform(20)
    recorder.fill_rectangles(HALF, [(20, 0, 50, 40), (50, 20, 40, 40)])


def blends(recorder):
    return [record for record in recorder.metafile().records if isinstance(record, AlphaBlend)]


@pytest.mark.parametrize("side", (101, 303))
@pytest.mark.parametrize(
    "draw",
    (
        drawn("fill_rectangles", HALF, [(10, 10, 50, 50), (30, 30, 50, 50)]),
        drawn("fill_ellipse", HALF, (10, 10, 80, 60)),
        drawn("fill_polygon", HALF, ((10, 10), (90, 30), (40, 90))),
        turned_rectangles,
        drawn("draw_ellipse", pen(9.0, HALF), (15, 15, 70, 70)),
        drawn("draw_lines", pen(8.0, HALF, line_style=LineStyle.DASH), ((10, 10), (90, 50), (20, 80))),
        drawn("fill_rectangle", FADING, (0, 0, 100, 100)),
        drawn("fill_ellipse", FADING, (10, 10, 80, 80)),
        drawn("fill_rectangle", LinearGradientBrush(0, (0, 0, 100, 100), (RED, 0) * 2), (0, 0, 14, 100)),
        drawn("fill_rectangle", TextureBrush(0, BLOCKS), (10, 10, 64, 64)),
        drawn("draw_image", SLOPE, (10, 10, 64, 64)),
        drawn("draw_image", SLOPE, (80, 80, -64, -64)),
        drawn("draw_image", SLOPE, ((30, 10), (90, 30), (10, 70))),
    ),
)
def test_what_is_half_transparent_is_the_same_in_both_halves(draw, side):
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.fill_rectangle(0xFFFFFF00, (0, 40, 100, 30))
    draw(recorder)
    assert blends(recorder)
    images = [Image.frombytes("RGB", (side, side), data) for data in pictures(recorder, size=(side, side))]
    levels = ImageChops.difference(*images).convert("L").histogram()
    assert sum(levels[40:]) < 0.05 * side * side


def opaque_with(shadow):
    """An image of 100 by 100 pixels, opaque at the left, and those of ``shadow`` half transparent."""
    pixels = [0xFF0000FF if x < 60 else 0 for _ in range(100) for x in range(100)]
    for x, y in shadow:
        pixels[100 * y + x] = 0x80000000
    return Bitmap.create(100, 100, PixelFormat.ARGB_32BPP, struct.pack("<10000I", *pixels))


def test_a_small_shadow_beside_much_that_is_opaque_is_blended():
    recorder = small_recorder()
    recorder.draw_image(opaque_with((x, y) for x in range(70, 80) for y in range(20, 40)), (0, 0, 100, 100))
    (shadow,) = blends(recorder)
    assert (shadow.x, shadow.y) == pytest.approx((70, 20), abs=1)
    assert (shadow.width, shadow.height) == pytest.approx((10, 20), abs=2)
    assert stored(recorder)
    halves = [Image.frombytes("RGB", (100, 100), data).crop((72, 22, 78, 38)) for data in pictures(recorder)]
    assert max(high for _, high in ImageChops.difference(*halves).getextrema()) <= 3


def test_smoothed_edges_are_not_blended():
    recorder = small_recorder()
    recorder.draw_image(opaque_with((x, y) for x in (60, 61) for y in range(100)), (0, 0, 100, 100))
    assert stored(recorder) and not blends(recorder)


def test_shadows_that_are_far_apart_are_stored_without_what_is_between_them():
    shadow = [(x + corner, y + corner) for corner in (0, 90) for x in range(5) for y in range(5)]
    recorder = small_recorder()
    recorder.draw_image(opaque_with(shadow), (0, 0, 100, 100))
    assert len(blends(recorder)) == 2
    assert sum(len(record.to_bytes()) for record in blends(recorder)) < 1000


def test_windows_own_records_have_no_blended_ones():
    recorder = Recorder()
    recorder.fill_ellipse(HALF, (10, 10, 80, 60))
    recorder.draw_image(SLOPE, (10, 10, 64, 64))
    kinds = [type(record) for record in dual(recorder.metafile(), as_windows=True).records]
    assert AlphaBlend not in kinds


def test_what_readers_without_alphablend_show_draws_nothing_here():
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.fill_ellipse(HALF, (10, 10, 80, 60))
    metafile = recorder.metafile()
    modes = [record.mode for record in metafile.records if isinstance(record, SetROP2)]
    assert modes[0] == R2_NOP and modes[-1] != R2_NOP
    colors = [record.color for record in metafile.records if isinstance(record, CreateBrushIndirect)]
    assert colors == [0x7F7FFF]  # As on white paper.
    rest = replace(metafile, records=tuple(r for r in metafile.records if not isinstance(r, AlphaBlend)))
    shown = render(rest.to_bytes(), (100, 100), playback="gdi")
    assert shown.info.get("wmf_alpha", Image.new("L", (100, 100))).getbbox() is None


def test_an_even_alpha_needs_no_pixels_with_one():
    recorder = Recorder(dual=True)
    recorder.draw_image(EVEN, (10, 10, 64, 64), attributes=ImageAttributes(0))
    recorder.fill_rectangle(HALF, (10, 10, 640, 640))
    assert (blends(recorder)[-1].src_width, blends(recorder)[-1].src_height) == (1, 1)
    assert len(blends(recorder)[-1].to_bytes()) < 200


FAR = 3e6
FAR_CORNERS = [(-FAR, -FAR), (FAR, 60 - FAR), (35, FAR)]


@pytest.mark.parametrize("mode", (CombineMode.UNION, CombineMode.XOR))
def test_a_clip_with_a_path_that_reaches_far_is_no_refusal(mode):
    recorder = Recorder(**LARGE)
    recorder.set_clip_rect((10, 10, 40, 40))
    recorder.set_clip_path(Path.create(FAR_CORNERS, (0, 1, 0x81)), mode)
    recorder.fill_rectangle(RED, (0, 0, 100, 100))
    file = dual(emf.Metafile.from_bytes(recorder.to_bytes()))
    gdi, plus = halves(file)
    assert gdi.tobytes() == plus.tobytes()
    assert len(set(gdi.tobytes())) == 2


def green_metafile():
    content = emf.Recorder()
    content.select_object(content.create_brush(0, 0xFF, 0))
    content.rectangle(0, 0, 90, 90)
    return MetafileImage(MetafileType.EMF, content.metafile().to_bytes())


def small_recorder():
    return Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))


@pytest.mark.parametrize("wrap", (WrapMode.TILE, WrapMode.TILE_FLIP_XY, WrapMode.CLAMP))
@pytest.mark.parametrize("place", ((10, 10, 80, 80), ((20, 10), (80, 20), (10, 70)), ((90, 10), (10, 10), (90, 90))))
def test_what_attributes_put_beside_an_image_is_in_both_halves(wrap, place):
    image = Bitmap.create(20, 20, PixelFormat.RGB_32BPP, struct.pack("<20I", *[0xFF0000] * 10, *[0xFF] * 10) * 20)
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    attributes = ImageAttributes(wrap, 0xFF00FF00)
    recorder.draw_image(image, place, (-20, -20, 60, 60), attributes=attributes)
    assert apart(recorder) < 10


def test_slightly_enlarged_images_have_the_pixels_of_the_drawing_where_they_change():
    image = Bitmap.create(8, 1, PixelFormat.RGB_32BPP, struct.pack("<8I", *[0xFF0000, 0xFF] * 4))
    recorder = Recorder(dual=True)
    # Repeated, as the only row would fade out below otherwise.
    recorder.draw_image(image, (10, 10, 24, 60), attributes=ImageAttributes(0))
    record, *_ = (record for record in recorder.metafile().records if isinstance(record, StretchDIBits))
    assert record.src_width == 24
    assert record.src_height < 16  # All rows are the same.
    assert (record.width, record.height) == (24, 60)


def stored(recorder):
    return [record for record in recorder.metafile().records if isinstance(record, StretchDIBits)]


def test_a_dual_file_draws_an_image_with_an_effect_once():
    """GDI+ writes the image that it makes of it, too, which shows a mirrored one twice."""
    for alpha, source in ((255, (0, 0, 9, 9)), (255, (9, 9, -9, -9)), (128, (0, 0, 9, 9))):
        image = Bitmap.create(9, 9, PixelFormat.ARGB_32BPP, bytes((0, 0, 200, alpha)) * 81)
        halves = []
        for recorder in (Recorder(**LARGE), Recorder(dual=True, **LARGE)):
            recorder.draw_image(image, (80, 80, 160, 160), source, effect=Tint(120, 50))
            halves.append(next(pictures(recorder, "gdi+")))
        assert halves[0] == halves[1]
        assert alpha < 255 or apart(recorder, 401) < 3


def test_smooth_pixels_are_stored_small():
    colors = [0xFF000000 | 10 * x << 16 | 10 * y << 8 for y in range(20) for x in range(20)]
    recorder = Recorder(dual=True, device=ReferenceDevice((400, 400), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.draw_image(Bitmap.create(20, 20, PixelFormat.RGB_32BPP, struct.pack("<400I", *colors)), (0, 0, 390, 390))
    assert sum(record.bits_size for record in stored(recorder)) < 10_000
    assert apart(recorder, 401) < 3


def test_a_small_mark_in_an_even_image_is_not_lost():
    colors = [0xFFFFFFFF] * 10000
    for x in range(40, 48):
        colors[5000 + x] = colors[5100 + x] = 0xFF0000FF
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.draw_image(Bitmap.create(100, 100, PixelFormat.RGB_32BPP, struct.pack("<10000I", *colors)), (0, 0, 98, 98))
    by_gdi, _ = (Image.frombytes("RGB", (101, 101), data) for data in pictures(recorder, size=(101, 101)))
    assert min(red for _, (red, _, _) in by_gdi.getcolors(1 << 16)) < 80


def test_only_what_the_clip_shows_of_a_brush_is_stored():
    brush = LinearGradientBrush(
        0, (0, 0, 40, 30), (RED, 0xFF0000FF, RED, 0xFF0000FF), transform=(0.8, 0.6, -0.6, 0.8, 0.0, 0.0)
    )
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.set_clip_rect((10, 10, 20, 20))
    recorder.fill_ellipse(brush, (-300, -300, 700, 700))
    assert stored(recorder)
    assert all(record.width <= 21 and record.height <= 21 for record in stored(recorder))


@pytest.mark.parametrize("corners", (((80, 10), (10, 10), (80, 80)), ((30, 10), (90, 30), (10, 70))))
def test_a_turned_metafile_is_in_both_halves(corners):
    recorder = small_recorder()
    recorder.draw_image(green_metafile(), corners)
    assert apart(recorder) < 10


@pytest.mark.parametrize("angle", (0, 30, 90, 200))
def test_a_part_of_a_metafile_under_a_transform_is_in_both_halves(angle):
    recorder = small_recorder()
    recorder.translate_world_transform(50, 50)
    recorder.rotate_world_transform(angle)
    recorder.draw_image(green_metafile(), (-20, -20, 40, 40), source=(20, 20, 30, 30))
    assert apart(recorder) < 10


@pytest.mark.parametrize("angle", (0, 30, 90))
def test_a_metafile_thinner_than_a_pixel_does_not_become_large_or_disappear(angle):
    recorder = small_recorder()
    recorder.translate_world_transform(50, 50)
    recorder.rotate_world_transform(angle)
    recorder.draw_image(green_metafile(), (0, 0, 40, 0.4))
    (gdi,) = pictures(recorder, "gdi")
    assert 0 < sum(bytes(pixel) != b"\xff\xff\xff" for pixel in zip(*[iter(gdi)] * 3, strict=True)) <= 3 * 41


def test_a_metafile_that_shows_nothing_has_no_records():
    empty = MetafileImage(MetafileType.EMF, emf.Recorder().metafile().to_bytes())
    plain = small_recorder().metafile().records
    for image, options in ((empty, {}), (green_metafile(), {"source": (0, 0, 0, 0)})):
        recorder = small_recorder()
        recorder.draw_image(image, (10, 10, 40, 40), **options)
        drawn = [type(record) for record in recorder.metafile().records if not isinstance(record, Comment)]
        assert drawn == [type(record) for record in plain if not isinstance(record, Comment)]


@pytest.mark.parametrize("across", (0, 30))
def test_a_translucent_shape_in_a_part_of_a_metafile_is_in_both_halves(across):
    inner = Recorder(device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    inner.fill_ellipse(0x80FF0000, (10, 10, 60, 60))
    recorder = small_recorder()
    recorder.translate_world_transform(across, 0)
    image = MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes())
    recorder.draw_image(image, (10, 10, 50, 50), source=(0, 0, 50, 50))
    assert apart(recorder) < 10


@pytest.mark.parametrize("end", (0xFFFFFF00, 0x40FFFF00))
@pytest.mark.parametrize("angle", (0, 90, 180, 270))
def test_a_small_gradient_is_smooth_and_does_not_start_with_its_last_color(angle, end):
    recorder = small_recorder()
    brush = LinearGradientBrush.create((0, 0, 5, 5), 0xFF0000FF, end)
    recorder.translate_world_transform(50.4, 50.4)
    recorder.rotate_world_transform(angle)
    recorder.fill_ellipse(brush, (0, 0, 5, 5))
    images = [Image.frombytes("RGB", (1010, 1010), data) for data in pictures(recorder, size=(1010, 1010))]
    difference = ImageChops.difference(*(image.filter(ImageFilter.BoxBlur(5)) for image in images))
    assert max(high for _, high in difference.crop((460, 460, 550, 550)).getextrema()) < 60


def test_a_clip_path_with_the_pixels_of_a_rectangle_keeps_its_form_enlarged():
    recorder = small_recorder()
    recorder.set_clip_path(Path.create([(50, 48.4), (51.6, 50), (50, 51.6), (48.4, 50)], [0, 1, 1, 0x81]))
    recorder.fill_rectangle(RED, (0, 0, 100, 100))
    plus, gdi = (data.count(b"\xff\x00\x00") for data in pictures(recorder, size=(1000, 1000)))
    assert 480 < plus < 560
    assert abs(plus - gdi) < 60


@pytest.mark.parametrize(
    "draw",
    (
        drawn("draw_rectangle", pen(12.0, **INSET), (10, 10, 60, 60)),
        drawn("draw_rectangle", pen(10.0, line_style=LineStyle.DASH, **INSET), (10, 10, 60, 60)),
        drawn("draw_ellipse", pen(12.0, compound=(0.0, 0.3, 0.7, 1.0), **INSET), (10, 10, 60, 60)),
        drawn("draw_rectangle", pen(1.0, line_style=LineStyle.DASH, **INSET), (10, 10, 60, 60)),
        drawn("draw_lines", pen(4.0, transform=(3, 0, 0, 1, 0, 0)), ((10, 10), (80, 10), (80, 80))),
        drawn("draw_lines", pen(14.0, end_cap=LineCap.TRIANGLE), ((20, 20), (70, 60))),
        drawn("draw_lines", pen(0.7, unit=UnitType.POINT, line_style=LineStyle.DASH), ((9, 9), (80, 60))),
        drawn("draw_lines", Pen(0.75, HatchBrush(0, RED, 0xFFFF0000), UnitType.POINT), ((9, 9), (80, 60))),
        drawn("fill_rectangle", LINEAR, (30, 35, 20, 30)),
        drawn("draw_image", BITMAP, TURNED, (0, 0, 2, 1)),
        drawn("draw_image", BITMAP, TURNED, (2, 0, -2, 1)),
        drawn("draw_image", WIDE, ((30, 20), (66, 26), (34, 44)), (14, 1, -12, 10)),
        drawn("draw_image", BITMAP, (10, 10, 60, 40), (0, 0, 0.004, 0.004), unit=UnitType.INCH),
    ),
)
def test_both_halves_look_the_same_from_afar(draw):
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    draw(recorder)
    blurred = [Image.frombytes("RGB", (100, 100), data).filter(ImageFilter.BoxBlur(3)) for data in pictures(recorder)]
    assert max(most for _, most in ImageChops.difference(*blurred).getextrema()) < 90


def figures(recorder):
    """The two pictures at a size where neither is stretched. They may be a pixel apart there."""
    for data in pictures(recorder, size=(101, 101)):
        image = Image.frombytes("RGB", (101, 101), data)
        box = ImageChops.invert(image).getbbox()
        yield box and image.crop(box).tobytes()


THIN_DASHES = pen(0.04, line_style=LineStyle.DASH, transform=(1, 0, 0, 1, 0, 0))
ROUND = {"start_cap": LineCap.ROUND, "end_cap": LineCap.ROUND}


@pytest.mark.parametrize(
    "draw",
    (
        # GDI would draw the caps.
        drawn("draw_lines", pen(8.0, **ROUND), ((30, 30), (30, 30))),
        drawn("draw_lines", pen(1.0, line_style=LineStyle.DOT), ((10, 10), (12, 10))),
        drawn(
            "draw_lines", pen(6.0, line_style=LineStyle.DASH, end_cap=LineCap.TRIANGLE, **INSET), ((9, 20), (80, 20))
        ),
        # Nothing of this is to be seen.
        drawn("draw_lines", pen(0.96, 0, **ROUND), ((10, 10), (60, 10), (30, 40))),
        drawn("draw_string", "AB", Font(20.0, UnitType.PIXEL, 0, "Liberation Sans"), (10, 10, 80, 40), 0x00FF0000),
    ),
)
def test_thin_short_and_invisible_drawings_are_alike_in_both_halves(draw):
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    draw(recorder)
    by_gdi, by_gdi_plus = figures(recorder)
    assert by_gdi == by_gdi_plus


def test_a_thin_line_that_lets_white_through_ends_with_its_colour_on_paper():
    """Some readers take every mode of a pen for R2_COPYPEN."""
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.fill_rectangles(0xFFFFFFFF, ((0, 0, 100, 100),))
    recorder.draw_lines(pen(1.0, 0x80404040), ((10, 10), (60, 10)))
    pens = [each.color for each in recorder.metafile().records if isinstance(each, ExtCreatePen)]
    by_gdi, _ = (Image.frombytes("RGB", (101, 101), data) for data in pictures(recorder, size=(101, 101)))
    assert (pens[-1] & 0xFF,) * 3 == by_gdi.getpixel((30, 10)) == (0x9F,) * 3


@pytest.mark.parametrize(
    "draw",
    (
        # Dashes back over themselves have no area, and neither have those of a closed line of two points.
        drawn("draw_lines", pen(1.0, line_style=LineStyle.DASH), ((10, 10), (60, 10), (30, 10))),
        drawn("draw_polygon", pen(1.0, line_style=LineStyle.DASH), ((10, 10), (60, 40))),
        drawn("draw_lines", pen(1.6, line_style=LineStyle.DOT), ((10, 10), (70, 10))),
    ),
)
def test_thin_dashes_are_at_most_a_pixel_apart_in_both_halves(draw):
    """GDI ends the lines of its pens at other pixels than GDI+."""
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    draw(recorder)
    images = [Image.frombytes("RGB", (101, 101), data) for data in pictures(recorder, size=(101, 101))]
    for image, other in (images, images[::-1]):
        assert ImageChops.invert(image).getbbox()
        assert ImageChops.lighter(image, other.filter(ImageFilter.MinFilter(3))).tobytes() == image.tobytes()


@pytest.mark.parametrize("width", [1.0, 1.5, 1.9])
@pytest.mark.parametrize("scale", [(20, 1), (1, 20), (1.9, 1)])
def test_a_thin_pen_is_as_uneven_as_the_scale(scale, width):
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.scale_world_transform(*scale)
    corners = (10, 20), (50, 20), (50, 80), (10, 40)
    recorder.draw_lines(Pen(width, SolidBrush(RED)), [(x / scale[0], y / scale[1]) for x, y in corners])
    assert apart(recorder) < 5


def test_a_thin_dashed_pen_keeps_its_width_under_a_scale():
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.scale_world_transform(30.0, 30.0)
    recorder.draw_lines(THIN_DASHES, ((0.3, 0.3), (2.8, 0.3)))
    by_gdi, by_gdi_plus = figures(recorder)
    assert by_gdi == by_gdi_plus


@pytest.mark.parametrize("name", ("records-multi-format", "records-multi-format-single"))
@pytest.mark.parametrize("as_windows", (False, True))
def test_only_what_precedes_a_choice_of_formats_has_gdi_records(name, as_windows):
    kinds = [type(record) for record in dual(sheet(name), as_windows=as_windows).records]
    assert kinds.count(Polygon16) == 2
    assert kinds.count(emf.fixed.Rectangle) == 1


def test_an_image_wider_than_gdi_plus_reaches_and_unseen_text_have_no_records():
    recorded = [record for record in dual(sheet("shapes-degenerate"), fonts=FONTS).records]
    assert not any(isinstance(record, emf.text.ExtTextOutW) for record in recorded)
    assert all(getattr(record, "src_width", 0) <= 0x7FFF for record in recorded)


@pytest.mark.parametrize("style", (LineStyle.SOLID, LineStyle.DASH))
@pytest.mark.parametrize("over", (False, True), ids=("paper", "drawing"))
@pytest.mark.parametrize(
    "brush",
    (
        SolidBrush(RED),
        SolidBrush(0x80FF0000),
        HatchBrush(4, RED, 0xFF0000FF),
        LinearGradientBrush(0, (0, 0, 100, 100), (RED, 0x80800000, RED, 0x80800000)),
    ),
    ids=("opaque", "transparent", "hatch", "gradient"),
)
def test_thin_boxes_keep_their_sides_in_a_smaller_picture(brush, over, style):
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    if over:
        recorder.fill_rectangle(0xFFFFFF00, (0, 0, 100, 100))
    for x in range(3, 90, 13):
        recorder.draw_rectangle(Pen(1.0, brush, line_style=style), (x, 20, 9, 60))
    counts = []
    for data in pictures(recorder, size=(61, 61)):
        page = Image.frombytes("RGB", (61, 61), data).crop((0, 20, 61, 40))
        background = page.getpixel((60, 0))
        counts.append([x for x in range(61) if any(page.getpixel((x, y)) != background for y in range(20))])
    by_gdi, by_gdi_plus = counts
    assert len(by_gdi) == 14  # Each side is a pixel wide.
    assert all({x - 1, x, x + 1} & set(by_gdi_plus) for x in by_gdi)


def test_a_thin_line_keeps_what_shows_through_the_holes_of_its_brush():
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.fill_rectangle(0xFFFFFF00, (0, 0, 120, 120))
    texture = TextureBrush(0, Bitmap.create(4, 1, PixelFormat.ARGB_32BPP, struct.pack("<4I", RED, RED, 0, 0)))
    recorder.draw_lines(Pen(1.0, texture), ((5, 50), (95, 50)))
    by_gdi, by_gdi_plus = (
        Image.frombytes("RGB", (101, 101), data).crop((10, 50, 42, 51)) for data in pictures(recorder, size=(101, 101))
    )
    assert by_gdi.tobytes() == by_gdi_plus.tobytes()
    assert sorted(by_gdi.getcolors()) == [(16, (255, 0, 0)), (16, (255, 255, 0))]


def test_a_brush_that_paints_nothing_needs_no_records():
    source = sheet("brushes-linear-corners")
    assert dual(source).records
    with pytest.raises(UnsupportedOperation, match="a brush that paints nothing"):
        dual(source, as_windows=True)


@pytest.mark.parametrize("name", ("solid-ff000000-region", "strokes"))
def test_nothing_changes_where_windows_loses_nothing(name):
    source = without_gdi(Metafile.from_bytes((RECORDINGS / "dual" / f"{name}.emf").read_bytes()))
    default, windows = (
        [record for record in dual(source, as_windows=way).records[1:] if type(record).__name__ != "SetStretchBltMode"]
        for way in (False, True)
    )
    assert default == windows


def test_a_turned_clip_of_millions_of_pixels_still_cuts():
    recorder = Recorder(dual=True, device=ReferenceDevice((100, 100), (100, 100)), frame=(0, 0, 10000, 10000))
    recorder.rotate_world_transform(3)
    recorder.set_clip_rect((20, -1e8, 40, 2e8))
    recorder.reset_world_transform()
    recorder.fill_rectangle(RED, (10, 10, 70, 70))
    both = [Image.frombytes("RGB", (100, 100), data) for data in pictures(recorder, "gdi", "gdi+window")]
    assert [image.getpixel((40, 50)) for image in both] == [(255, 0, 0)] * 2
    assert [image.getpixel((12, 12)) for image in both] == [(255, 255, 255)] * 2
    difference = ImageChops.difference(*both).convert("L").point(lambda value: value and 255)
    assert not difference.filter(ImageFilter.MinFilter(3)).getbbox()  # GDI has other pixels along a slope.


@pytest.mark.parametrize("playback", ("gdi", "gdi+"))
def test_a_damaged_terminal_clip_hides_what_follows(playback):
    image = Image.open(BytesIO(dual(sheet("records-terminal-clips")).to_bytes()))
    image.load(playback=playback, size=(128, 128))
    assert [image.convert("RGB").getpixel((90, y)) for y in (57, 121)] == [(255, 255, 255)] * 2


def drawn(draw, family="Liberation Sans", fonts=None, **format):
    """The dual file of a recording, and its text, fonts and lines in GDI records."""
    recorder = Recorder(dual=True, fonts=fonts)
    draw(recorder, Font(20.0, UnitType.PIXEL, 0, family), StringFormat(**format))
    metafile = recorder.metafile()
    kinds = emf.text.ExtTextOutW, emf.variable.ExtCreateFontIndirectW
    return metafile, *([record for record in metafile.records if isinstance(record, kind)] for kind in kinds)


def test_a_half_transparent_text_does_not_hide_one_whose_recorded_box_is_narrower_than_its_letter():
    source = emf.Metafile.from_bytes((COMPATIBILITY / "emf" / "emfplus-text-large.emf").read_bytes())
    texts = [r for r in dual(source, fonts=extra("layout.ttf")).records if isinstance(r, emf.text.ExtTextOutW)]
    # The others are blended, as shapes.
    assert [(text.chars, text.bounds[0] == text.bounds[2]) for text in texts] == [(1, True)]


def halves(metafile, size=(120, 120)):
    images = []
    for playback in ("gdi+", "gdi"):
        with Image.open(BytesIO(metafile.to_bytes())) as image:
            image.load(playback=playback, background="white", fonts=FONTS)
            images.append(image.convert("L").crop((0, 0, *size)))
    return images


@pytest.mark.parametrize("scale", ((-1.0, 1.0), (1.0, -1.0)))
def test_mirrored_text_is_mirrored_in_both_halves(scale):
    """Windows' own records turn it by 180 degrees."""

    def draw(recorder, font, format):
        recorder.translate_world_transform(60.0, 60.0)
        recorder.scale_world_transform(*scale)
        recorder.draw_string("FL", font, (0, 0, 0, 0), 0xFF000000, format)

    metafile, texts, _ = drawn(draw)
    assert texts
    images = halves(metafile)
    boxes = [image.point(lambda level: 255 * (level < 128)).getbbox() for image in images]
    assert all(abs(one - other) <= 1 for one, other in zip(*boxes, strict=True))


def test_a_font_is_made_under_the_transform_that_it_is_for():
    """LibreOffice gives it another size otherwise."""

    def draw(recorder, font, format):
        for scale in (-1.0, 0.5, 3.0):
            recorder.scale_world_transform(scale, 1.0)
            recorder.draw_string("FL", font, (0, 0, 0, 0), 0xFF000000, format)

    metafile, texts, fonts = drawn(draw)
    assert len(texts) == len(fonts) == 3
    transforms = emf.fixed.ModifyWorldTransform, emf.fixed.SetWorldTransform
    ours = [each for each in metafile.records if isinstance(each, (*transforms, type(fonts[0]), type(texts[0])))]
    before = [ours[index - 1] for index, each in enumerate(ours) if isinstance(each, type(fonts[0]))]
    assert all(isinstance(each, transforms) for each in before)


def test_a_line_under_text_goes_through_the_transform():
    def draw(recorder, font, format):
        recorder.translate_world_transform(30.0, 40.0)
        recorder.scale_world_transform(0.5, 0.5)
        recorder.draw_string("FL", replace(font, style=4, em_size=40.0), (0, 0, 0, 0), 0xFF000000, format)

    metafile, (text,), _ = drawn(draw)
    (line,) = (record for record in metafile.records if isinstance(record, emf.variable.Polyline16))
    (left, y), (right, end) = ((x / 16, y / 16) for x, y in line.points)
    assert text.y <= y == end < text.y + 4
    assert abs(left - text.x) < 1 and right > text.x + 20


@pytest.mark.parametrize("style", (FontStyle.UNDERLINE, FontStyle.STRIKEOUT))
def test_a_line_is_as_long_as_the_one_that_gdi_plus_draws(style):
    """It records a shorter one, as wide as the text is before it is hinted."""

    def draw(recorder, font, format):
        font = replace(font, style=FontStyle.BOLD | style, em_size=13.0)
        recorder.draw_string("illi illi illi", font, (4, 4, 0, 0), 0xFF000000, format)

    def length(metafile):
        (line,) = (record for record in metafile.records if isinstance(record, emf.variable.Polyline16))
        return (line.points[1][0] - line.points[0][0]) / 16

    metafile, _, _ = drawn(draw)
    rights = [image.point(lambda level: 255 * (level < 128)).getbbox()[2] for image in halves(metafile)]
    assert abs(rights[0] - rights[1]) <= 1
    recorder = Recorder(dual=True, as_windows=True)
    draw(recorder, Font(9.0, UnitType.PIXEL, 0, "Liberation Sans"), StringFormat())
    assert length(metafile) > length(recorder.metafile()) + 1


def test_clusters_are_on_their_own_where_a_glyph_is_off_the_line():
    def draw(text):
        return lambda recorder, font, format: recorder.draw_string(text, font, (0, 0, 0, 0), 0xFF000000, format)

    _, texts, _ = drawn(draw("aa"), "Pillow WMF Marks", FONTS)
    assert [text.chars for text in texts] == [2]
    recorder = Recorder(dual=True, fonts=FONTS, as_windows=True)
    draw("a\u0323aa")(recorder, Font(20.0, UnitType.PIXEL, 0, "Pillow WMF Marks"), StringFormat())
    records = recorder.metafile().records
    assert [record.chars for record in records if isinstance(record, emf.text.ExtTextOutW)] == [2, 1, 1]
    # GDI cuts off the mark, which goes below the descent, so it is drawn as a shape with its letter.
    metafile, texts, _ = drawn(draw("a\u0323aa"), "Pillow WMF Marks", FONTS)
    assert [text.chars for text in texts] == [1, 1]
    assert close(metafile, FONTS)


@pytest.mark.parametrize(
    ("family", "charset"), (("Pillow WMF Symbols", 2), ("Pillow WMF CFF", 1), ("Pillow WMF Kerning", 0))
)
def test_a_font_has_the_character_set_of_its_kind(family, charset):
    def draw(recorder, font, format):
        recorder.draw_string("AB", font, (0, 0, 0, 0), 0xFF000000, format)

    _, _, (font,) = drawn(draw, family, FONTS)
    assert font.font.charset == charset


def test_text_without_ink_has_no_records():
    def draw(recorder, font, format):
        recorder.draw_string("  ", font, (0, 0, 0, 0), 0xFF000000, format)

    assert not drawn(draw)[1]


def test_text_whose_font_name_gdi_cannot_hold_is_drawn_as_shapes():
    """With the @ of upright text the name has 32 characters, and Windows leaves the text out."""

    def draw(recorder, font, format):
        recorder.draw_string("\u3042", font, (0, 0, 0, 0), 0xFF000000, format)

    family = "Pillow WMF Upright Mark Heights"
    assert drawn(draw, family, FONTS)[1]
    metafile, texts, _ = drawn(draw, family, FONTS, flags=2)
    assert not texts and ink(halves(metafile)[1])
    recorder = Recorder(dual=True, fonts=FONTS, as_windows=True)
    draw(recorder, Font(20.0, UnitType.PIXEL, 0, family), StringFormat(flags=2))
    assert not any(isinstance(record, (emf.text.ExtTextOutW, Polygon16)) for record in recorder.metafile().records)


def ink(image):
    """The box of what is darker than the paper."""
    return image.point(lambda level: 255 * (level < 250)).getbbox()


def string(text, brush=0xFF000000, matrix=(1.0, 0.0, 0.0, 1.0, 20.0, 40.0), size=40.0, box=(0, 0, 0, 0), below=None):
    def draw(recorder, font, format):
        if below is not None:
            recorder.fill_rectangle(below, (0, 0, 120, 120))
        recorder.multiply_world_transform(matrix)
        recorder.set_text_rendering_hint(TextRenderingHint.ANTIALIAS)
        recorder.draw_string(text, replace(font, em_size=size), box, brush, format)

    return draw


SHEARED, UNEVEN = (1.0, 0.0, -0.6, 1.0, 45.0, 30.0), (0.4, 0.0, 0.0, 1.5, 20.0, 20.0)
ACROSS = LinearGradientBrush(0, (0, 0, 60, 60), (0xFFFF0000, 0xFF0000FF, 0xFFFF0000, 0xFF0000FF))


@pytest.mark.parametrize(
    ("draw", "as_text"),
    (
        (string("FL"), True),
        (string("FL", matrix=SHEARED), True),
        (string("FL", matrix=UNEVEN), True),
        (string("FL", 0x80000000), True),
        (string("FL", 0x80000000, below=0xFFC0C0C0), False),
        (string("FL", 0x80000000, below=0xFFC0C0C0, size=12.0), True),
        (string("FL", 0x80000000, SHEARED, below=0xFFC0C0C0), False),
        (string("FL", HatchBrush(4, 0xFF000000, 0xFF808080)), False),
        (string("FL", ACROSS), False),
        (string("FL", box=(0, 0, 45, 25)), True),
    ),
)
def test_text_looks_the_same_in_both_halves(draw, as_text):
    metafile, texts, _ = drawn(draw)
    assert bool(texts) == as_text
    images = [image.filter(ImageFilter.BoxBlur(6)) for image in halves(metafile)]
    assert min(images[0].get_flattened_data()) < 230
    assert ImageChops.difference(*images).getextrema()[1] < 45


def test_a_clip_for_the_box_of_a_string_is_there_only_if_it_cuts_ink():
    def clips(box):
        metafile, *_ = drawn(string("FL", box=box))
        return sum(isinstance(record, emf.fixed.IntersectClipRect) for record in metafile.records)

    assert not clips((0, 0, 90, 60))
    assert clips((0, 0, 45, 25))


def test_only_the_upright_characters_that_gdi_draws_otherwise_become_shapes():
    """GDI doesn't turn the long vowel mark, whose glyph for vertical text it doesn't find."""

    def draw(text):
        return lambda recorder, font, format: recorder.draw_string(text, font, (20, 0, 0, 0), 0xFF000000, format)

    assert len(drawn(draw("\u3042\u4e00"), "Pillow WMF Upright", FONTS, flags=2)[1]) == 2
    metafile, texts, _ = drawn(draw("\u3042\u30fc"), "Pillow WMF Upright", FONTS, flags=2)
    assert [text.chars for text in texts] == [1]
    boxes = [ink(image) for image in halves(metafile)]
    assert all(abs(one - other) <= 1 for one, other in zip(*boxes, strict=True))


def copied(hint):
    def draw(recorder, font, format):
        recorder.set_text_rendering_hint(hint)
        recorder.fill_rectangle(0xFF0000FF, (0, 0, 120, 120))
        recorder.set_compositing_mode(CompositingMode.SOURCE_COPY)
        recorder.draw_string("FL", replace(font, em_size=40.0), (20, 20, 0, 0), 0x80000000, format)

    return draw


def test_text_is_not_copied_with_clear_type():
    """GDI+ draws none in this mode, and text with other hints in place of what is below."""
    assert not drawn(copied(TextRenderingHint.CLEAR_TYPE_GRID_FIT))[1]
    metafile, texts, _ = drawn(copied(TextRenderingHint.SINGLE_BIT_PER_PIXEL))
    assert texts
    (color,) = {record.color for record in metafile.records if isinstance(record, emf.fixed.SetTextColor)}
    assert color == 0


def test_half_transparent_text_in_a_metafile_has_records():
    inner = Recorder()
    string("FL", 0x80000000, below=0xFFC0C0C0)(inner, Font(20.0, UnitType.PIXEL, 0, "Liberation Sans"), StringFormat())
    image = MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes())
    recorder = Recorder(dual=True)
    recorder.draw_image(image, (0, 0, 100, 100))
    assert recorder.metafile().records


def saved(recorder, draw):
    state = recorder.save()
    draw()
    recorder.restore(state)


def contained(recorder, draw):
    state = recorder.begin_container()
    draw()
    recorder.end_container(state)


@pytest.mark.parametrize(
    "way, as_windows, by_default",
    (
        (lambda recorder, draw: draw(), "+30 -30 +20 -20", "+30 -30 +20 -20"),
        (saved, "+30 +20 -20 +20 -20 -30", "+30 -30 +20 -20"),
        (contained, "+30 +20 -20 +20 -20 -30", "+30 -30 +20 -20"),
    ),
)
def test_a_state_of_a_metafile_in_a_dual_file_has_its_own_font(way, as_windows, by_default):
    """Windows deletes it with the state, but not the font of the state around it."""
    inner = Recorder()

    def draw(size=20.0):
        font = Font(size, UnitType.PIXEL, 0, "Liberation Sans")
        inner.draw_string("FL", font, (0, 0, 0, 0), 0xFF000000, StringFormat())

    draw(30.0)
    way(inner, draw)
    way(inner, draw)
    image = MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes())
    for how, expected in ((True, as_windows), (False, by_default)):
        recorder = Recorder(dual=True, as_windows=how)
        recorder.draw_image(image, (0, 0, 100, 100))
        fonts, seen = {}, []
        for record in recorder.metafile().records:
            if isinstance(record, ExtCreateFontIndirectW) and record.font.height < 0:
                fonts[record.object_index] = -record.font.height
                seen.append(f"+{-record.font.height}")
            elif isinstance(record, emf.fixed.DeleteObject) and record.object_index in fonts:
                seen.append(f"-{fonts.pop(record.object_index)}")
        assert " ".join(seen) == expected


def test_windows_keeps_a_font_for_another_hint():
    inner = Recorder()
    for hint in (TextRenderingHint.ANTIALIAS, TextRenderingHint.CLEAR_TYPE_GRID_FIT):
        inner.set_text_rendering_hint(hint)
        sentence("FL")(inner, Font(20.0, UnitType.PIXEL, 0, "Liberation Sans"), StringFormat())
    image = MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes())
    for as_windows, qualities in ((True, [4]), (False, [4, 5])):
        recorder = Recorder(dual=True, as_windows=as_windows)
        recorder.draw_image(image, (0, 0, 100, 100))
        fonts = [r.font for r in recorder.metafile().records if isinstance(r, ExtCreateFontIndirectW)]
        assert [font.quality for font in fonts if font.height < 0] == qualities


def test_white_in_a_metafile_has_a_brush_of_its_own():
    inner = Recorder()
    inner.fill_rectangles(0xFFFFFFFF, [(0, 0, 40, 40)])
    recorder = Recorder(dual=True, as_windows=True)
    recorder.draw_image(MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes()), (0, 0, 100, 100))
    colors = [record.color for record in recorder.metafile().records if isinstance(record, CreateBrushIndirect)]
    assert colors == [0xFFFFFF]


def extra(*names):
    """A collection of other fonts."""
    folder = FilePath(__file__).resolve().parents[2] / "fonts"
    return FontCollection(FontFace.from_path(folder / name) for name in names)


def close(metafile, fonts, by=2):
    """Whether what both halves show has the same box, but for some pixels."""
    boxes = []
    for playback in ("gdi+", "gdi"):
        with Image.open(BytesIO(metafile.to_bytes())) as image:
            image.load(playback=playback, background="white", fonts=fonts)
            boxes.append(image.convert("L").point(lambda level: 255 * (level < 128)).getbbox())
    return all(abs(one - other) <= by for one, other in zip(*boxes, strict=True))


def sentence(text, size=20.0, at=(10, 10, 0, 0)):
    def draw(recorder, font, format):
        recorder.draw_string(text, replace(font, em_size=size), at, 0xFF000000, format)

    return draw


def test_words_that_gdi_would_shape_otherwise_become_shapes():
    """GDI joins no Arabic letters of a font without OpenType layout, whose own forms GDI+ finds."""
    fonts = extra("legacy.ttf")
    text = "\u0628\u0644\u0628 \ufe91"
    metafile, texts, _ = drawn(sentence(text), "Pillow WMF Legacy", fonts)
    assert close(metafile, fonts)
    assert sum(record.chars for record in texts) < len(text)


@pytest.mark.parametrize(
    ("text", "kept"), (("\u3042\u30b3\u30b3\u30b3\u30ab", 3), ("\u202e\u30b1\u30b1\u30ab\u202c\u05d0", 0))
)
def test_upright_text_that_is_joined_or_runs_backward_becomes_shapes(text, kept):
    """GDI joins none of it, and writes it from the top."""
    fonts = extra("upright-joins.ttf")
    metafile, texts, _ = drawn(sentence(text, 30.0, (40, 5, 0, 0)), "Pillow WMF Upright Joins", fonts, flags=2)
    assert sum(record.chars for record in texts) == kept
    assert close(metafile, fonts, 3)


def test_a_simulated_slant_of_postscript_letters_is_in_the_transform():
    """GDI makes them lean less than GDI+ does."""

    def fonts(family, **how):
        recorder = Recorder(dual=True, fonts=FONTS, **how)
        recorder.draw_string("A", Font(20.0, UnitType.PIXEL, FontStyle.ITALIC, family), (9, 9, 0, 0), RED)
        records = recorder.metafile().records
        sheared = [r for r in records if isinstance(r, emf.fixed.ModifyWorldTransform) and r.m21]
        return [bool(r.font.italic) for r in records if isinstance(r, ExtCreateFontIndirectW)], bool(sheared)

    assert fonts("Pillow WMF CFF") == ([False], True)
    assert fonts("Pillow WMF CFF", as_windows=True) == ([True], False)
    assert fonts("Liberation Mono") == ([True], False)


def driver(glyphs, step, at=(20.0, 60.0), size=40.0, options=DriverStringOption.CMAP_LOOKUP):
    def draw(recorder, font, _):
        places = [(at[0] + step * index, at[1]) for index in range(len(glyphs))]
        recorder.draw_driver_string(glyphs, replace(font, em_size=size), places, 0xFF000000, options)

    return draw


@pytest.mark.parametrize(
    ("text", "step", "options"),
    (
        ("\u05dc\u05d5\u05dd", 25.0, 1),  # GDI would write it from the right.
        ("a\x1fg", 25.0, 1),
        ("gHo", -25.0, 1),
        ("\u0644\u0645", 25.0, 3),
    ),
)
def test_characters_at_places_look_the_same_in_both_halves(text, step, options):
    metafile, *_ = drawn(driver(text, step, (75.0 if step < 0 else 20.0, 60.0), options=options), fonts=FONTS)
    assert close(metafile, FONTS)


def test_hebrew_at_places_stays_text():
    text = "\u05dc\u05d5\u05dd"
    metafile, texts, _ = drawn(driver(text, 25.0), fonts=FONTS)
    assert close(metafile, FONTS)
    assert [record.text.decode("utf-16-le") for record in texts] == [*text]


@pytest.mark.parametrize(
    ("family", "as_windows", "named"),
    (("Liberation Sans", False, True), ("Liberation Sans", True, False), ("Some", False, False)),
)
def test_the_numbers_of_glyphs_become_characters_if_the_font_is_known(family, as_windows, named):
    """Programs that aren't Windows show the numbers in an EMF as other characters."""
    cmap = FONTS.resolve(FontRequest(face_name="Liberation Sans")).cmap
    glyphs = [cmap[ord(character)] for character in "Hog"]
    recorder = Recorder(dual=True, fonts=FONTS, as_windows=as_windows)
    driver(glyphs, 25.0, options=0)(recorder, Font(20.0, UnitType.PIXEL, 0, family), None)
    (record,) = [r for r in recorder.metafile().records if isinstance(r, emf.text.ExtTextOutW)]
    assert bool(record.options & ETO_GLYPH_INDEX) != named
    assert record.text == ("Hog".encode("utf-16-le") if named else struct.pack("<3H", *glyphs))


def test_letters_that_a_font_lacks_are_alike_in_both_halves():
    """GDI would take them from another font."""
    metafile, texts, _ = drawn(sentence("Hg", 40.0), "Pillow WMF Hebrew", FONTS)
    assert close(metafile, FONTS)
    assert not texts


@pytest.mark.parametrize(
    "draw", (sentence("\u0e17\u0e48"), driver("\u200f", 25.0, size=100.0)), ids=("thin strokes", "a mark with a sign")
)
def test_signs_show_in_both_halves(draw):
    """Outlines thinner than a pixel can fall between the pixels, and GDI leaves out marks of direction."""

    def on_white(recorder, font, format):
        recorder.fill_rectangle(0xFFFFFFFF, (0, 0, 120, 120))
        draw(recorder, font, format)

    one, other = (ink(half) for half in halves(drawn(on_white, fonts=FONTS)[0], (100, 100)))
    assert all(abs(a - b) <= 2 for a, b in zip(one, other, strict=True))


def test_the_outlines_of_letters_are_on_the_pixels_of_the_letters():
    def hatched(recorder, font, format):
        recorder.fill_rectangle(0xFFFFFFFF, (0, 0, 120, 120))
        brush = HatchBrush(5, 0xFF000000, 0xFF400000)
        recorder.draw_string("og", replace(font, em_size=50.0), (10, 10, 0, 0), brush, format)

    one, other = halves(drawn(hatched, fonts=FONTS)[0], (100, 100))
    assert ink(one) == ink(other)


def test_a_simple_line_has_no_kerning_in_either_half():
    metafile, (text,), _ = drawn(sentence("AVTo", 40.0), fonts=FONTS)
    assert close(metafile, FONTS)
    assert text.text == "AVTo".encode("utf-16-le")


def test_gdi_is_asked_for_the_family_of_the_file_if_the_font_is_missing():
    """A computer that has it then shows it in both halves."""
    for family, asked in (("Some Family", "Some Family"), ("Pillow WMF CFF", "Pillow WMF CFF")):
        (record,) = drawn(sentence("A"), family, FONTS)[2]
        assert record.font.face_name.decode("utf-16-le").split("\0")[0] == asked
    recorder = Recorder(dual=True, fonts=FONTS, as_windows=True)
    sentence("A")(recorder, Font(20.0, UnitType.PIXEL, 0, "Some Family"), StringFormat())
    (record,) = [record for record in recorder.metafile().records if isinstance(record, ExtCreateFontIndirectW)]
    assert not record.font.face_name.startswith("Some".encode("utf-16-le"))


def test_tiny_text_does_not_stand_on_whole_pixels():
    def draw(recorder, font, format):
        recorder.scale_world_transform(0.05, 0.05)
        recorder.draw_string("FLFLFL", replace(font, em_size=40.0), (200, 200, 0, 0), 0xFF000000, format)

    metafile, (text,), _ = drawn(draw)
    assert any(isinstance(record, emf.fixed.ModifyWorldTransform) for record in metafile.records)
    steps = text.advances[:-1]
    assert max(steps) > 4  # They are those of larger letters.


@pytest.mark.parametrize(("millimetres", "placed"), (((100, 100), False), ((100, 130), True)))
def test_letters_are_as_wide_on_a_device_whose_pixels_are_not_square(millimetres, placed):
    recorder = Recorder(dual=True, device=ReferenceDevice((400, 400), millimetres))
    sentence("FLFL")(recorder, Font(20.0, UnitType.PIXEL, 0, "Liberation Sans"), StringFormat())
    records = recorder.metafile().records
    assert any(isinstance(record, emf.text.ExtTextOutW) for record in records)
    assert any(isinstance(record, emf.fixed.ModifyWorldTransform) for record in records) == placed


def test_a_bitmap_of_no_runs_is_left_out():
    """GDI+ draws nothing of it and GDI, which has nothing to draw, a box of a colour."""
    file = Metafile.from_bytes((SHEETS / "emfplus-images-bmp-gdi-runs.emf").read_bytes())
    default, windows = (dual(file, as_windows=as_windows).records for as_windows in (False, True))
    assert not any(without_runs(record) for record in default)
    assert any(without_runs(record) for record in windows)


@pytest.mark.parametrize("as_windows", (False, True))
@pytest.mark.parametrize("spare", range(4))
def test_runs_of_any_length_are_recorded(spare, as_windows):
    """Compressed bits needn't fill a multiple of four bytes, but a record does."""
    header = struct.Struct("<IiiHHIIiiII")
    table = struct.pack("<3I", 0, 0xCC4422, 0x2266AA)
    runs = bytes((10, 1, 0, 0)) * 4 + bytes((10, 2, 0, 0)) * 4 + bytes((0, 1)) + bytes(spare)
    pixels = (bytes([1]) * 10 + bytes(2)) * 4 + (bytes([2]) * 10 + bytes(2)) * 4
    pictures = []
    for compression, bits in (0, pixels), (1, runs):
        packed = header.pack(40, 10, 8, 1, 8, compression, len(bits), 0, 0, 3, 0) + table + bits
        content = emf.Recorder()
        content.stretch_dib(5, 5, 20, 16, 0, 0, 10, 8, 0xCC0020, 0, BitmapData("dib", packed))
        recorder = Recorder(dual=True, as_windows=as_windows)
        recorder.draw_image(MetafileImage(MetafileType.EMF, content.to_bytes()), (0, 0, 60, 60))
        pictures.append(render(recorder.to_bytes(), (80, 80), playback="gdi"))
    assert pictures[0].tobytes() == pictures[1].tobytes()
    colors = {color for _, color in pictures[0].getcolors(6400)}
    assert colors >= {(0xCC, 0x44, 0x22), (0x22, 0x66, 0xAA)}
    assert len(colors) == 2 or not as_windows  # GDI+ blends the enlarged pixels.


def test_text_is_laid_out_with_the_fonts_of_the_system(monkeypatch):
    recorder = Recorder(fonts=FONTS)
    sentence("A")(recorder, Font(20.0, UnitType.PIXEL, 0, "Pillow WMF CFF"), StringFormat())
    file, module = recorder.metafile(), importlib.import_module("pillow_wmf.emfplus.dual")
    monkeypatch.setattr(module, "SystemFontCollection", lambda: FONTS)
    assert dual(file).to_bytes() == dual(file, fonts=FONTS).to_bytes()
    monkeypatch.setattr(module, "SystemFontCollection", FontCollection)
    assert dual(file).to_bytes() != dual(file, fonts=FONTS).to_bytes()


def kinds_in(comment):
    return [record.kind for record in Payload.from_bytes(comment_data(comment)).records]


def test_a_drawing_without_known_records_is_an_omission():
    unknown = Pen(0.75, HatchBrush(0, RED, 0xFF000000), UnitType.POINT)
    inner = Recorder()
    inner.fill_rectangle(0xFF00FF00, (0, 0, 20, 20))
    inner.draw_rectangle(unknown, (5, 5, 60, 60))
    image = MetafileImage(MetafileType.EMF_PLUS_ONLY, inner.metafile().to_bytes())

    def drawing(*middle):
        recorder = Recorder()
        recorder.fill_rectangle(RED, (10, 10, 30, 30))
        for draw in middle:
            recorder.save()
            draw(recorder)
        recorder.fill_rectangle(RED, (50, 50, 30, 30))
        return recorder.metafile()

    whole = drawing(
        lambda recorder: recorder.draw_rectangle(unknown, (10, 10, 60, 60)),
        lambda recorder: recorder.draw_image(image, (0, 0, 90, 90)),
    )
    with pytest.raises(UnsupportedOperation, match="a thin line that covers no area"):
        dual(whole, as_windows=True)
    omissions = []
    result = dual(whole, as_windows=True, omissions=omissions)
    # They name comments of the file given, also if the dual one has others before them.
    for omission, name in zip(omissions, ("DRAWRECTS", "DRAWIMAGEPOINTS"), strict=True):
        assert omission.function == emf.RecordType.COMMENT
        assert omission.reason.startswith(f"EMF+ {name}: ") and "a thin line that covers no area" in omission.reason
        assert RecordType[name] in kinds_in(whole.records[omission.record_index])
    # The others are those of a file without it, and the EMF+ records are all there.
    expected = dual(drawing(lambda recorder: None, lambda recorder: None), as_windows=True)
    assert [x for x in result.records if comment_data(x) is None] == [
        x for x in expected.records if comment_data(x) is None
    ]
    images = (render(x.to_bytes(), (100, 100), playback="gdi+") for x in (result, whole))
    assert ImageChops.difference(*images).getbbox() is None

    none = []
    assert dual(whole, omissions=none) == dual(whole)
    assert none == []
