import ctypes
import importlib
import runpy
import sys
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from pillow_wmf import Font, Recorder, render
from pillow_wmf.wmf.objects import Region

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def test_reference_comparison_preserves_dc_state_and_surface_clipping(tmp_path):
    # Hand-specified tool regression, not a generated Windows oracle.
    recorder = Recorder()
    recorder.set_window_extent(1, 1)
    recorder.set_viewport_extent(2, 2)
    recorder.set_viewport_origin(-1, -1)
    recorder.intersect_clip_rect(1, 1, 2, 2)
    recorder.select_object(recorder.create_brush(0, 0x332211, 0))
    recorder.pat_blt(-10, -10, 20, 20, 0xF00021)
    path = tmp_path / "state.wmf"
    png = tmp_path / "reference.png"
    path.write_bytes(recorder.to_bytes())
    expected = Image.new("RGB", (4, 4), "white")
    expected.paste((17, 34, 51), (1, 1, 3, 3))
    expected.save(png)
    compare = runpy.run_path(str(SCRIPTS / "reference_compare.py"))["compare_reference"]
    assert compare(path, png).differing_pixels == 0
    # A single channel differing by one must still fail exact comparison.
    expected.putpixel((1, 1), (18, 34, 51))
    expected.save(png)
    result = compare(path, png)
    assert result.pixels == 16
    assert result.differing_pixels == result.differing_channels == result.largest_error == 1
    assert result.first == (1, 1, (17, 34, 51), (18, 34, 51))


def test_diagnostics_fail_on_differences_without_writing_references(monkeypatch, tmp_path, capsys):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    main = runpy.run_path(str(SCRIPTS / "reference_compare.py"))["main"]
    path = tmp_path / "empty.wmf"
    path.write_bytes(Recorder().to_bytes())
    profile = tmp_path / "2x2"
    profile.mkdir()
    png = profile / "empty.png"
    expected = Image.new("RGB", (2, 2), "white")
    expected.save(png)
    assert main([str(tmp_path)]) == 0
    expected.putpixel((0, 0), (254, 255, 255))
    expected.save(png)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    assert main([str(tmp_path)]) == 1
    assert "1/4 pixels differ" in capsys.readouterr().out
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before


def test_full_generator_check_validates_round_trips_and_normalization(monkeypatch, load_script):
    check = load_script("generate-wmf-fixtures.py")["check_cases"]

    def cases():
        recorder = Recorder()
        recorder.select_object(recorder.create_font(Font(charset=254)))
        recorder.set_pixel(1, 2, 255)
        yield "small", recorder

    monkeypatch.setitem(check.__globals__, "all_cases", cases)
    monkeypatch.setitem(check.__globals__, "LOCAL_CASES", {"small"})
    assert check() == 1


def test_the_whole_generator_passes_its_check(load_script):
    """The cases of the external corpus are checked too, which the compatibility suite does not hold."""
    assert load_script("generate-wmf-fixtures.py")["check_cases"]() > 0


def test_a_region_of_no_scans_is_checked_for_its_bytes_alone(monkeypatch, load_script):
    check = load_script("generate-wmf-fixtures.py")["check_cases"]

    def cases():
        recorder = Recorder()
        handle = recorder.create_region(Region((0, 0, 0, 0), ()))
        recorder.select_object(handle)
        recorder.select_object(recorder.create_brush(0, 0xFF, 0))
        yield "null", recorder

    monkeypatch.setitem(check.__globals__, "all_cases", cases)
    monkeypatch.setitem(check.__globals__, "LOCAL_CASES", set())
    assert check() == 1


def test_full_generator_check_rejects_nondeterminism(monkeypatch, load_script):
    check = load_script("generate-wmf-fixtures.py")["check_cases"]
    counter = iter(range(2))

    def cases():
        recorder = Recorder()
        recorder.set_pixel(0, 0, next(counter))
        yield "unstable", recorder

    monkeypatch.setitem(check.__globals__, "all_cases", cases)
    monkeypatch.setitem(check.__globals__, "LOCAL_CASES", set())
    with pytest.raises(ValueError, match="Non-reproducible fixture: unstable"):
        check()


