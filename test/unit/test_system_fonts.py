"""Automatic font policy tested with controlled inventories, never host fonts."""

import gc
import os
import subprocess
import sys
import warnings
from contextlib import suppress
from dataclasses import replace
from pathlib import Path

import pytest
from fontTools.ttLib import TTCollection, TTFont

from pillow_wmf import (
    Font,
    FontCollection,
    FontSubstitution,
    Recorder,
    SystemFontCollection,
    render,
)
from pillow_wmf.font import FontFace
from pillow_wmf.font_requests import STOCK_FONTS, drawn_substitutions
from pillow_wmf.system_fonts import UNBUNDLED_LETTERS, FontFiles, Ranking, catalogue, font_files
from pillow_wmf.text import TEXT_CHARSETS, keeps_family
from pillow_wmf.text_encoding import decode_codepage
from pillow_wmf.wingdings import FALLBACK_FAMILY

SOURCE = Path(__file__).parents[1] / "fonts/layout.ttf"


@pytest.fixture(autouse=True)
def fresh_discovery_cache():
    SystemFontCollection.clear_cache()
    yield
    SystemFontCollection.clear_cache()


def test_host_catalogue_is_shared_but_render_state_is_not(monkeypatch, installed):
    from pillow_wmf import system_fonts

    path = installed("Liberation Sans")
    discoveries = []
    scans = []
    original = system_fonts._file_faces

    def discover():
        discoveries.append(True)
        return FontFiles([path])

    def scan(path):
        scans.append(path)
        return original(path)

    monkeypatch.setattr(system_fonts, "font_files", discover)
    monkeypatch.setattr(system_fonts, "_file_faces", scan)
    first, second = SystemFontCollection(), SystemFontCollection()
    assert first.inventory is second.inventory
    assert len(discoveries) == len(scans) == 1
    first_face = first.resolve(None)
    assert first.substitutions and not second.substitutions
    assert second.resolve(None) is not first_face
    assert first._loaded is not second._loaded
    # The parsed face is shared, its realized sizes are not.
    (entry,) = first.inventory
    first_loaded, second_loaded = first._load(entry), second._load(entry)
    assert first_loaded is not second_loaded and first_loaded.data is second_loaded.data
    assert first_loaded._sizes is not second_loaded._sizes


def test_explicit_inventory_refresh_sees_replaced_files(installed):
    path = installed("Original")
    first = SystemFontCollection(paths=[path])
    assert first.inventory[0].family == "Original"
    assert SystemFontCollection(paths=[str(path), path]).inventory is first.inventory
    with TTFont(path) as font:
        for record in font["name"].names:
            if record.nameID in (1, 16):
                record.string = "Replacement".encode(record.getEncoding())
        font.save(path)
    SystemFontCollection.clear_cache()
    assert SystemFontCollection(paths=[path]).inventory[0].family == "Replacement"
    assert first.inventory[0].family == "Original"


def test_a_new_collection_notices_a_replaced_file(monkeypatch, installed):
    path = installed("Original")
    monkeypatch.setattr("pillow_wmf.system_fonts.font_files", lambda: FontFiles([path]))
    first = SystemFontCollection()
    (entry,) = first.inventory
    assert entry.family == "Original" and 65 in entry.coverage
    assert SystemFontCollection().inventory is first.inventory
    with TTFont(path) as font:
        for record in font["name"].names:
            if record.nameID in (1, 16):
                record.string = "Another Family".encode(record.getEncoding())
        for table in font["cmap"].tables:
            table.cmap = {66: "B"}
        font.save(path)
    (entry,) = SystemFontCollection().inventory
    assert entry.family == "Another Family" and set(entry.coverage) == {66}
    assert first.inventory[0].family == "Original" and 65 in first.inventory[0].coverage
    path.unlink()
    assert not SystemFontCollection().inventory


def test_host_refresh_rediscovers_added_and_removed_files(monkeypatch, installed):
    paths = [installed("First")]
    monkeypatch.setattr("pillow_wmf.system_fonts.font_files", lambda: FontFiles(paths))
    old = SystemFontCollection()
    assert old.inventory[0].family == "First"
    paths[:] = [installed("Second")]
    SystemFontCollection.clear_cache()
    assert SystemFontCollection().inventory[0].family == "Second"
    assert old.inventory[0].family == "First"


@pytest.mark.parametrize(
    "platform,expected",
    [
        ("win32", ["/windows/Fonts", "/local/Microsoft/Windows/Fonts"]),
        ("darwin", ["/System/Library/Fonts", "/Library/Fonts", "/user/Library/Fonts"]),
        ("linux", ["/usr/share/fonts", "/usr/local/share/fonts", "/user/.fonts", "/xdg/fonts"]),
    ],
)
def test_directory_discovery_without_fontconfig(monkeypatch, registered_fonts, platform, expected):
    from pillow_wmf import system_fonts

    asked, visited = [], []

    def absent(command, **kwargs):
        asked.append(command[0])
        raise FileNotFoundError("fc-list")

    def scan(root):
        visited.append(root.as_posix())
        yield "/fonts", ["sub.ttf"], ["a.TTF", "license.txt", "b.ttc"]
        yield "/fonts/sub.ttf", [], ["c.otf", "d.otc", "e.dfont", "f.FON"]

    monkeypatch.setattr(system_fonts.subprocess, "run", absent)
    monkeypatch.setattr(system_fonts.sys, "platform", platform)
    monkeypatch.setattr(Path, "home", lambda: Path("/user"))
    monkeypatch.setattr(system_fonts.os, "walk", scan)
    monkeypatch.setenv("WINDIR", "/windows")
    monkeypatch.setenv("LOCALAPPDATA", "/local")
    monkeypatch.setenv("XDG_DATA_HOME", "/xdg")
    found = "a.TTF", "b.ttc", "sub.ttf/c.otf", "sub.ttf/d.otc", "sub.ttf/f.FON"
    assert font_files().paths == tuple(Path("/fonts") / name for name in found)
    assert visited == expected
    # Another program's Fontconfig may know that program's fonts alone.
    assert asked == (["fc-list"] if platform == "linux" else [])
    # A user without a home folder has the shared fonts. Only the desktop's own variable replaces one.
    visited.clear()
    monkeypatch.setattr(Path, "home", no_home)
    assert len(font_files().paths) == 5
    assert visited == [root for root in expected if not root.startswith("/user")]
    visited.clear()
    monkeypatch.delenv("XDG_DATA_HOME")
    font_files()
    assert visited == [root for root in expected if not root.startswith(("/user", "/xdg"))]


