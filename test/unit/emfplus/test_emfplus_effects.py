"""Image effects: GDI+'s rules one at a time. The emfplus-effects fixtures hold them together."""

from math import inf, nan

import pytest

from pillow_wmf import play
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.budget import GeometryBudget
from pillow_wmf.emfplus import Graphics, Points, Writer, effects
from pillow_wmf.emfplus import effect_tables as tables
from pillow_wmf.emfplus.constants import PixelFormat, PixelOffsetMode, UnitType
from pillow_wmf.emfplus.drawing import DrawImage, DrawImagePoints
from pillow_wmf.emfplus.effect_filters import TRANSPARENT, blur, sharpen
from pillow_wmf.emfplus.fixed import SetPixelOffsetMode
from pillow_wmf.emfplus.image_effects import _from_hsl, _to_hsl, apply
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.image_geometry import Extent
from pillow_wmf.emfplus.images import Bitmap, Palette
from pillow_wmf.emfplus.records import UnknownRecord
from pillow_wmf.emfplus.red_eye import RED_EYE_MEMORY, TWO_THIRDS, Memory, RedEyes
from pillow_wmf.emfplus.single import f32
from pillow_wmf.emfplus.system import SerializableObject
from pillow_wmf.emfplus.waiting_effect import DEFAULTS, with_defaults
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.numeric import float32

IDENTITY = bytes(range(256))
INVERTED = IDENTITY[::-1]
WHITE, RED, CYAN = (255, 255, 255), (255, 0, 0), (0, 255, 255)
INVERT = effects.ColorLookupTable(INVERTED, INVERTED, INVERTED, IDENTITY)


