"""Recordings of drawings that leave nothing, or next to nothing, to see. Whatever we write, we open."""

from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf import FontCollection, emf, emfplus, wmf
from pillow_wmf.emfplus.constants import FontStyle, UnitType
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.gdi import InvalidOperation
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.objects import FontRequest

NOTHING = (0, 0, -1, -1), (0, 0, -26, -26)
RED = 0xFFC00000
RECORDINGS = Path(__file__).resolve().parent / "recordings"


def glyphs(text):
    places = [(20.0 + 9 * index, 40.0) for index in range(len(text))]
    return lambda gc: gc.draw_driver_string(
        text, Font(20.0, UnitType.PIXEL, FontStyle(0), "Liberation Sans"), places, RED
    )


def string(text):
    return lambda gc: gc.draw_string(
        text, Font(20.0, UnitType.PIXEL, FontStyle(0), "Liberation Sans"), (20.0, 20.0), RED
    )


def rectangle(*box):
    return lambda gc: gc.fill_rectangles(RED, [box])


def clipped(draw):
    def drawing(gc):
        gc.set_clip_rect((200.0, 200.0, 10.0, 10.0))
        draw(gc)

    return drawing


DRAWINGS = {
    "nothing": lambda gc: None,
    "mark": glyphs("\u200f"),
    "joiner": glyphs("\u200b"),
    "blank": glyphs(" "),
    "string of a mark": string("\u200f"),
    "string of blanks": string("  "),
    "without area": rectangle(10.0, 10.0, 0.0, 9.0),
    "small": rectangle(10.1, 10.1, 0.1, 0.1),
    "clipped": clipped(rectangle(10.0, 10.0, 20.0, 20.0)),
    "clipped text": clipped(string("Hog")),
    "aside": rectangle(-50.0, -50.0, 20.0, 20.0),
    "far": rectangle(10.0, 10.0, 22_000_000.0, 20.0),
}


def opened(file):
    with Image.open(BytesIO(file.to_bytes())) as image:
        image.load()
        return image.size


@pytest.mark.filterwarnings("ignore")
@pytest.mark.parametrize("dual", [False, True])
@pytest.mark.parametrize("as_windows", [False, True])
@pytest.mark.parametrize("name", DRAWINGS)
def test_what_the_recorder_writes_can_be_opened(name, dual, as_windows):
    gc = emfplus.Recorder(fonts=FontCollection(), dual=dual, as_windows=as_windows)
    DRAWINGS[name](gc)
    file = gc.metafile()
    frame = file.header.frame
    assert (file.header.bounds, frame) == NOTHING or (frame[0] <= frame[2] and frame[1] <= frame[3])
    if name != "far":  # Too large to draw at its own size.
        assert min(opened(file)) > 0


@pytest.mark.parametrize("name", sorted(path.stem for path in (RECORDINGS / "dual").glob("empty-*.emf")))
def test_the_frame_of_windows_is_that_of_the_bounds_of_both_halves(name):
    header = emf.Metafile.from_bytes((RECORDINGS / "dual" / f"{name}.emf").read_bytes()).header
    device = ReferenceDevice(header.device, header.millimetres)
    assert emf.Recorder(device=device).frame(header.bounds) == header.frame


def test_the_bounds_of_a_mark_with_advances_are_those_of_a_blank():
    """The language pack draws nothing for it, though the font can have a glyph that shows it."""
    bounds = []
    for text in "\u200f", " ":
        gc = emf.Recorder(fonts=FontCollection())
        gc.select_object(gc.create_font(FontRequest(height=-20, face_name="Liberation Sans")))
        gc.ext_text_out(20, 20, text, advances=(0,))
        bounds.append(gc.metafile().header.bounds)
    assert bounds[0] == bounds[1]


def test_a_file_as_of_windows_has_the_frame_of_both_halves():
    gc = emfplus.Recorder(dual=True, as_windows=True)
    DRAWINGS["small"](gc)
    header = gc.metafile().header
    assert header.bounds == (10, 10, 11, 11)
    assert header.frame == emf.Recorder().frame((10, 10, 11, 11))


def test_the_size_stays_that_of_the_emfplus_half_if_it_shows_something():
    sizes = set()
    for dual in (False, True):
        gc = emfplus.Recorder(dual=dual)
        rectangle(0.0, 0.0, 120.0, 120.0)(gc)
        sizes.add(opened(gc.metafile()))
    assert len(sizes) == 1


@pytest.mark.parametrize("frame", [(0, 0, 0, 0), (0, 0, 100, 0), (0, 0, 0, 100)])
def test_a_given_frame_without_a_size_plays_but_windows_takes_none(frame):
    with pytest.raises(InvalidOperation, match="width and a height"):
        emfplus.Recorder(frame=frame, as_windows=True)
    gc = emfplus.Recorder(frame=frame)
    rectangle(10.0, 10.0, 20.0, 20.0)(gc)
    assert min(opened(gc.metafile())) > 0


@pytest.mark.parametrize("as_windows", [False, True])
@pytest.mark.parametrize("frame", [(100, 0, 0, 100), (0, 100, 100, 0)])
def test_a_given_frame_can_not_be_reversed(frame, as_windows):
    with pytest.raises(InvalidOperation, match="reversed"):
        emfplus.Recorder(frame=frame, as_windows=as_windows)


def test_the_gdi_recorder_takes_no_reversed_frame():
    gc = emf.Recorder()
    gc.rectangle(10, 10, 20, 20)
    with pytest.raises(InvalidOperation, match="reversed"):
        gc.metafile(frame=(100, 0, 0, 100))
    assert emf.Recorder().metafile().header.empty


@pytest.mark.filterwarnings("ignore")
@pytest.mark.parametrize("name", ["nothing", "mark", "blank", "without area", "outside"])
def test_what_the_gdi_recorder_and_the_converters_write_can_be_opened(name):
    def draw(gc):
        if name in ("mark", "blank"):
            gc.select_object(gc.create_font(FontRequest(height=-20, face_name="Liberation Sans")))
            gc.ext_text_out(20, 20, {"mark": "\u200f", "blank": " "}[name])
        elif name == "without area":
            gc.rectangle(10, 10, 10, 20)
        elif name == "outside":
            gc.intersect_clip_rect(200, 200, 210, 210)
            gc.rectangle(10, 10, 20, 20)

    gc = emf.Recorder(fonts=FontCollection())
    draw(gc)
    file = gc.metafile()
    assert min(opened(file)) > 0
    old = wmf.from_emf(file)
    assert old.placeable.left < old.placeable.right and old.placeable.top < old.placeable.bottom
    assert min(opened(old)) > 0
    assert min(opened(emf.from_wmf(old))) > 0
