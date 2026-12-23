"""The names at the top level serve both formats."""

import pytest
from PIL import ImageChops

from pillow_wmf import FormatError, Metafile, PlaceableHeader, RasterContext, Recorder, emf, play, wmf

FORMATS = {"wmf": wmf, "emf": emf}


def recording(name):
    recorder = Recorder(name)
    recorder.rectangle(1, 1, 7, 7)
    return recorder


@pytest.mark.parametrize("name", FORMATS)
def test_a_file_of_either_format_is_recorded_read_and_played(name):
    recorder = recording(name)
    metafile = Metafile.from_bytes(recorder.to_bytes())
    assert type(recorder) is FORMATS[name].Recorder and isinstance(recorder, Recorder)
    assert type(metafile) is FORMATS[name].Metafile and isinstance(metafile, Metafile)
    assert metafile.to_bytes() == recorder.to_bytes()
    canvas = RasterContext(8, 8)
    assert play(metafile, canvas, strict=True) == ()
    assert canvas.image.getextrema()[0] == (0, 255)


@pytest.mark.parametrize("name", FORMATS)
def test_a_file_is_built_in_the_format_of_its_records(name):
    metafile = recording(name).metafile()
    assert type(Metafile.build(metafile.records)) is FORMATS[name].Metafile
    assert Metafile(metafile.header, metafile.records) == metafile


def test_a_wmf_is_the_default():
    assert type(Recorder()) is wmf.Recorder
    placeable = PlaceableHeader(0, 0, 8, 8, 96)
    assert Metafile.build([], placeable=placeable) == wmf.Metafile.build([], placeable=placeable)


def test_the_frame_of_an_emf_and_the_units_of_a_wmf_are_fitted_to_a_rectangle():
    boxes = {}
    for name in FORMATS:
        canvas = RasterContext(20, 20)
        play(recording(name).metafile(), canvas, rect=(10, 10, 20, 20))
        boxes[name] = ImageChops.invert(canvas.image).getbbox()
    left, top, right, bottom = boxes["emf"]
    assert left in (10, 11) and top in (10, 11) and right in (19, 20) and bottom in (19, 20)
    assert boxes["wmf"] == (11, 11, 17, 17)


def test_what_is_neither_format_is_refused():
    with pytest.raises(FormatError):
        Metafile.from_bytes(b"neither")
    with pytest.raises(ValueError, match="Unknown metafile format: 'svg'"):
        Recorder("svg")


@pytest.mark.parametrize("Metafile", [Metafile, wmf.Metafile])
def test_a_wrong_placeable_checksum_does_not_stop_a_wmf(Metafile):
    """The pictures ignore it, so reading does too, and leaves it to be seen, kept or checked."""
    data = recording("wmf").to_bytes(placeable=PlaceableHeader(0, 0, 8, 8, 96))
    wrong = data[:20] + bytes([data[20] ^ 1]) + data[21:]
    metafile = Metafile.from_bytes(wrong)
    assert metafile.records == Metafile.from_bytes(data).records
    assert not metafile.placeable.checksum_valid and Metafile.from_bytes(data).placeable.checksum_valid
    assert metafile.to_bytes() == wrong and metafile.to_bytes(canonical=True) == data
    with pytest.raises(FormatError, match="checksum"):
        Metafile.from_bytes(wrong, validate_checksum=True)


def test_a_format_is_chosen_to_derive_from():
    with pytest.raises(TypeError, match="Derive from the Recorder in"):
        type("Mine", (Recorder,), {})
