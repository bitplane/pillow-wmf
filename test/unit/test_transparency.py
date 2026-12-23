"""Pictures without their page: what RGBA holds of a drawing, and what it says of the rest."""

import logging
import sys
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from pillow_wmf import FontCollection, FontFace, Recorder, UnsupportedOperation, render
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emf import fixed as gdi
from pillow_wmf.emfplus import Writer, fixed
from pillow_wmf.emfplus.constants import CompositingMode, CompositingQuality, SmoothingMode
from pillow_wmf.emfplus.drawing import FillEllipse, FillRects
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.objects import FontRequest
from pillow_wmf.transparency import READS_PAGE, ROUNDED, UNEVEN, see_through

SIZE = 16
PAGES = (255, 255, 255), (0, 0, 0), (200, 100, 50), (40, 90, 230), (192, 192, 192)
PATINVERT, PATCOPY, DSTINVERT = 0x5A0049, 0xF00021, 0x550009
SMOOTH = fixed.SetAntiAliasMode(anti_alias=True, mode=SmoothingMode.ANTI_ALIAS_8X8)
CORRECTED = fixed.SetCompositingQuality(quality=CompositingQuality.GAMMA_CORRECTED)
COPY = fixed.SetCompositingMode(mode=CompositingMode.SOURCE_COPY)
FONTS = FontCollection([FontFace.from_path(Path(__file__).parents[1] / "fonts/layout.ttf")])


def wmf(*draws, brush=0x0000FF):
    recorder = Recorder()
    recorder.select_object(recorder.create_brush(0, brush, 0))
    for draw in draws:
        draw(recorder)
    return recorder.to_bytes()


def blt(rop, left=0, top=0, width=8, height=SIZE):
    return lambda recorder: recorder.pat_blt(left, top, width, height, rop)


def emfplus(*records, writer=None):
    writer = writer or Writer()
    writer.add(*records)
    far = SIZE - 1
    device = ReferenceDevice((1280, 1024), (320, 256))
    return writer.metafile(bounds=(0, 0, far, far), frame=(0, 0, far * 25, far * 25), device=device).to_bytes()


def square(color):
    return FillRects(color, ((0, 0, 8, SIZE),), color_brush=True)


def letters(quality):
    def draw(recorder):
        recorder.select_object(
            recorder.create_font(FontRequest(height=-14, face_name="Pillow WMF Test", quality=quality))
        )
        recorder.set_background_mode(1)
        recorder.text_out(1, 1, b"AB")

    return draw


def on_page(picture, page):
    under = Image.new("RGBA", picture.size, page)
    under.alpha_composite(picture)
    return under.convert("RGB")


def furthest(data, picture, page, **options):
    """The largest difference in a channel between a transparent picture on a page and one drawn on that page."""
    direct = render(data, picture.size, background=page, **options)
    return max(high for _, high in ImageChops.difference(on_page(picture, page), direct).getextrema())


def test_what_is_not_drawn_is_clear():
    data = wmf(blt(PATCOPY))
    picture = render(data, (SIZE, SIZE), transparent=True)
    assert picture.mode == "RGBA" and "wmf_approximations" not in picture.info
    assert picture.getpixel((0, 0)) == (255, 0, 0, 255) and picture.getpixel((8, 0)) == (255, 255, 255, 0)
    assert all(furthest(data, picture, page) == 0 for page in PAGES)
    assert picture.convert("RGB").tobytes() == render(data, (SIZE, SIZE)).tobytes()


def test_a_page_the_picture_paints_itself_stays():
    picture = render(wmf(blt(PATCOPY, width=SIZE), brush=0xFFFFFF), (SIZE, SIZE), transparent=True)
    assert picture.getcolors() == [(SIZE * SIZE, (255, 255, 255, 255))]


@pytest.mark.parametrize("record", [square(0x80FF4000), FillEllipse(0xFF2060A0, (1, 1, 13, 12), color_brush=True)])
def test_partly_transparent_pixels_are_right_but_for_rounding(record, caplog):
    data = emfplus(SMOOTH, record)
    with caplog.at_level(logging.WARNING, logger="pillow_wmf"):
        picture = render(data, (SIZE, SIZE), transparent=True)
    assert any(picture.getchannel("A").histogram()[1:-1])
    assert picture.info["wmf_approximations"] == [ROUNDED] and not caplog.records
    assert max(furthest(data, picture, page) for page in PAGES) <= 2


