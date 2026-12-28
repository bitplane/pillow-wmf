"""Bitmaps with a 12-byte core header are drawn by every record as those with a longer header.

Windows draws them in most records of an EMF, and in none of a WMF.
"""

import struct
from dataclasses import replace

import pytest

from pillow_wmf import RasterContext, emf, play, render, wmf
from pillow_wmf.bitmap import encode_dib
from pillow_wmf.emfplus import Recoloring
from pillow_wmf.emfplus import Recorder as PlusRecorder
from pillow_wmf.emfplus.images import MetafileImage
from pillow_wmf.wmf import bitmaps, fixed, variable
from pillow_wmf.wmf.file import PlaceableHeader

SIZE, COPY = (32, 32), 0x00CC0020
COLORS = (((0, 0, 0), (255, 255, 255)), ((200, 30, 90), (20, 110, 230)))
SWAP = Recoloring(matrix=(0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1))
# (depth, colour usage, colours)
KINDS = [(1, 0, COLORS[0]), (1, 0, COLORS[1]), (4, 0, COLORS[1]), (8, 0, COLORS[1]), (1, 1, (13, 16)), (24, 0, ())]


def brush(style):
    def records(dib, usage):
        return variable.DibCreatePatternBrush(style, usage, dib), fixed.SelectObject(0), fixed.Rectangle(1, 1, 30, 28)

    return records


RECORDS = {
    "DibBitBlt": lambda dib, usage: [bitmaps.DibBitBlt(2, 2, 8, 8, 0, 0, COPY, dib)],
    "DibStretchBlt": lambda dib, usage: [
        bitmaps.DibStretchBlt(2, 2, 25, 20, 1, 1, COPY, dib, src_width=6, src_height=5)
    ],
    "StretchDib": lambda dib, usage: [bitmaps.StretchDib(2, 2, 25, 20, 1, 0, 6, 5, COPY, usage, dib)],
    "SetDibToDev": lambda dib, usage: [bitmaps.SetDibToDev(2, 2, 8, 8, 0, 0, 2, 3, usage, dib)],
    "legacy brush": brush(3),
    "brush": brush(5),
}


def pixels(metafile, **options):
    return render(metafile.to_bytes(), SIZE, **options).convert("RGB").tobytes()


def played(metafile):
    context = RasterContext(*SIZE)
    play(metafile, context)
    return context.image.convert("RGB").tobytes()


def recorded(metafile):
    recorder = wmf.Recorder()
    play(metafile, recorder)
    return played(recorder.metafile())


def as_emf(metafile):
    return emf.from_wmf(metafile, mode=1, extents=SIZE)


def in_emfplus(playback, recolor=None):
    """As an image of a dual file, of which GDI plays the converted records and GDI+ the WMF itself."""

    def drawn(metafile):
        data = replace(metafile, placeable=PlaceableHeader(0, 0, *SIZE, 96)).to_bytes(canonical=True)
        recorder = PlusRecorder(frame=(0, 0, 850, 850), dual=True)
        recorder.draw_image(MetafileImage.from_placeable(data), (0, 0, *SIZE), recolor=recolor)
        return pixels(recorder, playback=playback)

    return drawn


WAYS = {
    "played": played,
    "recorded": recorded,
    "as an EMF": lambda metafile: pixels(as_emf(metafile)),
    "as a WMF again": lambda metafile: pixels(wmf.from_emf(as_emf(metafile), embed=False)),
    "by GDI+": in_emfplus("gdi+"),
    "beside GDI+": in_emfplus("gdi"),
    "recoloured by GDI+": in_emfplus("gdi+", SWAP),
    "recoloured beside GDI+": in_emfplus("gdi", SWAP),
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("name", RECORDS)
def test_a_core_header_draws_what_a_longer_one_does(name, way):
    def drawn(*records):
        return WAYS[way](wmf.Metafile.build([fixed.SetTextColor(0x3050A0), fixed.SetBkColor(0xA0E0F0), *records]))

    blank = drawn()
    for depth, usage, colors in KINDS:
        if usage and name.startswith(("Dib", "legacy")):
            continue  # These have no colour usage.
        samples = [(x // 2 + y) % 2 * (0xC85A1E if depth == 24 else 1) for y in range(8) for x in range(8)]
        core, long = (
            drawn(
                *RECORDS[name](
                    encode_dib(8, 8, samples, depth=depth, colors=colors, color_usage=usage, header_size=size), usage
                )
            )
            for size in (12, 40)
        )
        assert core == long != blank, (depth, usage)


def test_an_emf_sets_the_pixels_of_a_core_header():
    def drawn(size):
        colors = [(4 * i, 90, 255 - 4 * i) for i in range(64)]
        data = encode_dib(8, 8, range(64), depth=8, colors=colors, header_size=size).data
        head, bits = data[:-64], data[-64:]
        start = 8 + struct.calcsize("<" + emf.bitmaps.SetDIBitsToDevice.wire_layout)
        blocks = start, len(head), start + len(head), len(bits)
        record = emf.bitmaps.SetDIBitsToDevice(0, 0, 0, 0, 2, 2, 0, 0, 8, 8, *blocks, 0, 0, 8, data)
        return pixels(emf.Metafile.build([record], frame=(0, 0, 850, 850)))

    assert drawn(12) == drawn(40) != pixels(emf.Metafile.build([], frame=(0, 0, 850, 850)))
