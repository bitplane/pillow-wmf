"""CMYK, YCCK and CIELab images, converted by free profiles to colours close to Windows'."""

import hashlib
import logging
import runpy
from contextlib import suppress
from importlib.resources import files
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf.emfplus import color_profiles
from pillow_wmf.emfplus.constants import InterpolationMode as Mode
from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.pixels import UnreadableImage
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.rendering import render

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


# What Windows drew for the layouts of ``colour_files``, by its own colour management: the RGB of each of ``INKS``
# in 8 bits and in 16, and of each of ``LAB_COLORS``.
WINDOWS_INKS = (
    (255, 255, 254),
    (0, 158, 214),
    (232, 37, 131),
    (255, 240, 16),
    (24, 23, 23),
    (2, 0, 0),
    (113, 51, 66),
    (21, 17, 11),
)
WINDOWS_INKS_16 = (
    (255, 254, 253),
    (0, 158, 213),
    (231, 37, 130),
    (255, 239, 16),
    *WINDOWS_INKS[4:6],
    (113, 51, 65),
    WINDOWS_INKS[7],
)
WINDOWS_LAB = (
    (255, 255, 255),
    (0, 0, 0),
    (179, 80, 171),
    (0, 138, 63),
    (208, 183, 66),
    (0, 53, 153),
    (255, 53, 149),
    (0, 108, 143),
)
INK_ERRORS, LAB_ERRORS = (1, 14, 25, 16, 20, 27, 14, 19), (1, 1, 1, 0, 0, 20, 1, 0)


def test_cmyk_and_cielab_tiff_layouts(tiffs):
    """Windows draws these layouts as it draws the plain ones, or draws nothing."""
    files = list(tiffs["colour_files"]())
    drawn = {}
    for index, (data, _) in enumerate(files):
        with suppress(UnreadableImage):
            drawn[index] = load_image(Bitmap.from_file(data))
    # Not CMYK with extra samples, CIELab of 16 bits, or ICCLab.
    assert sorted(set(range(len(files))) - set(drawn)) == [1, 2, 3, 7, 11, 13, 16]
    cmyk, lab = colors(drawn[0]), colors(drawn[12])
    for color, windows, error in zip(cmyk, WINDOWS_INKS, INK_ERRORS, strict=True):
        assert max(abs(a - b) for a, b in zip(color, windows, strict=True)) == error
    for color, windows, error in zip(lab, WINDOWS_LAB, LAB_ERRORS, strict=True):
        assert max(abs(a - b) for a, b in zip(color, windows, strict=True)) == error
    # 16 bits, big-endian too, and in planes, of strips or tiles: Windows converts them with more precision, here
    # by the higher bytes.
    assert all(colors(drawn[index]) == cmyk for index in (4, 5, 6, 10, 19))
    assert (
        max(abs(a - b) for pair in zip(WINDOWS_INKS, WINDOWS_INKS_16, strict=True) for a, b in zip(*pair, strict=True))
        == 1
    )
    # JPEG, as eight blocks of 8 by 8 pixels, also with Adobe's segment, which does not invert the inks here.
    assert colors(drawn[8])[::8] == colors(drawn[9])[::8] == cmyk
    # The extra samples of CIELab are ignored, alpha too.
    assert colors(drawn[14]) == colors(drawn[15]) == lab and not drawn[14].row(0)[3::4].count(0)
    # A compression that Windows does not know leaves the samples at zero: no ink, and L* of 0.
    assert set(colors(drawn[17])) == {cmyk[0]} and set(colors(drawn[18])) == {lab[1]}
    # CIELab in JPEG has the samples of the JPEG file. Windows' picture was within 18 levels of this, mostly the same.
    with Image.open(BytesIO(files[20][0])) as decoded:
        expected = color_profiles.to_srgb(decoded).convert("RGBA").tobytes("raw", "BGRA")
    assert b"".join(drawn[20].row(y) for y in range(drawn[20].height)) == expected
    for index, picture in drawn.items():
        lab_files = (12, 14, 15, 18, 20)
        assert picture.approximation == color_profiles.APPROXIMATIONS["LAB" if index in lab_files else "CMYK"]


def test_without_imagecms_the_images_are_refused(tiffs, monkeypatch):
    monkeypatch.setattr(color_profiles, "_transform", lambda mode: None)
    for data, message in (
        (cmyk_jpeg(), "JPEG images in CMYK without Pillow's ImageCms"),
        (cmyk_tiff(tiffs), "TIFF images in CMYK without Pillow's ImageCms"),
        (lab_tiff(tiffs), "TIFF images in CIELab without Pillow's ImageCms"),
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
