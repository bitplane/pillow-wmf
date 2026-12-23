"""Compositing modes, qualities and the alpha of the bitmap."""

import pytest
from PIL import Image

from pillow_wmf import play, render
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import Graphics, Writer, fixed
from pillow_wmf.emfplus.antialias import EIGHT_BY_EIGHT, EIGHT_BY_FOUR
from pillow_wmf.emfplus.blending import covered, premultiplied
from pillow_wmf.emfplus.compositing import SOURCE_COPY, SOURCE_OVER, Compositing, gamma_over
from pillow_wmf.emfplus.constants import CompositingMode, CompositingQuality, SmoothingMode
from pillow_wmf.emfplus.drawing import FillRects
from pillow_wmf.emfplus.inks import SolidInk
from pillow_wmf.mapping import ReferenceDevice

GAMMA = Compositing(gamma=True)
WAYS = SOURCE_OVER, GAMMA, SOURCE_COPY
COPY = fixed.SetCompositingMode(mode=CompositingMode.SOURCE_COPY)
OVER = fixed.SetCompositingMode(mode=CompositingMode.SOURCE_OVER)
CORRECTED = fixed.SetCompositingQuality(quality=CompositingQuality.GAMMA_CORRECTED)
SMOOTH = fixed.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X4)
SIZE = 8


def pixel(color):
    """A colour 0xAARRGGBB as a premultiplied pixel."""
    alpha, red, green, blue = premultiplied(color)
    return bytes((blue, green, red, alpha))


def straight(color):
    return color.to_bytes(4, "little")


def square(color, left=0, top=0, size=SIZE):
    return FillRects(color, ((left, top, size, size),), color_brush=True)


def finish(*records, writer=None):
    writer = writer or Writer()
    writer.add(*records)
    far = SIZE - 1
    device = ReferenceDevice((1280, 1024), (320, 256))
    return writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, far * 25, far * 25), device=device)


def drawn(*records):
    graphics = Graphics(SIZE, SIZE)
    assert not play(finish(*records), graphics)
    return graphics


def color_at(graphics, x=4, y=4):
    alpha = 255 if graphics.alpha is None else graphics.alpha.getpixel((x, y))
    red, green, blue = graphics.image.getpixel((x, y))
    return alpha << 24 | red << 16 | green << 8 | blue


# Single pixels


def test_gamma_correction_blends_light():
    half = pixel(0x80FF0000)
    assert SOURCE_OVER.combined(half, straight(0xFFFFFFFF)) == straight(0xFFFF7F7F)
    assert GAMMA.combined(half, straight(0xFFFFFFFF)) == straight(0xFFFFBBBB)
    # Black takes away less than half of the light that white has.
    assert GAMMA.combined(pixel(0x80000000), straight(0xFFFFFFFF)) == straight(0xFFBBBBBB)


def test_opaque_pixels_stay_opaque_and_keep_their_colours():
    for level in range(256):
        under = straight(0xFF000000 | level << 16 | (255 - level) << 8 | level * 7 % 256)
        for way in SOURCE_OVER, GAMMA:
            assert way.combined(bytes(4), under) == under
            assert way.combined(under, straight(0xFF123456)) == under
            assert way.combined(pixel(level << 24 | 0x40A0F0), under)[3] == 255


def test_nothing_drawn_over_translucent_pixels_can_change_them():
    """GDI+ multiplies by the alpha and divides by it again."""
    under = straight(0x05FF8030)
    assert SOURCE_OVER.combined(bytes(4), under) == straight(0x05FF9933)
    assert GAMMA.combined(bytes(4), straight(0x80FF8030))[3] == 0x7F
    for way in SOURCE_OVER, GAMMA:
        assert way.combined(bytes(4), straight(0x00FF8030)) == bytes(4)


def test_copies_keep_what_the_alpha_leaves_of_a_colour():
    for color, stored in (0x80FF4020, 0x80FF3F1F), (0x01FF4020, 0x01FF0000), (0x00FF4020, 0), (0xFF123456, 0xFF123456):
        assert SOURCE_COPY.combined(pixel(color), straight(0xFF00FF00)) == straight(stored)


def test_modes_and_qualities():
    for quality in (0, 1, 4, 5, 255):
        assert Compositing.of(0, quality) == Compositing.of(2, quality) == SOURCE_OVER
    for quality in (2, 3):
        assert Compositing.of(0, quality) == Compositing.of(200, quality) == GAMMA
        assert Compositing.of(1, quality).combined(b"\1\2\3\4", bytes(4)) == SOURCE_COPY.combined(b"\1\2\3\4", bytes(4))


# Runs of them


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("opacity", (None, 90))
def test_every_run_is_painted_pixel_by_pixel(way, opacity):
    """Long runs, short ones and the first that make the bitmap translucent take different ways."""
    for color in 0xFF3050F0, 0x8030F050, 0x00FFFFFF:
        graphics = Graphics(40, 4)
        for x in range(40):
            graphics.image.putpixel((x, 1), (6 * x, 255 - 6 * x, 37 * x % 256))
        if opacity:
            graphics.alpha = Image.new("L", (40, 4), opacity)
        spans = [(1, 0, 3, 7), (1, 3, 25, 32), (1, 25, 30, 32), (2, 0, 40, 16)]
        expected = {}
        for y, start, end, samples in spans:
            alpha, red, green, blue = covered(premultiplied(color), samples, EIGHT_BY_FOUR)
            for x in range(start, end):
                under = (*reversed(graphics.image.getpixel((x, y))), opacity or 255)
                expected[x, y] = way.combined(bytes((blue, green, red, alpha)), bytes(under))
        graphics.paint(spans, SolidInk(color), EIGHT_BY_FOUR, way)
        for (x, y), value in expected.items():
            assert color_at(graphics, x, y) == int.from_bytes(value, "little")


