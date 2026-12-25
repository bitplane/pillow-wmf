import math
import struct
from io import BytesIO

import pytest
from PIL import Image, ImageChops, ImageCms, WmfImagePlugin
from PIL.TiffImagePlugin import IFDRational

from pillow_wmf import BitmapData, emf, render, wmf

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
        ("CMYK", r'mode CMYK: .* convert\("RGB"\)'),
        ("YCbCr", r'mode YCbCr: .* convert\("RGB"\)'),
        ("HSV", r'mode HSV: .* convert\("RGB"\)'),
        ("LAB", r'mode LAB: .* convert\("RGB"\)'),
        ("I;16", r'mode I;16: .* convert\("L"\)'),
        ("I", r'mode I: .* convert\("L"\)'),
        ("F", r'mode F: .* convert\("L"\)'),
    ],
)
def test_other_modes_are_refused_and_leave_no_file(tmp_path, name, mode, message):
    with pytest.raises(OSError, match=message):
        Image.new(mode, (3, 2)).save(tmp_path / name)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("mode", ["P", "L", "RGB", "1"])
def test_a_wmf_refuses_a_transparent_colour_until_dropped_as_the_message_says(mode):
    image = sample(mode)
    image.info["transparency"] = image.getpixel((2, 3))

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
    with pytest.raises(ValueError, match='mode CMYK: use convert\\("RGB"\\) first'):
        BitmapData.from_image(Image.new("CMYK", (1, 1)))


def soft(mode="RGBA", size=(256, 40)):
    """An image with every opacity, next to changing colours."""
    width, height = size
    alpha = Image.frombytes("L", size, bytes(x % 256 for _ in range(height) for x in range(width)))
    if mode in ("RGBA", "RGBa"):
        image = sample("RGB", size)
        image.putalpha(alpha)
        return image.convert(mode)
    if mode in ("LA", "La"):
        return Image.merge("LA", (sample("L", size), alpha)).convert(mode)
    if mode == "PA":
        image = sample("P", size).convert("PA")
        image.putalpha(alpha)
        return image
    image = sample(mode, size)
    if mode == "P":
        image.info["transparency"] = bytes(range(256))
    else:
        image.info["transparency"] = image.getpixel((2, 3))
    return image


def as_rgba(image):
    return (image.convert("LA") if image.mode == "La" else image).convert("RGBA")


def furthest(first, second):
    return max(high for _, high in ImageChops.difference(first.convert("RGB"), second.convert("RGB")).getextrema())


def records(stream):
    return emf.Metafile.from_bytes(stream.getvalue()).records


def drawing(stream):
    (record,) = (record for record in records(stream) if isinstance(record, emf.bitmaps.BitmapRecord))
    return record


@pytest.mark.parametrize("mode", ["RGBA", "RGBa", "LA", "La", "PA", "P", "L", "RGB", "1"])
@pytest.mark.parametrize("background", ["white", "black", (200, 30, 90)])
def test_an_emf_is_drawn_over_a_background_as_the_image_is(mode, background):
    image = soft(mode)
    page = Image.new("RGBA", image.size, background)
    page.alpha_composite(as_rgba(image))

    with Image.open(saved(image, "EMF")) as opened:
        opened.load(background=background)
        assert opened.size == image.size
        assert furthest(opened, page) <= 1


@pytest.mark.parametrize("mode", ["RGBA", "LA", "PA", "P", "L", "RGB", "1"])
def test_an_emf_with_transparency_opens_as_it_was(mode):
    image = as_rgba(soft(mode))

    with Image.open(saved(soft(mode), "EMF")) as opened:
        opened.load(transparent=True)

    assert opened.mode == "RGBA"
    assert opened.getchannel("A").tobytes() == image.getchannel("A").tobytes()
    for was, now in zip(image.get_flattened_data(), opened.get_flattened_data(), strict=True):
        # As close as eight bits of the colour times the opacity are.
        assert not was[3] or all(abs(a - b) <= 128 / was[3] + 1 for a, b in zip(was[:3], now[:3], strict=True))


@pytest.mark.parametrize("dpi", [72, 96, 300, (200, 100), 7])
@pytest.mark.parametrize("size", [(1, 1), (23, 9), (301, 170)])
def test_an_emf_with_transparency_opens_pixel_for_pixel(dpi, size):
    image = sample("RGB", size).convert("RGBA")
    image.putpixel((0, 0), (0, 0, 0, 0))
    expected = Image.new("RGB", size, "white")
    expected.paste(image, mask=image.getchannel("A"))

    with Image.open(saved(image, "EMF", dpi=dpi)) as opened:
        assert same_pixels(opened, expected)


