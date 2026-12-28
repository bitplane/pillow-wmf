"""Which records GDI+ plays, where, and what is reported as missing."""

import math
from dataclasses import fields
from io import BytesIO
from pathlib import Path as File

import pytest
from PIL import Image

from pillow_wmf import (
    FontCollection,
    FontFace,
    Limits,
    Recorder,
    SystemFontCollection,
    UnsupportedOperation,
    emf,
    play,
    render,
)
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emf.text import ExtTextOutW
from pillow_wmf.emf.variable import Comment, ExtCreateFontIndirectW
from pillow_wmf.emfplus import RECORD_CLASSES, Graphics, Payload, Points, RecordType, Writer, fixed
from pillow_wmf.emfplus.aliased import SHAPES
from pillow_wmf.emfplus.brushes import HatchBrush, SolidBrush, TextureBrush
from pillow_wmf.emfplus.constants import (
    ObjectType,
    PixelOffsetMode,
    SmoothingMode,
    UnitType,
)
from pillow_wmf.emfplus.drawing import DrawLines, FillEllipse, FillRects
from pillow_wmf.emfplus.encodings import ClipRects
from pillow_wmf.emfplus.graphics import UNTOUCHED
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.paths import Path
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.placement import emf_plus_transform
from pillow_wmf.emfplus.player import DRAWINGS
from pillow_wmf.emfplus.records import UnknownRecord
from pillow_wmf.emfplus.system import Comment as PrivateComment
from pillow_wmf.emfplus.system import Header, MultiFormatStart, Object, SetTSClip, SetTSGraphics
from pillow_wmf.emfplus.validation import DEFAULT_OBJECT, NO_OBJECT
from pillow_wmf.emfplus.writer import DRAWING
from pillow_wmf.mapping import ReferenceDevice

DEVICE = ReferenceDevice((1280, 1024), (320, 256))  # Four pixels, or 25 frame units each, to the millimetre.
WHITE, RED, GREEN, BLUE, BLACK = (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 0, 0)
YELLOW = (255, 224, 0)
FONT = File(__file__).resolve().parents[2] / "fonts/layout.ttf"
NULL_PEN = gdi.SelectObject(0x80000008)
COMMENT = emf.RecordType.COMMENT
# A BMP file, which the fixture ``refusing`` makes GDI+ mode refuse.
TEXTURE = TextureBrush(0, Bitmap.from_file(b"BM" + bytes(66)))


def fill(*rects, color=RED):
    argb = 0xFF000000 | color[0] << 16 | color[1] << 8 | color[2]
    return FillRects(argb, rects, color_brush=True)


def brush(color, slot=1):
    return gdi.CreateBrushIndirect(slot, 0, color[0] | color[1] << 8 | color[2] << 16, 0), gdi.SelectObject(slot)


def square(left, top, color=BLUE, slot=1):
    """Records that fill 4 x 4 pixels."""
    return *brush(color, slot), NULL_PEN, gdi.Rectangle(left, top, left + 4, top + 4)


def finish(writer, extent=16, origin=(0, 0)):
    frame = tuple(edge * 25 for edge in (*origin, *(value + extent - 1 for value in origin)))
    return writer.metafile(bounds=(0, 0, extent - 1, extent - 1), frame=frame, device=DEVICE)


def plain(*records, extent=16):
    frame = (0, 0, (extent - 1) * 25, (extent - 1) * 25)
    return emf.Metafile.build(records, bounds=(0, 0, 15, 15), frame=frame, device=DEVICE)


def drawn(metafile, size=(16, 16), **options):
    graphics = Graphics(*size)
    return graphics.image, play(metafile, graphics, **options)


def box(image, color):
    """The half-open bounds of a colour."""
    mask = Image.new("L", image.size)
    mask.putdata([255 * (pixel == color) for pixel in image.get_flattened_data()])
    return mask.getbbox()


