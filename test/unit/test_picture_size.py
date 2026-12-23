"""Files that ask for more pixels than Pillow opens: they open smaller, in the same shape, and say so."""

import random
import warnings
from io import BytesIO
from struct import pack

import pytest
from PIL import Image

from pillow_wmf import PlaceableHeader, Recorder, render
from pillow_wmf.picture_size import openable

TEXT, LOENGLISH, ANISOTROPIC = 1, 4, 8


def drawing(kind="wmf", setup=(), **options):
    """A picture 400 units wide and 100 high."""
    recorder = Recorder(kind)
    for method, *arguments in setup:
        getattr(recorder, method)(*arguments)
    recorder.select_object(recorder.create_brush(0, 0x3060C0, 0))
    recorder.rectangle(20, 10, 300, 60)
    return recorder.to_bytes(**options)


def clipboard(mode, width, height):
    return pack("<3iI", mode, width, height, 0) + drawing()


WINDOW = [("set_map_mode", ANISOTROPIC), ("set_window_extent", 400, 100)]
INCHES = [("set_map_mode", LOENGLISH), ("set_window_extent", 1000, 250)]
# Files that say how large the picture is, and the size that they ask for.
REAL = {
    "EMF": (drawing("emf", frame=(0, 0, 21172, 5287)), (800, 200)),
    "placeable WMF": (drawing(placeable=PlaceableHeader(0, 0, 400, 100, 36)), (800, 200)),
    "clipboard": (clipboard(ANISOTROPIC, 28223, 7056), (800, 200)),
}
FILES = REAL | {
    "clipboard in pixels": (clipboard(TEXT, 800, 200), (800, 200)),
    "page in pixels": (drawing(setup=[*WINDOW, ("set_viewport_extent", 800, 200)]), (800, 200)),
    "page in inches": (drawing(setup=INCHES), (960, 240)),
    "shape of a window": (drawing(setup=WINDOW), (1024, 256)),
}


def opened(data):
    return Image.open(BytesIO(data))


@pytest.mark.parametrize("name", FILES)
def test_a_size_that_pillow_refuses_opens_smaller(name, monkeypatch):
    data, full = FILES[name]
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)
    with warnings.catch_warnings(action="error"), opened(data) as image:
        assert (image.size, image.info["wmf_full_size"]) == ((200, 50), full)
        # The size stays, whatever becomes of the limit.
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", None)
        image.load()
        assert (image.size, image.info["wmf_full_size"]) == ((200, 50), full)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)
    drawn = render(data)
    assert drawn.info["wmf_full_size"] == full
    assert drawn.tobytes() == image.tobytes() == render(data, (200, 50)).tobytes()


@pytest.mark.parametrize("name", FILES)
@pytest.mark.parametrize("beyond", [None, 0, 1])
def test_a_size_that_pillow_allows_stays(name, beyond, monkeypatch):
    """Also where it only warns, and without a limit."""
    data, full = FILES[name]
    limit = None if beyond is None else full[0] * full[1] // (1 + beyond)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", limit)
    with warnings.catch_warnings(record=True, action="always") as caught, opened(data) as image:
        image.load()
    assert image.size == render(data).size == full
    assert "wmf_full_size" not in image.info.keys() | render(data).info.keys()
    assert {warning.category for warning in caught} == ({Image.DecompressionBombWarning} if beyond else set())


@pytest.mark.parametrize("name", REAL)
def test_the_printed_size_stays(name, monkeypatch):
    def inches(image):
        return tuple(pixels / dpi for pixels, dpi in zip(image.size, image.info["dpi"], strict=True))

    data, _ = REAL[name]
    expected = inches(opened(data))
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)
    with opened(data) as image:
        assert inches(image) == pytest.approx(expected)
        image.load()
        assert image.size == (200, 50) and inches(image) == pytest.approx(expected)


def test_units_that_gdi_draws_at_its_own_resolution_keep_it(monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)
    with opened(FILES["page in inches"][0]) as image:
        assert image.info["dpi"] == (96, 96)


def test_any_size_that_pillow_allows_can_be_asked_for(monkeypatch):
    data, full = REAL["placeable WMF"]
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)
    for options in ({"size": full}, {"dpi": 72}):
        with opened(data) as image:
            with pytest.raises(Image.DecompressionBombError):
                image.load(**options)
            assert (image.size, image.info["wmf_full_size"]) == ((200, 50), full)
    for options in ({"size": (240, 60)}, {"dpi": 21.6}):
        with opened(data) as image, pytest.warns(Image.DecompressionBombWarning):
            image.load(**options)
        assert image.size == (240, 60)
        assert "wmf_full_size" not in image.info.keys() | render(data, **options).info.keys()


@pytest.mark.parametrize(
    ("frame", "size"),
    [((2**31 - 1, 1), (10_000, 1)), ((1, 2**31 - 1), (1, 10_000)), ((2**31 - 1, 2**31 - 1), (99, 100))],
)
def test_extreme_shapes_keep_a_pixel_each_way(frame, size, monkeypatch):
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10_000)
    with opened(drawing("emf", frame=(0, 0, *frame))) as image:
        image.load()
        assert image.size == size


def test_the_size_is_the_largest_of_its_shape_within_the_limit(monkeypatch):
    choose = random.Random(477)
    for _ in range(20_000):
        limit = choose.choice((1, 2, 3, 10 ** choose.randint(1, 9), choose.randint(1, 2**31)))
        full = tuple(int(2 ** choose.uniform(0, 62)) for _ in range(2))
        monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", limit)
        size = openable(full)
        if full[0] * full[1] <= 2 * limit:
            assert size == full
            continue
        assert size[0] * size[1] <= limit
        for side, asked, across in ((size[0], *full), (size[1], *full[::-1])):
            assert side in (1, limit) or side**2 * across <= limit * asked < (side + 1) ** 2 * across