def test_other_readers_find_the_alpha():
    """LibreOffice takes a bitmap with masks, as Windows records one, for opaque."""
    (blend,) = [record for record in records(saved(soft(), "EMF")) if isinstance(record, emf.bitmaps.AlphaBlend)]
    assert struct.unpack_from("<HI", blend.bitmap_info, 14) == (32, 0)


def test_colours_beyond_the_opacity_they_are_multiplied_by_do_not_spill():
    image = Image.new("RGBa", (4, 1), (250, 40, 3, 40))

    with Image.open(saved(image, "EMF")) as opened:
        opened.load(background="black")
        assert opened.getpixel((1, 0)) == (40, 40, 3)


@pytest.mark.parametrize("format", FORMATS)
@pytest.mark.parametrize("mode", ["RGBA", "RGBa", "LA", "La", "PA", "P", "L", "RGB", "RGBX", "palette"])
def test_an_image_that_uses_no_transparency_is_saved_as_an_opaque_one(format, mode):
    bare = {"RGBA": "RGB", "RGBa": "RGB", "RGBX": "RGB", "LA": "L", "La": "L", "PA": "P", "palette": "P"}.get(
        mode, mode
    )
    plain = sample(bare)
    if mode == "palette":
        image = plain.copy()
        colors = plain.getpalette("RGB")
        image.putpalette(b"".join(bytes((*colors[i : i + 3], 255)) for i in range(0, len(colors), 3)), "RGBA")
    elif mode == bare:
        image = plain.copy()
        image.info["transparency"] = {"P": 255, "L": 2, "RGB": (1, 2, 3)}[mode]
    else:
        image = plain.convert({"RGBa": "RGBA", "La": "LA"}.get(mode, mode)).convert(mode)

    assert saved(image, format).read() == saved(plain, format).read()


def test_a_wmf_with_transparency_is_refused_with_what_to_do(tmp_path):
    for mode in ("RGBA", "LA", "PA", "P"):
        with pytest.raises(OSError, match="transparency.* background.* EMF"):
            soft(mode).save(tmp_path / "a.wmf")
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("format", FORMATS)
def test_only_one_picture_can_be_saved(format, tmp_path):
    image = sample("RGB")

    assert saved(image, format, save_all=True).read() == saved(image, format).read()
    assert saved(image, format, save_all=True, append_images=[]).read() == saved(image, format).read()
    with pytest.raises(OSError, match=f"{format} holds one picture"):
        image.save(tmp_path / "a", format, save_all=True, append_images=[image])
    assert not list(tmp_path.iterdir())

    stream = BytesIO()
    image.save(stream, "GIF", save_all=True, append_images=[image.rotate(180)])
    with Image.open(stream) as frames:
        with pytest.raises(OSError, match=f"{format} holds one picture"):
            saved(frames, format, save_all=True)
        frames.seek(1)
        with Image.open(saved(frames, format)) as opened:
            assert same_pixels(opened, frames)


@pytest.mark.parametrize(
    ("given", "back"),
    [
        ("A title", ("pillow-wmf", "A title")),
        (("Program", "Grüße \U0001f600"), ("Program", "Grüße \U0001f600")),
        (["", "A title"], ("", "A title")),
        (("Program", ""), ("Program", "")),
    ],
)
@pytest.mark.parametrize("compressed", [False, True])
def test_a_description_is_kept(given, back, compressed):
    stream = saved(sample("L"), "EMF", description=given, compressed=compressed)

    with Image.open(stream) as opened:
        assert opened.info["description"] == back
        assert same_pixels(opened, sample("L"))
        assert opened.info["description"] == back
    assert render(stream.getvalue()).info["description"] == back


def test_opening_reads_no_more_than_the_description():
    class Counted(BytesIO):
        total = 0

        def read(self, size=-1):
            data = super().read(size)
            self.total += len(data)
            return data

    stream = Counted(saved(sample("RGB", (200, 200)), "EMF", description="x" * 1000).getvalue())
    with Image.open(stream) as opened:
        assert opened.info["description"] == ("pillow-wmf", "x" * 1000)
        assert stream.total < 3000


def test_a_description_is_stored_as_windows_stores_one():
    data = saved(sample("L"), "EMF", description=("Program", "Title")).getvalue()

    assert emf.Metafile.from_bytes(data).header.description == "Program\0Title\0\0"


@pytest.mark.parametrize("nothing", [None, "", ("", "")])
def test_an_empty_description_is_none(nothing):
    plain = saved(sample("L"), "EMF")

    assert saved(sample("L"), "EMF", description=nothing).read() == plain.getvalue()
    with Image.open(plain) as opened:
        opened.load()
        assert "description" not in opened.info