def test_opaque_drawing_keeps_the_bitmap_opaque():
    for records in ((square(0x80FF0000),), (CORRECTED, SMOOTH, square(0x80FF0000)), (COPY, square(0xFFFF0000))):
        assert drawn(*records).alpha is None


# Whole pictures


def test_translucent_copies_and_clears():
    for records in (fixed.Clear(0x80FF0000),), (COPY, square(0x80FF0000)):
        assert color_at(drawn(*records)) == 0x80FF0000
    assert color_at(drawn(fixed.Clear(0x00FF0000))) == 0
    # Quality and transform make no difference to either.
    turned = fixed.ScaleWorldTransform(0.1, 0.1)
    assert color_at(drawn(CORRECTED, turned, fixed.Clear(0x80FF0000))) == 0x80FF0000
    # A clear ignores the mode, and one in an opaque colour makes its pixels opaque again.
    assert color_at(drawn(fixed.Clear(0x80FF0000), OVER, fixed.Clear(0xFF00FF00))) == 0xFF00FF00


def test_copies_store_partly_covered_pixels():
    graphics = drawn(SMOOTH, COPY, square(0xFFFF0000, 2, 2, 4))
    assert color_at(graphics, 4, 4) == 0xFFFF0000
    assert color_at(graphics, 2, 4) == 0x80FF0000  # Half of its samples are covered.
    assert color_at(graphics, 2, 2) == 0x40FF0000
    assert color_at(graphics, 1, 1) == 0xFFFFFFFF


def test_gamma_correction_also_shows_at_smooth_edges_of_opaque_shapes():
    plain, corrected = (drawn(*quality, SMOOTH, square(0xFF000000, 2, 2, 4)) for quality in ((), (CORRECTED,)))
    assert color_at(plain, 2, 4) == 0xFF7F7F7F and color_at(corrected, 2, 4) == 0xFFBBBBBB
    assert color_at(plain, 4, 4) == color_at(corrected, 4, 4) == 0xFF000000


def test_compositing_is_part_of_the_saved_state():
    half = square(0x80FF0000)
    for records, color in (
        ((COPY, fixed.Save(0), OVER, fixed.Restore(0), half), 0x80FF0000),
        ((fixed.Save(0), COPY, CORRECTED, fixed.Restore(0), half), 0xFFFF7F7F),
        ((COPY, CORRECTED, fixed.BeginContainerNoParams(0), half), 0xFFFF7F7F),
    ):
        assert color_at(drawn(*records)) == color


def test_gdi_draws_opaque_pixels():
    writer = Writer()
    writer.add(fixed.Clear(0x400000FF))
    writer.get_dc(gdi.CreateBrushIndirect(1, 0, 0x0000FF, 0), gdi.SelectObject(1), gdi.Rectangle(2, 2, 7, 7))
    graphics = Graphics(SIZE, SIZE)
    assert not play(finish(writer=writer), graphics)
    assert color_at(graphics, 4, 4) == 0xFFFF0000 and color_at(graphics, 0, 0) == 0x400000FF


def test_render_tells_the_opacity():
    data = finish(fixed.SetClipRect((0.0, 0.0, 4.0, 8.0), combine=0), fixed.Clear(0x80FF0000)).to_bytes()
    image = render(data, (SIZE, SIZE), playback="gdi+")
    assert image.mode == "RGB" and image.info["wmf_alpha"].getcolors() == [(32, 128), (32, 255)]
    assert "wmf_alpha" not in render(finish(square(0x80FF0000)).to_bytes(), (SIZE, SIZE), playback="gdi+").info


def test_a_comparison_cannot_overlook_alpha(tmp_path):
    from reference_compare import compare_reference

    source, reference = tmp_path / "emfplus-clear.emf", tmp_path / "emfplus-clear.png"
    source.write_bytes(finish(fixed.Clear(0x80FF0000)).to_bytes())
    for color, different in ((255, 0, 0, 128), 0), ((255, 0, 0, 127), 64), ((255, 0, 0), 64):
        Image.new("RGBA" if len(color) == 4 else "RGB", (SIZE, SIZE), color).save(reference)
        assert compare_reference(source, reference).differing_pixels == different


def test_coverage_is_rounded_before_the_division():
    """An eighth of a translucent colour has few levels left, which the division spreads again."""
    alpha, red, green, blue = covered(premultiplied(0x20C08040), 8, EIGHT_BY_EIGHT)
    assert (alpha, red, green, blue) == (4, 3, 2, 1)
    assert SOURCE_COPY.combined(bytes((blue, green, red, alpha)), bytes(4)) == bytes((63, 127, 191, 4))
    assert gamma_over(bytes((blue, green, red, alpha)), bytes(4))[3] == 4 - 1
