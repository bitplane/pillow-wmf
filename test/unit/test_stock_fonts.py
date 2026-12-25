from bisect import bisect_right
from pathlib import Path

import pytest
from PIL import Image, ImageChops

from pillow_wmf import Font, FontCollection
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.emf import Metafile, Recorder
from pillow_wmf.emf.text import ExtTextOutW
from pillow_wmf.font import FontFace
from pillow_wmf.font_requests import STOCK_FONTS, StockFont
from pillow_wmf.raster import RasterContext
from pillow_wmf.system_fonts import SystemFontCollection

FONTS = Path(__file__).parents[1] / "fonts"
RASTER = [index for index, font in STOCK_FONTS.items() if isinstance(font, StockFont)]
# A test font of the name each stock font asks for.
NAMED = {10: "terminal", 11: "courier", 12: "ms-sans-serif", 13: "system", 14: "system", 16: "fixedsys"}

# Windows' strikes, by the page scale each starts at, of the scales from 1/4 to 8 in steps of 1/4; None for an outline
# font. Their cell heights and average widths.
WINDOWS_STRIKES = {
    10: ((0.25, (6, 4)), (0.75, (8, 6)), (1, (12, 8)), (1.5, (18, 10)), (7.25, None)),
    11: ((0.25, (13, 8)), (1.5, (16, 9)), (1.75, (20, 12)), (2.25, (25, 15)), (7.75, None)),
    12: (
        (0.25, (13, 5)),
        (1.5, (16, 7)),
        (1.75, (20, 8)),
        (2, (24, 9)),
        (2.25, (25, 10)),
        (2.5, (29, 12)),
        (3, (36, 15)),
        (3.25, (37, 16)),
        (3.75, (46, 20)),
    ),
    13: ((0.25, (16, 7)),),
    16: ((0.25, (15, 8)), (5.5, None)),
}


@pytest.mark.parametrize("stock", WINDOWS_STRIKES)
def test_a_stock_font_s_strike_at_a_page_s_scale_is_windows_(stock):
    starts, strikes = zip(*WINDOWS_STRIKES[stock], strict=True)
    for step in range(1, 33):
        scale = step / 4
        assert STOCK_FONTS[stock].strike((scale, scale)) == strikes[bisect_right(starts, scale) - 1], scale


def picture(fonts, font, *, page=(1, 1), world=None, advanced=False, left=False, background=0xFFFF00):
    """Text on a page about the middle of the picture; ``font`` is a stock font's number, a Font or None.

    ``left`` goes back to GM_COMPATIBLE, which keeps the world transform.
    """
    dc = RasterContext(256, 256, fonts=fonts)
    dc.set_map_mode(8)
    dc.set_window_extent(100, 100)
    dc.set_viewport_extent(*(round(100 * scale) for scale in page))
    dc.set_viewport_origin(128, 128)
    if advanced or world:
        dc.set_graphics_mode(2)
    if world:
        dc.set_world_transform(*world, 0, 0)
    if left:
        dc.set_graphics_mode(1)
    if font is not None:
        dc.select_object(dc.get_stock_object(font) if isinstance(font, int) else dc.create_font(font))
    dc.set_background_color(background)
    dc.text_out(0, 0, b"AB")
    return dc.image


def drawn(*args, **kwargs):
    return picture(*args, **kwargs).tobytes()


def cell(*args, **kwargs):
    """The width and height of the opaque cell behind the text."""
    image = picture(*args, **kwargs)
    left, top, right, bottom = ImageChops.difference(image, Image.new("RGB", image.size, "white")).getbbox()
    return right - left, bottom - top


def copy_of(stock, **size):
    """A font that CreateFont makes of a stock font's logical font."""
    font = STOCK_FONTS[stock]
    fields = {"height": font.height, "width": font.width} | size
    return Font(
        weight=font.weight,
        charset=font.charset,
        out_precision=font.out_precision,
        clip_precision=font.clip_precision,
        quality=font.quality,
        pitch_and_family=font.pitch_and_family,
        face_name=font.face_name.encode(),
        **fields,
    )


@pytest.fixture
def stand_in():
    """Fonts that lack every stock font's face."""
    return SystemFontCollection(paths=[])


@pytest.mark.parametrize("stock", RASTER)
@pytest.mark.parametrize("page", [(3, 3), (0.5, 0.5), (3, 2), (-3, 3), (3, -3), (-1, -2)])
def test_a_stand_in_keeps_its_device_size_on_compatible_pages(stand_in, stock, page):
    across, down = page
    signs = across // abs(across), down // abs(down)
    assert drawn(stand_in, stock, page=page) == drawn(stand_in, stock, page=signs)


