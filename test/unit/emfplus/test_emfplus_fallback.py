"""Which face GDI+ takes for characters that a string's font lacks."""

from pathlib import Path

from pillow_wmf import FontCollection, FontFace
from pillow_wmf.emfplus.fallback import Fallback
from pillow_wmf.emfplus.sized_face import _fallback_factor
from pillow_wmf.numeric import float32
from pillow_wmf.objects import FontRequest

FONTS = Path(__file__).resolve().parents[2] / "fonts"

LATIN, HAN, ARMENIAN = 1, 34, 5


def faces(*names):
    return [FontFace.from_path(FONTS / name) for name in names]


def renamed(face, family):
    face.family = family
    return face


def test_scripts_of_east_asia_take_only_links():
    base, link, upright = faces("fallback.ttf", "fallback-link.ttf", "upright.ttf")
    named = renamed(FontFace.from_path(FONTS / "upright.ttf"), "Microsoft Sans Serif")
    fonts = FontCollection([base, link, named], fallbacks={base.family: (link.family,)})
    choice = Fallback(fonts, base, FontRequest(face_name=base.family))
    assert choice.face_for(0x3042, HAN) is link
    # The generic family has the ideograph, but GDI+ does not ask it.
    assert choice.face_for(0x4E00, HAN) is None
    assert choice.face_for(0x4E00, LATIN) is named


def test_a_script_takes_its_family_then_links():
    base, link = faces("fallback.ttf", "fallback-link.ttf")
    segoe = renamed(FontFace.from_path(FONTS / "upright.ttf"), "Segoe UI")
    fonts = FontCollection([base, link, segoe], fallbacks={base.family: (link.family,)})
    choice = Fallback(fonts, base, FontRequest(face_name=base.family))
    assert choice.face_for(0x4E00, ARMENIAN) is segoe
    assert choice.face_for(0x3042, ARMENIAN) is segoe
    assert choice.face_for(0xE000, ARMENIAN) is link


def test_the_default_family_and_its_links_come_last():
    base, link, upright = faces("fallback.ttf", "fallback-link.ttf", "upright.ttf")
    fonts = FontCollection(
        [base, link, upright], aliases={"MS Shell Dlg": link.family}, fallbacks={link.family: (upright.family,)}
    )
    choice = Fallback(fonts, base, FontRequest(face_name=base.family))
    assert choice.face_for(0x3042, HAN) is link and choice.face_for(0x4E00, HAN) is upright
    assert choice.face_for(0xE800, LATIN) is None


def test_fallback_fonts_are_enlarged_by_a_tenth_at_most():
    base, link, upright = faces("fallback.ttf", "fallback-link.ttf", "upright.ttf")
    assert _fallback_factor(base, upright) == 1.0
    assert abs(_fallback_factor(base, link) - 1000 / 940) < 1e-6
    assert _fallback_factor(link, base) == 1.0
    small = FontFace.from_path(FONTS / "fallback-link.ttf")
    small.design_metrics  # noqa: B018 - read before it changes
    small.design_metrics = type(small.design_metrics)(500, 100, 0, (0, 0), (0, 0), False)
    assert _fallback_factor(base, small) == float32(1.1)


def test_control_characters_have_blanks_or_signs():
    base, link = faces("fallback.ttf", "fallback-link.ttf")
    fallback = Fallback(FontCollection([base, link]), base, FontRequest(12, 0, 400))
    blank = fallback.face_for(1, LATIN)
    assert all(fallback.face_for(code, LATIN) is blank for code in (0, 7, 0x0C, 0x7F, 0x80, 0x95))
    assert [blank.design_advances[blank.cmap[code]] / blank.units_per_em for code in (1, 7, 0x80)] == [1, 0, 0]
    assert not fallback.replaces(blank) and fallback.replaces(link)
    # Windows has signs for the characters of code page 1252 but these.
    assert (
        fallback.spelled("\x93A\x94\x96\x9f \x80\x85\x8e\x95\x9e\x81")
        == "\u201cA\u201d\u2013\u0178 \x80\x85\x8e\x95\x9e\x81"
    )
    # A font that it links to has them at their own codes.
    signs = renamed(FontFace.from_path(FONTS / "fallback-link.ttf"), "Signs")
    signs.cmap = {0x93: 1}
    linked = Fallback(FontCollection([base, signs], fallbacks={base.family: ("Signs",)}), base, FontRequest(12, 0, 400))
    assert linked.spelled("\x93\x94") == "\x93\u201d"
    assert linked.face_for(0x93, LATIN) is signs