def test_colours_are_not_multiplied_by_the_opacity():
    picture = render(emfplus(square(0x80FF4000)), (SIZE, SIZE), transparent=True)
    assert picture.getpixel((2, 2))[3] == 128
    assert all(abs(a - b) <= 1 for a, b in zip(picture.getpixel((2, 2)), (255, 64, 0, 128), strict=True))


def test_black_cleartype_stays_black(caplog):
    data = wmf(letters(quality=5))
    with caplog.at_level(logging.WARNING, logger="pillow_wmf"):
        picture = render(data, (40, 20), fonts=FONTS, transparent=True)
    # Gray edges, where the three channels are covered unequally: no colour fringes on any page.
    colours = {pixel[:3] for _, pixel in picture.getcolors(maxcolors=800) if pixel[3]}
    assert colours == {(0, 0, 0)} and any(picture.getchannel("A").histogram()[1:-1])
    assert picture.info["wmf_approximations"] == [UNEVEN]
    assert [record.getMessage() for record in caplog.records if UNEVEN in record.getMessage()] == [
        f"Approximation: {UNEVEN}"
    ]


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(wmf(blt(DSTINVERT)), id="inverts"),
        pytest.param(wmf(blt(PATINVERT), brush=0x30A0F0), id="exclusive or"),
        pytest.param(wmf(lambda recorder: recorder.set_rop2(9), blt(0xA000C9), brush=0x7F3FC0), id="and"),
        pytest.param(wmf(blt(0xA000C9), brush=0x00FFFF), id="masks a channel"),
    ],
)
def test_what_reads_the_page_looks_as_on_white(data):
    picture = render(data, (SIZE, SIZE), transparent=True)
    assert furthest(data, picture, (255, 255, 255)) <= 1
    assert picture.info["wmf_approximations"] == [READS_PAGE]


def test_colours_blended_in_a_gamma_share_an_opacity():
    picture = render(emfplus(CORRECTED, square(0x80808080)), (SIZE, SIZE), transparent=True)
    assert picture.info["wmf_approximations"] == [UNEVEN]
    assert len(set(picture.getpixel((2, 2))[:3])) == 1
    picture = render(emfplus(CORRECTED, square(0x80FF4000)), (SIZE, SIZE), transparent=True)
    assert picture.info["wmf_approximations"] == [UNEVEN]
    red, green, blue, alpha = picture.getpixel((2, 2))
    assert red == 255 and blue == 0 and 0 < alpha < 255


def test_an_exclusive_or_that_undoes_itself_is_exact():
    data = wmf(blt(PATINVERT), blt(PATINVERT), blt(PATCOPY, left=8, width=2), brush=0x30A0F0)
    picture = render(data, (SIZE, SIZE), transparent=True)
    assert "wmf_approximations" not in picture.info
    assert all(furthest(data, picture, page) == 0 for page in PAGES)


@pytest.mark.parametrize(("color", "mode"), [(0xFFFFFF, 1), (0xFFFFFF, 0), (0x000000, 0), (0x000000, 1)])
def test_a_flood_that_looks_for_the_colour_of_the_page_says_so(color, mode):
    """White and black alone can't tell: black over a white page, and a black page left as it is, are both black."""
    data = wmf(lambda recorder: recorder.ext_flood_fill(1, 1, color, mode), brush=0x000000)
    picture = render(data, (SIZE, SIZE), transparent=True)
    assert furthest(data, picture, (255, 255, 255)) == 0
    exact = furthest(data, picture, (200, 100, 50)) == 0
    assert picture.info.get("wmf_approximations") == (None if exact else [READS_PAGE])


def test_only_a_picture_that_needs_it_is_drawn_a_third_time():
    def pages(shade, searched=False):
        seen = []

        def drawn(page):
            seen.append(page)
            return Image.new("RGB", (3, 2), tuple(shade(channel) for channel in page)), searched

        reasons = []
        return see_through(drawn, reasons.append).getpixel((0, 0)), len(seen), reasons

    assert pages(lambda page: page) == ((255, 255, 255, 0), 2, [])
    assert pages(lambda page: 7) == ((7, 7, 7, 255), 2, [])
    assert pages(lambda page: page, searched=True) == ((255, 255, 255, 0), 3, [])
    assert pages(lambda page: round(page * 0.4)) == ((0, 0, 0, 153), 3, [ROUNDED])


