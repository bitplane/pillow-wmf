"""The public renderer uses the same strict playback as compatibility tests."""

import gzip
import inspect
import struct
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf import (
    FontCollection,
    FontFace,
    FormatError,
    Limits,
    PlaceableHeader,
    RasterContext,
    Recorder,
    UnsupportedOperation,
    play,
    render,
)
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.constants import MM_ANISOTROPIC, MM_LOMETRIC
from pillow_wmf.plugin import WmfImageFile
from pillow_wmf.wmf.objects import Font


def test_render_returns_rgb_at_requested_size():
    source = Recorder()
    source.set_pixel(2, 3, 255)
    image = render(source.to_bytes(), (17, 23), background=(1, 2, 3))
    assert image.mode == "RGB"
    assert image.size == (17, 23)
    assert image.getpixel((2, 3)) == (255, 0, 0)
    assert image.getpixel((0, 0)) == (1, 2, 3)


def sized(kind="wmf", mode=MM_ANISOTROPIC, **options):
    recorder = Recorder(kind)
    recorder.set_map_mode(mode)
    recorder.set_window_extent(60, 40)
    recorder.rectangle(5, -5, 50, 30)
    return recorder.to_bytes(**options)


def unmapped():
    """A placeable WMF that leaves it to the reader to make a window of its bounds."""
    recorder = Recorder()
    recorder.rectangle(1010, 1010, 1050, 1030)
    return recorder.to_bytes(placeable=PlaceableHeader(1000, 1000, 1060, 1040, 72))


SIZED = {
    "placeable WMF": sized(placeable=PlaceableHeader(0, 0, 60, 40, 72)),
    "placeable WMF without a window": unmapped(),
    "WMF with a window": sized(),
    "WMF in millimetres": sized(mode=MM_LOMETRIC),
    "WMF of the clipboard": struct.pack("<3hH", MM_ANISOTROPIC, 2540, 1270, 0) + sized(),
    "EMF": sized("emf", frame=(0, 0, 2540, 1270)),
    "compressed EMF": gzip.compress(sized("emf", frame=(0, 0, 2540, 1270))),
}


@pytest.mark.parametrize("data", SIZED.values(), ids=SIZED)
def test_the_size_is_chosen_as_load_does(data):
    def loaded(**options):
        with Image.open(BytesIO(data)) as image:
            image.load(**options)
            return image.copy()

    sizes = set()
    for options in ({}, {"dpi": 144}, {"dpi": (100, 50)}, {"size": (30, 30)}):
        try:
            expected = loaded(**options)
        except ValueError as error:
            with pytest.raises(ValueError, match=str(error)):
                render(data, **options)
            continue
        image = render(data, **options)
        assert image.size == expected.size and image.tobytes() == expected.tobytes()
        sizes.add(image.size)
    assert len(sizes) >= 2
    for call in (loaded, lambda **options: render(data, **options)):
        with pytest.raises(ValueError, match="Specify size or dpi, not both"):
            call(size=(8, 8), dpi=72)


def test_the_bounds_of_a_placeable_file_are_its_window_unless_it_is_played():
    data = unmapped()
    black = (0, 0, 0)
    assert render(data).getpixel((10, 10)) == black
    assert render(data, (120, 80)).getpixel((20, 20)) == black
    canvas = RasterContext(60, 40)
    assert play(data, canvas) == ()
    assert len(canvas.image.getcolors()) == 1  # PlayMetaFile has a unit for each pixel, and this lies outside.


def test_render_and_load_take_the_same_options():
    options = [set(inspect.signature(function).parameters) for function in (render, WmfImageFile.load)]
    # An image has a page already, by ``seek``.
    assert options[0] - {"source", "page"} == options[1] - {"self"}


def test_render_never_silently_returns_partial_output():
    source = Recorder()
    # A kanji, which the face standing in for the missing one lacks, where missing glyphs are refused.
    source.select_object(
        source.create_font(Font(height=-12, charset=128, face_name=b"Unavailable Face".ljust(32, b"\0")))
    )
    source.text_out(0, 0, "\u4e9c".encode("cp932"))
    with pytest.raises(UnsupportedOperation, match="Missing glyph"):
        render(source.to_bytes(), (10, 10), fonts=FontCollection([], missing_glyph="error"))
    with pytest.raises(FormatError):
        render(source.to_bytes(), (10, 10), limits=Limits(max_bytes=1))


def test_configured_default_is_equivalent_to_explicit_font_selection():
    face = FontFace.from_path(Path(__file__).parents[1] / "fonts/layout.ttf")
    request = Font(height=-20, weight=400, quality=3, face_name=b"Pillow WMF Test".ljust(32, b"\0"))
    fonts = FontCollection([face], default_font=request)
    assert fonts.resolve(None) is face
    implicit = Recorder()
    implicit.text_out(5, 5, b"AB")
    explicit = Recorder()
    explicit.select_object(explicit.create_font(request))
    explicit.text_out(5, 5, b"AB")
    assert (
        render(implicit.to_bytes(), (60, 40), fonts=fonts).tobytes()
        == render(explicit.to_bytes(), (60, 40), fonts=fonts).tobytes()
    )
    # With no font selected or configured, GDI draws with the System stock font; a bundled face stands in.
    image = render(implicit.to_bytes(), (60, 40), fonts=FontCollection([face]))
    assert [(s.requested, s.selected) for s in image.info["wmf_font_substitutions"]] == [("System", "Liberation Sans")]
    with pytest.raises(ValueError, match="Invalid default font"):
        FontCollection(default_font=request)


def test_extreme_mapping_wraps_its_extents():
    from pillow_wmf import Metafile, RasterContext, play

    source = Recorder()
    source.set_window_extent(1, 1)
    source.set_viewport_extent(32767, 32767)
    source.scale_viewport_extent(32767, 1, 32767, 1)
    source.scale_viewport_extent(32767, 1, 32767, 1)
    context = RasterContext(16, 16)
    # Extents are 32-bit: 32767 cubed wraps to 1073840127, as natively.
    assert play(Metafile.from_bytes(source.to_bytes()), context, strict=True) == ()
    assert context.mapping.viewport_extent == (1073840127, 1073840127)


def test_a_file_may_save_as_many_states_as_it_has_records_for():
    source = Recorder()
    for _ in range(5000):
        source.save_dc()
    source.set_viewport_origin(1, 1)
    source.restore_dc(1)
    source.set_pixel(0, 0, 255)
    image = render(source.to_bytes(), (2, 2))
    assert image.getpixel((0, 0)) == (255, 0, 0)
    assert image.getpixel((1, 1)) == (255, 255, 255)


def test_the_default_mode_is_that_of_gdi():
    source = Recorder().to_bytes()
    for options in ({}, {"playback": None}, {"playback": "gdi"}):
        assert render(source, (2, 2), **options).info["wmf_playback"] == "gdi"


@pytest.mark.parametrize("playback", ("gdi", "gdi+"))
def test_the_size_is_checked_before_anything_is_allocated(playback):
    source = Recorder().to_bytes()
    with pytest.raises(ResourceLimitError, match="1000000x1000000"):
        render(source, (1_000_000, 1_000_000), playback=playback)
    with pytest.raises(ResourceLimitError, match="3x2"):
        render(source, (3, 2), playback=playback, limits=Limits(max_painted_pixels=5))
