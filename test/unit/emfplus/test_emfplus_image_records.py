"""Image records in playback: which objects and state they use, what is missing, and what they may cost."""

from dataclasses import replace

import pytest

from pillow_wmf import Limits, UnsupportedOperation
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emfplus import Graphics, Points, Writer, fixed, image_records, play
from pillow_wmf.emfplus.constants import (
    CompositingMode,
    CompositingQuality,
    InterpolationMode,
    PixelFormat,
    PixelOffsetMode,
    SmoothingMode,
    UnitType,
    WrapMode,
)
from pillow_wmf.emfplus.drawing import DrawImage, DrawImagePoints, FillRects
from pillow_wmf.emfplus.effects import Blur
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.objects import ImageAttributes
from pillow_wmf.emfplus.system import SerializableObject, SetTSGraphics
from pillow_wmf.emfplus.validation import DEFAULT_OBJECT, NO_OBJECT
from pillow_wmf.mapping import ReferenceDevice

DEVICE = ReferenceDevice((1280, 1024), (320, 256))
WHITE, RED, GREEN, BLUE = (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255)


def bitmap(*colors, width=2, pixel_format=PixelFormat.ARGB_32BPP):
    data = b"".join(color.to_bytes(4, "little") for color in colors)
    return Bitmap.create(width, len(colors) // width, pixel_format, data)


SQUARE = bitmap(0xFFFF0000, 0xFF00FF00, 0xFF0000FF, 0x80000000)


def draw(image=0, rect=(2.0, 3.0, 2.0, 2.0), source=(0.0, 0.0, 2.0, 2.0), attributes=NO_OBJECT, unit=UnitType.PIXEL):
    return DrawImage(attributes, unit, source, rect, image=image)


def draw_points(*points, effect=False):
    return DrawImagePoints(
        NO_OBJECT, UnitType.PIXEL, (0.0, 0.0, 2.0, 2.0), Points.floats(points), image=0, effect=effect
    )


def drawn(writer, **options):
    metafile = writer.metafile(bounds=(0, 0, 15, 15), frame=(0, 0, 375, 375), device=DEVICE)
    graphics = Graphics(16, 16, **options)
    return graphics, play(metafile, graphics)


def picture(*records, image=SQUARE, **options):
    """What records draw with ``SQUARE`` in slot 0."""
    writer = Writer()
    writer.define(0, image)
    writer.add(*records)
    return drawn(writer, **options)


def painted(graphics):
    image = graphics.image
    return {(x, y): image.getpixel((x, y)) for y in range(16) for x in range(16) if image.getpixel((x, y)) != WHITE}


def test_an_image_blends_over_the_picture():
    graphics, omissions = picture(draw())
    assert not omissions and graphics.alpha is None
    assert painted(graphics) == {(2, 3): RED, (3, 3): GREEN, (2, 4): BLUE, (3, 4): (127, 127, 127)}


def test_points_place_the_corners():
    upright, _ = picture(draw_points((2.0, 3.0), (4.0, 3.0), (2.0, 5.0)))
    assert painted(upright) == painted(picture(draw())[0])
    nearest = fixed.SetInterpolationMode(mode=InterpolationMode.NEAREST_NEIGHBOR)
    turned, omissions = picture(nearest, draw_points((14.0, 2.0), (14.0, 14.0), (2.0, 2.0)))
    assert not omissions
    corners = [turned.image.getpixel(at) for at in ((12, 3), (12, 8), (8, 3), (8, 8))]
    assert corners == [RED, GREEN, BLUE, (127, 127, 127)]


def test_the_interpolation_mode_is_state():
    wide = draw(rect=(0.0, 0.0, 16.0, 16.0))
    nearest, _ = picture(fixed.SetInterpolationMode(mode=InterpolationMode.NEAREST_NEIGHBOR), wide)
    assert set(painted(nearest).values()) == {RED, GREEN, BLUE, (127, 127, 127)}
    initial, _ = picture(wide)
    bilinear, _ = picture(fixed.SetInterpolationMode(mode=InterpolationMode.BILINEAR), wide)
    assert initial.image.tobytes() == bilinear.image.tobytes() != nearest.image.tobytes()
    restored, _ = picture(
        fixed.Save(5), fixed.SetInterpolationMode(mode=InterpolationMode.NEAREST_NEIGHBOR), fixed.Restore(5), wide
    )
    assert restored.image.tobytes() == initial.image.tobytes()


def test_terminal_graphics_set_the_interpolation_too():
    wide, nearest = draw(rect=(0.0, 0.0, 16.0, 16.0)), InterpolationMode.NEAREST_NEIGHBOR
    expected = picture(fixed.SetInterpolationMode(mode=nearest), wide)[0].image.tobytes()
    terminal = SetTSGraphics(0, 0, 0, 0, (0, 0), 4, nearest, 0, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    graphics, omissions = picture(terminal, wide)
    assert not omissions and graphics.image.tobytes() == expected != picture(wide)[0].image.tobytes()


def test_attributes_come_from_their_object():
    writer = Writer()
    writer.define(0, SQUARE)
    writer.define(1, ImageAttributes(WrapMode.CLAMP, 0xFF00FF00))
    record = draw(attributes=1, source=(0.0, 0.0, 4.0, 2.0), rect=(0.0, 0.0, 4.0, 2.0))
    writer.add(record, replace(record, attributes=0, rect=(0.0, 4.0, 4.0, 2.0)))  # Slot 0 has no attributes.
    graphics, omissions = drawn(writer)
    found = painted(graphics)
    assert not omissions and found[3, 0] == GREEN and (3, 4) not in found


def test_records_without_an_image_have_no_effect():
    for record in (draw(image=7), draw(image=1)):
        writer = Writer()
        writer.define(1, ImageAttributes(WrapMode.CLAMP))
        writer.add(record)
        graphics, omissions = drawn(writer)
        assert not omissions and not painted(graphics)


def test_the_default_image_stands_in():
    writer = Writer()
    writer.define(DEFAULT_OBJECT, SQUARE)
    writer.add(draw(image=9))
    graphics, omissions = drawn(writer)
    assert not omissions and len(painted(graphics)) == 4


def test_unreadable_images_draw_nothing():
    grey = bitmap(0, 0, 0, 0, pixel_format=PixelFormat.GRAYSCALE_16BPP)
    graphics, omissions = picture(draw(), image=grey)
    assert not omissions and not painted(graphics)


def copied(*records, image=SQUARE):
    return picture(fixed.SetCompositingMode(mode=CompositingMode.SOURCE_COPY), *records, image=image)


def test_source_copy_stores_the_opacity():
    graphics, omissions = copied(draw())
    assert not omissions
    assert [graphics.alpha.getpixel(at) for at in ((2, 3), (3, 4), (0, 0))] == [255, 128, 255]
    assert graphics.image.getpixel((3, 4)) == (0, 0, 0)


def test_source_copy_also_stores_what_lies_beside_the_image():
    """The source rectangle is larger than the image, which is transparent there."""
    record = draw(source=(0.0, 0.0, 4.0, 2.0), rect=(0.0, 0.0, 4.0, 2.0))
    graphics, _ = copied(record)
    assert [graphics.alpha.getpixel((x, 0)) for x in range(5)] == [255, 255, 0, 0, 255]
    graphics, _ = picture(record)
    assert graphics.alpha is None and (2, 0) not in painted(graphics)


def test_gamma_correction_lightens_a_blend():
    quality = fixed.SetCompositingQuality(quality=CompositingQuality.GAMMA_CORRECTED)
    gamma, omissions = picture(quality, draw())
    assert not omissions and painted(gamma)[3, 4] == (187, 187, 187)
    assert painted(gamma)[2, 3] == RED
    # The samples are the same, and only what they are blended with differs.
    opaque = bitmap(0xFFFF0000, 0xFF00FF00, 0xFF0000FF, 0xFF000000)
    wide = draw(rect=(0.0, 0.0, 13.0, 11.0), source=(0.0, 0.0, 1.0, 1.0))
    images = [picture(*records, wide, image=opaque)[0].image.tobytes() for records in ((), (quality,))]
    assert images[0] == images[1]


def test_transparent_pixels_round_translucent_ones_below_them():
    """GDI+ multiplies and divides by their alpha even so. What gamma correction has left then changes."""
    before = (
        fixed.Clear(0x1A28324B),
        fixed.SetCompositingQuality(quality=CompositingQuality.GAMMA_CORRECTED),
        *(FillRects(0x09102030 * n, ((float(n), 0.0, 1.0, 16.0),), color_brush=True) for n in range(1, 16)),
        fixed.SetCompositingQuality(quality=CompositingQuality.DEFAULT),
    )
    under, _ = picture(*before)
    wide = draw(rect=(0.0, 0.0, 16.0, 16.0))
    graphics, _ = picture(*before, wide, image=bitmap(0, 0, 0, 0))
    row = (0, 4, 16, 5)
    assert graphics.image.crop(row).tobytes() != under.image.crop(row).tobytes()
    assert graphics.alpha.crop(row).tobytes() == under.alpha.crop(row).tobytes()


def test_images_follow_the_coordinates():
    wide = draw(rect=(2.0, 4.0, 8.0, 6.0))
    expected = picture(wide)[0].image.tobytes()
    half = draw(rect=(1.0, 2.0, 4.0, 3.0))
    for records in (
        (fixed.SetWorldTransform((2.0, 0.0, 0.0, 2.0, 0.0, 0.0)), half),
        (fixed.SetPageTransform(unit=UnitType.PIXEL, scale=2.0), half),
        (fixed.BeginContainer((0.0, 0.0, 2.0, 2.0), (0.0, 0.0, 1.0, 1.0), 3, unit=UnitType.PIXEL), half),
    ):
        graphics, omissions = picture(*records)
        assert not omissions and graphics.image.tobytes() == expected


def test_images_are_clipped():
    wide = draw(rect=(0.0, 0.0, 16.0, 16.0))
    whole = painted(picture(wide)[0])
    ragged = (
        fixed.SetClipRect((2.0, 1.0, 9.0, 8.0), combine=0),
        fixed.SetClipRect((5.0, 3.0, 2.0, 3.0), combine=4),  # A hole.
        wide,
    )
    graphics, omissions = picture(*ragged)
    found = painted(graphics)
    inside = {(x, y) for y in range(1, 9) for x in range(2, 11) if not (5 <= x < 7 and 3 <= y < 6)}
    assert not omissions and set(found) == inside & set(whole)
    graphics, omissions = picture(fixed.SetClipRect((2.0, 2.0, 0.0, 5.0), combine=0), wide)
    assert not omissions and not painted(graphics)


def test_the_pixel_offset_counts_once():
    """The mode moves the source as well, but a container keeps the movement of the drawing alone."""
    half = fixed.SetPixelOffsetMode(mode=PixelOffsetMode.HALF)
    wide = draw(rect=(2.0, 4.0, 8.0, 6.0))
    moved, _ = picture(fixed.TranslateWorldTransform(-0.5, -0.5), wide)
    contained, omissions = picture(half, fixed.BeginContainerNoParams(1), wide)
    assert not omissions and contained.image.tobytes() == moved.image.tobytes()
    assert picture(half, wide)[0].image.tobytes() != moved.image.tobytes()
    again, _ = picture(half, fixed.BeginContainerNoParams(1), fixed.EndContainer(1), wide)
    assert again.image.tobytes() == picture(half, wide)[0].image.tobytes()


def test_a_container_resets_the_interpolation():
    nearest = fixed.SetInterpolationMode(mode=InterpolationMode.NEAREST_NEIGHBOR)
    wide = draw(rect=(0.0, 0.0, 16.0, 16.0))
    plain = picture(wide)[0].image.tobytes()
    assert picture(nearest, fixed.BeginContainerNoParams(1), wide)[0].image.tobytes() == plain
    back, _ = picture(nearest, fixed.BeginContainerNoParams(1), fixed.EndContainer(1), wide)
    assert back.image.tobytes() == picture(nearest, wide)[0].image.tobytes() != plain


def test_smoothing_does_not_matter_to_images():
    graphics, omissions = picture(fixed.SetAntiAliasMode(mode=SmoothingMode.ANTI_ALIAS_8X8, anti_alias=True), draw())
    assert not omissions and len(painted(graphics)) == 4


def test_files_of_unknown_formats_are_not_drawn():
    graphics, omissions = picture(draw(), image=Bitmap.from_file(b"\xd7\xcd no image that is known"))
    assert not painted(graphics) and not omissions


def test_an_effect_waits_for_the_next_points():
    points = (2.0, 2.0), (4.0, 2.0), (2.0, 4.0)
    effect = SerializableObject.create(Blur(3.0, False))
    shown = []
    for records in (
        (draw(rect=(20.0, 2.0, 2.0, 2.0)), draw_points(*points, effect=True)),
        (draw_points(*points, effect=True), draw_points(*points, effect=True)),  # The second finds none left.
        (draw_points(*points), draw_points(*points, effect=True)),
    ):
        graphics, omissions = picture(effect, *records)
        assert not omissions
        shown.append(painted(graphics))
    assert shown[0] != shown[2] and shown[1] != shown[0]


def test_colors_above_their_alpha_can_make_the_bitmap_translucent():
    """The sum of the red channel carries into the alpha, as in GDI+."""
    image = bitmap(*(0x80FF0000,) * 4, pixel_format=PixelFormat.PARGB_32BPP)
    graphics, omissions = picture(draw(), image=image)
    assert not omissions and graphics.alpha.getpixel((2, 3)) == 0 and graphics.alpha.getpixel((0, 0)) == 255
    over = FillRects(0xFF00FF00, ((2.0, 3.0, 2.0, 2.0),), color_brush=True)
    graphics, _ = picture(draw(), over, image=image)
    assert graphics.alpha.getextrema() == (255, 255) and painted(graphics)[2, 3] == GREEN
    graphics, _ = picture(draw(), replace(over, brush=0x8000FF00), image=image)
    assert graphics.alpha.getpixel((2, 3)) == 128


def test_images_are_decoded_once(monkeypatch):
    decoded = []
    load = image_records.load_image
    monkeypatch.setattr(image_records, "load_image", lambda *args: decoded.append(args[0]) or load(*args))
    other = bitmap(*(0xFF00FF00,) * 4)
    writer = Writer()
    writer.define(0, SQUARE)
    writer.define(1, other)
    writer.add(draw(), draw(image=1), draw())
    drawn(writer)
    assert decoded == [SQUARE, other]
    decoded.clear()
    drawn(writer, limits=Limits(max_bitmap_pixels=7))  # Room for one of them at a time.
    assert decoded == [SQUARE, other, SQUARE]


def test_work_is_limited():
    wide = draw(rect=(0.0, 0.0, 16.0, 16.0))
    with pytest.raises(ResourceLimitError, match="Painted"):
        picture(*(wide,) * 5, limits=Limits(max_painted_pixels=16 * 16 * 4))
    with pytest.raises(ResourceLimitError, match="Bitmap work|Work limit"):
        picture(*(wide,) * 200, limits=Limits(max_bitmap_pixels=64))
    with pytest.raises(ResourceLimitError):
        picture(draw(), limits=Limits(max_bitmap_pixels=3))


def test_strict_playback_raises(monkeypatch):
    def refuse(*_):
        raise UnsupportedOperation("an image file whose pixels are not known")

    monkeypatch.setattr(image_records, "load_image", refuse)
    writer = Writer()
    writer.define(0, Bitmap.from_file(b"BM" + bytes(66)))
    writer.add(draw())
    metafile = writer.metafile(bounds=(0, 0, 15, 15), frame=(0, 0, 375, 375), device=DEVICE)
    with pytest.raises(UnsupportedOperation, match="not known"):
        play(metafile, Graphics(16, 16), strict=True)
