"""Input rejection is recoverable; failures while applying effects are not."""

from dataclasses import replace
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, Metafile, RasterContext, play
from pillow_wmf.gdi import InvalidOperation
from pillow_wmf.objects import UnicodeText
from pillow_wmf.playback import Player
from pillow_wmf.wmf import fixed, variable
from pillow_wmf.wmf.objects import Font

FONT = Font(height=-24, quality=3, face_name=b"Pillow WMF Test".ljust(32, b"\0"))


def play_records(*records):
    fonts = FontCollection([FontFace.from_path(Path(__file__).parents[1] / "fonts/layout.ttf")])
    dc = RasterContext(64, 32, fonts=fonts, trace_calls=True)
    metafile = Metafile.build([*records, fixed.SetPixel(255, 31, 63)])
    assert play(Metafile.from_bytes(metafile.to_bytes()), dc, strict=True) == ()
    assert dc.image.getpixel((63, 31)) == (255, 0, 0)
    return dc


@pytest.mark.parametrize(
    "record",
    [fixed.InvertRegion(0), fixed.SelectClipRegion(0x10), fixed.SelectPalette(0), fixed.FillRegion(0, 0)],
)
def test_references_to_the_wrong_object_have_no_effect(record):
    dc = play_records(fixed.CreatePenIndirect(0, 3, 0, 0), record)
    assert [call.name for call in dc.calls] == ["create_pen", "set_pixel"]


@pytest.mark.parametrize(
    ("options", "advances", "used"),
    [(0, (10,), ()), (0, (10, 9, 8, 7), (10, 9, 8)), (0x2000, (10, 0, 9, 0, 8), ())],
)
def test_text_uses_exactly_one_advance_per_byte_or_none(options, advances, used):
    text = variable.ExtTextOut(0, 0, b"ABA", options, advances=advances)
    dc = play_records(variable.CreateFontIndirect(FONT), fixed.SelectObject(0), text)
    assert dc.calls[-2].kwargs["advances"] == used
    drew = any(pixel != (255, 255, 255) for pixel in dc.image.crop((0, 0, 60, 30)).get_flattened_data())
    assert drew == (options == 0)  # Paired output fails without its advances.


def test_unusable_brush_styles_play_as_solid_black():
    dc = play_records(fixed.CreateBrushIndirect(3, 255, 0), fixed.SelectObject(0), fixed.Rectangle(20, 20, 2, 2))
    assert dc.calls[0].kwargs == {"style": 0, "color": 0, "hatch": 0}
    assert dc.image.getpixel((10, 10)) == (0, 0, 0)


def test_prepare_rejection_leaves_context_usable(monkeypatch):
    dc = RasterContext(16, 16, trace_calls=True)

    def reject(call):
        raise InvalidOperation("Bad input")

    with monkeypatch.context() as patch:
        patch.setattr(dc, "_prepare_effect", reject)
        with pytest.raises(InvalidOperation):
            dc.create_pen(0, 1, 0)
    assert not dc.calls and not dc._live and not dc._objects
    assert dc.create_pen(0, 1, 0).serial == 1


def test_apply_failure_is_fatal_and_does_not_publish_a_handle(monkeypatch):
    dc = RasterContext(16, 16, trace_calls=True)

    def fail(call, prepared, result):
        dc.image.putpixel((0, 0), (255, 0, 0))
        raise InvalidOperation("Too late to reject the input")

    monkeypatch.setattr(dc, "_apply_create_pen", fail)
    with pytest.raises(RuntimeError, match="Failed drawing effect"):
        play(Metafile.build([fixed.CreatePenIndirect(0, 1, 0, 0)]), dc)
    assert not dc.calls and not dc._live
    assert dc._next_handle == 1
    with pytest.raises(RuntimeError, match="unusable"):
        dc.set_pixel(1, 1, 0)


def test_a_mistaken_call_of_the_player_does_not_pass_for_one_that_gdi_fails():
    player = Player()
    player.backend = RasterContext(16, 16)
    assert player.invoke(0, "Record", "select_clip_path", {"mode": 99}) == (False, None)
    characters_as_glyphs = dict(x=0, y=0, text=UnicodeText("A"), options=0x10, rectangle=None, advances=())
    with pytest.raises(InvalidOperation, match="Character text"):
        player.invoke(0, "Record", "ext_text_out", characters_as_glyphs)


@pytest.mark.parametrize("allocated", [False, True])
def test_empty_slot_deletion_and_selection_are_native_noops(allocated):
    records = [fixed.CreatePenIndirect(0, 3, 0, 0)] if allocated else []
    metafile = Metafile.build(
        [*records, fixed.DeleteObject(0), fixed.DeleteObject(0), fixed.SelectObject(0), fixed.SetPixel(255, 2, 3)]
    )
    metafile = replace(metafile, header=replace(metafile.header, object_count=1))
    dc = RasterContext(16, 16)
    assert play(metafile, dc, strict=True) == ()
    assert dc.image.getpixel((3, 2)) == (255, 0, 0)
    assert not dc._live


@pytest.mark.parametrize("width", [0, 3])
@pytest.mark.parametrize("count", [0, 1, 2])
def test_native_short_polygon_boundary(width, count):
    dc = RasterContext(128, 128)
    dc.select_object(dc.create_pen(0, width, 0))
    dc.polygon(((30, 30), (60, 50))[:count])
    ink = sum(pixel != (255, 255, 255) for pixel in dc.image.get_flattened_data())
    expected = (31 if width == 0 else 115) if count == 2 else 0
    assert ink == expected
