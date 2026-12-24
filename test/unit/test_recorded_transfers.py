"""What a recording keeps of the bitmaps that it transfers, and whether that draws what the calls drew."""

import struct
from itertools import product
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, Metafile, RasterContext, RecordingContext, play
from pillow_wmf.bitmap import RGBBitmap, encode_dib, encode_dib24
from pillow_wmf.bitmap16 import encode_bitmap16
from pillow_wmf.constants import BS_HATCHED, ETO_PDY
from pillow_wmf.emf import Recorder as EmfRecorder
from pillow_wmf.objects import BitmapData, PaletteEntries, PaletteUpdate, RegionGeometry
from pillow_wmf.palette import PC_EXPLICIT
from pillow_wmf.wmf import Recorder as WmfRecorder
from pillow_wmf.wmf import RecordType

FONTS = FontCollection([FontFace.from_path(Path(__file__).parents[1] / "fonts/layout.ttf")])
PC_RESERVED = 1
PATCOPY, BLACKNESS = 0xF00021, 0x42
SIZE = 48, 48
WIDTH, HEIGHT = 9, 7
PIXELS = [(5 * x + 3 * y * y) % 16 for y in range(HEIGHT) for x in range(WIDTH)]
COLOURS = tuple((16 * i, 255 - 9 * i, 40 * i % 256) for i in range(16))
BLACK, WHITE = (0, 0, 0), (255, 255, 255)


def _indexed(depth, colours):
    return encode_dib(WIDTH, HEIGHT, [value % len(colours) for value in PIXELS], depth=depth, colors=colours)


def _samples(depth, height):
    size = (WIDTH * depth + 31) // 32 * 4 * HEIGHT
    header = struct.pack("<IiiHHIIiiII", 40, WIDTH, height, 1, depth, *[0] * 6)
    return BitmapData("dib", header + bytes(37 * i % 256 for i in range(size)))


BITMAPS = {
    "black-and-white": _indexed(1, (BLACK, WHITE)),
    "two-colours": _indexed(1, ((200, 0, 90), (0, 160, 20))),
    "4-bit": _indexed(4, COLOURS),
    "8-bit": _indexed(8, COLOURS[:11]),
    "24-bit": encode_dib24(RGBBitmap(WIDTH, HEIGHT, b"".join(bytes(COLOURS[value]) for value in PIXELS))),
    "32-bit": _samples(32, HEIGHT),
    "16-bit": _samples(16, HEIGHT),
}
# A part, a mirrored one, one that reaches out of the bitmap on each side, and all of it.
PARTS = ((3, 2, 4, 3), (7, 6, -5, -4), (-2, 3, 6, 9), (5, -3, 9, 6), (0, 0, WIDTH, HEIGHT))


def _transfers(name, bitmap):
    """A sheet of transfers, a row for each operation."""
    for (row, rop), (column, part) in product(enumerate((0xCC0020, 0x660046, 0xB8074A)), enumerate(PARTS)):
        x, y = 1 + 9 * column, 1 + 15 * row
        if name == "stretch_dib":
            yield x, y, 8, 13, *part, rop, 0, bitmap
        elif name == "dib_stretch_blt":
            yield x + 8, y, -8, 13, *part, rop, bitmap
        elif name == "dib_bit_blt":
            yield x, y, 8, 7, *part[:2], rop, bitmap
        else:
            yield x, y, 8, 6, *part[:2], 1, HEIGHT - 2, 0, bitmap


def _play(recording, target):
    if isinstance(recording, EmfRecorder):
        play(Metafile.from_bytes(recording.to_bytes(frame=(0, 0, 2117, 2114))), target, rect=(0, 0, 80, 80))
    else:
        play(Metafile.from_bytes(recording.to_bytes()), target)
    return target


@pytest.mark.parametrize("name", ["stretch_dib", "dib_stretch_blt", "dib_bit_blt", "set_dib_to_device"])
@pytest.mark.parametrize("recorder", [EmfRecorder, WmfRecorder])
def test_a_recording_and_a_recording_of_it_draw_what_the_transfers_drew(recorder, name):
    bitmaps = dict(BITMAPS)
    if not name.startswith("dib"):  # Those draw a bitmap from the top as a WMF does, and an EMF as BitBlt does.
        bitmaps["top-down"] = _samples(32, -HEIGHT)
    different = []
    for kind, bitmap in bitmaps.items():
        for transfer in _transfers(name, bitmap):
            first = RecordingContext(RasterContext(*SIZE), recorder())
            first.set_text_color(0x3060C0)
            first.set_background_color(0x40D010)
            first.select_object(first.create_brush(0, 0x2080F0, 0))
            first.pat_blt(0, 0, *SIZE, 0xF00021)
            getattr(first, name)(*transfer)
            for again in (EmfRecorder, WmfRecorder):
                second = _play(first.recorder, RecordingContext(RasterContext(*SIZE), again()))
                third = _play(second.recorder, RasterContext(*SIZE))
                if not first.image.tobytes() == second.image.tobytes() == third.image.tobytes():
                    different.append((kind, again.__module__, transfer[:-1]))
    assert not different