def test_smoothed_text_blends_with_the_bitmap_of_gdi():
    """The edges of white text show the colour GDI draws on, not the yellow picture they are copied to."""
    fonts = FontCollection([FontFace.from_path(FONT)])
    face = "Pillow WMF Test".encode("utf-16-le").ljust(64, b"\0")
    font = emf.LogFont(height=-19, weight=400, quality=4, face_name=face)
    string = ExtTextOutW(
        (0, 0, -1, -1), 2, 1.0, 1.0, 1, 1, 1, 76, 0, (0, 0, -1, -1), 0, "A".encode("utf-16-le") + bytes(2)
    )
    writer = Writer()
    writer.add(fill((0, 0, 16, 16), color=YELLOW))
    writer.get_dc(
        ExtCreateFontIndirectW(1, font, bytes(228)),
        gdi.SelectObject(1),
        gdi.SetBkMode(1),
        gdi.SetTextColor(0xFFFFFF),
        string,
    )
    graphics = Graphics(16, 16, fonts=fonts)
    assert not play(finish(writer), graphics)
    edges = {pixel for pixel in graphics.image.get_flattened_data() if pixel not in (YELLOW, WHITE)}
    assert edges
    # White over (13, 11, 12) is gray; over yellow, red would stay at 255.
    assert all(max(pixel) - min(pixel) <= 2 and max(pixel) < 255 for pixel in edges)


@pytest.mark.parametrize("dual", [False, True])
def test_gdi_records_play_only_after_get_dc(dual):
    writer = Writer(dual=dual)
    writer.add(fill((0, 0, 4, 4)))
    writer.gdi(*square(6, 0))
    image, omissions = drawn(finish(writer))
    assert not omissions
    assert box(image, RED) == (0, 0, 4, 4) and box(image, BLUE) is None
    writer.get_dc(*square(6, 6, GREEN))
    writer.add(fill((12, 12, 2, 2)))
    writer.gdi(*square(0, 6))
    image, omissions = drawn(finish(writer))
    assert not omissions
    assert box(image, GREEN) == (6, 6, 10, 10) and box(image, BLUE) is None


def test_get_dc_lasts_until_the_next_emf_plus_comment():
    """Records after GetDC in its own comment still play as EMF+, and any comment ends it, even an empty one."""
    header = Comment(Payload((Header(),)).to_bytes())
    lend = Comment(Payload((fixed.GetDC(), fill((0, 0, 2, 2)))).to_bytes())
    records = (header, lend, *square(4, 4), Comment(b"EMF+"), *square(4, 10, GREEN))
    image, omissions = drawn(plain(*records))
    assert not omissions
    assert box(image, RED) == (0, 0, 2, 2)
    assert box(image, BLUE) == (4, 4, 8, 8) and box(image, GREEN) is None


def test_state_made_without_get_dc_does_not_exist_after_it():
    writer = Writer(dual=True)
    writer.gdi(*brush(RED, slot=2), gdi.SaveDC(), gdi.SetWindowOrgEx(8, 8))
    writer.get_dc(*brush(BLUE), NULL_PEN, gdi.SelectObject(2), gdi.RestoreDC(-1), gdi.Rectangle(2, 2, 6, 6))
    writer.add(fill((0, 0, 1, 1)))
    writer.get_dc(gdi.Rectangle(10, 2, 14, 6))  # The state of the last region is still there.
    image, omissions = drawn(finish(writer))
    assert not omissions
    assert box(image, BLUE) == (2, 2, 14, 6)
    assert image.getpixel((8, 4)) == WHITE


def test_gdi_draws_on_a_bitmap_without_the_picture():
    writer = Writer()
    writer.add(fill((0, 0, 16, 16)))
    writer.get_dc(
        *square(0, 0),
        *brush(UNTOUCHED, slot=2),
        gdi.Rectangle(2, 2, 6, 6),
        gdi.SetROP2(6),  # R2_NOT
        gdi.Rectangle(8, 8, 12, 12),
    )
    image, omissions = drawn(finish(writer))
    assert not omissions
    assert image.getpixel((1, 1)) == BLUE
    assert image.getpixel((3, 3)) == RED  # GDI+ cannot tell this colour from no drawing.
    assert image.getpixel((9, 9)) == tuple(255 - value for value in UNTOUCHED)


def test_the_bitmap_is_empty_again_after_each_copy():
    writer = Writer()
    writer.get_dc(*square(0, 0))
    writer.add(fill((0, 0, 4, 4)))
    writer.get_dc(gdi.Rectangle(8, 0, 12, 4))
    image, _ = drawn(finish(writer))
    assert box(image, RED) == (0, 0, 4, 4) and box(image, BLUE) == (8, 0, 12, 4)


