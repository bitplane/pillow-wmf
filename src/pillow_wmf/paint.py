"""Boolean raster operations for RGB pattern, source and destination pixels."""

from .constants import R2_NOT, R2_XORPEN

type RGB = tuple[int, int, int]


def rop3(rop: int, pattern: RGB, source: RGB, destination: RGB) -> RGB:
    """Evaluate the eight-entry P,S,D table in bits 16..23 of a GDI ROP.

    Split on P: each half is an S,D binary table. This covers all 256
    functions without a catalogue of named raster-operation exceptions.
    """
    table = (rop >> 16) & 255
    zero = rop2((table & 15) + 1, source, destination)
    one = rop2((table >> 4) + 1, source, destination)
    return tuple((a & ~p) | (b & p) for p, a, b in zip(pattern, zero, one, strict=True))


def uses_source(rop: int) -> bool:
    """Whether a ternary raster operation reads the source bitmap."""
    return bool((rop << 2 ^ rop) & 0xCCCC0000)


def uses_destination(rop: int) -> bool:
    """Whether a ternary raster operation reads what is there already."""
    return bool((rop << 1 ^ rop) & 0xAAAA0000)


def uses_brush(rop: int) -> bool:
    """Whether a ternary raster operation reads the brush."""
    return bool((rop << 4 ^ rop) & 0xF0F00000)


def pattern_rop2(rop: int) -> int | None:
    """Reduce a source-independent ROP3 to ROP2; otherwise return None."""
    table = (rop >> 16) & 255
    if (table & 0x33) != ((table >> 2) & 0x33):
        return None
    return ((table & 3) | ((table >> 2) & 12)) + 1


def rop2(mode: int, source: RGB, destination: RGB) -> RGB:
    """Apply the four-entry P,D truth table encoded by a WMF ROP2 value.

    The entries are ordered (P,D) = 00, 01, 10, 11. Windows numbers the
    sixteen possible tables from 1 through 16, so the table bits are mode-1.
    """
    if not 1 <= mode <= 16:
        raise ValueError("ROP2 mode must be between 1 and 16")
    if mode == R2_XORPEN:
        r, g, b = source
        dr, dg, db = destination
        return (r ^ dr) & 255, (g ^ dg) & 255, (b ^ db) & 255
    if mode == R2_NOT:
        r, g, b = destination
        return ~r & 255, ~g & 255, ~b & 255
    table = mode - 1
    channels = []
    for p, d in zip(source, destination, strict=True):
        value = (
            ((table & 1) * (~p & ~d))
            | (((table >> 1) & 1) * (~p & d))
            | (((table >> 2) & 1) * (p & ~d))
            | (((table >> 3) & 1) * (p & d))
        )
        channels.append(value & 255)
    return tuple(channels)


def rop2_row(mode: int, source: bytes, destination: bytes) -> bytes:
    """``rop2`` of every byte of two rows at once."""
    if not 1 <= mode <= 16:
        raise ValueError("ROP2 mode must be between 1 and 16")
    size = len(destination)
    full, values = (1 << 8 * size) - 1, (int.from_bytes(row) for row in (source, destination))
    return _combined(mode - 1, *values, full).to_bytes(size)


def rop3_row(rop: int, pattern: bytes, source: bytes, destination: bytes) -> bytes:
    """``rop3`` of every byte of three rows at once."""
    table, size = (rop >> 16) & 255, len(destination)
    full = (1 << 8 * size) - 1
    p, s, d = (int.from_bytes(row) for row in (pattern, source, destination))
    zero, one = _combined(table & 15, s, d, full), _combined(table >> 4, s, d, full)
    return (zero if zero == one else zero & ~p | one & p).to_bytes(size)


def _combined(table: int, p: int, d: int, full: int) -> int:
    """A P,D truth table of all the bits of two numbers."""
    result = 0
    if table & 1:
        result |= full ^ (p | d)
    if table & 2:
        result |= d & ~p
    if table & 4:
        result |= p & ~d
    if table & 8:
        result |= p & d
    return result
