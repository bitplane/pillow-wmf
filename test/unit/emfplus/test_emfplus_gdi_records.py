"""What GDI+ changes about a GDI record before GDI gets it."""

import struct

import pytest

from pillow_wmf import Limits
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emf import Metafile, UnknownRecord, bitmaps, fixed, variable
from pillow_wmf.emf.constants import RecordType
from pillow_wmf.emfplus import dib_scaling
from pillow_wmf.emfplus.dib import table_size
from pillow_wmf.emfplus.gdi_records import GdiRecords
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.paint import uses_source
from pillow_wmf.trace import TraceContext

DEVICE = ReferenceDevice((1280, 1024), (320, 256))
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
SRCCOPY, SRCINVERT, NOP = 0xCC0020, 0x660046, 0xAA0029
STOCK = 0x80000000
HALFTONE, COLORONCOLOR = 4, 3


def play(*records, strict=True, limit=None):
    """The calls for ``records`` alone, at one pixel to the unit, with the omissions."""
    metafile = Metafile.build(records, bounds=(0, 0, 100, 100), frame=(0, 0, 2500, 2500), device=DEVICE)
    context = TraceContext()
    if limit is not None:
        context.limits = Limits(max_bitmap_pixels=limit)
    playback = GdiRecords(metafile, context, strict=strict, rect=(0, 0, 100, 100))
    assert playback.begin()
    start = len(context.calls)
    for index, record in enumerate(records):
        assert playback.play_record(index, record)
    return [(call.name, call.kwargs) for call in context.calls[start:]], playback.omissions.result()


def calls(*records, name=None):
    found, _ = play(*records)
    return found if name is None else [arguments for called, arguments in found if called == name]


def scale(factor):
    return fixed.SetWorldTransform(factor, 0.0, 0.0, factor, 0.0, 0.0)


def dib(width, height, depth=24, *, usage_table=b"", compression=0, used=0):
    stride = (width * depth + 31) // 32 * 4
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, compression, 0, 0, 0, used, 0) + usage_table
    return info, bytes(range(256))[: stride * abs(height)].ljust(stride * abs(height), b"\7")


def stretch_dib(source, src, *, at=(0, 0), size=None, rop=SRCCOPY, usage=0):
    info, bits = source
    offsets = (80, len(info), 80 + len(info), len(bits))
    width, height = size or src[2:]
    return bitmaps.StretchDIBits(0, 0, 0, 0, *at, *src, *offsets, usage, rop, width, height, info + bits)


def blit(source, src, size, *, rop=SRCCOPY, transform=IDENTITY, stretch=None, usage=0):
    info, bits = source
    start = 108 if stretch else 100
    offsets = (start, len(info), start + len(info), len(bits))
    fields = (0, 0, 0, 0, 0, 0, *size, rop, *src, *transform, 0, usage, *offsets)
    if stretch:
        return bitmaps.StretchBlt(*fields, *stretch, info + bits)
    return bitmaps.BitBlt(*fields, info + bits)


def source_of(arguments):
    return tuple(arguments[name] for name in ("src_x", "src_y", "src_width", "src_height"))


@pytest.mark.parametrize(
    "factor,width,cosmetic",
    [
        (1.0, 1, True),
        (1.0, 2, False),
        (0.25, 4, True),
        (0.25, 5, False),
        (4.0, 1, False),
        (1.0, 0, True),
        (1.0, -5, True),
    ],
)
def test_pens_of_at_most_a_pixel_are_cosmetic(factor, width, cosmetic):
    records = scale(factor), fixed.CreatePen(1, 2, width, 0, 0x123456)
    (arguments,) = calls(*records, name="ext_create_pen")
    assert (arguments["style"], arguments["width"]) == ((2, 1) if cosmetic else (0x10002, width))
    assert (arguments["color"], arguments["brush_style"]) == (0x123456, 0)
    records = scale(factor), bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x10201, width & 0xFFFFFFFF, 0, 5, 0)
    (arguments,) = calls(*records, name="ext_create_pen")
    assert (arguments["style"], arguments["width"]) == ((1, 1) if cosmetic else (0x10201, width))


