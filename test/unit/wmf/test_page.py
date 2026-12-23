"""The default size and resolution of WMFs without usable placeable bounds."""

import io
import struct

import pytest
from PIL import Image

from pillow_wmf import Metafile, PlaceableHeader, Recorder, render
from pillow_wmf.wmf.fixed import RestoreDC
from pillow_wmf.wmf.loader import PAGE_BYTES

TEXT, LOMETRIC, TWIPS, ISOTROPIC, ANISOTROPIC = 1, 2, 6, 7, 8


def recorded(*steps):
    """A WMF of ``(method, *arguments)`` steps."""
    recorder = Recorder()
    for method, *arguments in steps:
        getattr(recorder, method)(*arguments)
    return recorder.to_bytes()


def window(x, y):
    return ("set_window_extent", x, y)


def viewport(x, y):
    return ("set_viewport_extent", x, y)


SAVE, RESTORE, DRAW = ("save_dc",), ("restore_dc", -1), ("rectangle", 1, 1, 9, 9)


def opened(data):
    with Image.open(io.BytesIO(data)) as image:
        return image.size, image.info.get("dpi")


@pytest.mark.parametrize(
    "steps, size",
    [
        ([], (128, 128)),
        ([DRAW], (128, 128)),
        ([window(2000, 1000), DRAW], (1024, 512)),
        ([window(-1000, 2000), DRAW], (512, 1024)),
        ([window(30, -20), DRAW], (1024, 683)),
        # GDI ignores an extent with a zero in it.
        ([window(0, 100), DRAW], (128, 128)),
        ([window(200, 100), window(100, 0), DRAW], (1024, 512)),
        ([window(32767, 1), DRAW], (1024, 1)),
        ([window(1, -32768), DRAW], (1, 1024)),
        # The last one before drawing is what the drawing uses.
        ([window(1, 1), window(200, 100), DRAW], (1024, 512)),
        ([window(200, 100), DRAW, window(100, 200), DRAW], (1024, 512)),
        # A picture in the picture.
        ([window(200, 100), SAVE, window(100, 200), DRAW, RESTORE, DRAW], (1024, 512)),
        ([SAVE, window(200, 100), SAVE, window(100, 200), DRAW], (1024, 512)),
        ([SAVE, window(100, 200), RESTORE, window(200, 100), DRAW], (1024, 512)),
        ([window(200, 100), SAVE, SAVE, window(5, 7), ("restore_dc", 1), window(100, 200), DRAW], (512, 1024)),
        # A level that is gone again before anything is drawn says nothing.
        ([SAVE, window(200, 100), RESTORE, DRAW], (128, 128)),
        # No page until something has been drawn.
        ([DRAW, window(200, 100), DRAW, window(100, 200)], (1024, 512)),
        (
            [("scale_window_extent", 2, 1, 1, 1), window(100, 100), ("scale_window_extent", 2, 1, 1, 1), DRAW],
            (1024, 512),
        ),
        # Half of the canvas across: a unit is as wide as it is high on a square one.
        ([window(100, 100), ("scale_viewport_extent", 1, 2, 1, 1), DRAW], (1024, 512)),
    ],
)
def test_shape_of_the_window(steps, size):
    data = recorded(*steps)
    assert opened(data) == (size, None)
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        assert image.size == size and image.tobytes() == render(data, size).tobytes()
        assert "dpi" not in image.info and "wmf_bbox" not in image.info


@pytest.mark.parametrize(
    "steps, size, dpi",
    [
        ([("set_map_mode", TEXT), window(300, 200), DRAW], (300, 200), None),
        ([("set_map_mode", TEXT), DRAW], (128, 128), None),
        # An inch by half an inch, which GDI draws at 96 dots per inch.
        ([("set_map_mode", LOMETRIC), window(254, 127), DRAW], (96, 48), (96, 96)),
        ([window(1440, -720), ("set_map_mode", TWIPS), DRAW], (96, 48), (96, 96)),
        ([("set_map_mode", TWIPS), DRAW], (128, 128), None),
        ([window(100, 100), viewport(300, 200), DRAW], (300, 200), None),
        ([window(100, 100), viewport(-300, 200), ("set_viewport_origin", 300, 0), DRAW], (300, 200), None),
        # Centred by its origin.
        ([window(9, 9), viewport(260, 260), ("set_viewport_origin", 40, 0), DRAW], (340, 260), None),
        # The largest square units that fit the 1024x768 device.
        ([("set_map_mode", ISOTROPIC), window(100, 100), DRAW], (768, 768), None),
        ([("set_map_mode", ISOTROPIC), window(200, 100), DRAW], (1024, 512), None),
        ([("set_map_mode", ISOTROPIC), window(100, 100), viewport(300, 200), DRAW], (200, 200), None),
        ([("set_map_mode", ISOTROPIC), window(32767, 1), viewport(9, 9), DRAW], (9, 1), None),
        ([("set_map_mode", ISOTROPIC), ("set_map_mode", ANISOTROPIC), window(4, 1), DRAW], (1024, 768), None),
    ],
)
def test_size_of_a_page_in_pixels(steps, size, dpi):
    assert opened(recorded(*steps)) == (size, dpi)


