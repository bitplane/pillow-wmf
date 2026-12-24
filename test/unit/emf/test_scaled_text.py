"""Shaped text in a recording that is played at another size.

``scaled_text.json.gz`` holds what Windows made of the ``SCALED`` cases in ``scripts/current_position_cases.py``: the
records of each, and of each in a path bracket, and for two sizes a checksum of the picture played from the first and
the path played from the second.
"""

import gzip
import json
from pathlib import Path

import pytest
from test_position_calls import FONTS, SCRIPT, Drawing, checksum, points

from pillow_wmf.emf import Metafile
from pillow_wmf.emf.player import Playback

NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("scaled_text.json.gz").read_bytes()))
SIZES = {"90": (90, 77), "200": (200, 170)}
# "hebrew_between" has a letter that its font lacks. Under a scale, a letter beside Hebrew that is centred or ends at
# the reference point can be a pixel off, and so can a whole text in a vector font.
KNOWN = ("hebrew_between", "vector_mixed")


def known(case):
    return any(name in case for name in KNOWN) or ("set_text_alignment" in case and "hebrew_mixed" in case)


def test_the_cases_are_those_windows_ran():
    assert list(NATIVE) == SCRIPT["SCALED"]


@pytest.mark.parametrize("name", SIZES)
def test_letters_stand_where_windows_has_them_at_another_size(name):
    width, height = SIZES[name]
    different = set()
    for case, native in NATIVE.items():
        if known(case):
            continue
        whole, bracketed = (Drawing(256, 256, fonts=FONTS) for _ in range(2))
        for dc, data in zip((whole, bracketed), native["records"], strict=True):
            Playback(Metafile.from_bytes(bytes.fromhex(data)), dc, rect=(0, 0, width, height)).run()
        picture, path = native[name]
        # The background's edge can be a pixel off in a path.
        if checksum(whole) != picture or points(bracketed.ended, text=True)[4:] != path[4:]:
            different.add(case)
    assert not different
