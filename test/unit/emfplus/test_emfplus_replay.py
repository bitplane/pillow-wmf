"""An EMF+ file played into a recorder gives a file that draws the same, and with ``as_windows`` the same file."""

from dataclasses import replace
from io import BytesIO
from pathlib import Path as File

import pytest
from PIL import Image, ImageOps
from test_emfplus_recorder import RECORDINGS, objects, read, recorded, without_slots

from pillow_wmf import Metafile, UnsupportedOperation, emf, play, render
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emf.bitmaps import StretchDIBits
from pillow_wmf.emf.system import CreateColorSpace
from pillow_wmf.emf.transform import natural_size
from pillow_wmf.emf.variable import Comment
from pillow_wmf.emfplus import Graphics, Points, Recorder, UnknownRecord, Writer, fixed, player, replay, system
from pillow_wmf.emfplus.brushes import SolidBrush
from pillow_wmf.emfplus.constants import VERSION_1, CompositingMode, PixelFormat, SmoothingMode, UnitType
from pillow_wmf.emfplus.drawing import DrawImagePoints, DrawString, FillRects
from pillow_wmf.emfplus.effects import Blur
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.placement import recorded_transform
from pillow_wmf.emfplus.single import Matrix
from pillow_wmf.emfplus.validation import NO_OBJECT, file_header
from pillow_wmf.gdi import InvalidOperation
from pillow_wmf.mapping import ReferenceDevice

TESTS = File(__file__).resolve().parents[2]
SHEETS = TESTS / "compatibility/emf"
DEVICE = ReferenceDevice((1280, 1024), (320, 256))
FRAME = 0, 0, 375, 375
RED, BLUE = 0xFFFF0000, 0xFF0000FF
SMOOTH_8X8 = fixed.SetAntiAliasMode(anti_alias=1, mode=SmoothingMode.ANTI_ALIAS_8X8)


def fill(*rects, color=RED):
    return FillRects(color, rects, color_brush=True)


def finish(writer, frame=FRAME):
    return writer.metafile(bounds=(0, 0, 15, 15), frame=frame, device=DEVICE)


def file_of(*records, **options):
    writer = Writer(**options)
    writer.add(*records)
    return finish(writer)


def recorder_like(file, **options):
    """A recorder of the same frame and resolution."""
    header, plus = file.header, file_header(file)
    device = ReferenceDevice(tuple(header.device), tuple(header.millimetres), None, header.micrometres or None)
    dpi = {} if plus is None else {"dpi": (plus.dpi_x, plus.dpi_y), "display": bool(plus.device_flags & 1)}
    return Recorder(**{"frame": tuple(header.frame), "device": device, **dpi, **options})


def replayed(file, *, strict=False, **options):
    recorder = recorder_like(file, **options)
    omissions = play(file, recorder, strict=strict)
    return Metafile.from_bytes(recorder.to_bytes()), [omission.reason for omission in omissions]


def drawn(file, size=(16, 16), fonts=None, **options):
    graphics = Graphics(*size, fonts=fonts)
    play(file, graphics, **options)
    return graphics.image.tobytes()


def kinds(file):
    """The names of the EMF+ records between the first and the last."""
    return [type(record).__name__ for record in read(file.to_bytes())][1:-1]


def gdi_records(file):
    return [record for record in file.records if not isinstance(record, Comment)]


@pytest.mark.parametrize("name", sorted(path.stem for path in RECORDINGS.glob("*.emf")))
def test_recordings_of_windows_come_out_the_same(name):
    data = recorded(name)
    file = Metafile.from_bytes(data)
    if file.header.empty:  # Windows doesn't play these.
        assert not kinds(replayed(file, frame=None)[0])
        return
    recorder = recorder_like(file, as_windows=True)
    assert not play(file, recorder)
    ours = recorder.to_bytes()
    assert without_slots(read(ours)) == without_slots(read(data))
    assert objects(read(ours)) == objects(read(data))
    assert gdi_records(Metafile.from_bytes(ours)) == gdi_records(file)