def test_large_pictures_are_the_same_in_strips(monkeypatch):
    data = emfplus(SMOOTH, FillEllipse(0xC02060A0, (1, 1, 13, 12), color_brush=True))
    whole = render(data, (SIZE, SIZE), transparent=True)
    monkeypatch.setattr("pillow_wmf.transparency.STRIP", 3 * SIZE)
    strips = render(data, (SIZE, SIZE), transparent=True)
    assert strips.tobytes() == whole.tobytes() and strips.info == whole.info


def test_an_opacity_that_drawing_sets_is_part_of_the_picture():
    data = emfplus(COPY, square(0x80FF0000))
    picture = render(data, (SIZE, SIZE), playback="gdi+", transparent=True)
    assert "wmf_alpha" not in picture.info
    assert picture.getpixel((2, 2)) == (255, 0, 0, 128) and picture.getpixel((12, 2)) == (255, 255, 255, 0)


def test_something_missing_in_one_drawing_makes_the_whole_picture_the_fallback(monkeypatch):
    pages = []

    def play(metafile, target, **options):
        pages.append(target.image.getpixel((0, 0)))
        if len(pages) == 2:
            raise UnsupportedOperation("Record 1: missing")

    monkeypatch.setattr(sys.modules["pillow_wmf.render"], "play_gdi_plus", play)
    writer = Writer(dual=True)
    writer.gdi(gdi.CreateBrushIndirect(1, 0, 0x0000FF, 0), gdi.SelectObject(1), gdi.Rectangle(2, 2, 12, 12))
    picture = render(emfplus(square(0xFF00FF00), writer=writer), (SIZE, SIZE), transparent=True)
    assert pages == [(255, 255, 255), (0, 0, 0)]
    assert picture.info["wmf_playback"] == "gdi" and picture.info["wmf_fallback"] == "Record 1: missing"
    assert picture.getpixel((6, 6)) == (255, 0, 0, 255) and picture.getpixel((14, 14))[3] == 0


def test_a_background_is_refused_with_it():
    data = wmf(blt(PATCOPY))
    for background in ("white", (1, 2, 3)):
        with pytest.raises(ValueError, match="transparent or background, not both"):
            render(data, (SIZE, SIZE), transparent=True, background=background)
        with Image.open(BytesIO(data)) as image, pytest.raises(ValueError, match="transparent or background, not both"):
            image.load(transparent=True, background=background)


def test_the_limits_hold_for_each_drawing():
    data = emfplus(SMOOTH, square(0x80FF4000))

    def fits(limit, **options):
        try:
            render(data, (SIZE, SIZE), max_painted_pixels=limit, **options)
        except (ResourceLimitError, UnsupportedOperation):
            return False
        return True

    least = next(limit for limit in range(SIZE * SIZE, 100 * SIZE * SIZE) if fits(limit))
    assert fits(least, transparent=True)
    assert least == SIZE * SIZE or not fits(least - 1, transparent=True)


def test_substitutions_are_told_once():
    recorder = Recorder()
    recorder.select_object(recorder.create_font(FontRequest(height=-14, face_name="Unavailable Face", quality=3)))
    recorder.text_out(1, 1, b"AB")
    data = recorder.to_bytes()
    plain = render(data, (40, 20), fonts=FONTS)
    picture = render(data, (40, 20), fonts=FONTS, transparent=True)
    assert len(plain.info["wmf_font_substitutions"]) == 1
    assert picture.info["wmf_font_substitutions"] == plain.info["wmf_font_substitutions"]


def test_the_plugin_gives_an_image_with_opacity(tmp_path):
    data = wmf(blt(PATCOPY))
    with Image.open(BytesIO(data)) as image:
        assert image.mode == "RGB"
        image.load(size=(SIZE, SIZE), transparent=True)
        assert image.mode == "RGBA" and image.size == (SIZE, SIZE)
        assert image.tobytes() == render(data, (SIZE, SIZE), transparent=True).tobytes()
        assert image.resize((4, 4)).getpixel((3, 3))[3] == 0
        assert image.convert("RGB").getpixel((12, 2)) == (255, 255, 255)
        image.save(tmp_path / "x.png")
        image.load()
        with pytest.raises(ValueError, match="already loaded"):
            image.load(transparent=True)
        with Image.open(tmp_path / "x.png") as saved:
            assert saved.mode == "RGBA" and saved.tobytes() == image.tobytes()


def test_the_page_stays_unless_asked():
    with Image.open(BytesIO(wmf(blt(PATCOPY)))) as image:
        image.load(size=(SIZE, SIZE), transparent=False, background=(1, 2, 3))
        assert image.mode == "RGB" and image.getpixel((12, 2)) == (1, 2, 3)
