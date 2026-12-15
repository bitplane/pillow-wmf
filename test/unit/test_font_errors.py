"""Extreme LOGFONT/mapping combinations fail the record, not the player."""

import hashlib
from io import BytesIO
from pathlib import Path

import freetype as ft
import pytest
from fontTools.ttLib import TTFont
from PIL import Image, ImageChops

from pillow_wmf import (
    Font,
    FontCollection,
    FontFace,
    FormatError,
    Metafile,
    RasterContext,
    Recorder,
    SystemFontCollection,
    UnsupportedOperation,
    play,
    render,
)

LAYOUT = Path(__file__).resolve().parents[1] / "fonts/layout.ttf"
BROKEN = Path(__file__).resolve().parents[1] / "fonts/broken"


def _layout_font_with(changes):
    with TTFont(LAYOUT) as font:
        for table, attribute, value in changes:
            setattr(font[table], attribute, value)
        stream = BytesIO()
        font.save(stream)
    return stream.getvalue()


# The fonts in test/fonts/broken, the sha256 of their bytes, and how many fonts Windows' AddFontResourceExW loaded
# from each as the reference workflow installed them.
WINDOWS_LOADED = {
    "hhea-cell.ttf": ("8c300e5e77a03950c07256ce3a0d49a9848a1b37f120aacc14049a9353067528", 0),
    "negative-average.ttf": ("0868bd888a61f4e9dac2679ef802c66fe4da1a35b7eda39f2f32f625bacdb9e1", 1),
    "no-average.ttf": ("19e63b3bb8e735418b8731ce5069a3d1f39e26c636a5525d898311771b23a4a8", 1),
    "no-cell.ttf": ("8ec861ab4be73d3a0460207bc7559e98a431eb63f0d2fcd7df1e9effbd28eb08", 0),
    "no-outlines.ttf": ("f3edb2abb4ad3c6c3b6b7589510588b3ee4459ff805e9fb8caa929ac3c0acb73", 0),
    "zero-em.ttf": ("8959b87831b8317a91e8b3b241ef01f66579fe3c67baaa330a4dd3e811d71049", 0),
    "intact.ttf": ("6b1a3d1faf7f1802c399f5e31d9dccf48d96a04dde6465759da6f1092c050f69", 1),
    "damaged-glyph.ttf": ("984f291eefcee9bb9daf87ec8d415640c5db75da64dc2e354254ca5a06e04fbc", 1),
    "fpgm-fault.ttf": ("cb7d3e0b60dede60f10a94682c3d8869ae72d36a7fd475b08fdc9bd30d12e4e5", 1),
    "prep-fault.ttf": ("8a8e557c175f378ec2a00718c5fd2e378ce1c2e9fad0feec9fa96e4db3c8f1ca", 1),
    "notdef-only.ttf": ("55a0b7bae03afec6f5c023ce55598b51b62e307dcc60141001823c50445f2415", 1),
    "strikes.ttf": ("31a1210433fb46f80eaee617be4bfba6e82ecdc230be6cde529a78d24a4796e1", 1),
    "strikes-unlent.ttf": ("7b56d1e603d005dd14514b85876ceb213d71a74a9c9357237f3bb4f6c4e6a176", 1),
    "strikes-drawn.ttf": ("fc2ac1353dcb933afeb7c26e011bfc473b253eb79d37b117ce89234aa6e702b6", 1),
}


@pytest.mark.parametrize("name", sorted(WINDOWS_LOADED))
def test_faces_load_where_windows_loads_them(name, load_script):
    """No outlines, no em, or no Windows cell (hhea's does not count): Windows loads no font, and another stands in."""
    data = load_script("broken_fonts.py")["broken_fonts"]()[name]
    digest, loaded = WINDOWS_LOADED[name]
    assert hashlib.sha256(data).hexdigest() == digest
    if loaded:
        FontFace(data)
        return
    with pytest.raises(FormatError, match="Windows loads no font"):
        FontFace(data)
    family = load_script("broken_fonts.py")["BROKEN"][name][0]
    fonts = SystemFontCollection(paths=[BROKEN / name])
    assert fonts.resolve(Font(height=-16, face_name=family.encode())).family == "Liberation Sans"
    assert [s.reason for s in fonts.substitutions] == ["bundled font"]


def test_no_text_is_drawn_with_a_face_without_an_average_width(load_script):
    """Not even its opaque cell, whatever the width or the graphics mode, as Windows' sheets show."""
    face = FontFace.from_path(BROKEN / "no-average.ttf")
    recorder = Recorder()
    recorder.set_background_mode(2)
    for width in (0, 20):
        recorder.select_object(recorder.create_font(Font(height=-24, width=width, face_name=face.family.encode())))
        recorder.text_out(4, 4, b"AB")
    image = render(recorder.to_bytes(), (64, 64), fonts=FontCollection([face]))
    assert image.getcolors() == [(64 * 64, (255, 255, 255))]
    assert image.info["wmf_font_substitutions"] == ()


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


