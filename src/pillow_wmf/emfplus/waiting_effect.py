"""The effect that a SerializableObject record sets for the next DrawImagePoints."""

from dataclasses import replace
from uuid import UUID

from . import effect_tables as tables
from . import effects
from .constants import RecordType
from .records import ENVELOPE_SIZE, Record, UnknownRecord, record_type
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


GUID_SIZE = 16
POINTS_FROM = 28  # Bytes of a DrawImagePoints record before its points.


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