def no_home():
    raise RuntimeError("Could not determine home directory.")


def test_a_picture_is_drawn_without_a_home_folder_or_fontconfig(monkeypatch):
    def absent(*args, **kwargs):
        raise FileNotFoundError("fc-list")

    monkeypatch.setattr("pillow_wmf.system_fonts.subprocess.run", absent)
    monkeypatch.setattr(Path, "home", no_home)
    monkeypatch.setattr("pillow_wmf.system_fonts.os.walk", lambda root: iter(()))
    recorder = Recorder()
    recorder.text_out(4, 4, b"AB")
    image = render(recorder.to_bytes(), (64, 32), fonts=SystemFontCollection())
    assert image.getextrema() != ((255, 255),) * 3


@pytest.mark.parametrize(
    "error", [subprocess.TimeoutExpired("fc-list", 10), subprocess.CalledProcessError(1, "fc-list")]
)
def test_fontconfig_failure_uses_directory_scan(monkeypatch, error):
    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr("pillow_wmf.system_fonts.subprocess.run", fail)
    monkeypatch.setattr("pillow_wmf.system_fonts.os.walk", lambda root: iter([("/", [], ["fallback.ttf"])]))
    assert font_files().paths == (Path("/fallback.ttf"),)


@pytest.fixture
def installed(tmp_path):
    def make(family, *, weight=400, italic=False, keep=None, source=SOURCE):
        path = tmp_path / f"{family}-{weight}-{italic}.ttf"
        with TTFont(source) as font:
            for record in font["name"].names:
                if record.nameID in (1, 16):
                    record.string = family.encode(record.getEncoding())
            font["OS/2"].usWeightClass = weight
            font["OS/2"].fsSelection = 0x20 * (weight >= 700) | (1 if italic else 0)
            if keep is not None:
                for table in font["cmap"].tables:
                    table.cmap = {c: g for c, g in table.cmap.items() if c in keep}
            font.save(path)
        return path

    return make


def request(name="Arial", **kwargs):
    return Font(face_name=name.encode(), height=-16, **kwargs)


def test_discovery_is_lazy_and_explicit_collection_never_discovers(monkeypatch, face):
    def forbidden():
        raise AssertionError("host discovery")

    monkeypatch.setattr("pillow_wmf.system_fonts.font_files", forbidden)
    SystemFontCollection()
    fonts = FontCollection([face])
    assert fonts.resolve(request(face.family)) is face


def test_requested_family_and_style_win_over_substitutes(installed):
    paths = [installed("Liberation Sans"), installed("Arial"), installed("Arial", weight=700, italic=True)]
    fonts = SystemFontCollection(paths=paths)
    face = fonts.resolve(request(weight=700, italic=1))
    assert (face.family, face.weight, face.italic) == ("Arial", 700, True)
    assert not fonts.substitutions


def test_family_substitution_and_default_are_reported_once(installed):
    fonts = SystemFontCollection(paths=[installed("Liberation Sans")])
    assert fonts.resolve(None).family == "Liberation Sans"
    assert fonts.resolve(request()).family == "Liberation Sans"
    assert fonts.resolve(None).family == "Liberation Sans"
    assert [(item.requested, item.reason) for item in fonts.substitutions] == [
        ("System", "family"),
        ("Arial", "family"),
    ]


@pytest.mark.parametrize("family,target", [("Times New Roman", "Liberation Serif"), ("Courier New", "Liberation Mono")])
def test_familiar_families_choose_matching_substitutes(installed, family, target):
    fonts = SystemFontCollection(paths=[installed("Liberation Sans"), installed(target)])
    assert fonts.resolve(request(family)).family == target


STOCK_FACES = {
    "System": "Liberation Sans",
    "MS Sans Serif": "Microsoft Sans Serif",
    "MS Shell Dlg": "Microsoft Sans Serif",
    "Courier": "Liberation Mono",
    "Terminal": "Liberation Mono",
    "Fixedsys": "Liberation Mono",
}


@pytest.mark.parametrize("stock", [10, 11, 12, 13, 14, 16, 17])
@pytest.mark.parametrize("precision", [0, 7])
@pytest.mark.parametrize("hints", [True, False])
@pytest.mark.parametrize("dialog", [True, False])
def test_stock_faces_choose_matching_substitutes(installed, stock, precision, hints, dialog):
    """The stock fonts' faces, as GDI and GDI+ ask for them or named alone, are drawn with the nearest kind and
    reported. Without Microsoft Sans Serif the dialogs' faces take a sans serif one."""
    families = ["DejaVu Sans", "Liberation Sans", "Liberation Mono", "Courier New"]
    fonts = SystemFontCollection(paths=[installed(family) for family in families + ["Microsoft Sans Serif"] * dialog])
    font = STOCK_FONTS[stock]
    name = font.face_name
    font = replace(font, out_precision=precision) if hints else request(name, out_precision=precision)
    target = STOCK_FACES[name] if dialog or STOCK_FACES[name] in families else "Liberation Sans"
    assert fonts.resolve(font).family == target
    assert fonts.substitutions == [FontSubstitution(name, target, "family")]


def test_pitch_family_guides_unknown_names(installed):
    fonts = SystemFontCollection(paths=[installed("Liberation Sans"), installed("Liberation Mono")])
    assert fonts.resolve(request("Unavailable", pitch_and_family=1)).family == "Liberation Mono"


def test_variable_pitch_overrides_the_modern_family(installed):
    fonts = SystemFontCollection(paths=[installed("Liberation Sans"), installed("Liberation Mono")])
    assert fonts.resolve(request("Unavailable", pitch_and_family=0x32)).family == "Liberation Sans"
    assert fonts.resolve(request("Unavailable", pitch_and_family=0x30)).family == "Liberation Mono"


def test_face_without_letters_stands_in_for_no_other_family(installed):
    fonts = SystemFontCollection(paths=[installed("Icons", keep={66}), installed("Letters")])
    serif = request("Unavailable", pitch_and_family=0x12)
    assert fonts.resolve(serif).family == "Letters"
    assert fonts.resolve(request("Icons")).family == "Icons"
    icons = SystemFontCollection(paths=[installed("Icons", keep={66})])
    assert icons.resolve(serif).family == "Liberation Sans"


def test_a_ranking_sorts_a_level_when_it_is_reached():
    seen = []
    ranking = Ranking(((3, 1), (), iter((9, 7, 8))), lambda value: seen.append(value) or value)
    assert next(iter(ranking)) == 1 and seen == [3, 1]
    assert [*ranking] == [*ranking] == [1, 3, 7, 8, 9]
    assert seen == [3, 1, 9, 7, 8]


