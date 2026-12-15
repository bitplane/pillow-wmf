"""Real metafiles from US federal documents in govdocs1 play without a refusal.

Their text is in Microsoft faces, so their pixels are font-blocked and they have
no Windows reference. With no system fonts, each reports exactly the faces it
substitutes, and nothing is approximated.
"""

import json
from hashlib import sha256
from pathlib import Path

import pytest

from pillow_wmf import SystemFontCollection, render

DATA = Path(__file__).parent / "data" / "govdocs1"
PROVENANCE = json.loads((DATA / "provenance.json").read_text())["files"]
CASES = [(name, mode) for name, entry in PROVENANCE.items() for mode in entry["playback"]]


def test_every_file_has_provenance():
    files = {path.name for path in DATA.iterdir() if path.suffix in (".wmf", ".emf")}
    assert files == set(PROVENANCE)
    for name, entry in PROVENANCE.items():
        assert sha256((DATA / name).read_bytes()).hexdigest() == entry["sha256"], name


@pytest.mark.parametrize("name,playback", CASES, ids=[f"{name}-{mode}" for name, mode in CASES])
def test_plays_without_a_refusal(name, playback):
    image = render((DATA / name).read_bytes(), (128, 128), playback=playback, fonts=SystemFontCollection(paths=[]))
    assert image.info["wmf_playback"] == playback
    substituted = {s.requested for s in image.info.get("wmf_font_substitutions", ())}
    assert substituted == set(PROVENANCE[name]["substitutions"])
    assert not image.info.get("wmf_approximations")
