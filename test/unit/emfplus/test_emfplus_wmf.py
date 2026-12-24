"""How GDI+ places and changes WMFs: record by record with placeable bounds, as an EMF without."""

import struct
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from pillow_wmf import (
    FontCollection,
    PlaceableHeader,
    PlaybackError,
    Recorder,
    UnsupportedOperation,
    emf,
    play,
    render,
    wmf,
)
from pillow_wmf.binary import Limits
from pillow_wmf.emfplus import Graphics
from pillow_wmf.emfplus.wmf_picture import converted, embedded_emf, placeable_bounds
from pillow_wmf.emfplus.wmf_records import WmfRecords
from pillow_wmf.mapping import Mapping
from pillow_wmf.objects import BitmapData, PaletteEntries
from pillow_wmf.trace import TraceContext

WHITE, BLUE, RED = (255, 255, 255), (0, 0, 255), (255, 0, 0)
SRCCOPY, SRCINVERT, NOP, PATCOPY = 0xCC0020, 0x660046, 0xAA0029, 0xF00021
BOUNDS = PlaceableHeader(0, 0, 64, 64)


def square(dc, left, top, size=8, color=0xFF0000):
    dc.select_object(dc.create_brush(0, color, 0))
    dc.pat_blt(left, top, size, size, PATCOPY)


def drawn(data, size=(64, 64), **options):
    graphics = Graphics(*size)
    return graphics.image, play(data, graphics, **options)


def box(image, color=BLUE):
    mask = Image.new("L", image.size)
    mask.putdata([255 * (pixel == color) for pixel in image.get_flattened_data()])
    return mask.getbbox()


def calls(*records, objects=8):
    """What GDI gets for ``records`` of a file whose bounds fill 100 pixels at 1:1."""
    metafile = wmf.Metafile.build(records)
    metafile = wmf.Metafile(wmf.Header(object_count=objects), metafile.records)
    context = TraceContext()
    context.mapping = Mapping(window_extent=(100, 100), viewport_extent=(100, 100))
    player = WmfRecords(metafile, context, rect=(0, 0, 100, 100), bounds=(0, 0, 100, 100))
    player.begin()
    start = len(context.calls)
    omissions = player.run()
    return SimpleNamespace(
        all=[(call.name, call.kwargs) for call in context.calls[start:]],
        names=[call.name for call in context.calls[start:]],
        omissions=omissions,
        named=lambda name: [call.kwargs for call in context.calls[start:] if call.name == name],
    )


def dib(width, height, depth=24, table=b"", used=0, compression=0):
    size = (width * depth + 31) // 32 * 4 * abs(height)
    info = struct.pack("<IiiHHIIiiII", 40, width, height, 1, depth, compression, 0, 0, 0, used, 0)
    return BitmapData("dib", info + table + bytes(size))


def test_placeable_bounds_are_checked_as_gdi_plus_does():
    def bounds(header, checksum=None):
        data = header.to_bytes()
        return placeable_bounds(data if checksum is None else data[:20] + checksum)

    assert bounds(PlaceableHeader(10, 20, 110, 70)) == (10, 20, 100, 50)
    assert bounds(PlaceableHeader(110, 70, 10, 20)) == (10, 20, 100, 50)
    assert bounds(PlaceableHeader(10, 20, 10, 70)) is None
    assert bounds(PlaceableHeader(10, 20, 110, 70), b"\1\2") is None
    assert placeable_bounds(b"\1\0\x09\0") is None


def test_bounds_fill_the_whole_target():
    """Unlike the frame of an EMF, which leaves out the last row and column."""
    dc = Recorder()
    square(dc, 10, 20, 50)
    data = dc.to_bytes(placeable=PlaceableHeader(110, 120, 10, 20))
    image, omissions = drawn(data, (200, 50))
    assert not omissions
    assert box(image) == (0, 0, 100, 25)
    image, _ = drawn(data, (64, 64), rect=(8, 16, 28, 36))
    assert box(image) == (8, 16, 18, 26)


def test_drawing_stays_within_the_target():
    dc = Recorder()
    dc.select_clip_region(None)
    square(dc, -100, -100, 300)
    image, _ = drawn(dc.to_bytes(placeable=BOUNDS), rect=(8, 16, 28, 36))
    assert box(image) == (8, 16, 28, 36)