def test_updater_only_renders_missing_pngs(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    calls = []
    installed = []
    refused = []

    @contextmanager
    def private_fonts(paths, refusable=()):
        installed.extend(paths)
        refused.extend(refusable)
        try:
            yield
        finally:
            installed.clear()
            refused.clear()

    class Output:
        def save(self, path, *, format):
            assert format == "PNG"
            path.write_bytes(b"new-reference")

    def render(source, width, height, *, require_success):
        # References keep whatever native playback drew, even after a failed record.
        assert not require_success
        assert [path.name for path in installed] == [
            "arabic-marks.ttf",
            "arabic-numbers.ttf",
            "arabic.ttf",
            "astral.ttf",
            "bidi.ttf",
            "charsets.ttf",
            "composite.ttf",
            "controls.ttf",
            "courier.ttf",
            "cp932.ttf",
            "curves.ttf",
            "dbcs.ttf",
            "devanagari.ttf",
            "device-metrics.ttf",
            "digits-hinted.ttf",
            "digits-kerned-18.ttf",
            "digits-kerned.ttf",
            "digits.ttf",
            "encoding.ttf",
            "environment.ttf",
            "fallback-link.ttf",
            "fallback.ttf",
            "fixedsys.ttf",
            "gaps.ttf",
            "gray-reach.ttf",
            "hangul-more.ttf",
            "hangul.ttf",
            "hebrew.ttf",
            "hyphens-dash.ttf",
            "hyphens-large.ttf",
            "hyphens-notdef.ttf",
            "hyphens.ttf",
            "indic-alternates.ttf",
            "indic-more.ttf",
            "indic-positions.ttf",
            "indic.ttf",
            "kerning.ttf",
            "khmer-myanmar.ttf",
            "layout-advances.ttf",
            "layout-hdmx.ttf",
            "layout-hinted.ttf",
            "layout-instructed.ttf",
            "layout-ltsh.ttf",
            "layout-rounded.ttf",
            "layout-widths.ttf",
            "layout.ttf",
            "legacy-arabic.ttf",
            "legacy.ttf",
            "marks.ttf",
            "ms-sans-serif.ttf",
            "nko.ttf",
            "old-devanagari.ttf",
            "plain-marks.ttf",
            "plain-scripts.ttf",
            "plain-thaana.ttf",
            "plain-thai.ttf",
            "reach-near.ttf",
            "reach-shapes.ttf",
            "reach.ttf",
            "reading.ttf",
            "returns.ttf",
            "specials.ttf",
            "state.ttf",
            "syllabics.ttf",
            "symbols.ttf",
            "syriac.ttf",
            "system.ttf",
            "terminal.ttf",
            "thaana.ttf",
            "thai.ttf",
            "turned-alternate.ttf",
            "turned-arabic.ttf",
            "turned-deletion.ttf",
            "universal.ttf",
            "upright-anchors.ttf",
            "upright-joins.ttf",
            "upright-mark-heights.ttf",
            "upright-mark-shapes.ttf",
            "upright-positions.ttf",
            "upright-vert-ccmp-first.ttf",
            "upright-vert-ccmp-last.ttf",
            "upright-vert-dflt.ttf",
            "upright-vert-first.ttf",
            "upright-vert-gdef.ttf",
            "upright-vert-gpos.ttf",
            "upright-vert-gsub.ttf",
            "upright-vert-kana.ttf",
            "upright-vert-kern.ttf",
            "upright-vert-mark-class.ttf",
            "upright-vert-split.ttf",
            "upright-vert-unused.ttf",
            "upright-vert-vrt2-gpos.ttf",
            "upright-vert-vrt2.ttf",
            "upright-vert.ttf",
            "upright-vrt2-first.ttf",
            "upright-vrt2-gsub.ttf",
            "upright-vrt2.ttf",
            "upright-widths.ttf",
            "upright.ttf",
            "utf8.ttf",
            "cff.otf",
            "upright-cff.otf",
            "bidi-raster.fon",
            "bidi-vector.fon",
            "defaults.fon",
            "edges.fon",
            "narrow.fon",
            "raster.fon",
            "vector.fon",
            "LiberationSans-Regular.ttf",
        ]
        assert [path.name for path in refused] == [
            "below-average.ttf",
            "clip-control.ttf",
            "clip-inside.ttf",
            "clip-left.ttf",
            "clip-right.ttf",
            "clip-shifted.ttf",
            "clip-short.ttf",
            "clip-sliver.ttf",
            "damaged-glyph.ttf",
            "five-row.ttf",
            "fpgm-fault.ttf",
            "hhea-cell.ttf",
            "intact.ttf",
            "inverted-box.ttf",
            "no-cell.ttf",
            "no-outlines.ttf",
            "notdef-only.ttf",
            "one-row.ttf",
            "prep-fault.ttf",
            "ring.ttf",
            "short-composite.ttf",
            "short-contours.ttf",
            "short-points.ttf",
            "sliver-average.ttf",
            "sliver-box.ttf",
            "strike-depth-2.ttf",
            "strike-depth-4.ttf",
            "strike-depth-8.ttf",
            "strike-depth-pair.ttf",
            "strike-format-1-1.ttf",
            "strike-format-1-2.ttf",
            "strike-format-1-6.ttf",
            "strike-format-1-7.ttf",
            "strike-format-1-8.ttf",
            "strike-format-1-9.ttf",
            "strike-format-2-5.ttf",
            "strike-format-3-1.ttf",
            "strike-format-3-7.ttf",
            "strike-format-4-1.ttf",
            "strike-format-4-7.ttf",
            "strike-format-5-5.ttf",
            "strike-large.ttf",
            "strike-qualities.ttf",
            "strike-scaled.ttf",
            "strike-shrunk.ttf",
            "strikes-drawn.ttf",
            "strikes-unlent.ttf",
            "strikes.ttf",
            "zero-advance-max.ttf",
            "zero-average-empty.ttf",
            "zero-average-odd.ttf",
            "zero-average-reach.ttf",
            "zero-average.ttf",
            "zero-box-height.ttf",
            "zero-box-span.ttf",
            "zero-box.ttf",
            "zero-em.ttf",
            "zero-extents.ttf",
            "zero-max-contours.ttf",
            "zero-max-points.ttf",
            "zero-points.ttf",
            "zeroed.ttf",
        ]
        calls.append((source, width, height))
        return Output()

    def render_emf(source, width, height):
        calls.append(("emf", source, width, height))
        return Output()

    def render_emf_plus(source, width, height, **target):
        calls.append(("emf+", source, width, height, *target))
        return Output()

    def render_wmf_plus(source, width, height, **target):
        calls.append(("wmf+", source, width, height, *target))
        return Output()

    monkeypatch.setitem(
        sys.modules,
        "windows_wmf_render",
        SimpleNamespace(
            render_wmf=render,
            render_emf=render_emf,
            render_emf_plus=render_emf_plus,
            render_wmf_plus=render_wmf_plus,
            private_fonts=private_fonts,
        ),
    )
    script = runpy.run_path(str(SCRIPTS / "update-goldens.py"))
    main = script["main"]
    monkeypatch.setitem(main.__globals__, "os", SimpleNamespace(name="nt"))
    monkeypatch.setitem(main.__globals__, "FIXTURES", tmp_path)
    (tmp_path / "existing.wmf").write_bytes(b"changed-input")
    profile = tmp_path / "128x128"
    profile.mkdir()
    (profile / "existing.png").write_bytes(b"leave-this-alone")
    (tmp_path / "missing.wmf").write_bytes(b"new-input")
    assert main([]) == 0
    assert calls == [(b"new-input", 128, 128)]
    assert (profile / "existing.png").read_bytes() == b"leave-this-alone"
    assert (profile / "missing.png").read_bytes() == b"new-reference"
    assert main([]) == 0
    assert len(calls) == 1
    assert sorted(path.suffix for path in tmp_path.rglob("*") if path.is_file()) == [".png", ".png", ".wmf", ".wmf"]
    assert main(["--size", "257x193"]) == 0
    assert calls[1:] == [(b"changed-input", 257, 193), (b"new-input", 257, 193)]
    assert (tmp_path / "257x193/existing.png").read_bytes() == b"new-reference"
    assert (profile / "existing.png").read_bytes() == b"leave-this-alone"
    assert main([]) == 0
    assert len(calls) == 3
    # EMF inputs use the enhanced-metafile renderer.
    (tmp_path / "picture.emf").write_bytes(b"emf-input")
    assert main([]) == 0
    assert calls[3:] == [("emf", b"emf-input", 128, 128), ("emf", b"emf-input", 257, 193)]
    assert (profile / "picture.png").read_bytes() == b"new-reference"
    # GDI+ draws the EMF inputs whose name says so, and no others.
    (tmp_path / "emfplus-picture.emf").write_bytes(b"emf+-input")
    (tmp_path / "emf-with-emfplus-comment.emf").write_bytes(b"emf-input")
    assert main(["--size", "128x128"]) == 0
    assert calls[5:] == [("emf", b"emf-input", 128, 128), ("emf+", b"emf+-input", 128, 128)]
    (tmp_path / "emfplus-drawing.wmf").write_bytes(b"wmf+-input")
    assert main(["--size", "128x128"]) == 0
    assert calls[7:] == [("wmf+", b"wmf+-input", 128, 128)]
    # On a device context if the name says that.
    (tmp_path / "emfplus-window-picture.emf").write_bytes(b"emf+-input")
    (tmp_path / "emfplus-window-drawing.wmf").write_bytes(b"wmf+-input")
    assert main(["--size", "128x128"]) == 0
    assert calls[8:] == [("wmf+", b"wmf+-input", 128, 128, "window"), ("emf+", b"emf+-input", 128, 128, "window")]


def test_updater_draws_emf_plus_text_in_a_process_of_its_own(monkeypatch, tmp_path):
    """Their fonts are installed there, after everything that GDI draws."""
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import emfplus_fonts
    import emfplus_text_fixtures

    events = []

    class Output:
        def save(self, path, *, format):
            path.write_bytes(b"new-reference")

    def render(source, width, height, **options):
        events.append((source[:4], options))
        return Output()

    @contextmanager
    def fonts(kind, paths):
        events.append((kind, [path.name for path in paths if path.name == "layout.ttf" or kind == "installed"]))
        yield {"Pillow WMF Test"}
        events.append((kind, "gone"))

    def child(command, check):
        assert check and command[:2] == [sys.executable, str(SCRIPTS / "update-goldens.py")]
        events.append("child")
        assert main(command[2:]) == 0

    names = ("render_wmf", "render_emf", "render_emf_plus", "render_wmf_plus")
    renderer = SimpleNamespace(private_fonts=lambda paths, *_: fonts("private", paths), **dict.fromkeys(names, render))
    monkeypatch.setitem(sys.modules, "windows_wmf_render", renderer)
    monkeypatch.setattr(emfplus_fonts, "installed_fonts", lambda paths: fonts("installed", paths))
    main = runpy.run_path(str(SCRIPTS / "update-goldens.py"))["main"]
    monkeypatch.setitem(main.__globals__, "os", SimpleNamespace(name="nt"))
    monkeypatch.setitem(main.__globals__, "subprocess", SimpleNamespace(run=child))
    (tmp_path / "emfplus-text.emf").write_bytes(dict(emfplus_text_fixtures.cases())["emfplus-text-units"].to_bytes())
    (tmp_path / "plain.wmf").write_bytes(b"wmf-input")
    assert main(["--root", str(tmp_path), "--size", "128x128"]) == 0
    assert events == [
        ("private", ["layout.ttf"]),
        (b"wmf-", {"require_success": False}),
        ("private", "gone"),
        "child",
        ("installed", ["layout.ttf"]),
        ("private", ["layout.ttf"]),
        (b"\x01\0\0\0", {"families": ["Pillow WMF Test"]}),
        ("private", "gone"),
        ("installed", "gone"),
    ]
    assert (tmp_path / "128x128/emfplus-text.png").is_file()
    assert main(["--root", str(tmp_path), "--size", "128x128"]) == 0 and events.count("child") == 1


def test_explicit_pair_uses_png_dimensions_not_directory_label(tmp_path):
    source = tmp_path / "input.wmf"
    recorder = Recorder()
    recorder.select_object(recorder.create_brush(0, 0x332211, 0))
    recorder.pat_blt(0, 0, 20, 20, 0xF00021)
    source.write_bytes(recorder.to_bytes())
    png = tmp_path / "different-name.png"
    Image.new("RGB", (7, 3), (17, 34, 51)).save(png)
    compare = runpy.run_path(str(SCRIPTS / "reference_compare.py"))["compare_reference"]
    result = compare(source, png)
    assert result.pixels == 7 * 3
    assert result.differing_pixels == 0


def test_discovery_requires_each_input_at_each_active_size(tmp_path):
    discover = runpy.run_path(str(SCRIPTS / "reference_cases.py"))["discover_pairs"]
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "one.wmf").touch()
    (corpus / "128x128").mkdir()
    (corpus / "128x128/one.png").touch()
    (corpus / "two.WMF").touch()
    (corpus / "257x193").mkdir()
    (corpus / "257x193/one.png").touch()
    pairs = discover(tmp_path)
    assert {(a.name, b.relative_to(corpus).as_posix()) for a, b in pairs} == {
        ("one.wmf", "128x128/one.png"),
        ("two.WMF", "128x128/two.png"),
        ("one.wmf", "257x193/one.png"),
        ("two.WMF", "257x193/two.png"),
    }
    (corpus / "257x193/orphan.png").touch()
    with pytest.raises(ValueError, match="without a matching metafile"):
        discover(tmp_path)


