"""Dropout control as the programs of a TrueType font ask for it."""

# What counts until a program runs SCANCTRL: dropout control up to 32 pixels per em, tips included.
UNASKED = 0x120
# The bits of SCANTYPE's number: glyphs whose strokes lose their tips, that have no dropout control, or a "smart" one.
_NO_TIPS, _OFF, _SMART = 1, 2, 4


def _kind(asked: int | tuple, pixels: int, rotated: bool, stretched: bool) -> int:
    if isinstance(asked, tuple):
        # Dropout control and tips need only one part that asks for them, and the first says whether it is smart.
        kind, *others = (_kind(part, pixels, rotated, stretched) for part in asked)
        for other in others:
            kind &= other | _SMART
        return kind
    most = asked & 0xFF
    wanted = asked & 0x100 and (pixels <= most or most == 0xFF)
    return asked >> 16 if wanted or asked & 0x200 and rotated or asked & 0x400 and stretched else _OFF


def dropout_control(asked: int | tuple, pixels: int, *, rotated=False, stretched=False) -> dict[str, bool]:
    """Whether a glyph has dropout control, whether that fills the tips of its strokes, and whether it is "smart":
    the arguments of ``scan_outline`` and ``smoothed_mask``.

    ``asked`` is the number of SCANTYPE above the 16 bits of that of SCANCTRL, or those of a glyph's parts. They go by
    the ``pixels`` per em down, and by whether the glyph's axes are not the device's (``rotated``) and whether it is not
    upright with equal scales (``stretched``).
    """
    kind = _kind(asked, pixels, rotated, stretched)
    if kind & _OFF:
        return {"dropout": False, "stubs": True, "smart": False}
    return {"dropout": True, "stubs": not kind & _NO_TIPS, "smart": bool(kind & _SMART)}