def test_files_without_an_emf_plus_header_play_as_gdi_records():
    records = square(4, 4)
    stray = Comment(Payload((fill((0, 0, 2, 2)),)).to_bytes())
    for metafile in (plain(*records), plain(stray, *records)):
        image, omissions = drawn(metafile)
        assert not omissions
        assert box(image, BLUE) == (4, 4, 8, 8) and box(image, RED) is None


@pytest.mark.parametrize(
    "extent,origin,size",
    [(128, 0, (128, 128)), (96, 0, (257, 193)), (51, 0, (128, 128)), (171, 8, (257, 193))],
)
def test_placement_of_emf_plus_and_gdi_drawing(extent, origin, size):
    """Frame pixels map to all pixels but the last; a fill covers the integer points within its edges."""
    near, far = origin + extent // 4, origin + extent // 2
    writer = Writer()
    writer.add(fill((near, near, far - near, far - near)))
    image, _ = drawn(finish(writer, extent, (origin, origin)), size)
    edges = [(value - origin) * (size[axis] - 1) / (extent - 1) for value in (near, far) for axis in (0, 1)]
    assert box(image, RED) == tuple(math.ceil(round(edge * 16) / 16) for edge in edges)
    writer = Writer()
    writer.get_dc(*brush(BLUE), NULL_PEN, gdi.Rectangle(near, near, far, far))
    image, _ = drawn(finish(writer, extent, (origin, origin)), size)
    assert all(abs(a - b) <= 1 for a, b in zip(box(image, BLUE), edges, strict=True))


def test_rectangle_of_the_target():
    writer = Writer()
    writer.add(fill((0, 0, 16, 16)))
    writer.get_dc(*square(0, 0), gdi.Rectangle(12, 12, 40, 40))
    image, _ = drawn(finish(writer), (40, 30), rect=(10, 5, 26, 21))
    assert box(image, RED) == (10, 5, 26, 21)
    assert box(image, BLUE) == (10, 5, 26, 21)
    assert image.getpixel((14, 9)) == RED


def test_pictures_one_pixel_wide_or_high():
    """Unlike GDI+, which leaves off the last pixel even if it is the only one."""
    writer = Writer()
    writer.add(fill((0, 0, 16, 8)))
    writer.get_dc(*brush(BLUE), NULL_PEN, gdi.Rectangle(0, 8, 32, 32))
    narrow, omissions = drawn(finish(writer), (1, 16))
    assert not omissions and set(narrow.crop((0, 0, 1, 8)).get_flattened_data()) == {RED}
    assert box(narrow, BLUE) == (0, 8, 1, 16)
    flat, omissions = drawn(finish(writer), (16, 1))
    assert not omissions and box(flat, RED)


def test_empty_negative_and_fractional_rectangles():
    writer = Writer()
    writer.add(fill((4, 4, 0, 4), (8, 8, -4, 4), (8, 8, 2, -2), (0.5, 0.0, 1.0, 1.0), (4.02, 0, 1, 1)))
    image, _ = drawn(finish(writer))
    assert [x for x in range(16) if image.getpixel((x, 0)) == RED] == [1, 4]
    assert box(image, RED) == (1, 0, 5, 1)


def test_coordinates_out_of_range():
    """Not a number leaves out its rectangle. One too far away leaves out the whole record."""
    writer = Writer()
    writer.add(fill((math.nan, 0, 4, 4), (0, 0, 4, 4), (0, 8, 4, math.nan)))
    writer.add(fill((8, 8, 4, 4), (2.0**31, 0, 4, 4)), fill((8, 8, 4, 4), (0, 0, math.inf, 4)))
    writer.add(fill((3e38, 0, 3e38, 4)))
    image, omissions = drawn(finish(writer))
    assert not omissions and box(image, RED) == (0, 0, 4, 4)


def test_state_that_changes_nothing_is_accepted():
    writer = Writer()
    writer.add(
        fixed.SetAntiAliasMode(anti_alias=False, mode=SmoothingMode.HIGH_SPEED),
        fixed.SetPixelOffsetMode(mode=PixelOffsetMode.NONE),
        fixed.SetPageTransform(1.0, unit=UnitType.PIXEL),
        fixed.SetWorldTransform((1.0, 0.0, 0.0, 1.0, 0.0, 0.0)),
        fixed.SetTextRenderingHint(hint=4),
        fixed.SetInterpolationMode(mode=7),
        fixed.SetClipRect((0.0, 0.0, 1.0, 1.0), combine=0),
        fixed.ResetClip(),
        fixed.Save(5),
        fixed.SetPageTransform(1.0, unit=UnitType.INCH),
        fixed.Restore(9),  # Never saved, so without effect.
        fixed.Restore(5),
        fill((0, 0, 4, 4)),
    )
    image, omissions = drawn(finish(writer))
    assert not omissions and box(image, RED) == (0, 0, 4, 4)


