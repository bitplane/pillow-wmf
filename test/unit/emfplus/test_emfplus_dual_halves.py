"""The GDI records of a dual file show what its EMF+ records show, after programs, in metafiles and for copies."""

import re
import struct
from dataclasses import replace
from importlib import resources

import pytest
from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

from pillow_wmf import FontCollection, emf, render
from pillow_wmf.constants import (
    MM_ANISOTROPIC,
    PS_DASH,
    PS_INSIDEFRAME,
    R2_XORPEN,
    RGN_COPY,
    RGN_DIFF,
    RGN_OR,
    RGN_XOR,
    SRCCOPY,
)
from pillow_wmf.emf.bitmaps import CreateDIBPatternBrushPt, SetDIBitsToDevice, StretchBlt
from pillow_wmf.emf.dib import DIB_PAL_INDICES
from pillow_wmf.emf.fixed import DeleteObject, Rectangle, SelectClipPath, SetMetaRgn
from pillow_wmf.emf.records import UnknownRecord
from pillow_wmf.emf.text import ExtTextOutW
from pillow_wmf.emf.variable import Comment, ExtCreateFontIndirectW, Polygon16
from pillow_wmf.emfplus import Recorder, dual
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import (
    CompositingMode,
    FontStyle,
    MetafileType,
    PixelFormat,
    RecordType,
    UnitType,
    WrapMode,
)
from pillow_wmf.emfplus.drawing import DrawImagePoints, DrawString, FillRects
from pillow_wmf.emfplus.dual import Fallback
from pillow_wmf.emfplus.dual_metafiles import DualMetafile
from pillow_wmf.emfplus.encodings import ClipRects, Points
from pillow_wmf.emfplus.fixed import Restore, Save
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.objects import Font, ImageAttributes
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.player import comment_data
from pillow_wmf.emfplus.stream import Payload
from pillow_wmf.emfplus.system import SetTSClip, SetTSGraphics
from pillow_wmf.emfplus.writer import Writer
from pillow_wmf.font import FontFace
from pillow_wmf.gdi import BitmapData, UnsupportedOperation
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.objects import FontRequest, RegionGeometry

SIDE = 161
WHOLE = {"device": ReferenceDevice((160, 160), (160, 160)), "frame": (0, 0, 16000, 16000)}
RED, BLUE, YELLOW = 0xFFFF0000, 0xFF0000FF, 0xFFFFCC00
UPRIGHT = 10, 10, 140, 140
TURNED = (25, 20), (140, 45), (10, 130)


def apart(recorder, drawn="gdi+"):
    """How many of a hundred pixels are of another colour in one half than any near them in the other."""
    data = recorder.to_bytes()
    return far_apart(*(render(data, (SIDE, SIDE), playback=playback).convert("RGB") for playback in ("gdi", drawn)))


def far_apart(first, second):
    far = Image.new("L", first.size)
    for one, other in ((first, second), (second, first)):
        above = ImageChops.subtract(one, other.filter(ImageFilter.MaxFilter(3)))
        below = ImageChops.subtract(other.filter(ImageFilter.MinFilter(3)), one)
        for band in (*above.split(), *below.split()):
            far = ImageChops.lighter(far, band.point(lambda value: 255 * (value > 48)))
    return ImageStat.Stat(far).mean[0] / 2.55


def program(recorder, draw):
    with recorder.get_dc() as dc:
        draw(dc)


def metafile(*steps):
    recorder = Recorder(**WHOLE)
    for step in steps:
        step(recorder)
    return MetafileImage(MetafileType.EMF_PLUS_ONLY, recorder.to_bytes())


def showing(image, place):
    recorder = Recorder(dual=True, **WHOLE)
    recorder.clear(0xFFEEFFEE)
    recorder.draw_image(image, place)
    return recorder


def drawings(recorder):
    recorder.fill_ellipse(BLUE, (90, 90, 60, 60))
    recorder.fill_rectangle(0x8000AA00, (10, 70, 60, 30))
    recorder.draw_image(PIXELS, (60, 10, 12, 9))


