"""What GDI+ draws differently in a window than on a bitmap of its own."""

import pytest

from pillow_wmf import PlaceableHeader, Recorder, play, render
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import Graphics, WindowGraphics, Writer, fixed
from pillow_wmf.emfplus.antialias import EIGHT_BY_FOUR
from pillow_wmf.emfplus.compositing import SOURCE_COPY, SOURCE_OVER, Compositing
from pillow_wmf.emfplus.constants import CompositingMode
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.graphics import UNTOUCHED
from pillow_wmf.emfplus.inks import SolidInk
from pillow_wmf.mapping import ReferenceDevice

SIZE = 8
TARGETS = Graphics, WindowGraphics
RED, CYAN, WHITE, BLACK = (255, 0, 0), (0, 255, 255), (255, 255, 255), (0, 0, 0)
HALF_RED = 0x80FF0000
NULL_PEN = gdi.SelectObject(0x80000008)
INVERT = gdi.SetROP2(6), NULL_PEN, gdi.Rectangle(0, 0, 5, 5)


def finish(*emf_plus, records=()):
    writer = Writer()
    writer.add(*emf_plus)
    if records:
        writer.get_dc(*records)
    far = SIZE - 1
    device = ReferenceDevice((1280, 1024), (320, 256))
    return writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, far * 25, far * 25), device=device)


def drawn(target, *emf_plus, records=()):
    graphics = target(SIZE, SIZE)
    assert not play(finish(*emf_plus, records=records), graphics)
    return graphics


def square(color):
    return FillRects(color, ((0, 0, SIZE, SIZE),), color_brush=True)


def test_raster_operations_see_the_picture():
    colors = [drawn(target, square(0xFFFF0000), records=INVERT).image.getpixel((2, 2)) for target in TARGETS]
    assert colors == [tuple(255 - channel for channel in UNTOUCHED), CYAN]


def test_gdi_can_draw_in_any_color():
    red, green, blue = UNTOUCHED
    brush = gdi.CreateBrushIndirect(1, 0, blue << 16 | green << 8 | red, 0)
    records = brush, gdi.SelectObject(1), NULL_PEN, gdi.Rectangle(0, 0, 5, 5)
    colors = [drawn(target, square(0xFFFF0000), records=records).image.getpixel((2, 2)) for target in TARGETS]
    assert colors == [RED, UNTOUCHED]


def test_drawing_after_gdi_is_on_top():
    writer = Writer()
    writer.add(square(0xFFFF0000))
    writer.get_dc(*INVERT)
    writer.add(FillRects(0xFF0000FF, ((0, 0, 2, 2),), color_brush=True))
    writer.get_dc(gdi.Rectangle(0, 0, 5, 5))
    far = SIZE - 1
    device = ReferenceDevice((1280, 1024), (320, 256))
    graphics = WindowGraphics(SIZE, SIZE)
    metafile = writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, far * 25, far * 25), device=device)
    assert not play(metafile, graphics)
    # Blue and then inverted once, red and then inverted twice, and red.
    assert [graphics.image.getpixel(point) for point in ((0, 0), (3, 3), (7, 7))] == [(255, 255, 0), RED, RED]


def test_wmf_records_draw_on_the_picture():
    recorder = Recorder()
    recorder.set_rop2(6)
    recorder.rectangle(0, 0, 60, 60)
    data = recorder.to_bytes(placeable=PlaceableHeader(0, 0, 64, 64))
    pictures = [target(64, 64) for target in TARGETS]
    for graphics in pictures:
        graphics.image.paste(RED, (0, 0, 64, 64))
        assert not play(data, graphics)
    assert [graphics.image.getpixel((30, 30)) for graphics in pictures] == [
        tuple(255 - channel for channel in UNTOUCHED),
        CYAN,
    ]


@pytest.mark.parametrize(
    "records",
    [(fixed.Clear(HALF_RED),), (fixed.SetCompositingMode(mode=CompositingMode.SOURCE_COPY), square(HALF_RED))],
)
def test_translucent_copies_are_stored_over_black(records):
    graphics = drawn(WindowGraphics, *records)
    assert graphics.alpha is None and graphics.image.getpixel((2, 2)) == (128, 0, 0)
    image = render(finish(*records).to_bytes(), (SIZE, SIZE), playback="gdi+window")
    assert image.getpixel((2, 2)) == (128, 0, 0) and "wmf_alpha" not in image.info


@pytest.mark.parametrize("way", [SOURCE_OVER, Compositing(gamma=True), SOURCE_COPY])
def test_runs_of_pixels_are_those_of_an_opaque_bitmap_over_black(way):
    """What a bitmap holds with an opacity, a window holds over black."""
    pixels = b"".join(bytes((x, 2 * x, 3 * x, 4 * x)) for x in range(1, 60))
    pictures = [target(64, 2) for target in TARGETS]
    for graphics in pictures:
        for x in range(64):
            graphics.image.putpixel((x, 1), (4 * x, 255 - 4 * x, 37 * x % 256))
        graphics.blend(2, 1, pixels, way)
        graphics.blend(2, 0, pixels[:8], way)
        graphics.paint([(0, 10, 30, 7)], SolidInk(HALF_RED), EIGHT_BY_FOUR, way)
    bitmap, window = pictures
    assert window.alpha is None
    if way is SOURCE_COPY:
        assert bitmap.alpha is not None
        assert [window.image.getpixel((x, 1)) for x in range(2, 61)] == [(3 * x, 2 * x, x) for x in range(1, 60)]
    else:
        assert bitmap.alpha is None and window.image.tobytes() == bitmap.image.tobytes()


def test_the_background_shows_through():
    for background in (WHITE, BLACK):
        image = render(finish(records=INVERT).to_bytes(), (SIZE, SIZE), playback="gdi+window", background=background)
        assert image.getpixel((2, 2)) == tuple(255 - channel for channel in background)
        assert image.getpixel((7, 7)) == background
