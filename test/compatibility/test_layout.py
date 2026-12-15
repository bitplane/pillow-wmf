import runpy
from pathlib import Path

import pytest
from PIL import Image
from reference_cases import comparisons, discover_pairs, playback_of
from reference_compare import compare_reference

from pillow_wmf import FontCollection, FontFace, Metafile, TraceContext, play
from pillow_wmf.bitmap_font import BitmapFontFace

ROOT = Path(__file__).resolve().parents[2]
WMF_ROOT = Path(__file__).parent / "wmf"
PAIRS = discover_pairs(WMF_ROOT)
COMPARISONS = list(comparisons(PAIRS))
IDS = [
    png.relative_to(WMF_ROOT).as_posix() + " in a window" * (playback != playback_of(source))
    for source, png, playback in COMPARISONS
]


@pytest.fixture(scope="module")
def fonts():
    faces = [
        FontFace.from_path(path)
        for suffix in ("ttf", "otf")
        for path in sorted((ROOT / "test/fonts").glob(f"*.{suffix}"))
    ]
    modules = [BitmapFontFace.from_path(path) for path in sorted((ROOT / "test/fonts").glob("*.fon"))]
    return FontCollection([*faces, *(face for module in modules for face in module)])


def test_wmf_suite_is_present() -> None:
    assert WMF_ROOT.is_dir()
    assert list(WMF_ROOT.glob("*.wmf"))


def test_generated_fixtures_are_reproducible_and_playable(playback_calls) -> None:
    cases = runpy.run_path(str(ROOT / "scripts" / "generate-wmf-fixtures.py"))["cases"]
    generated = set()
    for name, recorder in cases():
        assert name not in generated, f"Duplicate generated fixture: {name}"
        generated.add(name)
        source = (WMF_ROOT / f"{name}.wmf").read_bytes()
        assert source == recorder.to_bytes()
        parsed = Metafile.from_bytes(source)
        assert parsed.to_bytes() == source
        trace = TraceContext()
        assert play(parsed, trace, strict=True) == ()
        # The codec round trip above is lossless. Playback has one font
        # normalization: WMF cannot request GDI's UTF-8 charset extension.
        assert trace.calls == playback_calls(recorder.calls)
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
def test_windows_pixels(source_path: Path, png_path: Path, playback: str, fonts) -> None:
    assert png_path.is_file(), f"Missing Windows reference: {png_path.name}"
    result = compare_reference(source_path, png_path, fonts=fonts, playback=playback)
    # Text in a face standing in for one Windows drew with is never exact evidence.
    assert not result.substitutions, f"{source_path.name}: {result.substitutions}"
    assert result.differing_pixels == 0, (
        f"{source_path.name}: {result.differing_pixels} pixels differ from Windows; "
        f"first (x, y, actual, Windows): {result.first}"
    )