def installed_families(installed, *families):
    return SystemFontCollection(paths=[installed(family) for family in families])


@pytest.mark.parametrize("name", ["Arial", "Helvetica", "Calibri", "System", "MS Sans Serif", "MS Shell Dlg"])
def test_the_bundled_sans_comes_before_unrelated_families(installed, name):
    fonts = installed_families(installed, "C059", "DejaVu Sans", "Zeta")
    face = fonts.resolve(request(name))
    assert face.data == FontFace.bundled_sans().data
    assert fonts.substitutions == [FontSubstitution(name, "Liberation Sans", "bundled font")]


def test_names_with_an_at_sign_find_vertical_faces(installed):
    source = SOURCE.with_name("vertical.ttf")
    fonts = SystemFontCollection(paths=[installed("Batang", source=source), installed("Arimo", source=source)])
    for name, family in ("@Batang", "@Batang"), ("@batang", "@Batang"), ("Batang", "Batang"), ("@Helvetica", "@Arimo"):
        assert fonts.resolve(request(name)).family == family
    assert fonts.substitutions == [FontSubstitution("@Helvetica", "@Arimo", "family")]


def test_a_font_without_a_vertical_face_has_no_name_with_an_at_sign(installed):
    fonts = installed_families(installed, "Georgia")
    face = fonts.resolve(request("@Georgia"))
    assert face.turned is None
    assert fonts.substitutions == [FontSubstitution("@Georgia", face.family, "bundled font")]


@pytest.mark.parametrize("nearer", ["Liberation Sans", "Arial", "Arimo"])
@pytest.mark.parametrize("name", ["Helvetica", "Calibri", "MS Shell Dlg"])
def test_installed_faces_like_arial_come_before_the_bundled_sans(installed, nearer, name):
    fonts = installed_families(installed, "C059", "DejaVu Sans", "Nimbus Sans", nearer)
    assert fonts.resolve(request(name)).family == nearer
    assert fonts.substitutions == [FontSubstitution(name, nearer, "family")]


def test_an_installed_family_is_drawn_whatever_is_bundled(installed):
    fonts = installed_families(installed, "Calibri")
    assert fonts.resolve(request("Calibri", weight=700)).family == "Calibri"


@pytest.mark.parametrize(
    "name,hint,target",
    [
        ("Times New Roman", 0, "Nimbus Roman"),
        ("Times", 0x12, "Nimbus Roman"),
        ("Courier New", 0, "Nimbus Mono PS"),
        ("Courier", 0x31, "Nimbus Mono PS"),
        ("Helvetica", 0x22, "Nimbus Sans"),
        ("Georgia", 0x12, "DejaVu Serif"),
    ],
)
def test_nimbus_families_stand_in_for_the_families_they_match(installed, name, hint, target):
    fonts = installed_families(
        installed, "C059", "DejaVu Sans", "DejaVu Serif", "Nimbus Mono PS", "Nimbus Roman", "Nimbus Sans"
    )
    assert fonts.resolve(request(name, pitch_and_family=hint)).family == target


@pytest.mark.parametrize("hint", [0x12, 0x31])
def test_the_bundled_sans_replaces_no_installed_face_for_serif_or_fixed_pitch_text(installed, hint):
    fonts = installed_families(installed, "C059")
    assert fonts.resolve(request("Unavailable", pitch_and_family=hint)).family == "C059"


@pytest.mark.parametrize("italic", [0, 1])
@pytest.mark.parametrize("weight,target", [(400, "Liberation Sans"), (700, "Nimbus Sans"), (900, "Nimbus Sans")])
def test_bold_arial_prefers_a_real_bold_of_its_widths(installed, weight, italic, target):
    regular, bold, other = (
        installed("Nimbus Sans"),
        installed("Nimbus Sans", weight=700),
        installed("DejaVu Sans", weight=700),
    )
    fonts = SystemFontCollection(paths=[regular, bold, other])
    assert fonts.resolve(request(weight=weight, italic=italic)).family == target
    # A bold that has to be simulated is no better than the bundled one's.
    assert SystemFontCollection(paths=[regular, other]).resolve(request(weight=weight)).family == "Liberation Sans"


def test_characters_the_bundled_sans_lacks_are_drawn_with_an_installed_face(installed):
    fonts = SystemFontCollection(paths=[SOURCE.with_name("cp932.ttf"), installed("C059")])
    assert not FontFace.bundled_sans().cmap.get(0x4E00)
    face = fonts.resolve(request())
    assert face.data == FontFace.bundled_sans().data
    run = fonts.layout_font(request(), face, (1, 1), characters="A\u4e00")
    assert [bool(each.cmap.get(0x4E00)) for each in run.fallbacks] == [True]
    (japanese,) = {entry.family for entry in fonts.inventory} - {"C059"}
    assert fonts.substitutions == [
        FontSubstitution("Arial", "Liberation Sans", "bundled font"),
        FontSubstitution("Arial", japanese, "glyph coverage"),
    ]


def test_a_face_for_the_charset_comes_before_the_bundled_sans_that_lacks_it(installed):
    """Text in an East Asian charset keeps an installed face for it; one without it is still no match for Arial."""
    japanese = installed("Mincho", source=SOURCE.with_name("cp932.ttf"))
    others = [installed("C059"), installed("Nimbus Sans", weight=700)]
    fonts = SystemFontCollection(paths=[japanese, *others])
    for weight in (400, 700):
        assert fonts.resolve(request("Unavailable", charset=128, weight=weight)).family == "Mincho"
        assert fonts.resolve(request("Unavailable", charset=129, weight=weight)).family == "Liberation Sans"
    assert fonts.resolve(request("Unavailable", charset=0)).family == "Liberation Sans"
    assert SystemFontCollection(paths=others).resolve(request(charset=128)).family == "Liberation Sans"


def test_the_bundled_sans_has_letters_for_every_other_code_page():
    cmap = FontFace.bundled_sans().cmap
    assert not any(cmap.get(letter) for letter in UNBUNDLED_LETTERS.values())
    for page in {page for page, _ in TEXT_CHARSETS.values()} - set(UNBUNDLED_LETTERS):
        assert cmap.get(ord(decode_codepage(b"\xe0", page).text)), page


def test_a_symbol_request_still_takes_a_symbol_face(installed):
    fonts = installed_families(installed, "C059", "Nimbus Sans")
    for family, target in (("Wingdings", FALLBACK_FAMILY), ("Symbol", "Symbol"), ("Unavailable", FALLBACK_FAMILY)):
        assert fonts.resolve(request(family, charset=2)).family == target


