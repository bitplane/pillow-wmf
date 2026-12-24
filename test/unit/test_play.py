"""One ``play`` for every file and every target, which takes the files that ``render`` takes."""

import gzip
import importlib
import inspect
import re
import struct
from io import BytesIO

import pytest
from PIL import Image

from pillow_wmf import (
    Limits,
    Metafile,
    PlaceableHeader,
    RasterContext,
    Recorder,
    RecordingContext,
    TraceContext,
    UnsupportedOperation,
    emf,
    play,
    render,
    wmf,
)
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.constants import MM_ANISOTROPIC, MM_ISOTROPIC
from pillow_wmf.emf.variable import Comment
from pillow_wmf.emfplus import Graphics

SIZE = 48, 32
FRAME = 0, 0, 635, 423  # 24 by 16 pixels.
RED, GREEN, WHITE = (255, 0, 0), (0, 128, 0), (255, 255, 255)


def picture(kind, colour=0x0000FF):
    """A square of 10 units in the corner of a picture of 24 by 16."""
    recorder = emf.Recorder() if kind == "emf" else wmf.Recorder()
    recorder.set_map_mode(MM_ANISOTROPIC)
    recorder.set_window_extent(24, 16)
    if kind == "emf":
        recorder.set_viewport_extent(24, 16)
    recorder.select_object(recorder.create_brush(0, colour, 0))
    recorder.rectangle(0, 0, 10, 10)
    return recorder.to_bytes(frame=FRAME) if kind == "emf" else recorder.to_bytes()


def clipboard(data, mode=MM_ANISOTROPIC):
    return struct.pack("<3hH", mode, 2540, 1270, 0) + data


FILES = {
    "WMF": picture("wmf"),
    "EMF": picture("emf"),
    "compressed WMF": gzip.compress(picture("wmf")),
    "compressed EMF": gzip.compress(picture("emf")),
    "WMF of the clipboard": clipboard(picture("wmf")),
    "isotropic WMF of the clipboard": clipboard(picture("wmf"), MM_ISOTROPIC),
}
TARGETS = {"gdi": RasterContext, "gdi+": Graphics}


@pytest.mark.parametrize("playback", TARGETS)
@pytest.mark.parametrize("name", FILES)
def test_a_file_plays_as_it_renders(name, playback, tmp_path):
    data = FILES[name]
    path = tmp_path / "picture"
    path.write_bytes(data)
    expected = render(data, SIZE, playback=playback)
    assert expected.getpixel((6, 6)) == RED
    with path.open("rb") as file:
        for source in (data, path, str(path), file, BytesIO(data)):
            target = TARGETS[playback](*SIZE)
            assert play(source, target, strict=True) == ()
            assert target.image.tobytes() == expected.tobytes(), source
            assert render(source, SIZE, playback=playback).tobytes() == expected.tobytes(), source


@pytest.mark.parametrize("source", [None, 7, bytearray(4), Image.new("RGB", (1, 1))])
def test_what_is_no_file_is_a_type_error(source):
    for call in (lambda: play(source, RasterContext(4, 4)), lambda: render(source)):
        with pytest.raises(TypeError, match="Expected the path of a file, an open file or its bytes, not"):
            call()


@pytest.mark.parametrize("target", [None, (4, 4), Image.new("RGB", (4, 4)), RasterContext])
def test_what_nothing_plays_into_is_a_type_error(target):
    with pytest.raises(
        TypeError, match=r"Expected a GDI context, an emfplus\.Graphics or an emfplus\.Recorder to play into, not"
    ):
        play(FILES["EMF"], target)


@pytest.mark.parametrize("target", TARGETS.values())
@pytest.mark.parametrize("kind", ["wmf", "emf"])
def test_a_rectangle_is_a_target_of_that_size(kind, target):
    whole, part = target(24, 16), target(*SIZE)
    play(picture(kind), whole)
    play(picture(kind), part, rect=(20, 8, 44, 24))
    assert part.image.crop((20, 8, 44, 24)).tobytes() == whole.image.tobytes()
    assert len(whole.image.getcolors()) > 1
    part.image.paste(WHITE, (20, 8, 44, 24))
    assert part.image.getcolors() == [(48 * 32, WHITE)]


@pytest.mark.parametrize("kind", ["wmf", "emf"])
def test_only_gdi_draws_beside_a_rectangle(kind):
    recorder = Recorder(kind)
    recorder.select_object(recorder.create_brush(0, 0x0000FF, 0))
    recorder.rectangle(-20, -20, 40, 40)
    data = recorder.to_bytes(
        **({"frame": FRAME} if kind == "emf" else {"placeable": PlaceableHeader(0, 0, 24, 16, 96)})
    )
    gdi, plus = RasterContext(*SIZE), Graphics(*SIZE)
    for target in (gdi, plus):
        play(data, target, rect=(20, 8, 44, 24))
        assert target.image.getpixel((30, 16)) == RED
    assert gdi.image.getpixel((10, 4)) == RED and plus.image.getpixel((10, 4)) == WHITE


@pytest.mark.parametrize("target", TARGETS.values())
@pytest.mark.parametrize("kind", ["wmf", "emf"])
def test_pictures_play_side_by_side(kind, target):
    context = target(*SIZE)
    play(picture(kind), context, rect=(0, 0, 24, 16))
    play(picture(kind, 0x008000), context, rect=(24, 16, 48, 32))
    assert [context.image.getpixel(point) for point in ((4, 4), (28, 20), (28, 4))] == [RED, GREEN, WHITE]


