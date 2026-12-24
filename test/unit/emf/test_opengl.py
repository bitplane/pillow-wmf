"""Drawing with OpenGL in an EMF, which Windows leaves out without a word and this library with a warning."""

from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf import RasterContext, render
from pillow_wmf.emf import Metafile, UnknownRecord, fixed, loader, opengl, system
from pillow_wmf.emf.player import play

# Recorded by Windows with a triangle and a rectangle in OpenGL between three rectangles of GDI.
RECORDED = (Path(__file__).parent / "opengl_recorded.emf").read_bytes()

# Data of the records that Windows made of these calls.
BEGIN_STREAM = "00000000 10000000 05000000 01000000 00000000"
END_STREAM = "00000000 13000000 03000000"
CLEAR = "0b010200 00400000"
VERTEX = "c0000300 0000a041 0000a041"
FILLER = "3b000100"
STATE = {
    "begin stream": BEGIN_STREAM,
    "end stream": END_STREAM,
    "glViewport": "71010500 00000000 00000000 80000000 80000000",
    "glLoadIdentity": "62010100",
    "glClearColor": "0e010500 0000803f 0000803f 00000000 0000803f",
    "glVertex2f": VERTEX,
    "glEnd": "6b000100",
    "glNewList": "40000300 05000000 00130000",
    "glCallList": "42000200 05000000",
    "glFlush": "19010100",
    "filler and glClearDepth": f"{FILLER} 10010300 00000000 0000f03f",
}
DRAWING = {
    "glBegin": "47000200 04000000",
    "glClear": CLEAR,
    "glRectf": "98000500 00007042 00007042 00008c42 0000c842",
    "glBitmap": "48000a00 00000000 08000000 08000000 00000000 00000000 00002041 00000000 ff81bda5 a5bd81ff",
    "filler and glDrawArrays": (
        "3b000100 76011900 04000000 5c000000 03000000 05000000 02000000 06140000 0000a041 0000a041 "
        "0000d842 0000a041 00008042 0000c842 03000000 06140000 0000803f 00000000 00000000 00000000 "
        "0000803f 00000000 00000000 00000000 0000803f 00000000"
    ),
}


def holding(*records, flag=1):
    """An EMF of these records whose header says whether OpenGL is among them."""
    metafile = Metafile.build(records, frame=(0, 0, 3388, 3383))
    extra = metafile.header.extra
    return replace(metafile, header=replace(metafile.header, extra=extra[:8] + bytes([flag]) + extra[9:]))


# The colours of Windows' own pictures of the file, which are without the triangle: white, red, blue and green.
@pytest.mark.parametrize("playback, counts", (("gdi", (11200, 3500, 900, 784)), ("gdi+", (11259, 3500, 841, 784))))
def test_a_file_that_windows_recorded_draws_as_there_with_a_warning(playback, counts):
    image = render(RECORDED, (128, 128), playback=playback)
    colors = {color: count for count, color in image.getcolors()}
    assert colors == dict(zip(((255, 255, 255), (255, 0, 0), (0, 0, 255), (0, 128, 0)), counts, strict=True))
    assert "OpenGL" in image.info["wmf_warning"]
    with Image.open(BytesIO(RECORDED)) as opened:
        opened.load()
        assert opened.info["wmf_warning"] == image.info["wmf_warning"]


def test_playing_the_file_leaves_nothing_out_that_windows_draws():
    dc = RasterContext(128, 128)
    assert play(loader.read(RECORDED), dc, rect=(0, 0, 128, 128), strict=True) == ()
    assert dc.image.tobytes() == render(RECORDED, (128, 128)).tobytes()


@pytest.mark.parametrize("data", DRAWING.values(), ids=DRAWING)
def test_functions_that_draw_are_a_drawing(data):
    data = bytes.fromhex(data)
    for record in (system.GlsRecord(data), system.GlsBoundedRecord((0, 0, 9, 9), data)):
        records = (fixed.Rectangle(10, 10, 20, 20), record)
        assert opengl.has_drawing(holding(*records))
        assert "OpenGL" in render(holding(*records).to_bytes(), (128, 128)).info["wmf_warning"]
        assert not opengl.has_drawing(holding(*records, flag=0))


@pytest.mark.parametrize("data", STATE.values(), ids=STATE)
def test_functions_that_only_set_state_are_no_drawing(data):
    metafile = holding(system.GlsRecord(bytes.fromhex(data)))
    assert not opengl.has_drawing(metafile)
    assert "wmf_warning" not in render(metafile.to_bytes(), (128, 128)).info


@pytest.mark.parametrize("cut", (0, 1, 4, 7))
def test_a_damaged_command_ends_the_row(cut):
    clear = bytes.fromhex(CLEAR)
    whole = (0x10B, clear[4:])
    assert list(opengl.commands(clear[:cut])) == []
    assert list(opengl.commands(clear + clear[:cut])) == [whole]
    # A length that leaves out its own word, or one past the data.
    for damaged in ("0b010000 00400000", "00000000 0b010000 02000000", "0b01ffff 00400000", "00000000 0b010000"):
        assert list(opengl.commands(clear + bytes.fromhex(damaged) + clear)) == [whole]


def test_a_long_command_is_passed_over():
    texture = bytes.fromhex("00000000 f7000000 03000100") + bytes(4 * 0x10000)
    assert [code for code, _ in opengl.commands(texture + bytes.fromhex(CLEAR))] == [0xF7, 0x10B]


def test_a_record_too_short_for_its_data_holds_no_drawing():
    assert not opengl.has_drawing(holding(UnknownRecord(102, bytes(4) + bytes.fromhex(CLEAR))))