@pytest.mark.usefixtures("refusing")
def test_drawing_that_is_omitted_leaves_the_rest():
    writer = Writer()
    writer.define(1, TEXTURE)
    writer.add(FillRects(1, ((0, 0, 4, 4),)), fill((8, 0, 4, 4)))
    metafile = finish(writer)
    image, omissions = drawn(metafile)
    assert box(image, RED) == (8, 0, 12, 4)
    ((index, kind, text),) = [(item.record_index, item.function, item.reason) for item in omissions]
    assert (index, kind) == (1, COMMENT)
    assert "FILLRECTS" in text and "Texture brushes" in text
    with pytest.raises(UnsupportedOperation, match="Texture brushes"):
        drawn(metafile, strict=True)


def test_older_files_store_only_whether_to_anti_alias():
    modes = {
        False: fixed.SetAntiAliasMode(anti_alias=False, mode=4),
        True: fixed.SetAntiAliasMode(anti_alias=True, mode=0),
    }
    for smooth, record in modes.items():
        header = Comment(Payload((Header(version=0xDBC01001),)).to_bytes())
        body = Comment(Payload((record, fill((0, 0, 4, 4)))).to_bytes())
        image, omissions = drawn(plain(header, body))
        assert not omissions
        # The corner pixel is covered by a quarter: 8 of 32 samples.
        assert image.getpixel((0, 0)) == ((255, 191, 191) if smooth else RED)


def test_smoothing_is_part_of_the_saved_state():
    writer = Writer()
    smooth = fixed.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X8)
    writer.add(fixed.Save(1), smooth, fill((2, 2, 4, 4)), fixed.Restore(1), fill((10, 2, 4, 4)), smooth)
    writer.add(fixed.Clear(0xFF00FF00))
    writer.add(fill((2, 2, 4, 4)), fixed.Save(1), fixed.SetAntiAliasMode(mode=SmoothingMode.NONE))
    writer.add(fill((10, 2, 4, 4)), fixed.Restore(1))
    image, omissions = drawn(finish(writer))
    assert not omissions
    # Clear fills whole pixels in every mode.
    assert image.getpixel((0, 0)) == (0, 255, 0)
    assert image.getpixel((2, 3)) == (128, 127, 0) and image.getpixel((10, 3)) == RED


@pytest.mark.usefixtures("refusing")
def test_drawing_that_is_not_supported_is_always_reported():
    writer = Writer()
    writer.define(1, TEXTURE)
    writer.define(2, Pen(1.0, TEXTURE))
    writer.define(3, Path.create([(0, 0), (9, 0), (9, 9)], (0, 1, 1)))
    line = Points.floats([(0, 0), (9, 9)])
    writer.add(FillEllipse(1, (0, 0, 4, 4)), DrawLines(line, pen=2), fixed.StrokeFillPath(2, 1, NO_OBJECT, path=3))
    image, omissions = drawn(finish(writer))
    assert [tuple(item.reason.removeprefix("EMF+ ").split(": ")) for item in omissions] == [
        (
            "FILLELLIPSE",
            "Texture brushes with images whose pixels are not known",
        ),
        (
            "DRAWLINES",
            "Texture brushes with images whose pixels are not known",
        ),
        (
            "STROKEFILLPATH",
            "Texture brushes with images whose pixels are not known",
        ),
    ]
    assert set(image.get_flattened_data()) == {WHITE}


@pytest.mark.usefixtures("refusing")
def test_a_record_is_drawn_whole_or_not_at_all():
    """The fill alone would be possible here, but not the stroke."""
    writer = Writer()
    writer.define(0, SolidBrush(0xFFFF0000))
    writer.define(1, Path.create([(0, 0), (9, 0), (9, 9)], (0, 1, 1)))
    writer.define(2, Pen(1.0, TEXTURE))
    writer.add(fixed.StrokeFillPath(2, 0, NO_OBJECT, path=1))
    image, omissions = drawn(finish(writer))
    assert len(omissions) == 1 and set(image.get_flattened_data()) == {WHITE}


