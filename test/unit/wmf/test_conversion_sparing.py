"""How little a WMF made of an EMF writes."""

from dataclasses import replace
from struct import pack

import pytest

from pillow_wmf import RasterContext, play, wmf
from pillow_wmf.emf import Metafile
from pillow_wmf.emf import fixed as emf
from pillow_wmf.wmf import conversion_bitmaps, fixed, variable
from pillow_wmf.wmf.bitmaps import DibBitBlt, DibStretchBlt
from pillow_wmf.wmf.conversion_sparing import KEPT, spared

BRUSH = fixed.CreateBrushIndirect(0, 0x0000FF, 0)
OTHER = fixed.CreateBrushIndirect(0, 0x00FF00, 0)
BOX = fixed.Rectangle(bottom=20, right=30, top=0, left=0)
WHOLE = fixed.SelectClipRegion(0)
CLIP = fixed.IntersectClipRect(bottom=10, right=10, top=0, left=0)
GAP = fixed.ExcludeClipRect(bottom=5, right=5, top=0, left=0)
CORNERS = emf.MoveToEx(20, 20), emf.LineTo(150, 47), emf.LineTo(70, 119)
CURVE = (emf.Ellipse(20, 20, 160, 120),)
# As EMF+ gives them: the lines that a curve consists of end between pixels.
FINE = emf.SetMapMode(8), emf.SetWindowExtEx(3200, 3200), emf.SetViewportExtEx(200, 200)
FINE_CORNERS = *FINE, emf.MoveToEx(327, 331), emf.LineTo(2407, 757), emf.LineTo(1129, 1899), emf.SetMapMode(1)


def select(slot):
    return fixed.SelectObject(slot)


def delete(slot):
    return fixed.DeleteObject(slot)


@pytest.mark.parametrize(
    "records, expected",
    [
        ((fixed.SetROP2(9), fixed.SetROP2(13), BOX, fixed.SetROP2(13), BOX), (fixed.SetROP2(13), BOX, BOX)),
        ((WHOLE, CLIP, GAP, BOX, WHOLE, CLIP, GAP, BOX), (CLIP, GAP, BOX, BOX)),
        ((WHOLE, CLIP, BOX, GAP, BOX), (CLIP, BOX, GAP, BOX)),
        ((WHOLE, CLIP, WHOLE, BOX, WHOLE, CLIP), (BOX,)),
        ((BRUSH, select(0), BOX, BRUSH, select(1), delete(0), BOX), (BRUSH, select(0), BOX, BOX)),
        ((BRUSH, select(0), OTHER, select(1), delete(0), BOX), (OTHER, select(0), BOX)),
        ((fixed.SaveDC(), WHOLE, CLIP, fixed.RestoreDC(-1), BOX), (BOX,)),
        (
            (WHOLE, CLIP, BOX, fixed.SaveDC(), WHOLE, BOX, fixed.RestoreDC(-1), WHOLE, CLIP, BOX),
            (CLIP, BOX, fixed.SaveDC(), WHOLE, BOX, fixed.RestoreDC(-1), BOX),
        ),
        (
            (fixed.SaveDC(), fixed.SaveDC(), BOX, fixed.RestoreDC(-2), BOX),
            (fixed.SaveDC(), fixed.SaveDC(), BOX, fixed.RestoreDC(-2), BOX),
        ),
    ],
)
def test_what_changes_nothing_is_left_out(records, expected):
    assert spared(records) == list(expected)


def test_palettes_are_not_shared_as_they_can_change():
    palette = variable.CreatePalette(((1, 2, 3, 0),))
    records = [palette, palette, fixed.SelectPalette(0), BOX, fixed.SelectPalette(1), BOX]
    assert sum(record == palette for record in spared(records)) == 2


@pytest.mark.parametrize("mode", [6, 7])
def test_operations_that_invert_stay_where_they_are(mode):
    """LibreOffice loses drawings where one of them begins or ends after a clip or RestoreDC."""
    records = [fixed.SetROP2(mode), BOX, fixed.SetROP2(13), fixed.SaveDC(), CLIP, BOX, fixed.RestoreDC(-1)]
    records += fixed.SetROP2(13), fixed.SetROP2(mode), BOX
    assert spared(records) == records


@pytest.mark.parametrize("change", [fixed.SelectPalette(1), variable.SetPalEntries(((4, 5, 6, 0),))])
@pytest.mark.parametrize("color, count", [(0x01000000, 2), (0x02000000, 1)])
def test_a_brush_with_an_index_is_made_anew_for_other_colours(change, color, count):
    """LibreOffice looks the index up when it makes the brush."""
    palettes = [variable.CreatePalette(((1, 2, value, 0),)) for value in (3, 4)]
    brush = fixed.CreateBrushIndirect(0, color, 0)
    records = [*palettes, fixed.SelectPalette(0), brush, select(2), BOX, change, brush, select(3), BOX]
    assert spared(records).count(brush) == count