def test_a_window_without_an_origin_starts_at_zero():
    dc = Recorder()
    dc.set_window_extent(32, 32)
    square(dc, 0, 0)
    image, _ = drawn(dc.to_bytes(placeable=PlaceableHeader(100, 100, 164, 164)))
    assert box(image) == (0, 0, 16, 16)
    found = calls(wmf.fixed.SetWindowOrg(5, 6), wmf.fixed.SetWindowExt(50, 60))
    assert found.names == ["set_window_origin", "set_window_extent"]


def test_viewports_are_relative_to_the_first():
    org, ext = wmf.fixed.SetViewportOrg, wmf.fixed.SetViewportExt  # Both take y before x.
    found = calls(org(20, 10), ext(50, 200))
    assert found.all == []  # They stand for the target, which is set already.
    found = calls(ext(50, 200), org(20, 10), org(45, 110), ext(25, 99), wmf.fixed.OffsetViewportOrg(1, 2))
    assert found.all == [
        ("set_viewport_origin", {"x": 50, "y": 50}),
        ("set_viewport_extent", {"x": 50, "y": 50}),
        ("offset_viewport_origin", {"x": 2, "y": 1}),
    ]
    # An empty viewport leaves later ones as they are.
    assert calls(org(3, 4), ext(0, 5), org(7, 8)).named("set_viewport_origin") == [{"x": 8, "y": 7}]


def test_records_that_stay_as_they_are():
    """GDI+ draws the rectangles of a WMF as such, and leaves its pens alone."""
    found = calls(wmf.fixed.CreatePenIndirect(1, 5, 0, 0x123456), wmf.fixed.Rectangle(4, 3, 2, 1))
    assert found.named("create_pen") == [{"style": 1, "width": 5, "color": 0x123456}]
    assert "rectangle" in found.names and "polygon" not in found.names


def test_colours_fonts_and_levels():
    palette = wmf.objects.Palette(entries=((1, 2, 3, 0), (4, 5, 6, 0)))
    records = (
        wmf.variable.CreatePalette(palette),
        wmf.fixed.SelectPalette(0),
        wmf.fixed.RealizePalette(),
        wmf.fixed.SetTextColor(0x01000001),
        wmf.fixed.CreatePenIndirect(0, 1, 0, 0x01000000),
        wmf.fixed.CreatePenIndirect(5, 1, 0, 0x01000000),
        wmf.fixed.CreateBrushIndirect(0, 0x02FFFFFF, 0),
        wmf.fixed.CreateBrushIndirect(3, 0x010203, 7),
        wmf.variable.CreateFontIndirect(wmf.objects.Font(height=-12)),
        wmf.fixed.DeleteObject(0),
        wmf.fixed.SetBkColor(0x01000001),
        wmf.fixed.SaveDC(),
        wmf.fixed.SaveDC(),
        wmf.fixed.RestoreDC(1),
        wmf.fixed.RestoreDC(-7),
        wmf.fixed.RestoreDC(-1),
    )
    found = calls(*records)
    assert found.named("set_text_color") == [{"color": 0x060504}]
    assert [item["color"] for item in found.named("create_pen")] == [0x030201, 0x01000000]
    assert found.named("create_brush") == [
        {"style": 0, "color": 0xFFFFFF, "hatch": 0},
        {"style": 0, "color": 0, "hatch": 0},
    ]
    assert found.named("create_font")[0]["font"].out_precision == 7
    assert found.named("set_background_color") == [{"color": 0}]  # The palette is gone.
    assert found.named("restore_dc") == [{"saved_dc": -1}, {"saved_dc": -1}]
    assert "select_palette" not in found.names and "realize_palette" not in found.names


def transfer(source, src=(0, 0), size=(8, 6), *, rop=SRCCOPY, stretch=None, at=(0, 0)):
    if stretch:
        return wmf.bitmaps.DibStretchBlt(*at, *size, *src, rop, source, src_width=stretch[0], src_height=stretch[1])
    return wmf.bitmaps.DibBitBlt(*at, *size, *src, rop, source)


def source_of(arguments):
    return tuple(arguments[name] for name in ("src_x", "src_y", "src_width", "src_height"))