def test_comments_draw_nothing():
    writer = Writer()
    writer.add(fill((0, 0, 4, 4)), PrivateComment.create(fill((8, 8, 4, 4)).to_bytes()), fill((4, 0, 4, 4)))
    image, omissions = drawn(finish(writer))
    assert not omissions and box(image, RED) == (0, 0, 8, 4)


@pytest.mark.parametrize("versions", [(0xDBC01002,), (0xDBC01003, 0xDBC01002), (7, 8)])
def test_a_choice_of_formats_ends_all_but_what_gdi_draws(versions):
    """GDI+ also skips the record that begins the section it has chosen."""
    writer = Writer()
    writer.add(fixed.MultiFormatSection(), fixed.MultiFormatEnd(), fill((0, 0, 4, 4)), MultiFormatStart(versions))
    for _ in range(3):
        writer.add(fixed.MultiFormatSection(), fill((4, 0, 4, 4)))
    writer.add(fixed.MultiFormatEnd(), fill((8, 0, 4, 4)))
    writer.get_dc(*square(0, 8))
    writer.add(fill((12, 0, 4, 4)))
    writer.gdi(*square(8, 8))
    image, omissions = drawn(finish(writer))
    assert not omissions
    assert box(image, RED) == (0, 0, 4, 4) and box(image, BLUE) == (0, 8, 4, 12)


def test_a_terminal_clip_holds_for_the_clips_after_it():
    writer = Writer()
    writer.add(fixed.Save(0), fixed.TranslateWorldTransform(5, 5))
    writer.add(SetTSClip(ClipRects.integers([(2, 2, 10, 6)])), fill((-9, -9, 40, 40)))
    writer.add(fixed.ResetClip(), fixed.ResetWorldTransform(), fill((0, 0, 16, 16)))
    writer.add(fixed.SetClipRect((8, 0, 8, 8), combine=0), fill((0, 0, 16, 16), color=GREEN))
    writer.add(fixed.Restore(0), fill((0, 12, 4, 4), color=BLUE))
    image, omissions = drawn(finish(writer))
    assert not omissions
    assert box(image, RED) == (2, 2, 8, 6) and box(image, GREEN) == (8, 2, 10, 6) and box(image, BLUE) == (0, 12, 4, 16)


@pytest.mark.parametrize(
    "record",
    [SetTSClip(ClipRects.integers(())), UnknownRecord(0x403A, 2, bytes(16)), UnknownRecord(0x403A, 0x8001, b"\x80")],
)
def test_a_terminal_clip_without_its_rectangles_leaves_nothing(record):
    writer = Writer()
    writer.add(record, fill((0, 0, 9, 9)), fixed.ResetClip(), fill((0, 0, 9, 9)))
    image, omissions = drawn(finish(writer))
    assert not omissions and set(image.get_flattened_data()) == {WHITE}


def test_a_terminal_matrix_holds_until_the_coordinates_change():
    def graphics(matrix, offset=0):
        return SetTSGraphics(0, 0, 0, 0, (0, 0), 0, 0, offset, matrix, palette=bytes(256))

    writer = Writer()
    writer.add(fixed.TranslateWorldTransform(0, 8), graphics((2, 0, 0, 2, 2, 2), offset=3))
    # The same mode is no change.
    writer.add(fixed.SetPixelOffsetMode(mode=3), fill((0, 0, 2, 2)))
    writer.add(fixed.SetPixelOffsetMode(mode=0), fill((0, 0, 2, 2), color=GREEN))
    writer.add(graphics((1, 0, 0, 1, 12, 0)), fixed.TranslateWorldTransform(4, 0), fill((0, 0, 2, 2), color=BLUE))
    image, omissions = drawn(finish(writer))
    assert not omissions
    assert box(image, RED) == (2, 2, 6, 6) and box(image, GREEN) == (0, 8, 2, 10) and box(image, BLUE) == (4, 8, 6, 10)


def test_terminal_graphics_set_the_rendering_origin():
    def hatched(*records):
        writer = Writer()
        writer.define(0, HatchBrush(4, 0xFFFF0000, 0xFF0000FF))
        writer.add(*records, FillRects(0, ((0, 0, 16, 16),)))
        return drawn(finish(writer))[0].tobytes()

    matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    terminal = hatched(SetTSGraphics(0, 0, 0, 0, (3, 5), 0, 0, 0, matrix))
    assert terminal == hatched(SetTSGraphics(0, 0, 0, 0, (0, 0), 0, 0, 0, matrix), fixed.SetRenderingOrigin(3, 5))
    assert terminal != hatched()


