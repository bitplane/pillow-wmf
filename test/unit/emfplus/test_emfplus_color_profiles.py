"""CMYK, YCCK and CIELab images, converted by free profiles to colours close to Windows'."""

import hashlib
import logging
import runpy
from importlib.resources import files
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf.emfplus import color_profiles
from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.render import render

ROOT = Path(__file__).resolve().parents[3]
PROFILE_SHA256 = "b35713ef7eff09349d4c3249e5f377736d06d8a2671c54712971a3546bf17c57"
SEPARATED, CIELAB = 5, 8  # TIFF's photometric interpretations.
# Ink as Pillow decodes it (255 is full ink), the RGB that Windows draws, and the RGB drawn here.
CMYK_SAMPLES = (
    ((0, 0, 0, 0), (255, 255, 254), (255, 255, 255)),
    ((53, 218, 94, 0), (194, 75, 105), (201, 72, 112)),
    ((128, 51, 215, 0), (143, 160, 80), (151, 170, 80)),
    ((214, 140, 70, 0), (77, 102, 129), (60, 109, 149)),
    ((32, 209, 203, 0), (208, 84, 66), (214, 79, 64)),
    ((254, 255, 127, 0), (67, 48, 77), (58, 55, 94)),
)
CMYK_ERRORS = (1, 7, 10, 20, 6, 17)  # The largest difference of a channel from Windows', for each sample.
# L*, a* and b*, and the RGB drawn here.
LAB_SAMPLES = (((100, 0, 0), (254, 255, 254)), ((0, 0, 0), (1, 0, 1)), ((50, 50, -30), (179, 79, 171)))


@pytest.fixture(scope="module")
def tiffs():
    return runpy.run_path(str(ROOT / "scripts/emfplus_refused_tiff_fixtures.py"))


@pytest.fixture(scope="module")
def sheets():
    return runpy.run_path(str(ROOT / "scripts/emfplus_image_fixtures.py"))


def colors(image):
    """The RGB of each pixel of the first row."""
    row = image.row(0)
    return [tuple(row[at : at + 3][::-1]) for at in range(0, len(row), 4)]


def cmyk_tiff(tiffs, *, channels=4, extra=(), compression=1):
    samples = b"".join(bytes(ink) + bytes(channels - 4) for ink, _, _ in CMYK_SAMPLES)
    size = {256: (3, [len(CMYK_SAMPLES)]), 257: (3, [1]), 278: (3, [1])}
    page = tiffs["page"](channels, 8, SEPARATED, strips=[samples], extra=extra, entries=size, compression=compression)
    return tiffs["tiff"]([page])


def lab_tiff(tiffs):
    """CIELab of 8 bits: L* in 255ths of 100, a* and b* signed."""
    samples = b"".join(bytes((round(lightness * 2.55), a & 0xFF, b & 0xFF)) for (lightness, a, b), _ in LAB_SAMPLES)
    size = {256: (3, [len(LAB_SAMPLES)]), 257: (3, [1]), 278: (3, [1])}
    return tiffs["tiff"]([tiffs["page"](3, 8, CIELAB, strips=[samples], entries=size)])


def cmyk_jpeg(*, transform=0):
    """Blocks of 8 by 8 pixels in each sample's ink, with Adobe's segment and its colour transform."""
    picture = Image.new("CMYK", (8 * len(CMYK_SAMPLES), 8))
    for index, (ink, _, _) in enumerate(CMYK_SAMPLES):
        picture.paste(ink, (8 * index, 0, 8 * index + 8, 8))
    output = BytesIO()
    picture.save(output, "JPEG", quality=100)
    data = output.getvalue()
    adobe = data.index(b"Adobe\0")
    return data[: adobe + 11] + bytes((transform,)) + data[adobe + 12 :]


def test_the_profile_is_bundled():
    profile = files("pillow_wmf").joinpath("profiles", color_profiles.PROFILE).read_bytes()
    assert hashlib.sha256(profile).hexdigest() == PROFILE_SHA256
    assert "CC0" in files("pillow_wmf").joinpath("profiles", "README.md").read_text()