PIXELS = Bitmap.create(
    16, 12, PixelFormat.ARGB_32BPP, b"".join(bytes((x * 16, 0, y * 20, 255)) for y in range(12) for x in range(16))
)
LEFT = {
    "origin": lambda dc: dc.set_viewport_origin(40, 0),
    "mapping": lambda dc: (dc.set_map_mode(8), dc.set_window_extent(200, 200), dc.set_viewport_extent(100, 100)),
    "world": lambda dc: (dc.set_graphics_mode(2), dc.set_world_transform(0.5, 0, 0, 0.5, 0, 0)),
    "clip": lambda dc: dc.intersect_clip_rect(0, 0, 110, 60),
    "operation": lambda dc: dc.set_rop2(R2_XORPEN),
    "brush origin": lambda dc: dc.set_brush_origin(3, 5),
    "path": lambda dc: (dc.begin_path(), dc.rectangle(0, 0, 10, 10)),
    "colours": lambda dc: (dc.set_background_color(255), dc.set_text_color(0xFF00)),
    "adjustment": lambda dc: dc.set_color_adjustment(contrast=60, brightness=-50),
    "state": lambda dc: (dc.set_rop2(6), dc.save_dc(), dc.set_rop2(R2_XORPEN), dc.intersect_clip_rect(0, 0, 60, 60)),
}


@pytest.mark.parametrize("place", (UPRIGHT, TURNED), ids=("upright", "turned"))
@pytest.mark.parametrize("leave", LEFT.values(), ids=LEFT)
def test_what_a_program_in_a_metafile_leaves_does_not_change_the_drawings_after_it(leave, place):
    image = metafile(lambda recorder: program(recorder, leave), drawings)
    assert apart(showing(image, place)) < 0.1


def test_what_a_program_adjusts_does_not_change_the_images_after_it():
    recorder = Recorder(dual=True, **WHOLE)
    program(recorder, LEFT["adjustment"])
    drawings(recorder)
    assert apart(recorder) < 0.1


def ellipse_clip(dc, mode, *box):
    dc.begin_path()
    dc.ellipse(*box)
    dc.end_path()
    dc.select_clip_path(mode)


def region_clip(dc, mode, *box):
    region = dc.create_region(RegionGeometry((box,)))
    dc.ext_select_clip_region(region, mode)
    dc.delete_object(region)


def painted(dc, color):
    brush = dc.create_brush(0, color, 0)
    dc.select_object(brush)
    dc.rectangle(-300, -300, 500, 500)
    dc.select_object(dc.get_stock_object(0))
    dc.delete_object(brush)


def confine(dc):
    dc.intersect_clip_rect(20, 20, 110, 100)
    dc.set_meta_region()