@pytest.mark.parametrize(
    "record,expected",
    [
        (transfer(dib(8, 6)), (0, 0, 8, 6)),
        (transfer(dib(8, 6), (1, 2), (4, 3)), (1, 1, 4, 3)),
        (transfer(dib(8, 6), (1, 2), (4, 3), stretch=(4, 3)), (1, 1, 4, 3)),
        (transfer(dib(8, 6), (6, 0), (4, 6)), (6, 0, 2, 6)),
        (transfer(dib(8, -6), (1, 2), (4, 3)), (1, 0, 4, 3)),  # GDI+ forgets that the height is negative.
        (wmf.bitmaps.StretchDib(0, 0, 4, 3, 1, 2, 4, 3, SRCCOPY, 0, dib(8, 6)), (1, 2, 4, 3)),
    ],
)
def test_transfers_are_stretch_dib_bits(record, expected):
    found = calls(record)
    assert not found.omissions
    assert found.names == ["set_stretch_mode", "stretch_dib"]
    assert source_of(found.named("stretch_dib")[0]) == expected


def test_transfers_without_a_bitmap_or_need_of_one():
    assert calls(transfer(dib(8, 6), rop=NOP)).names == []
    assert calls(transfer(dib(8, 6), rop=PATCOPY)).names == ["pat_blt"]
    assert calls(transfer(None, rop=PATCOPY)).names == ["pat_blt"]
    legacy = wmf.bitmaps.BitBlt(0, 0, 4, 4, 0, 0, NOP, None)
    assert calls(legacy).names == []


def test_bitmaps_with_masks_that_they_do_not_have():
    """At 16 and 32 bits GDI+ counts three masks in every bitmap, and so most do not fit their record."""
    for depth in (16, 32):
        assert calls(transfer(dib(8, 6, depth))).names == []
        assert calls(wmf.bitmaps.StretchDib(0, 0, 8, 6, 0, 0, 8, 6, SRCCOPY, 0, dib(8, 6, depth))).names == []
        masks = dib(8, 6, depth, table=struct.pack("<3I", 0xF800, 0x7E0, 0x1F), compression=3)
        assert calls(transfer(masks)).names == ["set_stretch_mode", "stretch_dib"]


def test_a_transfer_with_a_core_header_draws_nothing():
    core = BitmapData("dib", struct.pack("<IHHHH", 12, 8, 6, 1, 24) + bytes(144))
    for record in (transfer(core), transfer(None)):  # These end the playback.
        assert calls(record, wmf.fixed.SaveDC()).names == []
    record = wmf.bitmaps.StretchDib(0, 0, 8, 6, 0, 0, 8, 6, SRCCOPY, 0, core)
    assert calls(record, wmf.fixed.SaveDC()).names == ["save_dc"]


def test_black_and_white_bitmaps_go_to_gdi():
    """With the colours last set, and at any scale."""
    source = dib(8, 6, 1, table=bytes(4) + b"\xff\xff\xff\0", used=2)
    found = calls(wmf.fixed.SetTextColor(0x010203), transfer(source, size=(20, 30), stretch=(8, 6)))
    assert not found.omissions
    expected = ["save_dc", "set_background_color", "set_text_color", "dib_stretch_blt", "restore_dc"]
    assert found.names[1:] == expected
    assert found.named("set_text_color")[-1] == {"color": 0x010203}


def test_scaled_transfers_are_filtered_first():
    found = calls(transfer(dib(8, 6), size=(16, 12), stretch=(8, 6)))
    assert not found.omissions and found.names == ["set_stretch_mode", "stretch_dib"]
    arguments = found.named("stretch_dib")[0]
    assert [arguments[name] for name in ("width", "height", "src_width", "src_height")] == [16, 12, 16, 12]
    assert struct.unpack_from("<IiiHH", arguments["source"].data) == (40, 16, -12, 1, 24)


def test_pattern_brushes():
    create, colors = wmf.variable.DibCreatePatternBrush, struct.pack("<HH", 1, 0)
    palette = wmf.variable.CreatePalette(wmf.objects.Palette(entries=((1, 2, 3, 0), (4, 5, 6, 0))))
    found = calls(palette, wmf.fixed.SelectPalette(0), create(5, 1, dib(8, 8, 1, table=colors, used=2)))
    (brush,) = found.named("create_dib_pattern_brush")
    assert brush["color_usage"] == 0 and brush["bitmap"].data[40:48] == bytes((6, 5, 4, 0, 3, 2, 1, 0))
    # A refused bitmap takes no slot, so that the next object has its number.
    pen = wmf.fixed.CreatePenIndirect(0, 1, 0, 0)
    found = calls(create(5, 0, dib(8, 8, 32)), pen, wmf.fixed.SelectObject(0))
    assert found.names == ["create_pen", "select_object"]
    assert found.named("select_object")[0]["handle"].kind == "pen"
    device = wmf.variable.CreatePatternBrush(
        BitmapData("pattern16", struct.pack("<4h2B", 0, 8, 8, 8, 1, 8) + bytes(86))
    )
    assert calls(device).named("create_brush") == [{"style": 0, "color": 0, "hatch": 0}]


