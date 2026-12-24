"""Features that real metafiles use, each built from scratch on a small sheet.

The WMF sheets cover COLORREF high bytes in every colour role, reflected and
zero extents, MM_LOMETRIC device-independent bitmaps, binary raster modes,
transfers with common ternary raster operations, background modes, records
that playback accepts without drawing, and old header fields. The EMF sheets
cover DIB pattern brushes, records that playback accepts without drawing and
header framing. Channels are 0 or 255, and a shape follows each record that
has no picture of its own, so that playback is seen to continue.
"""

import struct
from dataclasses import replace

from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf import Metafile
from pillow_wmf.bitmap import encode_dib
from pillow_wmf.emf import Metafile as EnhancedMetafile
from pillow_wmf.emf import bitmaps, fixed, variable
from pillow_wmf.mapping import REFERENCE_DEVICE
from pillow_wmf.wmf import fixed as wmf_fixed
from pillow_wmf.wmf.objects import Palette

BLACK, WHITE, RED, GREEN, BLUE = 0x000000, 0xFFFFFF, 0x0000FF, 0x00FF00, 0xFF0000
YELLOW, MAGENTA, CYAN = 0x00FFFF, 0xFF00FF, 0xFFFF00
PS_SOLID, PS_DASH, PS_DOT, PS_NULL = 0, 1, 2, 5
BS_SOLID, BS_HATCHED = 0, 2
HS_FDIAGONAL, HS_BDIAGONAL = 2, 3
TRANSPARENT, OPAQUE = 1, 2
SRCCOPY, SRCAND, MERGEPAINT, PATINVERT, DPA, PATCOPY = 0xCC0020, 0x8800C6, 0xBB0226, 0x5A0049, 0xA000C9, 0xF00021
MFCOMMENT = 15
# The high bytes of COLORREFs as files carry them: RGB, PALETTERGB and leftovers.
HIGH_BYTES = (0x00, 0x02, 0x30, 0x77, 0xFF)
CLR_INVALID = 0xFFFFFFFF
# An 8x8 mask whose quadrants differ: a frame, a diagonal and a solid corner.
MASK = tuple(int(x in (0, 7) or y in (0, 7) or x == y or (x >= 5 and y >= 5)) for y in range(8) for x in range(8))


def mono_dib(colors=((0, 0, 0), (255, 255, 255)), *, top_down=False):
    return encode_dib(8, 8, MASK, depth=1, colors=colors, top_down=top_down)


def rgb_dib():
    """An 8x8 24-bit DIB of four coloured quadrants with a white diagonal."""
    quadrants = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0))
    samples = []
    for y in range(8):
        for x in range(8):
            r, g, b = (255, 255, 255) if x == y else quadrants[(y >= 4) * 2 + (x >= 4)]
            samples.append(r << 16 | g << 8 | b)
    return encode_dib(8, 8, samples, depth=24)


def stripes(r, colors=(BLACK, WHITE, MAGENTA), width=6):
    """Vertical stripes over the canvas, so each cell meets every destination colour."""
    r.select_object(r.create_pen(PS_NULL, 0, 0))
    brushes = [r.create_brush(BS_SOLID, color, 0) for color in colors]
    for index in range(-(-128 // width)):
        r.select_object(brushes[index % len(brushes)])
        r.rectangle(index * width, 0, index * width + width + 1, 129)


def colorref_sheet(palette):
    """Rows of one high byte, then CLR_INVALID; columns of the roles a COLORREF plays.

    Columns: a solid brush, a pen, the background behind an opaque hatch and
    behind dots, the text and background colours that a black and white DIB
    takes in DIBSTRETCHBLT, and SetPixel.
    """
    r = Recorder()
    if palette:
        r.select_palette(r.create_palette(Palette(entries=((0, 255, 255, 0), (255, 255, 0, 0)))))
    mono = mono_dib()
    rows = [{role: high << 24 | low for role, low in ROLES.items()} for high in HIGH_BYTES]
    rows.append(dict.fromkeys(ROLES, CLR_INVALID))
    for row, colors in enumerate(rows):
        y = 4 + row * 20
        r.select_object(r.create_pen(PS_NULL, 0, 0))
        r.select_object(r.create_brush(BS_SOLID, colors["brush"], 0))
        r.rectangle(4, y, 20, y + 15)
        r.select_object(r.create_pen(PS_SOLID, 3, colors["pen"]))
        r.move_to(24, y + 2)
        r.line_to(40, y + 2)
        r.select_object(r.create_pen(PS_SOLID, 0, colors["pen"]))
        r.move_to(24, y + 9)
        r.line_to(40, y + 13)
        r.set_background_mode(OPAQUE)
        r.set_background_color(colors["background"])
        r.select_object(r.create_pen(PS_NULL, 0, 0))
        r.select_object(r.create_brush(BS_HATCHED, BLACK, HS_FDIAGONAL))
        r.rectangle(44, y, 60, y + 15)
        r.select_object(r.create_pen(PS_DOT, 1, BLACK))
        for line in range(0, 14, 3):
            r.move_to(64, y + line)
            r.line_to(81, y + line)
        r.set_text_color(colors["text"])
        r.dib_stretch_blt(84, y, 16, 14, 0, 0, 8, 8, SRCCOPY, mono)
        r.set_background_mode(TRANSPARENT)
        for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1), (6, 6), (7, 7)):
            r.set_pixel(104 + dx * 2, y + dy * 2, colors["pixel"])
    return r


