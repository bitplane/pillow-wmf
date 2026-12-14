"""Extreme LOGFONT/mapping combinations fail the record, not the player."""

from io import BytesIO
from pathlib import Path

import freetype as ft
import pytest
from fontTools.ttLib import TTFont
from PIL import Image

from pillow_wmf import (
    Font,
    FontCollection,
    FontFace,
    Metafile,
    RasterContext,
    Recorder,
    SystemFontCollection,
    UnsupportedOperation,
    play,
)

LAYOUT = Path(__file__).resolve().parents[1] / "fonts/layout.ttf"


def _layout_font_with(changes):
    with TTFont(LAYOUT) as font:
        for table, attribute, value in changes:
            setattr(font[table], attribute, value)
        stream = BytesIO()
        font.save(stream)
    return stream.getvalue()


@pytest.mark.parametrize(
    "changes",
    [
        # Neither the Windows metrics nor their hhea fallback describe a cell.
        (("OS/2", "usWinAscent", 0), ("OS/2", "usWinDescent", 0), ("hhea", "ascent", 0), ("hhea", "descent", 0)),
        (("OS/2", "usWinAscent", 0), ("OS/2", "usWinDescent", 0), ("hhea", "ascent", 800), ("hhea", "descent", 800)),
        (("head", "unitsPerEm", 0),),
    ],
)
def test_face_without_usable_vertical_metrics_is_rejected(changes, tmp_path):
    data = _layout_font_with(changes)
    with pytest.raises(UnsupportedOperation, match="vertical metrics"):
        FontFace(data)
    # Host discovery skips such a face, and the bundled one stands in.
    path = tmp_path / "broken.ttf"
    path.write_bytes(data)
    fonts = SystemFontCollection(paths=[path])
    request = Font(height=-16, face_name=b"Pillow WMF Test")
    assert fonts.resolve(request).family == "Liberation Sans"


@pytest.mark.parametrize(
    ("height", "scale", "drawn"), [(-200, 100, True), (-200, 30000, False), (-32767, 64, False), (-32767, 32767, False)]
)
def test_extreme_font_sizes_draw_or_do_nothing_in_both_playback_modes(face, height, scale, drawn):
    fonts = FontCollection([face])
    recorder = Recorder()
    recorder.set_window_extent(1, 1)
    recorder.set_viewport_extent(1, scale)
    recorder.select_object(
        recorder.create_font(Font(height=height, width=40, face_name=face.family.encode().ljust(32, b"\0")))
    )
    recorder.set_text_alignment(24)
    recorder.text_out(0, 1, b"A")
    recorder.set_pixel(0, 0, 255)
    data = recorder.to_bytes()
    metafile = Metafile.from_bytes(data)
    for strict in (False, True):
        context = RasterContext(16, 16, fonts=fonts)
        assert play(metafile, context, strict=strict) == ()
        assert context.image.getpixel((0, 0)) == (255, 0, 0)
        assert ((0, 0, 0) in {color for _, color in context.image.getcolors()}) == drawn
    with Image.open(BytesIO(data)) as image:
        image.load(size=(16, 16), fonts=fonts)
    assert face.at_size(16) is not None


def test_freetype_error_retains_cause(face, monkeypatch):
    def refuse(*_):
        raise ft.FT_Exception(0x17)

    monkeypatch.setattr("pillow_wmf.font._Face.set_char_size", refuse)
    with pytest.raises(UnsupportedOperation, match="Cannot realize font") as caught:
        face.at_size(40)
    assert isinstance(caught.value.__cause__, ft.FT_Exception)
    assert not face._sizes


def test_realized_size_cache_evicts_least_recently_used(face):
    first = face.at_size(10)
    for size in range(11, 42):
        face.at_size(size)
    assert len(face._sizes) == 32
    # Reusing the oldest size protects it; the next oldest is evicted.
    assert face.at_size(10) is first
    face.at_size(42)
    assert len(face._sizes) == 32
    assert face.at_size(10) is first
    assert all(key[0] != 11 for key in face._sizes)