# Files without placeable bounds


def recorded(*records):
    return wmf.Metafile.build(records)


def test_files_without_bounds_become_an_emf():
    dc = Recorder()
    square(dc, 100, 200, 40)
    metafile = wmf.Metafile.from_bytes(dc.to_bytes())
    picture, omissions = converted(metafile, Graphics(8, 8), Limits(), strict=True)
    assert not omissions
    assert picture.header.bounds == (100, 200, 139, 239)
    assert picture.header.device == (1024, 768)
    assert [type(record).__name__ for record in picture.records[:5]] == [
        "SetMapMode",
        "SetViewportOrgEx",
        "SetViewportExtEx",
        "SetWindowOrgEx",
        "SetWindowExtEx",
    ]
    image, omissions = drawn(dc.to_bytes())
    assert not omissions and box(image) == (0, 0, 64, 64)


def test_a_window_does_not_place_the_drawing():
    """It scales the recording, and the frame with it."""
    dc = Recorder()
    dc.set_window_origin(10, 10)
    dc.set_window_extent(64, 64)
    square(dc, 20, 30, 8)
    picture, _ = converted(wmf.Metafile.from_bytes(dc.to_bytes()), Graphics(8, 8), Limits(), strict=True)
    # 16 pixels of the display to a unit across, and 12 down.
    assert picture.header.bounds == (160, 240, 287, 335)
    image, omissions = drawn(dc.to_bytes())
    assert not omissions and box(image) == (0, 0, 64, 64)


def test_damaged_bounds_count_as_none():
    dc = Recorder()
    square(dc, 100, 200, 40)
    data = bytearray(dc.to_bytes(placeable=BOUNDS))
    assert box(drawn(bytes(data))[0]) is None
    data[20] ^= 1
    assert box(drawn(bytes(data))[0]) == (0, 0, 64, 64)


def embedded(flags=0, checksum=0, total=None, bounds=(0, 0, 39, 39), frame=(0, 0, 1000, 1000)):
    """A WMF that wraps an EMF, with drawing of its own after it."""
    records = (
        emf.fixed.CreateBrushIndirect(1, 0, 0x0000FF, 0),
        emf.fixed.SelectObject(1),
        emf.fixed.Rectangle(0, 0, 40, 40),
    )
    picture = emf.Metafile.build(records, bounds=bounds, frame=frame).to_bytes()
    size = len(picture) if total is None else total

    def build(check):
        dc = Recorder()
        header = struct.pack("<4sIIHIIIII", b"WMFC", 1, 0x10000, check, flags, 1, len(picture), 0, size)
        dc.escape(15, header + picture)
        square(dc, 0, 0, 64)
        return dc

    data = build(0).to_bytes()
    words = sum(struct.unpack(f"<{len(data) // 2}H", data))
    return build((checksum - words) & 0xFFFF), picture


def test_an_embedded_emf_replaces_the_records():
    dc, picture = embedded()
    data = dc.to_bytes()
    assert embedded_emf(data, wmf.Metafile.from_bytes(data)) == picture
    assert box(drawn(data)[0], RED) and not box(drawn(data)[0], BLUE)
    for options in ({"flags": 1}, {"checksum": 1}, {"total": 10}):
        data = embedded(**options)[0].to_bytes()
        assert embedded_emf(data, wmf.Metafile.from_bytes(data)) is None
        assert box(drawn(data)[0], BLUE) and not box(drawn(data)[0], RED)
    # Valid bounds keep the file a WMF, whose comments do not draw.
    assert box(drawn(dc.to_bytes(placeable=BOUNDS))[0], BLUE)


def window(dc):
    dc.set_window_extent(100, 100)


def clipped(dc):
    dc.intersect_clip_rect(0, 0, 20, 20)
    square(dc, 30, 30)


def unseen(dc):
    dc.select_object(dc.create_pen(5, 0, 0))
    dc.select_object(dc.create_brush(1, 0, 0))
    dc.rectangle(10, 10, 40, 40)