@pytest.mark.parametrize("stock", RASTER)
@pytest.mark.parametrize("scale", [0.5, 1, 2, 3])
@pytest.mark.parametrize("turn", [(1, 0, 0, 1), (0, 1, -1, 0), (-1, 0, 0, -1)])
def test_a_stand_in_takes_the_size_of_windows_strike_on_advanced_pages(stand_in, stock, scale, turn):
    height, width = STOCK_FONTS[stock].strike((scale, scale))
    size = cell(stand_in, stock, world=tuple(scale * value for value in turn))
    expected = cell(stand_in, copy_of(stock, height=height, width=width), world=turn)
    along = 0 if turn[0] else 1
    assert size[1 - along] == expected[1 - along]
    # Advances round to logical units.
    assert abs(size[along] - expected[along]) <= 1


@pytest.mark.parametrize("stock", RASTER)
@pytest.mark.parametrize("world", [(-2, 0, 0, 2), (2, 0, 0, -3), (1.6, 1.2, -1.2, 1.6), (2, 0, 1, 2)])
def test_a_stand_in_grows_where_windows_draws_an_outline_font(stand_in, stock, world):
    # No raster face can follow a page that mirrors, slants or shears.
    assert drawn(stand_in, stock, world=world) == drawn(stand_in, copy_of(stock), world=world)


@pytest.mark.parametrize("stock", NAMED)
@pytest.mark.parametrize(
    "setup",
    [
        {"page": (3, 2)},
        {"page": (-2, 3)},
        {"page": (0.5, 1)},
        {"world": (2, 0, 0, 3)},
        {"world": (0, 2, -2, 0)},
        {"world": (-2, 0, 0, 2)},
        {"world": (1.6, 1.2, -1.2, 1.6)},
        {"page": (2, 2), "advanced": True},
    ],
)
def test_an_outline_font_of_a_stock_font_s_name_scales_as_any_font(stock, setup):
    fonts = FontCollection([FontFace.from_path(FONTS / f"{NAMED[stock]}.ttf")])
    assert drawn(fonts, stock, **setup) == drawn(fonts, copy_of(stock), **setup)
    if stock == 13:
        assert drawn(fonts, None, **setup) == drawn(fonts, stock, **setup)


# Where Windows draws "AB" in the test font named Courier in GM_COMPATIBLE under a world transform set in GM_ADVANCED:
# the ink and the opaque cell, from the reference point.
LEFT = {
    (3, 0, 0, 3): ((1, 9, 53, 33), (-1, 0, 55, 36)),
    (0, 3, -3, 0): ((-33, 0, -11, 54), (-39, 0, 1, 55)),
    (-3, 0, 0, 3): ((-53, 9, -1, 33), (-55, 0, 2, 36)),
    (3, 0, 0, -3): ((1, -33, 53, -9), (-1, -36, 56, 0)),
    (0.8660254, 0.5, -0.5, 0.8660254): ((-1, 2, 13, 15), (-4, 1, 16, 18)),
    (3, 0, 3, 3): ((2, 1, 78, 25), (0, 0, 80, 27)),
    (2, 1, -0.5, 3): ((-1, 2, 34, 42), (-4, 1, 37, 44)),
}


def ink_and_cell(image):
    ink = image.convert("L").point(lambda value: 255 * (value == 0))
    background = ImageChops.difference(image, Image.new("RGB", image.size, "white"))
    return tuple(tuple(edge - 128 for edge in box.getbbox()) for box in (ink, background))


@pytest.mark.parametrize("world", LEFT)
def test_compatible_text_follows_a_world_transform_left_from_advanced_mode(world):
    fonts = FontCollection([FontFace.from_path(FONTS / "courier.ttf")])
    assert ink_and_cell(picture(fonts, 11, world=world, left=True, background=0xC0C0C0)) == LEFT[world]


def test_a_left_world_transform_keeps_the_page_s_reflection_from_mirroring_the_text():
    fonts = FontCollection([FontFace.from_path(FONTS / "courier.ttf")])
    slant = 0.8660254, 0.5, -0.5, 0.8660254
    image = picture(fonts, 11, page=(-3, 3), world=slant, left=True, background=0xC0C0C0)
    # Windows' picture.
    assert ink_and_cell(image) == ((3, -13, 59, 8), (0, -26, 60, 23))


