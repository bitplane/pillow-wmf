"""Fonts for GDI+ references: named in the user's registry, checked through DirectWrite, and taken out again."""

import os
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import emfplus_fonts
import emfplus_string_fixtures
import emfplus_text_fixtures
import emfplus_text_probe_cases
import pytest

from pillow_wmf import FontCollection, FontFace, emf
from pillow_wmf.emfplus import Graphics, play
from pillow_wmf.emfplus.validation import file_header

ROOT = Path(__file__).resolve().parents[2]
LAYOUT = ROOT / "test/fonts/layout.ttf"
STRINGS = [
    ROOT / "test/fonts" / f"{name}.ttf"
    for name in (
        "kerning",
        "bidi",
        "hebrew",
        "arabic",
        "arabic-marks",
        "arabic-numbers",
        "legacy-arabic",
        "marks",
        "plain-marks",
        "upright",
        "upright-positions",
        "upright-anchors",
        "upright-joins",
        "upright-vert",
        "upright-vert-gsub",
        "upright-vert-gdef",
        "upright-vert-gpos",
        "upright-vert-kern",
        "upright-vrt2-gsub",
        "upright-vrt2",
        "upright-vert-vrt2",
        "upright-vert-vrt2-gpos",
        "upright-vert-kana",
        "upright-vert-dflt",
        "upright-vert-first",
        "upright-vrt2-first",
        "upright-vert-ccmp-first",
        "upright-vert-ccmp-last",
        "upright-vert-unused",
        "upright-vert-mark-class",
        "upright-vert-split",
        "upright-mark-heights",
        "upright-widths",
        "upright-mark-shapes",
        "dbcs",
        "fallback",
        "state",
        "symbols",
        "controls",
        "turned-arabic",
        "turned-deletion",
        "turned-alternate",
        "specials",
        "gaps",
        "hangul",
        "syriac",
        "nko",
        "universal",
        "khmer-myanmar",
        "syllabics",
        "thaana",
        "plain-thaana",
        "astral",
        "thai",
        "plain-thai",
        "devanagari",
        "indic",
        "indic-more",
        "plain-scripts",
        "old-devanagari",
        "hyphens",
        "hyphens-large",
        "hyphens-dash",
        "hyphens-notdef",
        "returns",
        "indic-positions",
        "indic-alternates",
        "hangul-more",
    )
] + [ROOT / "test/fonts/upright-cff.otf"]
FAMILY = "Pillow WMF Test"


class Registry(dict):
    """The part of winreg that the module uses, with one key."""

    HKEY_CURRENT_USER, KEY_ALL_ACCESS, REG_SZ = "user", 0xF003F, 1

    @contextmanager
    def CreateKeyEx(self, root, path, reserved, access):
        assert (root, path, reserved, access) == ("user", emfplus_fonts.KEY, 0, self.KEY_ALL_ACCESS)
        yield self

    @staticmethod
    def EnumValue(key, index):
        if index >= len(key):
            raise OSError
        return list(key.items())[index]

    @staticmethod
    def SetValueEx(key, name, reserved, kind, value):
        assert (reserved, kind) == (0, Registry.REG_SZ)
        key[name] = value

    @staticmethod
    def DeleteValue(key, name):
        del key[name]


