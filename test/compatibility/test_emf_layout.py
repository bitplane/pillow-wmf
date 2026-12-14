import runpy
from pathlib import Path

import pytest
from reference_cases import discover_pairs, uses_gdiplus
from reference_compare import compare_reference

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.emf import Metafile
from pillow_wmf.emfplus.validation import file_header

ROOT = Path(__file__).resolve().parents[2]
EMF_ROOT = Path(__file__).parent / "emf"
PAIRS = discover_pairs(EMF_ROOT)

# Only the missing playback mode is an expected failure, and only for GDI+
# references. A missing PNG still fails, and once reference_compare.py has the
# mode, so does this mark: delete it then, and every pixel counts.
GDIPLUS = pytest.mark.xfail(raises=NotImplementedError, strict=True, reason="Playback has no GDI+ mode")


def reference_params():
    for source, png in PAIRS:
        name = png.relative_to(EMF_ROOT).as_posix()
        yield pytest.param(source, png, id=name, marks=[GDIPLUS] if uses_gdiplus(source) else [])


def test_generated_font_modules_are_reproducible() -> None:
    script = runpy.run_path(str(ROOT / "scripts" / "font_edge_fixtures.py"))
    for name, data in script["font_modules"]().items():
        assert (ROOT / "test/fonts" / name).read_bytes() == data


def test_generated_fixtures_are_reproducible_and_playable() -> None:
    cases = runpy.run_path(str(ROOT / "scripts" / "generate-emf-fixtures.py"))["cases"]
    generated = set()
    for name, metafile in cases():
        assert name not in generated, f"Duplicate generated fixture: {name}"
        generated.add(name)
        source = (EMF_ROOT / f"{name}.emf").read_bytes()
        assert source == metafile.to_bytes()
        assert Metafile.from_bytes(source).to_bytes() == source
    committed = {path.stem for path in EMF_ROOT.glob("*.emf")}
    assert committed == generated, f"Stale generated fixtures: {sorted(committed - generated)}"


def test_gdiplus_fixtures_play_as_emf_plus() -> None:
    sources = {source for source, _ in PAIRS if uses_gdiplus(source)}
    assert sources
    for source in sources:
        assert file_header(Metafile.from_bytes(source.read_bytes())) is not None, source.name


@pytest.fixture(scope="module")
def fonts():
    # The controlled faces the reference workflow installs on the oracle.
    faces = [FontFace.from_path(path) for path in sorted((ROOT / "test/fonts").glob("*.ttf"))]
    for path in sorted((ROOT / "test/fonts").glob("*.fon")):
        faces += BitmapFontFace.from_path(path)
    return FontCollection(faces)


@pytest.mark.parametrize("source_path,png_path", list(reference_params()))
def test_windows_pixels(source_path: Path, png_path: Path, fonts) -> None:
    assert png_path.is_file(), f"Missing Windows reference: {png_path.name}"
    result = compare_reference(source_path, png_path, fonts=fonts)
    assert result.differing_pixels == 0, (
        f"{source_path.name}: {result.differing_pixels} pixels differ from Windows; "
        f"first (x, y, actual, Windows): {result.first}"
    )