# What two programs do after another. Each paints the page then, and EMF+ records draw.
CONFINED = {
    "alone": (confine, None),
    "without a clip": (lambda dc: dc.set_meta_region(), confine),
    "before a clip": (lambda dc: (confine(dc), region_clip(dc, RGN_COPY, 60, 0, 150, 70)), None),
    "before a path": (lambda dc: (confine(dc), ellipse_clip(dc, RGN_COPY, 60, 40, 150, 150)), None),
    "before other modes": (
        lambda dc: (confine(dc), region_clip(dc, RGN_COPY, 0, 0, 50, 50), region_clip(dc, RGN_OR, 80, 60, 150, 150)),
        lambda dc: region_clip(dc, RGN_XOR, 30, 30, 90, 90),
    ),
    "before an exclusion": (confine, lambda dc: (dc.exclude_clip_rect(50, 0, 70, 160), dc.offset_clip_region(9, 9))),
    "after a path": (lambda dc: (ellipse_clip(dc, RGN_COPY, 20, 20, 140, 140), dc.set_meta_region()), None),
    "before no clip": (
        lambda dc: (confine(dc), dc.intersect_clip_rect(0, 0, 50, 50)),
        lambda dc: dc.ext_select_clip_region(None, RGN_COPY),
    ),
    "twice": (
        lambda dc: (confine(dc), region_clip(dc, RGN_COPY, 60, 0, 150, 70), dc.set_meta_region()),
        lambda dc: region_clip(dc, RGN_COPY, 0, 40, 160, 160),
    ),
    "with nothing left": (
        lambda dc: (confine(dc), region_clip(dc, RGN_COPY, 120, 120, 150, 150), dc.set_meta_region()),
        lambda dc: region_clip(dc, RGN_COPY, 0, 0, 160, 160),
    ),
    "saved": (
        lambda dc: (dc.save_dc(), confine(dc), dc.save_dc(), region_clip(dc, RGN_COPY, 0, 0, 60, 60)),
        lambda dc: (dc.restore_dc(-1), region_clip(dc, RGN_OR, 90, 90, 160, 160)),
    ),
    "restored": (
        lambda dc: (dc.intersect_clip_rect(10, 0, 160, 160), dc.save_dc(), confine(dc)),
        lambda dc: (dc.restore_dc(-1), region_clip(dc, RGN_COPY, 0, 50, 150, 150)),
    ),
    "before a clip that moves": (
        lambda dc: (confine(dc), region_clip(dc, RGN_COPY, 0, 0, 60, 60)),
        lambda dc: dc.offset_clip_region(40, 30),
    ),
    "that would move without one": (confine, lambda dc: dc.offset_clip_region(40, 30)),
    "in units": (
        lambda dc: (dc.set_map_mode(8), dc.set_window_extent(320, 320), dc.set_viewport_extent(160, 160), confine(dc)),
        lambda dc: (region_clip(dc, RGN_COPY, 0, 0, 40, 40), dc.offset_clip_region(20, 20)),
    ),
    "mirrored": (
        lambda dc: (dc.set_layout(1), confine(dc)),
        lambda dc: region_clip(dc, RGN_COPY, 0, 40, 90, 160),
    ),
}


def confined(recorder, programs):
    for color, draw in zip((0x00AAFF, 0xFFAA00), programs, strict=True):
        program(recorder, lambda dc, draw=draw, color=color: (draw and draw(dc), painted(dc, color)))
        drawings(recorder)


@pytest.mark.parametrize("programs", CONFINED.values(), ids=CONFINED)
def test_a_meta_region_ends_what_the_program_draws_and_nothing_else(programs):
    recorder = Recorder(**WHOLE)
    confined(recorder, programs)
    source = recorder.metafile()
    made = dual(source)
    shown = [render(source.to_bytes(), (160, 160), playback="gdi+").convert("RGB")]
    shown += [render(made.to_bytes(), (160, 160), playback=playback).convert("RGB") for playback in ("gdi", "gdi+")]
    assert far_apart(shown[0], shown[1]) < 0.2
    assert far_apart(shown[0], shown[2]) == 0


@pytest.mark.parametrize("place", (UPRIGHT, (10, 10, 70, 90), TURNED), ids=("upright", "smaller", "turned"))
@pytest.mark.parametrize("programs", CONFINED.values(), ids=CONFINED)
def test_a_meta_region_in_a_metafile_ends_what_the_program_draws_there(programs, place):
    recorder = showing(metafile(lambda recorder: confined(recorder, programs)), place)
    assert apart(recorder) < 0.4
    if place is not TURNED:  # Or they are pixels.
        assert any(isinstance(record, Polygon16) for record in recorder.metafile().records)


def test_a_meta_region_reaches_as_far_as_a_picture_larger_than_the_device():
    recorder = Recorder(frame=(0, 0, 32000, 32000), device=WHOLE["device"])
    programs = (
        lambda dc: (region_clip(dc, RGN_DIFF, 40, 40, 90, 90), dc.set_meta_region()),
        CONFINED["before no clip"][1],
    )
    confined(recorder, programs)
    made = dual(recorder.metafile())
    shown = [render(made.to_bytes(), (320, 320), playback=playback).convert("RGB") for playback in ("gdi", "gdi+")]
    assert [image.getpixel((300, 300)) for image in shown] == [(0, 170, 255)] * 2


