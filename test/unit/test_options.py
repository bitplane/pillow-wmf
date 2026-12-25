"""The options that recorders and conversions share: the same names, and the same errors for what is none."""

import re
from inspect import signature

import pytest

from pillow_wmf import (
    FontCollection,
    Limits,
    RasterContext,
    Recorder,
    ResourceLimitError,
    UnsupportedOperation,
    emf,
    emfplus,
    play,
    wmf,
)
from pillow_wmf.emf.bitmaps import StretchDIBits
from pillow_wmf.mapping import ReferenceDevice

SHARED = "device", "fonts", "limits", "as_windows", "omissions"


def recorded(kind):
    recorder = Recorder(kind)
    recorder.rectangle(0, 0, 50, 50)
    return recorder.metafile()


ENHANCED, WINDOWS = recorded("emf"), recorded("wmf")
PLUS = emfplus.Recorder().metafile()
CALLS = {
    "from_emf": (wmf.from_emf, ENHANCED),
    "from_wmf": (emf.from_wmf, WINDOWS),
    "dual": (emfplus.dual, PLUS),
    "emf.Recorder": (emf.Recorder,),
    "emfplus.Recorder": (emfplus.Recorder,),
}


@pytest.mark.parametrize("name", CALLS)
def test_an_option_of_another_type_is_told_by_its_name(name):
    call, *source = CALLS[name]
    options = [option for option in SHARED if option in signature(call).parameters and option != "as_windows"]
    assert "fonts" in options
    for option in options:
        with pytest.raises(TypeError, match=f"^{option} must be "):
            call(*source, **{option: "screen"})


@pytest.mark.parametrize("name", ("from_emf", "from_wmf", "dual"))
def test_a_conversion_takes_what_it_converts(name):
    call, source = CALLS[name]
    other = WINDOWS if isinstance(source, emf.Metafile) else ENHANCED
    for wrong, said in ((other, r"(emf|wmf)\.Metafile"), (source.to_bytes(), "bytes"), (None, "NoneType")):
        with pytest.raises(
            TypeError, match=rf"^metafile must be what (emf|wmf)\.Metafile\.from_bytes reads, not {said}$"
        ):
            call(wrong)


@pytest.mark.parametrize("call, source", (CALLS["from_emf"], CALLS["from_wmf"]))
@pytest.mark.parametrize("mode", (0, 9, -1))
def test_a_mode_must_be_known(call, source, mode):
    with pytest.raises(ValueError, match="Unknown mapping mode"):
        call(source, mode=mode)


@pytest.mark.parametrize("mode", ("8", 8.0, None))
@pytest.mark.parametrize(("call", "source"), (CALLS["from_emf"], CALLS["from_wmf"]))
def test_a_mode_is_an_integer(call, source, mode):
    with pytest.raises(TypeError, match="mode must be an integer"):
        call(source, mode=mode)


@pytest.mark.parametrize(
    "extents, error, said",
    (
        ((100,), ValueError, "extents must have 2 items, not 1"),
        ((10.5, 3), TypeError, "extents[0] must be an integer, not float"),
        ((1, 2**31), ValueError, "extents[1] must be from -2147483648 to 2147483647"),
    ),
)
def test_extents_are_two_integers(extents, error, said):
    with pytest.raises(error, match=f"^{re.escape(said)}$"):
        emf.from_wmf(WINDOWS, extents=extents)


def test_extents_must_fit_an_emf():
    with pytest.raises(ValueError, match="too large for an EMF"):
        emf.from_wmf(WINDOWS, mode=4, extents=(2**31 - 1, 100))


def test_a_file_too_small_for_windows_is_no_wrong_value():
    small = wmf.Metafile.build(WINDOWS.records, placeable=wmf.PlaceableHeader(0, 0, 1, 1, 1440))
    with pytest.raises(UnsupportedOperation, match="less than a pixel"):
        emf.from_wmf(small, as_windows=True)


@pytest.mark.parametrize("rect", ((0, 0, 10), (0, 0, 9.5, 9), (0, 0, 2**40, 9), 5))
@pytest.mark.parametrize("target", (emf.Recorder, wmf.Recorder, emfplus.Recorder, lambda: RasterContext(9, 9)))
def test_a_rectangle_has_four_integers(target, rect):
    with pytest.raises((TypeError, ValueError), match="^rect"):
        play(ENHANCED, target(), rect=rect)


def test_a_device_has_two_sizes():
    with pytest.raises(TypeError, match=r"^pixels\[1\] must be an integer, not float$"):
        ReferenceDevice((640, 480.5), (320, 240))
    with pytest.raises(ValueError, match="^millimetres must have 2 items, not 1$"):
        ReferenceDevice((640, 480), (320,))


@pytest.mark.parametrize(
    "recorder, options, error, said",
    (
        (emfplus.Recorder, {"dpi": 96}, TypeError, "dpi must be a sequence, not int"),
        (emfplus.Recorder, {"dpi": (0, 96)}, ValueError, "dpi must be above zero"),
        (emfplus.Recorder, {"frame": (0, 0, 9)}, ValueError, "frame must have 4 items, not 3"),
        (emfplus.Recorder, {"version": 3}, ValueError, "version must be VERSION_1 or VERSION_1_1"),
        (emf.Recorder, {"page_width": 5.5}, TypeError, "page_width must be an integer, not float"),
    ),
)
def test_the_options_of_one_recorder_are_told_by_their_names(recorder, options, error, said):
    with pytest.raises(error, match=f"^{re.escape(said)}$"):
        recorder(**options)


def test_the_limits_of_a_conversion_to_an_emf_hold_for_what_it_draws():
    recorder = wmf.Recorder()
    recorder.rectangle(0, 0, 50, 50)
    recorder.bit_blt(50, 0, 9, 9, 45, 45, 0xCC0020)
    metafile = recorder.metafile()
    converted = emf.from_wmf(metafile, extents=(2540, 2540))
    assert converted == emf.from_wmf(metafile, extents=(2540, 2540), limits=Limits(max_bitmap_pixels=96 * 96))
    with pytest.raises(UnsupportedOperation, match="too large"):
        emf.from_wmf(metafile, extents=(2540, 2540), limits=Limits(max_bitmap_pixels=95 * 95))


def test_the_limits_of_a_conversion_can_be_raised():
    header = (40).to_bytes(4, "little") + (9).to_bytes(4, "little") * 2 + b"\1\0\x18\0" + bytes(24)
    bitmap = StretchDIBits(0, 0, 9, 9, 0, 0, 0, 0, 9, 9, 80, 40, 120, 252, 0, 0xCC0020, 9, 9, header + bytes(252))
    metafile = emf.Metafile.build([bitmap], bounds=(0, 0, 9, 9), frame=(0, 0, 900, 900))
    wmf.from_emf(metafile, fonts=FontCollection(), limits=Limits(max_bitmap_pixels=81))
    with pytest.raises(ResourceLimitError):
        wmf.from_emf(metafile, limits=Limits(max_bitmap_pixels=80))
