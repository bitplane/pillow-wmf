"""Damaged and odd files, given to what converts them: they raise an error of the package, or nothing."""

import struct
from dataclasses import replace

import pytest

from pillow_wmf import FormatError, Metafile, emf, emfplus, wmf
from pillow_wmf.emf.bitmaps import StretchDIBits
from pillow_wmf.emf.records import UnknownRecord
from pillow_wmf.emf.variable import Comment
from pillow_wmf.emfplus.areas import Area
from pillow_wmf.emfplus.brushes import TextureBrush
from pillow_wmf.emfplus.constants import MetafileType, PixelFormat, WrapMode
from pillow_wmf.emfplus.dual_leftovers import Leftovers
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.playback import PlaybackError
from pillow_wmf.smoothing import gray_levels
from pillow_wmf.wmf.conversion_strokes import _straight

PIXEL = Bitmap.create(1, 1, PixelFormat.ARGB_32BPP, b"\xff\0\0\xff")
FRAME = 0, 0, 1000, 1000


def recorded(draw, **options):
    recorder = emfplus.Recorder(frame=FRAME, **options)
    draw(recorder)
    return recorder.metafile()


def with_header(metafile, **changes):
    return replace(metafile, header=replace(metafile.header, **changes))


@pytest.mark.parametrize("convert", (wmf.from_emf, emfplus.dual))
def test_a_file_needs_a_device(convert):
    metafile = recorded(lambda recorder: recorder.fill_rectangles(0xFFFF0000, [(0, 0, 9, 9)]))
    with pytest.raises(PlaybackError, match="no reference device size"):
        convert(with_header(metafile, millimetres=(0, 0)))


def test_a_damaged_comment_has_no_second_drawing():
    metafile = recorded(lambda recorder: recorder.fill_rectangles(0xFFFF0000, [(0, 0, 9, 9)]))
    first, *others = metafile.records
    with pytest.raises(FormatError):
        emfplus.dual(replace(metafile, records=(first, Comment(b"EMF+" + b"\x0a\x40\0\0\x0d\0\0\0\0\0\0\0"), *others)))


def test_a_box_can_reach_beyond_32_bits():
    far = Area((-(2**31), 0, 2**31 + 1, 9))  # What GDI+ takes for the pixels of an endless image.
    assert Area((0, 0, 40, 40)) & far == Area((0, 0, 40, 9))


def test_a_texture_can_be_thinner_than_a_pixel():
    texture = TextureBrush(WrapMode.TILE, PIXEL)
    recorded(lambda recorder: recorder.fill_rectangles(texture, [(3, 6, 80, 1e-9), (3, 6, 1e-9, 80)]), dual=True)


def test_a_metafile_in_a_picture_can_have_an_endless_frame():
    content = emf.Recorder()
    content.rectangle(0, 0, 9, 9)
    far = with_header(content.metafile(), frame=(-(2**31), -(2**31), 2**31 - 1, 2**31 - 1), millimetres=(1, 1))
    image = MetafileImage(MetafileType.EMF, far.to_bytes())
    recorded(lambda recorder: recorder.draw_image(image, (0, 0, 9, 9)), dual=True).to_bytes()


def test_a_record_that_is_too_short_leaves_nothing():
    state = Leftovers()
    assert state.after(emf.RecordType.SETROP2, UnknownRecord(emf.RecordType.SETROP2, b"")) == state


def test_bits_of_an_odd_size_fill_words():
    header = struct.pack("<IiiHHIIiiII", 40, 0, 1, 1, 24, 0, 0, 0, 0, 0, 0)
    record = StretchDIBits(0, 0, 9, 9, 0, 0, 0, 0, 1, 0, 80, 40, 120, 3, 0, 0xCC0020, 9, 9, header + bytes(4))
    wmf.from_emf(Metafile.build([record], bounds=(0, 0, 9, 9), frame=FRAME), as_windows=True).to_bytes()


def test_bold_letters_can_be_cut():
    runs = [(row, 0, 12) for row in range(8)]
    assert gray_levels(runs, bold=(1, 0), window=(0, 2, 5))[0] == (2, 2)


def test_a_line_of_many_points_takes_no_longer_for_each():
    line = [(0.25 + row % 2 / 16, row + 0.4375) for row in range(100_000)]
    assert _straight(line) == [line[0], line[-1]]