def test_discovery_supports_only_sized_profiles(tmp_path):
    discover = runpy.run_path(str(SCRIPTS / "reference_cases.py"))["discover_pairs"]
    (tmp_path / "one.wmf").touch()
    for size in ("128x128", "257x193"):
        (tmp_path / size).mkdir()
    assert [p.relative_to(tmp_path).as_posix() for _, p in discover(tmp_path)] == [
        "128x128/one.png",
        "257x193/one.png",
    ]


def test_discovery_requires_explicit_initial_profile(tmp_path):
    tools = runpy.run_path(str(SCRIPTS / "reference_cases.py"))
    source = tmp_path / "one.wmf"
    source.touch()
    with pytest.raises(ValueError, match="No size profiles"):
        tools["discover_pairs"](tmp_path)
    assert list(tools["reference_cases"](tmp_path, (17, 23))) == [
        (source, tmp_path / "17x23/one.png", (17, 23)),
    ]


def test_discovery_rejects_adjacent_pngs(tmp_path):
    discover = runpy.run_path(str(SCRIPTS / "reference_cases.py"))["discover_pairs"]
    (tmp_path / "one.wmf").touch()
    (tmp_path / "one.png").touch()
    (tmp_path / "128x128").mkdir()
    with pytest.raises(ValueError, match="without a matching metafile"):
        discover(tmp_path)