@pytest.mark.parametrize("style,thin,wide", [(4, 4, 4), (6, 0, 6), (7, 0, 0), (8, 8, 0), (9, 0, 0)])
def test_pen_styles(style, thin, wide):
    records = fixed.CreatePen(1, style, 1, 0, 0), fixed.CreatePen(2, style, 3, 0, 0)
    assert [item["style"] for item in calls(*records, name="ext_create_pen")] == [thin, 0x10000 | wide]


def test_null_pens_are_left_to_gdi():
    assert [name for name, _ in calls(fixed.CreatePen(1, 5, 3, 0, 0))] == ["create_pen"]
    (arguments,) = calls(bitmaps.ExtCreatePen(1, 0, 0, 0, 0, 0x10000, 1, 1, 0, 0), name="ext_create_pen")
    assert (arguments["style"], arguments["brush_style"]) == (0x10000, 1)


def test_rectangle_is_a_polygon():
    assert calls(fixed.Rectangle(1, 2, 30, 40)) == [("polygon", {"points": ((1, 2), (30, 2), (30, 40), (1, 40))})]


def test_fonts_must_be_true_type():
    selected = calls(fixed.SelectObject(STOCK | 13), fixed.SelectObject(STOCK | 11), fixed.SelectObject(STOCK | 11))
    assert [name for name, _ in selected] == ["select_object", "create_font", "select_object", "select_object"]
    font = selected[1][1]["font"]
    assert (font.face_name, font.height, font.out_precision) == ("Courier", 12, 7)
    record = variable.ExtCreateFontIndirectW.read  # A font of the file keeps everything but its precision.
    from pillow_wmf.binary import Limits, Reader

    data = struct.pack("<I5i8B", 1, -20, 0, 0, 0, 400, 0, 0, 0, 0, 4, 0, 0, 0) + "Arial".encode("utf-16-le").ljust(
        64, b"\0"
    )
    (arguments,) = calls(record(Reader(data + bytes(228)), Limits()), name="create_font")
    assert (arguments["font"].height, arguments["font"].out_precision) == (-20, 7)


def test_palettes_are_only_looked_up():
    entries = ((1, 2, 3, 0), (4, 5, 6, 0))
    records = (
        fixed.SetTextColor(0x01000001),  # The default palette.
        variable.CreatePalette(1, entries),
        fixed.SelectPalette(1),
        fixed.RealizePalette(),
        fixed.SetTextColor(0x01000001),
        variable.SetPaletteEntries(1, 1, ((7, 8, 9, 0), (10, 11, 12, 0))),
        fixed.SetBkColor(0x01000001),
        fixed.SetPixelV(0, 0, 0x01000002),
        fixed.CreateBrushIndirect(2, 0, 0x02ABCDEF, 0),
        fixed.ResizePalette(1, 1),
        fixed.SetTextColor(0x01000001),
        fixed.SelectPalette(STOCK | 15),
        fixed.CreatePen(3, 0, 1, 0, 0x01000001),
    )
    found = calls(*records)
    colors = [arguments["color"] for _, arguments in found if "color" in arguments]
    assert colors == [0x000080, 0x060504, 0x090807, 0, 0xABCDEF, 0, 0x000080]
    assert "realize_palette" not in [name for name, _ in found]


def test_saved_levels():
    records = (
        fixed.RestoreDC(-1),
        fixed.SaveDC(),
        fixed.SaveDC(),
        fixed.SaveDC(),
        fixed.RestoreDC(2),
        fixed.RestoreDC(-9),
    )
    found = calls(*records)
    assert [name for name, _ in found] == ["save_dc"] * 3 + ["restore_dc"] * 2
    assert [arguments["saved_dc"] for name, arguments in found if name == "restore_dc"] == [-1, -2]


