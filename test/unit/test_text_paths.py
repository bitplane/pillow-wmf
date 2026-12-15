"""Text inside a path bracket on a drawing DC.

``text_paths.json`` holds what GetPath returned on Windows, in 28.4 device
units, after each call below on the 32-bit reference DIB: (type, x, y) with
PT_MOVETO 6, PT_LINETO 2, PT_BEZIERTO 4 and PT_CLOSEFIGURE 1. A closed
glyph contour ends in a line back to its start; a rectangle's last corner
closes it.
"""

import json
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, FontRequest, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("text_paths.json").read_text())
LAYOUT, CURVES, RASTER, VECTOR = "Pillow WMF Test", "Pillow WMF Curves", "Pillow WMF Raster", "Pillow WMF Several"


@pytest.fixture(scope="module")
def fonts():
    faces = [FontFace.from_path(ROOT / f"test/fonts/{name}.ttf") for name in ("layout", "curves")]
    for name in ("raster", "vector"):
        faces += BitmapFontFace.from_path(ROOT / f"test/fonts/{name}.fon")
    return FontCollection(faces)


def text(height=-20, face=LAYOUT, mode=1, x=10, y=10, string="AB", options=0, rect=None, advances=(), **fields):
    def draw(dc):
        dc.select_object(dc.create_font(FontRequest(height=height, weight=400, quality=3, face_name=face, **fields)))
        dc.set_background_mode(mode)
        dc.begin_path()
        dc.ext_text_out(x, y, string, options, rect, advances)
        dc.end_path()

    return draw


def scaled(dc):
    # A quarter page scale puts the TA_BASELINE origins at device (10.5, 20.5) and (40.75, 20.75).
    dc.set_window_extent(400, 400)
    dc.set_viewport_extent(100, 100)
    dc.select_object(dc.create_font(FontRequest(height=-80, weight=400, quality=3, face_name=LAYOUT)))
    dc.set_background_mode(1)
    dc.set_text_alignment(24)
    dc.begin_path()
    dc.ext_text_out(42, 82, "A")
    dc.ext_text_out(163, 83, "A")
    dc.end_path()


CASES = {
    "transparent": text(),
    # The cell, then the glyphs.
    "opaque": text(mode=2),
    # The ETO_OPAQUE rectangle, then the cell, then the glyph.
    "rectangle": text(string="A", options=2, rect=(60, 60, 90, 80)),
    "rectangle-opaque": text(mode=2, string="A", options=2, rect=(60, 60, 90, 80)),
    # Clipped text fails, and adds nothing.
    "clipped": text(options=4, rect=(14, 10, 30, 40)),
    # Without a string, the rectangle is painted instead.
    "empty": text(string="", options=2, rect=(20, 20, 50, 40)),
    "empty-opaque": text(mode=2, string="", options=2, rect=(20, 20, 50, 40)),
    "advances": text(advances=(15, 9)),
    # Outline points between 28.4 units: the driver drops their lowest bits.
    "fractional": text(height=-13),
    "turned": text(x=40, y=100, escapement=900, orientation=900),
    # Quadratic arcs become cubic curves; an all-off-curve contour starts at an implied point.
    "curves": text(height=-16, face=CURVES, string="OD"),
    "curves-fractional": text(height=-13, face=CURVES, string="OD"),
    # The outlines start from the glyphs' pixel origins.
    "scaled": scaled,
    # A raster face fails, and adds nothing.
    "raster": text(height=14, face=RASTER),
    # A vector face adds its strokes as open figures.
    "several": text(face=VECTOR),
    "several-opaque": text(face=VECTOR, mode=2),
    # The underline and strikeout follow the glyphs.
    "decorated": text(underline=1, strikeout=1),
    "decorated-opaque": text(mode=2, underline=1, strikeout=1),
    "decorated-turned": text(x=40, y=100, escapement=900, orientation=900, underline=1, strikeout=1),
}


def path_points(dc):
    """The open path as GetPath returns it."""
    points = []
    for commands, closed in dc._state.path or ():
        start = commands[0][0]
        points.append((6, *start))
        for command in commands:
            points += [(4 if len(command) == 4 else 2, *point) for point in command[1:]]
        if closed and len(commands[-1]) == 2 and commands[-1][-1] == start:
            points.pop()
            points[-1] = (points[-1][0] | 1, *points[-1][1:])
        elif closed:
            points.append((3, *start))
    return points


def test_every_native_path_has_a_case():
    assert set(CASES) == set(NATIVE)


@pytest.mark.parametrize("name", CASES)
def test_text_adds_to_the_path_what_windows_adds(name, fonts):
    dc = RasterContext(128, 128, background=(255, 255, 255), fonts=fonts)
    # The reference DIB's initial mapping.
    dc.set_map_mode(8)
    dc.set_window_extent(128, 128)
    dc.set_viewport_extent(128, 128)
    dc.set_text_color(0x0000FF)
    dc.set_background_color(0x00FF00)
    CASES[name](dc)
    assert path_points(dc) == [tuple(point) for point in NATIVE[name]]
    painted = {dc.image.getpixel((x, y))[:3] for x in range(128) for y in range(128)}
    if name.startswith("empty"):
        assert dc.image.getpixel((20, 20))[:3] == (0, 255, 0) and dc.image.getpixel((50, 40))[:3] == (255, 255, 255)
    else:
        assert painted == {(255, 255, 255)}  # Nothing is painted inside the bracket.
