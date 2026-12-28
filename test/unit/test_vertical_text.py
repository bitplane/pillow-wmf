"""Turned text on stretched pages, in the kinds of font and state that no reference picture shows.

What a run covers along its baseline, one span to each stretch of ink, was read from pictures that Windows drew.
"""

from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont
from PIL import ImageChops
from PIL.Image import Transpose
from shaped_text_cases import turned
from vertical_text_cases import emf

from pillow_wmf import Font, FontCollection, FontFace, RasterContext, render
from pillow_wmf.bitmap_font import BitmapFontFace
from pillow_wmf.constants import ETO_GLYPH_INDEX, ETO_PDY, GM_ADVANCED, OPAQUE, TRANSPARENT
from pillow_wmf.objects import GlyphIndices, UnicodeText

FONTS = Path(__file__).parents[1] / "fonts"
OUTLINE, RASTER, VECTOR = "Pillow WMF Test", "Pillow WMF Raster", "Pillow WMF Several"
WHOLE, SUBSTITUTED, ACCENTED = "Pillow WMF Test Whole", "Pillow WMF Kerning", "Pillow WMF Accent Whole"
ACROSS, DOWN = (80, 150), (150, 80)  # The window of a square viewport, stretched across or down.
TA_RIGHT, TA_CENTER, TA_BASELINE = 2, 6, 24


def _whole_advances(name="layout", family=WHOLE):
    """A face with the characters by which GDI finds that a face steps by whole device advances."""
    with TTFont(FONTS / f"{name}.ttf") as font:
        for record in font["name"].names:
            if record.nameID in (1, 3, 4):
                record.string = family
        for table in font["cmap"].tables:
            table.cmap |= {ord('"'): "B", ord("M"): "A", ord("d"): "B", ord("r"): "B"}
        stream = BytesIO()
        font.save(stream)
    face = FontFace(stream.getvalue())
    assert face.whole_advances
    return face


@pytest.fixture(scope="module")
def fonts():
    faces = [FontFace.from_path(FONTS / f"{name}.ttf") for name in ("layout", "dbcs", "thai", "bidi")]
    bitmaps = [face for name in ("raster", "vector") for face in BitmapFontFace.from_path(FONTS / f"{name}.fon")]
    return FontCollection([*faces, _whole_advances(), *bitmaps])


def _drawn(fonts, family, height, turn, window, origin, point, text, **settings):
    context = RasterContext(128, 128, fonts=fonts)
    context.set_graphics_mode(settings.get("mode", 1))
    context.set_map_mode(8)
    context.set_window_extent(*window)
    context.set_viewport_extent(128, 128)
    context.set_viewport_origin(*origin)
    font = {"weight": 400, "quality": 3, "escapement": turn, "orientation": turn} | settings.get("font", {})
    context.select_object(context.create_font(Font(height=height, face_name=family.encode(), **font)))
    context.set_background_mode(OPAQUE if settings.get("opaque") else TRANSPARENT)
    context.set_background_color(0)
    context.set_text_alignment(settings.get("alignment", 0) | TA_BASELINE)
    if "world" in settings:
        context.set_world_transform(*settings["world"], 0, 0)
    context.set_text_character_extra(settings.get("extra", 0))
    context.set_text_justification(*settings.get("justification", (0, 0)))
    options = settings.get("options", 0)
    if not isinstance(text, bytes):
        text = GlyphIndices(text) if options & ETO_GLYPH_INDEX else UnicodeText(text)
    context.ext_text_out(*point, text, options=options, advances=settings.get("advances", ()))
    return context.image


def _marks(image):
    """The pixels that are no longer white."""
    return image.convert("L").point(lambda value: 255 * (value < 255))


