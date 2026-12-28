"""Turned and mirrored text takes the glyphs its face lacks from the faces that fill its gaps, as upright text does."""

from dataclasses import replace
from functools import cache
from io import BytesIO
from pathlib import Path

import pytest
from fontTools.ttLib import TTFont
from kerning_font import font_bytes
from PIL import ImageChops

from pillow_wmf import Font, FontCollection, FontFace, RasterContext, SystemFontCollection
from pillow_wmf.complex_text import fallback_ratio
from pillow_wmf.constants import ETO_GLYPH_INDEX, ETO_IGNORELANGUAGE, GM_ADVANCED, OPAQUE, TA_UPDATECP
from pillow_wmf.emf.recorder import Recorder
from pillow_wmf.font import WHOLE_ADVANCE_CHARACTERS
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.linked_font import link_request, linked_height
from pillow_wmf.objects import GlyphIndices, UnicodeText

FONTS = Path(__file__).parents[1] / "fonts"
BASE, LINK = "Pillow WMF Fallback", "Pillow WMF Fallback Link"
HEBREW, STATE = "Pillow WMF Hebrew", "Pillow WMF State"
KANA = "\u3042"
TRANSFORMS = {
    "turned": (0.8, 0.6, -0.6, 0.8),
    "quarter": (0, 1, -1, 0),
    "half": (-1, 0, 0, -1),
    "across": (-1, 0, 0, 1),
    "down": (1, 0, 0, -1),
    "sheared": (1, 0, 0.5, 1),
}
QUALITIES = (3, 4, 5)


@cache
def _font(name):
    """A font whose cell, and box, are as high as its em: letters that it lends or borrows are then as large as asked."""
    data = BytesIO()
    with TTFont(FONTS / name, recalcBBoxes=False) as font:
        ascent = font["head"].unitsPerEm * 4 // 5
        descent = font["head"].unitsPerEm - ascent
        font["hhea"].ascent, font["hhea"].descent, font["hhea"].lineGap = ascent, -descent, 0
        font["head"].yMin, font["head"].yMax = -descent, ascent
        font["OS/2"].usWinAscent, font["OS/2"].usWinDescent = ascent, descent
        font.save(data)
    return data.getvalue()


def _face(name):
    return FontFace(_font(name))


