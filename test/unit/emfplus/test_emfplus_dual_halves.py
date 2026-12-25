"""The GDI records of a dual file show what its EMF+ records show, after programs, in metafiles and for copies."""

import struct
from dataclasses import replace

import pytest
from PIL import Image, ImageChops, ImageFilter, ImageStat

from pillow_wmf import emf, render
from pillow_wmf.constants import R2_XORPEN
from pillow_wmf.emf.fixed import Rectangle
from pillow_wmf.emf.variable import Comment, Polygon16
from pillow_wmf.emfplus import Recorder, dual
from pillow_wmf.emfplus.constants import CompositingMode, MetafileType, PixelFormat, RecordType, WrapMode
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.objects import ImageAttributes
from pillow_wmf.emfplus.player import comment_data
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.mapping import ReferenceDevice

SIDE = 161
WHOLE = {"device": ReferenceDevice((160, 160), (160, 160)), "frame": (0, 0, 16000, 16000)}
RED, BLUE, YELLOW = 0xFFFF0000, 0xFF0000FF, 0xFFFFCC00
UPRIGHT = 10, 10, 140, 140
TURNED = (25, 20), (140, 45), (10, 130)


def apart(recorder, drawn="gdi+"):
    """How many of a hundred pixels are of another colour in one half than any near them in the other."""
    data = recorder.to_bytes()
    first, second = (render(data, (SIDE, SIDE), playback=playback).convert("RGB") for playback in ("gdi", drawn))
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


def confine(dc):
    dc.intersect_clip_rect(0, 0, 110, 60)
    dc.set_meta_region()


def test_a_meta_region_that_a_program_leaves_cannot_be_undone():
    recorder = Recorder(dual=True, **WHOLE)
    program(recorder, confine)
    recorder.fill_rectangle(BLUE, (0, 0, 160, 160))
    with pytest.raises(UnsupportedOperation, match="clipped to a meta region"):
        recorder.metafile()
    # In a metafile, the image becomes pixels.
    image = metafile(lambda recorder: program(recorder, confine), drawings)
    assert apart(showing(image, UPRIGHT)) < 0.5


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


@pytest.mark.parametrize("as_windows", (False, True))
@pytest.mark.parametrize("at", (0, 40, 112))
def test_a_damaged_metafile_is_an_omission(at, as_windows):
    image = metafile(drawings)
    recorder = Recorder(**WHOLE)
    recorder.draw_image(image, UPRIGHT)
    recorder.fill_rectangle(RED, (0, 0, 20, 20))
    data = bytearray(recorder.to_bytes())
    start = data.find(image.data) + at
    data[start : start + 8] = b"\xff" * 8
    omissions = []
    made = dual(emf.Metafile.from_bytes(bytes(data)), omissions=omissions, as_windows=as_windows)
    assert len(omissions) == 1
    assert any(comment_data(record) is None for record in made.records[1:-1])


def test_a_metafile_without_equal_records_is_the_only_one_with_pixels():
    """Also if there are many, and where it is drawn a second time."""
    confined = metafile(lambda recorder: program(recorder, confine), drawings)
    plain = metafile(drawings)
    recorder = Recorder(dual=True, **WHOLE)
    for row in range(3):
        recorder.draw_image(confined, (0, 50 * row, 50, 50))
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


def test_a_recorder_leaves_out_what_it_has_no_records_for_if_asked():
    recorder = Recorder(dual=True, **WHOLE)
    program(recorder, confine)
    recorder.fill_rectangle(BLUE, (0, 0, 160, 160))
    omissions = []
    data = recorder.to_bytes(omissions=omissions)
    assert [omission.function for omission in omissions] == [RecordType.FILLRECTS]
    assert render(data, playback="gdi").getextrema() == ((255, 255),) * 3
    with pytest.raises(TypeError, match="omissions"):
        recorder.metafile(omissions=())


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
