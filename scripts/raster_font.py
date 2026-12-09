"""Build the project's controlled Windows raster font, ``test/fonts/raster.fon``.

The glyphs are original test geometry, dedicated to the public domain under
CC0 1.0. Each strike has differently sized, asymmetric glyphs so a rendering
shows which strike was selected and how it was scaled or simulated.

The writer is also used by tests to build malformed and variant fonts.
"""

from pathlib import Path
from struct import pack

FAMILY = "Pillow WMF Raster"
FONT_PATH = Path(__file__).resolve().parents[1] / "test/fonts/raster.fon"
RESOLUTION = 96
FIRST, LAST, DEFAULT = 0x20, 0x7F, 0x7F
# Cell height, ascent and internal leading of each strike.
STRIKES = ((11, 9, 2), (14, 11, 2), (19, 15, 3))
# Probe-only faces: two with a strike at every cell height from 8 to 32, one
# without internal leading and one with a quarter of the cell and a different
# descent, so per-strike metrics can be told apart; taller strikes; and a
# light face with the controlled font's strikes.
LADDER_FAMILIES = ("Pillow WMF Raster Ladder", "Pillow WMF Raster Ladder Lead")
TALL_FAMILY, LIGHT_FAMILY = "Pillow WMF Raster Tall", "Pillow WMF Raster Light"
LADDER_HEIGHTS, TALL_HEIGHTS = range(8, 33), range(33, 65)
LIGHT_WEIGHT = 300