def _text(face, text, *, height=-24, escapement=0, quality=3, size=64):
    recorder = Recorder()
    recorder.set_background_mode(2)
    recorder.set_background_color(0xC0C0C0)
    recorder.select_object(
        recorder.create_font(
            Font(
                height=height,
                escapement=escapement,
                orientation=escapement,
                quality=quality,
                face_name=face.family.encode(),
            )
        )
    )
    recorder.text_out(4, 8, text)
    return render(recorder.to_bytes(), (size, size), fonts=FontCollection([face]))


@pytest.mark.parametrize("name", ["strikes.ttf", "strikes-unlent.ttf", "notdef-only.ttf"])
@pytest.mark.parametrize("escapement", [0, 450, 900])
@pytest.mark.parametrize("height", [-2, -5, -16, -24, -300])
def test_faces_whose_only_outline_is_notdefs_draw_outlines_at_every_size(name, escapement, height):
    """FreeType scales no glyph of such a face while it has strikes; Windows draws its outlines where no strike fits.

    A and B have none: their cells are drawn, with the outlines' advances. Strikes
    are #301.
    """
    face = FontFace.from_path(BROKEN / name)
    font = face.at_size(-height)
    assert [font.glyph(c, 1 << 20).size for c in "AB"] == [(0, 0), (0, 0)]
    assert [font.glyph(c, 1 << 20).advance for c in "AB"] == [round(0.6 * -height), round(0.4 * -height)]
    colors = dict(
        (color, count) for count, color in _text(face, b"AB", height=height, escapement=escapement).getcolors()
    )
    assert set(colors) <= {(255, 255, 255), (192, 192, 192)}
    assert (192, 192, 192) in colors or height == -2


@pytest.mark.parametrize("name", ["fpgm-fault.ttf", "prep-fault.ttf"])
@pytest.mark.parametrize("quality", [3, 4, 5])
@pytest.mark.parametrize("escapement", [0, 900, 450])
def test_failing_font_programs_leave_glyphs_unhinted(name, quality, escapement):
    """Windows draws such a face as the same face without the program."""
    broken, intact = FontFace.from_path(BROKEN / name), FontFace.from_path(BROKEN / "intact.ttf")
    assert not ImageChops.difference(
        _text(broken, b"ABBA", quality=quality, escapement=escapement),
        _text(intact, b"ABBA", quality=quality, escapement=escapement),
    ).getbbox()


@pytest.mark.parametrize("quality", [0, 3, 4, 5, 6])
@pytest.mark.parametrize("escapement", [0, 450, 900, 1800])
def test_text_with_a_glyph_whose_outline_cannot_be_read_draws_nothing(quality, escapement):
    """Not even its opaque cell, as Windows' sheet shows; text without that glyph draws."""
    face = FontFace.from_path(BROKEN / "damaged-glyph.ttf")
    blank = [(64 * 64, (255, 255, 255))]
    assert _text(face, b"ABA", quality=quality, escapement=escapement).getcolors() == blank
    assert _text(face, b"AA", quality=quality, escapement=escapement).getcolors() != blank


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


@pytest.mark.parametrize("size", [10.0, 700.0])
@pytest.mark.parametrize("hint", ["FITTED", "UNFITTED"])
def test_gdiplus_leaves_out_a_glyph_whose_outline_cannot_be_read(load_script, size, hint):
    """And keeps its advance, as GDI+'s sheet shows, whether the glyph is a bitmap or, too large for one, a path.

    No line of DrawString at the larger size fits the picture.
    """
    text = load_script("emfplus_text_fixtures.py")
    strings = load_script("emfplus_string_fixtures.py")
    picture = load_script("emfplus_fixtures.py")["picture"]
    face = FontFace.from_path(BROKEN / "damaged-glyph.ttf")
    images = []
    for draw in ("text", "string")[: 2 if size < 100 else 1]:
        sheet = strings["StringSheet"](hint=text[hint])
        if draw == "text":
            sheet.text("ABA", (4, 100), size, family=face.family)
        else:
            sheet.string("ABA", (4, 0, 120, 120), size, corners=False, family=face.family)
        image = render(picture(sheet).to_bytes(), (128, 128), fonts=FontCollection([face]))
        assert image.info["wmf_font_substitutions"] == ()
        images.append((draw, image.convert("L").getextrema()))
    assert all(low == 0 for _, (low, _) in images)