def test_shapes_use_objects_by_slot_and_type():
    writer = Writer()
    writer.define(0, SolidBrush(0xFFFF0000))
    writer.define(DEFAULT_OBJECT, SolidBrush(0xFF00FF00))
    writer.define(1, Pen(2.0, SolidBrush(0xFF0000FF)))
    writer.define(2, SolidBrush(0xFFFF0000))
    writer.add(Object(bytes(8), object_id=2, object_type=ObjectType.BRUSH))  # Refused, which empties the slot.
    writer.add(
        FillRects(0, ((0, 0, 4, 4),)),
        FillRects(1, ((4, 0, 4, 4),)),  # A pen, so the default brush.
        FillRects(2, ((8, 0, 4, 4),)),
        FillRects(NO_OBJECT, ((12, 0, 4, 4),)),
        DrawLines(Points.floats([(0, 10), (8, 10)]), pen=1),
        DrawLines(Points.floats([(0, 14), (8, 14)]), pen=0),  # No default pen, so nothing.
    )
    image, omissions = drawn(finish(writer))
    assert not omissions
    assert box(image, RED) == (0, 0, 4, 4)
    assert box(image, GREEN) == (4, 0, 12, 4)
    assert box(image, BLUE) == (0, 9, 8, 11)


def test_split_objects_and_objects_read_late():
    points = [(index % 2 * 12, index / 10) for index in range(100)]
    whole = Object.create(0, Path.create(points, (0, *(1,) * 99)))
    parts = whole.split(300)
    assert len(parts) > 2
    writer = Writer()
    writer.add(*parts[:-1], fill((14, 14, 1, 1)), parts[-1])
    writer.add(fixed.FillPath(0xFF0000FF, path=0, color_brush=True))
    expected = Writer()
    expected.add(whole, fill((14, 14, 1, 1)), fixed.FillPath(0xFF0000FF, path=0, color_brush=True))
    images = [drawn(finish(each)) for each in (writer, expected)]
    assert not images[0][1] and box(images[0][0], BLUE)
    assert images[0][0].tobytes() == images[1][0].tobytes()


def test_translucent_colours_blend():
    writer = Writer()
    writer.add(fixed.Clear(0xFF0000FF))
    writer.add(FillRects(0x80FF0000, ((0, 0, 4, 4), (2, 0, 4, 4)), color_brush=True))
    image, omissions = drawn(finish(writer))
    assert not omissions
    assert [image.getpixel((x, 0)) for x in (0, 3, 5, 8)] == [(128, 0, 127), (192, 0, 63), (128, 0, 127), BLUE]


def test_shapes_stay_within_the_rectangle_of_the_target():
    writer = Writer()
    writer.add(fixed.Clear(0xFFFF0000), FillEllipse(0xFF0000FF, (-20, -20, 60, 60), color_brush=True))
    for rect in (10, 5, 26, 21), (30, 20, 46, 36), (-8, -8, 8, 8):
        image, omissions = drawn(finish(writer), (40, 30), rect=rect)
        visible = max(rect[0], 0), max(rect[1], 0), min(rect[2], 40), min(rect[3], 30)
        assert not omissions and box(image, BLUE) == visible and box(image, RED) is None
    image, omissions = drawn(finish(writer), (40, 30), rect=(50, 5, 66, 21))
    assert not omissions and set(image.get_flattened_data()) == {WHITE}


def test_generated_points_are_limited_over_the_whole_file():
    writer = Writer()
    for _ in range(4):
        writer.add(FillEllipse(0xFF000000, (0, 0, 12, 12), color_brush=True))
    metafile = finish(writer)
    assert not play(metafile, Graphics(16, 16))
    with pytest.raises(ResourceLimitError):
        play(metafile, Graphics(16, 16, limits=Limits(max_geometry_points=60)))


