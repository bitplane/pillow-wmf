"""An EMF embedded in WMF comments replaces the records as SetWinMetaFileBits does.

``embedded_emf.json`` records, for each case of ``scripts/embedded_emf_cases.py``,
whether SetWinMetaFileBits returned the embedded EMF unchanged, and the WMF
GetWinMetaFileBits writes for that EMF (``native``), as observed by
``probe-windows-embedded-emf.py``. The rendering entry points choose the
embedded EMF exactly when Windows did; ``play`` still plays the records.
"""

import io
import json
import struct
from pathlib import Path

import pytest
from PIL import Image

from pillow_wmf import Metafile, RasterContext, UnsupportedOperation, play, render
from pillow_wmf.emf import Metafile as EnhancedMetafile
from pillow_wmf.emf import variable
from pillow_wmf.wmf.embedded import enhanced_metafile
from pillow_wmf.wmf.file import PlaceableHeader

NATIVE = json.loads(Path(__file__).with_name("embedded_emf.json").read_text())
SIZE = (96, 48)  # Not the frame's natural size, so the frame is stretched.


@pytest.fixture
def cases(load_script):
    return {name: (recorder.to_bytes(), emf) for name, recorder, emf in load_script("embedded_emf_cases.py")["cases"]()}


def loaded(data, size=SIZE):
    with Image.open(io.BytesIO(data)) as image:
        image.load(size=size)
        return image.copy()


def records(data, size=SIZE):
    context = RasterContext(*size, trace_calls=False)
    play(Metafile.from_bytes(data), context, strict=True)
    return context.image


def test_checksum_and_layout_reproduce_get_win_meta_file_bits(cases):
    assert cases["native"][0].hex() == NATIVE["native"]
    data = cases["native"][0]
    assert sum(struct.unpack(f"<{len(data) // 2}H", data)) & 0xFFFF == 0


@pytest.mark.parametrize("name", NATIVE["selected"])
def test_selection_matches_set_win_meta_file_bits(cases, name):
    data, emf = cases[name]
    found = enhanced_metafile(data, Metafile.from_bytes(data))
    selected = NATIVE["selected"][name]
    assert (found == emf) is selected or name == "not-an-emf"
    expected = render(emf, SIZE) if selected else records(data)
    assert render(data, SIZE).tobytes() == expected.tobytes()
    assert loaded(data).tobytes() == expected.tobytes()


def test_wrapper_that_is_not_an_emf_falls_back_to_records(cases):
    data, payload = cases["not-an-emf"]
    assert enhanced_metafile(data, Metafile.from_bytes(data)) == payload
    assert render(data, SIZE).tobytes() == records(data).tobytes()


def test_play_keeps_the_literal_records(cases):
    data, _ = cases["comments-then-drawing"]
    image = records(data)
    assert image.getpixel((10, 10)) == (255, 0, 0)
    assert (0, 0, 255) not in {color for _, color in image.getcolors(SIZE[0] * SIZE[1])}


def test_placeable_wrapper_is_outside_the_checksum(cases):
    data, emf = cases["multiple-chunks"]
    placeable = PlaceableHeader(0, 0, 640, 320).to_bytes() + data
    with Image.open(io.BytesIO(placeable)) as image:
        assert image.format == "WMF"  # That of the file, whatever it carries.
        size = image.size
        image.load()
        drawn = image.tobytes()
    assert drawn == render(emf, size).tobytes()


def test_unsupported_drawing_in_a_selected_emf_raises_without_fallback(load_script):
    """An EMF+-only picture is selected, and refused, rather than retried as records."""
    module = load_script("embedded_emf_cases.py")
    picture = EnhancedMetafile.from_bytes(module["emf"]())
    broken = EnhancedMetafile.build(
        (
            variable.Comment(b"EMF+" + struct.pack("<HHII4I", 0x4001, 0, 28, 16, 0xDBC01002, 0, 96, 96)),
            *picture.records[:-1],
        ),
        frame=picture.header.frame,
        bounds=picture.header.bounds,
    ).to_bytes()
    data = module["wmf"]([*module["chunks"](broken), module["red_square"]]).to_bytes()
    with pytest.raises(UnsupportedOperation, match=r"EMF\+ drawing"):
        render(data, SIZE)
    with Image.open(io.BytesIO(data)) as image, pytest.raises(OSError, match=r"EMF\+ drawing"):
        image.load(size=SIZE)


def test_embedded_emf_gives_its_frame(cases, monkeypatch):
    """Also when the wrapper is damaged further on, as opening doesn't read that far."""
    for name in ("native", *(name for name, selected in NATIVE["selected"].items() if selected)):
        data, emf = cases[name]
        with Image.open(io.BytesIO(data)) as image, Image.open(io.BytesIO(emf)) as direct:
            assert image.size == direct.size == (64, 64) and image.info["dpi"] == direct.info["dpi"], name
            assert "wmf_bbox" not in image.info
            image.load(dpi=192)
            direct.load(dpi=192)
            assert image.size == direct.size and image.tobytes() == direct.tobytes()
    data, _ = cases["native"]
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (10, 10) and image.info["wmf_full_size"] == (64, 64)


def test_placeable_bounds_come_before_an_embedded_frame(cases):
    data = PlaceableHeader(0, 0, 2880, 1440).to_bytes() + cases["native"][0]
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (144, 72) and image.info["dpi"] == (72, 72)