@pytest.mark.parametrize("damaged", (UnknownRecord(emf.RecordType.EXTSELECTCLIPRGN, b""), SelectClipPath(9)))
def test_a_clip_that_fails_after_a_meta_region_does_so_in_both_halves(damaged):
    recorder = Recorder(**WHOLE)
    confined(recorder, CONFINED["alone"])
    source = recorder.metafile()
    at = next(index for index, record in enumerate(source.records) if isinstance(record, SetMetaRgn)) + 1
    source = replace(source, records=(*source.records[:at], damaged, *source.records[at:]))
    source = emf.Metafile.from_bytes(source.to_bytes())
    shown = [render(source.to_bytes(), (160, 160), playback="gdi+").convert("RGB")]
    shown.append(render(dual(source).to_bytes(), (160, 160), playback="gdi").convert("RGB"))
    assert far_apart(*shown) < 0.2


def test_a_program_may_delete_what_another_has_selected():
    kept = []

    def select(dc):
        kept.append(dc.create_brush(0, 0xFF00, 0))
        dc.select_object(kept[0])
        dc.rectangle(60, 20, 120, 60)

    image = metafile(
        lambda recorder: program(recorder, select),
        drawings,
        lambda recorder: program(recorder, lambda dc: dc.delete_object(kept[0])),
        lambda recorder: recorder.fill_rectangle(RED, (20, 110, 40, 30)),
    )
    assert apart(showing(image, UPRIGHT)) < 0.5


@pytest.mark.parametrize("place", (UPRIGHT, TURNED), ids=("upright", "turned"))
def test_a_metafile_ends_at_its_rectangle(place):
    """Also where its drawings go further."""
    image = metafile(lambda recorder: recorder.fill_rectangle(0xFF884466, (-500, -500, 2000, 2000)), drawings)
    assert apart(showing(image, place)) < 0.5


@pytest.mark.parametrize("at", (0, 40, 112))
def test_a_damaged_metafile_is_an_omission(at):
    image = metafile(drawings)
    recorder = Recorder(**WHOLE)
    recorder.draw_image(image, UPRIGHT)
    recorder.fill_rectangle(RED, (0, 0, 20, 20))
    data = bytearray(recorder.to_bytes())
    start = data.find(image.data) + at
    data[start : start + 8] = b"\xff" * 8
    omissions = []
    made = dual(emf.Metafile.from_bytes(bytes(data)), omissions=omissions)
    assert len(omissions) == 1
    assert any(comment_data(record) is None for record in made.records[1:-1])


@pytest.mark.parametrize(
    "empty",
    (
        DrawString(RED, 0xFFFFFFFF, (0, 0, 90, 90), "", font=0, color_brush=True),
        FillRects(RED, (), color_brush=True),
    ),
    ids=lambda record: record.kind.name,
)
def test_a_drawing_of_nothing_is_no_omission(empty):
    writer = Writer()
    writer.add(empty, FillRects(RED, ((0, 0, 20, 20),), color_brush=True))
    file = writer.metafile(bounds=(0, 0, 159, 159), frame=WHOLE["frame"], device=WHOLE["device"])
    omissions = []
    assert dual(file, omissions=omissions) == dual(file)
    assert not omissions


def test_an_image_that_does_not_have_three_points_is_an_omission():
    corners = Points.floats([(0.0, 0.0), (40.0, 0.0), (0.0, 40.0), (40.0, 40.0)])
    writer = Writer()
    writer.add(DrawImagePoints(0xFFFFFFFF, UnitType.PIXEL, (0, 0, 4, 4), corners, image=0))
    file = writer.metafile(bounds=(0, 0, 159, 159), frame=WHOLE["frame"], device=WHOLE["device"])
    omissions = []
    dual(file, omissions=omissions)
    assert len(omissions) == 1