def test_a_wrong_record_size_ends_the_playback():
    header = Comment(Payload((Header(),)).to_bytes())
    broken = Comment(Payload((fixed.GetDC(), fill((0, 0, 4, 4)))).to_bytes() + bytes(12))
    image, omissions = drawn(plain(header, broken, *square(8, 8)))
    assert box(image, RED) == (0, 0, 4, 4) and box(image, BLUE) is None
    assert [(item.record_index, item.reason) for item in omissions] == [(1, "Invalid EMF+ record size; playback stops")]


def test_a_bad_gdi_record_ends_the_playback_after_it_is_drawn():
    bad = emf.UnknownRecord(int(emf.RecordType.ELLIPSE), bytes(8))
    image, omissions = drawn(plain(*square(0, 0), bad, gdi.Rectangle(8, 8, 12, 12)))
    assert not omissions and box(image, BLUE) == (0, 0, 4, 4)
    # GDI+ reads this one itself, so GDI never finds it.
    bad = emf.UnknownRecord(int(emf.RecordType.RECTANGLE), bytes(8))
    image, _ = drawn(plain(*square(0, 0), bad, gdi.Rectangle(8, 8, 12, 12)))
    assert box(image, BLUE) == (0, 0, 12, 12)


def test_render_and_pillow_select_and_report_the_mode():
    writer = Writer(dual=True)
    writer.add(fill((0, 0, 4, 4)))
    writer.gdi(*square(6, 0))
    data = finish(writer).to_bytes()
    fonts = FontCollection()
    for mode, color in ((None, RED), ("gdi", BLUE), ("gdi+", RED), ("gdi+window", RED)):
        options = {} if mode is None else {"playback": mode}
        image = render(data, (16, 16), fonts=fonts, background=BLACK, **options)
        assert box(image, color) and image.getpixel((15, 15)) == BLACK
        assert image.info["wmf_playback"] == (mode or "gdi+") and "wmf_fallback" not in image.info
        with Image.open(BytesIO(data)) as opened:
            opened.load(size=(16, 16), fonts=fonts, **options)
            assert box(opened, color) and opened.info["wmf_playback"] == (mode or "gdi+")
            with pytest.raises(ValueError, match="already loaded"):
                opened.load(playback="gdi+")
    with pytest.raises(ValueError):
        render(data, (16, 16), playback="gdiplus")


@pytest.mark.usefixtures("refusing")
def test_render_refuses_a_partial_picture():
    writer = Writer(dual=True)
    writer.define(1, TEXTURE)
    writer.add(FillEllipse(1, (0, 0, 4, 4)))
    with pytest.raises(UnsupportedOperation, match="FILLELLIPSE"):
        render(finish(writer).to_bytes(), (16, 16), playback="gdi+")


def test_by_default_files_without_an_emf_plus_header_play_as_gdi_draws_them():
    """GDI+ would place them otherwise, and change some records."""
    for data in (plain(*square(6, 0)).to_bytes(), Recorder().to_bytes()):
        assert render(data, (16, 16), fonts=FontCollection()).info["wmf_playback"] == "gdi"


@pytest.mark.usefixtures("refusing")
def test_a_dual_file_with_something_missing_draws_its_fallback():
    for dual, fonts in ((True, FontCollection()), (False, FontCollection())):
        writer = Writer(dual=dual)
        writer.define(1, TEXTURE)
        writer.add(fill((0, 0, 4, 4)), FillEllipse(1, (0, 0, 4, 4)))
        writer.gdi(*square(6, 0))
        data = finish(writer).to_bytes()
        if not dual:
            # Without a fallback there is nothing else to show.
            with pytest.raises(UnsupportedOperation, match="FILLELLIPSE"):
                render(data, (16, 16), fonts=fonts)
            continue
        image = render(data, (16, 16), fonts=fonts)
        # PlayEnhMetaFile's picture, placed as it places one.
        assert image.tobytes() == render(data, (16, 16), fonts=fonts, playback="gdi").tobytes()
        assert box(image, BLUE) and box(image, RED) is None
        assert image.info["wmf_playback"] == "gdi" and "FILLELLIPSE" in image.info["wmf_fallback"]
        with Image.open(BytesIO(data)) as opened:
            opened.load(size=(16, 16), fonts=fonts)
            assert opened.tobytes() == image.tobytes() and opened.info["wmf_fallback"] == image.info["wmf_fallback"]
        # Asked for, GDI+ still refuses.
        with pytest.raises(UnsupportedOperation):
            render(data, (16, 16), fonts=fonts, playback="gdi+")