@pytest.mark.parametrize("kind", ["wmf", "emf"])
def test_drawing_goes_on_after_a_picture_in_a_rectangle(kind):
    context, alone = RasterContext(*SIZE), RasterContext(*SIZE)
    for canvas in (context, alone):
        canvas.select_object(canvas.create_brush(0, 0x008000, 0))
        canvas.set_window_origin(-2, -2)
    # Its own levels of SaveDC and what it selects end with it.
    recorder = Recorder(kind)
    recorder.save_dc()
    recorder.set_window_origin(100, 100)
    recorder.select_object(recorder.create_pen(5, 0, 0))
    play(recorder.to_bytes(), context, rect=(30, 10, 48, 32))
    for canvas in (context, alone):
        canvas.rectangle(0, 0, 20, 20)
    assert context.image.tobytes() == alone.image.tobytes()
    assert context.image.getpixel((10, 10)) == GREEN


def test_a_picture_that_fails_in_a_rectangle_leaves_the_state_too():
    header = b"EMF+" + struct.pack("<HHII4I", 0x4001, 0, 28, 16, 0xDBC01002, 0, 96, 96)
    context = RasterContext(*SIZE)
    with pytest.raises(UnsupportedOperation, match=r"EMF\+ drawing"):
        play(emf.Metafile.build([Comment(header)], frame=FRAME), context, rect=(30, 10, 48, 32), strict=True)
    context.select_object(context.create_brush(0, 0x008000, 0))
    context.rectangle(0, 0, 20, 20)
    assert context.image.getpixel((10, 10)) == GREEN


def test_a_wmf_without_a_rectangle_plays_in_the_mapping_of_the_target():
    dc = wmf.Recorder()
    dc.rectangle(0, 0, 10, 10)
    context = RasterContext(*SIZE)
    context.set_viewport_origin(20, 8)
    play(dc.to_bytes(), context)
    assert context.image.getpixel((20, 8)) == (0, 0, 0) and context.image.getpixel((0, 0)) == WHITE


def test_an_emf_fills_what_draws_and_keeps_its_size_in_what_does_not():
    data = picture("emf")
    pair = RecordingContext(RasterContext(*SIZE), emf.Recorder())
    for target in (RasterContext(*SIZE), pair):
        play(data, target)
        assert target.image.tobytes() == render(data, SIZE, playback="gdi").tobytes()
    named, own = TraceContext(), TraceContext()
    play(data, own)
    play(data, named, rect=(0, 0, 24, 16))
    assert named.calls[1:-1] == own.calls


@pytest.mark.parametrize("kind", ["wmf", "emf"])
def test_a_file_is_copied_into_a_recorder(kind):
    copy = emf.Recorder() if kind == "emf" else wmf.Recorder()
    play(picture(kind), copy)
    data = copy.to_bytes(frame=FRAME) if kind == "emf" else copy.to_bytes()
    again = render(data, SIZE)
    assert again.tobytes() == render(picture(kind), SIZE).tobytes() and len(again.getcolors()) > 1


@pytest.mark.parametrize("target", TARGETS.values())
@pytest.mark.parametrize("kind", ["wmf", "emf"])
def test_the_limits_of_the_target_are_for_the_file(kind, target):
    data = picture(kind)
    small = target(*SIZE, limits=Limits(len(data) - 1))
    with pytest.raises(ResourceLimitError):
        play(data, small)
    # What has been read is not read again.
    play(Metafile.from_bytes(data), small)
    assert small.image.getpixel((3, 3)) == RED


def test_a_metafile_of_either_format_goes_to_either_target():
    for kind in ("wmf", "emf"):
        data = picture(kind)
        for target in TARGETS.values():
            read, raw = target(*SIZE), target(*SIZE)
            play(Metafile.from_bytes(data), read)
            play(data, raw)
            assert read.image.tobytes() == raw.image.tobytes()


@pytest.mark.parametrize("name", ["pillow_wmf", "pillow_wmf.emf", "pillow_wmf.wmf", "pillow_wmf.emfplus"])
def test_signatures_show_nothing_private(name):
    module = importlib.import_module(name)
    for exported in module.__all__:
        value = getattr(module, exported)
        if inspect.isfunction(value) or inspect.isclass(value) and not issubclass(value, (int, tuple, Exception)):
            for parameter in inspect.signature(value).parameters.values():
                assert not parameter.name.startswith("_"), exported
                annotation = parameter.annotation
                if annotation is not parameter.empty:
                    assert not re.search(r"\b_", str(annotation)), (exported, parameter.name)
    assert name == "pillow_wmf" or not {"play", "play_wmf"} & set(module.__all__)
    assert list(inspect.signature(play).parameters) == ["metafile", "target", "page", "rect", "strict"]


def test_placeable_bounds_fill_a_graphics():
    recorder = wmf.Recorder()
    recorder.select_object(recorder.create_brush(0, 0x0000FF, 0))
    recorder.rectangle(0, 0, 10, 10)
    graphics = Graphics(*SIZE)
    play(recorder.to_bytes(placeable=PlaceableHeader(0, 0, 20, 20, 96)), graphics, rect=(8, 0, 48, 32))
    assert [graphics.image.getpixel(point) for point in ((4, 8), (26, 14), (32, 8))] == [WHITE, RED, WHITE]