@pytest.mark.parametrize(
    "name",
    [
        "antialias-caps",
        "brushes-path-gradients",
        "brushes-textures",
        "clipping-combinations",
        "clipping-containers",
        "effects-waiting",
        "get-dc-blits",
        "get-dc-pens",
        "get-dc-saved",
        "images-large-metafiles",
        "records-split-objects",
        "turned-emf",
    ],
)
def test_sheets_draw_the_same(name):
    file = Metafile.from_bytes((SHEETS / f"emfplus-{name}.emf").read_bytes())
    size = 160, 120
    assert drawn(replayed(file)[0], size) == drawn(file, size)


def test_what_nobody_knows_is_kept():
    unknown = UnknownRecord(0x40F0, 7, b"data")
    private = system.Comment(b"mine!!!!")
    writer = Writer()
    writer.add(fill((0, 0, 4, 4)), unknown, private)
    writer.gdi(Comment(b"another program"))
    writer.add(fill((4, 4, 4, 4)))
    ours, lost = replayed(finish(writer))
    assert not lost
    assert unknown in read(ours.to_bytes()) and private in read(ours.to_bytes())
    assert Comment(b"another program") in ours.records


def test_the_fallback_of_a_dual_file_is_lost_and_said_once():
    writer = Writer(dual=True)
    for left in (0, 8):
        writer.add(fill((left, 0, 4, 4)))
        writer.gdi(gdi.Rectangle(left, 0, left + 4, 4), gdi.Rectangle(left, 8, left + 4, 12))
    file = finish(writer)
    ours, lost = replayed(file, strict=True)
    assert lost == ["Not kept in the recording: the GDI records beside those of EMF+"]
    assert kinds(ours) == ["FillRects"] * 2
    assert drawn(ours) == drawn(file)


def test_what_draws_nothing_is_left_out_and_said():
    missing = FillRects(5, ((0, 0, 4, 4),))
    ours, lost = replayed(file_of(missing, fill((4, 4, 4, 4))), strict=True)
    assert lost == ["Not kept in the recording: EMF+ FILLRECTS record whose object is missing"]
    assert kinds(ours) == ["FillRects"]


def test_a_choice_of_versions_ends_the_playback():
    ours, lost = replayed(file_of(fill((0, 0, 4, 4)), system.MultiFormatStart((1,)), fill((4, 4, 4, 4))))
    assert lost == [
        "Not kept in the recording: EMF+ MULTIFORMATSTART record and all after it, which GDI+ does not play"
    ]
    assert kinds(ours) == ["FillRects"]


def test_version_1_does_without_what_it_has_no_record_for():
    writer = Writer()
    writer.define(1, Bitmap.create(2, 2, PixelFormat.ARGB_32BPP, bytes([0, 0, 255, 255] * 4)))
    writer.add(
        SMOOTH_8X8,
        system.SerializableObject.create(Blur(2.0, False)),
        DrawImagePoints(
            NO_OBJECT, UnitType.PIXEL, (0, 0, 2, 2), Points.floats([(0, 0), (8, 0), (0, 8)]), image=1, effect=True
        ),
        fill((0, 0, 4, 4)),
    )
    ours, lost = replayed(finish(writer), version=VERSION_1)
    assert lost == [
        "EMF+ SETANTIALIASMODE: version 1.0 has only one kind of anti-aliasing",
        "EMF+ DRAWIMAGEPOINTS: version 1.0 has no effects",
    ]
    assert kinds(ours) == ["FillRects"]


def test_strict_raises_what_cannot_be_recorded():
    with pytest.raises(UnsupportedOperation, match="only one kind of anti-aliasing"):
        replayed(file_of(SMOOTH_8X8), strict=True, version=VERSION_1)


def test_saved_states_have_indexes_of_their_own():
    """A file may use any index, save in it twice and restore from the middle."""
    file = file_of(
        fixed.Save(7),
        fixed.TranslateWorldTransform(4, 0),
        fixed.Save(900),
        fixed.TranslateWorldTransform(0, 4),
        fixed.BeginContainerNoParams(7),
        fixed.ScaleWorldTransform(2, 2),
        fill((0, 0, 2, 2)),
        fixed.Restore(900),
        fill((0, 0, 2, 2), color=BLUE),
        fixed.EndContainer(7),
        fixed.Restore(3),
        fill((8, 8, 2, 2)),
    )
    ours, _ = replayed(file)
    saves = [record.stack_index for record in read(ours.to_bytes()) if hasattr(record, "stack_index")]
    assert saves[:3] == [0, 1, 2]
    assert drawn(ours) == drawn(file)


