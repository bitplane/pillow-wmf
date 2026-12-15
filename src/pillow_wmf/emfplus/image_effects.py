"""Image effects, which a SerializableObject record sets for the next DrawImagePoints.

GDI+ applies them to the part of the bitmap that the record draws, with a
margin of a pixel, and draws the result in its place. An effect works on
straight colours; only those that change single pixels know a format without
alpha.
"""

from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache
from uuid import UUID

from ..gdi import UnsupportedOperation
from ..geometry import charge_bitmap_work
from ..limits import FILTERED_PIXEL_WORK, SAMPLED_PIXEL_WORK
from ..numeric import float32
from . import effect_tables as tables
from . import effects
from .areas import Box
from .constants import RecordType
from .effect_filters import REPEATED, TRANSPARENT, blur, sharpen
from .image_geometry import Rect, ceiling
from .pixels import OPAQUE, REFERENCE_DPI, ROW_CACHE, PixelSource, StoredPixels, premultiply
from .records import ENVELOPE_SIZE, Record, UnknownRecord, record_type
from .red_eye import RedEyes
from .single import add, divide, f32, floor_int, rounded
from .validation import EFFECT_RANGES, effect_accepted

# What a new effect does before it gets its parameters.
DEFAULTS: dict[type[effects.Effect], effects.Effect] = {
    type(effect): effect
    for effect in (
        effects.Blur(10.0, 0),
        effects.Sharpen(10.0, 50.0),
        effects.ColorMatrix(tuple(float(index % 6 == 0) for index in range(25))),
        effects.ColorLookupTable(*(tables.IDENTITY,) * 4),
        effects.BrightnessContrast(0, 0),
        effects.HueSaturationLightness(0, 0, 0),
        effects.Levels(100, 0, 0),
        effects.Tint(0, 0),
        effects.ColorBalance(0, 0, 0),
        effects.ColorCurve(tables.CONTRAST, 0, 0),
        effects.RedEyeCorrection(()),
    )
}
# These refuse their parameters as a whole. The others keep those before the first bad one.
WHOLE = effects.Blur, effects.Sharpen, effects.RedEyeCorrection


def with_defaults(kind: type[effects.Effect], effect: effects.Effect | None) -> effects.Effect:
    """What GDI+ applies for an effect, or for None with parameters of a wrong size."""
    default = DEFAULTS[kind]
    if effect is None:
        return default
    if effect_accepted(effect):
        return effect
    if isinstance(effect, WHOLE):
        return default
    fields = {}
    for field, (low, high) in zip(effect.fields, EFFECT_RANGES[kind], strict=True):
        value = getattr(effect, field.name)
        if not low <= value <= high:
            break
        fields[field.name] = value
    return replace(default, **fields)


PERCENT = float32(2.55)
# Every pixel of an area is measured three times, in exact single precision.
RED_EYE_WORK = 8 * SAMPLED_PIXEL_WORK
# The work of looking up what an effect makes of a pixel, of calculating that, of
# blurring a pixel in one direction, and of sharpening it.
LOOKUP_WORK, CHANGE_WORK, BLUR_WORK, SHARPEN_WORK = 30, 500, 10, 25
GUID_SIZE = 16
POINTS_FROM = 28  # Bytes of a DrawImagePoints record before its points.


class WaitingEffect:
    """The effect for the next DrawImagePoints, which uses it up even if it draws nothing or asks for none."""

    def __init__(self):
        self._effect: effects.Effect | None = None

    def set(self, guid: UUID, effect: effects.Effect | None) -> None:
        """Take the place of the one before, also with no effect if GDI+ does not know the identifier.

        ``effect`` is None if its parameters have a wrong size.
        """
        kind = effects.EFFECT_CLASSES.get(guid)
        self._effect = None if kind is None else with_defaults(kind, effect)

    def take(self, *, used: bool) -> effects.Effect | None:
        effect, self._effect = self._effect, None
        return effect if used else None

    def refused(self, record: Record | UnknownRecord) -> None:
        """What GDI+ does with a record of wrong contents before it gives up."""
        kind, data = record_type(record), record.to_bytes()[ENVELOPE_SIZE:]
        if kind == RecordType.SERIALIZABLEOBJECT and len(data) >= GUID_SIZE:
            self.set(UUID(bytes_le=data[:GUID_SIZE]), None)
        elif kind == RecordType.DRAWIMAGEPOINTS and len(data) > POINTS_FROM:
            self._effect = None