@pytest.mark.parametrize("clone,other", [("Nimbus Roman", "DejaVu Serif"), ("Nimbus Sans", "DejaVu Sans")])
def test_beside_a_nearer_face_the_clones_do_not_lend_their_symbols_first(installed, clone, other):
    """Where Liberation is installed, a character it lacks comes from the face it came from before."""
    name = "Times" if clone == "Nimbus Roman" else "Helvetica"
    nearer = "Liberation Serif" if clone == "Nimbus Roman" else "Liberation Sans"
    fonts = SystemFontCollection(paths=[installed(nearer, keep={65}), installed(clone), installed(other)])
    fonts.layout_font(request(name), fonts.resolve(request(name)), (1, 1), characters="AB")
    assert fonts.substitutions == [
        FontSubstitution(name, nearer, "family"),
        FontSubstitution(name, other, "glyph coverage"),
    ]


@pytest.mark.parametrize(
    "hint,target", [(0, "Original"), (0x22, "Original"), (16, "Liberation Serif"), (49, "Liberation Mono")]
)
def test_unknown_charset_keeps_an_installed_family_its_hints_do_not_contradict(installed, hint, target):
    paths = [installed(name) for name in ("Original", "Liberation Sans", "Liberation Serif", "Liberation Mono")]
    fonts = SystemFontCollection(paths=paths)
    selected = fonts.resolve(request("Original", charset=160, pitch_and_family=hint))
    assert selected.family == target
    assert fonts.substitutions[-1].requested == "Original"
    assert fonts.substitutions[-1].reason == "charset 160 fallback to ANSI"


def test_oem_wingdings_request_selects_ordinary_text_font(installed):
    fonts = SystemFontCollection(paths=[installed("Liberation Sans")])
    req = request("Wingdings", charset=255)
    selected = fonts.resolve(req)
    assert selected.family == "Liberation Sans"
    assert fonts.decode(req, selected, b"\x80") == "Ç"
    assert fonts.substitutions[-1].reason == "charset 255 fallback to OEM"


@pytest.mark.parametrize("family", ("Wingdings", "Webdings"))
def test_symbol_family_in_a_text_charset_draws_text_in_the_default_face(installed, family):
    fonts = SystemFontCollection(paths=[installed("Liberation Sans"), installed("Liberation Serif")])
    for charset, hint, target, text in ((0, 0, "Liberation Sans", "\u20ac"), (204, 0x12, "Liberation Serif", "\u0402")):
        req = request(family, charset=charset, pitch_and_family=hint)
        selected = fonts.resolve(req)
        assert selected.family == target
        assert fonts.decode(req, selected, b"\x80") == text
    assert {s.reason for s in fonts.substitutions} >= {
        "charset 0 fallback to ANSI",
        "charset 204 fallback to code page 1251",
    }


def test_symbol_charset_on_a_text_face_draws_the_symbol_face_its_hints_name(installed):
    fonts = SystemFontCollection(paths=[installed("Arial")])
    for hint, family in ((0x22, FALLBACK_FAMILY), (0x12, "Symbol")):
        req = request("Arial", charset=2, pitch_and_family=hint)
        selected = fonts.resolve(req)
        assert selected.family == family
        assert len(fonts.decode(req, selected, bytes(range(256)))) == 256


def test_default_charset_decodes_in_an_installed_face_s_own_charset():
    fonts = SystemFontCollection(paths=[SOURCE.with_name("charsets.ttf")])
    req = request("Pillow WMF Charsets", charset=1)
    assert fonts.decode(req, fonts.resolve(req), b"\xdf") == "\u03af"
    # A substitute's coverage says nothing about the missing face's text.
    req = request("Unavailable", charset=1)
    assert fonts.decode(req, fonts.resolve(req), b"\xdf") == "\xdf"


def test_ansi_request_skips_custom_symbol_face_but_default_selects_it(installed):
    fonts = SystemFontCollection(paths=[SOURCE.with_name("symbols.ttf"), installed("Liberation Sans")])
    req = request("Pillow WMF Symbols", charset=0)
    selected = fonts.resolve(req)
    assert selected.family == "Liberation Sans"
    assert fonts.decode(req, selected, b"AB\x80") == "AB\u20ac"
    for charset in (1, 2):
        selected = fonts.resolve(replace(req, charset=charset))
        assert selected.family == "Pillow WMF Symbols" and selected.symbol


def test_coverage_fallback_preserves_primary_and_reports_holes(installed):
    fonts = SystemFontCollection(paths=[installed("Arial", keep={65}), installed("Other", keep={66})])
    req = request()
    face = fonts.resolve(req)
    run = fonts.layout_font(req, face, (1, 1), characters="ABZ")
    assert len(run.fallbacks) == 1
    assert run.primary.cmap.get(65)
    assert run.fallbacks[0].cmap.get(66)
    reported = list(fonts.substitutions)
    assert {s.reason for s in reported} == {"glyph coverage", "missing glyph"}
    # Text that finds the other face itself, as Uniscribe's and GDI+'s does, reports it as the same.
    fonts.report_fallback(req, fonts.covering_face(req, 66))
    assert fonts.substitutions == reported


def test_a_character_for_private_use_has_no_covering_face(installed):
    fonts = SystemFontCollection(paths=[installed("Arial", keep={65}), SOURCE.with_name("symbols.ttf")])
    assert fonts.covering_face(request("Other"), 65).family == "Arial"
    icons = installed("Icons", keep={66})
    with TTFont(icons) as font:
        for table in font["cmap"].tables:
            table.cmap |= dict.fromkeys((0xE000, 0xF090, 0xF8FF), table.cmap[66])
        font.save(icons)
    fonts = SystemFontCollection(paths=[icons])
    assert fonts.covering_face(request(), 66).family == "Icons"
    assert not any(fonts.covering_face(request(), code) for code in (0xE000, 0xF090, 0xF8FF))
    # The font itself still draws its own, as a symbol font does.
    fonts.layout_font(request("Icons"), fonts.resolve(request("Icons")), (1, 1), characters="\uf090")
    symbols = SystemFontCollection(paths=[SOURCE.with_name("symbols.ttf")])
    named = request("Pillow WMF Symbols", charset=2)
    face = symbols.resolve(named)
    text = symbols.decode(named, face, b"A")
    assert text == "\uf041"
    run = symbols.layout_font(named, face, (1, 1), characters=text)
    assert run.primary.cmap.get(0xF041) and not run.fallbacks
    assert not fonts.substitutions and not symbols.substitutions


