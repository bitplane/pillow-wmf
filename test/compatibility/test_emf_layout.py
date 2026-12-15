import contextlib
import runpy
from pathlib import Path

import pytest
from reference_cases import comparisons, discover_pairs, playback_of, uses_gdiplus
from reference_compare import compare_reference

from pillow_wmf import FontCollection, FontFace, FormatError
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.emf import Metafile
from pillow_wmf.emfplus.validation import file_header

ROOT = Path(__file__).resolve().parents[2]
EMF_ROOT = Path(__file__).parent / "emf"
PAIRS = discover_pairs(EMF_ROOT)
COMPARISONS = list(comparisons(PAIRS))
IDS = [
    png.relative_to(EMF_ROOT).as_posix() + " in a window" * (playback != playback_of(source))
    for source, png, playback in COMPARISONS
]


def test_generated_font_modules_are_reproducible() -> None:
    script = runpy.run_path(str(ROOT / "scripts" / "font_edge_fixtures.py"))
    for name, data in script["font_modules"]().items():
        assert (ROOT / "test/fonts" / name).read_bytes() == data
    broken = runpy.run_path(str(ROOT / "scripts" / "broken_fonts.py"))["broken_fonts"]()
    assert sorted(path.name for path in (ROOT / "test/fonts/broken").iterdir()) == sorted(broken)
    for name, data in broken.items():
        assert (ROOT / "test/fonts/broken" / name).read_bytes() == data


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


def test_gdiplus_fixtures_play_as_their_names_say() -> None:
    sources = {source for source, _ in PAIRS if uses_gdiplus(source)}
    assert sources
    for source in sources:
        header = file_header(Metafile.from_bytes(source.read_bytes()))
        assert (header is None) == ("-plain-" in source.name), source.name


def test_fixtures_have_a_copy_for_the_window_where_their_picture_differs() -> None:
    """The copy is the same file, and has another picture. Without one the reference is for both."""
    copies = [source for source, _ in PAIRS if playback_of(source) == "gdi+window"]
    assert copies
    for source in copies:
        original = source.with_name(source.name.replace("emfplus-window-", "emfplus-"))
        assert source.read_bytes() == original.read_bytes()


@pytest.fixture(scope="module")
def fonts():
    # The controlled faces the reference workflow installs on the oracle.
    faces = [
        FontFace.from_path(path)
        for suffix in ("ttf", "otf")
        for path in sorted((ROOT / "test/fonts").glob(f"*.{suffix}"))
    ]
    for path in sorted((ROOT / "test/fonts").glob("*.fon")):
        faces += BitmapFontFace.from_path(path)
    for path in sorted((ROOT / "test/fonts/broken").glob("*.ttf")):
        # Fonts with broken tables, installed where Windows loads them.
        with contextlib.suppress(FormatError):
            faces.append(FontFace.from_path(path))
    # Linked as the reference workflow links them in Windows' registry.
    links = runpy.run_path(str(ROOT / "scripts" / "kerning_font.py"))["LINKS"]
    fallbacks = {family: tuple(name for _, name in targets) for family, targets in links.items()}
    return FontCollection([*faces, FontFace.bundled_sans()], fallbacks=fallbacks)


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