def ladder_strikes(family):
    """Cell height, ascent and internal leading of each strike of a probe face."""
    if family == LADDER_FAMILIES[0]:
        return tuple((height, height - max(1, height // 5), 0) for height in LADDER_HEIGHTS)
    if family == LADDER_FAMILIES[1]:
        return tuple((height, height - max(1, height // 8), height // 4) for height in LADDER_HEIGHTS)
    if family == TALL_FAMILY:
        return tuple((height, height - height // 6, height // 5) for height in TALL_HEIGHTS)
    return STRIKES


def glyph_rows(width, height, pixels):
    """Rows of '#'/'.' strings from a set of (x, y) ink pixels; y counts down from the cell top."""
    return ["".join("#" if (x, y) in pixels else "." for x in range(width)) for y in range(height)]


def strike_glyphs(height, ascent, leading):
    """Byte code -> rows for one strike. Undefined codes draw the default box."""
    top, base = leading, ascent - 1  # first ink row below the internal leading; baseline row
    unit = max(1, height // 6)
    glyphs = {}
    # A: tall left stem, a foot along the baseline and one detached pixel at the top right.
    width = unit * 4 + 2
    ink = {(1, y) for y in range(top, base + 1)} | {(x, base) for x in range(1, width - 1)}
    ink.add((width - 2, top))
    glyphs[ord("A")] = glyph_rows(width, height, ink)
    # B: a top bar and a right stem that descends to the bottom of the cell.
    width = unit * 3 + 2
    ink = {(x, top + 1) for x in range(0, width - 1)} | {(width - 2, y) for y in range(top + 1, height)}
    glyphs[ord("B")] = glyph_rows(width, height, ink)
    # |: a one-pixel bar the full height of the cell, leading included.
    glyphs[ord("|")] = glyph_rows(3, height, {(1, y) for y in range(height)})
    glyphs[ord(" ")] = glyph_rows(unit * 2, height, set())
    width = unit * 3
    box = {(x, y) for x in range(width) for y in range(top, ascent) if x in (0, width - 1) or y in (top, ascent - 1)}
    default = glyph_rows(width, height, box)
    return {code: glyphs.get(code, default) for code in range(FIRST, LAST + 1)}


def fnt_bytes(
    glyphs,
    *,
    face=FAMILY,
    ascent,
    internal_leading,
    external_leading=0,
    version=0x200,
    weight=400,
    italic=False,
    underline=False,
    strikeout=False,
    charset=0,
    pitch_and_family=0x21,  # Variable pitch (the low bit is set), FF_SWISS.
    first=FIRST,
    last=LAST,
    default=DEFAULT,
    break_char=0x20,
    resolution=RESOLUTION,
    copyright=b"CC0 1.0 test geometry",
    flags=None,
):
    """A version 2.0 or 3.0 FNT resource from byte code -> '#'/'.' rows."""
    rows = [glyphs[code] for code in range(first, last + 1)]
    height = len(rows[0])
    widths = [len(glyph[0]) if glyph else 0 for glyph in rows]
    if any(len(glyph) != height for glyph in rows):
        raise ValueError("Every glyph must be one cell high")
    absolute_space = (height + 3) // 4
    # Characters, the absolute space and a sentinel, as Windows' tools write them.
    table_entries = len(rows) + 2
    table = 148 if version == 0x300 else 118
    entry = 6 if version == 0x300 else 4
    bits = table + table_entries * entry
    columns = [(width + 7) // 8 for width in (*widths, absolute_space)]
    face_offset = bits + sum(columns) * height
    size = face_offset + len(face) + 1
    fixed = len(set(widths)) == 1
    points = ((height - internal_leading - external_leading) * 72 + resolution // 2) // resolution
    header = pack(
        "<HI60sHHHHHHHBBBHBHHBHHBBBBHIIIIB",
        version,
        size,
        copyright,
        0,
        points,
        resolution,
        resolution,
        ascent,
        internal_leading,
        external_leading,
        italic,
        underline,
        strikeout,
        weight,
        charset,
        widths[0] if fixed else 0,
        height,
        pitch_and_family,
        round(sum(widths) / len(widths)),
        max(widths),
        first,
        last,
        default - first,
        break_char - first,
        (sum(columns) + 1) & ~1,
        0,
        face_offset,
        0,
        bits,
        0,
    )
    if version == 0x300:
        flags = (0x10 | (1 if fixed else 2)) if flags is None else flags
        header += pack("<IHHHI16s", flags, 0, 0, 0, 0, b"")
    offsets, offset = [], bits
    for count in columns:
        offsets.append(offset)
        offset += count * height
    offsets.append(offset)
    layout = "<HI" if version == 0x300 else "<HH"
    entries = b"".join(pack(layout, width, at) for width, at in zip((*widths, absolute_space, 0), offsets, strict=True))
    data = bytearray()
    for glyph, width in zip((*rows, ["." * absolute_space] * height), (*widths, absolute_space), strict=True):
        for column in range((width + 7) // 8):
            for row in glyph:
                strip = row[column * 8 : column * 8 + 8].ljust(8, ".")
                data.append(int(strip.replace("#", "1").replace(".", "0"), 2))
    return header + entries + bytes(data) + face.encode("latin-1") + b"\0"


def fon_bytes(fonts, *, module=FAMILY):
    """An NE font module holding FNT resources, laid out as Windows' font tools do."""
    names = []
    for font in fonts:
        face_offset = int.from_bytes(font[105:109], "little")
        names.append(font[face_offset : font.index(b"\0", face_offset)])
    points = [int.from_bytes(font[68:70], "little") for font in fonts]
    resident = module.encode("latin-1").replace(b" ", b"")[:8].upper()
    description = b"FONTRES 100,%d,%d : %s %s" % (
        RESOLUTION,
        RESOLUTION,
        names[0],
        b",".join(b"%d" % p for p in dict.fromkeys(points)),
    )
    stub = bytearray(64)
    stub[0:2] = b"MZ"
    stub[0x3C:0x40] = pack("<I", 64)
    resource_table = 64
    # Alignment shift, FONTDIR type and entry, FONT type and entries, terminator, FONTDIR name.
    resource_len = 2 + 8 + 12 + 8 + 12 * len(fonts) + 8 + 8
    resident_off = resource_table + resource_len
    module_ref = resident_off + len(resident) + 4
    nonresident = 64 + module_ref + 2
    fontdir = b"".join(
        pack("<H", 0x50 + i) + font[:109] + bytes(4) + b"\0" + name + b"\0"
        for i, (font, name) in enumerate(zip(fonts, names, strict=True))
    )
    fontdir = pack("<H", len(fonts)) + fontdir
    fontdir_off = (nonresident + len(description) + 4 + 15) & ~15
    font_off = (fontdir_off + len(fontdir) + 15) & ~15
    header = pack(
        "<2sBBHHIHHHHIIHHHHHHHHIHHHBBHHHH",
        b"NE",
        5,
        1,
        module_ref,
        0,
        0,
        0x8300,  # Library module, GUI application.
        0,
        0,
        0,
        0,
        0,
        0,
        0,
        len(description) + 4,
        64,
        resource_table,
        resident_off,
        module_ref,
        module_ref,
        nonresident,
        0,
        4,  # Resource alignment shift.
        0,
        2,  # Windows.
        0,
        0,
        0,
        0,
        0x400,
    )
    table = pack("<H", 4)
    table += pack("<HHI", 0x8007, 1, 0)
    table += pack("<HHHHHH", fontdir_off >> 4, (len(fontdir) + 15) >> 4, 0x50, resident_off - 8 - 64, 0, 0)
    table += pack("<HHI", 0x8008, len(fonts), 0)
    offset = font_off
    for i, font in enumerate(fonts):
        length = (len(font) + 15) & ~15
        table += pack("<HHHHHH", offset >> 4, length >> 4, 0x1030, 0x8050 + i, 0, 0)
        offset += length
    table += pack("<HHI", 0, 0, 0)
    table += b"\x07FONTDIR"
    names_table = bytes([len(resident)]) + resident + bytes(5)
    names_table += bytes([len(description)]) + description + b"\0"
    module = bytearray(stub + header + table + names_table + bytes(2))

    def align():
        module.extend(bytes(-len(module) % 16))

    align()
    if len(module) != fontdir_off:
        raise AssertionError("FONTDIR offset mismatch")
    module += fontdir
    align()
    for font in fonts:
        module += font
        align()
    return bytes(module)


def font_bytes():
    return fon_bytes(
        [
            fnt_bytes(strike_glyphs(height, ascent, leading), ascent=ascent, internal_leading=leading)
            for height, ascent, leading in STRIKES
        ]
    )


def ladder_bytes():
    """Every probe-only face in one font module."""
    return fon_bytes(
        [
            fnt_bytes(
                strike_glyphs(height, ascent, leading),
                face=family,
                ascent=ascent,
                internal_leading=leading,
                weight=LIGHT_WEIGHT if family == LIGHT_FAMILY else 400,
            )
            for family in (*LADDER_FAMILIES, TALL_FAMILY, LIGHT_FAMILY)
            for height, ascent, leading in ladder_strikes(family)
        ],
        module=LADDER_FAMILIES[0],
    )


def main():
    FONT_PATH.write_bytes(font_bytes())


if __name__ == "__main__":
    main()
