import ast
import subprocess
import sys
from graphlib import TopologicalSorter
from pathlib import Path

import pytest

import pillow_wmf
from pillow_wmf.constants import DEVICE_DEFAULT_FONT, TA_RTLREADING


def fresh(code: str) -> None:
    """Run code in a process of its own, where nothing is loaded yet."""
    subprocess.run([sys.executable, "-c", code], check=True)


def test_package_imports() -> None:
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
    script = load_script("build-font.py")
    source = (root / "src/fonts/NotoSansSymbols2-Regular.ttf").read_bytes()
    metrics = (root / "src/fonts/wingdings-metrics.txt").read_text()
    assert script["build_font"](source, metrics) == FontFace.bundled_wingdings().data
    source, metrics = script["SYMBOL_SOURCE"].read_bytes(), script["SYMBOL_METRICS"].read_text()
    assert script["build_symbol"](source, metrics) == FontFace.bundled_symbol().data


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
from pillow_wmf.constants import DEVICE_DEFAULT_FONT, TA_RTLREADING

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
from pillow_wmf.constants import DEVICE_DEFAULT_FONT, TA_RTLREADING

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


def test_a_program_that_opens_other_images_loads_next_to_nothing():
    fresh("""
import sys
from io import BytesIO
from PIL import Image
import pillow_wmf
from pillow_wmf.constants import DEVICE_DEFAULT_FONT, TA_RTLREADING

file = BytesIO()
Image.new("RGB", (3, 3)).save(file, "PNG")
Image.open(file).load()
loaded = {name.removeprefix("pillow_wmf.") for name in sys.modules if name.startswith("pillow_wmf.")}
assert loaded == {"registration", "signatures", "compressed", "compress_exe", "document_pictures", "constants", "loading"}, loaded
assert not {"fontTools", "freetype"} & sys.modules.keys()
""")


@pytest.mark.parametrize("format", ["WMF", "EMF"])
def test_pillow_can_open_the_first_metafiles_in_several_threads(format):
    fresh(
        f"format = {format!r}"
        + """
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier
from PIL import Image
import pillow_wmf
from pillow_wmf.constants import DEVICE_DEFAULT_FONT, TA_RTLREADING

barrier = Barrier(8)

def use(number):
    file = BytesIO()
    barrier.wait()
    if number == 0:
        return pillow_wmf.render, pillow_wmf.Recorder(format.lower()) and (3, 3)
    if number == 1:
        return pillow_wmf.render, pillow_wmf.emf.Metafile and pillow_wmf.wmf.Metafile and (3, 3)
    Image.new("RGB", (3, 3)).save(file, format)
    return pillow_wmf.render, Image.open(file).size

with ThreadPoolExecutor(8) as pool:
    assert set(pool.map(use, range(8))) == {(pillow_wmf.render, (3, 3))}
"""
    )


def test_every_public_name_has_its_place():
    for package in (pillow_wmf, pillow_wmf.emf, pillow_wmf.wmf):
        assert not set(package.__all__) - set(dir(package))
        assert all(hasattr(package, name) for name in package.__all__)
    fresh("""
import pillow_wmf
from pillow_wmf.constants import DEVICE_DEFAULT_FONT, TA_RTLREADING
import pillow_wmf.rendering
from pillow_wmf import *

assert render is pillow_wmf.rendering.render
assert callable(play)
""")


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
    Path("report.doc").write_bytes(b"Text" + Path("drawing.wmf").read_bytes())
    Image.new("RGB", (4, 3), "red").save("photo.jpg")
    given = {path.name for path in tmp_path.iterdir()}
    names = {}
    for example in re.findall(
        r"^```python\n(.*?)^```$", (Path(__file__).resolve().parents[2] / "README.md").read_text(), re.M | re.S
    ):
        exec(example, names)
    assert {path.name for path in tmp_path.iterdir()} - given == {
        "drawing.png",
        "picture0.png",
        "converted.wmf",
        "photo.emf",
        "smooth.emf",
    }
    assert wmf.Metafile.from_bytes(Path("converted.wmf").read_bytes()).placeable
    assert file_header(Metafile.from_bytes(Path("smooth.emf").read_bytes())) and file_header(names["dual"]).dual


def test_type_checkers_read_the_annotations_of_the_package():
    from importlib.resources import files

    assert files("pillow_wmf").joinpath("py.typed").is_file()


@pytest.mark.parametrize("module", [pillow_wmf.wmf, pillow_wmf.emf])
def test_drawing_without_text_loads_no_font_libraries(module, tmp_path):
    recorder = module.Recorder()
    recorder.rectangle(10, 10, 60, 60)
    path = tmp_path / "picture"
    path.write_bytes(recorder.to_bytes())
    fresh(f"""
import sys
from PIL import Image
import pillow_wmf
from pillow_wmf.constants import DEVICE_DEFAULT_FONT, TA_RTLREADING

with Image.open({str(path)!r}) as image:
    image.load()
assert not {{"fontTools", "freetype", "pillow_wmf.text"}} & sys.modules.keys()
""")


@pytest.mark.parametrize("module", ["wmf", "emf"])
def test_recording_without_text_loads_no_font_libraries(module):
    fresh(f"""
import io, sys
from PIL import Image
import pillow_wmf.{module}

recorder = pillow_wmf.{module}.Recorder()
recorder.rectangle(10, 10, 60, 60)
if {module == "emf"}:
    recorder.select_object(recorder.get_stock_object({DEVICE_DEFAULT_FONT}))
recorder.set_text_alignment({TA_RTLREADING})
recorder.to_bytes()
Image.new("RGB", (4, 4)).save(io.BytesIO(), "{module.upper()}")
assert not {{"fontTools", "freetype", "pillow_wmf.text"}} & sys.modules.keys()
""")


def test_no_modules_need_each_other():
    """Else threads that load them at the same time could get one that isn't complete."""
    root = Path(pillow_wmf.__file__).parent
    paths = {".".join(path.relative_to(root.parent).with_suffix("").parts): path for path in root.rglob("*.py")}
    paths = {name.removesuffix(".__init__"): path for name, path in paths.items()}
    needs = {}
    for module, path in paths.items():
        package = module if path.name == "__init__.py" else module.rpartition(".")[0]
        needs[module] = set()
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if not isinstance(node, ast.ImportFrom) or not node.level:
                continue
            base = ".".join(package.split(".")[: len(package.split(".")) - node.level + 1])
            base = f"{base}.{node.module}" if node.module else base
            for name in {f"{base}.{alias.name}" for alias in node.names} | {base}:
                while name in paths and not f"{module}.".startswith(f"{name}."):
                    needs[module].add(name)
                    name = name.rpartition(".")[0]
    tuple(TopologicalSorter(needs).static_order())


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
from pillow_wmf.constants import DEVICE_DEFAULT_FONT, TA_RTLREADING
from pillow_wmf.emf import loader
from pillow_wmf.emf.plus_header import plus_header

data = {metafile.to_bytes()!r}
assert plus_header(loader.read(data)).dual
assert pillow_wmf.render(data, (8, 8), playback="gdi").info["wmf_playback"] == "gdi"
assert not [name for name in sys.modules if name.startswith("pillow_wmf.emfplus")]
""")
