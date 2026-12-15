"""Hatches, and how the pixels of any brush reach the picture."""

import random
from dataclasses import replace

import pytest
from PIL import Image, ImageChops

from pillow_wmf.emfplus import Graphics, Points, Writer, fixed, play
from pillow_wmf.emfplus.antialias import EIGHT_BY_FOUR, coverage
from pillow_wmf.emfplus.blending import blend_run
from pillow_wmf.emfplus.brushes import (
    BlendColors,
    HatchBrush,
    LinearGradientBrush,
    PathGradientBrush,
    SolidBrush,
    TextureBrush,
)
from pillow_wmf.emfplus.compositing import SOURCE_OVER
from pillow_wmf.emfplus.constants import HatchStyle, PixelFormat, PixelOffsetMode, SmoothingMode, WrapMode
from pillow_wmf.emfplus.drawing import DrawLines, FillEllipse, FillRects
from pillow_wmf.emfplus.hatches import PATTERNS, Hatch
from pillow_wmf.emfplus.images import Bitmap, Palette
from pillow_wmf.emfplus.inks import Ink, is_opaque, paint, shrinking
from pillow_wmf.emfplus.pens import Pen
from pillow_wmf.emfplus.single import IDENTITY, Matrix
from pillow_wmf.mapping import ReferenceDevice

DEVICE = ReferenceDevice((1280, 1024), (320, 256))
RED, GREEN, BLUE, WHITE = 0xFFFF0000, 0xFF00FF00, 0xFF0000FF, 0xFFFFFFFF
SMOOTH = fixed.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X4)


def drawn(*records, brushes=(), size=16):
    writer = Writer()
    for index, brush in enumerate(brushes):
        writer.define(index, brush)
    writer.add(*records)
    metafile = writer.metafile(
        bounds=(0, 0, size - 1, size - 1), frame=(0, 0, (size - 1) * 25, (size - 1) * 25), device=DEVICE
    )
    graphics = Graphics(size, size)
    return graphics.image, [omission.reason for omission in play(metafile, graphics)]


def picture(*records, **options):
    image, omissions = drawn(*records, **options)
    assert not omissions
    return image


def everything(brush=0, size=16):
    return FillRects(brush, ((0, 0, size, size),))


# Hatches


def test_a_hatch_repeats_its_pattern():
    assert len(PATTERNS) == 8 * len(HatchStyle)
    image = picture(everything(), brushes=[HatchBrush(HatchStyle.LARGE_GRID, RED, BLUE)])
    for x in range(16):
        for y in range(16):
            assert image.getpixel((x, y)) == ((255, 0, 0) if x % 8 == 0 or y % 8 == 0 else (0, 0, 255))


def test_the_rendering_origin_is_saved_and_passes_into_containers():
    brush = HatchBrush(HatchStyle.LARGE_GRID, RED, BLUE)
    quarters = [FillRects(0, ((x, y, 8, 8),)) for y in (0, 8) for x in (0, 8)]
    image = picture(
        fixed.SetRenderingOrigin(3, -2),
        fixed.Save(0),
        fixed.BeginContainerNoParams(1),
        quarters[0],
        fixed.SetRenderingOrigin(1, 1),
        quarters[1],
        fixed.EndContainer(1),
        quarters[2],
        fixed.SetRenderingOrigin(5, 5),
        fixed.Restore(0),
        quarters[3],
        brushes=[brush],
    )
    for left, top, across, down in ((0, 0, 3, 6), (8, 0, 1, 1), (0, 8, 3, 6), (8, 8, 3, 6)):
        for x in range(left, left + 8):
            for y in range(top, top + 8):
                line = x % 8 == across or y % 8 == down
                assert image.getpixel((x, y)) == ((255, 0, 0) if line else (0, 0, 255))


def test_diagonals_are_softened():
    row = Hatch(HatchBrush(HatchStyle.FORWARD_DIAGONAL, RED, BLUE), (0, 0)).run(0, 0, 8)[1]
    line, edge, ground = row[0:4], row[4:8], row[8:12]
    # The line keeps 0.914 of its colour, and the pixels beside it have a quarter.
    assert (line, edge, ground) == (bytes((21, 0, 233, 255)), bytes((191, 0, 63, 255)), bytes((255, 0, 0, 255)))
    assert row[28:32] == edge and row[12:28] == ground * 4
    # Not those of the other diagonal styles.
    plain = Hatch(HatchBrush(HatchStyle.WIDE_UPWARD_DIAGONAL, RED, BLUE), (0, 0)).run(0, 0, 8)[1]
    assert {plain[at : at + 4] for at in range(0, 32, 4)} == {bytes((0, 0, 255, 255)), ground}