def test_unscaled_transfers_are_stretch_dib_bits():
    source = dib(8, 6)
    for record, expected in (
        (stretch_dib(source, (1, 2, 5, 3)), (1, 2, 5, 3)),
        (stretch_dib(source, (1, 2, 5, 3), size=(-5, 3)), (1, 2, 5, 3)),
        (stretch_dib(source, (6, -1, 5, 3)), (6, 0, 2, 3)),
        (stretch_dib(source, (20, 2, 5, 3)), (8, 2, 0, 3)),
        (stretch_dib(source, (5, 2, -5, 3), size=(5, 3)), (5, 2, -5, 3)),
        (blit(source, (1, 2), (5, 3)), (1, 2, 5, 3)),
        (blit(source, (1, 2), (5, 3), stretch=(5, 3)), (1, 1, 5, 3)),
        (blit(dib(8, -6), (1, 2), (5, 3), stretch=(5, 3)), (1, 2, 5, 3)),
        (blit(source, (1, 1), (4, 3), transform=(1.0, 0.0, 0.0, 1.0, 1.5, 0.25)), (3, 1, 4, 3)),
    ):
        mode, transfer = calls(record)
        assert mode == ("set_stretch_mode", {"mode": HALFTONE})
        assert transfer[0] == "stretch_dib" and source_of(transfer[1]) == expected


def test_one_row_or_column_is_left_to_gdi():
    (arguments,) = calls(stretch_dib(dib(8, 6), (2, 0, 1, 6), size=(20, 6)), name="stretch_dib")
    assert source_of(arguments) == (2, 0, 1, 6) and arguments["width"] == 20


def test_scaled_bitmaps_are_filtered_first():
    """GDI gets 24 bits in the final size. That has a pixel less of the source, and the scale is the device's."""
    source = dib(8, 6)
    for records in (
        [stretch_dib(source, (0, 0, 8, 6), size=(14, 10))],
        [scale(0.5), blit(source, (0, 0), (28, 20), stretch=(8, 6))],
    ):
        mode, transfer = calls(*records)[-2:]
        assert mode == ("set_stretch_mode", {"mode": HALFTONE})
        arguments = transfer[1]
        assert source_of(arguments) == (0, 0, 14, 10)
        data = arguments["source"].data
        assert struct.unpack_from("<IiiHH", data) == (40, 14, -10, 1, 24)
        rows = [data[40 + at : 40 + at + 42] for at in range(0, 44 * 10, 44)]
        original = [source[1][at : at + 24] for at in range(0, 24 * 6, 24)]
        for y in range(5):
            assert [rows[2 * y][6 * x : 6 * x + 3] for x in range(7)] == [
                original[5 - y][3 * x : 3 * x + 3] for x in range(7)
            ]
    found, omissions = play(scale(0.5), stretch_dib(source, (0, 0, 8, 6), size=(16, 12)))
    assert not omissions and source_of(found[-1][1]) == (0, 0, 8, 6)


def test_averages_of_wide_bitmaps_are_stored_with_their_opacity():
    """White comes to 254, with an opacity of 254 that a bitmap of 24 bits has no place for."""
    info = struct.pack("<IiiHHIIiiII", 40, 600, 12, 1, 1, 0, 0, 0, 0, 2, 0) + bytes(4) + b"\xff\xff\xff\0"
    (arguments,) = calls(stretch_dib((info, b"\xff" * 76 * 12), (0, 0, 600, 12), size=(4, 9)), name="stretch_dib")
    assert set(arguments["source"].data[40:]) == {254}