def test_a_path_filled_and_stroked_at_once_becomes_two_records():
    writer = Writer()
    writer.define(1, SolidBrush(RED))
    writer.define(2, Pen(2.0, SolidBrush(BLUE)))
    writer.define(3, Path.create([(2, 2), (12, 2), (12, 12)], [0, 1, 0x81]))
    writer.add(fixed.StrokeFillPath(2, 1, NO_OBJECT, path=3))
    file = finish(writer)
    ours, lost = replayed(file)
    assert not lost
    assert [name for name in kinds(ours) if name != "Object"] == ["FillPath", "DrawPath"]
    assert drawn(ours) == drawn(file)


def test_text_that_cannot_be_measured_is_kept(monkeypatch):
    def bounds(*arguments):
        raise UnsupportedOperation("no such font")

    monkeypatch.setattr(replay, "text_bounds", bounds)
    writer = Writer()
    writer.define(1, Font(10.0, UnitType.PIXEL, 0, "Not There"))
    writer.add(DrawString(RED, NO_OBJECT, (0, 0, 90, 20), "Text", font=1, color_brush=True))
    file = finish(writer)
    ours, lost = replayed(file, strict=True)
    assert not lost
    assert "DrawString" in kinds(ours)
    _, lost = replayed(file, frame=None)  # Now the bounds matter.
    assert lost == ["The frame is made without this record: no such font"]


def lent():
    """A file with a GDI brush that lasts from one GetDC to the next."""
    writer = Writer()
    writer.add(fill((0, 0, 4, 4)))
    writer.get_dc(gdi.CreateBrushIndirect(2, 0, 0xFF00, 0), gdi.SelectObject(2), gdi.Rectangle(4, 4, 9, 9))
    writer.add(fill((8, 0, 4, 4)))
    writer.get_dc(gdi.SetROP2(13), gdi.Rectangle(9, 9, 14, 14))
    return finish(writer)


def test_gdi_records_after_get_dc_stay_as_they_are():
    file = lent()
    ours, lost = replayed(file)
    assert not lost
    kept = gdi_records(ours)
    assert [record for record in gdi_records(file) if record not in kept] == []
    assert kinds(ours) == ["FillRects", "GetDC"] * 2
    assert drawn(ours) == drawn(file)


def test_a_program_goes_on_with_the_dc_and_its_free_slots():
    file = lent()
    recorder = recorder_like(file)
    play(file, recorder)
    with recorder.get_dc() as dc:
        dc.select_object(dc.create_brush(0, 0xFF0000, 0))
        dc.rectangle(1, 9, 6, 14)
    ours = Metafile.from_bytes(recorder.to_bytes())
    created = [record.object_index for record in ours.records if isinstance(record, gdi.CreateBrushIndirect)]
    assert len(set(created)) == 2 and created[0] == 2
    assert drawn(ours) != drawn(file)


def test_an_object_beyond_the_handle_table_is_left_out():
    file = lent()
    records = [gdi.CreateBrushIndirect(200, 0, 0, 0) if isinstance(r, gdi.SetROP2) else r for r in file.records]
    ours, lost = replayed(replace(file, records=tuple(records)))
    assert lost == ["Not kept in the recording: an object that has no place in the table of the file"]
    assert ours.header.handle_count < 200


@pytest.mark.parametrize("rect", [None, (3, 2, 14, 12)])
def test_a_file_without_emf_plus_goes_in_as_an_image(rect):
    file = emf.Metafile.build(
        (gdi.Rectangle(2, 2, 12, 12), gdi.Rectangle(5, 5, 9, 9)), bounds=(0, 0, 15, 15), frame=FRAME, device=DEVICE
    )
    recorder = recorder_like(file)
    assert not play(file, recorder, rect=rect)
    ours = Metafile.from_bytes(recorder.to_bytes())
    assert kinds(ours) == ["Object", "DrawImagePoints"]
    assert drawn(ours) == drawn(file, rect=rect or (0, 0, *natural_size(file.header)))