def test_unknown_styles_are_background():
    for style in (53, 1 << 31):
        assert Hatch(HatchBrush(style, RED, BLUE), (0, 0)).run(0, 0, 20)[1] == bytes((255, 0, 0, 255)) * 20


# Runs


def rows(items):
    covered = {}
    for y, start, end, count, *_ in items:
        covered.update({(x, y): count for x in range(start, end)})
    return covered


def test_numbered_coverage_is_the_same_coverage():
    chance = random.Random(5)
    for _ in range(60):
        points = [(chance.randrange(0, 400), chance.randrange(0, 300)) for _ in range(7)]
        clip = 2, 1, 24, 17
        plain = list(coverage([points], True, clip, EIGHT_BY_FOUR))
        numbered = list(coverage([points], True, clip, EIGHT_BY_FOUR, numbered=True))
        assert rows(plain) == rows(numbered)
        # A run goes on as long as pixels touch, unless it is cut.
        for (y, _, end, _, number), (y2, start, _, _, number2) in zip(numbered, numbered[1:], strict=False):
            assert number2 - number in (0, 1, 2) and (number2 == number) <= (y == y2 and end == start)


def test_runs_end_where_no_samples_meet_the_next_pixel():
    """Two bars in neighbouring pixels: GDI+ joins them only if the first reaches the edge between."""

    def numbers(first_end):
        # Coordinates are sixteenths, and the samples of a pixel start half a pixel before it.
        bars = [[(x, 0), (end, 0), (end, 64), (x, 64)] for x, end in ((16, first_end), (24, 30))]
        return [item[4] for item in coverage(bars, False, (0, 0, 9, 1), EIGHT_BY_FOUR, numbered=True)]

    assert numbers(22) == [1, 2]
    assert len(set(numbers(24))) == 1


class Recorder:
    """A source that leaves out the first pixel of each run, and every second row."""

    def __init__(self):
        self.asked = []

    def run(self, y, left, right):
        self.asked.append((y, left, right))
        return None if y % 2 else (left + 1, bytes((y, 0, 0, 200)) * (right - left - 1))


def test_coverage_reduces_the_buffer_from_its_first_pixel():
    """As in GDI+, which neither moves the coverage with a late start nor forgets the buffer of the row before."""
    ink, source, blended = Ink(SolidBrush(0), IDENTITY), Recorder(), []
    ink.source = source
    spans = [(4, 10, 11, 16, 1), (4, 11, 13, 32, 1), (5, 10, 13, 16, 2), (6, 10, 12, 32, 3), (6, 12, 13, 8, 4)]
    paint(iter(spans), ink, EIGHT_BY_FOUR, lambda x, y, pixels, copy: blended.append((x, y, list(pixels[3::4]))))
    assert source.asked == [(4, 10, 13), (5, 10, 13), (6, 10, 12), (6, 12, 13)]
    assert blended == [(11, 4, [50, 100]), (11, 6, [200]), (13, 6, [])]