def _spans(image, axis):
    """The stretches of ink along an axis."""
    ink = _marks(image)
    if axis == "x":
        ink = ink.transpose(Transpose.TRANSPOSE)
    lines = [False, *(ink.crop((0, y, 128, y + 1)).getbbox() is not None for y in range(128)), False]
    edges = [y for y in range(129) if lines[y] != lines[y + 1]]
    return list(zip(edges[::2], edges[1::2], strict=True))


UP, OVER, BACK = 900, 1800, 2700
STEPS, PAIRS, SHORT_PAIRS = (11, 6, 9, 5), (11, 2, 6, -3, 9, 1, 5, 2), (6, 2, 3, -3, 5, 1, 2, 2)
HEBREW, THAI = {"charset": 177}, {"charset": 222}


@pytest.mark.parametrize(
    "run,settings,spans",
    [
        ((WHOLE, -9, UP, ACROSS, (8, 26), (-1, -2), "ABAB"), {}, [(9, 11), (12, 16), (17, 19), (20, 24)]),
        ((WHOLE, -9, UP, ACROSS, (40, 26), (-1, 1), "ABAB"), {"extra": 2}, [(7, 9), (12, 16), (18, 20), (23, 27)]),
        (
            (WHOLE, -9, UP, ACROSS, (50, 16), (0, 2), "A B A"),
            {"alignment": TA_CENTER, "justification": (2, 5)},
            [(8, 12), (17, 19), (24, 28)],
        ),
        (
            ("Pillow WMF DBCS", -9, UP, ACROSS, (114, 26), (0, -2), "A\u3042B"),
            {"font": {"charset": 128}},
            [(12, 14), (15, 19), (20, 24)],
        ),
        (
            ("Pillow WMF Bidi", -19, UP, ACROSS, (18, 50), (0, -1), "A\u05d0\u05d1|"),
            {"font": HEBREW},
            [(35, 36), (40, 41), (43, 44), (48, 49)],
        ),
        (
            ("Pillow WMF Bidi", -19, BACK, ACROSS, (66, 14), (-1, -1), "A\u05d0\u05d1|"),
            {"advances": (12, 9, 13, 8), "font": HEBREW},
            [(13, 14), (23, 24), (34, 35), (42, 43)],
        ),
        (("Pillow WMF Thai", -14, UP, ACROSS, (8, 42), (-1, -2), "A\u0e01\u0e1bA"), {"font": THAI}, [(20, 40)]),
        (
            ("Pillow WMF Thai", -14, BACK, ACROSS, (76, 19), (0, 0), "A\u0e01\u0e1bA"),
            {"advances": STEPS, "font": THAI},
            [(19, 26), (28, 40), (41, 48)],
        ),
        (
            ("Pillow WMF Thai", -8, UP, DOWN, (8, 106), (-1, 0), "A\u0e01\u0e1bA"),
            {"font": THAI},
            [(65, 72), (78, 84), (91, 97), (99, 106)],
        ),
        (
            ("Pillow WMF Bidi", -19, UP, ACROSS, (82, 31), (0, 0), "A\u05d0B"),
            {"font": HEBREW | {"width": 5}},
            [(20, 21), (25, 26), (30, 31)],
        ),
        (
            ("Pillow WMF Bidi", -19, BACK, ACROSS, (76, 33), (0, 2), "A\u05d0B"),
            {"font": HEBREW | {"width": 5}},
            [(35, 36), (40, 41), (45, 46)],
        ),
        (
            (VECTOR, -6, UP, ACROSS, (18, 26), (0, -1), "ABAB"),
            {"font": {"orientation": OVER}},
            [(0, 4), (6, 11), (13, 18), (20, 25)],
        ),
        (
            (VECTOR, -6, UP, ACROSS, (8, 29), (-1, -2), "ABAB"),
            {"extra": 2, "font": {"orientation": 0}},
            [(0, 1), (5, 10), (13, 18), (22, 27)],
        ),
        (
            (VECTOR, -6, UP, ACROSS, (61, 29), (1, -2), "A B A"),
            {"justification": (2, 7), "font": {"orientation": 300}},
            [(4, 9), (13, 18), (23, 28)],
        ),
        (
            (VECTOR, -6, UP, ACROSS, (104, 29), (-1, 2), "ABAB"),
            {"advances": PAIRS, "options": ETO_PDY, "font": {"orientation": 0}},
            [(3, 8), (12, 19), (25, 30)],
        ),
        ((VECTOR, -6, UP, ACROSS, (8, 26), (-1, -2), "ABAB"), {"extra": -9}, [(14, 16), (17, 19), (20, 24)]),
        (
            (VECTOR, -6, UP, ACROSS, (72, 29), (-1, -1), "ABAB"),
            {"font": {"width": 5}, "advances": STEPS},
            [(0, 6), (7, 19), (21, 28)],
        ),
        (
            (VECTOR, -6, BACK, ACROSS, (44, 38), (0, -1), "ABAB"),
            {"font": {"width": 5}},
            [(38, 45), (46, 52), (53, 60), (61, 67)],
        ),
        ((VECTOR, -6, UP, ACROSS, (40, 26), (-1, 1), "A B A"), {"justification": (2, -5)}, [(20, 24), (25, 27)]),
        (
            (RASTER, -9, UP, ACROSS, (3, 8), (-1, -2), "ABAB"),
            {"advances": (6, 3, 5, 2)},
            [(2, 6), (11, 15), (17, 21), (24, 28)],
        ),
        ((RASTER, -9, UP, ACROSS, (6, 18), (0, -1), "ABAB"), {}, [(7, 11), (12, 16), (18, 22), (23, 27)]),
        (
            (RASTER, -9, UP, ACROSS, (29, 18), (0, -1), "ABAB"),
            {"alignment": TA_RIGHT, "extra": 2},
            [(3, 7), (12, 16), (21, 25)],
        ),
        (
            (RASTER, -9, UP, ACROSS, (16, 72), (-1, -1), "A B A"),
            {"alignment": TA_CENTER, "justification": (2, 5)},
            [(0, 4), (11, 15), (23, 27)],
        ),
        (
            (RASTER, -9, UP, ACROSS, (29, 114), (0, -2), "ABAB"),
            {"alignment": TA_RIGHT, "advances": (6, 2, 3, -3, 5, 1, 2, 2), "options": ETO_PDY},
            [(4, 8), (13, 17), (18, 22), (25, 29)],
        ),
        ((OUTLINE, -9, UP, ACROSS, (8, 26), (-1, -2), "ABAB"), {"opaque": True, "font": {"quality": 4}}, [(7, 25)]),
        (
            (OUTLINE, -9, UP, ACROSS, (50, 26), (0, 2), "ABAB"),
            {"extra": 1, "opaque": True, "font": {"quality": 4}},
            [(8, 29)],
        ),
        (
            (OUTLINE, -9, UP, ACROSS, (114, 26), (0, -2), "ABAB"),
            {"extra": 1, "opaque": True, "font": {"quality": 5}},
            [(4, 25)],
        ),
        (
            (OUTLINE, -9, UP, ACROSS, (29, 7), (1, 0), "A B A"),
            {"mode": GM_ADVANCED, "alignment": TA_RIGHT, "justification": (2, 5)},
            [(8, 12), (17, 19), (24, 28)],
        ),
        (
            (VECTOR, -6, UP, ACROSS, (93, 7), (1, 1), "A B A"),
            {"mode": GM_ADVANCED, "alignment": TA_RIGHT, "justification": (2, 5)},
            [(8, 12), (17, 20), (24, 28)],
        ),
        (
            (VECTOR, -6, UP, ACROSS, (104, 3), (-1, 2), "ABAB"),
            {"mode": GM_ADVANCED, "alignment": TA_RIGHT, "advances": PAIRS, "options": ETO_PDY},
            [(6, 9), (13, 17), (19, 22), (27, 31)],
        ),
    ],
)
def test_a_turned_run_covers_what_windows_drew(fonts, run, settings, spans):
    family, *_ = run
    # A raster font's letters turn, but the run stays level unless a transform turns it.
    assert _spans(_drawn(fonts, *run, **settings), "x" if family == RASTER else "y") == spans