def _clip(dc, boxes):
    dc.select_clip_region(dc.create_region(RegionGeometry(boxes)))


def _clip_removed(dc):
    _clip(dc, ((2, 2, 9, 9),))
    dc.select_clip_region(None)
    dc.pat_blt(0, 0, 20, 20, BLACKNESS)


def _all_clipped(dc):
    _clip(dc, ())
    dc.pat_blt(0, 0, 20, 20, BLACKNESS)


def _palette(change, flags=PC_RESERVED):
    def draw(dc):
        dc.select_palette(dc.create_palette(PaletteEntries(((255, 0, 0, flags), (0, 0, 255, flags)))))
        dc.realize_palette()
        if change:
            change(dc)
        for index in range(3):
            dc.select_object(dc.create_brush(0, 0x01000000 | index, 0))
            dc.pat_blt(10 * index, 0, 10, 10, PATCOPY)

    return draw


def _patterned(make):
    def draw(dc):
        dc.select_object(dc.create_brush(0, 0x2080F0, 0))
        dc.select_object(make(dc))
        dc.pat_blt(0, 0, *SIZE, PATCOPY)

    return draw


def _without_source(dc):
    dc.select_object(dc.create_brush(0, 0x2080F0, 0))
    dc.stretch_dib(3, 3, 20, 20, 0, 0, WIDTH, HEIGHT, PATCOPY, 0, BITMAPS["24-bit"])


DEVICE_PATTERN = encode_bitmap16(8, 8, [value % 10 for value in range(64)], depth=8, pattern=True, native_pattern=True)
# What a WMF can hold and Windows leaves out of it, or writes so that it doesn't play or draws something else.
LEFT_OUT = {
    "removal of the clip region": _clip_removed,
    "empty clip region": _all_clipped,
    "animated palette": _palette(lambda dc: dc.animate_palette(PaletteUpdate(0, ((0, 255, 0, 1),)))),
    "palette entries": _palette(lambda dc: dc.set_palette_entries(PaletteUpdate(1, ((0, 255, 0, 0),)))),
    "resized palette": _palette(lambda dc: dc.resize_palette(3)),
    "pairs of advances": lambda dc: dc.ext_text_out(4, 4, b"AB", ETO_PDY, None, (12, 6, 9, 3)),
    "16 bits from the top": lambda dc: dc.stretch_dib(0, 0, 18, 14, 0, 0, 9, 7, 0xCC0020, 0, _samples(16, -HEIGHT)),
    "32 bits from the top": lambda dc: dc.stretch_dib(0, 0, 18, 14, 0, 0, 9, 7, 0xCC0020, 0, _samples(32, -HEIGHT)),
    "palette indices of 32 bits": lambda dc: dc.stretch_dib(0, 0, 9, 7, 0, 0, 9, 7, 0xCC0020, 2, BITMAPS["32-bit"]),
    "band": lambda dc: dc.set_dib_to_device(0, 0, WIDTH, 3, 0, 0, 0, 3, 0, BITMAPS["24-bit"]),
    "no source": _without_source,
    "hatch in the background colour": _patterned(lambda dc: dc.create_brush(BS_HATCHED, 0x2080F0, 10)),
    "device pattern": _patterned(lambda dc: dc.create_pattern_brush(DEVICE_PATTERN)),
    "pattern that draws nothing": _patterned(lambda dc: dc.create_dib_pattern_brush(5, 2, _samples(16, HEIGHT))),
}
# Those of an EMF, which Windows leaves out when it plays it into a WMF.
PLAYED = {
    "BitBlt": lambda dc: dc.dib_bit_blt(2, 3, 8, 6, 0, 0, 0xCC0020, BITMAPS["4-bit"]),
    "StretchBlt": lambda dc: dc.dib_stretch_blt(2, 3, 30, 20, 0, 0, 9, 7, 0xCC0020, BITMAPS["8-bit"]),
    "SetDIBitsToDevice": lambda dc: dc.set_dib_to_device(2, 3, 9, 7, 0, 0, 0, HEIGHT, 0, BITMAPS["24-bit"]),
}


def _page():
    return RasterContext(*SIZE, fonts=FONTS)


@pytest.mark.parametrize("draw", LEFT_OUT.values(), ids=LEFT_OUT)
def test_a_wmf_recorder_leaves_out_what_was_drawn_only_as_windows(draw):
    drawing = _page()
    draw(drawing)
    for as_windows in (False, True):
        recorder = WmfRecorder(as_windows=as_windows)
        draw(recorder)
        assert (_play(recorder, _page()).image.tobytes() == drawing.image.tobytes()) is not as_windows


