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
# Probe-only faces with the controlled strikes in other forms: fixed pitch,
# version 3.0 and 1.0 resources, ABC-spaced and colour version 3.0 flags,
# other device resolutions, two strikes of one cell height, and another
# break character.
FIXED_FAMILY = "Pillow WMF Raster Fixed"
V3_FAMILY = "Pillow WMF Raster V3"
V1_FAMILY, V1_FIXED_FAMILY = "Pillow WMF Raster V1", "Pillow WMF Raster V1 Fixed"
ABC_FAMILY, COLOUR_FAMILY = "Pillow WMF Raster ABC", "Pillow WMF Raster Colour"
EGA_FAMILY, LARGE_FAMILY = "Pillow WMF Raster EGA", "Pillow WMF Raster Large"
MIXED_FAMILY, BREAK_FAMILY = "Pillow WMF Raster Mixed", "Pillow WMF Raster Break"
# Strikes digitized for non-square pixels: 96x48 (CGA) and 72x96 (wide),
# and faces mixing a square 14 pixel strike with a non-square 19 pixel one.
CGA_FAMILY, WIDE_FAMILY = "Pillow WMF Raster CGA", "Pillow WMF Raster Wide"
MIXED_CGA_FAMILY, MIXED_WIDE_FAMILY = "Pillow WMF Raster Mixed CGA", "Pillow WMF Raster Mixed Wide"
# Faces whose default character is inside the range, one past its end and far
# past it (0xB0); each glyph draws its code, so a drawing names every glyph it
# holds, and the break character is neither end of the range. File name ->
# family, first and last codes, default and break characters. The first
# three are test/fonts/defaults.fon; the rest are probe-only: a default past
# the range whose stored offset is itself a code in it, one whose offset is
# past the range too, one whose offset is below the range, and one whose sum
# passes 0xFF.
DEFAULT_FAMILIES = {
    "default-inside.fon": ("Pillow WMF Raster Barcode", FIRST, LAST, LAST, 0x7C),
    "default-past.fon": ("Pillow WMF Raster Past", FIRST, LAST, LAST + 1, 0x7C),
    "default-outside.fon": ("Pillow WMF Raster Outside", FIRST, LAST, 0xB0, 0x7C),
    "default-shifted.fon": ("Pillow WMF Raster Shifted", 0x30, LAST, 0xA0, 0x7C),
    "default-above.fon": ("Pillow WMF Raster Above", 0x30, LAST, 0xF0, 0x7C),
    "default-below.fon": ("Pillow WMF Raster Below", 0x41, 0x5A, 0x71, 0x5A),
    "default-wrap.fon": ("Pillow WMF Raster Wrap", FIRST, 0xFF, 0x110, 0x7C),
}
FIXED_PITCH_FAMILY = 0x30  # FF_MODERN with the variable-pitch bit clear.
DFF_ABCPROPORTIONAL, DFF_16COLOR = 0x08, 0x20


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


def barcode_glyphs(first=FIRST, last=LAST, height=14, ascent=11, leading=2):
    """Byte code -> rows: a stem, then the code's bits along the baseline, most significant first."""
    top, base = leading, ascent - 1
    return {
        code: glyph_rows(
            10 + code % 3,
            height,
            {(0, y) for y in range(top, base + 1)} | {(1 + bit, base) for bit in range(8) if code >> 7 - bit & 1},
        )
        for code in range(first, last + 1)
    }