ROLES = {"brush": RED, "pen": BLUE, "background": GREEN, "text": MAGENTA, "pixel": YELLOW}


def figure(r):
    """An asymmetric figure in logical units 0..60, showing which way each axis runs."""
    r.select_object(r.create_pen(PS_NULL, 0, 0))
    r.select_object(r.create_brush(BS_SOLID, RED, 0))
    r.rectangle(4, 4, 28, 18)
    r.select_object(r.create_brush(BS_HATCHED, BLACK, HS_FDIAGONAL))
    r.rectangle(32, 4, 60, 28)
    r.select_object(r.create_pen(PS_SOLID, 3, BLUE))
    r.select_object(r.create_brush(BS_SOLID, GREEN, 0))
    r.ellipse(34, 36, 58, 56)
    r.polyline(((4, 36), (4, 56), (24, 56)))
    r.dib_bit_blt(8, 22, 8, 8, 0, 0, SRCCOPY, rgb_dib())
    r.set_pixel(0, 0, BLACK)
    r.set_pixel(60, 0, BLUE)


def extents_sheet():
    """Four quadrants: window extents (+x, -y) and (-x, +y), then zero extents that are refused."""
    r = Recorder()
    r.set_map_mode(8)
    for window, viewport_origin, refused in (
        ((64, -64), (0, 63), ()),
        ((-64, 64), (127, 0), ()),
        ((64, 64), (0, 64), (("window", 0, 0), ("window", 0, 64), ("window", 64, 0))),
        ((64, -64), (64, 127), (("viewport", 0, 0), ("viewport", 0, 64), ("viewport", 64, 0))),
    ):
        r.save_dc()
        r.set_window_extent(*window)
        r.set_viewport_extent(64, 64)
        r.set_viewport_origin(*viewport_origin)
        for kind, x, y in refused:
            (r.set_window_extent if kind == "window" else r.set_viewport_extent)(x, y)
        figure(r)
        r.restore_dc(-1)
    return r


def lometric_sheet():
    """SetDIBitsToDevice of 1-bit DIBs in MM_LOMETRIC, with StretchDIBits of the same for scale."""
    r = Recorder()
    r.set_map_mode(2)
    r.set_viewport_origin(0, 0)
    sources = (
        mono_dib(),
        mono_dib(top_down=True),
        mono_dib(((255, 255, 255), (0, 0, 0))),
        mono_dib(((255, 0, 0), (0, 0, 255))),
    )
    for index, source in enumerate(sources):
        x = 13 + index * 82
        r.set_dib_to_device(x, -13, 8, 8, 0, 0, 0, 8, 0, source)
        r.set_dib_to_device(x, -50, 6, 5, 1, 2, 0, 8, 0, source)
        # Upward logical heights: a negative one keeps the picture upright, a positive one turns it over.
        r.stretch_dib(x, -80, 42, -42, 0, 0, 8, 8, SRCCOPY, 0, source)
        r.stretch_dib(x, -180, 42, 42, 0, 0, 8, 8, SRCCOPY, 0, source)
    r.set_pixel(320, -320, BLUE)
    return r