def test_control_characters_come_from_no_font_but_that_of_windows(installed):
    others = installed("Symbols", keep={66})
    with TTFont(others) as font:
        for table in font["cmap"].tables:
            table.cmap |= dict.fromkeys((1, 7, 12, 0x7F, 0x81), table.cmap[66])
        font.save(others)
    fonts = SystemFontCollection(paths=[others, installed("Microsoft Sans Serif", keep={65})])
    face = fonts.resolve(request("Microsoft Sans Serif"))
    controls = "\x01\x07\f\x7f\x81"
    assert not fonts.fallback_faces(request(), face, controls)
    named = installed("MS UI Gothic", keep={66})
    with TTFont(named) as font:
        for table in font["cmap"].tables:
            table.cmap |= {7: table.cmap[66]}
        font.save(named)
    fonts = SystemFontCollection(paths=[named, others, installed("Microsoft Sans Serif", keep={65})])
    assert [one.family for one in fonts.fallback_faces(request(), face, controls)] == ["MS UI Gothic"]
    # Any other font takes none from there by itself.
    assert not fonts.fallback_faces(request(), fonts.resolve(request("MS UI Gothic")), controls)


def test_substitution_does_not_change_byte_encoding(installed):
    fonts = SystemFontCollection(paths=[installed("Arial", keep={65})])
    req = request(charset=204)
    face = fonts.resolve(req)
    assert fonts.decode(req, face, b"\xc0") == "А"
    assert fonts.decode(replace(req, charset=128), face, b"\x83\xa1") == "\u0393"
    assert fonts.decode(replace(req, charset=160), face, b"\xe9") == "é"
    assert fonts.substitutions[-1].reason == "charset 160 fallback to ANSI"


def test_wingdings_and_missing_symbol_families_work_without_system_fonts():
    fonts = SystemFontCollection(paths=[])
    req = request("Wingdings", charset=2)
    face = fonts.resolve(req)
    assert fonts.decode(req, face, b"!") != "!"
    assert fonts.substitutions[0].reason == "symbol mapping"
    for family in ("Webdings", "Wingdings 2"):
        assert fonts.resolve(request(family, charset=2)) is face
        assert fonts.substitutions[-1].reason == "symbol charset fallback"


@pytest.mark.parametrize("weight", (100, 300, 400, 500, 600, 700, 800, 900, 1000))
@pytest.mark.parametrize("family", ("Wingdings", "Symbol", "Marlett"))
def test_bundled_symbol_selection_accepts_nonstandard_weights(weight, family):
    fonts = SystemFontCollection(paths=[])
    req = request(family, charset=2, weight=weight, italic=1)
    face = fonts.resolve(req)
    assert face.weight == 400
    assert req.weight == weight
    decoded = fonts.decode(req, face, b"!")
    assert fonts.layout_font(req, face, (1, 1), characters=decoded).shape(decoded, 10000)


@pytest.mark.parametrize("hint", (0, 16, 32, 48, 64, 80))
@pytest.mark.parametrize("pitch", (0, 1, 2))
def test_native_missing_symbol_pitch_and_family_selection(installed, hint, pitch):
    fonts = SystemFontCollection(paths=[installed("Webdings", source=SOURCE.with_name("symbols.ttf"))])
    req = request("Unavailable", charset=2, pitch_and_family=hint | pitch)
    expected = {
        0: ("Pillow WMF Wingdings Fallback", "Webdings", "Pillow WMF Wingdings Fallback"),
        16: ("Symbol", "Webdings", "Symbol"),
    }.get(hint, ("Pillow WMF Wingdings Fallback",) * 3)[pitch]
    assert fonts.resolve(req).family == expected
    assert fonts.substitutions[-1].reason == "symbol charset fallback"


@pytest.mark.parametrize(
    "hint,target", [(0, FALLBACK_FAMILY), (1, FALLBACK_FAMILY), (0x11, "Symbol"), (0x12, "Symbol")]
)
@pytest.mark.parametrize("charset", (1, 2, 254))
def test_missing_webdings_draws_its_codes_in_a_bundled_symbol_face(hint, target, charset):
    fonts = SystemFontCollection(paths=[])
    req = request("Webdings", charset=charset, pitch_and_family=hint)
    face = fonts.resolve(req)
    assert face.family == target and fonts.symbolic(face)
    assert fonts.substitutions[-1] == FontSubstitution("Webdings", target, "symbol charset fallback")
    assert fonts.decode(req, face, b"a") == fonts.symbol_text(face, "a")
    if charset == 2:
        assert fonts.resolve(replace(req, face_name=b"Unavailable")) is face


def test_bad_font_inventory_entry_is_ignored(installed, tmp_path):
    broken = tmp_path / "broken.ttf"
    broken.write_bytes(b"not a font")
    fonts = SystemFontCollection(paths=[broken, installed("Arial")])
    assert fonts.resolve(request()).family == "Arial"


def test_files_that_are_no_outline_fonts_are_closed(installed, tmp_path):
    type1, cut, replaced = tmp_path / "type1.pfb", tmp_path / "cut.ttf", installed("Arial")
    type1.write_bytes(b"\x80\x01\x20\0\0\0%!PS-AdobeFont-1.0: Type1 001.000\n")
    cut.write_bytes(replaced.read_bytes()[:40])
    with warnings.catch_warnings(record=True, action="always") as caught:
        (face,) = catalogue([type1, cut, replaced])
        replaced.write_bytes(type1.read_bytes())
        assert not face.usable
        gc.collect()
    names = [str(path) for path in (type1, cut, replaced)]
    assert not [warning for warning in caught if any(name in str(warning.message) for name in names)]


@pytest.mark.parametrize("suffix", [".ttc", ".otc"])
def test_collection_face_indices_are_preserved(installed, tmp_path, suffix):
    paths = [installed("First"), installed("Second")]
    collection = TTCollection()
    collection.fonts = [TTFont(path) for path in paths]
    path = tmp_path / f"faces{suffix}"
    try:
        collection.save(path)
    finally:
        collection.close()
    fonts = SystemFontCollection(paths=[path])
    second = fonts.resolve(request("Second"))
    assert second.index == 1
    # Both hold the same bytes of the file, until it is replaced.
    assert second.file is fonts.resolve(request("First")).file
    data = path.read_bytes()
    path.write_bytes(data + bytes(4))
    assert SystemFontCollection(paths=[path]).resolve(request("First")).file == data + bytes(4)


