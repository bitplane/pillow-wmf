"""The public renderer uses the same strict playback as compatibility tests."""

from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, FormatError, Limits, Recorder, UnsupportedOperation, render
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.wmf.objects import Font


def test_render_returns_rgb_at_requested_size():
    source = Recorder()
    source.set_pixel(2, 3, 255)
    image = render(source.to_bytes(), (17, 23), background=(1, 2, 3))
    assert image.mode == "RGB"
    assert image.size == (17, 23)
    assert image.getpixel((2, 3)) == (255, 0, 0)
    assert image.getpixel((0, 0)) == (1, 2, 3)


def test_render_never_silently_returns_partial_output():
    source = Recorder()
    # A kanji, which the face standing in for the missing one lacks, where missing glyphs are refused.
    source.select_object(
        source.create_font(Font(height=-12, charset=128, face_name=b"Unavailable Face".ljust(32, b"\0")))
    )
    source.text_out(0, 0, "\u4e9c".encode("cp932"))
    with pytest.raises(UnsupportedOperation, match="Missing glyph"):
        render(source.to_bytes(), (10, 10), fonts=FontCollection([], missing_glyph="error"))
    with pytest.raises(FormatError):
        render(source.to_bytes(), (10, 10), limits=Limits(max_bytes=1))


def test_configured_default_is_equivalent_to_explicit_font_selection():
    face = FontFace.from_path(Path(__file__).parents[1] / "fonts/layout.ttf")
    request = Font(height=-20, weight=400, quality=3, face_name=b"Pillow WMF Test".ljust(32, b"\0"))
    fonts = FontCollection([face], default_font=request)
    assert fonts.resolve(None) is face
    implicit = Recorder()
    implicit.text_out(5, 5, b"AB")
    explicit = Recorder()
    explicit.select_object(explicit.create_font(request))
    explicit.text_out(5, 5, b"AB")
    assert (
        render(implicit.to_bytes(), (60, 40), fonts=fonts).tobytes()
        == render(explicit.to_bytes(), (60, 40), fonts=fonts).tobytes()
    )
    # With no font selected or configured, GDI draws with the System stock font; a bundled face stands in.
    image = render(implicit.to_bytes(), (60, 40), fonts=FontCollection([face]))
    assert [(s.requested, s.selected) for s in image.info["wmf_font_substitutions"]] == [("System", "Liberation Sans")]
    with pytest.raises(ValueError, match="Invalid default font"):
        FontCollection(default_font=request)


def test_extreme_mapping_wraps_its_extents():
    from pillow_wmf import Metafile, RasterContext, play

    source = Recorder()
    source.set_window_extent(1, 1)
    source.set_viewport_extent(32767, 32767)
    source.scale_viewport_extent(32767, 1, 32767, 1)
    source.scale_viewport_extent(32767, 1, 32767, 1)
    context = RasterContext(16, 16)
    # Extents are 32-bit: 32767 cubed wraps to 1073840127, as natively.
    assert play(Metafile.from_bytes(source.to_bytes()), context, strict=True) == ()
    assert context.mapping.viewport_extent == (1073840127, 1073840127)


def test_render_honors_increased_saved_state_limit():
    source = Recorder(max_saved_states=1025)
    for _ in range(1025):
        source.save_dc()
    source.set_viewport_origin(1, 1)
    source.restore_dc(1)
    source.set_pixel(0, 0, 255)
    image = render(source.to_bytes(), (2, 2), limits=Limits(max_saved_states=1025))
    assert image.getpixel((0, 0)) == (255, 0, 0)
    assert image.getpixel((1, 1)) == (255, 255, 255)


def test_the_default_mode_is_that_of_gdi():
    source = Recorder().to_bytes()
    for options in ({}, {"playback": None}, {"playback": "gdi"}):
        assert render(source, (2, 2), **options).info["wmf_playback"] == "gdi"


@pytest.mark.parametrize("playback", ("gdi", "gdi+"))
def test_the_size_is_checked_before_anything_is_allocated(playback):
    source = Recorder().to_bytes()
    with pytest.raises(ResourceLimitError, match="1000000x1000000"):
        render(source, (1_000_000, 1_000_000), playback=playback)
    with pytest.raises(ResourceLimitError, match="3x2"):
        render(source, (3, 2), playback=playback, max_painted_pixels=5)


@pytest.mark.parametrize("limit", [0, 1, 1024])
def test_render_rejects_save_beyond_configured_limit(limit):
    from pillow_wmf import PlaybackError, PlaybackLimitError

    assert issubclass(PlaybackLimitError, PlaybackError) and issubclass(PlaybackLimitError, ResourceLimitError)
    source = Recorder(max_saved_states=limit + 1)
    for _ in range(limit + 1):
        source.save_dc()
    with pytest.raises(PlaybackLimitError, match="saved-state limit"):
        render(source.to_bytes(), (1, 1), limits=Limits(max_saved_states=limit))


def test_raster_object_limit_rejection_allows_cleanup_and_reuse():
    from pillow_wmf import RasterContext

    context = RasterContext(4, 4, max_objects=1)
    pen = context.create_pen(0, 1, 0)
    with pytest.raises(ResourceLimitError, match="Object limit"):
        context.create_brush(0, 255, 0)
    context.delete_object(pen)
    context.select_object(context.create_brush(0, 255, 0))
    context.pat_blt(0, 0, 4, 4, 0xF00021)
    assert context.image.getpixel((1, 1)) == (255, 0, 0)


def test_raster_save_limit_rejection_allows_restore_and_reuse():
    from pillow_wmf import RasterContext

    context = RasterContext(4, 4, max_saved_states=1)
    saved = context.save_dc()
    with pytest.raises(ResourceLimitError, match="Saved-state limit"):
        context.save_dc()
    context.restore_dc(saved)
    assert context.save_dc() == 1