def test_bitmaps_that_gdi_scales():
    """Four-bit runs, unusual masks and too many pixels are GDI's, as every bitmap is in the mode without a filter."""
    masks = struct.pack("<III", 0xF000, 0x0F00, 0x00F0)
    for source in (dib(8, 6, 4, compression=2, usage_table=bytes(64)), dib(8, 6, 16, compression=3, usage_table=masks)):
        info, bits = source
        source = info[:20] + struct.pack("<I", len(bits)) + info[24:], bits
        (arguments,) = calls(stretch_dib(source, (0, 0, 8, 6), size=(16, 12)), name="stretch_dib")
        assert source_of(arguments) == (0, 0, 8, 6)
    (arguments,) = calls(stretch_dib(dib(8, 6), (0, 0, 8, 6), size=(8000, 8000)), name="stretch_dib")
    assert source_of(arguments) == (0, 0, 8, 6)


@pytest.mark.parametrize(
    "runs",
    [
        b"\x04\x01\x00\x02\x02\x01\x02\x02\x00\x00\x04\x01\x00\x01",  # A move past pixels
        b"\x02\x01\x00\x00" + b"\x04\x02\x00\x00" * 2 + b"\x00\x01",  # A row that ends early
        b"\x06\x01\x00\x00" * 3 + b"\x00\x01",  # Rows too long
        b"\x04\x01\x00\x00",  # Too few rows
    ],
)
def test_runs_that_leave_pixels_out_are_scaled_by_gdi_plus(runs):
    """What the runs leave out has the index 0; only runs beyond the last row are GDI's to stretch."""
    runs = runs.ljust(len(runs) + 3 & ~3, b"\0")
    info = struct.pack("<IiiHHIIiiII", 40, 4, 3, 1, 8, 1, len(runs), 0, 0, 4, 0) + bytes(16)
    (arguments,) = calls(stretch_dib((info, runs), (0, 0, 4, 3), size=(16, 12)), name="stretch_dib")
    assert source_of(arguments) == (0, 0, 16, 12)
    beyond = b"\x04\x01\x00\x00" * 4 + b"\x00\x01"
    beyond = beyond.ljust(len(beyond) + 3 & ~3, b"\0")
    info = info[:20] + struct.pack("<I", len(beyond)) + info[24:]
    (arguments,) = calls(stretch_dib((info, beyond), (0, 0, 4, 3), size=(16, 12)), name="stretch_dib")
    assert source_of(arguments) == (0, 0, 4, 3) and arguments["source"].data == info + beyond


def test_one_column_that_remains_of_a_bitmap_is_scaled():
    (arguments,) = calls(stretch_dib(dib(8, 6), (7, 0, 8, 6), size=(16, 12)), name="stretch_dib")
    assert source_of(arguments) == (0, 0, 16, 12)


def test_raster_operations():
    assert uses_source(SRCCOPY) and uses_source(SRCINVERT) and not uses_source(0xF00021) and not uses_source(0x550009)
    source = dib(8, 6)
    assert calls(stretch_dib(source, (0, 0, 8, 6), rop=NOP)) == []
    assert [name for name, _ in calls(blit((b"", b""), (0, 0), (8, 6), rop=0xF00021))] == ["pat_blt"]
    mode, transfer = calls(stretch_dib(source, (0, 0, 8, 6), rop=SRCINVERT))
    assert mode[1] == {"mode": COLORONCOLOR} and transfer[1]["rop"] == SRCINVERT


def test_monochrome_bitmaps_combine_with_the_recorded_colours():
    """RestoreDC does not bring back the colours that GDI+ remembers, and the source is not cut."""
    source = dib(8, 6, 1, usage_table=bytes(8), used=2)
    records = (
        fixed.SaveDC(),
        fixed.SetTextColor(0x111111),
        fixed.SetBkColor(0x222222),
        fixed.RestoreDC(-1),
        stretch_dib(source, (4, 0, 8, 6), size=(30, 6), rop=SRCINVERT),
    )
    found = calls(*records)[4:]
    assert [name for name, _ in found] == [
        "save_dc",
        "set_background_color",
        "set_text_color",
        "set_stretch_mode",
        "stretch_dib",
        "restore_dc",
        "set_stretch_mode",
    ]
    assert (found[1][1]["color"], found[2][1]["color"]) == (0x222222, 0x111111)
    assert source_of(found[4][1]) == (4, 0, 8, 6)


