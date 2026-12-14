"""Every WMF of the compatibility tests plays through GDI+, or says what is missing."""

from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.emfplus import Graphics, play_wmf

ROOT = Path(__file__).resolve().parents[2]
SOURCES = sorted((ROOT / "compatibility/wmf").rglob("*.wmf"))


@pytest.fixture(scope="module")
def fonts():
    return FontCollection([FontFace.from_path(path) for path in sorted((ROOT / "fonts").glob("*.ttf"))])


@pytest.mark.parametrize("source", SOURCES, ids=[path.stem for path in SOURCES])
def test_no_file_fails_in_an_unexpected_way(source, fonts):
    omissions = play_wmf(source.read_bytes(), Graphics(64, 64, fonts=fonts))
    assert all(item.reason for item in omissions)