def test_a_file_for_another_resolution_goes_in_as_an_image():
    file = file_of(fill((0, 0, 4, 4)), dpi=(120, 120))
    recorder = Recorder(frame=FRAME, device=DEVICE)
    assert not play(file, recorder, rect=(0, 0, 16, 16))
    made = kinds(Metafile.from_bytes(recorder.to_bytes()))
    assert [kind for kind in made if kind in ("Object", "FillRects", "DrawImagePoints")] == [
        "Object",
        "DrawImagePoints",
    ]


@pytest.mark.parametrize("name", ["emfplus-rare-placeable", "polygon-short-contour"])
def test_a_wmf_goes_in_as_an_image(name):
    data = (SHEETS.parent / f"wmf/{name}.wmf").read_bytes()
    recorder = Recorder(frame=FRAME, device=DEVICE)
    assert not play(data, recorder, rect=(1, 2, 14, 15))
    ours = Metafile.from_bytes(recorder.to_bytes())
    assert kinds(ours) == ["Object", "DrawImagePoints"]
    assert drawn(ours) == drawn(data, rect=(1, 2, 14, 15))


def without_loss(file, monkeypatch, size, rect):
    """An EMF+ file played into a rectangle without leaving the last pixel off, as the player of a recording does it."""
    monkeypatch.setattr(player, "emf_plus_transform", recorded_transform)
    try:
        return drawn(file, size, rect=rect)
    finally:
        monkeypatch.undo()


def one_to_one(file, monkeypatch, size):
    """A made file drawn in the pixels that it was recorded in, where its frame would scale by a rounding."""
    monkeypatch.setattr(player, "emf_plus_transform", lambda *_: Matrix())
    try:
        return drawn(file, size)
    finally:
        monkeypatch.undo()


def disturbed(recorder):
    """The recorder with something in it, and a state that must not get into a file that it plays."""
    recorder.fill_rectangle(RED, (400, 400, 1, 1))
    recorder.rotate_world_transform(20)
    recorder.set_page_unit(UnitType.INCH)
    recorder.set_page_scale(2)
    recorder.set_smoothing_mode(SmoothingMode.ANTI_ALIAS_8X8)
    recorder.set_compositing_mode(CompositingMode.SOURCE_COPY)
    recorder.set_rendering_origin(3, 5)
    return recorder


@pytest.mark.parametrize("rect", [(5, 7, 150, 120), None])
@pytest.mark.parametrize(
    ("name", "whole"),
    [
        ("antialias-caps", False),
        ("brushes-path-gradients", False),
        ("brushes-textures", False),
        ("clipping-containers", False),
        ("coordinates-dpi", False),
        ("coordinates-page-units-device", False),
        ("get-dc-pens", True),
        ("get-dc-saved", True),
    ],
)
def test_a_file_is_a_part_of_a_recording(name, whole, rect, monkeypatch):
    file = Metafile.from_bytes((SHEETS / f"emfplus-{name}.emf").read_bytes())
    recorder = disturbed(recorder_like(file, frame=(0, 0, 20000, 20000)))
    state = recorder._state
    play(file, recorder, rect=rect)
    assert recorder._state == state
    assert not recorder._saved
    ours, size = Metafile.from_bytes(recorder.to_bytes()), (160, 130)
    assert (kinds(ours)[-3:-1] == ["Object", "DrawImagePoints"]) == whole
    expected = without_loss(file, monkeypatch, size, rect or (0, 0, *natural_size(file.header)))
    assert one_to_one(ours, monkeypatch, size) == expected