def test_fast_and_slow_blends_agree():
    """Every alpha over every level, with colours that are zero, half or all of the alpha."""
    for alpha in range(256):
        pixels = bytes((0, alpha // 2, alpha, alpha)) * 256
        fast = Image.frombytes("RGB", (256, 1), bytes(level for level in range(256) for _ in range(3)))
        assert blend_run(fast, 0, 0, pixels)
        for level, (red, green, blue) in enumerate(fast.get_flattened_data()):
            expected = SOURCE_OVER.combined(pixels[:4], bytes((level, level, level, 255)))
            assert bytes((blue, green, red, 255)) == expected
    # A colour above its alpha would carry.
    assert not blend_run(fast, 0, 0, bytes((9, 0, 0, 8)))


# Brushes in the player


def test_pens_fills_and_regions_take_any_brush():
    gradient = LinearGradientBrush.create((0.0, 0.0, 16.0, 16.0), RED, BLUE)
    whole = picture(everything(), brushes=[gradient])
    line = DrawLines(Points.floats([(1.0, 3.0), (12.0, 3.0)]), pen=1)
    stroke = picture(line, brushes=[gradient, Pen(1.0, gradient)])
    assert [stroke.getpixel((x, 3)) for x in range(2, 11)] == [whole.getpixel((x, 3)) for x in range(2, 11)]
    assert stroke.getpixel((5, 5)) == (255, 255, 255)


def test_a_gradient_follows_the_transform_of_the_drawing():
    gradient = LinearGradientBrush.create((0.0, 0.0, 8.0, 8.0), RED, BLUE)
    scaled = picture(fixed.ScaleWorldTransform(2.0, 2.0), everything(size=8), brushes=[gradient])
    direct = picture(everything(), brushes=[LinearGradientBrush.create((0.0, 0.0, 16.0, 16.0), RED, BLUE)])
    assert scaled.tobytes() == direct.tobytes()


def test_a_brush_that_gdi_plus_cannot_prepare_draws_nothing():
    corners = LinearGradientBrush(0, (0.0, 0.0, 8.0, 8.0), (RED, BLUE, GREEN, WHITE))
    image = picture(everything(), brushes=[corners])
    assert set(image.get_flattened_data()) == {(255, 255, 255)}


def test_opaque_brushes_are_copied_and_never_blended():
    """GDI+ looks at the colours alone, and then stores even what the brush leaves transparent."""
    corners = Points.floats([(0.0, 0.0), (16.0, 0.0), (16.0, 16.0), (0.0, 16.0)])
    narrow = 0.5, 0.0, 0.0, 1.0, 0.0, 0.0

    def brush(wrap, *colors):
        return PathGradientBrush(wrap, WHITE, (8.0, 8.0), colors, corners, transform=narrow)

    def graphics(brush, *records):
        writer = Writer()
        writer.define(0, brush)
        writer.add(*records, FillRects(0, ((1, 1, 13, 13),)))
        target = Graphics(16, 16)
        frame = (0, 0, 375, 375)
        assert not play(writer.metafile(bounds=(0, 0, 15, 15), frame=frame, device=DEVICE), target)
        return target

    copied = graphics(brush(WrapMode.TILE, BLUE))
    assert copied.alpha.getpixel((12, 5)) == 0 and copied.alpha.getpixel((5, 5)) == 255
    assert graphics(brush(WrapMode.CLAMP, BLUE)).alpha is None
    assert graphics(brush(WrapMode.TILE, 0xFEFF0000)).alpha is None
    assert graphics(brush(WrapMode.TILE, BLUE), SMOOTH).alpha is None


def test_what_gdi_plus_takes_for_opaque():
    rect = 0.0, 0.0, 8.0, 8.0
    stops = BlendColors((0.0, 1.0), (RED, 0x80FF0000))
    for brush, expected in (
        (HatchBrush(0, RED, BLUE), True),
        (HatchBrush(0, RED, 0xFEFFFFFF), False),
        (LinearGradientBrush.create(rect, RED, BLUE), True),
        (LinearGradientBrush.create(rect, RED, BLUE, wrap_mode=WrapMode.CLAMP), False),
        (LinearGradientBrush.create(rect, RED, BLUE, preset_colors=stops), False),
        (LinearGradientBrush.create(rect, 0, 0, preset_colors=BlendColors((0.0, 1.0), (RED, BLUE))), True),
        (LinearGradientBrush.create((0.0, 0.0, 0.0, 8.0), 0, 0), True),
    ):
        assert is_opaque(brush) is expected


def test_only_transforms_that_shrink_are_applied_first():
    assert shrinking(IDENTITY) is None and shrinking(Matrix(2.0, 0.0, 0.0, 1.0)) is None
    assert shrinking(Matrix(0.5, 0.2, -0.2, 0.5)) is None and shrinking(Matrix(0.0, 0.0, 0.0, 0.5)) is None
    scale, rest = shrinking(Matrix(-0.5, 0.0, 0.0, 4.0, 3.0, 2.0))
    assert scale == Matrix(0.5, 0.0, 0.0, 4.0) and rest == Matrix(-1.0, 0.0, 0.0, 1.0, 3.0, 2.0)


# Textures


CHECKS = Bitmap.create(
    3,
    2,
    PixelFormat.ARGB_32BPP,
    b"".join(color.to_bytes(4, "little") for color in (RED, GREEN, BLUE, WHITE, 0xFF000000, 0)),
)
COLORS = [[(255, 0, 0), (0, 255, 0), (0, 0, 255)], [(255, 255, 255), (0, 0, 0), None]]


def test_a_texture_that_whole_pixels_move_is_copied():
    image = picture(everything(), brushes=[TextureBrush(0, CHECKS, (1.0, 0.0, 0.0, 1.0, 2.0, 1.0))])
    for x in range(16):
        for y in range(16):
            assert image.getpixel((x, y)) == (COLORS[(y - 1) % 2][(x - 2) % 3] or (255, 255, 255))


def test_flips_and_edges_of_a_texture():
    flipped = picture(everything(), brushes=[TextureBrush(WrapMode.TILE_FLIP_X, CHECKS)])
    assert [flipped.getpixel((x, 0)) for x in range(6)] == COLORS[0] + COLORS[0][::-1]
    clamped = picture(everything(), brushes=[TextureBrush(WrapMode.CLAMP, CHECKS)])
    assert box_of_drawn(clamped) == (0, 0, 3, 2)
    unknown = picture(everything(), brushes=[TextureBrush(9, CHECKS)])
    assert unknown.tobytes() == clamped.tobytes()


def box_of_drawn(image):
    return ImageChops.difference(image, Image.new("RGB", image.size, "white")).getbbox()


def test_textures_ignore_the_interpolation_mode_and_may_ignore_the_transform():
    brush = TextureBrush(0, CHECKS)
    double = fixed.ScaleWorldTransform(2.0, 2.0)
    plain = picture(double, everything(size=8), brushes=[brush])
    nearest = picture(fixed.SetInterpolationMode(mode=5), double, everything(size=8), brushes=[brush])
    assert plain.tobytes() == nearest.tobytes()
    kept = picture(double, everything(size=8), brushes=[replace(brush, do_not_transform=True)])
    assert kept.tobytes() == picture(everything(), brushes=[brush]).tobytes()


def test_half_pixel_offsets_move_samples_with_the_shape():
    """Enlarged under an offset, the texture keeps its place on the shape."""
    half = fixed.SetPixelOffsetMode(mode=PixelOffsetMode.HALF)
    image = picture(half, fixed.ScaleWorldTransform(4.0, 4.0), everything(size=4), brushes=[TextureBrush(1, CHECKS)])
    # Symmetric about the edge where the texture is mirrored.
    assert [image.getpixel((12 + x, 0)) for x in range(4)] == [image.getpixel((11 - x, 0)) for x in range(4)]


def test_gdi_plus_takes_only_palettes_for_opaque():
    def bitmap(pixel_format, *palette):
        return Bitmap.create(1, 1, pixel_format, bytes(4), Palette(palette) if palette else None)

    assert is_opaque(TextureBrush(4, bitmap(PixelFormat.INDEXED_8BPP, RED, BLUE)))
    assert not is_opaque(TextureBrush(0, bitmap(PixelFormat.INDEXED_8BPP, RED, 0xFE0000FF)))
    assert not is_opaque(TextureBrush(0, bitmap(PixelFormat.RGB_24BPP)))


def test_textures_that_cannot_be_read():
    nothing = Bitmap.create(1, 1, PixelFormat.GRAYSCALE_16BPP, bytes(4))
    assert set(picture(everything(), brushes=[TextureBrush(0, nothing)]).get_flattened_data()) == {(255, 255, 255)}
    unknown = Bitmap.from_file(
        bytes.fromhex(
            "424d460000000000000042000000280000000100000001000000010010000300000004"
            "0000000000000000000000000000000000000000f80000000000001f00000000000000"
        )
    )
    _, omissions = drawn(everything(), brushes=[TextureBrush(0, unknown)])
    assert omissions == [
        "EMF+ FILLRECTS: Texture brushes with BMP images with a bit field of a colour that is empty are not yet supported"
    ]


@pytest.mark.parametrize("colors", [(BLUE,), (BLUE, RED, GREEN)])
def test_a_path_gradient_repeats_as_a_texture(colors):
    corners = Points.floats([(0.0, 0.0), (8.0, 0.0), (8.0, 8.0), (0.0, 8.0)])
    once = picture(everything(), brushes=[PathGradientBrush(4, WHITE, (3.0, 5.0), colors, corners)])
    tiled = picture(everything(), brushes=[PathGradientBrush(0, WHITE, (3.0, 5.0), colors, corners)])
    tile = once.crop((0, 0, 8, 8))
    for x in (0, 8):
        for y in (0, 8):
            assert tiled.crop((x, y, x + 8, y + 8)).tobytes() == tile.tobytes()


def test_a_path_gradient_is_not_a_texture_within_its_bounds():
    corners = Points.floats([(2.0, 2.0), (12.3, 2.0), (12.3, 12.6), (2.0, 12.6)])
    inside = FillEllipse(0, (4.0, 4.0, 6.0, 6.0))
    clamped, repeated = (
        picture(inside, brushes=[PathGradientBrush(wrap, WHITE, (7.0, 7.0), (BLUE,), corners)])
        for wrap in (WrapMode.CLAMP, WrapMode.TILE)
    )
    assert clamped.tobytes() == repeated.tobytes()