@pytest.mark.parametrize("level", [0, 3, -3, 32767])
def test_restoring_a_level_never_saved_changes_nothing(level):
    records = list(Metafile.from_bytes(recorded(window(200, 100), SAVE, DRAW)).records)
    records.insert(1, RestoreDC(level))
    assert opened(Metafile.build(records).to_bytes())[0] == (1024, 512)


def test_the_page_fills_the_default_canvas():
    for *steps, extent in (
        [window(2000, 1000)],
        [("set_map_mode", TEXT), window(300, 200)],
        [("set_map_mode", ISOTROPIC), viewport(300, 300), window(200, 100)],
        [viewport(300, 200), window(100, 100)],
    ):
        with Image.open(io.BytesIO(recorded(*steps, extent, ("pat_blt", 0, 0, *extent[1:], 0x42)))) as image:
            image.load()
            assert image.getcolors() == [(image.width * image.height, (0, 0, 0))]


def test_real_units_keep_their_resolution_at_any_size():
    data = recorded(("set_map_mode", LOMETRIC), window(254, 127), DRAW)
    with Image.open(io.BytesIO(data)) as image:
        image.load(size=(300, 300))
        assert image.info["dpi"] == (96, 96)
    with Image.open(io.BytesIO(data)) as image, pytest.raises(ValueError, match="DPI requires"):
        image.load(dpi=96)
    # GDI+ fits what is drawn to the canvas.
    with Image.open(io.BytesIO(data)) as image:
        image.load(playback="gdi+")
        assert image.size == (96, 48) and "dpi" not in image.info


def test_size_stays_within_pillows_limit(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)
    assert opened(recorded(window(100, 100), DRAW))[0] == (100, 100)
    assert opened(recorded(window(400, 100), DRAW))[0] == (200, 50)
    assert opened(recorded(window(100, 100), viewport(32767, 32767), DRAW))[0] == (100, 100)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", None)
    assert opened(recorded(window(400, 100), DRAW))[0] == (1024, 256)
    assert opened(recorded(window(1, 1), viewport(32767, 32767), DRAW))[0] == (32767, 32767)


def test_unusable_placeable_bounds_leave_the_page():
    records = Metafile.from_bytes(recorded(window(200, 100), DRAW)).records
    no_units = bytearray(PlaceableHeader(0, 0, 10, 10).to_bytes())
    no_units[14:16] = bytes(2)
    for header in (PlaceableHeader(5, 5, 5, 5).to_bytes(), bytes(no_units)):
        assert opened(header + Metafile.build(records).to_bytes()) == ((1024, 512), None)
    header = PlaceableHeader(0, 0, 1440, 1440)
    assert opened(header.to_bytes() + Metafile.build(records).to_bytes()) == ((72, 72), (72, 72))


def test_damaged_records_open():
    """What follows damage is for load() to report."""
    data = recorded(window(200, 100), window(100, 200), DRAW)
    for cut in range(18, len(data)):
        size = opened(data[:cut])[0]
        assert size == ((128, 128) if cut < 28 else (1024, 512) if cut < 38 else (512, 1024))
    for size in (0, 2, 4, 2**31, 2**32 - 1):
        damaged = data[:28] + struct.pack("<I", size) + data[32:]
        assert opened(damaged)[0] == (1024, 512)


def test_opening_reads_only_the_start():
    comment = ("escape", 15, bytes(60_000))
    data = recorded(comment, window(200, 100), comment, window(100, 200), DRAW)

    class Counted(io.BytesIO):
        most = 0

        def read(self, size=-1):
            data = super().read(size)
            self.most = max(self.most, self.tell())
            return data

    stream = Counted(data)
    with Image.open(stream, formats=["WMF"]) as image:
        assert image.size == (1024, 512) and stream.most <= PAGE_BYTES
        image.load(size=(20, 20))
        assert image.tobytes() == render(data, (20, 20)).tobytes()


def test_streams_that_cannot_seek():
    class Pipe(io.RawIOBase):
        def __init__(self, data):
            self.source = io.BytesIO(data)

        def readable(self):
            return True

        def readinto(self, buffer):
            return self.source.readinto(buffer)

    data = recorded(window(200, 100), DRAW)
    with Image.open(io.BufferedReader(Pipe(data))) as image:
        image.load()
        assert image.tobytes() == render(data, (1024, 512)).tobytes()