@pytest.mark.parametrize("world", [(0, 1, -1, 0), (0.8660254, 0.5, -0.5, 0.8660254), (1, 0, 1, 1)])
@pytest.mark.parametrize("stock", [11, 13])
def test_compatible_raster_text_stays_upright_under_a_world_transform(load_script, stand_in, stock, world):
    font = STOCK_FONTS[stock]
    raster = FontCollection([raster_face(load_script, stock, font.height, (font.width,) * 11)])
    # Windows draws an outline font on scaled pages that GM_ADVANCED drew on with this font before, which it remembers.
    pages = (1, 1), (3, 3), (-3, 3), (3, 2), (1, 3), (0.5, 0.5)
    for fonts, page in (*((raster, page) for page in pages), (stand_in, (1, 1))):
        upright, left = picture(fonts, stock), picture(fonts, stock, page=page, world=world, left=True)
        ink, (start, top, end, bottom) = ink_and_cell(upright)
        # Windows makes the cell a pixel wider.
        assert ink_and_cell(left) == (ink, (start, top, end + 1, bottom))
        letters = 0, 0, 128 + end, 256
        assert left.crop(letters).tobytes() == upright.crop(letters).tobytes()


@pytest.mark.parametrize("setup", [{}, {"page": (3, 3)}, {"world": (2, 0, 0, 2)}, {"world": (1.6, 1.2, -1.2, 1.6)}])
def test_text_without_a_font_is_drawn_in_the_system_font(stand_in, setup):
    assert drawn(stand_in, None, **setup) == drawn(stand_in, 13, **setup)
    assert [(item.requested, item.selected) for item in stand_in.substitutions] == [("System", "Liberation Sans")]
    # The caller's own choice still wins.
    chosen = Font(height=20, face_name=b"Courier New")
    configured = SystemFontCollection(paths=[], default_font=chosen)
    assert drawn(configured, None, **setup) == drawn(stand_in, chosen, **setup)
    assert [item.requested for item in configured.substitutions] == ["Courier New"]


HELLO = "Hello World"


def raster_face(load_script, stock, height, widths):
    """A raster face of the name, charset and cell of a stock font, with ``HELLO``'s letters as wide as Windows'."""
    script = load_script("raster_font.py")
    font = STOCK_FONTS[stock]
    first, last = 0x20, 0x7E
    letters = dict(zip(HELLO.encode(), widths, strict=True))
    data = script["fnt_bytes"](
        {code: ["#" * letters.get(code, font.width)] * height for code in range(first, last + 1)},
        face=font.face_name,
        weight=font.weight,
        charset=font.charset,
        # In a font file the low bit says that the pitch varies.
        pitch_and_family=font.pitch_and_family & 0xF0 | (len(set(widths)) > 1),
        ascent=height - 3,
        internal_leading=0,
        first=first,
        last=last,
    )
    (face,) = BitmapFontFace.from_bytes(data)
    return face


# What Windows recorded of its own fonts: the advances of ``HELLO`` on a plain page, and of the proportional ones on one
# three times as large.
SYSTEM_ADVANCES = (10, 8, 4, 4, 8, 4, 14, 8, 5, 4, 8), (3, 3, 1, 2, 2, 2, 4, 3, 2, 1, 3)
RECORDED = {
    10: ((8,) * 11,),
    11: ((8,) * 11,),
    12: ((8, 6, 2, 2, 6, 3, 11, 6, 3, 2, 6), (3, 2, 0, 1, 2, 1, 4, 2, 1, 0, 2)),
    13: SYSTEM_ADVANCES,
    14: SYSTEM_ADVANCES,
    16: ((8,) * 11,),
}


@pytest.mark.parametrize("stock", RECORDED)
def test_the_recorder_measures_with_the_selected_stock_font(load_script, stock):
    plain = RECORDED[stock][0]
    height = STOCK_FONTS[stock].height
    fonts = FontCollection([raster_face(load_script, stock, height, plain)])
    for (scale, origin), advances in zip(((1, 0), (3, 256)), RECORDED[stock], strict=False):
        recorder = Recorder(fonts=fonts)
        recorder.select_object(recorder.get_stock_object(stock))
        recorder.set_map_mode(8)
        recorder.set_window_extent(100, 100)
        recorder.set_viewport_extent(100 * scale, 100 * scale)
        recorder.set_viewport_origin(origin, origin)
        recorder.text_out(0, 0, HELLO)
        (record,) = (item for item in Metafile.from_bytes(recorder.to_bytes()).records if isinstance(item, ExtTextOutW))
        assert record.advances == advances
        assert record.bounds == (origin, origin, origin + sum(plain) - 1, origin + height - 1)