def rop2_sheet():
    """R2_BLACK, R2_MASKNOTPEN, R2_MASKPEN, R2_NOTXORPEN and R2_NOP, then R2_COPYPEN, over stripes.

    Each row draws a cosmetic line, a wide line, a filled rectangle without
    an outline and an outlined one with a yellow pen and brush.
    """
    r = Recorder()
    stripes(r)
    pen, wide = r.create_pen(PS_SOLID, 0, YELLOW), r.create_pen(PS_SOLID, 5, YELLOW)
    null = r.create_pen(PS_NULL, 0, 0)
    r.select_object(r.create_brush(BS_SOLID, YELLOW, 0))
    for row, mode in enumerate((1, 3, 9, 10, 11, 13)):
        y = 3 + row * 21
        r.set_rop2(mode)
        r.select_object(pen)
        r.move_to(2, y)
        r.line_to(126, y)
        r.select_object(wide)
        r.move_to(4, y + 6)
        r.line_to(60, y + 6)
        r.select_object(null)
        r.rectangle(66, y + 3, 125, y + 10)
        r.select_object(pen)
        r.rectangle(4, y + 11, 125, y + 19)
    return r


def blit_sheet():
    """Ternary raster operations that real files use, over stripes and with a yellow brush.

    Rows: SRCAND through StretchDIBits and through DIBStretchBlt, each from a
    1-bit and a 24-bit source enlarged two times, then reduced; MERGEPAINT
    through DIBBitBlt; PATINVERT and DPa through DIBBitBlt, with a source
    and without one.
    """
    r = Recorder()
    stripes(r)
    r.select_object(r.create_brush(BS_SOLID, YELLOW, 0))
    mono, rgb = mono_dib(), rgb_dib()
    for column, source in enumerate((mono, rgb)):
        x = 4 + column * 64
        r.stretch_dib(x, 4, 16, 16, 0, 0, 8, 8, SRCAND, 0, source)
        r.dib_stretch_blt(x + 20, 4, 16, 16, 0, 0, 8, 8, SRCAND, source)
        r.stretch_dib(x + 40, 4, 4, 4, 0, 0, 8, 8, SRCAND, 0, source)
        r.dib_stretch_blt(x + 48, 4, 4, 4, 0, 0, 8, 8, SRCAND, source)
        r.dib_bit_blt(x, 26, 8, 8, 0, 0, MERGEPAINT, source)
        r.dib_stretch_blt(x + 12, 26, 16, 16, 0, 0, 8, 8, MERGEPAINT, source)
    for row, rop in enumerate((PATINVERT, DPA)):
        y = 50 + row * 30
        r.dib_bit_blt(4, y, 24, 24, 0, 0, rop, None)
        r.dib_bit_blt(32, y, 8, 8, 0, 0, rop, mono)
        r.dib_bit_blt(44, y, 8, 8, 0, 0, rop, rgb)
        r.select_object(r.create_brush(BS_HATCHED, BLUE, HS_BDIAGONAL))
        r.set_background_color(GREEN)
        r.dib_bit_blt(64, y, 24, 24, 0, 0, rop, None)
        r.dib_bit_blt(92, y, 8, 8, 0, 0, rop, rgb)
        r.select_object(r.create_brush(BS_SOLID, YELLOW, 0))
    r.set_pixel(127, 127, BLUE)
    return r


def background_sheet():
    """Background modes 1, 2 and 65535 with forward and backward diagonal hatches, dashes and dots."""
    r = Recorder()
    r.select_object(r.create_pen(PS_NULL, 0, 0))
    r.select_object(r.create_brush(BS_SOLID, RED, 0))
    r.rectangle(0, 0, 129, 129)
    r.set_background_color(GREEN)
    for row, mode in enumerate((TRANSPARENT, OPAQUE, 65535)):
        y = 4 + row * 42
        r.set_background_mode(mode)
        r.select_object(r.create_pen(PS_NULL, 0, 0))
        for column, hatch in enumerate((HS_FDIAGONAL, HS_BDIAGONAL)):
            r.select_object(r.create_brush(BS_HATCHED, BLACK, hatch))
            r.rectangle(4 + column * 34, y, 35 + column * 34, y + 35)
        for column, style in enumerate((PS_DASH, PS_DOT)):
            r.select_object(r.create_pen(style, 1, BLUE))
            for line in range(0, 35, 4):
                r.move_to(74 + column * 28, y + line)
                r.line_to(98 + column * 28, y + line + 1)
    return r