def test_variable_face_is_selected(installed):
    from fontTools.ttLib import newTable

    path = installed("Arial")
    with TTFont(path) as font:
        font["fvar"] = newTable("fvar")
        font.save(path)
    fonts = SystemFontCollection(paths=[path, installed("Liberation Sans")])
    assert fonts.resolve(request()).family == "Arial"


def test_substituted_face_draws_glyph_indices(installed):
    fonts = SystemFontCollection(paths=[installed("Liberation Sans")])
    for req in (request(weight=700), request("Missing")):
        face = fonts.resolve(req)
        assert face.family == "Liberation Sans"
        assert fonts.layout_font(req, face, (1, 1)) is not None


def test_render_exposes_the_substitutions_of_each_picture(installed):
    recorder = Recorder()
    recorder.text_out(4, 20, b"AB")
    fonts = SystemFontCollection(paths=[installed("Liberation Sans")])
    image = render(recorder.to_bytes(), (64, 32), fonts=fonts)
    assert image.info["wmf_font_substitutions"] == tuple(fonts.substitutions)
    assert any(color != (255, 255, 255) for color in image.get_flattened_data())
    supplied = FontCollection()
    for _ in range(2):
        # A collection drawing several pictures lists each one's own.
        image = render(recorder.to_bytes(), (64, 32), fonts=supplied)
        assert image.info["wmf_font_substitutions"] == (FontSubstitution("System", "Liberation Sans", "bundled font"),)
    assert render(Recorder().to_bytes(), (64, 32), fonts=supplied).info["wmf_font_substitutions"] == ()


def test_fontconfig_inventory_is_deduplicated(monkeypatch):
    from subprocess import CompletedProcess

    monkeypatch.setattr(
        "pillow_wmf.system_fonts.subprocess.run",
        lambda *a, **k: CompletedProcess(
            a, 0, b"/b.ttf\x1fFalse\x1fB\x1e/a.ttf\x1fFalse\x1fA\x1e/b.ttf\x1fFalse\x1fC\x1e"
        ),
    )
    assert font_files().paths == (Path("/a.ttf"), Path("/b.ttf"))


@pytest.fixture
def listed(monkeypatch):
    """Has Fontconfig list files with their families, and gives the names of those that are read after that."""
    from subprocess import CompletedProcess

    from pillow_wmf import system_fonts

    def make(*rows):
        listing = "".join("\x1f".join((str(path), *said)) + "\x1e" for path, *said in rows)
        read, original = [], system_fonts._file_faces
        monkeypatch.setattr(system_fonts, "_file_faces", lambda path: read.append(path.stem) or original(path))
        monkeypatch.setattr(
            system_fonts.subprocess, "run", lambda *a, **k: CompletedProcess(a, 0, listing.encode(), b"")
        )
        return read

    return make


def test_a_host_reads_only_the_files_with_a_family_that_is_asked_for(installed, listed):
    names = "Liberation Sans", "Arial", "Other", "Third"
    paths = {name: installed(name, keep=None if name == "Third" else {65}) for name in names}
    read = listed(*((path, "False", name) for name, path in paths.items()))
    fonts = SystemFontCollection()
    assert fonts.resolve(request("Other")).family == "Other"
    assert fonts.resolve(request("Symbol", charset=2)).family == "Symbol"
    face = fonts.resolve(request())
    # These are what it asked for and the usual stand-ins for that.
    assert face.family == "Arial" and {name.partition("-")[0] for name in read} == {"Other", "Arial", "Liberation Sans"}
    # The rest has the letters that none of these does.
    (found,) = fonts.fallback_faces(request(), face, "B")
    assert found.family == "Third" and len(read) == 4
    assert SystemFontCollection().inventory == fonts.inventory and len(read) == 4


@pytest.mark.parametrize("said", [("False", "Li beration  sans"), ("True", "Liberation"), ("False",), ("",)])
def test_a_family_that_fontconfig_calls_otherwise_is_found(installed, listed, said):
    listed((installed("Liberation Sans"), *said), (installed("Other"), "False", "Other"))
    fonts = SystemFontCollection()
    assert fonts.resolve(request("Liberation Sans")).family == "Liberation Sans"
    assert not fonts.substitutions and "inventory" not in vars(fonts)