def test_a_metafile_without_equal_records_is_the_only_one_with_pixels(monkeypatch):
    """Also if there are many, and where it is drawn a second time."""
    refused = metafile(drawings, lambda recorder: recorder.fill_rectangle(RED, (0, 0, 9, 9)))
    record = DualMetafile.record

    def recorded(self, *args):
        if self.metafile.to_bytes() == refused.data:
            raise UnsupportedOperation("No GDI records for this")
        record(self, *args)

    monkeypatch.setattr(DualMetafile, "record", recorded)
    plain = metafile(drawings)
    recorder = Recorder(dual=True, **WHOLE)
    for row in range(3):
        recorder.draw_image(refused, (0, 50 * row, 50, 50))
        recorder.draw_image(plain, (60, 50 * row, 50, 50))
    assert apart(recorder) < 0.5
    polygons = [record for record in recorder.metafile().records if isinstance(record, Polygon16)]
    assert len(polygons) == 3


def test_the_comments_of_other_programs_stay_where_they_are():
    recorder = Recorder(**WHOLE)
    recorder.fill_rectangle(RED, (0, 0, 20, 20))
    first = recorder.metafile()
    begin, picture = (struct.pack("<II", 0x43494447, kind) + bytes(28) for kind in (2, 0x40000004))
    *before, end, last = first.records
    comments = [Comment(b"mine"), Comment(begin)]
    others = [Comment(picture), Rectangle(0, 0, 90, 90)]
    file = replace(first, records=(before[0], comments[0], *before[1:], *others, comments[1], end, last))
    records = dual(file).records
    assert [record for record in records if isinstance(record, Comment) and not record.emf_plus] == comments
    assert not any(isinstance(record, Rectangle) for record in records)


def test_a_recorder_leaves_out_what_it_has_no_records_for_if_asked(monkeypatch):
    def refuses(*args):
        raise UnsupportedOperation("No GDI records for this")

    monkeypatch.setitem(Fallback._DRAW, FillRects, refuses)
    recorder = Recorder(dual=True, **WHOLE)
    recorder.draw_line(Pen(3, SolidBrush(BLUE)), (0, 0), (0, 1))
    recorder.fill_rectangle(BLUE, (0, 0, 160, 160))
    recorder.fill_rectangle(BLUE, (0, 0, 80, 160))
    omissions = []
    data = recorder.to_bytes(omissions=omissions)
    # They name the comments of the file that was made.
    records = emf.Metafile.from_bytes(data).records
    kinds = [comment_data(record) and Payload.from_bytes(comment_data(record)).records[-1].kind for record in records]
    assert [omission.record_index for omission in omissions] == [
        i for i, kind in enumerate(kinds) if kind == RecordType.FILLRECTS
    ]
    assert {(omission.function, omission.reason) for omission in omissions} == {
        (emf.RecordType.COMMENT, "EMF+ FILLRECTS: No GDI records for this")
    }
    assert ImageOps.invert(render(data, playback="gdi")).getbbox()[2] < 20
    with pytest.raises(TypeError, match="omissions"):
        recorder.metafile(omissions=())


def test_an_error_names_the_record_as_an_omission_does(monkeypatch):
    def refuses(*args):
        raise UnsupportedOperation("No GDI records for this")

    monkeypatch.setitem(Fallback._DRAW, FillRects, refuses)
    recorder = Recorder(**WHOLE)
    recorder.draw_line(Pen(3, SolidBrush(BLUE)), (0, 0), (0, 1))
    with recorder.get_dc() as dc:
        dc.rectangle(0, 0, 9, 9)
    recorder.fill_rectangle(BLUE, (0, 0, 160, 160))
    file, omissions = recorder.metafile(), []
    dual(file, omissions=omissions)
    ((index, _, reason),) = (vars(omission).values() for omission in omissions)
    assert index > 1
    with pytest.raises(UnsupportedOperation, match=f"^Record {index}: {re.escape(reason)}$"):
        dual(file)