def comment_payloads():
    """Application comments shaped as programs write them, with invented contents."""
    yield b"AppsMFCC\x01\x00" + struct.pack("<II", 24, 24) + b"pillow-wmf\0\0" + bytes(range(12))
    yield b"TNPP" + struct.pack("<HH", 1, 8) + b"\x10\x20\x30\x40\x50\x60\x70\x80"
    yield b"MrEd" + struct.pack("<I", 3) + b"abc\0"
    yield b"Math" + bytes(5)
    yield from (bytes(range(1, 1 + length)) for length in range(4))


def records_sheet():
    """MFCOMMENT escapes that hold no embedded EMF, and SETRELABS, each followed by a square."""
    r = Recorder()
    r.select_object(r.create_pen(PS_SOLID, 0, BLACK))
    r.select_object(r.create_brush(BS_SOLID, BLUE, 0))
    steps = [("comment", payload) for payload in comment_payloads()]
    steps += [("relabs", struct.pack("<H", mode)) for mode in (1, 2, 0)] + [("relabs", b"")]
    for index, (kind, data) in enumerate(steps):
        if kind == "comment":
            r.escape(MFCOMMENT, data)
        else:
            # SETRELABS has no checked GDI call; files write it with a mode word or without.
            r.records.append(wmf_fixed.SetRelAbs(trailing=data))
        x, y = 4 + index % 4 * 31, 4 + index // 4 * 31
        r.rectangle(x, y, x + 26, y + 26)
    return r


class HeaderRecorder(Recorder):
    """A recorder whose header carries a given type and version."""

    def __init__(self, kind, version):
        super().__init__()
        self.kind, self.version = kind, version

    def metafile(self, *, placeable=None):
        metafile = Metafile.build(self.records, placeable=placeable, version=self.version)
        return replace(metafile, header=replace(metafile.header, type=self.kind))


def header_sheet(kind, version):
    r = HeaderRecorder(kind, version)
    r.select_object(r.create_pen(PS_SOLID, 3, BLUE))
    r.select_object(r.create_brush(BS_SOLID, RED, 0))
    r.rectangle(8, 8, 60, 40)
    r.select_object(r.create_brush(BS_HATCHED, BLACK, HS_BDIAGONAL))
    r.ellipse(64, 8, 120, 60)
    r.polyline(((8, 120), (8, 70), (60, 120)))
    r.set_pixel(127, 127, BLUE)
    return r


def cases():
    yield "usage-colorrefs", colorref_sheet(palette=False)
    yield "usage-colorrefs-palette", colorref_sheet(palette=True)
    yield "usage-extents", extents_sheet()
    yield "usage-lometric-dib", lometric_sheet()
    yield "usage-rop2", rop2_sheet()
    yield "usage-blits", blit_sheet()
    yield "usage-background-modes", background_sheet()
    yield "usage-records", records_sheet()
    yield "usage-header-version100", header_sheet(1, 0x0100)
    yield "usage-header-disk", header_sheet(2, 0x0300)
    yield "usage-header-version100-disk", header_sheet(2, 0x0100)


# EMF sheets on a 128-pixel frame of the reference device.
STOCK_NULL_PEN = 0x80000008


def emf_frame(size=128):
    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    return 0, 0, round(size * mm_x * 100 / pixels_x), round(size * mm_y * 100 / pixels_y)


def emf(records):
    return EnhancedMetafile.build(records, frame=emf_frame(), bounds=(0, 0, 127, 127))


def split(dib, bits_size):
    data = dib.data
    return data[:-bits_size], data[-bits_size:]


def pattern_sources():
    """(DIB header with table or masks, bits) of each pattern, in cell order."""
    samples32 = [
        ((0xFF0000, 0x00FF00, 0x0000FF, 0xFFFFFF)[(y >= 4) * 2 + (x >= 4)]) for y in range(8) for x in range(8)
    ]
    for colors, top_down in (
        (((0, 0, 0), (255, 255, 255)), False),
        (((255, 255, 255), (0, 0, 0)), False),
        (((0, 0, 0), (255, 255, 255)), True),
        (((255, 0, 0), (0, 0, 255)), False),
    ):
        yield split(mono_dib(colors, top_down=top_down), 32)
    for header_size, masks in (
        (40, (0xFF0000, 0xFF00, 0xFF)),
        (40, (0xFF, 0xFF00, 0xFF0000)),
        (124, (0xFF0000, 0xFF00, 0xFF)),
        (40, None),
    ):
        values = samples32
        if masks == (0xFF, 0xFF00, 0xFF0000):
            values = [(v & 0xFF) << 16 | v & 0xFF00 | v >> 16 for v in samples32]
        yield split(encode_dib(8, 8, values, depth=32, masks=masks, header_size=header_size), 256)


