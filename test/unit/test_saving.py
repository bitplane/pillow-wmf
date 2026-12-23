import math
from io import BytesIO

import pytest
from PIL import Image, WmfImagePlugin
from PIL.TiffImagePlugin import IFDRational

from pillow_wmf import BitmapData, emf, wmf

FORMATS = ("WMF", "EMF")


def sample(mode, size=(23, 9)):
    """An image in which rows, columns and channels all differ."""
    width, height = size
    if mode == "P":
        image = Image.frombytes("P", size, bytes((x * 3 + y * 11) % 200 for y in range(height) for x in range(width)))
        image.putpalette(bytes((i * 7 + 13) % 256 for i in range(600)))
        return image
    pixels = bytes(v % 256 for y in range(height) for x in range(width) for v in (x * 11, y * 25, x * y + 5))
    image = Image.frombytes("RGB", size, pixels)
    return image if mode == "RGB" else image.convert(mode)


def saved(image, format, **options):
    stream = BytesIO()
    image.save(stream, format=format, **options)
    stream.seek(0)
    return stream


def is_emf(data):
    return data[40:44] == b" EMF"


def same_pixels(first, second):
    return first.size == second.size and first.convert("RGB").tobytes() == second.convert("RGB").tobytes()


@pytest.mark.parametrize("format", FORMATS)
@pytest.mark.parametrize("mode", ["1", "L", "P", "RGB"])
@pytest.mark.parametrize("size", [(1, 1), (23, 9), (32, 40), (301, 170)])
def test_a_saved_image_opens_the_same(format, mode, size):
    image = sample(mode, size)

    with Image.open(saved(image, format)) as opened:
        # The frame of an EMF is in whole units of 0.01 mm.
        assert opened.info["dpi"] == pytest.approx((72, 72), rel=0.01 if format == "EMF" else 0)
        assert same_pixels(opened, image)


@pytest.mark.parametrize("format", FORMATS)
def test_a_dithered_image_is_not_smoothed(format):
    image = sample("1", (40, 30)).convert("RGB")

    with Image.open(saved(image, format)) as opened:
        assert same_pixels(opened, image)


@pytest.mark.parametrize("dpi", [72, 96, 300, 299.9994, (300, 300), (200, 100), IFDRational(300, 1), 7, 1200])
def test_an_emf_keeps_the_pixels_at_any_resolution(dpi):
    image = sample("RGB", (200, 170))
    pair = dpi if isinstance(dpi, tuple) else (dpi, dpi)

    with Image.open(saved(image, "EMF", dpi=dpi)) as opened:
        assert opened.info["dpi"] == pytest.approx([float(v) for v in pair], rel=0.02)
        assert same_pixels(opened, image)


@pytest.mark.parametrize("dpi", [72, 96, 300, 299.9994, (300, 300), IFDRational(300, 1), 1200])
def test_a_wmf_has_its_pixels_at_the_resolution_it_was_saved_with(dpi):
    image = sample("RGB", (200, 170))
    whole = round(float(dpi[0] if isinstance(dpi, tuple) else dpi))

    with Image.open(saved(image, "WMF", dpi=dpi)) as opened:
        assert opened.size == (200 * 72 // whole, 170 * 72 // whole)
        opened.load(dpi=whole)
        assert opened.info["dpi"] == (whole, whole)
        assert same_pixels(opened, image)


@pytest.mark.parametrize("dpi", [(200, 100), (72, 96), (300, 7)])
def test_a_wmf_has_its_pixels_at_two_resolutions(dpi):
    image = sample("RGB", (200, 170))

    with Image.open(saved(image, "WMF", dpi=dpi)) as opened:
        opened.load(dpi=dpi)
        assert same_pixels(opened, image)


@pytest.mark.parametrize("format", FORMATS)
def test_no_resolution_is_72_whatever_the_image_says(format):
    image = sample("L")
    image.info["dpi"] = (300, 300)

    assert saved(image, format).read() == saved(image, format, dpi=None).read() == saved(image, format, dpi=72).read()


@pytest.mark.parametrize("format", FORMATS)
@pytest.mark.parametrize("dpi", [0, -72, math.nan, math.inf, (72,), (72, 0), (1, 2, 3)])
def test_a_resolution_must_make_sense(format, dpi):
    with pytest.raises(ValueError, match="DPI must"):
        saved(sample("L"), format, dpi=dpi)


@pytest.mark.parametrize(
    ("name", "options", "emf_expected"),
    [
        ("a.wmf", {}, False),
        ("a.emf", {}, True),
        ("a.EMF", {}, True),
        ("a.emf", {"format": "WMF"}, False),
        ("a.wmf", {"format": "EMF"}, True),
        ("a.dat", {"format": "WMF"}, False),
        ("a.dat", {"format": "emf"}, True),
    ],
)
def test_the_format_or_else_the_name_chooses_the_kind_of_file(tmp_path, name, options, emf_expected):
    path = tmp_path / name
    sample("RGB").save(path, **options)
    assert is_emf(path.read_bytes()) == emf_expected

    path.unlink()
    with path.open("wb") as stream:
        sample("RGB").save(stream, **options)
    assert is_emf(path.read_bytes()) == emf_expected


def test_a_stream_gets_the_kind_that_its_format_names():
    assert not is_emf(saved(sample("RGB"), "WMF").read())
    assert is_emf(saved(sample("RGB"), "EMF").read())
    with pytest.raises(ValueError, match="unknown file extension"):
        sample("RGB").save(BytesIO())


@pytest.mark.parametrize("format", FORMATS)
def test_an_opened_metafile_is_saved_in_its_own_format(format):
    with Image.open(saved(sample("RGB"), format)) as image:
        again = saved(image, image.format)
    assert is_emf(again.read()) == (format == "EMF")


@pytest.mark.parametrize("name", ["a.wmf", "a.emf"])
@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("RGBA", "transparency"),
        ("LA", "transparency"),
        ("PA", "transparency"),
        ("CMYK", "mode CMYK"),
        ("I;16", "mode I;16"),
        ("I", "mode I:"),
        ("F", "mode F"),
        ("YCbCr", "mode YCbCr"),
        ("RGBX", "mode RGBX"),
    ],
)
def test_other_modes_are_refused_and_leave_no_file(tmp_path, name, mode, message):
    with pytest.raises(OSError, match=message):
        Image.new(mode, (3, 2)).save(tmp_path / name)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("mode", ["P", "L", "RGB", "1"])
