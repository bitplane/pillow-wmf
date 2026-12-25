import subprocess
import sys

import pytest


def fresh(code: str) -> None:
    """Run code in a process of its own, where nothing is loaded yet."""
    subprocess.run([sys.executable, "-c", code], check=True)


def test_package_imports() -> None:
    import pillow_wmf

    assert pillow_wmf.__name__ == "pillow_wmf"


def test_bundled_wingdings_font_and_license():
    from importlib.resources import files

    from pillow_wmf import FontCollection, FontFace
    from pillow_wmf.wmf.objects import Font

    face = FontFace.bundled_wingdings()
    assert face.family == "Pillow WMF Wingdings Fallback"
    assert not face.symbol
    assert len(face.data) < 60_000
    assert {0x270C, 0x261C, 0x261E, 0x1F322} <= face.cmap.keys()
    license_text = files("pillow_wmf").joinpath("fonts", "OFL.txt").read_text()
    assert "Copyright 2018 The Noto Project Authors" in license_text
    assert "SIL OPEN FONT LICENSE Version 1.1" in license_text
    # The face does not answer to Wingdings: a copy stands in for it, and that is reported.
    fonts = FontCollection([face])
    assert fonts.resolve(Font(face_name=b"Wingdings", charset=2)) is not face
    assert [s.reason for s in fonts.substitutions] == ["bundled font"]
    font = face.at_size(24)
    assert any(font.glyph(chr(0x1F322), 10000).pixels)


def test_font_build_matches_packaged_bytes(load_script):
    from pathlib import Path

    from pillow_wmf import FontFace

    root = Path(__file__).resolve().parents[2]
    build = load_script("build-font.py")["build_font"]
    source = (root / "src/fonts/NotoSansSymbols2-Regular.ttf").read_bytes()
    metrics = (root / "src/fonts/wingdings-metrics.txt").read_text()
    assert build(source, metrics) == FontFace.bundled_wingdings().data


def test_resource_limit_error_is_exported():
    import pillow_wmf
    from pillow_wmf.binary import ResourceLimitError

    assert pillow_wmf.ResourceLimitError is ResourceLimitError
    assert "ResourceLimitError" in pillow_wmf.__all__
    assert issubclass(pillow_wmf.ResourceLimitError, pillow_wmf.FormatError)


def test_emf_plus_is_loaded_when_it_is_first_needed():
    fresh("""
import sys
import pillow_wmf

source = pillow_wmf.Recorder()
source.rectangle(1, 1, 7, 7)
data = source.to_bytes()
pillow_wmf.render(data, (8, 8))
assert not [name for name in sys.modules if name.startswith("pillow_wmf.emfplus")]
assert "emfplus" in dir(pillow_wmf)
assert not hasattr(pillow_wmf, "emfplu")
assert pillow_wmf.render(data, (8, 8), playback="gdi+").info["wmf_playback"] == "gdi+"
assert pillow_wmf.emfplus.Graphics is sys.modules["pillow_wmf.emfplus"].Graphics
assert "pillow_wmf.emfplus.strings" not in sys.modules
""")


@pytest.mark.parametrize("format", ["wmf", "emf"])
def test_emf_plus_can_be_first_needed_by_several_threads(format):
    fresh(
        f"format = {format!r}"
        + """
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pillow_wmf

barrier = Barrier(8)
source = pillow_wmf.Recorder(format)
source.rectangle(1, 1, 7, 7)
data = source.to_bytes()

def use(number):
    barrier.wait()
    if number % 2:
        return pillow_wmf.emfplus.Graphics(8, 8).image.size
    return pillow_wmf.render(data, (8, 8), playback="gdi+").size

with ThreadPoolExecutor(8) as pool:
    assert set(pool.map(use, range(8))) == {(8, 8)}
"""
    )


def test_dir_lists_the_public_names_only():
    import pillow_wmf

    assert dir(pillow_wmf) == sorted([*pillow_wmf.__all__, "emf", "emfplus", "wmf"])
    assert all(hasattr(pillow_wmf, name) for name in dir(pillow_wmf))


def test_the_names_that_the_readme_imports_are_public():
    import re
    from pathlib import Path

    import pillow_wmf

    readme = (Path(__file__).resolve().parents[2] / "README.md").read_text()
    imported = {
        name for names in re.findall(r"^from pillow_wmf import (.+)$", readme, re.M) for name in names.split(", ")
    }
    assert {"Metafile", "Recorder", "RasterContext", "Limits", "play"} <= imported
    assert imported <= {*pillow_wmf.__all__, "emf", "emfplus", "wmf"}


def test_the_examples_of_the_readme_run(tmp_path, monkeypatch):
    import re
    from pathlib import Path

    from PIL import Image

    from pillow_wmf import Metafile, Recorder, wmf
    from pillow_wmf.emfplus.validation import file_header

    monkeypatch.chdir(tmp_path)
    for name in ("drawing.wmf", "drawing.emf", "survey.emf"):
        recorder = Recorder(name[-3:])
        recorder.rectangle(0, 0, 90, 60)
        Path(name).write_bytes(recorder.to_bytes())
    Image.new("RGB", (4, 3), "red").save("photo.jpg")
    given = {path.name for path in tmp_path.iterdir()}
    names = {}
    for example in re.findall(
        r"^```python\n(.*?)^```$", (Path(__file__).resolve().parents[2] / "README.md").read_text(), re.M | re.S
    ):
        exec(example, names)
    assert {path.name for path in tmp_path.iterdir()} - given == {
        "drawing.png",
        "converted.wmf",
        "photo.emf",
        "smooth.emf",
    }
    assert wmf.Metafile.from_bytes(Path("converted.wmf").read_bytes()).placeable
    assert file_header(Metafile.from_bytes(Path("smooth.emf").read_bytes())) and file_header(names["dual"]).dual


def test_type_checkers_read_the_annotations_of_the_package():
    from importlib.resources import files

    assert files("pillow_wmf").joinpath("py.typed").is_file()


def test_gdi_plays_a_dual_emf_without_loading_emf_plus():
    from pillow_wmf import emf
    from pillow_wmf.emf.variable import Comment
    from pillow_wmf.emfplus import Payload
    from pillow_wmf.emfplus.system import Header

    records = Comment(Payload((Header(dual=True),)).to_bytes()), emf.fixed.Rectangle(1, 1, 6, 6)
    metafile = emf.Metafile.build(records, bounds=(0, 0, 7, 7), frame=(0, 0, 200, 200))
    fresh(f"""
import sys
import pillow_wmf
from pillow_wmf.emf.plus_header import plus_header

data = {metafile.to_bytes()!r}
assert plus_header(pillow_wmf.emf.loader.read(data)).dual
assert pillow_wmf.render(data, (8, 8), playback="gdi").info["wmf_playback"] == "gdi"
assert not [name for name in sys.modules if name.startswith("pillow_wmf.emfplus")]
""")
