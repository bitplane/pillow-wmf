from pathlib import Path

import pytest
from reference_compare import compare_reference

from pillow_wmf import FontFace
from pillow_wmf.bitmap_font import BitmapFontFace

FONTS = Path(__file__).resolve().parents[1] / "fonts"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    compatibility_root = Path(__file__).parent.resolve()
    for item in items:
        if item.path.is_relative_to(compatibility_root):
            item.add_marker(pytest.mark.compatibility)


@pytest.fixture(scope="session")
def controlled_faces():
    """The faces the reference workflow installs on the oracle, but for those with broken tables."""
    faces = [FontFace.from_path(path) for suffix in ("ttf", "otf") for path in sorted(FONTS.glob(f"*.{suffix}"))]
    return [*faces, *(face for path in sorted(FONTS.glob("*.fon")) for face in BitmapFontFace.from_path(path))]


@pytest.fixture(scope="session")
def assert_windows_pixels():
    def check(source: Path, png: Path, playback: str, fonts) -> None:
        assert png.is_file(), f"Missing Windows reference: {png.name}"
        result = compare_reference(source, png, fonts=fonts, playback=playback)
        # Text in a face standing in for one Windows drew with is never exact evidence.
        assert not result.substitutions, f"{source.name}: {result.substitutions}"
        assert result.differing_pixels == 0, (
            f"{source.name}: {result.differing_pixels} pixels differ from Windows; "
            f"first (x, y, actual, Windows): {result.first}"
        )

    return check