@pytest.mark.parametrize("mode", ["gdi+", "gdi+window"])
@pytest.mark.parametrize("version", [1, 2])
@pytest.mark.parametrize("steps", [(), (window,), (clipped,), (window, clipped), (unseen,), (window, unseen)])
def test_a_wmf_that_leaves_no_mark_is_blank(steps, version, mode):
    """Windows loads these. DrawImage fails for one without a window to be its frame, which version 1 never uses."""
    dc = Recorder()
    for step in steps:
        step(dc)
    data = dc.to_bytes()
    options = {"playback": mode, "gdiplus_version": version}
    refused = version == 1 or window not in steps
    image = render(data, **options)
    with Image.open(BytesIO(data)) as opened:
        size = opened.size
        opened.load(**options)
        assert opened.size == size == image.size == render(data, playback="gdi").size
        assert opened.tobytes() == image.tobytes() and image.getcolors() == [(size[0] * size[1], WHITE)]
        for info in (image.info, opened.info):
            assert ("leaves a mark" in info.get("wmf_warning", "")) == refused
    clear = render(data, (4, 4), transparent=True, **options)
    assert clear.getcolors() == [(16, (*WHITE, 0))] and clear.info.get("wmf_warning") == image.info.get("wmf_warning")
    graphics = Graphics(4, 4, gdiplus_version=version)
    for source in (data, wmf.Metafile.from_bytes(data)):
        assert play(source, graphics) == () and graphics.refused == refused
    assert graphics.image.getcolors() == [(16, WHITE)]
    assert "wmf_warning" not in render(data, playback="gdi").info


@pytest.mark.parametrize("mode", ["gdi", "gdi+", "gdi+window"])
@pytest.mark.parametrize("version", [1, 2])
def test_an_embedded_emf_without_any_drawing_is_blank(version, mode):
    """Windows draws nothing for it either, and doesn't fail."""
    data = embedded(bounds=(0, 0, -1, -1), frame=(0, 0, -26, -26))[0].to_bytes()
    image = render(data, (8, 8), playback=mode, gdiplus_version=version)
    assert image.getcolors() == [(64, WHITE)] and "wmf_warning" not in image.info
    # Any other reversed frame is damage.
    data = embedded(frame=(1000, 0, 0, 1000))[0].to_bytes()
    with pytest.raises(PlaybackError, match="reversed"):
        render(data, (8, 8), playback=mode, gdiplus_version=version)


def test_render_and_pillow_accept_wmfs(monkeypatch):
    dc = Recorder()
    square(dc, 16, 16, 32)
    data = dc.to_bytes(placeable=BOUNDS)
    image = render(data, (64, 64), fonts=FontCollection(), playback="gdi+")
    assert box(image) == (16, 16, 48, 48) and image.info["wmf_playback"] == "gdi+"
    with Image.open(BytesIO(data)) as opened:
        opened.load(size=(64, 64), fonts=FontCollection(), playback="gdi+")
        assert opened.tobytes() == image.tobytes() and opened.info["wmf_playback"] == "gdi+"
    # What is left out ends the drawing.
    dc.dib_stretch_blt(0, 0, 60, 60, 0, 0, 8, 6, SRCCOPY, dib(8, 6))
    refused = lambda self, index, record, *_: self.omissions.omit(index, record.kind, "refused")  # noqa: E731
    monkeypatch.setattr(WmfRecords, "_stretch_dib", refused)
    with pytest.raises(UnsupportedOperation, match="refused"):
        render(dc.to_bytes(placeable=BOUNDS), (64, 64), playback="gdi+")


def test_palettes_of_the_recorder_reach_the_emf():
    dc = Recorder()
    dc.select_palette(dc.create_palette(PaletteEntries(((0, 0, 255, 0),))))
    square(dc, 0, 0, 8, 0x01000000)
    assert box(drawn(dc.to_bytes())[0]) == (0, 0, 64, 64)


def test_failed_brushes_paint_nothing_in_the_recording():
    region = wmf.objects.Region((0, 0, 4, 4), (wmf.objects.Scan(0, 4, (0, 4)),))
    broken = wmf.variable.DibCreatePatternBrush(5, 0, BitmapData("dib", bytes(16)))
    records = (
        wmf.fixed.SetWindowExt(64, 64),
        wmf.variable.CreateRegion(region),
        broken,
        wmf.fixed.FillRegion(0, 1),
        wmf.fixed.PatBlt(PATCOPY, 8, 8, 16, 16),
    )
    data = recorded(*records).to_bytes()
    image, omissions = drawn(data)
    assert not omissions
    assert set(image.get_flattened_data()) == {WHITE}