type PixelChange = Callable[[bytes], bytes]


def _matrix_change(matrix: tuple[float, ...]) -> PixelChange:
    columns = [(matrix[channel::5], f32(matrix[20 + channel] * 255)) for channel in (2, 1, 0, 3)]

    def change(pixel: bytes) -> bytes:
        blue, green, red, alpha = pixel
        result = []
        for (from_red, from_green, from_blue, from_alpha, _), offset in columns:
            value = add(f32(red * from_red), f32(green * from_green))
            value = add(add(value, f32(blue * from_blue)), f32(alpha * from_alpha))
            result.append(tables.limited(rounded(add(value, offset))))
        return bytes(result)

    return change


def _truncated(value: int, by: int) -> int:
    """C's division."""
    return value // by if value >= 0 else -(-value // by)


def _to_hsl(pixel: bytes) -> bytes:
    """Lightness, saturation and hue in the places of blue, green and red."""
    blue, green, red, alpha = pixel
    high, low = max(pixel[:3]), min(pixel[:3])
    total, size = high + low, high - low
    lightness = total >> 1
    if not size:
        return bytes((lightness, 0, 255, alpha))
    if lightness > 127:
        total = 510 - total
    if red == high:
        turn = green - blue
    elif green == high:
        turn = 2 * size - red + blue
    else:
        turn = 4 * size - green + red
    hue = _truncated(turn * 43, size)
    if hue < 0:
        hue += 255
    if hue > 128:
        hue += 254
    return bytes((lightness, size * 255 // total & 255, hue & 255, alpha))


def _from_hsl(pixel: bytes) -> bytes:
    lightness, saturation, hue, alpha = pixel
    if not saturation:
        return bytes((lightness, lightness, lightness, alpha))
    part = lightness * saturation // 255
    high = lightness + (saturation - part if lightness > 127 else part)
    low = 2 * lightness - high
    size = high - low

    def between(steps: int) -> int:
        return _truncated(size * steps, 43) + low

    if hue < 44:
        red, green, blue = high, between(hue), low
    elif hue < 86:
        red, green, blue = between(85 - hue), high, low
    elif hue < 129:
        red, green, blue = low, high, between(hue - 85)
    elif hue < 171:
        red, green, blue = low, between(170 - hue), high
    elif hue < 214:
        red, green, blue = between(hue - 170), low, high
    else:
        red, green, blue = high, low, between(255 - hue)
    return bytes((blue & 255, green & 255, red & 255, alpha))


def _hsl_change(effect: effects.HueSaturationLightness) -> PixelChange:
    hues = tables.hue_shift(effect.hue)
    saturations = tables.saturation_scale(effect.saturation)
    lightnesses = tables.lightness_shift(effect.lightness)

    def change(pixel: bytes) -> bytes:
        lightness, saturation, hue, alpha = _to_hsl(pixel)
        return _from_hsl(bytes((lightnesses[lightness], saturations[saturation], hues[hue], alpha)))

    return change


def _tint_change(effect: effects.Tint) -> PixelChange:
    amount = rounded(f32(effect.amount * PERCENT))
    hue = rounded(divide(effect.hue * 255, 360)) & 255
    tint = _from_hsl(bytes((127, 255, hue, 0)))[:3]
    weights = 19, 183, 54  # Of blue, green and red in the brightness, which stays.

    def change(pixel: bytes) -> bytes:
        strength = max(pixel[:3]) * amount >> 8
        mixed = [value * (255 - amount) + strength * part for value, part in zip(pixel, tint, strict=False)]
        rest = sum(weight * (value - (new >> 8)) for weight, value, new in zip(weights, pixel, mixed, strict=False))
        return bytes((*(tables.limited(rest + new >> 8) for new in mixed), pixel[3]))

    return change


class _ChangedPixels:
    """A part of an image whose pixels are changed one by one, when they are looked at."""

    dpi = REFERENCE_DPI

    def __init__(self, image: StoredPixels, box: Box, change: Callable[[bytes], bytes]):
        left, top, right, bottom = box
        self.width, self.height = right - left, bottom - top

        # Nothing here may refer to ``self``, which would keep all pixels until the next search for cycles.
        @lru_cache(maxsize=ROW_CACHE)
        def row(y: int) -> bytes:
            charge_bitmap_work((right - left) * FILTERED_PIXEL_WORK)
            return premultiply(change(image.straight_row(top + y)[4 * left : 4 * right]))

        self.row = row


class _Rows:
    """Finished rows of straight pixels."""

    dpi = REFERENCE_DPI

    def __init__(self, rows: list[bytes]):
        self.width, self.height = len(rows[0]) // 4, len(rows)
        self.row = lru_cache(maxsize=ROW_CACHE)(lambda y: premultiply(rows[y]))


def _each_pixel(change: PixelChange) -> Callable[[bytes], bytes]:
    calculated = lru_cache(maxsize=65536)(change)

    def changed(row: bytes) -> bytes:
        before = calculated.cache_info().misses
        result = b"".join([calculated(row[at : at + 4]) for at in range(0, len(row), 4)])
        new = calculated.cache_info().misses - before
        charge_bitmap_work(len(row) // 4 * LOOKUP_WORK + new * CHANGE_WORK)
        return result

    return changed


def _by_channel(*lookups: bytes) -> Callable[[bytes], bytes]:
    def change(row: bytes) -> bytes:
        result = bytearray(row)
        for channel, lookup in enumerate(lookups):
            result[channel::4] = row[channel::4].translate(lookup)
        return bytes(result)

    return change


def _row_change(effect: effects.Effect, image: StoredPixels) -> Callable[[bytes], bytes] | None:
    """The change of a row for an effect that treats every pixel alone."""
    match effect:
        case effects.ColorMatrix():
            return _each_pixel(_matrix_change(effect.matrix))
        case effects.HueSaturationLightness():
            return _each_pixel(_hsl_change(effect))
        case effects.Tint():
            return _each_pixel(_tint_change(effect))
        case effects.BrightnessContrast():
            return _by_channel(*(tables.brightness_contrast(effect.brightness, effect.contrast),) * 3)
        case effects.Levels():
            return _by_channel(*(tables.levels(effect.highlight, effect.midtone, effect.shadow),) * 3)
        case effects.ColorBalance():
            return _by_channel(*map(tables.balance, (effect.yellow_blue, effect.magenta_green, effect.cyan_red)))
        case effects.ColorCurve():
            return _by_channel(*tables.color_curve(effect))
        case effects.ColorLookupTable():
            colors = effect.blue, effect.green, effect.red
            if image.without_alpha:
                return _by_channel(*colors)
            if image.without_alpha is None and effect.alpha[OPAQUE] != OPAQUE:
                raise UnsupportedOperation("a table for the alpha of an image file that may have none")
            return _by_channel(*colors, effect.alpha)
    return None


def _intersection(first: Box, second: Box) -> Box | None:
    left, top = max(first[0], second[0]), max(first[1], second[1])
    right, bottom = min(first[2], second[2]), min(first[3], second[3])
    return (left, top, right, bottom) if left < right and top < bottom else None


def _grown(box: Box, by: int) -> Box:
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def _cut(image: StoredPixels, box: Box) -> list[bytes]:
    """The straight pixels of a box, transparent beyond the image."""
    left, top, right, bottom = box
    width = 4 * (right - left)
    charge_bitmap_work((right - left) * (bottom - top))
    before, after = 4 * max(-left, 0), 4 * min(right, image.width)
    rows = []
    for y in range(top, bottom):
        row = image.straight_row(y)[4 * max(left, 0) : after] if 0 <= y < image.height else b""
        rows.append((bytes(before) + row).ljust(width, b"\0"))
    return rows


def _filter_work(box: Box, radius: float) -> None:
    """Charge for both directions before any row is read."""
    left, top, right, bottom = box
    # A line is reduced for a larger radius.
    taps = 2 * min(ceiling(radius) + 1, 21)
    charge_bitmap_work((right - left) * (bottom - top) * 2 * (BLUR_WORK + taps // 8))


def _blurred(image: StoredPixels, box: Box, effect: effects.Blur) -> list[bytes]:
    if not effect.radius:
        return _cut(image, box)
    whole = 0, 0, image.width, image.height
    edges = TRANSPARENT if effect.expand_edge == 1 else REPEATED
    source = box
    grown = bool(effect.expand_edge) and _intersection(box, whole) != box
    if grown:
        reach = ceiling(effect.radius)
        source = _intersection(_grown(box, reach), _grown(whole, reach))
    _filter_work(source, effect.radius)
    rows = blur(_cut(image, source), effect.radius, edges, in_place=grown)
    if source == box:
        return rows
    start, end = 4 * (box[0] - source[0]), 4 * (box[2] - source[0])
    return [row[start:end] for row in rows[box[1] - source[1] : box[3] - source[1]]]


def _without_red_eyes(image: StoredPixels, box: Box, effect: effects.RedEyeCorrection) -> list[bytes] | None:
    if not effect.areas:
        return None
    eyes = RedEyes(_cut(image, (0, 0, image.width, image.height)))
    left, top, right, bottom = box
    rows = [bytearray(row[4 * left : 4 * right]) for row in eyes.rows[top:bottom]]
    for area in effect.areas:
        part = _intersection(area, box)
        if part is None:
            return None  # GDI+ then draws nothing.
        charge_bitmap_work((part[2] - part[0]) * (part[3] - part[1]) * RED_EYE_WORK)
        for y, pixels in enumerate(eyes.correct(part), part[1] - top):
            rows[y][4 * (part[0] - left) : 4 * (part[2] - left)] = pixels
    return [bytes(row) for row in rows]


def apply(effect: effects.Effect, image: StoredPixels, area: Rect) -> tuple[PixelSource, int, int] | None:
    """The changed part of an image that shows ``area``, and where it begins; None if GDI+ draws nothing."""
    left, top = floor_int(area.x), floor_int(area.y)
    shown = left, top, ceiling(area.right) + 1, ceiling(area.bottom) + 1
    whole = 0, 0, image.width, image.height
    if isinstance(effect, effects.Blur) and effect.expand_edge:
        whole = _grown(whole, ceiling(effect.radius))
    box = _intersection(whole, shown)
    if box is None:
        return None
    if (change := _row_change(effect, image)) is not None:
        return _ChangedPixels(image, box, change), *box[:2]
    match effect:
        case effects.Blur():
            rows = _blurred(image, box, effect)
        case effects.Sharpen():
            _filter_work(box, effect.radius)
            charge_bitmap_work((box[2] - box[0]) * (box[3] - box[1]) * SHARPEN_WORK)
            rows = sharpen(_cut(image, box), effect.radius, effect.amount)
        case effects.RedEyeCorrection():
            rows = _without_red_eyes(image, box, effect)
        case _:
            raise TypeError(f"{type(effect).__name__} is no effect")
    return None if rows is None else (_Rows(rows), *box[:2])