@pytest.fixture
def windows_folders(monkeypatch, tmp_path, registered_fonts):
    """The two font folders of a Windows user, both absent."""
    monkeypatch.setattr("pillow_wmf.system_fonts.sys.platform", "win32")
    monkeypatch.setenv("WINDIR", str(tmp_path / "Windows"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Größe 漢字"))
    SystemFontCollection.clear_cache()
    yield tmp_path / "Windows/Fonts", tmp_path / "Größe 漢字/Microsoft/Windows/Fonts"
    SystemFontCollection.clear_cache()


def test_fonts_are_found_past_files_that_are_none(windows_folders, installed):
    shared, own = windows_folders
    assert not SystemFontCollection().inventory
    own.mkdir(parents=True)
    installed("Own").rename(own / "Été 漢字.TTF")
    SystemFontCollection.clear_cache()
    assert [entry.family for entry in SystemFontCollection().inventory] == ["Own"]
    (shared / "folder.ttf").mkdir(parents=True)
    installed("Deep").rename(shared / "folder.ttf/deep.Ttf")
    whole = installed("Whole").read_bytes()
    odd = {"empty.ttf": b"", "cut.ttf": whole[:300], "cut.ttc": b"ttcf\0\1", "junk.fon": b"MZ junk", "mac.dfont": whole}
    for name, data in odd.items():
        (shared / name).write_bytes(data)
    locked = shared / "locked.ttf"
    locked.write_bytes(whole)
    locked.chmod(0)
    with suppress(OSError):  # Windows lets few users make links.
        (shared / "gone.ttf").symlink_to(shared / "absent.ttf")
    SystemFontCollection.clear_cache()
    families = {entry.family for entry in SystemFontCollection().inventory}
    # The mode of a file stops neither Windows nor a superuser.
    assert families - {"Whole"} == {"Own", "Deep"}
    assert ("Whole" in families) == os.access(locked, os.R_OK)


def test_fonts_that_only_the_registry_of_windows_knows(windows_folders, registered_fonts):
    registered_fonts["machine"] += [
        "arial.ttf",
        r"C:\Größe\漢字.TTF",
        b"C:\\bytes.ttf",
        3,
        None,
        r"C:relative.ttf",
        r"\\server\share\far.ttf",
        r"\\?\C:\long.ttf",
        r"Z:\mapped.ttf",
        r"X:\unplugged.ttf",
        r"C:\type1.pfm",
        "",
    ]
    registered_fonts["user"] += ["C:/Users/me/own.otf"]
    assert font_files()._files == (r"C:\Größe\漢字.TTF", "C:/Users/me/own.otf")
    registered_fonts["machine"] = None
    assert font_files()._files == ("C:/Users/me/own.otf",)
    registered_fonts["user"] = None
    assert not font_files()._files


def test_a_registered_font_that_is_gone_stops_no_other(windows_folders, registered_fonts, installed):
    shared, _ = windows_folders
    shared.mkdir(parents=True)
    installed("Here").rename(shared / "here.ttf")
    registered_fonts["user"] += [r"C:\gone.ttf"]
    assert [entry.family for entry in SystemFontCollection().inventory] == ["Here"]


@pytest.mark.parametrize("family", [".LastResort", "Last Resort", "Last Resort High-Efficiency"])
def test_a_font_of_boxes_hides_no_other(installed, family):
    boxes, real = installed(family), installed("Zeta")
    fonts = SystemFontCollection(paths=[boxes, real])
    assert [entry.family for entry in fonts.inventory] == ["Zeta"]


def test_a_family_with_other_letters_is_looked_for_in_all_files(installed, listed):
    listed((installed("Ünique"), "False", "?nique"))
    assert [entry.family for entry in SystemFontCollection()._family("ünique")] == ["Ünique"]


@pytest.mark.skipif(sys.platform == "win32", reason="fake fc-list is a POSIX shell script")
def test_fontconfig_paths_are_os_file_names_not_utf8_text(monkeypatch, tmp_path):
    fake = tmp_path / "fc-list"
    fake.write_bytes(b"#!/bin/sh\nprintf '/fonts/caf\\351.ttf\\037False\\036/fonts/b.ttf\\037False\\036'\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    paths = font_files().paths
    assert [os.fsencode(path) for path in paths] == [b"/fonts/b.ttf", b"/fonts/caf\xe9.ttf"]


@pytest.mark.parametrize("seed", range(20))
def test_compact_coverage_is_the_same_codepoint_set(seed):
    import random

    from pillow_wmf.system_fonts import Coverage

    generator = random.Random(seed)
    codepoints = {generator.randrange(0x110000) for _ in range(generator.randrange(200))}
    codepoints |= set(range(generator.randrange(0x3000), generator.randrange(0x3000, 0x3400)))
    coverage = Coverage(codepoints)
    assert set(coverage) == codepoints and len(coverage) == len(codepoints)
    probes = codepoints | {c + 1 for c in codepoints} | {c - 1 for c in codepoints} | {0, 0x10FFFF}
    assert {c for c in probes if c in coverage} == codepoints & probes
    sample = set(generator.sample(sorted(probes), min(5, len(probes))))
    assert coverage.intersects(sample) == bool(sample & codepoints)
    assert coverage == Coverage(sorted(codepoints)) and hash(coverage) == hash(Coverage(codepoints))
    assert coverage != Coverage(codepoints | {0x110000})


@pytest.mark.parametrize("fixed", (0, 1))
def test_fixed_pitch_is_read_from_the_post_header(tmp_path, fixed):
    from pillow_wmf.font_tables import post_header

    path = tmp_path / "pitch.ttf"
    with TTFont(SOURCE) as font:
        font["post"].isFixedPitch = fixed
        font.save(path)
    with TTFont(path, lazy=True) as font:
        assert post_header(font)[1] == fixed == font["post"].isFixedPitch
    entry = SystemFontCollection(paths=[path]).inventory[0]
    assert entry.category == ("mono" if fixed else "sans")


def test_rankings_are_reused_for_equivalent_requests(installed):
    paths = [installed("Liberation Sans"), installed("Liberation Sans", italic=True), installed("Other", weight=700)]
    fonts = SystemFontCollection(paths=paths)
    plain = fonts._ranked(request())
    assert fonts._ranked(request(weight=400)) is plain
    italic = fonts._ranked(request(italic=1))
    assert italic is not plain and next(iter(italic)).italic and not next(iter(plain)).italic
    assert next(iter(fonts._ranked(request("Other", weight=700)))).family == "Other"


def test_a_symbol_request_reads_no_character_map_of_another_family(installed):
    fonts = SystemFontCollection(paths=[installed("Liberation Sans"), installed("Other")])
    fonts.resolve(request("Symbol", charset=2))
    assert not any("_read_coverage" in vars(entry) for entry in fonts.inventory)


def test_equal_requests_choose_a_face_once_and_each_picture_hears_of_it(monkeypatch, installed):
    fonts = SystemFontCollection(paths=[installed("Liberation Sans")])
    face = fonts.resolve(request("Missing"))
    monkeypatch.setattr(fonts, "_choose_installed", None)
    token = drawn_substitutions.set([])
    try:
        assert fonts.resolve(request("Missing", underline=1)) is face
        assert (
            drawn_substitutions.get()
            == fonts.substitutions
            == [FontSubstitution("Missing", "Liberation Sans", "family")]
        )
    finally:
        drawn_substitutions.reset(token)


@pytest.fixture
def raster_module(tmp_path, load_script):
    script = load_script("raster_font.py")

    def make(face, *, weight=400, family_bits=0x20, name=None):
        strikes = [
            script["fnt_bytes"](
                script["strike_glyphs"](height, ascent, leading),
                face=face,
                weight=weight,
                ascent=ascent,
                internal_leading=leading,
                pitch_and_family=family_bits | 1,  # FNT: the low bit marks variable pitch.
            )
            for height, ascent, leading in script["STRIKES"]
        ]
        path = tmp_path / (name or f"{face}.fon")
        path.write_bytes(script["fon_bytes"](strikes, module=face))
        return path

    return make


def test_raster_modules_are_discovered_and_drawn(monkeypatch, raster_module, installed):
    from pillow_wmf import system_fonts
    from pillow_wmf.bitmap_font import BitmapFontFace

    raster = raster_module("Pillow WMF Raster")
    monkeypatch.setattr(system_fonts, "font_files", lambda: FontFiles([raster, installed("Liberation Sans")]))
    collection = SystemFontCollection()
    (entry,) = [entry for entry in collection.inventory if entry.raster]
    assert (entry.family, entry.category, 0x41 in entry.coverage, 0xC0 in entry.coverage) == (
        "Pillow WMF Raster",
        "sans",
        True,
        False,
    )
    face = collection.resolve(request("Pillow WMF Raster"))
    assert isinstance(face, BitmapFontFace)
    assert not collection.substitutions
    # Drawn exactly as the same face in a controlled collection.
    controlled = FontCollection(BitmapFontFace.from_path(raster))
    recorder = Recorder()
    recorder.select_object(recorder.create_font(request("Pillow WMF Raster")))
    recorder.text_out(4, 4, b"AB|B")
    data = recorder.to_bytes()
    image = render(data, (80, 40), fonts=collection)
    assert image.getextrema() != ((255, 255), (255, 255), (255, 255))
    assert image.tobytes() == render(data, (80, 40), fonts=controlled).tobytes()


def test_raster_faces_stand_in_for_no_other_family(raster_module, installed):
    collection = SystemFontCollection(paths=[raster_module("Arial Raster"), installed("Liberation Sans")])
    assert collection.resolve(request("Unknown")).family == "Liberation Sans"
    only_raster = SystemFontCollection(paths=[raster_module("Arial Raster")])
    assert only_raster.resolve(request("Unknown")).family == "Liberation Sans"
    assert only_raster.substitutions == [FontSubstitution("Unknown", "Liberation Sans", "bundled font")]


def test_outline_only_requests_take_an_outline_substitute(raster_module, installed):
    collection = SystemFontCollection(paths=[raster_module("Sans Raster"), installed("Liberation Sans")])
    face = collection.resolve(request("Sans Raster", out_precision=7))
    assert face.family == "Liberation Sans"
    assert collection.substitutions[-1].reason == "raster face; Windows substitutes 'Arial'"
    assert collection.resolve(request("Sans Raster"), outline=True).family == "Liberation Sans"


@pytest.mark.parametrize("family_bits", (0, 0x10, 0x20, 0x30, 0x40, 0x50))
@pytest.mark.parametrize(
    "hint,substitute,selected",
    [
        (0, "Arial", "Liberation Sans"),
        (0x22, "Arial", "Liberation Sans"),
        (0x32, "Arial", "Liberation Sans"),
        (0x42, "Arial", "Liberation Sans"),
        (0x12, "Times New Roman", "Liberation Serif"),
        (0x30, "Courier New", "Liberation Mono"),
        (0x31, "Courier New", "Liberation Mono"),
        (1, "Courier New", "Liberation Mono"),
    ],
)
def test_request_hints_choose_the_outline_substitute(raster_module, installed, family_bits, hint, substitute, selected):
    # The refused face's own family plays no part.
    paths = [raster_module("Raster", family_bits=family_bits)]
    paths += [installed(f"Liberation {kind}") for kind in ("Sans", "Serif", "Mono")]
    for fields, outline in (({}, True), ({"out_precision": 7}, False)):
        collection = SystemFontCollection(paths=paths)
        face = collection.resolve(request("Raster", pitch_and_family=hint, **fields), outline=outline)
        assert face.family == selected
        assert collection.substitutions[-1].reason == f"raster face; Windows substitutes {substitute!r}"


def test_installed_system_face_is_the_default_font(raster_module, installed):
    sans = installed("Liberation Sans")
    system = SystemFontCollection(paths=[raster_module("System", weight=700), sans])
    assert system.resolve(None).family == "System"
    assert not system.substitutions
    configured = request("Liberation Sans")
    assert (
        SystemFontCollection(paths=[raster_module("System", weight=700), sans], default_font=configured)
        .resolve(None)
        .family
        == "Liberation Sans"
    )


def test_the_stock_default_font_is_system_unless_configured(installed):
    sans = installed("Liberation Sans")
    assert SystemFontCollection(paths=[sans]).device_default_font.face_name == "System"
    configured = SystemFontCollection(paths=[sans], default_font=request("Liberation Sans"))
    assert configured.device_default_font == configured.default_font
    assert configured.resolve(configured.device_default_font).family == "Liberation Sans"


def test_undrawable_raster_modules_are_ignored(tmp_path, installed):
    broken = tmp_path / "broken.fon"
    broken.write_bytes(b"MZ" + bytes(62))
    collection = SystemFontCollection(paths=[broken, installed("Liberation Sans")])
    assert [entry.family for entry in collection.inventory] == ["Liberation Sans"]


def test_vector_modules_are_discovered_and_drawn(tmp_path, load_script, installed):
    from pillow_wmf.bitmap_font import BitmapFontFace
    from pillow_wmf.vector_font import VectorFontFace

    vector = tmp_path / "vector.fon"
    vector.write_bytes(load_script("vector_font.py")["vector_modules"]()["pillow-wmf-vector-padded.fon"])
    collection = SystemFontCollection(paths=[vector, installed("Liberation Sans")])
    (entry,) = [entry for entry in collection.inventory if entry.raster]
    family = entry.family
    assert isinstance(collection.resolve(request(family)), VectorFontFace)
    controlled = FontCollection(BitmapFontFace.from_path(vector))
    recorder = Recorder()
    recorder.select_object(recorder.create_font(request(family)))
    recorder.text_out(4, 4, b"AB|B")
    data = recorder.to_bytes()
    image = render(data, (120, 60), fonts=collection)
    assert image.getextrema() != ((255, 255), (255, 255), (255, 255))
    assert image.tobytes() == render(data, (120, 60), fonts=controlled).tobytes()
    # An outline-only precision substitutes for a vector face as for a raster one.
    assert collection.resolve(request(family, out_precision=7)).family == "Liberation Sans"
    assert collection.substitutions[-1].reason == "vector face; Windows substitutes 'Arial'"
    # Other precisions keep the vector face.
    for precision in (0, 1, 2, 3, 4, 5, 6, 8, 9):
        assert isinstance(collection.resolve(request(family, out_precision=precision)), VectorFontFace)


@pytest.mark.parametrize(
    ("family", "installed_hint", "kept"),
    [
        ("Arial", 0x22, (0, 0x12, 0x22)),  # Arial wins a tie with the Roman default.
        ("Tahoma", 0x22, (0, 0x22)),
        ("Times New Roman", 0x12, (0x12,)),
        ("Consolas", 0x31, (0x31,)),
        ("Wingdings", 0x02, (0, 0x12, 0x22)),
        ("Webdings", 0x12, (0x12,)),
    ],
)
def test_undefined_charsets_keep_the_families_windows_keeps(family, installed_hint, kept):
    # Native selections for charsets 3 and 77 at each pitch-and-family hint.
    for hint in (0, 0x12, 0x22, 0x31):
        assert keeps_family(hint, installed_hint, first=family == "Arial") == (hint in kept)