@pytest.mark.parametrize(
    "run,quality,advances,alignment,box",
    [
        ((OUTLINE, -9, UP, ACROSS, (8, 29), (-1, -2)), 4, PAIRS, 0, (0, 1, 11, 29)),
        ((OUTLINE, -9, BACK, ACROSS, (87, 61), (0, -2)), 5, PAIRS, TA_RIGHT, (78, 32, 96, 60)),
        ((OUTLINE, -5, UP, DOWN, (93, 67), (0, -1)), 5, SHORT_PAIRS, TA_RIGHT, (84, 65, 100, 93)),
        ((OUTLINE, -5, BACK, DOWN, (44, 112), (1, -2)), 4, SHORT_PAIRS, TA_CENTER, (40, 95, 54, 123)),
        ((OUTLINE, -5, OVER, DOWN, (77, 55), (1, 0)), 4, PAIRS, 0, (52, 51, 80, 66)),
        ((OUTLINE, -9, OVER, ACROSS, (93, 44), (0, 1)), 5, SHORT_PAIRS, TA_RIGHT, (92, 40, 122, 52)),
    ],
)
def test_the_paper_of_smoothed_letters_with_paired_advances_is_as_large_as_windows_drew_it(
    fonts, run, quality, advances, alignment, box
):
    settings = {"advances": advances, "options": ETO_PDY, "alignment": alignment, "opaque": True}
    image = _drawn(fonts, *run, "ABAB", font={"quality": quality}, **settings)
    assert _marks(image).getbbox() == box


