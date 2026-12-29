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
from emfplus_fixtures import picture
from emfplus_image_fixtures import embedded

from pillow_wmf import FontCollection, FontFace, emf, play
from pillow_wmf.emfplus import Graphics, Writer
from pillow_wmf.emfplus.validation import file_header

ROOT = Path(__file__).resolve().parents[2]
LAYOUT = ROOT / "test/fonts/layout.ttf"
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
        yield SimpleNamespace(font_files=find)

    monkeypatch.setattr(emfplus_fonts, "DirectWrite", write)


def test_fonts_are_listed_only_inside_the_block(registry, monkeypatch):
    use_files(monkeypatch, lambda family: [Path(registry[f"{emfplus_fonts.PREFIX}0 layout.ttf (TrueType)"])])
    with emfplus_fonts.installed_fonts([LAYOUT]) as families:
        assert families == {FAMILY}
        assert registry == {
            "Somebody's font (TrueType)": "somewhere.ttf",
            f"{emfplus_fonts.PREFIX}0 layout.ttf (TrueType)": str(LAYOUT),
        }
    assert registry == {"Somebody's font (TrueType)": "somewhere.ttf"}


@pytest.mark.parametrize("found", [[], [ROOT / "test/fonts/encoding.ttf"]])
def test_a_missing_or_other_file_is_an_error(registry, monkeypatch, found):
    use_files(monkeypatch, lambda family: found)
    monkeypatch.setattr(emfplus_fonts, "LISTING_PATIENCE", 0)
    with pytest.raises(RuntimeError, match=LAYOUT.name), emfplus_fonts.installed_fonts([LAYOUT]):
        pytest.fail("the fonts are not the intended ones")
    assert registry == {"Somebody's font (TrueType)": "somewhere.ttf"}


def test_fonts_whose_files_differ_in_the_ending_alone_are_all_listed(registry, monkeypatch):
    paths = [ROOT / "test/fonts" / name for name in ("weights.ttf", "weights.otf")]
    listed = lambda: [Path(value) for name, value in registry.items() if name.startswith(emfplus_fonts.PREFIX)]  # noqa: E731
    use_files(monkeypatch, lambda family: [path for path in listed() if emfplus_fonts.common_family(path) == family])
    monkeypatch.setattr(emfplus_fonts, "LISTING_PATIENCE", 0)
    with emfplus_fonts.installed_fonts(paths):
        assert listed() == paths


def test_directwrite_gets_time_to_list_the_fonts(registry, monkeypatch):
    answers, now, waits = iter(([], [], [LAYOUT])), iter(range(0, 1000, 20)), []
    use_files(monkeypatch, lambda family: next(answers, []))
    monkeypatch.setattr(emfplus_fonts, "time", SimpleNamespace(monotonic=lambda: next(now), sleep=waits.append))
    with emfplus_fonts.installed_fonts([LAYOUT]):
        assert len(waits) == 2
    waits.clear()
    with pytest.raises(RuntimeError, match=LAYOUT.name), emfplus_fonts.installed_fonts([LAYOUT]):
        pytest.fail("the font is not there")
    assert len(waits) == 3


def test_an_identical_file_elsewhere_will_do(registry, monkeypatch, tmp_path):
    copy = tmp_path / "copy.ttf"
    copy.write_bytes(LAYOUT.read_bytes())
    use_files(monkeypatch, lambda family: [copy])
    with emfplus_fonts.installed_fonts([LAYOUT]) as families:
        assert families == {FAMILY}


def test_the_end_waits_until_gdi_has_lost_the_fonts(registry, monkeypatch, capsys):
    use_files(monkeypatch, lambda family: [LAYOUT])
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


def test_families_of_a_nested_metafile():
    writer = Writer()
    writer.define(0, embedded(dict(emfplus_text_fixtures.cases())["emfplus-text-sizes"]))
    assert emfplus_fonts.metafile_families(picture(writer).to_bytes()) == {FAMILY}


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
    fonts = FontCollection(
        [FontFace.from_path(path) for path in (LAYOUT, *emfplus_fonts.STRING_FONTS)] + [FontFace.bundled_sans()]
    )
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
    # Those of hints, synthetic styles, upright, sheared and PostScript text and turned ink are about smoothing.
    smooth = (
        "-brushes",
        "-hints",
        "-synthetic",
        "-upright-lean",
        "-upright-lean-smooth",
        "-upright-smooth",
        "-upright-cff-turned",
        "-postscript-counters",
        "-postscript-turned",
        "-postscript-curves",
        "-postscript-hints",
        "-postscript-smooth-worlds",
        "-postscript-strokes",
        "-postscript-flex",
        "-postscript-forced-bold",
        "-postscript-smooth",
        "-ink-turned",
        "-turned-bold",
        "-curved-bold",
        "-stems-on-side",
        "-smoothed-as-whole",
        "-bent-axes",
        "-small-letters",
        "-small-bold",
        "-small-italic",
        "-small-bold-italic",
        "-touched-samples",
        "-turned-bold-letters",
        "-slanted-limits",
        "-upright-untabled-cff",
        "-sheared-advances",
        "-asked-strokes",
    )
    for name, source in fixtures:
        if name.endswith(smooth):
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
        yield set().union(*map(emfplus_fonts.font_families, paths))

    monkeypatch.setattr(names["native"], "render_emf_plus", render)
    monkeypatch.setattr(names["emfplus_fonts"], "installed_fonts", installed)
    probe.pictures()
    count = len(fixture_cases()) + len(list(emfplus_text_probe_cases.cases()))
    assert len(drawn) == count == capsys.readouterr().out.count("picture ")
    assert {path.suffix for path in tmp_path.iterdir()} == {".emf", ".png"}
    assert len(list(tmp_path.iterdir())) == 2 * count
    assert {family for _, _, *families in drawn for family in families} <= {
        FAMILY,
        *set().union(*map(emfplus_fonts.font_families, emfplus_fonts.STRING_FONTS)),
        "Liberation Sans",
    }
    # No font is there that no picture needs, be it for the text of another one of its family.
    sources = [path.read_bytes() for path in tmp_path.glob("*.emf")]
    assert emfplus_fonts.fonts_for(sources, emfplus_fonts.STRING_FONTS) == emfplus_fonts.STRING_FONTS