@pytest.mark.parametrize("scale", [1, 3, 8])
@pytest.mark.parametrize(
    ("dpi", "lent", "kind"), [(96, False, "FillRects"), (120, False, "DrawImagePoints"), (96, True, "DrawImagePoints")]
)
def test_a_file_loses_no_more_to_a_recording_of_its_size(dpi, lent, kind, scale):
    """A pixel that is left off at the recorded size would be as many as the scale later."""
    writer = Writer(dpi=(dpi, dpi))
    writer.add(fill((2, 2, 20, 30), (90, 60, 36, 34)))
    if lent:
        writer.get_dc(gdi.Rectangle(30, 5, 70, 40))
    frame, size = (0, 0, 3200, 2400), (128 * scale, 96 * scale)
    file = finish(writer, frame)
    recorder = Recorder(frame=frame, device=DEVICE)
    play(file, recorder, rect=(0, 0, 128, 96))
    ours = Metafile.from_bytes(recorder.to_bytes())
    assert kind in kinds(ours)
    boxes = [ImageOps.invert(Image.frombytes("RGB", size, drawn(made, size))).getbbox() for made in (file, ours)]
    assert boxes[0][2] >= 125 * scale
    assert boxes[0] == boxes[1]


@pytest.mark.parametrize("dual", [False, True])
@pytest.mark.parametrize("rect", [(0, 0, 15, 15), (3, 5, 18, 20), (2, 1, 32, 31)])
def test_a_file_on_a_part_of_the_page_stays_exact_at_any_size(dual, rect):
    file = file_of(fill((2, 2, 4, 4)), fill((8, 8, 5, 5), color=BLUE))
    recorder = recorder_like(file, dual=dual, frame=(0, 0, 1000, 1000))
    recorder.fill_rectangle(0xFFFFFFFF, (0, 0, 1, 1))
    play(file, recorder, rect=rect)
    made = recorder.to_bytes()
    for scale in (1, 3):
        size = (40 * scale, 40 * scale)
        expected = drawn(file, size, rect=tuple(value * scale for value in rect))
        for playback in ("gdi", "gdi+") if dual else ("gdi+",):
            image = Image.open(BytesIO(made))
            image.load(playback=playback, size=size)
            assert image.convert("RGB").tobytes() == expected


def test_the_clip_of_the_recording_holds_for_a_file_in_it(monkeypatch):
    file = file_of(fixed.ResetClip(), fill((0, 0, 16, 16)))
    recorder = recorder_like(file)
    recorder.set_clip_rect((0, 0, 4, 16))
    play(file, recorder, rect=(0, 0, 16, 16))
    recorder.fill_rectangle(BLUE, (2, 0, 8, 16))
    pixels = one_to_one(Metafile.from_bytes(recorder.to_bytes()), monkeypatch, (16, 16))[:48]
    assert pixels == b"\xff\0\0" * 2 + b"\0\0\xff" * 2 + b"\xff" * 36


@pytest.mark.parametrize("rect", [(5, 2, 5, 12), (12, 2, 5, 12), (5, 12, 12, 2)])
def test_nothing_is_drawn_in_a_rectangle_without_an_area(rect):
    plain = emf.Metafile.build((gdi.Rectangle(2, 2, 12, 12),), bounds=(0, 0, 15, 15), frame=FRAME, device=DEVICE)
    placeable = (SHEETS.parent / "wmf/emfplus-rare-placeable.wmf").read_bytes()
    for file in (file_of(fill((0, 0, 9, 9))), plain, placeable):
        recorder = Recorder(frame=FRAME, device=DEVICE)
        assert not play(file, recorder, rect=rect)
        assert not kinds(Metafile.from_bytes(recorder.to_bytes()))
        assert set(drawn(file, rect=rect)) == {255}


def test_a_get_dc_for_nothing_makes_no_image():
    private = Comment(b"another program")
    writer = Writer()
    writer.add(fill((0, 0, 4, 4)))
    writer.get_dc(private)
    writer.add(fill((4, 4, 4, 4)))
    file = finish(writer)
    recorder = recorder_like(file)
    assert not play(file, recorder, rect=(1, 1, 9, 9))
    ours = Metafile.from_bytes(recorder.to_bytes())
    assert private in ours.records
    assert kinds(ours).count("FillRects") == 2