@pytest.mark.usefixtures("refusing")
def test_gdi_notes_a_fallback_without_gdi_records():
    """GDI draws nothing of a dual file that has only EMF+, which is not refused."""
    fonts = FontCollection()
    for drawing, warned in ((False, True), (True, False)):
        writer = Writer(dual=True)
        writer.define(1, TEXTURE)
        writer.add(fill((0, 0, 4, 4)), FillEllipse(1, (0, 0, 4, 4)))
        if drawing:
            writer.gdi(*square(6, 0))
        data = finish(writer).to_bytes()
        image = render(data, (16, 16), fonts=fonts)
        assert image.info["wmf_playback"] == "gdi" and "FILLELLIPSE" in image.info["wmf_fallback"]
        asked = render(data, (16, 16), fonts=fonts, playback="gdi")
        for drawn in (image, asked):
            assert ("GDI records" in drawn.info.get("wmf_warning", "")) == warned
        with Image.open(BytesIO(data)) as opened:
            opened.load(size=(16, 16), fonts=fonts)
            assert opened.info.get("wmf_warning") == image.info.get("wmf_warning")
    writer = Writer(dual=True)
    writer.add(fill((0, 0, 4, 4)))
    assert "wmf_warning" not in render(finish(writer).to_bytes(), (16, 16), fonts=fonts).info


def test_a_fallback_lists_only_its_own_font_substitutions(monkeypatch):
    def missing(metafile, graphics, **options):
        graphics.fonts.substitutions.append("a substitution in the picture that is not shown")
        raise UnsupportedOperation("Record 1: missing")

    monkeypatch.setattr("pillow_wmf.emfplus.player.play", missing)
    writer = Writer(dual=True)
    writer.add(fill((0, 0, 4, 4)))
    writer.gdi(*square(6, 0))
    image = render(finish(writer).to_bytes(), (16, 16), fonts=SystemFontCollection())
    assert image.info["wmf_fallback"] == "Record 1: missing" and image.info["wmf_font_substitutions"] == ()


def test_every_drawing_record_is_in_the_table():
    assert set(DRAWINGS) == {RECORD_CLASSES[kind] for kind in DRAWING | {RecordType.STROKEFILLPATH}}
    for record, shape in SHAPES.items():
        names = {field.name for field in fields(record)}
        objects = {shape.names[0]} if shape.names else set()
        assert (shape.fill is not None, shape.stroke is not None) == ("brush" in names, "pen" in names)
        assert names & {"path", "region"} == objects


@pytest.mark.parametrize("smooth", (False, True))
def test_painting_the_picture_again_and_again_is_limited(smooth):
    writer = Writer()
    mode = SmoothingMode.ANTI_ALIAS_8X8 if smooth else SmoothingMode.NONE
    writer.add(fixed.SetAntiAliasMode(anti_alias=smooth, mode=mode))
    writer.add(*[fill((-1, -1, 20, 20))] * 5)
    graphics = Graphics(16, 16, limits=Limits(max_painted_pixels=4 * 16 * 18))
    with pytest.raises(ResourceLimitError, match="Painted pixel limit"):
        play(finish(writer), graphics)


def test_placement_comes_from_three_corners():
    def matrix(frame, rect=(0, 0, 128, 128)):
        picture = emf.Metafile.build(
            (), bounds=(0, 0, 9, 9), frame=frame, device=ReferenceDevice((1280, 1024), (320, 256))
        )
        return emf_plus_transform(picture.header, rect)

    unit = matrix((0, 0, 3175, 3175))
    assert (unit.m11, unit.m12, unit.m21, unit.m22) == (1 - 2.0**-23, 0, 0, 1 - 2.0**-23)
    assert unit.dx == unit.dy == 2.0**-17 - 2.0**-41
    # The other axis takes part in the rounding.
    assert matrix((0, 0, 3175, 1250)).m11 == 1 - 3 * 2.0**-24
    placed = matrix((200, -100, 2575, 2275), (10, 20, 138, 148))
    (left, top), (right, bottom) = placed.transform(((8.0, -4.0), (103.0, 91.0)))
    assert (left, top, right, bottom) == pytest.approx((10, 20, 137, 147), abs=1e-4)
    # A picture one pixel wide keeps its whole size.
    assert matrix((0, 0, 3175, 3175), (0, 0, 1, 128)).m11 == pytest.approx(1 / 128)