def test_masks_in_one_place_are_kept_apart():
    """LibreOffice takes a mask and its colours for one picture only if no third one follows there."""
    source = wmf.bitmaps.BitmapData("dib", bytes(range(48)))
    mask, colors = (DibBitBlt(0, 0, 8, 8, 0, 0, rop, source) for rop in (0x008800C6, 0x00EE0086))
    apart = fixed.SetROP2(13)
    assert spared([mask, colors, mask, colors]) == [mask, colors, apart, mask, colors]
    assert spared([mask, colors, replace(mask, x=9)]) == [mask, colors, replace(mask, x=9)]


def test_only_so_many_objects_are_kept():
    records = []
    for color in range(3 * KEPT):
        records += fixed.CreateBrushIndirect(0, color, 0), select(0), BOX, select(1), delete(0)
        if not color:
            records.insert(0, fixed.CreatePenIndirect(0, 0, 0, 0))
            records[2], records[4], records[5] = select(1), select(0), delete(1)
        else:
            records[-4], records[-2], records[-1] = select(1), select(0), delete(1)
    found = spared(records)
    assert sum(type(record) is fixed.DeleteObject for record in found) >= KEPT
    assert max(record.object_index for record in found if type(record) is fixed.SelectObject) <= KEPT + 1


@pytest.fixture
def translucent(load_script):
    """A path that is filled with a translucent colour, as EMFs with EMF+ records too have it, after some records."""
    script = load_script("wmf_conversion_cases.py")
    info, _ = script["dib"](32, 1, 1, bits=bytes(4))
    colour = script["blit"](
        "AlphaBlend", 20, 20, 140, 100, 0x800000, 0, 0, info=info, bits=pack("<I", 0xC04020), tail=(1, 1)
    )

    def make(*before, figure=CORNERS):
        path = emf.BeginPath(), *figure, emf.EndPath(), emf.SelectClipPath(5)
        return Metafile.from_bytes(script["emf"](*before, *path, colour))

    return make


def drawn(metafile, size=(200, 150)):
    dc = RasterContext(*size)
    play(metafile, dc, rect=(0, 0, *size))
    return dc.image.convert("RGB")


def test_a_translucent_path_on_an_even_ground_is_filled(translucent):
    metafile = translucent()
    found = wmf.from_emf(metafile, embed=False)
    for size in (200, 150), (800, 600):
        assert drawn(found, size) == drawn(metafile, size)
    assert len(drawn(found).getcolors()) == 2
    assert not {fixed.ExcludeClipRect, DibStretchBlt} & set(map(type, found.records))


@pytest.mark.parametrize("figure", [CURVE, FINE_CORNERS])
def test_the_clip_stays_where_a_fill_would_have_other_pixels(translucent, figure):
    metafile = translucent(figure=figure)
    found = wmf.from_emf(metafile, embed=False)
    assert drawn(found) == drawn(metafile)
    assert {fixed.ExcludeClipRect, DibStretchBlt} <= set(map(type, found.records))


@pytest.mark.parametrize("large, most", [(0, 4000), (conversion_bitmaps.LARGE, 9000)])
def test_a_translucent_path_on_other_colours_is_a_picture_in_runs_if_large(translucent, monkeypatch, large, most):
    """ImageMagick reads no runs in a WMF."""
    monkeypatch.setattr(conversion_bitmaps, "LARGE", large)
    metafile = translucent(emf.Rectangle(50, 40, 90, 200))
    found = wmf.from_emf(metafile, embed=False)
    assert drawn(found) == drawn(metafile)
    pictures = [record for record in found.records if type(record) is DibStretchBlt]
    assert pictures and sum(len(record.to_bytes()) for record in pictures) < most
    assert all(bool(record.source.data[16]) == (not large) for record in pictures)


@pytest.mark.parametrize(
    "before",
    [(), (emf.SetROP2(6),), (emf.SetROP2(11),), (emf.Rectangle(500, 400, 900, 2000),)],
    ids=["fill", "inverted", "kept", "picture"],
)
def test_a_clip_of_very_many_rectangles_is_in_what_is_drawn(load_script, before):
    script = load_script("wmf_conversion_cases.py")
    info, _ = script["dib"](32, 1, 1, bits=bytes(4))
    colour = script["blit"](
        "AlphaBlend", 100, 0, 1800, 1500, 0x800000, 0, 0, info=info, bits=pack("<I", 0xC04020), tail=(1, 1)
    )
    path = emf.BeginPath(), emf.Ellipse(200, 50, 1800, 1450), emf.EndPath(), emf.SelectClipPath(5)
    metafile = Metafile.from_bytes(script["emf"](*before, *path, colour, box=(0, 0, 4200, 1600)))
    found = wmf.from_emf(metafile, embed=False)
    assert drawn(found, (4200, 1600)) == drawn(metafile, (4200, 1600))
    assert fixed.ExcludeClipRect not in map(type, found.records)
    assert (DibStretchBlt in map(type, found.records)) == any(type(record) is emf.Rectangle for record in before)