def _celled(ascent, descent, name="fallback.ttf"):
    """A font with another cell, given in thousandths of the em."""
    data = BytesIO()
    with TTFont(BytesIO(_font(name)), recalcBBoxes=False) as font:
        ascent, descent = (part * font["head"].unitsPerEm // 1000 for part in (ascent, descent))
        font["hhea"].ascent, font["hhea"].descent = ascent, -descent
        font["head"].yMin, font["head"].yMax = -descent, ascent
        font["OS/2"].usWinAscent, font["OS/2"].usWinDescent = ascent, descent
        font.save(data)
    return data.getvalue()


@pytest.fixture
def installed(tmp_path):
    paths = [tmp_path / name for name in ("fallback.ttf", "fallback-link.ttf")]
    for path in paths:
        path.write_bytes(_font(path.name))
    return SystemFontCollection(paths=paths)


def _linked(link="fallback-link.ttf", *, base=None, **options):
    base, link = base or _face("fallback.ttf"), _face(link)
    return FontCollection([base, link], fallbacks={base.family: (link.family,)}, **options)


def _draw(fonts, text, transform=(1, 0, 0, 1), *, family=BASE, at=(0, 0), advances=(), setup=None, options=0, **font):
    context = RasterContext(200, 200, fonts=fonts)
    context.set_graphics_mode(GM_ADVANCED)
    context.set_world_transform(*transform, 100, 100)
    context.set_background_mode(1)
    context.set_text_alignment(24)
    font = {"height": -30, "weight": 400, "quality": 3} | font
    context.select_object(context.create_font(Font(face_name=family.encode(), **font)))
    if setup is not None:
        setup(context)
    text = UnicodeText(text) if isinstance(text, str) else text
    context.ext_text_out(*at, text, options=options, **({"advances": advances} if advances else {}))
    return context


def _together(*pictures):
    ink = pictures[0]
    for picture in pictures[1:]:
        ink = ImageChops.darker(ink, picture)
    return ink


def _picture(*args, **kwargs):
    return _draw(*args, **kwargs).image


def _same(first, second):
    return ImageChops.difference(first, second).getbbox() is None


@pytest.mark.parametrize("quality", QUALITIES)
@pytest.mark.parametrize("transform", TRANSFORMS.values(), ids=TRANSFORMS)
def test_a_missing_character_is_the_linked_faces_own(transform, quality, installed):
    """On the run's baseline, at the request's size, in either sort of collection."""
    alone = _picture(_linked(), KANA, transform, family=LINK, quality=quality)
    assert alone.getbbox() and not _same(alone, _picture(_linked(), "\u3044", transform, quality=quality))
    assert _same(_picture(_linked(), KANA, transform, quality=quality), alone)
    assert _same(_picture(installed, KANA, transform, quality=quality), alone)
    assert [(s.requested, s.selected, s.reason) for s in installed.substitutions] == [(BASE, LINK, "glyph coverage")]


@pytest.mark.parametrize("transform", TRANSFORMS.values(), ids=TRANSFORMS)
@pytest.mark.parametrize(
    "text,advances,extra,places",
    [
        (KANA * 2, (), 0, (0, 48)),
        (f"A{KANA}B", (40, 60, 5), 0, (0, 40, 100)),
        (f"A{KANA}B", (), 3, (0, 34, 85)),
    ],
    ids=("natural", "explicit", "extra"),
)
def test_a_run_goes_on_past_another_faces_glyph_by_its_own_width(transform, text, advances, extra, places):
    """At 50 units per em the A is 31 wide and the link's glyph 48."""
    fonts = _linked()
    whole = _picture(
        fonts,
        text,
        transform,
        height=-50,
        at=(-50, 0),
        advances=advances,
        setup=lambda context: context.set_text_character_extra(extra),
    )
    parts = [
        _picture(fonts, letter, transform, height=-50, at=(place - 50, 0))
        for letter, place in zip(text, places, strict=True)
    ]
    assert _same(whole, _together(*parts))


@pytest.mark.parametrize("transform", TRANSFORMS.values(), ids=TRANSFORMS)
@pytest.mark.parametrize("alignment", (24, 24 | 2, 24 | 6))
def test_the_runs_rules_span_another_faces_glyphs(transform, alignment):
    """A face with the same rules that has every letter draws the same picture.

    It has no layout for them either, with which letters would lie at the other end of explicit advances.
    """
    plain = BytesIO()
    with TTFont(BytesIO(_font("hebrew.ttf")), recalcBBoxes=False) as font:
        for table in ("GDEF", "GPOS", "GSUB"):
            if table in font:
                del font[table]
        font.save(plain)
    alone = FontCollection([FontFace(plain.getvalue())])

    def setup(context):
        context.set_text_alignment(alignment)

    fonts = _linked("hebrew.ttf")
    for text, advances in (("\u05d0\u05d1", ()), ("\u05d0A", ()), ("\u05d0\u05d1", (25, 30))):
        run = {"advances": advances, "setup": setup, "underline": 1, "strikeout": 1}
        assert _same(
            _picture(fonts, text, transform, **run),
            _picture(alone, text, transform, family=HEBREW, **run),
        )


@pytest.mark.parametrize("transform", ("across", "down"))
@pytest.mark.parametrize("alignment", (0, 2, 6, 8, 24))
def test_the_background_is_the_runs_own_cell_as_long_as_every_glyph(transform, alignment):
    """These faces' cells are the same height along an axis; turned, a cell is as high as its face's bounds."""

    def setup(context):
        context.set_background_mode(OPAQUE)
        context.set_background_color(0x80FF80)
        context.set_text_alignment(alignment)

    fonts, transform = _linked("hebrew.ttf"), TRANSFORMS[transform]
    for text, advances in (("\u05d0\u05d1", ()), ("\u05d0A", ()), ("\u05d0\u05d1", (25, 30))):
        run = {"advances": advances, "setup": setup}
        assert _same(
            _picture(fonts, text, transform, **run),
            _picture(fonts, text, transform, family=HEBREW, **run),
        )


def test_an_escapement_apart_from_the_orientation_spaces_the_run_by_another_faces_glyphs():
    """Glyph centres climb the escapement; the space between them also takes in the height of the run's own face."""
    run = {"escapement": 300, "orientation": 0, "height": -50, "at": (-50, 0)}
    own, linked = (
        ImageChops.invert(_picture(_linked(), KANA * 2, (1, 0, 0, 1), family=family, **run)).getbbox()
        for family in (LINK, BASE)
    )
    assert all(abs(a - b) <= 2 for a, b in zip(own, linked, strict=True))


def test_a_run_justifies_at_another_faces_space():
    def setup(context):
        context.set_text_justification(1, 20)

    fonts = _linked()
    base = fonts.resolve(Font(face_name=BASE.encode()))
    del base.cmap[32]
    # The link's space is 13 wide at 50 units per em.
    run = _picture(fonts, "A B", TRANSFORMS["turned"], height=-50, at=(-50, 0), setup=setup)
    parts = (_picture(fonts, c, TRANSFORMS["turned"], height=-50, at=(x, 0)) for c, x in (("A", -50), ("B", 14)))
    assert _same(run, _together(*parts))


@pytest.mark.parametrize("transform", TRANSFORMS.values(), ids=TRANSFORMS)
def test_a_glyph_taller_than_the_runs_cell_shows_whole(transform):
    fonts = FontCollection([_face("state.ttf"), _face("hebrew.ttf")], fallbacks={STATE: (HEBREW,)})
    lamed = "\u05dc"
    alone = _picture(fonts, lamed, transform, family=HEBREW, height=-80)
    drawn = _picture(fonts, lamed, transform, family=STATE, height=-80)
    assert _same(_together(drawn, alone), drawn)


def test_a_symbol_link_is_as_large_as_another():
    """Its cell is as high as the run's em, and it is as wide as the run, both fonts' averages being the same."""
    fonts = FontCollection(
        [_face("encoding.ttf"), _face("symbols.ttf")], fallbacks={"Pillow WMF Encoding": ("Pillow WMF Symbols",)}
    )
    run = {"family": "Pillow WMF Encoding", "height": -40, "width": 30, "at": (-20, 0)}
    alone = run | {"family": "Pillow WMF Symbols", "charset": 2}
    turned = TRANSFORMS["turned"]
    assert _same(_picture(fonts, "\uf041", turned, **run), _picture(fonts, "\uf041", turned, **alone))


def test_a_width_stretches_a_link_as_much_as_the_font():
    """The link's average character is 28/17 as wide as the font's."""
    turned = TRANSFORMS["turned"]
    fonts = _linked()
    wide = _picture(fonts, KANA, turned, width=17)
    assert _same(wide, _picture(fonts, KANA, turned, family=LINK, width=28))
    assert not _same(wide, _picture(fonts, KANA, turned))


@pytest.mark.parametrize(
    "cell, em, height",
    ((20, 17, 17), (17, 20, 14), (17, 17, 17), (11, 11, 11), (12, 11, 12), (14, 13, 13), (15, 13, 15), (10, 20, 0)),
)
def test_a_link_is_asked_for_by_what_the_leading_leaves_of_the_cell(cell, em, height):
    """GDI takes off the difference either way, and avoids two heights."""
    assert linked_height(cell, em) == height


def test_a_link_of_a_monospaced_font_is_as_wide_and_a_bold_one_is_emboldened():
    base, link = _face("fallback.ttf"), _face("fallback-link.ttf")
    request = Font(height=-30, weight=700)
    assert link_request(request, base, link, 30, 30) == replace(request, height=30, width=0, weight=1000)
    base.pitch_and_family = base.pitch_and_family & ~3 | 1
    # 0.442 em; and as asked for.
    assert link_request(request, base, link, 30, 30).width == 13
    assert link_request(replace(request, width=9), base, link, 30, 30).width == 9
    assert link_request(replace(request, weight=400), base, link, 30, 30).weight == 0


@pytest.mark.parametrize("transform", ((1, 0, 0, 1), *(TRANSFORMS[name] for name in ("quarter", "half", "down"))))
def test_a_link_hangs_from_the_top_of_a_cell_as_high_as_its_own(transform):
    """Its ascent is 6 pixels more than the font's, by which its letters lie lower than on the baseline."""
    base, link = _face("fallback.ttf"), _face("fallback-link.ttf")
    low = FontCollection([FontFace(_celled(600, 400)), link], fallbacks={BASE: (LINK,)})
    even = FontCollection([base, link], fallbacks={BASE: (LINK,)})
    assert _same(_picture(low, KANA, transform), _picture(even, KANA, transform, at=(0, 6)))


@pytest.mark.parametrize(
    ("transform", "moved"),
    [
        ((1, 0, 0, 1), (0, -9, 0, 0)),
        (TRANSFORMS["quarter"], (0, 0, 9, 0)),
        (TRANSFORMS["half"], (0, 0, 0, 9)),
        # Up the letters, which lean by 0.6 and 0.8.
        (TRANSFORMS["turned"], (0, -7, 5, 0)),
    ],
)
def test_the_paper_covers_what_a_links_cell_has_above_the_fonts(transform, moved):
    """The font's cell is 15 pixels above the baseline and 21 below, that of the link 24 and 6."""

    def setup(context):
        context.set_background_mode(OPAQUE)
        context.set_background_color(0x80FF80)

    fonts = _linked(base=FontFace(_celled(500, 700)))
    plain, linked = (
        ImageChops.invert(_picture(fonts, text, transform, setup=setup, advances=(30, 30))).getbbox()
        for text in ("  ", f" {KANA}")
    )
    assert tuple(b - a for a, b in zip(plain, linked, strict=True)) == moved


@pytest.mark.parametrize("options", (0, ETO_IGNORELANGUAGE))
@pytest.mark.parametrize("transform", ((1, 0, 0, 1), *TRANSFORMS.values()))
def test_an_installed_font_with_a_high_cell_draws_missing_letters_as_large_as_others(transform, options, tmp_path):
    """The user didn't link it, so its cell says nothing about the size and paper that the linked font would have."""

    def setup(context):
        context.set_background_mode(OPAQUE)
        context.set_background_color(0x80FF80)

    def picture(name, ascent, descent):
        paths = [tmp_path / f"{name}-{file}" for file in ("fallback.ttf", "fallback-link.ttf")]
        paths[0].write_bytes(_font("fallback.ttf"))
        paths[1].write_bytes(_celled(ascent, descent, "fallback-link.ttf"))
        return _picture(SystemFontCollection(paths=paths), f"A{KANA}", transform, setup=setup, options=options)

    assert _same(picture("high", 1160, 290), picture("square", 800, 200))


def test_text_in_a_path_takes_the_outlines_of_another_face():
    turned = TRANSFORMS["turned"]

    def filled(family):
        context = _draw(_linked(), "", turned, family=family, height=-60)
        context.begin_path()
        context.ext_text_out(0, 0, UnicodeText(KANA))
        context.end_path()
        context.select_object(context.create_brush(0, 0, 0))
        context.fill_path()
        return context.image

    assert filled(LINK).getbbox() and _same(filled(BASE), filled(LINK))


def test_what_no_face_has_is_the_missing_glyph_and_reported(installed):
    turned, box = TRANSFORMS["turned"], GlyphIndices((0,))
    missing = _picture(_linked(), box, turned, options=ETO_GLYPH_INDEX)
    # Neither a glyph index nor a link's glyph without an advance falls back.
    assert _same(_picture(_linked(), "\u4e00", turned), missing)
    assert _same(_picture(_linked("gaps.ttf"), "\u07a6", turned), missing)
    assert _same(_picture(installed, box, turned, options=ETO_GLYPH_INDEX), missing)
    assert not installed.substitutions
    assert _same(_picture(installed, "\u4e00", turned), missing)
    assert [s.reason for s in installed.substitutions] == ["missing glyph"]


@pytest.mark.parametrize("transform", [(1, 0, 0, 1), *TRANSFORMS.values()], ids=["level", *TRANSFORMS])
def test_only_a_named_link_lends_characters_for_private_use(transform, tmp_path):
    """An installed font that covers such a character means something else by it, even one that lends the run others."""
    icon, icons = "\uf090", tmp_path / "icons.ttf"
    with TTFont(BytesIO(_font("fallback-link.ttf")), recalcBBoxes=False) as font:
        for table in font["cmap"].tables:
            table.cmap[ord(icon)] = table.cmap[ord(KANA)]
        font.save(icons)
    base, link = _face("fallback.ttf"), FontFace.from_path(icons)
    (tmp_path / "fallback.ttf").write_bytes(_font("fallback.ttf"))
    missing = _picture(FontCollection([base]), icon, transform)
    kana = _picture(_linked(), KANA, transform)
    assert not _same(missing, kana)
    named = FontCollection([base, link], fallbacks={BASE: (LINK,)})
    assert _same(_picture(named, icon, transform), kana)

    installed = SystemFontCollection(paths=[tmp_path / "fallback.ttf", icons])
    assert _same(_picture(installed, icon, transform), missing)
    assert [s.reason for s in installed.substitutions] == ["missing glyph"]
    beside = _picture(installed, icon + KANA, transform)
    assert _same(
        beside,
        _picture(FontCollection([base, _face("fallback-link.ttf")], fallbacks={BASE: (LINK,)}), icon + KANA, transform),
    )
    assert [s.reason for s in installed.substitutions] == ["missing glyph", "glyph coverage"]


def test_only_what_no_face_has_is_refused():
    turned = TRANSFORMS["turned"]
    fonts = _linked(missing_glyph="error")
    assert _same(_picture(fonts, KANA, turned), _picture(_linked(), KANA, turned))
    with pytest.raises(UnsupportedOperation, match=r"U\+4E00"):
        _draw(fonts, "\u4e00", turned)


def test_the_position_moves_by_another_faces_width():
    def setup(context):
        context.set_text_alignment(24 | TA_UPDATECP)
        context.move_to(0, 0)

    context = _draw(_linked(), f"A{KANA}B", TRANSFORMS["quarter"], height=-50, setup=setup)
    assert context._state.position == (106, 0)


def test_recorded_bounds_hold_another_faces_glyph():
    def recorded(family):
        recorder = Recorder(fonts=_linked())
        recorder.set_graphics_mode(GM_ADVANCED)
        recorder.set_world_transform(*TRANSFORMS["quarter"], 100, 100)
        recorder.set_text_alignment(24)
        recorder.select_object(recorder.create_font(Font(height=-50, quality=3, face_name=family.encode())))
        recorder.ext_text_out(0, 0, UnicodeText(KANA * 2))
        return recorder.bounds

    # Down the page, along the run; across it the box is the run's own face's.
    assert recorded(BASE)[1::2] == recorded(LINK)[1::2]


def test_recorded_bounds_hold_the_ink_of_turned_text_that_skips_the_language_pack():
    """GDI hands it on in the same call as the text of a font that has all of ``WHOLE_ADVANCE_CHARACTERS``."""
    wide = (1000, (-900, 0, 1900, 700))
    few = {".notdef": (None, 1000, (0, 0, 900, 700)), "space": (0x20, 1000, None), "A": (0x41, *wide)}
    faces = {"few": few, "all": few | {f"uni{code:04X}": (code, *wide) for code in WHOLE_ADVANCE_CHARACTERS}}

    def recorded(name, options=0, extra=0):
        recorder = Recorder(fonts=FontCollection([FontFace(font_bytes(name, faces[name], ""))]))
        recorder.set_graphics_mode(GM_ADVANCED)
        font = Font(height=-20, quality=3, face_name=name.encode(), escapement=300, orientation=300)
        recorder.select_object(recorder.create_font(font))
        recorder.set_text_character_extra(extra)
        recorder.ext_text_out(100, 100, UnicodeText("AA"), options=options, advances=(20, 20))
        return recorder.bounds

    plain, direct = recorded("few"), recorded("all")
    assert plain[0] > direct[0]
    assert recorded("few", ETO_IGNORELANGUAGE) == recorded("few", extra=1) == recorded("all", extra=1) == direct


@pytest.mark.parametrize(
    "size, own, other, drawn",
    (
        (110, (90, 20), (70, 20), 115),
        (-32, (28, 4), (32, 8), -24),
        (-1280, (1088, 192), (1184, 288), -960),
        (-50, (46, 10), (46, 12), -45),
        (-80, (86, 24), (74, 18), -93),
        (-20, (21, 7), (20, 5), -21),
        (-400, (720, 40), (370, 90), -300),
    ),
)
def test_letters_that_a_font_lacks_have_the_size_that_windows_gives_them(size, own, other, drawn):
    """As a Windows run recorded it, whose font for them can't be kept here: the cells are in units of the page."""
    assert int(size * fallback_ratio(own, other) / 1024) == drawn
