"""Which records GDI+ plays, where, and what is reported as missing."""

import math
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf import FontCollection, FontFace, PlaybackError, Recorder, UnsupportedOperation, emf, render
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emf.text import ExtTextOutW
from pillow_wmf.emf.variable import Comment, ExtCreateFontIndirectW
from pillow_wmf.emfplus import Graphics, Payload, Writer, fixed, play
from pillow_wmf.emfplus.constants import CompositingMode, PixelOffsetMode, SmoothingMode, UnitType
from pillow_wmf.emfplus.drawing import FillEllipse, FillRects
from pillow_wmf.emfplus.graphics import UNTOUCHED
from pillow_wmf.emfplus.system import Header, MultiFormatStart
from pillow_wmf.mapping import ReferenceDevice

DEVICE = ReferenceDevice((1280, 1024), (320, 256))  # Four pixels, or 25 frame units each, to the millimetre.
WHITE, RED, GREEN, BLUE, BLACK = (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255), (0, 0, 0)
YELLOW = (255, 224, 0)
FONT = Path(__file__).resolve().parents[2] / "fonts/layout.ttf"
NULL_PEN = gdi.SelectObject(0x80000008)
COMMENT = emf.RecordType.COMMENT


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
    font = emf.LogFont(height=-13, weight=400, quality=4, face_name=face)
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


def test_pictures_one_pixel_wide_draw_nothing():
    """GDI gets an empty rectangle then, and fails before the first record of either kind."""
    writer = Writer()
    writer.add(fill((0, 0, 16, 16)))
    writer.get_dc(*square(0, 0))
    image, omissions = drawn(finish(writer), (1, 16))
    assert not omissions and set(image.get_flattened_data()) == {WHITE}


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


@pytest.mark.parametrize(
    "change,reason",
    [
        (fixed.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X4), "anti-aliasing"),
        (fixed.SetPixelOffsetMode(mode=PixelOffsetMode.HALF), "transforms"),
        (fixed.TranslateWorldTransform(1.0, 0.0), "transforms"),
        (fixed.SetPageTransform(1.0, unit=UnitType.INCH), "page units"),
        (fixed.SetPageTransform(2.0, unit=UnitType.PIXEL), "page units"),
        (fixed.SetClipRect((0.0, 0.0, 1.0, 1.0), combine=0), "clipping"),
        (fixed.SetCompositingMode(mode=CompositingMode.SOURCE_COPY), "compositing"),
        (fixed.BeginContainerNoParams(1), "transforms"),
    ],
)
def test_fills_in_other_states_are_omitted(change, reason):
    writer = Writer()
    writer.add(change, fill((0, 0, 4, 4)))
    metafile = finish(writer)
    image, omissions = drawn(metafile)
    assert box(image, RED) is None
    ((index, kind, text),) = [(item.record_index, item.function, item.reason) for item in omissions]
    assert (index, kind) == (1, COMMENT)
    assert "FILLRECTS" in text and reason in text
    with pytest.raises(UnsupportedOperation, match=reason):
        drawn(metafile, strict=True)


def test_older_files_store_only_whether_to_anti_alias():
    modes = {
        False: fixed.SetAntiAliasMode(anti_alias=False, mode=4),
        True: fixed.SetAntiAliasMode(anti_alias=True, mode=0),
    }
    for smooth, record in modes.items():
        header = Comment(Payload((Header(version=0xDBC01001),)).to_bytes())
        body = Comment(Payload((record, fill((0, 0, 4, 4)))).to_bytes())
        _, omissions = drawn(plain(header, body))
        assert bool(omissions) == smooth


def test_drawing_that_is_not_supported_is_always_reported():
    writer = Writer()
    writer.add(
        FillEllipse(0xFF000000, (0, 0, 4, 4), color_brush=True),
        FillRects(0, ((0, 0, 4, 4),)),
        FillRects(0x80FF0000, ((0, 0, 4, 4),), color_brush=True),
        MultiFormatStart((0xDBC01002,)),
        fixed.Clear(0xFF00FF00),
    )
    image, omissions = drawn(finish(writer))
    assert [item.reason.split(":")[0] for item in omissions] == [
        "EMF+ FILLELLIPSE",
        "EMF+ FILLRECTS",
        "EMF+ FILLRECTS",
        "EMF+ MULTIFORMATSTART",
        "EMF+ CLEAR",
    ]
    assert set(image.get_flattened_data()) == {WHITE}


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


def test_saved_states_are_limited():
    writer = Writer()
    writer.add(*(fixed.Save(index) for index in range(3)))
    metafile = finish(writer)
    with pytest.raises(PlaybackError, match="limit"):
        play(metafile, Graphics(4, 4), limits=replace(emf.file.Limits(), max_saved_states=2))


def test_render_and_pillow_select_and_report_the_mode():
    writer = Writer(dual=True)
    writer.add(fill((0, 0, 4, 4)))
    writer.gdi(*square(6, 0))
    data = finish(writer).to_bytes()
    fonts = FontCollection()
    for mode, color in ((None, BLUE), ("gdi", BLUE), ("gdi+", RED)):
        options = {} if mode is None else {"playback": mode}
        image = render(data, (16, 16), fonts=fonts, background=BLACK, **options)
        assert box(image, color) and image.getpixel((15, 15)) == BLACK
        assert image.info["wmf_playback"] == (mode or "gdi")
        with Image.open(BytesIO(data)) as opened:
            opened.load(size=(16, 16), fonts=fonts, **options)
            assert box(opened, color) and opened.info["wmf_playback"] == (mode or "gdi")
            with pytest.raises(ValueError, match="already loaded"):
                opened.load(playback="gdi+")
    with pytest.raises(ValueError):
        render(data, (16, 16), playback="gdiplus")
    with pytest.raises(UnsupportedOperation, match="WMF"):
        render(Recorder().to_bytes(), (16, 16), playback="gdi+")
    with Image.open(BytesIO(Recorder().to_bytes())) as opened, pytest.raises(OSError, match="WMF files"):
        opened.load(playback="gdi+")


def test_render_refuses_a_partial_picture():
    writer = Writer(dual=True)
    writer.add(FillEllipse(0xFF000000, (0, 0, 4, 4), color_brush=True))
    with pytest.raises(UnsupportedOperation, match="FILLELLIPSE"):
        render(finish(writer).to_bytes(), (16, 16), playback="gdi+")