def emf_pattern_sheet():
    """1-bit DIB pattern brushes with RGB colour tables, and 32-bit ones with bit fields.

    Text and background colours are set to magenta and green, which no
    pattern holds. A solid cyan control brush follows each cell and stays
    selected, so a pattern that is not created draws cyan.
    """
    records = [
        fixed.SelectObject(STOCK_NULL_PEN),
        fixed.SetTextColor(MAGENTA),
        fixed.SetBkColor(GREEN),
        fixed.CreateBrushIndirect(1, BS_SOLID, CYAN, 0),
        fixed.SelectObject(1),
    ]
    for index, (head, bits) in enumerate(pattern_sources()):
        x, y = 2 + index % 2 * 64, 2 + index // 2 * 32
        offset = 8 + 24
        records += [
            bitmaps.CreateDIBPatternBrushPt(2, 0, offset, len(head), offset + len(head), len(bits), head + bits),
            fixed.SelectObject(2),
            fixed.Rectangle(x, y, x + 29, y + 22),
            fixed.Ellipse(x + 31, y, x + 61, y + 22),
            fixed.SelectObject(1),
            fixed.Rectangle(x, y + 24, x + 61, y + 30),
            fixed.DeleteObject(2),
        ]
    return emf(records)


def squares(index):
    x, y = 4 + index % 4 * 31, 4 + index // 4 * 31
    return fixed.Rectangle(x, y, x + 26, y + 26)


def emf_comment_sheet():
    """Private EMR_COMMENT records, of several lengths and identifiers, each followed by a square."""
    payloads = [
        b"MSOF" + bytes(range(16)),
        b"pwmf" + struct.pack("<II", 1, 2),
        struct.pack("<I", 0x80000001) + b"\x01\x02\x03\x04",
        b"",
        b"\x01",
        b"\x01\x02\x03",
        b"pwmf" + bytes(range(256)) * 2,
    ]
    records = [
        fixed.CreatePen(1, PS_SOLID, 0, 0, BLACK),
        fixed.SelectObject(1),
        fixed.CreateBrushIndirect(2, BS_SOLID, BLUE, 0),
        fixed.SelectObject(2),
    ]
    for index, payload in enumerate(payloads):
        records += [variable.Comment(payload), squares(index)]
    return emf(records)


def emf_shapes():
    return [
        fixed.CreatePen(1, PS_SOLID, 3, 0, BLUE),
        fixed.SelectObject(1),
        fixed.CreateBrushIndirect(2, BS_SOLID, RED, 0),
        fixed.SelectObject(2),
        fixed.Rectangle(8, 8, 60, 40),
        fixed.CreateBrushIndirect(3, BS_HATCHED, BLACK, HS_BDIAGONAL),
        fixed.SelectObject(3),
        fixed.Ellipse(64, 8, 120, 60),
        variable.Polyline16((0, 0, 0, 0), ((8, 120), (8, 70), (60, 120))),
        fixed.SetPixelV(127, 127, BLUE),
    ]


def emf_short_header():
    """An 88-byte header, without the extensions that give the size in micrometres."""
    metafile = emf(emf_shapes())
    metafile = replace(metafile, header=replace(metafile.header, extra=b""))
    return replace(metafile, header=metafile._canonical_header())


def emf_trailing():
    """Bytes after EOF that the header's size does not count."""
    return replace(emf(emf_shapes()), trailing=b"\0" * 16 + b"pillow-wmf trailer\0\0")


def emf_cases():
    yield "emf-usage-pattern-brushes", emf_pattern_sheet()
    yield "emf-usage-comments", emf_comment_sheet()
    yield "emf-usage-header-88", emf_short_header()
    yield "emf-usage-trailing", emf_trailing()
