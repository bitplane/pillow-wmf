"""Damaged and odd files, given to what converts them: they raise an error of the package, or nothing."""

import gzip
import struct
from dataclasses import replace
from fractions import Fraction

import pytest

from pillow_wmf import FormatError, Limits, Metafile, ResourceLimitError, emf, emfplus, wmf
from pillow_wmf.emf.bitmaps import StretchDIBits
from pillow_wmf.emf.fixed import CreateBrushIndirect
from pillow_wmf.emf.player import play
from pillow_wmf.emf.records import UnknownRecord
from pillow_wmf.emf.text_fitting import _changes
from pillow_wmf.emf.variable import Comment
from pillow_wmf.emfplus.areas import Area
from pillow_wmf.emfplus.brushes import TextureBrush
from pillow_wmf.emfplus.constants import MetafileType, PixelFormat, WrapMode
from pillow_wmf.emfplus.dual_leftovers import Leftovers
from pillow_wmf.emfplus.image_geometry import Extent
from pillow_wmf.emfplus.images import Bitmap, MetafileImage
from pillow_wmf.emfplus.metafile_bitmap import MetafileBitmap
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.regions import Region
from pillow_wmf.emfplus.single import Matrix
from pillow_wmf.mapping import enlarged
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


@pytest.mark.parametrize("color", (0xFFFF0000, 0x80FF0000))
def test_a_region_without_end_can_have_an_endless_page(color):
    metafile = recorded(lambda recorder: recorder.fill_region(color, Region.infinite()))
    emfplus.dual(with_header(metafile, frame=(-(2**31), 0, 2**31 - 1, 100), millimetres=(1, 1))).to_bytes()


def test_a_program_can_give_a_brush_the_slot_of_the_file():
    def draw(recorder):
        recorder.fill_rectangles(0xFFFF0000, [(0, 0, 9, 9)])
        with recorder.get_dc() as dc:
            dc.select_object(dc.create_brush(0, 0xFF00, 0))

    metafile = recorded(draw)
    records = [
        replace(record, object_index=0) if isinstance(record, CreateBrushIndirect) else record
        for record in metafile.records
    ]
    emfplus.dual(replace(metafile, records=tuple(records))).to_bytes()


def stretched(draw):
    """What is drawn with 1234 as a coordinate, but with one that a recorder does not take."""
    changed = recorded(draw).to_bytes().replace(struct.pack("<f", 1234), struct.pack("<f", 6e9))
    return emf.Metafile.from_bytes(changed)


def test_letters_can_be_farther_apart_than_32_bits():
    font = Font(9.0, 0, 0, "Arial")
    draw = stretched(lambda recorder: recorder.draw_driver_string("ab", font, [(9, 9), (1234, 9)], 0xFF000000))
    emfplus.dual(draw).to_bytes()


def test_a_metafile_can_be_placed_endlessly_far():
    endless = Matrix(3e38, 3e38, -3e38, 3e38, 0.0, 0.0)
    assert MetafileBitmap.of(Extent(0.0, 0.0, 9.0, 9.0), endless) is None


@pytest.mark.parametrize("mode", (2, 3, 4, 5, 6))
def test_a_page_in_a_metric_mode_can_be_far_larger_than_the_picture(mode):
    recorder = wmf.Recorder()
    recorder.set_map_mode(mode)
    recorder.rectangle(15, -22, 63, -59)
    metafile = replace(recorder.metafile(), placeable=wmf.PlaceableHeader(0, 0, 3387, 3387, 1270))
    emf.from_wmf(metafile, mode=1, extents=(5000, 90000)).to_bytes()


@pytest.mark.parametrize("window, viewport", (((3, 1), (2**31 - 1, 9)), ((-(2**31), 7), (9, -(2**31)))))
def test_the_extents_of_an_enlarged_page_have_32_bits(window, viewport):
    for extents in enlarged(window, viewport, (5000, Fraction(1, 3))):
        assert all(side and -(2**31) <= side < 2**31 for side in extents)


def test_a_flood_can_fill_an_endless_picture():
    recorder = emf.Recorder()
    recorder.ext_flood_fill(5, 5, 0, 0)
    far = with_header(recorder.metafile(), frame=(-(2**31), -(2**31), 2**31 - 1, 2**31 - 1), millimetres=(1, 1))
    play(far, emf.Recorder(), strict=False)


def test_letters_on_one_spot_need_no_advance_between_them():
    assert _changes([[1.0, 0.0, 1.0]], [0, 1, 2], [0.0, 0.0, 5.0], letters=3) == {}


def turned_picture(size, limits=None):
    recorder = emfplus.Recorder(dual=True, limits=limits)
    recorder.draw_image(PIXEL, [(0, size), (size, 0), (size, 2 * size)])
    return recorder.metafile()


def test_a_picture_with_a_billion_pixels_takes_too_much_memory():
    with pytest.raises(ResourceLimitError, match="Memory limit"):
        turned_picture(24000)


def test_the_limits_of_a_recorder_hold_for_its_gdi_records():
    turned_picture(60)
    with pytest.raises(ResourceLimitError):
        turned_picture(60, Limits(max_bitmap_pixels=1))


def placeable(*records):
    file = wmf.Recorder()
    file.rectangle(0, 0, 9, 9)
    metafile = file.metafile()
    records = (*records, *metafile.records)
    header = wmf.PlaceableHeader(0, 0, 90, 90, 96)
    return MetafileImage.from_placeable(replace(metafile, records=records, placeable=header).to_bytes())


def test_a_compressed_metafile_does_not_take_the_pixels_of_an_endless_picture():
    content = emf.Recorder()
    content.rectangle(0, 0, 9, 9)
    image = MetafileImage(MetafileType.EMF, gzip.compress(content.to_bytes()))
    metafile = recorded(lambda recorder: recorder.draw_image(image, (0, 0, 9, 9), (0, 0, 9, 9)))
    emfplus.dual(metafile)
    with pytest.raises(ResourceLimitError, match="Memory limit"):
        emfplus.dual(with_header(metafile, frame=(0, 0, 2**31 - 1, 2**31 - 1), millimetres=(1, 1)))


def test_the_widest_pen_can_be_recorded():
    recorder = emf.Recorder()
    recorder.select_object(recorder.create_pen(0, -(2**31), 0))
    recorder.rectangle(0, 0, 9, 9)
    recorder.to_bytes()


def test_a_wmf_in_a_picture_can_end_at_an_unknown_record():
    short = wmf.UnknownRecord(wmf.RecordType.DIBBITBLT, bytes(8))
    recorded(lambda recorder: recorder.draw_image(placeable(short), (0, 0, 9, 9)), dual=True)