@pytest.mark.parametrize("quality", (3, 5))
@pytest.mark.parametrize("turn", (UP, OVER, BACK))
def test_the_paper_of_turned_italics_with_paired_advances_is_under_every_letter(fonts, turn, quality):
    run, font = (OUTLINE, -12, turn, ACROSS, (64, 64), (0, 0), "ABAB"), {"quality": quality, "italic": True}
    letters, paper = (
        _marks(_drawn(fonts, *run, font=font, advances=PAIRS, options=ETO_PDY, opaque=opaque))
        for opaque in (False, True)
    )
    assert letters.getbbox() is not None
    assert ImageChops.subtract(letters, paper).getbbox() is None


@pytest.mark.parametrize("family,height", ((OUTLINE, -9), (VECTOR, -6)))
@pytest.mark.parametrize("turn,world", ((UP, (0, -1, 1, 0)), (BACK, (0, 1, -1, 0))))
@pytest.mark.parametrize(
    "settings", ({}, {"extra": 2, "opaque": True}, {"justification": (2, 5)}, {"advances": PAIRS, "options": ETO_PDY})
)
def test_a_transform_spaces_a_run_like_its_font_turned(fonts, family, height, turn, world, settings):
    turned, level = (
        _drawn(fonts, family, height, angle, ACROSS, (64, 64), (0, 0), "A BA", mode=GM_ADVANCED, **settings, **matrix)
        for angle, matrix in ((turn, {}), (0, {"world": world}))
    )
    assert turned.tobytes() == level.tobytes()


@pytest.mark.parametrize("settings", ({}, {"advances": (9, 14, 11)}, {"alignment": 2}))
@pytest.mark.parametrize(
    "world, turn, point",
    (((0, -1, 1, 0), 2700, (-60, 50)), ((-1, 0, 0, -1), 1800, (-50, -60)), ((0, 1, -1, 0), 900, (60, -50))),
)
def test_a_raster_run_that_its_escapement_turns_back_is_level(fonts, world, turn, point, settings):
    common = {"mode": GM_ADVANCED} | settings
    level = _drawn(fonts, RASTER, 16, 0, (128, 128), (0, 0), (50, 60), "ABC", **common)
    turned = _drawn(fonts, RASTER, 16, turn, (128, 128), (0, 0), point, "ABC", world=world, **common)

    assert level.convert("L").getextrema()[0] < 255
    assert turned.tobytes() == level.tobytes()