@pytest.fixture
def registry(monkeypatch):
    values = Registry({"Somebody's font (TrueType)": "somewhere.ttf", emfplus_fonts.PREFIX + "left over": "old.ttf"})
    monkeypatch.setitem(sys.modules, "winreg", values)
    monkeypatch.setattr(emfplus_fonts, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(emfplus_fonts, "gdi_fonts", lambda family: 0)
    return values


def use_files(monkeypatch, find):
    @contextmanager
    def write():
        yield SimpleNamespace(font_file=find)

    monkeypatch.setattr(emfplus_fonts, "DirectWrite", write)


def test_fonts_are_listed_only_inside_the_block(registry, monkeypatch):
    use_files(monkeypatch, lambda family: Path(registry[f"{emfplus_fonts.PREFIX}{family} (TrueType)"]))
    with emfplus_fonts.installed_fonts([LAYOUT]) as families:
        assert families == {FAMILY}
        assert registry == {
            "Somebody's font (TrueType)": "somewhere.ttf",
            f"{emfplus_fonts.PREFIX}{FAMILY} (TrueType)": str(LAYOUT),
        }
    assert registry == {"Somebody's font (TrueType)": "somewhere.ttf"}


@pytest.mark.parametrize("found", [None, ROOT / "test/fonts/encoding.ttf"])
def test_a_missing_or_other_file_is_an_error(registry, monkeypatch, found):
    use_files(monkeypatch, lambda family: found)
    with pytest.raises(RuntimeError, match=FAMILY), emfplus_fonts.installed_fonts([LAYOUT]):
        pytest.fail("the fonts are not the intended ones")
    assert registry == {"Somebody's font (TrueType)": "somewhere.ttf"}


def test_an_identical_file_elsewhere_will_do(registry, monkeypatch, tmp_path):
    copy = tmp_path / "copy.ttf"
    copy.write_bytes(LAYOUT.read_bytes())
    use_files(monkeypatch, lambda family: copy)
    with emfplus_fonts.installed_fonts([LAYOUT]) as families:
        assert families == {FAMILY}


def test_the_end_waits_until_gdi_has_lost_the_fonts(registry, monkeypatch, capsys):
    use_files(monkeypatch, lambda family: LAYOUT)
    counts, now = iter((1, 3, 2, 1)), iter(range(100))
    monkeypatch.setattr(emfplus_fonts, "gdi_fonts", lambda family: next(counts))
    monkeypatch.setattr(emfplus_fonts, "time", SimpleNamespace(monotonic=lambda: next(now), sleep=lambda _: None))
    with emfplus_fonts.installed_fonts([LAYOUT]):
        pass
    assert next(counts, None) is None and capsys.readouterr().out == ""
    # One that stays is reported in the end.
    monkeypatch.setattr(emfplus_fonts, "gdi_fonts", lambda family: len(registry))
    emfplus_fonts.wait_for_gdi({FAMILY: 0})
    assert FAMILY in capsys.readouterr().out


@pytest.mark.skipif(os.name == "nt", reason="refused on other systems only")
def test_installation_needs_windows():
    with pytest.raises(RuntimeError, match="Windows"), emfplus_fonts.installed_fonts([LAYOUT]):
        pass


def test_families_of_a_metafile():
    source = dict(emfplus_text_fixtures.cases())["emfplus-text-sizes"].to_bytes()
    assert emfplus_fonts.metafile_families(source) == {FAMILY}
    assert emfplus_fonts.metafile_families(b"no metafile") == set()
    assert emfplus_fonts.required_families(source, {FAMILY, "Other"}) == [FAMILY]
    with pytest.raises(RuntimeError, match=FAMILY):
        emfplus_fonts.required_families(source, {"Other"})
    paths = sorted((ROOT / "test/fonts").glob("*.*t*"))
    assert emfplus_fonts.fonts_for([source], paths) == [LAYOUT]
    assert emfplus_fonts.fonts_for([], paths) == []


def fixture_cases():
    return [*emfplus_text_fixtures.cases(), *emfplus_string_fixtures.cases()]


def test_pictures_play_with_the_fonts_installed_for_them():
    fonts = FontCollection([FontFace.from_path(path) for path in (LAYOUT, *STRINGS)] + [FontFace.bundled_sans()])
    fixtures = [(name, metafile.to_bytes()) for name, metafile in fixture_cases()]
    cases = fixtures + list(emfplus_text_probe_cases.cases())
    assert len(dict(cases)) == len(cases)
    for name, source in cases:
        metafile = emf.Metafile.from_bytes(source)
        assert metafile.to_bytes() == source and file_header(metafile) is not None
        graphics = Graphics(128, 128, fonts=fonts)
        assert play(metafile, graphics) == (), name
        assert len(graphics.image.getcolors(1 << 16)) > 1
    # Fixtures have no smoothed edges: only their colours and those mixed from translucent ones.
    # The sheets of brushes have many. Smoothed text in them is clipped to where it has no edges.
    # Those of hints and synthetic styles are about smoothing, whose edges need only look right.
    for name, source in fixtures:
        if name.endswith(("-brushes", "-hints", "-synthetic")):
            continue
        graphics = Graphics(128, 128, fonts=fonts)
        play(emf.Metafile.from_bytes(source), graphics)
        assert len(graphics.image.getcolors()) <= 16


@pytest.mark.parametrize("hint", ["SMOOTH", "CLEAR"])
def test_the_sheet_of_brushes_shows_no_smoothed_edges(hint):
    """Its smoothed text in a solid colour has no pixel between that and the paper."""
    names = vars(emfplus_text_fixtures)
    sheet = names["Sheet"](names[hint])
    clip = names["stroke_clip"](0, 0)
    sheet.add(names["SetClipRegion"](region=sheet.define(61, clip), combine=0))
    sheet.text("AA", (4.2, 31), 50.0, options=names["CHARACTERS"], step=(2, 0))
    graphics = Graphics(128, 128, fonts=FontCollection([FontFace.from_path(LAYOUT)]))
    assert play(names["picture"](sheet), graphics) == ()
    assert sorted(color for _, color in graphics.image.getcolors()) == [(0, 0, 0), (255, 255, 255)]
    assert graphics.image.crop((10, 2, 15, 29)).getcolors() == [(135, (0, 0, 0))]


def test_probe_draws_every_picture(load_script, monkeypatch, tmp_path, capsys):
    probe = load_script("probe-windows-emfplus-text.py")["Probe"](tmp_path)
    names = probe.pictures.__globals__
    assert all(callable(getattr(probe, action)) for action in names["ACTIONS"])
    drawn = []

    def render(source, width, height, *, families):
        drawn.append((width, height, *families))
        return SimpleNamespace(save=lambda path: path.write_bytes(b"picture"))

    @contextmanager
    def installed(paths):
        yield {emfplus_fonts.font_family(path) for path in paths}

    monkeypatch.setattr(names["native"], "render_emf_plus", render)
    monkeypatch.setattr(names["emfplus_fonts"], "installed_fonts", installed)
    probe.pictures()
    count = len(fixture_cases()) + len(list(emfplus_text_probe_cases.cases()))
    assert len(drawn) == count == capsys.readouterr().out.count("picture ")
    assert {path.suffix for path in tmp_path.iterdir()} == {".emf", ".png"}
    assert len(list(tmp_path.iterdir())) == 2 * count
    assert {family for _, _, *families in drawn for family in families} == {
        FAMILY,
        *(emfplus_fonts.font_family(path) for path in STRINGS),
        "Liberation Sans",
    }
