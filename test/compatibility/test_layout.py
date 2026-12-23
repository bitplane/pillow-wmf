import runpy
from pathlib import Path

import pytest
from PIL import Image
from reference_cases import comparisons, discover_pairs, playback_of

from pillow_wmf import FontCollection, Metafile, TraceContext, play

ROOT = Path(__file__).resolve().parents[2]
WMF_ROOT = Path(__file__).parent / "wmf"
PAIRS = discover_pairs(WMF_ROOT)
COMPARISONS = list(comparisons(PAIRS))
IDS = [
    png.relative_to(WMF_ROOT).as_posix() + " in a window" * (playback != playback_of(source))
    for source, png, playback in COMPARISONS
]


@pytest.fixture(scope="module")
def fonts(controlled_faces):
    return FontCollection(controlled_faces)


def test_wmf_suite_is_present() -> None:
    assert WMF_ROOT.is_dir()
    assert list(WMF_ROOT.glob("*.wmf"))


def test_generated_fixtures_are_reproducible_and_playable() -> None:
    generator = runpy.run_path(str(ROOT / "scripts" / "generate-wmf-fixtures.py"))
    cases, played_calls = generator["cases"], generator["played_calls"]
    generated = set()
    with generator["kept_calls"]():
        for name, recorder in cases():
            assert name not in generated, f"Duplicate generated fixture: {name}"
            generated.add(name)
            source = (WMF_ROOT / f"{name}.wmf").read_bytes()
            assert source == recorder.to_bytes()
            parsed = Metafile.from_bytes(source)
            assert parsed.to_bytes() == source
            trace = TraceContext()
            assert play(parsed, trace, strict=True) == ()
            # The codec round trip above is lossless, but playback changes some calls.
            expected = played_calls(recorder.calls)
            assert expected is None or trace.calls == expected
    committed = {path.stem for path in WMF_ROOT.glob("*.wmf")}
    assert committed == generated, f"Stale generated fixtures: {sorted(committed - generated)}"


def test_committed_references_are_valid() -> None:
    for _source_path, png_path in PAIRS:
        assert png_path.is_file(), f"Missing Windows reference: {png_path.name}"
        with Image.open(png_path) as image:
            assert image.format == "PNG"
            assert image.mode == "RGB"
            assert image.width > 0 and image.height > 0


@pytest.mark.parametrize("source_path,png_path,playback", COMPARISONS, ids=IDS)
def test_windows_pixels(source_path, png_path, playback, fonts, assert_windows_pixels) -> None:
    assert_windows_pixels(source_path, png_path, playback, fonts)