def test_an_error_names_the_program_s_record_that_deletes_a_damaged_object():
    recorder = Recorder(**WHOLE)
    recorder.fill_rectangle(BLUE, (0, 0, 9, 9))
    with recorder.get_dc() as dc:
        brush = dc.create_dib_pattern_brush(6, 0, bitmap(8, 8, 24))
        dc.select_object(brush)
        dc.delete_object(brush)
        dc.rectangle(0, 0, 9, 9)
    file = recorder.metafile()
    whole = next(record for record in file.records if isinstance(record, CreateDIBPatternBrushPt)).to_bytes()
    damaged = whole[:16] + struct.pack("<I", 1 << 20) + whole[20:]  # Where its bitmap starts.
    file = emf.Metafile.from_bytes(file.to_bytes().replace(whole, damaged))
    index = next(i for i, record in enumerate(file.records) if isinstance(record, DeleteObject))
    with pytest.raises(UnsupportedOperation, match=f"^Record {index}: .*a damaged object that is deleted"):
        dual(file)


def copied(alpha):
    return Bitmap.create(2, 2, PixelFormat.ARGB_32BPP, struct.pack("<I", alpha << 24 | 0x58CABB) * 4)


@pytest.mark.parametrize("alpha", (128, 255))
@pytest.mark.parametrize("place", ((30, 30, 60, 40), ((20, 30), (120, 50), (30, 100))), ids=("upright", "turned"))
def test_a_copied_image_changes_nothing_beside_it(place, alpha):
    recorder = Recorder(dual=True, **WHOLE)
    recorder.fill_rectangle(YELLOW, (20, 20, 120, 120))
    recorder.set_compositing_mode(CompositingMode.SOURCE_COPY)
    recorder.draw_image(copied(alpha), place)
    assert apart(recorder, "gdi+window") < 1.5


@pytest.mark.parametrize("color", (0x80B7ED8A, 0x40FF0000, 0xFFB7ED8A))
@pytest.mark.parametrize("place", ((20, 20, 120, 120), ((30, 40), (130, 20), (40, 130))), ids=("upright", "turned"))
def test_a_colour_beside_an_image_may_be_above_its_alpha(place, color):
    """GDI+ takes it as premultiplied, and so does AlphaBlend."""
    recorder = Recorder(dual=True, **WHOLE)
    recorder.clear(0xFFFFFFFF)
    attributes = ImageAttributes(WrapMode.CLAMP, color)
    recorder.draw_image(PIXELS, place, (-10, -10, 40, 40), attributes=attributes)
    assert apart(recorder) < 1


def by_gdi(*steps, change=lambda record: record):
    """A metafile without EMF+ records."""
    recorder = emf.Recorder(device=WHOLE["device"])
    for step in steps:
        step(recorder)
    file = recorder.metafile(frame=WHOLE["frame"])
    return MetafileImage(MetafileType.EMF, replace(file, records=tuple(map(change, file.records))).to_bytes())


def bitmap(width, height, depth=32):
    row = b"".join(
        (0x0010 << 8 * (x % 2) | 0x408000 * (x % 3)).to_bytes(4, "little")[: depth // 8] for x in range(width)
    )
    row += bytes(-len(row) % 4)
    return BitmapData("dib", struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, *[0] * 6) + row * abs(height))


def shapes(dc):
    dc.select_object(dc.create_brush(0, 0x3060C0, 0))
    dc.ellipse(10, 10, 90, 70)
    dc.select_object(dc.create_brush(2, 0x207000, 4))
    dc.rectangle(60, 50, 140, 140)


