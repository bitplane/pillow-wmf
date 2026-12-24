"""What a recording keeps of the bitmaps that it transfers, and whether that draws what the calls drew."""

import struct
from itertools import product

import pytest

from pillow_wmf import Metafile, RasterContext, RecordingContext, play
from pillow_wmf.bitmap import RGBBitmap, encode_dib, encode_dib24
from pillow_wmf.emf import Recorder as EmfRecorder
from pillow_wmf.objects import BitmapData
from pillow_wmf.wmf import Recorder as WmfRecorder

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