def test_an_image_is_placed_in_pixels_whatever_the_unit_of_the_device_is(monkeypatch):
    file = emf.Metafile.build((gdi.Rectangle(2, 2, 12, 12),), bounds=(0, 0, 15, 15), frame=FRAME, device=DEVICE)
    recorder = Recorder(frame=FRAME, device=DEVICE, display=False)
    play(file, recorder, rect=(1, 2, 14, 15))
    ours = Metafile.from_bytes(recorder.to_bytes())
    assert one_to_one(ours, monkeypatch, (16, 16)) == drawn(file, rect=(1, 2, 14, 15))


def test_a_dual_recorder_makes_gdi_records_of_a_file_in_it():
    file = file_of(fill((2, 2, 4, 4)), fixed.TranslateWorldTransform(3, 5), fill((2, 2, 6, 4), color=BLUE))
    recorder = recorder_like(file, dual=True)
    recorder.fill_rectangle(RED, (0, 0, 1, 1))
    play(file, recorder, rect=(1, 3, 16, 18))
    made = recorder.to_bytes()
    pictures = []
    for playback in ("gdi", "gdi+"):
        image = Image.open(BytesIO(made))
        image.load(playback=playback, size=(15, 15))
        pictures.append(image.convert("RGB"))
    assert pictures[0].tobytes() == pictures[1].tobytes()
    assert pictures[0].getpixel((3, 5)) == (255, 0, 0)
    assert pictures[0].getpixel((6, 10)) == (0, 0, 255)


def test_the_transform_of_a_rectangle_turns_nothing_for_a_dual_recorder():
    """It is upright but for a rounding, which would make an image a turned one."""
    file = Metafile.from_bytes((SHEETS / "emfplus-images-bmp-masks.emf").read_bytes())
    recorder = recorder_like(file, dual=True)
    play(file, recorder, rect=(5, 7, 132, 134))
    ours = Metafile.from_bytes(recorder.to_bytes())
    assert any(isinstance(record, StretchDIBits) for record in ours.records)


def test_a_dual_recorder_refuses_a_file_that_it_takes_as_an_image():
    writer = Writer()
    writer.get_dc(CreateColorSpace(1, bytes(328)))
    file = finish(writer)
    recorder = recorder_like(file, dual=True, as_windows=True)
    play(file, recorder, rect=(0, 0, 8, 8))
    with pytest.raises(UnsupportedOperation, match="colour space other than sRGB drawn as an image"):
        recorder.to_bytes()


def test_the_dc_must_be_back():
    recorder = Recorder()
    with recorder.get_dc(), pytest.raises(InvalidOperation, match="play: the GDI recorder of get_dc is still in use"):
        play(file_of(), recorder)


@pytest.mark.parametrize("moved", (False, True))
def test_a_clear_in_a_rectangle_reaches_all_of_it(moved):
    writer = Writer()
    writer.add(fixed.Clear(BLUE), fill((2, 2, 4, 4)))
    file = finish(writer)
    recorder = recorder_like(file, frame=None)
    if moved:
        recorder.translate_world_transform(10, 5)
        recorder.begin_container()
    play(file, recorder, rect=(50, 60, 100, 120))
    assert recorder.bounds == ((60, 65, 109, 124) if moved else (50, 60, 99, 119))


def test_a_copy_of_an_emf_has_its_picture_in_the_same_frame():
    gdi_file = emf.Recorder(device=DEVICE)
    gdi_file.select_object(gdi_file.create_brush(0, 0x3366CC, 0))
    gdi_file.rectangle(100, 60, 200, 90)
    file = gdi_file.metafile()
    assert min(file.header.frame[:2]) > 0
    recorder = recorder_like(file)
    play(file, recorder)
    copy = Metafile.from_bytes(recorder.to_bytes())
    pictures = [render(each.to_bytes(), (300, 90)).convert("RGB") for each in (file, copy)]
    assert pictures[1].getpixel((150, 45)) == pictures[0].getpixel((150, 45)) == (0xCC, 0x66, 0x33)
    # In a file with another frame it is at the origin, like any picture without a place.
    recorder = recorder_like(file, frame=FRAME)
    play(file, recorder)
    assert recorder.bounds[:2] <= (1, 1)