# An EMF holds these two by calls that a WMF has no record for, which play reports.
@pytest.mark.parametrize("name", sorted({*LEFT_OUT, *PLAYED} - {"empty clip region", "device pattern"}))
def test_a_wmf_recorder_keeps_what_an_emf_draws(name):
    draw = (LEFT_OUT | PLAYED)[name]
    emf = EmfRecorder(fonts=FONTS)
    draw(emf)
    drawing = _play(emf, _page())
    assert drawing.image.tobytes() == _play(_play(emf, WmfRecorder()), _page()).image.tobytes()
    if name in PLAYED:
        assert drawing.image.getextrema() != ((255, 255),) * 3
        assert _play(emf, WmfRecorder(as_windows=True)).records[-1].kind == RecordType.RESTOREDC


@pytest.mark.parametrize("draw", LEFT_OUT.values(), ids=LEFT_OUT)
@pytest.mark.parametrize("recorder", [EmfRecorder, WmfRecorder])
def test_a_recorder_writes_the_same_alone_and_beside_a_drawing(recorder, draw):
    options = {"fonts": FONTS} if recorder is EmfRecorder else {}
    alone, beside = recorder(**options), RecordingContext(_page(), recorder(**options))
    draw(alone)
    draw(beside)
    assert alone.to_bytes() == beside.recorder.to_bytes()


@pytest.mark.parametrize(
    "draw",
    [
        _palette(None, flags=PC_EXPLICIT),
        _palette(lambda dc: dc.set_palette_entries(PaletteUpdate(1, ((0, 255, 0, PC_EXPLICIT),)))),
    ],
    ids=["created", "set"],
)
def test_an_emf_recorder_clears_explicit_palette_entries_only_as_windows(draw):
    """They name a colour of the hardware palette, which the drawing has not, and so draws black."""
    drawing = _page()
    draw(drawing)
    for as_windows in (False, True):
        recorder = EmfRecorder(as_windows=as_windows)
        draw(recorder)
        assert (_play(recorder, _page()).image.tobytes() == drawing.image.tobytes()) is not as_windows


def test_an_emf_recorder_leaves_out_a_brush_of_palette_indices_only_as_windows():
    draw = _patterned(lambda dc: dc.create_dib_pattern_brush(5, 2, BITMAPS["32-bit"]))
    drawing = _page()
    draw(drawing)
    for as_windows in (False, True):
        recorder = EmfRecorder(as_windows=as_windows)
        draw(recorder)
        assert (_play(recorder, _page()).image.tobytes() == drawing.image.tobytes()) is not as_windows


def test_an_emf_recorder_gives_no_bounds_to_a_transfer_of_palette_indices_only_as_windows():
    """One of 32 bits draws, whatever its usage."""
    boxes = []
    for as_windows in (False, True):
        recorder = EmfRecorder(as_windows=as_windows)
        recorder.stretch_dib(2, 3, 9, 7, 0, 0, 9, 7, 0xCC0020, 2, BITMAPS["32-bit"])
        boxes.append(Metafile.from_bytes(recorder.to_bytes()).header.bounds)
    assert boxes == [(2, 3, 10, 9), (0, 0, -1, -1)]


@pytest.mark.parametrize("depth", (1, 4, 8))
def test_a_transfer_with_an_old_header_and_palette_indices_is_recorded(depth):
    """The bitmap has no colour table then, and its header keeps its 12 bytes."""
    data = struct.pack("<IHHHH", 12, 9, 7, 1, depth) + b"\x5a" * ((9 * depth + 31) // 32 * 4 * 7)
    recorder, drawing = EmfRecorder(), _page()
    for target in (recorder, drawing):
        target.stretch_dib(2, 3, 18, 14, 0, 0, 9, 7, 0xCC0020, 2, BitmapData("dib", data))
    assert _play(recorder, _page()).image.tobytes() == drawing.image.tobytes()


def test_a_palette_without_entries_takes_no_slot():
    """As in Windows, which makes none: the pen after it is then the first object."""
    recorder = EmfRecorder()
    assert recorder.is_null_object(recorder.create_palette(PaletteEntries(())))


@pytest.mark.parametrize("size", [(0, 7), (9, 0), (0, 0)])
def test_a_mask_blit_of_a_source_without_a_size_is_recorded(size):
    drawing, recorder = RasterContext(80, 80), EmfRecorder()
    for target in (drawing, recorder):
        for column, rop in enumerate((0xAACC0020, 0xAA660046)):
            place = 5 + 20 * column, 5, 9, 7, 0, 0
            target.mask_blt(*place, rop, BITMAPS["8-bit"], BITMAPS["black-and-white"], src_size=size)
    assert _play(recorder, RasterContext(80, 80)).image.tobytes() == drawing.image.tobytes()