def fixed_glyphs(height, ascent, leading):
    """The strike's glyphs padded or cut to one width, that of ``A``."""
    glyphs = strike_glyphs(height, ascent, leading)
    width = len(glyphs[ord("A")][0])
    return {code: [row[:width].ljust(width, ".") for row in rows] for code, rows in glyphs.items()}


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
    horizontal_resolution=None,
    copyright=b"CC0 1.0 test geometry",
    flags=None,
):
    """A version 2.0 or 3.0 FNT resource from byte code -> '#'/'.' rows.

    ``resolution`` is the vertical one, and the horizontal one unless given.
    Version 3.0 entries carry ABC spaces (none before or after the glyph)
    when ``flags`` asks for ABC spacing.
    """
    horizontal_resolution = resolution if horizontal_resolution is None else horizontal_resolution
    rows = [glyphs[code] for code in range(first, last + 1)]
    height = len(rows[0])
    widths = [len(glyph[0]) if glyph else 0 for glyph in rows]
    if any(len(glyph) != height for glyph in rows):
        raise ValueError("Every glyph must be one cell high")
    absolute_space = (height + 3) // 4
    # Characters, the absolute space and a sentinel, as Windows' tools write them.
    table_entries = len(rows) + 2
    abc = version == 0x300 and flags is not None and flags & 0x0C
    table = 148 if version == 0x300 else 118
    entry = 18 if abc else 6 if version == 0x300 else 4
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
        horizontal_resolution,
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
    entries = b"".join(
        pack(layout, width, at) + (pack("<iii", 0, width << 16, 0) if abc else b"")
        for width, at in zip((*widths, absolute_space, 0), offsets, strict=True)
    )
    data = bytearray()
    for glyph, width in zip((*rows, ["." * absolute_space] * height), (*widths, absolute_space), strict=True):
        for column in range((width + 7) // 8):
            for row in glyph:
                strip = row[column * 8 : column * 8 + 8].ljust(8, ".")
                data.append(int(strip.replace("#", "1").replace(".", "0"), 2))
    return header + entries + bytes(data) + face.encode("latin-1") + b"\0"


def fnt_v1_bytes(glyphs, *, face, ascent, internal_leading, pitch_and_family=0x21):
    """A version 1.0 raster FNT resource: one row-major bitmap of every glyph.

    A proportional font's table holds the bit offset of each glyph in a row,
    with a final empty glyph and the end of the row.
    """
    rows = [glyphs[code] for code in range(FIRST, LAST + 1)]
    height = len(rows[0])
    widths = [len(glyph[0]) for glyph in rows]
    fixed = not pitch_and_family & 1
    offsets = [0]
    for width in (*widths, 0):
        offsets.append(offsets[-1] + width)
    width_bytes = (offsets[-1] + 15) // 16 * 2
    table = b"" if fixed else pack(f"<{len(offsets)}H", *offsets)
    bits = 117 + len(table)
    face_offset = bits + width_bytes * height
    points = ((height - internal_leading) * 72 + RESOLUTION // 2) // RESOLUTION
    header = pack(
        "<HI60sHHHHHHHBBBHBHHBHHBBBBHIIII",
        0x100,
        face_offset + len(face) + 1,
        b"CC0 1.0 test geometry",
        0,
        points,
        RESOLUTION,
        RESOLUTION,
        ascent,
        internal_leading,
        0,
        0,
        0,
        0,
        400,
        0,
        widths[0] if fixed else 0,
        height,
        pitch_and_family,
        round(sum(widths) / len(widths)),
        max(widths),
        FIRST,
        LAST,
        DEFAULT - FIRST,
        0x20 - FIRST,
        width_bytes,
        0,
        face_offset,
        0,
        bits,
    )
    bitmap = bytearray()
    for y in range(height):
        line = "".join(glyph[y] for glyph in rows).ljust(width_bytes * 8, ".")
        bitmap += bytes(int(line[i : i + 8].replace("#", "1").replace(".", "0"), 2) for i in range(0, len(line), 8))
    return header + table + bytes(bitmap) + face.encode("latin-1") + b"\0"


def fon_bytes(fonts, *, module=FAMILY, description=None):
    """An NE font module holding FNT resources, laid out as Windows' font tools do.

    ``description`` replaces the module description raster modules carry.
    """
    names = []
    for font in fonts:
        face_offset = int.from_bytes(font[105:109], "little")
        names.append(font[face_offset : font.index(b"\0", face_offset)])
    points = [int.from_bytes(font[68:70], "little") for font in fonts]
    resident = module.encode("latin-1").replace(b" ", b"")[:8].upper()
    description = description or b"FONTRES 100,%d,%d : %s %s" % (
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


def pe_bytes(fonts, *, identifiers=None, plus=False):
    """A resource-only PE module holding FNT resources; PE32+ with ``plus``."""
    identifiers = identifiers or range(1, len(fonts) + 1)
    entries = sorted(zip(identifiers, fonts, strict=True), key=lambda entry: entry[0])
    section, file_start = 0x1000, 0x200
    count = len(entries)
    names = 24  # The root directory and its one entry.
    languages = names + 16 + 8 * count
    leaves = languages + 24 * count
    offset = leaves + 16 * count
    directory = pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + pack("<II", 8, 0x80000000 | names)
    directory += pack("<IIHHHH", 0, 0, 0, 0, 0, count)
    directory += b"".join(
        pack("<II", identifier, 0x80000000 | languages + 24 * index) for index, (identifier, _) in enumerate(entries)
    )
    for index in range(count):
        directory += pack("<IIHHHH", 0, 0, 0, 0, 0, 1) + pack("<II", 0x409, leaves + 16 * index)
    data = b""
    for _, font in entries:
        directory += pack("<IIII", section + offset + len(data), len(font), 0, 0)
        data += font + bytes(-len(font) % 8)
    resources = directory + data
    raw = len(resources) + -len(resources) % 0x200
    magic, machine, optional = (0x20B, 0x8664, 240) if plus else (0x10B, 0x14C, 224)
    header = pack("<HBBIIIII", magic, 14, 0, 0, raw, 0, 0, section)
    header += pack("<Q", 0x180000000) if plus else pack("<II", section, 0x10000000)
    header += pack("<IIHHHHHHIIIIHH", 0x1000, 0x200, 6, 0, 0, 0, 6, 0, 0, 0x2000 + (raw & ~0xFFF), 0x200, 0, 2, 0x540)
    header += pack("<QQQQ" if plus else "<IIII", 0x100000, 0x1000, 0x100000, 0x1000) + pack("<II", 0, 16)
    header += pack("<IIIIII", 0, 0, 0, 0, section, len(resources)) + bytes(8 * 13)
    if len(header) != optional:
        raise AssertionError("PE optional header size")
    stub = bytearray(64)
    stub[0:2], stub[0x3C:0x40] = b"MZ", pack("<I", 64)
    module = bytes(stub) + b"PE\0\0" + pack("<HHIIIHH", machine, 1, 0, 0, 0, optional, 0x2022 if plus else 0x2102)
    module += header + pack("<8sIIIIIIHHI", b".rsrc", len(resources), section, raw, file_start, 0, 0, 0, 0, 0x40000040)
    return module.ljust(file_start, b"\0") + resources.ljust(raw, b"\0")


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


def variant_modules():
    """Probe-only font modules by file name; formats native GDI may refuse stand alone."""

    def strikes(family, glyphs=strike_glyphs, **options):
        return [
            fnt_bytes(glyphs(height, ascent, leading), face=family, ascent=ascent, internal_leading=leading, **options)
            for height, ascent, leading in STRIKES
        ]

    def v1(family, glyphs, pitch_and_family):
        return fon_bytes(
            [
                fnt_v1_bytes(
                    glyphs(height, ascent, leading),
                    face=family,
                    ascent=ascent,
                    internal_leading=leading,
                    pitch_and_family=pitch_and_family,
                )
                for height, ascent, leading in STRIKES
            ],
            module=family,
        )

    mixed = [
        fnt_bytes(strike_glyphs(14, 11, 2), face=MIXED_FAMILY, ascent=11, internal_leading=2),
        fnt_bytes(
            strike_glyphs(14, 12, 4),
            face=MIXED_FAMILY,
            ascent=12,
            internal_leading=4,
            resolution=72,
            horizontal_resolution=96,
        ),
        fnt_bytes(
            strike_glyphs(19, 15, 3),
            face=MIXED_FAMILY,
            ascent=15,
            internal_leading=3,
            resolution=72,
            horizontal_resolution=96,
        ),
        fnt_bytes(
            strike_glyphs(11, 9, 2),
            face=MIXED_FAMILY,
            ascent=9,
            internal_leading=2,
            resolution=120,
            horizontal_resolution=120,
        ),
    ]
    return {
        "variants.fon": fon_bytes(
            strikes(FIXED_FAMILY, fixed_glyphs, pitch_and_family=FIXED_PITCH_FAMILY)
            + strikes(V3_FAMILY, version=0x300)
            + strikes(EGA_FAMILY, resolution=72, horizontal_resolution=96)
            + strikes(LARGE_FAMILY, resolution=120, horizontal_resolution=120)
            + strikes(BREAK_FAMILY, break_char=ord("|")),
            module=FIXED_FAMILY,
        ),
        "mixed.fon": fon_bytes(mixed, module=MIXED_FAMILY),
        "v1.fon": v1(V1_FAMILY, strike_glyphs, 0x21),
        "v1fixed.fon": v1(V1_FIXED_FAMILY, fixed_glyphs, FIXED_PITCH_FAMILY),
        "abc.fon": fon_bytes(strikes(ABC_FAMILY, version=0x300, flags=0x10 | DFF_ABCPROPORTIONAL), module=ABC_FAMILY),
        "colour.fon": fon_bytes(strikes(COLOUR_FAMILY, version=0x300, flags=DFF_16COLOR | 0x02), module=COLOUR_FAMILY),
        "aspect.fon": fon_bytes(
            strikes(CGA_FAMILY, resolution=48, horizontal_resolution=96)
            + strikes(WIDE_FAMILY, resolution=96, horizontal_resolution=72)
            + [
                fnt_bytes(strike_glyphs(14, 11, 2), face=MIXED_CGA_FAMILY, ascent=11, internal_leading=2),
                fnt_bytes(
                    strike_glyphs(19, 15, 3),
                    face=MIXED_CGA_FAMILY,
                    ascent=15,
                    internal_leading=3,
                    resolution=48,
                    horizontal_resolution=96,
                ),
                fnt_bytes(strike_glyphs(14, 11, 2), face=MIXED_WIDE_FAMILY, ascent=11, internal_leading=2),
                fnt_bytes(
                    strike_glyphs(19, 15, 3),
                    face=MIXED_WIDE_FAMILY,
                    ascent=15,
                    internal_leading=3,
                    resolution=96,
                    horizontal_resolution=72,
                ),
            ],
            module=CGA_FAMILY,
        ),
    }


def default_fnt(family, first, last, default, break_char):
    """One 14 pixel strike of barcode glyphs."""
    return fnt_bytes(
        barcode_glyphs(first, last),
        face=family,
        ascent=11,
        internal_leading=2,
        first=first,
        last=last,
        default=default,
        break_char=break_char,
    )


def default_modules():
    """Font modules of one face each, by file name, each with its own default character."""
    return {name: fon_bytes([default_fnt(*font)], module=font[0]) for name, font in DEFAULT_FAMILIES.items()}


def main():
    FONT_PATH.write_bytes(font_bytes())


if __name__ == "__main__":
    main()


# Scales a GM_COMPATIBLE EMF text record carries, and the playback canvas.
RECORDED_SCALES = (100 * 271 / 1024, 100 * 203 / 768)
METAFILE_SIZE, METAFILE_ORIGIN = (640, 240), (16, 24)
METAFILE_TEXT = "AB| \xc0B"


def emf_text_bytes(font=None, *, scales=RECORDED_SCALES, mode=1, stock=None, zoom=1):
    """An EMF drawing the probe text at (16, 24) on a 640x240 frame.

    ``font`` holds LOGFONT fields for the controlled face; ``stock`` selects
    a stock object instead; neither leaves the playback DC's font. A
    ``zoom`` frame is that many times smaller, so playback enlarges it.
    """
    from pillow_wmf.emf import Metafile, fixed, text, variable
    from pillow_wmf.emf.objects import LogFont
    from pillow_wmf.emf.recorder import FONT_EXTENSION
    from pillow_wmf.mapping import REFERENCE_DEVICE

    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    width, height = METAFILE_SIZE
    frame = (0, 0, round(width * mm_x * 100 / pixels_x / zoom), round(height * mm_y * 100 / pixels_y / zoom))
    records = [fixed.SetBkColor(0xC0C0C0)]
    if font is not None:
        fields = {"weight": 400, **font}
        face = fields.pop("face", FAMILY).encode("utf-16-le").ljust(64, b"\0")
        records += [variable.ExtCreateFontIndirectW(1, LogFont(**fields, face_name=face), FONT_EXTENSION)]
        records += [fixed.SelectObject(1)]
    elif stock is not None:
        records += [fixed.SelectObject(0x80000000 | stock)]
    data = METAFILE_TEXT.encode("utf-16-le")
    start = 8 + 52 + 16
    blob = data + bytes(-len(data) % 4)
    x, y = METAFILE_ORIGIN
    records += [
        text.ExtTextOutW((0, 0, -1, -1), mode, *scales, x, y, len(data) // 2, start, 0, (0, 0, -1, -1), 0, blob)
    ]
    bounds = (0, 0, width // zoom - 1, height // zoom - 1)
    return Metafile.build(records, frame=frame, bounds=bounds).to_bytes()


def wmf_text_bytes():
    """A WMF drawing the probe text at (16, 24) with the playback DC's font."""
    from verbatim_recorder import EagerRecorder as Recorder

    recorder = Recorder()
    recorder.set_background_color(0xC0C0C0)
    recorder.text_out(*METAFILE_ORIGIN, METAFILE_TEXT.encode("cp1252"))
    return recorder.to_bytes()


def metafile_cases():
    """Name -> (kind, bytes) of the EMF and WMF probe cases."""
    ex, ey = RECORDED_SCALES
    even = (ex, ex)
    cases = {
        "emf-scales-even": emf_text_bytes({"height": 14}, scales=even),
        "emf-scales-recorded": emf_text_bytes({"height": 14}),
        "emf-scales-zero": emf_text_bytes({"height": 14}, scales=(0.0, 0.0)),
        "emf-scales-tall": emf_text_bytes({"height": 14}, scales=(ex, 2 * ex)),
        "emf-scales-wide": emf_text_bytes({"height": 14}, scales=(2 * ex, ex)),
        "emf-scales-three-halves": emf_text_bytes({"height": 14}, scales=(ex, 1.5 * ex)),
        "emf-scales-two-thirds": emf_text_bytes({"height": 14}, scales=(1.5 * ex, ex)),
        "emf-scales-tall-width-6": emf_text_bytes({"height": 14, "width": 6}, scales=(ex, 2 * ex)),
        "emf-scales-wide-width-6": emf_text_bytes({"height": 14, "width": 6}, scales=(2 * ex, ex)),
        "emf-scales-recorded-width-6": emf_text_bytes({"height": 14, "width": 6}),
        "emf-scales-tall-styled": emf_text_bytes(
            {"height": 14, "weight": 700, "italic": 1, "underline": 1, "strikeout": 1}, scales=(ex, 2 * ex)
        ),
        "emf-scales-tall-advanced": emf_text_bytes({"height": 14}, scales=(ex, 2 * ex), mode=2),
        "emf-nofont": emf_text_bytes(),
        "emf-stock-13": emf_text_bytes(stock=13),
        "emf-stock-17": emf_text_bytes(stock=17),
    }
    cases |= {
        "emf-zoom-2": emf_text_bytes({"height": 14}, zoom=2),
        "emf-zoom-2-stock-13": emf_text_bytes(stock=13, zoom=2),
        "emf-zoom-2-nofont": emf_text_bytes(zoom=2),
        "emf-zoom-2-stock-17": emf_text_bytes(stock=17, zoom=2),
    }
    result = {name: ("emf", data) for name, data in cases.items()}
    result["wmf-nofont"] = ("wmf", wmf_text_bytes())
    return result