def test_a_description_that_cannot_be_stored_is_refused():
    with pytest.raises(OSError, match="NUL"):
        saved(sample("L"), "EMF", description="a\0b")
    for wrong in (5, b"title", ("a", "b", "c"), ("a", 5)):
        with pytest.raises(TypeError, match="description"):
            saved(sample("L"), "EMF", description=wrong)


@pytest.mark.parametrize(
    ("length", "text", "expected"),
    [
        (5, "alone", ("alone", "")),
        (0xFFFFFFFF, "a\0b\0\0", None),
        (3, "\0\0\0", None),
        (2, "\ud800a", ("�a", "")),
    ],
)
def test_a_strange_description_does_no_harm(length, text, expected):
    data = bytearray(saved(sample("L"), "EMF", description="x" * 20).getvalue())
    offset = struct.unpack_from("<I", data, 64)[0]
    encoded = text.encode("utf-16-le", "surrogatepass")
    data[offset : offset + len(encoded)] = encoded
    struct.pack_into("<I", data, 60, length)

    with Image.open(BytesIO(data)) as opened:
        assert opened.info.get("description") == expected
        assert same_pixels(opened, sample("L"))
        assert opened.info.get("description") == expected


def test_a_wmf_ignores_what_it_has_no_place_for():
    options = {"description": "A title", "icc_profile": SRGB}

    assert saved(sample("L"), "WMF", **options).read() == saved(sample("L"), "WMF").read()


SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


@pytest.mark.parametrize("mode", ["1", "L", "P", "RGB", "RGBA"])
def test_a_colour_profile_is_kept_and_changes_no_pixel(mode):
    image = soft("RGBA") if mode == "RGBA" else sample(mode)
    plain, stream = saved(image, "EMF"), saved(image, "EMF", icc_profile=SRGB)

    info = drawing(stream).bitmap_info
    size, kind, data, length = *struct.unpack_from("<I52xI", info), *struct.unpack_from("<II", info, 112)
    assert (size, kind, length) == (124, 0x4D424544, len(SRGB))
    # After the bits, from the start of the header, as in a packed DIB.
    assert drawing(stream).to_bytes()[drawing(stream).bitmap_offset + data :][:length] == SRGB
    assert drawing(stream).bits.startswith(drawing(plain).bits)
    for options in ({}, {"playback": "gdi+"}, {"transparent": True}):
        with Image.open(stream) as opened, Image.open(plain) as before:
            opened.load(**options)
            before.load(**options)
            assert opened.tobytes() == before.tobytes()
            assert opened.info["icc_profile"] == SRGB
            assert "icc_profile" not in before.info


def test_the_profile_of_the_image_is_saved_unless_the_option_says_otherwise():
    image = sample("RGB")
    plain = saved(image, "EMF").read()
    image.info["icc_profile"] = SRGB

    assert saved(image, "EMF").read() == saved(sample("RGB"), "EMF", icc_profile=SRGB).read() != plain
    for nothing in (None, b""):
        assert saved(image, "EMF", icc_profile=nothing).read() == plain


def test_a_profile_that_is_not_of_rgb_is_left_out():
    other = SRGB[:16] + b"GRAY" + SRGB[20:]

    for profile in (other, b"short"):
        assert saved(sample("L"), "EMF", icc_profile=profile).read() == saved(sample("L"), "EMF").read()


def test_only_the_profile_of_the_whole_picture_is_that_of_the_image():
    one = emf.Metafile.from_bytes(saved(sample("RGB"), "EMF", icc_profile=SRGB).getvalue())
    bitmap = drawing(saved(sample("RGB"), "EMF", icc_profile=SRGB))

    for extra in (bitmap, emf.fixed.Rectangle(0, 0, 4, 4)):
        both = emf.Metafile.build([extra, *one.records], frame=one.header.frame)
        assert "icc_profile" not in render(both.to_bytes()).info


@pytest.mark.parametrize(("offset", "value"), [(112, 0xFFFFFFFF), (116, 0xFFFFFFFF), (116, 0), (56, 0x4C494E4B)])
def test_a_profile_that_is_not_there_does_no_harm(offset, value):
    stream = saved(sample("RGB"), "EMF", icc_profile=SRGB)
    data = bytearray(stream.getvalue())
    start = data.index(drawing(stream).bitmap_info)
    struct.pack_into("<I", data, start + offset, value)

    image = render(bytes(data))
    assert "icc_profile" not in image.info
    assert same_pixels(image, sample("RGB"))