def pen(style, width, extent=160):
    def draw(dc):
        dc.set_map_mode(8)
        dc.set_window_extent(extent, extent)
        dc.set_viewport_extent(160, 160)
        dc.select_object(dc.create_pen(style, width, 0x0000C0))
        size = extent // 16
        dc.rectangle(size, size, 14 * size, 9 * size)
        dc.move_to(size, 11 * size)
        dc.line_to(14 * size, 14 * size)

    return draw


def patterned(depth):
    def draw(dc):
        dc.select_object(dc.create_dib_pattern_brush(5, DIB_PAL_INDICES, bitmap(8, 8, depth)))
        dc.rectangle(20, 20, 120, 120)

    return draw


def patterned_pen(dc):
    header = struct.pack("<IiiHHIIiiII", 40, 8, 8, 1, 1, *[0] * 6) + bytes((0, 0, 0, 0, 255, 255, 255, 0))
    dots = BitmapData("dib", header + bytes((0xF0, 0, 0, 0)) * 4 + bytes((0x0F, 0, 0, 0)) * 4)
    dc.select_object(dc.ext_create_pen(0x10000, 20, 0, brush_style=3, bitmap=dots))
    dc.rectangle(20, 20, 120, 120)


def enlarged(dc):
    dc.stretch_dib(10, 10, 130, 120, 0, 0, 9, 7, SRCCOPY, 0, bitmap(9, 7))


def transferred(dc):
    dc.dib_stretch_blt(10, 10, 100, 90, 0, 0, 9, 7, SRCCOPY, bitmap(9, 7))


def device_lines(dc):
    dc.set_dib_to_device(10, 10, 60, 50, 0, 0, 0, 50, 0, bitmap(60, 50))


def letters(dc):
    """Text on a page that is stretched, which its letters are not."""
    dc.set_map_mode(MM_ANISOTROPIC)
    dc.set_window_extent(160, 160)
    dc.set_viewport_extent(320, 160)
    dc.select_object(dc.create_font(FontRequest(height=-48, weight=700, face_name="Liberation Sans")))
    dc.text_out(0, 8, "HEH")
    dc.text_out(0, 72, "LTL")


def sized(width, height):
    """Give the bitmaps of records another size."""

    def change(record):
        if not isinstance(record, StretchBlt | SetDIBitsToDevice):
            return record
        start = record.data.index(struct.pack("<I", 40))
        size = struct.pack("<ii", width, height)
        return replace(record, data=record.data[: start + 4] + size + record.data[start + 12 :])

    return change


def elsewhere(record):
    return replace(record, bounds=(500, 500, 520, 520)) if isinstance(record, Polygon16) else record


PLAYED = {
    "shapes": by_gdi(shapes),
    "further than its frame": by_gdi(shapes, lambda dc: dc.rectangle(-500, 100, 1000, 120)),
    "wide dashes": by_gdi(pen(PS_DASH, 5)),
    "dashes of a wide unit": by_gdi(pen(PS_DASH, 1, 32)),
    "inside the frame": by_gdi(pen(PS_INSIDEFRAME, 9)),
    "a brush of 16 bits": by_gdi(shapes, patterned(16)),
    "a brush of 32 bits": by_gdi(shapes, patterned(32)),
    "a pen of a pattern": by_gdi(shapes, patterned_pen),
    "bounds elsewhere": by_gdi(shapes, lambda dc: dc.polygon(((20, 90), (120, 20), (70, 130))), change=elsewhere),
    "a large bitmap": by_gdi(enlarged),
    "a bitmap without columns": by_gdi(shapes, transferred, change=sized(0, 7)),
    "a bitmap without rows": by_gdi(shapes, transferred, change=sized(9, 0)),
    "lines without a height": by_gdi(shapes, device_lines, change=sized(60, 0)),
    "letters": by_gdi(letters),
}


@pytest.mark.parametrize("place", (UPRIGHT, TURNED), ids=("upright", "turned"))
@pytest.mark.parametrize("image", PLAYED.values(), ids=PLAYED)
def test_the_records_of_gdi_in_a_metafile_look_as_gdi_plus_plays_them(image, place):
    assert apart(showing(image, place)) < 1