@pytest.mark.parametrize("window", (ACROSS, DOWN))
def test_a_control_character_takes_its_glyph_s_room(fonts, window):
    # A control character opens the run with a space of the run's measured width.
    split, whole = (
        _drawn(fonts, VECTOR, -6, UP, window, (64, 64), (0, 0), text, opaque=True) for text in ("A\x01B", "ABB")
    )
    assert _spans(split, "y") == _spans(whole, "y") != []


def test_glyph_indices_step_like_their_characters(fonts):
    run = OUTLINE, -9, UP, ACROSS, (40, 60), (1, 1)
    letters, glyphs = (
        _drawn(fonts, *run, text, advances=(9, 5, 8), options=options)
        for text, options in (("ABA", 0), ((2, 3, 2), ETO_GLYPH_INDEX))
    )
    assert _spans(letters, "y") == _spans(glyphs, "y") != []
    assert letters.tobytes() == glyphs.tobytes()


@pytest.mark.parametrize("turn", (UP, 1800, BACK))
@pytest.mark.parametrize("settings", ({}, {"justification": (2, 5)}, {"alignment": TA_RIGHT}))
def test_glyph_indices_step_alike_in_either_graphics_mode(fonts, turn, settings):
    # The pictures of turned glyph indices, "emf-text-turned-indices", are of the advanced mode's way of drawing.
    compatible, advanced = (
        _drawn(fonts, OUTLINE, -9, turn, (100, 100), (64, 64), (0, 0), (2, 3, 1, 3, 2, 1, 2), **settings, **by)
        for by in ({"mode": mode, "options": ETO_GLYPH_INDEX} for mode in (1, GM_ADVANCED))
    )
    assert compatible.tobytes() == advanced.tobytes()


@pytest.mark.parametrize(
    "turn,height,point,advances,axis,spans",
    (
        (OVER, -6, (114, 87), (3, 13), "x", [(89, 114)]),
        (BACK, -17, (87, 78), (11, 20), "y", [(76, 103)]),
        (BACK, -6, (87, 78), (11, 20), "y", []),
    ),
)
def test_the_rule_of_a_turned_vector_run_covers_the_pixels_that_windows_drew(
    fonts, turn, height, point, advances, axis, spans
):
    # The run is 25.6 pixels long to the left, or 26.4 down. An upright rule thinner than half a pixel isn't drawn.
    settings = {"mode": GM_ADVANCED, "advances": advances, "font": {"underline": 1}}
    assert _spans(_drawn(fonts, VECTOR, height, turn, ACROSS, point, (0, -2), "  ", **settings), axis) == spans


def test_the_paper_of_slanted_glyph_indices_ends_where_windows_ended_it(fonts):
    # The last letter lies 128.989 sixteenths of a pixel along the baseline, of which the paper's length takes 128.
    settings = {"options": ETO_GLYPH_INDEX, "opaque": True}
    image = _drawn(fonts, OUTLINE, -6, 300, (80, 100), (4, 110), (-1, 1), (2, 3, 2), **settings).convert("L")
    assert [x for x in range(16) if image.getpixel((x, 108)) < 255] == list(range(1, 13))


def test_the_paper_of_slanted_letters_reaches_the_corner_that_windows_painted():
    fonts = FontCollection([FontFace.from_path(FONTS / "accent-whole.ttf")])
    settings = {"mode": GM_ADVANCED, "opaque": True}
    image = _drawn(fonts, "Pillow WMF Accent Whole", -10, 600, (150, 130), (117, 83), (-1, 1), "!!!", **settings)
    assert [x for x in range(110, 128) if _marks(image).getpixel((x, 70))] == [119, 120, 121]