def test_discovery_rejects_ambiguous_input_names(tmp_path):
    discover = runpy.run_path(str(SCRIPTS / "reference_cases.py"))["discover_pairs"]
    (tmp_path / "one.wmf").touch()
    (tmp_path / "one.WMF").touch()
    with pytest.raises(ValueError, match="Ambiguous"):
        discover(tmp_path)


def test_comparison_cli_checks_multiple_roots_and_reports_missing(monkeypatch, tmp_path, capsys):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    main = runpy.run_path(str(SCRIPTS / "reference_compare.py"))["main"]
    roots = [tmp_path / "first", tmp_path / "second"]
    for root in roots:
        root.mkdir()
        (root / "7x3").mkdir()
        (root / "blank.wmf").write_bytes(Recorder().to_bytes())
    Image.new("RGB", (7, 3), "white").save(roots[1] / "7x3/blank.png")
    assert main([str(root) for root in roots]) == 1
    output = capsys.readouterr().out
    assert "FileNotFoundError" in output
    assert "0/21 pixels differ" in output
    Image.new("RGB", (7, 3), "white").save(roots[0] / "7x3/blank.png")
    assert main([str(root) for root in roots]) == 0


def test_size_preflight_is_linux_safe_and_records_missing(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    script = runpy.run_path(str(SCRIPTS / "update-goldens.py"))
    root = tmp_path / "corpus"
    root.mkdir()
    (root / "input.wmf").touch()
    (root / "128x128").mkdir()
    (root / "128x128/input.png").touch()
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert script["main"](["--root", str(root), "--size", "257x193", "--check"]) == 0
    assert output.read_text() == "missing=true\n"
    assert not (root / "257x193").exists()
    assert script["main"](["--root", str(root), "--check"]) == 0
    assert output.read_text().endswith("missing=false\n")


@pytest.mark.parametrize("value", ("0x193", "257x0", "-1x2", "257", "../../tmp", "1x2x3"))
def test_invalid_reference_size(value):
    import argparse

    parse = runpy.run_path(str(SCRIPTS / "reference_cases.py"))["image_size"]
    with pytest.raises(argparse.ArgumentTypeError):
        parse(value)


def test_native_profile_rejects_environment_drift(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    probe = runpy.run_path(str(SCRIPTS / "probe-windows-mapping.py"))
    caps = {name: value for name, (_, value) in probe["REFERENCE_DEVICE_CAPS"].items()}
    probe["validate_device_caps"](caps)
    for name, value in caps.items():
        with pytest.raises(RuntimeError, match="Reference device changed"):
            probe["validate_device_caps"]({**caps, name: value + 1})


@pytest.mark.parametrize(
    "failure", [None, "CreateCompatibleDC", "CreateDIBSection", "SetMapMode", "PlayMetaFile", "GdiFlush"]
)
@pytest.mark.parametrize("placeable", (False, True))
def test_native_surface_cleanup(monkeypatch, failure, placeable):
    """Check Python ownership/error paths, not native rendering semantics."""
    monkeypatch.syspath_prepend(str(SCRIPTS))
    renderer = importlib.import_module("windows_wmf_render")
    calls = []
    memory = ctypes.create_string_buffer(2 * 3 * 4)

    class FakeGDI:
        def __getattr__(self, name):
            def function(*args):
                calls.append((name, args))
                if name == failure:
                    return 0
                if name == "CreateDIBSection":
                    args[3]._obj.value = ctypes.addressof(memory)
                    return 2
                if name == "SelectObject":
                    return 3
                return 1

            setattr(self, name, function)
            return function

    monkeypatch.setattr(renderer, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: FakeGDI(), raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 123, raising=False)
    source = (bytes.fromhex("d7cdc69a") + bytes(18) if placeable else b"") + b"fake-metafile"
    if failure:
        with pytest.raises(OSError, match=failure):
            renderer.render_wmf(source, 2, 3)
    else:
        image = renderer.render_wmf(source, 2, 3)
        assert image.size == (2, 3)
        assert image.tobytes() == b"\xff" * 18
        for name, args in calls:
            if name in ("SetWindowExtEx", "SetViewportExtEx"):
                assert args[1:3] == (2, 3)
            if name == "SetMetaFileBitsEx":
                assert args[0] == len(b"fake-metafile")
    names = [name for name, _ in calls]
    assert names.count("DeleteDC") == (failure != "CreateCompatibleDC")
    assert names.count("DeleteObject") == (failure not in {"CreateCompatibleDC", "CreateDIBSection"})
    assert names.count("DeleteMetaFile") == (failure in {None, "PlayMetaFile", "GdiFlush"})
    if failure not in {"CreateCompatibleDC", "CreateDIBSection"}:
        assert calls[names.index("DeleteObject") - 1] == ("SelectObject", (1, 3))


def test_file_names_route_files_to_gdiplus():
    uses_gdiplus = runpy.run_path(str(SCRIPTS / "reference_cases.py"))["uses_gdiplus"]
    assert uses_gdiplus(Path("emfplus-fill.emf")) and uses_gdiplus("a/emfplus-fill.EMF")
    assert uses_gdiplus("emfplus-wmf-fill.wmf")
    assert uses_gdiplus("emfplus-window-fill.emf")
    for name in ("emf-fill.emf", "emf-emfplus-comment.emf", "fill.wmf", "emfplus-/fill.emf", "emfplus-window-fill.png"):
        assert not uses_gdiplus(name), name


def test_file_names_select_the_playback_mode(load_script):
    script = load_script("reference_cases.py")
    modes = {"emf-fill.emf": "gdi", "emfplus-fill.emf": "gdi+", "emfplus-window-wmf-fill.wmf": "gdi+window"}
    assert {name: script["playback_of"](name) for name in modes} == modes
    assert script["window_name"]("emfplus-fill.emf") == "emfplus-window-fill.emf"


def test_references_are_for_both_gdiplus_modes_unless_there_is_a_copy(load_script):
    comparisons = load_script("reference_cases.py")["comparisons"]
    names = "emf-a", "emfplus-both", "emfplus-other", "emfplus-window-other"
    pairs = [(Path(f"{name}.emf"), Path(f"128x128/{name}.png")) for name in names]
    assert [(png.stem, playback) for _, png, playback in comparisons(pairs)] == [
        ("emf-a", "gdi"),
        ("emfplus-both", "gdi+"),
        ("emfplus-both", "gdi+window"),
        ("emfplus-other", "gdi+"),
        ("emfplus-window-other", "gdi+window"),
    ]


def test_preflight_counts_gdiplus_references(load_script, monkeypatch, tmp_path, capsys):
    script = load_script("update-goldens.py")
    monkeypatch.delenv("GITHUB_OUTPUT", raising=False)
    (tmp_path / "emfplus-fill.emf").touch()
    assert script["main"](["--root", str(tmp_path), "--size", "128x128", "--check"]) == 0
    assert capsys.readouterr().out.startswith("1 missing")
    (tmp_path / "128x128").mkdir()
    (tmp_path / "128x128/emfplus-fill.png").touch()
    assert script["main"](["--root", str(tmp_path), "--size", "128x128", "--check"]) == 0
    assert capsys.readouterr().out.startswith("0 missing")


def test_gdiplus_references_are_never_compared_with_the_gdi_fallback(load_script, monkeypatch, tmp_path):
    script = load_script("reference_compare.py")
    compare = script["compare_reference"]
    source = (ROOT / "test/compatibility/emf/emfplus-dual-differing.emf").read_bytes()
    for name, playback in (("emf-fill", "gdi"), ("emfplus-fill", "gdi+"), ("emfplus-window-fill", "gdi+window")):
        render(source, (128, 128), playback=playback).save(tmp_path / f"{name}.png")
        (tmp_path / f"{name}.emf").write_bytes(source)
        assert compare(tmp_path / f"{name}.emf", tmp_path / f"{name}.png").differing_pixels == 0
    assert (tmp_path / "emf-fill.png").read_bytes() != (tmp_path / "emfplus-fill.png").read_bytes()

    # The alpha of a reference counts as well.
    drawn = Image.new("RGB", (2, 1), "white")
    drawn.save(tmp_path / "emfplus-fill.png")
    monkeypatch.setitem(compare.__globals__, "rendered", lambda source, size, *, fonts, playback: drawn)
    assert compare(tmp_path / "emfplus-fill.emf", tmp_path / "emfplus-fill.png").differing_pixels == 0
    Image.new("RGBA", (2, 1), (255, 255, 255, 128)).save(tmp_path / "emfplus-fill.png")
    result = compare(tmp_path / "emfplus-fill.emf", tmp_path / "emfplus-fill.png")
    assert (result.differing_pixels, result.differing_channels, result.largest_error) == (2, 2, 127)