def test_letters_after_a_metafile_within_theirs_keep_their_size():
    within = by_gdi(lambda dc: dc.rectangle(100, 100, 150, 150))
    image = metafile(lambda recorder: recorder.draw_image(within, UPRIGHT), lambda recorder: program(recorder, letters))
    assert apart(showing(image, UPRIGHT)) < 1


@pytest.mark.parametrize("width", (0.7, 1.3, 3.0))
@pytest.mark.parametrize("unit", (UnitType.PIXEL, UnitType.POINT, UnitType.MILLIMETER))
def test_a_line_that_gdi_plus_widens_to_nothing_is_none_for_gdi(unit, width):
    def draw(recorder):
        recorder.draw_rectangle(Pen(width, SolidBrush(RED), unit), (20, 20, 90, 70))

    assert apart(showing(metafile(draw), UPRIGHT)) < 0.1


@pytest.mark.parametrize("types", ((0, 1, 1, 1), (0, 1, 1, 0x81), (0, 3, 3, 3), (0, 3, 3, 0x83)))
def test_a_line_wider_than_its_figure_leaves_the_same_open(types):
    """GDI leads the inner side of a line through each corner, and GDI+ does not."""
    recorder = Recorder(**WHOLE)
    figure = Path.create([(70.0, 60.0), (100.0, 60.0), (110.0, 75.0), (80.0, 75.0)], types)
    recorder.draw_path(Pen(90.0, SolidBrush(RED), UnitType.WORLD), figure)
    assert apart(dual(emf.Metafile.from_bytes(recorder.to_bytes()))) < 0.1


def test_the_state_of_a_terminal_server_is_in_pixels_of_its_metafile():
    writer = Writer()
    writer.add(Save(0), SetTSGraphics(0, 0, 0, 0, (0, 0), 4, 0, 0, (0.5, 0.0, 0.0, 0.5, 40.0, 30.0)))
    writer.add(FillRects(BLUE, ((0, 0, 100, 80),), color_brush=True), Restore(0))
    writer.add(SetTSClip(ClipRects.integers([(20, 100, 100, 40)])))
    writer.add(FillRects(RED, ((0, 0, 160, 160),), color_brush=True))
    file = writer.metafile(bounds=(0, 0, 159, 159), frame=WHOLE["frame"], device=WHOLE["device"])
    assert apart(showing(MetafileImage(MetafileType.EMF_PLUS_ONLY, file.to_bytes()), UPRIGHT)) < 0.1


@pytest.mark.parametrize(("em", "quality"), [(30, 0), (150, 4)])
def test_large_letters_that_gdi_makes_bold_are_as_high_as_those_of_gdi_plus(em, quality):
    """ClearType makes them some pixels lower. Real bold letters and small ones keep the hint of the program."""
    with resources.as_file(resources.files("pillow_wmf") / "fonts/liberation/LiberationSans-Regular.ttf") as path:
        fonts = FontCollection([FontFace.from_path(path)])
    gc = Recorder(dual=True, fonts=fonts, frame=(0, 0, 5000, 5000))
    gc.draw_string("E", Font(float(em), UnitType.PIXEL, FontStyle.BOLD, "Liberation Sans"), (10.0, 0.0), 0xFF000000)
    file = gc.metafile()
    (font,) = (record.font for record in file.records if isinstance(record, ExtCreateFontIndirectW))
    assert (font.weight, font.quality) == (700, quality)
    assert any(isinstance(record, ExtTextOutW) for record in file.records)
    heights = []
    for playback in "gdi", "gdi+":
        ink = ImageOps.invert(render(file.to_bytes(), (189, 189), fonts=fonts, playback=playback).convert("L"))
        _, top, _, bottom = ink.point(lambda value: 255 * (value > 127)).getbbox()
        heights.append(bottom - top)
    assert abs(heights[0] - heights[1]) <= 2
