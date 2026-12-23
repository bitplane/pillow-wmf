"""Font rotation and spacing in fixed point, shared by what realizes and places glyphs."""

from .gdi_math import sincos_degrees
from .mapping import rounded


def text_rotation(escapement):
    """Share the font scaler's 16.16 rotation with baseline placement."""
    angle = (escapement + 1800) % 3600 - 1800
    sine, cosine = sincos_degrees(angle / 10, accurate=bool(angle % 900))
    return rounded(sine * 65536) / 65536, rounded(cosine * 65536) / 65536


def glyph_rotation(orientation):
    """The rotation in a font's transform, whose sine and cosine GDI interpolates in a table.

    Turned glyphs come out up to 0.03% small; the baseline, a unit vector,
    does not.
    """
    return sincos_degrees(((orientation + 1800) % 3600 - 1800) / 10)


def glyph_spaces(advances, breaks, extra, count, justified):
    """What character extra and justification add after each glyph, given their advances, all in 28.4 units.

    Character extra that would take an advance to zero or below is left out. ``count`` breaks share the justification's
    extra toward zero, each losing at the most what its advance and character extra come to, left out or not.
    """
    share = int(justified / count) if count else 0
    return [
        (extra if advance + extra > 0 else 0) + (max(share, -advance - extra) if is_break and justified else 0)
        for advance, is_break in zip(advances, breaks, strict=True)
    ]