def bitmap(pixels, width, pixel_format=PixelFormat.ARGB_32BPP):
    return Bitmap.create(width, len(pixels) // width, pixel_format, b"".join(map(bytes, pixels)))


def changed(effect, pixels, width=None, *, area=None, pixel_format=PixelFormat.ARGB_32BPP):
    """The premultiplied pixels after an effect, and their place."""
    width = width or len(pixels)
    image = load_image(bitmap(pixels, width, pixel_format))
    result = apply(effect, image, Extent(*map(float, area or (0, 0, image.width, image.height))))
    if result is None:
        return None
    source, left, top = result
    rows = [[tuple(row[at : at + 4]) for at in range(0, len(row), 4)] for row in map(source.row, range(source.height))]
    return rows, (left, top)


def one(effect, *pixel):
    return changed(effect, [pixel])[0][0][0]


# Tables


def test_tables_without_a_change():
    assert tables.brightness_contrast(0, 0) == tables.levels(100, 0, 0) == tables.balance(0) == IDENTITY
    assert tables.hue_shift(0) == tables.saturation_scale(0) == tables.lightness_shift(0) == IDENTITY
    assert tables.color_curve(DEFAULTS[effects.ColorCurve]) == (IDENTITY,) * 3


def test_brightness_and_contrast():
    assert set(tables.brightness_contrast(-255, 0)) == {0} and set(tables.brightness_contrast(255, 0)) == {255}
    assert set(tables.brightness_contrast(0, -100)) == {128}
    steep = tables.brightness_contrast(0, 100)
    assert steep[:127] == bytes(127) and steep[129:] == b"\xff" * 127


def test_levels_turn_round_when_the_shadow_is_the_lighter_end():
    assert tables.levels(0, 0, 100) == INVERTED
    assert tables.levels(50, 0, 50)[:127] == bytes(127) and tables.levels(50, 0, 50)[129:] == b"\xff" * 127
    middle = [tables.levels(100, midtone, 0)[128] for midtone in (-100, -50, 0, 50, 100)]
    assert middle == sorted(middle) and middle[2] == 128


@pytest.mark.parametrize(
    ("midtone", "gamma"), [(0, 1.0), (-25, 1.5), (-50, 2.0), (-75, 3.0), (-90, 4.4), (-100, 10.0), (200, 0.1)]
)
def test_gamma_from_the_midtone(midtone, gamma):
    assert tables.midtone_gamma(midtone) == pytest.approx(gamma, rel=1e-5)


@pytest.mark.parametrize("adjustment", range(8))
def test_color_curves_never_fall(adjustment):
    for intensity in (-100, -10, 1, 60, 100, 250):
        curve = tables.color_curve(effects.ColorCurve(adjustment, 0, intensity))[0]
        assert list(curve) == sorted(curve)


def test_color_curves_by_channel_and_value():
    black = effects.ColorCurve(tables.BLACK, 2, 100)
    blue, green, red = tables.color_curve(black)
    assert blue == red == IDENTITY and green[:90] == bytes(90) and green[255] == 255
    for refused in ((tables.BLACK, 255), (tables.WHITE, 0), (tables.EXPOSURE, 257), (tables.SHADOW, -101), (8, 5)):
        assert tables.color_curve(effects.ColorCurve(refused[0], 0, refused[1])) == (IDENTITY,) * 3
    brighter = tables.color_curve(effects.ColorCurve(tables.EXPOSURE, 0, 40))[0]
    assert brighter[0] == 40 and brighter[200] == 240 and brighter[255] == 255


# Effects on single pixels


def test_a_color_matrix_has_rows_for_red_green_blue_alpha_and_one():
    rows = [[0.0] * 5 for _ in range(5)]
    rows[0][2] = 0.5  # Red to blue.
    rows[4][0] = 1.0
    rows[3][3] = 1.0
    matrix = effects.ColorMatrix(tuple(value for row in rows for value in row))
    assert one(matrix, 9, 9, 200, 255) == (100, 0, 255, 255)
    assert one(effects.ColorMatrix((nan, inf, -inf, *(0.0,) * 15, 1.0, *(0.0,) * 6)), 1, 1, 1, 255)[3] in (0, 255)


def test_hue_saturation_and_lightness_lose_a_little():
    assert _to_hsl(bytes((0, 0, 255, 7))) == bytes((127, 255, 0, 7))
    assert _to_hsl(bytes((80, 80, 80, 7))) == bytes((80, 0, 255, 7))
    assert _from_hsl(bytes((80, 0, 255, 7))) == bytes((80, 80, 80, 7))
    for pixel in ((0, 0, 255, 255), (0, 255, 0, 255), (255, 0, 0, 255), (10, 200, 90, 255), (250, 251, 252, 255)):
        back = _from_hsl(_to_hsl(bytes(pixel)))
        assert all(abs(old - new) <= 5 for old, new in zip(pixel, back, strict=True))
    assert one(effects.HueSaturationLightness(0, 0, 100), 1, 2, 3, 255) == (255, 255, 255, 255)
    red, green, blue = one(effects.HueSaturationLightness(0, -100, 0), 10, 200, 90, 255)[:3]
    assert red == green == blue


def test_a_tint_mixes_with_a_pure_color_and_keeps_the_brightness():
    assert one(effects.Tint(0, 100), 100, 100, 100, 255)[2] > 100 > one(effects.Tint(0, 100), 100, 100, 100, 255)[0]
    assert one(effects.Tint(120, 60), 0, 0, 0, 255) == (0, 0, 0, 255)


def test_a_table_for_alpha_needs_a_format_with_alpha():
    half = effects.ColorLookupTable(INVERTED, IDENTITY, IDENTITY, bytes(value // 2 for value in range(256)))
    assert one(half, 255, 0, 0, 255) == (0, 0, 0, 127)
    rows, _ = changed(half, [(255, 0, 0)] * 4, pixel_format=PixelFormat.RGB_24BPP)
    assert rows[0] == [(0, 0, 0, 255)] * 4
    rows, _ = changed(half, [(255, 0, 0, 0)], pixel_format=PixelFormat.RGB_32BPP)
    assert rows[0] == [(0, 0, 0, 127)]


def test_a_table_for_alpha_applies_to_files_that_windows_decodes_with_alpha():
    from emfplus_image_fixtures import gif, png
    from emfplus_lossy_images import FILES

    half = effects.ColorLookupTable(IDENTITY, IDENTITY, IDENTITY, bytes(value // 2 for value in range(256)))
    for data, alpha in ((png(2, 8), 127), (gif(), 127), (FILES["jpeg-444"], 255)):
        source, _, _ = apply(half, load_image(Bitmap.from_file(data)), Extent(0.0, 0.0, 4.0, 2.0))
        assert set(source.row(0)[3::4]) == {alpha}


def test_effects_work_on_straight_colors():
    assert one(INVERT, 255, 0, 0, 100) == (0, 100, 100, 100)
    assert one(INVERT, 255, 0, 0, 0) == (0, 0, 0, 0)
    rows, _ = changed(INVERT, [(100, 0, 50, 100)], pixel_format=PixelFormat.PARGB_32BPP)
    assert rows[0] == [(0, 100, 50, 100)]
    image = Bitmap.create(2, 1, PixelFormat.INDEXED_8BPP, b"\0\1\0\0", Palette((0x640000FF, 0xFF00FF00)))
    source, _, _ = apply(INVERT, load_image(image), Extent(0.0, 0.0, 2.0, 1.0))
    assert source.row(0) == bytes((0, 100, 100, 100, 255, 0, 255, 255))


# Filters


def gray_row(*values):
    return b"".join(bytes((value,) * 3 + (255,)) for value in values)


def test_a_blur_keeps_plain_colors_and_spreads_others():
    plain = [gray_row(*(77,) * 11)] * 7
    for radius in (0.5, 4.0, 30.0, 256.0):
        assert blur(plain, radius) == plain
    spread = blur([gray_row(0, 0, 0, 0, 255, 0, 0, 0, 0)], 3.0)[0][::4]
    assert list(spread) == list(spread[::-1]) and spread[4] == max(spread) < 255 and spread[3] > 0


def test_a_small_blur_stores_few_rows_of_its_columns():
    """The height divided by the width, rounded up. The others are only blurred along the row."""

    def blurred_rows(width, height):
        rows = [gray_row(*(255 * (y % 2),) * width) for y in range(height)]
        return [y for y, (old, new) in enumerate(zip(rows, blur(rows, 3.0), strict=True)) if old != new]

    assert blurred_rows(4, 9) == [0, 1, 2]
    assert blurred_rows(4, 8) == [0, 1]
    assert blurred_rows(9, 4) == [0]
    assert blurred_rows(1, 5) == [0, 1, 2, 3, 4]
    tall = [gray_row(*(255 * (y > 4),) * 9) for y in range(9)]
    assert len(set(blur(tall, 20.0))) > 4  # Reduced columns are stored whole.


def test_edges_are_mirrored_or_transparent():
    row = [gray_row(255, 0, 0, 0, 0, 0)]
    mirrored, faded = blur(row, 2.0)[0], blur(row, 2.0, TRANSPARENT)[0]
    assert mirrored[3] == 255 > faded[3] and faded[0] < mirrored[0]
    # A line that is too short for that repeats its ends.
    assert blur([gray_row(9, 9)], 100.0)[0] == gray_row(9, 9)


def test_large_radii_leave_out_the_last_pixel_of_some_lines():
    """It keeps what was there: nothing on a new bitmap, and the row's result when the columns follow."""
    assert blur([gray_row(*(50,) * 3)], 40.0)[0] == gray_row(50, 50) + bytes(4)
    assert blur([gray_row(*(50,) * 3)], 40.0, in_place=True)[0] == gray_row(50, 50, 50)


def test_sharpening_moves_values_apart_and_raises_alpha():
    rows = [gray_row(100, 100, 100, 150, 150, 150)]
    result = sharpen(rows, 1.0, 100.0)[0][::4]
    assert result[2] < 100 and result[3] > 150
    assert sharpen([bytes((200, 90, 10, 60)) * 4], 2.0, 50.0) == [bytes((200, 90, 10, 200)) * 4]
    assert sharpen(rows, 1.0, 0.0) == rows


def test_only_the_part_that_shows_is_blurred():
    pixels = [(value, value, value, 255) for value in (0, 0, 0, 255, 255, 255, 255, 0)]
    whole, at = changed(effects.Blur(2.0, 0), pixels)
    assert at == (0, 0) and len(whole[0]) == 8
    part, at = changed(effects.Blur(2.0, 0), pixels, area=(3, 0, 2, 1))
    # A pixel more than needed, and what is beyond does not matter.
    assert at == (3, 0) and part[0] == [(255, 255, 255, 255)] * 3
    grown, at = changed(effects.Blur(2.0, 1), pixels, area=(-9, -9, 30, 30))
    assert at == (-2, -2) and len(grown[0]) == 12 and len(grown) == 5
    assert changed(effects.Blur(2.0, 1), pixels, area=(40, 0, 2, 1)) is None


# Red eyes


def eye(x, y):
    return (20, 20, 200, 255) if (x - 10) ** 2 + (y - 10) ** 2 < 30 else (150, 160, 170, 255)


def test_red_eyes():
    pixels = [eye(x, y) for y in range(20) for x in range(20)]
    rows, _ = changed(effects.RedEyeCorrection(((0, 0, 20, 20),)), pixels, 20)
    assert rows[10][10][2] < 150 and rows[0][0] == eye(0, 0)
    part, _ = changed(effects.RedEyeCorrection(((0, 0, 10, 20),)), pixels, 20)
    assert part[10][12] == eye(12, 10)
    # One area beyond the image, or none at all, leaves nothing to draw.
    assert changed(effects.RedEyeCorrection(((0, 0, 20, 20), (20, 0, 30, 9))), pixels, 20) is None
    assert changed(DEFAULTS[effects.RedEyeCorrection], pixels, 20) is None
    assert changed(effects.RedEyeCorrection(((0, 0, 2, 1),)), [(9, 9, 9, 0), WHITE + (255,)])[0][0][1] == (255,) * 4


BLACK, SKIN, PUPIL = (0, 0, 0, 255), (150, 170, 220, 255), (30, 20, 200, 255)


def disc(size, radius, inside=PUPIL, outside=BLACK, centre=None):
    """Rows of straight BGRA pixels: a disc on a background."""
    x0, y0 = centre or (size // 2, size // 2)
    return [
        b"".join(bytes(inside if (x - x0) ** 2 + (y - y0) ** 2 <= radius * radius else outside) for x in range(size))
        for y in range(size)
    ]


def mixed(width, *counts):
    """Rows holding ``count`` pixels of each colour in turn; the levels of a correction depend on nothing else."""
    pixels = b"".join(bytes(color) * count for color, count in counts)
    return [pixels[at : at + 4 * width] for at in range(0, len(pixels), 4 * width)]


def corrected(rows, *boxes, memory=None):
    """The corrected rows of the last area, and the correction."""
    eyes = RedEyes(rows, memory)
    for box in boxes:
        result = eyes.correct(box)
    return result, eyes


def used(eyes):
    """The fading factor and whether red is capped near the glint: what GDI+'s levels decide."""
    capped = ((eyes.brightest - eyes.middle_light) & 0xFFFFFFFF) > 40 and eyes.glint < f32(eyes.radius * TWO_THIRDS)
    return eyes._fadings()[0], capped


def test_red_eyes_on_black_where_the_levels_make_no_difference():
    """GDI+ sets the levels only where at most 30% and 70% of an area is black (level 0)."""
    rows = disc(30, 4, centre=(24, 24))
    memory = Memory()
    result, eyes = corrected(rows, (0, 0, 30, 30), memory=memory)
    assert not (eyes.dark_set or eyes.light_set or eyes.clear or memory.guessed)
    assert result[24][4 * 24 : 4 * 25] != bytes(PUPIL)
    # Close around a centred pupil, the area is hardly black.
    eyes = corrected(disc(30, 7), (9, 9, 22, 22), memory=memory)[1]
    assert eyes.middle_dark == 21 and not memory.guessed
    # Exactly 30% and 70% black still set them: GDI+ rounds the share down.
    assert corrected(mixed(10, (BLACK, 30), (PUPIL, 10), (SKIN, 60)), (0, 0, 10, 10))[1].dark_set
    assert corrected(mixed(10, (BLACK, 70), (PUPIL, 10), (SKIN, 20)), (0, 0, 10, 10))[1].light_set


def test_red_eye_levels_are_unsigned_and_kept_from_the_area_before():
    rows = mixed(10, (SKIN, 50), (BLACK, 35), (PUPIL, 15))
    eyes = corrected(rows, (0, 0, 10, 5), (0, 5, 10, 10))[1]
    assert (eyes.middle_dark, eyes.middle_light) == (165, 21)
    assert eyes._fadings() == (-0.75, {-0.75})  # 21 - 165 wraps.


# What GDI+ drew on Windows where it reads the levels from memory: each correction
# found those that the correction before had left, and the first one 0 and 0.
NEAR_BLACK = disc(30, 7, outside=(0, 1, 0, 255))  # Sets 0 and 0.
GRAYS = {light: mixed(30, (PUPIL, 180), ((60, 60, 60, 255), 360), ((light,) * 3 + (255,), 360)) for light in (90, 110)}
GRAY = disc(30, 5, outside=(151, 151, 151, 255))  # Sets 150 and 150.
RED_PUPIL = disc(30, 3, (0, 0, 255, 255), SKIN), (11, 11, 20, 20)  # Only the light level is set: 165.
DIM = [bytes((0, 0, 90, 255)) * 30] * 30, (11, 11, 19, 19)
WHOLE = 0, 0, 30, 30
OBSERVED = (
    (disc(30, 7), WHOLE, (-0.25, False)),
    (NEAR_BLACK, WHOLE, None),
    (disc(30, 7), WHOLE, (-0.25, False)),
    (GRAYS[90], WHOLE, None),
    (disc(30, 7), WHOLE, (-0.5, True)),
    (GRAYS[110], WHOLE, None),
    (disc(30, 7), WHOLE, (-0.66, True)),
    (disc(30, 7), WHOLE, (-0.66, True)),
    (GRAY, WHOLE, None),
    (disc(30, 7), WHOLE, (-0.25, True)),
    (NEAR_BLACK, WHOLE, None),
    (*RED_PUPIL, (-0.75, False)),
    (GRAY, WHOLE, None),
    (*RED_PUPIL, (-0.25, False)),
    (GRAYS[90], WHOLE, None),
    (*DIM, (-0.5, False)),
)


def test_red_eyes_on_black_take_the_levels_of_the_correction_before():
    memory = Memory()
    for index, (rows, box, drawn) in enumerate(OBSERVED):
        memory.guessed = False
        eyes = corrected(rows, box, memory=memory)[1]
        assert memory.guessed == (drawn is not None), index
        if drawn is not None:
            assert used(eyes) == (float32(drawn[0]), drawn[1]), index
    # Another run: after a sheet that left 31 and 254, two corrections in a row drew the same.
    white = [b"".join(bytes(WHITE + (255,) if x < 26 else (40, 30, 200, 255)) for x in range(40))] * 40
    corrected(white, (0, 0, 24, 40), (20, 0, 40, 40), memory=memory)
    assert memory.levels == (31, 254)
    for _ in range(2):
        assert used(corrected(disc(40, 8, centre=(20, 20)), (0, 0, 40, 40), memory=memory)[1]) == (-0.75, True)


def picture(*images):
    """The pixels and approximations of a picture that corrects red eyes in each image, one after the other."""
    writer = Writer()
    for index, rows in enumerate(images):
        writer.define(index, Bitmap.create(30, 30, PixelFormat.ARGB_32BPP, b"".join(rows)))
        writer.add(SerializableObject.create(effects.RedEyeCorrection((WHOLE,))))
        corners = Points.floats([(30 * index, 0), (30 * index + 30, 0), (30 * index, 30)])
        writer.add(DrawImagePoints(0xFFFFFFFF, UnitType.PIXEL, WHOLE, corners, image=index, effect=True))
    graphics = Graphics(30 * len(images), 30)
    device = ReferenceDevice((1280, 1024), (320, 256))
    frame = (0, 0, 25 * (30 * len(images) - 1), 725)
    assert not play(writer.metafile(bounds=(0, 0, 30 * len(images) - 1, 29), frame=frame, device=device), graphics)
    return graphics.image.crop((30 * len(images) - 30, 0, 30 * len(images), 30)).tobytes(), graphics.approximations


def test_a_picture_says_when_red_eyes_took_levels_from_memory():
    assert picture(NEAR_BLACK, GRAY)[1] == []
    alone, approximations = picture(disc(30, 7))
    assert approximations == [RED_EYE_MEMORY]
    # The levels are those of the picture's correction before, and each picture starts again from 0 and 0.
    after, _ = picture(GRAY, disc(30, 7))
    assert after != alone and picture(disc(30, 7))[0] == alone


# Parameters and records


def test_parameters_up_to_the_first_bad_one_count():
    def used(effect):
        return with_defaults(type(effect), effect)

    assert used(effects.ColorBalance(5, 101, 5)) == effects.ColorBalance(5, 0, 0)
    assert used(effects.Levels(101, 5, 5)) == effects.Levels(100, 0, 0)
    assert used(effects.Blur(nan, 1)) == used(effects.Blur(257.0, 1)) == effects.Blur(10.0, 0)
    assert used(effects.Sharpen(5.0, 101.0)) == effects.Sharpen(10.0, 50.0)
    assert used(effects.Tint(5, 5)) == effects.Tint(5, 5)
    assert all(with_defaults(kind, None) is default for kind, default in DEFAULTS.items())
    assert DEFAULTS.keys() == set(effects.EFFECT_CLASSES.values())


def points(*, image=0, effect=True, at=(0, 0)):
    x, y = at
    corners = Points.floats([(x, y), (x + 4, y), (x, y + 4)])
    return DrawImagePoints(0xFFFFFFFF, UnitType.PIXEL, (0, 0, 4, 4), corners, image=image, effect=effect)


def drawn(*records):
    """The colours of the left and the right half of a picture."""
    writer = Writer()
    writer.define(0, bitmap([(0, 0, 255, 255)] * 16, 4))
    writer.add(*records)
    device = ReferenceDevice((1280, 1024), (320, 256))
    graphics = Graphics(8, 4)
    metafile = writer.metafile(bounds=(0, 0, 7, 3), frame=(0, 0, 175, 75), device=device)
    assert not play(metafile, graphics)
    return graphics.image.getpixel((1, 1)), graphics.image.getpixel((6, 2))


INVERTING = SerializableObject.create(INVERT)
EMPTYING = SerializableObject.create(effects.RedEyeCorrection(()))


@pytest.mark.parametrize(
    ("between", "result"),
    [
        ((), CYAN),
        # What uses it up, and what does not.
        ((points(effect=False, at=(0, 9)),), RED),
        ((points(image=5),), RED),
        ((UnknownRecord(0x401B, 0, bytes(40)),), RED),
        ((UnknownRecord(0x401B, 0, bytes(28)),), CYAN),
        ((DrawImage(0xFFFFFFFF, 2, (0, 0, 4, 4), (0, 9, 4, 4), image=0),), CYAN),
        # What takes its place.
        ((EMPTYING,), WHITE),
        ((EMPTYING, INVERTING), CYAN),
        ((UnknownRecord(0x4038, 0, INVERT.guid.bytes_le),), RED),
        ((UnknownRecord(0x4038, 0, INVERT.guid.bytes_le[:15]),), CYAN),
        ((SerializableObject(INVERT.guid, bytes(9)),), RED),
        # An unknown identifier takes it away.
        ((UnknownRecord(0x4038, 0, bytes(24)),), RED),
        ((UnknownRecord(0x4038, 0, bytes(16)),), RED),
    ],
)
def test_the_effect_of_the_next_points(between, result):
    assert drawn(INVERTING, *between, points(at=(4, 0)))[1] == result


def test_an_effect_is_used_once():
    assert drawn(INVERTING, points(), points(at=(4, 0))) == (CYAN, RED)


@pytest.mark.parametrize("mode", (PixelOffsetMode.DEFAULT, PixelOffsetMode.HALF))
def test_the_changed_part_goes_where_the_image_would(mode):
    assert drawn(SetPixelOffsetMode(mode=mode), INVERTING, points(at=(4, 0))) == (WHITE, CYAN)


def test_the_work_of_effects_is_limited():
    image = load_image(Bitmap.create(400, 400, PixelFormat.RGB_24BPP, bytes(1200 * 400)))
    whole = Extent(0.0, 0.0, 400.0, 400.0)
    eyes = effects.RedEyeCorrection(((0, 0, 400, 400),) * 1000)
    for effect in (effects.Blur(9.0, 1), effects.Sharpen(9.0, 9.0), eyes):
        with GeometryBudget(0, bitmap_work=1_000_000).activate(), pytest.raises(ResourceLimitError):
            apply(effect, image, whole)
