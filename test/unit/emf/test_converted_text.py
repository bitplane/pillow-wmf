"""Text of a WMF, and what is drawn from where it ends, in the EMF that is made of it."""

from dataclasses import replace
from pathlib import Path

import pytest
from PIL import ImageChops

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.constants import OPAQUE, TA_CENTER, TA_RIGHT, TA_RTLREADING, TA_UPDATECP, TRANSPARENT
from pillow_wmf.emf import from_wmf
from pillow_wmf.objects import FontRequest
from pillow_wmf.rendering import render
from pillow_wmf.wmf import PlaceableHeader, Recorder
from pillow_wmf.wmf.records import UnknownRecord

FACE = FontFace.from_path(Path(__file__).parents[2] / "fonts/any-marks.ttf")
FACE_NAME = "Pillow WMF Any Marks"
SIZE = 400, 100
HEBREW = 177


def recorded(text="", *, angle=0, alignment=0, ruled=False, start=(200, 50), advances=()):
    """A recorder with a text on a page of ``SIZE``, underlined and on a colour if it is ``ruled``."""
    dc = Recorder()
    dc.set_window_origin(0, 0)
    dc.set_window_extent(*SIZE)
    dc.select_object(
        dc.create_font(
            FontRequest(
                -16,
                escapement=angle,
                orientation=angle,
                charset=HEBREW,
                underline=ruled,
                quality=3,
                face_name=FACE_NAME,
            )
        )
    )
    dc.set_text_alignment(alignment)
    dc.set_background_mode(OPAQUE if ruled else TRANSPARENT)
    dc.set_background_color(0x80FFFF)
    if alignment & TA_UPDATECP:
        dc.move_to(*start)
    dc.ext_text_out(*start, text.encode("cp1255"), advances=advances)
    return dc


def differing(dc, *, dpi=None):
    """How many pixels of the picture are others in the EMF, at the size that both have by themselves."""
    placeable = None if dpi is None else PlaceableHeader(0, 0, *SIZE, dpi)
    source = dc.metafile(placeable=placeable)
    fonts = FontCollection([FACE])
    size = (1024, 256) if dpi is None else tuple(round(side * 96 / dpi) for side in SIZE)
    ours, theirs = (
        render(each.to_bytes(), size, fonts=fonts).convert("RGB") for each in (from_wmf(source, fonts=fonts), source)
    )
    assert theirs.getcolors(1 << 20)[1:]  # Something is drawn.
    return ImageChops.difference(ours, theirs).convert("L", (1, 1, 1, 0)).point(bool).histogram()[1]


@pytest.mark.parametrize("ruled", (False, True), ids=("plain", "ruled"))
@pytest.mark.parametrize("angle", (0, 900, 1800))
@pytest.mark.parametrize("alignment", (0, TA_RTLREADING, TA_RIGHT | TA_RTLREADING, TA_CENTER))
@pytest.mark.parametrize("text", ("אבש fia", "fia אבש", "אבש 1 fi", "אב\tש A"), ids=ascii)
def test_text_in_both_directions(text, alignment, angle, ruled):
    assert differing(recorded(text, angle=angle, alignment=alignment, ruled=ruled)) == 0
    assert differing(recorded(text, angle=angle, alignment=alignment, ruled=ruled), dpi=96) == 0


@pytest.mark.parametrize("advances", ((), (7,)))
@pytest.mark.parametrize(("angle", "alignment"), ((900, 0), (2700, TA_RIGHT), (900, TA_CENTER)))
def test_turned_and_ruled_text_without_a_letter(angle, alignment, advances):
    # The page goes by whole pixels of the reference device, and only the ends of the text show where it lies.
    dc = recorded(" ", angle=angle, alignment=alignment, ruled=True, advances=advances)
    assert differing(dc, dpi=300) == 0


def moved(dc):
    dc.set_window_origin(-25, -25)


def moved_and_drawn(dc):
    dc.set_window_origin(-25, -25)
    dc.rectangle(50, 50, 75, 75)


@pytest.mark.parametrize("between", (None, moved, moved_and_drawn), ids=("next", "moved", "drawn"))
@pytest.mark.parametrize("angle", (0, 300, 900))
def test_a_line_starts_where_the_text_ended(angle, between):
    for dpi in None, 96:
        dc = recorded("Aafi", angle=angle, alignment=TA_UPDATECP, start=(50, 50))
        if between is not None:
            between(dc)
        dc.line_to(325, 50)
        assert differing(dc, dpi=dpi) == 0


def test_an_unknown_record_may_come_first():
    metafile = recorded("Aafi").metafile()
    changed = replace(metafile, records=(UnknownRecord(0x7F, b"\0\0"), *metafile.records))
    fonts = FontCollection([FACE])
    assert from_wmf(changed, fonts=fonts).header.frame == from_wmf(metafile, fonts=fonts).header.frame