def test_play_takes_a_wmf_as_its_bytes_or_read():
    dc = Recorder()
    square(dc, 8, 16, 20, 0xFF0000)
    data = dc.to_bytes(placeable=BOUNDS)
    expected, _ = drawn(data)
    for source in (data, wmf.Metafile.from_bytes(data)):
        graphics = Graphics(64, 64)
        assert not play(source, graphics)
        assert graphics.image.tobytes() == expected.tobytes()
    assert box(expected)


def test_play_takes_the_bytes_of_an_emf():
    recorder = emf.Recorder()
    recorder.select_object(recorder.create_brush(0, 0xFF0000, 0))
    recorder.rectangle(4, 4, 20, 20)
    data = recorder.to_bytes()
    parsed, raw = Graphics(32, 32), Graphics(32, 32)
    play(emf.Metafile.from_bytes(data), parsed)
    play(data, raw)
    assert len(raw.image.getcolors()) > 1
    assert raw.image.tobytes() == parsed.image.tobytes()


@pytest.mark.parametrize("source", [bytearray(b"\0" * 40), None])
def test_play_names_what_it_takes(source):
    with pytest.raises(TypeError, match="Expected"):
        play(source, Graphics(8, 8))


def _damaged_dibs():
    """Packed DIBs of every header, depth and compression, whole, short and empty of samples."""
    from itertools import product

    for header_size, depth, compression in product((12, 40, 64, 108, 7), (1, 4, 8, 16, 24, 32, 3), (0, 1, 2, 3, 4)):
        if header_size == 12:
            head = struct.pack("<IHHHH", 12, 3, 2, 1, depth)
        else:
            head = struct.pack("<IiiHHIIiiII", header_size, 3, 2, 1, depth, compression, 0, 0, 0, 0, 0)
            head = (head + struct.pack("<3I", 0xF800, 0x07E0, 0x1F)).ljust(max(header_size, 52), b"\0")
        whole = head + bytes(1024 + 64)
        for data in (whole, whole[: len(head) + 5], head):
            yield BitmapData("dib", data)


def test_the_display_recording_takes_every_call_a_wmf_can_make_of_a_damaged_bitmap():
    """GDI's recording either records the call or, as GDI does, makes nothing of it.

    Nothing a WMF holds makes the recording refuse a call.
    """
    from contextlib import suppress

    from pillow_wmf.emfplus.display_recorder import DisplayRecorder
    from pillow_wmf.gdi import Call, InvalidOperation

    transfer = {"x": 1, "y": 1, "src_x": 0, "src_y": 0, "rop": 0xCC0020}
    stretch = {"width": 6, "height": 4, "src_width": 3, "src_height": 2}
    for bitmap in _damaged_dibs():
        recorder = DisplayRecorder()
        for usage in (0, 1):
            for name, arguments in (
                ("create_dib_pattern_brush", {"style": 5, "color_usage": usage, "bitmap": bitmap}),
                ("stretch_dib", transfer | stretch | {"color_usage": usage, "source": bitmap}),
                ("dib_bit_blt", transfer | {"width": 3, "height": 2, "source": bitmap}),
                ("dib_stretch_blt", transfer | stretch | {"source": bitmap}),
                (
                    "set_dib_to_device",
                    {"x": 1, "y": 1, "width": 3, "height": 2, "src_x": 0, "src_y": 0}
                    | {"start_scan": 0, "scan_count": 2, "color_usage": usage, "source": bitmap},
                ),
            ):
                # A call GDI fails is rejected before the recording changes.
                with suppress(InvalidOperation):
                    recorder.invoke(Call.make(name, **arguments))


def test_a_core_header_pattern_brush_is_recorded():
    dc = Recorder()
    from pillow_wmf.bitmap import encode_dib

    core = encode_dib(1, 1, (0,), depth=1, colors=((0, 0, 0), (255, 255, 255)), header_size=12)
    dc.select_object(dc.create_dib_pattern_brush(5, 0, core))
    square(dc, 10, 10, 20)
    _, omissions = converted(wmf.Metafile.from_bytes(dc.to_bytes()), Graphics(8, 8), Limits(), strict=True)
    assert not omissions