# What Windows recorded of ``HELLO`` in the fixed-pitch test font at a height of 14: on a page, or in a world for four
# numbers, with character extra and break extra. Each letter has the one rounded width where the page or world only
# scales and nothing is spaced; other widths add up to the exact length, or a pixel less where spaced.
FIXED_PITCH = [
    ({}, (1.5, 1.5), 0, 0, (9,) * 11),
    ({}, (2.5, 2.5), 0, 0, (7,) * 11),
    ({}, (3, 2), 0, 0, (7,) * 11),
    ({"weight": 700}, (1.75, 1.75), 0, 0, (7,) * 11),
    ({"italic": True}, (0.5, 0, 0, 0.5), 0, 0, (12,) * 11),
    ({}, (3, 0, 0, 3), 0, 0, (10,) * 11),
    ({}, (0, 3, -3, 0), 0, 0, (10,) * 11),
    ({}, "LOMETRIC", 0, 0, (16, 16, 16, 15, 16, 16, 16, 16, 16, 16, 16)),
    ({}, "LOMETRIC", 1, 0, (17, 17, 17, 16, 17, 17, 17, 17, 17, 17, 17)),
    ({}, "LOMETRIC", 0, 5, (16, 16, 16, 15, 16, 21, 16, 16, 16, 16, 16)),
    ({}, (1.5, 1.5), 1, 0, (11, 10, 10, 10, 11, 10, 11, 10, 10, 10, 10)),
    ({}, (1.5, 1.5), 0, 5, (9, 10, 9, 9, 10, 14, 10, 9, 9, 10, 8)),
]


@pytest.mark.parametrize("advanced", [False, True])
@pytest.mark.parametrize(("font", "page", "extra", "break_extra", "advances"), FIXED_PITCH)
def test_the_recorder_measures_a_fixed_pitch_font_as_windows(
    load_script, font, page, extra, break_extra, advances, advanced
):
    script = load_script("raster_font.py")
    recorder = Recorder(fonts=FontCollection(BitmapFontFace.from_bytes(script["variant_modules"]()["variants.fon"])))
    face = script["FIXED_FAMILY"].encode()
    recorder.select_object(recorder.create_font(Font(height=14, face_name=face, **{"weight": 400} | font)))
    if advanced or len(page) == 4:
        recorder.set_graphics_mode(2)
    if page == "LOMETRIC":
        recorder.set_map_mode(2)
    elif len(page) == 4:
        recorder.set_world_transform(*page, 0, 0)
    else:
        recorder.set_map_mode(8)
        recorder.set_window_extent(100, 100)
        recorder.set_viewport_extent(*(round(100 * scale) for scale in page))
    recorder.set_text_character_extra(extra)
    recorder.set_text_justification(1 if break_extra else 0, break_extra)
    recorder.text_out(0, 0, HELLO)
    (record,) = (item for item in Metafile.from_bytes(recorder.to_bytes()).records if isinstance(item, ExtTextOutW))
    assert record.advances == advances


def test_an_upward_page_draws_a_raster_font_alike_in_either_mode(load_script):
    fonts = FontCollection([raster_face(load_script, 16, 15, (8,) * 11)])
    images = []
    for mode in (1, 2):
        dc = RasterContext(256, 256, fonts=fonts)
        dc.set_graphics_mode(mode)
        dc.set_map_mode(2)
        dc.set_viewport_origin(128, 128)
        dc.select_object(dc.get_stock_object(16))
        dc.set_background_color(0xFFFF00)
        dc.text_out(0, 0, b"AB")
        images.append(dc.image)
    assert images[0].tobytes() == images[1].tobytes()
    # Windows' cell is a pixel wider than the text, as on a page that reflects.
    box = ImageChops.difference(images[0], Image.new("RGB", (256, 256), "white")).getbbox()
    assert box == (128, 128, 145, 143)


@pytest.mark.parametrize(("quality", "tallest"), [(0, (128, 35)), (2, (16, 7))])
def test_no_height_rules_out_a_font_named_system(load_script, quality, tallest):
    def strike(face, height):
        choice = face.choose(Font(height=height, weight=400, quality=quality), (1, 1))
        return choice and (choice[0].pixel_height * choice[1], choice[0].average_width * choice[2])

    system, fixedsys = (raster_face(load_script, stock, STOCK_FONTS[stock].height, (8,) * 11) for stock in (13, 16))
    assert strike(system, 16) == (16, 7)
    assert strike(system, 128) == strike(system, 192) == tallest
    # Windows draws any other in Arial.
    assert strike(fixedsys, 192) is None
