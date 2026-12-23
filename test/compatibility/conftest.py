from pathlib import Path

import pytest
from reference_compare import compare_reference

from pillow_wmf import FontFace, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.surface import Surface

FONTS = Path(__file__).resolve().parents[1] / "fonts"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    compatibility_root = Path(__file__).parent.resolve()
    for item in items:
        if item.path.is_relative_to(compatibility_root):
            item.add_marker(pytest.mark.compatibility)


def _rows(surface):
    # Not ``surface.image``, which would make every row count as painted.
    data, stride = surface._image.tobytes(), surface.width * 3
    return [data[start : start + stride] for start in range(0, len(data), stride)]


@pytest.fixture(autouse=True)
def every_painted_row_is_noted(monkeypatch):
    """Compare the whole canvas around every GDI call: ``Surface.take`` would lose what is painted without a note."""
    create, execute, take = Surface.__init__, RasterContext._execute, Surface.take

    def create_with_notes(surface, *arguments, **options):
        create(surface, *arguments, **{**options, "notes": True})

    def checked_execute(context, token):
        surface = context.surface
        if not surface._notes:  # The picture itself, which GDI draws on in a window.
            return execute(context, token)
        noted, before = bytes(surface._changed), _rows(surface)
        surface._changed[:] = bytes(surface.height)
        result = execute(context, token)
        assert surface._notes, f"{token.call.name} asked for the canvas"
        for y, (old, new) in enumerate(zip(before, _rows(surface), strict=True)):
            assert old == new or surface._changed[y], f"{token.call.name} painted row {y} without a note"
            surface._changed[y] |= noted[y]
        return result

    def checked_take(surface):
        assert surface._notes, "The canvas of a device context was handed out"
        blank = bytes(surface.background) * surface.width
        for y, row in enumerate(_rows(surface)):
            assert row == blank or surface._changed[y], f"Row {y} is painted without a note"
        yield from take(surface)
        assert not any(surface._changed) and set(_rows(surface)) == {blank}

    monkeypatch.setattr(Surface, "__init__", create_with_notes)
    monkeypatch.setattr(RasterContext, "_execute", checked_execute)
    monkeypatch.setattr(Surface, "take", checked_take)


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