def test_cmyk_samples_are_close_to_windows(tiffs):
    image = load_image(Bitmap.from_file(cmyk_tiff(tiffs)))
    drawn = colors(image)
    assert drawn == [here for _, _, here in CMYK_SAMPLES]
    for (_, windows, _), color, error in zip(CMYK_SAMPLES, drawn, CMYK_ERRORS, strict=True):
        assert max(abs(a - b) for a, b in zip(color, windows, strict=True)) == error
    assert image.approximation == color_profiles.APPROXIMATIONS["CMYK"]


def test_cmyk_and_ycck_jpeg_images(tiffs):
    image = load_image(Bitmap.from_file(cmyk_jpeg()))
    assert colors(image)[::8] == [here for _, _, here in CMYK_SAMPLES]
    assert image.without_alpha and image.approximation == color_profiles.APPROXIMATIONS["CMYK"]
    # The decoder turns YCCK into CMYK, which is then converted as CMYK is.
    ycck = cmyk_jpeg(transform=2)
    with Image.open(BytesIO(ycck)) as decoded:
        assert decoded.info["adobe_transform"] == 2
        expected = color_profiles.to_srgb(decoded).convert("RGBA").tobytes("raw", "BGRA")
    image = load_image(Bitmap.from_file(ycck))
    assert b"".join(image.row(y) for y in range(image.height)) == expected
    assert image.approximation == color_profiles.APPROXIMATIONS["CMYK"]


def test_cielab_tiff_images(tiffs):
    image = load_image(Bitmap.from_file(lab_tiff(tiffs)))
    assert colors(image) == [here for _, here in LAB_SAMPLES]
    assert image.approximation == color_profiles.APPROXIMATIONS["LAB"]


def test_cmyk_tiff_images_with_extra_samples_or_lossy_compression_are_refused(tiffs):
    for data, message in (
        (cmyk_tiff(tiffs, channels=5, extra=(0,)), "CMYK with extra samples"),
        (cmyk_tiff(tiffs, compression=7), "CMYK with compression jpeg"),
    ):
        with pytest.raises(UnsupportedOperation, match=message):
            load_image(Bitmap.from_file(data))


def test_without_imagecms_the_images_are_refused(tiffs, monkeypatch):
    monkeypatch.setattr(color_profiles, "_transform", lambda mode: None)
    for data, message in (
        (cmyk_jpeg(), "JPEG images in CMYK"),
        (cmyk_tiff(tiffs), "TIFF images in CMYK"),
        (lab_tiff(tiffs), "TIFF images in CIELab"),
    ):
        with pytest.raises(UnsupportedOperation, match=message):
            load_image(Bitmap.from_file(data))


def picture_of(sheets, *files):
    """Each file drawn twice."""
    sheet = sheets["Sheet"]()
    sheet.mode(Mode.NEAREST_NEIGHBOR)
    for data in files:
        image = sheet.define(Bitmap.from_file(data))
        for top in (0, 40):
            sheet.image(image, (0, 0, 6, 1), (0, top, 6, 1))
    return sheet.finished().to_bytes()


def test_approximations_are_reported_once(tiffs, sheets, caplog):
    data = picture_of(sheets, cmyk_tiff(tiffs), cmyk_jpeg(), lab_tiff(tiffs))
    with caplog.at_level(logging.WARNING, logger="pillow_wmf"):
        image = render(data, (64, 64))
    expected = [color_profiles.APPROXIMATIONS["CMYK"], color_profiles.APPROXIMATIONS["LAB"]]
    assert image.info["wmf_approximations"] == expected
    assert [record.getMessage() for record in caplog.records if record.name == "pillow_wmf"] == [
        f"Approximation: {text}" for text in expected
    ]
    assert "wmf_approximations" not in render(picture_of(sheets), (64, 64)).info