def test_palette_index_bitmaps_take_the_selected_palette():
    source = dib(8, 6, 1, usage_table=struct.pack("<HH", 1, 0) + bytes(4), used=2)
    palette = variable.CreatePalette(1, ((1, 2, 3, 0), (4, 5, 6, 0))), fixed.SelectPalette(1)
    (arguments,) = calls(*palette, stretch_dib(source, (0, 0, 8, 6), usage=1), name="stretch_dib")
    assert arguments["color_usage"] == 0
    assert arguments["source"].data[40:48] == bytes((6, 5, 4, 0, 3, 2, 1, 0))
    info, bits = dib(8, 8, 1, usage_table=struct.pack("<HH", 1, 0), used=2)
    brush = bitmaps.CreateDIBPatternBrushPt(2, 1, 32, len(info), 32 + len(info), len(bits), info + bits)
    (arguments,) = calls(*palette, brush, name="create_dib_pattern_brush")
    assert arguments["color_usage"] == 0
    assert arguments["bitmap"].data[40:] == bytes((6, 5, 4, 0, 3, 2, 1, 0)) + bits


@pytest.mark.parametrize(
    "change",
    [{"usage": 2}, {"planes": 2}, {"width": 0}, {"header_size": 12}, {"depth": 2}, {"compression": 9}, {"bits": 8}],
)
def test_bitmaps_that_gdi_plus_refuses(change):
    info, bits = dib(8, 6)
    header = {"header_size": 40, "width": 8, "height": 6, "planes": 1, "depth": 24, "compression": 0}
    values = header | {key: value for key, value in change.items() if key in header}
    info = struct.pack("<IiiHHI", *values.values()) + info[20:]
    record = stretch_dib((info, bits[: change.get("bits")]), (0, 0, 8, 6), usage=change.get("usage", 0))
    assert calls(record) == []


def test_table_sizes():
    assert table_size(8, 0, 0, 40) == 256 and table_size(8, 0, 300, 40) == 256 and table_size(4, 0, 3, 40) == 3
    assert table_size(24, 0, 7, 40) == 0 and table_size(32, 3, 0, 40) == 3 and table_size(32, 3, 0, 108) == 0
    assert table_size(4, 2, 0, 40) == 16 and table_size(8, 2, 0, 40) is None and table_size(24, 3, 0, 40) is None


def test_source_points_out_of_range():
    record = blit(dib(8, 6), (0, 0), (8, 6), transform=(1.0, 0.0, 0.0, 1.0, float("nan"), float("inf")))
    (arguments,) = calls(record, name="stretch_dib")
    assert source_of(arguments) == (0, 0, 8, 6)


def test_short_records_that_gdi_plus_reads_are_passed_over():
    for kind in (RecordType.RECTANGLE, RecordType.CREATEPEN, RecordType.BITBLT, RecordType.SELECTOBJECT):
        assert calls(UnknownRecord(int(kind), b"")) == []


def test_runs_of_more_pixels_than_the_limit_are_not_unpacked(monkeypatch):
    """A few bytes of runs can declare any number of pixels."""

    def runs(side):
        info = struct.pack("<IiiHHIIiiII", 40, side, side, 1, 8, 1, 4, 0, 0, 4, 0) + bytes(16)
        return stretch_dib((info, b"\1\1\0\1"), (0, 0, 10, 10), size=(20, 20))

    play(runs(10), limit=100)
    monkeypatch.setattr(dib_scaling, "_unpacked_runs", lambda *_: pytest.fail("Rows were made"))
    for side, limit in ((11, 100), (30000, None)):
        with pytest.raises(ResourceLimitError, match=f"{side}x{side}"):
            play(runs(side), limit=limit)
