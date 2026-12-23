"""The WMF loader identifies, places and plays a file for any front-end."""

import struct
from io import BytesIO

import pytest
from PIL import Image, UnidentifiedImageError

from pillow_wmf import FormatError, PlaceableHeader, RasterContext, Recorder, UnsupportedOperation, render
from pillow_wmf.objects import FontRequest
from pillow_wmf.text import FontCollection
from pillow_wmf.wmf import loader


def _drawing():
    recorder = Recorder()
    recorder.set_pixel(2, 3, 255)
    return recorder.to_bytes()


@pytest.mark.parametrize("placeable", [False, True])
def test_accepts_plain_and_placeable_headers(placeable):
    data = (PlaceableHeader(0, 0, 32, 16, 1440).to_bytes() if placeable else b"") + _drawing()
    assert loader.accepts(data[:16])
    assert not loader.accepts(b"\x01\x00\x00\x00 EMF")


def of_type_0(data, size=None, max_record=None, members=0, version=0x0300, header_size=9):
    old = struct.unpack_from("<IHI", data, 6)
    sizes = (old[0] if size is None else size, old[1], old[2] if max_record is None else max_record)
    return struct.pack("<3HIHIH", 0, header_size, version, *sizes, members) + data[18:]


@pytest.mark.parametrize("version", [0x0100, 0x0300])
def test_a_header_of_type_0_is_that_of_a_metafile_in_memory(version):
    drawing = _drawing()
    data = of_type_0(drawing, version=version)
    assert loader.accepts(data[:16]) and loader.accepts(data[:8])
    metafile = loader.read(data)
    assert metafile.header.type == 0 and metafile.to_bytes() == data
    assert metafile.records == loader.read(drawing).records
    assert render(data, (16, 16)).tobytes() == render(drawing, (16, 16)).tobytes()
    placeable = PlaceableHeader(0, 0, 8, 8, 72).to_bytes()
    with Image.open(BytesIO(placeable + data)) as image, Image.open(BytesIO(placeable + drawing)) as expected:
        assert image.size == expected.size == (8, 8) and image.convert("L").getextrema()[0] < 255
        assert image.tobytes() == expected.tobytes()
    with Image.open(BytesIO(data)) as image:
        assert image.format == "WMF"


@pytest.mark.parametrize(
    "change",
    [
        {"size": 0},
        {"size": 11},
        {"max_record": 2},
        {"max_record": 1 << 16},
        {"members": 1},
        {"version": 0x0200},
        {"version": 0},
        {"header_size": 0},
    ],
)
def test_a_header_of_type_0_needs_sizes_that_fit_together(change):
    data = of_type_0(_drawing(), **change)
    with pytest.raises(FormatError):
        loader.read(data)
    with pytest.raises(UnidentifiedImageError):
        Image.open(BytesIO(data))
    # The other types say enough by themselves.
    if set(change) <= {"size", "max_record", "members"}:
        assert loader.read(b"\1" + data[1:]).records


def test_placement_comes_from_usable_placeable_bounds():
    drawing = _drawing()
    assert loader.placement(drawing[: loader.HEADER_BYTES]) is None
    placed = PlaceableHeader(-4, 2, 28, 18, 1440).to_bytes() + drawing
    assert loader.placement(placed[: loader.HEADER_BYTES]) == loader.Placement((-4, 2, 28, 18), 1440)
    reversed_bounds = PlaceableHeader(8, 0, 8, 16, 1440).to_bytes() + drawing
    zero_density = placed[:14] + bytes(2) + placed[16:]
    for unusable in (reversed_bounds, zero_density):
        assert loader.placement(unusable[: loader.HEADER_BYTES]) is None


def test_placement_rejects_an_invalid_header():
    with pytest.raises(FormatError):
        loader.placement(b"\x01\x00\x09\x00" + bytes(14))
    with pytest.raises(FormatError):
        loader.placement(_drawing()[:10])


def test_play_into_maps_the_placement_onto_the_context():
    data = PlaceableHeader(0, 0, 8, 8, 1440).to_bytes() + _drawing()
    context = RasterContext(16, 16)
    loader.play_into(context, data, loader.placement(data[: loader.HEADER_BYTES]))
    assert context.image.getpixel((4, 6)) == (255, 0, 0)
    unplaced = RasterContext(16, 16)
    loader.play_into(unplaced, data, None)
    assert unplaced.image.getpixel((2, 3)) == (255, 0, 0)


def test_play_into_is_strict():
    recorder = Recorder()
    request = FontRequest(height=-12, charset=128, face_name="Unavailable Face")
    recorder.select_object(recorder.create_font(request))
    recorder.text_out(0, 0, "\u4e9c".encode("cp932"))
    # The bundled face that stands in has no kanji, and the caller asked to refuse missing glyphs.
    fonts = FontCollection([], missing_glyph="error")
    with pytest.raises(UnsupportedOperation, match="Missing glyph"):
        loader.play_into(RasterContext(4, 4, fonts=fonts), recorder.to_bytes(), None)