@pytest.mark.parametrize("turn", (0, UP))
@pytest.mark.parametrize("whole", (True, False))
def test_the_language_pack_draws_a_face_with_latin_substitutions_unless_its_advances_are_whole(whole, turn):
    # Windows' own text fonts are faces of whole advances: Arial, Times New Roman and Courier New.
    face = _whole_advances("kerning", SUBSTITUTED) if whole else FontFace.from_path(FONTS / "kerning.ttf")
    indices = tuple(face.cmap[ord(character)] for character in "ABAB")
    encoded, wide, glyphs = (
        _drawn(FontCollection([face]), SUBSTITUTED, -9, turn, ACROSS, (20, 110), (0, 0), text, options=options)
        for text, options in ((b"ABAB", 0), ("ABAB", 0), (indices, ETO_GLYPH_INDEX))
    )
    assert encoded.tobytes() == wide.tobytes()
    # The language pack takes no glyph indices.
    assert (encoded.tobytes() == glyphs.tobytes()) is whole


@pytest.mark.parametrize(
    "run,settings,box",
    [
        ((ACCENTED, -5, BACK, (110, 80), (64, 64), (1, 1), "A!iB"), {"advances": (4, 2, 3, 2)}, (63, 48, 71, 70)),
        ((ACCENTED, -5, OVER, (150, 80), (64, 64), (1, 0), "A!iB"), {"advances": (7, 4, 6, 5)}, (62, 63, 86, 68)),
        ((ACCENTED, -8, OVER, (110, 120), (64, 64), (1, 1), "A!iB"), {"extra": 1}, (52, 64, 78, 69)),
    ],
)
def test_the_paper_of_turned_cleartype_text_holds_the_samples_of_its_letters(run, settings, box):
    # Without paired advances too. The accent of the "i" lies far from where the letter starts.
    fonts = FontCollection([FontFace.from_path(FONTS / "accent-whole.ttf")])
    alignment = TA_CENTER if "extra" in settings else TA_RIGHT
    image = _drawn(fonts, *run, font={"quality": 5}, alignment=alignment, opaque=True, **settings)
    assert _marks(image).getbbox() == box


@pytest.mark.parametrize(
    ("cell", "pixels", "columns", "rows"),
    [
        (20, 79, [(60, 77)], [(45, 56)]),
        (21, 82, [(72, 81), (84, 91), (93, 99)], [(41, 57)]),
        (25, 76, [(8, 14), (18, 24), (30, 37)], [(69, 81)]),
        (30, 70, [(91, 105)], [(63, 79)]),
        (36, 18, [(56, 60), (64, 67), (68, 72)], [(85, 99)]),
        (38, 18, [(92, 95), (99, 102), (104, 108)], [(87, 95), (96, 102)]),
        (40, 21, [(4, 7), (10, 12), (13, 15), (19, 21)], [(111, 125)]),
        (44, 18, [(62, 74)], [(109, 112), (115, 117), (119, 126)]),
        (46, 19, [(92, 104)], [(106, 110), (112, 114), (116, 122)]),
    ],
)
def test_slanted_thai_and_hebrew_of_compatible_records(cell, pixels, columns, rows):
    # Windows drew the whole sheet twice; these cells came out the same both times. Here each is drawn by itself.
    runs = [run if n == cell else replace(run, text=" ", advances=()) for n, run in enumerate(turned(mode=1))]
    fonts = FontCollection([FontFace.from_path(FONTS / f"{name}.ttf") for name in ("thai", "bidi")])
    image = render(emf(runs).to_bytes(), (128, 128), fonts=fonts, playback="gdi").convert("RGB")
    assert (_marks(image).histogram()[255], _spans(image, "x"), _spans(image, "y")) == (pixels, columns, rows)