def test_a_transparent_colour_is_refused_until_dropped_as_the_message_says(mode):
    image = sample(mode)
    image.info["transparency"] = (1, 2, 3) if mode == "RGB" else 0

    with pytest.raises(OSError, match=r'convert\("RGBA"\)\.convert\("RGB"\)'):
        saved(image, "WMF")
    dropped = image.convert("RGBA").convert("RGB")
    with Image.open(saved(dropped, "WMF")) as opened:
        assert same_pixels(opened, dropped)


@pytest.mark.parametrize("format", FORMATS)
def test_an_image_without_pixels_is_refused(format):
    with pytest.raises(OSError, match="no pixels"):
        saved(Image.new("RGB", (0, 5)), format)


def test_an_image_too_large_for_a_wmf_is_refused(tmp_path):
    with pytest.raises(OSError, match="save it as an EMF"):
        Image.new("1", (32768, 1)).save(tmp_path / "a.wmf")
    assert not list(tmp_path.iterdir())

    for size, format in (((32767, 1), "WMF"), ((32768, 1), "EMF"), ((1, 32767), "WMF"), ((1, 32768), "EMF")):
        with Image.open(saved(Image.new("1", size), format)) as opened:
            assert opened.size == size


def test_a_resolution_that_makes_a_file_too_large_is_refused():
    with pytest.raises(OSError, match="too large for a WMF"):
        saved(sample("L", (300, 3)), "WMF", dpi=(1, 200))
    with pytest.raises(OSError, match="too large for an EMF"):
        saved(sample("L", (300, 3)), "EMF", dpi=0.1)
    with pytest.raises(OSError, match="from 1 to 65535"):
        saved(sample("L"), "WMF", dpi=0.2)


def test_a_handler_of_the_application_is_kept(monkeypatch, tmp_path):
    class Handler:
        def open(self, image):
            pass

        def load(self, image):
            return image

        def save(self, image, stream, filename):
            stream.write(b"theirs")

    monkeypatch.setattr(WmfImagePlugin.WmfStubImageFile, "_handler", None)
    WmfImagePlugin.register_handler(Handler())

    for name, options in (("a.wmf", {}), ("a.emf", {}), ("a.emf", {"format": "EMF"}), ("a.dat", {"format": "EMF"})):
        sample("RGBA").save(tmp_path / name, **options)
        assert (tmp_path / name).read_bytes() == b"theirs"
    for format in FORMATS:
        assert saved(sample("RGBA"), format).read() == b"theirs"


def test_a_handler_that_only_loads_does_not_stop_saving(monkeypatch):
    class Handler:
        def open(self, image):
            pass

        def load(self, image):
            raise AssertionError("opened files are drawn here")

    monkeypatch.setattr(WmfImagePlugin.WmfStubImageFile, "_handler", None)
    WmfImagePlugin.register_handler(Handler())

    for format in FORMATS:
        with Image.open(saved(sample("RGB"), format)) as opened:
            assert opened.format == format and same_pixels(opened, sample("RGB"))


@pytest.mark.parametrize("name", ["a.wmf", "a.emf"])
def test_an_opened_metafile_is_saved_as_its_pixels(tmp_path, name):
    recorder = wmf.Recorder()
    recorder.set_window_extent(40, 30)
    recorder.rectangle(3, 4, 30, 20)
    path = tmp_path / name
    path.write_bytes(recorder.to_bytes(placeable=wmf.PlaceableHeader(0, 0, 40, 30, 72)))

    with Image.open(path) as image:
        before = image.convert("RGB")
        image.save(path)  # Over the file it comes from.

    data = path.read_bytes()
    with Image.open(path) as opened:
        assert same_pixels(opened, before)
    calls = (emf if is_emf(data) else wmf).Metafile.from_bytes(data).records
    assert not any("Rectangle" in type(record).__name__ for record in calls)


def test_bitmap_data_from_an_image_is_a_packed_dib():
    data = BitmapData.from_image(Image.frombytes("RGB", (1, 2), bytes((1, 2, 3, 4, 5, 6))))

    assert data.format == "dib"
    assert data.data[:16] == bytes((40, 0, 0, 0, 1, 0, 0, 0, 2, 0, 0, 0, 1, 0, 24, 0))
    assert data.data[40:] == bytes((6, 5, 4, 0, 3, 2, 1, 0))


@pytest.mark.parametrize("format", FORMATS)
def test_pixels_past_the_end_of_a_short_palette_are_black_as_in_pillow(format):
    image = Image.frombytes("P", (4, 1), bytes((0, 1, 2, 255)))
    image.putpalette([9, 8, 7, 1, 2, 3])

    with Image.open(saved(image, format)) as opened:
        assert same_pixels(opened, image)


def test_bitmap_data_refuses_what_it_cannot_keep():
    with pytest.raises(ValueError, match="transparency"):
        BitmapData.from_image(Image.new("RGBA", (1, 1)))
    with pytest.raises(ValueError, match="convert the image"):
        BitmapData.from_image(Image.new("CMYK", (1, 1)))
